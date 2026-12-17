# JobSearch

[![Release checks](https://github.com/flaccid/jobsearch/actions/workflows/check.yml/badge.svg)](https://github.com/flaccid/jobsearch/actions/workflows/check.yml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

A self-hosted Django workbench for finding jobs, reviewing eligibility, preparing application packets and tracking follow-ups. The default search rules favour permanent, remote engineering roles open to applicants in Australia.

**Submission is manual.** Saving a draft, recording a receipt or changing a stage never sends an application.

## Local quick start

Use Python 3.11 on Linux. Run these commands in the checkout:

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

Open <http://127.0.0.1:8732/>. Try **Rehearse** with fictional data. Add an opportunity manually or use **Qualify** to review a supported job URL before importing it. **Materials** stores your reviewed résumé and CV. Open **Apply** to review a draft, select a PDF, edit the letter and save answers.

- To tailor a saved draft, upload a job-specific résumé, compare the extracted text and inspect both PDFs. Approving a variant changes only this job. Earlier versions remain private.
- Check the employer's instructions and submit yourself. If the outcome is unclear, pause the draft and verify the status before retrying.
- Record a reference or receipt after submission. For email applications enter the recipient, then record any delivery notice or bounce separately. JobSearch does not access your mailbox.

## Data and backups

Use one trusted operator per installation. Opportunities and review decisions are shared among authorized staff. Career documents, application packets and contact profiles are private to their owner in the UI. Anyone with filesystem access to the database can read them.

`JOB_SEARCH_DATA` defaults to `~/.local/share/job-search`. Keep it outside the checkout on private storage. It includes the SQLite database, session signing secret and local backups. Never publish it or attach live data to bug reports.

```sh
snapshot=$(.venv/bin/python manage.py backup)
.venv/bin/python manage.py backup --check "$snapshot"
```

Keep an independently recoverable off-machine copy. `python -m tracker.offsite --help` describes optional encrypted uploads using `age` and `rclone`. Keep the decryption identity and trusted SHA-256 records separately. Test recovery in a new directory before depending on it.

## Optional integrations

- Search and scheduled imports are not required. `manage.py help import_jobspy` and `manage.py help pilot_sources` describe the commands. Review provider terms, licensing, expiry and rate limits before enabling network access. Missing results do not prove a listing has expired.
- In Chromium developer mode, **Load unpacked** from `tracker/browser_capture` for LinkedIn qualification or `tracker/apply_extension` for application review. The default workbench is local. For a private HTTPS deployment, configure your own trusted origin in the capture manifest, capture script and review popup, then reload. Only use permitted forms. Prefill can trigger autosave or uploads. SEEK Apply, LinkedIn Easy Apply and Workday checklists are read-only and based on synthetic fixtures.
- Drafting uses local templates by default. Optional model calls can disclose selected job and career evidence to a provider. Preview and review each request.
- The development server is for loopback use. For deployment, use the supplied Dockerfile, a private writable `/data` volume for UID 10001, HTTPS at a trusted reverse proxy, and `JOB_SEARCH_HOST` set to the external hostname. Run a single replica for SQLite. Do not expose the optional internal services to the internet.

## Development

```sh
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
.venv/bin/python -m unittest discover -s tests
```

For the optional browser suite install Node.js and `npm install --no-save --no-package-lock playwright@1.66.0`, run `npx playwright install chromium`, then set `JOBSEARCH_BROWSER_TEST=1` for the test command. Install `age` and `rclone` for the encrypted backup test. The lost-response sending exercise uses a fictional employer on loopback only.

Exercise the unpacked extension with `CHROME_PATH=$(node -p "require('playwright').chromium.executablePath()") node tests/popup.cjs`. This uses an isolated profile with intercepted fixtures.

See [Contributing](CONTRIBUTING.md) for the review workflow and [Security](SECURITY.md) for private reporting. Use fictional fixtures, never applicant information or production logs.

## License

Original project code is licensed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) for third-party assets and sources.
