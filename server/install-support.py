#!/usr/bin/env python3
"""Installer-only planning and service-account probes; no third-party dependencies."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.parse


_storage_spec = importlib.util.spec_from_file_location('rooftoptv_storage_rules', Path(__file__).with_name('storage_rules.py'))
storage_rules = importlib.util.module_from_spec(_storage_spec)
_storage_spec.loader.exec_module(storage_rules)

def server(config):
    os.environ['ROOFTOPTV_CONFIG'] = str(config)
    spec = importlib.util.spec_from_file_location('installer_server', Path(__file__).with_name('server.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def boolean(value):
    if value.lower() not in ('true', 'false', '1', '0'):
        raise ValueError('boolean overrides must be true, false, 1 or 0')
    return value.lower() in ('true', '1')


def path(value):
    if not isinstance(value, str) or not os.path.isabs(value) or any(c in value for c in '\n\r\t\x00;{}$"\\'):
        raise ValueError('paths must be absolute paths without nginx special characters')
    if value == '/':
        raise ValueError('application paths must not be /')
    return value


def installed_exclusions():
    return sorted(set(storage_rules.inherited_exclusions('/opt/rooftoptv/server.py')) |
                  set(storage_rules.inherited_installer_exclusions('/opt/rooftoptv/install-support.py')))


def protect_other_apps(candidate, recording=False):
    """Reject shared/nested app roots, including symlink-resolved destinations."""
    policy = storage_rules.load_policy()
    policy['application_exclusions'] = sorted(set(policy.get('application_exclusions', [])) | set(installed_exclusions()))
    problem = storage_rules.path_problem(candidate, policy, recording=recording)
    if problem:
        raise ValueError(problem)


def plan():
    migrated_exclusions = installed_exclusions()
    config_path = Path('/etc/rooftoptv/config.json')
    config = json.loads((config_path if config_path.exists() else Path('server/config.json')).read_text())
    runtime = server(Path('server/config.json'))
    aliases = config.get('allowed_hosts', [])
    origins = config.get('allowed_origins', [])
    if not isinstance(aliases, list) or not all(isinstance(host, str) for host in aliases):
        raise ValueError('allowed_hosts must be a JSON list of hostnames or IP addresses')
    if not isinstance(origins, list) or not all(isinstance(origin, str) for origin in origins):
        raise ValueError('allowed_origins must be a JSON list of exact trusted origins')
    for origin in origins:
        parsed = urllib.parse.urlsplit(origin)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.path
                or parsed.query or parsed.fragment or parsed.username is not None or parsed.password is not None):
            raise ValueError('allowed_origins must contain only HTTP(S) scheme, hostname and optional port')
        if parsed.port is not None and not 0 < parsed.port < 65536:
            raise ValueError('allowed_origins has an invalid port')
    approved_hosts = sorted(runtime.local_hosts() | set(aliases))
    if any(not isinstance(host, str) or not re.fullmatch(r'[a-zA-Z0-9.:-]+', host) for host in approved_hosts):
        raise ValueError('allowed_hosts must contain only IP addresses or DNS names, without ports')
    for env, key in [('REC_DIR', 'recordings_dir'), ('REC_MOUNT', 'recordings_mount'),
                     ('REC_REQUIRE_MOUNT', 'recordings_require_mount'), ('TUNER_HOST', 'tuner_host'),
                     ('USE_VAAPI', 'use_vaapi')]:
        if env in os.environ:
            config[key] = boolean(os.environ[env]) if key in ('recordings_require_mount', 'use_vaapi') else os.environ[env]
    effective = dict(runtime.DEFAULTS, **config)
    for key in ('recordings_require_mount', 'use_vaapi'):
        if type(effective[key]) is not bool:
            raise ValueError(key + ' must be a JSON boolean')
    rec, hls, state = [path(effective[k]) for k in ('recordings_dir', 'hls_dir', 'state_file')]
    mount = effective.get('recordings_mount') or ''
    if mount:
        mount = path(mount)
    elif effective['recordings_require_mount']:
        raise ValueError('REC_MOUNT is required when REC_REQUIRE_MOUNT=true')
    for candidate, recording in ((rec, True), (hls, False), (state, False)):
        protect_other_apps(candidate, recording=recording)
    rr, rm = os.path.realpath(rec), os.path.realpath(mount)
    if effective['recordings_require_mount'] and (rr == rm or os.path.commonpath((rr, rm)) != rm):
        raise ValueError('REC_DIR must be a separate subdirectory under REC_MOUNT')
    if rr in (os.path.realpath(hls), os.path.realpath(str(Path(state).parent))):
        raise ValueError('recordings must have a dedicated directory separate from HLS/state')
    if os.path.commonpath((rr, os.path.realpath(hls))) in (rr, os.path.realpath(hls)):
        raise ValueError('recordings and HLS directories must not contain each other')
    port = effective['port']
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('backend port must be 1..65535')
    if effective.get('listen') != '127.0.0.1':
        raise ValueError('installer nginx proxy requires listen=127.0.0.1; retain localhost binding')
    site = Path('/etc/nginx/sites-available/rooftoptv')
    nginx = (site if site.exists() else Path('server/rooftoptv.nginx.conf')).read_text()
    for route, directory in [('hls', hls)]:
        pattern = r'(location\s+/' + route + r'/\s*\{\s*alias\s+)[^;]+;'
        nginx, count = re.subn(pattern, lambda m: m[1] + '"' + directory.rstrip('/') + '/";', nginx)
        if count != 1:
            raise ValueError('cannot safely locate /' + route + '/ alias in existing nginx site')
    # Upgrade the legacy fixed recording alias once. Future changes follow the
    # backend's running config, without granting it nginx configuration access.
    nginx, count = re.subn(r'(location\s+/rec/\s*\{\s*)(?:alias\s+[^;]+;|proxy_pass\s+http://127\.0\.0\.1:\d+;)',
                          lambda m: m[1] + f'proxy_pass http://127.0.0.1:{port};', nginx)
    if count != 1:
        raise ValueError('cannot safely locate /rec/ mapping in existing nginx site')
    if 'location = /api/recording-folder/prepare' not in nginx:
        nginx = nginx.replace('location /api/ {', '''location = /api/recording-folder/prepare {
        proxy_pass http://127.0.0.1:8109;
        proxy_set_header Host $http_host;
        proxy_set_header X-RooftopTV-Admin-Peer $realip_remote_addr;
    }

    location /api/ {''')
    # The configuration HTML must pass the same backend password gate as its API.
    config_location = '''location = /config.html {
        proxy_pass http://127.0.0.1:8109;
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-RooftopTV-Admin-Peer "";
    }'''
    if re.search(r'location\s*=\s*/config[.]html\s*\{', nginx):
        nginx, count = re.subn(r'location\s*=\s*/config[.]html\s*\{[^{}]*\}', config_location, nginx)
        if count != 1:
            raise ValueError('cannot safely update the configuration-page proxy')
    else:
        nginx, count = re.subn(r'location\s+/api/\s*\{',
                              lambda match: config_location + '\n\n    ' + match[0], nginx, count=1)
        if count != 1:
            raise ValueError('cannot safely locate API proxy for the configuration page')
    nginx = re.sub(r'proxy_pass\s+http://127\.0\.0\.1:\d+;', f'proxy_pass http://127.0.0.1:{port};', nginx)
    # Protect static media as well as API requests against browser DNS rebinding.
    # Regenerate only our marked rule on updates; keep unrelated site settings.
    nginx = re.sub(r'\n\s*# Rooftop TV Host boundary\n\s*if \(\$host[^\n]+\n', '\n', nginx)
    host_pattern = '|'.join(host.lower().replace('.', '[.]') for host in approved_hosts)
    nginx = nginx.replace('server {', 'server {\n    # Rooftop TV Host boundary\n    if ($host !~* "^(?:'+host_pattern+')$") { return 403; }', 1)
    # Preserve site customizations while applying security rules to older sites.
    if 'client_max_body_size 64k;' not in nginx:
        nginx = nginx.replace('server {', 'server {\n    client_max_body_size 64k;\n    client_body_timeout 15s;\n    client_header_timeout 15s;', 1)
    if 'stream destination' not in nginx and 'if ($uri !~' not in nginx:
        nginx = re.sub(r'(location\s+/hls/\s*\{\s*alias\s+[^;]+;)',
                       lambda m: m[0] + '\n        if ($uri !~ "^/hls/(?:[0-9A-Za-z_-]+|\\.streams/[0-9A-Za-z_-]+)/(?:[0-9A-Za-z_/-]+\\.(?:m3u8|ts|vtt))$") { return 404; }', nginx)
    # All API routes retain the browser authority for independent Host checks.
    nginx = re.sub(r'(location\s+/api/\s*\{)(.*?)(\n    \})',
                   lambda m: m[1] + m[2] + ('\n        proxy_set_header Host $http_host;' if 'proxy_set_header Host ' not in m[2] else '') + m[3], nginx, flags=re.S)
    # Upgrade existing recording proxies as well as fresh template installs.
    def recording_proxy(match):
        body = re.sub(r'\n\s*types\s*\{[^{}]*\}', '', match[2])
        body = re.sub(r'\n\s*(?:sendfile|tcp_nopush)\s+[^;]+;', '', body)
        body = re.sub(r'\n\s*proxy_set_header\s+Host\s+[^;]+;', '', body)
        return match[1] + body.rstrip() + '\n        proxy_set_header Host $http_host;\n    ' + match[3]
    nginx = re.sub(r'(location\s+/rec/\s*\{)((?:[^{}]|\{[^{}]*\})*)(\})', recording_proxy, nginx)
    if 'WEB_PORT' in os.environ:
        web_port = int(os.environ['WEB_PORT'])
        if not 1 <= web_port <= 65535:
            raise ValueError('WEB_PORT must be 1..65535')
        nginx, count = re.subn(r'(listen\s+)(?:\d+|\[::\]:\d+)(?=\s*[; ])',
                             lambda m: m[1] + str(web_port), nginx)
        if not count:
            raise ValueError('cannot safely override existing nginx listen directive')
    root = re.search(r'^\s*root\s+([^;]+);', nginx, re.M)
    if not root:
        raise ValueError('cannot locate nginx Web root')
    webroot = path(root[1].strip().strip('"'))
    protect_other_apps(webroot)
    return dict(config=config, nginx=nginx, rec=rec, mount=mount, hls=hls,
                state_parent=str(Path(state).parent), state=state,
                webroot=webroot, require_mount=effective['recordings_require_mount'], migrated_exclusions=migrated_exclusions)


def probe(config):
    runtime = server(config)
    def works(arguments, output):
        try:
            result = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', *arguments,
                                     '-c:a', 'aac', '-t', '0.2', '-f', 'hls', '-hls_time', '1', output],
                                    capture_output=True, timeout=25)
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    source = ['-f', 'lavfi', '-i', 'color=c=black:s=128x128:r=25', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo',
              '-map', '0:v:0', '-map', '1:a:0', '-frames:v', '5']
    device = runtime.cfg['vaapi_device']
    with tempfile.TemporaryDirectory(prefix='install-probe-', dir=runtime.cfg['hls_dir']) as scratch:
        software = works([*source, '-vf', 'yadif=0:-1:1', '-c:v', 'libx264'], str(Path(scratch) / 'software.m3u8'))
        hardware = works(['-init_hw_device', 'vaapi=va:' + device, '-filter_hw_device', 'va', *source,
                          '-vf', 'format=nv12,hwupload,deinterlace_vaapi=auto=1', '-c:v', 'h264_vaapi'],
                         str(Path(scratch) / 'hardware.m3u8'))
    print('FFmpeg service-account encode: software=%s VAAPI=%s device=%s' % (software, hardware, device))
    if not hardware:
        print('WARNING: GPU encoding unavailable; device passthrough and host drivers are administrator responsibilities.')
    if runtime.cfg['use_vaapi']:
        print('Configured playback: VAAPI selected; ' + ('encode probe passed (broadcast decode still needs testing).' if hardware
              else 'NOT usable until GPU access works or use_vaapi=false is explicitly saved. Software probe=%s.' % software))
    else:
        print('Configured playback: software selected; ' + ('encode probe passed.' if software else 'WARNING: software encode probe failed.'))


def streaming_names(config):
    """Use libc/NSS as this process's account, just as FFmpeg does. No URL rewriting."""
    runtime = server(config)
    try:
        with urllib.request.urlopen(runtime.tuner_url('/lineup.json'), timeout=8) as response:
            lineup = json.load(response)
        hosts = {urllib.parse.urlsplit(row['URL']).hostname for row in lineup if row.get('URL')}
        if not hosts or None in hosts:
            raise ValueError('no usable streaming hostnames')
    except (OSError, ValueError, KeyError, TypeError):
        print('WARNING: could not inspect streaming names from /lineup.json. Check tuner_host reachability, then rerun: '
              'sudo -u rooftoptv python3 /opt/rooftoptv/install-support.py streaming-names')
        # Bootstrap mDNS if even the configured lineup address cannot resolve.
        # A later successful lineup fetch must still check its advertised names.
        host = runtime.cfg['tuner_host']
        if host.rstrip('.').lower().endswith('.local'):
            try:
                socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            except OSError:
                print('WARNING: configured tuner_host unresolved: ' + host +
                      '; use --install-deps on Debian/Ubuntu for avahi-daemon and libnss-mdns, '
                      'or correct DNS. Then recheck the actual advertised lineup hostnames.')
                return 2
        return 3
    unresolved = []
    for host in sorted(hosts):
        try:
            addresses = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            if not addresses:
                raise OSError('empty resolver result')
            print('Streaming hostname resolves: ' + host)
        except OSError:
            unresolved.append(host)
            print('WARNING: advertised streaming hostname unresolved: ' + host)
            print('  Check as the service account: sudo -u rooftoptv getent ahosts ' + repr(host))
    if unresolved:
        print('Guide/lineup loading does not prove FFmpeg can resolve the advertised channel URL. '
              'Changing tuner_host alone does not change that URL. For .local on Debian/Ubuntu, '
              'rerun the installer with --install-deps to install avahi-daemon and libnss-mdns. '
              'Otherwise provide a DNS or /etc/hosts mapping for each advertised name that the server can resolve. '
              'Across VLANs, provide routed tuner access plus mDNS reflection or resolvable DNS mappings. '
              'Retest streaming-names as rooftoptv before live/DVR testing.')
        return 2 if any(h.rstrip('.').lower().endswith('.local') for h in unresolved) else 1
    return 0


def guide(config):
    # One fresh-install attempt, using the exact runtime fetch/cache path. The
    # systemd worker retries independently if this best-effort attempt fails.
    runtime = server(config)
    try:
        data = runtime.refresh_guide()
        print('Initial guide: source=%s channels=%s' % (data['info']['source'], len(data['channels'])))
        if not data['channels']:
            print('WARNING: initial guide returned no matched programs; inspect tuner lineup and /api/guide/debug.')
    except Exception as error:
        # Do not print request URLs/device auth values from urllib exceptions.
        print('WARNING: initial guide fetch failed (%s). Runtime retries at startup, then 30 minutes after failures; no reinstall needed.' % type(error).__name__)


def health(config):
    runtime = server(config)
    for attempt in range(10):
        try:
            with urllib.request.urlopen('http://127.0.0.1:%s/api/info' % runtime.cfg['port'], timeout=2) as response:
                data = json.load(response)
                if response.status == 200 and isinstance(data, dict):
                    print('Backend HTTP health check passed')
                    return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    sys.exit('ERROR: backend /api/info did not become healthy')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['plan', 'probe', 'guide', 'health', 'streaming-names'])
    parser.add_argument('--config', type=Path, default=Path('/etc/rooftoptv/config.json'))
    args = parser.parse_args()
    if args.action == 'plan':
        print(json.dumps(plan()))
    elif args.action == 'probe':
        probe(args.config)
    elif args.action == 'guide':
        guide(args.config)
    elif args.action == 'streaming-names':
        sys.exit(streaming_names(args.config))
    else:
        health(args.config)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError) as error:
        sys.exit('ERROR: ' + str(error))
