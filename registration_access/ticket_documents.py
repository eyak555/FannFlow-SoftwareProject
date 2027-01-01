import io

from django.http import HttpResponse
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from events_program.models import Event

from .live_tickets import create_pdf_token
from .qr_codes import qr_code_png


def build_ticket_pdf(*tickets):
    """Un PDF avec une page par billet."""
    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4)
    pdf.setTitle(
        f"Billet {tickets[0].code}" if len(tickets) == 1 else f"{len(tickets)} billets FannFlow"
    )
    for ticket in tickets:
        _draw_ticket(pdf, ticket)
        pdf.showPage()
    pdf.save()
    return output.getvalue()


def _draw_ticket(pdf, ticket):
    event = Event.objects.filter(pk=ticket.registration.event_id).first()
    event_title = event.title if event else f"Événement {ticket.registration.event_id}"
    participant_name = ticket.registration.participant_name
    page_width, page_height = A4
    pdf.setFillColor(colors.HexColor("#1E3A5F"))
    pdf.rect(0, page_height - 120, page_width, 120, fill=1, stroke=0)
    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 23)
    pdf.drawString(48, page_height - 55, "FannFlow")
    pdf.setFont("Helvetica", 13)
    pdf.drawString(48, page_height - 82, "Billet électronique")
    pdf.setFont("Helvetica-Bold", 19)
    pdf.setFillColor(colors.HexColor("#1E3A5F"))
    pdf.drawString(48, page_height - 170, event_title)
    pdf.setFont("Helvetica", 11)
    pdf.setFillColor(colors.HexColor("#52616B"))
    pdf.drawString(48, page_height - 205, "Participant")
    pdf.setFont("Helvetica-Bold", 15)
    pdf.setFillColor(colors.HexColor("#1E3A5F"))
    pdf.drawString(48, page_height - 228, participant_name)
    pdf.setFont("Helvetica", 11)
    pdf.setFillColor(colors.HexColor("#52616B"))
    pdf.drawString(48, page_height - 263, "Code du billet")
    pdf.setFont("Helvetica-Bold", 17)
    pdf.setFillColor(colors.HexColor("#1E3A5F"))
    pdf.drawString(48, page_height - 288, ticket.code)
    pdf.setFont("Helvetica", 11)
    pdf.drawString(48, page_height - 318, ticket.get_category_display())
    if event:
        pdf.drawString(48, page_height - 340, event.location)
        starts_at = timezone.localtime(event.start_date)
        pdf.drawString(48, page_height - 362, f"{starts_at:%d/%m/%Y à %H:%M}")

    qr_image = ImageReader(io.BytesIO(qr_code_png(create_pdf_token(ticket))))
    qr_size = 150
    pdf.drawImage(
        qr_image,
        (page_width - qr_size) / 2,
        page_height - 535,
        width=qr_size,
        height=qr_size,
    )
    pdf.setFont("Helvetica", 10)
    pdf.setFillColor(colors.HexColor("#52616B"))
    pdf.drawCentredString(
        page_width / 2,
        page_height - 555,
        "Présentez ce billet avec une pièce d’identité au même nom. Aucune connexion n’est nécessaire.",
    )
    pdf.drawCentredString(
        page_width / 2,
        page_height - 572,
        "Billet nominatif : l’équipe vérifie votre identité à l’entrée.",
    )


def ticket_pdf_response(*tickets):
    response = HttpResponse(
        build_ticket_pdf(*tickets),
        content_type="application/pdf",
    )
    name = f"billet-{tickets[0].code}" if len(tickets) == 1 else "billets-groupe"
    response["Content-Disposition"] = f'attachment; filename="{name}.pdf"'
    return response
