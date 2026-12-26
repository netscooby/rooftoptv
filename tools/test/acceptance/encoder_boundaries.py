"""Compare installed CPU encoder segment cadence on one existing recording.

Runs two offline encodes in a newly created output directory. It never edits
installed code/configuration, allocates a tuner, or restarts a service.
"""
import argparse
import ast
import json
import os
from pathlib import Path
import subprocess
import time

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('source', type=Path)
p.add_argument('output', type=Path)
p.add_argument('--server', type=Path, default=Path('/opt/rooftoptv/server.py'))
p.add_argument('--config', type=Path, default=Path('/etc/rooftoptv/config.json'))
a = p.parse_args()
assert a.source.resolve(strict=True).is_file()
a.output.mkdir(parents=True, exist_ok=False)
tree = ast.parse(a.server.read_text(encoding='utf-8-sig'))
function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'build_ffmpeg')
defaults = next(n for n in tree.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'DEFAULTS' for t in n.targets))
settings = ast.literal_eval(defaults.value)
settings.update(json.loads(a.config.read_text()))
settings.update(use_vaapi=False)
namespace = {'cfg': settings, 'os': os, 'is_nextgen_source': lambda _: False,
             'cc_disable_args': lambda: []}
exec(compile(ast.Module(body=[function], type_ignores=[]), str(a.server), 'exec'), namespace)
results = []
for label in ('legacy', 'aligned'):
    directory = a.output / label
    directory.mkdir()
    command = namespace['build_ffmpeg'](str(a.source.resolve()), str(directory), captions=False)
    if '-force_key_frames' in command:
        raise ValueError('Encoder is already time-aligned; select a trusted before-change snapshot with --server')
    at = command.index('-f')
    command[at:at] = ['-threads', '2']
    if label == 'aligned':
        command[at:at] = ['-force_key_frames', 'expr:gte(t,n_forced*%d)' % settings['segment_seconds']]
    started = time.monotonic()
    with (directory / 'ffmpeg.log').open('wb') as log:
        subprocess.run(command, stdout=log, stderr=log, check=True, timeout=180)
    durations = [float(line.split(':', 1)[1].rstrip(',')) for line in
                 (directory / 'index.m3u8').read_text().splitlines() if line.startswith('#EXTINF:')]
    results.append({'label': label, 'seconds': time.monotonic()-started,
                    'durations': durations, 'max_full_segment': max(durations[:-1]),
                    'command': command})
(a.output / 'result.json').write_text(json.dumps(results, indent=2))
print(json.dumps([{k: v for k, v in result.items() if k != 'command'} for result in results], indent=2))
