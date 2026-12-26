# Rooftop TV verification

Run from the repository root. Offline fixtures do not use a real tuner or deploy
services. Run Python suites in separate processes to isolate module-level mocks
and environment state. Use Python 3.9+.

`python3 tools/test/docker_test.py -v` checks Docker address validation, bootstrap
preservation, data-volume boundaries and the Docker-only restart/folder behavior
without Docker, root or a tuner. `tools/build_docker_package.py` builds and verifies
the separate Docker package with corresponding source and a privacy gate.
The same fixture suite checks rootless engine detection, nested UID/GID range
eligibility, and rejection of a rootful engine before setup files are written.
These fixtures do not establish rootless Docker runtime compatibility.

## DVR recovery and scheduling

```sh
python3 -B -m unittest discover -s tools/test -p shared_dvr_test.py -v
python3 -B tools/test/series_test.py
python3 -B tools/test/issues_retention_test.py
```

The DVR fixtures cover partial-state recovery, retained originals, repeated
restarts, save failures and duplicate retries, unavailable storage during deletion,
series-rule isolation and tuner capacity. They use synthetic schedules and media
metadata in temporary storage. Series and Issues retention are standalone scripts;
run them directly rather than through unittest discovery.

## Browser fixtures and network isolation

`python3 tools/test/antenna_test.py` checks page ownership, orphan expiry,
signal-loss retries on the same tuner, output watchdog recovery, stale/foreign
readings, scan exclusion, Stop during launch and cleanup retention with fake
devices/processes. `node tools/test/antenna_web_test.js` checks the actual page
at desktop/phone widths with synthetic stations and readings, preview recovery,
Play/Stop, failed starts and the pagehide beacon handler. The security suite
checks alignment authentication and same-origin routing. These fixtures do not
establish physical RF-loss behavior or actual tab-close network delivery.

The recovery, branding, shared Status and guide-logo browser fixtures use
`browser_fixture_network.js` for their synthetic `rooftoptv.test` origin.
By default, Chromium resolver rules map that name and its subdomains to a local
NOTFOUND result before DNS or system resolver work. Playwright still supplies
the fixture pages through request interception. Other hostnames and real-server
acceptance tests retain their normal resolution behavior. See
[Chromium host-resolution remapping](https://chromium.googlesource.com/chromium/src.git/+/refs/heads/lkgr/net/dns/).

Only when deliberately diagnosing real fixture-name resolution, set
`ROOFTOPTV_TEST_REAL_DNS=1` for that test process. Remove it afterward to restore
the default block. No system DNS settings or hosts file are changed.

Run `node tools/test/fixture_dns_web_test.js` to check intercepted navigation,
local failure for unintercepted fixture names, unaffected loopback access and
the explicit opt-out. Chromium NetLog verifies that the exercised fixture
requests start no DNS transactions or system resolver tasks. Raw NetLog output
can contain machine-specific information; the test uses a temporary directory
outside the repository and removes it after the browser closes.

## Backend and client regressions

`export_test.py` is an opt-in integration scenario that records and restarts a
disposable stack; it is skipped by ordinary discovery. Start the test stack first,
then set `ROOFTOPTV_EXPORT_TEST_STACK=1`. It verifies private fixture paths and
the stack PID/configuration before contacting its local API. Never point it at
an installed server.

`python3 -B -m unittest discover -s tools/test -p lifecycle_test.py -v` includes
deliberately blocked shared-segment verification and independent recording scans.
While verification is held, recording/live heartbeats, Status, DVR reads and
recording-to-live handoff must complete within a one-second fixture deadline.
It also checks tuner release only after confirmed writer/verifier exit, duplicate
finalization, ownership replacement, shutdown, late cancellation and rejection of
extensions after capture has ended. These are synchronization regressions, not
real-media throughput or physical playback benchmarks.

`node tools/test/recording_activity_web_test.js` checks recording playback
heartbeats against the actual web-player code with controlled media events and
network completion. Opening/autoplay denial, pause, buffering, seeking, failure,
background timer ticks and delayed heartbeat/stop ordering run offline without
Playwright, a tuner or real recordings. It also parses the complete inline script.

`python3 -B -m unittest discover -s tools/test -p commercial_moderate_test.py -v`
checks profile separation, independent scene/audio evidence, native program
alignment, caption transitions and program/card protection using offline
features. `commercial_test.py` covers queued profile persistence and Settings
validation, direct Comskip EDL publication without custom refinement, recording-edge
preservation, and unchanged saved markers when switching modes. For recorded-media comparisons, use the same input file and compare marker
coverage against manually identified ad and program segments.

`node tools/test/commercial_playback_web_test.js` exercises the actual browser
recording dialog and player at desktop/mobile widths with Playwright (set
`NODE_PATH` to an available installation and optionally `BROWSER_EXE`). APIs and
media are intercepted: no tuner, installed server or real recording is used.
It covers status badges/details, confirmation, Down-to-hide/Recent navigation,
manual skip, session dismissal/rewind, menu priority and refreshed offsets.
`commercial_test.py` and `security_test.py` additionally verify read-only playback
metadata, source validation, unchanged recommended markers, retained analysis
after failed reanalysis, and unauthenticated playback reads with admin writes
still protected.

`node tools/test/recordings_keyboard_web_test.js` uses only Tab, arrows, Enter
and Escape to enter Recordings from the menu, open groups/details, change
categories and reopen details after an API refresh. It checks desktop/narrow
viewports without mouse activation or incidental playback requests.

HDHomeRun diagnostics: `python3 -B tools/test/hdhr_tools_test.py -v` verifies
parallel/serial phase boundaries, worker caps, capability/availability handling,
retry limits, atomic partial reports, early EOF, socket shutdown, cancellation,
whole-attempt deadlines, partial monitor recovery, compact output and URL safety.
HTTP integration cases use a disposable loopback server; no real tuner is
used. Local socket access is required. CI runs the suite on Linux. Real-tuner
acceptance is separate, target-specific work; see the [tool guide](../hdhr/README.md).

`python3 -B tools/test/hdhr_web_test.py -v` covers the in-memory web scan adapter,
selection, ownership, duplicate scans, cancellation, abandoned-page expiry,
NextGen capability and monitor recovery. `node tools/test/hdhr_pages_web_test.js`
checks the actual monitor/scan pages at desktop and phone widths with intercepted
synthetic APIs. Configure `NODE_PATH` for Playwright and optionally `BROWSER_EXE`.
It verifies Cards/Table switching before, during and after scanning, shared
selection and disabled states, retained results, and no extra scan POSTs.
It also checks Table as the default, partial/completed CSV downloads from both
views, quoting and Unicode, zero/blank values, formula-like text handling, and
monitor timestamps with stale/recovered rows.
The recovery browser suite also checks consecutive half-hour guide rollover,
sleep/resume catch-up and the client version label. No real tuner is used.

Release-readiness checks: run `python3 tools/test/preflight_test.py -v`,
`python3 tools/test/storage_test.py -v` and
`python3 tools/test/install_package_test.py -v` directly, including on Linux.
No separate harness is needed for the simulated non-Linux fixture. These cover
decimal-GB DVR/preflight boundaries, supplied/omitted APK updates and standalone
documentation links from a fresh package extraction. The builder also validates
links against archive contents during every build/verify. See the [installation guide](../../docs/INSTALL.md) for capacity and host requirements.

Optional guide tools: `python3 -B tools/test/epg_tools_test.py -v` checks atomic
publication, XML integrity/future listings, upstream timestamp preservation,
invalid inputs, setup conflicts and managed-file recovery. Service/package/account
operations are mocked. One integration fixture uses real curl and a disposable
loopback-only HTTP server; it needs local socket access and skips if curl is
absent. No real subscription, installed service or tuner is used. Linux CI also
runs this suite; actual Debian/Ubuntu setup, nginx access rules, account privacy
and a scheduled grab require a configured Linux host and a guide subscription.

Configuration fixtures also use real disposable SQLite settings and mocked
grabber responses to verify database preparation, saved-login reuse/reset, hidden
password handling, one lineup selection, empty accounts and preservation of the
previous selection on cancellation/errors. They do not run an installed XMLTV
grabber or validate an actual Schedules Direct account.

Clean-release package fixtures also create a disposable Git repository and verify
identical archives from LF/CRLF checkouts of the same commit, plus rejection of
untracked source. Release mode reads committed Git bytes and requires the whole
repository clean, including Android code. APK byte reproducibility and permanent
signature verification are separate release-build checks.

```powershell
$env:TEST_BASH='PATH/TO/GIT/bin/bash.exe'
$suites='identity','mount_policy','lifecycle','storage','guide_fallback','shared_dvr','preferred_channels','quality','nextgen','caption_services','nextgen_caption','install_package'
foreach ($suite in $suites) {
  python -m unittest discover -s tools/test -p "${suite}_test.py" -v
  if ($LASTEXITCODE) { throw "Failed: $suite" }
}
node tools/test/settings_web_test.js
node tools/test/mount_settings_web_test.js
node tools/test/recordings_web_test.js
node tools/test/recovery_web_test.js
node tools/test/brand_web_test.js
python tools/test/run_guide_tests.py
python tools/test/run_caption_tests.py
python tools/test/run_incident_tests.py
```

Browser tests require Playwright and a local Chromium/Edge executable; BROWSER_EXE
can override the browser path. Branding smoke uses Edge on Windows and
captures desktop/tablet/phone renders in ignored tools/test/.work/brand-smoke.
JVM tests require JDK 17, ANDROID_HOME and GRADLE_USER_HOME with cached Kotlin jars.
Use equivalent Linux Bash/Python/Chromium paths when testing on Linux.

The guide JVM suite exercises the production guide-filter preference adapter
across instances, including defaults, delayed lineup loading and guide reentry.
It also parses the actual bundled third-party notices, checks
shared license text and reference resolution, and checks the current-time Left
menu policy for current/future programs and empty rows. The browser recovery
suite exercises the real Left-key/menu flow at desktop and phone widths,
including future-to-current navigation, preserved selection and time controls.
The playback-owner suite verifies that throughput reporting remains available
when incident recording is absent. Playback-clock regressions also cover English
and Arabic current-locale duration labels, hour/minute padding and live-delay
formatting, restoring the original test-process locale afterward. The same JVM
runner compiles the production live-seek helper and checks forward overshoot,
exact-live landing, repeated skips at live, ordinary forward/rewind movement,
rolling timelines and unavailable-command/timeline fallbacks.
Use a physical TV to verify remote focus and scrolling; local fixtures do not
establish device behavior.

Android acceptance scripts under android-guide/ explicitly require an emulator
serial and loopback playback_fixture.py. recordings_library.py --serve can serve
synthetic HLS; --layout tv or phone exercises guide/DVR/playback acceptance.
Never point fixture acceptance at a physical device or a production API.
`guide_cancel.py <EMULATOR_SERIAL> <DEBUG_APK> <OUTPUT_DIRECTORY> --port <PORT>`
uses `playback_fixture.py <MEDIA_DIRECTORY> --stress-guide --guide-delay 0 --port <PORT>`
to check guide cancellation with TV remote keys and phone touch input. It verifies
one confirmation, Close preserving the booking, visible server rejection, retry,
and removal of the synthetic booking at the server. The APK must be debuggable;
the script resets preferences only on the disposable emulator.
Other diagnostic/probe scripts may use real tuners or hosts: inspect
their arguments and scope before running them. They are not an offline test suite.

## Optional Fast startup regression checks

`quality_test.py` checks compatible defaults, boolean save/reset/type validation and the
CPU/GPU/adaptive command paths, including unchanged recording/NextGen behavior.
`lifecycle_test.py` covers Fast success, Compatible fallback after process failure
or readiness timeout, confirmed process exit before tuner transfer, capacity
errors, preserved first-retry captions/adaptive quality and bounded retry count.
`node tools/test/startup_settings_web_test.js` uses mocked HTTP responses to test
the actual Settings page's off-by-default Fast start checkbox, save/reload and reset flow;
it does not connect to an installed server. Use the existing Playwright setup.

`python3 tools/test/startup_integration_test.py -v` runs real FFmpeg with generated
MPEG-2/AC-3 media served only on disposable loopback HTTP, then decodes the produced
H.264/AAC segment. It checks normal Fast playback and recovery from an injected
Fast filter failure and readiness timeout. Requires POSIX process groups and
FFmpeg/ffprobe, otherwise skips; it needs no tuner, root, installed service or
network access beyond loopback. Run it separately from the guarded Linux bundle,
whose audit policy intentionally forbids sockets and real FFmpeg processes.

## Standalone ATSC startup benchmark

`startup_benchmark.py` requires an idle Linux test server, a reachable tuner and
`--run-isolated-test`. It imports the installed server's command builders without
starting another application service, runs one isolated tuner capture at a time,
and compares unchanged encoding with explicit MPEG-TS detection and conservative
input-analysis limits. It does not save settings, restart services or create DVR
recordings. Run as the service account in a newly created writable test directory:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 tools/test/startup_benchmark.py --run-isolated-test \
  --server-code /opt/rooftoptv/server.py \
  --output /var/tmp/rooftoptv-startup-TEST/matrix \
  --samples /var/tmp/rooftoptv-startup-TEST/samples \
  --channels 2.1 4.1 6.1 --rounds 3 --seconds 20
```

The channel numbers above are synthetic examples; select channels from your
test tuner's lineup. The output directory
must not exist yet. Keep test output outside production HLS/recording directories.
The harness refuses active production playback/capture and imminent recordings,
rechecking every two seconds during capture. Its independent tuner capture is not
registered in the production broker; a viewer arriving between checks can briefly
share tuner/GPU capacity. It does not stop other applications' tuner sessions.

The report includes HTTP/first-byte, input-identification, encoder and first-playlist
timings; all renditions' segment durations, full-segment decode checks, packet
clocks, caption-service observations, CPU/RSS and protected-file fingerprints.
`--replay` reuses the saved input samples without opening a tuner stream.
`--options baseline analysis1m --rounds 1 --seconds 120` can extend promising
comparisons. Capture timing measures server segment availability, not a browser
or TV's first displayed frame. The final partial segment is excluded from full-
segment continuity checks. Raw evidence may include private host/channel details
and broadcast media: retain locally, never in packages or public Git history.

`analysis_only2m` and `probe_only2m` isolate the time and byte limits. They are
opt-in options, outside the default four-case matrix. After a replay run,
`python3 tools/test/startup_replay_compare.py --report /absolute/replay/report.json --output
/absolute/replay/decoded-comparison.json` hashes every decoded video frame and
PCM audio sample in each finalized rendition against its baseline. Identical
decoded hashes apply only to those exact saved samples; they do not certify all
broadcast conditions, subjective picture quality or perceived lip-sync.
The comparison also checks metadata, caption-service observations and hashes of
embedded ATSC caption blocks. Replay mode is printed before the first trial;
confirm `fixed-input-replay` before interpreting a phase as an identical-input
comparison. Live and replay timing distributions must remain separate.

For namespace-based Linux acceptance, `storage_linux_acceptance.py
--run-isolated-systemd-test` requires root/systemd/FFmpeg and creates only a private
namespace/transient service with a synthetic tuner. Review the script's isolated
test safeguards and select a dedicated test host before use.

## Recording-folder preparation

`recording_folder_test.py` covers the folder API, service-account checks, helper
policy and administrator boundary; its HTTP range/symlink tests require POSIX.
`node tools/test/recording_folder_web_test.js` exercises the Check/Prepare/Save
flow, administrator denial, missing mounts and stale-check invalidation.
`storage_test.py` includes helper installation, root policy preservation, nginx
proxy routing and rollback fixtures. These fixtures never install host files.

`recording_folder_linux_acceptance.py` requires root execution in a
private mount namespace and an existing rooftoptv account, plus getfacl/setfacl:

```sh
unshare --mount --propagation private python3 tools/test/recording_folder_linux_acceptance.py --run-isolated-test
python3 -m unittest discover -s tools/test -p recording_folder_test.py -v
```

It creates only a unique `/var/tmp/rooftoptv-folder-acceptance-*` tree, prepares
folders using an isolated helper copy/policy, tests real ACLs and service UID
writes, mounts only temporary tmpfs filesystems, and removes its test tree. It
does not restart installed services or touch installed policy/data. `--acl-bin`
can point to standard binaries extracted into a temporary directory, without
installing a package. Keep execution evidence in ignored local storage.

## Installer preflight

`python -m unittest discover -s tools/test -p preflight_test.py -v` runs deterministic
fixtures for cgroup v1/v2 guest and service quotas, mounts/binds, port ownership,
media capabilities/runtime failure, selected optional features, read-only storage,
service environment precedence and metadata-only tuner checks. No host packages,
accounts, services or physical tuners are changed. The installer suite stubs the
checker itself to isolate stage ordering/rollback; the dedicated checker suite
tests its real decisions separately. The portable Linux bundle includes both.
These fixtures do not exercise actual Linux/Proxmox/GPU installations.


## GitHub Linux checks

The checked-in Linux workflow runs an explicit installer/package/backend fixture
list, series scheduling, Issues retention and Python caption suites on Ubuntu
24.04, then verifies a clean source package and its documentation
links. It uses no tuner, installed Rooftop TV service, Android signing credentials
or deployment steps. Socket-based security fixtures bind disposable loopback
listeners. The backend process-group/symlink checks run on Linux; platform skips
remain visible in each suite's summary. CI is not physical tuner/client acceptance.

Separate jobs compile the Android debug APK and lint debug/release variants using
JDK 17 and SDK/build-tools 34.0.0 without release-signing credentials, run Android
caption-selection JVM regressions, and run the
browser suites in `tools/ci/browser-suites.json` using its pinned Playwright
version. The keyboard fixture selects a platform-appropriate browser. Version
drift is checked by `python3 tools/sync_version.py --check`; API protocol and
persisted schema versions remain independent.

See [distribution verification](../../docs/BUILD.md#verification-before-distribution)
for privacy checks, hook setup and CI secret boundaries.

## Optional Settings password

`python3 tools/test/admin_auth_test.py -v` tests hash storage, permissions, invalid
records, rotation, throttling, bounded verification and optional installer entry.
`security_test.py` also checks the actual page/API guards and password setup/change
without touching a tuner. `storage_test.py` covers prompt confirmation, blank/off
behavior, preserved credentials on unattended update, rollback and nginx
page routing. The portable Linux bundle includes the credential tests and real
POSIX checks. `python tools/test/run_admin_auth_web.py` uses headless Playwright
against a disposable loopback backend to add/change a password and save settings;
use the existing Node/Edge environment. All passwords in these fixtures are
synthetic. No installed service, real password or recording is required.

## Restart, scan and packaging regressions

`node tools/test/restart_web_test.js` verifies old/new instance identities,
unconfirmed timeout, rejection and a lost restart response with synthetic APIs.
`node tools/test/scan_cancellation_web_test.js` checks Stop and page departure
before a slow scan start responds, without URL tokens or real tuner requests.
`python3 tools/test/docker_package_test.py` exercises committed-only inputs,
repeat builds, dirty-tree rejection and output preservation after failed gates.
`python3 tools/test/source_package_test.py` checks source offers, portable release names,
complete source bytes/modes, repeat builds and privacy-gate rejection.
