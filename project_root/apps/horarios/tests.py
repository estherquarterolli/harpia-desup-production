"""Planejamento de Horários: tempos, serviços (salvar/finalizar), views, permissões e exportação.

Executar com: python manage.py test apps.horarios
(as regras puras ficam em `tests_regras.py`, que não precisa de banco).
"""
import json
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.allocations import services as alloc_services
from apps.core.models import Unidade
from apps.courses import niveis
from apps.courses.models import (
    Course, CourseUnit, CurricularComponent, CurriculumMatrix, MatrixComponent,
)
from apps.professors.models import ContractType, Professor

from . import services
from .models import HorarioAula, PlanejamentoHorario, TempoAula


class BaseHorarios(TestCase):
    """Matriz do ensino superior (turno manhã) com dois componentes já alocados a docentes."""

    def setUp(self):
        self.unidade = Unidade.objects.create(nome='Instituto Superior', sigla='ISU')
        self.curso = Course.objects.create(nome='Pedagogia', sigla='PED', modalidade=niveis.SUPERIOR)
        CourseUnit.objects.create(curso=self.curso, unidade=self.unidade)
        self.matriz = CurriculumMatrix.objects.create(
            curso=self.curso, nome='Matriz Pedagogia', turno='M', is_vigente=True, is_rascunho=False,
        )
        self.matriz.unidades.add(self.unidade)
        self.contrato = ContractType.objects.create(
            nome='Efetivo 40h', max_class_hours=20, max_total_hours=40, max_classes=0,
        )
        self.prof_a = self.professor(1)
        self.prof_b = self.professor(2)
        self.comp_a = self.componente('Didática', 60)       # 60 ÷ 20 = 3 tempos/semana
        self.comp_b = self.componente('Psicologia', 40)     # 40 ÷ 20 = 2 tempos/semana
        alloc_services.definir_escolha(self.comp_a, self.unidade, str(self.prof_a.pk))
        alloc_services.definir_escolha(self.comp_b, self.unidade, str(self.prof_b.pk))
        self.tempos = services.tempos_do_turno(self.unidade, 'M')

    def componente(self, nome, ch, periodo='1'):
        cc = CurricularComponent.objects.create(nome=nome, carga_horaria_padrao=ch)
        return MatrixComponent.objects.create(
            matriz=self.matriz, componente_curricular=cc, periodo=periodo, carga_horaria=ch,
        )

    def professor(self, n):
        return Professor.objects.create(
            id_funcional=f'H{n}', rh_nome=f'Professor H{n}', unidade_principal=self.unidade,
            tipo_contrato=self.contrato,
        )

    def aula(self, comp, docente, dia, tempo, sala=''):
        return {'c': comp.pk, 'd': docente.pk, 'dia': dia, 't': tempo.pk, 'sala': sala}

    def grade_completa(self):
        t = self.tempos
        return (
            [self.aula(self.comp_a, self.prof_a, 2, t[i]) for i in range(3)]
            + [self.aula(self.comp_b, self.prof_b, 3, t[i]) for i in range(2)]
        )


class TemposTests(BaseHorarios):
    def test_migracao_cria_tempos_padrao_para_os_tres_turnos(self):
        for turno in ('M', 'T', 'N'):
            self.assertTrue(
                TempoAula.objects.filter(unidade__isnull=True, turno=turno).exists(), turno
            )

    def test_tempos_do_turno_sao_ordenados_e_com_fim_apos_inicio(self):
        numeros = [t.numero for t in self.tempos]
        self.assertEqual(numeros, sorted(numeros))
        self.assertGreaterEqual(len(self.tempos), 3)
        self.assertTrue(all(t.fim > t.inicio for t in self.tempos))

    def test_unidade_com_tempos_proprios_substitui_os_padroes(self):
        base = self.tempos[0]
        TempoAula.objects.create(
            unidade=self.unidade, turno='M', numero=1, inicio=base.inicio, fim=base.fim,
        )
        proprios = services.tempos_do_turno(self.unidade, 'M')
        self.assertEqual(len(proprios), 1)
        self.assertEqual(proprios[0].unidade_id, self.unidade.pk)
        outra = Unidade.objects.create(nome='Outra', sigla='OUT')
        self.assertGreaterEqual(len(services.tempos_do_turno(outra, 'M')), 3)


class ServicosTests(BaseHorarios):
    def test_dados_da_tela_trazem_componentes_docentes_e_tempos_previstos(self):
        dados = services.montar_dados(self.matriz, self.unidade)
        planos = dados['planos']
        self.assertEqual(len(planos), 1)
        componentes = {c['id']: c for c in planos[0]['componentes']}
        self.assertEqual(componentes[self.comp_a.pk]['previstos'], 3)
        self.assertEqual(componentes[self.comp_b.pk]['previstos'], 2)
        self.assertEqual(componentes[self.comp_a.pk]['docentes'][0]['id'], self.prof_a.pk)
        self.assertEqual(planos[0]['periodo'], '1')

    def test_salvar_rascunho_grava_aulas_e_substitui_na_proxima_gravacao(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        plano, _conflitos, _resumo = services.salvar_rascunho(carga, '1', None, '', self.grade_completa())
        self.assertEqual(plano.status, PlanejamentoHorario.Status.RASCUNHO)
        self.assertEqual(HorarioAula.objects.filter(planejamento=plano).count(), 5)
        services.salvar_rascunho(carga, '1', None, '', self.grade_completa()[:2])
        self.assertEqual(HorarioAula.objects.filter(planejamento=plano).count(), 2)
        self.assertEqual(PlanejamentoHorario.objects.count(), 1)

    def test_itens_invalidos_sao_ignorados(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        lixo = [
            {'c': 999999, 'dia': 2, 't': self.tempos[0].pk},       # componente de outra grade
            {'c': self.comp_a.pk, 'dia': 9, 't': self.tempos[0].pk},  # dia inexistente
            {'c': self.comp_a.pk, 'dia': 2, 't': 999999},          # tempo inexistente
            {'c': 'x'},
        ]
        plano, _c, _r = services.salvar_rascunho(carga, '1', None, '', lixo)
        self.assertEqual(HorarioAula.objects.filter(planejamento=plano).count(), 0)

    def test_mesmo_docente_em_dois_componentes_no_mesmo_tempo_e_conflito_impeditivo(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        t0 = self.tempos[0]
        itens = [
            {'c': self.comp_a.pk, 'd': self.prof_a.pk, 'dia': 2, 't': t0.pk},
            {'c': self.comp_b.pk, 'd': self.prof_a.pk, 'dia': 2, 't': t0.pk},
        ]
        conflitos, _resumo = services.avaliar_grade(carga, '1', None, '', itens)
        self.assertIn('docente_simultaneo', {c['codigo'] for c in conflitos})

    def test_dois_componentes_na_mesma_celula_com_docentes_diferentes_nao_e_conflito_de_docente(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        t0 = self.tempos[0]
        itens = [
            {'c': self.comp_a.pk, 'd': self.prof_a.pk, 'dia': 2, 't': t0.pk},
            {'c': self.comp_b.pk, 'd': self.prof_b.pk, 'dia': 2, 't': t0.pk},
        ]
        conflitos, _resumo = services.avaliar_grade(carga, '1', None, '', itens)
        self.assertNotIn('docente_simultaneo', {c['codigo'] for c in conflitos})

    def test_finalizar_recusa_carga_incompleta_e_mantem_o_rascunho_salvo(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        with self.assertRaises(services.PlanejamentoError) as ctx:
            services.finalizar(carga, '1', None, '', self.grade_completa()[:3])
        self.assertEqual(ctx.exception.status, 409)
        plano = PlanejamentoHorario.objects.get()
        self.assertEqual(plano.status, PlanejamentoHorario.Status.RASCUNHO)
        self.assertEqual(plano.aulas.count(), 3)

    def test_finalizar_e_reabrir_com_carga_completa(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        plano, _c, _r = services.finalizar(carga, '1', None, '', self.grade_completa())
        self.assertEqual(plano.status, PlanejamentoHorario.Status.FINALIZADO)
        self.assertIsNotNone(plano.finalizado_em)
        services.reabrir(plano)
        plano.refresh_from_db()
        self.assertEqual(plano.status, PlanejamentoHorario.Status.RASCUNHO)
        self.assertIsNone(plano.finalizado_em)

    def test_aula_de_outra_matriz_no_mesmo_horario_conflita_com_o_mesmo_docente(self):
        """Validação entre matrizes: o docente já ocupado em outra grade no mesmo tempo."""
        carga = services.CargaMatriz(self.matriz, self.unidade)
        t0 = self.tempos[0]
        services.salvar_rascunho(carga, '1', None, '', [self.aula(self.comp_a, self.prof_a, 2, t0)])

        outra = CurriculumMatrix.objects.create(
            curso=self.curso, nome='Outra matriz', turno='M', is_vigente=True, is_rascunho=False,
        )
        outra.unidades.add(self.unidade)
        cc = CurricularComponent.objects.create(nome='Sociologia', carga_horaria_padrao=40)
        comp_c = MatrixComponent.objects.create(
            matriz=outra, componente_curricular=cc, periodo='1', carga_horaria=40,
        )
        alloc_services.definir_escolha(comp_c, self.unidade, str(self.prof_a.pk))
        carga2 = services.CargaMatriz(outra, self.unidade)
        conflitos, _r = services.avaliar_grade(
            carga2, '1', None, '', [{'c': comp_c.pk, 'd': self.prof_a.pk, 'dia': 2, 't': t0.pk}],
        )
        self.assertIn('docente_simultaneo', {c['codigo'] for c in conflitos})


class ViewsTests(BaseHorarios):
    def setUp(self):
        super().setUp()
        User = get_user_model()
        self.desup = User.objects.create_user(
            'desup@teste.local', 'senha-teste-123', perfil='DESUP',
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.client.force_login(self.desup)
        self.corpo = {'periodo': '1', 'turma_id': None, 'rotulo': '', 'unidade_id': self.unidade.pk}

    def post(self, nome, aulas, **extra):
        corpo = dict(self.corpo, aulas=aulas, **extra)
        return self.client.post(
            reverse(f'horarios:{nome}', args=[self.matriz.pk]) + f'?unidade_id={self.unidade.pk}',
            data=json.dumps(corpo), content_type='application/json',
        )

    def test_exige_login(self):
        self.client.logout()
        resp = self.client.get(reverse('horarios:planejamento', args=[self.matriz.pk]))
        self.assertEqual(resp.status_code, 302)

    def test_pagina_do_planejamento_abre_para_a_desup(self):
        resp = self.client.get(
            reverse('horarios:planejamento', args=[self.matriz.pk]) + f'?unidade_id={self.unidade.pk}'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Matriz Pedagogia')

    def test_coordenador_de_outra_unidade_nao_acessa(self):
        outra = Unidade.objects.create(nome='Outra Unidade', sigla='OUN')
        coord = get_user_model().objects.create_user(
            'coord@teste.local', 'senha-teste-123', perfil='COORDENADOR_UNIDADE', unidade=outra,
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.client.force_login(coord)
        resp = self.client.get(reverse('horarios:planejamento', args=[self.matriz.pk]))
        self.assertEqual(resp.status_code, 403)
        resp = self.post('salvar', self.grade_completa())
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(PlanejamentoHorario.objects.exists())

    def test_validar_nao_grava_nada(self):
        resp = self.post('validar', self.grade_completa())
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        self.assertFalse(PlanejamentoHorario.objects.exists())

    def test_salvar_e_finalizar_e_reabrir(self):
        resp = self.post('salvar', self.grade_completa()[:3])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], PlanejamentoHorario.Status.RASCUNHO)

        resp = self.post('finalizar', self.grade_completa()[:3])
        self.assertEqual(resp.status_code, 409)
        self.assertFalse(resp.json()['ok'])

        resp = self.post('finalizar', self.grade_completa())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], PlanejamentoHorario.Status.FINALIZADO)

        resp = self.post('reabrir', self.grade_completa())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], PlanejamentoHorario.Status.RASCUNHO)

    def test_destinos_devolve_um_estado_por_celula(self):
        resp = self.post('destinos', [], componente=self.comp_a.pk, docente=self.prof_a.pk)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['destinos'])

    def test_exportacoes_xlsx_e_impressao(self):
        self.post('salvar', self.grade_completa())
        base = f'?unidade_id={self.unidade.pk}'
        resp = self.client.get(reverse('horarios:xlsx_matriz', args=[self.matriz.pk]) + base)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('spreadsheetml', resp['Content-Type'])
        from openpyxl import load_workbook

        wb = load_workbook(BytesIO(resp.content))
        self.assertGreaterEqual(len(wb.sheetnames), 1)

        resp = self.client.get(reverse('horarios:imprimir_matriz', args=[self.matriz.pk]) + base)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Didática')


class AlocacaoIntegracaoTests(BaseHorarios):
    """A tela de alocação passa a oferecer o atalho para o planejamento e o resumo por período."""

    def setUp(self):
        super().setUp()
        self.desup = get_user_model().objects.create_user(
            'desup2@teste.local', 'senha-teste-123', perfil='DESUP',
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.client.force_login(self.desup)

    def test_visao_geral_traz_link_do_planejamento_e_periodos(self):
        resp = self.client.get(reverse('alloc_curricular') + f'?unidade_id={self.unidade.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse('horarios:planejamento', args=[self.matriz.pk]))
        card = resp.context['matrizes_cards'][0]
        self.assertEqual([p['periodo'] for p in card['periodos']], ['1'])
        self.assertEqual(card['periodos'][0]['total'], 2)

    def test_detalhe_da_matriz_traz_botao_de_horarios(self):
        resp = self.client.get(
            reverse('alloc_curricular') + f'?unidade_id={self.unidade.pk}&matriz_id={self.matriz.pk}'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Planejamento de horário')
        self.assertContains(resp, 'de=alocacao_matriz')


class ListaPlanejamentoTests(BaseHorarios):
    """Submenu Alocação → Planejamento de horário: matrizes em versão grade de horários."""

    def setUp(self):
        super().setUp()
        self.coord = get_user_model().objects.create_user(
            'coord-lista@teste.local', 'senha-teste-123', perfil='COORDENADOR_UNIDADE',
            unidade=self.unidade, dados_submetidos=True, forcar_troca_senha=False,
        )

    def test_coordenador_ve_as_matrizes_da_unidade(self):
        self.client.force_login(self.coord)
        resp = self.client.get(reverse('horarios:lista'))
        # O submenu abre direto a Visão geral da matriz.
        self.assertRedirects(
            resp, reverse('horarios:planejamento', args=[self.matriz.pk]) + f'?unidade_id={self.unidade.pk}',
            fetch_redirect_response=False,
        )
        resp = self.client.get(reverse('horarios:lista'), {'todas': '1'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Matriz Pedagogia')
        card = resp.context['grupos'][0]['cards'][0]
        self.assertEqual((card['grades'], card['previstos'], card['distribuidos']), (1, 5, 0))
        self.assertEqual(card['situacao'], 'nao_iniciada')

    def test_resumo_conta_tempos_e_grades_finalizadas(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        services.finalizar(carga, carga.periodos[0], None, '', self.grade_completa())
        card = services.resumo_matrizes(self.unidade)[0]['cards'][0]
        self.assertEqual((card['finalizadas'], card['distribuidos'], card['percentual']), (1, 5, 100))
        self.assertEqual(card['situacao'], 'concluida')

    def test_desup_escolhe_a_unidade(self):
        desup = get_user_model().objects.create_user(
            'desup-lista@teste.local', 'senha-teste-123', perfil='DESUP',
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.client.force_login(desup)
        resp = self.client.get(reverse('horarios:lista'))
        self.assertContains(resp, 'Escolha uma unidade')
        resp = self.client.get(reverse('horarios:lista'), {'unidade_id': self.unidade.pk, 'todas': '1'})
        self.assertContains(resp, 'Matriz Pedagogia')

    def test_menu_lateral_tem_o_submenu_de_alocacao(self):
        self.client.force_login(self.coord)
        resp = self.client.get(reverse('horarios:lista'), {'todas': '1'})
        self.assertContains(resp, 'sb-group is-open')
        self.assertContains(resp, 'aria-expanded="true"')
        self.assertContains(resp, reverse('alloc_curricular'))
        self.assertContains(resp, 'Planejamento de horário')

    def test_planejamento_volta_para_a_tela_de_origem(self):
        self.client.force_login(self.coord)
        url = reverse('horarios:planejamento', args=[self.matriz.pk])
        resp = self.client.get(url)
        self.assertEqual(resp.context['voltar']['url'], reverse('alloc_curricular') + f'?unidade_id={self.unidade.pk}')
        resp = self.client.get(url, {'de': 'alocacao_matriz'})
        self.assertIn(f'matriz_id={self.matriz.pk}', resp.context['voltar']['url'])

    def test_planejamento_so_tem_tres_abas(self):
        self.client.force_login(self.coord)
        resp = self.client.get(reverse('horarios:planejamento', args=[self.matriz.pk]))
        html = resp.content.decode()
        for removida in ("'kanban'", "'comparar'", "'calor'", "'pendencias'"):
            self.assertNotIn(removida, html)
        for aba in ("'geral'", "'grade'", "'docentes'"):
            self.assertIn(aba, html)


class BloqueioEGradeAlternativaTests(BaseHorarios):
    """Grade só com a alocação concluída; grade alternativa para componentes com 2 turmas."""

    def setUp(self):
        super().setUp()
        self.desup = get_user_model().objects.create_user(
            'desup-alt@teste.local', 'senha-teste-123', perfil='DESUP',
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.client.force_login(self.desup)
        self.comp_a.refresh_from_db()
        self.periodo = self.comp_a.periodo  # normalizado pelo model (ex.: "1º Período")
        self.corpo = {'periodo': self.periodo, 'turma_id': None, 'rotulo': '', 'unidade_id': self.unidade.pk}

    def post(self, nome, aulas, **extra):
        corpo = dict(self.corpo, aulas=aulas, **extra)
        return self.client.post(
            reverse(f'horarios:{nome}', args=[self.matriz.pk]) + f'?unidade_id={self.unidade.pk}',
            data=json.dumps(corpo), content_type='application/json',
        )

    def test_sem_alocacao_concluida_nao_cria_grade(self):
        alloc_services.definir_escolha(self.comp_b, self.unidade, alloc_services.SEM_PROFESSOR)
        self.assertFalse(services.grade_liberada(self.matriz, self.unidade))
        resp = self.post('salvar', self.grade_completa())
        self.assertEqual(resp.status_code, 409)
        self.assertFalse(PlanejamentoHorario.objects.exists())
        resp = self.client.get(
            reverse('horarios:planejamento', args=[self.matriz.pk]) + f'?unidade_id={self.unidade.pk}'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['bloqueada'])
        self.assertFalse(resp.context['pode_editar'])

    def test_com_alocacao_concluida_libera(self):
        self.assertTrue(services.grade_liberada(self.matriz, self.unidade))
        self.assertEqual(self.post('salvar', self.grade_completa()).status_code, 200)

    def test_grade_alternativa_so_com_os_componentes_da_turma_2(self):
        carga = services.CargaMatriz(self.matriz, self.unidade)
        self.assertIsNone(services.proxima_alternativa(carga, self.periodo))
        prof_c = self.professor(3)
        alloc_services.definir_escolha(
            self.comp_a, self.unidade, str(prof_c.pk), alloc_services.NOVA_LINHA, usuario=self.desup
        )
        resp = self.post('alternativa', [])
        self.assertEqual(resp.status_code, 200)
        plano = PlanejamentoHorario.objects.get(turma_rotulo='Turma 2')
        carga = services.CargaMatriz(self.matriz, self.unidade)
        comps = carga.componentes_da_grade(self.periodo, None, 'Turma 2')
        self.assertEqual([c['id'] for c in comps], [self.comp_a.pk])
        self.assertEqual(comps[0]['docentes'], [{'id': prof_c.pk, 'nome': prof_c.nome}])
        self.assertIsNone(services.proxima_alternativa(carga, self.periodo))
        dados = services.montar_dados(self.matriz, self.unidade)
        self.assertTrue(any(p['alternativa'] for p in dados['planos']))
        # a grade alternativa só aceita o componente da turma 2
        aulas = [self.aula(self.comp_a, prof_c, 4, self.tempos[0]),
                 self.aula(self.comp_b, self.prof_b, 4, self.tempos[1])]
        self.assertEqual(self.post('salvar', aulas, rotulo='Turma 2').status_code, 200)
        self.assertEqual(list(plano.aulas.values_list('componente_matriz_id', flat=True)), [self.comp_a.pk])
        self.assertEqual(self.post('alternativa_excluir', [], rotulo='Turma 2').status_code, 200)
        self.assertFalse(PlanejamentoHorario.objects.filter(turma_rotulo='Turma 2').exists())

    def test_sem_segunda_turma_nao_cria_alternativa(self):
        self.assertEqual(self.post('alternativa', []).status_code, 409)

    def test_turma_em_outro_turno_aparece_na_grade(self):
        linha = self.comp_a.alocacoes_turma_docente.get()
        alloc_services.definir_turno_linha(self.comp_a, self.unidade, linha.pk, 'T')
        carga = services.CargaMatriz(self.matriz, self.unidade)
        comp = next(c for c in carga.componentes_da_grade(self.periodo) if c['id'] == self.comp_a.pk)
        self.assertEqual(comp['outro_turno'], 'Tarde')
