# JobSearch

[![Release checks](https://github.com/flaccid/jobsearch/actions/workflows/check.yml/badge.svg)](https://github.com/flaccid/jobsearch/actions/workflows/check.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

A self-hosted Django workbench for finding jobs, reviewing eligibility, preparing application packets and tracking follow-ups. The default search rules favour permanent, remote engineering roles open to applicants in Australia.

**Submission is manual.** Saving a draft, recording a receipt or changing a stage never sends an application.

[Screenshots](#screenshots) · [Kubernetes](deploy/kubernetes/) · [Docker deployment](docs/production.md) · [Roadmap](ROADMAP.md) · [Issues](https://github.com/flaccid/jobsearch/issues) · [Releases](https://github.com/flaccid/jobsearch/releases)

## Docker Compose quick start

With Git and Docker Compose installed:

```sh
git clone https://github.com/flaccid/jobsearch.git
cd jobsearch
docker compose up --build --wait
docker compose exec web python manage.py createsuperuser
```

Open <http://127.0.0.1:8732/> and sign in. No external accounts or API keys are required. `docker compose down` stops the app and keeps your data. See the [Compose guide](docs/compose.md) for ports, updates and backups.

## Screenshots

These examples use fictional application data. Select an image to see it at full size.

| Track opportunities by status and source | Triage roles by stage, priority and pay |
| --- | --- |
| [![Overview of 40 opportunities grouped by status and source](docs/screenshots/overview.png)](docs/screenshots/overview.png) | [![Opportunity list filtered to roles needing triage](docs/screenshots/opportunities.png)](docs/screenshots/opportunities.png) |
| **Compare ranked matches and eligibility** | **Rehearse with sample materials** |
| [![Ranked roles with matching skills and advertised salaries](docs/screenshots/ranked-matches.png)](docs/screenshots/ranked-matches.png) | [![Practice application with a draft letter and suggested career examples](docs/screenshots/rehearsal.png)](docs/screenshots/rehearsal.png) |

## Local quick start

To run without Docker, use Python 3.11 on Linux:

```sh
git clone https://github.com/flaccid/jobsearch.git
cd jobsearch
umask 077
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python manage.py runserver 127.0.0.1:8732
```

## First steps

Open <http://127.0.0.1:8732/>. Try **Rehearse** with fictional data. Add an opportunity manually or use **Qualify** to review a supported job URL before importing it. **Materials** stores your reviewed résumé and CV. Open **Apply** to review a draft, select a PDF, edit the letter and save answers.

- To tailor a saved draft, upload a job-specific résumé, compare the extracted text and inspect both PDFs. Approving a variant changes only this job. Earlier versions remain private.
- Check the employer's instructions and submit yourself. If the outcome is unclear, pause the draft and verify the status before retrying.
- Record a reference or receipt after submission. For email applications enter the recipient, then record any delivery notice or bounce separately. JobSearch does not access your mailbox.

## Data and backups

Use one trusted operator per installation. Opportunities and review decisions are shared among authorized staff. Career documents, application packets and contact profiles are private to their owner in the UI. Anyone with filesystem access to the database can read them.

`JOB_SEARCH_DATA` defaults to `~/.local/share/job-search` for Python and `/data` in Docker. Keep it outside the checkout on private storage. It includes the SQLite database, session signing secret and local backups. Never publish it or attach live data to bug reports. For Docker, use the [Compose backup instructions](docs/compose.md#export-a-database-backup). For Python:

```sh
snapshot=$(.venv/bin/python manage.py backup)
.venv/bin/python manage.py backup --check "$snapshot"
```

Keep an independently recoverable off-machine copy. `python -m tracker.offsite --help` describes optional encrypted uploads using `age` and `rclone`. Keep the decryption identity and trusted SHA-256 records separately. Test recovery in a new directory before depending on it.

## Optional integrations

- [Set up job discovery](docs/discovery.md) with employer feeds or search SEEK and LinkedIn manually from **Search settings**. Automated JobSpy searches are opt-in. Missing results do not prove a listing has expired.
- [Daily LinkedIn review and agent prompt](docs/linkedin-review.md): compare saved results or an optional TheirStack export, check duplicates and import selected jobs.
- [Configure the Chromium extensions](docs/extension.md) for SEEK Australia and LinkedIn qualification or application review. Choose your local or HTTPS workbench without editing source. Only use permitted forms. Prefill can trigger autosave or uploads. SEEK Apply, LinkedIn Easy Apply and Workday checklists are read-only and based on synthetic fixtures.
- Drafting uses local templates by default. Optional model calls can disclose selected job and career evidence to a provider. Preview and review each request.

## Production

- [Kubernetes example](deploy/kubernetes/): deploy a digest-pinned release with a persistent volume, Service and TLS Ingress.
- [Docker Compose](docs/production.md): build from a public Git revision with automatic HTTPS and private persistent storage.

## Development

```sh
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
.venv/bin/python -m unittest discover -s tests
```

For the optional browser suite install Node.js and `npm install --no-save --no-package-lock playwright@1.66.0`, run `npx playwright install chromium`, then set `JOBSEARCH_BROWSER_TEST=1` for the test command. Install `age` and `rclone` for the encrypted backup test. The lost-response sending exercise uses a fictional employer on loopback only.

Run the [Chromium checks for both unpacked extensions](docs/extension.md#browser-checks) with isolated profiles and intercepted fixtures.

See [Contributing](CONTRIBUTING.md) for the review workflow, [Releases](docs/releases.md) for packaging and verification, and [Security](SECURITY.md) for private reporting. Use fictional fixtures, never applicant information or production logs.

## License

Original project code is licensed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) for third-party assets and sources.
