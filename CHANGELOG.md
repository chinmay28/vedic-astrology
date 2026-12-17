# Changelog

Releases are `vYEAR.MONTH.PATCH` — a calendar version, where YEAR.MONTH is the
month of the release's commit and the patch number is the repository's commit
count, so `v2026.11.42` is the 42nd commit, made in November 2026. See
[`kundali/version.py`](./kundali/version.py). The package itself reports the
same number without the `v` (`kundali-report 2026.11.42`, PEP 440).

Each section below is the body of the corresponding GitHub release. A heading
must name the tag exactly — a tag whose commit builds a different version is a
tag that shouldn't be published — and the release workflow publishes only a
commit whose own version has a section here. To cut a release, rename
`## Unreleased` to the version that commit builds (`python3
scripts/version.py`, with a `v`) in the commit itself.

## v2026.12.32

### Android app

- **More than one server, and failover between them.** *App settings →
  Connect to a server* is now a list: add servers (each with an optional
  name), edit them, move them up and down, remove them, and tap one to use it
  now. The order is the order the app tries them in. A phone set up with one
  address keeps it as the first and only entry.
- **If the server in use stops answering, the app moves to the next one that
  does** — checked every 15 seconds while the app is on screen (never in the
  background), and only after two failed checks in a row, so a dropped packet
  does not move you mid-edit. It opens the new server's start page, says so at
  the bottom of the screen and in a notification on the new *Server failover*
  channel (the permission is asked for when you save a second server), and
  does not switch back by itself when the first one returns: pick it in the
  list. When no server answers, the app says so once and keeps trying all of
  them.
- **Failover history** (from the server list, or the notice itself) keeps the
  last 20 automatic switches with when, from where, to where and why ("timed
  out", "connection refused", "HTTP 503", "not a Janma Kundali server"…).

## v2026.12.31

### Sync

- **Two Janma Kundalis can be kept the same.** *Data & backup* has a new
  *Sync with another Janma Kundali*: give either one the other's address and
  both end up with the same saved charts and saved places, and stay that way.
  Each keeps working by itself while the other is off and catches up when it
  is back. Only the one you give the address to has to be able to reach the
  other.
- **A change made on both is asked about.** If the same chart or place was
  changed on both before they next spoke — or changed on one and deleted on
  the other — nothing is overwritten: both show the two versions side by side
  (only the fields that differ) until you choose one, on either. A notice sits
  at the top of the Charts and Places lists while a choice is waiting.
- The same chart entered separately on both, or the same backup restored on
  both, becomes one record rather than two.
- It is all in the server's web app, so it is the same in a browser, the
  installed PWA and Janma Kundali for Android; the Android app itself is
  unchanged. Sync moves saved records and nothing else: no chart is recomputed
  and no timezone is looked up because of it. See *Syncing two Janma Kundalis*
  in the README, and DEPLOYMENT.md for what has to be reachable.
- Upgrading: an existing database is upgraded in place the first time the new
  version opens it (two columns per table and four small tables are added;
  nothing is rewritten), after the installers have taken their usual backup.

### Fixed

- A request body sent to a route that takes no input is now read off the
  connection instead of being left to be parsed as the start of the next
  request on a kept-alive connection.

## v2026.11.29

**Downloads:** **`janma-kundali.apk`** (new: Janma Kundali for Android — on
the phone, open
`https://github.com/chinmay28/vedic-astrology/releases/latest/download/janma-kundali.apk`
and install it; see [`docs/android.md`](./docs/android.md)), and the package
as `kundali_report-<version>.tar.gz` and `kundali_report-<version>-py3-none-any.whl`
for `pip install`. All are in `SHA256SUMS`. The installers
(`scripts/quickstart.sh`, `scripts/install-systemd.sh`) build from git as
before and need none of these.

### Janma Kundali for Android

A phone app for your Janma Kundali server. It shows the server's own web app,
so everything the browser app does, the phone app does — saved charts and
places, the chart views, the week ahead, reports, backups — and adds what a
phone needs:

- **Reports land in Downloads/Janma Kundali** and a PDF or HTML report opens
  straight away in the phone's own viewer (switch that off in the app's
  settings if you would rather only save them). JSON, CSV and `kundali.sqlite`
  backups are saved the same way.
- **Share PDF report**, on a chart's Report tab, renders the PDF and opens the
  phone's share sheet with it attached.
- **New chart** from a long-press on the app's icon opens the new-chart form
  directly; **Settings** opens the app's settings.
- **Restore** from a JSON backup through the phone's file picker.
- Links that leave your server open in the phone's browser.

The first screen asks for the server's address (`pi.local` means
`http://pi.local:8777`) and checks that Janma Kundali answers there. The app
is a thin client only: the charts are computed and stored by the server, and
nothing runs on the phone without it. Android 10 or newer.

### The version follows the commit

The version's year and month are now the month of the commit being built,
rather than constants bumped by hand; the patch is still the commit count.
Nothing changes for an existing install: the installers pass both halves into
the build (`KUNDALI_VERSION_DATE` joins `KUNDALI_VERSION_PATCH` in the `.env`
quickstart writes), and an installed package keeps reporting what it was built
as.

### Smaller things

- The developer badge in the app bar is the size it is in the other apps
  (36px in a 44px target), and its full-screen mark now fades out as well as
  in.
