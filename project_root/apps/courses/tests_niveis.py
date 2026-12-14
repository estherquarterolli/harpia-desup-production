"""Regras por modalidade (Superior × CAP). Não depende de banco de dados."""
import unittest
from decimal import Decimal

from apps.courses import niveis


class DivisorETemposPorSemanaTests(unittest.TestCase):
    def test_superior_continua_semestral(self):
        self.assertEqual(niveis.divisor_semanal(niveis.SUPERIOR), 20)
        self.assertEqual(niveis.tempos_por_semana(80, niveis.SUPERIOR), Decimal('4.00'))

    def test_valor_vazio_ou_desconhecido_cai_no_superior(self):
        self.assertEqual(niveis.divisor_semanal(None), 20)
        self.assertEqual(niveis.divisor_semanal('NAO_EXISTE'), 20)

    def test_cap_anual_divide_por_40(self):
        for modalidade in (niveis.INFANTIL, niveis.FUND_INICIAIS, niveis.FUND_FINAIS,
                           niveis.ESPECIAL, niveis.MEDIO, niveis.NORMAL, niveis.TEC_INTEGRADO):
            self.assertEqual(niveis.divisor_semanal(modalidade), 40, modalidade)
        self.assertEqual(niveis.tempos_por_semana(800, niveis.FUND_INICIAIS), Decimal('20.00'))
        self.assertEqual(niveis.tempos_por_semana(160, niveis.FUND_FINAIS), Decimal('4.00'))

    def test_exemplos_dos_modelos_de_matriz(self):
        # Técnico integrado: 80 h-aula = 2 tempos; subsequente: 80 h-aula = 4 tempos.
        self.assertEqual(niveis.tempos_por_semana(80, niveis.TEC_INTEGRADO), Decimal('2.00'))
        self.assertEqual(niveis.tempos_por_semana(80, niveis.TEC_SUBSEQUENTE), Decimal('4.00'))
        # EJA (semestral): 80 h-aula = 4 tempos; EM regular (anual): 80 h-aula = 2 tempos.
        self.assertEqual(niveis.tempos_por_semana(80, niveis.EJA), Decimal('4.00'))
        self.assertEqual(niveis.tempos_por_semana(80, niveis.MEDIO), Decimal('2.00'))

    def test_creditos_inteiros(self):
        self.assertEqual(niveis.creditos(90, niveis.SUPERIOR), 4)
        self.assertEqual(niveis.creditos(90, niveis.FUND_FINAIS), 2)

    def test_arredondamento_meio_para_cima(self):
        self.assertEqual(niveis.tempos_por_semana(30, niveis.SUPERIOR), Decimal('1.50'))
        self.assertEqual(niveis.tempos_por_semana(1, niveis.FUND_FINAIS), Decimal('0.03'))


class RotulosETurmaUnicaTests(unittest.TestCase):
    def test_nomenclatura(self):
        self.assertEqual(niveis.regras_de(niveis.SUPERIOR).rotulo_credito, 'Crédito')
        self.assertEqual(niveis.regras_de(niveis.INFANTIL).rotulo_credito, 'Tempos por semana')
        self.assertEqual(niveis.regras_de(niveis.SUPERIOR).rotulo_etapa, 'Período')
        self.assertEqual(niveis.regras_de(niveis.FUND_FINAIS).rotulo_etapa, 'Ano')
        self.assertEqual(niveis.regras_de(niveis.TEC_SUBSEQUENTE).rotulo_etapa, 'Semestre')

    def test_professor_unico_por_turma(self):
        self.assertEqual(
            set(niveis.MODALIDADES_TURMA_UNICA),
            {niveis.INFANTIL, niveis.CASA_CRIANCA, niveis.FUND_INICIAIS, niveis.ESPECIAL},
        )
        self.assertFalse(niveis.regras_de(niveis.FUND_FINAIS).professor_unico_por_turma)
        self.assertFalse(niveis.regras_de(niveis.SUPERIOR).professor_unico_por_turma)

    def test_casa_da_crianca_fica_no_eixo_da_ed_infantil(self):
        self.assertEqual(niveis.eixo_de(niveis.CASA_CRIANCA), niveis.INFANTIL)
        self.assertEqual(niveis.subeixo_de(niveis.CASA_CRIANCA), 'Casa da Criança')
        self.assertEqual(niveis.nome_eixo(niveis.INFANTIL), 'Ed. Infantil')
        self.assertTrue(niveis.regras_de(niveis.CASA_CRIANCA).cap)

    def test_cores_diferentes_por_eixo(self):
        familias = ['infantil', 'iniciais', 'finais', 'medio', 'tecnico', 'superior']
        cores = {niveis.CORES_FAMILIA[f][0] for f in familias}
        self.assertEqual(len(cores), len(familias))
        self.assertEqual(niveis.visual_eixo(niveis.TEC_INTEGRADO)['familia'], 'tecnico')
        self.assertEqual(niveis.visual_eixo(None)['codigo'], niveis.SUPERIOR)

    def test_nova_turma_so_com_desup_ate_o_ensino_medio(self):
        self.assertFalse(niveis.regras_de(niveis.SUPERIOR).turma_extra_requer_desup)
        for codigo in (niveis.INFANTIL, niveis.CASA_CRIANCA, niveis.FUND_INICIAIS,
                       niveis.FUND_FINAIS, niveis.MEDIO):
            self.assertTrue(niveis.regras_de(codigo).turma_extra_requer_desup, codigo)

    def test_especial_se_comporta_como_anos_iniciais(self):
        iniciais = niveis.regras_de(niveis.FUND_INICIAIS)
        especial = niveis.regras_de(niveis.ESPECIAL)
        self.assertEqual(iniciais.divisor, especial.divisor)
        self.assertEqual(iniciais.professor_unico_por_turma, especial.professor_unico_por_turma)

    def test_somente_o_superior_nao_e_cap(self):
        self.assertFalse(niveis.regras_de(niveis.SUPERIOR).cap)
        self.assertEqual(set(niveis.MODALIDADES_CAP) | {niveis.SUPERIOR},
                         {codigo for codigo, _ in niveis.MODALIDADE_CHOICES})


class CargaRegenciaTests(unittest.TestCase):
    def test_professor_de_40h_com_turma_tem_24h(self):
        self.assertEqual(niveis.carga_regencia_horas(40), Decimal('24.00'))

    def test_proporcional_para_outras_cargas(self):
        self.assertEqual(niveis.carga_regencia_horas(20), Decimal('12.00'))
        self.assertEqual(niveis.carga_regencia_horas(0), Decimal('0.00'))


class AnosFinaisTests(unittest.TestCase):
    def setUp(self):
        self.regras = niveis.regras_de(niveis.FUND_FINAIS)

    def test_limites(self):
        self.assertEqual(self.regras.min_dias_semana, 2)
        self.assertEqual(self.regras.max_horas_dia, 8)
        self.assertTrue(self.regras.exige_area_conhecimento)

    def test_dias_minimos(self):
        self.assertEqual(niveis.dias_minimos_para_carga(4, self.regras), 2)    # mínimo de 2 dias
        self.assertEqual(niveis.dias_minimos_para_carga(16, self.regras), 2)   # 2 × 8h
        self.assertEqual(niveis.dias_minimos_para_carga(17, self.regras), 3)   # passou de 16h
        self.assertEqual(niveis.dias_minimos_para_carga(24, self.regras), 3)   # carga de regência
        self.assertEqual(niveis.dias_minimos_para_carga(40, self.regras), 5)

    def test_sem_limite_diario_so_vale_o_minimo(self):
        self.assertEqual(niveis.dias_minimos_para_carga(30, niveis.regras_de(niveis.SUPERIOR)), 0)

    def test_areas_compativeis(self):
        self.assertTrue(niveis.areas_compativeis('Matemática', 'MATEMÁTICA'))
        self.assertTrue(niveis.areas_compativeis('Matemática', 'Matemática e suas tecnologias'))
        self.assertTrue(niveis.areas_compativeis('Linguagens', 'Linguagens'))
        self.assertFalse(niveis.areas_compativeis('Matemática', 'Ciências humanas'))

    def test_area_vazia_nao_bloqueia(self):
        self.assertTrue(niveis.areas_compativeis('', 'Linguagens'))
        self.assertTrue(niveis.areas_compativeis('Linguagens', ''))


if __name__ == '__main__':
    unittest.main()
