"""Every fixed fact about the business. Change numbers here, not in the pages."""
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).parent
DATA = ROOT / "data"
PLAN_FILE = DATA / "january_plan.xlsx"
DB_FILE = DATA / "sales.db"
TZ = ZoneInfo("Asia/Kolkata")
GOOGLE_SHEET = "https://docs.google.com/spreadsheets/d/1NPpUG4Y28buP7iOVim0fmLSvVyKED7rd-hUFXF42nmw/edit"  # the shared plan
SITE = "https://applepeanutji.vercel.app"  # who sends the order alerts: Apple and Google ask for an address

APPLE, PEANUTJI = "Apple Foods", "Peanutji"
BRANDS = [APPLE, PEANUTJI]
COLOR = {APPLE: "#D99A00", PEANUTJI: "#8A4B1F"}  # golden yellow, groundnut brown
TINT = {APPLE: "#FBF1D9", PEANUTJI: "#F3E9E1"}
BRAND_PATTERN = {APPLE: r"apple", PEANUTJI: r"peanutji"}

NOT_VISITED, VISITED, INTERESTED, SAMPLE, ORDER, NOT_INTERESTED, CLOSED = STATUSES = [
    "Not visited", "Visited", "Interested", "Sample given", "Order taken", "Not interested", "Closed - go again"]
MET = {VISITED, INTERESTED, SAMPLE, ORDER, NOT_INTERESTED}  # a closed shop was not met
KEEN = {INTERESTED, SAMPLE, ORDER}
FOLLOWUP_STATUSES = {VISITED, INTERESTED, SAMPLE, CLOSED}
FOLLOWUP_DAYS = 7
REASONS = ["Price too high", "Already has a supplier", "No need now", "Quality or taste", "Wants credit", "Other"]

# week: (first day, last day, planned visits, order target for both brands together)
WEEKS = {
    1: (date(2027, 1, 1), date(2027, 1, 9), 32, 4),
    2: (date(2027, 1, 11), date(2027, 1, 16), 24, 4),
    3: (date(2027, 1, 18), date(2027, 1, 23), 24, 5),
    4: (date(2027, 1, 25), date(2027, 1, 30), 20, 8),
}
HOLIDAYS = {date(2027, 1, 26)}  # Sundays are always off
PAY_WITHIN_DAYS = 7

# Om's own list: which brands can be sold to each type. An empty list means information only.
OM_TYPES = [  # first match wins
    (r"army", []),
    (r"school|hospital", BRANDS),
    (r"namkeen|sweet|kachori|cater", [APPLE]),
]

LITRES_PER_15KG = 16.48

# Printed at the top of every invoice. Lines left empty are not printed. The logo is static/icon-192.png
BUSINESS = {"name": "Apple Foods & Peanutji", "address": "", "phone": "", "email": "", "gstin": ""}
CITY, STATE = "Indore", "Madhya Pradesh"  # filled in on a new order, and can be changed there

PLACE_TYPES = ["Kirana and wholesale", "Departmental", "Namkeen and sweets", "Mess/tiffin/caterers",
               "Hostels", "Schools", "Canteens"]
PLACE_COLORS = {
    "Schools": "#2563EB",
    "Kirana and wholesale": "#16A34A",
    "Departmental": "#0D9488",
    "Namkeen and sweets": "#EA580C",
    "Mess/tiffin/caterers": "#DC2626",
    "Hostels": "#9333EA",
    "Canteens": "#475569",
}
PLACE_PATTERN = dict(zip(PLACE_TYPES, [
    r"kirana|wholesale", r"department", r"namkeen|sweet", r"mess|tiffin|cater", r"hostel", r"school", r"canteen"]))
SUITS = {APPLE: ["Kirana and wholesale", "Namkeen and sweets", "Mess/tiffin/caterers", "Hostels"],
         PEANUTJI: ["Departmental"]}
ASK_FIRST = ["Schools", "Canteens"]

PLACES_DATE = date(2026, 12, 29)
PLACES = [  # Google Maps search sample, 29 Dec 2026: area, lat, lon, then one count per PLACE_TYPES
    ("Old city: Siyaganj, Rajwada", 22.7175, 75.857, 16, 1, 9, 1, 0, 0, 0),
    ("Bhawarkua, Navlakha, Khandwa Naka", 22.697, 75.866, 13, 5, 0, 5, 6, 4, 1),
    ("Palasia, Geeta Bhawan, Tilak Nagar", 22.7235, 75.890, 11, 6, 3, 1, 0, 0, 0),
    ("Vijay Nagar", 22.760, 75.891, 10, 5, 6, 1, 4, 1, 0),
    ("Sukhliya, Nanda Nagar", 22.752, 75.871, 15, 1, 1, 1, 0, 0, 0),
    ("Mahalaxmi Nagar, Nipania", 22.758, 75.918, 4, 5, 0, 0, 0, 1, 0),
    ("Khajrana, Bengali Square, Bicholi", 22.717, 75.918, 11, 7, 0, 0, 0, 1, 0),
    ("Sudama Nagar, Dwarkapuri", 22.696, 75.831, 17, 3, 1, 3, 0, 1, 0),
    ("Airport Rd, Kalani Nagar", 22.728, 75.828, 11, 2, 1, 0, 0, 1, 0),
    ("Rajendra Nagar, Silicon City, Rau", 22.652, 75.822, 5, 6, 1, 1, 0, 5, 0),
    ("Musakhedi, Azad Nagar, Palda", 22.691, 75.891, 8, 0, 0, 0, 0, 1, 0),
    ("Sanwer Rd industrial area", 22.785, 75.852, 0, 0, 5, 0, 1, 1, 0),
    ("Mhow, Pithampur", 22.580, 75.720, 8, 1, 0, 0, 0, 1, 3),
]

OIL_PRICES = {"1 L": 400, "2 L": 325, "5 L": 270, "15 L jar": 253, "15 kg tin": 242, "15 kg jar": 245}
SHOW_FIRST_PACK = "5 L"
PRODUCT_MATCH = [
    ("Radhika", "Sev, gota, bhajiya"),
    ("Kathiyawadi", "Khaman, ganthiya, fafda"),
    ("Chhappan Bhog", "Ganthiya, paapdi, khandvi"),
    ("Navrang", "Bhajiya, motichur laddu"),
    ("Karkara", "Motichur laddu, mohanthal"),
    ("Maida", "Samosa, kachori"),
]

# Indore_Retail_and_Trade_Market_Counts_Report.pdf, 31 December 2026: category, count, what it counts, source, link
_R = "https://rentechdigital.com/smartscraper/business-report-details/india/madhya-pradesh/list-of-"
MARKET = [
    ("Schools", 3113, "Recognised schools in Indore district, pre-primary to Class 12, 2025-26", "Open India Data", "https://openindiadata.org/madhya-pradesh/indore/schools-count"),
    ("Kirana and grocery stores", 822, "Grocery listings in Indore. Wider than kirana only", "Rentech Digital", _R + "grocery-stores-in-indore"),
    ("Sweet shops", 256, "Listings. Many also sell namkeen", "Rentech Digital", _R + "sweet-shops-in-indore"),
    ("Namkeen retailers", 158, "Search results, with kirana shops that stock namkeen", "Deldure", "https://www.deldure.com/a/namkeen-retailers/indore"),
    ("Department stores", 29, "Strict department stores only, without supermarkets", "Rentech Digital", _R + "department-stores-in-indore"),
    ("FMCG wholesalers", 132, "Best starting list for packaged goods", "Rentech Digital", _R + "fmcg-goods-wholesalers-in-indore"),
    ("Wholesale food stores", 45, "Listings. May repeat FMCG wholesalers", "Rentech Digital", _R + "wholesale-food-stores-in-indore"),
    ("Wholesalers, all trades", 479, "All trades, not only food", "Rentech Digital", _R + "wholesalers-in-indore"),
    ("Main kirana wholesale markets", 4, "Siyaganj (nearly 500 shops), Malharganj, Malwa Mill, Marothia Bazaar", "Times of India", "https://timesofindia.indiatimes.com/city/indore/grocery-stores-pin-hopes-on-weddings-build-up-inventories/amp_articleshow/109229497.cms"),
    ("Wholesale market tags", 49, "Weak: includes footwear and marketing firms. Do not use for planning", "Rentech Digital", _R + "wholesale-markets-in-indore"),
]
