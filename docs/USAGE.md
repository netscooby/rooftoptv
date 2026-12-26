# Use Rooftop TV

> Addresses in `192.0.2.0/24` are synthetic documentation examples.
> Replace them with your own configured addresses.

Use these steps after [installation](INSTALL.md). All clients connect to the Rooftop TV server, which connects to the HDHomeRun. They share its guide, recordings, series rules and tuner capacity. An extra client still uses network bandwidth even when it shares a capture.

## Shared access

Viewing, recordings and series rules are shared across clients. Server settings
and DVR actions affect other users; Android preferences remain device-local.
Use a trusted LAN or private VPN and see the
[access model](INSTALL.md#access-model-and-deployment-scope) for password scope.

## Connect your client

| Client | First connection |
| --- | --- |
| Web | Open `http://SERVER-IP:8108` in a browser on the same network. Use the chosen web port if changed. No client installation is needed. |
| Android phone/tablet | Download the Rooftop TV APK from [releases](https://github.com/netscooby/rooftoptv/releases) and install it using Android's package installer (allow installation from that source if prompted). Launch Rooftop TV, choose **Add source**, enter the full server URL in **Server address**, then **Save**. Select **Connect** on the saved source. |
| Android TV | Install the same APK using your device's sideload method. Launch Rooftop TV, choose **Add source**, enter the full server URL using the remote/on-screen keyboard, then **Save**. Select **Connect** on the saved source. Use the directional pad and OK to select controls; Back closes an overlay or returns to the guide. |

Use the server's reachable LAN/VPN address, such as `http://192.0.2.50:8108`, including scheme and web port. Do not enter the HDHomeRun address, backend port 8109 or `localhost` on another device. Android needs version 8.0/API 26 or later. Download the signed APK from [releases](https://github.com/netscooby/rooftoptv/releases). There is no store distribution or automatic client updater. An APK signed with another key cannot update the same app in place; uninstalling removes app preferences. App preferences are device-local and excluded from Android cloud backup and device transfer.

If connection fails, try that URL in a browser on the device/network, check the
server services and firewall, and confirm the selected port. Use **Settings →
Sources** (also directly in phone Settings) to manage multiple Rooftop TV servers.
Each source has Connect, Edit and Delete actions. Add/Edit opens a dialog with an
optional name and server address; Save stores it, while Cancel/Back discards edits.
Focus the address with Tab/Down; Enter/OK or tapping opens the keyboard. Connect
switches servers; editing an active address applies on the next connection or
launch. Switch away before deleting the active source. Switching stops local
playback and loads the selected server's guide/library; a failed connection keeps
the prior source active. Server administration is available in a browser at `/config.html`; Android Settings has no Server settings entry.

For APK verification, sideloading, updates and rollback, see
[Android maintenance](MAINTENANCE.md#verify-and-install-the-android-apk).

## Watch live TV

For a tuner on another network, use its reserved IP address in **HDHomeRun address**.

1. In the Guide, select a channel's currently airing program. Selecting details does not always start playback; choose **Watch live** (Android TV uses its program action menu).
2. Wait for startup buffering, then confirm video and audio. Tap/click the picture or press OK to reveal playback controls. Use CC to select captions when supplied by the source.
3. Open the navigation menu to return to the guide, search, or choose another channel. **Resume Playback** returns to retained playback; **Stop Playback** releases viewing. Leaving the guide open can leave playback running in the preview.

Recordings continue on the server when you close a client or stop viewing. Stopping viewing is separate from **Stop Recording**. A tuner-capacity message can mean another viewer, recording, tile or another application is using the tuner. Close unused playback rather than repeatedly starting new streams.

See [Fast start](SETTINGS.md#tuner--streams) for startup speed and playback troubleshooting.

## Find programs and use timeshift

Use **Search** to find program titles and **Guide Filter** to select all channels, favorites or HD channels. Favorites are set directly on the HDHomeRun device. **Type** narrows program categories. Clear filters if a known channel/program seems missing. Navigate horizontally to later programs. In the web and Android TV guides, press **Left** on the currently airing program to open the navigation menu directly; an empty current-time slot behaves the same way. From future programs, Left moves back toward the current program first. Use the date/time controls to browse earlier listings, or **Now** to return to current listings. Guide coverage depends on the source; the built-in guide is about two days, not an unlimited schedule.

Pause live playback, use the seek bar or the displayed rewind/forward controls, then **Live** in the normal web player (or **Go Live** in zoomed Multiview/Android) to return to the live edge. Normal web controls include **−5m** and icon buttons **⟲15** (back 15 seconds) / **30⟳** (forward 30 seconds); Android provides seek/time controls appropriate to phone or remote. Rewind only reaches media already captured for the current source. It does not retrieve the entire earlier program from the tuner.

The default single-view window is 120 minutes. Newly started Multiview captures normally retain about 30 minutes at four-tile server capacity, with the window divided by server capacity rather than currently open tiles. A reused capture keeps its launch window. A long pause can fall outside the rolling window; use Go Live or retry if the old position has expired. Android's optional memory buffer speeds some nearby seeks but does not extend the server window.

## Start Multiview

1. Open navigation → **Start Multiview**. A current live channel can become the first tile; otherwise select a channel from the guide.
2. Add another channel through **Add Screen** in the web/TV tile menu; phone also exposes **Add channel**. The web channel picker is titled **Add screen**. Choose a currently airing channel from the guide. Repeat up to the allowed tile count.
3. Select a tile to choose its audio and actions. Zoom/expand it for full-screen viewing, or change/remove a channel through its tile actions. Phone exposes **Tile actions**; TV uses OK on the selected tile.
4. Use **Back to Multiview** or Back from zoom to return to the grid. The selected tile's pause/seek controls act on that tile, not all tiles together. On Android, grid playback need not stop while the channel guide is open.
5. Choose **Exit Multiview** to leave. If you return to the guide with tiles retained, **Resume Multiview** returns to them.

Choose **Layout** in the tile menu to select **Balanced**, **Focused Bottom**, or
**Focused Right**. Small diagrams show each arrangement; a checkmark identifies
the current choice. The selection applies immediately and is remembered on that
browser or Android installation. Balanced arranges tiles in a grid. Focused layouts
make the selected tile large, with smaller tiles below it or along its right side.
With two or three total tiles, the smaller tiles stay the same size and are centered
in their row or column. Video retains its aspect ratio with black bars as needed.
Selecting another tile changes audio without moving the large tile. To swap a
smaller tile into the large position, select it and choose **Make Primary**.

The server/apps cap Multiview at four; physical tuner capacity and Android's local **Multiview tiles** setting may reduce it. Muted tiles still consume resources. More tiles require client decoder/memory capacity as well as server encoding capacity. Lower quality or fewer tiles can help a struggling device.

## Schedule and manage recordings

| Client | Schedule from a guide program |
| --- | --- |
| Web | Select program → **Record**. Choose **Extra time at end**, then **Record This Program**. For a series choose matching/episode/channel options, optional keywords, then **Record Series**. |
| Android phone | Tap program and open its recording sheet. Choose **This program** or **Series**, set extra time and matching options, then **Record This Program** or **Record Series**. |
| Android TV | Select program with the remote, open its **Record** action, then **Record This Program** or **Record Series** and follow the extra-time/matching dialogs. |

A current program starts recording now; it cannot recover earlier broadcast video. A future program goes into **Scheduled**, with zero start and end padding on a fresh install, plus any extra end time you choose. Saved padding settings and each booking determine its actual recording times. For sports, allow extra time and check tuner availability for overlaps.
A recording or extension that would exceed tuner capacity at its requested time
is rejected; unrelated conflicts elsewhere in the schedule do not block it. The live player's recording button can also start the current program; use its recording controls to extend or stop it.

Series rules match a title or keywords and can restrict channels and new episodes. **Any channel** uses duplicate selection, including server preferred-channel order when configured. Keyword commas require all terms; `|` allows alternatives, such as `Harbor | Falcons, football`. New-only behavior depends on guide repeat metadata. Defaults book seven days ahead when listings exist; a two-day guide cannot book an unseen week of programs.

Open navigation → **Recordings**. **Scheduled** shows upcoming jobs; select one to cancel. **Recording** shows active captures; open one to stop it and finalize available media. Confirm destructive actions. **Series** lets you enable/disable or delete rules; deleting a rule removes its scheduled episodes while keeping active and completed recordings. Confirm the current dialog before acting.

## Find and play a recording

1. Open **Recordings** → **Completed**, then a title/group and the episode you want. Search/sort controls help with larger libraries.
2. On Android choose **Play**, or **Resume** / **Play From Beginning** when a saved position exists. On the web, a completed recording opens directly when there is no saved position; otherwise choose **Resume from …** or **Start from the beginning**.
3. Use normal pause/seek/CC controls. A recording still in progress can offer **Watch From Start** and **Watch Live** after enough media exists (web labels **Watch from the start**). It remains a recording while you watch.
4. Stop playback or return to the guide when finished. Delete only when you want the server to remove that recording's files; deletion is not a way to close playback.

The web can export a completed recording to an MP4 for download without re-encoding. Exports use additional storage and their own status; removing an export keeps the original recording. Android also offers **Export to MP4** and **Download** in recording details.
Phones and tablets on Android 10 or later can **Save to Downloads**; Android TV
shows the download link for use on another device.

When commercial markers are available, **← Dismiss · Skip →** appears during a
marked block while controls are hidden. Right skips to its adjusted end; Left
dismisses that block for the playback session. Enter opens controls, where arrows
navigate normally. Skipping is manual. Detection can miss ads or mark program
content; use normal seek controls when a marker is wrong.

## Check recording issues

Open **Recordings** → **Issues** on web, phone or TV. Open the item and read its note: partial captures, missing storage, failed encoding and lost captions can appear here even when some media plays. Check **Recording** and **Scheduled** to see whether the job is still active/upcoming. **Status** shows tuner usage, active viewing/recordings and recording-storage problems. Recovery warnings also appear in Recordings and persist across restarts; save failures are shown there too. Follow the administrator's [DVR recovery steps](MAINTENANCE.md#dvr-state-could-not-be-loaded) before clearing them. For a failed action, see [DVR save errors](MAINTENANCE.md#dvr-save-errors). For details, the administrator can inspect the service journal and that recording's `ffmpeg.log`: see [Maintenance](MAINTENANCE.md).

If an action fails, read the error and refresh the library before retrying; a job may have changed on another client. Restarting the server is not a harmless first step during a recording. See [restart effects](MAINTENANCE.md#before-a-restart-update-or-storage-change).

## Client settings and playback quality

Android app settings include **Multiview tiles**, **Sources**, **Playback: Normal/Compatibility** and **Licenses and notices**. Notices opens a scrollable list of bundled components and versions. Select a component to read its license and attribution text offline. Use Up/Down on a remote or swipe to scroll; Back returns to the component list with your position retained. Back again closes notices. Phone exposes Sources and App settings through its Settings screen; server administration is available only on the website. Device choices do not change another client's preferences.

**Normal** enables automatic/manual quality where the server supplies renditions. **Compatibility** uses a single quality for devices with playback limitations; changes apply to newly started/retuned channels, without changing DVR quality. Web manual quality depends on HLS.js; native HLS browsers control quality automatically. Multiview quality actions can apply to all screens.

The Quality display separates metadata bitrate from estimated download throughput. Fast segment downloads can show a much higher Mbps figure than actual playback bitrate; this is not sustained consumption. Android reports video-only bitrate, while web uses HLS rendition stream bitrate. Missing metadata appears unavailable. Server quality/rewind/storage controls are documented in [Settings](SETTINGS.md).
