"""A selectable, embedded-font ticket rendered from the owner's saved booking."""
from datetime import datetime
from decimal import Decimal
import re
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from backend.product_rules import PRODUCTS


pdfmetrics.registerFont(TTFont("TravelSans", str(Path(__file__).with_name("fonts") / "DejaVuSans.ttf")))


def ticket_pdf(trip):
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=22*mm, leftMargin=22*mm, rightMargin=22*mm,
                            title="Учебный билет · СпасибоТревел", author="СпасибоТревел")
    story = []
    def line(value, size=12, color="#18372e"):
        style = ParagraphStyle("ticket", fontName="TravelSans", fontSize=size, leading=size*1.45,
                               textColor=colors.HexColor(color), alignment=TA_LEFT, splitLongWords=1)
        story.extend([Paragraph(escape(str(value)), style), Spacer(1, 2.5*mm)])
    def money(value):
        return f"{Decimal(str(value)):,.2f}".replace(",", " ").replace(".", ",") + " ₽"
    def when(value):
        if not value:
            return "не указано"
        try:
            dt = datetime.fromisoformat(value)
            return dt.strftime("%d.%m.%Y %H:%M") + (" UTC" + dt.strftime("%z") if dt.utcoffset() is not None else "")
        except ValueError:
            return value
    line("СпасибоТревел", 18, "#087b52")
    line("Учебный билет", 27)
    line(f"{trip['origin']} — {trip['destination']}", 18)
    number = re.sub(r"^([A-ZА-ЯЁ0-9]{2})(\d{1,5}[A-ZА-ЯЁ]?)$", r"\1 \2", trip["flight_number"] or "не указан")
    line("Рейс: " + number)
    line("Перевозчик: " + (trip["carrier"] or "не указан"))
    line("Вылет: " + when(trip["departure_at"]) + " · " + (trip["origin_airport"] or trip["origin"]))
    line("Прилёт: " + when(trip["arrival_at"]) + " · " + (trip["destination_airport"] or trip["destination"]))
    if trip.get("itinerary"):
        line("Маршрут с пересадкой", 14)
        for i, leg in enumerate(trip["itinerary"]["legs"]):
            line(f"{leg['number']}: {leg['origin_airport']} ({when(leg['departure'])}) → {leg['destination_airport']} ({when(leg['arrival'])})")
            if i < len(trip["itinerary"]["layovers_minutes"]):
                line(f"Пересадка: {trip['itinerary']['layovers_minutes'][i]} мин")
    if not trip["departure_at"]:
        line("Дата вылета: " + trip["departure_date"])
    n = trip["passenger_count"] or 1
    line(f"Пассажиров: {n} · Класс: {trip['flight_class'] or 'Эконом'}")
    product = PRODUCTS.get(trip["product_id"], {})
    price = trip["price_rub"] or 0
    line("Страховка: " + (product.get("name") or {"basic":"Базовый учебный тариф","extended":"Расширенный учебный тариф"}.get(trip["plan_id"], "без страховки")) + " · " + money(price))
    if trip["ticket_price_estimate_rub"]:
        total = Decimal(str(trip["ticket_price_estimate_rub"])) * n
        line("Билеты · ориентир: " + money(total))
        line("Итого · ориентир: " + money(total + Decimal(str(price))))
    else:
        line("Ориентир цены билетов не рассчитан.")
    line("Демо-документ. Билет не оплачен и не действителен для посадки.", 11, "#087b52")
    doc.build(story)
    return buffer.getvalue()
