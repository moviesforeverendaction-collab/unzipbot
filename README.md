# UnzipBot

Telegram bot to extract **zip, rar, 7z, tar, gz, bz2, xz** archives and send the files back.

## Features

- Accepts any archive document in private chat.
- Asks what you want to do.
- Asks if the archive is password protected.
- Lists the archive **folder by folder**, with an up-row and pagination inside
  each one, and keeps your selection while you browse.
- Lets you extract **the selection** or **the whole archive**.
- **Holds the archive** after a batch so you can pick more files without
  uploading it again; it is freed when you tap **Done**, Cancel, or send
  another archive.
- Validates extracted files (empty files and unreadable media are skipped, not fatal).
- Splits files >2 GB with **ffmpeg** (media) or binary chunks (documents).
- Downloads and uploads through **cbgram**'s Rust transfer core — 2 GB per file,
  paced and FloodWait-aware inside the engine.
- Logs uploads to **MongoDB** (optional; the bot runs without it).

## Setup

1. Copy `.env.example` to `.env` and fill in your credentials.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Install `ffmpeg` and `ffprobe` — required, they probe and split media.
4. For RAR support install `unrar` (or `7z` from `p7zip`); zip, 7z, tar, gz,
   bz2 and xz need nothing extra.
5. MongoDB is **optional**. Without `MONGO_URI` the bot runs normally and skips
   upload logging.
6. Run the bot:
   ```bash
   python main.py
   ```

## .env

```env
BOT_TOKEN=your_bot_token
API_ID=your_api_id
API_HASH=your_api_hash
MONGO_URI=mongodb://localhost:27017
DB_NAME=unzip_bot
```

## Deploying

The bot is a **worker**: it long-polls Telegram and opens no port. There is no
web endpoint and no health check to configure on any platform — every deploy
below just runs `python main.py` and keeps it alive.

The repository includes deployment definitions for both supported Docker worker
platforms. Render reads `render.yaml`; Railway reads `railway.json`. Both use
the same `Dockerfile`, so local, Render, and Railway deployments install the
same archive tools and run the same worker command.

All three hosted platforms build the same `Dockerfile`, which already carries
`ffmpeg`, `unrar` and `p7zip`.

### Railway

1. Push this repo to GitHub.
2. New project → **Deploy from GitHub repo**. Railway reads `railway.json` and
   builds the `Dockerfile`.
3. Add the variables from `.env` under **Variables**. Skip `PORT` — nothing
   listens on it.
4. `MONGO_URI` can point at the Railway MongoDB plugin or MongoDB Atlas.

### Render

1. Push this repo to GitHub.
2. **New → Blueprint**, pick the repo. Render reads `render.yaml` and creates a
   **worker** service — no port, no health check.
3. Fill in the secrets it marks as required (`BOT_TOKEN`, `API_ID`, `API_HASH`,
   and `MONGO_URI` if you want logging).

### VPS (Docker)

```bash
git clone <your-repo> unzipbot && cd unzipbot
cp .env.example .env && nano .env          # fill in the credentials
docker build -t unzipbot .
docker run -d --name unzipbot --restart unless-stopped --env-file .env unzipbot
docker logs -f unzipbot
```

`--restart unless-stopped` is what keeps it running across reboots; nothing else
supervises it.

### VPS (systemd, no Docker)

```bash
sudo apt install python3.11 python3.11-venv ffmpeg unrar p7zip-full
git clone <your-repo> /opt/unzipbot && cd /opt/unzipbot
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && nano .env
```

`/etc/systemd/system/unzipbot.service`:

```ini
[Unit]
Description=UnzipBot
After=network-online.target

[Service]
WorkingDirectory=/opt/unzipbot
ExecStart=/opt/unzipbot/.venv/bin/python main.py
Restart=always
RestartSec=10
User=unzipbot

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now unzipbot
journalctl -u unzipbot -f
```

### Heroku

[![Deploy](https://www.herokucdn.com/deploy/button.svg)](https://heroku.com/deploy?template=https://github.com/yourusername/unzip-bot)

> Replace the template URL with your own repo after pushing.

Manual deploy:

```bash
heroku create your-app-name
heroku stack:set container -a your-app-name
heroku config:set BOT_TOKEN=... API_ID=... API_HASH=... MONGO_URI=... DB_NAME=unzip_bot
git push heroku main
heroku ps:scale worker=1 -a your-app-name
```

The container stack is required because of `ffmpeg`, `unrar` and `p7zip`. The
bot runs as a **worker** dyno, so it needs no web dyno and no port. Free dynos
sleep; use at least a Basic worker for 24/7 operation.

## Notes

- **cbgram** (a Pyrogram fork with a Rust file engine) handles both the bot API
  and every byte that moves. It installs under the `pyrogram` import name, so
  `from cbgram import ...` and `from pyrogram import ...` are the same module —
  do not install `kurigram` or vanilla `pyrogram` next to it.
- Bot token is used for all operations — no separate user session needed.
- MTProto mode supports up to 2 GB per file. Anything larger is split by
  `core/splitter.py` before it reaches the client.

### Transfer tuning

The engine picks its own chunk size, connection pool and rate; these are the
knobs that actually matter, all optional environment variables:

| Variable | Default | Effect |
|:---|:---:|:---|
| `CBGRAM_RUST_CORE` | `1` | `0` forces the pure-Python transfer path (debugging). |
| `CBGRAM_DL_PARALLEL` | `1` | One download at a time. The bot also serializes document downloads and shares FloodWait cooldowns with uploads. |
| `CBGRAM_DL_TARGET_START` | `18` | MiB/s target used to ramp a single download. |
| `CBGRAM_DL_TARGET_MAX` | `19` | Download ceiling. **20 floods; `pace_end 19` is the measurement.** |
| `CBGRAM_DL_TARGET_FLOOR` | `4` | How far a FloodWait may push the rate down. |
| `CBGRAM_DL_SUSTAIN_MIBS` | `16` | The "known-good" rate the pacer may jump back to after a flood. The engine's default of 24 is above the ceiling. |
| `CBGRAM_UPLOAD_START_MIBS` | `10` | MiB/s an upload begins at (512 KiB parts, so ~20 requests/s). |
| `CBGRAM_TARGET_MAX` | `12` | Upload ceiling. |
| `CBGRAM_TARGET_FLOOR` | `4` | How far an upload FloodWait may push the rate down. The engine's own default of 20 leaves a throttled account nowhere to retreat to. |
| `CBGRAM_UPLOAD_BURST_MIB` | `0` | Fast-start credit. The engine's default of 40 sends 80 parts before the pacer is consulted, which floods on the first second. |
| `CBGRAM_LOGS` | `flood` | `all` restores the library's normal logging. |
| `UPLOAD_INTERVAL` | `0.1` | Floor on the gap between two files in a batch. Only bites for files small enough to upload faster than that. |
| `UPLOAD_INTERVAL_MAX` | `2.0` | Ceiling that gap backs off to after repeated FloodWaits. |
| `SESSION_TTL` | `21600` | Seconds an untouched archive is held before the sweeper deletes it. |

`TRANSFER_CONCURRENCY` in `config.py` only bounds how many transfers may run
concurrently — it no longer controls chunk parallelism.

#### Why the ceilings are where they are

Two deployment logs settle it. A bot token gets `FLOOD_WAIT` on `upload.getFile`
at about **20 requests per second**, and 1 MiB is the largest chunk Telegram
accepts — so ~20 MiB/s is the hard limit for one bot token, and no tuning moves
it. Uploads use 512 KiB parts against the same allowance, which is why their
ceiling is half that in MiB/s but the same in requests/s.

The engine's stock settings fight this: a download band that starts at 24 req/s
with a floor of 20, an upload that starts at 64 req/s, and a 40 MiB upload burst
bank. The results, in order:

| Setting | Floods per 510 MiB | Result |
|:---|:---:|:---|
| stock engine | 7 (+10 s waiting) | 16.6 MiB/s |
| band 18→20, 3 in-flight | 1 flood + conn reset | 18.2 MiB/s |
| band 18→19, 1 in-flight | 1 flood (burst=3) | — |
| band 16→19, burst=2, sustain=16 | expected 0 | — |

Raising these numbers does not make transfers faster — it makes them flood. If
you need more throughput than one bot token allows, the answer is a second bot
or a user account, not a higher rate.

The gap between files is **adaptive**: it starts at `UPLOAD_INTERVAL` and doubles
on every FloodWait, then decays by 15% per successful send. A batch that never
floods is sent with no artificial delay at all; one that does flood spaces
itself out instead of flooding again on the next file. Raising `UPLOAD_INTERVAL`
is the wrong lever for a slow batch — it slows everything down instead of just
the part Telegram objected to.
