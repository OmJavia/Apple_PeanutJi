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
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer
import requests

import config as c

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
