"""Order alerts on the phone, with Web Push. They arrive when the app is closed and the phone is locked.

Run `python push.py` once to make the key that Vercel needs.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import re
import time

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from pywebpush import WebPushException, webpush
import requests

import config as c
import db

KEY_FILE = Path.home() / ".indore_push_key"  # outside the project, like the Apify token
SERVICES = re.compile(r"https://(fcm\.googleapis\.com|[\w.-]+\.push\.apple\.com|[\w.-]+\.push\.services\.mozilla\.com|"
                      r"[\w.-]+\.notify\.windows\.com)/\S+")  # the server never sends to any other address
KEEP_FOR = timedelta(days=1)  # a phone that is off gets the alert when it is back, within a day
WAITS = (0, 1, 3)  # seconds before each try
log = logging.getLogger("push")


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def new_key():
    key = Vapid()
    key.generate_keys()
    return _b64(key.private_key.private_numbers().private_value.to_bytes(32, "big"))


def private_key():
    """The secret key, or "" on Vercel before it is set. On this computer it is made the first time."""
    if os.environ.get("VAPID_PRIVATE_KEY") or os.environ.get("VERCEL"):
        return os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    if not KEY_FILE.exists():
        KEY_FILE.touch(mode=0o600)
        KEY_FILE.write_text(new_key())
    return KEY_FILE.read_text().strip()


@lru_cache
def _public(private):
    return _b64(Vapid.from_string(private).public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


def public_key():
    """The half of the key that the phone may see."""
    return _public(private_key())


def add_device(endpoint, p256dh, auth, name):
    with db.connect() as con, con:
        con.execute("""INSERT INTO push_devices VALUES (?,?,?,?,?) ON CONFLICT (endpoint) DO UPDATE SET
                       p256dh=excluded.p256dh, auth=excluded.auth, name=excluded.name""", (endpoint, p256dh, auth, name, db.now()))


def remove_device(endpoint):
    with db.connect() as con, con:
        con.execute("DELETE FROM push_devices WHERE endpoint=?", (endpoint,))


def _send(device, message, tag, tries=3):
    """(status, error): 'sent', 'gone' when the phone turned alerts off, 'failed', or 'waiting' to try again later."""
    for wait in WAITS[:tries]:
        time.sleep(wait)
        try:
            webpush({"endpoint": device["endpoint"], "keys": {"p256dh": device["p256dh"], "auth": device["auth"]}},
                    json.dumps(message, ensure_ascii=False), vapid_private_key=private_key(), vapid_claims={"sub": c.SITE},
                    ttl=int(KEEP_FOR.total_seconds()), timeout=8, headers={"Urgency": "high", "Topic": tag})
            return "sent", ""
        except WebPushException as problem:
            code = problem.response.status_code if problem.response is not None else 0
            error = f"The push service answered {code}" if code else str(problem)[:200]
            if code in (404, 410):
                return "gone", "Alerts were turned off on this device"
            if code != 429 and code < 500:
                return "failed", error
        except requests.RequestException as problem:
            error = f"The push service did not answer ({type(problem).__name__})"
        except Exception as problem:  # a damaged key from one phone must not stop the others
            return "failed", f"{type(problem).__name__}: {problem}"[:200]
    return "waiting", error


def send_waiting(tries=3):
    """Send every alert that has not gone out yet, once to each device. Never raises: the order is already saved.

    Called after each order and whenever Orders is opened, so an alert that failed is tried again.
    """
    try:
        now = datetime.now(c.TZ)
        ago = lambda gap: (now - gap).isoformat(timespec="seconds")
        with db.writing() as con:  # marked before it is sent, so two requests can't send the same alert
            jobs = db.rows(con, """
                SELECT d.notification_id, p.endpoint, p.p256dh, p.auth, n.title, n.body, o.number,
                       (SELECT COUNT(*) FROM notifications u WHERE u.read_at IS NULL) AS unread
                FROM push_deliveries d JOIN push_devices p ON p.endpoint = d.endpoint
                JOIN notifications n ON n.id = d.notification_id JOIN orders o ON o.id = n.order_id
                WHERE n.created_at > ? AND (d.status = 'waiting' OR (d.status = 'sending' AND d.updated_at < ?))
                ORDER BY n.id""", (ago(KEEP_FOR), ago(timedelta(minutes=2))))
            con.executemany("UPDATE push_deliveries SET status='sending', tries=tries+1, updated_at=? "
                            "WHERE notification_id=? AND endpoint=?", [(db.now(), j["notification_id"], j["endpoint"]) for j in jobs])
        if not jobs:
            return
        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda j: _send(j, {"title": j["title"], "body": j["body"], "tag": j["number"],
                                                        "url": f"/orders/{j['number']}", "unread": j["unread"]}, j["number"], tries), jobs))
        with db.writing() as con:
            for job, (status, error) in zip(jobs, answers):
                con.execute("UPDATE push_deliveries SET status=?, error=?, updated_at=? WHERE notification_id=? AND endpoint=?",
                            ("failed" if status == "gone" else status, error, db.now(), job["notification_id"], job["endpoint"]))
                if status == "gone":
                    con.execute("DELETE FROM push_devices WHERE endpoint=?", (job["endpoint"],))
                if error:
                    log.warning("Alert for %s: %s", job["number"], error)
    except Exception:
        log.exception("Alerts were not sent. They are tried again with the next order, or when Orders is opened.")


def send_test(endpoint):
    """(status, error) of a test alert to one device."""
    with db.connect() as con:
        device = db.rows(con, "SELECT * FROM push_devices WHERE endpoint=?", (endpoint,))
    if not device:
        return "failed", "This device is not registered. Turn alerts on again."
    return _send(device[0], {"title": "Order alerts are on", "body": "New orders will arrive here, even when the app is closed.",
                             "tag": "test", "url": "/orders"}, "test")


if __name__ == "__main__":
    print("Save this in Vercel as VAPID_PRIVATE_KEY. Keep it private, and keep the same one:\n\n" + new_key())
