from django.views.generic import ListView, TemplateView
from django.views import View
from django.contrib.auth.mixins import LoginRequiredMixin
from apps.accounts.mixins import PerfilRequiredMixin
from django.shortcuts import redirect, get_object_or_404
from django.contrib import messages
from django.http import JsonResponse
from apps.allocations import services
from apps.allocations.models import AlocacaoCurricular, AlocacaoTurmaDocente
from apps.core.services import build_window_lock_context, enforce_window_or_redirect

# `AlocacaoCurricular.turno` é NOT NULL. O formulário agora exige o turno para novas
# matrizes, mas matrizes legadas/importadas ainda podem ter `CurriculumMatrix.turno=NULL`
# durante o saneamento. Nesses casos o consolidado mantém o fallback para Manhã e avisa
# a DESUP, evitando IntegrityError/500 sem mascarar que o cadastro precisa ser corrigido.
TURNO_PADRAO_ALOCACAO = 'M'


# Ordem e rótulo dos eixos da grade de matrizes (nível de ensino). Fonte única:
# `courses.niveis.EIXOS` — a Casa da Criança fica dentro da Ed. Infantil.
from apps.courses import niveis as _niveis

GRUPOS_ENSINO = [(codigo, nome) for codigo, nome, _familia in _niveis.EIXOS]


def _agrupar_cards(cards):
    """Separa os cartões por eixo de ensino, na ordem de GRUPOS_ENSINO."""
    nomes = dict(GRUPOS_ENSINO)
    por_grupo = {}
    for card in cards:
        por_grupo.setdefault(card['grupo'], []).append(card)
    ordem = [c for c, _ in GRUPOS_ENSINO] + sorted(set(por_grupo) - set(nomes))
    grupos = []
    for codigo in ordem:
        if codigo not in por_grupo:
            continue
        # Dentro do eixo, as matrizes sem subdivisão vêm antes (ex.: Casa da Criança por último).
        itens = sorted(por_grupo[codigo], key=lambda c: c.get('subeixo') or '')
        ofertados = sum(c['ofertados'] for c in itens)
        preenchidos = sum(c['preenchidos'] for c in itens)
        pendentes = sum(c['pendentes'] for c in itens)
        cor, fundo = _niveis.cores_eixo(codigo)
        grupos.append({
            'codigo': codigo,
            'nome': nomes.get(codigo, codigo),
            'familia': _niveis.familia_eixo(codigo),
            'cor': cor,
            'fundo': fundo,
            'icone': _niveis.icone_eixo(codigo),
            'cards': itens,
            'total': len(itens),
            'completas': sum(1 for c in itens if c['completa']),
            'ofertados': ofertados,
            'preenchidos': preenchidos,
            'pendentes': pendentes,
            'percentual': _percentual_componentes(preenchidos, ofertados, pendentes),
        })
    return grupos


def _percentual_componentes(preenchidos, ofertados, pendentes):
    if ofertados <= 0:
        return 100 if not pendentes else 0
    percentual = round(preenchidos / ofertados * 100)
    return 99 if pendentes and percentual == 100 else percentual


def _semestre_atual():
    return services.semestre_atual()


def _ids_de_outra_unidade(professor_ids, unidade_id):
    """Subconjunto de `professor_ids` que NÃO pertence à unidade (principal ou vínculo)."""
    from django.db.models import Q
    from apps.professors.models import Professor

    ids = {pid for pid in professor_ids if pid}
    if not ids or not unidade_id:
        return set()
    vinculados = set(
        Professor.objects.filter(pk__in=ids).filter(
            Q(unidade_principal_id=unidade_id) | Q(unidades__id=unidade_id)
        ).values_list('pk', flat=True)
    )
    return ids - vinculados


def _cargos_diretivos_vigentes(professor_ids=None):
    """{professor_id: 'Cargo (SIGLA)'} dos ocupantes vigentes da equipe diretiva.

    `professor_ids` restringe a consulta a alguns professores (evita carregar a
    equipe diretiva inteira quando só um docente interessa).

    Usado para avisar (amarelo) quando alguém da equipe diretiva é alocado em sala.
    """
    from django.db.models import Q
    from django.utils import timezone
    from apps.core.models import OcupacaoEquipeDiretiva

    hoje = timezone.localdate()
    ocupacoes = OcupacaoEquipeDiretiva.objects.filter(
        OcupacaoEquipeDiretiva.filtro_vigente(hoje),
    ).select_related('cargo', 'unidade')
    if professor_ids is not None:
        ocupacoes = ocupacoes.filter(professor_id__in=professor_ids)
    cargos = {}
    for o in ocupacoes:
        cargos.setdefault(o.professor_id, []).append(f'{o.cargo.nome} ({o.unidade.sigla})')
    return {pid: ', '.join(nomes) for pid, nomes in cargos.items()}

class AllocCurricularView(LoginRequiredMixin, PerfilRequiredMixin, TemplateView):
    template_name = "allocations/alloc_curricular.html"
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        perfil = user.perfil

        from apps.core.models import Unidade
        from apps.professors.models import Professor
        from apps.courses.models import CurriculumMatrix, MatrixComponent
        from django.core.paginator import Paginator
        from django.db.models import Prefetch

        context['unidades'] = Unidade.objects.filter(status=True).order_by('nome')
        unidade_id = self.request.GET.get('unidade_id')
        
        if perfil == 'COORDENADOR_UNIDADE':
            if not user.unidade:
                return context
            unidade_id = user.unidade.id
            
        context['unidade_selecionada_id'] = str(unidade_id) if unidade_id else ''

        if not unidade_id and perfil == 'COORDENADOR_UNIDADE':
            return context
            
        unidade_selecionada = Unidade.objects.filter(id=unidade_id).first() if unidade_id else None
        context['unidade_selecionada'] = unidade_selecionada

        # A base de docentes é consultada sob demanda pelo autocomplete. Este
        # queryset permanece no contexto apenas por compatibilidade com integrações
        # existentes; o template não o materializa.
        if perfil == 'COORDENADOR_UNIDADE' and not user.is_superuser:
            context['professores_unidade'] = services.professores_autorizados_unidade_qs(user.unidade_id).order_by('rh_nome')
        else:
            context['professores_unidade'] = Professor.objects.all().order_by('rh_nome')

        # Antes, abrir a tela DESUP sem filtro carregava matrizes e componentes de
        # TODAS as unidades. Além de confuso, era o principal pico de memória/DOM.
        if not unidade_id:
            context.update({
                'modo_matrizes': True,
                'matrizes_cards': [],
                'matrizes_data': [],
                'matriz_selecionada': None,
                'alocacao_curricular_preenchida': False,
                'componentes_sem_docente': 0,
                'outros_componentes_sem_docente': 0,
                'alocacao_aprovada': False,
            })
            context.update(build_window_lock_context(
                user,
                unidade=None,
                area_label='Alocação',
                action_label='alocar docente',
                target_label='componente curricular',
            ))
            return context

        linhas_qs = AlocacaoTurmaDocente.objects.filter(
            alocacao_curricular__unidade_id=unidade_id,
            alocacao_curricular__semestre=_semestre_atual(),
        ).select_related('docente', 'turma').prefetch_related('docente__readaptacoes').order_by('pk')
        componentes_qs = MatrixComponent.objects.select_related(
            'componente_curricular'
        ).prefetch_related(
            Prefetch('alocacoes_turma_docente', queryset=linhas_qs, to_attr='linhas_carregadas')
        ).order_by('periodo', 'codigo')
        matrizes_vigentes = CurriculumMatrix.objects.filter(
            unidades__id=unidade_id,
            is_vigente=True,
        ).select_related('curso').prefetch_related(
            'unidades',
            Prefetch(
                'componentes_da_matriz',
                queryset=componentes_qs,
                to_attr='componentes_carregados',
            ),
        ).order_by('curso__nome', 'turno').distinct()

        ids_matrizes = matrizes_vigentes.order_by().values('pk')
        componentes_da_unidade = MatrixComponent.objects.filter(
            matriz_id__in=ids_matrizes,
        ).prefetch_related(
            Prefetch('alocacoes_turma_docente', queryset=linhas_qs, to_attr='linhas_carregadas')
        )
        total_componentes = 0
        componentes_sem_docente = 0
        for componente_unidade in componentes_da_unidade:
            total_componentes += 1
            if services.componente_pendente(componente_unidade, componente_unidade.linhas_carregadas):
                componentes_sem_docente += 1

        matriz_id_param = (self.request.GET.get('matriz_id') or '').strip()
        matriz_selecionada = (
            matrizes_vigentes.filter(pk=int(matriz_id_param)).first()
            if matriz_id_param.isdigit() else None
        )

        matrizes_data = []
        matrizes_cards = []
        periodos_disponiveis = []
        outros_componentes_sem_docente = componentes_sem_docente

        if matriz_selecionada:
            cargos_diretivos = _cargos_diretivos_vigentes()
            turma_unica = matriz_selecionada.turma_unica
            # CAP com professor único por turma (Infantil, Anos Iniciais, Especial): as
            # turmas da unidade no semestre, com o(a) regente de cada uma.
            turmas = (
                services.turmas_cap_da_matriz(matriz_selecionada, unidade_selecionada)
                if turma_unica and unidade_selecionada is not None else []
            )
            docentes_da_tela = {
                linha.docente_id
                for componente in matriz_selecionada.componentes_carregados
                for linha in componente.linhas_carregadas
            } | {turma.docente_regente_id for turma in turmas}
            outras_unidades = _ids_de_outra_unidade(docentes_da_tela, unidade_id)
            pendentes_matriz = 0
            periodos_set = set()
            for componente in matriz_selecionada.componentes_carregados:
                pendente = services.componente_pendente(componente, componente.linhas_carregadas)
                componente.pendente_alocacao = pendente
                if pendente:
                    pendentes_matriz += 1
                if componente.periodo:
                    periodos_set.add(componente.periodo)
                for linha in componente.linhas_carregadas:
                    linha.cargo_diretivo = cargos_diretivos.get(linha.docente_id, '')
                    linha.outra_unidade = linha.docente_id in outras_unidades
                # A regência de turmas já criadas é editada no quadro de turmas, pelo(a)
                # regente; o componente só aparece aqui enquanto não há turma.
                componente.oculto_regencia = bool(
                    turma_unica
                    and componente.na_regencia
                    and any(linha.turma_id for linha in componente.linhas_carregadas)
                )

            # Turma adicional por componente: limite sem pedido e pedidos aguardando a DESUP
            # (só da Ed. Infantil ao Ensino Médio; o ensino superior não tem essa trava).
            turma_extra_requer_desup = matriz_selecionada.regras_modalidade.turma_extra_requer_desup
            if unidade_selecionada is not None and not turma_unica and turma_extra_requer_desup:
                pendentes_turma = services.componentes_com_pedido_pendente(
                    unidade_selecionada,
                    [c.pk for c in matriz_selecionada.componentes_carregados],
                )
                aprovadas = services.turmas_aprovadas_por_componente(
                    unidade_selecionada,
                    [c.pk for c in matriz_selecionada.componentes_carregados],
                )
                for componente in matriz_selecionada.componentes_carregados:
                    componente.pedido_turma_pendente = componente.pk in pendentes_turma
                    componente.limite_turmas = max(
                        1, aprovadas.get(componente.pk, 0), len(componente.linhas_carregadas)
                    )
            outros_componentes_sem_docente = max(0, componentes_sem_docente - pendentes_matriz)
            periodos_disponiveis = sorted(
                periodos_set,
                key=lambda p: (0, int(p)) if str(p).isdigit() else (1, str(p)),
            )
            entrada = {
                'matriz': matriz_selecionada,
                'componentes': matriz_selecionada.componentes_carregados,
                'rotulo_credito': matriz_selecionada.rotulo_credito,
                'turma_unica': turma_unica,
                'turma_extra_requer_desup': turma_extra_requer_desup,
                'alocacao_concluida': pendentes_matriz == 0 and (
                    not turma_unica or bool(turmas)
                ),
                'eixo': _niveis.visual_eixo(
                    matriz_selecionada.curso.modalidade if matriz_selecionada.curso_id else None
                ),
                'turnos': [('M', 'Manhã'), ('T', 'Tarde'), ('N', 'Noite')],
            }
            if turma_unica:
                entrada['etapas'] = services.etapas_da_matriz(matriz_selecionada)
                entrada['etapas_abertura'] = (
                    services.etapas_para_abertura(matriz_selecionada, unidade_selecionada, user)
                    if unidade_selecionada is not None else []
                )
                entrada['turmas'] = [
                    _linha_turma(turma, cargos_diretivos, outras_unidades) for turma in turmas
                ]
            matrizes_data = [entrada]
            context['modo_matrizes'] = False
            context['is_paginated'] = False
        else:
            from apps.courses.models import ClassGroup

            # Sem paginação: as matrizes ficam separadas por nível de ensino (Anos
            # Iniciais, Anos Finais, Ensino Superior…), então todas aparecem.
            lista_matrizes = list(matrizes_vigentes)
            # Turmas CAP (um regente por turma) das matrizes: uma só consulta.
            ids_turma_unica = [m.pk for m in lista_matrizes if m.turma_unica]
            turmas_resumo = {}
            if ids_turma_unica and unidade_selecionada is not None:
                for matriz_pk, regente_id in ClassGroup.objects.filter(
                    matriz_curricular_id__in=ids_turma_unica,
                    unidade=unidade_selecionada,
                    ano_semestre=_semestre_atual(),
                ).values_list('matriz_curricular_id', 'docente_regente_id'):
                    total, com_regente = turmas_resumo.get(matriz_pk, (0, 0))
                    turmas_resumo[matriz_pk] = (total + 1, com_regente + (1 if regente_id else 0))
            for matriz in lista_matrizes:
                componentes = matriz.componentes_carregados
                qtd_total = len(componentes)
                qtd_nao_oferecidos = sum(
                    1 for c in componentes
                    if c.status == MatrixComponent.StatusChoices.NAO_OFERECIDA
                )
                qtd_ofertados = qtd_total - qtd_nao_oferecidos
                qtd_pendentes = sum(
                    1 for c in componentes
                    if services.componente_pendente(c, c.linhas_carregadas)
                )
                qtd_preenchidos = qtd_ofertados - qtd_pendentes
                ha_total = sum(
                    c.ha_semanal for c in componentes
                    if c.status != MatrixComponent.StatusChoices.NAO_OFERECIDA
                )
                ha_alocada = sum(
                    c.ha_semanal for c in componentes
                    if c.status != MatrixComponent.StatusChoices.NAO_OFERECIDA
                    and not services.componente_pendente(c, c.linhas_carregadas)
                )
                ch_total = sum(
                    (c.carga_horaria or 0) for c in componentes
                    if c.status != MatrixComponent.StatusChoices.NAO_OFERECIDA
                )
                # Resumo por período (modo "por período/turma" e "pendências" da visão geral).
                por_periodo = {}
                for c in componentes:
                    if c.status == MatrixComponent.StatusChoices.NAO_OFERECIDA:
                        continue
                    item_periodo = por_periodo.setdefault(
                        str(c.periodo or ''), {'total': 0, 'pendentes': 0}
                    )
                    item_periodo['total'] += 1
                    if services.componente_pendente(c, c.linhas_carregadas):
                        item_periodo['pendentes'] += 1
                periodos_resumo = [
                    {
                        'periodo': chave,
                        'rotulo': chave or 'Sem período',
                        'total': dados['total'],
                        'pendentes': dados['pendentes'],
                        'preenchidos': dados['total'] - dados['pendentes'],
                    }
                    for chave, dados in sorted(
                        por_periodo.items(),
                        key=lambda kv: (0, int(kv[0])) if kv[0].isdigit() else (1, kv[0]),
                    )
                ]
                if ha_total > 0:
                    percentual = round((ha_alocada / ha_total) * 100)
                    if qtd_pendentes > 0 and percentual == 100:
                        percentual = 99
                elif qtd_ofertados > 0:
                    percentual = round((qtd_preenchidos / qtd_ofertados) * 100)
                    if qtd_pendentes > 0 and percentual == 100:
                        percentual = 99
                elif qtd_total > 0:
                    percentual = 100
                else:
                    percentual = 0
                regras = matriz.regras_modalidade
                total_turmas, turmas_com_regente = turmas_resumo.get(matriz.pk, (0, 0))
                matrizes_cards.append({
                    'matriz': matriz,
                    'nome_exibicao': matriz.nome or (f'Matriz - {matriz.curso.sigla}' if matriz.curso_id else 'Matriz'),
                    'turno_display': matriz.get_turno_display() if matriz.turno else 'Sem turno',
                    'total_componentes': qtd_total,
                    'ofertados': qtd_ofertados,
                    'preenchidos': qtd_preenchidos,
                    'pendentes': qtd_pendentes,
                    'nao_oferecidos': qtd_nao_oferecidos,
                    'ha_total': ha_total,
                    'ha_alocada': ha_alocada,
                    'ch_total': ch_total,
                    'percentual': percentual,
                    # O cartão mostra o andamento por componente (com docente / ofertados).
                    'percentual_componentes': _percentual_componentes(
                        qtd_preenchidos, qtd_ofertados, qtd_pendentes
                    ),
                    'completa': qtd_total > 0 and qtd_pendentes == 0,
                    # CAP: "Tempos/sem" no lugar de "HA/sem" e quadro de turmas/regentes.
                    'cap': regras.cap,
                    'grupo': _niveis.eixo_de(matriz.curso.modalidade if matriz.curso_id else None),
                    'subeixo': _niveis.subeixo_de(matriz.curso.modalidade if matriz.curso_id else None),
                    'modalidade_nome': regras.nome,
                    'rotulo_credito_curto': regras.rotulo_credito_curto,
                    'turma_unica': matriz.turma_unica,
                    'periodos': periodos_resumo,
                    'total_turmas': total_turmas,
                    'turmas_com_regente': turmas_com_regente,
                    # Grade de horários só com a alocação concluída (sem pendência).
                    'alocacao_concluida': qtd_total > 0 and qtd_pendentes == 0 and (
                        not matriz.turma_unica or total_turmas > 0
                    ),
                })
            context['modo_matrizes'] = True
            grupos_cards = _agrupar_cards(matrizes_cards)
            context['grupos_cards'] = grupos_cards
            context['is_paginated'] = False

        context['matrizes_cards'] = matrizes_cards
        context['matrizes_data'] = matrizes_data
        context['matriz_selecionada'] = matriz_selecionada
        context['periodos_disponiveis'] = periodos_disponiveis
        context['alocacao_curricular_preenchida'] = total_componentes > 0 and componentes_sem_docente == 0
        context['componentes_sem_docente'] = componentes_sem_docente
        context['outros_componentes_sem_docente'] = outros_componentes_sem_docente

        # Estado do botão "Aprovar Alocação": aprovado quando todas as matrizes da
        # unidade (que têm CourseUnit) já têm o consolidado APROVADO no semestre.
        alocacao_aprovada = False
        if unidade_id and matrizes_vigentes.exists():
            from apps.allocations.models import AlocacaoCurricular
            from apps.courses.models import CourseUnit
            semestre = _semestre_atual()
            matrizes_curso_turno = list(
                matrizes_vigentes.values_list('curso_id', 'turno')
            )
            course_units = dict(CourseUnit.objects.filter(
                curso_id__in=[curso_id for curso_id, _ in matrizes_curso_turno],
                unidade_id=unidade_id,
            ).values_list('curso_id', 'id'))
            esperadas = {
                (course_units[curso_id], turno or TURNO_PADRAO_ALOCACAO)
                for curso_id, turno in matrizes_curso_turno
                if curso_id in course_units
            }
            aprovadas = set(AlocacaoCurricular.objects.filter(
                unidade_id=unidade_id,
                semestre=semestre,
                status=AlocacaoCurricular.StatusChoices.APROVADO,
            ).values_list('curso_id', 'turno'))
            alocacao_aprovada = bool(esperadas) and esperadas <= aprovadas
        context['alocacao_aprovada'] = alocacao_aprovada

        context.update(build_window_lock_context(
            user,
            unidade=unidade_selecionada,
            area_label='Alocação',
            action_label='alocar docente',
            target_label='componente curricular',
        ))

        return context

def _linha_turma(turma, cargos_diretivos, outras_unidades):
    """Dados da turma CAP para o quadro de regentes (reaproveita o seletor de docente)."""
    from types import SimpleNamespace

    horas = sum(
        (
            linha.carga_horaria_contabilizada
            for linha in turma.alocacoes_turma_docente.all()
            if linha.componente_matriz.na_regencia
        ),
        0,
    )
    regente = turma.docente_regente
    return SimpleNamespace(
        turma=turma,
        horas_regencia=horas,
        # "comp" e "linha" no formato esperado por _slot_docente.html.
        comp=SimpleNamespace(
            id=turma.pk,
            nome_disciplina=f'Regência — {turma.identificador}',
            status='',
        ),
        linha=SimpleNamespace(
            id=turma.pk,
            docente=regente,
            docente_id=turma.docente_regente_id,
            cargo_diretivo=cargos_diretivos.get(turma.docente_regente_id, ''),
            outra_unidade=turma.docente_regente_id in outras_unidades,
        ),
    )


def _contexto_componente(request, pk):
    """Carrega o componente e valida perfil/unidade/janela.

    Retorna (componente, unidade, resposta_de_erro). Quando `resposta_de_erro`
    não é None, a view deve devolvê-la sem processar a operação.
    """
    from apps.courses.models import MatrixComponent
    from django.http import HttpResponseForbidden

    comp = get_object_or_404(MatrixComponent.objects.select_related('matriz', 'matriz__curso'), pk=pk)
    user = request.user

    # Segurança: Coordenador só pode modificar componentes da sua unidade
    if user.perfil == 'COORDENADOR_UNIDADE':
        if not user.unidade_id or not comp.matriz.unidades.filter(id=user.unidade_id).exists():
            return comp, None, HttpResponseForbidden('Sem permissão para modificar componentes de outra unidade.')
        unidade = comp.matriz.unidades.filter(id=user.unidade_id).first()
    else:
        unidades = comp.matriz.unidades.order_by('pk')
        unidade_id = request.POST.get('unidade_id', '')
        unidade = unidades.filter(pk=unidade_id).first() if unidade_id.isdigit() else None
        unidade = unidade or unidades.first()

    blocked = enforce_window_or_redirect(
        request,
        area_label='Alocação',
        action_label='alocar docente',
        target_label=str(comp.nome_disciplina),
        unidade=unidade,
        fallback_url=request.META.get('HTTP_REFERER', '/alocacao-curricular/'),
    )
    if blocked:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            # A mensagem de janela fechada já foi enfileirada; o cliente recarrega para exibi-la.
            return comp, unidade, JsonResponse({'ok': False, 'reload': True}, status=403)
        return comp, unidade, blocked
    return comp, unidade, None


def _eh_ajax(request):
    return request.headers.get('X-Requested-With') == 'XMLHttpRequest'


def _resposta_erro(request, erro):
    if _eh_ajax(request):
        corpo = {'ok': False, 'message': erro.message}
        if getattr(erro, 'requer_autorizacao', False):
            corpo['requer_autorizacao'] = True
        return JsonResponse(corpo, status=erro.status)
    messages.error(request, erro.message)
    return redirect(request.META.get('HTTP_REFERER', '/alocacao-curricular/'))


def _avisar_professor_de_outra_unidade(request, comp, unidade, docente):
    """Notifica a DESUP (e e-mail, via signal) quando um professor de outra unidade é alocado."""
    from django.urls import reverse
    from apps.core.models import Notificacao

    Notificacao.objects.create(
        destinatario=None,
        unidade_destino=None,
        unidade_origem=unidade,
        titulo=f'Professor de outra unidade alocado - {unidade.sigla}',
        mensagem=(
            f'{docente.nome} foi alocado em {comp.nome_disciplina} na unidade {unidade.sigla}, '
            'mas não está vinculado a ela.\n\n'
            'Abra o cadastro do professor para ajustar as unidades em que ele atua.'
        ),
        url_acao=reverse('professors:professor_update', args=[docente.pk]),
    )


class AlocarDocenteComponenteView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Define o docente (ou carência / não oferecido) de uma linha do componente.

    POST: `docente_id` (id do professor | SEM_PROFESSOR | NAO_OFERECIDA),
    `linha_id` (opcional: pk da linha, ou `novo` para acrescentar uma linha) e
    `acao=remover` (com `linha_id`) para excluir uma linha adicional.
    """
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def post(self, request, pk):
        from django.http import HttpResponse

        comp, unidade, erro_resposta = _contexto_componente(request, pk)
        if erro_resposta:
            return erro_resposta

        linha_id = request.POST.get('linha_id') or None
        linha = None
        reload = False
        docente_id_param = request.POST.get('docente_id')
        user = request.user
        # A autorização do coordenador sobre o docente é feita em `definir_escolha`.
        try:
            if request.POST.get('acao') == 'remover':
                msg = services.remover_linha(comp, unidade, linha_id)
                reload = True
            elif request.POST.get('acao') == 'turno':
                msg, linha = services.definir_turno_linha(
                    comp, unidade, linha_id, request.POST.get('turno', '')
                )
                if _eh_ajax(request):
                    return JsonResponse({
                        'ok': True, 'message': msg, 'linha_id': linha.pk,
                        'turno': linha.turno, 'turno_nome': linha.get_turno_display() if linha.turno else '',
                    })
                return _resposta_ok(request, msg)
            else:
                msg, linha, reload = services.definir_escolha(
                    comp, unidade, docente_id_param, linha_id, usuario=user
                )
        except services.AlocacaoError as erro:
            return _resposta_erro(request, erro)

        comp.refresh_from_db(fields=['status'])
        outra_unidade = bool(
            linha and linha.docente_id
            and _ids_de_outra_unidade({linha.docente_id}, unidade.pk if unidade else None)
        )
        if outra_unidade and not reload:
            _avisar_professor_de_outra_unidade(request, comp, unidade, linha.docente)
        # Salvamento automático (fetch): responde JSON e a página não recarrega.
        # Sem `messages`, para o aviso não reaparecer numa navegação posterior.
        if _eh_ajax(request):
            return JsonResponse({
                'ok': True,
                'message': msg,
                'status': comp.status,
                'reload': reload,
                'linha_id': linha.pk if linha else None,
                'docente_id': linha.docente_id if linha else None,
                'docente_nome': linha.docente.nome if linha and linha.docente_id else '',
                'outra_unidade': outra_unidade,
                'cargo_diretivo': (
                    _cargos_diretivos_vigentes([linha.docente_id]).get(linha.docente_id, '')
                    if linha and linha.docente_id else ''
                ),
            })

        messages.success(request, msg)
        response = HttpResponse()
        response['HX-Refresh'] = 'true'
        return response


# ─────────────────────────────────────────────
# CAP: turma com professor único (regente)
# ─────────────────────────────────────────────

def _unidade_do_usuario(request, unidades_qs):
    """Unidade alvo: a do coordenador (se a matriz/turma a inclui) ou a escolhida pela DESUP."""
    user = request.user
    if user.perfil == 'COORDENADOR_UNIDADE':
        if not user.unidade_id:
            return None
        return unidades_qs.filter(pk=user.unidade_id).first()
    unidade_id = request.POST.get('unidade_id', '')
    unidade = unidades_qs.filter(pk=unidade_id).first() if str(unidade_id).isdigit() else None
    return unidade or unidades_qs.order_by('pk').first()


def _checar_janela(request, unidade, alvo):
    """Mesma regra de janela de `_contexto_componente`; devolve resposta de erro ou None."""
    blocked = enforce_window_or_redirect(
        request,
        area_label='Alocação',
        action_label='alocar docente',
        target_label=alvo,
        unidade=unidade,
        fallback_url=request.META.get('HTTP_REFERER', '/alocacao-curricular/'),
    )
    if not blocked:
        return None
    if _eh_ajax(request):
        return JsonResponse({'ok': False, 'reload': True}, status=403)
    return blocked


def _resposta_ok(request, msg, extra=None):
    from django.http import HttpResponse

    if _eh_ajax(request):
        return JsonResponse({'ok': True, 'message': msg, **(extra or {})})
    messages.success(request, msg)
    response = HttpResponse()
    response['HX-Refresh'] = 'true'
    return response


class CriarTurmaCapView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Adiciona uma turma do CAP (um professor por turma) com os componentes da etapa."""
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def post(self, request, pk):
        from django.http import HttpResponseForbidden
        from apps.courses.models import CurriculumMatrix

        matriz = get_object_or_404(CurriculumMatrix.objects.select_related('curso'), pk=pk)
        unidade = _unidade_do_usuario(request, matriz.unidades.all())
        if unidade is None:
            return HttpResponseForbidden('Sem permissão para esta unidade.')
        erro_janela = _checar_janela(request, unidade, f'turma — {matriz.nome}')
        if erro_janela:
            return erro_janela
        etapa = request.POST.get('etapa', '')
        # A partir da 2ª turma da etapa, a unidade pede autorização à DESUP.
        if services.abertura_exige_autorizacao(matriz, unidade, etapa, request.user):
            justificativa = request.POST.get('justificativa', '').strip()
            if not justificativa:
                return JsonResponse({
                    'ok': False,
                    'requer_autorizacao': True,
                    'message': (
                        f'Já existe turma de {etapa}. Para abrir outra, peça autorização à DESUP.'
                    ),
                }, status=409)
            try:
                services.solicitar_abertura_turma(
                    matriz, unidade, etapa, justificativa, request.user
                )
            except services.AlocacaoError as erro:
                return _resposta_erro(request, erro)
            return _resposta_ok(
                request,
                f'Pedido de nova turma de {etapa} enviado à DESUP. '
                'A turma será aberta quando a DESUP aprovar.',
                {'reload': True, 'solicitado': True},
            )
        try:
            _turma, msg = services.criar_turma_cap(
                matriz, unidade, etapa, usuario=request.user
            )
        except services.AlocacaoError as erro:
            return _resposta_erro(request, erro)
        return _resposta_ok(request, msg, {'reload': True})


class DefinirRegenteTurmaView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Define o(a) regente da turma. Resposta no mesmo formato de `AlocarDocenteComponenteView`.

    POST: `docente_id` (id do professor | SEM_PROFESSOR); `linha_id` é ignorado
    (o campo existe só porque o componente de seleção de docente o envia).
    """
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def post(self, request, pk):
        from django.http import HttpResponseForbidden
        from apps.courses.models import ClassGroup

        turma = get_object_or_404(ClassGroup.objects.select_related('unidade'), pk=pk, unidade__isnull=False)
        user = request.user
        if user.perfil == 'COORDENADOR_UNIDADE' and turma.unidade_id != user.unidade_id:
            return HttpResponseForbidden('Sem permissão para modificar turmas de outra unidade.')
        unidade = turma.unidade
        erro_janela = _checar_janela(request, unidade, f'regência — {turma.identificador}')
        if erro_janela:
            return erro_janela
        try:
            msg, docente = services.definir_regente(
                turma, request.POST.get('docente_id'), unidade, usuario=user
            )
        except services.AlocacaoError as erro:
            return _resposta_erro(request, erro)

        outra_unidade = bool(
            docente and _ids_de_outra_unidade({docente.pk}, unidade.pk)
        )
        if outra_unidade:
            from types import SimpleNamespace
            _avisar_professor_de_outra_unidade(
                request,
                SimpleNamespace(nome_disciplina=f'a regência da turma {turma.identificador}'),
                unidade,
                docente,
            )
        return _resposta_ok(request, msg, {
            'status': 'COMPLETO' if docente else 'SEM_PROFESSOR',
            'reload': False,
            'linha_id': turma.pk,
            'docente_id': docente.pk if docente else None,
            'docente_nome': docente.nome if docente else '',
            'outra_unidade': outra_unidade,
            'cargo_diretivo': (
                _cargos_diretivos_vigentes([docente.pk]).get(docente.pk, '') if docente else ''
            ),
        })


class RemoverTurmaCapView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def post(self, request, pk):
        from django.http import HttpResponseForbidden
        from apps.courses.models import ClassGroup

        turma = get_object_or_404(ClassGroup.objects.select_related('unidade'), pk=pk, unidade__isnull=False)
        user = request.user
        if user.perfil == 'COORDENADOR_UNIDADE' and turma.unidade_id != user.unidade_id:
            return HttpResponseForbidden('Sem permissão para modificar turmas de outra unidade.')
        erro_janela = _checar_janela(request, turma.unidade, f'turma — {turma.identificador}')
        if erro_janela:
            return erro_janela
        try:
            msg = services.remover_turma_cap(turma, turma.unidade)
        except services.AlocacaoError as erro:
            return _resposta_erro(request, erro)
        return _resposta_ok(request, msg, {'reload': True})


class SolicitarTurmaComponenteView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """A unidade pede à DESUP mais uma turma de um componente (fora do CAP de regente)."""
    allowed_profiles = ['COORDENADOR_UNIDADE']

    def post(self, request, pk):
        comp, unidade, erro_resposta = _contexto_componente(request, pk)
        if erro_resposta:
            return erro_resposta
        try:
            pedido = services.solicitar_turma_componente(
                comp, unidade, request.POST.get('justificativa', ''), request.user
            )
        except services.AlocacaoError as erro:
            return _resposta_erro(request, erro)
        return _resposta_ok(
            request,
            f'Pedido da {pedido.quantidade_turmas}ª turma de {comp.nome_disciplina} enviado à DESUP. '
            'A turma será aberta quando a DESUP aprovar.',
            {'reload': True, 'solicitado': True},
        )


class QuantidadeTurmasComponenteView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Grava a quantidade de turmas ofertadas do componente (somente números)."""
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def post(self, request, pk):
        from django.http import HttpResponse

        comp, unidade, erro_resposta = _contexto_componente(request, pk)
        if erro_resposta:
            return erro_resposta
        try:
            msg, quantidade = services.definir_quantidade_turmas(
                comp, unidade, request.POST.get('quantidade_turmas'), usuario=request.user
            )
        except services.AlocacaoError as erro:
            return _resposta_erro(request, erro)

        comp.refresh_from_db(fields=['status'])
        if _eh_ajax(request):
            return JsonResponse({
                'ok': True,
                'message': msg,
                'status': comp.status,
                'quantidade_turmas': quantidade,
            })
        messages.success(request, msg)
        response = HttpResponse()
        response['HX-Refresh'] = 'true'
        return response


class LiberarAlocacaoView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ['DESUP']
    
    def post(self, request, pk):
        alocacao = get_object_or_404(AlocacaoCurricular, pk=pk)
        
        # Regra solicitada: Se o botão de liberar foi clicado, retornamos a alocação para Rascunho
        # ou, se necessário, apenas marcamos a janela como reaberta.
        # Aqui, vamos definir o status da alocação de volta para Rascunho para que a Unidade edite
        alocacao.status = AlocacaoCurricular.StatusChoices.RASCUNHO
        alocacao.save()
        
        # Opcional: Reabrir janela de entrega automaticamente para essa unidade.
        from apps.core.models import JanelaEntrega
        from django.utils import timezone
        
        hoje = timezone.now().date()
        janela = JanelaEntrega.objects.filter(
            semestre=alocacao.semestre, 
            unidade=alocacao.unidade
        ).first()
        
        if janela:
            janela.status = JanelaEntrega.StatusChoices.REABERTO
            if janela.data_fim < hoje:
                import datetime
                janela.data_fim = hoje + datetime.timedelta(days=7) # + 7 dias
            janela.save()
            
        messages.success(request, f'Alocação do curso {alocacao.curso.sigla} liberada/reaberta para edição.')
        return redirect('alloc_curricular')

class AprovarAlocacaoUnidadeView(LoginRequiredMixin, PerfilRequiredMixin, View):
    allowed_profiles = ['DESUP']
    
    def post(self, request, unidade_id):
        from apps.allocations.models import AlocacaoCurricular
        from apps.courses.models import CurriculumMatrix, MatrixComponent
        from django.utils import timezone
        
        # Obtém semestre atual (mesma lógica usada nas pendências)
        semestre = _semestre_atual()

        from apps.courses.models import CourseUnit
        # 1. Aprova todas as alocações curriculares da unidade no semestre
        matrizes = CurriculumMatrix.objects.filter(
            unidades__id=unidade_id,
            is_vigente=True,
        ).select_related('curso').distinct()
        from django.db.models import Prefetch
        linhas_qs = AlocacaoTurmaDocente.objects.filter(
            alocacao_curricular__unidade_id=unidade_id,
            alocacao_curricular__semestre=semestre,
        )
        componentes_sem_docente = sum(
            1
            for componente in MatrixComponent.objects.filter(matriz__in=matrizes).prefetch_related(
                Prefetch('alocacoes_turma_docente', queryset=linhas_qs, to_attr='linhas_carregadas')
            )
            if services.componente_pendente(componente, componente.linhas_carregadas)
        )
        if componentes_sem_docente:
            messages.error(request, f'Ainda existem {componentes_sem_docente} componente(s) sem docente. Complete a alocacao antes de aprovar.')
            return redirect(f'/alocacao-curricular/?unidade_id={unidade_id}')

        aprovadas = 0
        matrizes_sem_turno = []
        for matriz in matrizes:
            course_unit = CourseUnit.objects.filter(curso=matriz.curso, unidade_id=unidade_id).first()
            if not course_unit:
                continue
            # Matriz sem turno não pode virar consolidado NOT NULL: cai no turno padrão
            # (ver TURNO_PADRAO_ALOCACAO) para a aprovação não morrer em 500.
            turno = matriz.turno or TURNO_PADRAO_ALOCACAO
            if not matriz.turno:
                matrizes_sem_turno.append(str(matriz))
            alocacao, _ = AlocacaoCurricular.objects.get_or_create(
                unidade_id=unidade_id,
                curso=course_unit,
                semestre=semestre,
                turno=turno,
            )
            alocacao.status = AlocacaoCurricular.StatusChoices.APROVADO
            alocacao.save(update_fields=['status', 'data_ultimo_ajuste'])
            aprovadas += 1
        messages.success(request, f'Alocacao curricular aprovada para {aprovadas} matriz(es) da unidade.')
        if matrizes_sem_turno:
            messages.warning(
                request,
                'Matriz(es) sem turno definido consolidada(s) como Manhã: '
                f'{", ".join(matrizes_sem_turno)}. Ajuste o turno da matriz para o '
                'consolidado ficar correto.',
            )
        return redirect(f'/alocacao-curricular/?unidade_id={unidade_id}')


class DesfazerAprovacaoUnidadeView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Libera a unidade para corrigir a alocação sem remover nenhum lançamento."""
    allowed_profiles = ['DESUP']

    def post(self, request, unidade_id):
        from datetime import timedelta

        from django.db import transaction
        from django.utils import timezone

        from apps.core.models import JanelaEntrega, Unidade
        from apps.core.services import get_delivery_window

        semestre = _semestre_atual()
        unidade = get_object_or_404(Unidade, pk=unidade_id)

        with transaction.atomic():
            # Somente o cabeçalho muda de Aprovado para Rascunho. As linhas de
            # AlocacaoTurmaDocente, docentes, carências, turmas e componentes não
            # são atualizados nem removidos por este fluxo.
            consolidados = AlocacaoCurricular.objects.select_for_update().filter(
                unidade=unidade,
                semestre=semestre,
                status=AlocacaoCurricular.StatusChoices.APROVADO,
            )
            revertidas = consolidados.update(
                status=AlocacaoCurricular.StatusChoices.RASCUNHO,
            )

            if revertidas and get_delivery_window(unidade) is None:
                hoje = timezone.localdate()
                # Um fechamento específico vigente tem prioridade sobre qualquer
                # janela global. Ao desfazer a aprovação, a DESUP está liberando
                # explicitamente a unidade, então esses bloqueios passam a Reaberto.
                fechadas_vigentes = JanelaEntrega.objects.select_for_update().filter(
                    unidade=unidade,
                    status=JanelaEntrega.StatusChoices.FECHADO,
                    data_inicio__lte=hoje,
                    data_fim__gte=hoje,
                )
                reabertas = fechadas_vigentes.update(
                    status=JanelaEntrega.StatusChoices.REABERTO,
                )
                if not reabertas:
                    janela = (
                        JanelaEntrega.objects.select_for_update()
                        .filter(unidade=unidade, semestre=semestre)
                        .order_by('-data_inicio', '-pk')
                        .first()
                    )
                    if janela:
                        janela.status = JanelaEntrega.StatusChoices.REABERTO
                        janela.data_inicio = min(janela.data_inicio, hoje)
                        janela.data_fim = max(janela.data_fim, hoje + timedelta(days=7))
                        janela.save(update_fields=['status', 'data_inicio', 'data_fim'])
                    else:
                        JanelaEntrega.objects.create(
                            semestre=semestre,
                            unidade=unidade,
                            status=JanelaEntrega.StatusChoices.REABERTO,
                            data_inicio=hoje,
                            data_fim=hoje + timedelta(days=7),
                        )

        if revertidas:
            messages.success(
                request,
                f'Aprovação desfeita para {revertidas} matriz(es). '
                'As alocações foram preservadas e a unidade pode alterá-las novamente.',
            )
        else:
            messages.info(request, 'Não havia alocação aprovada para desfazer nesta unidade.')
        return redirect(f'/alocacao-curricular/?unidade_id={unidade_id}')


class BuscarProfessoresView(LoginRequiredMixin, PerfilRequiredMixin, View):
    """Endpoint JSON para busca dinâmica de professores (autocomplete).

    A busca é restrita aos professores autorizados da unidade (próprios e cedidos).
    A DESUP possui visão global ou pode filtrar por unidade.
    """
    allowed_profiles = ['DESUP', 'COORDENADOR_UNIDADE']

    def get(self, request):
        from django.db.models import Q, Value
        from django.db.models.functions import Coalesce, NullIf

        from apps.professors.models import Professor
        from apps.allocations.services import professores_autorizados_unidade_qs

        user = request.user
        q = request.GET.get('q', '').strip()

        if user.perfil == 'COORDENADOR_UNIDADE' and not user.is_superuser:
            if not user.unidade_id:
                return JsonResponse({'results': []})
            unidade_alocacao = user.unidade_id
            qs = professores_autorizados_unidade_qs(unidade_alocacao).filter(status='Ativo')
        else:
            unidade_param = request.GET.get('unidade_alocacao', '')
            unidade_alocacao = int(unidade_param) if unidade_param.isdigit() else None
            if unidade_alocacao:
                qs = professores_autorizados_unidade_qs(unidade_alocacao).filter(status='Ativo')
            else:
                qs = Professor.objects.filter(status='Ativo')

        # Regra #3: o ajuste da DESUP (`desup_nome`) prevalece sobre o dado do RH — é o
        # que `Professor.nome` devolve e o que a tela mostra. Antes o endpoint filtrava e
        # devolvia `rh_nome` cru, então o autocomplete não achava (nem exibia) o nome
        # ajustado. `nome_exibicao` reproduz a property no banco para dar pra ordenar.
        qs = qs.annotate(
            nome_exibicao=Coalesce(NullIf('desup_nome', Value('')), 'rh_nome')
        )

        if q:
            # Busca pelos dois nomes: quem só conhece o nome antigo do RH continua achando.
            from apps.core.busca import filtrar_contem
            qs = filtrar_contem(qs, q, ['desup_nome', 'rh_nome'])

        qs = qs.select_related('unidade_principal').prefetch_related(
            'unidades', 'readaptacoes',
        ).order_by('nome_exibicao')[:20]

        ids_busca = {p.id for p in qs}
        cargos_diretivos = _cargos_diretivos_vigentes(ids_busca)
        outras = _ids_de_outra_unidade(ids_busca, unidade_alocacao)
        results = [
            {
                'id': p.id,
                'nome': p.nome,
                'unidade': ', '.join(u.sigla for u in p.unidades_exibicao),
                'cargo_diretivo': cargos_diretivos.get(p.id, ''),
                'outra_unidade': p.id in outras,
                'readaptado': p.readaptado_vigente,
            }
            for p in qs
        ]
        return JsonResponse({'results': results})
