"""CAP — turma com professor único (regente), divisor anual e regras de alocação.

Executar com: python manage.py test apps.allocations.tests_cap
"""
from decimal import Decimal

from django.test import TestCase

from apps.allocations import services
from apps.allocations.models import AlocacaoTurmaDocente
from apps.core.models import Unidade
from apps.courses import niveis
from apps.courses.models import (
    ClassGroup, Course, CourseUnit, CurricularComponent, CurriculumMatrix, MatrixComponent,
)
from apps.professors.models import ContractType, Professor
from apps.professors.services import anotar_regencia_cap


class BaseCap(TestCase):
    modalidade = niveis.FUND_INICIAIS

    def setUp(self):
        self.unidade = Unidade.objects.create(nome='Instituto CAP', sigla='ISX', oferece_cap=True)
        self.curso = Course.objects.create(nome='Anos Iniciais', sigla='AI', modalidade=self.modalidade)
        CourseUnit.objects.create(curso=self.curso, unidade=self.unidade)
        self.matriz = CurriculumMatrix.objects.create(
            curso=self.curso, nome='MC-AI', turno='M', is_vigente=True, is_rascunho=False,
        )
        self.matriz.unidades.add(self.unidade)
        self.contrato = ContractType.objects.create(
            nome='Efetivo 40h', max_class_hours=20, max_total_hours=40, max_classes=0,
        )

    def componente(self, nome, ch, periodo='1º Ano', na_regencia=True, area=''):
        cc = CurricularComponent.objects.create(nome=nome, carga_horaria_padrao=ch)
        return MatrixComponent.objects.create(
            matriz=self.matriz, componente_curricular=cc, periodo=periodo, carga_horaria=ch,
            na_regencia=na_regencia, area_conhecimento=area,
        )

    def professor(self, n, **extra):
        return Professor.objects.create(
            id_funcional=f'P{n}', rh_nome=f'Professor {n}', unidade_principal=self.unidade,
            tipo_contrato=self.contrato, **extra,
        )


class CreditosAnuaisTests(BaseCap):
    def test_componente_cap_usa_divisor_40(self):
        comp = self.componente('Língua Portuguesa', 200)
        comp.refresh_from_db()
        self.assertEqual(float(comp.carga_horaria_semanal), 5.0)  # 200 ÷ 40
        self.assertEqual(comp.rotulo_credito, 'Tempos por semana')

    def test_carga_da_linha_usa_divisor_da_modalidade(self):
        comp = self.componente('Matemática', 160)
        self.assertEqual(services.carga_da_linha(comp), Decimal('4.00'))


class TurmaRegenteTests(BaseCap):
    def setUp(self):
        super().setUp()
        self.portugues = self.componente('Língua Portuguesa', 400)  # 10 tempos
        self.matematica = self.componente('Matemática', 400)        # 10 tempos
        self.ciencias = self.componente('Ciências', 160)            # 4 tempos
        self.arte = self.componente('Arte', 40, na_regencia=False)  # professor específico

    def test_criar_turma_abre_linhas_para_cada_componente(self):
        turma, _msg = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        self.assertEqual(turma.identificador, 'ISX 1º Ano A')
        self.assertEqual(AlocacaoTurmaDocente.objects.filter(turma=turma).count(), 4)
        self.assertFalse(AlocacaoTurmaDocente.objects.filter(turma=turma, docente__isnull=False).exists())
        turma2, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        self.assertEqual(turma2.identificador, 'ISX 1º Ano B')

    def test_matriz_superior_nao_aceita_turma_cap(self):
        self.curso.modalidade = niveis.SUPERIOR
        self.curso.save()
        with self.assertRaises(services.AlocacaoError):
            services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')

    def test_regente_assume_regencia_e_nao_o_professor_especifico(self):
        turma, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        regente = self.professor(1)
        services.definir_regente(turma, str(regente.pk), self.unidade)
        turma.refresh_from_db()
        self.assertEqual(turma.docente_regente_id, regente.pk)
        for comp in (self.portugues, self.matematica, self.ciencias):
            self.assertEqual(AlocacaoTurmaDocente.objects.get(turma=turma, componente_matriz=comp).docente_id, regente.pk)
        self.assertIsNone(AlocacaoTurmaDocente.objects.get(turma=turma, componente_matriz=self.arte).docente_id)

    def test_professor_nao_rege_duas_turmas(self):
        t1, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        t2, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        regente = self.professor(1)
        services.definir_regente(t1, str(regente.pk), self.unidade)
        with self.assertRaises(services.AlocacaoError):
            services.definir_regente(t2, str(regente.pk), self.unidade)

    def test_remover_regente_devolve_carencia(self):
        turma, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        regente = self.professor(1)
        services.definir_regente(turma, str(regente.pk), self.unidade)
        services.definir_regente(turma, services.SEM_PROFESSOR, self.unidade)
        self.assertFalse(AlocacaoTurmaDocente.objects.filter(turma=turma, docente__isnull=False).exists())

    def test_linha_de_regencia_nao_e_editada_isoladamente(self):
        turma, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        linha = AlocacaoTurmaDocente.objects.get(turma=turma, componente_matriz=self.portugues)
        with self.assertRaises(services.AlocacaoError):
            services.definir_escolha(self.portugues, self.unidade, str(self.professor(2).pk), linha.pk)

    def test_professor_especifico_e_alocado_pela_linha_da_turma(self):
        turma, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        linha = AlocacaoTurmaDocente.objects.get(turma=turma, componente_matriz=self.arte)
        especialista = self.professor(3)
        services.definir_escolha(self.arte, self.unidade, str(especialista.pk), linha.pk)
        linha.refresh_from_db()
        self.assertEqual(linha.docente_id, especialista.pk)

    def test_meta_do_regente_e_24h(self):
        turma, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        regente = self.professor(1)
        outro = self.professor(2)
        self.assertEqual(Professor.objects.get(pk=regente.pk).meta_horas_base_sala, 20)
        services.definir_regente(turma, str(regente.pk), self.unidade)
        regente = Professor.objects.get(pk=regente.pk)
        self.assertEqual(regente.meta_horas_base_sala, 24)
        self.assertEqual(Professor.objects.get(pk=outro.pk).meta_horas_base_sala, 20)
        anotados = anotar_regencia_cap([Professor.objects.get(pk=regente.pk), Professor.objects.get(pk=outro.pk)])
        self.assertEqual([p.rege_turma_cap for p in anotados], [True, False])

    def test_remover_turma_apaga_as_linhas(self):
        turma, _ = services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        services.remover_turma_cap(turma, self.unidade)
        self.assertFalse(ClassGroup.objects.filter(pk=turma.pk).exists())
        self.assertFalse(AlocacaoTurmaDocente.objects.filter(componente_matriz=self.portugues).exists())


class AnosFinaisTests(BaseCap):
    modalidade = niveis.FUND_FINAIS

    def test_aviso_de_area_diferente_nao_bloqueia(self):
        comp = self.componente('Geografia', 80, periodo='6º Ano', area='Ciências Humanas')
        prof = self.professor(1, area_atuacao='Matemática')
        mensagem, linha, _ = services.definir_escolha(comp, self.unidade, str(prof.pk))
        self.assertEqual(linha.docente_id, prof.pk)
        self.assertIn('área', mensagem)

    def test_sem_aviso_quando_area_confere(self):
        comp = self.componente('Geografia', 80, periodo='6º Ano', area='Ciências Humanas')
        prof = self.professor(1, area_atuacao='Ciências Humanas')
        mensagem, _linha, _ = services.definir_escolha(comp, self.unidade, str(prof.pk))
        self.assertNotIn('Atenção', mensagem)

    def test_anos_finais_nao_usa_turma_unica(self):
        self.componente('História', 80, periodo='6º Ano')
        with self.assertRaises(services.AlocacaoError):
            services.criar_turma_cap(self.matriz, self.unidade, '6º Ano')
