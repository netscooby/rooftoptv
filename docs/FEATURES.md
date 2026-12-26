<p align="center">
  <img src="../web/brand-mark.svg" alt="Rooftop TV logo" width="72">
</p>

<h1 align="center">Your antenna. Your screens. Your schedule.</h1>

<p align="center">
  Self-hosted live TV and DVR for HDHomeRun.<br>
  Browse, watch, rewind, and record from a browser or the native Android TV and phone app.
</p>

<p align="center">
  <a href="INSTALL.md">Install</a> · <a href="USAGE.md">User guide</a> · <a href="../README.md">Project home</a>
</p>

**Explore:** [Guide](#find-something-worth-watching) ·
[Multiview](#keep-an-eye-on-everything) ·
[Timeshift](#pause-the-moment-catch-up-when-you-are-ready) ·
[DVR](#build-a-library-then-watch-on-your-schedule) ·
[Series](#series-recording) ·
[Commercial analysis](#check-commercial-analysis-at-a-glance) ·
[Status](#know-what-is-using-your-tuners)

## Find something worth watching

![Browser guide showing station logos, program listings, details, and a scheduled recording marker.](images/features/guide.png)

See what is on now and coming up next. Select a program for details, watch live,
or schedule a recording. Search by title and narrow the guide with favorites,
HD channels, and program types.

**Good to know:** Favorites come from your HDHomeRun. Guide coverage depends on
your listings source; the built-in guide is about two days. The optional
[extended guide](EPG.md) adds another listings option.

## Keep an eye on everything

**Balanced — four channels together**

![Four running channels in Balanced Multiview on Android TV; the outlined tile supplies audio.](images/features/multiview.png)

Watch up to four channels in Multiview. Select a tile for its audio, zoom it to
full screen, or open its actions to change channels, captions, and playback.
Pause and seek controls apply to the selected tile.

**Focused Right — one large channel, three alongside**

![Focused Right Multiview running on Android TV with one large channel and three smaller channels alongside it.](images/features/multiview-focused.png)

**Focused Bottom — one large channel, three below**

![Focused Bottom Multiview running on Android TV with one large channel above three smaller channels.](images/features/multiview-focused-bottom.png)

Choose **Balanced**, **Focused Bottom**, or **Focused Right**. Focused layouts
give the selected program more room. **Make Primary** moves another program into
the large pane; choosing its audio leaves the arrangement in place. Your layout
choice is remembered on that client.

**Good to know:** Four tiles is the maximum. Tuner capacity, server encoding,
and client decoding can reduce what works well. Muting a tile still uses resources.

## Pause the moment. Catch up when you are ready.

Pause, rewind, skip forward, and return to live are available in **both single
view and Multiview**. In Multiview, zoom a tile to use its timeshift controls;
the actions apply to that tile.

**Single view — playback controls and previous channels**

![Android TV single-view playback showing timeshift controls and the Recent list of previously watched channels.](images/features/timeshift-single.png)

The **Recent** row lets you return to a previously watched channel without
opening the guide. On Android TV, press OK to reveal playback controls, then
Down to focus Recent; choose a channel with Left/Right and OK.

**Multiview — controls for the zoomed tile**

![A zoomed Android TV Multiview tile showing live playback with Pause, rewind, forward, Go Live, and return-to-Multiview controls.](images/features/timeshift.png)

Use the rewind/forward actions or the seek controls available on your client.
Choose **Live** or **Go Live** to catch up. The single-view image shows
15-second rewind, 30-second forward, and five-minute jumps; the zoomed
Multiview image shows its tile controls and return-to-Multiview action.

**Good to know:** Rewind reaches video already captured for that source. It
cannot recover a program from before capture began. Single-view defaults to a
120-minute rolling window; new Multiview captures normally get about 30 minutes
at four-tile server capacity. Reused captures keep their launch window. A long
pause can expire from the buffer.

## Build a library, then watch on your schedule

![Completed NFL Football group expanded to show nine recordings, saved playback progress, series badges, and commercial-analysis badges.](images/features/dvr.png)

Record now or schedule from the guide. Browse episodes by title, resume from a
saved position, and check **Recording**, **Scheduled**, **Completed**, and
**Issues** in one place. An in-progress recording can offer playback from its
start or live edge once enough media is available.

Completed recordings can be exported to MP4 from the web or Android without
re-encoding. Android phones/tablets on Android 10 or later can save downloads;
Android TV displays a download link.
Removing an export keeps the original recording.

The expanded **Completed → NFL Football** group above shows individual games
and saved playback progress. The **✓ Ad** badge identifies recordings with
completed commercial analysis. The **Series** badge identifies recordings
associated with a series rule.

**Good to know:** Recordings continue on the server after a client closes.
**Stop Playback** and **Stop Recording** do different things. Starting a recording
now cannot recover earlier broadcast video. Exports need additional storage.

## Series recording

![Browser recording dialog showing title or keyword matching, episode filters, channel choice, extra end time, and program or series recording actions.](images/features/series.png)

Record a series by title or keywords, choose all airings or new episodes, and
restrict a rule to one channel or allow any channel. Add extra end time for
programs that may run long. Manage rules from **Recordings → Series**.

**Good to know:** New-only matching depends on guide repeat metadata. Rules can
only book programs that exist in the available listings. Deleting a series rule
removes its scheduled episodes while keeping active and completed recordings.

## Check commercial analysis at a glance

![Commercial analysis log from Settings showing completed analyses, marker counts, and recordings without analysis.](images/features/commercial-log.png)

Open **Settings → Commercial analysis → View log** to see retained recording
outcomes. Completed entries show how many markers were found; other entries
can show that no analysis was recorded. The log is informational and does not
submit or cancel work.

**Good to know:** Analysis starts off. Enabling it analyzes future completed
recordings rather than scanning the existing library. Available markers support
manual commercial skipping; detection does not guarantee every boundary is
correct. [Commercial-analysis settings](SETTINGS.md) cover detection modes,
CPU budgets, activity policy, and marker adjustments.

## Know what is using your tuners

![Desktop-width Status with four tuners in use, three Multiview captures, an active recording, and two recording-playback viewers. All device addresses read 192.168.x.x.](images/features/status.png)

Status puts tuner usage, viewing sessions, recording playback, active recordings,
upcoming work, and free recording space together.

Viewers can share a tuner, so more viewers do not always mean more tuners.
Each viewer still needs network bandwidth.

**Good to know:** Real Status pages display device addresses and viewing activity.
Treat real screenshots as private. Releasing a tuner interrupts its viewers;
check activity before maintenance.

## A few more things to know

| Feature | Useful detail |
| --- | --- |
| Watch across screens | Browser, Android TV, and Android phone/tablet clients share the server's guide, recordings, rules, and tuner capacity. |
| Captions | Select captions when the broadcast supplies them. Availability depends on the source. |
| Playback quality | Automatic/manual quality is available where renditions are supplied. Android also offers a Compatibility mode. |
| Commercial markers | Optional recording analysis supports manual commercial skipping. Analysis starts off and depends on server tools. |
| Multiple sources | Android can save and switch between Rooftop TV servers. Switching loads the selected server's guide and library. |
| Shared access | Viewing and DVR management are shared and login-free. The optional Settings password protects Settings; use a trusted LAN or access-controlled private VPN. |

Start with the [Install Guide](INSTALL.md), then keep the [User Guide](USAGE.md)
nearby for client controls. [Settings](SETTINGS.md) covers quality, rewind,
storage, and optional analysis; [Maintenance](MAINTENANCE.md) covers backups and
recovery.

Broadcast imagery remains the property of its respective owners. The screenshots
are examples of the interface; channel availability, guide coverage, and picture
quality depend on your source, configuration, and devices.
