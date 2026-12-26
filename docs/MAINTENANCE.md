# Maintain Rooftop TV

Use this guide for the native systemd/nginx installation. See [Install](INSTALL.md) for setup and [Settings](SETTINGS.md) for activation rules. Commands run on the Linux server with administrator access. Substitute custom paths/ports where configured.

For a Docker installation, use [Linux Docker maintenance](../docker/MAINTENANCE.md)
instead of the native service/installer commands below.

Viewing and DVR remain shared over the trusted LAN/VPN listener. The optional
Settings password protects configuration and restart actions, not individual
recording libraries or every administrative operation. Use username `admin` when
prompted. See the [access model](INSTALL.md#access-model-and-deployment-scope),
[password controls](SETTINGS.md#admin-password) and
[playback troubleshooting](#playback-will-not-start).

Configuration is read through `/etc/rooftoptv/config.json`, a root-owned symlink
to `/etc/rooftoptv/settings/config.json`. Only the dedicated `settings` directory
is service-writable; saves replace its file atomically. Keep `/etc/rooftoptv` and
`recording-folders.json` root-owned. Back up the whole configuration tree,
including the link and its target. Do not broaden directory permissions to work
around a failed save.

MP4 exports permit at most four running/queued jobs in total, with one export running at a time. When the queue is full, wait for an export to finish and retry.

After canceling a queued export, wait for the active export to finish if the queue is still full.

## Before a restart, update or storage change

Open **Status** (`/status.html`) and **Recordings** → **Recording** / **Scheduled**. Wait for active captures and MP4 exports to finish and choose a window before the next scheduled job. An installer update always restarts Rooftop TV at activation; it does not drain recordings first.

Restart effects:

- Restart terminates live captures; clients attempt reconnection, with interrupted playback and lost live-buffer continuity. Startup clears leftover HLS directories.
- An active **shared-segment recording** (retaining a live capture's segments) is finalized as partial on startup with a server-restarted/capture-epoch-ended note. It does not resume that capture epoch.
- Other active recordings attempt to append/resume if more than about five seconds remain before their scheduled end. There is a gap; tuner, encoder and storage admission can still fail. Already-ended recordings are finalized instead. Canceled jobs are not resumed.
- Interrupted MP4 exports leave cleanup work; startup removes partial export files. Check export status and retry from the web once healthy.
- Saving storage values does not redirect an active capture: folder, mount and protection remain the old running combination until restart. Switching roots does not move files; startup/resumption then uses the new root, so old media may be missing. Do not change roots during recording.
- Raising the free-space stop threshold can affect active recordings on subsequent checks. Protected mount loss stops/refuses capture and avoids writing to the underlying OS directory; restoring a drive does not recreate video already missed or automatically rebook failed jobs.

Wait for recordings and exports before a restart. If the restart times out, check service health before retrying.

## Recover a lost admin password

**Rerun the installer interactively and enter a new admin password.** The old web
password is not required; server OS administrator access is required.

1. Use the matching installation package,
   extracted into a fresh directory. Wait for viewing/recording captures and
   exports to finish: installation restarts Rooftop TV.
2. From that package directory, run:

   ```sh
   sudo bash ./install.sh
   ```

3. Enter and confirm a replacement at the optional admin-password prompt. Do not
   use `--unattended`; it skips the prompt. Blank input keeps the old password.
4. Open `config.html` and sign in as **admin** with the new password. Old browser
   credentials will no longer work.

Other saved settings are preserved when no configuration overrides are supplied;
avoid stale `TUNER_HOST`, `USE_VAAPI`, recording-path or other installer overrides.

When the password is known, use Settings → **Admin password** instead. That change
applies immediately without a service restart.

## Check service health and logs

```sh
sudo systemctl status rooftoptv nginx --no-pager
sudo systemctl is-active rooftoptv nginx
sudo journalctl -u rooftoptv -n 100 --no-pager
sudo journalctl -u rooftoptv -f
sudo nginx -t
python3 - <<'PY'
import json, urllib.request
for path in ("/api/info", "/api/status"):
    with urllib.request.urlopen("http://127.0.0.1:8108" + path, timeout=15) as response:
        json.load(response)
        print(path, response.status)
PY
```

Press Ctrl+C to stop following logs. The Python HTTP check uses an installed prerequisite; `curl` is optional and is not installed by Rooftop TV. Later troubleshooting examples using curl require that tool separately, or use Python `urllib.request` as above. Use the configured web port if changed. Backend 8109 normally listens only on `127.0.0.1`; clients should use nginx. The service runs as `rooftoptv:rooftoptv` and systemd restarts it after three seconds on exit. Repeated restarts indicate a fault, not successful recovery. Inspect the first error and `systemctl cat rooftoptv` for administrator drop-ins. Avoid publishing configuration or logs containing private network/account information.

Web/Android **Status** shows sessions, tuners, active/upcoming recordings, disk and storage warnings. **Recordings** → **Issues** shows item-level notes. A recording's own `ffmpeg.log` is under its ID directory. If optional EPG is enabled:

```sh
sudo systemctl list-timers rooftoptv-epg-update.timer
sudo journalctl -u rooftoptv-epg-update.service -n 60 --no-pager
```

These commands apply to the optional [extended guide tools](EPG.md). If another
XMLTV producer is installed, identify its timer before enabling a replacement;
keep one writer per XMLTV file.

For tuner signal measurements, use the standalone [HDHomeRun diagnostic tools](../tools/hdhr/README.md).
Run the scanner with no live streams/recordings or imminent recordings for best
results. Reduce `--workers` when other streams must remain. ATSC 1.0 uses the
requested free-tuner parallelism; NextGen and failed-channel retries are serial.
The monitor is read-only and can run concurrently. These tools do not install
services, change tuner configuration or prove decoded playback quality.

## Know the files and check space

| Path (default) | Contents / backup importance |
| --- | --- |
| `/etc/rooftoptv/config.json` | Saved server settings; preserve. Settings defaults do not overwrite existing choices during updates. |
| `/etc/rooftoptv/settings/admin-auth.json` | Optional salted admin-password hash; service-owned mode 600. Sensitive even though it is not plaintext. Included by backing up the whole config tree; preserve ownership/mode and private backup access. |
| `/etc/rooftoptv/recording-folders.json` | Root-owned approved locations, recording exclusions and application exclusions; preserve with ownership/modes. |
| `/var/lib/rooftoptv/dvr.json` | DVR jobs, series rules and playback positions; preserve. |
| `/var/lib/rooftoptv/recordings/<ID>/` | Recording playlists, media segments, `meta.json`, logs and exports; preserve whole directories. Folder may be custom/external. |
| `/var/lib/rooftoptv/hls` | Temporary live media and guide cache; regenerated, not the DVR library. Restart discards live stream directories. |
| `/var/lib/rooftoptv/guide/sd.xml` | Optional XMLTV output; preserve producer configuration/source rather than relying only on this generated file. |
| `/var/lib/rooftoptv-epg/private` | Dedicated guide account's HOME; secret configuration/cache, mode 700. Back up privately and preserve ownership/mode. |
| `/var/lib/rooftoptv-epg/guide/sd.xml` | Optional local/pulled XMLTV output; app-readable, guide-account writable. |
| `/etc/rooftoptv-epg`, `/opt/rooftoptv-epg`, `/var/backups/rooftoptv-epg` | Optional guide mode/runtime/managed-file recovery records; see the extended guide. |
| `/opt/rooftoptv`, `/var/www/rooftoptv` | Installed code/helpers and web files; reproducible from the retained matching install package. |
| `/etc/systemd/system/rooftoptv.service`, `/etc/nginx/sites-available/rooftoptv` | Service/nginx configuration; preserve local changes/drop-ins and enabled-site link. |
| `/etc/sudoers.d/rooftoptv-recording-folder` | Restricted helper policy; managed by installer. |
| `/var/backups/rooftoptv/install-*` | Per-install managed-file backups/rollback scripts; not a full DVR/media backup. |

```sh
df -h /var/lib/rooftoptv/hls /var/lib/rooftoptv/recordings
df -i /var/lib/rooftoptv/hls /var/lib/rooftoptv/recordings
sudo du -sh /var/lib/rooftoptv/hls /var/lib/rooftoptv/recordings
```

For external storage also check `findmnt --mountpoint /srv/recordings` before interpreting free space: a missing mount can otherwise show the system disk. Use the actual configured recording root. Default 5 GB free-space guard applies to recordings, not live HLS. Rewind/adaptive renditions and MP4 exports need extra capacity. Delete unwanted recordings through the library so metadata stays consistent; do not remove active HLS/DVR segment files manually.

## Back up configuration and DVR data

Keep a private copy on a separate disk/host. A backup on the recording disk alone does not protect against that disk failing. For a consistent snapshot, first wait for recordings/exports to finish, then stop Rooftop TV; scheduling and viewing are unavailable while stopped. Do not stop nginx if other sites depend on it.

For **default local recording storage**, first prepare and mount `/mnt/backup` as a separate backup filesystem. The example below checks that exact mount and available bytes before stopping the service, then creates a new private snapshot directory. Run while the schedule is idle. If recordings use another folder, change `recording_root` and verify its mount separately before starting.

```sh
sudo bash <<'SH'
set -euo pipefail
umask 077
backup_mount=/mnt/backup
recording_root=/var/lib/rooftoptv/recordings
findmnt -rn --mountpoint "$backup_mount" --output TARGET >/dev/null || {
    echo 'Backup filesystem is not mounted; service was not stopped.' >&2; exit 1;
}
systemctl is-active --quiet rooftoptv
needed=$(du -sb /etc/rooftoptv /var/lib/rooftoptv/dvr.json "$recording_root" | awk '{n += $1} END {printf "%.0f", n}')
available=$(df -B1 --output=avail "$backup_mount" | tail -n 1)
# Estimate payload plus 20% and 1 GB margin; not a guarantee against later growth.
test "$available" -gt "$((needed + needed / 5 + 1000000000))" || {
    echo 'Insufficient backup space; service was not stopped.' >&2; exit 1;
}
snapshot=$(mktemp -d "$backup_mount/rooftoptv-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
systemctl stop rooftoptv
trap 'systemctl start rooftoptv' EXIT
tar --acls --xattrs -cpf "$snapshot/config-state.tar" -C / etc/rooftoptv var/lib/rooftoptv/dvr.json
tar --acls --xattrs -cpf "$snapshot/recordings.tar" -C "$recording_root" .
tar -tf "$snapshot/config-state.tar" >/dev/null
tar -tf "$snapshot/recordings.tar" >/dev/null
(cd "$snapshot" && sha256sum config-state.tar recordings.tar > SHA256SUMS)
touch "$snapshot/COMPLETE"
systemctl start rooftoptv
trap - EXIT
printf 'Completed private backup: %s\n' "$snapshot"
SH
```

If any archive/check fails, the block attempts to start the unchanged service, leaves the incomplete snapshot private, and does not create `COMPLETE`. Read the error, check service health and correct the problem before retrying. Never treat an incomplete directory as a good backup. This mount check protects against an already absent mount, not every possible disconnect during backup; inspect failures and keep an independent known-good snapshot. The free-space estimate includes headroom but cannot guarantee a heavily changing or unusually small-file-heavy backup fits.

Also preserve the matching install archive/checksum, custom unit drop-ins/nginx configuration, storage mount configuration, and optional XMLTV producer HOME/configuration (if present), with private permissions. Never copy credentials into documentation or release packages. Listing an archive is only an integrity sanity check; verify restoration to scratch storage before relying on it. Large libraries may warrant filesystem snapshots or incremental backup tools; those are administrator-managed, not installer features.

## Update using the installer

1. Download the new package from [releases](https://github.com/netscooby/rooftoptv/releases), use the [fresh-directory extraction procedure](INSTALL.md#2-get-the-package) to verify outer/inner checksums with stop-on-failure commands, and retain the previous package. Never extract over an older package directory. Review the package verification notes and the release notes for compatibility. There is no automatic update channel, Git remote update or Android store distribution.
2. Check active/upcoming recordings and exports, then back up configuration/state/media as above.
3. From the new extracted package, run the current plan without overrides unless intentionally changing saved settings:

   ```sh
   sudo ./install.sh --preflight --unattended
   # Only if you want missing dependencies installed:
   sudo ./install.sh --preflight --unattended --install-deps
   ```

4. Correct every blocker. Keep any explicit environment choices identical between the preflight and installation. Install with the matching dependency choice:

   ```sh
   sudo ./install.sh --unattended
   # Or, when opted into dependency installation:
   sudo ./install.sh --unattended --install-deps
   ```

5. Record the printed `/var/backups/rooftoptv/install-*` path. Check service health, nginx validation, saved settings, storage mount and library, then test live video/audio and a short recording/playback. Check Issues afterward.

Updates use existing saved config with runtime defaults for missing keys, preserve the root-approved folder policy, replace managed code/web/unit files and restart the backend. They do not move/delete recordings or back up all DVR media/state for you. System packages/accounts/groups/directories changed during provisioning may remain even after rollback. See [installer precedence](INSTALL.md#4-install-without-prompts).

Update Android separately using the supplied APK signed with the same key. An update that supplies `rooftoptv.apk` replaces the server-published APK. An APK-free update leaves any previously published `/rooftoptv.apk` in place; its version can therefore be older than the server. No update pushes it to devices. Verify the served APK against the intended APK’s version and SHA-256 using [the client download check](#verify-and-install-the-android-apk). Reconnect clients after the server is healthy.

## Verify and install the Android APK

Download the signed APK from [releases](https://github.com/netscooby/rooftoptv/releases), or use `rooftoptv.apk` from the Linux install archive. After installation, an included APK is served at `http://SERVER-IP:8108/rooftoptv.apk`. **An APK-free server update retains the previously published APK**, so that URL alone does not identify the current client build. A 404 means no APK has been published there. Do not assume matching server/client version numbers prove matching builds.

On an administrator workstation with Android SDK Build-Tools (`aapt`), `curl` and `sha256sum` on PATH, compare the served file with the **expected APK from the release or verified package**. Replace the expected path and server URL in this Bash block. Stop if any command fails:

```sh
bash <<'SH'
set -euo pipefail
expected_apk=/absolute/path/to/expected-rooftoptv.apk
checked=$(mktemp -d "$PWD/rooftoptv-apk-check-XXXXXXXX")
curl --fail --location --output "$checked/served.apk" http://SERVER-IP:8108/rooftoptv.apk
expected_sha=$(sha256sum "$expected_apk" | awk '{print $1}')
printf '%s  %s\n' "$expected_sha" "$checked/served.apk" | sha256sum --check -
expected_version=$(aapt dump badging "$expected_apk" | sed -n '/^package:/p')
served_version=$(aapt dump badging "$checked/served.apk" | sed -n '/^package:/p')
test -n "$expected_version"
test "$served_version" = "$expected_version"
printf 'Expected package/version: %s\nServed package/version: %s\n' "$expected_version" "$served_version"
printf 'Verified APK: %s\n' "$checked/served.apk"
SH
```

The package line includes application ID, `versionCode` and `versionName`; confirm `com.netscooby.rooftoptv`. SHA-256 must match as well. If you have only an expected SHA-256 and version from the release, check the downloaded file with `sha256sum` and `aapt dump badging` against those exact values. If they differ, obtain/install the expected APK directly or publish an update that explicitly supplies it. Keep the previously published APK for recovery if needed.

For network ADB sideloading, enable debugging using the TV's controls and
authorize the workstation. Use Android SDK Platform-Tools (`adb`). Availability
and pairing requirements vary by device:

```sh
adb connect TV-IP:5555
adb -s TV-IP:5555 install -r /absolute/path/to/verified/served.apk
adb -s TV-IP:5555 shell am start -n com.netscooby.rooftoptv/.MainActivity
```

Use the actual debug address/port and the verified APK path printed above. If the device requires wireless pairing, pair it through its supported ADB workflow first; do not assume port 5555 is enabled. `install -r` preserves app data only with a compatible signature. A signing-key mismatch needs the correct signed APK, or a deliberate uninstall that loses preferences. Then launch Rooftop TV and **Connect** to the web URL. Turn debugging off when no longer needed.


## Android updates and rollback

Android normally blocks an in-place downgrade to a lower version code even
when the APK has the same signer. Returning to a lower-code APK may require uninstall/reinstall, removing
local Sources and app preferences. Record needed device settings privately
before sideloading. Uninstalling Android does not delete server recordings or
server settings. A higher-code recovery build can preserve the normal upgrade
path. Do not assume retaining the old APK guarantees a data-preserving rollback.


## Recover an install or update

The installer attempts automatic managed-file rollback after a deployment-stage failure. Read its output before trying another installation. If rollback was incomplete, correct the reported cause (for example invalid nginx configuration), inspect the generated script and run the exact backup's script:

```sh
sudo less /var/backups/rooftoptv/install-XXXXXXXX/rollback.sh
sudo bash /var/backups/rooftoptv/install-XXXXXXXX/rollback.sh
sudo nginx -t
sudo systemctl status rooftoptv nginx --no-pager
```

Replace `install-XXXXXXXX` with the **actual** failed update's backup directory; do not choose one by guesswork. The script restores/removes managed target files and reloads systemd; service/nginx activation restoration depends on whether activation had begun and the previous active/enabled state. It does not reverse apt transactions, account/group provisioning, directories/ACLs or recording writes. Restoring an older config also changes settings made since that snapshot. Plan rollback like a restart, with no active recordings.

### Restore configuration and media

Install the matching package on the replacement host so the `rooftoptv` account and managed helper/unit/nginx files exist. Stop Rooftop TV before restoring state. For an existing host, retain a private copy of its current config/state/media first. Restore only trusted, app-created archives; inspect their listings. Replace the snapshot path below with the actual completed backup:

```sh
bash <<'SH'
set -euo pipefail
sudo test -f /mnt/backup/rooftoptv-SNAPSHOT/COMPLETE
sudo bash -c 'cd /mnt/backup/rooftoptv-SNAPSHOT && sha256sum -c SHA256SUMS'
sudo tar -tf /mnt/backup/rooftoptv-SNAPSHOT/config-state.tar
sudo tar -tf /mnt/backup/rooftoptv-SNAPSHOT/recordings.tar
sudo systemctl stop rooftoptv
sudo tar --no-same-owner --no-acls --no-xattrs -xpf /mnt/backup/rooftoptv-SNAPSHOT/config-state.tar -C /
sudo chown root:root /etc/rooftoptv /etc/rooftoptv/recording-folders.json
sudo chmod 755 /etc/rooftoptv
sudo chown rooftoptv:rooftoptv /etc/rooftoptv/settings
sudo chmod 750 /etc/rooftoptv/settings
sudo chmod 644 /etc/rooftoptv/recording-folders.json
sudo chown rooftoptv:rooftoptv /etc/rooftoptv/config.json /var/lib/rooftoptv/dvr.json
sudo chmod 640 /etc/rooftoptv/config.json
if sudo test -e /etc/rooftoptv/settings/admin-auth.json; then
    sudo test ! -L /etc/rooftoptv/settings/admin-auth.json
    sudo chown rooftoptv:rooftoptv /etc/rooftoptv/settings/admin-auth.json
    sudo chmod 600 /etc/rooftoptv/settings/admin-auth.json
fi
sudo chmod 600 /var/lib/rooftoptv/dvr.json
id rooftoptv
SH
```

These examples use default `dvr.json` location. Review restored storage paths, approved-folder policy and tuner address before starting; a replacement host may differ. Mount protected storage first. Prepare an **empty dedicated recording root** owned by/accessible to the target host's service account, using the folder setup procedure or administrator tools. Do not extract into a shared volume root or merge over an existing library.

For example, after preparing the restored configuration's default root, stream the private archive into extraction running as the target service account:

```sh
bash <<'SH'
set -euo pipefail
test ! -L /var/lib/rooftoptv/recordings
existing=$(sudo find /var/lib/rooftoptv/recordings -mindepth 1 -print -quit)
test -z "$existing"
sudo cat /mnt/backup/rooftoptv-SNAPSHOT/recordings.tar | sudo -u rooftoptv tar --no-same-owner --no-same-permissions --no-acls --no-xattrs -xf - -C /var/lib/rooftoptv/recordings
sudo -u rooftoptv test -r /etc/rooftoptv/config.json
sudo -u rooftoptv test -r /var/lib/rooftoptv/dvr.json
sudo -u rooftoptv test -w /var/lib/rooftoptv/dvr.json
unreadable=$(sudo -u rooftoptv find /var/lib/rooftoptv/recordings -type f ! -readable -print)
test -z "$unreadable"
inaccessible=$(sudo -u rooftoptv find /var/lib/rooftoptv/recordings -type d ! -executable -print)
test -z "$inaccessible"
sudo -u rooftoptv sh -c 'probe=$(mktemp "$1/.restore-check-XXXXXXXX") && rm -- "$probe"' sh /var/lib/rooftoptv/recordings
SH
```

The blocks stop on checksum, extraction or access errors. The second also refuses a nonempty target and checks for unreadable files or untraversable directories. Leave the service stopped and correct any failure before continuing. Restore into a disposable empty directory first to validate the backup procedure before relying on it. For custom storage, substitute its actual mounted dedicated root everywhere.

A new host can assign different numeric UID/GID values to `rooftoptv`. Extracting recording media as the **new host's account**, without archive ownership/ACLs, avoids retaining stale numeric identities. Configuration and DVR state are explicitly assigned to that account; the privileged policy/parent stay root-owned. Do not recursively chown or clear ACLs on a shared mount. If your storage needs shared group/ACL access, recreate the intended grants using identities on the target host after restoration, then repeat the probes. Keep original ACL/xattr backups for administrator review; the portable restore example deliberately does not replay them.

Restore custom service/nginx overrides only after reviewing target-host paths. Run `sudo nginx -t` and the matching extracted package's `sudo ./install.sh --preflight --unattended`; correct blockers. Start `sudo systemctl start rooftoptv`, check Status/library/Issues and schedules, play restored media and make a new test recording. Keep the backup until these pass. Do not restore outdated privileged helpers independently of their matching installer.

Startup can discover recording folders containing `meta.json` that are absent from `dvr.json`; this is a limited media-library recovery aid, not recovery of lost future jobs/series rules/positions. Do not rely on it instead of backing up state. Restart can attempt to resume a snapshot's active job if its end time remains; avoid restoring stale active state blindly. Keep backups until playback and schedules are checked.

## Change recording storage

Configuration cutover is the **last step after a verified copy**. Do not save the new root before copying: a reboot or automatic restart could activate an empty destination.

1. Finish recordings/exports, choose an idle schedule window, and back up config, state and media. Record all three old storage values. Mount/prepare the new dedicated root using [external storage setup](INSTALL.md#optional-external-recording-storage-and-mount-protection). In Settings you may **Check folder** and prepare an approved location, but **do not Save changes yet**. The saved configuration must still name the old root.
2. Stop Rooftop TV for the consistent copy: `sudo systemctl stop rooftoptv`. Copy complete recording ID directories, including metadata, playlists and exports. Example using separately installed `rsync` (not an installer dependency), after verifying the real source/destination paths and destination mount:

   ```sh
   sudo rsync -aH --acls --xattrs --one-file-system -- /OLD/DEDICATED-ROOT/ /NEW/DEDICATED-ROOT/
   sudo rsync -aH --acls --xattrs --one-file-system --checksum --dry-run --itemize-changes -- /OLD/DEDICATED-ROOT/ /NEW/DEDICATED-ROOT/
   ```

   Both commands must succeed; the verification should report no differences. Do not add `--delete`, merge unrelated libraries or remove source files. Keep `dvr.json` and IDs unchanged. Confirm destination mount and service read/write/traverse access as in the restore checks. On another host, use the restore ownership procedure rather than blindly copying numeric ACL identities.
3. **If copying or verification fails, leave the saved configuration unchanged.** Start `sudo systemctl start rooftoptv` to bring the old root back online. Check Status and schedules. Retain partial destination files for diagnosis/retry; the next consistent copy must again happen with the service stopped. A reboot before cutover still uses the old saved root.
4. Only after the copy passes, while Rooftop TV is stopped, retain a private copy of `/etc/rooftoptv/config.json` and use `sudoedit /etc/rooftoptv/config.json` to change `recordings_dir`, `recordings_mount` and `recordings_require_mount` together. Keep valid JSON and other settings unchanged. Check with `sudo -u rooftoptv python3 -m json.tool /etc/rooftoptv/config.json >/dev/null`, then run the matching extracted package's `sudo ./install.sh --preflight --unattended`. Do not run installation just to change storage. Correct every blocker before starting.
5. Start `sudo systemctl start rooftoptv`; the nginx `/rec/` proxy follows the running root automatically. Verify old playback, schedules, Status and a new recording/playback. Keep the old root and backup.
6. If activation fails before new work is recorded, stop the service, restore the retained old config with its original ownership/mode, verify the old mount/access, and start the service. If anything has already been recorded to the new root, keep the service stopped until those new ID folders and current metadata have been reconciled; do not silently discard new recordings or restore a stale state snapshot. There is no automatic library merge.

## Uninstall the native server

Back up configuration, DVR state and recordings first. Wait for recordings and
exports to finish. Inspect `systemctl cat rooftoptv` for custom unit paths or
drop-ins. These steps remove the native service and nginx site while
retaining saved data, media, dependencies, the service account and recovery files:

```sh
sudo systemctl disable --now rooftoptv
sudo rm -f -- /etc/nginx/sites-enabled/rooftoptv /etc/nginx/sites-available/rooftoptv
sudo nginx -t && sudo systemctl reload nginx
sudo rm -f -- /etc/systemd/system/rooftoptv.service /etc/sudoers.d/rooftoptv-recording-folder
sudo systemctl daemon-reload
```

Keep nginx running if other sites use it. If nginx validation fails, correct it
before reloading.

After verifying backups, remove the dedicated application-code directory
`/opt/rooftoptv` and its dedicated web root (default `/var/www/rooftoptv`) only
after confirming they contain no files needed by another application. Inspect
custom paths and symlinks before any recursive removal. Retain `/etc/rooftoptv`,
`/var/lib/rooftoptv`, custom/external recording folders and
`/var/backups/rooftoptv` until you deliberately decide to delete that data.
Do not remove a shared mount root or uninstall dependencies used by other apps.

The optional guide generator has separate units and data; follow
[guide removal](EPG.md#rerun-recover-and-remove) if installed. For Docker, use
[container removal](../docker/MAINTENANCE.md#uninstall).

## Troubleshoot

### Tuner cannot be reached

1. From the server, check `curl -fsS http://TUNER-IP/discover.json` and `curl -fsS http://TUNER-IP/lineup.json`. Do not publish discovery output containing device authorization data.
2. Confirm tuner power/network, its scanned lineup, guest routes/firewall and **HDHomeRun address**. The server uses a configured host, not automatic broadcast discovery. Save/restart for an address change after recordings finish.
3. Inspect effective stream hostnames in preflight. Capture replaces a verified `hdhr-DEVICEID.local` alias with the configured tuner address, preserving its streaming port/path/query. Only the configured hostname needs DNS for that case; use a reserved IP across subnets when mDNS is unavailable. Wrong device IDs and off-device destinations are rejected. Other aliases must resolve exclusively to the configured tuner. Dependency-opted installation can set up Debian/Ubuntu mDNS, but does not provide cross-VLAN reflection.
4. If metadata works but tuning fails, check physical tuner occupancy by other apps and the FFmpeg log. Preflight never claims a tuner, so metadata success alone is not playback acceptance.

### 403 Unrecognized Host

Use the Rooftop TV server's reachable LAN/VPN address and web port. If an intended
address or DNS name is rejected, an administrator must add it to `allowed_hosts`
and regenerate the native nginx configuration with the installer in an idle
maintenance window. Preserve the original Host header through reverse proxies.
Do not disable Host/Origin checks. See
[server addresses and reverse proxies](INSTALL.md#server-addresses-and-reverse-proxies).
Docker uses its [alias procedure](../docker/MAINTENANCE.md#change-a-tuner-address-or-server-alias).

### DVR state could not be loaded

Read the warning in Status or Recordings; it names the retained backup. Valid
recordings and series rules remain available when individual entries are invalid.
Rejected entries are isolated, and their original state is copied beside the
configured state file as `dvr.json.rejected-<SUFFIX>.bak`. An unreadable file uses
`.unreadable-<SUFFIX>.bak`. Non-finite numbers use `.nonfinite-<SUFFIX>.bak` before
repair; active jobs with invalid times are marked failed, and invalid resume
positions reset to zero. Keep these copies private. They contain the original
input and may require repair; they are not verified usable backups.

Recovery warnings persist across restarts. If creating or syncing a recovery
copy fails, state saving is disabled for that process. For unreadable recording
metadata, repair the affected `meta.json` files and restart to check import.

For recovery, choose an idle window and stop Rooftop TV. Retain the current state,
recovery copies and media before editing anything. Restore a verified state or
repair the affected entries while preserving valid recordings and rules. Do not
copy a damaged recovery file over the current state without validating it. Keep
the service's ownership and permissions; see
[restore configuration and media](#restore-configuration-and-media).

After reconciling the entries, remove `recovery_problem` from the stopped-service
state to acknowledge the warning. Remove only repaired or deliberately dismissed
IDs from `quarantined_ids` and `quarantined_series_ids`. These fields prevent
sidecars from reimporting rejected recordings and preserve bookings belonging to
isolated rules. Start the service and check Status, Scheduled, Series and playback
before discarding any recovery material. Recording metadata can restore parts of
the media library, but cannot recreate lost future schedules or series rules.

### DVR save errors

Check **Recordings** and **Status** before retrying. A failed booking or series
scan can leave changes in memory. A restart can lose them. A failed cancellation
or series deletion keeps the original schedule. If recording files were removed
before a save failed, the library entry remains. Check storage and retry deletion
to remove the entry.

If **Stop Recording** returns a save error, the recording is still running.
Free space or restore access on the disk that holds `dvr.json`, then stop it
again. If the warning says state saving is disabled, fix the storage problem
and restart Rooftop TV. A recording with time remaining can resume after the
restart; stop it again if needed.

On Linux, extensions, cancellations, deletions and series toggles need space
for a temporary copy of the DVR state. If the directory sync fails after
replacement, the server tries to restore the previous state. If restoration
succeeds, the action returns an error. Check the schedule before retrying,
especially after a power loss.

If the warning says the change was applied, **do not repeat it**. Check the
recording end time, series setting and pending bookings. A successful save clears
the warning. Find the retained `dvr.json.rollback-<SUFFIX>` copy, if any, in the
warning or service journal. Keep it private. In an idle window, stop the service
and compare the copy with the current state. Preserve newer bookings and follow
the [recovery steps](#dvr-state-could-not-be-loaded) before restarting.

### Empty guide

1. Clear guide filters, confirm server date/time/timezone and a populated tuner lineup. Allow initial download/retry; check `journalctl -u rooftoptv` for guide errors.
2. Built-in guide needs tuner metadata/auth and outbound guide access. For XMLTV, check configured path, service read access, channel matching and modification time against **Ignore the XMLTV file after (hours)**. Missing/stale/unusable files fall back to SiliconDust.
3. Check optional producer service/timer/path logs. A running timer does not prove its output is valid. For administrator diagnosis inspect `/api/guide/debug`; it reports channel matching. `POST /api/guide/refresh` requests a refresh, limited to once per five minutes; avoid repeated forced downloads.

### Missing recording mount

1. Check **Status** storage warning, **Recordings** → **Issues**, and `findmnt --mountpoint /srv/recordings` using your actual mount path.
2. Restore the intended drive/mount using OS tools; confirm the dedicated folder is on that filesystem and the service can traverse/write it. Do not turn protection off just to clear the error or create folders on the underlying disk.
3. Use **Check folder** after correction. Review stopped/failed jobs and schedule a new recording if still needed; mount restoration cannot recover missed video. If deliberately switching to local storage, follow the full storage-change procedure.

### Playback will not start

1. Check server URL/port from the client and service health. Read the client error; retry once after correcting the cause. For Android, record the device model, channel, approximate time, playback mode and on-screen error; use standard Android logcat for further troubleshooting.
2. Check Status for tuner limits and storage warnings, and the service/recording FFmpeg logs. For GPU errors run preflight with the intended mode; drivers/device access must work as `rooftoptv`. CPU mode is an explicit choice and may need more resources.
3. Test a DRM-free ATSC 1.0 channel first. NextGen is hidden by default and needs private tools plus GPU; DRM is unsupported.
4. If only one client struggles, try fewer tiles/lower quality, check its network, or try Android **Compatibility** playback mode and retune. Native-HLS browser quality controls differ from HLS.js. If a rewound position expired, choose **Go Live**.
5. If only a recording fails, inspect its Issues note, mount, complete ID folder and `ffmpeg.log`. A metadata entry without its media files cannot play. Restart only after checking other active recordings.

If **Fast start** is on, turn it off in server Settings and save. Wait for other
viewers and recordings to release the old capture, then start a new one.
See [Fast start](SETTINGS.md#tuner--streams).

## Runtime privacy and sharing

Any admitted client can see other viewers' IP addresses and current live or
recorded viewing activity on Status. Optional Settings authentication does not
hide that shared Status information. Screenshots and copied responses can expose
those addresses, recording titles, channels and event times.

Signal-scan CSVs identify selected channels/stations and contain sample times,
tuner indices, signal details and device errors. Application/proxy access logs
can identify client addresses and requested media paths. Scan requests carry tokens in headers or JSON bodies. Do not configure a proxy
to log those headers or bodies. Keep tokens and raw diagnostics
out of issue reports, shared screenshots and distributed source/assets; use
synthetic examples or private, access-controlled reports.
