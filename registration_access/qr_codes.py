import base64
from io import BytesIO

import qrcode
from qrcode.image.svg import SvgPathImage


def _create_qr_code(value):
    code = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )
    code.add_data(value)
    code.make(fit=True)
    return code


def qr_code_data_uri(value):
    image = _create_qr_code(value).make_image(image_factory=SvgPathImage)
    output = BytesIO()
    image.save(output)
    encoded_svg = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded_svg}"


def qr_code_png(value):
    image = _create_qr_code(value).make_image()
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
