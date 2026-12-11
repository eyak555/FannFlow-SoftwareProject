import csv
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO, StringIO

from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas


ENTITY_EXPORTS = {
    "sponsors": {
        "title": "Sponsors",
        "filename": "sponsors_export",
        "headers": (
            "Entreprise",
            "Secteur",
            "E-mail",
            "Téléphone",
            "Adresse",
            "Public cible",
        ),
        "widths": (1.3, 0.9, 1.2, 0.9, 1.3, 1.2),
    },
    "sponsorship-packages": {
        "title": "Forfaits de sponsoring",
        "filename": "sponsorship_packages_export",
        "headers": ("Forfait", "Description", "Prix standard (DT)", "Avantages"),
        "widths": (0.9, 1.8, 0.8, 1.4),
    },
    "partnerships": {
        "title": "Partenariats",
        "filename": "partnerships_export",
        "headers": (
            "Sponsor",
            "Événement",
            "Forfait",
            "Montant négocié (DT)",
            "Début",
            "Fin",
            "Statut",
        ),
        "widths": (1.2, 1.4, 0.8, 1.0, 0.7, 0.7, 0.8),
    },
    "expenses": {
        "title": "Dépenses",
        "filename": "expenses_export",
        "headers": ("Événement", "Catégorie", "Montant (DT)", "Date", "Description"),
        "widths": (1.2, 1.0, 0.8, 0.8, 2.0),
    },
    "budgets": {
        "title": "Budgets",
        "filename": "budgets_export",
        "headers": ("Événement", "Budget prévisionnel (DT)", "Créé le"),
        "widths": (1.8, 1.1, 0.8),
    },
}


def _money(value):
    return f"{value:.2f}" if isinstance(value, Decimal) else f"{Decimal(value):.2f}"


def _date(value):
    if isinstance(value, datetime):
        value = timezone.localtime(value).date()
    return value.strftime("%d/%m/%Y") if isinstance(value, date) else ""


def _entity_rows(entity, queryset):
    if entity == "sponsors":
        return (
            (
                item.company_name,
                item.industry,
                item.email,
                item.phone,
                item.address,
                item.target_audience,
            )
            for item in queryset.iterator(chunk_size=200)
        )
    if entity == "sponsorship-packages":
        return (
            (
                item.get_package_name_display(),
                item.description,
                _money(item.price),
                ", ".join(item.benefits),
            )
            for item in queryset.iterator(chunk_size=200)
        )
    if entity == "partnerships":
        return (
            (
                item.sponsor.company_name,
                item.event.title,
                item.package.get_package_name_display(),
                _money(item.amount),
                _date(item.start_date),
                _date(item.end_date),
                item.get_status_display(),
            )
            for item in queryset.iterator(chunk_size=200)
        )
    if entity == "expenses":
        return (
            (
                item.event.title,
                item.get_category_display(),
                _money(item.amount),
                _date(item.date),
                item.description,
            )
            for item in queryset.iterator(chunk_size=200)
        )
    return (
        (
            item.event.title,
            _money(item.planned_amount),
            _date(item.created_at),
        )
        for item in queryset.iterator(chunk_size=200)
    )


def _csv_content(entity, queryset):
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(ENTITY_EXPORTS[entity]["headers"])
    yield ("\ufeff" + output.getvalue()).encode("utf-8")
    for row in _entity_rows(entity, queryset):
        output.seek(0)
        output.truncate(0)
        writer.writerow(
            [
                f"'{value}"
                if isinstance(value, str)
                and value.lstrip().startswith(("=", "+", "-", "@"))
                else value
                for value in row
            ]
        )
        yield output.getvalue().encode("utf-8")


def _pdf_export(entity, queryset):
    config = ENTITY_EXPORTS[entity]
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=landscape(A4), pageCompression=0)
    page_width, page_height = landscape(A4)
    margin = 28
    table_width = page_width - 2 * margin
    weights = config["widths"]
    total_weight = sum(weights)
    column_widths = [table_width * weight / total_weight for weight in weights]
    page_number = 1
    generated_at = timezone.localtime().strftime("%d/%m/%Y %H:%M")
    bottom = 38
    line_height = 9

    def draw_page_heading():
        pdf.setFillColor(colors.HexColor("#18324B"))
        pdf.rect(0, page_height - 58, page_width, 58, fill=1, stroke=0)
        pdf.setFillColor(colors.white)
        pdf.setFont("Helvetica-Bold", 17)
        pdf.drawString(margin, page_height - 27, config["title"])
        pdf.setFont("Helvetica", 8)
        pdf.drawRightString(
            page_width - margin,
            page_height - 27,
            f"Généré le {generated_at}",
        )
        pdf.setFillColor(colors.HexColor("#213547"))
        pdf.setFont("Helvetica", 8)
        pdf.drawString(margin, page_height - 74, "FannFlow · Sponsors & Finance")

    def draw_table_header(y):
        height = 25
        x = margin
        pdf.setFillColor(colors.HexColor("#0F766E"))
        pdf.rect(margin, y - height, table_width, height, fill=1, stroke=0)
        for header, width in zip(config["headers"], column_widths):
            pdf.setFillColor(colors.white)
            pdf.setFont("Helvetica-Bold", 7.5)
            for index, line in enumerate(
                simpleSplit(header, "Helvetica-Bold", 7.5, width - 10)[:2]
            ):
                pdf.drawString(x + 5, y - 11 - index * 9, line)
            x += width
        return y - height

    def draw_footer():
        pdf.setStrokeColor(colors.HexColor("#CBD5E1"))
        pdf.line(margin, 28, page_width - margin, 28)
        pdf.setFillColor(colors.HexColor("#52616B"))
        pdf.setFont("Helvetica", 8)
        pdf.drawRightString(page_width - margin, 16, f"Page {page_number}")

    def next_page():
        nonlocal page_number
        draw_footer()
        pdf.showPage()
        page_number += 1
        draw_page_heading()
        return draw_table_header(page_height - 84)

    draw_page_heading()
    y = draw_table_header(page_height - 84)
    row_index = 0
    for row in _entity_rows(entity, queryset):
        cell_lines = [
            simpleSplit(str(value or "—"), "Helvetica", 7, width - 10) or ["—"]
            for value, width in zip(row, column_widths)
        ]
        line_count = max(len(lines) for lines in cell_lines)
        offset = 0
        while offset < line_count:
            available_lines = int((y - bottom - 8) // line_height)
            if available_lines <= 0:
                y = next_page()
                continue
            count = min(available_lines, line_count - offset)
            height = count * line_height + 8
            x = margin
            background = (
                colors.white
                if row_index % 2 == 0
                else colors.HexColor("#F1F5F9")
            )
            pdf.setFillColor(background)
            pdf.rect(margin, y - height, table_width, height, fill=1, stroke=0)
            pdf.setStrokeColor(colors.HexColor("#CBD5E1"))
            pdf.rect(margin, y - height, table_width, height, fill=0, stroke=1)
            for column_index, (lines, width) in enumerate(
                zip(cell_lines, column_widths)
            ):
                pdf.setStrokeColor(colors.HexColor("#CBD5E1"))
                if column_index:
                    pdf.line(x, y, x, y - height)
                pdf.setFillColor(colors.HexColor("#213547"))
                pdf.setFont("Helvetica", 7)
                for line_index, line in enumerate(
                    lines[offset : offset + count]
                ):
                    pdf.drawString(
                        x + 5,
                        y - 13 - line_index * line_height,
                        line,
                    )
                x += width
            y -= height
            offset += count
            if offset < line_count:
                y = next_page()
        row_index += 1
    draw_footer()
    pdf.save()
    return output.getvalue()


def build_entity_export(entity, queryset, export_format):
    config = ENTITY_EXPORTS[entity]
    filename = f'{config["filename"]}.{export_format}'
    if export_format == "csv":
        response = StreamingHttpResponse(
            _csv_content(entity, queryset),
            content_type="text/csv; charset=utf-8",
        )
    else:
        response = HttpResponse(_pdf_export(entity, queryset), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
