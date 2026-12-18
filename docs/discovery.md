# Job discovery

**Administration → Search settings** shows the latest source attempts and links to
search SEEK and LinkedIn in your browser. The links open searches for each
role family; they don't import results. Use **Discovery** to [review LinkedIn results in batches](linkedin-review.md)
or **Add opportunity** to track a role.
No mailbox connection, browser cookies or proxy are needed.

## Employer boards and feeds

Set the following on the web application and the scheduled worker. Run
`python manage.py refresh_jobs` once per day, after a verified backup.

- `JOB_SEARCH_LIVE_FEEDS=1` enables monitored Greenhouse boards, Lever,
  Himalayas, Adzuna Australia and Greenhouse discovery. Set `ADZUNA_APP_ID`
  and `ADZUNA_APP_KEY` on the worker for Adzuna. Missing credentials mark
  Adzuna incomplete. Select **Monitoring** on the employer watchlist to
  include a suggested Greenhouse board; paused boards stay paused.
- `JOB_SEARCH_ASHBY_BOARDS` optionally maps public Ashby board slugs to
  employer names, e.g. `{"linear":"Linear","supabase":"Supabase"}`.
  Use the slug from `jobs.ashbyhq.com/<slug>`. Only listed postings from
  the [Job Postings API](https://developers.ashbyhq.com/docs/public-job-posting-api)
  are considered. Check each provider's terms before enabling a feed.

Adzuna starts with a 60-day window, then normally requests three days.
After an interruption it includes the gap since the last successful run
plus an overlap day, up to 60 days. This is a date filter, not exhaustive
pagination. Employer feeds are snapshots of currently published jobs.
**Source refresh** reports incomplete days and counts. No missing result
automatically closes an opportunity.

## Optional JobSpy searches

`refresh_jobs` no longer runs JobSpy by default. [SEEK](https://www.seek.com.au/terms)
and [LinkedIn](https://www.linkedin.com/help/linkedin/answer/a1340567) restrict
automated access. Only configure `JOB_SEARCH_JOBSPY_SITES` for providers that
have authorised your use (comma-separated `seek` and/or `linkedin`).
An explicit `import_jobspy` command is independent of that schedule.

The default budget is 80 results per enabled site across eight role families.
Each search requests three days, widening after missed days based on the last
successful search for that term, up to 60 days. Retries skip successful terms
from the current UTC day. After HTTP 403 or 429 the affected site pauses for
24 hours. The following run starts with the next role family and cycles back
to the interrupted one. `--days` selects a manual lookback without advancing
scheduled progress or bypassing cooldowns. Result limits still apply.
