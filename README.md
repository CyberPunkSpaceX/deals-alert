# 💸 Deals Alert

Self-hosted deal hunter. Tell it *"32 inch curved gaming monitor, max $400, Canada"*,
and it checks deal sources on a schedule, lists every match with a link in a web GUI,
and pings you by email, SMS or phone push when something new (or cheaper) shows up.

## How it finds deals

| Source | Cost | Setup | What it catches |
|---|---|---|---|
| **Deal forums (RSS)** | Free | None | Sales people post on RedFlagDeals (CA), Slickdeals (US), hotukdeals (UK), OzBargain (AU), mydealz (DE), Dealabs (FR). Add any other RSS feed in Settings. |
| **Google Shopping via SerpApi** | Free tier, then paid | `SERPAPI_KEY` | Current prices across Best Buy, Amazon, Walmart, Newegg, Canada Computers, Costco... in the chosen country. The app keeps a monthly budget (`SERPAPI_MONTHLY_BUDGET`) and runs it at most every `SERPAPI_MIN_HOURS` per alert. |
| **eBay Browse API** | Free | `EBAY_CLIENT_ID` + `EBAY_CLIENT_SECRET` | Buy-it-now listings on the country's eBay site. |

Matching rules: every search word must be in the title (or "most"/"any" if you loosen it),
`32 inch`, `32"`, `32-inch` and `32in` are treated the same, `monitor` also matches
`display`/`screen`, exclude words kill a listing, and the price must be between min and max.
Listings with no readable price are skipped when you set a price limit.

You get notified once per new match, and again only if that same listing gets at least
3% cheaper.

## Login

First login is `admin` / `admin` (or `APP_PASSWORD` if set). The app then forces a password change before anything else opens. The password is stored as a salted PBKDF2 hash in the database; changing it logs out every other session. Ten wrong guesses from one IP lock that IP out for 15 minutes.

## Notifications

| Channel | Setup |
|---|---|
| Email | Any SMTP server: `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` (`starttls`/`ssl`/`none`), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`. A Gmail account with an App Password works (`smtp.gmail.com`, 587). |
| SMS | Twilio: `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM` (a Twilio number). Phone numbers in `+1...` format. |
| Phone push | Free with [ntfy](https://ntfy.sh): install the app, subscribe to a long random topic, put the same topic on the alert. Self-hosters can point `NTFY_SERVER` elsewhere. |

Settings has a **Send test** button for each channel.

## Configuration

Every secret can also be passed as `NAME_FILE=/path/to/file` (Docker secrets style).
See [`stack/deals-alert.env.example`](stack/deals-alert.env.example) for the full list.

| Variable | Default | Meaning |
|---|---|---|
| `APP_USER` | `admin` | Login username |
| `APP_PASSWORD` | blank | Optional *initial* password; blank means `admin`. Either way it must be changed at the first login, and is ignored after that. |
| `RESET_ADMIN_PASSWORD` | blank | Set to `1` for one start to reset a forgotten password back to the initial one (then remove it). |
| `DEFAULT_COUNTRY` | `CA` | Pre-selected country for new alerts |
| `PUBLIC_URL` | `http://localhost:8089` | Used for links inside notifications |
| `DATA_DIR` | `/data` | Where `deals.db` (SQLite) lives |
| `BACKUP_DIR` / `BACKUP_KEEP` / `BACKUP_HOUR` | blank / 14 / 3 | Nightly SQLite backup |

## Run it

```bash
docker run -d -p 8089:8089 -v deals-data:/data ghcr.io/cyberpunkspacex/deals-alert:latest
```

Swarm: see [`stack/deals-alert.yml`](stack/deals-alert.yml) (published on 8093 in the homelab). After editing the env file, re-run `docker stack deploy`; Swarm only reads `env_file` at deploy time.

## Develop

```bash
pip install -r requirements.txt pytest
python -m pytest -q
DATA_DIR=./data uvicorn app.main:app --reload --port 8089
```

JSON: `GET /api/alerts`, `GET /api/alerts/{id}/deals`, health: `GET /healthz`.
