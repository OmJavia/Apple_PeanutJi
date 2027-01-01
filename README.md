# Sales in Indore: Apple Foods and Peanutji

A dashboard that runs on your own computer. The dashboard's copy of the visit plan is `data/january_plan.xlsx`. Everything you type is saved in `data/sales.db`.

## Install once
You need Python 3.11 or newer from python.org. Open a terminal in this folder.

**Windows (Command Prompt)**
```
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```
**Mac (Terminal)**
```
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## Start
| | Command |
|---|---|
| Windows | `.venv\Scripts\python -m uvicorn app:app` |
| Mac | `.venv/bin/python -m uvicorn app:app` |

Then open http://localhost:8000. Press Ctrl+C in the terminal to stop it. The maps need internet.

## Each day
1. **Home** shows today's visits and what needs attention.
2. **Update**: choose the visit and save a result for each brand. Saving again corrects it. To undo a result, choose Not visited and save.
3. **Get latest from Google Sheet** in the sidebar brings in what others typed in the shared Sheet. You can also upload an Excel copy. The old plan goes to `data/backups`. Saved results are never deleted.

## Download data by category
Open **Download Data**, choose one category or several, then choose a Google Sheet link, a PDF or an Excel file. Several categories come together in one file, with a tab (or a PDF section) for each.

The Google Sheet link needs your permission once. Press **Get Google Sheet link** and follow the steps on the page. The link it saves is in a file named `.indore_google_script` in your home folder. Keep it private. New sheets are in your own Drive, and only you can open them until you press Share.

A filled sheet (downloaded from Google as Excel, or the Excel file itself) goes back in on **Shop Map & Sheet**. A row that says nothing new is skipped, so an old copy can't undo a newer update.

## Orders on your phone
Open **Orders** in the dashboard. Each saved order sends an alert to every phone that has alerts on, even when the app is closed. Tap it to see the order, then **View invoice**.

**First, on any device**
1. **Products**: press **Bring in from Rates sheet** or **Add product**. Set the selling price before GST, the GST % and the stock you have now.
2. Fill in `BUSINESS` in `config.py` (address, phone, GSTIN). It is printed on every invoice. The logo is `static/icon-192.png`.

**How stock works**
- A new order keeps its units at once, so two orders can never claim the same unit. The oldest open order comes first, also when new stock arrives.
- An invoice shows exactly how many units are missing. An order is **Fulfilled** only when every unit was sent.
- Stock goes down when you press **Mark as sent**, not when the order comes in. Every change is in the product's history.
- **New order for this shop** on the map fills in the shop's details and marks it as Order taken. Choosing "Order taken" on the map or in the Excel sheet has no products in it, so it sends no alert and makes no invoice.

### Put it online (once)
Phones accept alerts only from an https address, so Orders has to run on Vercel. It stays closed there until these three are in Vercel, **Settings, Environment Variables**:

| Name | What it is |
|---|---|
| `DATABASE_URL` | A Postgres database, for example Supabase (Connect, **Transaction pooler**) in the Mumbai region. The tables are made by themselves. Vercel's own disk is wiped, so nothing typed there lasts without it. |
| `APP_PASSWORD` | At least 12 letters or numbers. **It locks the whole site**, also the map and the dashboard. Everyone who needs the site uses this one password. |
| `VAPID_PRIVATE_KEY` | The key for alerts. Make it with `.venv/bin/python push.py`. Keep it private. If it changes, every phone has to turn alerts on again. |

Then deploy again. Anything in `data/sales.db` stays on your computer: the site and your computer have separate data unless you set the same `DATABASE_URL` on both.

### Turn on alerts
- **Android**: open the site in Chrome, sign in, open **Orders**, press **Install the app**, then **Turn on order alerts** and **Allow**.
- **iPhone** (iOS 16.4 or newer): open the site in Safari, **Share**, **Add to Home Screen**. Open **Orders** from the Home Screen, sign in, press **Turn on order alerts** and **Allow**. Alerts do not work in a Safari tab.

A test alert comes straight away. The phone's own settings decide the sound, the vibration and what the lock screen shows. If an alert could not be sent, **Alerts** says why. Within a day, it is tried again with the next order or when you open Orders.

## The shared Google Sheet
Others fill in the Sheet, and the dashboard reads it. Nothing typed in the dashboard goes back to the Sheet, so company costs and margins stay on this computer. The link is `GOOGLE_SHEET` in `config.py`.

The button works only when the Sheet's General access is "Anyone with the link, Viewer". To keep the Sheet private, use File, Download, Microsoft Excel and upload that file instead.

Results are linked to a visit by its date and visit number, or by week and party on your own list. Keep those the same in newer files. If they change, Home tells you.

**Back up your results** with **Backup DB** in the dashboard. It holds customers' names and phones, so keep it private. `data/sales.db` is not sent to GitHub, because the repository is public.

## Fresh Google Maps places
`python places.py` (with the Python from `.venv`, as above) runs one search through Apify, at most $4, after you type yes. It needs your Apify token in a file named `.apify_token` in your home folder. The shops appear as a list on each brand page and on Market and contacts. The maps and buyer-type chart always use the sample of 29 December 2026, because one capped search does not cover every area evenly.

## Phone numbers
`data/more_contacts.csv` adds phone numbers and shops that Google's list did not have. A new Google Maps search keeps this file, and Google's own number always wins. Numbers marked "check first" come from [Overture Maps](https://overturemaps.org) open data or a web directory. To correct one, change it in the file and write where it came from in `phone_from`.

The market sizes on **Market and contacts** come from the report of 31 December 2026 and are kept in `MARKET` in `config.py`.

## Tests
Windows: `.venv\Scripts\python -m pytest`. Mac: `.venv/bin/python -m pytest`. Set `TEST_DATABASE_URL` to also run the order tests on a Postgres server.

The tests in `tests/test_january_plan.py` compare your real file with the agreed numbers. If one fails, the file has changed.

## Where things are
`config.py` fixed facts, colours and targets · `loader.py` reads Excel · `db.py` saved results · `common.py` calculations and shared page parts · `charts.py` charts · `sales_sheet.py` the salesman's sheet · `downloads.py` PDF and Google Sheet link · `places.py` Apify search · `app.py` and `templates/` the web app · `orders.py` orders and stock · `orders_web.py` the Orders pages and the password · `push.py` phone alerts · `static/` the phone app's icon, style and scripts · `pages/` the older Streamlit pages
