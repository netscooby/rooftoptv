#!/usr/bin/python3
"""Root-only, stdin JSON protocol. No imports from the application or its config.

Run ONLY through the installed sudo rule with Python isolated mode (-I).
Imports only the root-owned storage rules, never service-editable configuration.
Policy and this file must remain root-owned and unwritable by the service.
"""
import json
from pathlib import Path
import importlib.util
import os
import posixpath
import pwd
import stat
import subprocess
import sys

_storage_spec = importlib.util.spec_from_file_location('rooftoptv_storage_rules', Path(__file__).with_name('storage_rules.py'))
storage_rules = importlib.util.module_from_spec(_storage_spec)
_storage_spec.loader.exec_module(storage_rules)

POLICY = '/etc/rooftoptv/recording-folders.json'


def canonical(value):
    if (not isinstance(value, str) or not value.startswith('/') or len(value) > 300
            or any(ord(c) < 32 for c in value) or value != posixpath.normpath(value)
            or value.startswith('//') or value == '/'):
        raise ValueError('Use a normal absolute folder path without .. or trailing slashes.')
    return value


def inside(path, root):
    return posixpath.commonpath((path, root)) == root


def open_directory(path):
    """Walk from / with no symlinks; returned descriptor pins the destination."""
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.strip('/').split('/'):
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_policy():
    parent_fd = open_directory(os.path.dirname(POLICY))
    try:
        info = os.fstat(parent_fd)
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('The recording folder policy requires administrator setup.')
    finally:
        os.close(parent_fd)
    fd = os.open(POLICY, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as source:
        info = os.fstat(source.fileno())
        if info.st_uid != 0 or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode):
            raise ValueError('The recording folder policy requires administrator setup.')
        return json.load(source)


def select_policy(request, policy):
    path = canonical(request.get('recordings_dir'))
    if type(request.get('recordings_require_mount')) is not bool:
        raise ValueError('Choose whether a mounted drive is required.')
    # Independent of service-editable configuration and administrator allowlist.
    for root in ('/etc', '/opt', '/usr', '/bin', '/sbin', '/boot', '/dev', '/proc', '/sys', '/run', '/root', '/var/www', '/var/log', '/var/backups', '/var/spool', '/var/cache'):
        if inside(path, root) or inside(root, path):
            raise ValueError('This location requires administrator setup')
    forbidden = ['/var/lib/rooftoptv/hls', '/var/lib/rooftoptv/guide'] + policy.get('forbidden', [])
    problem = storage_rules.path_problem(path, policy)
    if problem:
        raise ValueError('This location requires administrator setup: ' + problem)
    if any(inside(path, root) or inside(root, path) for root in forbidden):
        raise ValueError('This location requires administrator setup')
    entries = [entry for entry in policy['locations'] if inside(path, canonical(entry['path']))]
    if not entries:
        raise ValueError('This location requires administrator setup')
    entry = max(entries, key=lambda item: len(item['path']))
    if entry['require_mount'] and (not request['recordings_require_mount'] or request.get('recordings_mount') != entry['mount']):
        raise ValueError('This approved location requires its configured mounted drive.')
    return path


def mounted(request, path, parent_fd):
    if not request['recordings_require_mount']:
        return
    mount = canonical(request.get('recordings_mount'))
    if mount == path or not inside(path, mount):
        raise ValueError('Choose a dedicated folder under the recording drive mount point.')
    mount_fd = open_directory(mount)
    try:
        current = os.stat(mount, follow_symlinks=False)
        pinned = os.fstat(mount_fd)
        active=os.path.ismount(mount)
        if not active:
            active=subprocess.run(['/usr/bin/findmnt','-rn','--mountpoint',mount,'--output','TARGET'],
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3).returncode==0
        if not active or (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino):
            raise ValueError('Recording drive is not mounted')
        if pinned.st_dev != os.fstat(parent_fd).st_dev:
            raise ValueError('The folder is on a different filesystem from the recording drive.')
    finally:
        os.close(mount_fd)


def prepare(request, policy):
    path = select_policy(request, policy)
    parent, name = os.path.split(path)
    account = pwd.getpwnam('rooftoptv')
    if account.pw_uid == 0:
        raise ValueError('The service account requires administrator setup.')
    # Only the selected folder may be created; never create/change its ancestors.
    parent_fd = open_directory(parent)
    folder_fd = None
    created = False
    try:
        mounted(request, path, parent_fd)
        try:
            os.mkdir(name, mode=0o755, dir_fd=parent_fd)
            created = True
        except FileExistsError:
            pass
        folder_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        mounted(request, path, folder_fd)
        if created:
            os.fchown(folder_fd, account.pw_uid, account.pw_gid)
            os.fchmod(folder_fd, 0o755)
        else:
            # Apply access only to this inode. Preserve ownership and existing ACL
            # mask (widening a shared mask could grant other users extra access).
            target = '/proc/self/fd/%d' % folder_fd
            acl = subprocess.run(['/usr/bin/getfacl', '-cp', '--', target], pass_fds=(folder_fd,),
                                 capture_output=True, text=True, check=True, timeout=5).stdout
            masks = [line.split(':')[2] for line in acl.splitlines() if line.startswith('mask::')]
            if masks and masks != ['rwx']:
                raise ValueError('This folder has a restricted ACL mask; administrator setup is required.')
            subprocess.run(['/usr/bin/setfacl', '-m', 'u:%d:rwx' % account.pw_uid, '--', target],
                           pass_fds=(folder_fd,), capture_output=True, check=True, timeout=5)
        # Drop all privilege permanently in a child, then probe the actual path.
        child = os.fork()
        if child == 0:
            try:
                os.initgroups('rooftoptv', account.pw_gid)
                os.setgid(account.pw_gid)
                os.setuid(account.pw_uid)
                probe_fd = open_directory(path)
                try:
                    a, b = os.fstat(probe_fd), os.fstat(folder_fd)
                    if (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino):
                        raise ValueError('Folder changed')
                    probe = '.rooftoptv-write-test-' + os.urandom(16).hex()
                    fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=probe_fd)
                    try:
                        os.write(fd, b'Rooftop TV storage check\n')
                    finally:
                        os.close(fd)
                        os.unlink(probe, dir_fd=probe_fd)
                finally:
                    os.close(probe_fd)
                os._exit(0)
            except BaseException:
                os._exit(1)
        _, status = os.waitpid(child, 0)
        if status:
            raise ValueError('Access could not be verified. A parent folder may require administrator setup.')
        mounted(request, path, folder_fd)
        current, pinned = os.stat(path, follow_symlinks=False), os.fstat(folder_fd)
        if (current.st_dev, current.st_ino) != (pinned.st_dev, pinned.st_ino):
            raise ValueError('The folder changed; check it again.')
        return {'ready': True, 'message': 'Folder created and access verified' if created else 'Folder access verified'}
    finally:
        if folder_fd is not None:
            os.close(folder_fd)
        os.close(parent_fd)


def main():
    try:
        if os.geteuid() != 0 or len(sys.argv) != 1:
            raise ValueError('This action requires administrator access.')
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096:
            raise ValueError('Folder request is too large.')
        request = json.loads(raw)
        if not isinstance(request, dict) or set(request) != {'recordings_dir', 'recordings_mount', 'recordings_require_mount'}:
            raise ValueError('Supply the folder, mount point and mount protection choice.')
        result = prepare(request, read_policy())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # No subprocess output or environment details cross the privilege boundary.
        result = {'ready': False, 'message': 'This location requires administrator setup'}
        error = sys.exc_info()[1]
        if isinstance(error, ValueError):
            result['message'] = str(error)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
