# JobSearch roadmap

The first installation and upgrade milestone shipped in [v0.2.0](https://github.com/flaccid/jobsearch/releases/tag/v0.2.0). All five issues are closed.

## Proposed next steps

These ideas are open for feedback. No release dates are set.

- **Explain changes after refresh.** Show which source last saw a posting, when its location or eligibility text changed and which decisions need another look. A failed fetch must never close a job.
- **Review possible duplicates side by side.** Compare a board listing with a captured posting, keep both source links and let the operator dismiss a match. Never merge two application histories automatically.
- **Rehearse recovery.** Restore a verified backup into a disposable instance and check a fictional packet, its document versions and its follow-up history. Show what was recovered without printing document contents.
- **Plan follow-ups locally.** Export selected reminders as a calendar file with neutral titles by default. A second export should update the same events rather than duplicate them.

[Suggest a feature](https://github.com/flaccid/jobsearch/issues/new/choose) with a fictional example and a way to tell it works. Submission stays manual, and a saved draft is never proof of delivery.

## Completed

### On `main` since v0.2.0

- [Kubernetes example](deploy/kubernetes/) ([PR #7](https://github.com/flaccid/jobsearch/pull/7)): deploy the v0.2.0 image by digest with persistent storage, health probes, a Service and TLS Ingress.

### v0.2.0 — 17 December 2026

- [#1](https://github.com/flaccid/jobsearch/issues/1) **Production deployment:** [build from a pinned public commit](docs/production.md) with automatic HTTPS, private storage and recovery instructions.
- [#2](https://github.com/flaccid/jobsearch/issues/2) **Community and releases:** added [issue forms](https://github.com/flaccid/jobsearch/issues/new/choose) and automated [tagged releases](docs/releases.md) with a container image, both extension ZIPs and checksums.
- [#3](https://github.com/flaccid/jobsearch/issues/3) **Local setup:** the [Docker Compose quick start](docs/compose.md) includes a health check, persistent data and backup export.
- [#4](https://github.com/flaccid/jobsearch/issues/4) **Extension settings:** [configure both Chromium extensions](docs/extension.md) for a local or HTTPS workbench without editing source files.
- [#5](https://github.com/flaccid/jobsearch/issues/5) **Visual tour:** [four screenshots](README.md#screenshots) show the dashboard, triage, ranked matches and rehearsal with fictional data.
