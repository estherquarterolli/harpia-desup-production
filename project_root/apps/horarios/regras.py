"""Regras de conflito do planejamento de horários (Python puro, sem Django).

Fica isolado do ORM de propósito: o mesmo código valida o rascunho que está na
tela, classifica os destinos durante o arrastar (verde/amarelo/vermelho/cinza)
e confere a grade antes de finalizar, e pode ser testado sem banco.

Formato de uma aula (dict):
    key        identificador único na avaliação (str)
    plano      identificador da grade a que pertence (qualquer valor comparável)
    componente id do MatrixComponent        cc   id do CurricularComponent (ou None)
    nome       nome do componente           obrigatorio  bool
    docente    id do professor ou None      docente_nome
    dia        2..7                         tempo id do TempoAula
    turno      'M'|'T'|'N' do tempo         ini/fim  minutos desde 00:00
    sala       texto (pode ser vazio)
    matriz / periodo / turma   só para mensagens

Níveis: 'impeditivo' (bloqueia finalizar) e 'alerta' (informa, não bloqueia).
Duas aulas no mesmo horário NÃO são conflito por si só: só há conflito quando
a regra abaixo o define (mesmo docente, mesma sala, obrigatórias da mesma turma...).
"""
from collections import defaultdict

IMPEDITIVO = 'impeditivo'
ALERTA = 'alerta'

# Códigos que, no arrastar, tornam a célula cinza (não faz sentido usar ali).
CODIGOS_INDISPONIVEL = {'indisponibilidade', 'turno_incompativel'}
# Pendências de preenchimento: não impedem soltar uma aula na grade.
CODIGOS_PREENCHIMENTO = {'carga_incompleta', 'sem_professor'}

CHAVE_CANDIDATO = '__candidato__'


def sobrepoe(a, b):
    """Mesmo dia e intervalos [ini, fim) que se cruzam (vale entre turnos/matrizes)."""
    return a['dia'] == b['dia'] and a['ini'] < b['fim'] and b['ini'] < a['fim']


def _local(a):
    partes = [a.get('matriz') or '', a.get('periodo') or '', a.get('turma') or '']
    return ' · '.join(p for p in partes if p)


def _conflito(codigo, nivel, mensagem, a, chaves, outra=None):
    return {
        'codigo': codigo,
        'nivel': nivel,
        'mensagem': mensagem,
        'chaves': list(chaves),
        'componente': a.get('componente'),
        'componente_nome': a.get('nome'),
        'docente': a.get('docente'),
        'docente_nome': a.get('docente_nome'),
        'dia': a.get('dia'),
        'tempo': a.get('tempo'),
        'matriz': (outra or a).get('matriz'),
        'periodo': (outra or a).get('periodo'),
        'turma': (outra or a).get('turma'),
        'plano': (outra or a).get('plano'),
    }


def contar_tempos(aulas):
    """Tempos distintos (dia, tempo) usados por componente: dois docentes no mesmo
    horário (divisão de turma) contam UM tempo do componente."""
    usados = defaultdict(set)
    for a in aulas:
        usados[a['componente']].add((a['dia'], a['tempo']))
    return {c: len(v) for c, v in usados.items()}


def avaliar(aulas, outras, componentes, disponibilidade, turno_plano, final=False):
    """Lista de conflitos da grade `aulas`, comparada também com `outras` (aulas de
    outras grades do mesmo período letivo).

    componentes: {id: {'nome', 'previstos', 'obrigatorio', 'tem_docente'}}
    disponibilidade: {docente_id: {(dia, turno), ...}} — sem entrada = sem restrição.
    """
    conflitos = []
    plano_atual = aulas[0]['plano'] if aulas else None

    # --- por aula: turno e disponibilidade do docente
    for a in aulas:
        if turno_plano and a['turno'] != turno_plano:
            conflitos.append(_conflito(
                'turno_incompativel', IMPEDITIVO,
                f"{a['nome']}: o horário escolhido não pertence ao turno desta grade.",
                a, [a['key']]))
        livres = disponibilidade.get(a['docente']) if a['docente'] is not None else None
        if livres and (a['dia'], a['turno']) not in livres:
            conflitos.append(_conflito(
                'indisponibilidade', IMPEDITIVO,
                f"{a.get('docente_nome') or 'Docente'} não está disponível neste dia/turno "
                f"({a['nome']}).",
                a, [a['key']]))

    # --- pares: docente simultâneo, sala ocupada, choque de obrigatórias
    por_docente = defaultdict(list)
    por_sala = defaultdict(list)
    for b in outras:
        if b['docente'] is not None:
            por_docente[b['docente']].append(b)
        if b.get('sala'):
            por_sala[b['sala'].strip().lower()].append(b)

    for i, a in enumerate(aulas):
        # contra as demais aulas da mesma grade
        for b in aulas[i + 1:]:
            if not sobrepoe(a, b) or a['componente'] == b['componente']:
                continue
            if a['docente'] is not None and a['docente'] == b['docente']:
                conflitos.append(_conflito(
                    'docente_simultaneo', IMPEDITIVO,
                    f"{a.get('docente_nome') or 'Docente'} está em {a['nome']} e {b['nome']} "
                    "ao mesmo tempo.",
                    a, [a['key'], b['key']]))
            elif a.get('obrigatorio') and b.get('obrigatorio'):
                conflitos.append(_conflito(
                    'choque_obrigatorias', IMPEDITIVO,
                    f"{a['nome']} e {b['nome']} são obrigatórias da mesma turma e estão no mesmo "
                    "horário.",
                    a, [a['key'], b['key']]))
            sa, sb = (a.get('sala') or '').strip().lower(), (b.get('sala') or '').strip().lower()
            if sa and sa == sb:
                conflitos.append(_conflito(
                    'sala_ocupada', IMPEDITIVO,
                    f"A sala {a['sala']} está em uso por {a['nome']} e {b['nome']} ao mesmo tempo.",
                    a, [a['key'], b['key']]))

        # contra as aulas de outras grades
        if a['docente'] is not None:
            for b in por_docente.get(a['docente'], ()):
                if not sobrepoe(a, b):
                    continue
                if b['plano'] == a['plano']:
                    continue
                igual_cc = a.get('cc') is not None and a.get('cc') == b.get('cc')
                if igual_cc:
                    conflitos.append(_conflito(
                        'aula_compartilhada', ALERTA,
                        f"{a.get('docente_nome') or 'Docente'} também tem {b['nome']} neste horário "
                        f"({_local(b)}). Confirme se é aula compartilhada.",
                        a, [a['key']], b))
                else:
                    conflitos.append(_conflito(
                        'docente_simultaneo', IMPEDITIVO,
                        f"{a.get('docente_nome') or 'Docente'} já tem {b['nome']} neste horário "
                        f"({_local(b)}).",
                        a, [a['key']], b))
        sala = (a.get('sala') or '').strip().lower()
        if sala:
            for b in por_sala.get(sala, ()):
                if b['plano'] == a['plano'] or not sobrepoe(a, b):
                    continue
                if a.get('cc') is not None and a.get('cc') == b.get('cc'):
                    nivel = ALERTA
                else:
                    nivel = IMPEDITIVO
                conflitos.append(_conflito(
                    'sala_ocupada', nivel,
                    f"A sala {a['sala']} já está em uso por {b['nome']} neste horário "
                    f"({_local(b)}).",
                    a, [a['key']], b))

    # --- carga horária por componente
    usados = contar_tempos(aulas)
    chaves_por_comp = defaultdict(list)
    for a in aulas:
        chaves_por_comp[a['componente']].append(a['key'])
    for cid, info in componentes.items():
        previstos = info.get('previstos') or 0
        feitos = usados.get(cid, 0)
        amostra = {'componente': cid, 'nome': info.get('nome'), 'plano': plano_atual}
        if previstos and feitos > previstos:
            conflitos.append(_conflito(
                'carga_excedida', IMPEDITIVO,
                f"{info.get('nome')}: {feitos} tempos distribuídos para {previstos} previstos.",
                amostra, chaves_por_comp.get(cid, [])))
        elif previstos and feitos < previstos:
            restam = previstos - feitos
            conflitos.append(_conflito(
                'carga_incompleta', IMPEDITIVO if final else ALERTA,
                f"{info.get('nome')}: faltam {restam} de {previstos} tempos.",
                amostra, chaves_por_comp.get(cid, [])))
        if feitos and not info.get('tem_docente'):
            conflitos.append(_conflito(
                'sem_professor', ALERTA,
                f"{info.get('nome')} está na grade mas ainda não tem professor na alocação.",
                amostra, chaves_por_comp.get(cid, [])))
    return conflitos


def resumo(aulas, componentes, conflitos):
    """Indicadores do cabeçalho: previstos, distribuídos, restantes, % e conflitos."""
    usados = contar_tempos(aulas)
    previstos = sum(i.get('previstos') or 0 for i in componentes.values())
    distribuidos = sum(
        min(usados.get(cid, 0), i.get('previstos') or 0) for cid, i in componentes.items()
    )
    restantes = max(previstos - distribuidos, 0)
    percentual = int(round(100 * distribuidos / previstos)) if previstos else 0
    impeditivos = sum(
        1 for c in conflitos if c['nivel'] == IMPEDITIVO and c['codigo'] != 'carga_incompleta'
    )
    alertas = sum(1 for c in conflitos if c['nivel'] == ALERTA and c['codigo'] not in CODIGOS_PREENCHIMENTO)
    return {
        'previstos': previstos,
        'distribuidos': distribuidos,
        'restantes': restantes,
        'percentual': percentual,
        'impeditivos': impeditivos,
        'alertas': alertas,
        'completa': previstos > 0 and restantes == 0 and not any(
            c['codigo'] == 'carga_excedida' for c in conflitos
        ),
    }


def pode_finalizar(aulas, outras, componentes, disponibilidade, turno_plano):
    """(ok, conflitos): finaliza só sem impeditivos, com carga completa e sem excesso."""
    conflitos = avaliar(aulas, outras, componentes, disponibilidade, turno_plano, final=True)
    bloqueios = [c for c in conflitos if c['nivel'] == IMPEDITIVO]
    return (not bloqueios), conflitos


def classificar_destinos(aulas, outras, componentes, disponibilidade, turno_plano,
                         candidato, tempos, dias):
    """Cor de cada célula (dia, tempo) para o componente que está sendo arrastado.

    candidato: aula-modelo {componente, cc, nome, obrigatorio, docente, docente_nome,
               plano, sala, matriz, periodo, turma}.
    tempos: [{'id', 'turno', 'ini', 'fim'}]; dias: [2..7].
    Devolve {"dia-tempo": {'cor': 'verde'|'amarelo'|'vermelho'|'cinza', 'motivos': [...]}}.
    """
    destinos = {}
    existentes = {(a['componente'], a['docente'], a['dia'], a['tempo']) for a in aulas}
    for dia in dias:
        for t in tempos:
            chave = f"{dia}-{t['id']}"
            if (candidato['componente'], candidato['docente'], dia, t['id']) in existentes:
                destinos[chave] = {'cor': 'cinza', 'motivos': ['Este componente já está neste horário.']}
                continue
            cand = dict(candidato, key=CHAVE_CANDIDATO, dia=dia, tempo=t['id'],
                        turno=t['turno'], ini=t['ini'], fim=t['fim'])
            cand.setdefault('sala', '')
            conflitos = avaliar(aulas + [cand], outras, componentes, disponibilidade, turno_plano)
            meus = [c for c in conflitos
                    if CHAVE_CANDIDATO in c['chaves'] and c['codigo'] not in CODIGOS_PREENCHIMENTO]
            motivos = [c['mensagem'] for c in meus]
            if any(c['codigo'] in CODIGOS_INDISPONIVEL for c in meus):
                cor = 'cinza'
            elif any(c['nivel'] == IMPEDITIVO for c in meus):
                cor = 'vermelho'
            elif meus:
                cor = 'amarelo'
            else:
                cor = 'verde'
            destinos[chave] = {'cor': cor, 'motivos': motivos}
    return destinos
