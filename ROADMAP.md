# JobSearch roadmap

The first milestone is a complete rehearsal: install JobSearch, qualify a fictional posting, prepare a packet, record a simulated outcome and recover the data on another machine. The linked issues track current work. Later items are proposals, not release dates.

## First installation and upgrade

| Issue | What a user should be able to do |
| --- | --- |
| [#5 Screenshots](https://github.com/flaccid/jobsearch/issues/5) | [Preview the dashboard, triage, ranked matches and rehearsal](README.md#screenshots) with fictional data before installing. |
| [#3 Compose](https://github.com/flaccid/jobsearch/issues/3) | Start a local instance with [Compose](docs/compose.md), create an operator and confirm a saved draft survives container replacement. |
| [#4 Extension URLs](https://github.com/flaccid/jobsearch/issues/4) | Point both Chromium extensions at a trusted workbench without editing JavaScript. Changing the destination should stop delivery to the old origin. |
| [#1 Production deployment](https://github.com/flaccid/jobsearch/issues/1) | Follow the [production guide](docs/production.md) to deploy behind HTTPS, check storage permissions and recover after an unsuccessful upgrade. |
| [#2 Roadmap, issues and releases](https://github.com/flaccid/jobsearch/issues/2) | [Download a matching image and extensions](docs/releases.md), verify their identity and report a reproducible problem without sharing applicant data. |

## Next candidates

- **Explain changes after refresh.** Show which source last saw a posting, when its location or eligibility text changed and which decisions need another look. A failed fetch must never close a job.
- **Review possible duplicates side by side.** Compare a board listing with a captured posting, keep both source links and let the operator dismiss a match. Never merge two application histories automatically.
- **Rehearse recovery.** Restore a verified backup into a disposable instance and check a fictional packet, its document versions and its follow-up history. Show what was recovered without printing document contents.
- **Plan follow-ups locally.** Export selected reminders as a calendar file with neutral titles by default. A second export should update the same events rather than duplicate them.

[Suggest a feature](https://github.com/flaccid/jobsearch/issues/new/choose) with a fictional example and a way to tell it works. Submission stays manual, and a saved draft is never proof of delivery.
