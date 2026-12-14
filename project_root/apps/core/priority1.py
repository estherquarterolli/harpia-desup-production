"""Consultas consolidadas da Prioridade 1 para a visão institucional da DESUP."""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Prefetch, Q
from django.utils import timezone

from apps.allocations.models import AlocacaoTurmaDocente
from apps.courses.models import MatrixComponent
from apps.extra_curricular.models import PendenciaExtra, ParecerChoices
from apps.professors.models import Professor, filtro_vinculo_empregaticio, filtro_vinculos_empregaticios

from .models import (
    ExcecaoCargaUnidade,
    LimiteCargaUnidade,
    OcupacaoEquipeDiretiva,
    SolicitacaoProfessorExterno,
    Unidade,
)


def _decimal(value):
    return Decimal(str(value or 0))


def _carga_extracurricular_aprovada(professor_ids, semestre):
    totais = defaultdict(Decimal)
    pendencias = (
        PendenciaExtra.objects.filter(
            professor_id__in=professor_ids,
            semestre=semestre,
            status__in=PendenciaExtra.STATUS_FINALIZADOS,
        )
        .prefetch_related("orientacoes_tcc", "atividades_extensao", "reducoes_ch", "licencas")
    )
    for pendencia in pendencias:
        for related_name in ("orientacoes_tcc", "atividades_extensao", "reducoes_ch", "licencas"):
            for item in getattr(pendencia, related_name).all():
                if item.parecer_desup == ParecerChoices.APROVADO:
                    totais[pendencia.professor_id] += _decimal(item.ch_aprovada)
    return totais


def _como_lista(valor):
    """Aceita um valor ou uma lista (filtros de múltipla escolha) e devolve lista de str."""
    if valor is None or valor == '':
        return []
    if isinstance(valor, (list, tuple, set)):
        return [str(v).strip() for v in valor if str(v).strip()]
    return [str(valor).strip()]


def obter_resumo_prioridade1(*, unidade_id=None, semestre=None, curso_id=None, turno=None, status=None, vinculo=None):
    """Retorna indicadores consolidados, com filtros aplicados no servidor.

    unidade_id, curso_id, turno, status e vinculo aceitam um valor ou uma lista
    (1 ou mais opções marcadas); lista vazia/None = sem filtro.
    """
    unidade_ids = [int(u) for u in _como_lista(unidade_id) if u.isdigit()]
    curso_ids = [int(c) for c in _como_lista(curso_id) if c.isdigit()]
    turnos = [t for t in _como_lista(turno) if t in {'M', 'T', 'N'}]
    status_componente = [s for s in _como_lista(status) if s in MatrixComponent.StatusChoices.values]
    vinculos = [v for v in _como_lista(vinculo) if v in dict(Professor.VinculoEmpregaticioChoices.choices)]
    hoje = timezone.localdate()
    semestre = semestre or f"{hoje.year}.{'1' if hoje.month <= 6 else '2'}"

    componentes = MatrixComponent.objects.filter(matriz__is_vigente=True).select_related(
        "matriz", "matriz__curso", "componente_curricular"
    ).prefetch_related(
        "matriz__unidades",
        Prefetch(
            "alocacoes_turma_docente",
            queryset=AlocacaoTurmaDocente.objects.filter(
                alocacao_curricular__semestre=semestre
            ).order_by("pk"),
            to_attr="linhas_semestre",
        ),
    )
    if unidade_ids:
        componentes = componentes.filter(matriz__unidades__id__in=unidade_ids)
    # O semestre filtra as linhas de alocação (Prefetch acima), não as matrizes: a matriz
    # vigente vale para o semestre corrente mesmo com `periodo_letivo` de cadastro diferente
    # (a tela de Alocação Curricular também não filtra por esse campo).
    if curso_ids:
        componentes = componentes.filter(matriz__curso_id__in=curso_ids)
    if turnos:
        componentes = componentes.filter(matriz__turno__in=turnos)
    if status_componente:
        componentes = componentes.filter(status__in=status_componente)
    componentes = list(componentes.distinct())

    cargas_professor = defaultdict(Decimal)
    cargas_unidade = defaultdict(Decimal)
    vistos_professor = set()
    vistos_unidade = set()
    professor_ids = set()
    componentes_sem_professor = 0
    detalhe_disciplinas = []

    for componente in componentes:
        docentes_ids = [linha.docente_id for linha in componente.linhas_semestre if linha.docente_id]
        if componente.status != MatrixComponent.StatusChoices.NAO_OFERECIDA and (
            not docentes_ids
            or any(not linha.docente_id for linha in componente.linhas_semestre)
        ):
            componentes_sem_professor += 1
            detalhe_disciplinas.append({
                "nome": componente.nome_disciplina,
                "codigo": componente.codigo,
                "curso": componente.matriz.curso.sigla if componente.matriz.curso_id else "",
                "turno": componente.matriz.get_turno_display() if componente.matriz.turno else "",
                "unidades": ", ".join(sorted(u.sigla for u in componente.matriz.unidades.all())),
                "turmas_sem_docente": sum(1 for linha in componente.linhas_semestre if not linha.docente_id) or (componente.quantidade_turmas or 1),
            })

        chave_base = (
            f"catalogo:{componente.componente_curricular_id}"
            if componente.compartilhado and componente.componente_curricular_id
            else f"linha:{componente.pk}"
        )
        for docente_id in docentes_ids:
            professor_ids.add(docente_id)
            chave_professor = (docente_id, chave_base)
            if chave_professor not in vistos_professor:
                vistos_professor.add(chave_professor)
                cargas_professor[docente_id] += _decimal(componente.ch_semanal)

            for unidade in componente.matriz.unidades.all():
                if unidade_ids and unidade.pk not in unidade_ids:
                    continue
                chave_unidade = (unidade.pk, docente_id, chave_base)
                if chave_unidade not in vistos_unidade:
                    vistos_unidade.add(chave_unidade)
                    cargas_unidade[unidade.pk] += _decimal(componente.ch_semanal)

    professores_escopo = Professor.objects.filter(status=Professor.StatusChoices.ATIVO)
    if unidade_ids:
        professores_escopo = professores_escopo.filter(
            Q(unidades__id__in=unidade_ids) | Q(unidade_principal_id__in=unidade_ids)
        ).distinct()
    if vinculos:
        professores_escopo = professores_escopo.filter(filtro_vinculos_empregaticios(vinculos))
    professores = list(
        professores_escopo.select_related("tipo_contrato").prefetch_related("unidades", "ocupacoes_diretivas", "readaptacoes", "excecoes_carga")
    )
    professores_escopo_ids = {professor.pk for professor in professores}
    professor_ids_filtrados = professor_ids & professores_escopo_ids if vinculos else professor_ids

    rat_aprovados_qs = (
        ExcecaoCargaUnidade.objects.filter(
            status=ExcecaoCargaUnidade.StatusChoices.APROVADA,
            professor__isnull=False,
        )
        .filter(Q(data_fim__isnull=True) | Q(data_fim__gte=hoje))
        .select_related("unidade", "professor", "professor__tipo_contrato")
        .prefetch_related("professor__unidades", "professor__ocupacoes_diretivas", "professor__readaptacoes", "professor__excecoes_carga")
        .order_by("professor__rh_nome", "-data_inicio")
    )
    if unidade_ids:
        rat_aprovados_qs = rat_aprovados_qs.filter(unidade_id__in=unidade_ids)
    if vinculos:
        rat_aprovados_qs = rat_aprovados_qs.filter(filtro_vinculos_empregaticios(vinculos, "professor__"))

    rat_por_professor = defaultdict(list)
    professores_rat_por_id = {}
    for rat in rat_aprovados_qs:
        rat_por_professor[rat.professor_id].append(rat)
        professores_rat_por_id.setdefault(rat.professor_id, rat.professor)

    extra = _carga_extracurricular_aprovada(professores_escopo_ids | set(rat_por_professor.keys()), semestre)
    no_limite = 0
    excedidos = 0
    com_sobra = 0
    detalhe_professores = {"sobra": [], "limite": [], "acima": []}
    for professor in professores:
        total = cargas_professor[professor.pk] + extra[professor.pk]
        meta = _decimal(professor.meta_horas_sala)
        rat_registros = [r for r in rat_por_professor.get(professor.pk, []) if r.data_inicio <= hoje]
        rat_horas = sum((_decimal(r.horas_adicionais) for r in rat_registros), Decimal("0"))
        rat_externo = any(r.ingresso_externo for r in rat_registros)
        grupo = None
        if meta and total > meta:
            excedidos += 1
            grupo = "acima"
        elif meta and total == meta:
            no_limite += 1
            grupo = "limite"
        elif meta and total < meta:
            com_sobra += 1
            grupo = "sobra"
        if grupo:
            detalhe_professores[grupo].append({
                "nome": professor.nome,
                "unidades": ", ".join(u.sigla for u in professor.unidades_exibicao),
                "horas_aula": cargas_professor[professor.pk],
                "horas_extra": extra[professor.pk],
                "carga": total,
                "meta": meta,
                "diferenca": abs(meta - total),
                "em_rat": bool(rat_registros),
                "rat_horas": rat_horas,
                "rat_externo": rat_externo,
            })

    detalhe_rat = []
    for pid, registros in rat_por_professor.items():
        prof = professores_rat_por_id[pid]
        total_prof = cargas_professor[pid] + extra[pid]
        meta_prof = _decimal(prof.meta_horas_sala)
        rat_horas = sum((_decimal(r.horas_adicionais) for r in registros), Decimal("0"))
        vigente_hoje = any(r.data_inicio <= hoje for r in registros)
        proximo_inicio = min((r.data_inicio for r in registros if r.data_inicio > hoje), default=None)
        detalhe_rat.append({
            "nome": prof.nome,
            "id_funcional": prof.id_funcional or "—",
            "unidades": ", ".join(u.sigla for u in prof.unidades_exibicao),
            "horas_aula": cargas_professor[pid],
            "horas_extra": extra[pid],
            "carga": total_prof,
            "meta": meta_prof,
            "rat_horas": rat_horas,
            "rat_externo": any(r.ingresso_externo for r in registros),
            "vigente_hoje": vigente_hoje,
            "proximo_inicio": proximo_inicio,
            "registros": [
                {
                    "unidade": r.unidade.sigla,
                    "horas": _decimal(r.horas_adicionais),
                    "ingresso_externo": r.ingresso_externo,
                    "data_inicio": r.data_inicio,
                    "data_fim": r.data_fim,
                    "vigente_hoje": r.data_inicio <= hoje,
                    "justificativa": r.justificativa,
                }
                for r in registros
            ],
        })
    detalhe_rat.sort(key=lambda i: i["nome"])
    # Maiores desvios primeiro.
    detalhe_professores["sobra"].sort(key=lambda i: i["diferenca"], reverse=True)
    detalhe_professores["acima"].sort(key=lambda i: i["diferenca"], reverse=True)
    detalhe_professores["limite"].sort(key=lambda i: i["nome"])
    detalhe_disciplinas.sort(key=lambda i: (i["curso"], i["nome"]))

    filtro_vigente = Q(data_inicio__lte=hoje) & (Q(data_fim__isnull=True) | Q(data_fim__gte=hoje))
    ocupacoes = OcupacaoEquipeDiretiva.objects.filter(OcupacaoEquipeDiretiva.filtro_vigente(hoje))
    if unidade_ids:
        ocupacoes = ocupacoes.filter(unidade_id__in=unidade_ids)
    if vinculos:
        ocupacoes = ocupacoes.filter(filtro_vinculos_empregaticios(vinculos, 'professor__'))

    ocupacoes_em_sala = list(
        ocupacoes.filter(professor_id__in=professor_ids_filtrados).select_related("professor", "cargo", "unidade")
    )
    medio_no_superior = list(
        Professor.objects.filter(
            pk__in=professor_ids_filtrados,
            nivel_ensino_origem=Professor.NivelEnsinoOrigemChoices.MEDIO,
        ).prefetch_related("unidades")
    )
    diretivos_em_sala = len({o.professor_id for o in ocupacoes_em_sala})
    ensino_medio_superior = len(medio_no_superior)

    # Professores com mais de um cargo diretivo vigente (independe de dar aula).
    cargos_por_professor = defaultdict(list)
    for o in ocupacoes.select_related("professor", "cargo", "unidade"):
        cargos_por_professor[o.professor_id].append(o)
    detalhe_multiplos_cargos = sorted(
        (
            {
                "nome": itens[0].professor.nome,
                "unidades": ", ".join(sorted({o.unidade.sigla for o in itens})),
                "detalhe": "; ".join(f"{o.cargo.nome} ({o.unidade.sigla})" for o in itens),
            }
            for itens in cargos_por_professor.values()
            if len(itens) > 1
        ),
        key=lambda i: i["nome"],
    )
    diretivos_multiplos_cargos = len(detalhe_multiplos_cargos)

    def _unicos(itens, montar):
        vistos, lista = set(), []
        for item in itens:
            if item.professor_id in vistos:
                continue
            vistos.add(item.professor_id)
            lista.append(montar(item))
        return sorted(lista, key=lambda i: i["nome"])

    detalhe_diretivos = _unicos(ocupacoes_em_sala, lambda o: {
        "nome": o.professor.nome,
        "unidades": o.unidade.sigla,
        "detalhe": o.cargo.nome,
    })
    detalhe_medio = sorted(
        (
            {
                "nome": p.nome,
                "unidades": ", ".join(u.sigla for u in p.unidades_exibicao),
                "detalhe": "Origem no Ensino Médio",
            }
            for p in medio_no_superior
        ),
        key=lambda i: i["nome"],
    )

    limites = LimiteCargaUnidade.objects.filter(filtro_vigente).select_related("unidade")
    if unidade_ids:
        limites = limites.filter(unidade_id__in=unidade_ids)
    excecoes = ExcecaoCargaUnidade.objects.filter(
        status=ExcecaoCargaUnidade.StatusChoices.APROVADA,
        data_inicio__lte=hoje,
    ).filter(Q(data_fim__isnull=True) | Q(data_fim__gte=hoje))
    if unidade_ids:
        excecoes = excecoes.filter(unidade_id__in=unidade_ids)
    adicionais = defaultdict(Decimal)
    for unidade, horas in excecoes.values_list("unidade_id", "horas_adicionais"):
        adicionais[unidade] += _decimal(horas)

    unidades_no_limite = []
    for limite in limites:
        carga = cargas_unidade[limite.unidade_id]
        teto = _decimal(limite.limite_horas_semanais) + adicionais[limite.unidade_id]
        if carga >= teto:
            unidades_no_limite.append(
                {
                    "id": limite.unidade_id,
                    "sigla": limite.unidade.sigla,
                    "nome": limite.unidade.nome,
                    "carga": carga,
                    "limite": teto,
                    "excedida": carga > teto,
                }
            )

    solicitacoes_pendentes = SolicitacaoProfessorExterno.objects.filter(
        status=SolicitacaoProfessorExterno.StatusChoices.PENDENTE
    )
    excecoes_pendentes = ExcecaoCargaUnidade.objects.filter(
        status=ExcecaoCargaUnidade.StatusChoices.PENDENTE
    )
    if unidade_ids:
        solicitacoes_pendentes = solicitacoes_pendentes.filter(unidade_solicitante_id__in=unidade_ids)
        excecoes_pendentes = excecoes_pendentes.filter(unidade_id__in=unidade_ids)
    if vinculos:
        solicitacoes_pendentes = solicitacoes_pendentes.filter(filtro_vinculos_empregaticios(vinculos, 'professor__'))
        excecoes_pendentes = excecoes_pendentes.filter(filtro_vinculos_empregaticios(vinculos, 'professor__'))

    unidades_escopo = Unidade.objects.filter(status=True)
    if unidade_ids:
        unidades_escopo = unidades_escopo.filter(pk__in=unidade_ids)

    return {
        "semestre": semestre,
        "total_unidades_escopo": unidades_escopo.count(),
        "total_componentes": len(componentes),
        "componentes_sem_professor": componentes_sem_professor,
        "detalhe_disciplinas": detalhe_disciplinas,
        "detalhe_sobra": detalhe_professores["sobra"],
        "detalhe_limite": detalhe_professores["limite"],
        "detalhe_acima": detalhe_professores["acima"],
        "professores_alocados": len(professor_ids_filtrados),
        "professores_no_limite": no_limite,
        "professores_excedidos": excedidos,
        "professores_com_sobra": com_sobra,
        "diretivos_em_sala": diretivos_em_sala,
        "detalhe_diretivos": detalhe_diretivos,
        "detalhe_medio": detalhe_medio,
        "diretivos_multiplos_cargos": diretivos_multiplos_cargos,
        "detalhe_multiplos_cargos": detalhe_multiplos_cargos,
        "ensino_medio_superior": ensino_medio_superior,
        "solicitacoes_pendentes": solicitacoes_pendentes.count() + excecoes_pendentes.count(),
        "excecoes_pendentes": excecoes_pendentes.count(),
        "professores_em_rat_count": len(detalhe_rat),
        "detalhe_rat": detalhe_rat,
        "unidades_no_limite": unidades_no_limite,
        "unidades_no_limite_count": len(unidades_no_limite),
        "cargas_por_unidade": dict(cargas_unidade),
        "adicionais_por_unidade": dict(adicionais),
    }
