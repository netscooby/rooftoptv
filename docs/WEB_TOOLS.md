<p align="center">
  <img src="../web/brand-mark.svg" alt="Rooftop TV logo" width="72">
</p>

<h1 align="center">Find a stronger signal.</h1>

<p align="center">
  Scan your stations. See your tuners at work. Adjust your antenna with live feedback.<br>
  Three tools built into the Rooftop TV web app.
</p>

<p align="center">
  <a href="FEATURES.md">Feature tour</a> · <a href="SETTINGS.md">Settings</a> · <a href="../README.md">Project home</a>
</p>

**Explore:** [Signal scan](#signal-scan) · [Tuner monitor](#tuner-monitor) ·
[Antenna alignment](#antenna-alignment) · [Reading the signals](#reading-the-signals)

Open **Settings → Server settings** in the web app and follow the tool links.
They use your configured HDHomeRun and the optional Settings admin password.
The web tools run through your Rooftop TV server; no separate command-line setup
is needed. For tools that run independently of the app, see the
[standalone HDHomeRun tools guide](../tools/hdhr/README.md).

| Tool | What it helps you do | Tuner use |
| --- | --- | --- |
| **Signal scan** | Compare reception across selected stations; export results. | Temporary streams; choose the ATSC 1.0 parallel limit. |
| **Tuner monitor** | See what each tuner is doing right now. | Read-only; consumes no tuner. |
| **Antenna alignment** | Watch a channel and follow live signal levels as you adjust. | Reserves one alignment slot until stopped or released. |

## Signal scan

![An active signal scan in Cards view, with completed station measurements, stations still waiting, and the Stop scan control.](images/web-tools/scan-running.png)

Get a reception snapshot across your lineup. Select individual stations or use
**Select all**, choose the number of parallel ATSC 1.0 tuners, then press
**Scan selected**. Each result reports strength, quality, symbol quality,
frequency, modulation, streaming rate, tuner and any error.

**Good to know:** Scans use temporary streams. Busy tuners are skipped and other
viewers are never forcibly released. Choose a quiet time, leave capacity for
viewers, and avoid upcoming recordings. A lower parallel limit reduces the
scan's tuner use; it does not reserve the remaining capacity for DVR.

### Compare results and take them with you

![Completed signal scan in Table view, comparing station reception and transport measurements in rows.](images/web-tools/scan-table.png)

Switch between **Cards** and **Table** at any time, including during a scan.
Table is the default and makes comparisons easier; Cards gives each station
more space. Switching retains selections and results without rescanning.

**Export CSV** downloads the current results, including partial results while a
scan is running. No report or video file is saved on the server. Export before
reloading or starting another scan if you want to keep the measurements.

**Good to know:** Only one scan runs on a server at a time. Use **Stop scan** in
the page that started it, then wait for **Stopped** before using alignment.
Closing the page requests cleanup; lost browser heartbeats also trigger cleanup.
NextGen stations and retries run one at a time. Unsupported or unknown NextGen
hardware capability can leave stations reported as unscanned. A scan checks
signal and transport; it does not prove decoded playback or rediscover channels.

## Tuner monitor

![Tuner monitor during a signal scan: three active tuners and one idle tuner, with resource addresses masked.](images/web-tools/monitor-scan.png)

See the work behind the streams. The monitor shows a card for each tuner with
its station, frequency, program number, modulation lock, signal readings,
streaming rate and resource lock. This capture shows a scan using three tuners
while the fourth is idle.

The page refreshes every three seconds and can stay open alongside a scan or
playback. It reads status without consuming a tuner or changing its channel.

**Good to know:** An idle tuner or an unavailable field may display **none**.
That is not a zero measurement. Check the page's update time and any stale or
error warning before relying on a reading. Resource locks may expose network
addresses; mask them before sharing screenshots.

## Antenna alignment

![Antenna alignment playing a channel with Play and Stop above the station list, a compact video preview, and all live signal readings visible together.](images/web-tools/antenna-alignment.png)

Select a station and press **Play**. The page combines a live preview with large
signal strength, signal quality and symbol quality readings. Make a small
antenna adjustment, let the readings settle, then compare the result. Test
stations on different broadcast frequencies before choosing a final position.

Play, Stop and the selected station sit above the station list. The compact
preview leaves room for all signal data on a standard desktop display; the
station list scrolls independently. Use the page's **Play** and **Stop** buttons
to control the alignment session. The preview has no separate playback controls.

**Good to know:** Alignment keeps retrying through reception loss. The video
can return later than the signal readings, and preview trouble does not end
the session. Follow the current readings and stale labels while reception
recovers. Press **Stop** when finished, especially before a recording or scan.
Closing the page requests release; a lost heartbeat releases the session after
about 30 seconds plus capture cleanup. Encrypted stations cannot be previewed;
NextGen preview requires the server's optional media tools and GPU support.

## Reading the signals

| Reading | What to look for |
| --- | --- |
| **Signal strength** | Received RF level. A high value alone does not guarantee a clean picture. |
| **Signal quality** | Reception quality. Watch for a stable reading as you adjust the antenna. |
| **Symbol quality** | How reliably the tuner recovers the digital signal. Drops can accompany breakup. |
| **Modulation lock** | Whether the tuner has locked onto the broadcast format. |
| **Streaming rate** | Transport data being received; it is separate from decoded picture quality. |

Measurements depend on the tuner, broadcast and reception conditions. Use them
together with the preview, and repeat checks after an adjustment. A dash,
**Unavailable**, **none** or a stale warning needs context; it should not be
treated as a fresh zero reading.

For setup and limitations, see [Settings](SETTINGS.md#client-versions-and-hdhomerun-web-tools).
For watching, timeshift and DVR, return to the [feature tour](FEATURES.md).
