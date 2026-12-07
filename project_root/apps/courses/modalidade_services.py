"""Troca de modalidade de um curso (Superior ↔ CAP) e efeitos sobre as matrizes."""
from django.db import transaction

from . import niveis
from .models import Course, MatrixComponent
from .periods import normalizar_periodo_matriz


@transaction.atomic
def alterar_modalidade_curso(curso: Course, nova_modalidade: str) -> int:
    """Muda a modalidade do curso e recalcula os componentes das suas matrizes.

    Créditos / tempos por semana dependem do divisor da modalidade (÷20 semestral,
    ÷40 anual), e o rótulo da etapa muda (Período → Ano). Sem recalcular, as matrizes
    já cadastradas ficariam com os valores da modalidade antiga.

    Devolve quantos componentes foram atualizados.
    """
    if nova_modalidade == curso.modalidade:
        return 0
    curso.modalidade = nova_modalidade
    curso.save(update_fields=['modalidade'])
    return recalcular_componentes_do_curso(curso)


def recalcular_componentes_do_curso(curso: Course) -> int:
    regras = niveis.regras_de(curso.modalidade)
    componentes = list(MatrixComponent.objects.filter(matriz__curso=curso))
    alterados = []
    for comp in componentes:
        ch = comp.carga_horaria or 0
        novo_cred = ch // regras.divisor
        novo_sem = round(ch / regras.divisor, 2)
        novo_periodo = normalizar_periodo_matriz(comp.periodo, regras.rotulo_etapa) or comp.periodo
        if (
            comp.creditos != novo_cred
            or float(comp.carga_horaria_semanal or 0) != novo_sem
            or comp.periodo != novo_periodo
        ):
            comp.creditos = novo_cred
            comp.carga_horaria_semanal = novo_sem
            comp.periodo = novo_periodo
            alterados.append(comp)
    if alterados:
        MatrixComponent.objects.bulk_update(
            alterados, ['creditos', 'carga_horaria_semanal', 'periodo'], batch_size=500
        )
    return len(alterados)
