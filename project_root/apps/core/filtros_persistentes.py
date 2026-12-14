"""Filtros persistentes nas telas de listagem.

Uma view declara quais parâmetros GET são filtros:

    class ProfessorListView(ListView):
        filtros_persistentes = ('unidade_id', 'vinculo', 'ch', 'cargo', 'q')

A partir daí:

* quando a tela é aberta COM algum desses parâmetros e pelo menos um está
  preenchido, eles ficam guardados na sessão do usuário (deixar tudo em
  "Todos" equivale a não ter filtro);
* quando a tela é aberta SEM nenhum deles (F5 depois de uma busca via HTMX,
  link do menu, volta de outra tela), o middleware redireciona para a mesma
  URL com os filtros guardados — o filtro continua aplicado;
* o filtro só sai quando o usuário clica no X ("Limpar filtros"), que chama a
  tela com ``?limpar_filtros=1``. Isso apaga o que está guardado e volta para
  a tela sem filtros.

Os filtros ficam na sessão (por usuário, não por navegador) e somem no logout.
"""

import time
from urllib.parse import urlencode

from django.shortcuts import redirect

PARAM_LIMPAR = 'limpar_filtros'
CHAVE_SESSAO = 'filtros_persistentes'
CHAVE_SESSAO_REDIRECIONOU = 'filtros_persistentes_redirecionou'

# Janela (segundos) para considerar que o redirecionamento voltou em laço.
_JANELA_LACO = 15

# Parâmetros que não são filtro, mas também não devem sobreviver ao "Limpar".
_DESCARTAR_AO_LIMPAR = ('page', 'partial', PARAM_LIMPAR)


# ---------------------------------------------------------------------------
# Funções puras: trabalham com listas de pares (chave, valor) da query string.
# ---------------------------------------------------------------------------

def pares_da_query(querydict):
    """QueryDict -> lista de pares (chave, valor), preservando a ordem."""
    return [(chave, valor) for chave, valores in querydict.lists() for valor in valores]


def tem_algum_campo(pares, campos):
    """A URL trouxe algum dos campos de filtro (mesmo vazio)?"""
    return any(chave in campos for chave, _ in pares)


def filtros_ativos(pares, campos):
    """Campos de filtro com valor preenchido -> {campo: [valores]}."""
    ativos = {}
    for chave, valor in pares:
        if chave in campos and str(valor).strip():
            ativos.setdefault(chave, []).append(valor)
    return ativos


def filtros_para_guardar(pares, campos):
    """O que guardar na sessão: se houver algum filtro preenchido, todos os
    campos de filtro presentes na URL (inclusive os vazios, para restaurar a
    tela exatamente como estava); se todos estiverem vazios, nada."""
    if not filtros_ativos(pares, campos):
        return {}
    guardar = {}
    for chave, valor in pares:
        if chave in campos:
            guardar.setdefault(chave, []).append(valor)
    return guardar


def query_com_salvos(pares, salvos):
    """Mantém a query atual e acrescenta os filtros guardados que faltam."""
    presentes = {chave for chave, _ in pares}
    novos = list(pares)
    for campo, valores in salvos.items():
        if campo not in presentes:
            novos.extend((campo, valor) for valor in valores)
    return novos


def query_sem_filtros(pares, campos):
    """Remove os filtros (e a paginação); mantém o resto, como a aba ativa."""
    return [
        (chave, valor) for chave, valor in pares
        if chave not in campos and chave not in _DESCARTAR_AO_LIMPAR
    ]


def montar_url(caminho, pares):
    return f'{caminho}?{urlencode(pares)}' if pares else caminho


# ---------------------------------------------------------------------------
# Integração com o Django
# ---------------------------------------------------------------------------

def campos_da_view(view_func):
    view_class = getattr(view_func, 'view_class', None)
    return tuple(getattr(view_class, 'filtros_persistentes', None) or ())


def _chave_da_tela(request):
    match = getattr(request, 'resolver_match', None)
    return match.view_name if match and match.view_name else request.path


def _redirecionou_para(sessao, chave, recente=False):
    marca = sessao.get(CHAVE_SESSAO_REDIRECIONOU)
    if not (isinstance(marca, (list, tuple)) and len(marca) == 2 and marca[0] == chave):
        return False
    return not recente or (time.time() - float(marca[1])) < _JANELA_LACO


class FiltrosPersistentesMiddleware:
    """Guarda/reaplica os filtros das views que declaram ``filtros_persistentes``."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method != 'GET':
            return None
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return None
        campos = campos_da_view(view_func)
        if not campos:
            return None

        sessao = request.session
        chave = _chave_da_tela(request)
        pares = pares_da_query(request.GET)
        guardados = dict(sessao.get(CHAVE_SESSAO) or {})

        # X / "Limpar filtros": apaga o que está guardado e volta sem filtros.
        if PARAM_LIMPAR in request.GET:
            if guardados.pop(chave, None) is not None:
                sessao[CHAVE_SESSAO] = guardados
            sessao.pop(CHAVE_SESSAO_REDIRECIONOU, None)
            return redirect(montar_url(request.path, query_sem_filtros(pares, campos)))

        # A URL já diz quais são os filtros: guarda (ou apaga, se todos vazios).
        if tem_algum_campo(pares, campos):
            ativos = filtros_para_guardar(pares, campos)
            if guardados.get(chave) != ativos:
                if ativos:
                    guardados[chave] = ativos
                else:
                    guardados.pop(chave, None)
                sessao[CHAVE_SESSAO] = guardados
            if _redirecionou_para(sessao, chave):
                sessao.pop(CHAVE_SESSAO_REDIRECIONOU, None)
            return None

        salvos = guardados.get(chave)
        if not salvos:
            return None

        # Requisição parcial do HTMX: não redireciona, só segue sem filtro.
        if request.headers.get('HX-Request') == 'true':
            return None

        # Proteção contra laço: redirecionamos para cá e a própria view mandou
        # de volta sem os filtros (ex.: unidade que deixou de existir).
        if _redirecionou_para(sessao, chave, recente=True):
            guardados.pop(chave, None)
            sessao[CHAVE_SESSAO] = guardados
            sessao.pop(CHAVE_SESSAO_REDIRECIONOU, None)
            return None

        sessao[CHAVE_SESSAO_REDIRECIONOU] = [chave, time.time()]
        return redirect(montar_url(request.path, query_com_salvos(pares, salvos)))


def filtros_persistentes(request):
    """Context processor: dados do botão X ("Limpar filtros") da tela atual."""
    match = getattr(request, 'resolver_match', None)
    campos = campos_da_view(match.func) if match else ()
    if not campos:
        return {}
    pares = pares_da_query(request.GET)
    limpar = query_sem_filtros(pares, campos) + [(PARAM_LIMPAR, '1')]
    return {
        'filtros_persistentes': {
            'ativos': bool(filtros_ativos(pares, campos)),
            'url_limpar': montar_url(request.path, limpar),
            'campos': ' '.join(campos),
        }
    }
