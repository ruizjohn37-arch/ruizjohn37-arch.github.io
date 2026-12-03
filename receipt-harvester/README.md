# Receipt Harvester

Finds receipts in your Gmail, saves each one as a PDF, tells you which cash-back
apps it fits, and labels the email `Processed-Receipt` so it is never done twice.

**What it does not do:** it does not log in to Fetch, Ibotta or Upside or upload
for you. Those apps have no public upload API, and bots break their terms and can
get your points wiped. Turn on each app's own eReceipt / Gmail link first; use
this for everything else (local restaurants, gas, in-store emailed receipts).

## What you get after each run

- `receipts/2026-12-03_Shell_41.07.pdf` : one file per receipt
- `receipts/receipt_log.csv` : Date, Merchant, Total, Card Last 4, Eligible Rewards Apps
- The email gets the `Processed-Receipt` label

Emails with no payment total (newsletters, shipping updates) are skipped.

## Setup (about 15 minutes, on your computer)

### 1. Turn on the Gmail API

1. Go to <https://console.cloud.google.com/> and create a project (any name).
2. **APIs & Services → Library** → search **Gmail API** → **Enable**.
   (Also enable **Google Drive API** only if you want Drive upload.)
3. **APIs & Services → OAuth consent screen** → **External** → fill in app name
   and your email → add yourself under **Test users**.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID** →
   type **Desktop app** → **Download JSON**.
5. Rename the download to `credentials.json` and put it in this folder.

Tip: while the consent screen is in "Testing", Google expires the login every
7 days. Click **Publish app** on the consent screen to make it last.

### 2. Install

```bash
cd receipt-harvester
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

### 3. First run

```bash
python receipt_harvester.py --dry-run   # opens a browser to sign in, changes nothing
python receipt_harvester.py             # real run
```

The sign-in creates `token.json`. Keep `credentials.json` and `token.json`
private. They are in `.gitignore`; this repo is a public website.

### 4. Edit `rewards_rules.json`

- `merchants` : store name → apps to submit to. Add your own stores.
- `default_apps` : apps for stores not in the list.
- `forward_addresses` : optional. If an app gives you an official
  receipt-forwarding address (or you have your own receipt inbox), put it here
  and the receipt is emailed there automatically. Blank means nothing is sent.
- `drive_folder_id` : optional. Open the Drive folder; the ID is the last part
  of the URL. Receipts upload there so they show on your phone. The next run
  asks you to sign in once more to allow Drive.

## Run it every night

Use the full path to the venv's Python so it works with no terminal open.

**macOS / Linux (cron)**: run `crontab -e` and add (9 pm daily):

```
0 21 * * * cd /FULL/PATH/receipt-harvester && .venv/bin/python receipt_harvester.py >> harvester.log 2>&1
```

**macOS (launchd)**: save as `~/Library/LaunchAgents/com.receipt.harvester.plist`,
then run `launchctl load ~/Library/LaunchAgents/com.receipt.harvester.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.receipt.harvester</string>
  <key>ProgramArguments</key><array>
    <string>/FULL/PATH/receipt-harvester/.venv/bin/python</string>
    <string>/FULL/PATH/receipt-harvester/receipt_harvester.py</string>
  </array>
  <key>StartCalendarInterval</key><dict>
    <key>Hour</key><integer>21</integer><key>Minute</key><integer>0</integer>
  </dict>
  <key>StandardOutPath</key><string>/tmp/receipt-harvester.log</string>
  <key>StandardErrorPath</key><string>/tmp/receipt-harvester.log</string>
</dict></plist>
```

**Windows (Task Scheduler)**: in Command Prompt:

```
schtasks /Create /SC DAILY /ST 21:00 /TN "Receipt Harvester" /TR "C:\FULL\PATH\receipt-harvester\.venv\Scripts\python.exe C:\FULL\PATH\receipt-harvester\receipt_harvester.py"
```

## Options

| Flag | What it does |
|---|---|
| `--dry-run` | Show what would be processed. Saves, sends and labels nothing. |
| `--days 30` | Look back further than the default 7 days. |
| `--out PATH` | Save receipts somewhere else (for example a synced phone folder). |
| `--rules PATH` | Use a different rules file. |

## Good to know

- Totals, card digits and line items are read with pattern matching. Odd receipt
  layouts can be misread, so glance at the PDF before submitting.
- To redo an email, remove its `Processed-Receipt` label in Gmail.
- Always pick "Email receipt" at the register so in-store purchases land in Gmail.
