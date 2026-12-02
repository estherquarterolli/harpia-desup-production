"""Política global, preferências pessoais e interfaces de comunicação."""
import logging
from email.utils import parseaddr

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.template.response import TemplateResponse
from django.urls import reverse
from django.views import View

from apps.accounts.models import User
from .audit import registrar
from .models import ConfiguracaoComunicacao, PreferenciaComunicacao, Unidade

logger = logging.getLogger(__name__)
BCC_CHUNK_SIZE = 50


def pode_gerenciar_comunicacao(user):
    return user.is_authenticated and (user.is_superuser or user.perfil == User.Perfil.ADMIN)


def pode_receber_comunicacao(user):
    return user.is_authenticated and (user.is_superuser or user.perfil in (User.Perfil.ADMIN, User.Perfil.DESUP))


def unidade_silenciada(unidade_id):
    return bool(unidade_id and ConfiguracaoComunicacao.objects.filter(
        pk=1, unidades_silenciadas__pk=unidade_id,
    ).exists())


def get_desup_recipients(unidade_origem_id=None):
    if unidade_silenciada(unidade_origem_id):
        return []
    preferencias = PreferenciaComunicacao.objects.filter(
        Q(usuario__perfil__in=(User.Perfil.DESUP, User.Perfil.ADMIN)) | Q(usuario__is_superuser=True),
        receber_emails=True, usuario__is_active=True,
    )
    if unidade_origem_id:
        preferencias = preferencias.exclude(unidades_silenciadas__pk=unidade_origem_id)
    adicionais = preferencias.order_by('usuario__email').values_list('usuario__email', flat=True)
    vistos, resultado = set(), []
    for endereco in [settings.HARPIA_NOTIFICATION_EMAIL, *adicionais]:
        endereco = endereco.strip()
        chave = endereco.casefold()
        if endereco and chave not in vistos:
            vistos.add(chave)
            resultado.append(endereco)
    return resultado


class ConfiguracaoComunicacaoForm(forms.ModelForm):
    class Meta:
        model = ConfiguracaoComunicacao
        fields = ('unidades_silenciadas',)
        widgets = {'unidades_silenciadas': forms.CheckboxSelectMultiple()}


class PreferenciaComunicacaoForm(forms.ModelForm):
    class Meta:
        model = PreferenciaComunicacao
        fields = ('receber_emails', 'unidades_silenciadas')
        widgets = {'unidades_silenciadas': forms.CheckboxSelectMultiple()}


class EnviarEmailUnidadesForm(forms.Form):
    """Formulário administrativo para envio de comunicados por e-mail às unidades."""

    MODO_TODAS = 'todas'
    MODO_SELECIONADAS = 'selecionadas'

    modo_envio = forms.ChoiceField(
        label='Destinatários',
        choices=(
            (MODO_TODAS, 'Todas as unidades ativas'),
            (MODO_SELECIONADAS, 'Unidades selecionadas'),
        ),
        initial=MODO_TODAS,
        widget=forms.RadioSelect(),
    )
    unidades = forms.ModelMultipleChoiceField(
        label='Unidades',
        queryset=Unidade.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple(),
    )
    assunto = forms.CharField(label='Assunto', max_length=150)
    mensagem = forms.CharField(label='Mensagem', widget=forms.Textarea(attrs={'rows': 6}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['unidades'].queryset = Unidade.objects.filter(status=True).order_by('nome')

    def clean_assunto(self):
        assunto = (self.cleaned_data.get('assunto') or '').strip()
        if not assunto:
            raise ValidationError('Informe o assunto do e-mail.')
        return assunto

    def clean_mensagem(self):
        mensagem = (self.cleaned_data.get('mensagem') or '').strip()
        if not mensagem:
            raise ValidationError('Informe a mensagem do e-mail.')
        return mensagem

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('modo_envio') == self.MODO_SELECIONADAS and not cleaned.get('unidades'):
            self.add_error('unidades', 'Selecione ao menos uma unidade para o envio.')
        return cleaned


def _remetente_sistema():
    remetente = (getattr(settings, 'DEFAULT_FROM_EMAIL', '') or settings.HARPIA_NOTIFICATION_EMAIL or '').strip()
    exibicao = parseaddr(remetente)[1] or settings.HARPIA_NOTIFICATION_EMAIL
    return remetente, exibicao


def _resolver_destinatarios_unidades(unidades):
    """Retorna e-mails únicos de coordenadores ativos das unidades e quais ficaram sem destinatário."""
    unidades_lista = list(unidades)
    if not unidades_lista:
        return [], [], []
    registros = (
        User.objects.filter(
            unidade__in=unidades_lista,
            perfil=User.Perfil.COORDENADOR_UNIDADE,
            is_active=True,
        )
        .exclude(email='')
        .order_by('unidade_id', 'email')
        .values_list('unidade_id', 'email')
    )
    vistos = set()
    destinatarios = []
    unidades_com_email_ids = set()
    for unidade_id, email in registros:
        endereco = (email or '').strip()
        if not endereco:
            continue
        unidades_com_email_ids.add(unidade_id)
        chave = endereco.casefold()
        if chave not in vistos:
            vistos.add(chave)
            destinatarios.append(endereco)
    unidades_com_email = [u for u in unidades_lista if u.pk in unidades_com_email_ids]
    unidades_sem_email = [u for u in unidades_lista if u.pk not in unidades_com_email_ids]
    return destinatarios, unidades_com_email, unidades_sem_email


def _enviar_email_unidades(request, form):
    """Envia comunicado em cópia oculta (BCC) pelo e-mail do sistema e registra auditoria."""
    modo = form.cleaned_data['modo_envio']
    if modo == EnviarEmailUnidadesForm.MODO_TODAS:
        unidades_alvo = Unidade.objects.filter(status=True).order_by('nome')
    else:
        unidades_alvo = form.cleaned_data['unidades'].order_by('nome')

    destinatarios, unidades_com_email, unidades_sem_email = _resolver_destinatarios_unidades(unidades_alvo)
    if not destinatarios:
        return (
            False,
            'Nenhum coordenador de unidade ativo com e-mail cadastrado foi encontrado para o envio.',
            unidades_sem_email,
        )

    remetente, _ = _remetente_sistema()
    assunto = form.cleaned_data['assunto']
    mensagem = form.cleaned_data['mensagem']

    with get_connection() as connection:
        for inicio in range(0, len(destinatarios), BCC_CHUNK_SIZE):
            lote = destinatarios[inicio:inicio + BCC_CHUNK_SIZE]
            email = EmailMessage(
                subject=assunto,
                body=mensagem,
                from_email=remetente,
                to=[remetente],
                bcc=lote,
                connection=connection,
            )
            if email.send(fail_silently=False) != 1:
                raise RuntimeError('O serviço de e-mail não confirmou o envio do comunicado.')

    registrar(
        request,
        'COMUNICADO_EMAIL_ENVIADO',
        (
            f'Comunicado enviado por e-mail para {len(destinatarios)} destinatário(s) '
            f'em {len(unidades_com_email)} unidade(s) ({modo}).'
        ),
        categoria='OUTRO',
        entidade='Comunicação',
        objeto=assunto,
        objeto_id='',
        absorver=False,
    )
    return (
        True,
        f'E-mail enviado para {len(destinatarios)} destinatário(s) de {len(unidades_com_email)} unidade(s).',
        unidades_sem_email,
    )


def _estado(config):
    estado = {'Unidades silenciadas': [str(u) for u in config.unidades_silenciadas.order_by('nome')]}
    if isinstance(config, PreferenciaComunicacao):
        estado['Receber notificações por e-mail'] = config.receber_emails
    return estado


def _auditar(request, antes, config, usuario=None):
    depois = _estado(config)
    mudancas = [
        {'campo': campo, 'antes': antes[campo], 'depois': depois[campo]}
        for campo in antes if antes[campo] != depois[campo]
    ]
    if mudancas:
        registrar(
            request, 'COMUNICACAO_PESSOAL_ALTERADA' if usuario else 'COMUNICACAO_GLOBAL_ALTERADA',
            f'Preferências de {usuario.email} atualizadas.' if usuario else 'Silenciamento global atualizado.',
            categoria='ALTERACAO', entidade='Comunicação',
            objeto=usuario.email if usuario else str(config),
            objeto_id=str(usuario.pk if usuario else config.pk),
            mudancas=mudancas, absorver=False,
        )


def _form_pessoal(usuario, data=None):
    config = PreferenciaComunicacao.objects.filter(usuario=usuario).first()
    return PreferenciaComunicacaoForm(data=data, instance=config)


@transaction.atomic
def _salvar_preferencia(request, usuario):
    config, _ = PreferenciaComunicacao.objects.get_or_create(usuario=usuario)
    config = PreferenciaComunicacao.objects.select_for_update().get(pk=config.pk)
    antes = _estado(config)
    form = PreferenciaComunicacaoForm(request.POST, instance=config)
    if not form.is_valid():
        return form, False
    config = form.save()
    _auditar(request, antes, config, usuario)
    return form, True


@transaction.atomic
def _salvar_global(request):
    config, _ = ConfiguracaoComunicacao.objects.get_or_create(pk=1)
    config = ConfiguracaoComunicacao.objects.select_for_update().get(pk=config.pk)
    antes = _estado(config)
    form = ConfiguracaoComunicacaoForm(request.POST, instance=config, prefix='global')
    if not form.is_valid():
        return form, False
    config = form.save()
    _auditar(request, antes, config)
    return form, True


class ConfiguracoesView(LoginRequiredMixin, View):
    def get(self, request):
        return self._render()

    def post(self, request):
        if not pode_receber_comunicacao(request.user):
            raise PermissionDenied('Seu perfil não recebe avisos operacionais da DESUP por e-mail.')
        # O alvo vem exclusivamente da sessão; IDs ou campos globais do POST
        # nunca podem mudar as preferências de outra pessoa ou da instituição.
        form, salvo = _salvar_preferencia(request, request.user)
        if salvo:
            messages.success(request, 'Suas preferências de comunicação foram salvas.')
            return redirect('configuracoes')
        return self._render(form)

    def _render(self, form=None):
        return render(self.request, 'accounts/configuracoes.html', {
            'form': form if form is not None else (
                _form_pessoal(self.request.user) if pode_receber_comunicacao(self.request.user) else None
            ),
            'unidades_globais': Unidade.objects.filter(configuracoes_comunicacao__pk=1),
        })


def comunicacao_admin(request, site, opts):
    if not pode_gerenciar_comunicacao(request.user):
        raise PermissionDenied
    usuarios = User.objects.filter(Q(perfil=User.Perfil.DESUP) | Q(pk=request.user.pk)).order_by('email')
    usuario_id = (
        request.POST.get('usuario', str(request.user.pk))
        if request.method == 'POST'
        else request.GET.get('usuario', str(request.user.pk))
    )
    if not str(usuario_id or '').isdecimal():
        raise Http404
    usuario = get_object_or_404(usuarios, pk=usuario_id)
    pessoal = _form_pessoal(usuario)
    global_ = ConfiguracaoComunicacaoForm(
        instance=ConfiguracaoComunicacao.objects.filter(pk=1).first(), prefix='global',
    )
    email_form = EnviarEmailUnidadesForm(prefix='email')
    _, email_remetente = _remetente_sistema()
    admin_url = reverse(f'{site.name}:core_configuracaocomunicacao_changelist')
    if request.method == 'POST':
        acao = request.POST.get('acao')
        if acao == 'preferencia':
            pessoal, salvo = _salvar_preferencia(request, usuario)
            if salvo:
                messages.success(request, 'Configuração de comunicação salva.')
                return redirect(f'{admin_url}?usuario={usuario.pk}')
        elif acao == 'global':
            global_, salvo = _salvar_global(request)
            if salvo:
                messages.success(request, 'Configuração de comunicação salva.')
                return redirect(f'{admin_url}?usuario={usuario.pk}')
        elif acao == 'enviar_email':
            email_form = EnviarEmailUnidadesForm(request.POST, prefix='email')
            if email_form.is_valid():
                try:
                    enviado, resumo, unidades_sem_email = _enviar_email_unidades(request, email_form)
                except Exception as exc:
                    logger.error('Falha ao enviar comunicado por e-mail erro=%s', type(exc).__name__)
                    messages.error(request, 'Não foi possível enviar o e-mail. Verifique a configuração SMTP e tente novamente.')
                else:
                    if enviado:
                        messages.success(request, resumo)
                        if unidades_sem_email:
                            siglas = ', '.join(u.sigla for u in unidades_sem_email[:10])
                            if len(unidades_sem_email) > 10:
                                siglas += ', ...'
                            messages.warning(
                                request,
                                f'{len(unidades_sem_email)} unidade(s) sem coordenador ativo com e-mail não receberam o comunicado: {siglas}.',
                            )
                        return redirect(f'{admin_url}?usuario={usuario.pk}')
                    messages.error(request, resumo)
        else:
            raise PermissionDenied('Ação de comunicação inválida.')
    return TemplateResponse(request, 'admin/core/comunicacao.html', {
        **site.each_context(request), 'title': 'Comunicação', 'opts': opts,
        'usuarios': usuarios, 'usuario_selecionado': usuario, 'form': pessoal,
        'global_form': global_, 'email_form': email_form, 'admin_url': admin_url,
        'email_principal': settings.HARPIA_NOTIFICATION_EMAIL,
        'email_remetente': email_remetente,
    })


class ComunicacaoView(LoginRequiredMixin, View):
    """Compatibilidade de navegação; a antiga escrita global foi desativada."""

    def get(self, request):
        if pode_gerenciar_comunicacao(request.user):
            return redirect('alloc_admin:core_configuracaocomunicacao_changelist')
        if pode_receber_comunicacao(request.user):
            return redirect('configuracoes')
        raise PermissionDenied

    def post(self, request):
        raise PermissionDenied('Use as configurações pessoais ou a comunicação no admin.')
