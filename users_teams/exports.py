"""Exports CSV / Excel et rapports PDF du module Users & Organization Teams.

- CSV : séparateur « ; » et BOM UTF-8 pour une ouverture directe dans Excel (FR).
- Excel : openpyxl, en-tête coloré, filtres automatiques, volets figés.
- PDF : reportlab (platypus), A4 paysage pour les listes, portrait pour la fiche.

Les cellules qui commencent par « = + - @ » sont neutralisées (injection de formules).
"""

import csv
import io
from datetime import date, datetime

from django.http import HttpResponse
from django.utils import timezone

NAVY = "1E3A5F"
TEAL = "0F766E"
ORANGE = "E8833A"
FORMATS = ("csv", "xlsx", "pdf")
CONTENT_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


# --- Valeurs ----------------------------------------------------------------

def display(value):
    """Valeur affichable (dates au format français)."""
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime("%d/%m/%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d/%m/%Y")
    return str(value)


def cell_text(value):
    """Valeur sûre pour un tableur : une cellule ne peut pas devenir une formule."""
    text = display(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        text = "'" + text
    return text


def timestamp():
    return timezone.localtime().strftime("%Y%m%d-%H%M")


def attachment(content, fmt, basename):
    response = HttpResponse(content, content_type=CONTENT_TYPES[fmt])
    response["Content-Disposition"] = f'attachment; filename="{basename}-{timestamp()}.{fmt}"'
    return response


# --- CSV ----------------------------------------------------------------------

def build_csv(headers, rows):
    buffer = io.StringIO()
    buffer.write("﻿")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([cell_text(v) for v in row])
    return buffer.getvalue().encode("utf-8")


# --- Excel --------------------------------------------------------------------

def build_xlsx(title, headers, rows, widths=None, subtitle=""):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    last_col = get_column_letter(len(headers))

    ws["A1"] = title
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = subtitle or f"Généré le {timezone.localtime():%d/%m/%Y à %H:%M} — FannFlow"
    ws["A2"].font = Font(italic=True, size=9, color="64748B")
    ws.merge_cells(f"A1:{last_col}1")
    ws.merge_cells(f"A2:{last_col}2")

    header_row = 4
    thin = Side(style="thin", color="CBD5E1")
    for col, label in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col, value=label)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        cell.border = Border(bottom=thin)
    ws.row_dimensions[header_row].height = 22

    zebra = PatternFill("solid", fgColor="F1F5F9")
    count = 0
    for count, row in enumerate(rows, start=1):
        for col, value in enumerate(row, start=1):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                written = value
            else:
                # openpyxl n'interprète comme formule que le texte commençant par « = ».
                written = display(value)
                if written.startswith("="):
                    written = "'" + written
            cell = ws.cell(row=header_row + count, column=col, value=written)
            cell.border = Border(bottom=thin)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if count % 2 == 0:
                cell.fill = zebra

    for col, width in enumerate(widths or [18] * len(headers), start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    ws.auto_filter.ref = f"A{header_row}:{last_col}{header_row + max(count, 1)}"
    ws.cell(row=header_row + count + 2, column=1, value=f"Total : {count} ligne(s)").font = Font(bold=True, color=NAVY)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# --- PDF ----------------------------------------------------------------------

def _pdf_styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=base["Title"], fontSize=17, leading=21, alignment=0,
                                textColor=colors.HexColor("#" + NAVY), spaceAfter=2),
        "sub": ParagraphStyle("s", parent=base["Normal"], fontSize=9, leading=12,
                              textColor=colors.HexColor("#64748B")),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontSize=12, leading=15,
                             textColor=colors.HexColor("#" + NAVY), spaceBefore=10, spaceAfter=6),
        "cell": ParagraphStyle("c", parent=base["Normal"], fontSize=8, leading=10),
        "head": ParagraphStyle("h", parent=base["Normal"], fontSize=8, leading=10,
                               fontName="Helvetica-Bold", textColor=colors.white),
        "body": ParagraphStyle("b", parent=base["Normal"], fontSize=9.5, leading=13),
    }


def _esc(text):
    from xml.sax.saxutils import escape
    return escape(display(text))


def _page_decor(title):
    from reportlab.lib import colors

    def draw(canvas, doc):
        width, height = doc.pagesize
        canvas.saveState()
        canvas.setFillColor(colors.HexColor("#" + NAVY))
        canvas.rect(0, height - 8, width, 8, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor("#" + ORANGE))
        canvas.rect(0, height - 8, width * 0.18, 8, stroke=0, fill=1)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.setFillColor(colors.HexColor("#" + NAVY))
        canvas.drawString(doc.leftMargin, 18, "FannFlow")
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor("#64748B"))
        canvas.drawString(doc.leftMargin + 44, 18, f"· {title}")
        canvas.drawRightString(width - doc.rightMargin, 18, f"Page {doc.page}")
        canvas.restoreState()
    return draw


def data_table(headers, rows, col_widths, styles, empty="Aucune donnée."):
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    if not rows:
        return Paragraph(f"<i>{empty}</i>", styles["body"])
    data = [[Paragraph(_esc(h), styles["head"]) for h in headers]]
    data += [[Paragraph(_esc(v), styles["cell"]) for v in row] for row in rows]
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + NAVY)),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return table


def summary_boxes(items, width, styles):
    """Bandeau d'indicateurs : [(libellé, valeur), ...]."""
    from reportlab.lib import colors
    from reportlab.platypus import Paragraph, Table, TableStyle

    cells = [Paragraph(f'<font size="15" color="#{NAVY}"><b>{_esc(value)}</b></font><br/>'
                       f'<font size="8" color="#64748B">{_esc(label)}</font>', styles["body"])
             for label, value in items]
    table = Table([cells], colWidths=[width / len(items)] * len(items))
    table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#CBD5E1")),
        ("LINEBEFORE", (1, 0), (-1, -1), 0.6, colors.HexColor("#CBD5E1")),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
    ]))
    return table


def build_pdf(title, flowables_factory, landscape_mode=True, subtitle=""):
    """``flowables_factory(styles, frame_width)`` renvoie la liste des éléments du corps."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    styles = _pdf_styles()
    pagesize = landscape(A4) if landscape_mode else A4
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=pagesize, title=title, author="FannFlow",
                            leftMargin=14 * mm, rightMargin=14 * mm, topMargin=16 * mm, bottomMargin=16 * mm)
    frame_width = pagesize[0] - doc.leftMargin - doc.rightMargin
    story = [
        Paragraph(_esc(title), styles["title"]),
        Paragraph(_esc(subtitle) + ("<br/>" if subtitle else "")
                  + f"Généré le {timezone.localtime():%d/%m/%Y à %H:%M}", styles["sub"]),
        Spacer(1, 10),
    ]
    story += flowables_factory(styles, frame_width)
    decor = _page_decor(title)
    doc.build(story, onFirstPage=decor, onLaterPages=decor)
    return buffer.getvalue()


# --- Données du module ----------------------------------------------------------

USER_HEADERS = ["Nom", "Prénom", "Email", "Téléphone", "Rôle", "Rôle métier", "Statut",
                "Créé le", "Dernière connexion", "Affectations"]
USER_WIDTHS = [18, 16, 30, 17, 15, 15, 10, 17, 19, 13]


def user_rows(users):
    from django.db.models import Count

    for u in users.annotate(n_events=Count("event_assignments")):
        yield [u.last_name, u.first_name, u.email, u.phone, u.get_role_display(),
               u.get_business_role_display() if u.business_role else "—", u.get_status_display(),
               u.created_at, u.last_login or "Jamais", u.n_events]


ASSIGNMENT_HEADERS = ["Organisateur", "Email", "Événement", "Début de l'événement", "Lieu",
                      "Permissions", "Tâche", "Avancement", "Statut", "Affecté le", "Affecté par"]
ASSIGNMENT_WIDTHS = [20, 26, 26, 18, 16, 20, 26, 12, 11, 17, 20]


def assignment_rows(assignments):
    for a in assignments:
        yield [a.user.get_full_name(), a.user.email, a.event.title, a.event.start_date, a.event.location,
               a.get_permissions_display(), a.task or "—", a.get_task_status_display() if a.task else "—",
               a.get_status_display(), a.assigned_at, a.assigned_by.get_full_name() if a.assigned_by else "—"]
