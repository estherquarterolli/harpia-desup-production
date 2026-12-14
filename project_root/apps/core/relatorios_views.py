from django import forms
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views import View
from django.views.decorators.cache import never_cache
from django.utils.decorators import method_decorator

from apps.allocations.services import semestre_atual
from .models import Unidade
from .relatorios import BLOCOS, montar_relatorio
from .views import DesupPrioridade1Mixin


class SelecaoRelatorio(forms.Form):
    semestre = forms.RegexField(r'^[1-9][0-9]{3}\.[12]$', max_length=6,
                                error_messages={'invalid': 'Informe o semestre no formato AAAA.1 ou AAAA.2.'})
    unidades = forms.ModelMultipleChoiceField(queryset=Unidade.objects.order_by('nome', 'pk'))
    blocos = forms.MultipleChoiceField(choices=[(k, v[0]) for k, v in BLOCOS.items()])
    formato = forms.ChoiceField(choices=[('xlsx', 'Planilha Excel'), ('pdf', 'Documento PDF')])

    def clean_semestre(self):
        semestre = self.cleaned_data['semestre']
        if semestre > semestre_atual():
            raise forms.ValidationError('Escolha o semestre atual ou um semestre anterior.')
        return semestre


def _pagina(request, form, status=200):
    atual = semestre_atual()
    ano, metade = map(int, atual.split('.'))
    recentes = [f'{a}.{m}' for a in range(ano, ano-5, -1) for m in (2, 1) if (a, m) <= (ano, metade)]
    return render(request, 'core/relatorios.html', {
        'form': form, 'atual': atual, 'recentes': recentes, 'unidades': form.fields['unidades'].queryset,
        'blocos': BLOCOS, 'unidades_marcadas': form['unidades'].value() or [], 'blocos_marcados': form['blocos'].value() or [],
    }, status=status)


@method_decorator(never_cache, name='dispatch')
class RelatoriosView(DesupPrioridade1Mixin, View):
    def get(self, request):
        return _pagina(request, SelecaoRelatorio(initial={'semestre': semestre_atual(), 'formato': 'xlsx'}))


@method_decorator(never_cache, name='dispatch')
class ExportarRelatorioView(DesupPrioridade1Mixin, View):
    def post(self, request):
        form = SelecaoRelatorio(request.POST)
        if not form.is_valid():
            if request.headers.get('Accept') == 'application/json':
                return JsonResponse({'erro': ' '.join(str(e) for erros in form.errors.values() for e in erros)}, status=400)
            return _pagina(request, form, status=400)
        selecao = form.cleaned_data
        relatorio = montar_relatorio(selecao['unidades'], selecao['semestre'], selecao['blocos'])
        if request.POST.get('acao') == 'imprimir':
            from .relatorios_arquivos import paginas_impressao
            return render(request, 'core/relatorios_impressao.html', {
                'relatorio': relatorio, 'paginas': paginas_impressao(relatorio),
            })

        from .relatorios_arquivos import gerar_excel, gerar_pdf
        formato = selecao['formato']
        if formato == 'pdf':
            conteudo, mime = gerar_pdf(relatorio), 'application/pdf'
        else:
            conteudo = gerar_excel(relatorio)
            mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        resposta = HttpResponse(conteudo, content_type=mime)
        resposta['Content-Disposition'] = f'attachment; filename="relatorio-desup-{relatorio.semestre}.{formato}"'
        return resposta
