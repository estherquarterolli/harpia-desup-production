from datetime import date, timedelta
from io import BytesIO

from django.test import Client
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.accounts.models import User
from apps.allocations.models import AlocacaoCurricular, AlocacaoTurmaDocente, Carencia
from apps.allocations.services import semestre_atual
from apps.courses.models import CourseUnit
from apps.horarios.models import PlanejamentoHorario
from apps.horarios.tests import BaseHorarios
from .models import ExcecaoCargaUnidade, OcupacaoEquipeDiretiva, TipoCargoDiretivo, Unidade
from .relatorios import BLOCOS, META_INDISPONIVEL, montar_relatorio


class RelatoriosTests(BaseHorarios):
    def setUp(self):
        super().setUp()
        self.atual = semestre_atual()
        self.outra = Unidade.objects.create(nome='Campus Leste', sigla='LESTE')
        self.desup = User.objects.create_user(email='relatorios@example.test', perfil='DESUP',
                                              dados_submetidos=True, forcar_troca_senha=False)
        self.client.force_login(self.desup)
        self.url = reverse('core:exportar_relatorio_desup')
        self.pagina = reverse('core:relatorios_desup')
        self.dados = {'semestre': self.atual, 'blocos': list(BLOCOS), 'unidades': [self.unidade.pk], 'formato': 'xlsx'}

    def rat(self, inicio, fim=None, **campos):
        return ExcecaoCargaUnidade.objects.create(
            unidade=self.unidade, professor=self.prof_a, horas_adicionais=8, data_inicio=inicio,
            data_fim=fim, solicitado_por=self.desup, status=campos.pop('status', 'APROVADA'), **campos,
        )

    def test_acesso_pagina_download_e_validacao(self):
        self.assertContains(self.client.get(self.pagina), 'Escolha as informações')
        self.assertEqual(self.client.get(self.url).status_code, 405)
        for invalido in ({'semestre': '2026.9'}, {'semestre': '9999.1'}, {'unidades': [99999]},
                         {'unidades': []}, {'blocos': []}, {'blocos': ['outros']}, {'formato': 'exe'}):
            with self.subTest(invalido=invalido):
                resposta = self.client.post(self.url, self.dados | invalido, HTTP_ACCEPT='application/json')
                self.assertEqual(resposta.status_code, 400)
                self.assertIn('erro', resposta.json())
        anonimo = Client()
        self.assertEqual(anonimo.get(self.pagina).status_code, 302)
        self.assertEqual(anonimo.post(self.url, self.dados).status_code, 302)
        unidade = User.objects.create_user(email='unidade-relatorio@example.test', perfil='COORDENADOR_UNIDADE',
                                           unidade=self.outra, dados_submetidos=True, forcar_troca_senha=False)
        self.client.force_login(unidade)
        self.assertEqual(self.client.get(self.pagina).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.dados).status_code, 403)

    def test_rat_que_atravessa_semestre_e_tipos_no_excel(self):
        inicio = date(timezone.localdate().year-1, 7, 1)
        self.rat(inicio, ingresso_externo=True)
        self.rat(inicio, status='PENDENTE')
        self.rat(inicio, fim=inicio+timedelta(days=5))
        resp = self.client.post(self.url, self.dados | {'blocos': ['rat']})
        wb = load_workbook(BytesIO(resp.content))
        self.assertEqual(wb.sheetnames, ['Resumo', 'RAT'])
        self.assertEqual(wb['RAT'].max_row, 5)
        self.assertEqual(wb['RAT']['C5'].value, 'Ingresso externo')
        self.assertEqual(wb['RAT']['D5'].value, 8)
        self.assertEqual(wb['RAT']['E5'].value.date(), inicio)
        self.assertEqual(wb['RAT'].auto_filter.ref, 'A4:F5')

    def test_impressao_usa_recorte_do_formulario_com_excel_selecionado(self):
        self.assertContains(self.client.get(self.pagina), 'Imprimir relatório')
        self.rat(timezone.localdate())
        resposta = self.client.post(self.url, self.dados | {'acao': 'imprimir', 'blocos': ['rat']})
        self.assertTemplateUsed(resposta, 'core/relatorios_impressao.html')
        self.assertContains(resposta, self.prof_a.nome)
        self.assertContains(resposta, self.unidade.nome)
        self.assertNotContains(resposta, self.outra.nome)
        self.assertNotContains(resposta, 'Carga por professor')
        self.assertNotIn('Content-Disposition', resposta)
        erro = self.client.post(self.url, self.dados | {'acao': 'imprimir', 'unidades': []})
        self.assertEqual(erro.status_code, 400)

    def test_saldo_na_rede_e_compartilhamento(self):
        oferta = AlocacaoCurricular.objects.create(
            curso=CourseUnit.objects.create(curso=self.curso, unidade=self.outra), unidade=self.outra,
            turno='T', semestre=self.atual,
        )
        AlocacaoTurmaDocente.objects.create(alocacao_curricular=oferta, componente_matriz=self.comp_b, docente=self.prof_a)
        self.contrato.max_class_hours = 5
        self.contrato.save()
        grupo = montar_relatorio([self.unidade], self.atual, ['carga', 'pendencias']).unidades[0]
        self.assertEqual(grupo.linhas['carga'][0][1:], (5, 5, 3, 3, 'Carga completa'))
        self.assertTrue(all(row[1] != self.prof_a.nome for row in grupo.linhas['pendencias']))
        self.comp_a.compartilhado = True
        self.comp_a.save()
        AlocacaoTurmaDocente.objects.create(alocacao_curricular=oferta, componente_matriz=self.comp_a, docente=self.prof_a)
        grupos = montar_relatorio([self.unidade, self.outra], self.atual, ['carga']).unidades
        self.assertEqual(sum(g.linhas['carga'][0][4] for g in grupos), 5)
        self.assertTrue(all(g.linhas['carga'][0][2:4] == (5, 5) for g in grupos))
        self.assertEqual(sum(row[5] for g in grupos for row in g.linhas['atividades'] if row[0] == self.prof_a.nome), 5)

    def test_historico_matriz_arquivada_e_meta_documentada(self):
        ano = timezone.localdate().year - 1
        semestre = f'{ano}.2'
        AlocacaoCurricular.objects.update(semestre=semestre)
        self.matriz.is_vigente = False
        self.matriz.save()
        self.rat(date(ano, 5, 1), date(ano, 12, 31), ingresso_externo=True)
        grupo = montar_relatorio([self.unidade], semestre, ['carga', 'pendencias']).unidades[0]
        a, b = grupo.linhas['carga']
        self.assertEqual(a[1:3], (8, 3))
        self.assertEqual(b[1:3], (None, 2))
        self.assertEqual(b[-1], META_INDISPONIVEL)
        self.assertEqual(grupo.linhas['indicadores'], [(1, 0, 0, 0, 1)])

    def test_situacao_exibe_diferenca_entre_meta_e_total_na_rede(self):
        self.contrato.max_class_hours = 10
        self.contrato.save()
        self.comp_a.carga_horaria_semanal = 11
        self.comp_a.save()
        dados = self.dados | {'blocos': ['carga']}
        wb = load_workbook(BytesIO(self.client.post(self.url, dados).content))
        ws = wb['Carga por professor']
        self.assertEqual(ws['C5'].value, 10)
        self.assertEqual(ws['D5'].value, 11)
        self.assertEqual(ws['G5'].value, 'Excesso de 1,00 h')
        self.assertEqual(ws['G6'].value, 'Falta de 8,00 h')
        self.assertEqual(ws['G5'].fill.fgColor.rgb, '00FEE2E2')
        self.assertEqual(ws['G6'].fill.fgColor.rgb, '00FEF3C7')
        self.assertTrue(ws['G5'].font.bold)
        impressao = self.client.post(self.url, dados | {'acao': 'imprimir'})
        self.assertContains(impressao, 'Excesso de 1,00 h')
        self.assertContains(impressao, 'Total na rede (h)')
        self.assertContains(impressao, 'class="badge-carga"', count=2)

    def test_carencia_declarada_e_diretivo_em_sala(self):
        self.componente('Sem preenchimento', 60)
        cargo = TipoCargoDiretivo.objects.create(nome='Diretor do instituto', codigo='DIR_REL')
        OcupacaoEquipeDiretiva.objects.create(cargo=cargo, professor=self.prof_a, unidade=self.unidade,
                                              data_inicio=timezone.localdate(), carga_reducao_horas=18)
        linha = AlocacaoTurmaDocente.objects.create(alocacao_curricular=AlocacaoCurricular.objects.get(),
                                                    componente_matriz=self.comp_b)
        carencia = Carencia.objects.create(alocacao_turma_docente=linha)
        grupo = montar_relatorio([self.unidade], self.atual, ['pendencias']).unidades[0]
        self.assertEqual(grupo.linhas['indicadores'], [(1, 1, 1, 1, 0)])
        self.assertNotIn('Sem preenchimento', str(grupo.linhas['pendencias']))
        carencia.status = Carencia.StatusChoices.RESOLVIDA
        carencia.save()
        self.assertEqual(montar_relatorio([self.unidade], self.atual, ['pendencias']).unidades[0].linhas['indicadores'][0][3], 0)

    def test_grade_finalizada_e_unidade_sem_dados_nos_dois_formatos(self):
        from apps.horarios import services
        carga = services.CargaMatriz(self.matriz, self.unidade)
        services.finalizar(carga, carga.periodos[0], None, '', self.grade_completa())
        PlanejamentoHorario.objects.create(unidade=self.unidade, matriz=self.matriz, periodo='RASCUNHO',
                                          ano_semestre=self.atual, turno='M')
        dados = self.dados | {'unidades': [self.outra.pk, self.unidade.pk]}
        wb = load_workbook(BytesIO(self.client.post(self.url, dados).content))
        self.assertEqual(len(wb.sheetnames), 7)
        self.assertNotIn('RASCUNHO', str(wb.sheetnames))
        grade = wb.worksheets[-1]
        self.assertIn('Pedagogia', grade['A2'].value)
        self.assertIn('Didática', [cell.value for row in grade for cell in row])
        self.assertEqual(wb['Resumo']['E5'].value, 0)
        self.assertEqual(wb['Resumo']['E6'].value, 1)
        pdf = self.client.post(self.url, dados | {'formato': 'pdf'})
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF-'))
        self.assertIn('.pdf"', pdf['Content-Disposition'])
        impressao = self.client.post(self.url, dados | {'blocos': ['calendario'], 'acao': 'imprimir'})
        self.assertContains(impressao, 'class="grade"', count=1)
        self.assertContains(impressao, 'Didática')
        self.assertContains(impressao, 'Nenhuma grade finalizada no semestre.', count=1)
        self.assertNotContains(impressao, 'RASCUNHO')
