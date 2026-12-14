"""
Views para Alocação Extracurricular.

Perfis e permissões:
  COORDENADOR_UNIDADE → cria/edita PendenciaExtra e itens de justificativa.
                        Campos parecer_desup e motivo_parecer são bloqueados no template.
  DESUP               → vê todas as unidades; edita apenas parecer e motivo via
                        ParecerUpdateView (HTMX inline).
"""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import ListView, DetailView, CreateView, UpdateView, TemplateView
from django.core.paginator import Paginator

from apps.accounts.mixins import PerfilRequiredMixin
from apps.core.models import Unidade
from apps.core.services import build_window_lock_context, create_window_ticket, enforce_window_or_redirect, record_window_attempt
from apps.extra_curricular.forms import (
    AtividadeExtensionistaForm,
    AtividadeExtensionistaFormSet,
    LicencaDocenteForm,
    LicencaDocenteFormSet,
    OrientacaoTCCForm,
    OrientacaoTCCFormSet,
    ParecerExtensaoForm,
    ParecerLicencaForm,
    ParecerReducaoForm,
    ParecerTCCForm,
    PendenciaExtraForm,
    ReducaoCargaHorariaForm,
    ReducaoCargaHorariaFormSet,
)
from apps.extra_curricular.services import sincronizar_status_pendencia
from apps.extra_curricular.models import (
    AtividadeExtensionista,
    LicencaDocente,
    OrientacaoTCC,
    ParecerChoices,
    PendenciaExtra,
    ReducaoCargaHoraria,
)
from apps.extra_curricular.services import get_pendencias_data
from apps.extra_curricular.services import (
    MODULO_EXTRA, MODULO_JUSTIFICATIVAS, linhas_do_modulo,
)


def _modulo(request):
    """Módulo em uso (Justificativas ou Extracurricular), lembrado na sessão.

    As telas de registro (nova, lote e detalhe) são as mesmas nos dois módulos;
    o módulo define quais tipos aparecem: Redução de CH e Licença nas
    Justificativas, os demais no Extracurricular.
    """
    valor = (request.GET.get("modulo") or request.POST.get("modulo") or "").strip().lower()
    if valor in (MODULO_JUSTIFICATIVAS, MODULO_EXTRA):
        request.session["extra_modulo"] = valor
        return valor
    return request.session.get("extra_modulo", MODULO_EXTRA)


def _url_lista_modulo(request):
    if request.session.get("extra_modulo") == MODULO_JUSTIFICATIVAS:
        return reverse("justificativas")
    return reverse("extra_curricular:pendencia_list")


# ══════════════════════════════════════════════════════════════════════════════
# Helper: obtém semestre da request ou padrão
# ══════════════════════════════════════════════════════════════════════════════
def _semestre_atual():
    # Fonte única de verdade em apps.extra_curricular.utils.semestre_atual
    # (reusada também pelo cálculo de CH justificada do professor).
    from apps.extra_curricular.utils import semestre_atual
    return semestre_atual()


def _extracurricular_navigation_context(user, unidade, semestre, raw_data=None):
    """Contadores compartilhados pelas abas do módulo extracurricular."""
    from apps.core.models import AtividadeEstagioSupervisao

    unidade_id = unidade.pk if unidade else None
    if raw_data is None:
        raw_data = get_pendencias_data(unidade_id, semestre)
    # Redução de CH e Licenças contam na página Justificativas; o resto no Extracurricular.
    raw_justificativas = linhas_do_modulo(raw_data, MODULO_JUSTIFICATIVAS)
    raw_data = [
        item for item in linhas_do_modulo(raw_data, MODULO_EXTRA)
        if not item.get("so_justificativas")
    ]

    pendencias_qs = PendenciaExtra.objects.filter(semestre=semestre)
    atividades_qs = AtividadeEstagioSupervisao.objects.for_user(user).filter(
        semestre=semestre,
    )
    if unidade_id:
        pendencias_qs = pendencias_qs.filter(unidade_id=unidade_id)
        atividades_qs = atividades_qs.filter(unidade_id=unidade_id)

    return {
        "nav_desup_pendentes_count": sum(
            1 for item in raw_data
            if item.get("pendencia") and item.get("status_token") == "pendente"
        ),
        "nav_desup_reprovados_count": sum(
            1 for item in raw_data
            if item.get("pendencia") and item.get("status_token") == "indeferido"
        ),
        "nav_desup_aprovados_count": sum(
            1 for item in raw_data
            if item.get("pendencia") and item.get("status_token") == "finalizado"
        ),
        "nav_pendencias_count": len({
            item["professor"].pk
            for item in raw_data
            if item.get("ch_faltante", 0) > 0
        }),
        "nav_rascunhos_count": pendencias_qs.filter(
            status=PendenciaExtra.StatusChoices.RASCUNHO,
        ).count(),
        **{
            f"nav_{token}_count": sum(
                1 for item in raw_data
                if item.get("pendencia")
                and item.get("status_token") != "rascunho"
                and item.get("justificativa_token") == token
            )
            for token in ("tcc", "extensao")
        },
        # Página "Justificativas": Redução de CH e Licenças já enviadas.
        "nav_justificativas_count": sum(
            1 for item in raw_justificativas
            if item.get("pendencia") and item.get("status_token") != "rascunho"
        ),
        "nav_estagios_count": atividades_qs.count(),
    }


# ══════════════════════════════════════════════════════════════════════════════
# PendenciaListView — /extracurriculares/pendencias/
# ══════════════════════════════════════════════════════════════════════════════
class PendenciaListView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """
    Lista professores com pendência de carga horária e seus registros de justificativa.
    """
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]
    template_name = "extra_curricular/pendencia_list.html"
    # True na página "Justificativas" do menu lateral (fora do módulo extracurricular).
    modo_justificativas = False

    def get(self, request):
        from apps.core.models import Unidade
        from apps.extra_curricular.services import get_pendencias_data

        if not self.modo_justificativas and request.GET.get("aba", "").strip().lower() == "justificativas":
            # Links antigos da aba: agora Justificativas é uma página própria do menu.
            params = request.GET.copy()
            params.pop("aba", None)
            destino = reverse("justificativas")
            return redirect(f"{destino}?{params.urlencode()}" if params else destino)

        user = request.user
        perfil = user.perfil
        modulo = MODULO_JUSTIFICATIVAS if self.modo_justificativas else MODULO_EXTRA
        request.session["extra_modulo"] = modulo

        semestre = request.GET.get("semestre", _semestre_atual())

        unidade = None
        if perfil == "COORDENADOR_UNIDADE":
            unidade = user.unidade
            if not unidade:
                messages.error(request, "Seu usuário não está vinculado a uma unidade.")
                return redirect("dashboard")
            unidades = [unidade]
        else:
            unidades = Unidade.objects.filter(status=True).order_by("nome")
            unidade_id = request.GET.get("unidade_id")
            unidade = Unidade.objects.filter(pk=unidade_id).first() if unidade_id else None

        q = request.GET.get("q", "").strip()
        # CORR-015: normaliza para o token canônico. O `replace(" ", "_")` mantém
        # compatível qualquer URL antiga com `?status=Sem registro`.
        status_filtro = request.GET.get("status", "").strip().lower().replace(" ", "_")
        justificativa_filtro = request.GET.get("justificativa", "").strip().lower()
        aba_ativa = request.GET.get("aba", "pendencias").strip().lower()
        if self.modo_justificativas:
            aba_ativa = "justificativas"
        is_desup = perfil == "DESUP" or user.is_superuser
        from apps.professors.models import Professor
        vinculo = request.GET.get('vinculo', '') if is_desup else ''
        if self.modo_justificativas:
            pass  # página "Justificativas": todas as enviadas, com filtro de status e tipo
        elif is_desup:
            # Para a DESUP, o estado é definido exclusivamente pelas três abas.
            # Ignora URLs antigas com ?status= para não cruzar filtros incompatíveis.
            status_filtro = ""
            if aba_ativa not in {"pendencias", "reprovados", "aprovados"}:
                aba_ativa = "pendencias"
        else:
            # Licença e Redução de CH deixaram de ser abas; URLs antigas caem em Pendências.
            if aba_ativa not in {"pendencias", "rascunhos", "tcc", "extensao"}:
                aba_ativa = "pendencias"

        # Dados de pendência
        unidade_id_to_filter = unidade.id if unidade else None
        if perfil == 'COORDENADOR_UNIDADE':
            unidade_id_to_filter = unidade.id

        # A busca textual é aplicada depois da montagem das linhas para alcançar
        # todos os dados exibidos (docente, ID, SEI, justificativa, status e CH),
        # não somente o nome do professor.
        raw_data = get_pendencias_data(unidade_id_to_filter, semestre)
        if vinculo in dict(Professor.VinculoEmpregaticioChoices.choices):
            raw_data = [
                item for item in raw_data
                if item['professor'].vinculo_empregaticio_codigo == vinculo
            ]

        nav_context = _extracurricular_navigation_context(
            user,
            unidade,
            semestre,
            raw_data=raw_data,
        )
        raw_data = linhas_do_modulo(raw_data, modulo)

        # Filtro de Status — CORR-015: compara com o token canônico calculado em
        # services.status_token(), o MESMO consumido pelos <option value> e pelo
        # data-status das linhas (filtro instantâneo em JS). Antes cada camada usava
        # um vocabulário próprio e "Sem registro" nunca casava com 'sem_registro'.
        pendencias_data = raw_data
        if aba_ativa != "justificativas" and (aba_ativa != "pendencias" or is_desup):
            # Linha neutra (docente só com redução/licença) fica só na aba Pendências.
            pendencias_data = [item for item in pendencias_data if not item.get("so_justificativas")]
        if aba_ativa == "justificativas":
            # Redução de CH e Licenças: as enviadas e, para a unidade, também os rascunhos.
            pendencias_data = [
                item for item in pendencias_data
                if item.get("pendencia")
                and (not is_desup or item.get("status_token") != "rascunho")
            ]
        elif is_desup:
            token_por_aba = {
                "pendencias": "pendente",
                "reprovados": "indeferido",
                "aprovados": "finalizado",
            }
            pendencias_data = [
                item for item in pendencias_data
                if item.get("pendencia")
                and item.get("status_token") == token_por_aba[aba_ativa]
            ]
        elif aba_ativa == "rascunhos":
            pendencias_data = [
                item for item in pendencias_data
                if item.get("status_token") == "rascunho"
            ]
        elif aba_ativa in {"tcc", "extensao"}:
            pendencias_data = [
                item for item in pendencias_data
                if item.get("pendencia")
                and item.get("status_token") != "rascunho"
                and item.get("justificativa_token") == aba_ativa
            ]
        if q:
            from apps.core.busca import texto_casa

            def corresponde_busca(item):
                professor = item["professor"]
                unidade_professor = getattr(professor, "unidade_principal", None)
                status_legenda = {
                    "rascunho": "Rascunho",
                    "pendente": "Pendente enviado em análise",
                    "finalizado": "Finalizado aprovado",
                    "indeferido": "Indeferido",
                    "parcial": "Finalizado parcialmente",
                    "sem_registro": "Sem registro",
                }.get(item.get("status_token"), "")
                return texto_casa(
                    q,
                    professor.nome,
                    professor.rh_nome,
                    professor.desup_nome,
                    professor.id_funcional,
                    professor.rh_matricula,
                    getattr(unidade_professor, "sigla", ""),
                    getattr(unidade_professor, "nome", ""),
                    item.get("sei_numero"),
                    item.get("justificativa_detalhe"),
                    item.get("justificativa_tipo"),
                    item.get("status_item"),
                    item.get("status_token"),
                    status_legenda,
                    item.get("meta_horas"),
                    item.get("ch_alocada"),
                    item.get("ch_pendente"),
                    item.get("ch_justificada"),
                    item.get("ch_faltante"),
                )

            pendencias_data = [item for item in pendencias_data if corresponde_busca(item)]
        if status_filtro:
            pendencias_data = [
                item for item in pendencias_data
                if item.get("status_token") == status_filtro
            ]
        if justificativa_filtro:
            pendencias_data = [
                item for item in pendencias_data
                if item.get("justificativa_token") == justificativa_filtro
            ]

        # Limita o HTML e o trabalho do navegador. Os filtros continuam sendo
        # aplicados sobre a base inteira antes de separar o lote atual.
        paginator = Paginator(pendencias_data, 20)
        page_obj = paginator.get_page(request.GET.get('page'))
        params = request.GET.copy()
        params.pop('page', None)

        # Semestres para o filtro
        semestres = _gerar_semestres()

        # O rascunho nasce em lote e deve continuar sendo editado em lote. A
        # listagem antes oferecia somente o link de cada docente, obrigando o
        # coordenador a reabrir uma pendência por vez. Mantemos um único atalho
        # com todos os docentes que ainda estão em rascunho no semestre atual.
        rascunho_professor_ids = ""
        rascunhos_count = 0
        if perfil == "COORDENADOR_UNIDADE" and semestre == _semestre_atual():
            rascunhos_qs = (
                PendenciaExtra.objects
                .filter(
                    unidade=unidade,
                    semestre=semestre,
                    status=PendenciaExtra.StatusChoices.RASCUNHO,
                )
                .order_by("professor__rh_nome", "pk")
            )
            rascunho_professor_ids = ",".join(
                str(professor_id)
                for professor_id in rascunhos_qs.values_list("professor_id", flat=True)
            )
            rascunhos_count = rascunhos_qs.count()

        ctx = {
            "unidades": unidades,
            "unidade_selecionada": unidade,
            "semestre": semestre,
            "semestres": semestres,
            "pendencias_data": page_obj.object_list,
            "page_obj": page_obj,
            "paginator": paginator,
            "is_paginated": page_obj.has_other_pages(),
            "querystring": params.urlencode(),
            "total_pendencias": paginator.count,
            "q": q,
            "is_desup": is_desup,
            "vinculos_empregaticios": Professor.VinculoEmpregaticioChoices.choices,
            "vinculo_atual": vinculo,
            "status_filtro": status_filtro,
            "justificativa_filtro": justificativa_filtro,
            "aba_ativa": aba_ativa,
            "modo_justificativas": self.modo_justificativas,
            "modulo": modulo,
            "url_lista": reverse("justificativas") if self.modo_justificativas else reverse("extra_curricular:pendencia_list"),
            "rascunho_professor_ids": rascunho_professor_ids,
            "rascunhos_count": rascunhos_count,
        }
        ctx.update(nav_context)
        try:
            ctx.update(build_window_lock_context(
                user,
                unidade=unidade,
                area_label='Justificativas',
                action_label='registrar justificativa extracurricular',
                target_label='justificativa extracurricular',
            ))
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Erro ao montar contexto de janela (extracurricular)")
            ctx.update({'window_fechada': False, 'window_aberta': True})
        return render(request, self.template_name, ctx)


class JustificativasListView(PendenciaListView):
    """Menu lateral "Justificativas": todas as justificativas enviadas, de qualquer tipo."""
    modo_justificativas = True


def _gerar_semestres():
    """Gera lista de semestres dos últimos 2 anos + próximo."""
    from django.utils import timezone
    ano = timezone.now().year
    result = []
    for a in range(ano + 1, ano - 2, -1):
        result += [f"{a}.2", f"{a}.1"]
    return result


# ══════════════════════════════════════════════════════════════════════════════
# PendenciaDetailView — /extracurriculares/pendencias/<pk>/
# ══════════════════════════════════════════════════════════════════════════════
class PendenciaCreateView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ["COORDENADOR_UNIDADE"]
    template_name    = "extra_curricular/pendencia_form.html"

    def get(self, request):
        from django.shortcuts import render
        from apps.extra_curricular.services import get_professores_com_pendencia

        user = request.user
        if not user.unidade:
            messages.error(request, 'Seu usuário não está vinculado a uma unidade.')
            return redirect('dashboard')

        professores_pendentes = get_professores_com_pendencia(user.unidade.pk, _semestre_atual())

        ctx = {
            "professores": professores_pendentes,
            "semestre_atual": _semestre_atual(),
            "modulo": _modulo(request),
        }
        ctx.update(build_window_lock_context(
            user,
            unidade=user.unidade,
            area_label='Justificativas',
            action_label='criar pendência extracurricular',
            target_label='pendência extracurricular',
        ))
        return render(request, self.template_name, ctx)

    def post(self, request):
        from apps.professors.models import Professor
        
        user = request.user
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='criar pendência extracurricular',
            target_label='pendência extracurricular',
            unidade=user.unidade,
            fallback_url=reverse('extra_curricular:pendencia_create'),
        )
        if blocked:
            return blocked

        # Só ids numéricos: "abc" no POST virava ValueError em get_object_or_404 (HTTP 500).
        professor_ids = [i for i in request.POST.getlist("professor_id") if i.isdigit()]

        if not professor_ids:
            messages.error(request, "Selecione pelo menos um professor válido.")
            return redirect("extra_curricular:pendencia_create")

        created_count = 0
        last_pendencia = None

        for prof_id in professor_ids:
            professor = Professor.objects.filter(pk=prof_id).first()

            if professor is None or professor.unidade_principal != user.unidade:
                continue # Pula inexistente ou de outra unidade por segurança

            pendencia, created = PendenciaExtra.objects.get_or_create(
                professor=professor,
                semestre=_semestre_atual(),
                defaults={
                    "unidade": professor.unidade_principal,
                    "criado_por": user,
                    "status": PendenciaExtra.StatusChoices.RASCUNHO
                }
            )
            last_pendencia = pendencia
            if created:
                created_count += 1
        
        # Redirecionar para a Mesa de Lote passando os IDs na querystring
        query_string = ",".join(prof_id for prof_id in professor_ids)
        return redirect(f"{reverse('extra_curricular:pendencia_lote')}?ids={query_string}")

class PendenciaLoteView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]
    template_name = "extra_curricular/pendencia_lote.html"

    def get(self, request):
        from apps.professors.models import Professor
        user = request.user
        _modulo(request)  # ?modulo= vindo da lista: define Justificativas × Extracurricular
        ids_str = request.GET.get("ids", "")
        if not ids_str:
            return redirect(_url_lista_modulo(request))
            
        prof_ids = [int(i) for i in ids_str.split(",") if i.isdigit()]
        professores = Professor.objects.filter(id__in=prof_ids)
        
        if user.perfil == "COORDENADOR_UNIDADE":
            professores = professores.filter(unidade_principal=user.unidade)
            
        pendencias = PendenciaExtra.objects.filter(professor__in=professores, semestre=_semestre_atual())
        
        # Pega o primeiro SEI encontrado para preencher o input único
        sei_unico = pendencias.exclude(sei_numero__isnull=True).exclude(sei_numero="").first()
        sei_numero = sei_unico.sei_numero if sei_unico else ""

        # Busca todos os itens das pendências
        from apps.extra_curricular.models import OrientacaoTCC, AtividadeExtensionista, ReducaoCargaHoraria
        tcc_items = OrientacaoTCC.objects.filter(pendencia__in=pendencias).select_related('pendencia__professor')
        ext_items = AtividadeExtensionista.objects.filter(pendencia__in=pendencias).select_related('pendencia__professor')
        red_items = ReducaoCargaHoraria.objects.filter(pendencia__in=pendencias).select_related('pendencia__professor')
        lic_items = LicencaDocente.objects.filter(pendencia__in=pendencias).select_related('pendencia__professor')

        from django.utils import timezone
        from apps.core.models import AtividadeEstagioSupervisao
        from apps.courses.models import CourseUnit
        sup_items = list(
            AtividadeEstagioSupervisao.objects.for_user(user)
            .filter(professor__in=professores, semestre=_semestre_atual())
            .select_related("professor", "curso")
            .order_by("professor__rh_nome", "-data_inicio")
        )
        cursos_unidade = (
            CourseUnit.objects.filter(unidade=user.unidade, ativo=True)
            .select_related("curso").order_by("curso__nome")
            if user.perfil == "COORDENADOR_UNIDADE" and user.unidade else []
        )

        ctx = {
            "sup_items": sup_items,
            "cursos_unidade": cursos_unidade,
            "tipos_estagio": AtividadeEstagioSupervisao.TipoChoices.choices,
            "hoje": timezone.localdate(),
            "professores": professores,
            "pendencias": pendencias,
            "sei_numero": sei_numero,
            "semestre": _semestre_atual(),
            "tcc_items": tcc_items,
            "ext_items": ext_items,
            "red_items": red_items,
            "lic_items": lic_items,
            "is_coordenador": user.perfil == "COORDENADOR_UNIDADE",
            "is_desup": user.perfil == "DESUP",
            "query_string": ids_str,
            "parecer_tcc_forms": [
                (item, ParecerTCCForm(instance=item, prefix=f"ptcc-{item.pk}"))
                for item in tcc_items
            ],
            "parecer_ext_forms": [
                (item, ParecerExtensaoForm(instance=item, prefix=f"pext-{item.pk}"))
                for item in ext_items
            ],
            "parecer_red_forms": [
                (item, ParecerReducaoForm(instance=item, prefix=f"pred-{item.pk}"))
                for item in red_items
            ],
            "parecer_lic_forms": [
                (item, ParecerLicencaForm(instance=item, prefix=f"plic-{item.pk}"))
                for item in lic_items
            ],
        }
        ctx.update(build_window_lock_context(
            user,
            unidade=user.unidade if user.perfil == "COORDENADOR_UNIDADE" else None,
            area_label='Justificativas',
            action_label='alterar justificativas extracurriculares',
            target_label='alocação extracurricular em lote',
        ))
        return render(request, self.template_name, ctx)


class PendenciaDetailView(LoginRequiredMixin, PerfilRequiredMixin, DetailView):
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]
    model = PendenciaExtra
    template_name = "extra_curricular/pendencia_detail.html"

    def get_queryset(self):
        qs = PendenciaExtra.objects.select_related("professor", "unidade", "professor__tipo_contrato")
        user = self.request.user
        if user.perfil == "COORDENADOR_UNIDADE":
            if user.unidade:
                return qs.filter(unidade=user.unidade)
            return qs.none()
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        object_ = self.object
        tcc_items = list(object_.orientacoes_tcc.all())
        ext_items = list(object_.atividades_extensao.all())
        red_items = list(object_.reducoes_ch.all())
        lic_items = list(object_.licencas.all())

        ctx.update({
            "modulo": _modulo(self.request),
            "is_coordenador": self.request.user.perfil == "COORDENADOR_UNIDADE",
            "is_desup": self.request.user.perfil == "DESUP" or self.request.user.is_superuser,
            "tcc_items": tcc_items,
            "ext_items": ext_items,
            "red_items": red_items,
            "lic_items": lic_items,
            "lic_form": LicencaDocenteFormSet(
                instance=object_, prefix="lic",
                queryset=LicencaDocente.objects.filter(pendencia=object_, bloqueado=False),
            ),
            "tcc_form": OrientacaoTCCFormSet(
                instance=object_, prefix="tcc",
                queryset=OrientacaoTCC.objects.filter(pendencia=object_, bloqueado=False),
            ),
            "ext_form": AtividadeExtensionistaFormSet(
                instance=object_, prefix="ext",
                queryset=AtividadeExtensionista.objects.filter(pendencia=object_, bloqueado=False),
            ),
            "red_form": ReducaoCargaHorariaFormSet(
                instance=object_, prefix="red",
                queryset=ReducaoCargaHoraria.objects.filter(pendencia=object_, bloqueado=False),
            ),
            "parecer_tcc_forms": [
                (item, ParecerTCCForm(instance=item, prefix=f"ptcc-{item.pk}"))
                for item in tcc_items
            ],
            "parecer_ext_forms": [
                (item, ParecerExtensaoForm(instance=item, prefix=f"pext-{item.pk}"))
                for item in ext_items
            ],
            "parecer_red_forms": [
                (item, ParecerReducaoForm(instance=item, prefix=f"pred-{item.pk}"))
                for item in red_items
            ],
            "parecer_lic_forms": [
                (item, ParecerLicencaForm(instance=item, prefix=f"plic-{item.pk}"))
                for item in lic_items
            ],
        })
        ctx.update(build_window_lock_context(
            self.request.user,
            unidade=object_.unidade,
            area_label='Justificativas',
            action_label='alterar justificativas extracurriculares',
            target_label=str(object_.professor.nome),
        ))
        return ctx

# ══════════════════════════════════════════════════════════════════════════════
# Salvar itens de justificativa via POST (HTMX ou redirect)
# Rotas separadas por tipo para manter código limpo
# ══════════════════════════════════════════════════════════════════════════════
class _BaseItemSaveView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Base para salvar itens inline de justificativa. Apenas Coordenador."""
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]
    formset_class    = None
    prefix           = None
    item_template    = None  # partial para re-renderizar via HTMX

    def _check_permissao(self, user, pendencia):
        if user.is_superuser or user.perfil == "DESUP":
            return True
        if user.perfil == "COORDENADOR_UNIDADE" and pendencia.unidade == user.unidade:
            return True
        raise PermissionDenied

    def post(self, request, pk):
        from django.shortcuts import render
        from django.utils import timezone
        
        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        self._check_permissao(request.user, pendencia)

        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='alterar justificativas extracurriculares',
            target_label=str(pendencia.professor.nome),
            unidade=pendencia.unidade,
            fallback_url=reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}),
        )
        if blocked:
            return blocked

        # Itens já enviados em definitivo (bloqueado=True) ficam fora do formset:
        # não podem ser editados nem marcados para exclusão pela unidade.
        formset = self.formset_class(
            request.POST, instance=pendencia, prefix=self.prefix,
            queryset=self.formset_class.model.objects.filter(pendencia=pendencia, bloqueado=False),
        )
        if formset.is_valid():
            formset.save()
            messages.success(request, "Salvo com sucesso.")
            return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))

        # Re-renderizar a página com erros
        return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))


class SalvarTCCView(_BaseItemSaveView):
    formset_class = OrientacaoTCCFormSet
    prefix        = "tcc"


class SalvarExtensaoView(_BaseItemSaveView):
    formset_class = AtividadeExtensionistaFormSet
    prefix        = "ext"


class SalvarReducaoView(_BaseItemSaveView):
    formset_class = ReducaoCargaHorariaFormSet
    prefix        = "red"


class SalvarLicencaView(_BaseItemSaveView):
    formset_class = LicencaDocenteFormSet
    prefix        = "lic"


# ══════════════════════════════════════════════════════════════════════════════
# Views de Lote — operam sobre múltiplas pendências de uma vez
# (mesa de trabalho: /extracurriculares/pendencias/lote/...)
# ══════════════════════════════════════════════════════════════════════════════
class _BaseLoteItemSaveView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Base para salvar itens em lote via POST."""
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]
    formset_class    = None
    prefix           = None

    def _get_pendencias(self, request):
        ids_str = request.POST.get("ids", "")
        ids = [int(i) for i in ids_str.split(",") if i.isdigit()]
        qs = PendenciaExtra.objects.filter(pk__in=ids)
        if request.user.perfil == "COORDENADOR_UNIDADE":
            qs = qs.filter(unidade=request.user.unidade)
        return qs

    def post(self, request):
        pendencias = self._get_pendencias(request)
        unidade = pendencias.first().unidade if pendencias.exists() else getattr(request.user, 'unidade', None)
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='alterar justificativas extracurriculares',
            target_label='alocação extracurricular em lote',
            unidade=unidade,
            fallback_url=reverse_lazy('extra_curricular:pendencia_lote'),
        )
        if blocked:
            return blocked

        for pendencia in pendencias:
            formset = self.formset_class(
                request.POST, instance=pendencia, prefix=self.prefix
            )
            if formset.is_valid():
                formset.save()
        messages.success(request, "Itens salvos em lote com sucesso.")
        ids_str = request.POST.get("ids", "")
        return redirect(f"{reverse_lazy('extra_curricular:pendencia_lote')}?ids={ids_str}")


def _erros_legiveis(form):
    """Achata os erros de um form numa única mensagem para exibir como toast."""
    mensagens = [erro for erros in form.errors.values() for erro in erros]
    return " ".join(mensagens) if mensagens else "Dados inválidos."


class _BaseItemLoteCreateView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """
    Base das rotas de inclusão da mesa de trabalho (um item por POST).

    Estas views gravavam o POST cru (`int(...)` / `Decimal(...)` direto no valor
    do request), sem form: entrada não numérica virava HTTP 500 e valores fora da
    regra (9 orientandos, horas negativas, nº de estudantes que estoura o
    `max_digits` do campo) eram persistidos, porque nem o `MaxValueValidator` do
    model nem o `clean` do form rodam em `objects.create()`. Agora o caminho do
    lote usa exatamente o mesmo `ModelForm` do caminho do detalhe.
    """
    allowed_profiles = ["COORDENADOR_UNIDADE"]
    form_class   = None
    acordeao     = ""   # âncora do accordion a reabrir no redirect
    msg_sucesso  = "Justificativa adicionada com sucesso."

    def _dados_do_form(self, request):
        """Ponto de extensão para normalizar o POST antes de validar."""
        return request.POST

    def post(self, request):
        ids_str = request.POST.get("ids", "")
        destino = (
            f"{reverse_lazy('extra_curricular:pendencia_lote')}?ids={ids_str}&open={self.acordeao}"
        )
        pendencia_id = request.POST.get("pendencia_id")
        if not pendencia_id:
            return redirect(destino)

        pendencia = get_object_or_404(
            PendenciaExtra, pk=pendencia_id, unidade=request.user.unidade
        )
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='alterar justificativas extracurriculares',
            target_label=str(pendencia.professor.nome),
            unidade=pendencia.unidade,
            fallback_url=reverse_lazy('extra_curricular:pendencia_lote'),
        )
        if blocked:
            return blocked

        form = self.form_class(self._dados_do_form(request))
        if not form.is_valid():
            messages.error(request, _erros_legiveis(form))
            return redirect(destino)

        item = form.save(commit=False)
        item.pendencia = pendencia
        item.save()
        messages.success(request, self.msg_sucesso)
        return redirect(destino)


class SalvarTCCLoteView(_BaseItemLoteCreateView):
    form_class  = OrientacaoTCCForm
    acordeao    = "tcc"
    msg_sucesso = "Orientação de TCC adicionada com sucesso."


class SalvarExtensaoLoteView(_BaseItemLoteCreateView):
    form_class  = AtividadeExtensionistaForm
    acordeao    = "ext"
    msg_sucesso = "Atividade extensionista adicionada com sucesso."


class SalvarReducaoLoteView(_BaseItemLoteCreateView):
    form_class  = ReducaoCargaHorariaForm
    acordeao    = "red"
    msg_sucesso = "Redução de carga horária adicionada com sucesso."

    def _dados_do_form(self, request):
        # A tela envia a vírgula decimal do pt-BR ("2,5"); o DecimalField do form
        # só entende ponto. Normaliza antes de validar para não recusar um valor
        # que o usuário digitou certo.
        dados = request.POST.copy()
        horas = dados.get("horas_reduzidas") or ""
        dados["horas_reduzidas"] = horas.replace(",", ".")
        return dados


class SalvarLicencaLoteView(_BaseItemLoteCreateView):
    form_class  = LicencaDocenteForm
    acordeao    = "lic"
    msg_sucesso = "Licença adicionada com sucesso."

    def _dados_do_form(self, request):
        dados = request.POST.copy()
        horas = dados.get("horas_reduzidas") or ""
        dados["horas_reduzidas"] = horas.replace(",", ".")
        return dados


class DeletarItemLoteView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Deleta um item de uma pendência em lote, redirecionando de volta."""
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]

    _map = {
        "tcc": OrientacaoTCC,
        "ext": AtividadeExtensionista,
        "red": ReducaoCargaHoraria,
        "lic": LicencaDocente,
    }

    def post(self, request, tipo, item_pk):
        model = self._map.get(tipo)
        if not model:
            messages.error(request, "Tipo inválido.")
            return redirect(_url_lista_modulo(request))
        item = get_object_or_404(model, pk=item_pk)
        pendencia = item.pendencia
        user = request.user
        if user.perfil == "COORDENADOR_UNIDADE" and pendencia.unidade != user.unidade:
            raise PermissionDenied
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='excluir justificativa extracurricular',
            target_label=str(pendencia.professor.nome),
            unidade=pendencia.unidade,
            fallback_url=reverse_lazy('extra_curricular:pendencia_lote'),
        )
        if blocked:
            return blocked
        if item.bloqueado:
            messages.error(request, "Esta justificativa já foi enviada em definitivo à DESUP e não pode ser excluída.")
            ids_str = request.POST.get("ids", "")
            return redirect(f"{reverse_lazy('extra_curricular:pendencia_lote')}?ids={ids_str}")
        item.delete()
        sincronizar_status_pendencia(pendencia)
        messages.success(request, "Item removido.")
        ids_str = request.POST.get("ids", "")
        return redirect(f"{reverse_lazy('extra_curricular:pendencia_lote')}?ids={ids_str}")


class EnviarParaDesupLoteView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Envia para DESUP todas as pendências do lote que possuem SEI."""
    allowed_profiles = ["COORDENADOR_UNIDADE"]

    def post(self, request):
        ids_str = request.POST.get("ids", "")
        prof_ids = [int(i) for i in ids_str.split(",") if i.isdigit()]
        semestre = _semestre_atual()
        pendencias = PendenciaExtra.objects.filter(
            professor_id__in=prof_ids,
            semestre=semestre,
            unidade=request.user.unidade
        )
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='enviar justificativas para a DESUP',
            target_label='alocação extracurricular em lote',
            unidade=request.user.unidade,
            fallback_url=reverse_lazy('extra_curricular:pendencia_lote'),
        )
        if blocked:
            return blocked
        enviadas = 0
        nomes_professores = []
        for pendencia in pendencias:
            pendencia.status = PendenciaExtra.StatusChoices.ENVIADO
            pendencia.save()
            # Envio definitivo: trava os itens já enviados.
            pendencia.bloquear_itens_enviados()
            enviadas += 1
            nomes_professores.append(pendencia.professor.nome)
        if enviadas:
            # Criar notificação para DESUP
            from apps.core.models import Notificacao
            unidade = request.user.unidade
            nomes_str = ", ".join(nomes_professores[:5])
            if len(nomes_professores) > 5:
                nomes_str += f" e mais {len(nomes_professores) - 5}"
            from django.urls import reverse
            Notificacao.objects.create(
                destinatario=None,
                unidade_destino=None,
                unidade_origem=unidade,
                titulo=f"📋 Pendência Extracurricular — {unidade.sigla}",
                mensagem=f"A unidade {unidade.nome} enviou {enviadas} justificativa(s) extracurricular(es) para aprovação ({semestre}). Docentes: {nomes_str}.",
                url_acao=f"{reverse('extra_curricular:pendencia_list')}?unidade_id={unidade.pk}&semestre={semestre}"
            )
            messages.success(request, f"{enviadas} pendência(s) enviada(s) para a DESUP.")
            return redirect(_url_lista_modulo(request))
        messages.error(request, "Nenhuma pendência encontrada para envio.")
        ids_str = request.POST.get("ids", "")
        return redirect(f"{reverse_lazy('extra_curricular:pendencia_lote')}?ids={ids_str}")


class PendenciaSEIUpdateLoteView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Atualiza o número SEI de todas as pendências do lote."""
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]

    def post(self, request):
        ids_str = request.POST.get("ids", "")
        sei_numero = request.POST.get("sei_numero", "").strip()
        prof_ids = [int(i) for i in ids_str.split(",") if i.isdigit()]
        semestre = _semestre_atual()
        qs = PendenciaExtra.objects.filter(professor_id__in=prof_ids, semestre=semestre)
        if request.user.perfil == "COORDENADOR_UNIDADE":
            qs = qs.filter(unidade=request.user.unidade)
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='alterar SEI das justificativas',
            target_label='alocação extracurricular em lote',
            unidade=request.user.unidade if request.user.perfil == "COORDENADOR_UNIDADE" else None,
            fallback_url=reverse_lazy('extra_curricular:pendencia_lote'),
        )
        if blocked:
            return blocked

        # `QuerySet.update()` vai direto ao banco e NÃO roda os validators do
        # model: o RegexValidator de `PendenciaExtra.sei_numero` era ignorado
        # aqui, enquanto o caminho individual (`editar_sei`) recusava o mesmo
        # valor. E um SEI inválido é justamente o que destrava o
        # `enviar_desup_lote`, que só checa se o campo está preenchido.
        # `run_validators` ignora valor vazio — limpar o SEI continua permitido.
        campo_sei = PendenciaExtra._meta.get_field("sei_numero")
        try:
            campo_sei.run_validators(sei_numero)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect(
                f"{reverse_lazy('extra_curricular:pendencia_lote')}?ids={ids_str}&sei_error=1"
            )

        updated = qs.update(sei_numero=sei_numero)
        messages.success(request, f"SEI atualizado em {updated} pendência(s).")
        return redirect(f"{reverse_lazy('extra_curricular:pendencia_lote')}?ids={ids_str}")


# ══════════════════════════════════════════════════════════════════════════════
# ParecerUpdateViews — exclusivo DESUP (atualiza parecer inline via POST)
# ══════════════════════════════════════════════════════════════════════════════
def _ch_aprovada_outros(pendencia, model_atual, item_pk):
    """Soma a CH já APROVADA nos demais itens da pendência (exclui o item sendo salvo).

    Só entram itens com `parecer_desup=APROVADO`, os mesmos que
    `PendenciaExtra.ch_total_justificada` contabiliza. Um item INDEFERIDO (ou
    ainda PENDENTE) não concede hora nenhuma, mas continua com `horas_aprovadas`
    preenchido — o `save()` dos models copia o valor solicitado. Somando todo
    mundo, um item indeferido seguia ocupando o limite do docente e impedia a
    DESUP de deferir os itens seguintes.
    """
    total = 0.0
    grupos = (
        (OrientacaoTCC, pendencia.orientacoes_tcc),
        (AtividadeExtensionista, pendencia.atividades_extensao),
        (ReducaoCargaHoraria, pendencia.reducoes_ch),
        (LicencaDocente, pendencia.licencas),
    )
    for model, related in grupos:
        qs = related.filter(parecer_desup=ParecerChoices.APROVADO)
        if model == model_atual:
            qs = qs.exclude(pk=item_pk)
        total += sum(float(item.ch_aprovada) for item in qs)
    return total


class _BaseParecerView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ["DESUP"]
    model_class      = None
    form_class       = None
    prefix_base      = ""

    def post(self, request, pk, item_pk):
        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        item      = get_object_or_404(self.model_class, pk=item_pk, pendencia=pendencia)
        form      = self.form_class(
            request.POST,
            instance=item,
            prefix=f"{self.prefix_base}-{item_pk}",
        )
        if form.is_valid():
            instance = form.save(commit=False)
            # A trava de limite só vale quando a DESUP está CONCEDENDO horas.
            # Rodando antes de olhar o parecer, ela barrava até o INDEFERIMENTO
            # (que não concede nada) e deixava a pendência em deadlock: acima do
            # limite não dava para aprovar nem para indeferir o item excessivo —
            # justamente a ação correta nesse caso.
            if instance.parecer_desup == ParecerChoices.APROVADO:
                limite = pendencia.professor.limite_horas_extra_efetivo
                outros = _ch_aprovada_outros(pendencia, self.model_class, item.pk)
                if (outros + float(instance.ch_aprovada)) > limite:
                    messages.error(
                        request,
                        f"Limite de horas extras excedido. O docente {pendencia.professor.nome} possui "
                        f"{limite}h disponíveis e as demais justificativas já somam {outros}h."
                    )
                    return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))
            instance.save()
            sincronizar_status_pendencia(pendencia)
            messages.success(request, "Parecer atualizado.")
        else:
            messages.error(request, f"Erro ao salvar parecer: {form.errors}")
        return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))


class ParecerTCCUpdateView(_BaseParecerView):
    model_class = OrientacaoTCC
    form_class  = ParecerTCCForm
    prefix_base = "ptcc"


class ParecerExtensaoUpdateView(_BaseParecerView):
    model_class = AtividadeExtensionista
    form_class  = ParecerExtensaoForm
    prefix_base = "pext"


class ParecerLicencaUpdateView(_BaseParecerView):
    model_class = LicencaDocente
    form_class  = ParecerLicencaForm
    prefix_base = "plic"


class ParecerReducaoUpdateView(_BaseParecerView):
    model_class = ReducaoCargaHoraria
    form_class  = ParecerReducaoForm
    prefix_base = "pred"


class _AcaoRapidaDesupView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Base das ações por item executadas pela DESUP na listagem."""

    allowed_profiles = ["DESUP"]
    _modelos = {
        "tcc": OrientacaoTCC,
        "ext": AtividadeExtensionista,
        "red": ReducaoCargaHoraria,
        "lic": LicencaDocente,
    }

    def _redirect(self, request):
        destino = request.POST.get("next", "")
        if destino and url_has_allowed_host_and_scheme(
            destino,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(destino)
        return redirect(_url_lista_modulo(request))


def _zerar_aprovacao_item(item):
    """Remove somente a quantidade/CH concedida pela DESUP no item informado."""
    if isinstance(item, OrientacaoTCC):
        item.num_orientandos_aprovados = 0
    elif isinstance(item, AtividadeExtensionista):
        item.num_estudantes_aprovados = 0
    else:
        item.horas_aprovadas = Decimal("0")


class ParecerRapidoDesupView(_AcaoRapidaDesupView):
    """Decisão simplificada da DESUP diretamente na listagem."""

    @transaction.atomic
    def post(self, request, pk, tipo, item_pk):
        model = self._modelos.get(tipo)
        if model is None:
            messages.error(request, "Tipo de justificativa inválido.")
            return self._redirect(request)

        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        item = get_object_or_404(model, pk=item_pk, pendencia=pendencia)
        parecer = request.POST.get("parecer_desup", "").strip().upper()
        motivo = request.POST.get("motivo_parecer", "").strip()

        if parecer not in {ParecerChoices.APROVADO, ParecerChoices.INDEFERIDO}:
            messages.error(request, "Selecione Aprovado ou Reprovado.")
            return self._redirect(request)
        if parecer == ParecerChoices.INDEFERIDO and not motivo:
            messages.error(request, "Informe a justificativa da reprovação.")
            return self._redirect(request)
        if pendencia.status == PendenciaExtra.StatusChoices.RASCUNHO:
            messages.error(request, "Rascunhos ainda não podem ser analisados pela DESUP.")
            return self._redirect(request)

        aprovado = parecer == ParecerChoices.APROVADO
        solicitada = (
            item.carga_horaria
            if isinstance(item, (OrientacaoTCC, AtividadeExtensionista))
            else item.horas_reduzidas
        )
        horas_txt = request.POST.get("horas_aprovadas", "").strip().replace(",", ".")
        horas = Decimal(str(solicitada or 0))
        if aprovado and horas_txt:
            try:
                horas = Decimal(horas_txt)
            except InvalidOperation:
                messages.error(request, "Informe um total de horas válido.")
                return self._redirect(request)
            if horas <= 0 or horas > Decimal(str(solicitada or 0)):
                messages.error(
                    request,
                    f"O total de horas a aprovar deve ser maior que zero e no máximo {solicitada}h.",
                )
                return self._redirect(request)

        if isinstance(item, (OrientacaoTCC, AtividadeExtensionista)):
            # TCC/extensão: 0,5h por orientando/estudante.
            qtd = int((horas / Decimal("0.5")).to_integral_value()) if aprovado else 0
            if isinstance(item, OrientacaoTCC):
                item.num_orientandos_aprovados = qtd
            else:
                item.num_estudantes_aprovados = qtd
        else:
            item.horas_aprovadas = horas if aprovado else Decimal("0")

        item.parecer_desup = parecer
        item.motivo_parecer = motivo

        if aprovado:
            limite = pendencia.professor.limite_horas_extra_efetivo
            outros = _ch_aprovada_outros(pendencia, model, item.pk)
            if (outros + float(item.ch_aprovada)) > limite:
                messages.error(
                    request,
                    f"Limite de horas extras excedido. O docente {pendencia.professor.nome} possui "
                    f"{limite}h disponíveis e as demais justificativas já somam {outros}h.",
                )
                return self._redirect(request)

        item.save()
        sincronizar_status_pendencia(pendencia)
        messages.success(
            request,
            "Justificativa aprovada e horas contabilizadas."
            if aprovado
            else "Justificativa reprovada; as horas não foram contabilizadas.",
        )
        return self._redirect(request)


class CancelarExtracurricularDesupView(_AcaoRapidaDesupView):
    """Cancela um único extracurricular aprovado, preservando o histórico."""

    @transaction.atomic
    def post(self, request, pk, tipo, item_pk):
        model = self._modelos.get(tipo)
        if model is None:
            messages.error(request, "Tipo de justificativa inválido.")
            return self._redirect(request)

        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        item = get_object_or_404(model, pk=item_pk, pendencia=pendencia)
        if item.parecer_desup != ParecerChoices.APROVADO:
            messages.error(request, "Somente um extracurricular aprovado pode ser cancelado.")
            return self._redirect(request)

        motivo = request.POST.get("motivo_cancelamento", "").strip()
        _zerar_aprovacao_item(item)
        item.parecer_desup = ParecerChoices.INDEFERIDO
        item.motivo_parecer = motivo or "Aprovação cancelada pela DESUP."
        item.save()
        sincronizar_status_pendencia(pendencia)

        messages.success(
            request,
            "Extracurricular cancelado. A carga horária deixou de ser contabilizada.",
        )
        return self._redirect(request)


class ExcluirExtracurricularDesupView(_AcaoRapidaDesupView):
    """Exclui definitivamente um extracurricular (qualquer parecer); só a DESUP."""

    @transaction.atomic
    def post(self, request, pk, tipo, item_pk):
        model = self._modelos.get(tipo)
        if model is None:
            messages.error(request, "Tipo de justificativa inválido.")
            return self._redirect(request)

        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        item = get_object_or_404(model, pk=item_pk, pendencia=pendencia)
        descricao = str(item)
        item.delete()

        restantes = any(
            rel.exists()
            for rel in (
                pendencia.orientacoes_tcc,
                pendencia.atividades_extensao,
                pendencia.reducoes_ch,
                pendencia.licencas,
            )
        )
        if restantes:
            sincronizar_status_pendencia(pendencia)
        else:
            # Sem nenhum item, a pendência vazia não tem mais o que analisar.
            pendencia.delete()

        from apps.core.services import registrar_evento_prioridade1
        registrar_evento_prioridade1(
            request, "EXTRACURRICULAR_EXCLUIDO", f"{descricao}; pendência {pk}; item {tipo}:{item_pk}.",
        )
        messages.success(request, "Extracurricular excluído.")
        return self._redirect(request)


class PendenciaStatusUpdateView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """
    Ação de "Finalizar" (consolidação) da DESUP, exclusiva do perfil DESUP.

    A decisão por item é feita nos endpoints ``parecer_*`` (Autorizar/Indeferir).
    Esta view apenas registra o motivo geral (se enviado) e deriva o status
    agregado da pendência a partir dos pareceres já gravados nos itens
    (via ``sincronizar_status_pendencia``). NÃO sobrescreve pareceres nem
    recalcula horas.
    """
    allowed_profiles = ["DESUP"]

    def post(self, request, pk):
        pendencia = get_object_or_404(PendenciaExtra, pk=pk)

        motivo = request.POST.get("motivo_status_desup", "").strip()
        if motivo != pendencia.motivo_status_desup:
            pendencia.motivo_status_desup = motivo
            pendencia.save(update_fields=["motivo_status_desup", "data_atualizacao"])

        sincronizar_status_pendencia(pendencia)

        messages.success(request, "Decisão consolidada com sucesso.")
        return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pendencia.pk}))


class PendenciaReabrirView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """
    Reabre uma pendência já finalizada (APROVADO), exclusiva do perfil DESUP.

    Reverte o parecer de todos os itens para PENDENTE (mantendo as horas já
    aprovadas como ponto de partida) e deriva o status agregado novamente via
    ``sincronizar_status_pendencia``, permitindo à DESUP ajustar os pareceres
    e as horas aprovadas antes de finalizar de novo.
    """
    allowed_profiles = ["DESUP"]

    def post(self, request, pk):
        pendencia = get_object_or_404(PendenciaExtra, pk=pk)

        # CORR-023: PARCIAL também é análise concluída e, portanto, reabrível.
        if pendencia.status not in PendenciaExtra.STATUS_FINALIZADOS:
            messages.error(request, "Só é possível reabrir uma pendência já finalizada.")
            return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pendencia.pk}))

        # Reverte o parecer de todos os itens para PENDENTE (mantendo as horas já
        # aprovadas como ponto de partida) e re-deriva o status agregado. Enquanto o
        # status não voltar a APROVADO, a CH aprovada anteriormente deixa de contar.
        with transaction.atomic():
            for related in (pendencia.orientacoes_tcc, pendencia.atividades_extensao, pendencia.reducoes_ch, pendencia.licencas):
                related.update(parecer_desup=ParecerChoices.PENDENTE)
            sincronizar_status_pendencia(pendencia)

        messages.success(request, "Pendência reaberta. Ajuste os pareceres e as horas aprovadas e finalize novamente.")
        return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pendencia.pk}))


# ══════════════════════════════════════════════════════════════════════════════
# API JSON para cálculo de CH (usado via JS no frontend)
# ══════════════════════════════════════════════════════════════════════════════
class CalcularCHView(LoginRequiredMixin, View):
    def get(self, request):
        tipo = request.GET.get("tipo")  # "tcc" | "extensao"
        try:
            n = int(request.GET.get("n", 0))
        except (TypeError, ValueError):
            n = 0

        if tipo == "tcc":
            from apps.extra_curricular.services import calcular_ch_tcc
            ch = float(calcular_ch_tcc(n))
        elif tipo == "extensao":
            from apps.extra_curricular.services import calcular_ch_extensao
            ch = float(calcular_ch_extensao(n))
        else:
            return JsonResponse({"error": "tipo inválido"}, status=400)

        return JsonResponse({"ch": ch})


# ══════════════════════════════════════════════════════════════════════════════
# Deletar itens individuais
# ══════════════════════════════════════════════════════════════════════════════
class DeletarItemView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]

    _map = {
        "tcc":    OrientacaoTCC,
        "ext":    AtividadeExtensionista,
        "red":    ReducaoCargaHoraria,
        "lic":    LicencaDocente,
    }

    def post(self, request, pk, tipo, item_pk):
        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        user = request.user
        if user.perfil == "COORDENADOR_UNIDADE" and pendencia.unidade != user.unidade:
            raise PermissionDenied

        # Esta era a única rota de escrita do app sem a trava de janela — a gêmea
        # de lote (`DeletarItemLoteView`) já a aplicava. Sem ela, a unidade
        # apagava justificativa fora do prazo sem que a DESUP fosse notificada da
        # tentativa (o modal do front também não aparecia: os botões da lixeira
        # chamavam `form.submit()`, que não dispara o evento `submit`).
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='excluir justificativa extracurricular',
            target_label=str(pendencia.professor.nome),
            unidade=pendencia.unidade,
            fallback_url=reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}),
        )
        if blocked:
            return blocked

        model = self._map.get(tipo)
        if not model:
            messages.error(request, "Tipo inválido.")
            return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))

        item = get_object_or_404(model, pk=item_pk, pendencia=pendencia)
        if item.bloqueado:
            messages.error(request, "Esta justificativa já foi enviada em definitivo à DESUP e não pode ser excluída.")
            return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))
        item.delete()
        sincronizar_status_pendencia(pendencia)
        messages.success(request, "Item removido.")
        return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))


# ══════════════════════════════════════════════════════════════════════════════
# Enviar para DESUP
# ══════════════════════════════════════════════════════════════════════════════
class EnviarParaDesupView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ["COORDENADOR_UNIDADE"]

    def post(self, request, pk):
        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        user = request.user
        if pendencia.unidade != user.unidade and not user.is_superuser:
            raise PermissionDenied
        blocked = enforce_window_or_redirect(
            request,
            area_label='Justificativas',
            action_label='enviar justificativa para a DESUP',
            target_label=str(pendencia.professor.nome),
            unidade=pendencia.unidade,
            fallback_url=reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}),
        )
        if blocked:
            return blocked

        pendencia.status = PendenciaExtra.StatusChoices.ENVIADO
        pendencia.save()
        # Envio definitivo: trava os itens já enviados (unidade não edita/exclui mais).
        pendencia.bloquear_itens_enviados()
        messages.success(request, "Justificativa enviada para análise da DESUP.")
        return redirect(reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pk}))

# ══════════════════════════════════════════════════════════════════════════════
# Avisar Unidade (DESUP)
# ══════════════════════════════════════════════════════════════════════════════
class AvisarUnidadeView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ["DESUP"]

    def post(self, request, pk):
        from apps.core.models import Notificacao
        from django.urls import reverse
        
        pendencia = get_object_or_404(PendenciaExtra, pk=pk)
        
        # Cria a notificação para a unidade
        Notificacao.objects.create(
            unidade_destino=pendencia.unidade,
            titulo="Aviso de Pendência Extracurricular",
            mensagem=f"O(a) docente {pendencia.professor.nome} possui carga horária pendente no semestre {pendencia.semestre}. Por favor, acesse o módulo Extracurricular e justifique a falta.",
            url_acao=reverse('extra_curricular:pendencia_detail', args=[pendencia.pk])
        )
        
        messages.success(request, f"Aviso enviado para a unidade {pendencia.unidade.sigla}.")

        raw_next = request.POST.get("next", request.META.get("HTTP_REFERER", "/"))
        next_url = raw_next if url_has_allowed_host_and_scheme(
            raw_next, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ) else "/"
        return redirect(next_url)

# ══════════════════════════════════════════════════════════════════════════════
# Editar SEI da Pendência (Coordenador)
# ══════════════════════════════════════════════════════════════════════════════
class PendenciaSEIUpdateView(LoginRequiredMixin, PerfilRequiredMixin, UpdateView):
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]
    model = PendenciaExtra
    fields = ["sei_numero"]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(build_window_lock_context(
            self.request.user,
            unidade=self.object.unidade,
            area_label='Justificativas',
            action_label='alterar SEI das justificativas',
            target_label=str(self.object.professor.nome),
        ))
        return ctx
    
    def form_valid(self, form):
        pendencia = form.instance
        blocked = enforce_window_or_redirect(
            self.request,
            area_label='Justificativas',
            action_label='alterar SEI das justificativas',
            target_label=str(pendencia.professor.nome) if getattr(pendencia, 'professor_id', None) else 'pendência',
            unidade=pendencia.unidade if getattr(pendencia, 'unidade_id', None) else getattr(self.request.user, 'unidade', None),
            fallback_url=reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": pendencia.pk}),
        )
        if blocked:
            return blocked
        messages.success(self.request, "Número SEI atualizado com sucesso.")
        return super().form_valid(form)
        
    def form_invalid(self, form):
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(self.request, f"Erro no campo {field}: {error}")
        return redirect(self.get_success_url())

    def get_success_url(self):
        return reverse_lazy("extra_curricular:pendencia_detail", kwargs={"pk": self.object.pk})
        
    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        user = self.request.user
        if user.perfil == "COORDENADOR_UNIDADE" and obj.unidade != user.unidade:
            raise PermissionDenied
        return obj


# ==============================================================================
# Prioridade 1.1 - Supervisão de Estágio (Módulo Extracurricular)
# ==============================================================================

class SupervisaoEstagioListView(LoginRequiredMixin, PerfilRequiredMixin, TemplateView):
    """
    Janela de Supervisão de Estágio na Alocação Extracurricular.
    Permite à Unidade gerenciar as atividades de coordenação, supervisão e orientação de estágio.
    """
    allowed_profiles = ["COORDENADOR_UNIDADE", "DESUP"]
    template_name = "extra_curricular/supervisao_estagio_list.html"

    def get_context_data(self, **kwargs):
        from decimal import Decimal
        from django.utils import timezone
        from apps.allocations.services import semestre_atual
        from apps.core.forms import AtividadeEstagioSupervisaoUnidadeForm
        from apps.core.models import AtividadeEstagioSupervisao, Unidade
        from apps.core.views import _mapa_alocacoes_sala_por_professor

        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        perfil = user.perfil
        hoje = timezone.localdate()
        semestre_corrente = semestre_atual()

        unidade = None
        unidades = []
        if perfil == "COORDENADOR_UNIDADE":
            unidade = user.unidade
            if not unidade:
                messages.error(self.request, "Seu usuário não está vinculado a uma unidade.")
                return ctx
            unidades = [unidade]
        else:
            unidades = Unidade.objects.filter(status=True).order_by("nome")
            unidade_id = self.request.GET.get("unidade_id")
            unidade = Unidade.objects.filter(pk=unidade_id).first() if unidade_id else None

        atividades_estagio = []
        if unidade:
            atividades_estagio = list(
                AtividadeEstagioSupervisao.objects.for_user(user)
                .filter(unidade=unidade)
                .select_related("professor", "curso", "curso__curso")
                .order_by("-semestre", "-data_inicio", "professor__rh_nome")[:200]
            )

        prof_ids = {a.professor_id for a in atividades_estagio}
        mapa_sala = _mapa_alocacoes_sala_por_professor(prof_ids) if prof_ids else {}

        for atividade in atividades_estagio:
            info_sala = mapa_sala.get(atividade.professor_id)
            atividade.em_sala = bool(info_sala)
            atividade.disciplinas_sala = info_sala["disciplinas"] if info_sala else []
            atividade.horas_sala = info_sala["horas_sala"] if info_sala else Decimal("0.00")
            if unidade:
                atividade.edit_form = AtividadeEstagioSupervisaoUnidadeForm(
                    instance=atividade,
                    unidade=unidade,
                    auto_id=f"id_editestagio{atividade.pk}_%s",
                )

        form_nova = None
        if unidade:
            form_nova = AtividadeEstagioSupervisaoUnidadeForm(
                unidade=unidade,
                auto_id="id_novoestagio_%s",
                initial={"data_inicio": hoje, "semestre": semestre_corrente, "num_estudantes": 1},
            )

        ctx.update({
            "unidade": unidade,
            "unidade_selecionada": unidade,
            "unidades": unidades,
            "hoje": hoje,
            "semestre_corrente": semestre_corrente,
            "atividades_estagio": atividades_estagio,
            "form_nova_atividade_estagio": form_nova,
            "is_coordenador": perfil == "COORDENADOR_UNIDADE",
            "is_desup": perfil == "DESUP" or user.is_superuser,
            "retorno": reverse_lazy("extra_curricular:supervisao_estagio"),
            "aba_ativa": "supervisao",
        })
        ctx.update(_extracurricular_navigation_context(
            user,
            unidade,
            semestre_corrente,
        ))
        return ctx


class AtividadeEstagioCreateView(LoginRequiredMixin, PerfilRequiredMixin, CreateView):
    allowed_profiles = ["COORDENADOR_UNIDADE"]
    template_name = "core/prioridade1/form_unidade.html"
    success_url = reverse_lazy("extra_curricular:supervisao_estagio")

    def get_success_url(self):
        # Permite voltar à mesa de lote quando o cadastro nasceu de lá.
        destino = self.request.POST.get("next", "")
        if destino.startswith("/") and url_has_allowed_host_and_scheme(
            destino, allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            return destino
        return str(self.success_url)

    def get_form_class(self):
        from apps.core.forms import AtividadeEstagioSupervisaoUnidadeForm
        return AtividadeEstagioSupervisaoUnidadeForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["unidade"] = self.request.user.unidade
        return kwargs

    def form_valid(self, form):
        from decimal import Decimal
        from apps.core.services import registrar_evento_prioridade1
        unidade = self.request.user.unidade
        form.instance.unidade = unidade
        form.instance.criado_por = self.request.user
        form.instance.carga_reducao_horas = Decimal("0.00")
        response = super().form_valid(form)
        registrar_evento_prioridade1(
            self.request,
            "ATIVIDADE_ESTAGIO_UNIDADE_CRIADA",
            f"Atividade estágio {self.object.pk}; unidade {unidade.pk}; "
            f"tipo {self.object.tipo}; professor {self.object.professor_id}.",
        )
        messages.success(self.request, "Atividade de estágio e supervisão registrada com sucesso.")
        return response


class AtividadeEstagioUpdateView(LoginRequiredMixin, PerfilRequiredMixin, UpdateView):
    allowed_profiles = ["COORDENADOR_UNIDADE"]
    template_name = "core/prioridade1/form_unidade.html"
    success_url = reverse_lazy("extra_curricular:supervisao_estagio")

    def get_queryset(self):
        from apps.core.models import AtividadeEstagioSupervisao
        unidade = self.request.user.unidade
        return (
            AtividadeEstagioSupervisao.objects.for_user(self.request.user)
            .filter(unidade=unidade)
            .select_related("unidade", "professor", "curso")
        )

    def get_form_class(self):
        from apps.core.forms import AtividadeEstagioSupervisaoUnidadeForm
        return AtividadeEstagioSupervisaoUnidadeForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["unidade"] = self.object.unidade
        return kwargs

    def form_valid(self, form):
        from apps.core.models import AtividadeEstagioSupervisao
        from apps.core.services import registrar_evento_prioridade1
        original = AtividadeEstagioSupervisao.objects.only("unidade_id", "carga_reducao_horas").get(
            pk=self.object.pk
        )
        form.instance.unidade_id = original.unidade_id
        form.instance.carga_reducao_horas = original.carga_reducao_horas
        response = super().form_valid(form)
        registrar_evento_prioridade1(
            self.request,
            "ATIVIDADE_ESTAGIO_UNIDADE_ATUALIZADA",
            f"Atividade estágio {self.object.pk}; unidade {self.object.unidade_id}; tipo {self.object.tipo}.",
        )
        messages.success(self.request, "Atividade de estágio e supervisão atualizada com sucesso.")
        return response


class AtividadeEstagioEncerrarView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ["COORDENADOR_UNIDADE"]
    http_method_names = ["post", "head", "options"]

    def post(self, request, pk):
        from django.db import transaction
        from django.utils import timezone
        from apps.core.models import AtividadeEstagioSupervisao
        from apps.core.services import registrar_evento_prioridade1

        unidade = request.user.unidade
        with transaction.atomic():
            atividade = get_object_or_404(
                AtividadeEstagioSupervisao.objects.for_user(request.user)
                .filter(unidade=unidade)
                .select_for_update(),
                pk=pk,
            )
            hoje = timezone.localdate()
            if atividade.data_fim and atividade.data_fim < hoje:
                messages.info(request, "Esta atividade de estágio/supervisão já estava encerrada.")
                return redirect("extra_curricular:supervisao_estagio")
            atividade.data_fim = max(hoje, atividade.data_inicio)
            atividade.save(update_fields=["data_fim", "atualizado_em"])
            registrar_evento_prioridade1(
                request,
                "ATIVIDADE_ESTAGIO_UNIDADE_ENCERRADA",
                f"Atividade estágio {atividade.pk}; unidade {unidade.pk}; fim {atividade.data_fim}.",
            )
        messages.success(request, "Atividade de estágio e supervisão encerrada com sucesso.")
        return redirect("extra_curricular:supervisao_estagio")
