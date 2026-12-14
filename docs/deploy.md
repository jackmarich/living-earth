# Deploying Living Earth (author runbook)

Everything below is for you to run; none of it has been done yet.
v2 adds no new service, secret or environment variable: the `collectors` service
runs all five feeds (`usgs adsbfi openwaters firms gdacs`), none of which needs
an API key. v3 adds one service, `analytics` (192m), migration `005_anomalies`
and no new secret; the container memory limits now total 3,648 MB (table under
"v3 notes"). Local prod stack, CI workflows and `infra/backup.sh` are already
written and tested.

## 1. VPS

1. Rent a Hetzner CX22-class server (4 GB RAM), Ubuntu 24.04, with your SSH key.
2. SSH in and install Docker (official convenience script, includes the compose plugin):
   ```bash
   curl -fsSL https://get.docker.com | sh
   usermod -aG docker "$USER"   # then log out and back in
   ```
3. Add 4 GB of swap. Hetzner images ship with none, and every deploy builds
   the web image (`npm ci` + `vite build`, Node heap capped at 1 GB in
   `web/Dockerfile`) on this box next to ~3.4 GB of container memory limits.
   Without swap a build spike can make the OOM killer take Postgres.
   ```bash
   sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile
   sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-swappiness.conf && sudo sysctl --system
   free -h   # Swap: 4.0Gi
   ```
4. Firewall: allow only 22, 80, 443 (tcp) and 443 (udp).
   ```bash
   ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw allow 443/udp && ufw enable
   ```
5. Clone the repo to `~/living-earth` (the deploy workflow `cd`s there).
   For a private repo, add a read-only deploy key first.
   ```bash
   git clone git@github.com:<you>/<repo>.git ~/living-earth
   ```
6. Create `~/living-earth/.env` from `.env.example`:
   ```
   POSTGRES_PASSWORD=<long random, e.g. openssl rand -hex 24>
   SITE_ADDRESS=earth.example.com
   ```
   Leave `HTTP_PORT` / `HTTPS_PORT` unset (defaults 80 / 443).
7. First start (later deploys do this automatically):
   ```bash
   cd ~/living-earth
   docker compose --env-file .env -f infra/docker-compose.prod.yml up -d --build
   ```

## 2. DNS and HTTPS

Add an `A` record for your domain/subdomain pointing at the server's IPv4
(and `AAAA` for IPv6 if you want). Caddy gets the certificate automatically
once DNS resolves and ports 80/443 are reachable; the domain is the
`SITE_ADDRESS` value in `.env`. Check: `curl -I https://earth.example.com/`.
`/status` lists five feeds: usgs, adsb.fi, Open Waters, FIRMS and GDACS. USGS, adsb.fi and Open Waters go green within a minute or two. FIRMS and GDACS poll every 15 minutes, so they can take up to that long; GDACS reporting zero events is healthy (no active cyclones).

## 3. GitHub Actions deploy

Auto-deploy is off until you turn it on: under Repo -> Settings -> Secrets and variables -> Actions -> Variables, add `DEPLOY_ENABLED` = `true` once the secrets below are set.

Repo -> Settings -> Secrets and variables -> Actions -> New repository secret:

| Secret | Value |
|---|---|
| `DEPLOY_HOST` | server IP or hostname |
| `DEPLOY_USER` | SSH user (the one that owns `~/living-earth` and is in the `docker` group) |
| `DEPLOY_SSH_KEY` | private key (full PEM/OpenSSH text) whose public half is in that user's `~/.ssh/authorized_keys`. Use a dedicated key. |
| `DEPLOY_FINGERPRINT` | the server's SSH host-key fingerprint, `SHA256:...` (see below). The deploy refuses to connect if it doesn't match. |

Get the fingerprint, ideally on the server itself (from your laptop the
`ssh-keyscan` answer is only as trustworthy as the network path):

```bash
# On the server: the ed25519 host key's SHA256 fingerprint
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
# Or from your laptop, then compare with what the server prints:
ssh-keyscan -t ed25519 <server-ip> 2>/dev/null | ssh-keygen -lf -
```

Make sshd offer only the ed25519 host key, otherwise the action's Go SSH
client may negotiate ECDSA and fail with "host key fingerprint mismatch":

```bash
echo 'HostKey /etc/ssh/ssh_host_ed25519_key' | sudo tee /etc/ssh/sshd_config.d/10-hostkey.conf
sudo sshd -t && sudo systemctl reload ssh
```

Both print `256 SHA256:AbC...xyz ... (ED25519)`. Store only the
`SHA256:AbC...xyz` part as `DEPLOY_FINGERPRINT`. If you rebuild the server,
its host key changes: update the secret or deploys will fail (that is the point).

A push to `main` runs the tests, then SSHes in and runs `git pull --ff-only`
plus `docker compose ... up -d --build`.

## 4. Backups

`infra/backup.sh` writes `living-<ts>.dump` (the `earthquakes`, `storms` and `anomalies`
tables, `pg_dump -Fc`) and `fetches-<ts>.csv.gz` into `~/living-earth/backups/`,
keeping 14 days. (`fetches` is a hypertable, so it is exported as CSV; a plain
`pg_dump --table` would silently save zero rows.) Not backed up: `positions`
(aircraft, ship and storm fixes, a 7-day rolling window) and `fire_detections`
(30 days); both refill from the live feeds.

`storms` is small but is the only permanent record of past storms. `anomalies` is
the record of what the detectors flagged.

`port_counts` (the port baseline) is not backed up either, and it does not refill
from `positions`: after a restore it rebuilds going forward, one count per port
every 15 minutes, and each port shows "learning" for 72 hours before it gets a
verdict again.

Cron, as the deploy user (`crontab -e`):

```
17 3 * * * /home/<user>/living-earth/infra/backup.sh >> /home/<user>/living-earth/backups/backup.log 2>&1
```

Run it once by hand and test a restore into a scratch database:

```bash
cd ~/living-earth && infra/backup.sh
c() { docker compose --env-file .env -f infra/docker-compose.prod.yml exec -T db "$@"; }
c psql -U living -d living -qc "CREATE DATABASE scratch_restore"
c psql -U living -d scratch_restore -qc "CREATE EXTENSION postgis"
c pg_restore -U living -d scratch_restore --no-owner < backups/living-<ts>.dump
c psql -U living -d scratch_restore -Atc "select (select count(*) from earthquakes), (select count(*) from storms)"
c psql -U living -d living -qc "DROP DATABASE scratch_restore"
```

To restore for real into a fresh stack: start it (the writer creates the
tables), `pg_restore --clean --if-exists -d living` the dump, and
`gunzip -c fetches-<ts>.csv.gz | psql ... -c "\copy fetches FROM STDIN WITH CSV HEADER"`.
Copy `backups/` off the server occasionally; it lives on the same disk.

## 5. Gap report (after the 7-day soak)

The Python image ships `scripts/`, and the `api` container already has
`DATABASE_URL`, so run the report in place:

```bash
cd ~/living-earth
docker compose --env-file .env -f infra/docker-compose.prod.yml exec api \
  python scripts/gap_report.py --since 2026-12-20T00:00Z --until 2026-12-27T00:00Z
```

Container logs rotate at 3 x 10 MB per service (`x-logging` in the compose
file), so read them with `docker compose ... logs --since 24h <service>`.

## 6. Uptime checks (UptimeRobot, free)

Create two HTTP(s) monitors, 5 min interval, email alert to you:

1. `https://<your-domain>/api/healthz` (expect 200)
2. `https://<your-domain>/` (expect 200)

## v2 notes

- Ships, fires and storms need no keys. The only egress is HTTPS to `ais.openwaters.io`, `firms.modaps.eosdis.nasa.gov` and `www.gdacs.org`; the browser also calls `ais.openwaters.io` directly for ship details, which `infra/Caddyfile` allows in `connect-src`.
- Migrations `002_fires`, `003_storms` and `004_replay` run automatically when the writer starts. The first deploy of v2 builds the partial replay index on `positions` (`004_replay`), which scans every uncompressed position row (tens of millions on a full 7-day window) and can take several minutes on 2 vCPUs. The writer keeps its heartbeat going while migrations run, so its healthcheck passes and `up -d` does not fail; the API starts and serves meanwhile (the build blocks writes to `positions`, not reads). Ingest pauses until the index is done: events queue in the Redis streams and the writer catches up, but a stream past its length cap (`shared/streams.py`) drops its oldest entries, so a long build can leave a short gap in aircraft history. Watch it with `docker compose ... logs -f writer` ("applied migrations", then "writer started").
- Fire detections are kept 30 days (compressed after 2); positions stay a 7-day window. Neither is in `infra/backup.sh`, which saves `earthquakes`, `storms`, `anomalies` and `fetches` (see Backups).
- Redis is 512 MB with `noeviction` and per-kind stream length caps (`shared/streams.py`), so a stalled writer makes the collectors fail loudly instead of Redis evicting data.
- Check after deploy: `curl -s https://<your-domain>/api/status` lists five feeds, and the WebSocket snapshot carries `aircraft`, `earthquake`, `vessel`, `fire` and `storm` layers.

## v3 notes

- One new service, `analytics` (`python -m analytics`): four detectors on their own intervals, no ports, no secret, no API key. Migration `005_anomalies` (the `anomalies` and `port_counts` tables) is applied by the writer on deploy. The writer starts first; analytics waits for it to be healthy.
- Memory limits, all seven services:

  | Service | mem_limit |
  |---|---|
  | db | 1,536 MB |
  | redis | 768 MB |
  | api | 512 MB |
  | writer | 256 MB |
  | collectors | 256 MB |
  | analytics | 192 MB |
  | caddy | 128 MB |
  | **Total** | **3,648 MB** |

- `/api/status` lists the four detectors under `components`; `/api/healthz` ignores analytics, so a stopped detector shows as "Detection paused" in the UI without failing the API's health.
- Check after deploy: `curl -s https://<your-domain>/api/status` shows each detector with a recent `last_ok_at`; `/api/anomalies` answers with every `stale_types` value `false`; `/api/ports` lists 55 ports, all `learning` for the first 72 hours.

## Running the prod stack locally

```bash
printf 'POSTGRES_PASSWORD=dev\nSITE_ADDRESS=localhost\nHTTP_PORT=8080\nHTTPS_PORT=8443\n' > .env
docker compose -p living-prod --env-file .env -f infra/docker-compose.prod.yml up -d --build
curl -k https://localhost:8443/api/healthz
```
