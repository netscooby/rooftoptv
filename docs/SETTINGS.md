# Rooftop TV Settings Reference

Open `http://<SERVER>:8108/config.html` (or your configured web port), signing
in as `admin` if a password is enabled. Defaults below apply to new installations
unless a packaged selection is noted. Saved installations retain their choices.

## Client settings

For antenna alignment, signal scans and tuner monitoring, see the
[web tools guide](WEB_TOOLS.md).

The web guide's navigation menu includes **Settings**. Android retains its
app Settings menu. These preferences belong to the browser or app installation;
server configuration remains under **Server settings** on the web. Android
Settings offers **Sources** and **App settings**, without a Server settings link.

- **Playback** selects Normal or Compatibility for newly started or retuned
  channels. Normal permits adaptive/manual quality; Compatibility selects the
  server's single-quality caption playlist. Native browser HLS manages quality
  automatically. Web and Android phones default to Normal; Android TV defaults to Compatibility.
  Choose playback quality from the player's **Quality** control or Multiview tile
  actions; the Settings **Playback** entry selects Normal or Compatibility.
- **Multiview tiles** limits newly added screens, bounded by server capacity.
  Lowering the web limit leaves existing screens playing.
- **Diagnostics overlay** defaults to Off and saves locally. Enabling it adds
  decoded stream resolution, HDHomeRun streaming rate, modulation, signal
  strength, signal quality, symbol quality and frequency to each playing screen.
  Resolution describes client playback; tuner metrics describe current reception,
  even when playback is paused or behind live. Streaming rate uses the tuner's
  `NetworkRate` in bits per second, not the encoded HLS bitrate or download speed.
  Frequency is displayed in MHz; the three quality measurements are percentages.

Unavailable readings show **Unavailable**. The overlay does not use a tuner.
During recording playback, it shows resolution without live reception data.

Zooming a web Multiview tile displays only that tile's overlay while the other
tiles keep playing. Zoom controls hide after five seconds without interaction;
Down hides them immediately, and Up or Enter reveals them again.
The zoom bar's **Tile Actions** button opens channel, captions, quality, playback
and screen-management actions without returning to the grid first.

## Saving and activation

Sign in as `admin` if Settings protection is enabled. See the
[access model](INSTALL.md#access-model-and-deployment-scope) for its scope.

Edit a field, then choose **Save changes**. Except for **reset**, editing alone does not save. Most changes update the running configuration on save; encoder/profile changes affect newly started captures, not existing FFmpeg processes. Reusing a capture can retain its old profile even after retuning. Restart-required fields retain the old running value until restart. Wait for recordings to finish before restarting: see [Maintenance](MAINTENANCE.md#before-a-restart-update-or-storage-change).

| Visible action or indicator | Default/state, use and effect |
| --- | --- |
| **Status** | Navigation to `/status.html`; no setting changes or restart. |
| **Back to Rooftop TV** | Returns to the guide; unsaved edits are not committed. |
| **Saved in …** | Read-only configuration path, normally `/etc/rooftoptv/config.json`. |
| **default: …** | Read-only reset value; booleans show on/off and blank/list defaults show none. This may differ from the packaged initial selection (XMLTV). |
| **needs restart** | Read-only tag on address and all three storage fields. Pending-restart warning lists saved values not yet running. |
| **reset** | Appears when a field has an explicit saved key, even if equal to default. For non-storage fields, immediately saves removal of that override and applies its default with normal timing, without waiting for Save changes. For storage, only edits the field to default; check the resulting combination and save. Resetting an individual storage field can make the combination invalid. |
| **Save changes** | Initially disabled; enabled for edits, subject to storage verification. Validates all submitted values and persists them; field errors leave changes unsaved. No automatic restart. |
| **Restart now** | Appears only for pending restart settings; disabled outside systemd. Requires confirmation; restarts the service and polls for return. Interrupts viewing/captures. Shared-segment recordings finalize partial after a restart; other recordings resume only when recovery conditions permit. |

If the page says configuration is not writable, correct installation/permissions using the current installer in a maintenance window. Do not rerun it during a recording just to clear the warning. File-only `admin_ssh_only` restricts only **Release Tuner**, independently of the password. **Create folder and grant access** also requires trusted localhost/SSH access, even after password authentication. Keep the listener on a trusted network.

## Tuner & streams

| Exact label | Default and allowed input | What it does / when to change / activation |
| --- | --- | --- |
| **HDHomeRun address** | `hdhomerun.local`; IP or hostname, optionally `:port`, without `http://` or path | Set the scanned tuner's reachable address. For a single HDHomeRun, capture replaces its verified device-ID stream hostname with this configured hostname/IP, preserving the stream scheme, port, path and query. A configured `:port` applies to metadata, not the advertised stream port. Use a reserved IP or reachable DNS name across subnets; configured `.local` names still need working resolution. With `hdhomerun.local`, preflight checks both that name and the DeviceID-derived name, reporting a missing device-specific alias as advisory. IP configurations require neither `.local` name. Unknown aliases must resolve exclusively to this tuner. **Needs service restart.** |
| **Tuners** | `4`; 1–8 | Actual physical tuner count shared by viewing and recording. Set to your model's count; increasing it does not create hardware capacity or account for other apps' use. Applied on save for admission checks. |
| **Most streams at once** | `4`; 1–8 | Viewing-stream limit including Multiview tiles. Apps cap Multiview at four and device limits may be lower. Applied on save to new admissions/capacity reporting; does not terminate existing captures. Also influences new Multiview rewind windows. |
| **Hide NextGen channels** | On | Hides ATSC 3.0 from lineup, guide/search and series selection, without changing the tuner or other apps. Turn off only after preparing NextGen tools/GPU and testing DRM-free channels. Applied on save; reload web/restart app to refresh lists. No service restart. |
| **NextGen media tools directory** | Blank | Trusted tools under `/opt/rooftoptv-nextgen` or `/usr/lib/jellyfin-ffmpeg`; blank disables NextGen admission. Executables, libraries, drivers and parent directories must be root-owned without group/other write permission; private library directories cannot be symlinks. Trust is checked before any capability probe runs, and again for new captures. Requires compatible AC-4/HDR capabilities, GPU encoding and unhidden NextGen channels. DRM remains unsupported. Applied on save for new work; existing captures keep tools/profile. |
| **Viewer timeout (seconds)** | `45`; 10–600 | Stops an abandoned viewer/stream after heartbeats expire (recording dependencies still protect capture). Increase only for expected heartbeat interruptions; longer values hold resources longer. Applied on save to subsequent expiry checks. |
| **Fast start** | Off | Optional fixed two-second input analysis for **new ATSC 1.0 live and Multiview captures**, on CPU or GPU. Off uses FFmpeg's default input analysis without an explicit duration or probe-size override. A failed Fast start retries with compatible analysis, retaining captions and adaptive quality for that first retry. Applied on save to newly launched captures; no service or app restart. Existing/reused captures retain their launch policy. Standalone recordings and NextGen are unchanged. |

If video, audio or captions seem wrong, turn **Fast start** off and save.
Wait for other viewers and recordings to release the old capture, then start a
new one. This setting is separate from Android playback mode.

### NextGen media tools

Install administrator-supplied FFmpeg and ffprobe with AC-4/HDR support in one
of the trusted directories listed above. Do not use a download or recording
folder. The binaries are not included in Rooftop TV packages. Enable GPU encoding,
set **NextGen media tools directory**, turn off **Hide NextGen channels** and
reload clients. Test a DRM-free station; encrypted stations remain unsupported.
The directory setting's ownership and library restrictions apply to both tools.

## Video quality

Bitrates accept `k` units, e.g. `6000k` = 6 Mbps. `M` units are also accepted: `6M` displays as equivalent `6000k`; editing saves `k` notation. Reading settings does not rewrite the file. These are encoding targets, not the Quality dialog's estimated download speed. Android reports video-only metadata bitrate; web reports HLS rendition stream bitrate.

All fields in this section apply on save **to newly launched captures** without a service restart. Existing live and DVR processes retain their launch settings; changing a setting does not re-encode recorded media.

| Exact label | Default and allowed input | Purpose, dependencies and when to change |
| --- | --- | --- |
| **Captures with adaptive quality** | `4`; 0–4 | Maximum eligible full-quality GPU captures producing additional Medium/Low renditions, including Multiview. Set 0 to disable extra encodes, or lower it to reduce GPU/storage load. Requires VAAPI and suitable FFmpeg filters; clients may only see one rendition otherwise. Existing captures keep their launch profile. |
| **Video bitrate** | `6000k` | Full-screen live and recording target. Lower (for example `4000k`) for constrained networks/storage at the cost of detail; higher values increase load/bytes. |
| **Multiview bitrate** | `2500k` | Target per Multiview-profile tile. Lower to reduce tile traffic; reused full-quality captures can retain their original profile. |
| **Multiview height** | `720`; 0–1080 | Scales Multiview video height; 0 means no scaling. Lower for small tiles or limited hardware; higher costs bandwidth/decoding resources. |
| **Audio bitrate** | `192k` | AAC audio target. Change to trade audio quality against bandwidth/storage. |
| **Use the GPU (VAAPI)** | On | Intel GPU encoding. Turn off for software encoding only after sizing CPU capacity; there is no implicit runtime CPU fallback. Requires configured drivers/device permissions (file-only `vaapi_device`, default `/dev/dri/renderD128`). NextGen requires GPU encoding. |
| **GPU decoding** | Off | Also decode using GPU when VAAPI is selected. Enable only after actual broadcast tests; software decoding is more robust. Does not turn GPU encoding on by itself. |
| **Keep closed captions** | On | Preserve caption data for client CC controls. Disable only if you accept losing captions in new captures/recordings. Depends on source captions, codec/tool support and client caption selection. |

## Rewind & recording

| Exact label | Default and allowed input | Purpose, side effects and activation |
| --- | --- | --- |
| **Live rewind (minutes)** | `120`; 5–600 | Retained rolling live window. Larger values use more HLS disk/inodes. New Multiview captures divide it by `max(1, min(4, max_streams, tuners))`, normally 30 minutes at capacity four. Divisor is server capacity, not current open tiles or a lower client limit. Applied on save to new captures; existing windows stay fixed. Reusing a normal capture keeps its longer window; zooming a Multiview capture does not expand it. File-only numeric `mv_dvr_minutes` overrides the formula; omit/set null for automatic. |
| **Start recordings early (seconds)** | `0`; 0–900 | Padding before scheduled programs; existing scheduled/active start times are not recalculated. Recording a program already underway starts now. |
| **Keep recording after the end (seconds)** | `0`; 0–1800 | Adds to per-program extra minutes when creating jobs; existing scheduled/active end times stay as booked. |
| **Stop recording below (GB free)** | `5`; 0–5000 | Refuses new recordings and stops active ones when free recording-space drops below the threshold (decimal GB: 1 GB = 1,000,000,000 bytes; preflight and DVR use the same strict below-threshold comparison). Set according to reserve needs; 0 removes this reserve, not OS limits. Applied on save to admission/ongoing checks, so changing it can stop an active recording. Does not delete old media or limit live HLS storage. |
| **Preferred channels for series recordings** | Empty list | Ordered station preferences for duplicate airings in Any Channel rules. One preference is enough. Empty preserves the normal selection. Does not retune existing recordings or force missing airings. Applied on save to subsequent series scans; already booked jobs are not moved. Picker/list actions below edit before saving. |
| **Series: book this many days ahead** | `7`; 1–14 | Series scheduling horizon. Increase only when guide coverage supports it. Save wakes the series worker without restart. The next scan reconciles scheduled series jobs; reducing the horizon can remove later bookings where guide coverage permits reconciliation. Check Scheduled afterward. |
| **Recordings folder** | `/var/lib/rooftoptv/recordings`; absolute path | Actual root containing recording IDs, playlists, media and exports. Choose a dedicated writable folder, separate from HLS/state/guide/other apps. Shared application roots and symbolic-link components are rejected. A custom folder in another application namespace beneath `/var/lib` or `/srv/recordings` requires root-owned policy approval; administrator exclusions always win. Check before saving. Existing media is not moved; old paths can become inaccessible after switching. **Needs restart**, together with mount settings; `/rec/` follows the running folder through the installed proxy. |
| **Recording drive mount point** | Blank; absolute path or empty | Filesystem mount location, not media folder. Optional/ignored for mount admission with protection off. With protection on it is mandatory, actually mounted, not `/`, and must contain the dedicated recordings folder on the same device with no intervening different filesystem. **Needs restart** with the other storage fields. |
| **Require a mounted drive** | Off | Enables missing-drive protection using the specified mount point. When on, blank mount is invalid; missing/lost mount blocks/stops recording instead of falling through to the OS disk. When off, any valid writable dedicated folder is permitted and blank mount is accepted. Does not mount anything or migrate files. **Needs restart** with both paths. |

Additional controls in this section:

| Exact control | Default/state and action |
| --- | --- |
| **Station to add** | Lineup selector (accessible label), initially its first available station; no station is a saved preference until **Add**. Unavailable saved stations remain visible in the preference list. |
| Preference list under **Preferred channels for series recordings** | Initially empty; select a saved station to reorder/remove it. This selection alone does not alter the order. |
| **Add** | Adds the chosen station once; edit takes effect after **Save changes**. |
| **Move up** / **Move down** | Moves the selected preference one position; save to apply. No effect at list boundaries. |
| **Remove** | Removes the selected preference; save to apply. This does not remove the channel from the tuner/guide. |
| **Check folder** | Visible beside the folder. Probes the exact folder/mount/protection combination as the service account, without creating a missing folder. Editing any of the three invalidates approval; save is disabled until verification passes. Does not apply configuration or restart. |
| **Create folder and grant access** | Initially hidden; shown when the check says preparation is available. Requires trusted localhost/SSH access and root-approved policy location. Creates the selected folder or grants a nonrecursive ACL, then verifies service access. Does not mount a drive, move files or save settings; may leave a folder/ACL after a failed attempt. See [external storage](INSTALL.md#optional-external-recording-storage-and-mount-protection). |

Save performs another real service-account probe. All three storage values are persisted together and stay pending until restart. Plan changes only when no recordings are active: [storage procedure](MAINTENANCE.md#change-recording-storage).

### Recording-folder policy

Folder preparation uses the root-owned policy described below. Access through
localhost or an SSH tunnel is required in addition to the Settings password:

```sh
ssh -L 18108:127.0.0.1:8108 ADMIN@SERVER
# Open http://localhost:18108/config.html
```

An administrator can add an entry to `locations` in root-owned `/etc/rooftoptv/recording-folders.json`, preserving its `forbidden` and `application_exclusions` lists:

```json
{"path":"/srv/recordings/rooftoptv","require_mount":true,"mount":"/srv/recordings"}
```

Keep the policy and parent directories root-owned and not group/other writable.
`application_exclusions` always overrides location entries; do not clear exclusions
to bypass a failed check. A custom location outside the `rooftoptv` namespace
beneath `/var/lib` or `/srv/recordings` needs a `locations` entry even if writable.

The helper creates only the selected folder or grants a nonrecursive access ACL.
Ancestors must already allow traversal. It rejects symbolic-link components,
broad/system/other-application paths, missing parents or mounts, nested different
filesystems and unsafe ACL mask changes. Failure can leave a folder or ACL; correct
the reported issue and check again rather than changing ownership recursively.

## Commercial analysis

Analysis creates markers without cutting the recording. It requires Linux,
Comskip, FFmpeg and readable process-group CPU accounting. Check process access
and installed binaries if analysis is unavailable. Changes apply on save without
a service restart.

Comskip uses the Rooftop TV configuration and native detections, including at
recording edges and possibly closing credits. Conservative requires stronger
logo and scene/audio evidence; Moderate considers more candidates. All modes can
miss ads or mark program content. Changing modes affects new analyses and does
not replace existing markers or scan the library.

| Exact label | Default and allowed input | Effect |
| --- | --- | --- |
| **Analyze commercials** | Off | When enabled, queue newly completed recordings. Enabling does not scan existing recordings. Disabling prevents queued work from starting; an active job can finish. |
| **Marker start adjustment (seconds)** | `0`; −10–10 | Positive starts a marker later, negative earlier. Applied to saved recommended boundaries; Conservative/Moderate include safety margins, Comskip direct uses native boundaries. No reanalysis needed. |
| **Marker end adjustment (seconds)** | `0`; −10–10 | Positive ends a marker later, negative earlier. Clamp to recording bounds, merge overlaps, and omit inverted/empty ranges. Original recommended markers remain unchanged. |
| **Detection mode** | Comskip; Comskip / Conservative / Moderate | Comskip uses direct detections with the Rooftop TV configuration, including recording edges and possibly credits. Conservative requires stronger evidence; Moderate considers more candidates. Each job retains the mode selected when queued. Changes apply to new analyses; existing markers remain unchanged. All modes can miss ads or mark program content. |
| **Processing speed** | Quiet; Quiet / Normal / Fast | Process-group CPU budgets of ½ / 1 / 2 cores, capped by available CPUs. Nice 19; optional idle I/O scheduling. Changes affect the running job. CPU budgeting is sampled and permits brief bursts; low priority alone is not the budget. |
| **While streaming or recording** | Continue; Continue / Pause | Continue within the selected budget, or pause the worker and decoder children while live viewers, DVR playback or recordings are active. Resume automatically afterward. |

**View log** shows the latest outcome for each retained recording, up to 50
entries. It includes marker counts (including zero), queued/processing progress,
disabled-service outcomes and failure notes. Older recordings without a result
show **No analysis recorded**. The dialog refreshes while open and offers no
submission or cancellation controls.

One job runs at a time, with at most 50 pending/running jobs. Interrupted jobs
recover from saved queue state; a transient failure gets at most one retry.
Live playback and recording need CPU in addition to the analysis budget. Choose
**Pause** under **While streaming or recording** to reserve that capacity, or
**Quiet** to continue at half a core.

See [recording playback](USAGE.md#find-and-play-a-recording) for manual skipping
and exports.

## Guide

| Exact label | Default and allowed input | Purpose, dependencies and activation |
| --- | --- | --- |
| **XMLTV guide file** | Page/reset default **blank** (no key in runtime DEFAULTS); shipped config explicitly selects `/var/lib/rooftoptv/guide/sd.xml` | Optional longer guide, supplied separately. Blank disables external XMLTV. Must be fresh, readable by the service and match lineup channels. Missing/stale/unreadable/unusable files fall back to SiliconDust's approximately two-day guide. Applied on save; next worker refresh/poll, not immediate download and no service restart. Clearing removes the saved key. |
| **Ignore the XMLTV file after (hours)** | `72`; 1–720 | Maximum age by file modification time. Increase only if producer cadence warrants using older data; fallback does not repair a failed producer. Applied on save at the next guide check. |
| **Daily SiliconDust download (hour 0-23)** | `4`; 0–23, server local time | Preferred daily download hour. The scheduler preserves 20–28-hour spacing with jitter, so this is not an exact cron appointment. Applied on save when the next wait is calculated; it does not wake an already sleeping worker. Independent of the optional XMLTV producer/download timer. |

When XMLTV is selected the worker checks for file/source changes while waiting (up to 10 minutes). Built-in-only waits can be longer; saving a path is not a forced refresh. See [XMLTV setup](INSTALL.md#optional-xmltv-guide) and [empty-guide checks](MAINTENANCE.md#empty-guide).

The optional [extended guide setup](EPG.md) publishes
`/var/lib/rooftoptv-epg/guide/sd.xml`; select that path explicitly after its first
successful update. It does not change the shipped/reset defaults above.

## Android app

| Exact label | Default and allowed input | Purpose, dependencies and activation |
| --- | --- | --- |
| **Rewind buffer (seconds)** | `0`; 0–180 | Compressed played-video buffer in Android memory for faster nearby rewinds. 0 disables it; 60 seconds can cost roughly 75–140 MB in the page's guidance. Separate from server disk rewind; extra Multiview players use zero, while a retained player can keep its original buffer. Save updates server reporting immediately; **restart the Android app** to use it (no server restart). Increase only on devices with memory headroom. |

## Admin password

| Control | Behavior |
| --- | --- |
| Password status | Reports whether Settings password protection is on; never shows the password or its hash. |
| **New password** / **Confirm new password** | Enter the same nonempty new password in both fields. |
| **Set password** / **Change password** | Saves the password separately from the general settings. No **Save changes** or service restart is needed. The page reloads for sign-in as `admin` with the new password. Old credentials immediately stop working. |

The same section can enable protection after an initially password-free install.
When protection is already on, accessing the page and changing the password
requires authentication. Save other edits first: password changes reload the
page, with confirmation before discarding unsaved settings. Empty input does not
disable an existing password. Browser authentication may stay cached until the
browser session is closed; password replacement invalidates old credentials at
the server immediately.

Use HTTPS or a VPN to encrypt password traffic.
[Recover a lost password](MAINTENANCE.md#recover-a-lost-admin-password).

Local Android settings such as playback mode and device tile count are separate from this server page; see [client differences](USAGE.md#client-settings-and-playback-quality). File-only keys (backend listen/port, HLS/state paths, VAAPI device, segment length, Multiview rewind override and administration policy) are not additional visible controls. Changing those requires administrator review of service/nginx paths; this page is not a general JSON editor.

## Client versions and HDHomeRun web tools

Web client Settings shows the version embedded in that page. Android app
Settings shows the installed APK version on TV and phone; the phone Settings
page also displays it directly. These are client versions, not backend API
protocol numbers. Reload a web page after an update to load its new version.

See the [web tools guide](WEB_TOOLS.md) for signal scans, tuner monitoring and antenna alignment.
