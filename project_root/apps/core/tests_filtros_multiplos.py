"""Filtros de múltipla escolha (checkboxes): 1 ou mais opções por filtro."""

from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.core.filtros_multiplos import valor_unico, valores_filtro
from apps.core.models import Unidade
from apps.professors.models import ContractType, Professor


class ValoresFiltroTests(SimpleTestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def test_ignora_vazio_e_repetidos(self):
        request = self.rf.get('/', {'vinculo': ['', 'EFETIVO', 'EFETIVO', 'CEDIDO']})
        self.assertEqual(valores_filtro(request, 'vinculo'), ['EFETIVO', 'CEDIDO'])

    def test_aceita_virgulas_e_filtra_numericos(self):
        request = self.rf.get('/', {'unidade_id': ['3,4', 'x', '']})
        self.assertEqual(valores_filtro(request, 'unidade_id', numerico=True), ['3', '4'])

    def test_valor_unico(self):
        self.assertEqual(valor_unico(['7']), '7')
        self.assertIsNone(valor_unico(['7', '8']))
        self.assertIsNone(valor_unico([]))


class ListaProfessoresMultiplosFiltrosTests(TestCase):
    def setUp(self):
        self.ua = Unidade.objects.create(nome='Unidade Multi A', sigla='UMA')
        self.ub = Unidade.objects.create(nome='Unidade Multi B', sigla='UMB')
        self.uc = Unidade.objects.create(nome='Unidade Multi C', sigla='UMC')
        contrato = ContractType.objects.create(
            nome='PROFESSOR FAETEC I 40 H', max_class_hours=20, max_total_hours=40, max_classes=4,
        )
        V = Professor.VinculoEmpregaticioChoices
        self.efetivo_a = self._professor('Efetivo A', 'MA', self.ua, contrato, V.EFETIVO)
        self.cedido_b = self._professor('Cedido B', 'MB', self.ub, contrato, V.CEDIDO)
        self.temporario_c = self._professor('Temporario C', 'MC', self.uc, contrato, V.CONTR_TEMPORARIO)
        self.desup = User.objects.create_user(
            email='desup.multi@harpia.test', password='pw', perfil='DESUP', forcar_troca_senha=False,
        )
        self.client.force_login(self.desup)
        self.url = reverse('professors:professor_list')

    def _professor(self, nome, sufixo, unidade, contrato, vinculo):
        return Professor.objects.create(
            id_funcional=f'IDF-{sufixo}', rh_matricula=f'MAT-{sufixo}', rh_nome=nome,
            unidade_principal=unidade, tipo_contrato=contrato, vinculo_empregaticio=vinculo,
        )

    def _ids(self, resposta):
        return {p.pk for p in resposta.context['professores']}

    def test_dois_vinculos_marcados(self):
        resposta = self.client.get(self.url, {'vinculo': ['', 'EFETIVO', 'CEDIDO']})
        self.assertEqual(self._ids(resposta), {self.efetivo_a.pk, self.cedido_b.pk})

    def test_duas_unidades_marcadas(self):
        resposta = self.client.get(self.url, {'unidade_id': ['', self.ua.pk, self.uc.pk]})
        self.assertEqual(self._ids(resposta), {self.efetivo_a.pk, self.temporario_c.pk})

    def test_tudo_desmarcado_mostra_todos(self):
        resposta = self.client.get(self.url, {'vinculo': [''], 'unidade_id': ['']})
        self.assertEqual(
            self._ids(resposta), {self.efetivo_a.pk, self.cedido_b.pk, self.temporario_c.pk}
        )

    def test_filtro_renderiza_checkboxes_marcados(self):
        resposta = self.client.get(self.url, {'vinculo': ['', 'EFETIVO', 'CEDIDO']})
        self.assertContains(resposta, 'data-filtro-multiplo')
        self.assertContains(resposta, 'name="vinculo" value="EFETIVO" checked')
        self.assertContains(resposta, 'name="vinculo" value="CEDIDO" checked')
        self.assertContains(resposta, '2 selecionados')
