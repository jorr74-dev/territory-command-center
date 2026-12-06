# Algorithm and Data Contract

## Authority hierarchy

1. ACT territory groups define the geographic/contact universe.
2. The Shipping-backed territory master defines base current/open membership. Documented operator-confirmed out-of-report accounts are explicit non-route supplemental current rows until reconciled into source systems.
3. The canonical multi-year analysis defines included sales and annualized/TTM A/B/C tier. New-ledger overlay YTD adds supplemental current sales outside that included analysis total. The older running ledger remains visible as superseded evidence, not financial authority.
4. ACT-only group contacts are O opportunity/review candidates and contribute zero current sales.
5. Routing selects from the canonical account union; it cannot redefine membership or sales.
6. `COMP` is a separate external-evidence prospect class. It never changes Shipping membership, A/B/C tier, current sales, penetration, or cadence totals.
7. `WHOLESALE` is a separate named-house hunt class. It is not COMP, not a revenue tier, and never changes Shipping membership, A/B/C, current sales, penetration, or cadence totals.

## Identity and non-additivity

- Matched accounts use ACT contact GUID as the stable key.
- Unmatched Shipping rows use a deterministic `shipping:<normalized account name>` key.
- Multi-group membership is retained.
- Flexible accounts appear in every valid route-zone roster but once in management totals and once per combined trip.
- Route-only branches, headquarters, anchors, opportunities, and event stops never duplicate parent sales.

## Tier rules

- A: annualized or rolling-12-month sales of $8,000 or more.
- B: $3,000 through $7,999.99.
- C: positive sales below $3,000.
- NO SALES: zero sales, separate from C.
- O: opportunity/review candidate, not a revenue tier.
- COMP: competitor-backed zero-sales prospect, not a revenue tier. Publication requires at least two independent first-party competitor-locator signals for one physical store and no verified current-account match.
- WHOLESALE: named wholesale hunt, not a revenue tier and not COMP. Publication is operator-named houses only. Shipping-current matches stay on A/B/C and never publish here.

## Competitor-backed prospecting

- Competitor evidence reads public first-party retailer locators for Arturo Fuente, Padrón, and Rocky Patel in Arizona, California, and Colorado through HTTPS allowlisted hosts with bounded response sizes. Google and Yelp are never COMP sources.
- Evidence is retained with brand, locator ID, source URL, coordinates, and observation time.
- A refresh must meet per-source minimums and cannot collapse below half of the prior source count; semantic failures preserve the last good cache rather than publishing an empty fresh snapshot.
- Physical-store clustering requires close coordinates plus compatible name or street-number evidence; nearby unrelated stores must not merge.
- Verified Shipping-current matches are excluded. A similar current identity at a different address fails closed instead of publishing automatically.
- Operator-confirmed closed, moved, or declined stores are excluded from `COMP` publication and remain excluded on later locator refreshes until the exclusion is removed.
- A match to an ACT-only `O` record remains eligible and is labeled `ACT O MATCH`; external evidence outranks the dirty-database label without changing ACT.
- COMP Territory labels are Arizona, Southern California, Northern California, and Colorado. Arizona geography remains literal: Phoenix Metro, Tucson, Prescott / Northern Arizona, and Arizona — Other. California splits at latitude 35.5 (south of 35.5 is Southern California). L.A. and San Diego are route zones, not COMP Territory labels.
- `COMP` defaults on for the prospecting map while ACT-only `O` defaults off. Filters use literal text and never color alone.
- `COMP` rows have zero sales and remain outside current-account reconciliation, cadence debt, and automatic trip selection.

## Wholesale hunt

- Named houses only, listed in `config/wholesaler_targets.json`. Do not scrape competitor retail locators into this class.
- `WHOLESALE` is a separate Account-classes filter from `COMP` and from A/B/C. Management can parse current accounts, competitor retail, and wholesalers independently.
- `WHOLESALE` defaults on with A/B/C/COMP. ACT-only `O` remains default-off.
- Shipping-current matches never publish as `WHOLESALE`; they stay on their A/B/C/NO SALES class.
- ACT-only matches are labeled `ACT O MATCH` and are hidden from the ACT O cleanup layer so they do not appear twice.
- `WHOLESALE` rows have zero sales and remain outside current-account reconciliation, cadence debt, and automatic trip selection.

## Trip selection

The normal operating week is four field days, Tuesday through Friday, targeting five accounts per day. It is a default, not a hard calendar rule. Valid exceptions include Monday starts, Sunday or Monday returns, Saturday events/festivals, open-jaw travel, and other territory constraints. Daily count may fall below five when geography, appointments, airport timing, or event schedules require it. Phoenix usually remains a four-day field window because driving is heavier, the account count is smaller, and available field time is limited.

1. Locked appointments/manual inclusions consume capacity first.
2. Route-eligible A accounts receive protected coverage.
3. Route-eligible B accounts receive regular coverage.
4. Current accounts that were A/B in 2024 or 2025 remain protected/recovery candidates even when current annualized pace is C.
5. Remaining C accounts rotate deterministically by cycle index to fill remaining capacity.
6. O accounts are excluded unless opportunity slots are explicitly requested.
7. Call-only and unmapped out-of-master supplemental accounts remain visible in management totals but are excluded from normal routing, Monday territory-call scopes, and field-cadence workload. Operator-confirmed field overlay accounts with ACT coordinates are route-eligible C-rotation stops (not every-trip A/B protection unless historically A/B).
8. Missing-coordinate rows remain visible but cannot enter a route until located.
9. Matched open ACT Meetings inside the selected territory and trip-date window are automatic hard inclusions; the user cannot accidentally deselect them.
10. Each automatic meeting remains locked to its exact local appointment date. Manual inclusions consume remaining trip capacity but do not acquire a fake appointment date.

Every selected row carries literal A/B/C/NO SALES/O and a plain-English selection reason.

## ACT schedule

- Schedule ingestion uses ACT Web API `GET /api/tasks` only and is scoped to the operator's ACT owner ID (`TCC_ACT_OWNER_ID`) plus a bounded UTC window.
- Meetings are field appointments and consume the five-account daily target; Calls and To-dos remain visible but do not consume field capacity.
- Appointment display time is converted from ACT UTC to the matched account's territory time zone (California, Colorado/New Mexico, or Arizona).
- Every task retains its ACT activity ID and contact ID. Unmatched tasks remain visible as review items and are never silently attached to an account.
- The schedule cache contains no bearer token or password and is written atomically.

## Field-visit history and cadence

- ACT note ingestion uses `GET /api/contacts/{id}/notes` only, limited to Shipping-current accounts with a matched ACT contact ID.
- A note counts as a verified field visit only when its normalized text begins with explicit in-person language: “Met with,” “Visited,” “Stopped by/in,” “Saw,” or “I met with.”
- “Spoke with,” appointment-setting notes, Calls, To-dos, generic meeting references, and ambiguous prose do not count as field visits.
- The note's ACT `displayDate` is authoritative and converts to the matched account's territory-local date. The note ID and exact evidence remain attached for audit.
- Normal field cadence is universal: every current A/B/C account is targeted about every six weeks (42 days). A/B/C remains sales/selection priority; it does not change the normal visit interval.
- Coverage states are literal: `NO VERIFIED VISIT`, `OVERDUE`, `DUE ≤30D`, and `COVERED`. Opportunity records do not enter current-account cadence totals.
- Annual field-day estimates assume five accounts/day and show four-day trips only as the normal baseline; supported calendar exceptions remain valid.
- Trip selection consumes coverage state: unverified, overdue, and due-soon C accounts outrank ordinary deterministic C rotation.
- Weekly OUT/BACK classification uses the synced ACT Sunday territory cache. Raw ACT titles and task IDs remain visible; `config/territory_overrides.json` is authoritative for operator-confirmed corrections; the annual weekly-territory workbook supplies fallback weeks and historical expense/overlay evidence. Out-of-territory event weeks (trade shows, factory visits) and other corrected non-Arizona territories remain road weeks even when the raw ACT title begins with `AZ`. `AZ/NM` and `AZ/Vegas` titles are Arizona home weeks with a two-day excursion overlay; they do not consume a dedicated outbound rotation week. A local override may still preserve a historical full Albuquerque week as booked `OUT`. ACT visit notes enrich account and field-day counts but do not decide road/home state.

## Routing

- Start and finish are independent anchors.
- The optimizer builds a fixed-endpoint open path; it never silently adds a return leg.
- Default offline mode uses great-circle distance.
- Optional road mode uses HTTPS OSRM traffic-free distance matrices.
- OSRM matrices are validated, cached atomically, and reject unreachable/null legs; no missing leg becomes zero/free distance.
- Road-service failures preserve the selected stop roster and block the road result. The user may explicitly switch to geographic baseline mode.
- Daily partitioning preserves route sequence and enforces stop capacity.
- San Diego house-base trips are not modeled as one synthetic SAN loop: arrival day is SAN → field stops → field-base house; middle days are house loops; departure day is house → field stops → SAN. The flight-day roster is constrained to the southern corridor so the optimizer cannot satisfy fixed endpoints by detouring north past the house.
- House-base mileage includes each day's start leg, inter-stop legs, and final leg back to the house or airport.
- Appointment-aware partitioning rejects out-of-window locks, unknown route accounts, duplicate route accounts, and any day whose locked meetings exceed capacity.

## Forward territory calendar

- Refresh reads the operator's full-year ACT tasks with GET only, extracts recognized Sunday To-dos in Arizona local time, applies immutable local corrections, and atomically caches the result. Existing synced markers remain `BOOKED`; the planner never writes projected weeks or corrections to ACT.
- Source provenance is literal: `ACT BOOKED`, `LOCALLY CORRECTED`, `WORKBOOK FALLBACK`, or `ACT CONFLICT`. Multiple ACT markers on one Sunday produce a visible review issue rather than a silent choice.
- The latest exact out/back/out/back/out/out/back block anchors rhythm. Missing weeks are `PROJECTED` from that seven-week cycle.
- Projected OUT weeks rotate Northern California → San Diego → Colorado → Los Angeles. Booked out-of-territory event weeks and other exceptions remain untouched and are flagged when they break normal rhythm. Projected weeks never invent a dedicated New Mexico or Las Vegas outbound week.
- Arizona home weeks expose three planner choices: stay in Arizona, Arizona + two-day Las Vegas, or Arizona + two-day New Mexico. Las Vegas has one current open account (configured privately); remaining Vegas capacity is prospecting. New Mexico uses the current NM roster for two days only. None of these choices consume or shift a dedicated outbound week.
- Coverage pressure is projected to each week's Saturday using the universal 42-day cadence. Los Angeles and San Diego use their literal route-zone memberships; a flex account's membership can count in either mode.
- Open ACT Meetings are counted inside the assigned Sunday–Saturday week and mapped to the matching territory.
- Christmas and New Year's weeks default to `VACATION` at home. Those weeks pause both rhythm and road rotation; postponed trips resume in January. An explicitly booked marker still wins. Other major holiday collisions are flagged, never silently moved. The current set covers New Year's Day, Memorial Day, Independence Day, Labor Day, Thanksgiving, and Christmas Day.
- Normal OUT-week handoff uses Tuesday–Friday as the Trip Builder default. The user can still change dates/days for Monday starts, Saturday events, Sunday/Monday returns, and other exceptions.

## Monday call day

- Monday has two systematic scopes: call the territory assigned for next week to finish planning, and call the territory visited three weeks earlier for follow-up. The current week is already considered planned from the previous Monday.
- Current accounts in either scope form the systematic target roster. Los Angeles and San Diego use literal route-zone membership; Arizona includes Phoenix, Tucson, the Las Vegas current account, and ungrouped/home coverage. Vegas ACT-group `O` rows stay off the Monday book.
- An account in both scopes appears once as `NEXT-WEEK PLANNING + 3-WEEK FOLLOW-UP`.
- Every open ACT Call already on that Monday remains visible. Calls outside the two systematic scopes are labeled `EXISTING OVERFLOW / BACKLOG`, not deleted or treated as bad data.
- Missing systematic accounts are labeled `UNSCHEDULED TARGET`. The surface is read-only and does not create, move, clear, or delete ACT activities.
- Scheduled load assumes the normal ten-minute Call duration for workload display; it does not alter ACT times.
- Slot auditing parses ACT local times, detects duplicate calls in one slot, and flags any minute outside the normal `:00`, `:10`, `:30`, `:40` pattern.
- The practical-window optimizer generates collision-free ten-minute slots only when the whole Call fits between the selected start and end times.
- Capacity priority is dual-purpose overlap → next-week planning → three-week follow-up → overflow/backlog ordered by A/B/C and current sales. Existing scheduled calls become `KEEP MONDAY`, missing systematic targets become `ADD MONDAY`, and calls beyond capacity become `DEFER / REVIEW`.
- Optimized times and actions are recommendations/export data only. They never mutate ACT.
- Arizona home-week Monday Calls also expose a read-only numbered dump board (Phoenix metro current vs hold; O held; 4×4 week; no ACT writes).

## Trip readiness

- Only future `OUT` weeks enter the road-warrior checklist. ACT remains the calendar and the surface never books, cancels, or changes travel.
- Road weeks require explicit `CONFIRMED` evidence for flight, hotel, and ground transport. Missing evidence produces `TRAVEL NOT READY`; projected territory produces `TERRITORY PROJECTED` even if reservation evidence exists.
- ACT Meetings, 42-day coverage workload, Sunday events, and territory provenance remain visible beside travel evidence.
- The private cache accepts only week, kind, status, provider, date/time, source, and evidence fields. Confirmation codes, credentials, payment data, and mailbox tokens are discarded by the loader.
- Starred reservation mail is the preferred evidence source when an authenticated mailbox is available. No reservation is inferred from territory plans alone.

## Southern California deployment comparison

- The comparison evaluates exactly four modes: SAN → SAN, BUR → BUR, SAN → BUR, and BUR → SAN.
- Every mode receives the same deduplicated selected account roster, capacity, C-rotation cycle, opportunity slots, and locked stops.
- Each mode retains its exact start and end airport anchor; open-jaw modes never receive a synthetic return leg.
- Ranking uses the current traffic-free geographic baseline only. Airfare, flight times, airport buffers, hotels, appointments, opening hours, and live traffic remain explicit later decision layers.
- The page exposes every mode's route sequence and export; the lowest-mile baseline is a recommendation, not an automatic booking decision.

## Reconciliation release gate

The dashboard displays PASS/FAIL plus exact differences for:

- Canonical current count versus Shipping-master rows.
- Canonical current sales versus confirmed multi-year-analysis YTD plus new-ledger overlay YTD.
- New-ledger overlay rows are supplemental current and outside included analysis total. Overlay YTD is not written into CURRENT_ANALYSIS. Call-only overlay rows are not route-eligible. Overlay rows that are not call-only become route-eligible C-rotation stops only when ACT-linked with territory and coordinates (the sample field-stop account is). They are not every-trip A/B protection unless historically A/B.
- Shipping-master name-set equality and canonical current-master sales.
- Included 2024, 2025, and 2026 totals; explicit exclusions; and confirmed out-of-master sales.
- Locked special-account exact-once integrity (identities and amounts are operator-private configuration).
- A/B/C/NO SALES tier coverage and locked threshold correctness.
- Action-queue counts and manual-adjustment uniqueness.
- Route-eligible plus excluded partition versus current-account count.
- Opportunity sales equal to zero.
- Canonical account-key uniqueness.

A failed invariant is visible; it is never silently treated as normal.

## Security boundary

Version one is local and read-only. ACT integration uses authorization plus GET requests only. No dashboard control performs POST, PUT, PATCH, DELETE, merge, reschedule, tier change, or customer-record mutation.

## Private data boundary

Account-specific identities (confirmed chain satellites, call-only accounts, reviewed manual-net sources, locked special-account amounts, do-not-route lists, the ACT owner ID, and home/field-base anchors) are operator-private. They are supplied through `config/private_identities.json`, `config/reps.json`, and `TCC_*` environment variables. Every such value in this repository is fictional sample data.
