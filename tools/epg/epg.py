"""Generate or download and atomically publish RooftopTV XMLTV listings."""

import argparse
import datetime as dt
import email.utils
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.parse
import xml.etree.ElementTree as ET

STATE = Path('/var/lib/rooftoptv-epg')
CONFIG = Path('/etc/rooftoptv-epg/config.json')
MAX_BYTES = 512 * 1024 * 1024


def validate_url(url):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment
            or any(ord(c) <= 32 or ord(c) == 127 for c in url)):
        raise ValueError('Guide URL must be HTTP(S), without credentials, query or fragment')
    # Force validation of malformed/out-of-range ports before invoking curl.
    parsed.port
    return url


def xmltime(value):
    return dt.datetime.strptime(value, '%Y%m%d%H%M%S %z').timestamp()


def validate_guide(path, now=None):
    """Stream the complete XML; require channels and current/future program data.

    This checks interchange integrity, not matching against a particular tuner.
    """
    now = time.time() if now is None else now
    if not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError('Guide is empty or exceeds 512 MiB')
    channels, programmes, future, root = set(), 0, 0, None
    for event, element in ET.iterparse(path, events=('start', 'end')):
        if event == 'start':
            if root is None:
                root = element
                if root.tag != 'tv':
                    raise ValueError('Guide root must be tv')
            continue
        if element.tag == 'channel':
            if element.get('id'):
                channels.add(element.get('id'))
            element.clear()
        elif element.tag == 'programme':
            start, stop = xmltime(element.get('start', '')), xmltime(element.get('stop', ''))
            if stop <= start or element.get('channel') not in channels:
                raise ValueError('Invalid program interval or undefined channel')
            programmes += 1
            future += stop > now and start < now + 21 * 86400
            element.clear()
            if programmes % 500 == 0:
                root.clear()
    if not channels or not programmes or not future:
        raise ValueError('Guide needs channels and current/future programs')
    return len(channels), programmes


def publication_time(headers, now=None):
    """Use the producer timestamp, never the time of a repeated download."""
    now = time.time() if now is None else now
    # curl may record interim responses; only the final response is authoritative.
    blocks = headers.replace('\r\n', '\n').strip().split('\n\n')
    status = blocks[-1].splitlines()[0].split() if blocks[-1] else []
    if len(status) < 2 or not status[0].startswith('HTTP/') or status[1] != '200':
        raise ValueError('Guide host must return HTTP 200')
    fields = {}
    for line in blocks[-1].splitlines()[1:]:
        if ':' in line:
            key, value = line.split(':', 1)
            fields[key.lower()] = value.strip()
    value = fields.get('last-modified')
    if not value:
        raise ValueError('Guide host must supply Last-Modified')
    date = email.utils.parsedate_to_datetime(value)
    if date.tzinfo is None:
        raise ValueError('Last-Modified must include its timezone')
    stamp = date.timestamp()
    if stamp > now + 300 or stamp < now - 72 * 3600:
        raise ValueError('Upstream publication is stale or in the future')
    return min(stamp, now)


def update(config, state=STATE):
    if config.get('mode') not in ('local', 'host', 'pull'):
        raise ValueError('Unknown EPG mode')
    output = state / 'guide/sd.xml'
    temp = headers = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, prefix='.sd.', delete=False) as stream:
            temp = Path(stream.name)
        if config['mode'] == 'pull':
            validate_url(config['url'])
            with tempfile.NamedTemporaryFile(dir=output.parent, prefix='.headers.', delete=False) as stream:
                headers = Path(stream.name)
            # No redirects, credentials or cookies. HTTPS keeps normal certificate verification.
            subprocess.run(['curl', '--disable', '--fail', '--silent', '--show-error', '--compressed', '--noproxy', '*',
                            '--proto', '=http,https', '--connect-timeout', '15', '--max-time', '300',
                            '--retry', '2', '--retry-max-time', '600', '--max-filesize', str(MAX_BYTES),
                            '--dump-header', str(headers), '--output', str(temp), config['url']],
                           check=True, timeout=660)
            stamp = publication_time(headers.read_text(encoding='iso-8859-1'))
        else:
            subprocess.run(['tv_grab_zz_sdjson_sqlite', '--quiet', '--days', '14',
                            '--output', str(temp)], check=True, timeout=1680)
            stamp = time.time()
        channels, programmes = validate_guide(temp)
        temp.chmod(0o644)
        os.utime(temp, (stamp, stamp))
        with temp.open('r+b') as stream:
            os.fsync(stream.fileno())
        os.replace(temp, output)
        print(f'RooftopTV guide published: {channels} channels, {programmes} programs', flush=True)
    finally:
        for path in (temp, headers):
            if path is not None:
                path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=CONFIG)
    args = parser.parse_args()
    try:
        update(json.loads(args.config.read_text()))
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
        # Avoid including grabber output, credentials or URLs in our diagnostic.
        parser.exit(1, f'RooftopTV guide update failed ({type(exc).__name__}); previous guide retained.\n')


if __name__ == '__main__':
    main()
