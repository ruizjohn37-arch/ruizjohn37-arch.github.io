#!/usr/bin/env python3
"""Receipt Harvester

Finds purchase receipts in Gmail, saves each one as a PDF/image, works out which
cash-back apps it qualifies for, logs it to a CSV, optionally forwards it, and
labels the email `Processed-Receipt` so it is never handled twice.

    python receipt_harvester.py              # normal nightly run
    python receipt_harvester.py --dry-run    # show what it would do, change nothing
    python receipt_harvester.py --days 30    # look further back

It does NOT log in to Fetch / Ibotta / Upside or upload to them. Those apps have
no public upload API and botting them breaks their terms. This script only gets
receipts ready (and forwards them to addresses YOU put in rewards_rules.json).
"""

import argparse
import base64
import csv
import json
import re
import sys
from datetime import datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape
from pathlib import Path

HERE = Path(__file__).resolve().parent
LABEL_NAME = "Processed-Receipt"

# gmail.modify = read mail + add labels + send (for optional forwarding).
# It is the narrowest Gmail scope that allows adding a label.
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
# drive.file = only files this script creates. Requested only if Drive upload is on.
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"

LOG_COLUMNS = ["Processed At", "Date", "Merchant", "Total", "Card Last 4",
               "Eligible Rewards Apps", "Forwarded To", "File", "Line Items",
               "Gmail Message ID"]


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

def load_rules(path):
    with open(path, encoding="utf-8") as f:
        rules = json.load(f)
    rules.setdefault("subject_keywords", ["receipt"])
    rules.setdefault("merchants", {})
    rules.setdefault("default_apps", [])
    rules.setdefault("forward_addresses", {})
    rules.setdefault("drive_folder_id", "")
    return rules


def build_query(rules, days):
    """Gmail search: recent, not yet processed, not spam/promos, looks like a receipt."""
    def quote(term):
        return f'"{term}"' if re.search(r"\s", term) else term

    subjects = " OR ".join(quote(k) for k in rules["subject_keywords"])
    senders = " OR ".join(quote(m) for m in rules["merchants"])
    match = f"subject:({subjects})"
    if senders:
        match = f"({match} OR from:({senders}))"
    return (f"newer_than:{days}d -label:{LABEL_NAME} -in:spam -in:trash "
            f"-category:promotions -category:social {match}")


# --------------------------------------------------------------------------
# Parsing (pure functions, no network)
# --------------------------------------------------------------------------

def html_to_text(html):
    """Rough HTML -> text that keeps table rows on one line (label ... amount)."""
    html = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table)>", "\n", html)
    html = re.sub(r"(?i)</t[dh]>", "  ", html)
    text = unescape(re.sub(r"(?s)<[^>]+>", "", html)).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def get_bodies(msg):
    """Return (html, text) for an email. Either may be ''."""
    html = text = ""
    part = msg.get_body(preferencelist=("html",))
    if part is not None:
        html = part.get_content()
    part = msg.get_body(preferencelist=("plain",))
    if part is not None:
        text = part.get_content()
    if html:
        text = html_to_text(html)  # HTML version is usually the complete one
    return html, text


MONEY = r"\$?\s*(\d{1,3}(?:,\d{3})*\.\d{2})"
NOT_A_TOTAL = r"(?!\s*(?:savings|saved|tax|items|points|discount|rewards|before))"
# Most specific labels first; a bare "total" is the last resort.
TOTAL_LABELS = [
    r"(?:order|grand|payment|trip|final)\s+total",
    r"total\s+(?:charged|paid|due|amount|payment)",
    r"amount\s+(?:paid|charged|due)",
    r"you\s+paid",
    r"(?<!sub)(?<!sub )(?<!sub-)\btotal" + NOT_A_TOTAL,
]


def find_total(text):
    """Amount paid as a string like '23.45', or None if no payment total is present."""
    for label in TOTAL_LABELS:
        hits = re.findall(label + r"[^\d$]{0,40}" + MONEY, text, flags=re.I)
        if hits:
            return hits[-1].replace(",", "")  # the last one is normally the final total
    return None


def find_card_last4(text):
    m = re.search(
        r"(visa|mastercard|master card|amex|american express|discover|debit|credit|card)"
        r"[^\n]{0,30}?(?:ending in|ending with|ending|\*+|x{2,}|•+|\.{3,})\s*(\d{4})\b",
        text, flags=re.I)
    return m.group(2) if m else ""


ITEM_SKIP = re.compile(
    r"total|tax|tip|fee|discount|balance|savings|change|payment|shipping|delivery|"
    r"visa|mastercard|amex|discover|debit|credit|cash|refund|charge", re.I)


def find_line_items(text, limit=50):
    """Lines that look like 'Some product name   4.99'."""
    items = []
    for line in text.splitlines():
        m = re.match(r"^(.{3,80}?)\s+\$?\s*(\d{1,4}\.\d{2})$", line)
        if m and not ITEM_SKIP.search(m.group(1)):
            items.append(f"{m.group(1).strip()} ${m.group(2)}")
            if len(items) >= limit:
                break
    return items


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def find_merchant(msg, rules):
    """Return (merchant name, eligible apps)."""
    name, addr = parseaddr(str(msg.get("From", "")))
    haystack = norm(name) + " " + norm(addr) + " " + norm(str(msg.get("Subject", "")))
    # Longest names first so "Walmart Grocery" wins over "Walmart".
    for merchant in sorted(rules["merchants"], key=len, reverse=True):
        if norm(merchant) and norm(merchant) in haystack:
            return merchant, list(rules["merchants"][merchant])
    if name:
        clean = re.sub(r"(?i)\b(receipts?|orders?|no-?reply|billing|support|team|inc\.?|llc)\b",
                       "", name)
        clean = re.sub(r"\s+", " ", clean).strip(" -|,.")
        merchant = clean or name
    else:
        domain = addr.split("@")[-1].split(".")
        merchant = domain[-2].capitalize() if len(domain) >= 2 else "Unknown"
    return merchant, list(rules["default_apps"])


def email_date(msg):
    try:
        return parsedate_to_datetime(str(msg["Date"])).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def parse_receipt(msg, rules):
    """Return a dict describing the receipt, or None if the email has no payment total
    (newsletters, shipping updates, 'your order is on the way', etc.)."""
    html, text = get_bodies(msg)
    total = find_total(text)
    if total is None:
        return None
    merchant, apps = find_merchant(msg, rules)
    return {
        "date": email_date(msg),
        "merchant": merchant,
        "total": total,
        "card_last4": find_card_last4(text),
        "items": find_line_items(text),
        "apps": apps,
        "html": html,
        "text": text,
    }


# --------------------------------------------------------------------------
# Saving the receipt file
# --------------------------------------------------------------------------

def receipt_path(out_dir, receipt, ext):
    merchant = re.sub(r"[^A-Za-z0-9]+", "", receipt["merchant"])[:40] or "Unknown"
    base = f"{receipt['date']}_{merchant}_{receipt['total']}"
    path = out_dir / f"{base}{ext}"
    n = 2
    while path.exists():
        path = out_dir / f"{base}_{n}{ext}"
        n += 1
    return path


def pick_attachment(msg):
    """Best receipt attachment as (bytes, extension), or None. PDFs beat images;
    tiny images are skipped because they are logos, not receipts."""
    best = None
    for part in msg.iter_attachments():
        ctype = part.get_content_type()
        data = part.get_payload(decode=True) or b""
        if ctype == "application/pdf" or (part.get_filename() or "").lower().endswith(".pdf"):
            return data, ".pdf"
        if ctype in ("image/png", "image/jpeg") and len(data) > 20_000 and best is None:
            best = (data, ".png" if ctype == "image/png" else ".jpg")
    return best


class Renderer:
    """Turns an HTML email body into a PDF with headless Chromium (Playwright).
    The browser starts only if a receipt actually needs rendering."""

    def __init__(self):
        self._pw = self._browser = None
        self.available = True

    def render(self, html, path):
        """Write a PDF to `path`. Returns False if Playwright is not usable."""
        if not self.available:
            return False
        try:
            if self._browser is None:
                from playwright.sync_api import sync_playwright
                self._pw = sync_playwright().start()
                self._browser = self._pw.chromium.launch()
            # JavaScript off: email HTML is untrusted and receipts do not need it.
            ctx = self._browser.new_context(java_script_enabled=False,
                                            viewport={"width": 700, "height": 1000})
            page = ctx.new_page()
            try:
                page.set_content(html, wait_until="load", timeout=20_000)
            except Exception:
                pass  # a slow remote image should not stop us; print what loaded
            page.pdf(path=str(path), print_background=True, width="700px",
                     margin={"top": "20px", "bottom": "20px", "left": "20px", "right": "20px"})
            ctx.close()
            return True
        except Exception as e:
            print(f"  ! PDF rendering unavailable ({e}). Saving HTML instead.\n"
                  f"    Fix: pip install playwright && playwright install chromium")
            self.available = False
            return False

    def close(self):
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()


def save_receipt(msg, receipt, out_dir, renderer):
    """Save the receipt and return its path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    att = pick_attachment(msg)
    if att:
        path = receipt_path(out_dir, receipt, att[1])
        path.write_bytes(att[0])
        return path
    html = receipt["html"] or (
        "<pre style='font:14px/1.4 monospace;white-space:pre-wrap'>"
        + receipt["text"].replace("&", "&amp;").replace("<", "&lt;") + "</pre>")
    path = receipt_path(out_dir, receipt, ".pdf")
    if renderer.render(html, path):
        return path
    path = receipt_path(out_dir, receipt, ".html")
    path.write_text(html, encoding="utf-8")
    return path


def append_log(log_path, receipt, path, forwarded, message_id):
    new = not log_path.exists()
    with open(log_path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(LOG_COLUMNS)
        w.writerow([datetime.now().strftime("%Y-%m-%d %H:%M"), receipt["date"],
                    receipt["merchant"], receipt["total"], receipt["card_last4"],
                    ", ".join(receipt["apps"]), ", ".join(forwarded), path.name,
                    " | ".join(receipt["items"]), message_id])


# --------------------------------------------------------------------------
# Google APIs
# --------------------------------------------------------------------------

def get_credentials(scopes):
    """OAuth login. First run opens a browser; after that token.json is reused."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    cred_file, token_file = HERE / "credentials.json", HERE / "token.json"
    creds = None
    if token_file.exists():
        creds = Credentials.from_authorized_user_file(str(token_file))
        if not set(scopes) <= set(creds.scopes or []):
            creds = None  # config now needs more access (e.g. Drive): log in again
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:
            creds = None
    if not creds or not creds.valid:
        if not cred_file.exists():
            sys.exit(f"Missing {cred_file}. See README.md, step 1.")
        creds = InstalledAppFlow.from_client_secrets_file(str(cred_file), scopes) \
            .run_local_server(port=0)
        token_file.write_text(creds.to_json())
    return creds


def get_label_id(gmail):
    labels = gmail.users().labels().list(userId="me").execute().get("labels", [])
    for lb in labels:
        if lb["name"] == LABEL_NAME:
            return lb["id"]
    return gmail.users().labels().create(
        userId="me", body={"name": LABEL_NAME, "labelListVisibility": "labelShow",
                           "messageListVisibility": "show"}).execute()["id"]


def search_ids(gmail, query):
    ids, token = [], None
    while True:
        resp = gmail.users().messages().list(userId="me", q=query, pageToken=token,
                                             maxResults=100).execute()
        ids += [m["id"] for m in resp.get("messages", [])]
        token = resp.get("nextPageToken")
        if not token:
            return ids


def forward_receipt(gmail, receipt, path, rules):
    """Email the saved receipt to every forwarding address set for its apps."""
    sent = []
    for app in receipt["apps"]:
        to = (rules["forward_addresses"].get(app) or "").strip()
        if not to or to in sent:
            continue
        out = EmailMessage()
        out["To"] = to
        out["Subject"] = f"Receipt: {receipt['merchant']} {receipt['date']} ${receipt['total']}"
        out.set_content(f"{receipt['merchant']}\n{receipt['date']}\nTotal: ${receipt['total']}\n")
        subtype = {".pdf": "pdf", ".png": "png", ".jpg": "jpeg", ".html": "html"}[path.suffix]
        maintype = "image" if subtype in ("png", "jpeg") else \
                   "text" if subtype == "html" else "application"
        out.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype,
                           filename=path.name)
        raw = base64.urlsafe_b64encode(out.as_bytes()).decode()
        gmail.users().messages().send(userId="me", body={"raw": raw}).execute()
        sent.append(to)
    return sent


def upload_to_drive(drive, path, folder_id):
    from googleapiclient.http import MediaFileUpload
    drive.files().create(body={"name": path.name, "parents": [folder_id]},
                         media_body=MediaFileUpload(str(path)), fields="id").execute()


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Harvest receipts from Gmail for rewards apps.")
    ap.add_argument("--days", type=int, default=7, help="how far back to search (default 7)")
    ap.add_argument("--dry-run", action="store_true",
                    help="list what would be processed; save, send and label nothing")
    ap.add_argument("--rules", default=str(HERE / "rewards_rules.json"))
    ap.add_argument("--out", default=str(HERE / "receipts"), help="folder for receipt files")
    args = ap.parse_args()

    from googleapiclient.discovery import build

    rules = load_rules(args.rules)
    out_dir = Path(args.out)
    log_path = out_dir / "receipt_log.csv"
    use_drive = bool(rules["drive_folder_id"])

    creds = get_credentials([GMAIL_SCOPE] + ([DRIVE_SCOPE] if use_drive else []))
    gmail = build("gmail", "v1", credentials=creds, cache_discovery=False)
    drive = build("drive", "v3", credentials=creds, cache_discovery=False) if use_drive else None

    ids = search_ids(gmail, build_query(rules, args.days))
    print(f"{len(ids)} candidate email(s) from the last {args.days} day(s).")
    label_id = None if args.dry_run else get_label_id(gmail)
    renderer = Renderer()
    done, skipped, failed = [], 0, 0

    try:
        for mid in ids:
            try:
                raw = gmail.users().messages().get(userId="me", id=mid, format="raw").execute()
                msg = message_from_bytes(base64.urlsafe_b64decode(raw["raw"]),
                                         policy=policy.default)
                receipt = parse_receipt(msg, rules)
                if receipt is None:
                    skipped += 1  # no total found: not a receipt. Left unlabeled.
                    continue
                apps = ", ".join(receipt["apps"]) or "none"
                print(f"- {receipt['date']}  {receipt['merchant']}  ${receipt['total']}  -> {apps}")
                if args.dry_run:
                    done.append(receipt)
                    continue
                path = save_receipt(msg, receipt, out_dir, renderer)
                forwarded = forward_receipt(gmail, receipt, path, rules)
                if drive:
                    upload_to_drive(drive, path, rules["drive_folder_id"])
                append_log(log_path, receipt, path, forwarded, mid)
                # Label last, so a failure above means the email is retried next run.
                gmail.users().messages().modify(
                    userId="me", id=mid, body={"addLabelIds": [label_id]}).execute()
                done.append(receipt)
            except Exception as e:
                failed += 1
                print(f"  ! Could not process message {mid}: {e}")
    finally:
        renderer.close()

    total = sum(float(r["total"]) for r in done)
    verb = "Would process" if args.dry_run else "Processed"
    print(f"\n{verb} {len(done)} receipt(s) totaling ${total:,.2f}. "
          f"Skipped {skipped} non-receipt email(s). {failed} error(s).")
    if done and not args.dry_run:
        print(f"Files: {out_dir}\nLog:   {log_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
