import logging

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .models import (
    AuditoriaGlobal,
    ExcecaoCargaUnidade,
    JanelaEntrega,
    Notificacao,
    SolicitacaoProfessorExterno,
)
from .tasks import send_email_task
from .communication import get_desup_recipients

logger = logging.getLogger(__name__)


ACTIVE_WINDOW_STATUSES = (
    JanelaEntrega.StatusChoices.ABERTO,
    JanelaEntrega.StatusChoices.REABERTO,
)


def obter_reducao_cargo_unidade(cargo, unidade):
    from .models import ConfiguracaoCargoDiretivoUnidade

    valor = ConfiguracaoCargoDiretivoUnidade.objects.filter(
        cargo=cargo, unidade=unidade,
    ).values_list('carga_reducao_horas', flat=True).first()
    return cargo.carga_reducao_horas if valor is None else valor


@transaction.atomic
def configurar_reducao_cargo_unidade(cargo, unidade, carga_reducao_horas):
    from .models import ConfiguracaoCargoDiretivoUnidade, OcupacaoEquipeDiretiva

    configuracao = ConfiguracaoCargoDiretivoUnidade(
        cargo=cargo, unidade=unidade, carga_reducao_horas=carga_reducao_horas,
    )
    # Valida o valor também para chamadas fora do formulário; o upsert trata o par.
    configuracao.full_clean(validate_unique=False, validate_constraints=False)
    configuracao, _ = ConfiguracaoCargoDiretivoUnidade.objects.update_or_create(
        cargo=cargo, unidade=unidade,
        defaults={'carga_reducao_horas': configuracao.carga_reducao_horas},
    )
    # Mantém a regra de acompanhar o padrão apenas para ocupações vigentes
    # herdadas. Histórico, agendamentos e reduções individuais são preservados.
    OcupacaoEquipeDiretiva.objects.filter(
        OcupacaoEquipeDiretiva.filtro_vigente(),
        cargo=cargo, unidade=unidade, reducao_personalizada=False,
    ).update(carga_reducao_horas=configuracao.carga_reducao_horas)
    return configuracao


def user_can_bypass_window(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.perfil == "DESUP"))


def fechar_janelas_expiradas():
    """
    Fecha automaticamente as janelas cujo período (data_fim) já passou, mas que
    ainda estão com status Aberto/Reaberto (o status deve refletir o fim do prazo,
    em vez de permanecer em aberto/reaberto indefinidamente).
    """
    from django.utils import timezone

    # timezone.localdate() (e não timezone.now().date()): com USE_TZ=True o `now()`
    # é UTC, então das 21h à meia-noite de Brasília o "hoje" já era o dia seguinte
    # em UTC — a janela era gravada como Fechado 3h antes do fim do prazo.
    hoje = timezone.localdate()
    JanelaEntrega.objects.filter(
        status__in=ACTIVE_WINDOW_STATUSES,
        data_fim__lt=hoje,
    ).update(status=JanelaEntrega.StatusChoices.FECHADO)


def get_delivery_window(unidade=None):
    """
    Devolve a janela vigente (ativa hoje) para a unidade, ou a global, ou None.

    Fonte de verdade única do bloqueio: views, `enforce_window_or_redirect` e o
    context processor do banner devem todos passar por aqui, senão a tela e o POST
    divergem (banner verde + ação bloqueada).
    """
    from django.utils import timezone

    fechar_janelas_expiradas()
    hoje = timezone.localdate()
    # O recorte de data entra já no queryset: filtrar antes do order_by é o que
    # garante que uma janela FUTURA da unidade (data_inicio > hoje) não "roube" a
    # vez da vigente. Antes pegava-se a de data_inicio mais recente e só depois se
    # testava `is_ativa` — se a escolhida não estivesse valendo, as demais janelas
    # da unidade nem eram consideradas e a unidade caía na global (ou em nada).
    qs = JanelaEntrega.objects.filter(
        status__in=ACTIVE_WINDOW_STATUSES,
        data_inicio__lte=hoje,
        data_fim__gte=hoje,
    )

    if unidade:
        # Override explícito de fechamento para esta unidade tem prioridade absoluta,
        # mas SOMENTE se a janela Fechado cobrir hoje. Sem esse recorte, qualquer
        # janela antiga da unidade — que `fechar_janelas_expiradas` marca como
        # Fechado ao vencer — virava um bloqueio permanente: nem uma nova janela da
        # unidade nem a global conseguiam reabrir a unidade.
        fechado_override = JanelaEntrega.objects.filter(
            unidade=unidade,
            status=JanelaEntrega.StatusChoices.FECHADO,
            data_inicio__lte=hoje,
            data_fim__gte=hoje,
        ).exists()
        if fechado_override:
            return None

        # A janela da unidade vence a global por ser consultada primeiro — não por
        # ordenação num queryset misto, que depende do backend do banco.
        janela_unidade = qs.filter(unidade=unidade).order_by("-data_inicio", "-pk").first()
        if janela_unidade:
            return janela_unidade

    janela_global = qs.filter(unidade__isnull=True).order_by("-data_inicio", "-pk").first()
    if janela_global:
        return janela_global

    return None


def can_user_edit_within_window(user, unidade=None):
    if user_can_bypass_window(user):
        return True
    return get_delivery_window(unidade) is not None


def build_window_lock_context(user, unidade=None, area_label="", action_label="", target_label="registro"):
    unidade = unidade or getattr(user, "unidade", None)
    janela = get_delivery_window(unidade)
    fechada = not user_can_bypass_window(user) and janela is None

    return {
        "window_fechada": fechada,
        "window_aberta": not fechada,
        "window_area_label": area_label,
        "window_action_label": action_label or "alterar dados",
        "window_target_label": target_label or "registro",
        "window_unit_id": unidade.pk if unidade else "",
        "window_unit_sigla": unidade.sigla if unidade else "",
        "window_ticket_url": reverse("core:solicitar_chamado_alteracao"),
        "window_message": (
            "Janela de entrega fechada. A alteração foi bloqueada e registrada para a DESUP."
            if fechada
            else ""
        ),
        "window_title": "Janela de entrega fechada" if fechada else "",
    }


def record_window_attempt(request, *, area_label, action_label, target_label="", unidade=None, details=""):
    unidade = unidade or getattr(request.user, "unidade", None)
    unidade_label = f"{unidade.sigla} - {unidade.nome}" if unidade else "Geral"
    username = request.user.get_full_name() or request.user.email
    mensagem = (
        f"O usuário {username} tentou {action_label} fora da janela de entrega. "
        f"Área: {area_label}. Alvo: {target_label or 'registro'}. "
        f"Unidade: {unidade_label}."
    )
    if details:
        mensagem = f"{mensagem} Detalhes: {details}."

    Notificacao.objects.create(
        destinatario=None,
        unidade_destino=None,
        unidade_origem=unidade,
        titulo=f"Tentativa bloqueada - {area_label}",
        mensagem=mensagem,
        url_acao=reverse("core:janela_list"),
    )

    logger.warning(
        "Tentativa bloqueada fora da janela",
        extra={
            "user_id": request.user.id,
            "user_email": request.user.email,
            "perfil": request.user.perfil,
            "area": area_label,
            "action": action_label,
            "target": target_label,
            "unit_id": unidade.pk if unidade else None,
            "path": request.path,
        },
    )


def enforce_window_or_redirect(request, *, area_label, action_label, target_label="", unidade=None, details="", fallback_url=None):
    if can_user_edit_within_window(request.user, unidade):
        return None

    record_window_attempt(
        request,
        area_label=area_label,
        action_label=action_label,
        target_label=target_label,
        unidade=unidade,
        details=details,
    )
    from django.contrib import messages
    from django.shortcuts import redirect

    messages.error(
        request,
        "Janela de entrega fechada. A alteração foi bloqueada e a DESUP foi avisada.",
    )
    return redirect(fallback_url or request.META.get("HTTP_REFERER") or "/")


def create_window_ticket(*, request, area_label, action_label, target_label="", details="", unidade=None, next_url=""):
    unidade = unidade or getattr(request.user, "unidade", None)
    unidade_label = f"{unidade.sigla} - {unidade.nome}" if unidade else "Geral"
    username = request.user.get_full_name() or request.user.email
    titulo = f"Chamado - {area_label}"
    mensagem = (
        f"O gestor {username} solicitou abertura de chamado para {action_label} "
        f"fora da janela de entrega.\n\n"
        f"Área: {area_label}\n"
        f"Unidade: {unidade_label}\n"
        f"Alvo: {target_label or 'registro'}\n"
        f"Detalhes: {details or 'Sem detalhes adicionais.'}\n"
        f"Solicitante: {request.user.email}"
    )

    notificacao = Notificacao.objects.create(
        destinatario=None,
        unidade_destino=None,
        unidade_origem=unidade,
        titulo=titulo,
        mensagem=mensagem,
        url_acao=reverse("core:janela_list"),
    )

    # O signal distingue supressão, fila e falha; enfileirar não confirma entrega.
    email_status = notificacao._email_status

    logger.info(
        "Chamado de alteração criado",
        extra={
            "user_id": request.user.id,
            "perfil": request.user.perfil,
            "area": area_label,
            "action": action_label,
            "target": target_label,
            "unit_id": unidade.pk if unidade else None,
            "email_status": email_status,
        },
    )
    return email_status


def registrar_evento_prioridade1(request, acao, detalhes):
    """Registra eventos administrativos sem incluir segredos ou conteúdo médico.

    O evento sai com autor, perfil, unidade, data/hora e, quando a mesma requisição
    alterou cadastros (ocupação, cargo, limite...), com o detalhe do que mudou.
    """
    from .audit import registrar

    return registrar(request, acao, detalhes)


def _exigir_desup(user):
    autorizado = bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.perfil == "DESUP"
            or user.groups.filter(name="Admin DESUP").exists()
        )
    )
    if not autorizado:
        raise PermissionDenied("A decisão é restrita à DESUP.")


def _enviar_email_unidade_apos_commit(unidade, assunto, mensagem):
    from apps.accounts.models import User

    destinatarios = list(
        User.objects.filter(unidade=unidade, is_active=True)
        .exclude(email="")
        .values_list("email", flat=True)
        .distinct()
    )
    if not destinatarios:
        return

    def _enviar():
        try:
            send_email_task.delay(
                subject=assunto,
                message=mensagem,
                recipient_list=destinatarios,
                from_email=settings.DEFAULT_FROM_EMAIL,
                fail_silently=False,
            )
        except Exception:
            logger.exception("Falha ao enfileirar e-mail para a unidade %s", unidade.pk)

    transaction.on_commit(_enviar)


@transaction.atomic
def decidir_solicitacao_professor_externo(
    *, request, solicitacao_id, decisao, motivo="", usar_professor_existente=False
):
    """Decide uma solicitação uma única vez e efetiva o vínculo sob bloqueio."""
    _exigir_desup(request.user)
    permitidas = {
        SolicitacaoProfessorExterno.StatusChoices.APROVADA,
        SolicitacaoProfessorExterno.StatusChoices.RECUSADA,
    }
    if decisao not in permitidas:
        raise ValidationError("Decisão inválida.")

    solicitacao = (
        SolicitacaoProfessorExterno.objects.select_for_update(of=("self",))
        .select_related("professor", "unidade_solicitante", "unidade_origem", "matriz", "componente")
        .get(pk=solicitacao_id)
    )
    if solicitacao.status != SolicitacaoProfessorExterno.StatusChoices.PENDENTE:
        raise ValidationError("Esta solicitação já foi decidida ou cancelada.")
    if decisao == SolicitacaoProfessorExterno.StatusChoices.RECUSADA and not motivo.strip():
        raise ValidationError("Informe o motivo da recusa.")

    professor_existente = None
    if usar_professor_existente:
        if (
            decisao != SolicitacaoProfessorExterno.StatusChoices.APROVADA
            or solicitacao.tipo != SolicitacaoProfessorExterno.TipoChoices.CADASTRO
            or solicitacao.professor_id
        ):
            raise ValidationError(
                "A opção de professor já cadastrado só pode ser usada para aprovar um cadastro pendente sem professor vinculado."
            )

        from apps.professors.models import Professor

        professor_existente = (
            Professor.objects.select_for_update(of=("self",))
            .filter(id_funcional=solicitacao.professor_id_funcional)
            .first()
        )
        if not professor_existente:
            raise ValidationError(
                "Não foi encontrado professor com esse ID funcional. A solicitação continua pendente; faça o cadastro normalmente."
            )
        solicitacao.professor = professor_existente

    solicitacao.status = decisao
    solicitacao.motivo_decisao = motivo.strip()
    solicitacao.decidido_por = request.user
    solicitacao.decidido_em = timezone.now()
    update_fields = ["status", "motivo_decisao", "decidido_por", "decidido_em"]
    if professor_existente:
        update_fields.append("professor")
    solicitacao.save(update_fields=update_fields)

    # Cessões e cadastros associados a um professor existente efetivam o vínculo com a unidade.
    if (
        decisao == SolicitacaoProfessorExterno.StatusChoices.APROVADA
        and (
            solicitacao.tipo == SolicitacaoProfessorExterno.TipoChoices.CESSAO
            or professor_existente
        )
    ):
        solicitacao.professor.unidades.add(solicitacao.unidade_solicitante)

    # Abertura de turma aprovada: a turma é criada já na unidade solicitante.
    turma_criada = None
    if (
        decisao == SolicitacaoProfessorExterno.StatusChoices.APROVADA
        and solicitacao.tipo == SolicitacaoProfessorExterno.TipoChoices.TURMA
    ):
        from apps.allocations.services import AlocacaoError, aprovar_abertura_turma

        try:
            turma_criada = aprovar_abertura_turma(solicitacao, request.user)
        except AlocacaoError as erro:
            raise ValidationError(f"Não foi possível abrir a turma: {erro.message}") from erro

    estado = solicitacao.get_status_display().lower()
    if solicitacao.tipo == SolicitacaoProfessorExterno.TipoChoices.TURMA:
        mensagem = (
            f"O pedido de nova turma de {solicitacao.descricao_turma} para a unidade "
            f"{solicitacao.unidade_solicitante.sigla} foi {estado} pela DESUP."
        )
        if turma_criada:
            mensagem += f" Turma aberta: {turma_criada}."
    else:
        mensagem = (
            f"A solicitação ({solicitacao.get_tipo_display().lower()}) do professor {solicitacao.nome_professor} para a unidade "
            f"{solicitacao.unidade_solicitante.sigla} foi {estado} pela DESUP."
        )
    if motivo.strip():
        mensagem = f"{mensagem} Motivo: {motivo.strip()}"
    url_acao = reverse("dashboard_unidade")
    if solicitacao.tipo == SolicitacaoProfessorExterno.TipoChoices.TURMA and solicitacao.matriz_id:
        url_acao = f"{reverse('alloc_curricular')}?matriz_id={solicitacao.matriz_id}"
    Notificacao.objects.create(
        unidade_destino=solicitacao.unidade_solicitante,
        titulo=f"Solicitação {solicitacao.get_status_display().lower()}",
        mensagem=mensagem,
        url_acao=url_acao,
    )
    _enviar_email_unidade_apos_commit(
        solicitacao.unidade_solicitante,
        f"[Harpia] Solicitação {solicitacao.get_status_display().lower()}",
        f"{mensagem}\n\nNotificação automática do sistema Harpia.",
    )
    detalhes_auditoria = (
        f"Solicitação {solicitacao.pk}; decisão {decisao}; unidade {solicitacao.unidade_solicitante_id}"
    )
    if professor_existente:
        detalhes_auditoria += f"; professor existente {professor_existente.pk}"
    registrar_evento_prioridade1(
        request,
        "SOLICITACAO_PROFESSOR_DECIDIDA",
        f"{detalhes_auditoria}.",
    )
    return solicitacao


@transaction.atomic
def solicitar_rat(*, request, professor_id, horas_adicionais, data_inicio, data_fim, justificativa):
    from apps.professors.models import Professor
    from apps.professors.services import (
        obter_cargas_rat, MENSAGEM_CARGA_RAT_INCOMPLETA, MENSAGEM_ID_RAT_OBRIGATORIO,
    )

    user = request.user
    unidade = getattr(user, 'unidade', None)
    if not user.is_authenticated or user.perfil != 'COORDENADOR_UNIDADE' or not unidade or not unidade.status:
        raise PermissionDenied('Solicitação restrita ao coordenador de uma unidade ativa.')
    professor = Professor.objects.select_for_update(of=('self',)).get(pk=professor_id)
    if not (
        professor.unidade_principal_id == unidade.pk
        or professor.unidades.filter(pk=unidade.pk).exists()
    ):
        raise PermissionDenied('Professor não vinculado à sua unidade.')
    if professor.carga_rat_ingresso_externo_vigente is not None:
        raise ValidationError(
            'Este professor possui RAT de ingresso externo; a carga dele é administrada no cadastro do professor.'
        )
    if not (professor.id_funcional or '').strip():
        raise ValidationError(MENSAGEM_ID_RAT_OBRIGATORIO)
    if not obter_cargas_rat([professor])[str(professor.pk)]['completa']:
        raise ValidationError(MENSAGEM_CARGA_RAT_INCOMPLETA)
    solicitacao = ExcecaoCargaUnidade(
        unidade=unidade, professor=professor, solicitado_por=user,
        horas_adicionais=horas_adicionais, data_inicio=data_inicio, data_fim=data_fim,
        justificativa=justificativa, status=ExcecaoCargaUnidade.StatusChoices.PENDENTE,
    )
    solicitacao.full_clean()
    solicitacao.save()
    Notificacao.objects.create(
        unidade_origem=unidade,
        titulo='Solicitação de RAT',
        mensagem=f'{unidade.sigla} solicitou +{horas_adicionais} h semanais para {professor.nome}.',
        url_acao=reverse('core:solicitacao_professor_list') + '?tipo=RAT',
    )
    registrar_evento_prioridade1(
        request, 'RAT_SOLICITADO', f'Solicitação {solicitacao.pk}; unidade {unidade.pk}; professor {professor.pk}.',
    )
    return solicitacao


@transaction.atomic
def decidir_excecao_carga(*, request, excecao_id, decisao, motivo=""):
    """Aprova ou recusa exceção de carga, impedindo decisões concorrentes."""
    _exigir_desup(request.user)
    permitidas = {
        ExcecaoCargaUnidade.StatusChoices.APROVADA,
        ExcecaoCargaUnidade.StatusChoices.RECUSADA,
    }
    if decisao not in permitidas:
        raise ValidationError("Decisão inválida.")

    excecao = (
        ExcecaoCargaUnidade.objects.select_for_update(of=("self",))
        .select_related("unidade", "professor")
        .get(pk=excecao_id)
    )
    if excecao.status != ExcecaoCargaUnidade.StatusChoices.PENDENTE:
        raise ValidationError("Esta exceção já foi decidida ou cancelada.")
    if decisao == ExcecaoCargaUnidade.StatusChoices.RECUSADA and not motivo.strip():
        raise ValidationError("Informe o motivo da recusa.")
    if (
        decisao == ExcecaoCargaUnidade.StatusChoices.APROVADA
        and excecao.professor_id
        and not excecao.ingresso_externo
        and excecao.professor.carga_rat_ingresso_externo_vigente is None
    ):
        from apps.professors.services import obter_cargas_rat, MENSAGEM_CARGA_RAT_INCOMPLETA

        if not obter_cargas_rat([excecao.professor])[str(excecao.professor_id)]['completa']:
            raise ValidationError(MENSAGEM_CARGA_RAT_INCOMPLETA)

    excecao.status = decisao
    excecao.motivo_decisao = motivo.strip()
    excecao.decidido_por = request.user
    excecao.decidido_em = timezone.now()
    excecao.save(update_fields=["status", "motivo_decisao", "decidido_por", "decidido_em"])

    alvo = excecao.professor.nome if excecao.professor_id else excecao.unidade.sigla
    mensagem = (
        f"A solicitação de RAT para {alvo} foi {excecao.get_status_display().lower()} pela DESUP."
    )
    if motivo.strip():
        mensagem = f"{mensagem} Motivo: {motivo.strip()}"
    Notificacao.objects.create(
        unidade_destino=excecao.unidade,
        titulo=f"RAT: solicitação {excecao.get_status_display().lower()}",
        mensagem=mensagem,
        url_acao=reverse("core:rat_unidade"),
    )
    _enviar_email_unidade_apos_commit(
        excecao.unidade,
        f"[Harpia] RAT: solicitação {excecao.get_status_display().lower()}",
        f"{mensagem}\n\nNotificação automática do sistema Harpia.",
    )
    registrar_evento_prioridade1(
        request,
        "EXCECAO_CARGA_DECIDIDA",
        f"Exceção {excecao.pk}; decisão {decisao}; unidade {excecao.unidade_id}.",
    )
    return excecao


def _professor_ingresso_externo(professor):
    """RAT de ingresso externo (carga integral) só para quem vem do Ensino Médio."""
    from apps.professors.models import Professor

    return professor.nivel_ensino_origem == Professor.NivelEnsinoOrigemChoices.MEDIO


def _mensagem_rat_dsup(professor, rat, horas, data_inicio, unidade=None):
    if rat.ingresso_externo:
        return (
            f"A DESUP definiu o RAT de ingresso externo de {professor.nome}"
            f"{f' na unidade {unidade.sigla}' if unidade else ''}: "
            f"carga integral autorizada de {horas} h semanais a partir de {data_inicio:%d/%m/%Y}."
        )
    return (
        f"A DESUP definiu o RAT de {professor.nome}"
        f"{f' na unidade {unidade.sigla}' if unidade else ''}: "
        f"+{horas} h semanais a partir de {data_inicio:%d/%m/%Y}."
    )


@transaction.atomic
def registrar_rat_no_cadastro(
    *, request, professor, unidade, horas_adicionais, data_inicio, data_fim=None, justificativa,
):
    """Registra o RAT de um professor que já chega à rede nesse regime.

    O cadastro é feito pela própria DESUP, que é quem decide RAT; por isso o
    registro já nasce aprovado e não passa pela regra de carga completa (o
    professor ainda não tem alocações no momento do cadastro).
    """
    _exigir_desup(request.user)
    agora = timezone.now()
    excecao = ExcecaoCargaUnidade(
        unidade=unidade,
        professor=professor,
        ingresso_externo=_professor_ingresso_externo(professor),
        horas_adicionais=horas_adicionais,
        data_inicio=data_inicio,
        data_fim=data_fim,
        justificativa=justificativa,
        status=ExcecaoCargaUnidade.StatusChoices.APROVADA,
        solicitado_por=request.user,
        decidido_por=request.user,
        decidido_em=agora,
        motivo_decisao="Professor cadastrado já como RAT.",
    )
    excecao.full_clean()
    excecao.save()

    mensagem = _mensagem_rat_dsup(professor, excecao, horas_adicionais, data_inicio, unidade=unidade)
    Notificacao.objects.create(
        unidade_destino=unidade,
        titulo="RAT registrado no cadastro do professor",
        mensagem=mensagem,
        url_acao=reverse("core:rat_unidade"),
    )
    registrar_evento_prioridade1(
        request,
        "RAT_CADASTRADO_COM_PROFESSOR",
        f"Exceção {excecao.pk}; unidade {unidade.pk}; professor {professor.pk}; "
        f"+{horas_adicionais} h; início {data_inicio}; fim {data_fim or 'sem fim definido'}.",
    )
    return excecao


@transaction.atomic
def salvar_rat_na_edicao(
    *, request, professor, rat, ativo, unidade=None, horas_adicionais=None,
    data_inicio=None, data_fim=None, justificativa='',
):
    """Cria, atualiza ou cancela o RAT vigente pela edição do professor."""
    _exigir_desup(request.user)
    agora = timezone.now()

    if rat and rat.professor_id != professor.pk:
        raise ValidationError("O RAT informado não pertence a este professor.")

    if not ativo:
        if not rat:
            return None
        rat.status = ExcecaoCargaUnidade.StatusChoices.CANCELADA
        rat.decidido_por = request.user
        rat.decidido_em = agora
        rat.motivo_decisao = "RAT desmarcado na edição do professor."
        rat.save(update_fields=['status', 'decidido_por', 'decidido_em', 'motivo_decisao'])
        titulo = "RAT cancelado na edição do professor"
        mensagem = f"A DESUP cancelou o RAT de {professor.nome}."
        acao = "RAT_CANCELADO_NA_EDICAO"
    else:
        if rat is None:
            rat = ExcecaoCargaUnidade(
                professor=professor,
                solicitado_por=request.user,
            )
            acao = "RAT_CRIADO_NA_EDICAO"
            titulo = "RAT registrado na edição do professor"
        else:
            acao = "RAT_ATUALIZADO_NA_EDICAO"
            titulo = "RAT atualizado na edição do professor"

        rat.unidade = unidade
        rat.ingresso_externo = _professor_ingresso_externo(professor)
        rat.horas_adicionais = horas_adicionais
        rat.data_inicio = data_inicio
        rat.data_fim = data_fim
        rat.justificativa = justificativa
        rat.status = ExcecaoCargaUnidade.StatusChoices.APROVADA
        rat.decidido_por = request.user
        rat.decidido_em = agora
        rat.motivo_decisao = "RAT definido pela DESUP na edição do professor."
        rat.full_clean()
        rat.save()
        mensagem = _mensagem_rat_dsup(professor, rat, horas_adicionais, data_inicio)

    Notificacao.objects.create(
        unidade_destino=rat.unidade,
        titulo=titulo,
        mensagem=mensagem,
        url_acao=reverse("core:rat_unidade"),
    )
    registrar_evento_prioridade1(
        request,
        acao,
        f"Exceção {rat.pk}; unidade {rat.unidade_id}; professor {professor.pk}; status {rat.status}.",
    )
    return rat


@transaction.atomic
def remover_solicitacao_professor_externo(*, request, solicitacao_id):
    """Remove uma solicitação de professor enviada por uma unidade.

    Apaga apenas o registro da solicitação. Efeitos já aplicados (vínculo de uma
    cessão aprovada, professor cadastrado a partir do pedido) são mantidos.
    """
    _exigir_desup(request.user)
    solicitacao = (
        SolicitacaoProfessorExterno.objects.select_for_update(of=("self",))
        .select_related("unidade_solicitante", "unidade_origem", "professor", "matriz")
        .get(pk=solicitacao_id)
    )
    era_pendente = solicitacao.status == SolicitacaoProfessorExterno.StatusChoices.PENDENTE
    unidade = solicitacao.unidade_solicitante
    nome = solicitacao.titulo_exibicao
    detalhes = (
        f"Solicitação {solicitacao.pk} removida; tipo {solicitacao.tipo}; "
        f"situação {solicitacao.status}; unidade {unidade.pk}; professor {nome}; "
        f"semestre {solicitacao.semestre}."
    )
    tipo_display = solicitacao.get_tipo_display().lower()
    solicitacao.delete()

    if era_pendente:
        alvo = nome if solicitacao.eh_turma else f"do professor {nome}"
        mensagem = (
            f"A solicitação ({tipo_display}) {alvo} para a unidade "
            f"{unidade.sigla} foi removida pela DESUP."
        )
        Notificacao.objects.create(
            unidade_destino=unidade,
            titulo="Solicitação removida",
            mensagem=mensagem,
            url_acao=reverse("dashboard_unidade"),
        )
    registrar_evento_prioridade1(request, "SOLICITACAO_PROFESSOR_REMOVIDA", detalhes)
    return nome
