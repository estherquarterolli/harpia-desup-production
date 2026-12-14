"""Regras por modalidade de ensino: Superior × CAP (e técnico/médio/EJA).

Módulo em Python puro (sem Django) para poder ser usado em models, forms, services
e testes. Tudo que muda entre o ensino superior e o CAP está concentrado aqui:

* periodicidade: o superior é semestral (20 semanas) e o CAP é anual (40 semanas),
  exceto o que os modelos de matriz marcam como semestral (técnico subsequente e EJA);
* nomenclatura: o "crédito" do superior é "tempos por semana" no CAP;
* professor: na Educação Infantil, nos Anos Iniciais e na Educação Especial há um
  professor por turma; nos Anos Finais exige-se área do conhecimento, presença
  mínima semanal e limite de horas por dia.

A hora-aula é de 50 minutos em todas as modalidades.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from math import ceil

SUPERIOR = 'SUPERIOR'
INFANTIL = 'INFANTIL'
CASA_CRIANCA = 'CASA_CRIANCA'
FUND_INICIAIS = 'FUND_INICIAIS'
FUND_FINAIS = 'FUND_FINAIS'
ESPECIAL = 'ESPECIAL'
MEDIO = 'MEDIO'
NORMAL = 'NORMAL'
EJA = 'EJA'
TEC_INTEGRADO = 'TEC_INTEGRADO'
TEC_SUBSEQUENTE = 'TEC_SUBSEQUENTE'

SEMANAS_SEMESTRE = 20
SEMANAS_ANO = 40

# Professor de CAP com carga total de 40h que recebe uma turma tem 24h semanais em
# sala: a carga está completa (regra informada pela DESUP). Proporcional ao total.
CARGA_TOTAL_REFERENCIA_CAP_H = 40
CARGA_REGENCIA_CAP_H = 24


@dataclass(frozen=True)
class RegrasModalidade:
    codigo: str
    nome: str
    cap: bool
    semanas_letivas: int
    professor_unico_por_turma: bool = False
    exige_area_conhecimento: bool = False
    min_dias_semana: int = 0
    max_horas_dia: int = 0

    @property
    def divisor(self) -> int:
        """Semanas letivas: o total de horas-aula ÷ divisor = tempos por semana."""
        return self.semanas_letivas

    @property
    def anual(self) -> bool:
        return self.semanas_letivas == SEMANAS_ANO

    @property
    def grupo(self) -> str:
        return 'CAP' if self.cap else 'Superior'

    @property
    def rotulo_credito(self) -> str:
        return 'Tempos por semana' if self.cap else 'Crédito'

    @property
    def rotulo_credito_curto(self) -> str:
        return 'Tempos/sem' if self.cap else 'Crédito'

    @property
    def turma_extra_requer_desup(self) -> bool:
        """Da Educação Infantil ao Ensino Médio (e técnico), a 2ª turma depende da DESUP.

        No ensino superior a unidade abre turmas adicionais sem autorização.
        """
        return self.cap

    @property
    def rotulo_etapa(self) -> str:
        """Nome da etapa da matriz: Período (superior), Ano ou Semestre (CAP)."""
        if not self.cap:
            return 'Período'
        return 'Ano' if self.anual else 'Semestre'


_REGRAS = {
    r.codigo: r
    for r in (
        RegrasModalidade(SUPERIOR, 'Ensino Superior', cap=False, semanas_letivas=SEMANAS_SEMESTRE),
        RegrasModalidade(INFANTIL, 'CAP — Educação Infantil', cap=True, semanas_letivas=SEMANAS_ANO,
                         professor_unico_por_turma=True),
        # Casa da Criança: subdivisão da Educação Infantil, com as mesmas regras.
        RegrasModalidade(CASA_CRIANCA, 'CAP — Educação Infantil (Casa da Criança)', cap=True,
                         semanas_letivas=SEMANAS_ANO, professor_unico_por_turma=True),
        RegrasModalidade(FUND_INICIAIS, 'CAP — Ensino Fundamental (anos iniciais)', cap=True,
                         semanas_letivas=SEMANAS_ANO, professor_unico_por_turma=True),
        RegrasModalidade(FUND_FINAIS, 'CAP — Ensino Fundamental (anos finais)', cap=True,
                         semanas_letivas=SEMANAS_ANO, exige_area_conhecimento=True,
                         min_dias_semana=2, max_horas_dia=8),
        # Escola especial segue o mesmo funcionamento dos anos iniciais.
        RegrasModalidade(ESPECIAL, 'CAP — Educação Especial', cap=True, semanas_letivas=SEMANAS_ANO,
                         professor_unico_por_turma=True),
        RegrasModalidade(MEDIO, 'CAP — Ensino Médio', cap=True, semanas_letivas=SEMANAS_ANO),
        RegrasModalidade(NORMAL, 'CAP — Curso Normal', cap=True, semanas_letivas=SEMANAS_ANO),
        RegrasModalidade(EJA, 'CAP — EJA / EMEJA', cap=True, semanas_letivas=SEMANAS_SEMESTRE),
        # Técnico integrado ao EM: anual (80 h-aula = 2 tempos/semana nos modelos).
        RegrasModalidade(TEC_INTEGRADO, 'CAP — Técnico integrado ao Ensino Médio', cap=True,
                         semanas_letivas=SEMANAS_ANO),
        # Técnico subsequente (1,5 ano): semestral (80 h-aula = 4 tempos/semana).
        RegrasModalidade(TEC_SUBSEQUENTE, 'CAP — Técnico subsequente ao Ensino Médio', cap=True,
                         semanas_letivas=SEMANAS_SEMESTRE),
    )
}

MODALIDADE_CHOICES = [(codigo, regras.nome) for codigo, regras in _REGRAS.items()]
MODALIDADES_CAP = tuple(c for c, r in _REGRAS.items() if r.cap)
MODALIDADES_TURMA_UNICA = tuple(c for c, r in _REGRAS.items() if r.professor_unico_por_turma)


# ─── Eixos de ensino (agrupamento e cor das telas) ─────────────────────────────
# Cada modalidade cai num eixo; a Casa da Criança fica dentro da Educação Infantil.
# A "família" define a cor: Ed. Infantil, Anos Iniciais, Anos Finais, Ensino Médio,
# Ensino Técnico e Ensino Superior têm cores próprias.
EIXOS = [
    # (código do eixo, nome, família de cor)
    (INFANTIL, 'Ed. Infantil', 'infantil'),
    (FUND_INICIAIS, 'Anos Iniciais', 'iniciais'),
    (FUND_FINAIS, 'Anos Finais', 'finais'),
    (ESPECIAL, 'Educação Especial', 'iniciais'),
    (MEDIO, 'Ensino Médio', 'medio'),
    (NORMAL, 'Curso Normal', 'medio'),
    (EJA, 'EJA', 'medio'),
    (TEC_INTEGRADO, 'Técnico integrado ao Ensino Médio', 'tecnico'),
    (TEC_SUBSEQUENTE, 'Técnico subsequente', 'tecnico'),
    (SUPERIOR, 'Ensino Superior', 'superior'),
]
EIXO_DA_MODALIDADE = {CASA_CRIANCA: INFANTIL}
SUBEIXO_DA_MODALIDADE = {CASA_CRIANCA: 'Casa da Criança'}

# Família -> (cor forte, fundo claro). As mesmas cores em todas as telas.
CORES_FAMILIA = {
    'infantil': ('#db2777', '#fdf2f8'),
    'iniciais': ('#ea580c', '#fff7ed'),
    'finais': ('#16a34a', '#f0fdf4'),
    'medio': ('#2563eb', '#eff6ff'),
    'tecnico': ('#7c3aed', '#f5f3ff'),
    'superior': ('#0f766e', '#f0fdfa'),
}
# Família -> ícone (Phosphor). O mesmo ícone em todas as telas.
ICONES_FAMILIA = {
    'infantil': 'ph-baby',
    'iniciais': 'ph-backpack',
    'finais': 'ph-books',
    'medio': 'ph-student',
    'tecnico': 'ph-wrench',
    'superior': 'ph-graduation-cap',
}
_EIXOS = {codigo: (nome, familia) for codigo, nome, familia in EIXOS}


def eixo_de(modalidade) -> str:
    """Código do eixo da modalidade (vazio/desconhecido = Ensino Superior)."""
    modalidade = modalidade or SUPERIOR
    codigo = EIXO_DA_MODALIDADE.get(modalidade, modalidade)
    return codigo if codigo in _EIXOS else SUPERIOR


def nome_eixo(codigo) -> str:
    return _EIXOS.get(codigo, _EIXOS[SUPERIOR])[0]


def familia_eixo(codigo) -> str:
    return _EIXOS.get(codigo, _EIXOS[SUPERIOR])[1]


def cores_eixo(codigo):
    """(cor forte, fundo claro) do eixo."""
    return CORES_FAMILIA[familia_eixo(codigo)]


def icone_eixo(codigo) -> str:
    return ICONES_FAMILIA[familia_eixo(codigo)]


def visual_eixo(modalidade) -> dict:
    """Eixo, nome, subeixo, família, cores e ícone de uma modalidade (para as telas)."""
    codigo = eixo_de(modalidade)
    cor, fundo = cores_eixo(codigo)
    return {
        'codigo': codigo,
        'nome': nome_eixo(codigo),
        'subeixo': subeixo_de(modalidade),
        'familia': familia_eixo(codigo),
        'cor': cor,
        'fundo': fundo,
        'icone': icone_eixo(codigo),
    }


def subeixo_de(modalidade) -> str:
    """Subdivisão dentro do eixo (ex.: Casa da Criança); vazio quando não há."""
    return SUBEIXO_DA_MODALIDADE.get(modalidade or '', '')


def regras_de(modalidade) -> RegrasModalidade:
    """Regras da modalidade; valor vazio ou desconhecido cai no ensino superior."""
    return _REGRAS.get(modalidade) or _REGRAS[SUPERIOR]


def divisor_semanal(modalidade) -> int:
    return regras_de(modalidade).divisor


def tempos_por_semana(carga_horaria, modalidade=SUPERIOR) -> Decimal:
    """Horas-aula totais ÷ semanas letivas, em Decimal com 2 casas (meio para cima)."""
    divisor = Decimal(divisor_semanal(modalidade))
    return (Decimal(str(carga_horaria or 0)) / divisor).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    )


def creditos(carga_horaria, modalidade=SUPERIOR) -> int:
    """Crédito/tempos inteiros por semana (divisão inteira, como no cadastro atual)."""
    return int(carga_horaria or 0) // divisor_semanal(modalidade)


def carga_regencia_horas(carga_total_h=CARGA_TOTAL_REFERENCIA_CAP_H) -> Decimal:
    """Horas semanais em sala que completam a carga de quem rege uma turma do CAP.

    40h de carga total → 24h. Para cargas diferentes mantém a proporção de 24/40.
    """
    return (Decimal(str(carga_total_h or 0)) * Decimal(CARGA_REGENCIA_CAP_H)
            / Decimal(CARGA_TOTAL_REFERENCIA_CAP_H)).quantize(Decimal('0.01'))


def dias_minimos_para_carga(horas_semanais, regras: RegrasModalidade) -> int:
    """Dias por semana que a carga exige: respeita o mínimo e o teto de horas por dia."""
    if not regras.max_horas_dia:
        return regras.min_dias_semana
    por_teto = ceil(Decimal(str(horas_semanais or 0)) / Decimal(regras.max_horas_dia))
    return max(regras.min_dias_semana, por_teto)


def normalizar_texto_area(texto) -> str:
    """Chave de comparação de áreas do conhecimento (sem acento, caixa ou espaços)."""
    import unicodedata

    texto = unicodedata.normalize('NFKD', str(texto or ''))
    texto = ''.join(c for c in texto if not unicodedata.combining(c))
    return ' '.join(texto.casefold().split())


def areas_compativeis(area_professor, area_componente) -> bool:
    """Área do professor atende a do componente (igualdade ou uma contida na outra).

    "Matemática" atende "Matemática e suas tecnologias". Área vazia em qualquer dos
    lados não permite concluir nada, então é tratada como compatível.
    """
    a, b = normalizar_texto_area(area_professor), normalizar_texto_area(area_componente)
    if not a or not b:
        return True
    return a == b or a in b or b in a
