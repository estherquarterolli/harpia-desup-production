"""CAP — a partir da 2ª turma de uma etapa, a unidade pede autorização à DESUP.

Executar com: python manage.py test apps.allocations.tests_abertura_turma
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.allocations import services
from apps.core.models import JanelaEntrega, Notificacao, SolicitacaoProfessorExterno as Solicitacao
from apps.core.services import decidir_solicitacao_professor_externo
from apps.courses import niveis
from apps.courses.models import (
    ClassGroup, Course, CourseUnit, CurricularComponent, CurriculumMatrix, MatrixComponent,
)
from apps.core.models import Unidade


class BaseAberturaTurma(TestCase):
    def setUp(self):
        self.unidade = Unidade.objects.create(nome='Instituto CAP', sigla='ISX', oferece_cap=True)
        curso = Course.objects.create(nome='Anos Iniciais', sigla='AI', modalidade=niveis.FUND_INICIAIS)
        CourseUnit.objects.create(curso=curso, unidade=self.unidade)
        self.matriz = CurriculumMatrix.objects.create(
            curso=curso, nome='MC-AI', turno='M', is_vigente=True, is_rascunho=False,
        )
        self.matriz.unidades.add(self.unidade)
        for nome, ch in (('Língua Portuguesa', 400), ('Matemática', 400)):
            cc = CurricularComponent.objects.create(nome=nome, carga_horaria_padrao=ch)
            MatrixComponent.objects.create(
                matriz=self.matriz, componente_curricular=cc, periodo='1º Ano', carga_horaria=ch,
                na_regencia=True,
            )
        hoje = timezone.now().date()
        JanelaEntrega.objects.create(
            semestre=services.semestre_atual(), data_inicio=hoje - timedelta(days=1),
            data_fim=hoje + timedelta(days=5), status=JanelaEntrega.StatusChoices.ABERTO,
        )
        User = get_user_model()
        self.coord = User.objects.create_user(
            'coord@cap.local', 'senha-teste-123', perfil='COORDENADOR_UNIDADE', unidade=self.unidade,
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.desup = User.objects.create_user(
            'desup@cap.local', 'senha-teste-123', perfil='DESUP',
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.url = reverse('criar_turma_cap', args=[self.matriz.pk])

    def post(self, **dados):
        return self.client.post(
            self.url, {'etapa': '1º Ano', **dados},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest', HTTP_ACCEPT='application/json',
        )

    def turmas(self):
        return ClassGroup.objects.filter(matriz_curricular=self.matriz, unidade=self.unidade).count()


class PedidoDaUnidadeTests(BaseAberturaTurma):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.coord)

    def test_primeira_turma_e_aberta_direto(self):
        resp = self.post()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.turmas(), 1)
        self.assertFalse(Solicitacao.objects.exists())

    def test_segunda_turma_sem_justificativa_pede_autorizacao(self):
        self.post()
        resp = self.post()
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(resp.json()['requer_autorizacao'])
        self.assertEqual(self.turmas(), 1)
        self.assertFalse(Solicitacao.objects.exists())

    def test_segunda_turma_vira_solicitacao_para_a_desup(self):
        self.post()
        resp = self.post(justificativa='38 alunos matriculados.')
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['solicitado'])
        self.assertEqual(self.turmas(), 1)  # a turma só abre quando a DESUP aprovar
        pedido = Solicitacao.objects.get()
        self.assertEqual(pedido.tipo, Solicitacao.TipoChoices.TURMA)
        self.assertEqual((pedido.matriz, pedido.etapa), (self.matriz, '1º Ano'))
        self.assertEqual(pedido.status, Solicitacao.StatusChoices.PENDENTE)
        # A DESUP é avisada (notificação sem destinatário nem unidade de destino).
        self.assertTrue(Notificacao.objects.filter(
            unidade_destino__isnull=True, destinatario__isnull=True, titulo__startswith='Pedido de nova turma',
        ).exists())

    def test_nao_duplica_pedido_pendente(self):
        self.post()
        self.post(justificativa='Primeiro pedido.')
        resp = self.post(justificativa='Segundo pedido.')
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Solicitacao.objects.count(), 1)

    def test_tela_marca_etapa_que_precisa_de_autorizacao(self):
        self.post()
        resp = self.client.get(reverse('alloc_curricular'), {'matriz_id': self.matriz.pk})
        self.assertContains(resp, 'data-requer-autorizacao="true"')
        self.post(justificativa='Mais alunos.')
        resp = self.client.get(reverse('alloc_curricular'), {'matriz_id': self.matriz.pk})
        self.assertContains(resp, 'Aguardando DESUP')


class DecisaoDaDesupTests(BaseAberturaTurma):
    def setUp(self):
        super().setUp()
        services.criar_turma_cap(self.matriz, self.unidade, '1º Ano')
        self.pedido = services.solicitar_abertura_turma(
            self.matriz, self.unidade, '1º Ano', 'Turma lotada.', self.coord
        )

    def decidir(self, decisao, motivo=''):
        request = RequestFactory().post('/')
        request.user = self.desup
        return decidir_solicitacao_professor_externo(
            request=request, solicitacao_id=self.pedido.pk, decisao=decisao, motivo=motivo,
        )

    def test_aprovar_cria_a_turma_e_avisa_a_unidade(self):
        self.decidir(Solicitacao.StatusChoices.APROVADA)
        self.assertEqual(self.turmas(), 2)
        self.assertTrue(ClassGroup.objects.filter(identificador='ISX 1º Ano B').exists())
        aviso = Notificacao.objects.filter(unidade_destino=self.unidade).latest('pk')
        self.assertIn('ISX 1º Ano B', aviso.mensagem)

    def test_recusar_nao_cria_turma(self):
        self.decidir(Solicitacao.StatusChoices.RECUSADA, 'Sem sala disponível.')
        self.assertEqual(self.turmas(), 1)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.status, Solicitacao.StatusChoices.RECUSADA)

    def test_falha_ao_abrir_turma_desfaz_a_aprovacao(self):
        # A matriz deixa de ser de turma com professor único: a turma não pode ser aberta.
        Course.objects.filter(pk=self.matriz.curso_id).update(modalidade=niveis.SUPERIOR)
        with self.assertRaises(ValidationError):
            self.decidir(Solicitacao.StatusChoices.APROVADA)
        self.pedido.refresh_from_db()
        self.assertEqual(self.pedido.status, Solicitacao.StatusChoices.PENDENTE)

    def test_desup_abre_turma_extra_direto(self):
        self.client.force_login(self.desup)
        resp = self.client.post(
            self.url, {'etapa': '1º Ano', 'unidade_id': self.unidade.pk},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest', HTTP_ACCEPT='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.turmas(), 2)

    def test_lista_da_desup_mostra_o_pedido_de_turma(self):
        self.client.force_login(self.desup)
        resp = self.client.get(reverse('core:solicitacao_professor_list'), {'tipo': 'TURMA'})
        self.assertContains(resp, 'Nova turma: 1º Ano — MC-AI')
        self.assertContains(resp, 'Abertura de turma adicional')


class ComponenteBase(TestCase):
    """Matriz sem regente com um componente e uma turma (linha) já declarada."""
    modalidade = niveis.MEDIO

    def setUp(self):
        self.unidade = Unidade.objects.create(nome='Instituto Superior', sigla='ISU')
        curso = Course.objects.create(nome='Pedagogia', sigla='PED', modalidade=self.modalidade)
        CourseUnit.objects.create(curso=curso, unidade=self.unidade)
        self.matriz = CurriculumMatrix.objects.create(
            curso=curso, nome='MC-PED', turno='N', is_vigente=True, is_rascunho=False,
        )
        self.matriz.unidades.add(self.unidade)
        cc = CurricularComponent.objects.create(nome='Didática', carga_horaria_padrao=60)
        self.comp = MatrixComponent.objects.create(
            matriz=self.matriz, componente_curricular=cc, periodo='1', carga_horaria=60,
        )
        User = get_user_model()
        self.coord = User.objects.create_user(
            'coord@isu.local', 'senha-teste-123', perfil='COORDENADOR_UNIDADE', unidade=self.unidade,
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.desup = User.objects.create_user(
            'desup@isu.local', 'senha-teste-123', perfil='DESUP',
            dados_submetidos=True, forcar_troca_senha=False,
        )
        services.definir_escolha(self.comp, self.unidade, services.SEM_PROFESSOR, None, usuario=self.coord)

    def linhas(self):
        return self.comp.alocacoes_turma_docente.count()


class TurmaPorComponenteTests(ComponenteBase):
    """Anos finais / Ensino Médio (sem regente): 2ª turma do componente só com a DESUP."""

    def test_unidade_nao_abre_segunda_turma_sozinha(self):
        with self.assertRaises(services.AlocacaoError) as ctx:
            services.definir_escolha(
                self.comp, self.unidade, services.SEM_PROFESSOR, services.NOVA_LINHA, usuario=self.coord
            )
        self.assertTrue(ctx.exception.requer_autorizacao)
        self.assertEqual(self.linhas(), 1)

    def test_pedido_aprovado_abre_a_turma(self):
        pedido = services.solicitar_turma_componente(self.comp, self.unidade, 'Turma lotada.', self.coord)
        self.assertEqual(pedido.quantidade_turmas, 2)
        request = RequestFactory().post('/')
        request.user = self.desup
        decidir_solicitacao_professor_externo(
            request=request, solicitacao_id=pedido.pk, decisao=Solicitacao.StatusChoices.APROVADA,
        )
        self.assertEqual(self.linhas(), 2)
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.quantidade_turmas, 2)
        self.assertEqual(services.limite_turmas_componente(self.comp, self.unidade), 2)

    def test_desup_abre_turma_extra_direto(self):
        services.definir_escolha(
            self.comp, self.unidade, services.SEM_PROFESSOR, services.NOVA_LINHA, usuario=self.desup
        )
        self.assertEqual(self.linhas(), 2)


class TurmaNoEnsinoSuperiorTests(ComponenteBase):
    """Ensino superior: a unidade abre a 2ª turma sem pedir à DESUP."""
    modalidade = niveis.SUPERIOR

    def test_unidade_nao_abre_segunda_turma_sozinha(self):
        services.definir_escolha(
            self.comp, self.unidade, services.SEM_PROFESSOR, services.NOVA_LINHA, usuario=self.coord
        )
        self.assertEqual(self.linhas(), 2)
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.quantidade_turmas, 2)

    def test_pedido_aprovado_abre_a_turma(self):
        with self.assertRaises(services.AlocacaoError):
            services.solicitar_turma_componente(self.comp, self.unidade, 'Turma lotada.', self.coord)


class TurnoDeOfertaTests(ComponenteBase):
    """Cada linha é uma turma; a turma pode ser oferecida em outro turno."""
    modalidade = niveis.SUPERIOR

    def test_turma_em_outro_turno_e_volta_ao_da_matriz(self):
        linha = self.comp.alocacoes_turma_docente.get()
        msg, linha = services.definir_turno_linha(self.comp, self.unidade, linha.pk, 'm')
        self.assertEqual(linha.turno, 'M')
        self.assertIn('manhã', msg)
        _msg, linha = services.definir_turno_linha(self.comp, self.unidade, linha.pk, 'N')
        self.assertEqual(linha.turno, '')  # N é o turno da matriz

    def test_turno_invalido(self):
        linha = self.comp.alocacoes_turma_docente.get()
        with self.assertRaises(services.AlocacaoError):
            services.definir_turno_linha(self.comp, self.unidade, linha.pk, 'X')

    def test_remover_turma_ajusta_a_quantidade(self):
        _msg, nova, _ = services.definir_escolha(
            self.comp, self.unidade, services.SEM_PROFESSOR, services.NOVA_LINHA, usuario=self.desup
        )
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.quantidade_turmas, 2)
        services.remover_linha(self.comp, self.unidade, nova.pk)
        self.comp.refresh_from_db()
        self.assertEqual(self.comp.quantidade_turmas, 1)
