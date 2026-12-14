import json

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from apps.accounts.mixins import PerfilRequiredMixin
from apps.core.models import Unidade
from apps.core.services import can_user_edit_within_window
from apps.courses.models import CurriculumMatrix

from . import exportacao, services
from .models import PlanejamentoHorario

PERFIS = ['DESUP', 'COORDENADOR_UNIDADE']


def _unidade_permitida(request, matriz, unidade_id=None):
    """Unidade alvo: a do coordenador (se a matriz a inclui) ou a escolhida pela DESUP."""
    user = request.user
    unidades = matriz.unidades.filter(status=True)
    if user.perfil == 'COORDENADOR_UNIDADE' and not user.is_superuser:
        if not user.unidade_id:
            return None
        return unidades.filter(pk=user.unidade_id).first()
    if str(unidade_id or '').isdigit():
        return unidades.filter(pk=int(unidade_id)).first()
    return unidades.order_by('nome').first()


def _matriz_e_unidade(request, pk):
    matriz = get_object_or_404(CurriculumMatrix.objects.select_related('curso'), pk=pk)
    unidade_id = request.GET.get('unidade_id') or request.POST.get('unidade_id')
    if request.method == 'POST' and request.content_type == 'application/json':
        unidade_id = unidade_id or _corpo(request).get('unidade_id')
    return matriz, _unidade_permitida(request, matriz, unidade_id)


def _corpo(request):
    cache = getattr(request, '_corpo_json', None)
    if cache is None:
        try:
            cache = json.loads(request.body.decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            cache = {}
        request._corpo_json = cache
    return cache


def _json_erro(mensagem, status=400):
    return JsonResponse({'ok': False, 'message': mensagem}, status=status)


def _identidade(corpo):
    turma_id = corpo.get('turma_id')
    turma_id = int(turma_id) if str(turma_id or '').isdigit() else None
    return str(corpo.get('periodo') or ''), turma_id, str(corpo.get('rotulo') or '').strip()


class ListaMatrizesView(LoginRequiredMixin, PerfilRequiredMixin, TemplateView):
    """Entrada do submenu Alocação → Planejamento de horário: as matrizes da
    unidade em versão "grade de horários" (andamento das grades semanais)."""
    template_name = 'horarios/lista.html'
    allowed_profiles = PERFIS
    CHAVE_SESSAO = 'horarios_ultima_matriz'

    def get(self, request, *args, **kwargs):
        # O submenu abre direto a Visão geral do planejamento (última matriz usada,
        # ou a primeira da unidade). `?todas=1` mostra a lista de matrizes.
        if not request.GET.get('todas'):
            user = request.user
            if user.perfil == 'COORDENADOR_UNIDADE' and not user.is_superuser:
                unidade_id = user.unidade_id
            else:
                unidade_id = request.GET.get('unidade_id', '')
                unidade_id = int(unidade_id) if str(unidade_id).isdigit() else None
            if unidade_id:
                matrizes = CurriculumMatrix.objects.filter(
                    unidades__id=unidade_id, is_vigente=True
                ).order_by('curso__nome', 'turno', 'nome').distinct()
                ultima = request.session.get(self.CHAVE_SESSAO)
                matriz = (matrizes.filter(pk=ultima).first() if ultima else None) or matrizes.first()
                if matriz is not None:
                    return redirect(
                        reverse('horarios:planejamento', args=[matriz.pk]) + f'?unidade_id={unidade_id}'
                    )
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        unidades = Unidade.objects.filter(status=True).order_by('nome')
        if user.perfil == 'COORDENADOR_UNIDADE' and not user.is_superuser:
            unidade = unidades.filter(pk=user.unidade_id).first() if user.unidade_id else None
        else:
            unidade_id = self.request.GET.get('unidade_id', '')
            unidade = unidades.filter(pk=int(unidade_id)).first() if unidade_id.isdigit() else None
        grupos = services.resumo_matrizes(unidade) if unidade is not None else []
        cards = [c for g in grupos for c in g['cards']]
        context.update({
            'unidades': unidades,
            'unidade': unidade,
            'grupos': grupos,
            'total_matrizes': len(cards),
            'semestre': services.semestre_atual(),
            'eh_desup': user.is_superuser or user.perfil == 'DESUP',
        })
        return context


class PlanejamentoView(LoginRequiredMixin, PerfilRequiredMixin, TemplateView):
    """Tela única do Planejamento de Horários (todos os modos usam o mesmo conjunto de dados)."""
    template_name = 'horarios/planejamento.html'
    allowed_profiles = PERFIS

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        request = self.request
        matriz, unidade = _matriz_e_unidade(request, kwargs['pk'])
        if unidade is None:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied('Sem permissão para planejar horários desta matriz.')
        dados = services.montar_dados(matriz, unidade)
        bloqueada = not services.grade_liberada(matriz, unidade)
        request.session[ListaMatrizesView.CHAVE_SESSAO] = matriz.pk
        base = f'?unidade_id={unidade.pk}'
        urls = {
            'validar': reverse('horarios:validar', args=[matriz.pk]),
            'destinos': reverse('horarios:destinos', args=[matriz.pk]),
            'salvar': reverse('horarios:salvar', args=[matriz.pk]),
            'finalizar': reverse('horarios:finalizar', args=[matriz.pk]),
            'reabrir': reverse('horarios:reabrir', args=[matriz.pk]),
            'alternativa': reverse('horarios:alternativa', args=[matriz.pk]),
            'alternativa_excluir': reverse('horarios:alternativa_excluir', args=[matriz.pk]),
            'xlsx_matriz': reverse('horarios:xlsx_matriz', args=[matriz.pk]) + base,
            'imprimir_matriz': reverse('horarios:imprimir_matriz', args=[matriz.pk]) + base,
            'xlsx_plano': reverse('horarios:xlsx_plano', args=[0]).replace('/0/', '/__ID__/'),
            'imprimir_plano': reverse('horarios:imprimir_plano', args=[0]).replace('/0/', '/__ID__/'),
            'alocacao': reverse('alloc_curricular') + f'?unidade_id={unidade.pk}&matriz_id={matriz.pk}',
            'lista': reverse('horarios:lista') + f'?unidade_id={unidade.pk}&todas=1',
        }
        # Voltar "para a aba anterior": a alocação (lista ou matriz) quando veio de
        # lá; senão, a lista do Planejamento de horário.
        origem = request.GET.get('de', '')
        if origem == 'alocacao_matriz':
            voltar = {'url': urls['alocacao'], 'rotulo': 'Voltar à alocação desta matriz'}
        elif origem == 'alocacao':
            voltar = {
                'url': reverse('alloc_curricular') + f'?unidade_id={unidade.pk}',
                'rotulo': 'Voltar à Alocação Curricular',
            }
        else:
            voltar = {
                'url': reverse('alloc_curricular') + f'?unidade_id={unidade.pk}',
                'rotulo': 'Voltar à Alocação Curricular',
            }
        context.update({
            'matriz': matriz,
            'unidade': unidade,
            'dados': dados,
            'urls': urls,
            'voltar': voltar,
            'matrizes_unidade': CurriculumMatrix.objects.filter(
                unidades=unidade, is_vigente=True
            ).order_by('curso__nome', 'turno', 'nome').distinct(),
            'pode_editar': can_user_edit_within_window(request.user, unidade) and not bloqueada,
            'bloqueada': bloqueada,
            'modo_inicial': request.GET.get('modo', 'geral'),
            'plano_inicial': request.GET.get('plano', ''),
            'unidade_id': unidade.pk,
        })
        return context


class _GradeJsonView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Base dos endpoints JSON da grade: resolve matriz/unidade e a carga de dados."""
    allowed_profiles = PERFIS
    exige_edicao = False

    def post(self, request, pk):
        matriz, unidade = _matriz_e_unidade(request, pk)
        if unidade is None:
            return _json_erro('Sem permissão para esta matriz/unidade.', 403)
        if self.exige_edicao and not can_user_edit_within_window(request.user, unidade):
            return _json_erro(
                'Janela de entrega fechada: o horário não pode ser alterado agora.', 403
            )
        if self.exige_edicao and not services.grade_liberada(matriz, unidade):
            return _json_erro('Conclua a alocação desta matriz antes de montar a grade.', 409)
        try:
            carga = services.CargaMatriz(matriz, unidade)
            return self.processar(request, carga, _corpo(request))
        except services.PlanejamentoError as erro:
            return _json_erro(erro.mensagem, erro.status)

    def processar(self, request, carga, corpo):  # pragma: no cover - implementado nas subclasses
        raise NotImplementedError

    @staticmethod
    def _plano_existente(carga, periodo, turma_id, rotulo):
        return services.obter_plano(carga, periodo, turma_id, rotulo)


class ValidarGradeView(_GradeJsonView):
    def processar(self, request, carga, corpo):
        periodo, turma_id, rotulo = _identidade(corpo)
        plano = self._plano_existente(carga, periodo, turma_id, rotulo)
        conflitos, resumo = services.avaliar_grade(
            carga, periodo, turma_id, rotulo, corpo.get('aulas'), plano
        )
        return JsonResponse({'ok': True, 'conflitos': conflitos, 'resumo': resumo})


class DestinosView(_GradeJsonView):
    """Cor de cada célula para o componente em arraste (verde/amarelo/vermelho/cinza)."""

    def processar(self, request, carga, corpo):
        periodo, turma_id, rotulo = _identidade(corpo)
        plano = self._plano_existente(carga, periodo, turma_id, rotulo)
        destinos = services.destinos_do_candidato(
            carga, periodo, turma_id, rotulo, corpo.get('aulas'),
            corpo.get('componente'), corpo.get('docente'), plano,
        )
        return JsonResponse({'ok': True, 'destinos': destinos})


def _retorno_plano(plano, conflitos, resumo):
    return JsonResponse({
        'ok': True,
        'plano_id': plano.pk,
        'status': plano.status,
        'atualizado_em': f'{timezone.localtime(plano.atualizado_em):%d/%m/%Y %H:%M}',
        'conflitos': conflitos,
        'resumo': resumo,
    })


class SalvarGradeView(_GradeJsonView):
    exige_edicao = True

    def processar(self, request, carga, corpo):
        periodo, turma_id, rotulo = _identidade(corpo)
        plano, conflitos, resumo = services.salvar_rascunho(
            carga, periodo, turma_id, rotulo, corpo.get('aulas'), request.user
        )
        return _retorno_plano(plano, conflitos, resumo)


class FinalizarGradeView(_GradeJsonView):
    exige_edicao = True

    def processar(self, request, carga, corpo):
        periodo, turma_id, rotulo = _identidade(corpo)
        plano, conflitos, resumo = services.finalizar(
            carga, periodo, turma_id, rotulo, corpo.get('aulas'), request.user
        )
        return _retorno_plano(plano, conflitos, resumo)


class ReabrirGradeView(_GradeJsonView):
    exige_edicao = True

    def processar(self, request, carga, corpo):
        periodo, turma_id, rotulo = _identidade(corpo)
        plano = self._plano_existente(carga, periodo, turma_id, rotulo)
        if plano is None:
            return _json_erro('Grade ainda não foi salva.', 404)
        services.reabrir(plano, request.user)
        conflitos, resumo = services.avaliar_grade(
            carga, periodo, turma_id, rotulo, corpo.get('aulas'), plano
        )
        return _retorno_plano(plano, conflitos, resumo)


class CriarGradeAlternativaView(_GradeJsonView):
    """Grade alternativa do período (turma 2, 3...) para componentes com mais de uma turma."""
    exige_edicao = True

    def processar(self, request, carga, corpo):
        plano = services.criar_grade_alternativa(carga, str(corpo.get('periodo') or ''), request.user)
        return JsonResponse({
            'ok': True, 'message': f'{plano.periodo} · {plano.turma_rotulo}: grade criada.',
            'chave': services.chave_plano(plano.periodo, None, plano.turma_rotulo),
        })


class ExcluirGradeAlternativaView(_GradeJsonView):
    exige_edicao = True

    def processar(self, request, carga, corpo):
        periodo, _turma_id, rotulo = _identidade(corpo)
        services.excluir_grade_alternativa(carga, periodo, rotulo)
        return JsonResponse({'ok': True, 'message': 'Grade alternativa excluída.'})


# ------------------------------------------------------------------ exportação
def _planos_permitidos(request, matriz_pk=None, plano_pk=None):
    """Planejamentos que o usuário pode exportar (respeita unidade do coordenador)."""
    qs = PlanejamentoHorario.objects.select_related('matriz', 'matriz__curso', 'unidade')
    user = request.user
    if user.perfil == 'COORDENADOR_UNIDADE' and not user.is_superuser:
        qs = qs.filter(unidade_id=user.unidade_id) if user.unidade_id else qs.none()
    if plano_pk is not None:
        return qs.filter(pk=plano_pk)
    matriz = get_object_or_404(CurriculumMatrix, pk=matriz_pk)
    unidade = _unidade_permitida(request, matriz, request.GET.get('unidade_id'))
    if unidade is None:
        return qs.none()
    return qs.filter(matriz=matriz, unidade=unidade, ano_semestre=services.semestre_atual())


def _planos_ordenados(qs):
    return sorted(qs, key=lambda p: (services._ordem_periodo(p.periodo), p.turma_rotulo))


class _ExportarBase(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = PERFIS

    def obter_planos(self, request, **kwargs):
        planos = _planos_ordenados(
            _planos_permitidos(request, kwargs.get('pk') if 'matriz' in self.escopo else None,
                               kwargs.get('pk') if 'plano' in self.escopo else None)
        )
        return planos

    escopo = 'plano'


class ExportarXlsxPlanoView(_ExportarBase):
    escopo = 'plano'

    def get(self, request, pk):
        planos = self.obter_planos(request, pk=pk)
        if not planos:
            return HttpResponseForbidden('Grade não encontrada ou sem permissão.')
        return _resposta_xlsx(planos)


class ExportarXlsxMatrizView(_ExportarBase):
    escopo = 'matriz'

    def get(self, request, pk):
        planos = self.obter_planos(request, pk=pk)
        if not planos:
            return HttpResponse('Nenhuma grade salva para exportar. Salve ao menos uma grade.', status=404)
        return _resposta_xlsx(planos)


def _resposta_xlsx(planos):
    primeiro = planos[0]
    nome = f"horarios_{primeiro.matriz.nome or primeiro.matriz_id}"
    if len(planos) == 1:
        nome += f"_{primeiro.periodo}_{primeiro.turma_rotulo}".rstrip('_')
    nome = ''.join(c if c.isalnum() or c in '-_' else '_' for c in nome) + '.xlsx'
    resposta = HttpResponse(
        exportacao.gerar_xlsx(planos),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resposta['Content-Disposition'] = f'attachment; filename="{nome}"'
    return resposta


class _ImprimirBase(_ExportarBase):
    template_name = 'horarios/impressao.html'

    def get(self, request, pk):
        from django.shortcuts import render

        planos = self.obter_planos(request, pk=pk)
        if not planos:
            return HttpResponse('Nenhuma grade salva para imprimir. Salve ao menos uma grade.', status=404)
        return render(request, self.template_name, {
            'grades': [exportacao.grade_para_impressao(p) for p in planos],
        })


class ImprimirPlanoView(_ImprimirBase):
    escopo = 'plano'


class ImprimirMatrizView(_ImprimirBase):
    escopo = 'matriz'
