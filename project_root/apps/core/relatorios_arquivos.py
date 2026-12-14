"""Apresentação do relatório consolidado em planilha e documento paginado."""
from datetime import date
from decimal import Decimal
from io import BytesIO
import re
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    BaseDocTemplate, CondPageBreak, Frame, LongTable, NextPageTemplate, PageBreak, PageTemplate,
    Flowable, Paragraph, Spacer, TableStyle,
)

from apps.horarios.exportacao import AZUL, grade_para_impressao, preencher_aba
from .relatorios import BLOCOS, estilo_situacao_carga


def _turma(plano):
    return plano.turma.identificador if plano.turma_id else (plano.turma_rotulo or 'Turma única')


def _titulo_grade(plano):
    return ' · '.join(filter(None, (plano.matriz.curso.nome if plano.matriz.curso_id else plano.matriz.nome,
                                    plano.periodo, _turma(plano), plano.get_turno_display())))


def paginas_impressao(relatorio):
    tabelas = relatorio.tabelas()
    for grupo in relatorio.unidades:
        if tabelas or not grupo.grades:
            yield {
                'grupo': grupo,
                'tabelas': [(chave, tabela, grupo.linhas[chave]) for chave, tabela in tabelas],
                'sem_grade': 'calendario' in relatorio.blocos and not grupo.grades,
            }
        for plano, dados in grupo.grades:
            yield {'grupo': grupo, 'titulo_grade': _titulo_grade(plano), 'grade': grade_para_impressao(plano, dados)}


def _linha_excel(ws, valores):
    celulas = []
    for valor in valores:
        cell = Cell(ws, value=valor)
        if isinstance(cell.value, str):
            cell.data_type = 's'
        elif isinstance(cell.value, date):
            cell.number_format = 'dd/mm/yyyy'
        elif isinstance(cell.value, (Decimal, float)):
            cell.number_format = '0.00'
        cell.alignment = Alignment(vertical='center', wrap_text=True)
        cell.font = Font(name='Calibri', size=11, color='23374B')
        if ws.max_row >= 4:
            cell.fill = PatternFill('solid', fgColor='F3F7FA' if ws.max_row % 2 else 'FFFFFF')
        celulas.append(cell)
    if ws.max_row >= 4:
        celulas[0].font = Font(name='Calibri', size=11, bold=True, color='11675F')
        celulas[0].fill = PatternFill('solid', fgColor='E7F3F0')
    ws.append(celulas)
    ws.row_dimensions[ws.max_row].height = 30


def _aba(ws, titulo, contexto, colunas, larguras):
    ws.sheet_view.showGridLines = False
    for n, valor in enumerate((titulo, contexto), 1):
        ws.merge_cells(start_row=n, end_row=n, start_column=1, end_column=len(colunas))
        celula = ws.cell(n, 1, valor)
        celula.font = Font(name='Calibri', size=17 if n == 1 else 11, color='FFFFFF' if n == 1 else '536678', bold=n == 1)
        celula.fill = PatternFill('solid', fgColor='153E70' if n == 1 else 'F3F7FA')
        celula.alignment = Alignment(vertical='center', indent=1)
        ws.row_dimensions[n].height = 40 if n == 1 else 30
    ws.append([])
    _linha_excel(ws, colunas)
    for i, (cell, largura) in enumerate(zip(ws[4], larguras), 1):
        cell.fill = PatternFill('solid', fgColor=AZUL)
        cell.font = Font(name='Calibri', bold=True, color='FFFFFF')
        ws.column_dimensions[get_column_letter(i)].width = largura
    ws.row_dimensions[3].height = 12
    ws.row_dimensions[4].height = 34
    ws.freeze_panes = 'B5'
    ws.print_title_rows = '1:4'
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0


def gerar_excel(relatorio):
    wb = Workbook()
    resumo = wb.active
    resumo.title = 'Resumo'
    contexto = (f'Semestre {relatorio.semestre}   ·   Referência {relatorio.referencia:%d/%m/%Y}'
                f'   ·   Emissão {relatorio.emissao:%d/%m/%Y}')
    contagens = {'rat': 'RAT aprovados', 'carga': 'Professores', 'calendario': 'Grades finalizadas', 'pendencias': 'Pendências'}
    colunas = [contagens[b] for b in relatorio.blocos]
    inclui_meta = 'carga' in relatorio.blocos or 'pendencias' in relatorio.blocos
    if inclui_meta:
        colunas.append('Sem meta comprovada')
    _aba(resumo, 'Relatório consolidado das unidades', contexto,
         ['Sigla', 'Unidade', *colunas], [18, 47, *[21 for _ in colunas]])
    for grupo in relatorio.unidades:
        valores = [len(grupo.grades) if b == 'calendario' else len(grupo.linhas[b]) for b in relatorio.blocos]
        if inclui_meta:
            valores.append(grupo.sem_meta)
        _linha_excel(resumo, [grupo.unidade.sigla, grupo.unidade.nome, *valores])
    resumo.auto_filter.ref = f'A4:{get_column_letter(resumo.max_column)}{resumo.max_row}'
    for chave, tabela in relatorio.tabelas():
        ws = wb.create_sheet(tabela.titulo)
        _aba(ws, tabela.titulo, contexto, ('Unidade', *tabela.colunas), (22, *tabela.larguras))
        if chave == 'carga':
            ws.column_dimensions['D'].width = 19
        for grupo in relatorio.unidades:
            for linha in grupo.linhas[chave]:
                _linha_excel(ws, [grupo.unidade.sigla, *linha])
                if chave == 'carga':
                    badge = estilo_situacao_carga(linha[-1])
                    celula = ws.cell(ws.max_row, ws.max_column)
                    celula.font = Font(name='Calibri', size=11, bold=True, color=badge['texto'])
                    celula.fill = PatternFill('solid', fgColor=badge['fundo'])
                    borda = Side(style='thin', color=badge['borda'])
                    celula.border = Border(left=borda, right=borda, top=borda, bottom=borda)
                    celula.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.auto_filter.ref = f'A4:{get_column_letter(ws.max_column)}{ws.max_row}'
    for grupo in relatorio.unidades:
        for plano, dados in grupo.grades:
            titulo = re.sub(r'[\[\]:*?/\\]', '-', f'{grupo.unidade.sigla} {plano.periodo} {_turma(plano)}').strip("' ")[:26]
            ws = wb.create_sheet(titulo)
            preencher_aba(ws, plano, dados)
            ws['A2'] = _titulo_grade(plano)
            ws['A2'].data_type = 's'
            ws['A2'].alignment = Alignment(wrap_text=True, vertical='center')
            ws.merge_cells(start_row=2, end_row=2, start_column=1, end_column=ws.max_column-2)
            ws.row_dimensions[2].height = 35
            ws['A1'].font = Font(name='Calibri', size=16, bold=True, color='153E70')
            ws.row_dimensions[1].height = 34
            ws['A3'] = f'UNIDADE  ·  {grupo.unidade.sigla} — {grupo.unidade.nome}'
            ws['A3'].data_type = 's'
            ws.merge_cells(start_row=3, end_row=3, start_column=1, end_column=ws.max_column)
            ws['A3'].font = Font(name='Calibri', size=12, bold=True, color='11675F')
            ws['A3'].fill = PatternFill('solid', fgColor='E7F3F0')
            ws['A3'].alignment = Alignment(wrap_text=True, vertical='center', indent=1)
            ws['A3'].border = Border(left=Side(style='medium', color='168477'))
            ws.row_dimensions[3].height = 35
            ws.freeze_panes = 'C5'
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str):
                        cell.data_type = 's'
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


TINTA = colors.HexColor('#153E70')
AZUL_PDF = colors.HexColor('#025C9F')
CORPO = ParagraphStyle('célula', fontName='Helvetica', fontSize=9, leading=13, textColor=colors.HexColor('#23374B'))
CABECALHO = ParagraphStyle('coluna', parent=CORPO, fontName='Helvetica-Bold', textColor=colors.white)
TITULO = ParagraphStyle('título', fontName='Helvetica-Bold', fontSize=22, leading=27,
                       textColor=TINTA, spaceAfter=7, keepWithNext=True)
METADADOS = ParagraphStyle('metadados', parent=CORPO, fontSize=9, leading=14,
                          textColor=colors.HexColor('#536678'), spaceAfter=15, keepWithNext=True)
UNIDADE = ParagraphStyle('unidade', fontName='Helvetica-Bold', fontSize=16, leading=21,
                        textColor=colors.HexColor('#11675F'), backColor=colors.HexColor('#E7F3F0'),
                        borderPadding=10, spaceBefore=10, spaceAfter=20, keepWithNext=True)
SECAO = ParagraphStyle('seção', fontName='Helvetica-Bold', fontSize=12, leading=16,
                      textColor=AZUL_PDF, backColor=colors.HexColor('#EDF3F8'),
                      borderPadding=(6, 8, 6, 8), spaceBefore=16, spaceAfter=12, keepWithNext=False)


class DocumentoUnidades(BaseDocTemplate):
    sigla = ''

    def afterFlowable(self, flowable):
        if hasattr(flowable, 'sigla'):
            self.sigla = flowable.sigla


def _titulo_unidade(unidade):
    titulo = Paragraph(f'<font size="8">UNIDADE</font><br/>{_texto(str(unidade))}', UNIDADE)
    titulo.sigla = unidade.sigla
    return titulo


def _texto(valor):
    if valor is None:
        return '—'
    if isinstance(valor, date):
        return valor.strftime('%d/%m/%Y')
    if isinstance(valor, (float, Decimal)):
        return format(Decimal(str(valor)).normalize(), 'f').replace('.', ',')
    return escape(str(valor)).replace('\n', '<br/>')


class BadgeCarga(Flowable):
    def __init__(self, situacao):
        super().__init__()
        self.situacao = str(situacao)
        self.cores = estilo_situacao_carga(situacao)
        estilo = ParagraphStyle('badge', parent=CORPO, fontName='Helvetica-Bold', fontSize=8.5,
                                leading=12, textColor=colors.HexColor('#' + self.cores['texto']))
        self.paragrafo = Paragraph(_texto(situacao), estilo)

    def wrap(self, availWidth, availHeight):
        self.width = min(availWidth, stringWidth(self.situacao, 'Helvetica-Bold', 8.5) + 16)
        _, altura = self.paragrafo.wrap(max(self.width - 16, 1), availHeight)
        self.height = altura + 8
        return self.width, self.height

    def draw(self):
        self.canv.setFillColor(colors.HexColor('#' + self.cores['fundo']))
        self.canv.setStrokeColor(colors.HexColor('#' + self.cores['borda']))
        self.canv.setLineWidth(.5)
        self.canv.roundRect(0, 0, self.width, self.height, 7, fill=1, stroke=1)
        self.paragrafo.drawOn(self.canv, 8, 4)


def _tabela_pdf(colunas, linhas, larguras, largura, *, badge_carga=False):
    valores = [[Paragraph(_texto(c), CABECALHO) for c in colunas]]
    for linha in linhas:
        celulas = [Paragraph(_texto(v), CORPO) for v in linha]
        if badge_carga:
            celulas[-1] = BadgeCarga(linha[-1])
        valores.append(celulas)
    tabela = LongTable(valores, colWidths=[largura * n / sum(larguras) for n in larguras],
                       repeatRows=1, splitInRow=1, hAlign='LEFT')
    tabela.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), AZUL_PDF),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F1F5F9')]),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 8), ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 7), ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ('LINEBELOW', (0, 0), (-1, 0), 1, AZUL_PDF),
        ('LINEBELOW', (0, 1), (-1, -1), .3, colors.HexColor('#DCE5ED')),
    ]))
    return tabela


def gerar_pdf(relatorio):
    buf = BytesIO()
    doc = DocumentoUnidades(buf, title=f'Relatório DESUP • {relatorio.semestre}', author='Harpia DESUP')
    margem = 15 * mm

    def paginar(canvas, documento):
        largura, altura = documento.pageTemplate.pagesize
        canvas.setFont('Helvetica-Bold', 10)
        canvas.setFillColor(AZUL_PDF)
        canvas.drawString(margem, altura - 13*mm, 'HARPIA  /  DESUP')
        canvas.setFont('Helvetica', 9)
        canvas.drawRightString(largura - margem, altura - 13*mm, f'{documento.sigla}   |   {relatorio.semestre}')
        canvas.setLineWidth(0.6)
        canvas.setStrokeColor(colors.HexColor('#C6D8E5'))
        canvas.line(margem, altura-16*mm, largura-margem, altura-16*mm)
        canvas.setFillColor(TINTA)
        canvas.drawString(margem, 10*mm, f'Referência {relatorio.referencia:%d/%m/%Y}   ·   Emissão {relatorio.emissao:%d/%m/%Y}')
        canvas.drawRightString(largura-margem, 10*mm, f'Página {documento.page}')

    tabelas = relatorio.tabelas()
    orientacao_tabelas = 'paisagem' if 'carga' in relatorio.blocos else 'retrato'
    largura_tabelas = (landscape(A4) if orientacao_tabelas == 'paisagem' else A4)[0] - 2*margem
    tamanhos = {'retrato': A4, 'paisagem': landscape(A4)}
    if not tabelas or orientacao_tabelas == 'paisagem':
        tamanhos = {'paisagem': landscape(A4), 'retrato': A4}
    for nome, tamanho in tamanhos.items():
        w, h = tamanho
        frame = Frame(margem, 18*mm, w-2*margem, h-40*mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        doc.addPageTemplates(PageTemplate(id=nome, frames=frame, pagesize=tamanho, onPageEnd=paginar))
    story = []

    def cabecalho(unidade):
        return [
            Paragraph('Relatório das unidades', TITULO),
            Paragraph(f'Semestre <b>{relatorio.semestre}</b> · Referência {relatorio.referencia:%d/%m/%Y}'
                      f' · Emissão {relatorio.emissao:%d/%m/%Y}', METADADOS),
            _titulo_unidade(unidade),
        ]

    def nova_pagina(orientacao):
        if story:
            story.extend([NextPageTemplate(orientacao), PageBreak()])

    for grupo in relatorio.unidades:
        if tabelas:
            nova_pagina(orientacao_tabelas)
            story.extend(cabecalho(grupo.unidade))
            for chave, tabela in tabelas:
                linhas = grupo.linhas[chave]
                story.extend([CondPageBreak(100 if linhas else 60), Paragraph(tabela.titulo, SECAO)])
                if chave == 'carga' and grupo.sem_meta:
                    story.append(Paragraph(f'{grupo.sem_meta} docente(s) com meta do período indisponível.', CORPO))
                if linhas:
                    story.append(_tabela_pdf(tabela.colunas, linhas, tabela.larguras, largura_tabelas,
                                            badge_carga=chave == 'carga'))
                else:
                    story.append(Paragraph(tabela.vazio, CORPO))
        if 'calendario' in relatorio.blocos:
            if not grupo.grades:
                if not tabelas:
                    nova_pagina('paisagem')
                    story.extend(cabecalho(grupo.unidade))
                story.extend([CondPageBreak(80), Paragraph(BLOCOS['calendario'][0], SECAO),
                              Paragraph('Nenhuma grade finalizada no semestre.', CORPO)])
            for plano, dados in grupo.grades:
                nova_pagina('paisagem')
                story.extend([*cabecalho(grupo.unidade), Paragraph(_texto(_titulo_grade(plano)), SECAO), Spacer(1, 4)])
                grade = grade_para_impressao(plano, dados)
                colunas = ['Horário', *[nome_dia for _, nome_dia in grade['dias']]]
                linhas = []
                for linha in grade['linhas']:
                    tempo = linha['tempo']
                    celulas = [f'{tempo.inicio:%H:%M} – {tempo.fim:%H:%M}']
                    for aulas in linha['celulas']:
                        celulas.append('\n\n'.join('\n'.join(filter(None, (a['componente'], a['docente'], a['sala']))) for a in aulas))
                    linhas.append(celulas)
                story.append(_tabela_pdf(colunas, linhas, [14, *[20 for _ in grade['dias']]], landscape(A4)[0]-2*margem))
    doc.build(story)
    return buf.getvalue()
