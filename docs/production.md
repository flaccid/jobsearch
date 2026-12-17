# Deploy from the public repository

Running Kubernetes? Use the [Kubernetes example](../deploy/kubernetes/) with the released GHCR image.

For one trusted operator on a Linux server, [compose.production.yaml](../compose.production.yaml)
builds JobSearch directly from a public Git commit. Docker fetches the source from
GitHub; the server needs only the Compose file, configuration and private storage.
No registry login, GitHub token or CI access to your server is needed.

Use a recent Docker Engine with BuildKit and Compose v2 or newer. Point a DNS
hostname at the server, including IPv6 if you publish an AAAA record, and allow
inbound TCP 80 and 443 to Caddy. It redirects HTTP to HTTPS and renews certificates
automatically. Only Caddy publishes ports. Keep one `web` replica on local disk
for SQLite.

## First install

Choose a reviewed [public commit](https://github.com/flaccid/jobsearch/commits/main/)
that includes `compose.production.yaml` (prefer a [release](https://github.com/flaccid/jobsearch/releases)).
On the server, replace the SHA and hostname below. Use a bare DNS name without
scheme, port or path. This downloads the deployment file from the same revision
as the application.

```sh
umask 077
mkdir "$HOME/jobsearch-production"
cd "$HOME/jobsearch-production"
revision=REPLACE_WITH_FULL_COMMIT_SHA
curl -fsSLo compose.yaml "https://raw.githubusercontent.com/flaccid/jobsearch/$revision/compose.production.yaml"
sudo install -d -m 700 -o 10001 -g 10001 /srv/jobsearch-data
cat > .env <<EOF
JOB_SEARCH_HOST=jobs.example.org
JOB_SEARCH_REVISION=$revision
JOB_SEARCH_STORAGE=/srv/jobsearch-data
EOF
docker compose config --quiet
docker compose up --build --wait web
docker compose exec web python manage.py createsuperuser
docker compose up --wait
```

The directory ownership assumes standard rootful Docker without UID remapping.
The application runs as 10001:10001 and stores its database, session signing
secret, static files and backups there. Keep this directory private. The two
named Docker volumes hold Caddy state, including private keys.

Check `docker compose ps`, then `curl -fsS -o /dev/null https://jobs.example.org/login/`
using your hostname. Certificate issuance may take a moment. Sign in and try
**Rehearse**. For errors, inspect `docker compose logs --tail 50 proxy web`
locally. Check DNS and firewall rules for certificate errors, and storage
permissions for failed migrations. Set the [extensions](extension.md) to
the same HTTPS origin.

## Upgrade and recover

Pause edits and imports. Record the old SHA and save `.env` and `compose.yaml`
privately. Make a verified snapshot and copy it to protected off-machine storage:

```sh
snapshot=$(docker compose exec -T web python manage.py backup)
docker compose exec -T web python manage.py backup --check "$snapshot"
mkdir -p -m 700 "$HOME/jobsearch-backups"
docker compose cp "web:$snapshot" "$HOME/jobsearch-backups/"
```

Review the new release's Compose file and migration notes, update `compose.yaml`
and `JOB_SEARCH_REVISION`, then run `docker compose build --pull web` before
`docker compose up --wait`. Startup runs migrations. Verify login, static files
and application history before resuming edits.

If migration or verification fails, stop the stack with `docker compose down`.
Retain the failed data directory for diagnosis. Restore the previous Compose
file and `.env`, create a **new** private directory with the ownership above,
and set `JOB_SEARCH_STORAGE` to it. Install the verified pre-upgrade snapshot
as `inbox.sqlite3` there with `sudo install -m 600 -o 10001 -g 10001 SOURCE DEST`.
Run `docker compose up --build --wait` and sign in again. A fresh directory
generates a new session secret. Restoring the snapshot discards edits made
after it was taken; switching code alone does not undo schema changes.
