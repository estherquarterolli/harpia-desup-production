"""Painel da DESUP: as novidades da v2 podem ser criadas, alteradas e excluídas.

Ed. Infantil / Casa da Criança (curso da unidade), turno de oferta da turma e os
mesmos campos no painel de administração.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.allocations import services as alloc_services
from apps.allocations.models import AlocacaoTurmaDocente
from apps.core.models import Unidade
from apps.courses import niveis
from apps.courses.models import (
    Course, CourseUnit, CurricularComponent, CurriculumMatrix, MatrixComponent,
)


class PainelDesupV2Tests(TestCase):
    def setUp(self):
        self.unidade = Unidade.objects.create(nome='Instituto CAP', sigla='ICAP', oferece_cap=True)
        User = get_user_model()
        self.desup = User.objects.create_user(
            'desup-v2@teste.local', 'senha-teste-123', perfil='DESUP',
            dados_submetidos=True, forcar_troca_senha=False,
        )
        self.client.force_login(self.desup)

    def test_desup_cria_altera_e_exclui_curso_da_casa_da_crianca(self):
        url_add = reverse('core:curso_create', kwargs={'unidade_pk': self.unidade.pk})
        form = self.client.get(url_add)
        self.assertContains(form, niveis.CASA_CRIANCA)
        resp = self.client.post(url_add, {'nome': 'Casa da Criança', 'sigla': 'CC', 'modalidade': niveis.CASA_CRIANCA})
        self.assertEqual(resp.status_code, 302)
        curso = Course.objects.get(sigla='CC')
        self.assertEqual(curso.modalidade, niveis.CASA_CRIANCA)
        vinculo = CourseUnit.objects.get(curso=curso, unidade=self.unidade)

        url_edit = reverse('core:curso_update', kwargs={'unidade_pk': self.unidade.pk, 'pk': vinculo.pk})
        resp = self.client.post(url_edit, {'nome': 'Casa da Criança', 'sigla': 'CC', 'modalidade': niveis.INFANTIL})
        self.assertEqual(resp.status_code, 302)
        curso.refresh_from_db()
        self.assertEqual(curso.modalidade, niveis.INFANTIL)

        url_del = reverse('core:curso_delete', kwargs={'unidade_pk': self.unidade.pk, 'pk': vinculo.pk})
        self.client.post(url_del)
        self.assertFalse(CourseUnit.objects.filter(pk=vinculo.pk).exists())

    def test_desup_muda_o_turno_da_turma_pela_tela(self):
        curso = Course.objects.create(nome='Ensino Médio', sigla='EM', modalidade=niveis.MEDIO)
        CourseUnit.objects.create(curso=curso, unidade=self.unidade)
        matriz = CurriculumMatrix.objects.create(curso=curso, nome='MC-EM', turno='M', is_vigente=True, is_rascunho=False)
        matriz.unidades.add(self.unidade)
        cc = CurricularComponent.objects.create(nome='Educação Física', carga_horaria_padrao=80)
        comp = MatrixComponent.objects.create(matriz=matriz, componente_curricular=cc, periodo='1', carga_horaria=80)
        alloc_services.definir_escolha(comp, self.unidade, alloc_services.SEM_PROFESSOR)
        linha = AlocacaoTurmaDocente.objects.get(componente_matriz=comp)
        url = reverse('alocar_docente_componente', kwargs={'pk': comp.pk})
        resp = self.client.post(
            url, {'acao': 'turno', 'linha_id': linha.pk, 'turno': 'T', 'unidade_id': self.unidade.pk},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()['turno'], 'T')
        linha.refresh_from_db()
        self.assertEqual(linha.turno, 'T')
        # DESUP abre a 2ª turma direto (nova linha = Turma 2) e a exclui.
        _msg, nova, _ = alloc_services.definir_escolha(
            comp, self.unidade, alloc_services.SEM_PROFESSOR, alloc_services.NOVA_LINHA, usuario=self.desup
        )
        resp = self.client.post(
            url, {'acao': 'remover', 'linha_id': nova.pk, 'unidade_id': self.unidade.pk},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(AlocacaoTurmaDocente.objects.filter(componente_matriz=comp).count(), 1)

    def test_painel_de_administracao_traz_os_novos_campos(self):
        admin = get_user_model().objects.create_superuser('root-v2@teste.local', 'senha-teste-123')
        self.client.force_login(admin)
        resp = self.client.get('/admin/courses/course/add/')
        self.assertContains(resp, niveis.CASA_CRIANCA)
        curso = Course.objects.create(nome='Ensino Médio', sigla='EM2', modalidade=niveis.MEDIO)
        CourseUnit.objects.create(curso=curso, unidade=self.unidade)
        matriz = CurriculumMatrix.objects.create(curso=curso, nome='MC-EM2', turno='M', is_vigente=True, is_rascunho=False)
        matriz.unidades.add(self.unidade)
        cc = CurricularComponent.objects.create(nome='Arte', carga_horaria_padrao=40)
        comp = MatrixComponent.objects.create(matriz=matriz, componente_curricular=cc, periodo='1', carga_horaria=40)
        alloc_services.definir_escolha(comp, self.unidade, alloc_services.SEM_PROFESSOR)
        linha = AlocacaoTurmaDocente.objects.get(componente_matriz=comp)
        resp = self.client.get(f'/admin/allocations/alocacaoturmadocente/{linha.pk}/change/')
        self.assertContains(resp, 'name="turno"')
        resp = self.client.get('/admin/extra_curricular/pendenciaextra/add/')
        self.assertContains(resp, 'tipo_licenca')
