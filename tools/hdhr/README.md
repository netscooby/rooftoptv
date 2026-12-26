# Rooftop TV HDHomeRun diagnostic tools

> Addresses in `192.0.2.0/24` are synthetic documentation examples.
> Replace them with your own configured addresses.

Python 3.9+ standard library; Windows, Linux and macOS. No packages, service
installation or Rooftop TV server login are required. Keep all three Python files
in this folder together: the scanner and monitor import `hdhr_common.py`.
Use `python3` instead of `python` where appropriate on Linux/macOS.

These tools are included in Rooftop TV installer packages under
`tools/hdhr/`. They do not change tuner settings, start persistent services,
install themselves into the running application or save video. Run them from the extracted package/source root,
on a machine with network access to your explicitly selected tuner.

## App web tools

For the app's signal scan, tuner monitor and antenna alignment pages, see the
[illustrated web tools guide](../../docs/WEB_TOOLS.md). The commands below run
independently of the app.

## Before scanning with either interface

For best results, **stop existing live streams and recordings**, and avoid
scanning before a scheduled recording. The scanner opens temporary video streams
and consumes real tuner/network capacity. This measures the existing channel
lineup; it does not run the HDHomeRun's persistent channel-discovery scan.

If existing streams must remain, reduce `--workers` to the capacity you can spare,
for example `--workers 2`. Busy tuners are skipped and availability is rechecked
before each tune/retry, but another client can still race the status check.
The scanner cannot reserve capacity for a future recording or guarantee that
another application can start viewing while a scan consumes all available tuners.
It never sends a force-release or device configuration command.

NextGen specifically needs a free NextGen-capable tuner. Four total tuners do
not imply four NextGen tuners: on FLEX 4K/CONNECT 4K the known capability map is
indexes 0 and 1 for ATSC 3.0; all four can receive ATSC 1.0. If both capable tuners
are busy, lowering the worker count cannot make one available. Prefer waiting
until the device is idle.

## Scan channels

Windows PowerShell, from the package root:

```powershell
python tools/hdhr/hdhr_signal_scan.py 192.0.2.10 -o report.csv --workers 4
```

Linux/macOS:

```sh
python3 tools/hdhr/hdhr_signal_scan.py 192.0.2.10 -o report.csv --workers 4
```

Replace the reserved example address with your tuner's address. The argument is
required; neither tool selects a target automatically.
Use an IP address if `.local` discovery does not work across your routed network.

Scanning has three phases, with no overlap between them:

1. **ATSC 1.0:** up to `--workers` currently free tuners in parallel. Default:
   all free tuners. Each worker retains its own tuner and rechecks availability.
2. **NextGen:** one channel/stream at a time on a free capable tuner. A transient
   `806 Tune Failed` does not change the hardware capability map.
3. **Retry:** eligible failed channels are retried one at a time, after both
   initial phases. Good-signal failures receive up to `--retry-attempts` retries
   (default five). Weak/unknown-signal failures get at most one retry; DRM-flagged
   failures are not repeatedly retried. Busy-response tuners are retired from the
   current scan, with no forced release; another free capable tuner may be used.

The dwell timer begins after the first stream bytes. EOF during measurement is
a failure. Owned sockets are shut down and their reader threads must exit before
reuse; unconfirmed cleanup stops the scan. Streams are drained and discarded.
This checks transport and signal readings, not decoded video/audio correctness.
Low-quality channels may stream successfully during a short dwell and still be
unreliable during longer viewing.

Useful options:

| Option | Meaning |
| --- | --- |
| `--workers 2` / `-w 2` | Maximum ATSC 1.0 workers; never increases NextGen/retry concurrency |
| `--channels 2.1,4.1,104.1` | Only those virtual channels; missing requested channels are an error |
| `--favorites` | Only lineup channels marked favorite |
| `--dwell 5` | Measurement seconds after initial data (default three) |
| `--interval 1` | Delay between signal samples (default one second) |
| `--timeout 15` | Per-socket/status timeout (default 15 seconds) |
| `--attempt-timeout 30` | Whole attempt deadline, including startup/dwell; default timeout + dwell + five seconds |
| `--retry-attempts 1` | One serial retry after the initial attempt |
| `--no-retry-pass` | Disable the separate retry phase |
| `--nextgen-tuners 0,1` | Explicit capability override for an unlisted model; `none` disables NextGen scans |
| `--nextgen-channels 104.1,105.1` | Mark those channels as NextGen when lineup codec metadata is absent |

Known model numbers are `HDFX-4K` and `HDHR5-4K`. Other models are not probed by
deliberately failing tunes. Their NextGen channels remain unscanned until you
supply the correct `--nextgen-tuners` indexes. The initial channel classification
uses HEVC/H.265 or AC-4 codec metadata, plus the explicit override when supplied.

## CSV, partial reports and exit status

With `-o report.csv`, one row per selected channel is written before scanning
and atomically replaced after every completed attempt. Rows are sorted by virtual
channel number. Opening the file during a scan may show pending rows; successfully
completed rows survive an orderly Ctrl-C or later failure. Completed results use
the last attempt's metrics, with `first_error` retained after retry success.
No full attempt-history or video file is written. A hard process termination
cannot guarantee preservation of the in-flight attempt; the previous snapshot
remains. Leave the report closed in spreadsheet programs that lock the file.

Without `-o`, CSV goes to stdout at completion; progress goes to stderr.
There is no partial stdout report if the process is forcibly terminated.

| CSV fields | Meaning |
| --- | --- |
| `timestamp`, `channel`, `name`, `tuner`, `phase`, `attempts` | UTC attempt time, channel identity, tuner, phase and total counted attempts |
| `frequency`, `program`, `modulation`, `streaming_rate` | Last applicable tuner status values for that attempt |
| `signal_strength_pct`, `signal_quality_pct`, `symbol_quality_pct` | Average sampled percentages; blank when unavailable |
| `signal_strength_min`, `signal_quality_min`, `symbol_quality_min`, `samples` | Lowest sampled values and number of strength samples |
| `status`, `signal_status`, `transport_status` | Human summary, good/weak/unknown signal, and independent transport outcome |
| `device_error`, `error`, `first_error` | Device/HTTP code, last error and first recorded attempt error |
| `bytes_received`, `duration_s` | Transport bytes and elapsed attempt seconds including cleanup |

Exit codes: **0** all selected channels streamed successfully; **2** one or more
failed/unscanned channels; **130** canceled; **3** unconfirmed stream cleanup;
**1** an operational/configuration error. Argparse also uses **2** for invalid
command-line arguments. Signal quality classification uses a 60% threshold;
unknown signal is not proof of no reception. Content-protection code `811` is
reported separately; a DRM flag alone is not proof that every failure is DRM.

## Monitor tuners

```powershell
python tools/hdhr/hdhr_tuner_monitor.py 192.0.2.10 -i 2
python tools/hdhr/hdhr_tuner_monitor.py 192.0.2.10 --once > tuner-snapshot.txt
python tools/hdhr/hdhr_tuner_monitor.py 192.0.2.10 --count 10 -i 2 --compact > tuner-history.txt
```

Use `python3` on Linux/macOS. The monitor only reads device/status pages and may
run alongside a scan. In a terminal it refreshes until Ctrl-C. Redirected output
defaults to one snapshot. `--once` explicitly selects a single plain snapshot;
`--count N` writes N plain snapshots, including when redirected. `--compact`
forces the stacked layout; narrow terminals choose it automatically so metrics
and the resource owner are not lost to right-edge clipping. Very short/small
terminals can still truncate the display; use `--once`/a log for all rows.

Every row tracks its own last successful update. A failing tuner keeps its prior
values with `STALE` and an error while healthy rows keep updating. Rows without
any successful reading show `NO RESPONSE`. Initial HTTP failures are retried in
live/count mode; `--once` exits after that failed snapshot. The chosen host must
resolve at startup. `-i` is a delay after each poll, not a guaranteed display
frequency: requests and timeouts add time. Use the default five seconds when you
do not need faster updates. Status requests are limited to four concurrent reads.

Monitor exit codes: **0** the final snapshot is healthy; **2** it has missing/stale
rows or summary failure; **1** an operational/address error. A stopped live monitor
restores its terminal display before exiting. Device-provided text is stripped
of terminal control characters.

## Network and recovery limits

Both tools pin connections to the explicitly chosen device's resolved address
set, ignore HTTP proxy settings and reject redirects, URL credentials, query
strings and fragments in input/advertised stream URLs. Stream scheme and port
are preserved; the path is validated and selects the worker's tuner explicitly.
A matching discovery DeviceID alias is normalized to the chosen host, without
requiring that advertised alias to resolve. Literal advertised IPs must belong to
the pinned set; arbitrary other aliases are refused. HTTPS uses normal certificate
and hostname verification. There is no insecure TLS override or cross-device URL
fallback. Initial DNS resolution uses the operating system resolver; use a stable
IP when name resolution is unreliable. No credentials are needed or logged.

Closing test connections releases only those connections; the tools never issue
a global tuner release. If a scan is interrupted, check the monitor before
starting another scan. Preserve its CSV and error summary for troubleshooting.
Fix the cause before retrying. No application rollback or service restart is
needed to stop using these standalone diagnostics.
