# eink-room-display

Server for battery-powered e-ink meeting room and classroom door displays.

The screens are ESP32-S3 e-paper devices (TRMNL, Seeed reTerminal E1001 or the TRMNL DIY kit) running
[TRMNL's open-source firmware](https://github.com/usetrmnl/firmware). The device stays simple: it wakes,
asks this server for its room image, draws it, and sleeps until the time the server gives it. All the
calendar logic lives here.

## What works today

- **Device API** compatible with TRMNL firmware (`/api/setup`, `/api/display`, `/api/log`), so stock
  firmware pointed at this server works without changes.
- **Pairing**: a new screen shows a six-letter code. Type it on the admin page and pick the room.
- **Room screen**: room name, IN USE / AVAILABLE in large type, now and next bookings, today's list,
  "updated at" time and a QR code to book. 1-bit PNG sized to each device (800x480, 1872x1404 and so on).
- **Event-driven wakes**: the server tells each device to wake at the next booking start or end, at most
  every 30 minutes in working hours, and not at all overnight or at weekends. The device skips the
  screen refresh when the image hasn't changed.
- **Calendar source per room**:
  - Built-in scheduler, with a QR booking page (no sign-in), CSV timetable import and iCal file import
  - Any iCal feed URL (published Google or Outlook calendars, timetable systems)
  - Microsoft 365 room mailboxes and Google or Microsoft calendars by API are next (selectable already,
    marked "coming next")
- **Admin page**: rooms, screens with battery, Wi-Fi signal and last check-in, offline and low-battery
  flags, live screen preview, device logs.

## Run it on Windows (development)

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it.
2. Clone this repo, then in PowerShell in the repo folder:

   ```powershell
   copy .env.example .env
   notepad .env        # set ADMIN_PASSWORD and SECRET_KEY
   docker compose up -d --build
   ```

3. Open http://localhost:8000 and sign in with `ADMIN_USERNAME` and `ADMIN_PASSWORD`.

To let a real screen on your Wi-Fi reach your PC, set `BASE_URL` in `.env` to your PC's LAN address
(for example `http://192.168.1.50:8000`, find it with `ipconfig`), allow port 8000 in Windows Firewall,
run `docker compose up -d` again, and point the device's server URL at that address in its Wi-Fi setup
portal.

## Run it on a Linux VPS (pilot)

Any small VPS works (1 vCPU, 1 to 2 GB RAM). Pick a Singapore region.

1. Point a DNS name, such as `rooms.example.com`, at the VPS's public IP.
2. Install Docker: `curl -fsSL https://get.docker.com | sh`
3. Clone this repo, then:

   ```bash
   cp .env.example .env
   nano .env   # BASE_URL=https://rooms.example.com, DOMAIN=rooms.example.com, passwords, SECRET_KEY
   docker compose -f docker-compose.yml -f docker-compose.vps.yml up -d --build
   ```

Caddy gets and renews the HTTPS certificate on its own. Only ports 80 and 443 need to be open.

## Point a screen at the server

In the TRMNL firmware's Wi-Fi setup portal (hold the button, join the `TRMNL` Wi-Fi from your phone),
choose a custom server and enter your `BASE_URL`. After joining Wi-Fi the screen shows a pairing code.

## CSV timetable format

Header row required. Columns: `room`, `date` or `day`, `start`, `end`, `title`, `organizer`, `from`,
`until`.

```csv
room,day,start,end,title,organizer,from,until
lab-1,Mon,08:30,09:30,Physics 3A,Mr Lim,2027-01-05,2027-03-14
lab-1,2027-01-07,14:00,15:00,Parent meeting,Ms Tan,,
```

`room` is the room's name or short code; leave the column out when importing into one room from its
page. `date` rows happen once; `day` rows (Mon to Sun) repeat weekly between `from` and `until`
(default: from today for 13 weeks). If any row has an error, nothing is imported.

## Backups

Open **Backups** in the admin header to choose how often the server backs itself up (off, daily, weekly
on Mondays, or monthly on the 1st), at what hour, and how many scheduled backups to keep. You can also
back up on demand, download any backup, and restore one, either from the list or by uploading a file you
kept elsewhere. A restore first saves the current data as a "before a restore" backup, so it can be undone.

Backups are gzipped JSON files covering rooms, screens, bookings and settings. The format is the same for
PostgreSQL and SQLite, so a backup from a VPS restores on a Windows PC and the other way round. Rendered
screen images are not included because the server redraws them.

Backup files live in the `appdata` Docker volume under `/data/backups`. Keep copies off the server too:
download them from the admin page, or copy them all at once with

```bash
docker compose cp app:/data/backups ./backups
```

On a VPS, also turn on the provider's disk snapshots if they offer them.

## Settings

All settings are environment variables; see [.env.example](.env.example). The main ones:

| Variable | Default | Meaning |
| --- | --- | --- |
| `BASE_URL` | `http://localhost:8000` | Address screens and phones use to reach the server |
| `TIMEZONE` | `Asia/Singapore` | Time zone for screens and working hours |
| `DAY_START_HOUR`, `DAY_END_HOUR` | 7, 20 | Working hours; screens sleep outside them |
| `WORKING_DAYS` | `0,1,2,3,4` | Monday is 0 |
| `MAX_SLEEP_SECONDS` | 1800 | Longest sleep in working hours (safety check) |
| `SYNC_INTERVAL_MINUTES` | 5 | How often external calendars are pulled |

## Development without Docker

```bash
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
alembic upgrade head          # SQLite in ./data by default
uvicorn app.main:app --reload
pytest
```

## Layout

```
app/
  api/device.py      TRMNL-compatible device API
  admin/routes.py    admin pages (HTMX + Tailwind)
  booking/routes.py  QR booking page
  sources/           calendar connectors (one interface; iCal now, Microsoft and Google next)
  render/screen.py   1-bit screen renderer (Pillow)
  schedule.py        room status and next-wake calculation
  imports.py         CSV and iCal timetable import
  sync.py            background calendar sync
migrations/          Alembic database migrations
```

The bundled DejaVu Sans fonts are under their own free licence, see `app/fonts/LICENSE-DejaVu.txt`.
