# Rooftop TV extended program guide

> Addresses in `192.0.2.0/24` are synthetic documentation examples.
> Replace them with your own configured addresses.

Rooftop TV works without this optional setup, using the HDHomeRun/SiliconDust
guide. For longer listings, these tools use XMLTV's Schedules Direct grabber.
Local generation is the default; a separate guide host is also supported.
These tools are included in the native installer.

## Choose a layout

| Layout | Run on | Result |
| --- | --- | --- |
| Local (default) | Rooftop TV server | Generate XMLTV locally; no extra HTTP listener or download job |
| Host | Separate Debian/Ubuntu guide machine | Generate XMLTV and serve `/sd.xml` to explicitly allowed clients |
| Pull | Rooftop TV server using a separate host | Download and validate the host's XMLTV; no subscription credentials here |

Requires Debian/Ubuntu, Python 3.9+, Bash, apt, systemd and administrator access.
The normal Rooftop TV server installation already supplies Python; on a standalone
guide host install it first with `sudo apt-get update` and
`sudo apt-get install -y python3`. Use a terminal for the grabber's interactive
account/lineup setup. An Internet connection and your own Schedules Direct
subscription are needed on the generation machine. See the
[Schedules Direct FAQ](https://www.schedulesdirect.org/faq) for current coverage
and subscription information. Guide data remains subject to its
[subscription agreement](https://www.schedulesdirect.org/sagreement).
Keep host access within your trusted private network; no router port forwarding.

Run commands below from a fresh extracted Rooftop TV package/source root.
The optional setup changes its own files and timer, installs dependencies and,
in host mode, validates/reloads nginx. It does not run the Rooftop TV installer,
restart Rooftop TV, or change its Settings.

## Local setup

```sh
sudo bash tools/epg/setup-epg-host.sh
```

Setup creates a dedicated `rooftoptv-epg` system account and installs `xmltv-util`.
Its Rooftop TV configuration helper automatically initializes/upgrades the local
grabber database, requests your username/password only if a saved login is
missing, then lists your existing account lineups. Select one lineup by number;
when there is just one, Enter selects it. A rerun offers your existing selection
as the default.

You can explicitly request the same configuration flow with:

```sh
sudo bash tools/epg/setup-epg-host.sh --configure
```

Choose the over-the-air lineup for your tuner. The helper enables all channels
in a new lineup through the grabber's defaults; existing database channel filters
are preserved. It writes one selected lineup and enables third-party metadata
references without additional questions. Rooftop TV matches channel numbers/call
signs, not Schedules Direct lineup identities. Your account can contain other
lineups; they are not added to this configuration or changed on the account.

Setup runs the first grab and enables `rooftoptv-epg-update.timer` only after
successful publication. It requests 14 days; actual coverage depends on the
provider. Generation runs at 02:15 server local time plus up to 15 minutes;
`Persistent=true` catches up missed runs after downtime. A first grab may take
several minutes. The service has a 30-minute limit.

In Rooftop TV **Settings → Guide**, set **XMLTV guide file** to:

```text
/var/lib/rooftoptv-epg/guide/sd.xml
```

Save changes. No application restart is required. Allow the next guide poll,
normally up to ten minutes while an XMLTV source is selected. Switching from
built-in-only mode can take longer because saving does not wake a sleeping
worker. Keep **Ignore the XMLTV file after (hours)** at 72 initially.

## Separate guide host

On the guide machine, allow the Rooftop TV server's actual source IP. Examples
use reserved documentation addresses; substitute your private addresses.

```sh
sudo bash tools/epg/setup-epg-host.sh --mode host --allow 192.0.2.20 --port 8091
```

Repeat `--allow IP_OR_CIDR` for additional clients. Omitting it permits only
IPv4/IPv6 loopback; unrestricted `/0` networks are refused. Validate your network
and firewall rules separately. Behind NAT the allowlist needs the address nginx
actually sees. No proxy headers are trusted to bypass these rules.

This performs the same account/lineup setup, then configures a dedicated nginx
site. Only `/sd.xml` is served; other paths return 404. IPv4 and IPv6 are enabled.
`Last-Modified`
identifies the producer's last successful publication.

On each Rooftop TV server:

```sh
sudo bash tools/epg/setup-epg-host.sh --mode pull --url http://192.0.2.10:8091/sd.xml
```

Set Rooftop TV's XMLTV path to `/var/lib/rooftoptv-epg/guide/sd.xml` as above.
Pull mode installs curl and uses a dedicated account without Schedules Direct
credentials. It downloads immediately before enabling its timer, then checks
hourly at minute 45 plus up to five minutes. Download retries/timeouts are bounded.
An existing nginx host or HTTPS reverse proxy can also supply the URL, provided
it returns HTTP 200, XMLTV and an accurate `Last-Modified` header. Redirects,
URL credentials, query strings and fragments are unsupported. HTTPS certificate
validation remains enabled. HTTP is appropriate only within the trusted network.

The download preserves the upstream modification time. A missing timestamp,
publication over 72 hours old, or timestamp over five minutes in the future is
rejected. Repeated downloads cannot renew a stale guide. Synchronize both
machines' clocks. Check a custom producer's XMLTV output and response headers before using it with this downloader.

## Files and credentials

| Path / unit | Purpose |
| --- | --- |
| `/var/lib/rooftoptv-epg/private` | Dedicated account's HOME, mode 700; `.xmltv` contains secret configuration and the grabber cache |
| `/var/lib/rooftoptv-epg/guide/sd.xml` | Published XMLTV, mode 644; directory writable only by the guide account |
| `/etc/rooftoptv-epg/config.json` | Root-owned mode/layout and optional source URL; no Schedules Direct credentials |
| `/opt/rooftoptv-epg/epg.py`, `/opt/rooftoptv-epg/configure.py` | Root-owned runtime and simplified configuration helpers |
| `rooftoptv-epg-update.service` / `.timer` | Dedicated account's update job and schedule |
| `/etc/nginx/sites-available/rooftoptv-epg` | Host mode only; enabled through its matching sites-enabled link |
| `/var/backups/rooftoptv-epg/<UTC timestamp>` | Managed-file backup, manifest and previous timer/link state from each setup run |

The publication directory is outside application-owned storage, so normal
Rooftop TV updates do not re-own it. The Rooftop TV application can read the guide
but cannot read the credential home or replace the guide. Never put credentials
in URLs, shell arguments, repository files or support reports.

Back up the private HOME separately with restrictive permissions and encryption;
the setup tool's managed-file backup does not include credentials, cache or guide
output. Preserve ownership/mode when restoring. Regenerate guide data rather than
depending on an old XML snapshot. Installing the main application does not enable
or upgrade this optional runtime; rerun the EPG setup from the new package.

## Verify and troubleshoot

```sh
sudo systemctl status rooftoptv-epg-update.service --no-pager
sudo systemctl list-timers --all rooftoptv-epg-update.timer
sudo journalctl -u rooftoptv-epg-update.service -n 40 --no-pager
ls -l /var/lib/rooftoptv-epg/guide/sd.xml
sudo -u rooftoptv test -r /var/lib/rooftoptv-epg/guide/sd.xml
```

A successful oneshot normally becomes inactive after exiting successfully.
Check its exit result, not whether it remains running. On the Rooftop TV server,
open `http://SERVER:8108/api/guide/debug`: `info.source` should be `xmltv_file`.
Review unmatched channels there. A successful producer grab does not prove tuner
channel matching. XMLTV is preferred when fresh and usable; missing, unreadable,
stale or unmatched files fall back to SiliconDust. `guide_hour` controls the
built-in fallback download, independently of this timer.

To retry after fixing a failed account, connection or subscription:

```sh
sudo systemctl start rooftoptv-epg-update.service
sudo journalctl -u rooftoptv-epg-update.service -n 40 --no-pager
```

If your account password changes, rerun setup in the same local/host mode with
`--reset-login` (repeat host allowlist/port options). It requests the new login
without exposing it in arguments or environment variables. The grabber requires
a password-derived credential in its private SQLite database for unattended
updates; treat that database and its backups as secrets. Rooftop TV never receives
the credential.

The helper selects an existing account lineup. If the account has no lineups,
it stops with a clear message and preserves any previous lineup selection.
Adding/removing account lineups is a separate advanced operation, only when
needed, on the generation machine:

```sh
sudo runuser -u rooftoptv-epg -- env HOME=/var/lib/rooftoptv-epg/private tv_grab_zz_sdjson_sqlite --manage-lineups
```

Then rerun setup. See the [upstream grabber](https://github.com/garybuhrmaster/tv_grab_zz_sdjson_sqlite)
for advanced operations.

Files over 512 MiB are rejected. On failure, the previous guide stays in place.
It continues to age and can trigger fallback to SiliconDust.

## Rerun, recover and remove

Use the same mode/options when rerunning. For an already configured generation
machine, add `--skip-configure`; account/lineup prompts are then skipped, but the
first update must still pass. Pull mode needs no such flag. Reruns back up and
replace managed files, briefly pause the EPG timer and leave Rooftop TV running.
Simultaneous setup runs, active update jobs, conflicting managed paths, unexpected
account identity, and mode changes are refused. Host mode tests the port before
first enabling a new listener and runs `nginx -t` before activation.

If setup fails after replacing managed files, it attempts to restore their prior
contents, nginx link and timer enabled/active state. Inspect the printed backup
directory and journal if recovery itself fails. Package installation, account
creation, directory creation, interactive grabber changes and an already published
guide are not undone. No automatic rollback of Schedules Direct account changes
is possible. On a failed first installation, retained private data can be reused
by rerunning setup; the new timer stays disabled.

For manual managed-file recovery, stop the new timer and wait for its service
to finish. Read `manifest.json` and `state.json` in the selected backup. Restore
each saved file to its recorded absolute path with its recorded mode/ownership;
a `null` entry means that file did not previously exist. Restore/remove the host
enabled-site link according to `nginx_link`, run `systemctl daemon-reload`, and
validate/reload nginx if involved. Restore the timer's recorded enabled/active
state. Retain private HOME and the last good XML. Do not run a backup manifest
from an untrusted source as commands.

To stop using the integration, clear **XMLTV guide file** in Rooftop TV
Settings and save; then:

```sh
sudo systemctl disable --now rooftoptv-epg-update.timer
sudo systemctl stop rooftoptv-epg-update.service
```

After checking that no other client depends on a host, remove only its matching
`/etc/nginx/sites-enabled/rooftoptv-epg` link and
`/etc/nginx/sites-available/rooftoptv-epg`, validate nginx and reload it. Remove
the two `rooftoptv-epg-update` unit files, `/opt/rooftoptv-epg/epg.py`,
`/opt/rooftoptv-epg/configure.py` and `/etc/rooftoptv-epg/config.json`, then run
`sudo systemctl daemon-reload`.
Keep the dedicated account/private HOME and backups until recovery is no longer
needed; do not remove nginx, curl or XMLTV packages used by other applications.
A deliberate mode change requires this managed-file removal first.

## Switch from an existing guide producer

1. Record the existing producer's commands, XMLTV output path, trigger settings
   and backups. Check custom cron jobs and services as well as known EPG units.
2. Wait for active grabs to finish, then disable the old trigger. Do not remove
   its files or credentials; another application may still depend on them.
3. Run the new setup and wait for its first successful publication. The setup
   refuses conflicting active writers; it does not stop them automatically.
4. Set Rooftop TV's XMLTV path to the new output. Check channel matching, a
   scheduled update and fallback behavior before retiring the old producer.

To roll back, stop the new timer/service, restore the previous XMLTV path in
Settings, and re-enable the recorded old trigger. Keep the last good guide and
private account data until recovery has been tested. Main application updates
do not automatically migrate or delete existing guide producers.
