"""Initialize the XMLTV database and select one lineup for RooftopTV.

Use the installed grabber to create/upgrade its own schema and retrieve lineups;
do not automate its interactive account-management menu or duplicate its schema.
"""

import argparse
from contextlib import closing
import getpass
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

GRABBER = 'tv_grab_zz_sdjson_sqlite'


def grabber_lineups(config, offline=False):
    command = [GRABBER, '--quiet', '--config-file', str(config), '--list-lineups']
    if offline:
        command.append('--no-download')
    result = subprocess.run(command, capture_output=True, timeout=180)
    if result.returncode:
        # Upstream diagnostics can include account details; never echo captured output.
        action = 'initialize the local XMLTV database' if offline else 'read your account lineups'
        raise ValueError(f'Could not {action}. Check the grabber, connection and subscription; '
                         'use --reset-login if your saved login has changed.')
    root = ET.fromstring(result.stdout)
    if root.tag != 'xmltv-lineups':
        raise ValueError('Unsupported XMLTV lineup response; configuration was not replaced')
    lineups = []
    for item in root.findall('xmltv-lineup'):
        identifier = item.get('id', '')
        if not re.fullmatch(r'[A-Za-z0-9_.:-]+', identifier):
            raise ValueError('Unsupported lineup identifier; configuration was not replaced')
        # Keep upstream text from introducing terminal escape/control sequences.
        name = ''.join(c for c in item.findtext('display-name', '') if c.isprintable())
        lineups.append((identifier, name))
    return lineups


def saved_lineup(config):
    if config.is_file():
        for line in config.read_text(encoding='utf-8').splitlines():
            if line.startswith('lineup='):
                return line.split('=', 1)[1].strip()
    return None


def select_lineup(lineups, previous=None):
    if not lineups:
        raise ValueError('Your Schedules Direct account has no lineups. Add your local broadcast '
                         'lineup using advanced account management (see docs/EPG.md), then rerun setup.')
    print('\nChoose the lineup RooftopTV should use:')
    default = None
    for number, (identifier, description) in enumerate(lineups, 1):
        current = identifier == previous
        if current:
            default = number
        print(f'  {number}: {identifier} — {description}' + (' (current)' if current else ''))
    if default is None and len(lineups) == 1:
        default = 1
    while True:
        suffix = f' [{default}]' if default is not None else ''
        answer = input(f'Select one lineup (1–{len(lineups)}){suffix}: ').strip()
        if not answer and default is not None:
            return lineups[default - 1][0]
        if answer.isdecimal() and 1 <= int(answer) <= len(lineups):
            return lineups[int(answer) - 1][0]
        print('Enter one of the lineup numbers shown above.')


def configure(home, reset_login=False):
    directory = home / '.xmltv'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    database = directory / 'SchedulesDirect.DB'
    config = directory / f'{GRABBER}.conf'
    previous = saved_lineup(config)
    # --list-lineups validates that these keys exist, even in offline mode. The
    # placeholder is never selected or used for a program download. Offline
    # listing lets the grabber initialize/upgrade its schema without a login.
    with tempfile.NamedTemporaryFile(dir=directory, prefix='.rooftoptv-config.', delete=False) as stream:
        pending = Path(stream.name)
        stream.write(f'database={database}\nlineup=__rooftoptv_pending__\n'.encode('utf-8'))
    try:
        print('Preparing the local Schedules Direct database…', flush=True)
        grabber_lineups(pending, offline=True)
        database.chmod(0o600)
        with closing(sqlite3.connect(database)) as connection, connection:
            # This is the grabber's settings interface, not a private copy of its
            # schema. Fail if it has changed rather than creating our own tables.
            settings = dict(connection.execute(
                "SELECT tag, value FROM settings WHERE tag IN ('username', 'passwordhash')"))
            if reset_login or not settings.get('username') or not settings.get('passwordhash'):
                print('Enter your Schedules Direct login for unattended guide updates.')
                username = input('Schedules Direct username: ').strip()
                password = getpass.getpass('Schedules Direct password: ')
                if not username or not password:
                    raise ValueError('Username and password are required; configuration was not replaced')
                # Schedules Direct/XMLTV require this SHA-1 credential representation.
                # It is an account credential, not a general password-storage scheme.
                passwordhash = hashlib.sha1(password.encode('utf-8')).hexdigest()
                del password
                connection.executemany('REPLACE INTO settings (tag, value) VALUES (?, ?)',
                                       [('username', username), ('passwordhash', passwordhash)])
                connection.execute("DELETE FROM settings WHERE tag = 'token'")
        print('Reading the lineups already on your Schedules Direct account…', flush=True)
        selected = select_lineup(grabber_lineups(pending), previous)
        # Select one lineup, with sensible fixed defaults; no advanced XMLTV
        # metadata, quality or category questions in the end-user setup flow.
        pending.write_text(f'database={database}\nlineup={selected}\n3rdparty-metadata=enabled\n',
                           encoding='utf-8')
        pending.chmod(0o600)
        os.replace(pending, config)
        print(f'RooftopTV lineup selected: {selected}', flush=True)
    finally:
        pending.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--configure', action='store_true', help='Initialize database and choose one lineup')
    parser.add_argument('--reset-login', action='store_true', help='Replace the saved Schedules Direct login')
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error('Run configuration in an interactive terminal')
    os.umask(0o077)
    try:
        configure(Path.home(), args.reset_login)
    except (OSError, ValueError, sqlite3.Error, ET.ParseError, subprocess.SubprocessError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        parser.exit(1, f'RooftopTV guide configuration: {message}\n')
    except (EOFError, KeyboardInterrupt):
        parser.exit(1, 'RooftopTV guide configuration canceled; previous lineup selection retained.\n')


if __name__ == '__main__':
    main()
