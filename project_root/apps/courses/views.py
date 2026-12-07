from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils.html import format_html, format_html_join
from django.views import View
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from apps.accounts.mixins import PerfilRequiredMixin
from apps.core.models import Unidade

from .forms import (
    ClassGroupForm,
    CurriculumMatrixForm,
    CurricularComponentForm,
    CurricularComponentImportForm,
    MatrixComponentForm,
    MatrixComponentFormSet,
    MatrixComponentImportForm,
)
from .models import ClassGroup, Course, CourseUnit, CurriculumMatrix, MatrixComponent, CurricularComponent


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def _get_status_consolidado(matrix):
    """
    Retorna o pior status dos componentes da matriz segundo a hierarquia:
    SEM_PROFESSOR > INCOMPLETO > NAO_OFERECIDA > COMPLETO
    """
    STATUS_ORDER = {
        'SEM_PROFESSOR': 4,
        'INCOMPLETO': 3,
        'NAO_OFERECIDA': 2,
        'COMPLETO': 1,
    }
    statuses = list(matrix.componentes_da_matriz.values_list('status', flat=True))
    if not statuses:
        return None
    return max(statuses, key=lambda s: STATUS_ORDER.get(s, 0))


# ─────────────────────────────────────────────
# Base Mixin
# ─────────────────────────────────────────────

class MatrixBaseView(LoginRequiredMixin, PerfilRequiredMixin):
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']


# ─────────────────────────────────────────────
# Matrix List
# ─────────────────────────────────────────────

class CurriculumMatrixListView(MatrixBaseView, ListView):
    model = CurriculumMatrix
    template_name = 'courses/matrix_list.html'
    context_object_name = 'matrices'
    paginate_by = 12

    def _get_queryset_base(self):
        return CurriculumMatrix.objects.select_related(
            'curso',
        ).prefetch_related(
            'unidades',
        ).order_by('curso__nome')

    def _apply_filters(self, qs):
        """Aplica filtros vindos de GET params."""
        user = self.request.user

        # Escopo por perfil (Regra de Negócio — escopo por unidade)
        if not (user.perfil == 'DESUP' or user.is_superuser):
            if user.unidade:
                qs = qs.filter(unidades=user.unidade)
            else:
                qs = qs.none()
            # Rascunhos são visíveis somente para a DESUP até a publicação —
            # a unidade nunca enxerga matrizes em rascunho (nem forçando ?status=rascunho).
            qs = qs.exclude(is_rascunho=True)

        # Busca textual ampla no modo "contém" tolerante: aceita partes do texto,
        # ignora acentos/maiúsculas e perdoa pequenos erros de digitação.
        q = self.request.GET.get('q', '').strip()
        if q:
            from apps.core.busca import filtrar_contem

            qs = filtrar_contem(
                qs,
                q,
                [
                    'nome',
                    'curso__nome',
                    'curso__sigla',
                    'unidades__nome',
                    'unidades__sigla',
                ],
            )

        # Filtro de unidade (Admin DESUP pode selecionar)
        unidade_id = self.request.GET.get('unidade_id')
        if unidade_id and (user.perfil == 'DESUP' or user.is_superuser):
            qs = qs.filter(unidades__id=unidade_id)

        # Filtro de curso
        curso_id = self.request.GET.get('curso_id')
        if curso_id:
            qs = qs.filter(curso_id=curso_id)

        # Filtro de turno. A lista fechada mantém o filtro coerente com as
        # opções oficiais da matriz (Manhã, Tarde e Noite).
        turno = self.request.GET.get('turno')
        if turno in {'M', 'T', 'N'}:
            qs = qs.filter(turno=turno)

        # Filtro de Status
        status = self.request.GET.get('status', '')
        if status == 'vigente':
            qs = qs.filter(is_vigente=True, is_rascunho=False)
        elif status == 'rascunho':
            qs = qs.filter(is_rascunho=True)
        elif status == 'historico':
            qs = qs.filter(is_vigente=False, is_rascunho=False)

        return qs

    def get_queryset(self):
        from django.db.models import Count, Sum

        return self._apply_filters(self._get_queryset_base()).annotate(
            qtd_componentes=Count('componentes_da_matriz'),
            ch_total=Sum('componentes_da_matriz__carga_horaria'),
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['pode_editar'] = True
        ctx['is_desup'] = self.request.user.perfil == 'DESUP' or self.request.user.is_superuser
        ctx['unidades'] = Unidade.objects.filter(status=True).order_by('nome')
        
        unidade_id = self.request.GET.get('unidade_id')
        cursos_qs = Course.objects.all()
        if unidade_id:
            cursos_qs = cursos_qs.filter(course_units__unidade_id=unidade_id)
        elif not (self.request.user.perfil == 'DESUP' or self.request.user.is_superuser):
            cursos_qs = cursos_qs.filter(course_units__unidade_id=self.request.user.unidade_id)
            if not unidade_id and self.request.user.unidade_id:
                unidade_id = str(self.request.user.unidade_id)

        ctx['cursos'] = cursos_qs.distinct().order_by('nome')
        ctx['unidade_selecionada_id'] = unidade_id

        # Resumo: mesmo escopo de perfil da lista, sem os filtros de tela.
        from django.db.models import Count, Q

        user = self.request.user
        base = CurriculumMatrix.objects.all()
        if not (user.perfil == 'DESUP' or user.is_superuser):
            base = base.filter(unidades=user.unidade).exclude(is_rascunho=True) if user.unidade else base.none()
        totais = base.distinct().aggregate(
            total=Count('pk', distinct=True),
            vigentes=Count('pk', filter=Q(is_vigente=True, is_rascunho=False), distinct=True),
            rascunhos=Count('pk', filter=Q(is_rascunho=True), distinct=True),
            historico=Count('pk', filter=Q(is_vigente=False, is_rascunho=False), distinct=True),
        )
        kpis = [
            {'rotulo': 'Matrizes', 'valor': totais['total'], 'tom': 'azul', 'icone': 'ph-file-text'},
            {'rotulo': 'Vigentes', 'valor': totais['vigentes'], 'tom': 'verde', 'icone': 'ph-check-circle'},
        ]
        if user.perfil == 'DESUP' or user.is_superuser:
            kpis.append({'rotulo': 'Rascunhos', 'valor': totais['rascunhos'], 'tom': 'ambar', 'icone': 'ph-pencil-simple'})
        kpis.append({'rotulo': 'Histórico', 'valor': totais['historico'], 'tom': 'cinza', 'icone': 'ph-archive'})
        ctx['kpis'] = kpis

        params = self.request.GET.copy()
        params.pop('page', None)
        ctx['querystring'] = params.urlencode()

        return ctx


class CurriculumMatrixListPartialView(CurriculumMatrixListView):
    """
    View parcial chamada pelo HTMX ao alterar filtros.
    Retorna apenas o fragmento da tabela (_table_body.html).
    """
    template_name = 'courses/matrix/partials/_table_body.html'

    def get(self, request, *args, **kwargs):
        # Verifica se é realmente uma requisição HTMX (segurança)
        if not request.headers.get('HX-Request'):
            return redirect('courses:matrix_list')
        return super().get(request, *args, **kwargs)


# ─────────────────────────────────────────────
# Matrix Form (Create / Update)
# ─────────────────────────────────────────────

class CurriculumMatrixFormsetMixin:
    formset_prefix = 'componentes'

    def get_component_formset(self):
        kwargs = {
            'instance': self.object,
            'prefix': self.formset_prefix,
        }
        if self.request.method in ('POST', 'PUT'):
            kwargs['data'] = self.request.POST
        # Modalidade do curso da matriz: define divisor (÷20/÷40) e rótulo da etapa.
        curso = getattr(self.object, 'curso', None) if self.object is not None else None
        kwargs['form_kwargs'] = {'modalidade': curso.modalidade if curso else None}
        return MatrixComponentFormSet(**kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['component_formset'] = kwargs.get('component_formset') or self.get_component_formset()
        matrix = getattr(self, 'object', None)
        ctx['editando_vigente'] = bool(
            matrix
            and matrix.pk
            and matrix.is_vigente
            and not matrix.is_rascunho
        )
        unidade = getattr(self.request.user, 'unidade', None)
        if self.request.user.perfil == 'DESUP':
            uid = self.request.GET.get('unidade_id') or self.request.POST.get('unidade')
            if uid:
                unidade = Unidade.objects.filter(pk=uid).first()
        ctx['pode_editar'] = (
            self.request.user.is_superuser
            or self.request.user.perfil == 'DESUP'
            or self.request.user.perfil == 'COORDENADOR_UNIDADE'
        )
        ctx['is_desup'] = self.request.user.perfil == 'DESUP' or self.request.user.is_superuser
        if unidade:
            from .models import CurricularComponent
            ctx['disciplinas_unidade'] = CurricularComponent.objects.filter(
                vinculos_matriz__matriz__unidades=unidade
            ).distinct().order_by('nome')

        # Adicionar o mapeamento de componentes em JSON
        from .models import CurricularComponent
        import json
        mapping = {c.id: {"codigo": c.codigo, "carga_horaria": c.carga_horaria_padrao} for c in CurricularComponent.objects.all()}
        ctx['component_codes_json'] = json.dumps(mapping)

        # Divisor/rótulos por modalidade: a tela recalcula créditos ao trocar o curso.
        from . import niveis
        ctx['modalidades_json'] = json.dumps({
            str(c.pk): {
                'divisor': niveis.regras_de(c.modalidade).divisor,
                'rotulo_credito': niveis.regras_de(c.modalidade).rotulo_credito,
                'rotulo_etapa': niveis.regras_de(c.modalidade).rotulo_etapa,
            }
            for c in Course.objects.only('pk', 'modalidade')
        })
        curso_atual = getattr(matrix, 'curso', None) if matrix else None
        regras_atuais = niveis.regras_de(curso_atual.modalidade if curso_atual else None)
        ctx['divisor_semanal'] = regras_atuais.divisor
        ctx['rotulo_credito'] = regras_atuais.rotulo_credito
        ctx['rotulo_etapa'] = regras_atuais.rotulo_etapa

        return ctx

    def form_valid(self, form):
        # O status da matriz não faz parte do ModelForm. Guardamos o estado atual
        # antes do save para impedir que um POST forjado rebaixe uma matriz vigente
        # para rascunho durante a edição excepcional permitida à DESUP.
        editando_vigente = bool(
            form.instance.pk
            and form.instance.is_vigente
            and not form.instance.is_rascunho
        )
        self.object = form.save(commit=False)

        # Os botões enviam a ação nativamente, sem depender de JavaScript. O campo
        # antigo continua aceito para compatibilidade com integrações e abas que
        # possam ter sido abertas antes desta atualização.
        acao = self.request.POST.get('acao')
        if acao == 'salvar_rascunho':
            solicitou_rascunho = True
        elif acao in {'publicar', 'salvar_vigente'}:
            solicitou_rascunho = False
        else:
            solicitou_rascunho = self.request.POST.get('salvar_rascunho') == 'true'

        # Uma matriz já vigente continua vigente. A opção rascunho existe somente
        # nos fluxos de criação e de edição de um rascunho.
        salvar_rascunho = (
            not editando_vigente
            and solicitou_rascunho
        )

        component_formset = self.get_component_formset()
        # Rascunhos podem ficar temporariamente sem componentes. Na publicação
        # (e na edição de uma matriz vigente), continua obrigatório manter ao
        # menos uma linha. Sem esta distinção, apagar tudo invalidava o POST e
        # fazia as linhas reaparecerem porque nenhuma exclusão era persistida.
        component_formset.validate_min = not salvar_rascunho

        if not component_formset.is_valid():
            return self.render_to_response(
                self.get_context_data(form=form, component_formset=component_formset)
            )

        if editando_vigente:
            self.object.is_rascunho = False
            self.object.is_vigente = True
        elif salvar_rascunho:
            self.object.is_rascunho = True
            self.object.is_vigente = False
        else:
            self.object.is_rascunho = False
            self.object.is_vigente = True
            # CORR-011: sem auto-arquivamento. Publicar/duplicar uma matriz NÃO arquiva mais
            # as demais do mesmo curso — matrizes de turnos diferentes coexistem como vigentes.
            # O arquivamento passa a ser manual (CORR-012) ou em massa na virada de semestre.

        # Uma transação só: sem ela cada INSERT/UPDATE comita separadamente no
        # banco remoto, e uma falha no meio deixava a matriz pela metade.
        with transaction.atomic():
            self.object.save()
            form.save_m2m()
            component_formset.instance = self.object
            component_formset.save()

        if editando_vigente:
            from apps.accounts.views import registrar_auditoria
            from apps.core.audit import _unidades_m2m, ha_alteracoes_pendentes

            sigla = self.object.curso.sigla if self.object.curso_id else '?'
            rotulo = f'#{self.object.pk} "{self.object.nome}" ({sigla})'
            detalhes = f'Matriz vigente {rotulo} editada.'
            if not ha_alteracoes_pendentes(self.request):
                detalhes += ' Nenhum campo foi alterado.'
            # As alterações da matriz e dos componentes (adicionados, removidos ou editados)
            # são anexadas a este evento, com o antes → depois de cada campo.
            registrar_auditoria(
                self.request,
                acao='MATRIZ_VIGENTE_EDITADA',
                usuario=self.request.user,
                detalhes=detalhes,
                entidade='Matriz curricular', objeto=rotulo, objeto_id=str(self.object.pk),
                unidade_objeto=_unidades_m2m(self.object),
            )
            messages.success(self.request, 'Matriz vigente atualizada com sucesso.')
        else:
            messages.success(self.request, 'Matriz salva com sucesso.')

        # Leva o usuário diretamente à lista correspondente ao que acabou de
        # salvar. Assim o rascunho não "some" entre matrizes vigentes/paginação.
        status_destino = 'rascunho' if self.object.is_rascunho else 'vigente'
        return redirect(f'{self.get_success_url()}?status={status_destino}')


class CurriculumMatrixCreateView(CurriculumMatrixFormsetMixin, MatrixBaseView, CreateView):
    model = CurriculumMatrix
    form_class = CurriculumMatrixForm
    template_name = 'courses/matrix_form.html'
    success_url = reverse_lazy('courses:matrix_list')

    def dispatch(self, request, *args, **kwargs):
        # Quem cuida do anônimo é o LoginRequiredMixin, e ele só age dentro do
        # super().dispatch() — ler `perfil` antes disso estoura AttributeError em
        # AnonymousUser (500 em vez do redirecionamento para o login).
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        if not (request.user.is_superuser or request.user.perfil == 'DESUP'):
            messages.error(request, 'Somente a DESUP pode cadastrar nova matriz.')
            return redirect('courses:matrix_list')
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        # Pré-selecionar unidade e curso se vieram na querystring
        unidade_id = self.request.GET.get('unidade_id')
        curso_id = self.request.GET.get('curso_id')
        if unidade_id:
            initial['unidade'] = unidade_id
        if curso_id:
            initial['curso'] = curso_id
        return initial


class CurriculumMatrixUpdateView(CurriculumMatrixFormsetMixin, MatrixBaseView, UpdateView):
    model = CurriculumMatrix
    form_class = CurriculumMatrixForm
    template_name = 'courses/matrix_form.html'
    success_url = reverse_lazy('courses:matrix_list')

    def dispatch(self, request, *args, **kwargs):
        # Anônimo é problema do LoginRequiredMixin (dentro do super().dispatch()):
        # tocar em `perfil` antes disso quebra com AnonymousUser.
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)

        # Somente a DESUP (ou super admin) pode editar matriz — a unidade não edita.
        if not (request.user.is_superuser or request.user.perfil == 'DESUP'):
            messages.error(request, 'Somente a DESUP pode editar matrizes.')
            return redirect('courses:matrix_list')

        obj = self.get_object()

        # A DESUP pode editar rascunhos e, excepcionalmente, matrizes vigentes.
        # Matrizes históricas continuam bloqueadas: devem ser reativadas primeiro.
        if not obj.is_rascunho and not obj.is_vigente:
            messages.error(
                request,
                'Matrizes do histórico não podem ser editadas. Reative a matriz primeiro.',
            )
            return redirect('courses:matrix_list')

        return super().dispatch(request, *args, **kwargs)


from django.views.generic import DetailView

class CurriculumMatrixDetailView(MatrixBaseView, DetailView):
    model = CurriculumMatrix
    template_name = 'courses/matrix/detail.html'
    context_object_name = 'matrix'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        componentes = list(self.object.componentes_da_matriz.select_related('componente_curricular'))
        ctx['componentes'] = componentes
        ctx['total_creditos'] = sum(c.creditos or 0 for c in componentes)
        ctx['rotulo_credito'] = self.object.rotulo_credito
        ctx['total_ha'] = sum(c.carga_horaria or 0 for c in componentes)
        ctx['total_hr'] = sum(c.hr_total for c in componentes)
        ctx['is_desup'] = self.request.user.perfil == 'DESUP' or self.request.user.is_superuser
        return ctx

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if user.is_superuser or user.perfil == 'DESUP':
            return qs
        if user.unidade:
            # Unidade vê só as suas matrizes já publicadas; rascunho é exclusivo da DESUP.
            return qs.filter(unidades=user.unidade).exclude(is_rascunho=True)
        return qs.none()


# ─────────────────────────────────────────────
# CORR-012: Arquivar / Reativar matriz (ação manual, DESUP-only)
# ─────────────────────────────────────────────

class _MatrixDesupActionView(MatrixBaseView, View):
    """Base das ações de status de matriz — só DESUP/superuser, via POST."""

    def dispatch(self, request, *args, **kwargs):
        # Rota de escrita: sem sessão, o LoginRequiredMixin (dentro do super().dispatch())
        # manda para o login. Checar `perfil` antes disso estouraria em AnonymousUser.
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        if not (request.user.is_superuser or request.user.perfil == 'DESUP'):
            messages.error(request, 'Somente a DESUP pode alterar o status de matrizes.')
            return redirect('courses:matrix_list')
        return super().dispatch(request, *args, **kwargs)

    def _redirect_back(self, request):
        return redirect(request.META.get('HTTP_REFERER') or 'courses:matrix_list')


class ArquivarMatrizView(_MatrixDesupActionView):
    """Arquiva uma matriz vigente → Histórico (não toca nas demais do curso)."""

    def post(self, request, pk):
        from apps.accounts.views import registrar_auditoria
        matriz = get_object_or_404(CurriculumMatrix, pk=pk)
        if matriz.is_rascunho:
            messages.error(request, 'Rascunhos não podem ser arquivados.')
            return self._redirect_back(request)
        if not matriz.is_vigente:
            messages.info(request, 'Esta matriz já está no histórico.')
            return self._redirect_back(request)
        matriz.is_vigente = False
        matriz.is_rascunho = False
        matriz.save(update_fields=['is_vigente', 'is_rascunho'])
        sigla = matriz.curso.sigla if matriz.curso_id else '?'
        registrar_auditoria(
            request, acao='MATRIZ_ARQUIVADA', usuario=request.user,
            detalhes=f'Matriz #{matriz.pk} "{matriz.nome}" ({sigla}) arquivada.',
        )
        messages.success(request, f'Matriz "{matriz.nome or matriz.pk}" arquivada.')
        return self._redirect_back(request)


class ReativarMatrizView(_MatrixDesupActionView):
    """Reativa uma matriz arquivada → Vigente. Não arquiva as demais do curso (CORR-011)."""

    def post(self, request, pk):
        from apps.accounts.views import registrar_auditoria
        matriz = get_object_or_404(CurriculumMatrix, pk=pk)
        if matriz.is_rascunho:
            messages.error(request, 'Rascunhos não são reativados por aqui — use o fluxo de publicação.')
            return self._redirect_back(request)
        if matriz.is_vigente:
            messages.info(request, 'Esta matriz já está vigente.')
            return self._redirect_back(request)
        matriz.is_vigente = True
        matriz.is_rascunho = False
        matriz.save(update_fields=['is_vigente', 'is_rascunho'])
        sigla = matriz.curso.sigla if matriz.curso_id else '?'
        registrar_auditoria(
            request, acao='MATRIZ_REATIVADA', usuario=request.user,
            detalhes=f'Matriz #{matriz.pk} "{matriz.nome}" ({sigla}) reativada.',
        )
        messages.success(request, f'Matriz "{matriz.nome or matriz.pk}" reativada.')
        return self._redirect_back(request)


# ─────────────────────────────────────────────
# HTMX: Adicionar nova linha ao formset
# ─────────────────────────────────────────────

class MatrixAddFormsetRowView(LoginRequiredMixin, View):
    """
    Retorna um fragmento HTML com uma nova linha vazia do formset.
    Chamada via HTMX (hx-get) ao clicar em "Adicionar Componente".
    Não salva nada — apenas renderiza o template de linha com o form vazio.
    """

    def get(self, request, *args, **kwargs):
        if not request.headers.get('HX-Request'):
            return HttpResponse(status=400)

        prefix = request.GET.get('prefix', 'componentes')
        row_index = int(request.GET.get('row_index', 0))

        # Cria um form vazio com o prefix e índice corretos
        form_row = MatrixComponentForm(prefix=f'{prefix}-{row_index}')

        return render(request, 'courses/matrix/partials/_formset_row.html', {
            'form_row': form_row,
            'row_index': row_index,
        })


class LoadCoursesByUnitView(LoginRequiredMixin, View):
    """
    Retorna JSON de cursos filtrados pela unidade.
    Chamada via fetch/HTMX com parâmetro unidade_id.
    """
    def get(self, request, *args, **kwargs):
        unidade_id = request.GET.get('unidade_id') or request.GET.get('unidade')
        use_global_courses = request.GET.get('global') == '1'
        if use_global_courses:
            cursos_qs = Course.objects.all()
            if unidade_id:
                cursos_qs = cursos_qs.filter(course_units__unidade_id=unidade_id)
            cursos = [
                {
                    'id': c.id,
                    'sigla': c.sigla,
                    'nome': c.nome,
                    'unidade': '',
                }
                for c in cursos_qs.distinct().order_by('nome')
            ]
        elif unidade_id:
            cursos_qs = Course.objects.filter(
                course_units__unidade_id=unidade_id,
                course_units__ativo=True,
            ).distinct().order_by('nome')
            cursos = [
                {
                    'id': c.id,
                    'sigla': c.sigla,
                    'nome': c.nome,
                    'unidade': '',
                }
                for c in cursos_qs
            ]
        else:
            cursos_qs = Course.objects.filter(
                course_units__ativo=True,
            ).distinct().order_by('nome')
            cursos = [
                {
                    'id': c.id,
                    'sigla': c.sigla,
                    'nome': c.nome,
                    'unidade': '',
                }
                for c in cursos_qs
            ]
        
        # Se HTMX, retorna options HTML; se fetch JSON, retorna JSON
        if request.headers.get('HX-Request'):
            # O Django 6.0 removeu `format_html()` sem argumentos. O rótulo fixo entra
            # como argumento (em vez de mark_safe) e a lista sai por format_html_join,
            # que escapa sigla/nome do curso — nada de HTML cru vindo do banco.
            opcoes = format_html('<option value="">{}</option>', 'Todos os Cursos')
            opcoes += format_html_join(
                '',
                '<option value="{}">{} - {}</option>',
                ((c['id'], c['sigla'], c['nome']) for c in cursos),
            )
            return HttpResponse(opcoes)
        
        from django.http import JsonResponse
        return JsonResponse(cursos, safe=False)


class LoadMatricesForDuplicateView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """
    Retorna options de matrizes filtradas para o campo de duplicacao.
    """
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def get(self, request, *args, **kwargs):
        unidade_id = request.GET.get('unidade_id') or request.GET.get('unidade')
        curso_id = request.GET.get('curso_id') or request.GET.get('curso')
        qs = CurriculumMatrix.objects.select_related('curso').prefetch_related('unidades')
        # Escopo por unidade para COORDENADOR_UNIDADE
        if not (request.user.perfil == 'DESUP' or request.user.is_superuser):
            if request.user.unidade:
                qs = qs.filter(unidades=request.user.unidade)
            else:
                qs = qs.none()
            # CORR-008: rascunho é exclusivo da DESUP até a publicação. Sem isto o
            # <select> ofereceria à unidade uma matriz que ela não lista nem abre.
            qs = qs.exclude(is_rascunho=True)
        if unidade_id and (request.user.perfil == 'DESUP' or request.user.is_superuser):
            qs = qs.filter(unidades__id=unidade_id)
        if curso_id:
            qs = qs.filter(curso_id=curso_id)
        qs = qs.order_by('curso__nome', 'nome').distinct()

        def _linhas():
            for matriz in qs:
                unidade_siglas = ', '.join(u.sigla for u in matriz.unidades.all())
                yield (
                    matriz.pk,
                    matriz.curso.sigla if matriz.curso_id else '?',
                    matriz.nome or 'Matriz',
                    matriz.get_turno_display() or 'Turno não informado',
                    unidade_siglas or 'Global',
                )

        # `format_html()` sem argumentos deixou de existir no Django 6.0; o rótulo fixo
        # vira argumento e as linhas saem por format_html_join, que escapa nome de
        # curso/matriz vindo do banco.
        opcoes = format_html('<option value="">{}</option>', 'Nao duplicar (criar em branco)')
        opcoes += format_html_join('', '<option value="{}">{} - {} - {} ({})</option>', _linhas())
        return HttpResponse(opcoes)


_ALLOWED_FORMSET_PREFIXES = {'componentes'}


class ImportPreviousMatrixView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """
    Busca a última matriz do curso selecionado e retorna as linhas do formset pré-preenchidas.
    Chamada via HTMX.
    """
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def get(self, request, *args, **kwargs):
        curso_id = request.GET.get('curso_id')
        prefix = request.GET.get('prefix', 'componentes')

        # Rejeita prefixos fora da lista permitida para evitar XSS refletido
        if prefix not in _ALLOWED_FORMSET_PREFIXES:
            prefix = 'componentes'

        if not curso_id:
            return HttpResponse('')

        # Escopo por unidade para COORDENADOR_UNIDADE
        qs_matriz = CurriculumMatrix.objects.filter(curso_id=curso_id)
        if not (request.user.perfil == 'DESUP' or request.user.is_superuser):
            if request.user.unidade:
                qs_matriz = qs_matriz.filter(unidades=request.user.unidade)
            else:
                qs_matriz = qs_matriz.none()

        ultima_matriz = qs_matriz.order_by('-id').first()
        if not ultima_matriz:
            return HttpResponse('<div class="p-4 text-sm text-amber-600 bg-amber-50 rounded-xl text-center">Nenhuma matriz anterior encontrada para este curso.</div>')

        componentes = ultima_matriz.componentes_da_matriz.all()

        if not componentes.exists():
            return HttpResponse('<div class="p-4 text-sm text-amber-600 bg-amber-50 rounded-xl text-center">A matriz anterior deste curso não possui componentes.</div>')

        html = ''
        from django.template.loader import render_to_string

        for i, comp in enumerate(componentes):
            initial_data = {
                'componente_curricular': comp.componente_curricular_id,
                'nome_temporario': comp.nome_temporario,
                'usar_disciplina_temporaria': comp.is_temporario,
                'periodo': comp.periodo,
                'codigo': comp.codigo,
                'carga_horaria': comp.carga_horaria,
                'creditos': comp.creditos,
                'carga_horaria_semanal': comp.carga_horaria_semanal,
                'status': comp.status,
                'observacoes': comp.observacoes,
            }
            form_row = MatrixComponentForm(prefix=f'{prefix}-{i}', initial=initial_data)

            html += render_to_string('courses/matrix/partials/_formset_row.html', {
                'form_row': form_row,
                'row_index': i,
            })

        # prefix já foi validado contra a allowlist acima, seguro para uso aqui
        total_forms_id = f'id_{prefix}-TOTAL_FORMS'
        html += format_html(
            '<script>document.getElementById({}).value = {};</script>',
            total_forms_id,
            componentes.count(),
        )

        return HttpResponse(html)


class MatrixImportRowsView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Lê uma planilha (upload .xlsx ou link do Google Sheets) e devolve, em
    JSON, as linhas de disciplina prontas pra injetar no formset da matriz que
    está sendo criada/editada — nada é gravado no banco aqui (ver
    `import_services.parse_matrix_rows`). O front (matrix_form.html) usa o
    mesmo mecanismo já existente para "Duplicar a partir de outra Matriz".

    Regra pedida pelo cliente: só importa depois que a(s) unidade(s) da matriz
    já foram escolhidas na tela — daí a checagem de `unidades` aqui. É reforço
    server-side do que o botão desabilitado já impede na UI (o botão sozinho
    não impediria alguém de montar o POST na mão).
    """
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def post(self, request, *args, **kwargs):
        from django.http import JsonResponse

        if not request.POST.getlist('unidades'):
            return JsonResponse(
                {'erro': 'Selecione ao menos uma unidade da matriz antes de importar a planilha.'},
                status=400,
            )

        form = MatrixComponentImportForm(request.POST, request.FILES)
        if not form.is_valid():
            primeiro_erro = next(iter(form.errors.values()))[0]
            return JsonResponse({'erro': primeiro_erro}, status=400)

        from .import_services import (
            MATRIX_HEADER_ALIASES,
            SpreadsheetImportError,
            parse_google_sheets_url,
            parse_matrix_rows,
            parse_uploaded_spreadsheet,
        )

        try:
            if form.cleaned_data.get('arquivo'):
                rows = parse_uploaded_spreadsheet(
                    form.cleaned_data['arquivo'],
                    header_aliases=MATRIX_HEADER_ALIASES,
                    required_field='nome',
                    required_label='Disciplina',
                    required_fields=(
                        ('periodo', 'Período'),
                        ('carga_horaria', 'Carga Horária'),
                    ),
                )
            else:
                rows = parse_google_sheets_url(
                    form.cleaned_data['google_sheets_url'],
                    header_aliases=MATRIX_HEADER_ALIASES,
                    required_field='nome',
                    required_label='Disciplina',
                    required_fields=(
                        ('periodo', 'Período'),
                        ('carga_horaria', 'Carga Horária'),
                    ),
                )
        except SpreadsheetImportError as e:
            return JsonResponse({'erro': str(e)}, status=400)

        if not rows:
            return JsonResponse({'erro': 'Nenhuma linha de dados encontrada na planilha.'}, status=400)

        # Modalidade do curso informado na tela (padrão: superior, semestral ÷20).
        from . import niveis
        curso_id = request.POST.get('curso') or request.GET.get('curso')
        curso_imp = Course.objects.filter(pk=curso_id).first() if str(curso_id or '').isdigit() else None
        regras_imp = niveis.regras_de(curso_imp.modalidade if curso_imp else None)
        divisor_imp = regras_imp.divisor
        previews = parse_matrix_rows(rows, regras_imp.rotulo_etapa)
        erros = [p for p in previews if p.status == 'error']
        componentes = [
            {
                'periodo': p.periodo,
                'codigo': p.codigo,
                'carga_horaria': p.carga_horaria,
                # Mesma derivação de MatrixComponent.save()/MatrixComponentForm.clean() —
                # o front só copia esses valores, não recalcula (evita divergir da regra do servidor).
                'creditos': p.carga_horaria // divisor_imp,
                'carga_horaria_semanal': round(p.carga_horaria / divisor_imp, 2),
                'componente_curricular': p.componente_curricular_id or '',
                'componente_curricular_nome': p.nome if p.componente_curricular_id else '',
                'nome_temporario': '' if p.componente_curricular_id else p.nome,
            }
            for p in previews if p.status == 'ok'
        ]
        return JsonResponse({
            'componentes': componentes,
            'erros': [f"Linha {p.row_number}: {p.message}" for p in erros],
        })


# ─────────────────────────────────────────────
# ClassGroup
# ─────────────────────────────────────────────

class ClassGroupListView(MatrixBaseView, ListView):
    model = ClassGroup
    template_name = 'courses/classgroup_list.html'
    context_object_name = 'classgroups'


class ClassGroupCreateView(MatrixBaseView, CreateView):
    model = ClassGroup
    form_class = ClassGroupForm
    template_name = 'courses/classgroup_form.html'
    success_url = reverse_lazy('courses:classgroup_list')


# ─────────────────────────────────────────────
# Popup: Verificar e Copiar Matriz Existente
# ─────────────────────────────────────────────

class BuscarMatrizExistenteView(LoginRequiredMixin, View):
    """Verifica se já existe uma matriz para o curso selecionado."""
    def get(self, request, *args, **kwargs):
        from django.http import JsonResponse
        curso_id = request.GET.get('curso_id')
        if not curso_id:
            return JsonResponse({'existe': False})

        qs = CurriculumMatrix.objects.filter(curso_id=curso_id)
        # CORR-008: o endpoint devolve id e nome da matriz — sem escopo, qualquer
        # logado descobriria matrizes de outras unidades e rascunhos ainda não
        # publicados. Mesmo recorte da listagem (_apply_filters).
        if not (request.user.perfil == 'DESUP' or request.user.is_superuser):
            if request.user.unidade:
                qs = qs.filter(unidades=request.user.unidade)
            else:
                qs = qs.none()
            qs = qs.exclude(is_rascunho=True)

        matriz = qs.order_by('-id').first()
        if matriz:
            return JsonResponse({
                'existe': True,
                'matriz_id': matriz.pk,
                'nome': str(matriz),
            })
        return JsonResponse({'existe': False})


class DadosMatrizCopiarView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Retorna JSON com os componentes de uma matriz para pré-preencher o formset."""
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def get(self, request, pk, *args, **kwargs):
        from django.http import JsonResponse
        qs = CurriculumMatrix.objects.all()
        # Restringe COORDENADOR_UNIDADE à sua própria unidade
        if not (request.user.perfil == 'DESUP' or request.user.is_superuser):
            if request.user.unidade:
                qs = qs.filter(unidades=request.user.unidade)
            else:
                return JsonResponse({'componentes': []}, status=403)
            # CORR-008: sem isto a unidade lê a composição de um rascunho cujo
            # detalhe (CurriculumMatrixDetailView) já devolve 404 para ela.
            qs = qs.exclude(is_rascunho=True)
        try:
            matriz = qs.get(pk=pk)
        except CurriculumMatrix.DoesNotExist:
            return JsonResponse({'componentes': []}, status=404)
        
        componentes = []
        for comp in matriz.componentes_da_matriz.select_related('componente_curricular').all():
            cc = comp.componente_curricular
            componentes.append({
                'componente_curricular': cc.id if cc else '',
                'componente_curricular_nome': cc.nome if cc else '',
                # Disciplina temporária (sem registro no catálogo): a cópia precisa
                # levar o nome digitado, senão a linha chegaria em branco do outro lado.
                'nome_temporario': comp.nome_temporario,
                'codigo': comp.codigo,
                'periodo': comp.periodo,
                'carga_horaria': comp.carga_horaria,
                'creditos': comp.creditos,
                'carga_horaria_semanal': str(comp.carga_horaria_semanal),
            })
        return JsonResponse({'componentes': componentes})


class BuscarComponenteView(LoginRequiredMixin, View):
    """
    Retorna JSON com componentes curriculares filtrados por texto.
    Usado pelo autocomplete no formulário de matriz.
    """
    def get(self, request, *args, **kwargs):
        from django.http import JsonResponse
        q = request.GET.get('q', '').strip()
        if len(q) < 2:
            return JsonResponse({'resultados': []})

        from django.db.models import Q
        from apps.core.busca import filtrar_contem
        qs = filtrar_contem(
            CurricularComponent.objects.all(), q, ['nome', 'codigo']
        ).order_by('nome')[:30]

        resultados = [
            {
                'id': c.id,
                'nome': c.nome,
                'codigo': c.codigo,
                'carga_horaria': c.carga_horaria_padrao,
                'creditos': c.creditos,
                'label': f"{c.codigo + ' — ' if c.codigo else ''}{c.nome} ({c.carga_horaria_padrao}h)",
            }
            for c in qs
        ]
        return JsonResponse({'resultados': resultados})



# ─────────────────────────────────────────────
# Componentes Curriculares (DESUP)
# ─────────────────────────────────────────────

class DesupOnlyMixin(LoginRequiredMixin, PerfilRequiredMixin):
    """Acesso restrito a usuários com perfil DESUP ou superusuario."""
    allowed_profiles = ['DESUP']

    def dispatch(self, request, *args, **kwargs):
        if not (request.user.is_authenticated and
                (request.user.is_superuser or request.user.perfil == 'DESUP')):
            messages.error(request, 'Acesso restrito à equipe DESUP.')
            return redirect('dashboard')
        return super().dispatch(request, *args, **kwargs)


class CurricularComponentListView(DesupOnlyMixin, ListView):
    model = CurricularComponent
    template_name = 'courses/component_list.html'
    context_object_name = 'componentes'
    paginate_by = 25

    def get_queryset(self):
        qs = CurricularComponent.objects.order_by('nome')
        q = self.request.GET.get('q', '').strip()
        if q:
            from apps.core.busca import filtrar_contem
            qs = filtrar_contem(qs, q, ['nome', 'codigo'])
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        params = self.request.GET.copy()
        params.pop('page', None)
        ctx['querystring'] = params.urlencode()
        ctx['total_componentes'] = ctx['paginator'].count
        return ctx


class CurricularComponentImportView(DesupOnlyMixin, View):
    """Importa Componentes Curriculares de uma planilha Excel ou do Google Sheets.

    Regra do cliente: casa pelo código.
      - Código novo -> cria direto.
      - Código já existente -> não mexe sozinho; pede confirmação numa
        segunda tela (mostrando valor atual x valor da planilha) antes de
        sobrescrever.
    """
    template_name = 'courses/component_import.html'
    SESSION_KEY = 'component_import_rows'

    def get(self, request):
        request.session.pop(self.SESSION_KEY, None)
        return render(request, self.template_name, {'form': CurricularComponentImportForm()})

    def post(self, request):
        from .import_services import (
            SpreadsheetImportError,
            apply_import,
            parse_google_sheets_url,
            parse_uploaded_spreadsheet,
            preview_import,
        )

        if request.POST.get('confirm_step') == '1':
            rows = request.session.get(self.SESSION_KEY)
            if rows is None:
                messages.error(request, 'A confirmação expirou — envie a planilha de novo.')
                return redirect('courses:component_import')

            previews = preview_import(rows)
            replace_codigos = set(request.POST.getlist('replace'))
            summary = apply_import(previews, replace_codigos)
            request.session.pop(self.SESSION_KEY, None)
            self._flash_summary(request, summary)
            return render(request, self.template_name, {'form': CurricularComponentImportForm(), 'summary': summary})

        form = CurricularComponentImportForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(request, self.template_name, {'form': form})

        try:
            if form.cleaned_data.get('arquivo'):
                rows = parse_uploaded_spreadsheet(form.cleaned_data['arquivo'])
            else:
                rows = parse_google_sheets_url(form.cleaned_data['google_sheets_url'])
        except SpreadsheetImportError as e:
            form.add_error(None, str(e))
            return render(request, self.template_name, {'form': form})

        if not rows:
            messages.warning(request, 'Nenhuma linha de dados encontrada na planilha.')
            return render(request, self.template_name, {'form': CurricularComponentImportForm()})

        previews = preview_import(rows)
        duplicates = [p for p in previews if p.status == 'duplicate']

        if not duplicates:
            # nada pra confirmar — aplica direto (só 'new' e possíveis 'error')
            summary = apply_import(previews, replace_codigos=set())
            self._flash_summary(request, summary)
            return render(request, self.template_name, {'form': CurricularComponentImportForm(), 'summary': summary})

        # existe pelo menos um código repetido — pede confirmação antes de tocar no banco
        request.session[self.SESSION_KEY] = rows
        novos = [p for p in previews if p.status == 'new']
        erros = [p for p in previews if p.status == 'error']
        return render(request, self.template_name, {
            'form': CurricularComponentImportForm(),
            'preview_duplicates': duplicates,
            'preview_novos_count': len(novos),
            'preview_erros_count': len(erros),
        })

    @staticmethod
    def _flash_summary(request, summary):
        if summary.added:
            messages.success(request, f'{len(summary.added)} componente(s) curricular(es) criado(s).')
        if summary.replaced:
            messages.success(request, f'{len(summary.replaced)} componente(s) substituído(s) pelos dados da planilha.')
        if summary.skipped:
            messages.info(request, f'{len(summary.skipped)} linha(s) mantida(s) como estavam (não marcadas para substituição).')
        if summary.errors:
            messages.warning(request, f'{len(summary.errors)} linha(s) com erro — veja o detalhamento abaixo.')


class CurricularComponentCreateView(DesupOnlyMixin, CreateView):
    model = CurricularComponent
    form_class = CurricularComponentForm
    template_name = 'courses/component_form.html'
    success_url = reverse_lazy('courses:component_list')

    def form_valid(self, form):
        from django.db import IntegrityError
        try:
            response = super().form_valid(form)
            messages.success(self.request, 'Componente curricular criado com sucesso.')
            return response
        except IntegrityError:
            form.add_error('nome', 'Já existe um componente curricular com este nome.')
            return self.form_invalid(form)


class CurricularComponentUpdateView(DesupOnlyMixin, UpdateView):
    model = CurricularComponent
    form_class = CurricularComponentForm
    template_name = 'courses/component_form.html'
    success_url = reverse_lazy('courses:component_list')

    def form_valid(self, form):
        from django.db import IntegrityError
        try:
            response = super().form_valid(form)
            messages.success(self.request, 'Componente curricular atualizado com sucesso.')
            return response
        except IntegrityError:
            form.add_error('nome', 'Já existe um componente curricular com este nome.')
            return self.form_invalid(form)


class CurricularComponentDeleteView(DesupOnlyMixin, DeleteView):
    model = CurricularComponent
    template_name = 'courses/component_confirm_delete.html'
    success_url = reverse_lazy('courses:component_list')

    def form_valid(self, form):
        # `ProtectedError` mora em django.db.models (django.db.models.deletion) e nunca
        # foi exportado por django.db — o import errado estourava ImportError antes do
        # try, quebrando TODA exclusão de disciplina, inclusive as legítimas.
        from django.db.models import ProtectedError
        try:
            nome = self.object.nome
            response = super().form_valid(form)
            messages.success(self.request, f'Componente "{nome}" excluído com sucesso.')
            return response
        except ProtectedError:
            messages.error(
                self.request,
                'Não é possível excluir este componente pois ele está vinculado a uma ou mais matrizes.',
            )
            return redirect('courses:component_list')

