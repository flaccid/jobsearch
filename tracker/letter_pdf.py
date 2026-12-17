"""Render the saved plain-text letter without interpreting markup."""
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate


pdfmetrics.registerFont(TTFont("Vera", "Vera.ttf"))


def letter_pdf(text):
    stream = BytesIO()
    margin = 23 * mm
    document = SimpleDocTemplate(stream, pagesize=A4, title="Cover letter",
                                 leftMargin=margin, rightMargin=margin,
                                 topMargin=margin, bottomMargin=margin)
    style = ParagraphStyle("Letter", fontName="Vera", fontSize=11, leading=16,
                           spaceAfter=12, allowWidows=False, allowOrphans=False)
    paragraphs = text.strip().replace("\r\n", "\n").replace("\r", "\n").split("\n\n")
    document.build([Paragraph(escape(p.strip()).replace("\n", "<br/>"), style)
                    for p in paragraphs if p.strip()])
    return stream.getvalue()
