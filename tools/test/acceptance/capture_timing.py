"""Read-only publication/CPU sampling of an explicitly selected live capture."""
import argparse
import json
from pathlib import Path
import time
import os

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('directory', type=Path)
p.add_argument('output', type=Path)
p.add_argument('--seconds', type=int, default=120)
a = p.parse_args()
directory = a.directory.resolve(strict=True)
assert directory.is_dir() and (directory / 'index.m3u8').is_file()
assert 1 <= a.seconds <= 600
rows = []
deadline = time.monotonic() + a.seconds
last = None
while time.monotonic() < deadline:
    playlist = directory / 'index.m3u8'
    stamp = playlist.stat().st_mtime_ns
    if stamp != last:
        last = stamp
        text = playlist.read_text()
        durations = [float(line.split(':', 1)[1].rstrip(','))
                     for line in text.splitlines() if line.startswith('#EXTINF:')]
        segments = [line for line in text.splitlines() if line and not line.startswith('#')]
        row = {'observed_wall': time.time(), 'playlist_mtime': stamp / 1e9,
               'media_duration': sum(durations), 'segments': len(segments),
               'last_segment': segments[-1], 'last_duration': durations[-1]}
        processes = []
        for proc in Path('/proc').iterdir():
            if not proc.name.isdigit():
                continue
            try:
                if proc.joinpath('comm').read_text().strip() != 'ffmpeg':
                    continue
                if str(directory).encode() not in proc.joinpath('cmdline').read_bytes():
                    continue
                fields = proc.joinpath('stat').read_text().split(') ', 1)[1].split()
                processes.append({'pid': int(proc.name),
                                  'cpu_seconds': (int(fields[11]) + int(fields[12])) / os.sysconf('SC_CLK_TCK')})
            except (FileNotFoundError, PermissionError, ProcessLookupError):
                continue
        row['encoders'] = processes
        rows.append(row)
        a.output.write_text(json.dumps(rows, indent=2))
    time.sleep(0.2)
print(json.dumps({'publications': len(rows), 'seconds': a.seconds,
                  'media_progress': rows[-1]['media_duration'] - rows[0]['media_duration'],
                  'wall_progress': rows[-1]['observed_wall'] - rows[0]['observed_wall']}, indent=2))
