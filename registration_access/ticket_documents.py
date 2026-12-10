import io

from django.http import HttpResponse
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from events_program.models import Event

from .qr_codes import qr_code_png


def build_ticket_pdf(ticket):
    event = Event.objects.filter(pk=ticket.registration.event_id).first()
    event_title = event.title if event else f"Événement {ticket.registration.event_id}"
    participant_name = (
        ticket.registration.user.get_full_name()
        or ticket.registration.user.email
    )

    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4)
    page_width, page_height = A4
    pdf.setTitle(f"Billet {ticket.code}")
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

    qr_image = ImageReader(io.BytesIO(qr_code_png(ticket.code)))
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
        "Présentez ce code QR à l’entrée de l’événement.",
    )
    pdf.save()
    return output.getvalue()


def ticket_pdf_response(ticket):
    response = HttpResponse(
        build_ticket_pdf(ticket),
        content_type="application/pdf",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="billet-{ticket.code}.pdf"'
    )
    return response
