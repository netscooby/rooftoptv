"""Set up optional RooftopTV EPG on Debian/Ubuntu with systemd (default: local)."""

import argparse
import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile

from epg import validate_url

ACCOUNT = 'rooftoptv-epg'
STATE = Path('/var/lib/rooftoptv-epg')
CONFIG = Path('/etc/rooftoptv-epg/config.json')
RUNTIME = Path('/opt/rooftoptv-epg/epg.py')
SERVICE = 'rooftoptv-epg-update.service'
TIMER = 'rooftoptv-epg-update.timer'
UNITS = Path('/etc/systemd/system')
SITE = Path('/etc/nginx/sites-available/rooftoptv-epg')
LINK = Path('/etc/nginx/sites-enabled/rooftoptv-epg')
BACKUPS = Path('/var/backups/rooftoptv-epg')


def setup_lock():
    import fcntl
    descriptor = os.open('/run/lock/rooftoptv-epg-setup.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    lock = os.fdopen(descriptor, 'w')
    if os.fstat(descriptor).st_uid != 0 or not stat.S_ISREG(os.fstat(descriptor).st_mode):
        lock.close()
        raise ValueError('Unsafe setup lock')
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise ValueError('Another RooftopTV EPG setup is running') from None
    return lock


def run(*args, **kwargs):
    return subprocess.run(list(args), check=True, **kwargs)


def active(unit):
    result = subprocess.run(['systemctl', 'show', '--property=ActiveState', '--value', unit],
                            capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() in (
        'active', 'activating', 'deactivating', 'reloading', 'refreshing')


def enabled(unit):
    return subprocess.run(['systemctl', 'is-enabled', '--quiet', unit],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('local', 'host', 'pull'), default='local')
    parser.add_argument('--url', help='Guide URL for pull mode; host must send Last-Modified')
    parser.add_argument('--allow', action='append', default=[], metavar='IP_OR_CIDR',
                        help='Allowed client IP/network in host mode; repeat as needed')
    parser.add_argument('--port', type=int, default=8091, help='Host HTTP port (default 8091)')
    configuration = parser.add_mutually_exclusive_group()
    configuration.add_argument('--configure', action='store_true',
                               help='Initialize the database and select one account lineup (default)')
    configuration.add_argument('--skip-configure', action='store_true', help='Reuse an already configured grabber')
    parser.add_argument('--reset-login', action='store_true', help='Replace the saved Schedules Direct login during configuration')
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error('--port must be 1..65535')
    try:
        args.allow = [str(ipaddress.ip_network(value, strict=False)) for value in args.allow]
        if any(ipaddress.ip_network(value).prefixlen == 0 for value in args.allow):
            raise ValueError('Unrestricted /0 networks are not allowed')
        if args.url:
            validate_url(args.url)
    except ValueError as exc:
        parser.error(str(exc))
    if (args.mode == 'pull') != bool(args.url):
        parser.error('--url is required only in pull mode')
    if args.mode != 'host' and (args.allow or args.port != 8091):
        parser.error('--allow and --port are for host mode')
    if args.mode == 'pull' and (args.configure or args.reset_login):
        parser.error('--configure and --reset-login are for local/host modes')
    if args.skip_configure and args.reset_login:
        parser.error('--reset-login requires configuration, not --skip-configure')
    return args


def contents(args):
    config = {'mode': args.mode}
    if args.mode == 'pull':
        config['url'] = args.url
    if args.mode == 'host':
        config.update(port=args.port, allow=args.allow)
    service = f'''[Unit]
Description=Update RooftopTV XMLTV guide
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User={ACCOUNT}
Group={ACCOUNT}
Environment=HOME={STATE}/private
ExecStart=/usr/bin/python3 -I {RUNTIME}
TimeoutStartSec=30min
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths={STATE}/private {STATE}/guide
'''
    calendar = '*-*-* *:45:00' if args.mode == 'pull' else '*-*-* 02:15:00'
    timer = f'''[Unit]
Description=Scheduled RooftopTV XMLTV update

[Timer]
OnCalendar={calendar}
RandomizedDelaySec={'5min' if args.mode == 'pull' else '15min'}
Persistent=true

[Install]
WantedBy=timers.target
'''
    result = {CONFIG: json.dumps(config, indent=2) + '\n',
              RUNTIME: Path(__file__).with_name('epg.py').read_text(encoding='utf-8'),
              RUNTIME.with_name('configure.py'): Path(__file__).with_name('configure.py').read_text(encoding='utf-8'),
              UNITS / SERVICE: service, UNITS / TIMER: timer}
    if args.mode == 'host':
        allow = '\n'.join(f'        allow {value};' for value in ['127.0.0.1', '::1', *args.allow])
        result[SITE] = f'''# Managed by RooftopTV EPG setup. Private personal guide access only.
server {{
    listen {args.port};
    listen [::]:{args.port};
    server_name _;
    root {STATE}/guide;
    access_log /var/log/nginx/rooftoptv-epg.access.log;
    location = /sd.xml {{
        default_type application/xml;
        gzip on;
        gzip_types application/xml;
{allow}
        deny all;
    }}
    location / {{ return 404; }}
}}
'''
    return result


def safe_path(path):
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(f'Refusing symbolic-link path: {part}')
        if part.exists() and part.stat().st_uid != 0:
            raise ValueError(f'Expected root-owned managed path: {part}')
        if part.exists() and part.stat().st_mode & 0o022:
            raise ValueError(f'Refusing writable managed path: {part}')


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(value.encode('utf-8'))
    try:
        temp.chmod(0o644)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def check_state_dirs(account):
    for name in ('private', 'guide'):
        target = STATE / name
        if target.is_symlink() or (target.exists() and
                (not account or target.stat().st_uid != account.pw_uid or target.stat().st_mode & 0o022)):
            raise ValueError(f'Unexpected ownership, permissions or symlink: {target}')


def backup(files):
    directory = BACKUPS / dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    directory.mkdir(parents=True, mode=0o700)
    manifest = {}
    for index, path in enumerate(files):
        if path.exists():
            name = str(index)
            shutil.copy2(path, directory / name)
            manifest[str(path)] = name
        else:
            manifest[str(path)] = None
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Managed-file backup: {directory}', flush=True)
    return directory, manifest


def restore(directory, manifest):
    for name, saved in manifest.items():
        path = Path(name)
        if saved is None:
            path.unlink(missing_ok=True)
        else:
            shutil.copy2(directory / saved, path)


def main(argv=None):
    args = arguments(argv)
    if sys.platform != 'linux' or os.geteuid() != 0:
        raise ValueError('Run with sudo on Debian/Ubuntu with systemd')
    if not Path('/run/systemd/system').is_dir() or not shutil.which('apt-get'):
        raise ValueError('This setup requires apt-get and running systemd')
    os.umask(0o022)
    with setup_lock():
        perform_setup(args)


def perform_setup(args):
    files = contents(args)
    for path in files:
        safe_path(path)
    if args.mode == 'host':
        safe_path(LINK.parent)
    safe_path(STATE)
    safe_path(BACKUPS)
    if LINK.is_symlink():
        if os.readlink(LINK) != str(SITE):
            raise ValueError('Conflicting nginx enabled-site link')
    elif LINK.exists():
        raise ValueError('Conflicting nginx enabled-site file')
    prior = json.loads(CONFIG.read_text()) if CONFIG.exists() else None
    if prior and prior['mode'] != args.mode:
        raise ValueError('Mode change refused; use documented removal/recovery before choosing another mode')
    if not prior and any(path.exists() for path in files):
        raise ValueError('Unmanaged EPG files found; inspect and move them aside before setup')
    if active(SERVICE):
        raise ValueError('EPG update is running; retry after it finishes')
    # These tools never disable an older producer on behalf of the administrator.
    for unit in ('rooftoptv-epg.timer', 'rooftoptv-epg-mirror.path', 'rooftoptv-guide-pull.timer', 'epg-grab.timer'):
        if active(unit) or enabled(unit):
            raise ValueError(f'Existing guide writer {unit} is enabled/active; migrate it explicitly first')
    for unit in ('rooftoptv-epg.service', 'rooftoptv-epg-mirror.service', 'rooftoptv-guide-pull.service', 'epg-grab.service'):
        if active(unit):
            raise ValueError(f'Existing guide writer {unit} is running; retry after it finishes')
    if args.mode == 'host' and (not prior or args.port != prior.get('port') or not LINK.exists()):
        with socket.socket() as probe:
            probe.bind(('0.0.0.0', args.port))
    # Check account identity before packages or ownership changes.
    import pwd
    try:
        account = pwd.getpwnam(ACCOUNT)
    except KeyError:
        account = None
    if account and (account.pw_dir != str(STATE / 'private') or account.pw_uid == 0
                    or account.pw_shell != '/usr/sbin/nologin'):
        raise ValueError('Existing RooftopTV EPG account has unexpected identity/home/shell')
    check_state_dirs(account)
    if args.mode != 'pull' and not args.skip_configure and not sys.stdin.isatty():
        raise ValueError('Interactive terminal required for grabber configuration')

    run('apt-get', 'update')
    packages = ['python3', 'curl'] if args.mode == 'pull' else ['python3', 'xmltv-util']
    if args.mode == 'host':
        packages.append('nginx')
    run('apt-get', 'install', '-y', *packages)
    if args.mode != 'pull' and not shutil.which('tv_grab_zz_sdjson_sqlite'):
        raise ValueError('Installed xmltv-util does not provide tv_grab_zz_sdjson_sqlite')
    if not account:
        run('useradd', '--system', '--user-group', '--home-dir', str(STATE / 'private'),
            '--no-create-home', '--shell', '/usr/sbin/nologin', ACCOUNT)
    run('install', '-d', '-o', 'root', '-g', 'root', '-m', '755', str(STATE))
    for name, mode in (('private', '700'), ('guide', '755')):
        target = STATE / name
        if target.is_symlink():
            raise ValueError(f'Refusing symbolic-link directory: {target}')
        run('install', '-d', '-o', ACCOUNT, '-g', ACCOUNT, '-m', mode, str(target))
    directory, manifest = backup(files)
    was_active, was_enabled, had_link = active(TIMER), enabled(TIMER), LINK.is_symlink()
    (directory / 'state.json').write_text(json.dumps(dict(timer_active=was_active,
        timer_enabled=was_enabled, nginx_link=had_link)) + '\n')
    if prior:
        run('systemctl', 'stop', TIMER)
    if active(SERVICE):
        if was_active:
            run('systemctl', 'start', TIMER)
        raise ValueError('EPG update started during setup; retry after it finishes')
    try:
        for path, value in files.items():
            write(path, value)
        if args.mode == 'host' and not had_link:
            LINK.symlink_to(SITE)
        if args.mode == 'host':
            run('nginx', '-t')
        run('systemctl', 'daemon-reload')
        if args.mode != 'pull':
            prefix = ['runuser', '-u', ACCOUNT, '--', 'env', f'HOME={STATE}/private']
            if not args.skip_configure:
                command = [*prefix, '/usr/bin/python3', '-I', str(RUNTIME.with_name('configure.py')), '--configure']
                if args.reset_login:
                    command.append('--reset-login')
                run(*command)
            if not (STATE / 'private/.xmltv/tv_grab_zz_sdjson_sqlite.conf').is_file():
                raise ValueError('Grabber is not configured; rerun without --skip-configure')
        # A failed first publication leaves scheduling off (or restores previous state).
        run('systemctl', 'start', SERVICE)
        if args.mode == 'host':
            if active('nginx'):
                run('systemctl', 'reload', 'nginx')
            else:
                run('systemctl', 'start', 'nginx')
        run('systemctl', 'enable', '--now', TIMER)
    except BaseException:
        run('systemctl', 'disable', '--now', TIMER)
        restore(directory, manifest)
        if not had_link:
            LINK.unlink(missing_ok=True)
        run('systemctl', 'daemon-reload')
        if args.mode == 'host':
            run('nginx', '-t')
            if active('nginx'):
                run('systemctl', 'reload', 'nginx')
        if was_enabled:
            run('systemctl', 'enable', TIMER)
        if was_active:
            run('systemctl', 'start', TIMER)
        raise
    print(f'RooftopTV EPG {args.mode} setup complete. Timer: {TIMER}')
    print(f'Guide file: {STATE}/guide/sd.xml')
    if args.mode == 'host':
        print(f'Guide URL: http://<guide-host>:{args.port}/sd.xml (only allowed clients and loopback)')
    else:
        print('In RooftopTV Settings, set XMLTV guide file to the path above; save and allow the next poll.')
    print('No RooftopTV settings were changed or application services restarted.')


if __name__ == '__main__':
    try:
        main()
    except ValueError as exc:
        sys.exit(f'RooftopTV EPG setup: {exc}')
    except (OSError, subprocess.SubprocessError) as exc:
        # Do not echo commands/URLs or grabber configuration in the diagnostic.
        sys.exit(f'RooftopTV EPG setup failed ({type(exc).__name__}): inspect preceding checks and the EPG guide.')
