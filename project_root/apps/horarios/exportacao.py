"""Exportação da grade no formato tradicional: tempos nas linhas, dias nas colunas,
docente em cima e componente embaixo de cada tempo (como a planilha usada hoje)."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import services
from .models import TURNOS

AZUL = '025C9F'
AZUL_CLARO = 'DCE6F2'
AZUL_MEDIO = 'A9C7E4'
_FINA = Side(style='thin', color='808080')
BORDA = Border(left=_FINA, right=_FINA, top=_FINA, bottom=_FINA)


def _nome_aba(plano, usados):
    base = f'{plano.periodo} {plano.turma_rotulo}'.strip() or 'Grade'
    for ch in '[]:*?/\\':
        base = base.replace(ch, '-')
    base = base[:28]
    nome, n = base, 2
    while nome in usados:
        nome = f'{base[:25]} {n}'
        n += 1
    usados.add(nome)
    return nome


def _linha_celula(celulas, chave, indice):
    itens = celulas.get(chave, [])
    return ' / '.join(i[indice] for i in itens if i[indice])


def preencher_aba(ws, plano, dados=None):
    tempos, celulas = dados if dados is not None else services.dados_grade_salva(plano)
    dias = services.DIAS_VALIDOS
    # sábado só aparece se tiver aula (como a grade impressa costuma ser seg–sex)
    usados = {dia for (dia, _t) in celulas}
    dias = [d for d in dias if d != 7 or 7 in usados]
    turno_nome = dict(TURNOS).get(plano.turno, '')
    ult_col = 2 + len(dias)

    titulo = f'ALOCAÇÃO DE TURMAS {plano.ano_semestre}'
    ws.cell(row=1, column=1, value=titulo)
    ws.cell(row=1, column=1).font = Font(bold=True, size=13)
    sub = f'{plano.matriz.nome} — {plano.periodo}'
    if plano.turma_rotulo:
        sub += f' — Turma {plano.turma_rotulo}'
    ws.cell(row=2, column=1, value=sub).font = Font(bold=True)
    ws.cell(row=2, column=ult_col, value=f'{plano.unidade.sigla}').alignment = Alignment(horizontal='right')

    cab = 4
    cabecalhos = ['Tempo', 'Horário'] + [services.NOMES_DIAS[d][0] for d in dias]
    for i, texto in enumerate(cabecalhos, start=1):
        c = ws.cell(row=cab, column=i, value=texto)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor=AZUL)
        c.alignment = Alignment(horizontal='center', vertical='center')
        c.border = BORDA

    linha = cab + 1
    for tempo in tempos:
        ws.merge_cells(start_row=linha, start_column=1, end_row=linha + 1, end_column=1)
        ws.merge_cells(start_row=linha, start_column=2, end_row=linha + 1, end_column=2)
        a = ws.cell(row=linha, column=1, value=tempo.numero)
        a.font = Font(bold=True)
        b = ws.cell(row=linha, column=2, value=f'{tempo.inicio:%H:%M} - {tempo.fim:%H:%M}')
        b.font = Font(bold=True, color='C00000')
        for c in (a, b):
            c.alignment = Alignment(horizontal='center', vertical='center')
        preenchimento = PatternFill('solid', fgColor=AZUL_CLARO if tempo.numero % 2 else AZUL_MEDIO)
        for k, dia in enumerate(dias, start=3):
            chave = (dia, tempo.pk)
            docente = ws.cell(row=linha, column=k, value=_linha_celula(celulas, chave, 1))
            componente = ws.cell(row=linha + 1, column=k, value=_linha_celula(celulas, chave, 0))
            for c in (docente, componente):
                c.alignment = Alignment(horizontal='left', vertical='center', wrap_text=True)
                c.fill = preenchimento
            # sala, quando existir, vai ao lado do componente
            sala = _linha_celula(celulas, chave, 2)
            if sala:
                componente.value = f'{componente.value} ({sala})'
            docente.data_type = componente.data_type = 's'
        for r in (linha, linha + 1):
            for col in range(1, ult_col + 1):
                ws.cell(row=r, column=col).border = BORDA
        linha += 2

    # bloco "Turno" à direita, na vertical
    if tempos:
        col_turno = ult_col + 1
        ws.merge_cells(start_row=cab + 1, start_column=col_turno, end_row=linha - 1, end_column=col_turno)
        t = ws.cell(row=cab + 1, column=col_turno, value=f'Turno: {turno_nome}')
        t.alignment = Alignment(horizontal='center', vertical='center', text_rotation=90)
        t.font = Font(bold=True, size=14)
        t.fill = PatternFill('solid', fgColor=AZUL_MEDIO)
        for r in range(cab + 1, linha):
            ws.cell(row=r, column=col_turno).border = BORDA

    ws.column_dimensions['A'].width = 8
    ws.column_dimensions['B'].width = 14
    for k in range(3, ult_col + 1):
        ws.column_dimensions[get_column_letter(k)].width = 26
    ws.column_dimensions[get_column_letter(ult_col + 1)].width = 8
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def gerar_xlsx(planos):
    wb = Workbook()
    wb.remove(wb.active)
    usados = set()
    for plano in planos:
        preencher_aba(wb.create_sheet(_nome_aba(plano, usados)), plano)
    if not wb.sheetnames:
        wb.create_sheet('Sem grades')
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def grade_para_impressao(plano, dados=None):
    """Estrutura simples para o template de impressão."""
    tempos, celulas = dados if dados is not None else services.dados_grade_salva(plano)
    dias = [d for d in services.DIAS_VALIDOS if d != 7 or any(k[0] == 7 for k in celulas)]
    linhas = []
    for tempo in tempos:
        linhas.append({
            'tempo': tempo,
            'celulas': [
                [{'componente': c, 'docente': d, 'sala': s} for (c, d, s) in celulas.get((dia, tempo.pk), [])]
                for dia in dias
            ],
        })
    return {
        'plano': plano, 'dias': [(d, services.NOMES_DIAS[d][0]) for d in dias], 'linhas': linhas,
        'turno_nome': dict(TURNOS).get(plano.turno, ''),
    }
