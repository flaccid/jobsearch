# Contributing to JobSearch

Start with the [local setup](README.md#local-quick-start). Create a branch from `main`, make a focused change and open a pull request with the user-visible effect and the checks you ran.

Use a fresh data directory when experimenting with imports or migrations:

```sh
export JOB_SEARCH_DATA="$(mktemp -d)"
.venv/bin/python manage.py migrate
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
.venv/bin/python -m unittest discover -s tests
```

For browser changes, run both [browser checks](README.md#development). Use synthetic postings and intercepted or loopback pages. Do not test submissions against a live employer.

Keep application submission manual. Preserve packet history, owner checks and existing review decisions. Document any new deployment settings and include migrations with model changes.

Before submitting, inspect the staged diff for credentials, personal data, local paths, employer correspondence and screenshots. Report vulnerabilities through [private reporting](SECURITY.md).
