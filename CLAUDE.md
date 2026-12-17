# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

`kundali-report`: a Python CLI that computes a Vedic (Jyotish) natal +
Tajika varshaphala chart and renders it as a PDF and/or a self-contained
HTML report. Swiss Ephemeris, sidereal zodiac (Raman default, Lahiri
optional), whole-sign houses, mean lunar node. See README.md for the
feature list and USER_GUIDE.md for how the output is meant to be read.

## Commands

```bash
pip install -e .[dev]        # deps: pyswisseph, reportlab, cairosvg; dev adds pytest
python -m pytest tests/      # golden-value test suite
python -m kundali --date 1993-11-26 --time 22:03 --tz Asia/Kolkata \
    --lat 14.6197 --lon 74.8354 --ayanamsa raman --out /tmp/chart.pdf
python -m kundali.webapp --host 0.0.0.0   # mobile web GUI, port 8777
sudo ./scripts/quickstart.sh             # install as a Docker service (Pi-friendly)
sudo ./scripts/install-systemd.sh        # ...or straight onto the host, under systemd
```

`cairosvg` needs the cairo system library (`apt install libcairo2`).
There is no linter or formatter configured; match the existing style
(PEP 8, ~79 columns, module docstrings that state the module's contract).

## Architecture

The package is a layered pipeline: ephemeris → pure computation → rendering.

- `ephemeris.py` — **the only module allowed to import `swisseph`.**
  Everything takes/returns Julian Day (UT) floats and sidereal longitudes
  in degrees [0, 360). `set_ayanamsa()` must be called before any
  computation (the CLI does this once).
- `model.py` — static reference data (signs, nakshatras, dignities,
  natural friendships) and the `Chart` dataclass. Pure; no ephemeris calls.
- Pure computation over `Chart`/longitudes, one concern per module:
  `dasha.py` (Vimshottari + Mudda), `dasha_now.py` (running MD/AD/PD as of
  a date, plus the per-mahadasha navigation guidance the whole timeline
  is read with), `weekly.py` (one Monday-to-Sunday week as classical
  gochara: transits and the day-by-day Moon counted from the natal Moon,
  weighted by SAV, laid over the running dasha),
  `aspects.py` (whole-sign drishti), `yogas.py`, `varga.py`
  (D-9 / Shodashavarga + Vimshopaka), `maitri.py` (panchadha friendship),
  `avastha.py`, `ashtakavarga.py` (BAV/SAV + reductions), `bhav.py`
  (Bhav Chalit shift list), `panchanga.py`, `sadesati.py`,
  `varshaphal.py` (Tajika annual charts).
- `guidance.py` — inline "how to read this" prose per report section.
- Rendering: `diagrams.py` (North/South Indian charts, SVG → PNG),
  `report.py` (PDF via reportlab), `html_report.py` (single-file HTML that
  reuses the same computations and SVG geometry — keep the two in sync
  when adding sections).
- `cli.py` — argument parsing and `cast_natal()`, the single chart
  construction path for the whole tool. `__main__.py` delegates to it.
- `webapp/` — mobile-first web GUI, stdlib only, layered the same way:
  `store.py` (saved charts and saved places in one SQLite file + input
  validation + the sync schema and its triggers), `service.py` (record →
  JSON payload / report bytes), `geocode.py` (the optional city lookup),
  `vv.py` (version vectors and `decide()`, the verdict on two copies of
  a record - pure), `syncstore.py` (a store's shareable state out, another
  instance's state folded in, conflicts parked and resolved - no network),
  `peersync.py` (pairing, the exchange, the background loop - the
  carrying), `server.py` (`ThreadingHTTPServer`, JSON API + static
  shell), `static/` (no build step: hand-written HTML/CSS/JS, service
  worker, manifest). `geocode.py` and `peersync.py` are the only two
  modules that make an outbound call; a test pins that.

## Invariants and conventions

- **Golden tests**: `tests/test_charts.py` pins hand-validated values for
  three charts (lagnas, degrees, nakshatras, dasha dates, solar-return
  dates, yogas, DST correctness). A failure means the ephemeris contract
  drifted — do not "fix" expected values to make tests pass without
  understanding why they changed.
- **Ashtakavarga checksums**: per-BAV totals are fixed (Sun 48, Moon 49,
  Mars 39, Mercury 54, Jupiter 56, Venus 52, Saturn 39; SAV 337) and
  asserted on every run.
- Timezones are IANA names resolved via the standard library, so
  historical DST is applied correctly — never hand-roll UTC offsets.
- **The web app is a renderer, not a second implementation.** Every
  number it shows comes from the modules above; downloads call
  `report.py` / `html_report.py`. When adding a report section, add it
  to the PDF, the HTML report and `webapp/service.summary()` together.
- `server.run()` drains on SIGTERM/SIGINT: it stops accepting, waits up
  to `DRAIN_TIMEOUT` for in-flight requests (a PDF render takes seconds),
  then exits 0. Upgrades depend on it — keep new long-running work inside
  the request path so the `_inflight` counter sees it, and keep
  `stop_grace_period` in the compose file above `DRAIN_TIMEOUT`.
- `webapp/service.py` holds `_LOCK` around every computation because
  Swiss Ephemeris' sidereal mode is process-global — a concurrent
  lahiri request would otherwise poison a raman one. Keep new entry
  points inside that lock.
- `sadesati._spans` memoises the 90-year Saturn ingress scan, which
  dominated every render (a chart summary was 2.3s, of which 2.25s was
  this, scanned twice). It is keyed on the birth instant **and the
  ayanamsa name**, which the scan body never reads — the body reads the
  process-global sidereal mode the caller just set from it, so dropping
  the name from the key silently serves one ayanamsa's dates to another.
  A test pins that. `_raw_spans` re-sets that mode on hits as well as
  misses, so a cached call leaves the process exactly as a fresh one
  would. Cache derived-from-the-chart work this way rather than caching
  a whole payload: the reports mix natal values, which never change,
  with as-of-today ones, which must not be frozen.
- **Sync keeps two instances holding the same charts and places, and is
  three layers that must stay three.** `vv.decide()` is the whole verdict
  table and is tested case by case with no I/O - do not decide anywhere
  else. `syncstore.py` does what it says, in one `Store._tx()` transaction
  per merge. `peersync.py` only carries: one `POST /api/sync/exchange` in
  which the callee folds in the caller's state and answers with its own,
  so either half can be lost or repeated. Rules:
  - *Every write is counted by SQL triggers* (`store._migrate`), not by
    the code that writes, so a new write path cannot forget to. A sync's
    own writes run under `sync_local.applying`, inside the transaction,
    and are not counted. Adding a column a person can edit means adding
    it to `FIELDS`/`PLACE_FIELDS` (the triggers are generated from them
    - an existing database needs its `*_sync_update` trigger dropped and
    recreated in `_migrate`) and to `syncstore`'s `shown`.
  - *A conflict is parked, never guessed*: both copies stay as they are
    until a person picks one, and the pick is written at a version that
    has seen both **plus a bump of this instance's own counter**. That
    bump is deliberate (hostman's reference omits it): without it two
    people settling the same conflict differently, one on each side, end
    up with different records at an identical version, which nothing
    would ever notice.
  - *Sync moves stored records and computes nothing.* No `service.py`
    call, no geocode lookup; a chart's stored timezone arrives as stored.
    Arriving records go through `validate()` as a gate, and one that
    fails is skipped, not fatal. A test pins both.
  - *Records made separately that share a birth identity* (the rule
    `import_json` matches by) are folded into one under the smaller uid -
    `reconcile()` - and then compared like any pair. A chart does not
    reference a place, so the two kinds merge independently.
  - *All sync state is in the SQLite file* (`settings`, `sync_*`, the
    `uid`/`vv` columns): it must stay in `/data` and in the installers'
    backups, never in a file of its own. `uid` and `vv` stay out of the
    API dicts, the CSVs and the JSON backup. The migration is additive
    and idempotent, and old code still runs on a migrated file - keep
    that, because both installers roll back.
  - *No lock across the network*: not `service._LOCK`, not a SQLite
    transaction. The loop is a daemon thread outside `_inflight`; it must
    never be what a SIGTERM waits for. Pair/run/resolve are ordinary
    requests and are drained like any other.
  - *No authentication, like the rest* - do not add a pairing secret
    without adding real auth to everything. A copy of the database file
    shares its instance name and is refused as a peer (`SelfPeer`).
  - The GUI half is plain same-origin fetches, identical in a browser,
    the PWA and the Android web view: nothing about sync may be gated on
    `inApp()`, the Android app needs no change for it, and `/api/sync`
    is in `sw.js`'s `NEVER_CACHE` because a cached "synced a minute ago"
    is a lie. The conflict notice lives in the scrolling pane.
- **The web app is called Janma Kundali; the package and commands are
  not.** (It was called Jataka until v1.5 — that name should not come
  back anywhere.) "Janma Kundali" is the display name only: `<title>`,
  the manifest, the app bar, the PDF/HTML document title. The package
  (`kundali`), the console scripts (`kundali-report`, `kundali-web`), the
  database filename, the install paths, the Docker volume and the systemd
  unit deliberately keep the `kundali` name, because deployed instances
  depend on them. Do not "finish" the rename without a migration path in
  both installers. The same words are also domain vocabulary inside a
  report, which is why the rename cost nothing there.
- **The GUI is an app shell, not a scrolling document.** `body` is a flex
  column sized with `100lvh`; the app bar and the tab bar are in-flow
  children pinned to its ends, `main` is the only scrolling box (which is
  why navigation resets `view.scrollTop`, not `window.scrollTo`), and the
  floating add button lives in the shell rather than inside a view that
  would scroll it away. Nothing bottom-anchored may go back to
  `position: fixed`: in an installed iOS PWA the fixed viewport is one
  status bar shorter than the screen, so `bottom: 0` landed at 812pt of an
  iPhone 16 Pro's 874pt and the tab bar floated over a 62pt dead strip.
  `100lvh` is the whole screen and holds still across keyboard and toolbar
  changes; CountRoster's shell is the reference implementation.
- `/` is served cache-first by the service worker, so a change under
  `webapp/static/` only reaches an installed app if `SHELL` in `sw.js` is
  bumped in the same commit.
- Branding lives in `webapp/static/`: `icon.svg` is the app mark (also
  rasterised for the PWA icons), `dev-badge*.png` the developer badge.
  The version shown in the app header comes from `/api/health`, i.e.
  `kundali.__version__` — the same string stamped into the PDF footer and
  the HTML report, so a document always names the build that made it.
- **The version assembles itself; do not hand-write one.** The scheme is
  SandHarbor's calendar one: `YEAR.MONTH.PATCH`, where YEAR.MONTH is the
  month of HEAD's commit - its *committer* date, in the committer's own
  timezone (`git log -1 --format=%cI`, first 7 chars) - and PATCH is the
  commit count, so every commit is a patch release. There are no
  constants to bump: the line moves when a commit lands in a new month,
  and a rebuild of an old tree still reports what it shipped as. Never
  read it from the build clock (an unstamped tree with no git is the one
  exception, and it reports patch 0). `kundali/version.py` is the only
  place it is worked out - `pyproject.toml` is `dynamic` and reads
  `kundali.__version__`; `scripts/version.py [--patch|--date]` prints it.
  Keep the month unpadded: PEP 440 normalises `2026.08` to `2026.8`. Each
  half resolves in this order: `$KUNDALI_VERSION_PATCH` /
  `$KUNDALI_VERSION_DATE` (YYYY-MM) -> git in the checkout -> what a
  build recorded (an unpacked sdist's `PKG-INFO`, else the installed
  metadata; its patch only under its own month) -> patch 0 under the
  build clock's month. That last-resort 0 is
  deliberate: a shallow clone must not report a number that is too small.
  The Docker build has no `.git` (see .dockerignore), so
  `scripts/quickstart.sh` writes both into `.env` and compose passes them
  as build args; `scripts/install-systemd.sh` exports them before pip
  builds, and the release workflow stamps them into the wheel and the
  APK - keep those chains intact when touching any of these files.
- **The Android app (`apps/android`) is a thin client and stays one.**
  It is the web app in a web view (Kotlin; `:core` holds every decision,
  JVM-tested, `:app` is platform glue — see `apps/android/README.md`).
  Never port computation to it: CPython + pyswisseph + cairo on a phone is
  out of scope, and a second implementation would break "the web app is a
  renderer". The page talks to it only through
  `apps/android/app/src/main/assets/kundali-bridge.js`, which catches the
  `<a download>` blob clicks `download()` in app.js makes - keep saving
  that way - and defines `window.kundaliApp`. Anything the page shows only
  in the app must be gated on that (`inApp()`), so a browser is unchanged;
  `tests/test_android_bridge.py` pins both halves. Its icons are generated
  from `webapp/static/icon.svg` by `scripts/android_icons.py` (re-run it
  when the SVG changes; `tests/test_android_icons.py` checks drift).
  `.dockerignore` keeps `apps/` out of the image, and setuptools only
  packages `kundali*`. Gradle there: `./gradlew :core:test :app:lintDebug
  :app:assembleRelease`.
  Its configuration is an ordered list of servers (`core/ServerList`, one
  active), and it fails over between them by itself: `core/Failover` is the
  whole policy (15 s probes of `/api/health` through `core/ServerProbe` and
  `Health`, two failures in a row, list order, no automatic fail-back -
  `FAIL_BACK` - and "none reachable" announced once), with no threads or I/O,
  and `core/FailoverJournal` keeps the last 20 events. `MainActivity` only
  runs the clock, the probes and the switch; it probes only while on screen.
  It needs nothing from the server beyond `/api/health`, so failover is not
  sync: keep the two servers paired (`peersync.py`) for them to hold the
  same charts.
- Releases: `.github/workflows/release.yml` publishes the sdist, the wheel,
  `janma-kundali.apk` (a fixed name: `releases/latest/download/` links
  depend on it) and `SHA256SUMS`, for tag `v<version>`, and only when
  `CHANGELOG.md` has a `## v<version>` section; new work goes under
  `## Unreleased` until a release is cut.
- The web app adds no dependencies (stdlib `http.server` + `sqlite3`;
  `cairosvg`, already required, rasterises the PWA icons) and no
  frontend build step. Keep it that way.
- Two installers, both idempotent, both backing up the database before an
  upgrade and rolling back on a failed health check. Each must keep
  working when piped from curl *and* when run from a checkout:
  `scripts/quickstart.sh` (the headline one-liner: installs Docker if
  missing, builds the image, runs Compose; it exits early when the built
  image already matches the running one, smoke-tests a new image in a
  throwaway container before swapping, and keeps the previous image as
  `kundali-web:prev` to roll back to) and `scripts/install-systemd.sh`
  (the non-container path: a venv per build under `$PREFIX/venvs` with
  the `$PREFIX/venv` symlink swapping between them, because a venv can
  never be moved — console scripts hardcode their path).
  `deploy/*.service` are the reference units and DEPLOYMENT.md the
  operator doc; keep them in sync when paths or the unit change.
- `Dockerfile` / `docker-compose.yml` are the container path: two stages,
  unprivileged uid 10001, read-only rootfs, and **all** state in `/data`
  (plus `/tmp` for PDF scratch). Keep that true — a feature that writes
  anywhere else breaks `read_only: true`. The venv is built and copied at
  the same path (`/opt/venv`) for the reason above. The compose project
  name is pinned (`name: kundali`) so the data volume is
  `kundali_kundali-data` regardless of the checkout directory; the
  published address comes from `KUNDALI_BIND`/`KUNDALI_PORT` (a `.env`
  the installer writes), not from edits to the compose file.
- The web app has no authentication on purpose (trusted-network tool,
  binds 127.0.0.1 by default). Don't bolt on half of an auth system;
  if it ever needs one, it needs the whole thing.
- Coordinates are explicit inputs by design and the CLI has no lookup at
  all - `--tz` stays required there. The web app's **Places** tab (a
  `places` table in the same SQLite file, no computation attached) and
  `webapp/geocode.py` are the one exception, and a narrow one: a single
  outbound GET (the only call to the internet; `peersync.py` calls the
  one paired instance and nothing else), only when someone searches or
  saves a chart whose zone is not known yet, only when
  `$KUNDALI_GEOCODER` is not `off`, and every form still works with the
  lookup dead. Keep it that way - no background
  lookups, and never make an already-saved chart depend on a network call.
- **The timezone is inferred from the birthplace, never asked for and
  never guessed.** A picked place or search hit brings its own zone;
  typed coordinates get one from the index; `server._with_timezone`
  resolves a missing zone once, on write, and stores it, so a lookup that
  answers differently later cannot move a saved chart. When it cannot be
  established the GUI shows the field again and the API returns 400.
  Do not add an offline fallback: nearest representative city in the tz
  database's own table - the only stdlib option - puts Sirsi in
  Asia/Colombo and Mumbai in Asia/Karachi, both half an hour out, which
  is the exact error class this tool exists to prevent. A test pins that
  geocode.py never reads zone.tab.
- The GUI shows the resolved zone and where it came from, with a Change
  link. That is deliberate: it is the one inferred value a wrong answer
  silently ruins a chart with, so it stays visible and overridable.
  `renderTz()` updates the box in place - never re-render it wholesale,
  because it is reached by tabbing out of a coordinate field (which
  fires a lookup) and a replaced input eats what is being typed.
- **Deliberately out of scope** (see README "Scope, honestly stated"):
  Shadbala, divisional charts beyond what varga.py implements, full
  Panchavargiya Bala. A partial implementation that emits numbers
  disagreeing with standard software is worse than none — don't add
  these piecemeal.
- Interpretive text (guidance.py, dasha_now.py counsel) is rule-based and
  classical in framing: themes and cautions, not event predictions. Keep
  that register when editing.
