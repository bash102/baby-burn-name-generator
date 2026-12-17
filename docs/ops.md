# Ops: Pi setup, Cloudflare, party night

## 1. Cloudflare from zero

R2 holds the "dusty baby" photos so guests can scan a QR and download them. Free tier: 10 GB storage and free egress, which is enough for a party this size. The public `https://pub-....r2.dev` URL is rate-limited and Cloudflare calls it non-production; that is fine for one party (a custom domain would be the upgrade).

1. Go to <https://dash.cloudflare.com/sign-up>. Enter your email and a password, click **Sign up**.
2. Open the verification email from Cloudflare and click the link. Log back in if asked.
3. In the left sidebar choose **Storage & databases › R2 object storage** (labelled "R2" in older dashboards).
4. Click the button that adds R2 (labelled **Purchase R2 Plan** or **Add R2 subscription**), add a payment method (a card is required even for the free tier), and confirm. You are not charged under the free limits.
5. On your Mac, from the repo root, run `bash deploy/setup-r2.sh`. It needs Node (`npx`) and `uv` (`brew install node uv`).
   - A browser opens for `wrangler login`; click **Allow**.
   - It creates the `baby-burn-photos` bucket, enables the public r2.dev URL (no directory listing), adds the single lifecycle rule (delete `tmp/` after the retention period; nothing on `p/` or `album/`), and prints the URL and your account ID.
6. Create the API token (the one thing wrangler cannot do): dashboard › **R2 object storage** › **API** › **Manage API tokens** › **Create API token**.
   - Permissions: **Object Read & Write**.
   - Specify bucket: only `baby-burn-photos`.
   - Click **Create API Token** and copy the **Access Key ID** and **Secret Access Key** (shown once).
7. Paste both into the script prompts. It writes `PHOTO_BUCKET`, `PHOTO_BASE_URL`, `S3_ENDPOINT_URL`, `S3_REGION=auto`, the keys and a generated `ALBUM_SECRET` into `.env`, then runs `tools/cloud_check.py`.
8. Keep this `.env`; step 4 of section 2 copies its R2 lines to the Pi.

Re-running `setup-r2.sh` is safe; it keeps an existing `ALBUM_SECRET`.

## 2. Pi provisioning

Do this after section 1: you copy a few lines of the Mac `.env` onto the Pi.

1. Flash with Raspberry Pi Imager: choose **Raspberry Pi OS Lite (64-bit)** (bookworm or newer). In Imager's OS customisation set hostname `babyburn`, username `pi` (the commands below assume `pi`; the script itself uses whoever runs it), enable SSH, and optionally Wi-Fi.
2. Until setup finishes, reach the Pi at `babyburn.local` (set in Imager) or its IP address.
3. On the Pi, clone the public repo (no login needed) and run the setup script:
   ```
   git clone https://github.com/bash102/baby-burn-name-generator.git ~/baby-burn-name-generator
   cd ~/baby-burn-name-generator && bash deploy/setup-pi.sh
   ```
   The script:
   - installs packages, sets hostname `babyburn` and timezone America/New_York
   - installs `uv` and runs `uv sync --python 3.11` (the app runs from the checkout, never pip-installed)
   - adds the QL-800 udev rule (`lsusb` should show `04f9:209b`)
   - generates certs with `mkcert` into `certs/` (plus `certs/rootCA.pem` for the iPad)
   - enables `babyburn.service` (`.venv/bin/python -m app.web` on :443 by default; a shared Pi can use another user or port, see the last subsection, `Restart=always`, no network needed to start)
   - creates `.env` (mode 600) with a random 8-digit `ADMIN_PIN`, printed once; note it
   - does not start the service. Re-runs restart it automatically, unless `content/` is missing.
4. Add the R2 and provider settings. On your Mac, from the project folder, copy the `.env` you made in section 1 (plus your provider keys) to a side file; do not overwrite the Pi's `.env`, which holds the generated `ADMIN_PIN`:
   ```
   scp .env pi@babyburn.local:~/r2.env
   ```
   On the Pi, merge only the R2 and provider lines into the Pi `.env`. Safe to re-run; `ADMIN_PIN` is never touched:
   ```
   cd ~/baby-burn-name-generator
   chmod 600 ~/r2.env
   grep -E '^(PHOTO_BUCKET|PHOTO_BASE_URL|S3_ENDPOINT_URL|S3_REGION|S3_ACCESS_KEY_ID|S3_SECRET_ACCESS_KEY|ALBUM_SECRET|OPENAI_API_KEY|GEMINI_API_KEY|TRANSFORM_PROVIDER)=' ~/r2.env > ~/r2.lines && [ -s ~/r2.lines ] && sed -i -E '/^(PHOTO_BUCKET|PHOTO_BASE_URL|S3_ENDPOINT_URL|S3_REGION|S3_ACCESS_KEY_ID|S3_SECRET_ACCESS_KEY|ALBUM_SECRET|OPENAI_API_KEY|GEMINI_API_KEY|TRANSFORM_PROVIDER)=/d' .env && sed -i -e '$a\' .env && cat ~/r2.lines >> .env; rm -f ~/r2.env ~/r2.lines
   ```
   Then check the Pi `.env` (`nano .env`):
   - `TRANSFORM_PROVIDER` is `openai` or `gemini`, with the matching `OPENAI_API_KEY` or `GEMINI_API_KEY`
   - `PRINTER=usb://0x04f9:0x209b`
   - leave `ADMIN_PIN` as generated

   The kiosk refuses to start with a real `PHOTO_BUCKET` and the placeholder `PHOTO_BASE_URL` (`example.com`) or `ALBUM_SECRET` (`change-me` or under 16 characters).
5. Copy the private content to the Pi (the Pi needs no GitHub access). Content lives in the PRIVATE repo `bash102/baby-burn-content` (branch `drafts-v1` until reviewed). On your Mac, inside the project folder (`content/` is gitignored):
   ```
   gh repo clone bash102/baby-burn-content content
   git -C content checkout drafts-v1
   rsync -a --delete --exclude .git content/ pi@babyburn.local:~/baby-burn-name-generator/content/
   ```
6. Validate on the Pi: `cd ~/baby-burn-name-generator && ~/.local/bin/uv run --env-file .env python -m app.content content/`. Without `content/` the kiosk would serve the public sample content, so `setup-pi.sh` will not start the service until it exists.
7. Start the service: `sudo systemctl start babyburn` (use `restart` after later edits).

After editing content by hand (on the Pi, or re-syncing from your Mac), run the validate command again before restarting; a broken file stops the kiosk from booting.

### Installing on a Pi that already runs other services (e.g. raspberryfly)

Target: raspberryfly (Debian 13, user `bash102`, `avahi-daemon`, `git` and `libusb` already installed). Run everything on the Pi as `bash102`, never with `sudo` (the script calls `sudo` itself).

1. Preflight. `hostname` must print `raspberryfly` and the port check must print nothing:
   ```
   hostname
   ss -ltn | grep ':9443 '
   ```
2. Clone and set the alongside settings:
   ```
   mkdir -p ~/apps && git clone https://github.com/bash102/baby-burn-name-generator.git ~/apps/baby-burn-name-generator && cd ~/apps/baby-burn-name-generator
   export KIOSK_HOST=raspberryfly KIOSK_PORT=9443 SET_HOSTNAME=no SET_TIMEZONE=no
   ```
3. Dry run: prints every system change and makes none. Read the list.
   ```
   DRY_RUN=1 ./deploy/setup-pi.sh
   ```
4. Install. It prints the new `ADMIN_PIN` once; do not save that output anywhere.
   ```
   ./deploy/setup-pi.sh
   ```
5. R2 and provider settings (section 2, step 4), with this Pi's address. On your Mac, from the project folder:
   ```
   scp .env bash102@raspberryfly.local:~/r2.env
   ```
   On the Pi:
   ```
   cd ~/apps/baby-burn-name-generator
   chmod 600 ~/r2.env
   grep -E '^(PHOTO_BUCKET|PHOTO_BASE_URL|S3_ENDPOINT_URL|S3_REGION|S3_ACCESS_KEY_ID|S3_SECRET_ACCESS_KEY|ALBUM_SECRET|OPENAI_API_KEY|GEMINI_API_KEY|TRANSFORM_PROVIDER)=' ~/r2.env > ~/r2.lines && [ -s ~/r2.lines ] && sed -i -E '/^(PHOTO_BUCKET|PHOTO_BASE_URL|S3_ENDPOINT_URL|S3_REGION|S3_ACCESS_KEY_ID|S3_SECRET_ACCESS_KEY|ALBUM_SECRET|OPENAI_API_KEY|GEMINI_API_KEY|TRANSFORM_PROVIDER)=/d' .env && sed -i -e '$a\' .env && cat ~/r2.lines >> .env; rm -f ~/r2.env ~/r2.lines
   ```
   Then set `PRINTER=usb://0x04f9:0x209b` in `.env` and check the provider keys as in section 2.
6. Content (section 2, step 5). On your Mac, inside the project folder:
   ```
   gh repo clone bash102/baby-burn-content content
   git -C content checkout drafts-v1
   rsync -a --delete --exclude .git content/ bash102@raspberryfly.local:~/apps/baby-burn-name-generator/content/
   ```
7. On the Pi, validate, start and verify:
   ```
   cd ~/apps/baby-burn-name-generator && ~/.local/bin/uv run --env-file .env python -m app.content content/
   sudo systemctl start babyburn
   systemctl status babyburn --no-pager
   curl -sk https://localhost:9443/kiosk.html | head -1
   ```
8. iPad. On the Mac, fetch the root CA, AirDrop it to the iPad and trust it (section 4, steps 1-2):
   ```
   scp bash102@raspberryfly.local:apps/baby-burn-name-generator/certs/rootCA.pem .
   ```
   In Safari open `https://raspberryfly.local:9443/kiosk.html` and Add to Home Screen. Remove any old `babyburn.local` icon.

What the script changes:
- `uv` in `~/.local/bin` (plus a Python 3.11 download), no shell profile edits
- `.venv`, `.env` (mode 600) and `certs/` in the checkout
- `babyburn.service`: enabled, and started only when you start it (or on a re-run once `.env` and `content/` exist)
- the QL-800 udev rule; the udev reload is limited to USB vendor 04f9 (the printer)
- only the apt packages that are missing (nothing, if all are present)

Hostname, timezone, network, Tailscale and other services are not touched or restarted.

Re-runs: values already in `.env` (`LISTEN_PORT`, `TLS_CERT`, `TLS_KEY`) win over `KIOSK_PORT`/`KIOSK_HOST`. If they differ, the script prints a WARNING naming the kept value; edit `.env` to change it.

## 3. Networking

- Ethernet first: plug the Pi into the venue router. The iPad joins the same network and opens `https://babyburn.local`.
- Hotspot fallback if there is no router: `sudo nmcli dev wifi hotspot ifname wlan0 ssid BABYBURN password <pick-one>`. The Pi then has no internet, so no cloud transform or QR download; names and badges still work.

## 4. iPad

1. AirDrop/email `certs/rootCA.pem` to the iPad and open it (Settings › Profile Downloaded › Install).
2. Settings › General › About › Certificate Trust Settings, then enable full trust for the mkcert root.
3. Safari: open `https://babyburn.local`, Share › Add to Home Screen, launch from the icon.
4. On first use tap **Allow** for the camera.
5. Lock it with Guided Access (Settings › Accessibility › Guided Access; triple-click the side button in the app). Re-check the camera after starting Guided Access.

## 5. Printer

Brother QL-800: turn **Editor Lite off** (the green light on the unit must be off, hold the button until it goes out). Load Brother DK-1234 (DK-11234 outside the US): 60 × 86 mm die-cut name badges; keep a spare roll.

**Other rolls.** Before every job the app asks the printer which roll is loaded (the dashboard's Printing card shows it, e.g. "Loaded: 62 mm continuous tape") and fits the label to it: DK-1234 prints exactly as calibrated; continuous tape of any width the QL-800 takes (e.g. DK-2205, 62 mm) prints the badge across the full tape width, cut after each one (about 62 × 88 mm on 62 mm tape); other die-cut sizes get the badge scaled down with white margins. The layout is designed for DK-1234, and `BADGE_OFFSET_X/Y` apply only to it. With no roll, the cover open, a printer error, an unknown roll or a printer that does not answer, nothing is sent: the guest sees "Badge jammed!", the badge waits in **Reprint**, and the dashboard and the print error say why ("printer reports: no media", "unsupported roll: 70 mm continuous", "printer not answering"). A printer stuck in an error state (error light on, it stops answering) needs a power-cycle: switch it off and on, then reprint.

**Calibrate print alignment.** From the app directory (`cd ~/apps/baby-burn-name-generator`, or wherever you installed it), print a test badge with trial offsets (units, directions and range are in `.env.example`). Each try prints a real label, so keep spares. First name your install type (section 11):
```
UNIT=babyburn ENVF=.env                          # setup-pi install
UNIT=app-babyburn ENVF=~/.config/baby-burn/env   # git-deploy install (run only the line that applies)
~/.local/bin/uv run --env-file "$ENVF" python tools/test_print.py "Lil' Gnomesayer" --border ticket_notches --offset-x -6 --offset-y -13
```
Always pass `--border ticket_notches` (the thickest border) so every try is comparable. Without it the border is random. Offsets beyond +/-25 will clip the border's outer edge; if you need more, raise SAFE_INSET_PX in app/badge.py. Units and range are in `.env.example`. Re-run with different offsets until the left/right and top/bottom margins match. Then write the values to `BADGE_OFFSET_X` / `BADGE_OFFSET_Y` in `$ENVF`, run `sudo systemctl restart $UNIT`, and confirm with a plain run (no flags, so it uses the settings file):
```
~/.local/bin/uv run --env-file "$ENVF" python tools/test_print.py "Lil' Gnomesayer"
```
(Full `uv` path because it may not be on PATH yet in a fresh SSH session.)

**Coloring-page bonus.** About 1 in `COLORING_ODDS` guests (default 8; `0` turns it off) gets a second label right after their badge: a coloring page picked at random from a pool.
- Where pages live: `coloring/` at the root of the private content repo, which is `content/coloring/` on the Pi. Set `COLORING_DIR` to use another folder.
- How they get there: add them to the content repo, then re-run the content rsync from section 2. Merging code does not deliver pages.
- A good page is black and white line art, landscape, made for a 60 × 86 mm label (954 × 672 dots). Gray darker than 50% prints black; lighter gray prints white. Phone photos are rotated upright automatically.
- With no pages in the pool the bonus is inactive. It prints only after the badge printed, and a coloring-page problem never costs the guest their name.
- To check it: Admin > Printing > **Test coloring page**, or over SSH from the clone: `~/.local/bin/uv run --env-file "$ENVF" python tools/test_print.py --coloring` (uses the pool and print offsets from the settings file).
- Labels: budget about 1 extra label per `COLORING_ODDS` guests, so bring spare DK-1234 rolls.

## 6. Go-live checklist

Set `ENVF` first, as in section 5.

- [ ] `~/.local/bin/uv run --env-file "$ENVF" python -m app.content content/` shows the approved counts you expect (names well above the low-names warning).
- [ ] `TRANSFORM_PROVIDER` is not `fake` and `OPENAI_API_KEY` / `GEMINI_API_KEY` is set in `$ENVF`.
- [ ] Test print: `~/.local/bin/uv run --env-file "$ENVF" python tools/test_print.py "Lil' Gnomesayer"`; badge is legible and aligned.
- [ ] Spare label roll on hand; Editor Lite off.
- [ ] Bucket lifecycle rule on `tmp/` matches `RETENTION_DAYS` in `app/photos.py` (`npx wrangler r2 bucket lifecycle list baby-burn-photos`).
- [ ] `timedatectl` shows `System clock synchronized: yes` (badge and photo-page dates depend on it).
- [ ] Cloud check, run on the Pi: `~/.local/bin/uv run --env-file .env python tools/cloud_check.py`. It puts, copies and batch-deletes a test page with the kiosk's own client, prints a URL, and waits for Enter. Open the URL on a phone on cellular (page loads), then open the bucket root URL (no listing), then press Enter.
- [ ] iPad cert trusted, Home Screen icon works, Guided Access on.
- [ ] Pause auto-updates (git-deploy installs, section 11): admin Updates panel or `git-deploy pause baby-burn-name-generator --reason party`.
- [ ] Freeze (section 8): after the last rehearsal, reset names and album so the party starts clean.

## 7. Party night

Admin: <https://babyburn.local/admin> (any username, the `ADMIN_PIN` from the Pi `.env` as password).

The dashboard shows:
- names left (a warning shows when low)
- the album (shared photos)
- cloud errors (uploads or deletes that failed)

Common jobs:
- Reprint a badge: admin › **Reprint** (`/admin/reprints`), search part of the name, press **Reprint**.
- Switch AI provider: use the provider control in admin (no restart needed).

**Viewing a guest's photo.** Each **Reprint** row with a photo has a **View photo** link that opens the guest's own photo page (the one their QR code opens) in a new tab. Private photos delete themselves about 14 days after upload (the page then says so); save copies before then if you want to keep them.

**Removing a photo.** Admin › **Photos** (`/admin/photos`) lists every album photo with a **Remove** button; for a private (unshared) photo use **Delete photo** on its row in **Reprint**. Both ask first, then do exactly what a guest's own Delete does: both images leave the bucket, the guest's QR page says "This photo has been deleted.", the album page drops it, and the local copies and `data/album/` backup are removed. It cannot be undone. The badge stays in the Reprint list and its QR still points at the (now "deleted") photo page; the Delete photo button stays too, and pressing it again is harmless.

**Print retry and reprints.** On the USB printer a print that failed before reaching the printer ("Device not found") or that the printer reported as an error is retried twice, 2 s then 4 s later (`RETRY_WAITS_S` in `app/printer.py`), holding the print queue so nothing prints in between; only after the third failure does the guest see "Badge jammed!". Any other failure (a USB error or timeout, or a print sent but never confirmed) is not retried, since it may have printed; the guest sees "Badge jammed!" and you can reprint it. The retry covers brief USB glitches, not a printer that has switched itself off: set the printer's Auto Power Off to None. Every badge, printed or not, is saved in the `badges` table of `data/names.sqlite3`, so the Reprint page survives restarts. It lists failed prints first ("not printed" in red), then newest first. A reprint is the identical badge (same name, tagline, First Burn line, border and photo QR), goes through the same offsets and retries, and marks the row printed. `reset_event.py` clears this list along with the names.

**Look and vibe words.** `descriptors.yaml` in the content repo lists `looks` (things visible on a costume: colors, materials, accessories, lights, props) and `vibes` (moods only quiz answers imply). Names and quiz answer options can carry up to 8 of these `words` (edit them on the admin review page; unknown words are refused). The photo call picks looks from the list (it is told never to describe face, body, hair, skin, age, gender or ethnicity), and the name pick scores 4 per photo look match, up to 2 for answer-word matches and up to 1 for a tag match, so one photo match outweighs everything else (weights in `app/names.py`). Without `descriptors.yaml` matching works on tags alone, as before. To tune: the dashboard's **Tuning** table shows the last 10 guests (read from `match_log`, so it survives restarts) with their looks, answer words, tags, the chosen name's score and the next best names; **Matching** (`/admin/matching`) has event-wide numbers from the `match_log` table in `data/names.sqlite3` (one row per badge: words, scores, what decided it; never the photo or its link), including look words that names are running out of (red) and look words never detected, plus a CSV export. If a look keeps showing up with few names left, add names carrying it.

**Idle countdown and Start over.** The top-right clock shows how long until the kiosk resets for lack of touches: 40 seconds on most screens, 90 seconds on the reveal, Take it home and the Delete/Album wait (`IDLE_MS`/`IDLE_LONG_MS` in `app/static/kiosk.js`). Every tap restarts it. The last 10 seconds turn red. It is hidden on Start, thanks and the "Consulting the dust oracle" wait; the reset holds off while the badge is being made (up to 90 seconds). A **Start over** button sits top-left on every screen except Start, that wait and the final thanks screen, and asks "Start over?" first. Start over, the idle reset and the error screen's OK work the same way before the badge: the camera stops, the guest's photo is deleted, and the kiosk returns to Start. After the badge, both do the same as Done.

**Several correct answers.** A single-choice question may mark more than one option correct; picking any one of them shows "Correct!". Pick-all-that-apply questions still need exactly the correct set.

If something breaks:

| Problem | What to do | What the guest sees |
|---|---|---|
| Badge jam or out of labels | Open the lid, clear or reseat the roll, press **Reprint** | "Badge jammed! Grab a volunteer." |
| Printer unplugged | Plug it back in, then press **Reprint** in `/admin` | "Badge jammed! Grab a volunteer." and they keep their name |
| Kiosk frozen | Triple-click the side/top button to exit Guided Access, close and relaunch the Home Screen app, re-enable Guided Access. If still frozen, on the Pi: `sudo systemctl restart babyburn` (git-deploy install: `app-babyburn`) | Back to the start screen |
| No internet | Nothing; badges still print | Photos fall back to the dust filter; the phone QR link fails |

Logs: `journalctl -u babyburn -f` on the Pi (git-deploy install: `journalctl -u app-babyburn -f`).

## 8. Freeze (Fri 11-13)

After the last rehearsal, reset the event so the party starts clean: every name is available again, the shared album is empty and no rehearsal photos are left on the Pi. Run this ON THE PI, not your Mac: the album index (`data/album.sqlite3`) and the name database live there.

```
UNIT=babyburn ENVF=.env                          # setup-pi install
UNIT=app-babyburn ENVF=~/.config/baby-burn/env   # git-deploy install (run only the line that applies)
sudo systemctl stop $UNIT
cd <clone> && ~/.local/bin/uv run --env-file "$ENVF" python tools/reset_event.py   # type yes
sudo systemctl start $UNIT
```

`<clone>` is `~/baby-burn-name-generator` or `~/apps/baby-burn-name-generator`. `reset_event.py` refuses to run while either `babyburn` or `app-babyburn` is active and prints which to stop.

`reset_event.py` deletes `data/names.sqlite3` (given names, the match log and the reprint list), empties the album (same as `tools/album_reset.py`: deletes the `album/<ALBUM_SECRET>/` objects and marks those photo pages deleted) and clears `data/photos/`. Unshared rehearsal photos in `tmp/` expire on their own.

## 9. After the party

- Resume auto-updates (git-deploy installs): admin Updates panel, or `git-deploy resume baby-burn-name-generator`.
- Copy `data/album/` off the Pi (backup of shared photos).
- Unshared photos vanish after `RETENTION_DAYS` in `app/photos.py` (and the matching R2 rule). Album photos stay until you delete the `album/` prefix in the R2 dashboard.

## 10. Review content on your Mac

Run the kiosk locally against your private content repo (`bash102/baby-burn-content`, cloned into `content/`), so edits land there and not in the public sample content:

```
CONTENT_DIR=<path to private content clone> ADMIN_PIN=<pin> uv run --env-file .env python -m app.web --dev
```

`ADMIN_PIN` is any PIN you choose (not empty or `change-me`; those disable the admin pages). `--dev` serves plain HTTP on http://127.0.0.1:8000. Open http://127.0.0.1:8000/admin/review and sign in with any username and the PIN as the password.

On the Pi, use a strong `ADMIN_PIN`: anyone on the party Wi-Fi can reach `/admin`.

Approve and Reject edit the YAML files in your clone. Commit them there when you finish.

## 11. Auto-update (git-deploy)

On git-deploy installs the service is `app-babyburn` and settings live in `~/.config/baby-burn/env`; on setup-pi installs it's `babyburn` and `.env`.

The alternative to `deploy/setup-pi.sh` (sections 2-3 still work unchanged): the owner's git-deploy system installs and updates the kiosk from `deploy/pi.toml`.

**How it works.** Merge to `main` → a webhook (or the 10-minute timer) triggers a deploy: pull, restart `app-babyburn.service`, then a 30 s health check on `http://127.0.0.1:9444/api/quiz`. The install step (`uv sync`) runs only on the first install or when `pyproject.toml` or `deploy/pi.toml` change.

**Rule: every dependency change touches `pyproject.toml`.** A change to `uv.lock` alone is deployed without `uv sync`, so the new code runs against the old `.venv`. When you only re-lock (e.g. `uv lock --upgrade-package x`), also raise that package's lower bound in `pyproject.toml` (Ruling R55).

**When a deploy fails** the app is blocked from further deploys until `git-deploy unblock baby-burn-name-generator`, and there is no rollback:
- `unhealthy` (health check failed for 30 s): the NEW code stays running, or crash-looping.
- `install-failed` (`uv sync` or unit install failed): the new code is on disk; the old process keeps running until something restarts it, then it runs the new code.

So pause during the party (below), and fix forward, or `git revert` the bad commit and merge that; then unblock and `git-deploy sync baby-burn-name-generator`.

**Ports.** The kiosk keeps its TLS LAN listener (`LISTEN_PORT`, `TLS_CERT`, `TLS_KEY`; iPad stays on `https://raspberryfly.local:9443`) and also serves plain HTTP on `127.0.0.1:9444` (`LOCAL_HTTP_PORT`, set in `pi.toml`; 0 or unset = off). git-deploy health-checks that port and publishes it with `tailscale serve --https=9445`. The kiosk binds the TLS port first and exits if either port cannot be bound, so a passing health check means the iPad port is up too.

**Settings.** For git-deploy installs they live in `~/.config/baby-burn/env` (mode 600, outside the clone; the unit loads it as `EnvironmentFile=`), not in `.env` in the repo. It holds the same keys as `.env` (`ADMIN_PIN`, `LISTEN_PORT`, `TLS_CERT`, `TLS_KEY`, `PRINTER`, `TRANSFORM_PROVIDER`, provider and R2 keys, `CONTENT_DIR`). Relative paths for `TLS_CERT`/`TLS_KEY`/`CONTENT_DIR` resolve against the clone; absolute paths also work. `LISTEN_PORT` must be 1024 or higher (the git-deploy unit has no capability to bind low ports). Do not put `LOCAL_HTTP_PORT` in this file: `EnvironmentFile=` overrides the unit's `Environment=`, and `pi.toml` is its single source. Run the tools against it by swapping `--env-file .env` for `--env-file ~/.config/baby-burn/env`, e.g.:

```
cd ~/apps/baby-burn-name-generator && ~/.local/bin/uv run --env-file ~/.config/baby-burn/env python tools/test_print.py "Lil' Gnomesayer"
```

**Before the party: pause.** Stop surprise restarts: admin Updates panel › Pause, or `git-deploy pause baby-burn-name-generator --reason party`. `git-deploy status baby-burn-name-generator` shows a `PAUSED` line while paused (and a `BLOCKED` line after a failed deploy); the admin panel highlights both.

**Update now.** Admin › Update now runs `git-deploy sync baby-burn-name-generator --force` in its own transient systemd unit (`sudo -n systemd-run`, so the app user needs the passwordless sudo git-deploy already uses), so restarting the kiosk does not kill it. It restarts the kiosk only if there is a new version, so the admin page may drop for a few seconds; output goes to `data/git-deploy-sync.log`. Check the panel a minute later. Do it between guests, not during a badge. If a deploy is running, Pause/Resume answer "a deploy is running — retry in a minute".

**After the party: resume.** Admin › Resume, or `git-deploy resume baby-burn-name-generator`.

### Migrating raspberryfly from setup-pi to git-deploy

From the current setup-pi install in `~/apps/baby-burn-name-generator` (section 2, last subsection). Run on the Pi as `bash102`.

1. Preflight. Nothing may be listening on 9444 or 9445:
   ```
   ss -ltn | grep -E ':(9444|9445) '
   tailscale serve status
   ```
   (`tailscale serve status` lists the other apps; it must show nothing on 9445.)
2. Move the settings out of the clone:
   ```
   install -d -m 700 ~/.config/baby-burn && install -m 600 ~/apps/baby-burn-name-generator/.env ~/.config/baby-burn/env
   ```
   Check `LISTEN_PORT` in it is 1024 or higher (9443 is), and that it has no `LOCAL_HTTP_PORT` line (`pi.toml` owns it). From now on edit `~/.config/baby-burn/env`; the `.env` left in the clone is a stale copy that only the rollback below uses.
3. Stop and disable the old unit:
   ```
   sudo systemctl disable --now babyburn
   ```
4. Install with git-deploy:
   ```
   git-deploy install baby-burn-name-generator
   ```
   It reuses the existing clone at `~/apps/baby-burn-name-generator` (it clones only when the directory is missing) and the existing `.venv`, so `data/`, `certs/`, `content/` and `.venv` are kept. Do NOT re-clone or delete the directory first.
5. Webhook: add the GitHub webhook per the pi-ops README step 6, or rely on the 10-minute timer.
6. Verify:
   ```
   git-deploy status baby-burn-name-generator      # active, env_file ok, no BLOCKED line
   systemctl is-active app-emporia-data app-dsdigest git-webhook   # the other apps: all "active"
   ```
   On the iPad, `https://raspberryfly.local:9443/kiosk.html` loads.

Rollback: `git-deploy pause baby-burn-name-generator --reason rollback && sudo systemctl disable --now app-babyburn && sudo systemctl enable --now babyburn` (the old unit still reads `.env` in the clone; the pause stops later merges from pulling new code under it).
