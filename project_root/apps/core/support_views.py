from urllib.parse import urlencode

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import ValidationError
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.generic import FormView, TemplateView

from apps.accounts.mixins import PerfilRequiredMixin
from .models import SolicitacaoSuporte
from .support import (
    SuporteErro, email_suporte, enviar_suporte, ler_contexto, motivo_email_indisponivel,
    novo_contexto, pagina_suporte,
)
from .support_forms import SuporteForm


@method_decorator(never_cache, name='dispatch')
class CentralAjudaView(LoginRequiredMixin, PerfilRequiredMixin, FormView):
    allowed_profiles = ['COORDENADOR_UNIDADE', 'DESUP']
    template_name = 'core/central_ajuda.html'
    form_class = SuporteForm

    def get(self, request, *args, **kwargs):
        # Compatibilidade com os links anteriores, quando FAQ era uma aba.
        if request.GET.get('aba') == 'faq' and not request.GET.get('enviado'):
            query = urlencode({'pagina': request.GET.get('pagina', '')})
            return HttpResponseRedirect(f'{reverse("core:faq")}?{query}')
        return super().get(request, *args, **kwargs)

    def get_initial(self):
        pagina = pagina_suporte(self.request.GET.get('pagina'))
        return {'contexto': novo_contexto(self.request.user, pagina)}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['aba_ativa'] = 'suporte'
        context['suporte_indisponivel_motivo'] = motivo_email_indisponivel()
        context['suporte_disponivel'] = not context['suporte_indisponivel_motivo']
        context['email_suporte'] = email_suporte()
        form = context['form']
        try:
            context['pagina_origem'] = ler_contexto(form['contexto'].value(), self.request.user)['pagina']
        except ValidationError:
            context['pagina_origem'] = 'Central de Ajuda'
        context['recibo'] = None
        try:
            referencia = self.request.GET.get('enviado')
            if referencia:
                context['recibo'] = SolicitacaoSuporte.objects.filter(
                    pk=referencia, usuario=self.request.user, status=SolicitacaoSuporte.Status.ENVIADO,
                ).first()
        except (ValidationError, ValueError):
            pass
        return context

    def form_valid(self, form):
        try:
            contexto = ler_contexto(form.cleaned_data['contexto'], self.request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
            return self.form_invalid(form)
        try:
            recibo = enviar_suporte(self.request.user, form.cleaned_data, contexto)
        except SuporteErro as exc:
            form.add_error(None, str(exc))
            # Falhas concluídas recebem uma nova chave, preservando os campos;
            # reservas em andamento conservam a chave para não duplicar envios.
            if exc.renovar_contexto:
                form.data = form.data.copy()
                form.data['contexto'] = novo_contexto(self.request.user, contexto['pagina'])
            return self.form_invalid(form)
        return HttpResponseRedirect(f'{reverse("core:central_ajuda")}?enviado={recibo.pk}')


@method_decorator(never_cache, name='dispatch')
class FaqView(LoginRequiredMixin, PerfilRequiredMixin, TemplateView):
    allowed_profiles = ['COORDENADOR_UNIDADE', 'DESUP']
    template_name = 'core/central_ajuda.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['aba_ativa'] = 'faq'
        context['faq'] = self.get_faq()
        return context

    def get_faq(self):
        unidade = self.request.user.perfil == 'COORDENADOR_UNIDADE'
        return [
            ('Como consultar os professores?',
             'Abra Professores no menu lateral. Pesquise por nome, ID funcional, matrícula ou área de atuação e refine com os filtros disponíveis. A visão da unidade apresenta os vínculos da própria unidade; o saldo de horas por docente também pode ser consultado no Dashboard.'),
            ('Como atualizar a equipe diretiva?',
             'Abra Equipe diretiva no menu lateral. Clique em um cargo para consultar ocupantes, alertas de atuação em sala e as ações disponíveis (Atualizar, Encerrar ou Excluir cadastro indevido). Use Preencher cargo ou Adicionar ocupante quando houver vaga. A redução de carga da unidade é definida pela DESUP.' if unidade else
             'Abra Equipe diretiva e selecione a unidade. Clique em um cargo para consultar e gerenciar seus ocupantes. A engrenagem permite editar o cargo e a redução padrão da unidade selecionada.'),
            ('Como preencher ou acompanhar a alocação curricular?',
             'Abra Alocação no menu lateral e clique no cartão da matriz e turno desejados. Dentro da matriz, filtre por Período ou Situação da Alocação, selecione o docente (ou Sem professor (carência) / Não oferecido), use Adicionar para mais de uma turma e clique em Salvar Alocações.' if unidade else
             'Abra Alocação, selecione a unidade e clique no cartão da matriz e turno desejados. É possível filtrar por período e situação, ajustar docentes ou carências e clicar em Aprovar Alocação quando não houver pendências em nenhuma matriz da unidade.'),
            ('Como registrar e acompanhar justificativas extracurriculares?',
             'Abra Extracurriculares. Use Registrar nova justificativa para criar registros em lote; a aba Rascunhos permite continuar registros ainda não enviados. Nas abas Orientação de TCC, Extensão, Redução de CH e Licença, consulte os envios e seus status; em Supervisão de Estágio, cadastre atividades de estágio. O processo SEI é opcional e alterações respeitam a janela de entrega.' if unidade else
             'Abra Extracurriculares e alterne entre as abas Pendentes, Reprovados e Aprovados. Use a pesquisa e o botão Filtros (semestre, tipo de justificativa, unidade e vínculo empregatício) para localizar registros, definir horas a aprovar, salvar o parecer, excluir ou cancelar uma aprovação.'),
            ('Como solicitar professor de outra unidade, novo cadastro ou RAT?',
             'Em Professores, use Solicitar Cadastro de Professor ou Solicitar Professor de Outra Unidade. Para Regime Adicional de Trabalho, abra RAT no menu lateral e escolha um professor com ID funcional e carga regular completa. Os pedidos seguem para decisão da DESUP.' if unidade else
             'Abra Solicitações no menu lateral para analisar pedidos de cadastro, cessão e RAT enviados pelas unidades, filtrando por situação, tipo, unidade solicitante e vínculo empregatício.'),
            ('Como alterar minha senha ou configurar avisos por e-mail?',
             'Clique no seu e-mail no canto superior direito e acesse Configurações. Nessa tela você altera sua senha; usuários da DESUP também podem gerenciar preferências pessoais de recebimento de e-mails por unidade.'),
            ('A janela de entrega está fechada. O suporte libera alterações?',
             'Não. O suporte técnico não abre janelas nem altera dados. Na área de alocação ou de extracurriculares, use Solicitar abertura no aviso de janela fechada para seguir o fluxo administrativo existente.' if unidade else
             'O suporte técnico não abre janelas nem altera dados. A gestão das janelas de entrega permanece na opção Entrega do menu lateral.'),
            ('Onde encontro o tutorial da página?',
             'O botão com ponto de interrogação no cabeçalho abre o tutorial da página atual. No painel do tutorial, o link Perguntas frequentes e suporte abre esta Central.'),
            ('O que fazer ao encontrar dados inconsistentes ou um erro?',
             'Use Solicitar suporte nesta Central, escolha o tipo e descreva a funcionalidade, o comportamento observado e o esperado. Evite incluir dados pessoais de terceiros, senhas ou informações sigilosas. O contato não substitui pedidos de cadastro, cessão, RAT ou aprovações administrativas.'),
        ]
