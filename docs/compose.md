# Run JobSearch locally with Docker Compose

Use Docker with Linux containers and a recent Compose plugin (`docker compose version`).
From the checkout root, run:

```sh
docker compose up --build --wait
docker compose exec web python manage.py createsuperuser
```

The first command builds the image, runs migrations, collects static files and
waits for the login page. The second prompts for your account details; run it
once. Open <http://127.0.0.1:8732/> and sign in. Try **Rehearse** with fictional
data. No external accounts or API keys are required.

Only the local machine can connect. If port 8732 is busy, set
`JOB_SEARCH_PORT=8733` in a `.env` file beside `compose.yaml`, rerun the first
command and open <http://127.0.0.1:8733/>. For startup errors, check
`docker compose logs web`.

## Stop, restart and update

- Stop with `docker compose down`. Start again with `docker compose up --wait`.
- After updating the checkout, run `docker compose up --build --wait`.
- Keep a single `web` container for SQLite.

The Compose project’s `data` volume mounts at `/data` and stores the SQLite
database, signing secret, collected static files and local backups. It survives
container replacement. Use the same checkout directory and project name to
reuse it. **`docker compose down -v` deletes the volume and its backups.**

## Export a database backup

In a POSIX shell, choose a private destination outside the checkout:

```sh
snapshot=$(docker compose exec -T web python manage.py backup)
docker compose exec -T web python manage.py backup --check "$snapshot"
mkdir -p -m 700 "$HOME/jobsearch-backups"
docker compose cp "web:$snapshot" "$HOME/jobsearch-backups/"
```

The snapshot contains private application data. Keep a protected copy off the
machine. This exports the database only; the session signing secret stays in
the volume.
