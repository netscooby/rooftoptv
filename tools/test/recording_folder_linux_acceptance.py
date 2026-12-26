"""Explicit root-only Linux helper acceptance, confined to a temporary tree.

Run inside a private mount namespace:
  unshare --mount --propagation private python3 tools/test/recording_folder_linux_acceptance.py --run-isolated-test
Optional --acl-bin points to extracted acl package binaries; nothing is installed.
No application services, installed policy/config, accounts or real drives change.
"""
import argparse
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-test', action='store_true', required=True)
    parser.add_argument('--acl-bin', type=Path, default=Path('/usr/bin'))
    args = parser.parse_args()
    assert os.geteuid() == 0 and os.name == 'posix'
    # Refuse to mount even test filesystems in the caller's namespace.
    assert os.readlink('/proc/self/ns/mnt') != os.readlink('/proc/1/ns/mnt'), 'Use unshare --mount --propagation private'
    root = Path(__file__).resolve().parents[2]
    account = pwd.getpwnam('rooftoptv')
    with tempfile.TemporaryDirectory(prefix='rooftoptv-folder-acceptance-', dir='/var/tmp') as directory:
        scratch = Path(directory)
        scratch.chmod(0o755)
        policy_file = scratch / 'policy.json'
        script = scratch / 'helper.py'
        source = (root / 'server/prepare-recording-folder.py').read_text()
        source = source.replace("POLICY = '/etc/rooftoptv/recording-folders.json'", 'POLICY = ' + repr(str(policy_file)))
        for name in ('getfacl', 'setfacl'):
            binary = args.acl_bin / name
            assert binary.is_file(), str(binary) + ' is required'
            source = source.replace('/usr/bin/' + name, str(binary))
        script.write_text(source)
        allowed = scratch / 'approved'
        allowed.mkdir()
        policy = {'locations': [{'path': str(allowed), 'require_mount': False, 'mount': ''}], 'forbidden': []}
        policy_file.write_text(json.dumps(policy))
        def call(path, mount='', protected=False, ready=None):
            body = dict(recordings_dir=str(path), recordings_mount=str(mount), recordings_require_mount=protected)
            result = subprocess.run([sys.executable, '-I', str(script)], input=json.dumps(body), capture_output=True, text=True, timeout=20)
            assert result.returncode == 0, result.stderr
            value = json.loads(result.stdout)
            if ready is not None:
                assert value['ready'] is ready, value
            return value
        def probe(path):
            code = 'import pathlib,sys;p=pathlib.Path(sys.argv[1])/"probe";p.write_text("test");p.unlink()'
            subprocess.run(['runuser', '-u', 'rooftoptv', '--', sys.executable, '-c', code, str(path)], check=True, capture_output=True)
        created = allowed / 'new'
        assert call(created, ready=True)['message'] == 'Folder created and access verified'
        assert created.stat().st_uid == account.pw_uid
        probe(created)
        assert not list(created.iterdir())
        existing = allowed / 'existing'
        existing.mkdir(mode=0o700)
        marker = existing / 'retain.txt'
        marker.write_text('existing data')
        before = marker.stat()
        call(existing, ready=True)
        assert existing.stat().st_uid == 0
        probe(existing)
        assert marker.read_text() == 'existing data'
        assert (marker.stat().st_uid, marker.stat().st_mode) == (before.st_uid, before.st_mode)
        acl = subprocess.check_output([str(args.acl_bin / 'getfacl'), '-cpn', str(existing)], text=True)
        assert 'user:%d:rwx' % account.pw_uid in acl
        restricted = allowed / 'restricted'
        restricted.mkdir(mode=0o700)
        subprocess.run([str(args.acl_bin / 'setfacl'), '-m', 'u:%d:rwx,m::r-x' % account.pw_uid, str(restricted)], check=True)
        before_acl = subprocess.check_output([str(args.acl_bin / 'getfacl'), '-cpn', str(restricted)])
        call(restricted, ready=False)
        assert before_acl == subprocess.check_output([str(args.acl_bin / 'getfacl'), '-cpn', str(restricted)])
        outside = scratch / 'outside'
        outside.mkdir()
        (allowed / 'link').symlink_to(outside, target_is_directory=True)
        call(allowed / 'link' / 'child', ready=False)
        assert not list(outside.iterdir())
        call(outside / 'child', ready=False)
        call(allowed / 'missing-parent' / 'child', ready=False)
        assert not (allowed / 'missing-parent').exists()
        policy_file.chmod(0o666)
        call(allowed / 'unsafe-policy', ready=False)
        assert not (allowed / 'unsafe-policy').exists()
        policy_file.chmod(0o644)
        drive = scratch / 'drive'
        drive.mkdir()
        policy_file.write_text(json.dumps({'locations': [{'path': str(drive / 'app'), 'require_mount': True, 'mount': str(drive)}]}))
        call(drive / 'app', drive, True, ready=False)
        assert not list(drive.iterdir())
        subprocess.run(['mount', '-t', 'tmpfs', '-o', 'size=8m', 'tmpfs', str(drive)], check=True)
        try:
            call(drive / 'app', drive, True, ready=True)
            probe(drive / 'app')
            call(drive / 'app' / 'bypass', protected=False, ready=False)
            nested = drive / 'app' / 'nested'
            nested.mkdir()
            subprocess.run(['mount', '-t', 'tmpfs', '-o', 'size=4m', 'tmpfs', str(nested)], check=True)
            try:
                call(nested / 'child', drive, True, ready=False)
                assert not list(nested.iterdir())
            finally:
                subprocess.run(['umount', str(nested)], check=True)
        finally:
            subprocess.run(['umount', '-l', str(drive)], check=True)
        call(drive / 'app', drive, True, ready=False)
        assert not list(drive.iterdir()), 'No fallback writes to system disk'
        print('PASS Linux helper: service-account create/write/remove, existing ownership + ACL, unchanged data, restricted mask, allowlist, symlinks, missing parent, unsafe policy, mounted tmpfs, nested filesystem, mount loss, no fallback')


if __name__ == '__main__':
    main()
