# Install Rooftop TV

> Addresses in `192.0.2.0/24` are synthetic documentation examples.
> Replace them with your own configured addresses.

**Self-hosted live TV and DVR for HDHomeRun**

This guide covers native Linux installation. The current version is
`0.2.1-beta`. Download the matching
installer, signed APK, source, checksums and build record from the
[releases](https://github.com/netscooby/rooftoptv/releases).

## 1. Choose a server

Use a dedicated Ubuntu 24.04 Linux host or LXC guest with working systemd,
Python 3.9+ at `/usr/bin/python3`, writable storage and a reachable, scanned
HDHomeRun. Installation requires administrator access. Android requires
Android 8.0 or later. Clients and the tuner must be reachable over a trusted
LAN or private VPN; viewing and DVR controls are shared.

The commands below explicitly select CPU encoding. The packaged default is GPU
encoding, so keep `USE_VAAPI=false` in both commands unless you have prepared
[hardware acceleration](#optional-hardware-acceleration-and-nextgen). Install
nginx, FFmpeg/ffprobe and Comskip yourself, or use `--install-deps` on Debian/Ubuntu.
See [sizing](#server-requirements-and-sizing) before planning multiple streams.

## 2. Get the package

Download the installer archive and its `.sha256` sidecar from [releases](https://github.com/netscooby/rooftoptv/releases). `SHA256SUMS` covers the release assets; the matching source archive and build record identify the same tag. There is no app-store distribution or automatic client updater.

Set `archive` below to the actual downloaded filename, as shown in the release assets. Run this Bash block from the directory holding the archive and checksum. It stops on any failure and creates a new, empty extraction directory, including for updates:

```sh
bash <<'SH'
set -euo pipefail
archive="rooftoptv-install-0.2.1-beta.tar.gz"
sha256sum -c "$archive.sha256"
workdir=$(mktemp -d "$PWD/rooftoptv-unpack-XXXXXXXX")
tar -xzf "$archive" -C "$workdir"
cd "$workdir/rooftoptv-install"
sha256sum -c SHA256SUMS
printf 'Verified package directory: %s\n' "$PWD"
SH
```

After success, `cd` into the printed package directory in your terminal before running preflight. Do not extract over an old package: checksum lists do not reject extra leftover files, and the installer would copy a leftover `rooftoptv.apk` even if the new archive supplied none.

Stop on checksum failure and obtain a fresh copy. `MANIFEST.json` identifies the source snapshot. Checksums verify transfer, not an untrusted distributor's identity. Keep the extracted package for recovery. It includes the installation, usage, maintenance, settings and illustrated guides. When a matching source archive is bundled, the installer also publishes it for the Settings source-code link.


## 3. Run preflight

Install distribution Python 3.9+ first if unavailable; the installer cannot safely bootstrap packages before reading its JSON plan. From the extracted package root, replace the example tuner IP:

```sh
sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=false ./install.sh --preflight --unattended
```

For missing dependencies you want the installer to install later:

```sh
sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=false ./install.sh --preflight --unattended --install-deps
```

These commands explicitly choose CPU encoding for the first portable test; the shipped GPU default is on. Preflight does not install packages, create folders/accounts, change permissions, mount drives, start services, open broadcast streams or download guide data. Synthetic media output is discarded. `--install-deps` only marks packages as planned here. Use sudo for complete service-account/listener checks.

See [preflight results](#preflight-results) for warnings and suggested remedies.

## 4. Install without prompts

After preflight passes, keep the **same overrides** and dependency choice:

```sh
sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=false ./install.sh --unattended --install-deps
```

Omit `--install-deps` if all dependencies are already installed. `--unattended` suppresses the dependency question, not safety checks. All installer flags are listed by:

```sh
./install.sh --help
```

Normal installation checks the plan before changes, provisions files/account/permissions, then checks again as `rooftoptv`, including real temporary file probes and selected encoder execution. It validates nginx, enables Rooftop TV and restarts it. A failure after managed-file replacement attempts rollback using `/var/backups/rooftoptv/install-*`. Provisioned packages/accounts/directories can remain. See [recovery](MAINTENANCE.md#recover-an-install-or-update).

When `--install-deps` installs nginx as a new dependency, Rooftop TV disables
nginx's default welcome site by removing `/etc/nginx/sites-enabled/default`.
The available default configuration remains on disk. If nginx is already
installed, its other sites, including any enabled default site, are preserved.
Repeated installations and upgrades preserve those existing sites.

Existing `/etc/rooftoptv/config.json` overrides runtime defaults on updates; fresh installs use `server/config.json`. Explicit `TUNER_HOST`, `USE_VAAPI`, `REC_DIR`, `REC_MOUNT`, `REC_REQUIRE_MOUNT` override saved choices. `WEB_PORT` overrides generated nginx listening ports; otherwise existing listen directives are preserved. Avoid stale overrides during updates.


## 5. Check live TV and a test recording

1. Run `sudo systemctl status rooftoptv nginx --no-pager`. Open `http://SERVER-IP:8108` (use your chosen web port).
2. Open `http://SERVER-IP:8108/config.html` and set **Tuners** to the actual hardware count as a normal setup step, even if the guide works. **Save changes**. Confirm the Guide lists scanned channels. If empty, correct **HDHomeRun address**, save, then **Restart now** before starting any recording.
3. Confirm program titles and times. Built-in SiliconDust listings cover about two days; the first download can take time and retries without reinstalling. See [empty guide](MAINTENANCE.md#empty-guide).
4. Select a current program → **Watch live**. Confirm moving video and audible audio. Pause, rewind, then **Live** (normal web player). Zoomed Multiview uses **Go Live**. Allow startup buffering.
5. Select the current program in the guide → **Record** → **Record This Program**. Open navigation → **Recordings** → **Recording** and confirm it starts.
6. After a minute or two, open the active recording and use its stop-recording action. Stopping playback alone does not stop capture. In **Completed**, open it and play from the beginning. Check video, audio and seeking.
7. Schedule a short future program through **Record** → **Record This Program**. Confirm it appears in **Scheduled**, starts at its booked time, moves to **Completed**, and plays. Keep the server running through the test; stop viewing to confirm recording is independent of the client. This checks the scheduler, not just immediate capture.
8. Check **Recordings** → **Issues** and **Status** for storage/recording problems. Files should be under `/var/lib/rooftoptv/recordings` unless you selected another folder.

See [Usage](USAGE.md) for client controls. Android uses the same web URL including `http://` and port. For network and password requirements, see the [access model](#access-model-and-deployment-scope).


## Access model and deployment scope

Viewing and administration share the same web listener and API. Viewing and DVR
management remain login-free, with no individual viewer accounts or per-user
recording isolation. An optional shared password for username `admin` protects
`config.html`, configuration reads/saves, commercial-analysis job controls, service restart, recording-folder
check/preparation and password changes. The backend enforces the same password
on those APIs, so requesting them directly does not bypass the page protection.
Without a password, these Settings actions remain available to admitted clients.
Android's local device preferences do not restrict server access.

Use only a trusted LAN or an access-controlled private VPN whose admitted users
and devices are trusted with the shared controls. Restrict the web port with the
host/network firewall and VPN access rules. Do not expose it with public router
port forwarding or give guest/untrusted networks access. VPN admission supplies a
network access boundary, not different roles inside Rooftop TV.

The default nginx listener is HTTP on 8108; the backend is loopback-only on 8109.
The browser password prompt uses HTTP Basic authentication; use HTTPS or a VPN
to encrypt credentials in transit. The installer does not configure TLS.
Host/Origin checks reject unrelated hosts and browser origins, but do not identify
or authorize individual users. TLS at a reverse proxy likewise does not create
viewer/admin separation. Follow [proxy requirements](#server-addresses-and-reverse-proxies)
and keep the backend private.

Two narrower controls must not be mistaken for general admin protection:

- File-only `admin_ssh_only` defaults to false. Enabling it restricts only
  **Release Tuner** to the trusted localhost/SSH route. The Settings password does
  not protect Release Tuner or shared DVR actions.
- **Create folder and grant access** always requires the trusted localhost/SSH
  route and root-controlled folder policy, independently of `admin_ssh_only`.
  Do not proxy `/api/recording-folder/prepare`; an on-server proxy can appear to be
  localhost. Root-owned policy protection does not make the rest of the app
  viewer-only.

## Optional admin password

A normal interactive install asks for an optional admin password and confirmation.
Entering one enables Settings protection with username **admin**. On a fresh
install, blank input leaves protection off. On reinstall/update, blank input
keeps the existing password; it does not remove protection. Entering a new
password replaces the old one while preserving other saved settings unless you
explicitly supply configuration overrides.

`--preflight` never prompts or changes credentials. `--unattended` does not prompt:
it preserves an existing password or leaves a new installation unprotected.
You can subsequently use Settings → **Admin password** to add or change it.
Web password changes apply immediately without a service restart; the page
reloads and asks you to sign in with the new password.

[Recover a lost admin password](MAINTENANCE.md#recover-a-lost-admin-password).

## Deployment options

The preferred deployment is a dedicated Linux LXC guest using the native
installer above. The guest needs working systemd and the documented dependencies;
installation requires administrator privileges, while the application service
runs under its own non-root account.

When choosing Docker, Linux is the preferred host. Use the separate Docker
package and the [Linux Docker guide](../docker/README.md).
Its application runs non-root, without privileged mode or Linux
capabilities, with a read-only root filesystem and persistent configuration/data
volumes. The separate bundle includes its own setup and maintenance procedures.

Use a standard rootful Docker engine.
Docker requires administrator preparation, but the application does not require
root. Use Linux for the server; Windows Docker Desktop is not a recommended host.

Moving an existing installation to Docker requires a verified backup and a
planned data migration. Commercial analysis is optional and starts off; see
[Commercial analysis settings](SETTINGS.md#commercial-analysis) to enable it.

## Server requirements and sizing

For the native installer, use Linux with running systemd, Python 3.9+ (including `/usr/bin/python3` with SSL, HTTP and XML support), nginx and FFmpeg/ffprobe. Automatic dependency installation handles Debian and Ubuntu with apt. Other Linux distributions need manual packages and are not tested for first installation. Windows and macOS are not server targets. A native LXC guest needs working systemd, network access, writable storage and, if selected, GPU passthrough. The separate Docker application image does not use systemd. Size from guest/service limits, not the physical host's totals.

Ubuntu 24.04 LXC is the tested native configuration. Other distributions,
architectures and GPU combinations need their own validation. Android clients
require Android 8.0 (API 26) or later; web clients need HLS playback support.

Have a reachable HDHomeRun with channels already scanned. Choose either its reachable reserved IP or a hostname for **HDHomeRun address**.

A configured hostname must resolve from the server and its service account.
With `hdhomerun.local`, preflight also checks the device-specific
`hdhr-DEVICEID.local` alias; a missing device-specific alias is advisory because
capture substitutes the configured address after verifying the device identity.
Use a reachable reserved IP when mDNS is unreliable or crossing subnets. IP-based
setups do not require either `.local` name. The OS resolver must support mDNS for
`.local` names; a DNS-only lookup does not test that path.

Allow both metadata and streaming ports through the firewall. Live viewing and DVR share physical tuners, including use by other applications. DRM/encrypted channels are excluded. Start with an ordinary ATSC 1.0 channel; NextGen is optional and hidden by default.

### Sizing at a glance

| Workload | CPU/RAM starting point | Planning notes |
| --- | --- | --- |
| Four distinct streams to one client, GPU acceleration | Start with 4 CPUs and 4 GB RAM | Capacity depends on GPU, codecs and simultaneous recording; allow headroom. |
| Four software-transcoded streams | Start with 8 cores and 4 GB RAM | CPU encoding is demanding; measure your simultaneous workload before relying on four streams. |
| Light-use system volume | 32 GB or larger SSD | Add the rewind, recording and export budgets below; this allocation alone cannot hold a large library. |
| Multiview network | Wired gigabit Ethernet recommended | Headroom recommendation, not measured minimum throughput. |

### Storage and network budgets

At default full-quality bitrates, allow about **2.8 GB per recording hour** and
**5.6 GB per distinct source** for two-hour rewind, before overhead and additional
adaptive renditions. Four such rewind buffers need about 22.3 GB. Add the OS,
the default 5 GB DVR free-space reserve, recordings and exports separately; a
25/32 GB light-use disk cannot cover that combined workload. The DVR reserve
does not limit live-HLS storage or automatically delete old recordings.

New Multiview captures divide the 120-minute window over server tile capacity:
about 30 minutes and 0.61 GB per tile at capacity four and the default Multiview
bitrate, before overhead. Reused full-quality captures keep their original window.

Four full-quality outputs are about **24.8 Mbps to one client**, before overhead. Add traffic for each extra client, tuner input and segment-download bursts. Use wired gigabit Ethernet for Multiview where practical and leave substantial headroom. These are planning estimates, not sustained network measurements. Monitor space and inodes on both filesystems. The default DVR guard stops/refuses recordings below 5 GB free; it is neither a live-HLS quota nor automatic deletion of old recordings.

## Preflight results

### Act on the results

| Printed result | Next step |
| --- | --- |
| `PASS` | This check passed for this plan and moment. Read remaining results; it does not prove broadcast playback. |
| `WARN` | Follow its remedy before relying on the affected feature. Installation may proceed. |
| `WARN ... PLANNED` | Normal installation intends to create accounts/folders, add device groups or install opted-in packages. Nothing changed yet; installed checks must still pass. |
| `SKIP` | Check is inapplicable or pending provisioning. CPU mode skips VAAPI; hidden NextGen skips private tools. Pending account/package checks run after provisioning. |
| `FAIL` | Correct every blocker and rerun the same plan before installing. Exit status is 1 with blockers, 0 otherwise. Unknown installer options exit 2. |
| `NOT READY` | Final summary contains blockers; follow each remedy. |
| `READY FOR PROVISIONING` | Installation may proceed, with mandatory installed checks still pending. |
| `READY FOR SERVICE START` | Installed checks passed. Tuner/guide readiness may still be unverified if those checks warned. |

| Check subject | What to fix |
| --- | --- |
| Platform, init, Python, service interpreter | Use Linux with running systemd and distribution Python at `/usr/bin/python3`. |
| Commands/packages, CA certificates | Install listed packages yourself or opt into `--install-deps` on Debian/Ubuntu. |
| Sizing/service resources | Inspect guest/cgroup limits and allow headroom. These findings are advisory. |
| Invalid plan, trusted paths, privileged files, service identity/root/namespace overrides | Correct the reported path, ownership or custom unit override. Use supported unit/paths; do not loosen shared/system directory permissions. |
| Mount, filesystem, space/inodes, service/nginx access | Restore the intended mount, free space/inodes, and grant only needed read/write/traverse access. Below the DVR threshold means new recordings will be refused. Never recursively chown a shared volume. |
| Ports | Stop/reconfigure the competing listener or recheck an offered `WEB_PORT` alternative. A suggested port is not reserved. Backend conflicts require manual backend/nginx configuration reconciliation. |
| GPU device/selected encoder | Device presence alone is insufficient. Configure drivers/passthrough and service access. When NextGen is hidden, recheck an offered explicit `USE_VAAPI=false` alternative. A provisional CPU suggestion still needs installed runtime verification. |
| Adaptive quality | Supply missing FFmpeg filters or set file key `playback_rendition_limit=0`. The base encoder must pass; runtime has a bounded single-quality retry. |
| VAAPI decoding/NextGen broadcast | A synthetic encode cannot verify broadcast decode. Test a real channel after install. Enabled NextGen needs validated private tools and GPU encoding. |
| XMLTV | Supply a readable fresh file, clear the setting, or use the built-in guide fallback. |
| HDHomeRun discovery/lineup/service network | Check tuner scan, IP, DNS and routes. Server-first installation can proceed, with live TV unverified. |
| Advertised streaming names/mDNS | When `hdhomerun.local` is configured, preflight explicitly reports resolution of both that name and the DeviceID-derived `hdhr-xxxxxxxx.local` name. A missing device-specific name is advisory. Verified `hdhr-DEVICEID.local` stream aliases use the configured address and need no separate DNS override. The configured hostname must resolve inside the guest/service; an IP avoids that dependency. Other aliases must resolve exclusively to the configured tuner. Preflight checks effective stream names but opens no stream. With dependency opt-in, normal Debian/Ubuntu installation may add `avahi-daemon`/`libnss-mdns`; preflight does not. |

The final summary may offer shell-quoted alternative preflight/install commands. Rerun the proposed preflight before using its install command. Suggestions do not change your current plan, disable mount protection or waive remaining blockers.


## Optional: external recording storage and mount protection

Complete the local test first. Mount the drive persistently with your OS tools, then use a dedicated child folder. Rooftop TV does not format, mount or repair drives. Example, only after `/srv/recordings` is mounted:

```sh
sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=false REC_DIR=/srv/recordings/rooftoptv REC_MOUNT=/srv/recordings REC_REQUIRE_MOUNT=true ./install.sh --preflight --unattended --install-deps
sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=false REC_DIR=/srv/recordings/rooftoptv REC_MOUNT=/srv/recordings REC_REQUIRE_MOUNT=true ./install.sh --unattended --install-deps
```

On an existing server, wait for recordings to finish before installation. **Recordings folder** holds media; **Recording drive mount point** identifies its filesystem. **Require a mounted drive** makes that mount point mandatory and actually mounted. The folder must be a dedicated descendant on the same filesystem with no nested different filesystem. Mount loss stops/refuses recording to protect the underlying disk. With protection off, a blank mount point is allowed and the system disk may be used.

To change storage through Settings, enter all three values and choose **Check
folder**. If preparation is offered, **Create folder and grant access** needs
localhost/SSH access and an administrator-approved location.

Save remains disabled until the exact storage combination passes. Save and
restart in an idle window to apply all three values together. Media does not
move automatically. See the [folder-policy reference](SETTINGS.md#recording-folder-policy)
for administrator permissions and the
[storage-change procedure](MAINTENANCE.md#change-recording-storage) before moving
an existing library.

## Optional: XMLTV guide

No subscription or XMLTV producer is needed for built-in listings. Shipped config selects `/var/lib/rooftoptv/guide/sd.xml`; missing, unreadable, stale (72 hours by default) or unusable XMLTV falls back to SiliconDust. Clearing **XMLTV guide file** disables the external source. Allow the guide worker's next poll, up to 10 minutes while XMLTV is selected.

For longer listings, use the optional [Rooftop TV extended guide tools](EPG.md).
From the extracted package root, the default is local generation:

```sh
sudo bash tools/epg/setup-epg-host.sh
```

This installs/configures the Schedules Direct grabber under a dedicated account,
tests the first grab, then enables its nightly timer. Set **XMLTV guide file** to
`/var/lib/rooftoptv-epg/guide/sd.xml` and save. Credentials stay outside the
Rooftop TV account. Host mode publishes to explicitly allowed clients; pull mode
downloads from that host while preserving the producer's freshness timestamp.
See the guide for exact commands, requirements, verification and recovery.

Alternatively, supply any fresh, channel-matched XMLTV file readable by
`rooftoptv`, publishing by temporary file and atomic rename. Choose one writer.
The main installer does not enable an EPG producer. Keep one XMLTV writer and
follow the [switching procedure](EPG.md#switch-from-an-existing-guide-producer)
when replacing an existing producer.

See [Guide settings](SETTINGS.md#guide) for exact defaults and timing limits.

## Optional: hardware acceleration and NextGen

Have an administrator configure Intel VAAPI drivers and guest/container access first. Default device is `/dev/dri/renderD128`; `vaapi_device` is file-only. Installation adds existing render/video/device groups but does not install drivers or arrange passthrough. Recheck:

```sh
sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=true ./install.sh --preflight --unattended
```

Use the same overrides for installation, or enable **Use the GPU (VAAPI)** on an already prepared server. Existing captures keep launch settings; stop/retune for a new capture. Leave **GPU decoding** off initially (the default); software decoding is more robust for broadcasts. Synthetic encode success does not establish broadcast decoding or four-stream capacity.

NextGen is optional and hidden by default. It requires administrator-supplied
AC-4/HDR media tools, GPU encoding and DRM-free stations. See the
[NextGen tool requirements](SETTINGS.md#nextgen-media-tools) before enabling it.

## Server addresses and reverse proxies

Use the server's own IP address or hostname. Requests with an unrelated Host header and browser actions from another origin are rejected. Native clients continue to use the same Host allowlist without a viewer login. The installer permits discovered interface addresses, resolved local names, the hostname, its `.local` name and localhost. On restricted hosts where interface discovery is unavailable, configure any additional reachable address in `allowed_hosts`; rerun the installer in a maintenance window if its interface addresses change.

For an additional DNS name, an administrator can add file-only `"allowed_hosts": ["tv.example.net"]` to `/etc/rooftoptv/config.json`, then run preflight and the installer to update nginx and restart the backend. Use names without a scheme, path or port. A reverse proxy must preserve the original Host header. Keep the web UI and API on the same origin. File-only `allowed_origins` can name exact trusted origins (scheme, hostname and optional port); it requires a restart and does not permit requests marked cross-site by the browser.

The [shared access model](#access-model-and-deployment-scope) still applies behind a proxy or VPN. Preserve the Authorization request header and WWW-Authenticate response so browser password authentication can work; do not bypass the installer's backend route for `config.html` with a static copy. Do not forward `/api/recording-folder/prepare` through a reverse proxy: a proxy on this server can appear to be localhost and defeat that route's localhost-only assumptions. Use direct localhost/SSH access plus the admin password when enabled. TLS and DNS aliases alone do not enable Settings protection; set the optional password separately.
