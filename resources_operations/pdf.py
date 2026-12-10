from io import BytesIO
from xml.sax.saxutils import escape

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


def inventory_pdf(rows, generated_at):
    headers = ("Ressource", "Type / Emplacement", "État", "En stock", "Stock libre", "Seuil bas",
               "Coût unitaire", "Unités utilisées", "Risque à 4 semaines")
    data = []
    for row in rows:
        resource = row["resource"]
        risk = f'{row["shortage"]} unité(s) manquante(s)' if row["shortage"] else "Aucune rupture détectée"
        data.append((
            resource.name, f"{resource.type} / {resource.location}", resource.get_status_display(), resource.quantity,
            f'{row["free"]} · Stock bas' if row["low"] else row["free"],
            resource.low_stock_threshold, f"{resource.unit_cost:.2f}", row["used"], risk,
        ))
    return table_pdf(
        "Inventaire des ressources", headers, data, [130, 149, 88, 54, 63, 48, 66, 66, 100], generated_at,
    )


def display_time(moment):
    return timezone.localtime(moment).strftime("%d/%m/%Y à %H:%M")


def entity_pdf(entity, objects, generated_at):
    if entity["slug"] == "venues":
        headers = ("Lieu", "Type", "Adresse", "Capacité", "Accessibilité PMR")
        widths = [175, 120, 245, 85, 135]
        rows = (
            (venue.name, venue.type, venue.address, venue.capacity, "Oui" if venue.accessibility else "Non")
            for venue in objects
        )
    elif entity["slug"] == "resources":
        headers = ("Ressource", "Type", "Emplacement", "État", "Stock", "Coût unitaire")
        widths = [160, 120, 185, 110, 65, 120]
        rows = (
            (resource.name, resource.type, resource.location, resource.get_status_display(),
             resource.quantity, f"{resource.unit_cost:.2f}")
            for resource in objects
        )
    else:
        headers = ("Ressource", "Événement", "Quantité allouée", "Quantité utilisée", "Début", "Fin")
        widths = [140, 190, 90, 90, 125, 125]
        rows = (
            (allocation.resource.name,
             f"{allocation.program_event or 'Référence historique'} · #{allocation.event_id}", allocation.quantity,
             allocation.used_quantity if allocation.used_quantity is not None else "—",
             display_time(allocation.start_time), display_time(allocation.end_time))
            for allocation in objects
        )
    return table_pdf(entity["plural"], headers, rows, widths, generated_at)


def table_pdf(title, headers, rows, widths, generated_at):
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    cell_style = styles["BodyText"].clone("ReportCell", fontSize=9, leading=12)
    header_style = cell_style.clone("ReportHeader", fontName="Helvetica-Bold", textColor=colors.white)

    table_rows = [[Paragraph(escape(header), header_style) for header in headers]]
    table_rows.extend([Paragraph(escape(str(value)), cell_style) for value in row] for row in rows)
    empty = len(table_rows) == 1
    if empty:
        table_rows.append([Paragraph("Aucun résultat.", cell_style)] + [""] * (len(headers) - 1))

    table = LongTable(table_rows, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#294D62")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#EDF2F5")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    if empty:
        table.setStyle(TableStyle([("SPAN", (0, 1), (-1, 1))]))

    document = SimpleDocTemplate(
        buffer, title=f"{title} · FannFlow", author="FannFlow", pagesize=landscape(A4),
        leftMargin=27, rightMargin=27, topMargin=32, bottomMargin=35,
    )
    document.build([
        Paragraph(escape(title), styles["Title"]),
        Paragraph(f"FannFlow · Export du {display_time(generated_at)}", styles["BodyText"]),
        Spacer(1, 8),
        table,
    ])
    buffer.seek(0)
    return buffer
