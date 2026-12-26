"""Read-only eligibility checks for a rootless Docker deployment account."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

MINIMUM_SUBIDS = 65536


def parse_map(text):
    rows = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) != 3:
            raise ValueError('Invalid namespace mapping')
        start, parent, count = map(int, fields)
        if min(start, parent) < 0 or count <= 0:
            raise ValueError('Invalid namespace mapping')
        rows.append((start, parent, count))
    return rows


def usable_subids(text, account, account_uid, own_id, mappings):
    """Require a standard-sized, delegated range separate from the account ID.

    Entries in /etc/subuid or /etc/subgid are not sufficient inside LXC: the
    outer namespace must actually map those IDs into the guest as well.
    """
    for line in text.splitlines():
        fields = line.split(':')
        if len(fields) != 3 or fields[0] not in (account, str(account_uid)):
            continue
        try:
            start, count = map(int, fields[1:])
        except ValueError:
            continue
        if start < 0 or count < MINIMUM_SUBIDS or start <= own_id < start+count:
            continue
        if any(start >= inside and start+count <= inside+size for inside, parent, size in mappings):
            return True
    return False


def engine_is_rootless(info):
    options = info.get('SecurityOptions', []) if isinstance(info, dict) else []
    return isinstance(options, list) and any(isinstance(value, str) and
        value.split(',', 1)[0] in ('rootless', 'name=rootless') for value in options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--daemon', action='store_true', help='Also require the selected Docker engine to be rootless with cgroup v2/systemd')
    args = parser.parse_args()
    failures = 0

    def report(ok, label, remedy):
        nonlocal failures
        print(('PASS' if ok else 'FAIL')+' ['+label+']'+('' if ok else ' '+remedy))
        failures += not ok

    if os.name != 'posix' or not Path('/proc/self/uid_map').exists():
        report(False, 'platform', 'Run this check on the Linux Docker host as the deployment account.')
        return 1
    report(os.geteuid() != 0, 'account', 'Use an ordinary deployment account, without sudo.')
    import pwd
    account = pwd.getpwuid(os.geteuid())
    for program in ('docker', 'newuidmap', 'newgidmap', 'rootlesskit', 'dockerd-rootless-setuptool.sh'):
        report(shutil.which(program) is not None, program, 'Ask an administrator to install the standard Docker/rootless prerequisites.')
    for kind, own_id in [('uid', os.geteuid()), ('gid', os.getegid())]:
        try:
            usable = usable_subids(Path('/etc/sub'+kind).read_text(), account.pw_name,
                account.pw_uid, own_id, parse_map(Path('/proc/self/'+kind+'_map').read_text()))
        except (OSError, ValueError):
            usable = False
        report(usable, 'subordinate '+kind.upper()+' range',
            'A standard subordinate range must be allocated and mapped into this host/guest. In LXC, ask the hypervisor administrator; do not disable namespace protections.')
    for file in ('/proc/sys/user/max_user_namespaces', '/proc/sys/kernel/unprivileged_userns_clone'):
        if Path(file).exists():
            try:
                enabled = int(Path(file).read_text()) > 0
            except (OSError, ValueError):
                enabled = False
            report(enabled, 'user namespace support', 'Ask the host administrator to review supported rootless Docker prerequisites.')
    if args.daemon:
        try:
            result = subprocess.run(['docker', 'info', '--format', '{{json .}}'], check=True,
                capture_output=True, text=True, timeout=15)
            info = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            info = {}
        report(engine_is_rootless(info), 'selected Docker engine',
            'Select the deployment account\'s rootless Docker context. The system-wide engine is not a rootless substitute.')
        report(info.get('CgroupVersion') == '2' and info.get('CgroupDriver') == 'systemd',
            'resource-limit support', 'Rootless resource limits require cgroup v2 and the host user service. Verify CPU and memory enforcement before relying on limits.')
    print('Rootless prerequisites satisfied; installation/runtime acceptance is still required.' if not failures else
          'Rootless prerequisites are incomplete. No account, service, mapping or security setting was changed.')
    return 1 if failures else 0


if __name__ == '__main__':
    raise SystemExit(main())
