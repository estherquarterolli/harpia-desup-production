"""Opções novas e reconhecimento de períodos importados, sem regravar legados."""
import re

from apps.core.busca import normalizar

PERIODO_COMPONENTE_CHOICES = [('', 'Selecione')] + [
    (f'{i}º Período', f'{i}º Período') for i in range(1, 9)
]

ROTULO_PERIODO_SUPERIOR = 'Período'
# Anos finais vão do 6º ao 9º ano; o superior só tem até o 8º período.
MAXIMO_ETAPAS_SUPERIOR = 8
MAXIMO_ETAPAS_CAP = 9


def periodo_choices(rotulo=ROTULO_PERIODO_SUPERIOR):
    """Opções do campo de etapa: "Período" no superior, "Ano"/"Semestre" no CAP."""
    if rotulo == ROTULO_PERIODO_SUPERIOR:
        return list(PERIODO_COMPONENTE_CHOICES)
    return [('', 'Selecione')] + [
        (f'{i}º {rotulo}', f'{i}º {rotulo}') for i in range(1, MAXIMO_ETAPAS_CAP + 1)
    ]


def normalizar_periodo_matriz(periodo, rotulo=ROTULO_PERIODO_SUPERIOR):
    texto = normalizar(str(periodo or '').strip())
    maximo = MAXIMO_ETAPAS_SUPERIOR if rotulo == ROTULO_PERIODO_SUPERIOR else MAXIMO_ETAPAS_CAP
    digitos = f'[1-{maximo}]'
    # Preserve as variações já aceitas pelo importador, inclusive separadores
    # após o ordinal; a mudança é de nomenclatura, não de validação da planilha.
    inicio = re.match(rf'^({digitos})(?:\s|º|°|o|a|$)', texto)
    invertido = re.search(rf'(?:semestre|periodo)\s*({digitos})$', texto)
    match = inicio or invertido
    if match:
        return f'{match.group(1)}º {rotulo}'
    return None
