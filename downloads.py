"""The Download Data tab: a PDF, and a new Google Sheet, for the chosen categories."""
import base64
from html import escape
from io import BytesIO
import os
from pathlib import Path
import re

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table
import requests

import config as c
import orders

# Hind has English and Hindi letters. Shaping joins the Hindi ones correctly.
for font in ("Hind-Regular", "Hind-SemiBold"):
    pdfmetrics.registerFont(TTFont(font, str(c.ROOT / "fonts" / f"{font}.ttf"), shapable=True))
SMALL = ParagraphStyle("small", fontName="Hind-Regular", fontSize=8, leading=10.5)
BOLD = ParagraphStyle("bold", SMALL, fontName="Hind-SemiBold")
HEAD = ParagraphStyle("head", BOLD, textColor=colors.white)
TITLE = ParagraphStyle("title", BOLD, fontSize=17, leading=23)
GROUP = ParagraphStyle("group", BOLD, fontSize=12.5, leading=18, spaceAfter=5)
HINDI = re.compile(r"[\u0900-\u097F]")
WIDTHS = [10 * mm, 62 * mm, 45 * mm, 33 * mm, 77 * mm, 24 * mm, 22 * mm]

GOOGLE_FILE = Path.home() / ".indore_google_script"  # outside the project, like the Apify token
GOOGLE_URL = re.compile(r"https://script\.google\.com/(a/)?macros/([\w.-]+/)?s/[\w-]+/exec")
GOOGLE_SCRIPT = """function doGet() {
  return ContentService.createTextOutput('ready');
}

function doPost(e) {
  const sent = JSON.parse(e.postData.contents);
  const excel = Utilities.newBlob(Utilities.base64Decode(sent.file), MimeType.MICROSOFT_EXCEL, sent.title);
  const sheet = Drive.Files.create({ name: sent.title, mimeType: MimeType.GOOGLE_SHEETS }, excel);
  return ContentService.createTextOutput(
    JSON.stringify({ url: 'https://docs.google.com/spreadsheets/d/' + sheet.id + '/edit' }));
}
"""


class GoogleError(ValueError):
    """Google could not make the sheet. The message is written for Om."""


def title(types):
    return "All categories" if set(types) == set(c.PLACE_TYPES) else " + ".join(types)


def _cell(value, style=SMALL):
    value = "" if pd.isna(value) else str(value)
    if HINDI.search(value):
        style = ParagraphStyle("hindi", style, shaping=1)
    return Paragraph(escape(value), style)


def build_pdf(df, today):
    """One section per category. df needs the shop columns plus visit_status and next_date."""
    kinds = [t for t in c.PLACE_TYPES if (df["type"] == t).any()]
    story = [Paragraph(escape(f"Indore shops: {title(kinds)}"), TITLE),
             Paragraph(f"{len(df):,} shops, {today.day} {today:%b %Y}. * means check the phone number first.", SMALL),
             Spacer(1, 5 * mm)]
    for n, kind in enumerate(kinds):
        part = df[df["type"] == kind].sort_values(["area", "name"])
        if n:
            story.append(PageBreak())
        story.append(Paragraph(f'<font color="{c.PLACE_COLORS[kind]}">{escape(kind)}</font> ({len(part):,})', GROUP))
        rows = [[Paragraph(h, HEAD) for h in ("No.", "Shop", "Area", "Phone", "Address", "Status", "Follow-up")]]
        for i, r in enumerate(part.to_dict("records"), start=1):
            phone = "" if pd.isna(r["phone"]) else r["phone"] + (" *" if "check first" in str(r["phone_from"]) else "")
            follow = "" if pd.isna(r["next_date"]) else f"{r['next_date']:%d/%m/%Y}"
            rows.append([str(i), _cell(r["name"], BOLD), _cell(r["area"]), phone, _cell(r["address"]),
                         r["visit_status"], follow])
        table = LongTable(rows, colWidths=WIDTHS, repeatRows=1)
        table.setStyle([("FONT", (0, 0), (-1, -1), "Hind-Regular", 8, 10.5), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
                        ("LINEBELOW", (0, 1), (-1, -1), .4, colors.HexColor("#E5E7EB")),
                        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)])
        story.append(table)

    def page_number(canvas, doc):
        canvas.setFont("Hind-Regular", 8)
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 7 * mm, f"Page {doc.page}")

    out = BytesIO()
    SimpleDocTemplate(out, pagesize=landscape(A4), title=f"Indore shops: {title(kinds)}", leftMargin=12 * mm,
                      rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=14 * mm
                      ).build(story, onFirstPage=page_number, onLaterPages=page_number)
    return out.getvalue()


NAVY, LINE, PALE = colors.HexColor("#101B3B"), colors.HexColor("#DDE4F2"), colors.HexColor("#EAF0FD")
GREEN, RED, PINK = colors.HexColor("#0B7A33"), colors.HexColor("#C81E1E"), colors.HexColor("#FDE8E8")
RIGHT = ParagraphStyle("right", SMALL, alignment=2)
RIGHT_BOLD = ParagraphStyle("right_bold", BOLD, alignment=2)
SHORT = ParagraphStyle("short", RIGHT_BOLD, textColor=RED)


def build_invoice(order):
    """One order as an A4 page, with the same facts as the invoice on the screen."""
    def lines(style, *values):
        return [_cell(v, style) for v in values if v]

    b, width = c.BUSINESS, A4[0] - 30 * mm
    logo = Image(str(c.ROOT / "static" / "icon-192.png"), 15 * mm, 15 * mm)
    business = [_cell(b["name"], GROUP), *lines(SMALL, b["address"], b["phone"], b["email"], b["gstin"] and f"GSTIN {b['gstin']}")]
    about = [_cell(f"Order #{order['number']}", RIGHT_BOLD), *lines(
        RIGHT, orders.when(order["created_at"]), f"Status: {order['status']}",
        f"Payment: {order['payment_status']}" + (f", {order['payment_method']}" if order["payment_method"] else ""))]
    top = Table([[logo, business, about]], colWidths=[19 * mm, width - 84 * mm, 65 * mm])
    top.setStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)])
    place = ", ".join(filter(None, [order["city"], order["state"]])) + (f" - {order['pin']}" if order["pin"] else "")
    party = Table([[[_cell("Party details", BOLD), *lines(BOLD, order["customer"]), *lines(
        SMALL, order["address"], place, order["phone"], order["email"], order["gstin"] and f"GSTIN {order['gstin']}")]]], colWidths=[width])
    party.setStyle([("BACKGROUND", (0, 0), (-1, -1), PALE), ("LEFTPADDING", (0, 0), (-1, -1), 9),
                    ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)])

    rows = [[_cell("Item", BOLD), *(_cell(h, RIGHT_BOLD) for h in ("Unit price", "Ordered", "Available", "Total"))]]
    style = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BACKGROUND", (0, 0), (-1, 0), PALE), ("GRID", (0, 0), (-1, -1), .5, LINE),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]
    for n, i in enumerate(order["items"], start=1):
        stock = [_cell(f"{i['sent']} sent", RIGHT)] if i["sent"] or not order["open"] else []
        if order["open"]:
            stock += [_cell(i["available"], RIGHT), _cell(f"SHORT BY {orders.units(i['short']).upper()}", SHORT)
                      if i["short"] else _cell("AVAILABLE", ParagraphStyle("ok", RIGHT_BOLD, textColor=GREEN))]
        rows.append([[_cell(i["product"], BOLD), _cell(f"{i['pack']}, {i['brand']}")], _cell(orders.money(i["price"]), RIGHT),
                     _cell(i["quantity"], RIGHT), stock, _cell(orders.money(i["line"]), RIGHT_BOLD)])
        if i["short"]:
            style.append(("BACKGROUND", (0, n), (-1, n), PINK))
    items = LongTable(rows, colWidths=[width - 112 * mm, 27 * mm, 20 * mm, 37 * mm, 28 * mm], repeatRows=1)
    items.setStyle(style)

    sums = [("Subtotal", order["subtotal"]), ("Discount", -order["discount"]), ("Taxes (GST)", order["tax"]), ("Shipping", order["shipping"])]
    sums = [[_cell(k, RIGHT), _cell(("-" if v < 0 else "") + orders.money(abs(v)), RIGHT)] for k, v in sums if v or k != "Shipping"]
    totals = Table([*sums, [_cell("Grand total", RIGHT_BOLD), _cell(orders.money(order["total"]), RIGHT_BOLD)]],
                   colWidths=[38 * mm, 32 * mm], hAlign="RIGHT")
    totals.setStyle([("BACKGROUND", (0, -1), (-1, -1), PALE), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)])

    story = [top, Spacer(1, 5 * mm), party, Spacer(1, 5 * mm), items, Spacer(1, 4 * mm), totals]
    if order["short_items"]:
        centre = ParagraphStyle("centre", BOLD, alignment=1, textColor=RED, fontSize=9, leading=13)
        warning = Table([[[Paragraph("NOT ENOUGH STOCK!", ParagraphStyle("big", centre, fontSize=12, leading=17)),
                           *(_cell(orders.shortage(i), centre) for i in order["short_items"])]]], colWidths=[width])
        warning.setStyle([("BACKGROUND", (0, 0), (-1, -1), PINK), ("BOX", (0, 0), (-1, -1), 1, RED), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)])
        story += [Spacer(1, 5 * mm), warning]
    if order["note"]:
        story += [Spacer(1, 4 * mm), _cell(f"Note: {order['note']}")]
    story += [Spacer(1, 7 * mm), Paragraph("Thank you for your order!", ParagraphStyle("thanks", BOLD, alignment=1, textColor=NAVY))]
    out = BytesIO()
    SimpleDocTemplate(out, pagesize=A4, title=f"Invoice {order['number']}", leftMargin=15 * mm, rightMargin=15 * mm,
                      topMargin=14 * mm, bottomMargin=14 * mm).build(story)
    return out.getvalue()


def google_script():
    """The web app link of Om's own Google script, or "" before it is connected."""
    return os.environ.get("GOOGLE_SCRIPT_URL") or (GOOGLE_FILE.read_text().strip() if GOOGLE_FILE.exists() else "")


def connect_google(url):
    if os.environ.get("VERCEL"):
        raise GoogleError("On Vercel, save the link as GOOGLE_SCRIPT_URL in the project's environment variables.")
    if not GOOGLE_URL.fullmatch(url):
        raise GoogleError("That is not a web app link. It starts with https://script.google.com/macros/s/ and ends with /exec.")
    try:
        ready = requests.get(url, timeout=30).text.strip() == "ready"
    except requests.RequestException as error:
        raise GoogleError("Google did not answer. Check the internet and try again.") from error
    if not ready:
        raise GoogleError('Google did not let the app in. In Deploy, set "Who has access" to Anyone, then paste the new link.')
    GOOGLE_FILE.write_text(url)
    GOOGLE_FILE.chmod(0o600)  # anyone with this link can add files to Om's Drive


def google_sheet(workbook, name):
    """Turn the Excel file into a new Google Sheet in Om's Drive and return its link."""
    try:
        answer = requests.post(google_script(), json={"title": name, "file": base64.b64encode(workbook).decode()}, timeout=90)
        url = answer.json().get("url", "")
    except requests.exceptions.JSONDecodeError as error:
        raise GoogleError("Google could not make the sheet. Check that the Drive API service is added to the script, "
                          "then deploy it again.") from error
    except requests.RequestException as error:
        raise GoogleError("Google did not answer. Check the internet and try again.") from error
    if not url.startswith("https://docs.google.com/spreadsheets/d/"):
        raise GoogleError("Google sent back an unexpected link.")
    return url
