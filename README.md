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
| Windows | `.venv\Scripts\python -m streamlit run app.py` |
| Mac | `.venv/bin/python -m streamlit run app.py` |

It opens at http://localhost:8501. Press Ctrl+C in the terminal to stop it. The maps need internet.

## Each day
1. **Home** shows today's visits and what needs attention.
2. **Update**: choose the visit and save a result for each brand. Saving again corrects it. To undo a result, choose Not visited and save.
3. **Get latest from Google Sheet** in the sidebar brings in what others typed in the shared Sheet. You can also upload an Excel copy. The old plan goes to `data/backups`. Saved results are never deleted.

## The shared Google Sheet
Others fill in the Sheet, and the dashboard reads it. Nothing typed in the dashboard goes back to the Sheet, so company costs and margins stay on this computer. The link is `GOOGLE_SHEET` in `config.py`.

The button works only when the Sheet's General access is "Anyone with the link, Viewer". To keep the Sheet private, use File, Download, Microsoft Excel and upload that file instead.

Results are linked to a visit by its date and visit number, or by week and party on your own list. Keep those the same in newer files. If they change, Home tells you.

**Back up `data/sales.db`** by copying it somewhere safe. It is the only copy of your results.

## Fresh Google Maps places
`python places.py` (with the Python from `.venv`, as above) runs one search through Apify, at most $4, after you type yes. It needs your Apify token in a file named `.apify_token` in your home folder. The shops appear as a list on each brand page and on Market and contacts. The maps and buyer-type chart always use the sample of 29 December 2026, because one capped search does not cover every area evenly.

## Phone numbers
`data/more_contacts.csv` adds phone numbers and shops that Google's list did not have. A new Google Maps search keeps this file, and Google's own number always wins. Numbers marked "check first" come from [Overture Maps](https://overturemaps.org) open data or a web directory. To correct one, change it in the file and write where it came from in `phone_from`.

The market sizes on **Market and contacts** come from the report of 31 December 2026 and are kept in `MARKET` in `config.py`.

## Tests
Windows: `.venv\Scripts\python -m pytest`. Mac: `.venv/bin/python -m pytest`.

The tests in `tests/test_january_plan.py` compare your real file with the agreed numbers. If one fails, the file has changed.

## Where things are
`config.py` fixed facts, colours and targets · `loader.py` reads Excel · `db.py` saved results · `common.py` calculations and shared page parts · `charts.py` charts · `places.py` Apify search · `app.py` Home and menu · `pages/` the other pages
