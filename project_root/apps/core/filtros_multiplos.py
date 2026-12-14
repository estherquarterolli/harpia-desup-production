"""Filtros de múltipla escolha (checkboxes) nas telas de listagem.

Cada filtro chega como vários valores do mesmo parâmetro GET
(``?vinculo=EFETIVO&vinculo=CEDIDO``). O componente visual fica em
``templates/partials/_filtro_multiplo.html`` e é usado pela tag
``{% filtro_multiplo %}`` (apps/core/templatetags/filtros_multiplos.py).

O componente sempre envia um campo vazio com o mesmo nome, para que
desmarcar tudo continue sendo um envio explícito ("todos") e não seja
confundido com "abrir a tela sem filtro" pelos filtros persistentes.
"""


def valores_filtro(request, nome, validos=None, numerico=False):
    """Valores escolhidos no filtro ``nome``, sem vazios nem repetidos.

    Aceita também valores separados por vírgula (links antigos/compartilhados).
    ``validos`` restringe às opções conhecidas; ``numerico`` só aceita dígitos.
    """
    escolhidos = []
    for bruto in request.GET.getlist(nome):
        for valor in str(bruto).split(','):
            valor = valor.strip()
            if not valor or valor in escolhidos:
                continue
            if numerico and not valor.isdigit():
                continue
            if validos is not None and valor not in validos:
                continue
            escolhidos.append(valor)
    return escolhidos


def valor_unico(valores):
    """O valor quando exatamente um foi escolhido; senão ``None``.

    Usado onde a tela mostra detalhes de UMA unidade (cabeçalho, carga por
    unidade): com várias unidades marcadas, a tela mostra a visão geral.
    """
    return valores[0] if len(valores) == 1 else None
