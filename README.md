# Territory Command Center

A local, **read-only** Streamlit dashboard that turns a field-sales territory into
daily decisions: who is current, who is slipping, who to see next, what a trip
should look like, and whether the numbers reconcile.

It was built for a regional sales manager covering a multi-state territory
(Arizona, California, Colorado, New Mexico, Las Vegas) out of an ACT! CRM
database, a shipping-backed account master and a running sales ledger. The
dashboard never writes to the CRM; it only reads, reconciles and recommends.

> **Sample data notice.** This repository is published as a code portfolio.
> Every customer name, store, wholesaler, street address, person, phone/email,
> dollar amount and CRM identifier (GUIDs, database names, booking codes) in the
> source, tests and `config/` files is **fictional sample data**. No live CRM
> credentials, customer records, sales files or caches are included, and none
> are needed to run the test-suite.

## What it does

| Surface | Purpose |
| --- | --- |
| Cockpit | Source freshness, headline sales, and live PASS/FAIL reconciliation checks |
| Map | Every account as a literal `A/B/C/NO SALES/COMP/WHOLESALE/O` pin (text label, never colour alone) |
| Accounts / Account 360 | Shipping identity and CRM identity shown side by side, never silently merged |
| Sales Trends | Three-year tier path (2024 → 2025 → YTD → annualized pace) and auditable growth / decline / lapsed / reactivated / dormant queues |
| Prospecting | Competitor-backed prospects (`COMP`), named wholesale hunt (`WHOLESALE`), CRM-only cleanup queue (`O`), Las Vegas opportunity layer |
| Coverage | Six-week field cadence from verified in-person visit notes, coverage debt, workload |
| Forward Calendar | Out/back travel rhythm synced from CRM Sunday markers, with local corrections, holidays and projections |
| Trip Readiness | Fail-closed checklist per road week: territory, appointments, flight, hotel, ground transport |
| Monday Calls | Reconciles scheduled calls against next-week and three-week scopes; builds a collision-free call plan |
| Schedule | Read-only upcoming CRM activities in territory-local time with daily field capacity |
| Trip Builder | Appointment-aware multi-day routing with protected A/B coverage, rotating C coverage and explicit opportunity slots |
| Deployment Compare | Ranks four airport start/end modes against one identical roster |
| Data Quality | Missing coordinates, match review, ungrouped accounts, quarantined ledger rows |
| Rep Mode | One-page Tue–Fri plan for another rep's metro, with rep-safe exports (tier labels only, no dollars) |

Design rules that run through all of it:

- **Authority hierarchy.** CRM groups define geography, the shipping master
  defines current membership, the canonical multi-year analysis defines sales and
  tier. A lower source can never silently override a higher one.
- **Non-additivity.** Accounts that sit in several route zones, chain satellites
  that order through a parent, and prospects never duplicate sales.
- **Fail closed.** Ambiguous matches, unreachable road legs, malformed caches and
  unreconciled ledger rows are quarantined and shown, never guessed.
- **Read-only CRM.** Authorization plus `GET` requests only.

`ALGORITHM_CONTRACT.md` is the precise specification of those rules.

## Architecture

```
app.py                       Streamlit UI: tabs, filters, exports (logic lives in the package)
refresh_data.py              CLI: validate local inputs, then GET-only CRM refresh into JSON caches
refresh_competitors.py       CLI: refresh public brand store-locator evidence
rep_mode.py                  CLI for Rep Mode
launcher.py                  Reuse-or-start launcher for the local server
territory_command_center/
  sources.py                 Excel master/ledger + cached CRM group loaders
  act_client.py              CRM Web API client (authorize + paginated GET, atomic cache writes)
  data_model.py              Canonical account table (one row per account, stable keys)
  sales_history.py           Multi-year analysis loader, tier thresholds, action queues
  new_ledger_overlay.py      Cents-exact overlay of accounts outside the master, with row quarantine
  reconciliation.py          Release-gate invariants (PASS/FAIL with exact differences)
  coverage.py, cadence.py    Verified-visit extraction, cadence states, trip candidate selection
  forward_calendar.py        Travel rhythm inference and projection
  territory_sync.py          Sunday-marker classification, overrides, provenance
  monday_calls.py, call_day_optimizer.py, arizona_call_board.py
  routing.py, osrm_client.py Fixed-endpoint open-path routing; optional cached OSRM road matrices
  az_excursions.py, deployment.py, trip_readiness.py, trip_handoff.py, schedule.py
  competitor_refresh.py, competitor_opportunities.py, wholesaler_opportunities.py
  rep_mode.py                Rep planning engine and rep-safe renderers
  private_identities.py      Operator-private identities (fictional defaults, overridable)
  quality.py, freshness.py, metrics.py, presentation.py, geocode_overrides.py, operator_config.py
config/                      Small FICTIONAL example configs (see below)
tests/                       pytest suite, including Streamlit AppTest smoke tests
```

Data flow: local Excel/CSV sources and JSON caches → canonical account table →
overlays (new ledger, geocode overrides, live tiers) → metrics / queues / routing
→ Streamlit views and CSV exports. Network access is confined to
`act_client.py`, `osrm_client.py`, `competitor_refresh.py` and the Rep Mode
reader, and each of them is faked in the tests.

## Run

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m streamlit run app.py  # http://127.0.0.1:8512
```

The repository ships no source data, so out of the box the app starts and
reports `DATA LOAD FAILED` with the missing path. That is the intended
fail-closed behaviour. To run it against your own data, point the `TCC_*`
variables at your files:

| Variable | Meaning (file defaults live under the git-ignored `data/private/`) |
| --- | --- |
| `TCC_MASTER_PATH`, `TCC_LEDGER_PATH` | Shipping-backed account master and sales ledger workbooks |
| `TCC_SALES_HISTORY_MANIFEST` | Manifest of the canonical multi-year analysis |
| `TCC_NEW_ACCOUNTS_PATH`, `TCC_TRANSACTIONS_PATH`, `TCC_REPORT_STATE_PATH` | New-ledger overlay inputs |
| `TCC_WEEKLY_TERRITORY_PATH`, `TCC_ACT_GROUPS_PATH` | Weekly territory workbook, CRM group map |
| `TCC_HERMES_ENV` | `.env` file holding `ACT_USERNAME`, `ACT_PASSWORD`, `ACT_DATABASE`, optional `ACT_API_BASE` |
| `TCC_ACT_OWNER_ID` | CRM user GUID whose schedule is read (the built-in default is a non-functional placeholder) |
| `TCC_HOME_ANCHOR` | `lat,lon` of the home base used for home-week loops (defaults to central Phoenix) |
| `TCC_SAN_DIEGO_HOUSE_CONFIG` | JSON `{label, latitude, longitude}` for the private field-base anchor |
| `TCC_PRIVATE_IDENTITIES` | JSON overriding the sample identities in `private_identities.py` |
| `TCC_REP_EXCLUSIONS`, `TCC_VEGAS_OPEN_ACCOUNT`, `TCC_SERVICE_PYTHON` | Optional overrides |

Cache locations (`TCC_GROUP_CACHE`, `TCC_TASK_CACHE`, `TCC_NOTE_CACHE`,
`TCC_TERRITORY_CACHE`, `TCC_COMPETITOR_CACHE`, `TCC_TRAVEL_CACHE`,
`TCC_OSRM_CACHE`) default to `data/`, which is git-ignored.

Refresh commands (both are read-only against external systems):

```bash
python refresh_data.py                  # CRM groups, schedule, notes, territory calendar
python refresh_data.py --validate-only  # check local ledger inputs only; no network, no cache writes
python refresh_competitors.py           # public first-party brand store locators (AZ + CA + CO)
```

Rep Mode from the CLI:

```bash
python rep_mode.py "help me with Alex in Dallas next week"
python rep_mode.py --rep "Morgan Lee" --area atlanta --week 2026-11-02 --out reports/
```

## Configuration files

Everything in `config/` is an invented example showing the schema:

- `reps.json`: reps, territories, metro definitions and do-not-route `exclusions`.
- `territory_overrides.json`: human corrections to weekly territory markers.
- `geocode_overrides.json`: reviewed coordinates/addresses by account key.
- `competitor_exclusions.json`: stores that must never publish as `COMP`.
- `wholesaler_targets.json`: named wholesale houses for the `WHOLESALE` layer.
- `private_identities.json` (optional, git-ignored): real account-specific
  identities for a live deployment; see `territory_command_center/private_identities.py`.

## Tests

```bash
python -m pytest -q tests
```

The suite is hermetic: fixtures are built in temporary directories and all
HTTP is faked. Two tests are opt-in integration gates against a private live
deployment and are skipped unless their environment variables are set
(`TCC_LIVE_RECONCILIATION_EXPECTATIONS`; `TCC_LIVE_LEDGER_PATH` with
`TCC_LIVE_LEDGER_KNOWN_TIERS`). The locked values they compare against are
deliberately kept out of the repository. Run the rest of the suite without
`TCC_PRIVATE_IDENTITIES` set, because the fixtures use the sample identities.

## Security and privacy boundary

- No credentials, tokens or API keys are stored in the repository. CRM
  credentials are read at runtime from a local `.env` that is git-ignored.
- The CRM integration performs authorization and `GET` only. No control issues
  `POST`, `PUT`, `PATCH`, `DELETE`, merge, reschedule or tier changes.
- Caches never contain bearer tokens or passwords; the travel cache discards
  confirmation codes and payment data on load.
- Rep-facing exports carry tier labels only; account dollars are confined to
  the explicit manager export.

Brand names in the competitor-locator code (Arturo Fuente, Padrón, Rocky Patel)
refer to those brands' public store locators.
