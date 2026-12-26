"""Read-only raw-feed icon inventory on the configured Rooftop TV host. No auth values are printed."""
import gzip
import json
from pathlib import Path
import shutil
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

cfg = json.loads(Path('/etc/rooftoptv/config.json').read_text())

def summarize(name, data):
    root = ET.fromstring(data)
    channels = root.findall('channel')
    icons = [icon.get('src', '') for channel in channels for icon in channel.findall('icon') if icon.get('src')]
    print(json.dumps({'feed':name, 'channels':len(channels), 'channels_with_icons':sum(bool(c.findall('icon')) for c in channels),
                      'icons':len(icons), 'icon_hosts':sorted({urllib.parse.urlsplit(url).hostname or '(relative)' for url in icons})[:8]}))

try:
    with urllib.request.urlopen('http://'+cfg['tuner_host']+'/discover.json',timeout=10) as response:
        auth=json.load(response)['DeviceAuth']
    request=urllib.request.Request('https://api.hdhomerun.com/api/xmltv?DeviceAuth='+urllib.parse.quote(auth),headers={'Accept-Encoding':'gzip'})
    with urllib.request.urlopen(request,timeout=90) as response:
        raw=response.read()
        if response.headers.get('Content-Encoding')=='gzip': raw=gzip.decompress(raw)
    summarize('HDHomeRun raw XMLTV (fresh download)',raw)
except Exception as error:
    print(json.dumps({'feed':'HDHomeRun raw XMLTV','error_type':type(error).__name__}))
path=Path(cfg.get('xmltv_file') or '/var/lib/rooftoptv/guide/sd.xml')
try:
    summarize('optional XMLTV '+str(path),path.read_bytes())
except Exception as error:
    print(json.dumps({'feed':'optional XMLTV','error_type':type(error).__name__}))
collector=shutil.which('tv_grab_zz_sdjson_sqlite')
if collector:
    lines=Path(collector).read_text(errors='replace').splitlines()
    print(json.dumps({'collector':collector,'icon_emission_lines':[line.strip() for line in lines if 'icon' in line.lower() and any(word in line.lower() for word in ('src','write_channel','logo'))][:12]}))
