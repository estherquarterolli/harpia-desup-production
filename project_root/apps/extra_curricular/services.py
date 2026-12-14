"""
Services — lógica de negócio isolada para Alocação Extracurricular.
"""
from decimal import Decimal
from django.db.models import QuerySet

from apps.professors.models import Professor
from apps.extra_curricular.models import ParecerChoices, PendenciaExtra


# ──────────────────────────────────────────────────────────────
# CORR-015 — tokens canônicos de filtro da listagem de pendências
# ──────────────────────────────────────────────────────────────
# Fonte da verdade única, consumida pelas três camadas que antes divergiam:
#   1. filtro server-side em PendenciaListView (?status=...);
#   2. os <option value> dos selects em extra_curricular/pendencia_list.html;
#   3. os atributos data-status / data-justificativa das linhas (filtro em JS).
# Antes, o select mandava "Sem registro" e a view comparava com "sem_registro",
# e o data-justificativa vinha vazio — por isso "Sem registro" não retornava nada.

TOKEN_SEM_REGISTRO = "sem_registro"

_STATUS_TOKENS = {
    "RASCUNHO": "rascunho",
    "ENVIADO": "pendente",
    "PENDENTE": "pendente",
    "APROVADO": "finalizado",
    # CORR-023: parcial é um estado final próprio — misturá-lo com "finalizado"
    # esconderia da DESUP justamente as pendências que tiveram item indeferido.
    "PARCIAL": "parcial",
    "INDEFERIDO": "indeferido",
}

_JUSTIFICATIVA_TOKENS = {
    "tcc": "tcc",
    "ext": "extensao",
    "red": "reducao",
    "lic": "licenca",
}


def status_token(row: dict) -> str:
    """Token canônico do status de uma linha de `get_pendencias_data`."""
    if not row.get("pendencia"):
        return TOKEN_SEM_REGISTRO
    return _STATUS_TOKENS.get(row.get("status_item") or "", TOKEN_SEM_REGISTRO)


def justificativa_token(row: dict) -> str:
    """Token canônico do tipo de justificativa de uma linha de `get_pendencias_data`."""
    return _JUSTIFICATIVA_TOKENS.get(row.get("item_tipo") or "", TOKEN_SEM_REGISTRO)


# ──────────────────────────────────────────────────────────────
# Justificativas × Extracurricular
# ──────────────────────────────────────────────────────────────
# A página "Justificativas" trata só Redução de CH e Licenças; o módulo
# Extracurricular trata as demais (TCC, Extensão, Estágio).
MODULO_JUSTIFICATIVAS = "justificativas"
MODULO_EXTRA = "extra"
TOKENS_JUSTIFICATIVAS = frozenset({"reducao", "licenca"})
TIPOS_ITEM_JUSTIFICATIVAS = frozenset({"red", "lic"})


def eh_linha_de_justificativa(row: dict) -> bool:
    return row.get("justificativa_token") in TOKENS_JUSTIFICATIVAS


def linhas_do_modulo(rows: list, modulo: str) -> list:
    """Linhas de `get_pendencias_data` do módulo pedido.

    Justificativas: só Redução de CH e Licenças. Extracurricular: as demais; o
    docente que só tem redução/licença continua na lista de pendências numa linha
    neutra (`so_justificativas=True`), sem o item, para não sumir de lá.
    """
    if modulo == MODULO_JUSTIFICATIVAS:
        return [row for row in rows if eh_linha_de_justificativa(row)]
    saida, com_linha, neutras = [], set(), {}
    for row in rows:
        pk = row["professor"].pk
        if eh_linha_de_justificativa(row):
            if pk not in neutras:
                neutras[pk] = (len(saida), row)
            continue
        com_linha.add(pk)
        saida.append(row)
    for posicao, row in sorted(
        ((pos, row) for pk, (pos, row) in neutras.items() if pk not in com_linha),
        key=lambda item: item[0], reverse=True,
    ):
        neutra = {
            chave: valor for chave, valor in row.items() if not chave.startswith("item_")
        }
        neutra.update({
            "ch_justificada": 0,
            "justificativa_detalhe": None,
            "justificativa_ch": 0,
            "justificativa_tipo": "",
            "status_item": row["pendencia"].status,
            "so_justificativas": True,
        })
        neutra["status_token"] = status_token(neutra)
        neutra["justificativa_token"] = TOKEN_SEM_REGISTRO
        saida.insert(posicao, neutra)
    return saida


# ──────────────────────────────────────────────────────────────
# Cálculos de carga horária
# ──────────────────────────────────────────────────────────────

def calcular_ch_tcc(num_orientandos: int) -> Decimal:
    """
    0,5h por orientando, sem limite de orientandos.

    Piso em 0: quantidade negativa não existe como pedido real (vem de um `n`
    manipulado na querystring da API de prévia) e não pode virar CH negativa —
    isso apareceria na tela como prévia e, pior, abateria o total do docente.
    """
    return Decimal(max(num_orientandos, 0) * 0.5).quantize(Decimal("0.1"))


def calcular_ch_extensao(num_estudantes: int) -> Decimal:
    """
    0,5h por estudante, sem limite (mas com piso em 0 — ver `calcular_ch_tcc`).
    """
    return Decimal(max(num_estudantes, 0) * 0.5).quantize(Decimal("0.1"))


def sincronizar_status_pendencia(pendencia: PendenciaExtra) -> str:
    """
    Atualiza o status agregado da pendência com base nos pareceres dos itens.

    Regras (CORR-023 — aprovação parcial):
      - rascunho nunca é promovido (nem a APROVADO, nem a INDEFERIDO)
      - sem itens => mantém o status atual
      - ainda há item PENDENTE => ENVIADO (análise em curso)
      - todos os itens aprovados        => APROVADO
      - todos os itens indeferidos      => INDEFERIDO
      - misto (aprovado + indeferido)   => PARCIAL

    Antes, `any(INDEFERIDO)` derrubava a pendência inteira para INDEFERIDO. Um
    único item indeferido podia esconder a CH que a DESUP já havia aprovado
    nos outros itens.
    O `PARCIAL` separa "a análise terminou com resultado misto" de "nada foi
    deferido": o que foi aprovado conta, o indeferido apenas não entra na soma.
    """
    from apps.extra_curricular.models import (
        AtividadeExtensionista,
        LicencaDocente,
        OrientacaoTCC,
        ParecerChoices,
        ReducaoCargaHoraria,
    )

    # Rascunho é estado anterior ao trâmite: a unidade ainda não informou o SEI
    # nem enviou nada à DESUP. Promover daqui (o ramo `all(APROVADO)` vinha antes
    # da proteção de rascunho) furava a regra "SEI obrigatório para enviar" —
    # bastava a DESUP emitir parecer nos itens para a pendência virar APROVADO
    # sem nunca ter sido enviada.
    if pendencia.status == PendenciaExtra.StatusChoices.RASCUNHO:
        return pendencia.status

    itens = []
    itens.extend(list(OrientacaoTCC.objects.filter(pendencia=pendencia).values_list("parecer_desup", flat=True)))
    itens.extend(list(AtividadeExtensionista.objects.filter(pendencia=pendencia).values_list("parecer_desup", flat=True)))
    itens.extend(list(ReducaoCargaHoraria.objects.filter(pendencia=pendencia).values_list("parecer_desup", flat=True)))
    itens.extend(list(LicencaDocente.objects.filter(pendencia=pendencia).values_list("parecer_desup", flat=True)))

    tem_aprovado = any(status == ParecerChoices.APROVADO for status in itens)
    tem_indeferido = any(status == ParecerChoices.INDEFERIDO for status in itens)
    # Qualquer item ainda sem decisão mantém a pendência em análise — nem PARCIAL
    # nem INDEFERIDO, senão a unidade veria "finalizado" antes da hora.
    falta_decidir = any(
        status not in (ParecerChoices.APROVADO, ParecerChoices.INDEFERIDO)
        for status in itens
    )

    if not itens:
        novo_status = pendencia.status
    elif falta_decidir:
        novo_status = PendenciaExtra.StatusChoices.ENVIADO
    elif tem_aprovado and tem_indeferido:
        novo_status = PendenciaExtra.StatusChoices.PARCIAL
    elif tem_aprovado:
        novo_status = PendenciaExtra.StatusChoices.APROVADO
    else:
        novo_status = PendenciaExtra.StatusChoices.INDEFERIDO

    if pendencia.status != novo_status:
        pendencia.status = novo_status
        pendencia.save(update_fields=["status", "data_atualizacao"])

    return pendencia.status


# ──────────────────────────────────────────────────────────────
# Consulta de professores com pendência
# ──────────────────────────────────────────────────────────────

def meta_horas_extracurricular(prof: Professor) -> float:
    """
    Meta de CH em sala cobrada do professor no módulo extracurricular.

    É `Professor.meta_horas_sala`: já desconta a redução vigente da equipe
    diretiva e zera para readaptado.
    """
    return float(prof.meta_horas_sala)


def get_professores_com_pendencia(unidade_id: int, semestre: str, q: str = "") -> list:
    """
    Retorna TODOS os professores da unidade (ou de todas se unidade_id for None),
    com os que realmente têm horas pendentes no topo. A pendência segue o mesmo
    critério de "carga completa" do RAT e do dashboard: CH alocada + CH
    justificada (aprovada pela DESUP + estágio) abaixo da meta, que já vem
    descontada da redução da equipe diretiva. Readaptados e docentes com a CH
    completa também aparecem — só não são cobrados.

    Cada professor recebe `ch_alocada_lote`, `ch_justificada_lote`, `meta_lote`
    e `tem_pendencia_ch` (a listagem não precisa reabrir a query por professor).

    A verificação é feita em Python porque ch_alocada é uma @property
    calculada a partir de agregações relacionadas — mas usando `_bulk_ch_alocada`
    (uma query só pra todos os professores) em vez de acessar a property por
    professor, que abria uma query por professor (N+1 — chegava a travar/dar
    timeout no Vercel com o banco remoto).
    """
    professores, _ = _professores_pendentes_com_ch(unidade_id, q)
    return professores


def _professores_pendentes_com_ch(unidade_id, q: str = ""):
    """
    Nucleo compartilhado: devolve `(professores, ch_map)`.

    `professores` e a lista de objetos `Professor` ja carregados (com
    `tipo_contrato`, `ocupacoes_diretivas` e `readaptacoes` em prefetch), TODOS os
    da unidade: primeiro os que estao com a CH alocada em sala abaixo da meta
    (`tem_pendencia_ch`), depois os demais, mantendo a ordenacao (`Meta.ordering`)
    dentro de cada grupo. `ch_map` e o mapa `{professor_id: ch_alocada}` calculado
    em lote.

    Por que existe: `meta_horas_sala` le `ocupacoes_diretivas.all()` (reducao de
    carga vigente). Sem prefetch isso abria 1 query por professor, e o calculo
    rodava duas vezes por requisicao (aqui e em `get_pendencias_data`) - N+1 que
    estourava os 30 s da funcao na Vercel com o banco remoto. Agora o numero de
    queries de professores e fixo, independente de N.
    """
    professores = Professor.objects.select_related("tipo_contrato", "unidade_principal").prefetch_related(
        "ocupacoes_diretivas", "readaptacoes", "excecoes_carga"
    )
    if unidade_id:
        professores = professores.filter(unidade_principal_id=unidade_id)

    if q:
        from apps.core.busca import filtrar_contem
        professores = filtrar_contem(professores, q, ['rh_nome', 'desup_nome'])

    from apps.professors.services import anotar_regencia_cap

    professores = anotar_regencia_cap(professores)
    ch_map = _bulk_ch_alocada([p.pk for p in professores])

    from apps.professors.services import _bulk_ch_justificada

    justificada_map = _bulk_ch_justificada([p.pk for p in professores])
    for prof in professores:
        prof.meta_lote = meta_horas_extracurricular(prof)
        prof.ch_alocada_lote = ch_map.get(prof.pk, 0)
        prof.ch_justificada_lote = justificada_map.get(prof.pk, 0.0)
        prof.tem_pendencia_ch = (
            prof.ch_alocada_lote + prof.ch_justificada_lote < prof.meta_lote
        )
    # sort estavel: pendentes primeiro, ordem original preservada em cada grupo.
    professores.sort(key=lambda p: not p.tem_pendencia_ch)
    return professores, ch_map


def _bulk_ch_alocada(professor_ids):
    """
    Calcula `Professor.ch_alocada` (CH alocada, componentes compartilhados
    contam uma única vez) pra vários professores numa query só, em vez de N.

    Mesma lógica de dedup da property (`apps/professors/models.py`), só que
    em lote — evita reabrir a query por professor, que é o que causava os
    timeouts nas telas de professores/extracurricular no Vercel.
    """
    from apps.allocations.services import alocacoes_vigentes

    # ha_semanal é @property (carga_horaria / 20.0), não dá pra pedir direto no
    # .values() — busca o campo real (carga_horaria) e calcula igual à property.
    componentes = alocacoes_vigentes().filter(docente_id__in=professor_ids).values(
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


def get_pendencias_data(unidade_id: int, semestre: str, q: str = ""):
    """
    Retorna lista de dicts com dados completos para a listagem:
    todos os professores (pendentes no topo, readaptados inclusos) + seus
    registros de PendenciaExtra (se existirem).
    Se um professor tiver múltiplas justificativas, elas retornam como linhas separadas.
    """
    # Reaproveita professores (com prefetch) e o ch_map ja calculados - antes
    # refazia a query por pk__in e rodava `_bulk_ch_alocada` uma segunda vez.
    professores_pendentes, ch_alocada_map = _professores_pendentes_com_ch(unidade_id, q)

    # Buscar todas as pendências extras deste semestre
    filters = {"semestre": semestre}
    if unidade_id:
        filters["unidade_id"] = unidade_id

    pendencias_qs = PendenciaExtra.objects.filter(**filters).select_related("professor").prefetch_related(
        "orientacoes_tcc",
        "atividades_extensao",
        "reducoes_ch",
        "licencas",
    )

    pendencias_existentes = {
        p.professor_id: p
        for p in pendencias_qs
    }

    result = []
    for prof in professores_pendentes:
        meta = prof.meta_lote
        ch_alocada = ch_alocada_map.get(prof.pk, 0)
        ch_pendente = max(meta - ch_alocada, 0)
        pendencia = pendencias_existentes.get(prof.pk)

        # Mesmo total justificado do RAT e do dashboard (itens aprovados + estágio).
        ch_faltante = max(ch_pendente - prof.ch_justificada_lote, 0)

        if pendencia:
            # Enquanto a pendência não for enviada, o estado exibido e
            # filtrado é RASCUNHO. Os itens nascem com parecer PENDENTE, mas
            # esse parecer só representa o trâmite depois do envio à DESUP.
            status_rascunho = (
                pendencia.status == PendenciaExtra.StatusChoices.RASCUNHO
            )
            # Obter itens de justificativa
            tcc_items = list(pendencia.orientacoes_tcc.all())
            ext_items = list(pendencia.atividades_extensao.all())
            red_items = list(pendencia.reducoes_ch.all())
            lic_items = list(pendencia.licencas.all())

            # Se existirem itens, criar uma linha para cada um
            if tcc_items or ext_items or red_items or lic_items:
                for item in tcc_items:
                    result.append({
                        "professor": prof,
                        "meta_horas": meta,
                        "ch_alocada": ch_alocada,
                        "ch_pendente": ch_pendente,
                        "ch_justificada": (
                            item.ch_aprovada
                            if not status_rascunho
                            and item.parecer_desup == ParecerChoices.APROVADO else 0
                        ),
                        "ch_faltante": ch_faltante,
                        "pendencia": pendencia,
                        "justificativa_detalhe": f"Orientação de TCC ({item.num_orientandos} orientando{'s' if item.num_orientandos > 1 else ''})",
                        "status_item": (
                            PendenciaExtra.StatusChoices.RASCUNHO
                            if status_rascunho else item.parecer_desup
                        ),
                        "justificativa_ch": item.ch_aprovada,
                        "justificativa_tipo": "TCC",
                        "sei_numero": pendencia.sei_numero,
                        "item_tipo": "tcc",
                        "item_pk": item.pk,
                        "item_horas_aprovadas": item.horas_aprovadas,
                        "item_ch_solicitada": item.carga_horaria,
                        "item_motivo_parecer": item.motivo_parecer,
                    })
                for item in ext_items:
                    result.append({
                        "professor": prof,
                        "meta_horas": meta,
                        "ch_alocada": ch_alocada,
                        "ch_pendente": ch_pendente,
                        "ch_justificada": (
                            item.ch_aprovada
                            if not status_rascunho
                            and item.parecer_desup == ParecerChoices.APROVADO else 0
                        ),
                        "ch_faltante": ch_faltante,
                        "pendencia": pendencia,
                        "justificativa_detalhe": f"Atividade Extensionista ({item.num_estudantes} estudante{'s' if item.num_estudantes > 1 else ''})",
                        "status_item": (
                            PendenciaExtra.StatusChoices.RASCUNHO
                            if status_rascunho else item.parecer_desup
                        ),
                        "justificativa_ch": item.ch_aprovada,
                        "justificativa_tipo": "Extensão",
                        "sei_numero": pendencia.sei_numero,
                        "item_tipo": "ext",
                        "item_pk": item.pk,
                        "item_horas_aprovadas": item.horas_aprovadas,
                        "item_ch_solicitada": item.carga_horaria,
                        "item_motivo_parecer": item.motivo_parecer,
                    })
                for item in red_items:
                    result.append({
                        "professor": prof,
                        "meta_horas": meta,
                        "ch_alocada": ch_alocada,
                        "ch_pendente": ch_pendente,
                        "ch_justificada": (
                            item.ch_aprovada
                            if not status_rascunho
                            and item.parecer_desup == ParecerChoices.APROVADO else 0
                        ),
                        "ch_faltante": ch_faltante,
                        "pendencia": pendencia,
                        "justificativa_detalhe": f"Redução de CH ({item.horas_reduzidas}h) - Motivo: {item.motivo_reducao}",
                        "status_item": (
                            PendenciaExtra.StatusChoices.RASCUNHO
                            if status_rascunho else item.parecer_desup
                        ),
                        "justificativa_ch": item.ch_aprovada,
                        "justificativa_tipo": "Redução",
                        "sei_numero": pendencia.sei_numero,
                        "item_tipo": "red",
                        "item_pk": item.pk,
                        "item_horas_aprovadas": item.horas_aprovadas,
                        "item_ch_solicitada": item.horas_reduzidas,
                        "item_motivo_parecer": item.motivo_parecer,
                    })
                for item in lic_items:
                    result.append({
                        "professor": prof,
                        "meta_horas": meta,
                        "ch_alocada": ch_alocada,
                        "ch_pendente": ch_pendente,
                        "ch_justificada": (
                            item.ch_aprovada
                            if not status_rascunho
                            and item.parecer_desup == ParecerChoices.APROVADO else 0
                        ),
                        "ch_faltante": ch_faltante,
                        "pendencia": pendencia,
                        "justificativa_detalhe": (
                            f"{item.get_tipo_licenca_display()} ({item.horas_reduzidas}h)"
                            + (f" - {item.motivo_licenca}" if item.motivo_licenca else "")
                        ),
                        "status_item": (
                            PendenciaExtra.StatusChoices.RASCUNHO
                            if status_rascunho else item.parecer_desup
                        ),
                        "justificativa_ch": item.ch_aprovada,
                        "justificativa_tipo": (
                            "Licença" if item.tipo_licenca == item.TipoLicencaChoices.OUTRA
                            else item.get_tipo_licenca_display()
                        ),
                        "sei_numero": pendencia.sei_numero,
                        "item_tipo": "lic",
                        "item_pk": item.pk,
                        "item_horas_aprovadas": item.horas_aprovadas,
                        "item_ch_solicitada": item.horas_reduzidas,
                        "item_motivo_parecer": item.motivo_parecer,
                    })
            else:
                # Pendência existe mas não tem nenhum item cadastrado
                result.append({
                    "professor": prof,
                    "meta_horas": meta,
                    "ch_alocada": ch_alocada,
                    "ch_pendente": ch_pendente,
                    "ch_justificada": 0,
                    "ch_faltante": ch_faltante,
                    "pendencia": pendencia,
                    "justificativa_detalhe": None,
                    "status_item": pendencia.status,
                    "justificativa_ch": 0,
                    "justificativa_tipo": "",
                    "sei_numero": pendencia.sei_numero,
                })
        else:
            # Sem registro de pendência
            result.append({
                "professor": prof,
                "meta_horas": meta,
                "ch_alocada": ch_alocada,
                "ch_pendente": ch_pendente,
                "ch_justificada": 0,
                "ch_faltante": ch_pendente,
                "pendencia": None,
                "justificativa_detalhe": None,
                "status_item": "",
                "justificativa_ch": 0,
                "justificativa_tipo": "",
                "sei_numero": "",
            })

    # Quem ainda tem CH faltando fica no topo; depois quem teve pendência e já a
    # cobriu; por fim os docentes sem pendência (inclui readaptados). Sort estável:
    # as linhas de um mesmo professor continuam juntas, na ordem original.
    def _prioridade(row):
        if row["ch_faltante"] > 0:
            return 0
        return 1 if row["ch_pendente"] > 0 else 2

    result.sort(key=_prioridade)

    # CORR-015 — anexa os tokens canônicos de filtro em cada linha.
    for row in result:
        row["status_token"] = status_token(row)
        row["justificativa_token"] = justificativa_token(row)

    return result
