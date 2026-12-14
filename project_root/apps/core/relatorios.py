"""Dados dos relatórios institucionais. Excel e PDF recebem o mesmo recorte."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import Prefetch, Q
from django.utils import timezone

from apps.allocations.models import AlocacaoTurmaDocente, Carencia
from apps.allocations.services import semestre_atual
from apps.extra_curricular.models import PendenciaExtra
from apps.horarios.models import HorarioAula, PlanejamentoHorario, TempoAula
from apps.horarios.services import dados_grade_salva
from apps.professors.models import Professor
from apps.professors.services import anotar_regencia_cap, detalhar_alocacoes_professores
from .models import AtividadeEstagioSupervisao, ExcecaoCargaUnidade, OcupacaoEquipeDiretiva, SolicitacaoProfessorExterno


BLOCOS = {
    'rat': ('RAT', 'Autorizações aprovadas, horas e vigência.', 'ph-file-text'),
    'carga': ('Carga horária de professores', 'Horas na rede e atividades detalhadas por unidade.', 'ph-chalkboard-teacher'),
    'calendario': ('Calendário das unidades', 'Grades semanais finalizadas por curso e turma.', 'ph-calendar-blank'),
    'pendencias': ('Pendências', 'Falta de carga, excesso, equipe diretiva em sala e carência.', 'ph-warning-circle'),
}
TIPOS_PENDENCIA = ('Falta de carga', 'Excesso de carga', 'Equipe diretiva em sala', 'Carência')
META_INDISPONIVEL = 'Meta do período indisponível'


def estilo_situacao_carga(situacao):
    if str(situacao).startswith('Excesso de '):
        return {'texto': '991B1B', 'fundo': 'FEE2E2', 'borda': 'FECACA'}
    if str(situacao).startswith('Falta de '):
        return {'texto': '92400E', 'fundo': 'FEF3C7', 'borda': 'FDE68A'}
    if situacao == 'Carga completa':
        return {'texto': '166534', 'fundo': 'DCFCE7', 'borda': 'BBF7D0'}
    return {'texto': '475569', 'fundo': 'F1F5F9', 'borda': 'CBD5E1'}


@dataclass(frozen=True)
class Tabela:
    bloco: str
    titulo: str
    colunas: tuple
    larguras: tuple
    vazio: str

    @property
    def largura_total(self):
        return sum(self.larguras)


TABELAS = {
    'rat': Tabela('rat', 'RAT', ('Professor', 'Tipo de RAT', 'Horas autorizadas', 'Início', 'Fim'),
                  (29, 22, 15, 14, 14), 'Nenhum RAT aprovado com vigência no semestre.'),
    'carga': Tabela('carga', 'Carga por professor', ('Professor', 'Meta (h)', 'Total na rede (h)', 'Seleção (h)', 'Unidade (h)', 'Situação'),
                    (30, 13, 13, 13, 13, 26), 'Nenhum professor identificado no período.'),
    'atividades': Tabela('carga', 'Atividades', ('Professor', 'Atividade', 'Turma', 'Turno', 'CH (h)', 'Computada (h)', 'Situação'),
                         (32, 44, 15, 13, 12, 17, 23), 'Nenhuma atividade registrada no semestre.'),
    'indicadores': Tabela('pendencias', 'Resumo de pendências', (*TIPOS_PENDENCIA, 'Sem meta comprovada'),
                          (18, 18, 24, 16, 23), ''),
    'pendencias': Tabela('pendencias', 'Pendências', ('Tipo', 'Professor / componente', 'Detalhe', 'Diferença (h)'),
                         (23, 32, 46, 18), 'Nenhuma ocorrência identificada nos dados disponíveis.'),
}


@dataclass
class UnidadeRelatorio:
    unidade: object
    linhas: dict = field(default_factory=lambda: defaultdict(list))
    grades: list = field(default_factory=list)
    sem_meta: int = 0


@dataclass
class Relatorio:
    semestre: str
    emissao: date
    referencia: date
    blocos: tuple
    unidades: list

    def tabelas(self):
        return [(k, t) for k, t in TABELAS.items() if t.bloco in self.blocos]


def _professores_por_unidade(ids, semestre, atual, referencia, rats):
    """Para períodos encerrados, exige um vínculo documentado no próprio período."""
    pares = defaultdict(set)
    if atual:
        vinculados = Professor.objects.filter(status=Professor.StatusChoices.ATIVO).filter(
            Q(unidade_principal_id__in=ids) | Q(unidades__in=ids)
        ).values_list('pk', 'unidade_principal_id', 'unidades__pk')
        for pid, principal, adicional in vinculados:
            pares[pid].update(ids.intersection((principal, adicional)))

    alocacoes = AlocacaoTurmaDocente.objects.filter(
        alocacao_curricular__semestre=semestre, alocacao_curricular__unidade_id__in=ids, docente__isnull=False,
    )
    if atual:
        alocacoes = alocacoes.filter(componente_matriz__matriz__is_vigente=True)
    cessoes = SolicitacaoProfessorExterno.objects.filter(
        tipo='CESSAO', status='APROVADA', unidade_solicitante_id__in=ids, professor__isnull=False,
    )
    if not atual:
        cessoes = cessoes.filter(semestre=semestre)
    fontes = [
        alocacoes.values_list('docente_id', 'alocacao_curricular__unidade_id'),
        PendenciaExtra.objects.filter(unidade_id__in=ids, semestre=semestre).exclude(status='RASCUNHO').values_list('professor_id', 'unidade_id'),
        AtividadeEstagioSupervisao.objects.filter(unidade_id__in=ids, semestre=semestre).values_list('professor_id', 'unidade_id'),
        OcupacaoEquipeDiretiva.objects.filter(OcupacaoEquipeDiretiva.filtro_vigente(referencia), unidade_id__in=ids).values_list('professor_id', 'unidade_id'),
        cessoes.values_list('professor_id', 'unidade_solicitante_id'),
        ((r.professor_id, r.unidade_id) for r in rats),
    ]
    for fonte in fontes:
        for pid, uid in fonte:
            pares[pid].add(uid)
    return pares


def _meta(prof, referencia, atual):
    if atual:
        return Decimal(str(0 if prof.readaptado_vigente else prof.meta_horas_base_sala))
    for periodo in prof.readaptacoes.all():
        pausa = timezone.localdate(periodo.pausado_em) if periodo.pausado_em else None
        if periodo.data_inicio <= referencia and (not periodo.data_fim or referencia <= periodo.data_fim) and (not pausa or referencia < pausa):
            return Decimal(0)
    externos = [r.horas_adicionais for r in prof.excecoes_carga.all()
                if r.ingresso_externo and r.status == 'APROVADA' and r.data_inicio <= referencia
                and (not r.data_fim or referencia <= r.data_fim)]
    return sum(externos) if externos else None


def _consolidar_atividades(prof, selecionadas):
    # Uma disciplina compartilhada pode aparecer em várias turmas/unidades.
    # A primeira unidade selecionada com a oferta recebe o crédito da seleção.
    atividades = sorted(prof.detalhe_alocacao, key=lambda a: a['unidade_id'] not in selecionadas)
    credito_compartilhado = {}
    for item in prof.detalhe_alocacao:
        if item.get('compartilhado') is not None:
            credito_compartilhado.setdefault(item['compartilhado'], item['computada'])
    total = Decimal(0)
    subtotais = defaultdict(Decimal)
    detalhes = defaultdict(list)
    compartilhadas = set()
    for atividade in atividades:
        uid = atividade['unidade_id']
        horas = Decimal(str(atividade['computada'] or 0))
        situacao = atividade['situacao']
        chave = atividade.get('compartilhado')
        if chave is not None:
            horas = Decimal(str(credito_compartilhado[chave]))
            if chave in compartilhadas:
                horas = Decimal(0)
                situacao = 'Compartilhada · já computada'
            compartilhadas.add(chave)
        total += horas
        subtotais[uid] += horas
        if uid in selecionadas:
            turno = next((nome for campo, nome in (('manha', 'Manhã'), ('tarde', 'Tarde'), ('noite', 'Noite'))
                          if atividade[campo] is not None), atividade.get('turno', ''))
            detalhes[uid].append((prof.nome, atividade['atividade'], atividade['turma'], turno,
                                  atividade['ch'], horas, situacao))
    return total, subtotais, detalhes


def _cargas_e_pendencias(escopo, semestre, atual, referencia, rats, blocos):
    ids = set(escopo)
    vinculos = _professores_por_unidade(ids, semestre, atual, referencia, rats)
    professores = Professor.objects.filter(pk__in=vinculos).select_related('tipo_contrato').prefetch_related(
        'readaptacoes', 'excecoes_carga',
    ).order_by('rh_nome', 'pk')
    professores = anotar_regencia_cap(professores) if atual else list(professores)
    detalhar_alocacoes_professores(professores, semestre=semestre, referencia=referencia, por_unidade=True)
    for prof in professores:
        total, subtotais, atividades = _consolidar_atividades(prof, ids)
        meta = _meta(prof, referencia, atual)
        diferenca = total - meta if meta is not None else None
        pendencia = None
        if meta is None:
            situacao = META_INDISPONIVEL
        elif not meta:
            situacao = 'Sem meta de sala'
        elif diferenca:
            pendencia = 'Falta de carga' if diferenca < 0 else 'Excesso de carga'
            horas = f'{abs(diferenca):.2f}'.replace('.', ',')
            situacao = f'Falta de {horas} h' if diferenca < 0 else f'Excesso de {horas} h'
        else:
            situacao = 'Carga completa'
        subtotal_selecao = sum(subtotais[uid] for uid in ids)
        cargos = [a for a in prof.detalhe_alocacao if a['grupo'] == 'diretiva']
        for uid in vinculos[prof.pk]:
            grupo = escopo[uid]
            grupo.sem_meta += meta is None
            linhas = grupo.linhas
            if 'carga' in blocos:
                linhas['carga'].append((prof.nome, meta, total, subtotal_selecao, subtotais[uid], situacao))
                linhas['atividades'].extend(atividades[uid])
            if 'pendencias' in blocos:
                if pendencia:
                    linhas['pendencias'].append((pendencia, prof.nome, 'Saldo da carga semanal na rede', abs(diferenca)))
                if cargos and any(a['unidade_id'] == uid and a['grupo'] == 'curricular' for a in prof.detalhe_alocacao):
                    linhas['pendencias'].append(('Equipe diretiva em sala', prof.nome,
                                                ', '.join(sorted({c['cargo'] for c in cargos})), None))
    if 'pendencias' in blocos:
        _carencias(escopo, semestre)
        for unidade in escopo.values():
            tipos = [row[0] for row in unidade.linhas['pendencias']]
            unidade.linhas['indicadores'].append((*[tipos.count(t) for t in TIPOS_PENDENCIA], unidade.sem_meta))


def _carencias(escopo, semestre):
    prefixo = 'alocacao_turma_docente'
    registros = Carencia.objects.filter(
        alocacao_turma_docente__alocacao_curricular__semestre=semestre,
        alocacao_turma_docente__alocacao_curricular__unidade_id__in=escopo,
        alocacao_turma_docente__docente__isnull=True,
    ).exclude(status=Carencia.StatusChoices.RESOLVIDA).select_related(
        f'{prefixo}__alocacao_curricular__curso__curso', f'{prefixo}__turma',
        f'{prefixo}__componente_matriz__componente_curricular',
    ).order_by('pk')
    for registro in registros:
        linha = registro.alocacao_turma_docente
        oferta = linha.alocacao_curricular
        turma = linha.turma.identificador if linha.turma_id else linha.componente_matriz.periodo
        detalhe = ' · '.join(filter(None, (oferta.curso.sigla, turma, linha.get_turno_display() or oferta.get_turno_display(), registro.get_status_display())))
        escopo[oferta.unidade_id].linhas['pendencias'].append(('Carência', linha.componente_matriz.nome_disciplina, detalhe, None))


def _grades(escopo, semestre):
    aulas = HorarioAula.objects.select_related('tempo', 'docente', 'componente_matriz__componente_curricular')
    planos = PlanejamentoHorario.objects.filter(
        unidade_id__in=escopo, ano_semestre=semestre, status=PlanejamentoHorario.Status.FINALIZADO,
    ).select_related('unidade', 'matriz__curso', 'turma').prefetch_related(
        Prefetch('aulas', queryset=aulas, to_attr='aulas_salvas'),
    ).order_by('matriz__curso__nome', 'periodo', 'turma_rotulo', 'turno', 'pk')
    tempos = defaultdict(list)
    for tempo in TempoAula.objects.filter(Q(unidade_id__in=escopo) | Q(unidade_id__isnull=True)).order_by('numero'):
        tempos[tempo.unidade_id, tempo.turno].append(tempo)
    for plano in planos:
        turno = tempos[plano.unidade_id, plano.turno] or tempos[None, plano.turno]
        dados = dados_grade_salva(plano, turno, plano.aulas_salvas)
        escopo[plano.unidade_id].grades.append((plano, dados))


def montar_relatorio(unidades, semestre, blocos):
    hoje = timezone.localdate()
    ano, metade = map(int, semestre.split('.'))
    inicio, fim = ((date(ano, 1, 1), date(ano, 6, 30)) if metade == 1
                   else (date(ano, 7, 1), date(ano, 12, 31)))
    referencia = min(hoje, fim)
    escopo = {u.pk: UnidadeRelatorio(u) for u in unidades}
    blocos = tuple(b for b in BLOCOS if b in blocos)
    if set(blocos) & {'rat', 'carga', 'pendencias'}:
        rats = list(ExcecaoCargaUnidade.objects.filter(
            unidade_id__in=escopo, professor__isnull=False, status='APROVADA', data_inicio__lte=fim,
        ).filter(Q(data_fim__isnull=True) | Q(data_fim__gte=inicio)).select_related('professor').order_by('professor__rh_nome', 'data_inicio', 'pk'))
        if 'rat' in blocos:
            for rat in rats:
                escopo[rat.unidade_id].linhas['rat'].append((
                    rat.professor.nome, 'Ingresso externo' if rat.ingresso_externo else 'Comum',
                    rat.horas_adicionais, rat.data_inicio, rat.data_fim or 'Sem data final',
                ))
        if 'carga' in blocos or 'pendencias' in blocos:
            _cargas_e_pendencias(escopo, semestre, semestre == semestre_atual(), referencia, rats, blocos)
    if 'calendario' in blocos:
        _grades(escopo, semestre)
    return Relatorio(semestre, hoje, referencia, blocos, list(escopo.values()))
