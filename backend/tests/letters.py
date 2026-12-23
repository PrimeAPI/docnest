"""Invented business letters as PDFs, with the sender printed the way real ones do it (no real data)."""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

RECIPIENT = ["Erika Musterfrau", "Lindenweg 3", "28195 Bremen"]
COLORS = ["#1f4e79", "#7a2e2e", "#2f6b3c", "#5b3f8c", "#a85a00", "#17616b", "#444444"]


@dataclass
class Sender:
    logo: str  # big, top right
    line: str  # small, above the address window
    footer: str  # company details


def letter(
    sender: Sender, title: str, body: str, day: date, *, rows: list[tuple[str, str]] | None = None
) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    color = COLORS[sum(map(ord, sender.logo)) % len(COLORS)]
    c.setFillColor(color)
    c.setFont("Helvetica-Bold", 26 if len(sender.logo) < 14 else 15)
    c.drawRightString(540, 780, sender.logo)
    c.rect(55, 768, 485, 1.5, stroke=0, fill=1)
    c.setFillColor("#000000")
    c.setFont("Helvetica", 7)
    c.drawString(60, 722, sender.line)
    c.setFont("Helvetica", 11)
    for i, text in enumerate(RECIPIENT):
        c.drawString(60, 702 - i * 14, text)
    c.drawRightString(540, 630, f"Bremen, {day:%d.%m.%Y}")
    c.setFont("Helvetica-Bold", 13)
    c.drawString(60, 590, title)
    c.setFont("Helvetica", 11)
    y = 560
    for paragraph in ["Sehr geehrte Frau Musterfrau,", *body.split("\n")]:
        for text in simpleSplit(paragraph, "Helvetica", 11, 475):
            c.drawString(60, y, text)
            y -= 15
        y -= 8
    for label, value in rows or []:
        c.drawString(60, y, label)
        c.drawRightString(540, y, value)
        y -= 17
    c.drawString(60, y - 12, "Mit freundlichen Grüßen")
    c.setFont("Helvetica", 7)
    for i, text in enumerate(simpleSplit(sender.footer, "Helvetica", 7, 480)):
        c.drawString(60, 60 - i * 9, text)
    c.save()
    return buf.getvalue()
