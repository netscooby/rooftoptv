"""Initialize persistent settings and supervise the non-root Docker processes."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

APP = Path('/opt/rooftoptv')
CONFIG = Path('/etc/rooftoptv/settings/config.json')
DATA = Path('/var/lib/rooftoptv')
SEED = Path('/run/rooftoptv/settings.local.json')
NGINX = Path('/tmp/rooftoptv-nginx.conf')


def host(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError('Enter an IP address or DNS name without a port or URL.')
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if len(value) > 253 or not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
                                      for label in value.rstrip('.').split('.')):
            raise ValueError('Enter an IP address or DNS name without a port or URL.')
        return value.lower().rstrip('.')


def seed_config(document):
    if not isinstance(document, dict) or set(document) != {'tuner_host', 'allowed_hosts', 'admin_auth'}:
        raise ValueError('Unsupported setup file; run setup.py from the matching Docker package.')
    tuner = host(document['tuner_host'])
    if not isinstance(document['allowed_hosts'], list) or not document['allowed_hosts']:
        raise ValueError('At least one server address is required.')
    aliases = sorted({host(value) for value in document['allowed_hosts']})
    record = document['admin_auth']
    if record is not None and not isinstance(record, dict):
        raise ValueError('Invalid initial password record.')
    return {'tuner_host': tuner, 'allowed_hosts': aliases, 'listen': '127.0.0.1', 'port': 8109,
            'use_vaapi': False, 'hls_dir': str(DATA/'hls'), 'state_file': str(DATA/'dvr.json'),
            'recordings_dir': str(DATA/'recordings'), 'recordings_mount': '',
            'recordings_require_mount': False, 'xmltv_file': '', 'commercial_enabled': False}


def atomic_json(path, value, mode=0o600):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix='.docker-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def host_pattern(values):
    patterns = []
    for value in sorted(values):
        escaped = re.escape(value)
        # nginx retains IPv6 brackets in $host; the backend parses the authority
        # and compares the unbracketed address against allowed_hosts.
        patterns.append('(?:'+escaped+'|\\['+escaped+'\\])' if ':' in value else escaped)
    return '|'.join(patterns)


def initialize():
    document = json.loads(SEED.read_text())
    initial = seed_config(document)
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not CONFIG.exists():
        # Authentication goes first so an interrupted initialization cannot
        # expose configured Settings without the requested password.
        if document['admin_auth'] is not None and not (CONFIG.parent/'admin-auth.json').exists():
            atomic_json(CONFIG.parent/'admin-auth.json', document['admin_auth'])
        atomic_json(CONFIG, initial)
    settings = json.loads(CONFIG.read_text())
    if settings.get('listen', '127.0.0.1') != '127.0.0.1' or settings.get('port', 8109) != 8109:
        raise ValueError('Docker requires its private loopback backend on port 8109.')
    aliases = settings.get('allowed_hosts', [])
    if not isinstance(aliases, list) or not aliases:
        raise ValueError('Configure at least one approved server address.')
    approved = {'localhost', '127.0.0.1', '::1'} | {host(value) for value in aliases}
    for key, default in [('hls_dir', DATA/'hls'), ('recordings_dir', DATA/'recordings')]:
        path = Path(settings.get(key, default))
        if not path.is_absolute() or not path.resolve().is_relative_to(DATA) or path.resolve() == DATA:
            raise ValueError('Docker data folders must be dedicated directories inside its data volume.')
        path.mkdir(parents=True, exist_ok=True)
        if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            raise ValueError('A Docker data folder is not writable by the application user.')
    if settings.get('hls_dir', str(DATA/'hls')) != str(DATA/'hls'):
        raise ValueError('Docker requires the default HLS folder.')
    state = Path(settings.get('state_file', DATA/'dvr.json'))
    if not state.is_absolute() or not state.resolve().is_relative_to(DATA) or state.resolve() == DATA:
        raise ValueError('Docker state must stay inside its data volume.')
    state.parent.mkdir(parents=True, exist_ok=True)
    pattern = host_pattern(approved)
    server = (APP/'rooftoptv.nginx.conf').read_text()
    server = server.replace('server {', 'server {\n    if ($host !~* "^(?:'+pattern+')$") { return 403; }', 1)
    # No host filesystem preparation helper exists in the Docker runtime.
    start = server.index('    location = /api/recording-folder/prepare {')
    end = server.index('\n    }', start) + len('\n    }')
    server = server[:start] + '    location = /api/recording-folder/prepare { return 403; }' + server[end:]
    nginx = '''pid /tmp/nginx.pid;
error_log /dev/stderr warn;
worker_processes 2;
events { worker_connections 1024; }
http {
    include /etc/nginx/mime.types;
    default_type application/octet-stream;
    access_log /dev/stdout;
    client_body_temp_path /tmp/client;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
'''+server+'\n}\n'
    NGINX.write_text(nginx)
    subprocess.run(['nginx', '-t', '-c', str(NGINX)], check=True)


def health():
    with urllib.request.urlopen('http://127.0.0.1:8108/api/info', timeout=3) as response:
        value = json.load(response)
    if not isinstance(value.get('tuners'), int):
        raise ValueError('Unexpected health response')


def supervise():
    initialize()
    children = []
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        children.append(subprocess.Popen([sys.executable, '-u', str(APP/'server.py')], start_new_session=True))
        children.append(subprocess.Popen(['nginx', '-c', str(NGINX), '-g', 'daemon off;'], start_new_session=True))
        while not stopping and all(child.poll() is None for child in children):
            time.sleep(.2)
    finally:
        for index, child in enumerate(children):
            if child.poll() is None:
                child.send_signal(signal.SIGTERM if index == 0 else signal.SIGQUIT)
        deadline = time.monotonic()+45
        for child in children:
            try:
                child.wait(timeout=max(.1, deadline-time.monotonic()))
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
    return 0 if stopping or all(child.returncode == 0 for child in children) else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['run', 'health'])
    arguments = parser.parse_args()
    try:
        if arguments.action == 'health':
            health()
        else:
            raise SystemExit(supervise())
    except (OSError, ValueError, subprocess.SubprocessError):
        print('Docker startup/health check failed. Check setup-file syntax, volume permissions and container logs.', file=sys.stderr)
        raise SystemExit(1)
