"""Filtros das listagens ficam salvos até o usuário clicar no X."""

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.core import filtros_persistentes as fp


class FuncoesPurasTests(SimpleTestCase):
    campos = ('q', 'status')

    def test_guarda_todos_os_campos_presentes_quando_ha_algum_preenchido(self):
        pares = [('q', 'ana'), ('status', ''), ('page', '2')]
        self.assertEqual(fp.filtros_para_guardar(pares, self.campos), {'q': ['ana'], 'status': ['']})

    def test_tudo_vazio_nao_guarda_nada(self):
        self.assertEqual(fp.filtros_para_guardar([('q', ''), ('status', ' ')], self.campos), {})

    def test_reaplica_sem_sobrescrever_o_que_veio_na_url(self):
        pares = fp.query_com_salvos([('aba', 'tcc'), ('q', 'bia')], {'q': ['ana'], 'status': ['X']})
        self.assertEqual(pares, [('aba', 'tcc'), ('q', 'bia'), ('status', 'X')])

    def test_limpar_mantem_aba_e_descarta_filtros_e_paginacao(self):
        pares = [('aba', 'tcc'), ('q', 'bia'), ('page', '3'), ('limpar_filtros', '1')]
        self.assertEqual(fp.query_sem_filtros(pares, self.campos), [('aba', 'tcc')])


class FiltrosPersistentesFluxoTests(TestCase):
    def setUp(self):
        self.desup = User.objects.create_user(
            email='desup.filtros@harpia.test', password='pw', perfil='DESUP', forcar_troca_senha=False
        )
        self.client.force_login(self.desup)
        self.url = reverse('core:unidade_list')

    def test_filtro_volta_ao_reabrir_a_tela(self):
        self.assertEqual(self.client.get(self.url, {'q': 'faetec', 'status': 'ativa'}).status_code, 200)

        resposta = self.client.get(self.url)

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(resposta['Location'], f'{self.url}?q=faetec&status=ativa')

    def test_x_remove_o_filtro_salvo(self):
        self.client.get(self.url, {'q': 'faetec'})
        pagina = self.client.get(self.url, {'q': 'faetec'})
        self.assertContains(pagina, 'data-limpar-filtros')
        self.assertContains(pagina, 'limpar_filtros=1')

        resposta = self.client.get(self.url, {'limpar_filtros': '1'})

        self.assertRedirects(resposta, self.url, fetch_redirect_response=False)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_escolher_todos_remove_o_filtro(self):
        self.client.get(self.url, {'q': 'faetec'})
        self.client.get(self.url, {'q': '', 'status': ''})
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_htmx_nao_e_redirecionado(self):
        self.client.get(self.url, {'q': 'faetec'})
        resposta = self.client.get(self.url, headers={'HX-Request': 'true'})
        self.assertEqual(resposta.status_code, 200)

    def test_filtro_de_uma_tela_nao_vaza_para_outra(self):
        self.client.get(self.url, {'q': 'faetec'})
        resposta = self.client.get(reverse('core:janela_list'))
        self.assertEqual(resposta.status_code, 200)
