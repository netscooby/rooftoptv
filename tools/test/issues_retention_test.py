"""Verify old Issues entries survive load and scheduler passes in temporary state."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

root = Path(__file__).resolve().parents[2]
work = root / 'tools/test/.work'
work.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=work, prefix='issues-retention-') as directory:
    temp = Path(directory)
    spec = importlib.util.spec_from_file_location('issues_server', root / 'server/server.py')
    server = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, {'ROOFTOPTV_CONFIG': str(temp / 'missing.json')}):
        spec.loader.exec_module(server)
    server.cfg['state_file'] = str(temp / 'dvr.json')
    server.cfg['recordings_dir'] = str(temp / 'recordings')
    (temp / 'recordings').mkdir()
    old = int(time.time()) - 400 * 86400
    original = [dict(id=status, status=status, title='Old issue', start=old, end=old+3600,
                     ps=old, pe=old+3600, guide='2.1', name='Fixture channel',
                     note='recording error: fixture' if status == 'done' else 'fixture')
                for status in ['failed', 'missed', 'done', 'scheduled']]
    (temp / 'dvr.json').write_text(json.dumps({'items':original,'series':[]}))
    with patch.object(server, 'start_recording', side_effect=AssertionError('Must not start media')):
        server.dvr_load()
        server.dvr_scheduler_once()
        server.dvr_load()
        server.dvr_scheduler_once()
    actual = {item['id']: item for item in server.dvr['items']}
    assert set(actual) == {'failed','missed','done','scheduled'}
    assert actual['failed']['status'] == 'failed'
    assert actual['missed']['status'] == 'missed'
    assert actual['done']['status'] == 'done'
    assert actual['scheduled']['status'] == 'missed'
    print('PASS 400-day-old failed, missed and completed issue entries persist across reload/scheduler; expired scheduled airing becomes missed')
