"""Optional configuration-page authentication; stdlib only, no plaintext storage."""
import base64
from collections import OrderedDict
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import stat
import threading
import time
import tempfile

ITERATIONS = 600_000
MAX_PASSWORD_BYTES = 1024
PROTECTED_PATHS = frozenset(('/config.html', '/api/config', '/api/restart',
                             '/api/recording-folder/check', '/api/recording-folder/prepare',
                             '/api/admin/password', '/api/commercials',
                             '/api/hdhr/lineup', '/api/hdhr/monitor', '/api/hdhr/scan', '/api/hdhr/stop',
                             '/api/hdhr/alignment/start', '/api/hdhr/alignment/ping', '/api/hdhr/alignment/stop'))


def password_record(password):
    password = password.encode('utf-8')
    if not password or len(password) > MAX_PASSWORD_BYTES:
        raise ValueError('Password must contain 1 to 1024 UTF-8 bytes.')
    salt = os.urandom(32)
    digest = hashlib.pbkdf2_hmac('sha256', password, salt, ITERATIONS)
    return dict(version=1, algorithm='pbkdf2_sha256', iterations=ITERATIONS,
                salt=base64.b64encode(salt).decode(), hash=base64.b64encode(digest).decode())


def load_record(path, owner_uid=None):
    owner_uid = getattr(os, 'geteuid', lambda: 0)() if owner_uid is None else owner_uid
    try:
        parent = Path(path).parent.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISDIR(parent.st_mode) or
            (os.name == 'posix' and (parent.st_uid not in (0, owner_uid) or parent.st_mode & 0o022))):
        raise ValueError('Authentication directory permissions are unsafe.')
    if os.path.islink(path):
        raise ValueError('Authentication file must not be a symbolic link.')
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('Authentication file must be regular.')
        if os.name == 'posix' and (info.st_uid != owner_uid or info.st_mode & 0o077):
            raise ValueError('Authentication file ownership or permissions are unsafe.')
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError('Authentication file too large.')
    record = json.loads(raw)
    if (not isinstance(record, dict) or set(record) != {'version', 'algorithm', 'iterations', 'salt', 'hash'}
            or type(record['version']) is not int or record['version'] != 1
            or record['algorithm'] != 'pbkdf2_sha256'
            or type(record['iterations']) is not int or record['iterations'] != ITERATIONS):
        raise ValueError('Unsupported authentication record.')
    salt = base64.b64decode(record['salt'], validate=True)
    digest = base64.b64decode(record['hash'], validate=True)
    if len(salt) != 32 or len(digest) != 32:
        raise ValueError('Invalid authentication record.')
    return salt, digest


class AdminAuth:
    def __init__(self, path, owner_uid=None):
        self.path, self.owner_uid = path, owner_uid
        self.lock = threading.Lock()
        self.workers = threading.BoundedSemaphore(2)
        self.key = os.urandom(32)
        self.successes = OrderedDict()
        self.attempts = OrderedDict()

    def enabled(self):
        return load_record(self.path, self.owner_uid) is not None

    def set_password(self, password):
        if not isinstance(password, str):
            raise ValueError('Enter a new password.')
        if not self.workers.acquire(blocking=False):
            raise OSError('Password service busy.')
        try:
            record = password_record(password)
        finally:
            self.workers.release()
        parent = Path(self.path).parent
        info = parent.lstat()
        owner = getattr(os, 'geteuid', lambda: 0)() if self.owner_uid is None else self.owner_uid
        if not stat.S_ISDIR(info.st_mode) or (os.name == 'posix' and (info.st_uid != owner or info.st_mode & 0o022)):
            raise OSError('Password directory permissions are unsafe.')
        fd, temporary = tempfile.mkstemp(prefix='.admin-auth-', dir=parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(record, stream)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            if os.name == 'posix':
                directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            with self.lock:
                self.successes.clear()
                self.attempts.clear()
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def check(self, authorization, peer):
        """200 permits; 401 challenges; 429 throttles; 503 fails closed."""
        try:
            record = load_record(self.path, self.owner_uid)
        except (OSError, ValueError, TypeError, KeyError):
            return 503
        if record is None:
            return 200
        if not authorization:
            return 401
        if len(authorization) > 4096:
            return 401
        now = time.monotonic()
        salt, expected = record
        # Never retain a plaintext password/header in the successful-login cache.
        cache_key = hmac.digest(self.key, salt + expected + authorization.encode('utf-8'), 'sha256')
        with self.lock:
            if self.successes.get(cache_key, 0) > now:
                return 200
            count, start = self.attempts.pop(peer, (0, now))
            if now - start >= 60:
                count, start = 0, now
            self.attempts[peer] = (count + 1, start)
            while len(self.attempts) > 256:
                self.attempts.popitem(last=False)
            if count >= 10:
                return 429
        try:
            scheme, encoded = authorization.split(' ', 1)
            if scheme.lower() != 'basic':
                return 401
            decoded = base64.b64decode(encoded, validate=True).decode('utf-8')
            username, password = decoded.split(':', 1)
            password = password.encode('utf-8')
            if username != 'admin' or not password or len(password) > MAX_PASSWORD_BYTES:
                return 401
        except (ValueError, UnicodeError):
            return 401
        if not self.workers.acquire(blocking=False):
            return 503
        try:
            actual = hashlib.pbkdf2_hmac('sha256', password, salt, ITERATIONS)
        finally:
            self.workers.release()
        if not hmac.compare_digest(actual, expected):
            return 401
        with self.lock:
            self.successes[cache_key] = now + 300
            self.successes.move_to_end(cache_key)
            while len(self.successes) > 256:
                self.successes.popitem(last=False)
            self.attempts.pop(peer, None)
        return 200


def prompt_password(output, existing, owner_uid=None):
    # Blank preserves an existing credential; unattended installs never call this.
    enabled = load_record(existing, owner_uid) is not None
    suffix = 'keep the existing password' if enabled else 'leave protection off'
    password = getpass.getpass('Optional admin password (blank to %s): ' % suffix)
    if not password:
        print('Admin password unchanged.' if enabled else 'Admin password protection left off.')
        return
    if password != getpass.getpass('Confirm admin password: '):
        raise ValueError('Passwords did not match; no password change saved.')
    record = password_record(password)
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        json.dump(record, stream)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    print('Admin password staged. Configuration-page username: admin')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--prompt', type=Path)
    mode.add_argument('--check', type=Path)
    parser.add_argument('--existing', type=Path)
    parser.add_argument('--owner-uid', type=int)
    args = parser.parse_args()
    try:
        if args.check:
            enabled = load_record(args.check) is not None
            print('Admin password protection: ' + ('on (username admin)' if enabled else 'off'))
        else:
            if args.existing is None:
                parser.error('--prompt requires --existing')
            prompt_password(args.prompt, args.existing, args.owner_uid)
    except (OSError, ValueError) as error:
        # No password/header/record values belong in installer logs.
        raise SystemExit('Admin password setup failed: ' + str(error))
