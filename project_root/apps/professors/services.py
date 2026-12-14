from django.db import transaction
from django.db.models import Q


@transaction.atomic
def excluir_professor(professor):
    """Exclui o docente preservando o histórico dos cadastros aprovados.

    A FK continua protegida no modelo para cessões e pedidos não concluídos.
    Se qualquer outro vínculo impedir a exclusão, a desvinculação dos pedidos
    também é revertida. A exclusão do professor mantém a auditoria dos signals.
    """
    from apps.core.models import SolicitacaoProfessorExterno
    from .models import Professor

    professor = Professor.objects.select_for_update().get(pk=professor.pk)
    pedidos = SolicitacaoProfessorExterno.objects.select_for_update().filter(
        professor=professor,
        tipo=SolicitacaoProfessorExterno.TipoChoices.CADASTRO,
        status=SolicitacaoProfessorExterno.StatusChoices.APROVADA,
    ).order_by('pk')
    identificadores = {
        'professor_nome': professor.nome,
        'professor_id_funcional': professor.id_funcional,
        'professor_rh_matricula': professor.rh_matricula or '',
    }
    for pedido in pedidos:
        dados = {'professor_id': None}
        dados.update({
            campo: valor for campo, valor in identificadores.items()
            if not (getattr(pedido, campo) or '').strip()
        })
        # O histórico mantém os dados originais. Não emitir eventos diferidos de
        # edição que poderiam sobreviver em memória ao rollback de uma exclusão.
        SolicitacaoProfessorExterno.objects.filter(pk=pedido.pk).update(**dados)
    return professor.delete()


def motivo_exclusao_bloqueada(erro):
    """Descreve os vínculos que realmente provocaram o ProtectedError."""
    motivos = set()
    for objeto in erro.protected_objects:
        if objeto._meta.label_lower == 'allocations.alocacaoturmadocente':
            motivos.add('alocações em componentes curriculares')
        elif objeto._meta.label_lower == 'courses.classgroup':
            motivos.add('turmas do CAP em que é regente')
        elif objeto._meta.label_lower == 'core.solicitacaoprofessorexterno':
            motivos.add(
                'solicitações de cessão' if objeto.tipo == 'CESSAO'
                else 'solicitações de cadastro ainda vinculadas'
            )
        else:
            motivos.add(str(objeto._meta.verbose_name_plural).lower())
    return ', '.join(sorted(motivos)) or 'outros registros do sistema'


MENSAGEM_CARGA_RAT_INCOMPLETA = (
    'Este professor não está com a carga horária completa para cumprir '
    'Regime Adicional de Trabalho (RAT).'
)
MENSAGEM_ID_RAT_OBRIGATORIO = 'O professor deve ter um ID funcional cadastrado para solicitar RAT.'


def anotar_regencia_cap(professores):
    """Marca, numa só consulta, quais professores regem turma do CAP no semestre.

    `Professor.meta_horas_base_sala` consulta isso por professor; chamar esta função
    antes de percorrer uma lista evita uma consulta por linha. Devolve a lista.
    """
    from apps.allocations.services import semestre_atual
    from apps.courses.models import ClassGroup

    professores = list(professores)
    ids = [p.pk for p in professores if p.pk]
    regentes = set(
        ClassGroup.objects.filter(
            docente_regente_id__in=ids,
            ano_semestre=semestre_atual(),
            matriz_curricular__is_vigente=True,
        ).values_list('docente_regente_id', flat=True)
    ) if ids else set()
    for professor in professores:
        professor._rege_turma_cap = professor.pk in regentes
    return professores


def obter_cargas_rat(professores):
    """Mesmo critério da listagem: meta de sala reduzida e horas do semestre.

    Pedidos de RAT não compõem nenhuma das somas de carga regular.
    """
    professores = anotar_regencia_cap(professores)
    ids = [professor.pk for professor in professores]
    alocadas = _bulk_ch_alocada(ids)
    justificadas = _bulk_ch_justificada(ids)
    resultado = {}
    for professor in professores:
        meta = professor.meta_horas_sala
        preenchida = alocadas.get(professor.pk, 0) + justificadas.get(professor.pk, 0)
        completa = (
            preenchida >= meta if meta > 0
            else bool(professor.reducao_carga_vigente)
        )
        resultado[str(professor.pk)] = {
            'id_funcional': professor.id_funcional,
            'nome': professor.nome,
            'meta': meta,
            'preenchida': preenchida,
            'completa': completa,
        }
    return resultado


def _bulk_ch_alocada(professor_ids):
    """
    `Professor.ch_alocada` pra vários professores numa query só, em vez de N.

    ch_alocada é @property (soma de MatrixComponent com dedup por
    "compartilhado"); chamá-la por professor num loop de listagem abre uma
    query por professor — com ~190 professores isso sozinho já estourava os
    30s de timeout do Vercel. Mesma lógica de dedup, calculada em lote.
    """
    from apps.allocations.services import alocacoes_vigentes

    componentes = alocacoes_vigentes().filter(
        docente_id__in=professor_ids,
    ).values(
        "docente_id",
        "componente_matriz__componente_curricular_id",
        "componente_matriz__compartilhado",
        "componente_matriz__carga_horaria",
        "componente_matriz__carga_horaria_semanal",
        "componente_matriz__matriz__curso__modalidade",
        "componente_matriz_id",
        "id",
    )

    mapa = {}
    vistos = {}
    for comp in componentes:
        pid = comp["docente_id"]
        vistos.setdefault(pid, set())
        chave = (
            comp["componente_matriz__componente_curricular_id"]
            if comp["componente_matriz__compartilhado"]
            else ("linha", comp["id"])
        )
        if chave in vistos[pid]:
            continue
        vistos[pid].add(chave)
        from apps.courses import niveis
        from apps.courses.models import ch_semanal_componente
        ha_semanal = ch_semanal_componente(
            comp["componente_matriz__carga_horaria"],
            comp["componente_matriz__carga_horaria_semanal"],
            niveis.divisor_semanal(comp["componente_matriz__matriz__curso__modalidade"]),
        )
        mapa[pid] = mapa.get(pid, 0) + ha_semanal
    return mapa


def _bulk_ch_justificada(professor_ids):
    """
    `Professor.ch_justificada` (via `PendenciaExtra.ch_total_justificada`) pra
    vários professores numa query só, em vez de N + N*3 (cada pendência abria
    3 queries pra somar TCC/extensão/redução aprovados).
    """
    from apps.extra_curricular.models import ParecerChoices, PendenciaExtra
    from apps.extra_curricular.utils import semestre_atual

    pendencias = PendenciaExtra.objects.filter(
        professor_id__in=professor_ids,
        semestre=semestre_atual(),
        status__in=PendenciaExtra.STATUS_FINALIZADOS,
    ).prefetch_related("orientacoes_tcc", "atividades_extensao", "reducoes_ch", "licencas")

    mapa = {}
    for p in pendencias:
        total = 0.0
        for itens in (p.orientacoes_tcc.all(), p.atividades_extensao.all(), p.reducoes_ch.all(), p.licencas.all()):
            total += sum(
                float(item.ch_aprovada) for item in itens
                if item.parecer_desup == ParecerChoices.APROVADO
            )
        mapa[p.professor_id] = mapa.get(p.professor_id, 0.0) + total

    # Orientação/supervisão/coordenação de estágio vigentes no semestre também
    # entram no somatório (em qualquer unidade onde o professor atue).
    from apps.core.models import AtividadeEstagioSupervisao
    from django.utils import timezone

    hoje = timezone.localdate()
    estagios = AtividadeEstagioSupervisao.objects.filter(
        professor_id__in=professor_ids,
        semestre=semestre_atual(),
        data_inicio__lte=hoje,
    ).filter(Q(data_fim__isnull=True) | Q(data_fim__gte=hoje))
    for est in estagios:
        mapa[est.professor_id] = mapa.get(est.professor_id, 0.0) + float(est.carga_horaria_semanal)
    return mapa


def detalhar_alocacoes_professores(professores, user=None, *, semestre=None, referencia=None, por_unidade=False):
    """Anexa `detalhe_alocacao` (linhas de sala + atividades extras) a cada professor.

    Cada linha: unidade, atividade, turma, horas por turno (M/T/N), CH e situação.
    Tudo em lote (sem query por professor). As linhas de sala seguem a mesma
    deduplicação de `_bulk_ch_alocada` para que a soma bata com os totais.
    """
    from django.utils import timezone
    from apps.allocations.models import AlocacaoTurmaDocente
    from apps.allocations.services import semestre_atual
    from apps.courses.models import ch_semanal_componente
    from apps.extra_curricular.models import ParecerChoices, PendenciaExtra

    atual = semestre_atual()
    semestre = semestre or atual
    referencia = referencia or timezone.localdate()
    ids = [p.pk for p in professores]
    for prof in professores:
        prof.detalhe_alocacao = []
    por_id = {p.pk: p for p in professores}
    if not ids:
        return professores

    # Numeração das turmas: ordem de criação das linhas de cada componente
    # (considera todos os docentes, não só os listados).
    numero_turma = {}
    contador = {}
    ofertas = AlocacaoTurmaDocente.objects.filter(alocacao_curricular__semestre=semestre)
    if semestre == atual:
        ofertas = ofertas.filter(componente_matriz__matriz__is_vigente=True)
    for lid, cid in ofertas.filter(
        componente_matriz_id__in=ofertas.filter(docente_id__in=ids).values('componente_matriz_id'),
    ).order_by('pk').values_list('pk', 'componente_matriz_id'):
        contador[cid] = contador.get(cid, 0) + 1
        numero_turma[lid] = contador[cid]

    vistos = {}
    linhas = ofertas.filter(docente_id__in=ids).select_related(
        'alocacao_curricular__unidade',
        'componente_matriz__componente_curricular', 'componente_matriz__matriz__curso',
        'turma',
    ).order_by('alocacao_curricular__unidade__sigla', 'componente_matriz__periodo', 'pk')
    for linha in linhas:
        comp = linha.componente_matriz
        compartilha = comp.compartilhado if semestre == atual else linha.compartilhado
        compartilhado = comp.componente_curricular_id if compartilha else None
        chave = compartilhado or ('linha', linha.pk)
        vistos.setdefault(linha.docente_id, set())
        if not por_unidade and chave in vistos[linha.docente_id]:
            continue
        vistos[linha.docente_id].add(chave)
        turno = linha.turno or linha.alocacao_curricular.turno
        horas = comp.ch_semanal
        if semestre != atual and linha.carga_horaria_contabilizada:
            horas = ch_semanal_componente(None, linha.carga_horaria_contabilizada)
        por_id[linha.docente_id].detalhe_alocacao.append({
            'unidade': linha.alocacao_curricular.unidade.sigla,
            'unidade_id': linha.alocacao_curricular.unidade_id,
            'compartilhado': compartilhado,
            'computada': horas,
            'atividade': comp.nome_disciplina or '—',
            'turma': (
                linha.turma.identificador if linha.turma_id
                else f'Turma {numero_turma.get(linha.pk, 1)}'
            ),
            'manha': horas if turno == 'M' else None,
            'tarde': horas if turno == 'T' else None,
            'noite': horas if turno == 'N' else None,
            'ch': horas,
            'situacao': 'Alocado',
            'tom': 'verde',
            'grupo': 'curricular',
        })

    # Equipe diretiva: ocupações vigentes (a redução já compõe a CH total).
    from apps.core.models import OcupacaoEquipeDiretiva
    for ocup in OcupacaoEquipeDiretiva.objects.filter(
        professor_id__in=ids,
    ).filter(OcupacaoEquipeDiretiva.filtro_vigente(referencia)).select_related('unidade', 'cargo', 'curso__curso', 'curso__unidade'):
        rotulo = ocup.cargo.nome
        if ocup.curso_id:
            rotulo = f'{rotulo} — {ocup.curso}'
        por_id[ocup.professor_id].detalhe_alocacao.append({
            'unidade': ocup.unidade.sigla,
            'unidade_id': ocup.unidade_id,
            'computada': ocup.carga_reducao_horas,
            'turno': ocup.get_turno_display(),
            'atividade': rotulo,
            'cargo': ocup.cargo.nome,
            'turma': '—',
            'manha': None, 'tarde': None, 'noite': None,
            'ch': float(ocup.carga_reducao_horas or 0),
            'situacao': 'Vigente',
            'tom': 'verde',
            'grupo': 'diretiva',
        })

    # Atividades extracurriculares do semestre (justificativas e estágio).
    # Rascunho é estado anterior ao trâmite: a unidade ainda não enviou nada à
    # DESUP (nem informou o SEI). Ele continua acessível na aba "Rascunhos" do
    # módulo extracurricular, mas não entra no detalhamento do dashboard - mesma
    # regra das abas de justificativas enviadas e da listagem da DESUP.
    pendencias = PendenciaExtra.objects.filter(
        professor_id__in=ids, semestre=semestre,
    ).exclude(
        status=PendenciaExtra.StatusChoices.RASCUNHO,
    ).select_related('unidade').prefetch_related(
        'orientacoes_tcc', 'atividades_extensao', 'reducoes_ch', 'licencas',
    )
    tom_parecer = {
        ParecerChoices.APROVADO: 'verde',
        ParecerChoices.INDEFERIDO: 'vermelho',
    }
    for pend in pendencias:
        itens = (
            [(f'Orientação de TCC ({i.num_orientandos} orientando{"s" if i.num_orientandos != 1 else ""})', i)
             for i in pend.orientacoes_tcc.all()]
            + [(f'Atividade extensionista ({i.num_estudantes} estudante{"s" if i.num_estudantes != 1 else ""})', i)
               for i in pend.atividades_extensao.all()]
            + [('Redução de CH', i) for i in pend.reducoes_ch.all()]
            + [('Licença', i) for i in pend.licencas.all()]
        )
        for rotulo, item in itens:
            por_id[pend.professor_id].detalhe_alocacao.append({
                'unidade': pend.unidade.sigla,
                'unidade_id': pend.unidade_id,
                'computada': (item.ch_aprovada if pend.status in PendenciaExtra.STATUS_FINALIZADOS
                              and item.parecer_desup == ParecerChoices.APROVADO else 0),
                'atividade': rotulo,
                'turma': 'Diversas',
                'manha': None, 'tarde': None, 'noite': None,
                'ch': float(item.ch_aprovada),
                'situacao': item.get_parecer_desup_display(),
                'tom': tom_parecer.get(item.parecer_desup, 'ambar'),
                'grupo': 'extracurricular',
            })

    from apps.core.models import AtividadeEstagioSupervisao
    estagios = AtividadeEstagioSupervisao.objects.filter(
        professor_id__in=ids, semestre=semestre,
    ).select_related('unidade')
    if user is not None:
        estagios = AtividadeEstagioSupervisao.objects.for_user(user).filter(
            professor_id__in=ids, semestre=semestre,
        ).select_related('unidade')
    for est in estagios:
        vigente = est.data_inicio <= referencia and (est.data_fim is None or est.data_fim >= referencia)
        por_id[est.professor_id].detalhe_alocacao.append({
            'unidade': est.unidade.sigla,
            'unidade_id': est.unidade_id,
            'computada': est.carga_horaria_semanal if vigente else 0,
            'atividade': est.get_tipo_display(),
            'turma': 'Diversas',
            'manha': None, 'tarde': None, 'noite': None,
            'ch': float(est.carga_horaria_semanal),
            'situacao': 'Vigente' if vigente else ('Prevista' if est.data_inicio > referencia else 'Encerrada'),
            'tom': 'verde' if vigente else 'cinza',
            'grupo': 'extracurricular',
        })

    for prof in professores:
        prof.detalhe_curricular = [l for l in prof.detalhe_alocacao if l['grupo'] == 'curricular']
        prof.detalhe_extracurricular = [l for l in prof.detalhe_alocacao if l['grupo'] == 'extracurricular']
        prof.detalhe_diretiva = [l for l in prof.detalhe_alocacao if l['grupo'] == 'diretiva']
    return professores
