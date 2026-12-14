"""Camada de dados do planejamento de horários: lê matriz/componentes/docentes/tempos
já cadastrados, monta o conjunto de dados que a tela usa (uma única fonte para todos os
modos de visualização) e grava/finaliza a grade. As regras de conflito ficam em `regras`.
"""
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import regras
from .models import DIAS_SEMANA, TURNOS, HorarioAula, PlanejamentoHorario, TempoAula

TURNO_PADRAO = 'M'  # mesmo fallback de matrizes legadas sem turno usado na alocação
NOME_TURNO = dict(TURNOS)
NOMES_DIAS = {
    2: ('2ª feira', 'Seg'), 3: ('3ª feira', 'Ter'), 4: ('4ª feira', 'Qua'),
    5: ('5ª feira', 'Qui'), 6: ('6ª feira', 'Sex'), 7: ('Sábado', 'Sáb'),
}
DIAS_VALIDOS = [d for d, _ in DIAS_SEMANA]


class PlanejamentoError(Exception):
    def __init__(self, mensagem, status=400):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status = status


# ----------------------------------------------------------------- utilidades
def _minutos(hora):
    return hora.hour * 60 + hora.minute


def semestre_atual():
    from apps.allocations.services import semestre_atual as _semestre

    return _semestre()


def tempos_do_turno(unidade, turno):
    """Tempos do turno: os da unidade, se ela configurou; senão os padrão (unidade nula)."""
    base = TempoAula.objects.filter(turno=turno)
    proprios = list(base.filter(unidade=unidade).order_by('numero')) if unidade else []
    return proprios or list(base.filter(unidade__isnull=True).order_by('numero'))


def tempos_previstos(componente):
    """Tempos semanais do componente (HA semanal arredondada; CAP = tempos/semana)."""
    return int(Decimal(str(componente.ha_semanal)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def chave_plano(periodo, turma_id, rotulo):
    return f"{periodo}|{turma_id or ''}|{rotulo or ''}"


def _tempo_dict(t):
    return {
        'id': t.id, 'numero': t.numero, 'inicio': f'{t.inicio:%H:%M}', 'fim': f'{t.fim:%H:%M}',
        'ini': _minutos(t.inicio), 'fimm': _minutos(t.fim), 'turno': t.turno,
    }


def _ordem_periodo(valor):
    digitos = ''.join(c for c in str(valor) if c.isdigit())[:2]
    return (int(digitos) if digitos else 99, str(valor))


def visual_da_matriz(matriz):
    """Eixo (Ed. Infantil, Anos Iniciais...), cor e ícone da matriz — iguais aos da alocação."""
    from apps.courses import niveis

    return niveis.visual_eixo(matriz.curso.modalidade if matriz.curso_id else None)


def eixo_da_matriz(matriz):
    visual = visual_da_matriz(matriz)
    return visual['codigo'], visual['nome']


# Grade alternativa: a "Turma 2" (3, 4...) de um período cujos componentes têm mais
# de uma turma. A grade principal (rótulo vazio) é a turma 1.
_ROTULO_ALTERNATIVA = re.compile(r'^Turma (\d+)$')


def numero_da_grade(turma_id, rotulo):
    """1 = grade principal; N >= 2 = grade alternativa da turma N (fora do CAP com turma)."""
    if turma_id:
        return 1
    casamento = _ROTULO_ALTERNATIVA.match(rotulo or '')
    return int(casamento.group(1)) if casamento else 1


def rotulo_alternativa(numero):
    return f'Turma {numero}'


def grade_liberada(matriz, unidade, semestre=None):
    """A grade de horários só é montada com a alocação da matriz concluída."""
    from apps.allocations.services import alocacao_concluida

    return alocacao_concluida(matriz, unidade, semestre)


# ------------------------------------------------------- carga de dados da matriz
class CargaMatriz:
    """Lê uma vez tudo o que as grades de uma matriz precisam (sem N+1)."""

    def __init__(self, matriz, unidade, semestre=None):
        from apps.courses.models import MatrixComponent

        self.matriz = matriz
        self.unidade = unidade
        self.semestre = semestre or semestre_atual()
        self.turno = matriz.turno or TURNO_PADRAO
        self.tempos = tempos_do_turno(unidade, self.turno)
        self.tempo_por_id = {t.id: t for t in self.tempos}

        comps = (
            MatrixComponent.objects.filter(matriz=matriz)
            .exclude(status=MatrixComponent.StatusChoices.NAO_OFERECIDA)
            .select_related('componente_curricular', 'matriz', 'matriz__curso')
            .order_by('periodo', 'pk')
        )
        self.comps_por_periodo = defaultdict(list)
        for c in comps:
            if c.periodo:
                self.comps_por_periodo[c.periodo].append(c)
        self.periodos = sorted(self.comps_por_periodo, key=_ordem_periodo)

        self.docentes_linhas = self._linhas_docentes()
        self.linhas_por_comp = self._linhas_por_componente()
        self.disponibilidade = disponibilidade_de(
            {pid for linhas in self.docentes_linhas.values() for (_, pid, _) in linhas}
        )

    def _linhas_docentes(self):
        from apps.allocations.models import AlocacaoTurmaDocente

        ids = [c.id for lista in self.comps_por_periodo.values() for c in lista]
        linhas = defaultdict(list)  # comp_id -> [(turma_id, docente_id, nome)]
        qs = (
            AlocacaoTurmaDocente.objects.filter(
                alocacao_curricular__unidade=self.unidade,
                alocacao_curricular__semestre=self.semestre,
                componente_matriz_id__in=ids,
                docente__isnull=False,
            )
            .select_related('docente')
            .order_by('pk')
        )
        for linha in qs:
            linhas[linha.componente_matriz_id].append(
                (linha.turma_id, linha.docente_id, linha.docente.nome)
            )
        return linhas

    def _linhas_por_componente(self):
        """Todas as linhas (turmas) de cada componente, na ordem: inclui carência."""
        from apps.allocations.models import AlocacaoTurmaDocente

        ids = [c.id for lista in self.comps_por_periodo.values() for c in lista]
        linhas = defaultdict(list)  # comp_id -> [(docente_id, nome, turno)]
        if self.matriz.turma_unica:
            return linhas
        qs = (
            AlocacaoTurmaDocente.objects.filter(
                alocacao_curricular__unidade=self.unidade,
                alocacao_curricular__semestre=self.semestre,
                componente_matriz_id__in=ids,
            )
            .select_related('docente')
            .order_by('pk')
        )
        for linha in qs:
            linhas[linha.componente_matriz_id].append(
                (linha.docente_id, linha.docente.nome if linha.docente_id else '', linha.turno)
            )
        return linhas

    def turmas_do_periodo(self, periodo):
        """Maior número de turmas entre os componentes do período (1 = sem alternativa)."""
        return max(
            [len(self.linhas_por_comp.get(c.id, ())) for c in self.comps_por_periodo.get(periodo, ())] or [1]
        ) or 1

    def turmas_cap(self):
        from apps.allocations.services import turmas_cap_da_matriz

        return turmas_cap_da_matriz(self.matriz, self.unidade)

    def docentes_do_componente(self, componente_id, turma_id=None):
        vistos, lista = set(), []
        for t_id, pid, nome in self.docentes_linhas.get(componente_id, ()):
            if turma_id and t_id and t_id != turma_id:
                continue
            if pid not in vistos:
                vistos.add(pid)
                lista.append({'id': pid, 'nome': nome})
        return lista

    def componentes_da_grade(self, periodo, turma_id=None, rotulo=''):
        numero = numero_da_grade(turma_id, rotulo)
        itens = []
        for c in self.comps_por_periodo.get(periodo, ()):
            linhas = self.linhas_por_comp.get(c.id, ())
            if numero > 1 and len(linhas) < numero:
                continue  # grade alternativa: só os componentes que têm esta turma
            previstos = tempos_previstos(c)
            cc = c.componente_curricular
            obrigatorio = cc.obrigatoria if cc is not None else True
            if numero > 1:
                docente_id, nome, _turno = linhas[numero - 1]
                docentes = [{'id': docente_id, 'nome': nome}] if docente_id else []
            else:
                docentes = self.docentes_do_componente(c.id, turma_id)
            turno_linha = linhas[numero - 1][2] if len(linhas) >= numero else ''
            itens.append({
                'id': c.id, 'cc': c.componente_curricular_id, 'nome': c.nome_disciplina,
                'codigo': c.codigo, 'obrigatorio': obrigatorio,
                'tipo': 'Obrigatória' if obrigatorio else 'Optativa',
                'previstos': previstos, 'docentes': docentes,
                'tem_docente': bool(docentes),
                'regencia': bool(c.na_regencia) if self.matriz.turma_unica else False,
                'turmas': max(len(linhas), 1),
                'outro_turno': NOME_TURNO.get(turno_linha, '') if turno_linha and turno_linha != self.turno else '',
            })
        return itens

    def planos_derivados(self):
        """Grades que a matriz comporta: período × turma (CAP) ou período (turma única)."""
        turmas = defaultdict(list)
        for t in self.turmas_cap():
            turmas[t.etapa].append(t)
        saida = []
        for periodo in self.periodos:
            if turmas.get(periodo):
                for t in turmas[periodo]:
                    saida.append({'periodo': periodo, 'turma_id': t.id, 'rotulo': t.identificador})
            else:
                saida.append({'periodo': periodo, 'turma_id': None, 'rotulo': ''})
        return saida


def disponibilidade_de(docente_ids):
    """{docente: {(dia, turno)}} a partir de `professors.Availability` (sem linha = livre)."""
    from apps.professors.models import Availability

    saida = defaultdict(set)
    if not docente_ids:
        return {}
    for pid, dia, turno in Availability.objects.filter(professor_id__in=docente_ids).values_list(
        'professor_id', 'dia_semana', 'turno'
    ):
        saida[pid].add((dia, turno))
    return dict(saida)


# ------------------------------------------------------------------ aulas -> dicts
def _rotulo_turma(p):
    return p.turma_rotulo or ''


def aula_de_banco(ha):
    """Converte HorarioAula (com select_related) no formato de `regras`."""
    mc = ha.componente_matriz
    cc = mc.componente_curricular
    p = ha.planejamento
    t = ha.tempo
    return {
        'key': f'db{ha.pk}', 'plano': p.pk, 'componente': mc.pk, 'cc': mc.componente_curricular_id,
        'nome': mc.nome_disciplina, 'obrigatorio': cc.obrigatoria if cc is not None else True,
        'docente': ha.docente_id, 'docente_nome': ha.docente.nome if ha.docente_id else None,
        'dia': ha.dia, 'tempo': t.pk, 'turno': t.turno, 'ini': _minutos(t.inicio),
        'fim': _minutos(t.fim), 'sala': ha.sala or '', 'matriz': p.matriz.nome,
        'periodo': p.periodo, 'turma': _rotulo_turma(p),
    }


def aulas_externas(semestre, unidade, docente_ids, sala_ativa=True, excluir_plano=None):
    """Aulas de OUTRAS grades do período letivo que podem conflitar (mesmos docentes;
    mesmas salas dentro da unidade)."""
    filtro = Q(docente_id__in=list(docente_ids))
    if sala_ativa and unidade is not None:
        filtro |= Q(planejamento__unidade=unidade) & ~Q(sala='')
    qs = (
        HorarioAula.objects.filter(planejamento__ano_semestre=semestre).filter(filtro)
        .select_related(
            'tempo', 'docente', 'planejamento', 'planejamento__matriz',
            'componente_matriz', 'componente_matriz__componente_curricular',
        )
    )
    if excluir_plano is not None:
        qs = qs.exclude(planejamento_id=excluir_plano)
    return [aula_de_banco(ha) for ha in qs]


def aulas_do_cliente(carga, periodo, turma_id, itens, plano_id=None, rotulo=''):
    """Valida e converte o rascunho enviado pela tela. Ignora itens inválidos e repetidos."""
    info = {c['id']: c for c in carga.componentes_da_grade(periodo, turma_id, rotulo)}
    nomes_docentes = {
        d['id']: d['nome'] for c in info.values() for d in c['docentes']
    }
    vistos, aulas = set(), []
    for n, bruto in enumerate(itens or []):
        try:
            cid, dia, tid = int(bruto['c']), int(bruto['dia']), int(bruto['t'])
            did = int(bruto['d']) if bruto.get('d') not in (None, '', 0, '0') else None
        except (KeyError, TypeError, ValueError):
            continue
        tempo = carga.tempo_por_id.get(tid)
        if cid not in info or dia not in DIAS_VALIDOS or tempo is None:
            continue
        if did is not None and did not in nomes_docentes:
            did = None
        chave = (cid, did, dia, tid)
        if chave in vistos:
            continue
        vistos.add(chave)
        c = info[cid]
        aulas.append({
            'key': f'n{n}', 'plano': plano_id or 'novo', 'componente': cid, 'cc': c['cc'],
            'nome': c['nome'], 'obrigatorio': c['obrigatorio'], 'docente': did,
            'docente_nome': nomes_docentes.get(did), 'dia': dia, 'tempo': tid,
            'turno': tempo.turno, 'ini': _minutos(tempo.inicio), 'fim': _minutos(tempo.fim),
            'sala': (str(bruto.get('sala') or '')[:60]).strip(),
            'matriz': carga.matriz.nome, 'periodo': periodo, 'turma': rotulo,
        })
    return aulas, info


def _info_regras(info):
    return {
        cid: {'nome': c['nome'], 'previstos': c['previstos'], 'obrigatorio': c['obrigatorio'],
              'tem_docente': c['tem_docente']}
        for cid, c in info.items()
    }


def _contexto_validacao(carga, periodo, turma_id, rotulo, itens, plano):
    aulas, info = aulas_do_cliente(carga, periodo, turma_id, itens, plano.pk if plano else None, rotulo)
    docentes = {d['id'] for c in info.values() for d in c['docentes']} | {
        a['docente'] for a in aulas if a['docente']
    }
    outras = aulas_externas(
        carga.semestre, carga.unidade, docentes, excluir_plano=plano.pk if plano else None
    )
    return aulas, info, outras


def avaliar_grade(carga, periodo, turma_id, rotulo, itens, plano=None, final=False):
    aulas, info, outras = _contexto_validacao(carga, periodo, turma_id, rotulo, itens, plano)
    conflitos = regras.avaliar(
        aulas, outras, _info_regras(info), carga.disponibilidade, carga.turno, final=final
    )
    return conflitos, regras.resumo(aulas, _info_regras(info), conflitos)


def destinos_do_candidato(carga, periodo, turma_id, rotulo, itens, componente_id, docente_id, plano=None):
    aulas, info, outras = _contexto_validacao(carga, periodo, turma_id, rotulo, itens, plano)
    comp = info.get(int(componente_id))
    if comp is None:
        raise PlanejamentoError('Componente não pertence a esta grade.', 404)
    docente_id = int(docente_id) if docente_id not in (None, '', 0, '0') else None
    nomes = {d['id']: d['nome'] for d in comp['docentes']}
    candidato = {
        'plano': plano.pk if plano else 'novo', 'componente': comp['id'], 'cc': comp['cc'],
        'nome': comp['nome'], 'obrigatorio': comp['obrigatorio'],
        'docente': docente_id if docente_id in nomes else None,
        'docente_nome': nomes.get(docente_id), 'sala': '', 'matriz': carga.matriz.nome,
        'periodo': periodo, 'turma': rotulo,
    }
    tempos = [{'id': t.id, 'turno': t.turno, 'ini': _minutos(t.inicio), 'fim': _minutos(t.fim)}
              for t in carga.tempos]
    return regras.classificar_destinos(
        aulas, outras, _info_regras(info), carga.disponibilidade, carga.turno,
        candidato, tempos, DIAS_VALIDOS,
    )


# ----------------------------------------------------------------- persistência
def obter_plano(carga, periodo, turma_id, rotulo):
    return PlanejamentoHorario.objects.filter(
        unidade=carga.unidade, matriz=carga.matriz, periodo=periodo, turma_id=turma_id or None,
        turma_rotulo=rotulo or '', ano_semestre=carga.semestre,
    ).first()


def _validar_identidade(carga, periodo, turma_id, rotulo):
    if periodo not in carga.periodos:
        raise PlanejamentoError('Período inexistente nesta matriz.', 404)
    if turma_id:
        turma = next((t for t in carga.turmas_cap() if t.id == turma_id and t.etapa == periodo), None)
        if turma is None:
            raise PlanejamentoError('Turma inexistente neste período.', 404)
        rotulo = turma.identificador
    numero = numero_da_grade(turma_id, rotulo)
    if numero > 1 and numero > carga.turmas_do_periodo(periodo):
        raise PlanejamentoError('Nenhum componente deste período tem esta turma.', 404)
    return (rotulo or '')[:80]


def proxima_alternativa(carga, periodo, existentes=None):
    """Número da próxima grade alternativa do período, ou None quando não cabe outra."""
    if carga.matriz.turma_unica:
        return None
    if existentes is None:
        existentes = set(
            PlanejamentoHorario.objects.filter(
                unidade=carga.unidade, matriz=carga.matriz, periodo=periodo,
                ano_semestre=carga.semestre, turma__isnull=True,
            ).values_list('turma_rotulo', flat=True)
        )
    for numero in range(2, carga.turmas_do_periodo(periodo) + 1):
        if rotulo_alternativa(numero) not in existentes:
            return numero
    return None


@transaction.atomic
def criar_grade_alternativa(carga, periodo, usuario=None):
    """Cria a grade da turma 2 (3, 4...) do período: componentes com mais de uma turma."""
    if periodo not in carga.periodos:
        raise PlanejamentoError('Período inexistente nesta matriz.', 404)
    numero = proxima_alternativa(carga, periodo)
    if numero is None:
        raise PlanejamentoError('Nenhum componente deste período tem outra turma.', 409)
    return PlanejamentoHorario.objects.create(
        unidade=carga.unidade, matriz=carga.matriz, periodo=periodo,
        turma_rotulo=rotulo_alternativa(numero), turno=carga.turno,
        ano_semestre=carga.semestre, atualizado_por=usuario,
    )


@transaction.atomic
def excluir_grade_alternativa(carga, periodo, rotulo):
    plano = obter_plano(carga, periodo, None, rotulo)
    if plano is None or numero_da_grade(None, rotulo) < 2:
        raise PlanejamentoError('Grade alternativa não encontrada.', 404)
    plano.delete()


@transaction.atomic
def salvar_rascunho(carga, periodo, turma_id, rotulo, itens, usuario=None):
    """Grava a grade como rascunho (substitui as aulas). Devolve (plano, conflitos, resumo)."""
    rotulo = _validar_identidade(carga, periodo, turma_id, rotulo)
    plano = obter_plano(carga, periodo, turma_id, rotulo)
    if plano is None:
        plano = PlanejamentoHorario.objects.create(
            unidade=carga.unidade, matriz=carga.matriz, periodo=periodo,
            turma_id=turma_id or None, turma_rotulo=rotulo, turno=carga.turno,
            ano_semestre=carga.semestre, atualizado_por=usuario,
        )
    aulas, info = aulas_do_cliente(carga, periodo, turma_id, itens, plano.pk, rotulo)
    plano.aulas.all().delete()
    HorarioAula.objects.bulk_create([
        HorarioAula(
            planejamento=plano, componente_matriz_id=a['componente'], docente_id=a['docente'],
            dia=a['dia'], tempo_id=a['tempo'], sala=a['sala'],
        )
        for a in aulas
    ])
    plano.status = PlanejamentoHorario.Status.RASCUNHO
    plano.finalizado_em = None
    plano.turno = carga.turno
    plano.atualizado_por = usuario
    plano.save(update_fields=['status', 'finalizado_em', 'turno', 'atualizado_por', 'atualizado_em'])
    conflitos, resumo = avaliar_grade(carga, periodo, turma_id, rotulo, itens, plano)
    return plano, conflitos, resumo


def finalizar(carga, periodo, turma_id, rotulo, itens, usuario=None):
    """Salva e finaliza; recusa se houver conflito impeditivo ou carga incompleta/excedida."""
    plano, conflitos, resumo = salvar_rascunho(carga, periodo, turma_id, rotulo, itens, usuario)
    conflitos, resumo = avaliar_grade(
        carga, periodo, turma_id, plano.turma_rotulo, itens, plano, final=True
    )
    bloqueios = [c for c in conflitos if c['nivel'] == regras.IMPEDITIVO]
    if bloqueios:
        raise PlanejamentoError(
            'Não é possível finalizar: ' + ' '.join(b['mensagem'] for b in bloqueios[:3])
            + (f' (+{len(bloqueios) - 3} pendência(s))' if len(bloqueios) > 3 else ''),
            409,
        )
    plano.status = PlanejamentoHorario.Status.FINALIZADO
    plano.finalizado_em = timezone.now()
    plano.save(update_fields=['status', 'finalizado_em', 'atualizado_em'])
    return plano, conflitos, resumo


def reabrir(plano, usuario=None):
    plano.status = PlanejamentoHorario.Status.RASCUNHO
    plano.finalizado_em = None
    plano.atualizado_por = usuario
    plano.save(update_fields=['status', 'finalizado_em', 'atualizado_por', 'atualizado_em'])
    return plano


# --------------------------------------------------- conjunto de dados da tela
def montar_dados(matriz, unidade, semestre=None):
    """Tudo o que os modos de visualização usam (única fonte de dados da tela)."""
    carga = CargaMatriz(matriz, unidade, semestre)
    visual = visual_da_matriz(matriz)
    eixo, eixo_nome = visual['codigo'], visual['nome']

    existentes = {
        chave_plano(p.periodo, p.turma_id, p.turma_rotulo): p
        for p in PlanejamentoHorario.objects.filter(
            unidade=unidade, matriz=matriz, ano_semestre=carga.semestre
        ).select_related('matriz')
    }
    descritores = {
        chave_plano(d['periodo'], d['turma_id'], d['rotulo']): d for d in carga.planos_derivados()
    }
    for chave, p in existentes.items():
        descritores.setdefault(
            chave, {'periodo': p.periodo, 'turma_id': p.turma_id, 'rotulo': p.turma_rotulo}
        )

    aulas_db = defaultdict(list)
    for ha in HorarioAula.objects.filter(
        planejamento__in=[p.pk for p in existentes.values()]
    ).select_related(
        'tempo', 'docente', 'planejamento', 'planejamento__matriz',
        'componente_matriz', 'componente_matriz__componente_curricular',
    ):
        aulas_db[ha.planejamento_id].append(ha)

    docentes_matriz = {
        pid for linhas in carga.docentes_linhas.values() for (_, pid, _) in linhas
    }
    docentes_matriz |= {ha.docente_id for lista in aulas_db.values() for ha in lista if ha.docente_id}
    externas_todas = aulas_externas(carga.semestre, unidade, docentes_matriz)
    ids_planos_matriz = {p.pk for p in existentes.values()}

    planos = []
    for chave, d in sorted(
        descritores.items(), key=lambda kv: (_ordem_periodo(kv[1]['periodo']), kv[1]['rotulo'])
    ):
        existente = existentes.get(chave)
        componentes = carga.componentes_da_grade(d['periodo'], d['turma_id'], d['rotulo'])
        info = {c['id']: c for c in componentes}
        aulas_regras = [aula_de_banco(ha) for ha in aulas_db.get(existente.pk, [])] if existente else []
        outras = [a for a in externas_todas if not existente or a['plano'] != existente.pk]
        itens = [
            {'c': a['componente'], 'd': a['docente'], 'dia': a['dia'], 't': a['tempo'], 'sala': a['sala']}
            for a in aulas_regras
        ]
        conflitos = regras.avaliar(
            aulas_regras, outras, _info_regras(info), carga.disponibilidade, carga.turno
        )
        resumo = regras.resumo(aulas_regras, _info_regras(info), conflitos)
        planos.append({
            'key': chave, 'periodo': d['periodo'], 'turma_id': d['turma_id'], 'rotulo': d['rotulo'],
            'turno': carga.turno, 'plano_id': existente.pk if existente else None,
            'status': existente.status if existente else 'NOVO',
            'atualizado_em': f'{timezone.localtime(existente.atualizado_em):%d/%m/%Y %H:%M}' if existente else '',
            'componentes': componentes, 'aulas': itens, 'resumo': resumo, 'conflitos': conflitos,
            'alternativa': numero_da_grade(d['turma_id'], d['rotulo']) > 1,
        })
    rotulos_existentes = defaultdict(set)
    for p in existentes.values():
        if not p.turma_id:
            rotulos_existentes[p.periodo].add(p.turma_rotulo)
    alternativas = {
        periodo: proxima_alternativa(carga, periodo, rotulos_existentes[periodo])
        for periodo in carga.periodos
    }

    # aulas de docentes em OUTRAS matrizes/grades (a tela cruza com as desta matriz)
    externas = [
        {'docente': a['docente'], 'dia': a['dia'], 'turno': a['turno'], 'ini': a['ini'], 'fim': a['fim'],
         'nome': a['nome'], 'matriz': a['matriz'], 'periodo': a['periodo'], 'turma': a['turma']}
        for a in externas_todas if a['plano'] not in ids_planos_matriz and a['docente']
    ]
    docentes = {}
    for pid in docentes_matriz:
        docentes[pid] = {'id': pid, 'nome': '', 'disp': sorted(carga.disponibilidade.get(pid, ()))}
    for linhas in carga.docentes_linhas.values():
        for (_, pid, nome) in linhas:
            docentes[pid]['nome'] = nome
    for lista in aulas_db.values():
        for ha in lista:
            if ha.docente_id and not docentes[ha.docente_id]['nome']:
                docentes[ha.docente_id]['nome'] = ha.docente.nome

    return {
        'matriz': {
            'id': matriz.pk, 'nome': matriz.nome, 'eixo': eixo, 'eixo_nome': eixo_nome,
            'eixo_cor': visual['cor'], 'eixo_fundo': visual['fundo'], 'eixo_icone': visual['icone'],
            'subeixo': visual['subeixo'],
            'curso': matriz.curso.nome if matriz.curso_id else '', 'turno': carga.turno,
            'turno_nome': NOME_TURNO.get(carga.turno, ''), 'periodo_letivo': carga.semestre,
            'rotulo_credito': matriz.rotulo_credito, 'turma_unica': matriz.turma_unica,
            'unidade': unidade.sigla,
        },
        'dias': [{'id': d, 'nome': NOMES_DIAS[d][0], 'curto': NOMES_DIAS[d][1]} for d in DIAS_VALIDOS],
        'tempos': [_tempo_dict(t) for t in carga.tempos],
        'planos': planos,
        'alternativas': alternativas,
        'docentes': list(docentes.values()),
        'externas': externas,
    }


def dados_grade_salva(plano, tempos=None, aulas=None):
    """Preserva os tempos usados na grade mesmo após uma troca do horário da unidade."""
    if tempos is None:
        tempos = tempos_do_turno(plano.unidade, plano.turno)
    if aulas is None:
        aulas = plano.aulas.select_related('tempo', 'docente', 'componente_matriz__componente_curricular')
    por_id = {tempo.pk: tempo for tempo in tempos}
    celulas = defaultdict(list)
    for ha in aulas:
        por_id[ha.tempo_id] = ha.tempo
        celulas[(ha.dia, ha.tempo_id)].append(
            (ha.componente_matriz.nome_disciplina, ha.docente.nome if ha.docente_id else '', ha.sala)
        )
    return sorted(por_id.values(), key=lambda t: (t.numero, t.inicio, t.pk)), celulas


def dataset_exportacao(plano):
    carga = CargaMatriz(plano.matriz, plano.unidade, plano.ano_semestre)
    return carga, *dados_grade_salva(plano)


# ----------------------------------------------- lista "Planejamento de horário"
def resumo_matrizes(unidade, semestre=None):
    """Cartões da tela inicial do Planejamento de horário, agrupados por eixo.

    Por matriz: quantas grades ela comporta (período × turma do CAP, ou uma por
    período), quantas já foram salvas/finalizadas e quantos tempos semanais foram
    distribuídos na grade. Poucas consultas, sem montar as grades inteiras.
    """
    from apps.allocations.views import GRUPOS_ENSINO
    from apps.courses import niveis
    from apps.courses.models import ClassGroup, CurriculumMatrix, MatrixComponent

    semestre = semestre or semestre_atual()
    matrizes = list(
        CurriculumMatrix.objects.filter(unidades=unidade, is_vigente=True)
        .select_related('curso').order_by('curso__nome', 'turno', 'nome').distinct()
    )
    if not matrizes:
        return []
    ids = [m.pk for m in matrizes]

    previsto_comp = {}                       # comp_id -> tempos/semana
    previsto_periodo = defaultdict(int)      # (matriz, periodo) -> tempos/semana
    periodos = defaultdict(set)
    for c in (
        MatrixComponent.objects.filter(matriz_id__in=ids)
        .exclude(status=MatrixComponent.StatusChoices.NAO_OFERECIDA)
        .select_related('matriz', 'matriz__curso')
    ):
        if not c.periodo:
            continue
        previsto_comp[c.pk] = tempos_previstos(c)
        previsto_periodo[(c.matriz_id, c.periodo)] += previsto_comp[c.pk]
        periodos[c.matriz_id].add(c.periodo)

    turmas = defaultdict(int)                # (matriz, etapa) -> nº de turmas do CAP
    for matriz_id, etapa in ClassGroup.objects.filter(
        matriz_curricular_id__in=ids, unidade=unidade, ano_semestre=semestre,
    ).values_list('matriz_curricular_id', 'etapa'):
        turmas[(matriz_id, etapa)] += 1

    planos = list(
        PlanejamentoHorario.objects.filter(unidade=unidade, ano_semestre=semestre, matriz_id__in=ids)
        .values_list('pk', 'matriz_id', 'status')
    )
    por_plano_comp = defaultdict(int)        # (plano, comp) -> tempos distintos na grade
    for plano_id, comp_id, _dia, _tempo in HorarioAula.objects.filter(
        planejamento_id__in=[p[0] for p in planos]
    ).values_list('planejamento_id', 'componente_matriz_id', 'dia', 'tempo_id').distinct():
        por_plano_comp[(plano_id, comp_id)] += 1
    distribuidos = defaultdict(int)
    for (plano_id, comp_id), n in por_plano_comp.items():
        distribuidos[plano_id] += min(n, previsto_comp.get(comp_id, n))
    status_planos = defaultdict(lambda: {'FINALIZADO': 0, 'RASCUNHO': 0, 'dist': 0})
    for plano_id, matriz_id, status in planos:
        st = status_planos[matriz_id]
        st[status] = st.get(status, 0) + 1
        st['dist'] += distribuidos.get(plano_id, 0)

    nomes_grupo = dict(GRUPOS_ENSINO)
    ordem_grupo = [codigo for codigo, _ in GRUPOS_ENSINO]
    por_grupo = defaultdict(list)
    for m in matrizes:
        grades = previstos = 0
        for periodo in periodos.get(m.pk, ()):
            n = turmas.get((m.pk, periodo), 0) or 1
            grades += n
            previstos += previsto_periodo[(m.pk, periodo)] * n
        st = status_planos.get(m.pk, {'FINALIZADO': 0, 'RASCUNHO': 0, 'dist': 0})
        finalizadas, rascunhos = st['FINALIZADO'], st['RASCUNHO']
        dist = min(st['dist'], previstos) if previstos else st['dist']
        percentual = round(100 * dist / previstos) if previstos else 0
        if grades and finalizadas >= grades:
            situacao = 'concluida'
        elif finalizadas or rascunhos or dist:
            situacao = 'andamento'
        else:
            situacao = 'nao_iniciada'
        visual = visual_da_matriz(m)
        eixo = visual['codigo']
        por_grupo[eixo].append({
            'matriz': m,
            'subeixo': visual['subeixo'],
            'liberada': grade_liberada(m, unidade, semestre),
            'nome': m.nome or (f'Matriz - {m.curso.sigla}' if m.curso_id else 'Matriz'),
            'modalidade_nome': m.regras_modalidade.nome,
            'turno': m.turno or TURNO_PADRAO,
            'turno_nome': NOME_TURNO.get(m.turno or TURNO_PADRAO, ''),
            'grades': grades,
            'finalizadas': finalizadas,
            'rascunhos': rascunhos,
            'nao_iniciadas': max(grades - finalizadas - rascunhos, 0),
            'previstos': previstos,
            'distribuidos': dist,
            'percentual': min(percentual, 100),
            'situacao': situacao,
        })
    codigos = [c for c in ordem_grupo if c in por_grupo] + sorted(set(por_grupo) - set(ordem_grupo))
    return [
        {
            'codigo': c, 'nome': nomes_grupo.get(c, c), 'cards': por_grupo[c],
            'cor': niveis.cores_eixo(c)[0], 'fundo': niveis.cores_eixo(c)[1], 'icone': niveis.icone_eixo(c),
        }
        for c in codigos
    ]
