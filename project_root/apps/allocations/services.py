"""Regras de alocação de docentes por turma (Prioridade 2).

Substitui o antigo campo `MatrixComponent.docente`: cada componente passa a ter
uma ou mais linhas `AlocacaoTurmaDocente` (docente ou carência) e uma
`quantidade_turmas` ofertadas.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from .models import AlocacaoCurricular, AlocacaoTurmaDocente, Carencia

SEM_PROFESSOR = 'SEM_PROFESSOR'
NAO_OFERECIDA = 'NAO_OFERECIDA'
NOVA_LINHA = 'novo'
TURNO_PADRAO_ALOCACAO = 'M'
MAX_TURMAS = 20


class AlocacaoError(Exception):
    """Erro de regra de negócio, com o status HTTP a devolver."""

    def __init__(self, message, status=400, requer_autorizacao=False):
        super().__init__(message)
        self.message = message
        self.status = status
        # True quando a operação depende de autorização da DESUP (turma adicional).
        self.requer_autorizacao = requer_autorizacao


def professores_autorizados_unidade_qs(unidade_id):
    """
    QuerySet de professores autorizados para visualização e alocação na unidade:
    1. Professores com lotação principal na unidade (unidade_principal_id = unidade_id)
    2. Professores com vínculo adicional na unidade (unidades__id = unidade_id)
    3. Professores com cessão deferida para a unidade (SolicitacaoProfessorExterno CESSAO aprovada)
    """
    from django.db.models import Q
    from apps.core.models import SolicitacaoProfessorExterno
    from apps.professors.models import Professor

    if not unidade_id:
        return Professor.objects.none()

    cessao_aprovada_ids = SolicitacaoProfessorExterno.objects.filter(
        unidade_solicitante_id=unidade_id,
        tipo=SolicitacaoProfessorExterno.TipoChoices.CESSAO,
        status=SolicitacaoProfessorExterno.StatusChoices.APROVADA,
    ).values_list('professor_id', flat=True)

    return Professor.objects.filter(
        Q(unidade_principal_id=unidade_id)
        | Q(unidades__id=unidade_id)
        | Q(id__in=cessao_aprovada_ids)
    ).distinct()


def professor_autorizado_para_unidade(professor_id, unidade_id) -> bool:
    """Verifica se um professor específico está autorizado para atuar na unidade."""
    if not professor_id or not unidade_id:
        return False
    try:
        p_id = int(professor_id)
        u_id = int(unidade_id)
    except (ValueError, TypeError):
        return False
    return professores_autorizados_unidade_qs(u_id).filter(id=p_id).exists()


def semestre_atual():
    hoje = timezone.localdate()
    return f"{hoje.year}.{'1' if hoje.month <= 6 else '2'}"


def alocacoes_vigentes(semestre=None):
    """Linhas com docente definido, do semestre, em matrizes vigentes."""
    return AlocacaoTurmaDocente.objects.filter(
        alocacao_curricular__semestre=semestre or semestre_atual(),
        componente_matriz__matriz__is_vigente=True,
        docente__isnull=False,
    )


def carga_da_linha(componente):
    """HA semanal do componente, gravada em `carga_horaria_contabilizada`.

    Divisor da modalidade: 20 semanas (semestral) ou 40 (CAP anual).
    """
    return (Decimal(componente.carga_horaria or 0) / Decimal(componente.divisor_semanal)).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    )


def buscar_alocacao_curricular(componente, unidade):
    """Consolidado (curso/unidade/semestre/turno) do componente, se existir."""
    course_unit = _course_unit(componente, unidade)
    if course_unit is None:
        return None
    return AlocacaoCurricular.objects.filter(
        unidade=unidade,
        curso=course_unit,
        semestre=semestre_atual(),
        turno=componente.matriz.turno or TURNO_PADRAO_ALOCACAO,
    ).first()


def obter_alocacao_curricular(componente, unidade):
    """Como `buscar_alocacao_curricular`, mas cria o rascunho quando falta."""
    course_unit = _course_unit(componente, unidade)
    if course_unit is None:
        raise AlocacaoError(
            'O curso desta matriz não está vinculado à unidade. '
            'Cadastre o vínculo em "Cursos na Unidade" antes de alocar.',
            status=400,
        )
    alocacao, _ = AlocacaoCurricular.objects.get_or_create(
        unidade=unidade,
        curso=course_unit,
        semestre=semestre_atual(),
        turno=componente.matriz.turno or TURNO_PADRAO_ALOCACAO,
    )
    return alocacao


def _course_unit(componente, unidade):
    from apps.courses.models import CourseUnit

    if unidade is None or not componente.matriz.curso_id:
        return None
    return CourseUnit.objects.filter(curso_id=componente.matriz.curso_id, unidade=unidade).first()


def _linhas(componente, alocacao):
    return AlocacaoTurmaDocente.objects.filter(
        componente_matriz=componente, alocacao_curricular=alocacao
    ).order_by('pk')


def componente_pendente(componente, linhas):
    """Pendente = oferecido e sem docente definido, ou com carência declarada.

    A quantidade de turmas não exige um docente por turma: o mesmo docente pode dar
    todas as turmas. Faltar professor em uma turma específica é declarado com uma
    linha "Sem professor" (botão "+").
    """
    from apps.courses.models import MatrixComponent

    if componente.status == MatrixComponent.StatusChoices.NAO_OFERECIDA:
        return False
    preenchidas = sum(1 for linha in linhas if linha.docente_id)
    tem_carencia = any(not linha.docente_id for linha in linhas)
    return tem_carencia or preenchidas == 0


def recalcular_status(componente, alocacao):
    """Mantém `MatrixComponent.status` coerente com as linhas da alocação."""
    from apps.courses.models import MatrixComponent

    Status = MatrixComponent.StatusChoices
    linhas = list(_linhas(componente, alocacao))
    if not linhas:
        novo = componente.status if componente.status == Status.NAO_OFERECIDA else Status.SEM_PROFESSOR
    elif all(linha.docente_id for linha in linhas):
        novo = Status.COMPLETO
    else:
        novo = Status.SEM_PROFESSOR
    if novo != componente.status:
        componente.status = novo
        componente.save(update_fields=['status'])
    return novo


def _sincronizar_carencia(linha):
    """Linha sem docente tem carência; ao ganhar docente a carência é resolvida."""
    if linha.docente_id is None:
        carencia, criada = Carencia.objects.get_or_create(alocacao_turma_docente=linha)
        if not criada and carencia.status == Carencia.StatusChoices.RESOLVIDA:
            carencia.status = Carencia.StatusChoices.DECLARADA
            carencia.save(update_fields=['status', 'atualizado_em'])
    else:
        Carencia.objects.filter(alocacao_turma_docente=linha).exclude(
            status=Carencia.StatusChoices.RESOLVIDA
        ).update(status=Carencia.StatusChoices.RESOLVIDA, atualizado_em=timezone.now())


@transaction.atomic
def definir_escolha(componente, unidade, valor, linha_id=None, usuario=None):
    """Aplica a escolha do usuário (docente, "Sem professor" ou "Não oferecido").

    `linha_id`: pk da linha a alterar; `NOVA_LINHA` cria uma linha adicional;
    `None` altera a primeira linha (criando-a se não existir).
    Retorna (mensagem, linha ou None, mudou_estrutura).
    """
    from apps.courses.models import MatrixComponent
    from apps.professors.models import Professor

    Status = MatrixComponent.StatusChoices
    alocacao = obter_alocacao_curricular(componente, unidade)
    linhas = _linhas(componente, alocacao).select_for_update()
    nome = componente.nome_disciplina

    if valor == NAO_OFERECIDA:
        if linha_id == NOVA_LINHA:
            raise AlocacaoError('"Não oferecido" vale para o componente inteiro.', status=400)
        tinha_varias = linhas.count() > 1
        linhas.delete()
        componente.status = Status.NAO_OFERECIDA
        componente.save(update_fields=['status'])
        return f'Componente {nome} marcado como Não oferecido.', None, tinha_varias

    docente = None
    if valor not in (SEM_PROFESSOR, '', None):
        # Coordenador só aloca docente da própria unidade (ou com cessão). A
        # checagem vem antes de buscar o professor: um id inexistente também é 403.
        if usuario and getattr(usuario, 'perfil', None) == 'COORDENADOR_UNIDADE' and not usuario.is_superuser:
            unidade_alvo = unidade.pk if unidade else getattr(usuario, 'unidade_id', None)
            if not professor_autorizado_para_unidade(valor, unidade_alvo):
                raise AlocacaoError(
                    'Acesso negado: docente não vinculado a esta unidade e sem cessão autorizada.',
                    status=403,
                )
        try:
            docente = Professor.objects.get(pk=int(valor))
        except (ValueError, TypeError, Professor.DoesNotExist):
            raise AlocacaoError('Professor não encontrado.', status=404)

    if linha_id == NOVA_LINHA:
        # Um componente tem um único professor por turma: uma nova linha é sempre a
        # próxima turma (Turma 2, Turma 3...), nunca um 2º professor na mesma turma.
        if componente.matriz.turma_unica:
            raise AlocacaoError(
                f'{nome}: cada turma tem um único professor. Para outra turma, use "Adicionar turma".',
                status=409,
            )
        if linhas.count() >= MAX_TURMAS:
            raise AlocacaoError(f'O limite é de {MAX_TURMAS} turmas por componente.', status=400)
        # Da Ed. Infantil ao Ensino Médio, a partir da 2ª turma só com a DESUP.
        if eh_unidade(usuario) and linhas.count() >= limite_turmas_componente(componente, unidade):
            raise AlocacaoError(
                f'{nome} já tem {linhas.count()} turma(s). '
                'Para abrir outra, peça autorização à DESUP.',
                status=409,
                requer_autorizacao=True,
            )
        linha = AlocacaoTurmaDocente(
            alocacao_curricular=alocacao,
            componente_matriz=componente,
            carga_horaria_contabilizada=carga_da_linha(componente),
            compartilhado=componente.compartilhado,
        )
    elif linha_id in (None, ''):
        linha = linhas.first() or AlocacaoTurmaDocente(
            alocacao_curricular=alocacao,
            componente_matriz=componente,
            carga_horaria_contabilizada=carga_da_linha(componente),
            compartilhado=componente.compartilhado,
        )
    else:
        try:
            linha = linhas.get(pk=int(linha_id))
        except (ValueError, AlocacaoTurmaDocente.DoesNotExist):
            raise AlocacaoError('Linha de alocação não encontrada.', status=404)

    # CAP com professor único: componente de regência de uma turma é alterado
    # trocando o(a) regente da turma, não linha a linha.
    if linha.pk and linha.turma_id and componente.na_regencia:
        raise AlocacaoError(
            'Este componente faz parte da regência da turma. '
            'Para trocar o professor, altere o(a) regente da turma.',
            status=409,
        )

    aviso_area = _aviso_area_conhecimento(componente, docente)
    nova_turma = linha.pk is None and linha_id == NOVA_LINHA
    linha.docente = docente
    linha.carga_horaria_contabilizada = carga_da_linha(componente)
    linha.compartilhado = componente.compartilhado
    linha.save()
    _sincronizar_carencia(linha)
    if nova_turma:
        _sincronizar_quantidade(componente, alocacao)

    recalcular_status(componente, alocacao)

    if docente is None:
        mensagem = f'Componente {nome} marcado como Sem professor (carência declarada).'
    else:
        mensagem = f'Docente alocado para {nome} com sucesso!'
        if aviso_area:
            mensagem += ' ' + aviso_area
        aviso_dias = _aviso_disponibilidade_dias(componente, docente)
        if aviso_dias:
            mensagem += ' ' + aviso_dias
    return mensagem, linha, False


@transaction.atomic
def remover_linha(componente, unidade, linha_id):
    """Remove uma linha adicional (a carência associada é removida junto)."""
    alocacao = buscar_alocacao_curricular(componente, unidade)
    if alocacao is None:
        raise AlocacaoError('Linha de alocação não encontrada.', status=404)
    linhas = _linhas(componente, alocacao).select_for_update()
    try:
        linha = linhas.get(pk=int(linha_id))
    except (ValueError, TypeError, AlocacaoTurmaDocente.DoesNotExist):
        raise AlocacaoError('Linha de alocação não encontrada.', status=404)
    if linha.turma_id:
        raise AlocacaoError(
            'Esta linha pertence a uma turma do CAP. Remova a turma para excluí-la.', status=409
        )
    linha.delete()
    _sincronizar_quantidade(componente, alocacao)
    recalcular_status(componente, alocacao)
    return f'Turma removida de {componente.nome_disciplina}.'


def _sincronizar_quantidade(componente, alocacao):
    """Quantidade de turmas = número de linhas (cada linha é uma turma)."""
    qtd = max(1, _linhas(componente, alocacao).count())
    if componente.quantidade_turmas != qtd:
        componente.quantidade_turmas = qtd
        componente.save(update_fields=['quantidade_turmas'])


TURNOS_OFERTA = {'M': 'Manhã', 'T': 'Tarde', 'N': 'Noite'}


@transaction.atomic
def definir_turno_linha(componente, unidade, linha_id, turno):
    """Oferece a turma do componente em outro turno (vazio = turno da matriz)."""
    turno = (turno or '').strip().upper()
    if turno and turno not in TURNOS_OFERTA:
        raise AlocacaoError('Turno inválido.', status=400)
    alocacao = buscar_alocacao_curricular(componente, unidade)
    if alocacao is None:
        raise AlocacaoError('Escolha o docente antes de mudar o turno.', status=400)
    try:
        linha = _linhas(componente, alocacao).select_for_update().get(pk=int(linha_id))
    except (ValueError, TypeError, AlocacaoTurmaDocente.DoesNotExist):
        raise AlocacaoError('Turma não encontrada.', status=404)
    if turno == (componente.matriz.turno or ''):
        turno = ''
    linha.turno = turno
    linha.save(update_fields=['turno', 'atualizado_em'])
    nome = componente.nome_disciplina
    if turno:
        return f'{nome}: turma oferecida no turno da {TURNOS_OFERTA[turno].lower()}.', linha
    return f'{nome}: turma no turno da matriz.', linha


@transaction.atomic
def definir_quantidade_turmas(componente, unidade, quantidade, usuario=None):
    """Valida e grava a quantidade de turmas; devolve (mensagem, quantidade)."""
    texto = str(quantidade or '').strip()
    if not texto.isascii() or not texto.isdigit():
        raise AlocacaoError('Informe apenas números para a quantidade de turmas.', status=400)
    numero = int(texto)
    if not 1 <= numero <= MAX_TURMAS:
        raise AlocacaoError(f'A quantidade de turmas deve estar entre 1 e {MAX_TURMAS}.', status=400)
    if eh_unidade(usuario) and numero > limite_turmas_componente(componente, unidade):
        raise AlocacaoError(
            'Turma adicional só com autorização da DESUP.', status=409, requer_autorizacao=True,
        )

    componente.quantidade_turmas = numero
    componente.save(update_fields=['quantidade_turmas'])
    alocacao = buscar_alocacao_curricular(componente, unidade)
    if alocacao is not None:
        recalcular_status(componente, alocacao)
    return f'{componente.nome_disciplina}: {numero} turma(s).', numero


def atribuir_docente(componente, professor, unidade=None):
    """Atalho para fixtures e scripts: aloca `professor` no componente.

    Usa a primeira unidade da matriz quando `unidade` não é informada.
    """
    unidade = unidade or componente.matriz.unidades.order_by('pk').first()
    return definir_escolha(componente, unidade, str(professor.pk))


# ─────────────────────────────────────────────────────────────────────────────
# CAP — regras por modalidade
# ─────────────────────────────────────────────────────────────────────────────

def _aviso_area_conhecimento(componente, docente):
    """Anos Finais (CAP): o professor deve ser da área do conhecimento do componente.

    É aviso, não bloqueio: `Professor.area_atuacao` é texto livre e muitos cadastros
    ainda não o preenchem; bloquear travaria a alocação por inconsistência de cadastro.
    """
    from apps.courses import niveis

    if docente is None or not componente.regras_modalidade.exige_area_conhecimento:
        return ''
    area = (componente.area_conhecimento or '').strip()
    if not area:
        return ''
    if niveis.areas_compativeis(docente.area_atuacao, area):
        return ''
    atuacao = (docente.area_atuacao or '').strip() or 'não informada'
    return (
        f'Atenção: {componente.nome_disciplina} é da área "{area}" e a área de atuação de '
        f'{docente.nome} é "{atuacao}".'
    )


def _aviso_disponibilidade_dias(componente, docente):
    """Anos Finais (CAP): mínimo de dias na unidade por semana e teto de horas por dia.

    Só avisa quando o professor tem disponibilidade cadastrada e ela é insuficiente
    para a carga que ele passa a ter no componente (mín. 2 dias; máx. 8h por dia).
    """
    from apps.courses import niveis

    regras = componente.regras_modalidade
    if docente is None or not regras.min_dias_semana:
        return ''
    dias = set(docente.disponibilidades.values_list('dia_semana', flat=True))
    if not dias:
        return ''
    necessarios = niveis.dias_minimos_para_carga(carga_da_linha(componente), regras)
    if len(dias) >= necessarios:
        return ''
    return (
        f'Atenção: {docente.nome} tem disponibilidade em {len(dias)} dia(s) por semana; '
        f'esta carga exige ao menos {necessarios} (mínimo {regras.min_dias_semana} dias, '
        f'até {regras.max_horas_dia}h por dia).'
    )


def _componentes_da_etapa(matriz, etapa):
    from apps.courses.models import MatrixComponent

    return list(
        MatrixComponent.objects.filter(matriz=matriz, periodo=etapa)
        .exclude(status=MatrixComponent.StatusChoices.NAO_OFERECIDA)
        .select_related('componente_curricular', 'matriz', 'matriz__curso')
        .order_by('pk')
    )


def etapas_da_matriz(matriz):
    """Etapas (ex.: "1º Ano") que a matriz tem, em ordem numérica."""
    from apps.courses.models import MatrixComponent

    etapas = set(
        MatrixComponent.objects.filter(matriz=matriz).values_list('periodo', flat=True).distinct()
    )

    def chave(valor):
        digitos = ''.join(c for c in str(valor) if c.isdigit())[:1]
        return (int(digitos) if digitos else 99, str(valor))

    return sorted((e for e in etapas if e), key=chave)


def horas_regencia_da_etapa(matriz, etapa):
    """Soma dos tempos semanais dos componentes que entram na regência da etapa."""
    return sum(
        (carga_da_linha(c) for c in _componentes_da_etapa(matriz, etapa) if c.na_regencia),
        Decimal('0'),
    )


def _proxima_letra_turma(matriz, semestre, unidade, etapa):
    from apps.courses.models import ClassGroup

    usadas = set(
        ClassGroup.objects.filter(
            matriz_curricular=matriz, ano_semestre=semestre, unidade=unidade, etapa=etapa
        ).values_list('identificador', flat=True)
    )
    for letra in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
        identificador = f'{unidade.sigla} {etapa} {letra}'
        if identificador not in usadas:
            return identificador
    raise AlocacaoError('Limite de turmas por etapa atingido.', status=400)


@transaction.atomic
def criar_turma_cap(matriz, unidade, etapa, usuario=None):
    """Cria uma turma do CAP (um professor por turma) já com os componentes padrão.

    Para cada componente da etapa abre uma linha de alocação sem docente (carência
    declarada) — o(a) regente é definido(a) depois, em `definir_regente`.
    Devolve (turma, mensagem).
    """
    from apps.courses.models import ClassGroup

    regras = matriz.regras_modalidade
    if not regras.professor_unico_por_turma:
        raise AlocacaoError(
            'Esta matriz não usa turma com professor único '
            '(Educação Infantil, Anos Iniciais e Educação Especial).',
            status=400,
        )
    if unidade is None or not matriz.unidades.filter(pk=unidade.pk).exists():
        raise AlocacaoError('A unidade não oferece esta matriz.', status=400)
    if etapa not in etapas_da_matriz(matriz):
        raise AlocacaoError('Etapa inexistente nesta matriz.', status=400)
    componentes = _componentes_da_etapa(matriz, etapa)
    if not componentes:
        raise AlocacaoError('A etapa não tem componentes oferecidos para formar a turma.', status=400)

    semestre = semestre_atual()
    alocacao = obter_alocacao_curricular(componentes[0], unidade)
    turma = ClassGroup.objects.create(
        matriz_curricular=matriz,
        ano_semestre=semestre,
        identificador=_proxima_letra_turma(matriz, semestre, unidade, etapa),
        unidade=unidade,
        etapa=etapa,
    )
    for comp in componentes:
        linha = AlocacaoTurmaDocente.objects.create(
            alocacao_curricular=alocacao,
            componente_matriz=comp,
            turma=turma,
            carga_horaria_contabilizada=carga_da_linha(comp),
            compartilhado=comp.compartilhado,
        )
        _sincronizar_carencia(linha)
        recalcular_status(comp, alocacao)

    mensagem = f'Turma {turma.identificador} criada com {len(componentes)} componente(s).'
    esperado = Decimal(str(niveis_carga_regencia()))
    horas = horas_regencia_da_etapa(matriz, etapa)
    if horas != esperado:
        mensagem += (
            f' Atenção: a regência desta etapa soma {horas} tempos por semana e o(a) regente '
            f'completa {esperado}h; confira a matriz ou marque os componentes de professor '
            f'específico (Arte, Educação Física, Inglês) como fora da regência.'
        )
    return turma, mensagem


def niveis_carga_regencia():
    from apps.courses import niveis

    return niveis.carga_regencia_horas()


def _linhas_regencia(turma):
    return AlocacaoTurmaDocente.objects.filter(
        turma=turma, componente_matriz__na_regencia=True
    ).select_related('componente_matriz', 'alocacao_curricular')


@transaction.atomic
def definir_regente(turma, valor, unidade, usuario=None):
    """Define o(a) professor(a) regente da turma (ou remove com SEM_PROFESSOR).

    O regente assume todos os componentes da regência; os de professor específico
    (`na_regencia=False`) continuam sendo alocados um a um. Devolve (mensagem, docente).
    """
    from apps.courses.models import ClassGroup
    from apps.professors.models import Professor

    turma = ClassGroup.objects.select_for_update().get(pk=turma.pk)
    if turma.unidade_id != getattr(unidade, 'pk', None):
        raise AlocacaoError('A turma não pertence a esta unidade.', status=403)

    docente = None
    if valor not in (SEM_PROFESSOR, '', None):
        if usuario and getattr(usuario, 'perfil', None) == 'COORDENADOR_UNIDADE' and not usuario.is_superuser:
            if not professor_autorizado_para_unidade(valor, unidade.pk):
                raise AlocacaoError(
                    'Acesso negado: docente não vinculado a esta unidade e sem cessão autorizada.',
                    status=403,
                )
        try:
            docente = Professor.objects.get(pk=int(valor))
        except (ValueError, TypeError, Professor.DoesNotExist):
            raise AlocacaoError('Professor não encontrado.', status=404)

        outra = (
            ClassGroup.objects.filter(
                docente_regente=docente,
                ano_semestre=turma.ano_semestre,
                matriz_curricular__is_vigente=True,
            )
            .exclude(pk=turma.pk)
            .first()
        )
        if outra is not None:
            raise AlocacaoError(
                f'{docente.nome} já é regente da turma {outra.identificador} neste semestre. '
                'Um(a) professor(a) rege uma turma por vez.',
                status=409,
            )

    turma.docente_regente = docente
    turma.save(update_fields=['docente_regente'])

    for linha in _linhas_regencia(turma).select_for_update():
        linha.docente = docente
        linha.save(update_fields=['docente', 'atualizado_em'])
        _sincronizar_carencia(linha)
        recalcular_status(linha.componente_matriz, linha.alocacao_curricular)

    if docente is None:
        return f'Turma {turma.identificador}: regência marcada como sem professor.', None

    mensagem = f'{docente.nome} é o(a) regente da turma {turma.identificador}.'
    fora_da_turma = (
        AlocacaoTurmaDocente.objects.filter(
            alocacao_curricular__semestre=turma.ano_semestre,
            componente_matriz__matriz__is_vigente=True,
            docente=docente,
        )
        .exclude(turma=turma)
        .exists()
    )
    if fora_da_turma:
        mensagem += (
            ' Atenção: o(a) professor(a) já tem outras aulas alocadas; '
            'a regência já completa a carga em sala (24h).'
        )
    return mensagem, docente


@transaction.atomic
def remover_turma_cap(turma, unidade):
    """Exclui a turma e suas linhas de alocação (e carências)."""
    from apps.courses.models import ClassGroup

    turma = ClassGroup.objects.select_for_update().get(pk=turma.pk)
    if turma.unidade_id != getattr(unidade, 'pk', None):
        raise AlocacaoError('A turma não pertence a esta unidade.', status=403)
    linhas = list(
        AlocacaoTurmaDocente.objects.filter(turma=turma).select_related(
            'componente_matriz', 'alocacao_curricular'
        )
    )
    nome = turma.identificador
    AlocacaoTurmaDocente.objects.filter(turma=turma).delete()
    turma.delete()
    for linha in linhas:
        recalcular_status(linha.componente_matriz, linha.alocacao_curricular)
    return f'Turma {nome} removida.'


def turmas_cap_da_matriz(matriz, unidade):
    """Turmas CAP do semestre atual na unidade, com regente e linhas (sem N+1)."""
    from apps.courses.models import ClassGroup

    return list(
        ClassGroup.objects.filter(
            matriz_curricular=matriz, unidade=unidade, ano_semestre=semestre_atual()
        )
        .select_related('docente_regente')
        .prefetch_related(
            'docente_regente__readaptacoes',
            'alocacoes_turma_docente__componente_matriz',
        )
        .order_by('etapa', 'identificador')
    )


# ---------------------------------------------------------------- abertura de turma
# A primeira turma de cada etapa do CAP é aberta pela unidade. A partir da
# segunda, a unidade pede autorização à DESUP pelo canal de Solicitações; ao
# aprovar, a própria DESUP cria a turma (`aprovar_abertura_turma`).


def turmas_por_etapa(matriz, unidade, semestre=None):
    """{etapa: quantidade de turmas} da matriz na unidade, no semestre."""
    from django.db.models import Count
    from apps.courses.models import ClassGroup

    return dict(
        ClassGroup.objects.filter(
            matriz_curricular=matriz, unidade=unidade, ano_semestre=semestre or semestre_atual(),
        ).values_list('etapa').annotate(n=Count('pk')).values_list('etapa', 'n')
    )


def pedidos_turma_pendentes(matriz, unidade, semestre=None):
    """Etapas com pedido de abertura de turma aguardando a DESUP."""
    from apps.core.models import SolicitacaoProfessorExterno as Solicitacao

    return set(
        Solicitacao.objects.filter(
            tipo=Solicitacao.TipoChoices.TURMA,
            status=Solicitacao.StatusChoices.PENDENTE,
            matriz=matriz,
            unidade_solicitante=unidade,
            semestre=semestre or semestre_atual(),
        ).values_list('etapa', flat=True)
    )


def eh_unidade(usuario):
    """Quem está agindo é a unidade (coordenador), e não a DESUP/superusuário."""
    return (
        usuario is not None
        and not usuario.is_superuser
        and getattr(usuario, 'perfil', '') != 'DESUP'
    )


def abertura_exige_autorizacao(matriz, unidade, etapa, usuario):
    """True quando a turma pedida seria a 2ª (ou mais) da etapa e quem pede é a unidade."""
    if not eh_unidade(usuario) or not matriz.regras_modalidade.turma_extra_requer_desup:
        return False
    return turmas_por_etapa(matriz, unidade).get(etapa, 0) >= 1


def limite_turmas_componente(componente, unidade, semestre=None):
    """Quantas turmas a unidade pode ter no componente sem um novo pedido à DESUP.

    Ed. Infantil ao Ensino Médio: uma turma sempre; mais do que isso, só o que a
    DESUP aprovou (ou o que já existia antes desta regra). Ensino superior: sem trava.
    """
    from django.db.models import Max
    from apps.core.models import SolicitacaoProfessorExterno as Solicitacao

    if not componente.regras_modalidade.turma_extra_requer_desup:
        return MAX_TURMAS
    semestre = semestre or semestre_atual()
    aprovada = Solicitacao.objects.filter(
        tipo=Solicitacao.TipoChoices.TURMA,
        status=Solicitacao.StatusChoices.APROVADA,
        componente=componente,
        unidade_solicitante=unidade,
        semestre=semestre,
    ).aggregate(n=Max('quantidade_turmas'))['n'] or 0
    alocacao = buscar_alocacao_curricular(componente, unidade)
    existentes = _linhas(componente, alocacao).count() if alocacao is not None else 0
    return max(1, aprovada, existentes)


def turmas_aprovadas_por_componente(unidade, componente_ids, semestre=None):
    """{componente_id: maior quantidade de turmas aprovada pela DESUP} no semestre."""
    from django.db.models import Max
    from apps.core.models import SolicitacaoProfessorExterno as Solicitacao

    return dict(
        Solicitacao.objects.filter(
            tipo=Solicitacao.TipoChoices.TURMA,
            status=Solicitacao.StatusChoices.APROVADA,
            componente_id__in=list(componente_ids),
            unidade_solicitante=unidade,
            semestre=semestre or semestre_atual(),
        ).values('componente_id').annotate(n=Max('quantidade_turmas')).values_list('componente_id', 'n')
    )


def componentes_com_pedido_pendente(unidade, componente_ids, semestre=None):
    """Ids dos componentes com pedido de turma adicional aguardando a DESUP."""
    from apps.core.models import SolicitacaoProfessorExterno as Solicitacao

    return set(
        Solicitacao.objects.filter(
            tipo=Solicitacao.TipoChoices.TURMA,
            status=Solicitacao.StatusChoices.PENDENTE,
            componente_id__in=list(componente_ids),
            unidade_solicitante=unidade,
            semestre=semestre or semestre_atual(),
        ).values_list('componente_id', flat=True)
    )


def etapas_para_abertura(matriz, unidade, usuario):
    """Botões "Adicionar turma": estado de cada etapa para a tela de alocação."""
    contagem = turmas_por_etapa(matriz, unidade)
    pendentes = pedidos_turma_pendentes(matriz, unidade)
    desup = usuario is not None and (usuario.is_superuser or getattr(usuario, 'perfil', '') == 'DESUP')
    itens = []
    for etapa in etapas_da_matriz(matriz):
        qtd = contagem.get(etapa, 0)
        itens.append({
            'etapa': etapa,
            'turmas': qtd,
            'pendente': etapa in pendentes,
            'requer_autorizacao': (
                not desup and qtd >= 1 and matriz.regras_modalidade.turma_extra_requer_desup
            ),
        })
    return itens


@transaction.atomic
def solicitar_abertura_turma(matriz, unidade, etapa, justificativa, usuario):
    """Registra o pedido de turma adicional no canal de Solicitações da DESUP."""
    from django.urls import reverse
    from apps.core.models import Notificacao, SolicitacaoProfessorExterno as Solicitacao

    justificativa = (justificativa or '').strip()
    if not justificativa:
        raise AlocacaoError('Explique à DESUP por que a nova turma é necessária.', status=400)
    if unidade is None or not matriz.unidades.filter(pk=unidade.pk).exists():
        raise AlocacaoError('A unidade não oferece esta matriz.', status=400)
    if etapa not in etapas_da_matriz(matriz):
        raise AlocacaoError('Etapa inexistente nesta matriz.', status=400)
    semestre = semestre_atual()
    if etapa in pedidos_turma_pendentes(matriz, unidade, semestre):
        raise AlocacaoError(
            f'Já existe um pedido de nova turma de {etapa} aguardando a DESUP.', status=400
        )
    existentes = turmas_por_etapa(matriz, unidade, semestre).get(etapa, 0)
    solicitacao = Solicitacao.objects.create(
        tipo=Solicitacao.TipoChoices.TURMA,
        unidade_solicitante=unidade,
        matriz=matriz,
        etapa=etapa,
        semestre=semestre,
        justificativa=justificativa,
        solicitado_por=usuario,
    )
    Notificacao.objects.create(
        destinatario=None,
        unidade_destino=None,
        unidade_origem=unidade,
        titulo=f'Pedido de nova turma - {unidade.sigla}',
        mensagem=(
            f'{unidade.sigla} pediu autorização para abrir mais uma turma de {etapa} '
            f'na matriz {matriz.nome} (já tem {existentes} turma(s) nesta etapa).\n\n'
            f'Justificativa: {justificativa}'
        ),
        url_acao=reverse('core:solicitacao_professor_list') + '?tipo=TURMA',
    )
    return solicitacao


def pendencias_alocacao(matriz, unidade, semestre=None):
    """Componentes oferecidos ainda pendentes (sem docente ou com carência) na unidade."""
    from django.db.models import Prefetch
    from apps.courses.models import MatrixComponent

    linhas_qs = AlocacaoTurmaDocente.objects.filter(
        alocacao_curricular__unidade=unidade,
        alocacao_curricular__semestre=semestre or semestre_atual(),
    )
    componentes = MatrixComponent.objects.filter(matriz=matriz).prefetch_related(
        Prefetch('alocacoes_turma_docente', queryset=linhas_qs, to_attr='linhas_carregadas')
    )
    return [c for c in componentes if componente_pendente(c, c.linhas_carregadas)]


def alocacao_concluida(matriz, unidade, semestre=None):
    """A grade de horários só pode ser montada com a alocação da matriz concluída.

    Concluída = todo componente oferecido tem docente em todas as turmas; nas matrizes
    de professor único por turma (Ed. Infantil, Anos Iniciais...), ao menos uma turma.
    """
    from apps.courses.models import ClassGroup, MatrixComponent

    if unidade is None:
        return False
    if not MatrixComponent.objects.filter(matriz=matriz).exists():
        return False
    if pendencias_alocacao(matriz, unidade, semestre):
        return False
    if matriz.turma_unica:
        return ClassGroup.objects.filter(
            matriz_curricular=matriz, unidade=unidade,
            ano_semestre=semestre or semestre_atual(),
        ).exists()
    return True


@transaction.atomic
def solicitar_turma_componente(componente, unidade, justificativa, usuario):
    """Pede à DESUP mais uma turma de um componente (ensino superior, anos finais…)."""
    from django.urls import reverse
    from apps.core.models import Notificacao, SolicitacaoProfessorExterno as Solicitacao

    justificativa = (justificativa or '').strip()
    if not justificativa:
        raise AlocacaoError('Explique à DESUP por que a nova turma é necessária.', status=400)
    if unidade is None or not componente.matriz.unidades.filter(pk=unidade.pk).exists():
        raise AlocacaoError('A unidade não oferece esta matriz.', status=400)
    if not componente.regras_modalidade.turma_extra_requer_desup:
        raise AlocacaoError(
            'No ensino superior a nova turma não precisa da DESUP: use "Adicionar turma".',
            status=400,
        )
    semestre = semestre_atual()
    if componente.pk in componentes_com_pedido_pendente(unidade, [componente.pk], semestre):
        raise AlocacaoError(
            f'Já existe um pedido de nova turma de {componente.nome_disciplina} aguardando a DESUP.',
            status=400,
        )
    alocacao = buscar_alocacao_curricular(componente, unidade)
    existentes = _linhas(componente, alocacao).count() if alocacao is not None else 0
    pedida = max(existentes, 1) + 1
    if pedida > MAX_TURMAS:
        raise AlocacaoError(f'O limite é de {MAX_TURMAS} turmas por componente.', status=400)
    solicitacao = Solicitacao.objects.create(
        tipo=Solicitacao.TipoChoices.TURMA,
        unidade_solicitante=unidade,
        matriz=componente.matriz,
        componente=componente,
        etapa=str(componente.periodo or ''),
        quantidade_turmas=pedida,
        semestre=semestre,
        justificativa=justificativa,
        solicitado_por=usuario,
    )
    Notificacao.objects.create(
        destinatario=None,
        unidade_destino=None,
        unidade_origem=unidade,
        titulo=f'Pedido de nova turma - {unidade.sigla}',
        mensagem=(
            f'{unidade.sigla} pediu autorização para abrir a {pedida}ª turma de '
            f'{componente.nome_disciplina} na matriz {componente.matriz.nome}.\n\n'
            f'Justificativa: {justificativa}'
        ),
        url_acao=reverse('core:solicitacao_professor_list') + '?tipo=TURMA',
    )
    return solicitacao


def aprovar_abertura_turma(solicitacao, usuario):
    """Abre a turma autorizada pela DESUP; devolve o texto do que foi aberto.

    CAP (etapa): cria a turma com os componentes da etapa. Componente: acrescenta
    as linhas (turmas) que faltam, sem professor, para a unidade alocar o docente.
    """
    unidade = solicitacao.unidade_solicitante
    if solicitacao.componente_id:
        componente = solicitacao.componente
        alocacao = obter_alocacao_curricular(componente, unidade)
        atual = _linhas(componente, alocacao).count()
        alvo = max(solicitacao.quantidade_turmas or atual + 1, atual)
        for _ in range(alvo - atual):
            definir_escolha(componente, unidade, SEM_PROFESSOR, NOVA_LINHA)
        definir_quantidade_turmas(componente, unidade, alvo)
        return f'{componente.nome_disciplina}: {alvo} turma(s), a nova sem professor'
    turma, _msg = criar_turma_cap(
        solicitacao.matriz, unidade, solicitacao.etapa, usuario=usuario
    )
    return turma.identificador
