"""Snapshot/check an idle disposable acceptance server around an installer update."""
import hashlib
import json
from pathlib import Path
import sys
import urllib.request

root = Path(sys.argv[2])
with urllib.request.urlopen('http://127.0.0.1:8108/api/status', timeout=15) as response:
    status = json.load(response)
assert not status['sessions'] and not status['playbacks'] and not status['recordings']
assert status['tuners']['used'] == 0 and not status['problem']
with urllib.request.urlopen('http://127.0.0.1:8108/api/dvr', timeout=15) as response:
    assert all(item['status'] not in ('recording', 'scheduled') for item in json.load(response)['items'])
paths = [Path('/etc/rooftoptv/config.json'), Path('/etc/rooftoptv/recording-folders.json'),
         Path('/var/lib/rooftoptv/dvr.json'), Path('/var/www/rooftoptv/rooftoptv.apk')]
paths += sorted(p for p in Path('/var/lib/rooftoptv/recordings').rglob('*') if p.is_file())
snapshot = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.exists()}
assert '/var/www/rooftoptv/rooftoptv.apk' in snapshot
if sys.argv[1] == 'before':
    (root / 'update-before.json').write_text(json.dumps(snapshot, indent=2))
else:
    expected = json.loads((root / 'update-before.json').read_text())
    if '--expected-apk' in sys.argv:
        apk = Path(sys.argv[sys.argv.index('--expected-apk') + 1])
        expected['/var/www/rooftoptv/rooftoptv.apk'] = hashlib.sha256(apk.read_bytes()).hexdigest()
    assert snapshot == expected, 'Configuration, policy, DVR metadata, media or APK changed'
    (root / 'update-retention.json').write_text(json.dumps({'pass': True, 'files': len(snapshot), 'apk_sha256': snapshot['/var/www/rooftoptv/rooftoptv.apk']}, indent=2))
print('PASS idle update retention ' + sys.argv[1] + ': ' + str(len(snapshot)) + ' files')
