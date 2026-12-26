"""Offline EPG publication, freshness, installer recovery and package fixtures.

No accounts, packages, real services, subscriptions or network requests are used.
"""

import contextlib
import datetime as dt
import email.utils
import importlib.util
import http.server
import io
import json
import os
import shutil
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / 'tools/test/.work/epg-tools'


def temporary_directory():
    WORK.mkdir(parents=True, exist_ok=True)
    if not WORK.resolve().is_relative_to(ROOT):
        raise ValueError('Fixture directory must remain in the workspace')
    return tempfile.TemporaryDirectory(dir=WORK)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


epg = load('rooftoptv_epg_runtime', ROOT / 'tools/epg/epg.py')
configuration = load('rooftoptv_epg_configure', ROOT / 'tools/epg/configure.py')
with patch.dict(sys.modules, {'epg': epg}):
    setup = load('rooftoptv_epg_setup', ROOT / 'tools/epg/setup_epg.py')


def xml(now=None):
    now = dt.datetime.now(dt.timezone.utc) if now is None else now
    start = (now - dt.timedelta(hours=1)).strftime('%Y%m%d%H%M%S %z')
    stop = (now + dt.timedelta(days=7)).strftime('%Y%m%d%H%M%S %z')
    return (f'<tv><channel id="station"><display-name>7.1</display-name></channel>'
            f'<programme channel="station" start="{start}" stop="{stop}">'
            '<title>Fixture</title></programme></tv>').encode()


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary_directory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        (self.state / 'guide').mkdir()
        self.output = self.state / 'guide/sd.xml'
        self.output.write_bytes(b'last good guide')
        self.stamp = int(dt.datetime.now(dt.timezone.utc).timestamp()) - 3600
        os.utime(self.output, (self.stamp, self.stamp))

    def request(self, body=None, header=None, fail=False):
        def run(command, **kwargs):
            self.command = command
            if fail:
                raise subprocess.CalledProcessError(1, command)
            Path(command[command.index('--output') + 1]).write_bytes(xml() if body is None else body)
            if '--dump-header' in command:
                value = header if header is not None else (
                    'HTTP/1.1 200 OK\r\nLast-Modified: '
                    + email.utils.formatdate(self.stamp, usegmt=True) + '\r\n\r\n')
                Path(command[command.index('--dump-header') + 1]).write_bytes(value.encode('iso-8859-1'))
        return run

    def update(self, config, **kwargs):
        with patch.object(epg.subprocess, 'run', side_effect=self.request(**kwargs)), \
                contextlib.redirect_stdout(io.StringIO()):
            epg.update(config, self.state)

    def assert_retained(self):
        self.assertEqual(self.output.read_bytes(), b'last good guide')
        self.assertEqual(int(self.output.stat().st_mtime), self.stamp)
        self.assertEqual(list((self.state / 'guide').iterdir()), [self.output])

    def test_local_and_host_generate_fourteen_days(self):
        for mode in ('local', 'host'):
            with self.subTest(mode=mode):
                self.update({'mode': mode})
                self.assertIn('--days', self.command)
                self.assertEqual(self.command[self.command.index('--days') + 1], '14')
                self.assertEqual(epg.validate_guide(self.output), (1, 1))
                self.assertGreater(self.output.stat().st_mtime, self.stamp)

    def test_repeated_pull_preserves_upstream_age(self):
        for unused in range(2):
            self.update({'mode': 'pull', 'url': 'https://guide.example/sd.xml'})
            self.assertEqual(int(self.output.stat().st_mtime), self.stamp)
            self.assertNotIn('--location', self.command)
            self.assertNotIn('--insecure', self.command)
            self.assertIn('--max-filesize', self.command)

    def test_bad_or_obsolete_xml_preserves_last_good_file(self):
        samples = [b'', b'<tv><programme', b'<html/>', b'<tv/>',
                   xml(dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc)),
                   xml().replace(b'channel="station"', b'channel="undefined"'),
                   xml().replace(b'</tv>', b'</tv>trailing invalid XML')]
        for sample in samples:
            with self.subTest(sample=sample[:25]), self.assertRaises((ValueError, epg.ET.ParseError)):
                self.update({'mode': 'local'}, body=sample)
            self.assert_retained()

    def test_failed_transfer_or_grab_preserves_last_good(self):
        for mode in ('local', 'pull'):
            with self.subTest(mode=mode), self.assertRaises(subprocess.CalledProcessError):
                self.update({'mode': mode, 'url': 'http://guide.example/sd.xml'}, fail=True)
            self.assert_retained()

    def test_invalid_timestamp_and_redirect_preserve_last_good(self):
        for header in ('HTTP/1.1 200 OK\n\n',
                       'HTTP/1.1 200 OK\nLast-Modified: bad\n\n',
                       'HTTP/1.1 302 Found\nLast-Modified: ' + email.utils.formatdate(self.stamp, usegmt=True) + '\n\n',
                       'HTTP/1.1 200 OK\nLast-Modified: ' + email.utils.formatdate(self.stamp - 73 * 3600, usegmt=True) + '\n\n',
                       'HTTP/1.1 200 OK\nLast-Modified: ' + email.utils.formatdate(self.stamp + 7200, usegmt=True) + '\n\n'):
            with self.subTest(header=header), self.assertRaises(ValueError):
                self.update({'mode': 'pull', 'url': 'http://guide.example/sd.xml'}, header=header)
            self.assert_retained()

    def test_final_http_response_determines_timestamp(self):
        header = ('HTTP/1.1 100 Continue\r\n\r\nHTTP/2 200\r\nLast-Modified: '
                  + email.utils.formatdate(self.stamp, usegmt=True) + '\r\n\r\n')
        self.assertEqual(epg.publication_time(header), self.stamp)

    def test_empty_headers_and_unknown_mode_are_rejected(self):
        with self.assertRaises(ValueError):
            epg.publication_time('')
        with self.assertRaises(ValueError):
            epg.update({'mode': 'typo'}, self.state)
        self.assert_retained()

    def test_size_limit_and_reversed_interval(self):
        self.output.write_bytes(xml())
        with patch.object(epg, 'MAX_BYTES', 1), self.assertRaises(ValueError):
            epg.validate_guide(self.output)
        value = xml().decode()
        start = value.split('start="')[1].split('"')[0]
        stop = value.split('stop="')[1].split('"')[0]
        self.output.write_text(value.replace(f'stop="{stop}"', f'stop="{start}"'))
        with self.assertRaises(ValueError):
            epg.validate_guide(self.output)

    def test_rename_failure_preserves_last_good_and_cleans_temporary_files(self):
        with patch.object(epg.os, 'replace', side_effect=OSError('fixture')):
            with self.assertRaises(OSError):
                self.update({'mode': 'local'})
        self.assert_retained()


class ConfigurationTests(unittest.TestCase):
    @contextlib.contextmanager
    def fixture(self, ready=False, response=None, answers=None, fail=False):
        with temporary_directory() as temp, contextlib.ExitStack() as stack:
            home = Path(temp)
            directory = home / '.xmltv'
            directory.mkdir()
            database = directory / 'SchedulesDirect.DB'
            config = directory / 'tv_grab_zz_sdjson_sqlite.conf'
            calls = []
            def initialize():
                with contextlib.closing(sqlite3.connect(database)) as connection, connection:
                    connection.execute('CREATE TABLE IF NOT EXISTS settings (tag TEXT PRIMARY KEY, value TEXT)')
                    if ready:
                        connection.executemany('REPLACE INTO settings VALUES (?, ?)',
                                               [('username', 'fixture-user'), ('passwordhash', 'synthetic-hash'),
                                                ('token', 'synthetic-token')])
            if ready:
                initialize()
                config.write_text(f'database={database}\nlineup=USA-OTA-00000\n')
            def grabber(command, **kwargs):
                calls.append(command)
                self.assertNotIn('--manage-lineups', command)
                self.assertNotIn('--configure', command)
                if '--no-download' in command:
                    initialize()
                    output = b'<xmltv-lineups/>'
                else:
                    if fail:
                        return SimpleNamespace(returncode=1, stdout=b'', stderr=b'private account detail')
                    output = response if response is not None else (
                        b'<xmltv-lineups><xmltv-lineup id="USA-OTA-00000">'
                        b'<display-name>Fixture broadcast lineup</display-name></xmltv-lineup></xmltv-lineups>')
                return SimpleNamespace(returncode=0, stdout=output, stderr=b'')
            stack.enter_context(patch.object(configuration.subprocess, 'run', side_effect=grabber))
            username = stack.enter_context(patch('builtins.input', side_effect=answers or ([''] if ready else ['fixture-user', ''])))
            password = stack.enter_context(patch.object(configuration.getpass, 'getpass', return_value='synthetic-password'))
            output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            yield SimpleNamespace(home=home, database=database, config=config, calls=calls,
                                  username=username, password=password, output=output)

    def test_empty_database_initializes_before_login_and_single_lineup_selection(self):
        with self.fixture() as fixture:
            configuration.configure(fixture.home)
            self.assertIn('--no-download', fixture.calls[0])
            self.assertNotIn('--no-download', fixture.calls[1])
            self.assertEqual(fixture.password.call_count, 1)
            with contextlib.closing(sqlite3.connect(fixture.database)) as connection:
                settings = dict(connection.execute('SELECT tag, value FROM settings'))
            self.assertEqual(settings['username'], 'fixture-user')
            self.assertEqual(settings['passwordhash'], configuration.hashlib.sha1(b'synthetic-password').hexdigest())
            text = fixture.config.read_text()
            self.assertIn('lineup=USA-OTA-00000\n', text)
            self.assertNotIn('synthetic-password', text)
            self.assertNotIn('synthetic-password', str(fixture.calls))
            self.assertNotIn('synthetic-password', fixture.output.getvalue())
            self.assertNotIn('lineup management', fixture.output.getvalue())
            self.assertFalse(list(fixture.config.parent.glob('.rooftoptv-config.*')))

    def test_initialized_database_reuses_login_and_only_asks_for_lineup(self):
        with self.fixture(ready=True) as fixture:
            configuration.configure(fixture.home)
            fixture.password.assert_not_called()
            self.assertEqual(fixture.username.call_count, 1)
            self.assertIn('(current)', fixture.output.getvalue())
            with contextlib.closing(sqlite3.connect(fixture.database)) as connection:
                self.assertEqual(connection.execute("SELECT value FROM settings WHERE tag='passwordhash'").fetchone()[0],
                                 'synthetic-hash')

    def test_reset_login_updates_private_settings_and_clears_old_token(self):
        with self.fixture(ready=True, answers=['replacement-user', '']) as fixture:
            configuration.configure(fixture.home, reset_login=True)
            fixture.password.assert_called_once()
            with contextlib.closing(sqlite3.connect(fixture.database)) as connection:
                settings = dict(connection.execute('SELECT tag, value FROM settings'))
            self.assertEqual(settings['username'], 'replacement-user')
            self.assertNotIn('token', settings)

    def test_multiple_lineups_selects_exactly_one_and_rejects_invalid_answers(self):
        lineups = [('USA-OTA-00000', 'One'), ('USA-OTA-00001', 'Two')]
        with patch('builtins.input', side_effect=['0', '3', '1,2', '2']), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(configuration.select_lineup(lineups), 'USA-OTA-00001')

    def test_empty_account_keeps_existing_configuration(self):
        with self.fixture(ready=True, response=b'<xmltv-lineups/>') as fixture:
            before = fixture.config.read_bytes()
            with self.assertRaisesRegex(ValueError, 'account has no lineups'):
                configuration.configure(fixture.home)
            self.assertEqual(fixture.config.read_bytes(), before)
            fixture.username.assert_not_called()

    def test_account_failure_keeps_config_and_hides_captured_diagnostics(self):
        with self.fixture(ready=True, fail=True) as fixture:
            before = fixture.config.read_bytes()
            with self.assertRaises(ValueError) as error:
                configuration.configure(fixture.home)
            self.assertEqual(fixture.config.read_bytes(), before)
            self.assertNotIn('private account detail', str(error.exception))
            self.assertNotIn('private account detail', fixture.output.getvalue())

    def test_cancelled_selection_keeps_previous_config(self):
        with self.fixture(ready=True, answers=[EOFError()]) as fixture:
            before = fixture.config.read_bytes()
            with self.assertRaises(EOFError):
                configuration.configure(fixture.home)
            self.assertEqual(fixture.config.read_bytes(), before)
            self.assertFalse(list(fixture.config.parent.glob('.rooftoptv-config.*')))

    def test_bad_lineup_id_cannot_inject_configuration(self):
        response = (b'<xmltv-lineups><xmltv-lineup id="bad&#10;database=other">'
                    b'<display-name>Fixture</display-name></xmltv-lineup></xmltv-lineups>')
        with self.fixture(ready=True, response=response) as fixture:
            before = fixture.config.read_bytes()
            with self.assertRaisesRegex(ValueError, 'Unsupported lineup identifier'):
                configuration.configure(fixture.home)
            self.assertEqual(fixture.config.read_bytes(), before)


class SetupTests(unittest.TestCase):
    def test_activating_oneshot_is_considered_running(self):
        for state in ('active', 'activating', 'deactivating', 'reloading'):
            with patch.object(setup.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=state)):
                self.assertTrue(setup.active(setup.SERVICE))
        with patch.object(setup.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='inactive')):
            self.assertFalse(setup.active(setup.SERVICE))

    def test_managed_symlink_and_writable_paths_are_refused(self):
        fake = SimpleNamespace(parents=[], is_symlink=lambda: True)
        with self.assertRaisesRegex(ValueError, 'symbolic-link'):
            setup.safe_path(fake)
        fake = SimpleNamespace(parents=[], is_symlink=lambda: False, exists=lambda: True,
                               stat=lambda: SimpleNamespace(st_uid=0, st_mode=0o777))
        with self.assertRaisesRegex(ValueError, 'writable'):
            setup.safe_path(fake)
        fake.stat = lambda: SimpleNamespace(st_uid=1000, st_mode=0o755)
        with self.assertRaisesRegex(ValueError, 'root-owned'):
            setup.safe_path(fake)

    def test_default_is_local_and_no_http_site(self):
        args = setup.arguments([])
        self.assertEqual(args.mode, 'local')
        files = setup.contents(args)
        self.assertNotIn(setup.SITE, files)
        self.assertIn('User=rooftoptv-epg', files[setup.UNITS / setup.SERVICE])
        self.assertIn('02:15:00', files[setup.UNITS / setup.TIMER])
        self.assertNotIn('/var/lib/rooftoptv/guide', '\n'.join(files.values()))

    def test_host_exact_location_and_default_deny_both_ip_families(self):
        args = setup.arguments(['--mode', 'host', '--allow', '192.0.2.7', '--allow', '2001:db8::/64'])
        site = setup.contents(args)[setup.SITE]
        self.assertIn('location = /sd.xml', site)
        self.assertIn('allow 192.0.2.7/32;', site)
        self.assertIn('allow 2001:db8::/64;', site)
        self.assertIn('allow ::1;', site)
        self.assertIn('deny all;', site)
        self.assertNotIn('gzip_static', site)

    def test_pull_has_hourly_schedule_and_no_url_in_unit(self):
        args = setup.arguments(['--mode', 'pull', '--url', 'https://guide.example/sd.xml'])
        files = setup.contents(args)
        self.assertIn('*:45:00', files[setup.UNITS / setup.TIMER])
        self.assertNotIn('guide.example', files[setup.UNITS / setup.SERVICE])
        self.assertIn('guide.example', files[setup.CONFIG])

    def test_bad_arguments_fail_before_work(self):
        cases = [['--port', '0'], ['--port', '65536'], ['--mode', 'pull'],
                 ['--url', 'http://guide.example/sd.xml'], ['--allow', '192.0.2.1'],
                 ['--mode', 'host', '--allow', '0.0.0.0/0'],
                 ['--mode', 'host', '--allow', '::/0'],
                 ['--mode', 'host', '--allow', 'x; include /tmp/evil;'],
                 ['--configure', '--skip-configure'], ['--reset-login', '--skip-configure'],
                 ['--mode', 'pull', '--url', 'http://guide.example/sd.xml', '--configure']]
        for args in cases:
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                setup.arguments(args)

    def test_unsafe_urls(self):
        for value in ('file:///etc/passwd', 'http://user:secret@host/sd.xml',
                      'http://host/sd.xml?token=secret', 'http://host/#fragment',
                      'http://host:99999/a', 'http://host/a\nHeader: x', '//host/a'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                epg.validate_url(value)

    @contextlib.contextmanager
    def installation(self, fail=None):
        with temporary_directory() as temp, contextlib.ExitStack() as stack:
            root = Path(temp)
            values = {'STATE': root / 'state', 'CONFIG': root / 'etc/config.json',
                      'RUNTIME': root / 'opt/epg.py', 'UNITS': root / 'units',
                      'SITE': root / 'nginx/available/site', 'LINK': root / 'nginx/enabled/site',
                      'BACKUPS': root / 'backups'}
            for key, value in values.items():
                stack.enter_context(patch.object(setup, key, value))
            (root / 'nginx/enabled').mkdir(parents=True)
            calls, active, enabled = [], set(), set()
            account = SimpleNamespace(pw_dir=str(setup.STATE / 'private'), pw_uid=123,
                                      pw_shell='/usr/sbin/nologin')
            stack.enter_context(patch.dict(sys.modules, {'pwd': SimpleNamespace(getpwnam=lambda name: account)}))
            stack.enter_context(patch.object(setup, 'safe_path'))
            stack.enter_context(patch.object(setup, 'check_state_dirs'))
            stack.enter_context(patch.object(setup.shutil, 'which', return_value='/fixture/bin/tool'))
            stack.enter_context(patch.object(setup.sys.stdin, 'isatty', return_value=True))
            stack.enter_context(patch.object(setup, 'active', side_effect=lambda unit: unit in active))
            stack.enter_context(patch.object(setup, 'enabled', side_effect=lambda unit: unit in enabled))

            def run(*args, **kwargs):
                calls.append(args)
                if fail and fail(args):
                    raise subprocess.CalledProcessError(1, args)
                if args[0] == 'install':
                    Path(args[-1]).mkdir(parents=True, exist_ok=True)
                if '--configure' in args:
                    path = setup.STATE / 'private/.xmltv/tv_grab_zz_sdjson_sqlite.conf'
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text('synthetic configuration')
                if args == ('systemctl', 'start', setup.SERVICE):
                    (setup.STATE / 'guide/sd.xml').write_bytes(xml())
                if args == ('systemctl', 'enable', '--now', setup.TIMER):
                    enabled.add(setup.TIMER)
                    active.add(setup.TIMER)
                if args == ('systemctl', 'disable', '--now', setup.TIMER):
                    enabled.discard(setup.TIMER)
                    active.discard(setup.TIMER)
            stack.enter_context(patch.object(setup, 'run', side_effect=run))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            yield SimpleNamespace(root=root, calls=calls, active=active, enabled=enabled)

    def test_fresh_local_flow_only_enables_after_first_publication(self):
        with self.installation() as fixture:
            setup.perform_setup(setup.arguments([]))
            calls = fixture.calls
            self.assertLess(calls.index(('systemctl', 'start', setup.SERVICE)),
                            calls.index(('systemctl', 'enable', '--now', setup.TIMER)))
            self.assertIn(setup.TIMER, fixture.enabled)
            self.assertNotIn(('systemctl', 'stop', setup.TIMER), calls)
            self.assertTrue(setup.CONFIG.exists())
            self.assertFalse(any('nginx' in call or 'rooftoptv.service' in call for call in calls))
            self.assertFalse(any('--manage-lineups' in call for call in calls))
            self.assertTrue(any(str(setup.RUNTIME.with_name('configure.py')) in call for call in calls))

    def test_pull_flow_never_configures_grabber(self):
        with self.installation() as fixture:
            setup.perform_setup(setup.arguments(['--mode', 'pull', '--url', 'http://guide.example/sd.xml']))
            self.assertFalse(any('tv_grab_zz_sdjson_sqlite' in call for call in fixture.calls))
            self.assertIn(('apt-get', 'install', '-y', 'python3', 'curl'), fixture.calls)

    def test_explicit_configuration_and_reset_login_use_simplified_helper(self):
        with self.installation() as fixture:
            setup.perform_setup(setup.arguments(['--configure', '--reset-login']))
            commands = [call for call in fixture.calls if '--configure' in call]
            self.assertEqual(len(commands), 1)
            self.assertIn(str(setup.RUNTIME.with_name('configure.py')), commands[0])
            self.assertIn('--reset-login', commands[0])
            self.assertNotIn('--manage-lineups', commands[0])

    def test_first_grab_failure_restores_files_and_leaves_timer_disabled(self):
        with self.installation(fail=lambda args: args == ('systemctl', 'start', setup.SERVICE)) as fixture:
            with self.assertRaises(subprocess.CalledProcessError):
                setup.perform_setup(setup.arguments([]))
            self.assertFalse(setup.CONFIG.exists())
            self.assertFalse(setup.RUNTIME.exists())
            self.assertNotIn(setup.TIMER, fixture.enabled)
            self.assertTrue((setup.STATE / 'private/.xmltv').exists())

    def test_failed_rerun_restores_prior_files_and_timer_state(self):
        with self.installation() as fixture:
            setup.perform_setup(setup.arguments([]))
            original = setup.CONFIG.read_bytes()
            real_run = setup.run.side_effect
            failed = False
            def run(*args, **kwargs):
                nonlocal failed
                if args == ('systemctl', 'start', setup.SERVICE) and not failed:
                    failed = True
                    raise subprocess.CalledProcessError(1, args)
                real_run(*args, **kwargs)
            with patch.object(setup, 'run', side_effect=run), self.assertRaises(subprocess.CalledProcessError):
                setup.perform_setup(setup.arguments(['--skip-configure']))
            self.assertEqual(setup.CONFIG.read_bytes(), original)
            self.assertIn(('systemctl', 'enable', setup.TIMER), fixture.calls)
            self.assertIn(('systemctl', 'start', setup.TIMER), fixture.calls)

    def test_competing_writer_refused_without_mutations(self):
        with self.installation() as fixture:
            fixture.enabled.add('rooftoptv-guide-pull.timer')
            with self.assertRaisesRegex(ValueError, 'Existing guide writer'):
                setup.perform_setup(setup.arguments([]))
            self.assertEqual(fixture.calls, [])

    def test_original_host_timer_is_refused(self):
        with self.installation() as fixture:
            fixture.enabled.add('epg-grab.timer')
            with self.assertRaisesRegex(ValueError, 'Existing guide writer'):
                setup.perform_setup(setup.arguments([]))
            self.assertEqual(fixture.calls, [])

    def test_mode_change_refused_without_mutations(self):
        with self.installation() as fixture:
            setup.CONFIG.parent.mkdir(parents=True)
            setup.CONFIG.write_text('{"mode":"host"}')
            with self.assertRaisesRegex(ValueError, 'Mode change'):
                setup.perform_setup(setup.arguments([]))
            self.assertEqual(fixture.calls, [])

    def test_old_running_oneshot_is_refused(self):
        with self.installation() as fixture:
            fixture.active.add('rooftoptv-guide-pull.service')
            with self.assertRaisesRegex(ValueError, 'Existing guide writer'):
                setup.perform_setup(setup.arguments([]))
            self.assertEqual(fixture.calls, [])

    def test_host_checks_nginx_before_publishing_and_activating(self):
        with self.installation() as fixture, patch.object(setup.socket, 'socket'), \
                patch.object(Path, 'symlink_to', autospec=True,
                             side_effect=lambda path, target: path.write_text(str(target))):
            setup.perform_setup(setup.arguments(['--mode', 'host', '--allow', '192.0.2.7']))
            calls = fixture.calls
            self.assertLess(calls.index(('nginx', '-t')), calls.index(('systemctl', 'start', setup.SERVICE)))
            self.assertLess(calls.index(('systemctl', 'start', setup.SERVICE)),
                            calls.index(('systemctl', 'start', 'nginx')))
            self.assertTrue(setup.SITE.exists())
            self.assertIn(setup.TIMER, fixture.enabled)

    def test_host_nginx_failure_restores_files_and_link(self):
        failed = False
        def fail(args):
            nonlocal failed
            if args == ('nginx', '-t') and not failed:
                failed = True
                return True
            return False
        with self.installation(fail=fail) as fixture, patch.object(setup.socket, 'socket'), \
                patch.object(Path, 'symlink_to', autospec=True,
                             side_effect=lambda path, target: path.write_text(str(target))):
            with self.assertRaises(subprocess.CalledProcessError):
                setup.perform_setup(setup.arguments(['--mode', 'host']))
            self.assertFalse(setup.SITE.exists())
            self.assertFalse(setup.LINK.exists())
            self.assertNotIn(setup.TIMER, fixture.enabled)
            self.assertNotIn(('systemctl', 'start', setup.SERVICE), fixture.calls)

    def test_active_job_refused_without_mutations(self):
        with self.installation() as fixture:
            fixture.active.add(setup.SERVICE)
            with self.assertRaisesRegex(ValueError, 'running'):
                setup.perform_setup(setup.arguments([]))
            self.assertEqual(fixture.calls, [])

    def test_update_starting_during_setup_is_refused_before_file_replacement(self):
        with self.installation() as fixture:
            checks = 0
            def active(unit):
                nonlocal checks
                if unit == setup.SERVICE:
                    checks += 1
                    return checks == 2
                return False
            with patch.object(setup, 'active', side_effect=active), self.assertRaisesRegex(ValueError, 'started during'):
                setup.perform_setup(setup.arguments([]))
            self.assertFalse(setup.CONFIG.exists())
            self.assertNotIn(('systemctl', 'disable', '--now', setup.TIMER), fixture.calls)

    def test_unmanaged_file_refused_before_packages(self):
        with self.installation() as fixture:
            setup.RUNTIME.parent.mkdir(parents=True)
            setup.RUNTIME.write_text('unmanaged')
            with self.assertRaisesRegex(ValueError, 'Unmanaged'):
                setup.perform_setup(setup.arguments([]))
            self.assertEqual(fixture.calls, [])

    def test_missing_configuration_never_enables_timer(self):
        with self.installation() as fixture:
            with self.assertRaisesRegex(ValueError, 'not configured'):
                setup.perform_setup(setup.arguments(['--skip-configure']))
            self.assertNotIn(setup.TIMER, fixture.enabled)
            self.assertNotIn(('systemctl', 'start', setup.SERVICE), fixture.calls)


@unittest.skipUnless(shutil.which('curl'), 'curl required for loopback-only download fixture')
class HttpDownloadTests(unittest.TestCase):
    def test_real_curl_download_and_failed_updates_retain_publication(self):
        stamp = int(dt.datetime.now(dt.timezone.utc).timestamp()) - 3600
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(302 if self.path == '/redirect' else 200)
                if self.path == '/redirect':
                    self.send_header('Location', '/good')
                if self.path != '/missing-time':
                    value = stamp - 73 * 3600 if self.path == '/stale' else stamp
                    self.send_header('Last-Modified', email.utils.formatdate(value, usegmt=True))
                self.end_headers()
                self.wfile.write(b'<tv>broken' if self.path == '/broken' else xml())

        with temporary_directory() as temp:
            state = Path(temp)
            (state / 'guide').mkdir()
            server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f'http://127.0.0.1:{server.server_port}'
                with contextlib.redirect_stdout(io.StringIO()):
                    epg.update({'mode': 'pull', 'url': base + '/good'}, state)
                output = state / 'guide/sd.xml'
                good = output.read_bytes()
                self.assertEqual(int(output.stat().st_mtime), stamp)
                for suffix in ('/stale', '/missing-time', '/redirect', '/broken'):
                    with self.subTest(suffix=suffix), self.assertRaises((ValueError, epg.ET.ParseError)):
                        epg.update({'mode': 'pull', 'url': base + suffix}, state)
                    self.assertEqual(output.read_bytes(), good)
                    self.assertEqual(int(output.stat().st_mtime), stamp)
                    self.assertEqual(list((state / 'guide').iterdir()), [output])
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
