# CLAUDE.md

Instructions for AI assistants working in this repository.

## What this is

FeestBouwers ("KOZ Crew") is a Django 5.2 + htmx PWA for the build-up season of
KOZ Festival: about 100 volunteers clock hours on build days (kiosk QR, NFC
stickers, badges, manual entry) and earn coins, tickets or money. It now runs as the
KOZ Festival app on Railway (see the section at the bottom); the Docker
Compose/SWAG setup for an own server is archived (`docs/archief/`). The UI, the docs and the
commit messages are in Dutch; code identifiers and code comments are mostly
English, with Dutch where a comment explains domain rules.

## Read first

- `README.md`: overview and the index of the docs.
- `docs/RAILWAY.md`: production on Railway (variables, start, backups).
- `docs/DEV.md`: tests, the gate, updating dependencies.
- `docs/archief/`: the own-server runbooks (DEPLOY, ONDERHOUD) and old audits.
- `docs/UI.md`: the design system. Follow it for every screen.
- `docs/DESIGN.md`: why the anti-fraud and audit design is the way it is.
- `CHANGELOG.md`: what changed per version.

## Layout

- `uren/`: the only Django app. Models in `models.py`, views in the package `views/` (per topic: `tegoeden`, `beheer`, `beheer_uren`, `klokken`, `account`, `pwa`, shared helpers in `common`),
  domain logic in modules like `services.py`, `credits_engine.py`,
  `retention.py`, `practice.py`, `seasons.py`, `payouts.py`, `sepa.py`.
- `uren/migrations/`: PostgreSQL triggers and SECURITY DEFINER functions live
  in migrations (`0003`, `0021`, `0045`, `0050`, `0059`). Read those before
  you touch anything append-only.
- `uren/tests/`: pytest-django unit tests; `uren/tests/e2e/`: Playwright.
- `templates/`, `static/uren/app.css` (design tokens), `static/uren/*.js`.
- `scripts/`: deploy, gate, test, backup and restore scripts.
- `deploy/`: Postgres init and secrets layout. `secrets/`, `backups/`, `data/`
  and `.env` are production data: never read, print or change them.

## Commands

```bash
make test      # unit suite against a throwaway Postgres in Docker
make e2e       # Playwright suite in Chromium (about 10 minutes)
make lint      # ruff
make gate      # full pre-push gate: lint, checks, tests, backup round trip, pip-audit
make deploy    # production redeploy: backup, build, health, preflight
```

Never point a test run at the production database. `scripts/test.sh` uses its
own container and network for exactly that reason.

## House rules

- **Ask before you build.** For a larger task, investigate first, ask all
  open questions in one round, then build. Deliver it complete; do not iterate
  in production.
- **Functionality never disappears.** `uren/tests/test_ui_inventory.py`
  records every action per screen. A UI change that drops one fails that test;
  do not "fix" the test by removing the entry.
- **Mobile first.** Design for 335 px (folded phone), check 680 px (unfolded:
  tablet mode from 640 px) and 1440 px. Navigation: tab bar under 640 px, rail
  640–900 px, drawer above 900 px. Keep help text behind `{% hulp %}` (?)
  buttons, not on the page. `uren/tests/e2e/test_ui_consistentie.py` checks
  touch targets, equal button heights and overflow.
- **Append-only stays append-only.** Audit events, time entry revisions,
  attendance observations, credit entries and policy versions are protected
  by database triggers. Do not weaken a trigger to make a feature work; the
  application role is deliberately unable to bypass them.
- **Money is never silent.** Never pay out more than the balance; money only
  goes through a payout round.
- **Before you deliver:** `make test` and `make e2e` green, `ruff` clean,
  `python manage.py makemigrations --check` clean, `CHANGELOG.md` and the docs
  updated.

## Git and release

- Commit, tag, push and deploy only when the owner asks for it explicitly.
- The only remote is `hdd` (a backup copy on a second disk). Push with
  `git push hdd main vX.Y.Z`.
- Never commit `.claude/`; stage with `git add -A -- . ':!.claude'`.
- Commit messages: Conventional Commits in Dutch, for example
  `fix: 2.1.1 — ...` or `feat: 2.2.0 — ...`, with the version in the subject.
- Version numbers: patch for fixes and dependency updates, minor for new
  features or migrations.
- `scripts/deploy.sh --yes` deploys without prompts; it refuses a dirty tree.

## Never

- Never log in as, change or delete the bootstrap admin account `beheer`.
- Never print secrets from `.env`, `secrets/` or backups.
- Never run `make reset`, `make disaster-restore` or anything else that
  deletes production data unless the owner asks for exactly that.
- Never replace `secrets/backup_encryption_key`: every existing backup
  becomes unreadable.

## KOZ Festival-app (branch `koz`)

This repository is now the KOZ Festival app: FeestBouwers is the hours module
(`uren/`) and the Django app `festival/` adds the start screen, tasks,
decisions and build lists. Read `docs/KOZ.md` first. It runs on Railway
(`docs/RAILWAY.md`); a push of `koz` to `github main` deploys.

- On Windows the gate is `scripts\koz_check.ps1` (tests, migration check,
  production dry run with `scripts/smoke.py`). Run it before every push and
  `scripts\koz_check.ps1 -Live` after. `make`/`scripts/gate.sh` need Linux.
- `festival/test_beveiliging.py` guards access on every route. A failure
  there is a security bug, not a test to adjust.
- `bezoekers/` is the visitor app on its own hostname (`docs/BEZOEKERS.md`).
  Everything in `bezoekers/urls_public.py` is open to the internet; data only
  leaves through `bezoekers/content.py`, field by field. The only routes there
  that write are `POST /api/telling` (anonymous counts, `bezoekers/counts.py`),
  `POST /api/push` and `/api/push/stop` (push subscriptions, `bezoekers/push.py`),
  `POST /api/feedback` (anonymous rating after a day, `bezoekers/feedback.py`),
  `POST /api/enquete` (anonymous festival survey, `bezoekers/survey.py`) and
  `POST /api/gebruik` (anonymous usage counts, `bezoekers/usage.py`),
  `POST /api/gevonden` (lost or found report with contact details, only the
  organisation reads it, `bezoekers/lost.py`).
  `bezoekers/test_publiek.py` guards that, same rule as `test_beveiliging.py`.
- `sponsoring/` holds sponsor packages, deals, the WeFact invoicing link and
  the free-ticket list (`docs/SPONSORING.md`), organisation only.
  `WEFACT_API_KEY` is a secret: only in the Railway environment, never in a
  message, log line or audit event. No test may reach the real WeFact
  (`sponsoring/conftest.py`).
- `festival/ai.py` calls Claude (Anthropic) to read riders and look up company
  details (`docs/BANDS.md`). `ANTHROPIC_API_KEY` is a secret like the WeFact
  key. What comes back is a proposal a person confirms; the module never
  saves anything itself. No test may reach the real service
  (`festival/conftest.py`).
- `festival/contact_api.py` (`POST /koppeling/contacten/`) is the one
  organisation route without a login: a bearer key (`CONTACTEN_API_KEY`, a
  secret like the other keys) may only add a contact or complete one; it
  never reads, overwrites or deletes.
  `festival/test_contact_koppeling.py` guards it, same rule as
  `test_beveiliging.py`.
- `festival/sharing.py` (`GET /delen/<token>/`) shows parts of the show days to
  people without an account; the token is the lock. Only what `_line` returns
  leaves: never organisers' names, never who ticked what (media do see who
  takes which shot). `festival/test_delen.py` guards
  it, same rule as `test_beveiliging.py`.
- `festival/transcribe.py` sends meeting recordings to AssemblyAI (EU endpoint)
  for transcription (`docs/OPNAME.md`). `ASSEMBLYAI_API_KEY` is a secret like
  the other keys. The audio is deleted after transcription. No test may reach
  the real service (`festival/conftest.py`).
- With `BACKSTAGE_HOST` set, the organisation screens live on their own
  hostname (`docs/BACKSTAGE.md`, `festival/backstage.py`); the crew app keeps
  hours and tasks. Login happens on the crew host only; a signed, single-use
  ticket bound to the browser carries the session over. No shared cookie.
  `festival/test_backstage.py` guards that, same rule as `test_beveiliging.py`.
- New files and templates may not use inline styles or scripts (strict CSP).
- The visible name is KOZ Festival; never reintroduce "FeestBouwers" in the UI.
