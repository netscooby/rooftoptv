"""Prepare a private development Docker installation without modifying the host."""
import argparse
import getpass
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys

from runtime import atomic_json, host, seed_config
from rootless_check import engine_is_rootless


def password_record(password):
    root = Path(__file__).resolve().parent
    source = root/'payload/server/admin_auth.py'
    if not source.exists():
        source = root.parent/'server/admin_auth.py'
    spec = importlib.util.spec_from_file_location('docker_setup_auth', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.password_record(password)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tuner', help='Tuner IP address or DNS name')
    parser.add_argument('--host', action='append', help='Approved server IP address or DNS name; repeat as needed')
    parser.add_argument('--port', type=int, default=8118)
    parser.add_argument('--bind', default='0.0.0.0', help='Interface address for the published web port')
    parser.add_argument('--unattended', action='store_true', help='Require explicit addresses; configure password later in Settings')
    parser.add_argument('--require-rootless', action='store_true', help='Reject a selected rootful Docker engine before writing setup files')
    arguments = parser.parse_args()
    root = Path(__file__).resolve().parent
    os.chdir(root)
    subprocess.run(['docker', 'compose', 'version'], check=True, stdout=subprocess.DEVNULL)
    engine = subprocess.run(['docker', 'info', '--format', '{{json .}}'], check=True, capture_output=True, text=True)
    rootless = engine_is_rootless(json.loads(engine.stdout))
    print('Selected Docker engine: '+('rootless' if rootless else 'rootful; the application container still runs non-root'))
    if arguments.require_rootless and (not rootless or (os.name == 'posix' and os.geteuid() == 0)):
        print('Rootless setup requires an ordinary deployment account and its rootless Docker context. No setup files were changed.', file=sys.stderr)
        return 1
    target = root/'secrets/bootstrap.json'
    if target.exists() or (root/'.env').exists():
        if not target.is_file() or not (root/'.env').is_file():
            raise ValueError('Partial setup exists. Restore the matching setup files before continuing.')
        seed_config(json.loads(target.read_text()))
        print('Existing setup retained. Saved application settings and passwords are preserved.')
    else:
        tuner = arguments.tuner
        aliases = arguments.host
        if arguments.unattended and (not tuner or not aliases):
            raise ValueError('Unattended setup requires --tuner and at least one --host.')
        if not tuner:
            tuner = input('HDHomeRun IP address or DNS name: ').strip()
        if not aliases:
            aliases = input('Server IP addresses or DNS names used by clients (comma separated): ').split(',')
        tuner = host(tuner)
        aliases = [host(value.strip()) for value in aliases]
        if not 1 <= arguments.port <= 65535:
            raise ValueError('Web port must be between 1 and 65535.')
        bind = str(ipaddress.ip_address(arguments.bind))
        record = None
        if not arguments.unattended:
            password = getpass.getpass('Optional Settings password (blank to configure later): ')
            if password:
                if password != getpass.getpass('Confirm Settings password: '):
                    raise ValueError('Passwords did not match; setup was not saved.')
                record = password_record(password)
        document = dict(tuner_host=tuner, allowed_hosts=aliases, admin_auth=record)
        seed_config(document)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        if target.parent.is_symlink() or target.is_symlink() or (root/'.env').is_symlink():
            raise ValueError('Setup paths must not be symbolic links.')
        if os.name == 'posix':
            os.chmod(target.parent, 0o700)
        # The mounted file must be readable by the container UID. Its private
        # host directory prevents other local users from reading its hash.
        atomic_json(target, document, mode=0o644)
        (root/'.env').write_text('WEB_PORT='+str(arguments.port)+'\nBIND_ADDRESS='+bind+'\n')
        if os.name == 'posix':
            os.chmod(root/'.env', 0o600)
        print('Setup saved. Initial Settings protection can also be configured in the web interface.')
    subprocess.run(['docker', 'compose', 'config', '--quiet'], check=True)
    print('Start: docker compose up -d --build --wait')
    print('Status: docker compose ps')
    print('Stop: docker compose stop (configuration and recordings are retained)')


if __name__ == '__main__':
    try:
        raise SystemExit(main() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        print('Setup failed. Check Docker access, supplied addresses, setup files and directory permissions.', file=sys.stderr)
        raise SystemExit(1)
