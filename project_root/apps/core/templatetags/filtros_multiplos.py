from django import template

from apps.core.filtros_multiplos import valores_filtro

register = template.Library()


def _texto(opcao, formato):
    if formato == 'sigla_nome':
        return f'{opcao.sigla} — {opcao.nome}'
    if formato == 'nome_sigla':
        return f'{opcao.nome} ({opcao.sigla})'
    if formato == 'sigla':
        return opcao.sigla
    return str(opcao)


@register.inclusion_tag('partials/_filtro_multiplo.html', takes_context=True)
def filtro_multiplo(context, nome, opcoes, vazio='Todos', formato='', classe='',
                    auto=False, padrao=None, id_campo='', rotulo_acessivel=''):
    """Lista suspensa com checkboxes para escolher 1 ou mais opções.

    nome     parâmetro GET (repetido para cada opção marcada)
    opcoes   lista de (valor, texto), lista de textos ou queryset (usa ``pk`` e ``formato``)
    vazio    texto quando nada está marcado (ex.: "Todos os vínculos")
    formato  para querysets: 'sigla_nome', 'nome_sigla', 'sigla' ou str()
    classe   classes do botão (use as mesmas do <select> que ele substitui)
    auto     envia o formulário ao fechar a lista, se algo mudou
    padrao   valores marcados quando o parâmetro não veio na URL
    """
    request = context.get('request')
    marcados = valores_filtro(request, nome) if request is not None else []
    if request is not None and nome not in request.GET and padrao:
        marcados = [str(v) for v in (padrao if isinstance(padrao, (list, tuple)) else [padrao])]

    itens = []
    for opcao in opcoes or []:
        if isinstance(opcao, (list, tuple)):
            valor, texto = str(opcao[0]), str(opcao[1])
        elif isinstance(opcao, (str, int)):
            valor = texto = str(opcao)
        else:
            valor, texto = str(opcao.pk), _texto(opcao, formato)
        if valor == '':
            continue
        itens.append({'valor': valor, 'texto': texto, 'marcado': valor in marcados})

    escolhidos = [item['texto'] for item in itens if item['marcado']]
    if not escolhidos:
        resumo = vazio
    elif len(escolhidos) == 1:
        resumo = escolhidos[0]
    else:
        resumo = f'{len(escolhidos)} selecionados'

    return {
        'nome': nome,
        'itens': itens,
        'vazio': vazio,
        'resumo': resumo,
        'classe': classe,
        'auto': auto,
        'id_campo': id_campo,
        'rotulo_acessivel': rotulo_acessivel or vazio,
        'algum_marcado': bool(escolhidos),
    }
