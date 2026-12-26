"""Storage regressions: python storage_test.py -v (no tuner, root, or real services).

Installer tests use Bash and rewrite all deployment paths into a temporary tree.
System commands are mocked; no host packages, mounts, users, or services change.
Set TEST_BASH to a Bash executable if it is not on PATH.
"""
import contextlib
import importlib.util
import json
import itertools
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, mock_open, patch

ROOT = Path(__file__).resolve().parents[2]
BASH = os.environ.get("TEST_BASH") or shutil.which("bash")


class InstallerTests(unittest.TestCase):
    def setUp(self):
        if not BASH:
            self.skipTest("Bash is required for isolated installer tests")
        self.tmp = tempfile.TemporaryDirectory(prefix="storage-test-", dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.project = self.base / "project"
        self.project.mkdir()
        (self.base / 'tmp').mkdir()
        for name in ("server", "web", "tools/hdhr"):
            shutil.copytree(ROOT / name, self.project / name)
        self.mapping = {p: (self.base / p[1:]).as_posix() for p in ("/etc", "/var", "/opt", "/srv")}
        source = (ROOT / "install.sh").read_text()
        if os.name == 'nt':
            # Windows fixtures have no POSIX ownership/mode semantics.
            source = source.replace('info.st_uid != 0 or info.st_mode & 0o022', 'False')
        else:
            # The shell identity is mocked as root; model that using the actual
            # fixture owner so the portable runner can remain unprivileged.
            source = source.replace('info.st_uid != 0', 'info.st_uid != os.getuid()')
        template = (ROOT / "server/rooftoptv.nginx.conf").read_text()
        # Replace in one pass: a /var/tmp test root must not be remapped again
        # when it was just inserted while replacing /etc, /opt or /srv.
        self.remap = lambda text: re.sub(r'/etc|/var|/opt|/srv', lambda match: self.mapping[match[0]], text)
        source = self.remap(source)
        template = self.remap(template)
        helper = (self.project / 'server/install-support.py').read_text()
        helper = self.remap(helper).replace('runtime.local_hosts()', "{'localhost', '127.0.0.1'}")
        (self.project / 'server/install-support.py').write_text(helper)
        rules = self.project / 'server/storage_rules.py'
        rules_source = self.remap(rules.read_text()).replace(
            'info.st_uid != 0 or parent.st_uid != 0',
            'info.st_uid != os.getuid() or parent.st_uid != os.getuid()')
        if os.name == 'nt':
            # Remapped fixture roots use drive letters, not POSIX absolute paths.
            rules_source = rules_source.replace('PurePosixPath(value).is_absolute()', 'os.path.isabs(value)')
        rules.write_text(rules_source)
        (self.project / "server/rooftoptv.nginx.conf").write_text(template)
        self.script = self.project / "install.sh"
        self.script.write_text(source)
        # This suite exercises installer sequencing/rollback with mocked host
        # commands. The real checker has its own host/namespace/limit fixtures.
        (self.project / 'server/preflight.py').write_text('''import os,sys
phase=sys.argv[sys.argv.index('--stage')+1]
if phase=='plan' and os.environ.get('EXPECT_UNATTENDED')=='1':
    assert '--unattended' in sys.argv
with open(os.environ['TEST_LOG'],'a') as log: log.write('preflight '+phase+'\\n')
print('PASS [fixture preflight] '+phase+'; GPU unavailable (simulated)')
sys.exit(1 if os.environ.get('FAIL_PREFLIGHT')==phase else 0)
''')
        self.config = self.base / "etc/rooftoptv/config.json"
        self.config.parent.mkdir(parents=True)
        (self.base / "etc/systemd/system").mkdir(parents=True)
        self.mount = self.base / "srv/recordings"
        self.rec = self.mount / "rooftoptv" / "custom library"
        self.rec.mkdir(parents=True)
        self.initial = {"recordings_dir": self.rec.as_posix(), "recordings_mount": self.mount.as_posix(), "recordings_require_mount": True,
                        "hls_dir": (self.base / 'var/lib/rooftoptv/hls').as_posix(),
                        "state_file": (self.base / 'var/lib/rooftoptv/dvr.json').as_posix(),
                        "xmltv_file": "/var/lib/foreignapp/guide/sd.xml", "port": 8109, "max_streams": 4,
                        "admin_ssh_only": True}
        self.config.write_text(json.dumps(self.initial))
        self.site = self.base / "etc/nginx/sites-available/rooftoptv"
        self.site.parent.mkdir(parents=True)
        self.previous_site = template + '\n# preserved custom directive/comment\n'
        self.site.write_text(self.previous_site)
        self.enabled = self.base / "etc/nginx/sites-enabled/rooftoptv"
        self.enabled.parent.mkdir(parents=True)
        # A regular pre-existing enabled file also has to survive rollback.
        self.enabled.write_text("# previous enabled site\n")
        self.log = self.base / "commands.log"
        self.runner = self.project / "test-run.sh"
        self.runner.write_text(r'''set -eu
PATH="$(cd -- "$TEST_SHELL_BIN" && pwd):$PATH"
python3() {
  # Certificate availability is covered by preflight fixtures, not the host's
  # Python trust store in this mocked installer-sequencing suite.
  if [ "${1:-}" = -c ] && [[ "${2:-}" == *ssl.create_default_context* ]]; then return 0; fi
  "$TEST_PYTHON" "$@" | tr -d '\r'
}
mktemp() {
  python3 -c 'import os,pathlib,sys,tempfile; template=sys.argv[-1]; parent=str(pathlib.Path(template).parent) if template != "-d" else os.environ["TMPDIR"]; print(pathlib.Path(tempfile.mkdtemp(dir=parent,prefix="install-")).as_posix())' "$@"
}
mountpoint() { [ "${NO_MOUNT:-0}" != 1 ]; }
findmnt() { [ "${NO_MOUNT:-0}" != 1 ]; }
ffprobe() { return 0; }
comskip() { return 0; }
nsenter() { return 0; }
ss() { return 0; }
dpkg-query() { [ "${NGINX_INSTALLED:-0}" = 1 ] && echo 'install ok installed'; }
apt-get() { echo "apt-get $*" >> "$TEST_LOG"; unset MISSING_COMMANDS; }
id() { if [ "${1:-}" = -u ]; then if [ "$#" = 1 ]; then echo 0; else python3 -c 'import os; print(getattr(os,"getuid",lambda:987)())'; fi; elif [ "${NEW_ACCOUNT:-0}" = 1 ]; then return 1; fi; return 0; }
getent() { [ "${NEW_ACCOUNT:-0}" != 1 ] || [ "${2:-}" != rooftoptv ]; }
groupadd() { echo groupadd >> "$TEST_LOG"; }
usermod() { echo usermod >> "$TEST_LOG"; }
ffmpeg() { echo unexpected-ffmpeg >> "$TEST_LOG"; return 1; }
command() {
  if [ "${1:-}" = -v ] && [[ ",${MISSING_COMMANDS:-}," == *",${2},"* ]]; then return 1; fi
  builtin command "$@"
}
useradd() { echo useradd >> "$TEST_LOG"; }
runuser() {
  [ "${DENY_ACCESS:-0}" != 1 ] || return 1
  shift 3
  if [ -n "${DENY_PATH:-}" ] && [ "${!#}" = "$DENY_PATH" ]; then return 1; fi
  case "$*" in
    *install-support.py*streaming-names*) echo 'streaming names checked' >> "$TEST_LOG"; if [ "${NEED_MDNS:-0}" = 1 ] && ! grep -q 'apt-get install -y avahi-daemon libnss-mdns' "$TEST_LOG"; then return 2; fi; return 0 ;;
    *install-support.py*probe*) echo 'WARNING: GPU unavailable (simulated)'; return 0 ;;
    *install-support.py*guide*) echo 'initial guide attempted (simulated)' >> "$TEST_LOG"; return 0 ;;
    *install-support.py*health*) return 0 ;;
  esac
  "$@"
}
chown() { echo "chown $*" >> "$TEST_LOG"; }
chmod() { echo "chmod $*" >> "$TEST_LOG"; python3 -c 'import os,sys; os.chmod(sys.argv[2], int(sys.argv[1], 8))' "$@"; }
ln() {
  python3 -c '
import os, pathlib, shutil, sys
src, dest = sys.argv[-2:]
if os.path.lexists(dest): os.unlink(dest)
if os.name == "nt": shutil.copyfile(src, dest)  # Windows may lack symlink privileges
else: os.symlink(src, dest)
' "$@"
}
install() {
  echo "install $*" >> "$TEST_LOG"
  python3 -c '
import os, pathlib, shutil, sys
args = iter(sys.argv[1:]); paths = []; directory = False; mode = 0o755
for arg in args:
    if arg in ("-o", "-g"): next(args)
    elif arg == "-m": mode = int(next(args), 8)
    elif arg == "-d": directory = True
    else: paths.append(pathlib.Path(arg))
if directory:
    for path in paths: path.mkdir(parents=True, exist_ok=True)
else:
    for path in paths[:-1]:
        dest = paths[-1] / path.name if paths[-1].is_dir() else paths[-1]
        if dest.exists(): os.chmod(dest, 0o600)
        shutil.copyfile(path, dest); os.chmod(dest, mode)
' "$@"
}
nginx() { echo nginx >> "$TEST_LOG"; [ "${BAD_NGINX:-0}" != 1 ]; }
systemctl() {
  case "$1" in show-environment|is-active|is-enabled) return 0 ;; esac
  echo "systemctl $*" >> "$TEST_LOG"
  if [ "$1" = restart ] && [ "${BAD_RESTART:-0}" = 1 ]; then return 1; fi
}
sudo() { return 0; }
visudo() { return 0; }
setfacl() { return 0; }
getfacl() { return 0; }
hostname() { echo 127.0.0.1; }
export -f dpkg-query python3 mktemp mountpoint findmnt ffprobe comskip nsenter ss apt-get id getent groupadd usermod ffmpeg command useradd runuser chown chmod ln install nginx systemctl hostname sudo visudo setfacl getfacl
source "$TEST_INSTALLER" ${TEST_ARGS:-}
''')

    def run_install(self, **extra):
        env = dict(os.environ, TEST_PYTHON=sys.executable, TEST_LOG=str(self.log),
                   TEST_INSTALLER=self.script.as_posix(), TEST_SHELL_BIN=str(Path(BASH).parent),
                   MSYS_NO_PATHCONV="1", TMPDIR=(self.base / 'tmp').as_posix())
        for key in ("REC_DIR", "REC_MOUNT", "REC_REQUIRE_MOUNT", "TUNER_HOST", "USE_VAAPI", "WEB_PORT", "NO_MOUNT", "BAD_NGINX", "BAD_RESTART", "DENY_ACCESS", "MISSING_COMMANDS", "TEST_ARGS", "NEW_ACCOUNT"):
            env.pop(key, None)
        env.update(extra)
        # source install.sh uses dirname($0), so place the runner alongside it.
        return subprocess.run([BASH, self.runner.as_posix()], env=env, cwd=self.project,
                              text=True, capture_output=True, timeout=30)

    def commands(self):
        return self.log.read_text() if self.log.exists() else ""

    def password_prompt(self, password, confirmation=None):
        # Model a terminal without ever passing a real password via argv/env.
        self.script.write_text(self.script.read_text().replace('[ -t 0 ]', 'true'))
        helper = self.project / 'server/admin_auth.py'
        original = getattr(self, '_original_auth_helper', helper.read_text())
        self._original_auth_helper = original
        values = [password, password if confirmation is None else confirmation]
        prefix = 'import getpass as _fixture_getpass\n_fixture_answers = iter(%r)\n_fixture_getpass.getpass = lambda _: next(_fixture_answers)\n' % values
        helper.write_text(prefix + original)

    def test_new_manifest_entry_is_checked_copied_and_rolled_back(self):
        source = self.project / 'web/fixture-managed.txt'
        source.write_text('first version')
        self.script.write_text(self.script.read_text().replace('\n)\n',
            "\n  'web/fixture-managed.txt|@web/fixture-managed.txt|root|root|640|required'\n)\n", 1))
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = self.base / 'var/www/rooftoptv/fixture-managed.txt'
        self.assertEqual(target.read_text(), 'first version')

        source.write_text('second version')
        result = self.run_install(BAD_RESTART='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(target.read_text(), 'first version')
        source.unlink()
        result = self.run_install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Incomplete install package: web/fixture-managed.txt', result.stderr)
        self.assertEqual(target.read_text(), 'first version')

    def test_installed_planner_guard_survives_upgrade_in_root_owned_policy(self):
        installed = self.base/'opt/rooftoptv/install-support.py'
        installed.parent.mkdir(parents=True, exist_ok=True)
        excluded = (self.base/'srv/recordings/foreignapp').as_posix()
        installed.write_text("raise RuntimeError('MUST NOT EXECUTE')\ndef plan():\n"
                             " original = os.path.realpath("+repr(excluded)+")\n"
                             " if os.path.commonpath((rr, original)) == original:\n"
                             "  raise ValueError('excluded data')\n")
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        policy = self.base/'etc/rooftoptv/recording-folders.json'
        self.assertIn(excluded, json.loads(policy.read_text())['application_exclusions'])
        # A second upgrade reads the new planner; the administrator policy must retain the guard.
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn(excluded, json.loads(policy.read_text())['application_exclusions'])

    def test_recording_proxy_upgrade_preserves_host_and_removes_alias_options(self):
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        configured = self.site.read_text()
        start = configured.index('    location /rec/ {')
        end = configured.index('\n    # The backend', start)
        legacy = '''    location /rec/ {
        proxy_pass http://127.0.0.1:8109;
        proxy_set_header Host $proxy_host;
        types {
            text/plain log;
        }
        sendfile on;
        tcp_nopush on;
        proxy_read_timeout 75s;
    }
'''
        self.site.write_text(configured[:start] + legacy + configured[end:])
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        rec = self.site.read_text().split('location /rec/ {', 1)[1].split('}', 1)[0]
        self.assertEqual(rec.count('proxy_set_header Host $http_host;'), 1)
        self.assertNotIn('$proxy_host', rec)
        self.assertNotIn('types {', rec)
        self.assertNotIn('sendfile', rec)
        self.assertNotIn('tcp_nopush', rec)
        self.assertIn('proxy_read_timeout 75s;', rec)

    def test_optional_admin_blank_fresh_install_stays_off_and_routes_page(self):
        self.password_prompt('')
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.base / 'etc/rooftoptv/settings/admin-auth.json').exists())
        self.assertEqual((self.base / 'opt/rooftoptv/config.html').read_bytes(), (self.project / 'web/config.html').read_bytes())
        self.assertIn('location = /config.html', self.site.read_text())
        self.assertIn('proxy_set_header Host $http_host', self.site.read_text())

    def test_optional_admin_legacy_site_gains_protected_configuration_proxy(self):
        legacy = re.sub(r'\s*location = /config[.]html\s*\{[^{}]*\}', '', self.site.read_text())
        legacy = legacy.replace('location /api/ {', 'location /api/   {')
        self.site.write_text(legacy)
        result = self.run_install(TEST_ARGS='--unattended')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        updated = self.site.read_text()
        self.assertEqual(updated.count('location = /config.html'), 1)
        self.assertIn('proxy_set_header X-Real-IP $remote_addr', updated)

    def test_optional_admin_prompt_sets_hash_and_unattended_update_preserves_it(self):
        self.password_prompt('fixture-only password')
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        credential = self.base / 'etc/rooftoptv/settings/admin-auth.json'
        before = credential.read_bytes()
        self.assertNotIn(b'fixture-only password', before)
        self.assertNotIn('fixture-only password', result.stdout + result.stderr + self.commands())
        self.assertEqual(json.loads(before)['algorithm'], 'pbkdf2_sha256')
        if os.name == 'posix':
            self.assertEqual(credential.stat().st_mode & 0o777, 0o600)
        result = self.run_install(TEST_ARGS='--unattended')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(credential.read_bytes(), before)

    def test_optional_admin_mismatch_leaves_existing_deployment_unchanged(self):
        before = self.config.read_bytes()
        self.password_prompt('fixture one', 'fixture two')
        result = self.run_install()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((self.base / 'etc/rooftoptv/settings/admin-auth.json').exists())
        self.assertNotIn('systemctl restart', self.commands())

    def test_optional_admin_failed_activation_restores_previous_password(self):
        self.password_prompt('fixture first password')
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        credential = self.base / 'etc/rooftoptv/settings/admin-auth.json'
        before = credential.read_bytes()
        self.password_prompt('fixture replacement password')
        result = self.run_install(BAD_RESTART='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(credential.read_bytes(), before)

    def test_update_with_apk_replaces_previously_published_apk(self):
        published=self.base/'var/www/rooftoptv/rooftoptv.apk'
        published.parent.mkdir(parents=True,exist_ok=True)
        published.write_bytes(b'previous APK')
        supplied=self.project/'rooftoptv.apk'
        supplied.write_bytes(b'updated APK fixture')
        result=self.run_install()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(published.read_bytes(),supplied.read_bytes())

    def test_update_without_apk_preserves_previously_published_apk(self):
        published=self.base/'var/www/rooftoptv/rooftoptv.apk'
        published.parent.mkdir(parents=True,exist_ok=True)
        published.write_bytes(b'previous APK retained')
        self.assertFalse((self.project/'rooftoptv.apk').exists())
        result=self.run_install()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(published.read_bytes(),b'previous APK retained')

    def test_installer_publishes_the_supplied_matching_source_archive(self):
        name='rooftoptv-source-example.tar.gz'
        (self.project/'web/config.html').write_text('<a href="/'+name+'">Source</a>')
        source=self.project/'web'/name
        source.write_bytes(b'fixture source archive\r\n\x00')
        result=self.run_install()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual((self.base/'var/www/rooftoptv'/name).read_bytes(),source.read_bytes())

    def mutations(self):
        return '\n'.join(line for line in self.commands().splitlines() if not line.startswith('preflight '))

    def test_standalone_preflight_does_not_install_or_provision(self):
        result=self.run_install(TEST_ARGS='--preflight --install-deps')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(self.commands(),'preflight plan\n')
        self.assertFalse((self.base/'opt').exists())

    def test_plan_failure_stops_before_package_or_account_mutations(self):
        result=self.run_install(FAIL_PREFLIGHT='plan',TEST_ARGS='--install-deps',MISSING_COMMANDS='nginx')
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.commands(),'preflight plan\n')

    def test_installed_failure_rolls_back_without_service_activation(self):
        before=self.config.read_bytes()
        result=self.run_install(FAIL_PREFLIGHT='installed')
        self.assertNotEqual(result.returncode,0)
        self.assertIn('preflight installed',self.commands())
        self.assertNotIn('systemctl restart',self.commands())
        self.assertNotIn('systemctl enable',self.commands())
        self.assertEqual(self.config.read_bytes(),before)
        self.assertEqual(self.site.read_text(),self.previous_site)
        self.assertFalse((self.base/'opt/rooftoptv/preflight.py').exists())

    def test_unattended_is_forwarded_to_both_plan_entry_points(self):
        for args in ('--unattended --preflight', '--unattended'):
            result=self.run_install(TEST_ARGS=args,EXPECT_UNATTENDED='1')
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_both_preflight_stages_gate_mutations_and_activation(self):
        result=self.run_install()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        log=self.commands()
        self.assertLess(log.index('preflight plan'),log.index('install -'))
        self.assertLess(log.index('preflight installed'),log.index('systemctl restart rooftoptv'))
        self.assertTrue((self.base/'opt/rooftoptv/preflight.py').exists())

    def test_preserves_config_and_generates_matching_alias(self):
        mode = self.rec.stat().st_mode
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.config.read_text()), self.initial)
        for name in ('index.html', 'hls.min.js', 'hls.LICENSE.txt', 'status.html', 'config.html'):
            self.assertEqual((self.base / 'var/www/rooftoptv' / name).read_bytes(),
                             (self.project / 'web' / name).read_bytes())
        self.assertIn('proxy_pass http://127.0.0.1:8109;', self.site.read_text().split('location /rec/ {')[1])
        self.assertEqual(self.rec.stat().st_mode, mode)
        self.assertNotIn("chown rooftoptv:rooftoptv " + self.rec.as_posix(), self.commands())
        self.assertNotIn("chmod 755 " + self.rec.as_posix(), self.commands())
        self.assertIn("listen 8108;", self.site.read_text())
        self.assertIn("127.0.0.1:8109", self.site.read_text())
        nginx = self.site.read_text()
        release, normal = nginx.split("location = /api/release-tuner {", 1)[1].split("location /api/ {", 1)
        self.assertIn("proxy_set_header X-RooftopTV-Admin-Peer $realip_remote_addr;", release)
        self.assertIn('proxy_set_header X-RooftopTV-Admin-Peer "";', normal)
        self.assertTrue((self.base / 'opt/rooftoptv/prepare-recording-folder.py').exists())
        policy = json.loads((self.base / 'etc/rooftoptv/recording-folders.json').read_text())
        self.assertEqual(policy['locations'], [dict(path=self.rec.as_posix(), mount=self.mount.as_posix(), require_mount=True)])
        self.assertIn('/usr/bin/python3 -I', (self.base / 'etc/sudoers.d/rooftoptv-recording-folder').read_text())

    def test_existing_privileged_allowlist_is_preserved_on_upgrade(self):
        policy = self.base / 'etc/rooftoptv/recording-folders.json'
        original = json.dumps({'locations': [], 'forbidden': []})
        policy.write_text(original)
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(policy.read_text(), original)

    def test_upgrade_migrates_installed_exclusions_without_executing_old_code(self):
        installed=self.base/'opt/rooftoptv/server.py'
        installed.parent.mkdir(parents=True,exist_ok=True)
        bases=(self.mapping['/var']+'/lib',self.mapping['/srv']+'/recordings')
        installed.write_text("raise RuntimeError('must not execute installed code')\ndef recording_storage_problem():\n for app in ('foreignapp',):\n  for base in "+repr(bases)+":\n   pass\n")
        policy=self.base/'etc/rooftoptv/recording-folders.json'
        policy.write_text(json.dumps({'locations':[dict(path=self.rec.as_posix(),require_mount=True,mount=self.mount.as_posix())],'forbidden':[]}))
        result=self.run_install()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        migrated=json.loads(policy.read_text())
        self.assertEqual(migrated['application_exclusions'],sorted(base+'/foreignapp' for base in bases))
        published=[line for line in self.commands().splitlines() if line.startswith('install ') and not line.startswith('install -d')]
        policy_write=next(i for i,line in enumerate(published) if line.endswith('/etc/rooftoptv/recording-folders.json'))
        helper_write=next(i for i,line in enumerate(published) if line.endswith('/opt/rooftoptv/prepare-recording-folder.py'))
        self.assertLess(policy_write,helper_write)
        before=policy.read_bytes()
        result=self.run_install()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(policy.read_bytes(),before)

    def test_legacy_recording_alias_is_upgraded_to_backend_proxy(self):
        self.site.write_text(self.previous_site.replace('proxy_pass http://127.0.0.1:8109;', 'alias /legacy/recordings/;', 1))
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        recording = self.site.read_text().split('location /rec/ {')[1].split('location = /api/release-tuner')[0]
        self.assertNotIn('alias ', recording)
        self.assertIn('proxy_pass http://127.0.0.1:8109;', recording)
        self.assertFalse((self.base / "etc/systemd/system/rooftoptv-epg-mirror.path").exists())
        self.assertFalse((self.base / "opt/rooftoptv/epg").exists())
        self.assertNotIn("systemctl enable rooftoptv-epg-mirror", self.commands())

    def test_explicit_directory_override_preserves_mount(self):
        target = self.mount / "rooftoptv" / "other"
        target.mkdir()
        result = self.run_install(REC_DIR=target.as_posix())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        saved = json.loads(self.config.read_text())
        self.assertEqual(saved["recordings_dir"], target.as_posix())
        self.assertEqual(saved["recordings_mount"], self.initial["recordings_mount"])
        self.assertNotIn('alias "' + target.as_posix() + '/";', self.site.read_text())

    def test_unsafe_paths_fail_before_mutation(self):
        for path in (self.mount, self.mount.parent / "outside", self.mount / "foreignapp",
                     self.mount / "foreignapp/child", self.mount / "bad;path"):
            with self.subTest(path=path):
                result = self.run_install(REC_DIR=path.as_posix())
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ERROR:", result.stderr)
                self.assertEqual(self.mutations(), "")
                self.assertEqual(json.loads(self.config.read_text()), self.initial)

    def test_missing_mount_fails_before_mutation(self):
        result = self.run_install(NO_MOUNT="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not mounted", result.stderr)
        self.assertEqual(self.mutations(), "")

    def test_explicit_mount_override_preserves_directory(self):
        # An ancestor mount is allowed, but the existing recordings directory is retained.
        result = self.run_install(REC_MOUNT=self.mount.parent.as_posix())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        saved = json.loads(self.config.read_text())
        self.assertEqual(saved["recordings_dir"], self.initial["recordings_dir"])
        self.assertEqual(saved["recordings_mount"], self.mount.parent.as_posix())

    def test_fresh_install_creates_default_app_directory(self):
        self.config.unlink()
        template = json.loads((ROOT / "server/config.json").read_text())
        for key in ("recordings_dir", "recordings_mount", "hls_dir", "state_file"):
            template[key] = self.remap(template[key])
        (self.project / "server/config.json").write_text(json.dumps(template))
        default = self.base/'etc/nginx/sites-enabled/default'
        default.write_text('Synthetic nginx welcome site\n')
        (self.base/'etc/os-release').write_text('ID=ubuntu\n')
        result = self.run_install(MISSING_COMMANDS='nginx',TEST_ARGS='--unattended --install-deps')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(default.exists())
        saved = json.loads(self.config.read_text())
        self.assertEqual(saved["recordings_dir"], (self.base / 'var/lib/rooftoptv/recordings').as_posix())
        self.assertEqual(saved["recordings_mount"], "")
        self.assertEqual(saved["xmltv_file"], "/var/lib/rooftoptv/guide/sd.xml")
        self.assertIs(saved["admin_ssh_only"], False)
        self.assertTrue((self.base / 'var/lib/rooftoptv/recordings').is_dir())
        self.assertIs(saved['recordings_require_mount'], False)
        self.assertIn('initial guide attempted', self.commands())
        for directory in ('var/lib/rooftoptv', 'var/lib/rooftoptv/hls', 'var/lib/rooftoptv/recordings'):
            self.assertIn('install -d -o rooftoptv -g rooftoptv -m 755 ' + (self.base / directory).as_posix(), self.commands())

    def test_existing_inaccessible_hls_reports_exact_path_and_leaves_it_unchanged(self):
        hls = Path(self.initial['hls_dir'])
        hls.mkdir(parents=True)
        mode = hls.stat().st_mode
        result = self.run_install(DENY_PATH=hls.as_posix())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('needs write and directory traversal access to ' + hls.as_posix(), result.stderr)
        self.assertIn('sudo chown rooftoptv:rooftoptv -- ' + hls.as_posix(), result.stderr)
        self.assertEqual(hls.stat().st_mode, mode)
        self.assertNotIn('chown', self.commands())
        self.assertNotIn('systemctl', self.commands())

    def test_unwritable_existing_directory_is_not_changed(self):
        result = self.run_install(DENY_ACCESS="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("write and directory traversal access", result.stderr)
        self.assertNotIn("chown", self.commands())
        self.assertIn((self.base / "var/lib/rooftoptv").as_posix(), result.stderr)
        self.assertIn("no -R", result.stderr)
        self.assertNotIn("systemctl", self.commands())

    def test_failed_nginx_restores_site_and_config_without_restart(self):
        before = self.config.read_bytes()
        result = self.run_install(BAD_NGINX="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("nginx validation failed", result.stderr)
        self.assertEqual(self.site.read_text(), self.previous_site)
        self.assertEqual(self.enabled.read_text(), "# previous enabled site\n")
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((self.base / "opt/rooftoptv/server.py").exists())
        self.assertNotIn("systemctl restart", self.commands())
        self.assertNotIn("systemctl start", self.commands())
        self.assertNotIn("systemctl reload nginx", self.commands())
        self.assertNotIn("Done.", result.stdout)

    def test_unprotected_blank_mount_is_saved(self):
        self.initial.update(recordings_require_mount=False, recordings_mount="")
        self.config.write_text(json.dumps(self.initial))
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        saved = json.loads(self.config.read_text())
        self.assertEqual(saved['recordings_mount'], '')
        self.assertIs(saved['recordings_require_mount'], False)

    def test_protected_blank_mount_fails_before_mutation(self):
        result = self.run_install(REC_MOUNT='')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('required', result.stderr)
        self.assertEqual(self.mutations(), '')
        self.assertEqual(json.loads(self.config.read_text()), self.initial)

    def test_single_drive_needs_no_mount(self):
        self.initial.update(recordings_require_mount=False, recordings_dir=(self.base / 'var/lib/rooftoptv/recordings').as_posix())
        self.config.write_text(json.dumps(self.initial))
        result = self.run_install(NO_MOUNT='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.config.read_text()), self.initial)

    def test_missing_nginx_or_ffmpeg_exits_without_deployment_changes(self):
        for cmd in ('nginx', 'ffmpeg'):
            with self.subTest(cmd=cmd):
                result = self.run_install(MISSING_COMMANDS=cmd)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('--install-deps', result.stderr)
                self.assertEqual(self.mutations(), '')
                self.assertEqual(self.site.read_text(), self.previous_site)

    def test_upgrade_preserves_explicit_settings_state_and_unrelated_web_files(self):
        self.initial.update(port=18199, max_streams=2, xmltv_max_age_h=31, use_vaapi=False)
        self.config.write_text(json.dumps(self.initial))
        self.site.write_text(self.previous_site.replace('listen 8108;', 'listen 18198;'))
        state = Path(self.initial['state_file'])
        state.parent.mkdir(parents=True)
        state.write_bytes(b'{"items":[],"series":[{"title":"KEEP"}]}')
        web = self.base / 'var/www/rooftoptv'
        web.mkdir(parents=True)
        (web / 'rooftoptv.apk').write_bytes(b'keep apk')
        (web / 'other.txt').write_text('unrelated')
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.config.read_text()), self.initial)
        self.assertIn('listen 18198;', self.site.read_text())
        self.assertIn('127.0.0.1:18199', self.site.read_text())
        self.assertIn('preserved custom', self.site.read_text())
        self.assertEqual(state.read_bytes(), b'{"items":[],"series":[{"title":"KEEP"}]}')
        self.assertEqual((web / 'rooftoptv.apk').read_bytes(), b'keep apk')
        self.assertEqual((web / 'other.txt').read_text(), 'unrelated')
        self.assertIn('GPU unavailable', result.stdout)
        self.assertNotIn('initial guide attempted', self.commands())

    def test_late_restart_failure_restores_all_managed_files(self):
        backend = self.base / 'opt/rooftoptv/server.py'
        backend.parent.mkdir(parents=True)
        backend.write_bytes(b'# old working backend\n')
        config = self.config.read_bytes()
        result = self.run_install(BAD_RESTART='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(backend.read_bytes(), b'# old working backend\n')
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(self.site.read_text(), self.previous_site)
        self.assertEqual(self.enabled.read_text(), '# previous enabled site\n')
        self.assertIn('systemctl start rooftoptv', self.commands())

    def test_unattended_dependency_install_requires_opt_in(self):
        result = self.run_install(MISSING_COMMANDS='nginx', TEST_ARGS='--unattended')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('apt-get', self.commands())

    def test_explicit_dependency_install_on_supported_system(self):
        (self.base / 'etc/os-release').write_text('ID=ubuntu\n')
        result = self.run_install(MISSING_COMMANDS='nginx', TEST_ARGS='--unattended --install-deps')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('apt-get install -y nginx', self.commands())

    def test_nginx_welcome_site_only_disabled_for_new_dependency(self):
        default = self.base/'etc/nginx/sites-enabled/default'
        available = self.base/'etc/nginx/sites-available/default'
        custom = self.base/'etc/nginx/sites-enabled/custom'
        (self.base/'etc/os-release').write_text('ID=ubuntu\n')
        for missing, installed, disabled in (('nginx','0',True), ('','1',False), ('nginx','1',False), ('ffmpeg','1',False)):
            with self.subTest(missing=missing, installed=installed):
                default.write_text('Synthetic welcome site\n')
                available.write_text('Synthetic available site\n')
                custom.write_text('Synthetic custom site\n')
                result=self.run_install(MISSING_COMMANDS=missing, NGINX_INSTALLED=installed, TEST_ARGS='--unattended --install-deps')
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertEqual(default.exists(),not disabled)
                self.assertEqual(available.read_text(),'Synthetic available site\n')
                self.assertEqual(custom.read_text(),'Synthetic custom site\n')
                self.assertIn('location /api/',self.site.read_text())
                result=self.run_install(NGINX_INSTALLED='1',TEST_ARGS='--unattended --install-deps')
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertEqual(default.exists(),not disabled)
                self.assertEqual(custom.read_text(),'Synthetic custom site\n')

    def test_unresolved_local_installs_mdns_only_with_opt_in(self):
        (self.base / 'etc/os-release').write_text('ID=ubuntu\n')
        result = self.run_install(NEED_MDNS='1', TEST_ARGS='--unattended --install-deps')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('apt-get install -y avahi-daemon libnss-mdns', self.commands())
        self.assertIn('systemctl enable --now avahi-daemon', self.commands())
        self.assertEqual(self.commands().count('streaming names checked'), 2)

    def test_working_dns_does_not_install_mdns(self):
        result = self.run_install(TEST_ARGS='--unattended --install-deps')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('avahi-daemon', self.commands())

    def test_unresolved_local_without_opt_in_warns(self):
        result = self.run_install(NEED_MDNS='1', TEST_ARGS='--unattended')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('--install-deps', result.stdout)
        self.assertNotIn('apt-get', self.commands())

    def test_new_account_and_group_are_created_when_missing(self):
        result = self.run_install(NEW_ACCOUNT='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('groupadd', self.commands())
        self.assertIn('useradd', self.commands())


class DVRTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("storage_server", ROOT / "server/server.py")
        self.server = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {"ROOFTOPTV_CONFIG": str(ROOT / "missing-test-config.json")}):
            spec.loader.exec_module(self.server)
        self.s = self.server
        self.s.cfg["recordings_require_mount"] = True
        self.s.cfg["playback_rendition_limit"] = 0  # legacy independent writer fixtures; adaptive path has real-media coverage
        self.item = {"id": "test-rec", "guide": "5.1", "end": time.time() + 120, "status": "recording"}
        self.s.dvr["items"].append(self.item)
        owner = {"job_token": object(), "job": self.item, "plan": self.s.recording_plan(self.item),
                 "resume": False, "launched": False, "stop": False, "halt": False,
                 "cancelled": False, "proc": None}
        self.s.dvr_jobs["test-rec"] = self.s.recs["test-rec"] = owner

    def test_missing_mount_blocks_start_before_tuner_allocation(self):
        self.s.dvr_jobs.clear()
        self.s.recs.clear()
        self.item["status"] = "scheduled"
        with patch.object(self.s.os.path, "ismount", return_value=False), \
                patch.object(self.s, "ensure_tuner") as tuner, patch.object(self.s, "dvr_save"):
            self.s.start_recording(self.item)
        tuner.assert_not_called()
        self.assertEqual(self.item["status"], "failed")
        self.assertIn("not mounted", self.item["note"])

    def test_foreignapp_and_mount_root_are_rejected(self):
        # An installed host's administrator exclusions must not affect fixtures.
        with patch.object(self.s.storage_rules, 'load_policy', return_value={'locations': [], 'forbidden': []}):
            for path in ("/srv/recordings/foreignapp", "/srv/recordings/foreignapp/child"):
                self.s.cfg["recordings_dir"] = path
                self.assertIn("another application", self.s.drive_problem())
        with patch.object(self.s.os.path, "ismount", return_value=True), \
                patch.object(self.s.os.path, "isdir", return_value=True):
            self.assertFalse(self.s.recordings_on_mounted_drive(self.s.cfg["recordings_mount"]))

    def test_missing_storage_prevents_finalization_writes(self):
        with patch.object(self.s, "recording_storage_problem", return_value="drive absent"), \
                patch.object(self.s, "finalize_playlist", return_value=None) as finalize, \
                patch("builtins.open", mock_open()) as opened, patch.object(self.s, "dvr_save"):
            self.s.finish_recording(self.item)
        finalize.assert_not_called()
        opened.assert_not_called()
        self.assertEqual(self.item["note"], "drive absent")

    def test_full_drive_can_still_finalize_existing_recording(self):
        with patch.object(self.s, "recording_storage_problem", return_value=None), \
                patch.object(self.s, "disk_info", return_value={"free": 0}), \
                patch.object(self.s, "finalize_playlist", return_value=None) as finalize, \
                patch.object(self.s, "scan_recording", return_value=(1234, 60)), \
                patch("builtins.open", mock_open()), patch.object(self.s, "dvr_save"):
            self.s.finish_recording(self.item)
        finalize.assert_called_once()
        self.assertEqual(self.item["status"], "done")

    def recording_mocks(self, problems, poll):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        def mock_attr(obj, name, **kw):
            return stack.enter_context(patch.object(obj, name, **kw))
        mock_attr(self.s.os, "O_DIRECTORY", create=True, new=0)
        mock_attr(self.s.os, "O_NOFOLLOW", create=True, new=0)
        mock_attr(self.s.os, "open", side_effect=[10, 11])
        mock_attr(self.s.os, "close")
        mock_attr(self.s.os, "mkdir")
        identity = Mock(st_dev=1, st_ino=2)
        mock_attr(self.s.os, "fstat", return_value=identity)
        mock_attr(self.s.os, "stat", return_value=identity)
        mock_attr(self.s, "drive_problem", side_effect=problems)
        mock_attr(self.s, "get_lineup", return_value=[{"guide": "5.1", "url": "http://tuner"}])
        mock_attr(self.s, "finish_recording")
        # Fake PIDs/stat objects have no real relay process group to inspect.
        mock_attr(self.s, "supervised_group_alive", return_value=False)
        mock_attr(self.s, "build_ffmpeg", return_value=["ffmpeg"])
        # These fixtures exercise the independent writer. Do not let host ffprobe
        # discovery use the mocked storage stat identity on POSIX.
        mock_attr(self.s, "attach_shared_recording", return_value=False)
        mock_attr(self.s.time, "sleep")
        stack.enter_context(patch("builtins.open", mock_open()))
        self.proc = Mock(pid=5252)
        # A real exited child keeps returning its exit status on subsequent polls.
        self.proc.poll.side_effect = itertools.chain(poll, itertools.repeat(poll[-1] if poll else 0))
        self.popen = mock_attr(self.s.subprocess, "Popen", return_value=self.proc)
        def stopped(proc, wait):
            proc.poll.side_effect = None
            proc.poll.return_value = -2
            proc.returncode = -2
        self.stop = mock_attr(self.s, "graceful_stop", side_effect=stopped)
        self.s.recs[self.item["id"]]["claim"] = self.s.claim_tuner("recording", self.item["id"])

    def test_recording_retry_retains_claim_until_worker_finishes(self):
        self.recording_mocks([None, None, None, "drive absent"], [1])
        def lineup():
            self.assertEqual(self.s.tuners_in_use(), 1)
            return [{"guide": "5.1", "url": "http://tuner"}]
        self.s.get_lineup.side_effect = lineup
        def sleeping(seconds):
            if seconds == 2:
                self.assertEqual(self.s.tuners_in_use(), 1)
                self.assertEqual(next(iter(self.s.tuner_claims.values()))["state"], "retrying")
        self.s.time.sleep.side_effect = sleeping
        self.s.run_recording(self.item)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_recording_keeps_claim_when_child_has_not_exited(self):
        self.recording_mocks([None, None, None], [None])
        self.stop.side_effect = None
        with patch.object(self.s, "recordings_on_mounted_drive", return_value=False):
            self.s.run_recording(self.item)
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.assertEqual(next(iter(self.s.tuner_claims.values()))["state"], "stopping")
        self.s.finish_recording.assert_not_called()
        self.s.os.close.assert_not_called()
        self.assertIn(self.item["id"], self.s.recs)
        self.assertEqual(len(self.s.retiring_recordings), 1)
        self.proc.poll.side_effect = None
        self.proc.poll.return_value = -9
        self.s.reap_once()
        self.assertEqual(self.s.tuners_in_use(), 0)
        self.s.finish_recording.assert_called_once()
        self.assertEqual(self.s.os.close.call_count, 2)
        self.assertFalse(self.s.retiring_recordings)

    def test_monitor_exception_stops_child_before_releasing_claim(self):
        self.recording_mocks([None, None, None], [None])
        with patch.object(self.s, "recordings_on_mounted_drive", side_effect=OSError("probe failed")):
            self.s.run_recording(self.item)
        self.stop.assert_called_once_with(self.proc, 15)
        self.assertIsNotNone(self.proc.poll())
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_finalization_refuses_a_still_running_writer(self):
        finish = self.s.finish_recording
        self.recording_mocks([None], [None])
        r = self.s.recs[self.item["id"]]
        r["proc"] = self.proc
        self.s.finalize_playlist = Mock(return_value=None)
        self.assertFalse(finish(self.item, owner=r))
        self.s.finalize_playlist.assert_not_called()

    def test_active_exception_and_stop_failure_retain_handles_until_retry(self):
        self.recording_mocks([None, None, None], [None])
        self.stop.side_effect = OSError("stop observation failed")
        with patch.object(self.s, "recordings_on_mounted_drive", side_effect=OSError("monitor failed")):
            with self.assertRaises(OSError):
                self.s.run_recording(self.item)
        self.s.finish_recording.assert_not_called()
        self.s.os.close.assert_not_called()
        self.assertEqual(self.s.tuners_in_use(), 1)
        self.proc.poll.side_effect = None
        self.proc.poll.return_value = -9
        self.s.reap_once()
        self.s.finish_recording.assert_called_once()
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_late_exit_preserves_cancelled_partial_recording(self):
        finish = self.s.finish_recording
        self.recording_mocks([None, None, None], [None])
        self.stop.side_effect = None
        self.s.finish_recording.side_effect = finish
        self.s.recording_storage_problem = Mock(return_value=None)
        self.s.finalize_playlist = Mock(return_value=None)
        self.s.scan_recording = Mock(return_value=(2345, 60))
        self.s.dvr_save = Mock()
        cancelled = []
        def running():
            if not cancelled:
                cancelled.append(True)
                self.s.dvr_cancel(self.item["id"])
            return None
        self.proc.poll.side_effect = running
        with patch.object(self.s, "recordings_on_mounted_drive", return_value=True):
            self.s.run_recording(self.item)
        self.s.finalize_playlist.assert_not_called()
        self.assertEqual(self.item["status"], "recording")
        self.proc.poll.side_effect = None
        self.proc.poll.return_value = -9
        self.s.reap_once()
        self.s.finalize_playlist.assert_called_once()
        self.assertEqual(self.item["status"], "done")
        self.assertEqual(self.item["dur"], 60)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_deferred_old_cleanup_cannot_finalize_replacement(self):
        finish = self.s.finish_recording
        self.recording_mocks([None, None, None], [None])
        self.stop.side_effect = None
        with patch.object(self.s, "recordings_on_mounted_drive", return_value=False):
            self.s.run_recording(self.item)
        old = self.s.recs[self.item["id"]]
        self.proc.poll.side_effect = None
        self.proc.poll.return_value = -9
        self.s.release_tuner("recording", self.item["id"], old["claim"])
        token = self.s.claim_tuner("recording", self.item["id"])
        new_item = dict(self.item, title="replacement")
        new = dict(old, job_token=object(), job=new_item, claim=token, proc=None,
                   cleanup_running=False, cleanup_done=False)
        self.s.dvr["items"][:] = [new_item]
        self.s.recs[self.item["id"]] = self.s.dvr_jobs[self.item["id"]] = new
        self.s.finish_recording.side_effect = finish
        self.s.finalize_playlist = Mock(return_value=None)
        self.s.reap_once()
        self.s.finalize_playlist.assert_not_called()
        self.assertIs(self.s.recs[self.item["id"]], new)
        self.assertIn(token, self.s.tuner_claims)
        self.assertFalse(self.s.retiring_recordings)

    def test_post_spawn_log_close_failure_stops_owned_recording(self):
        self.recording_mocks([None, None, None], [None])
        with patch("builtins.open", mock_open()) as opened:
            opened.return_value.__exit__.side_effect = OSError("log close failed")
            self.s.run_recording(self.item)
        self.stop.assert_called_once_with(self.proc, 15)
        self.assertIsNotNone(self.proc.poll())
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_shutdown_during_spawn_stops_child_without_finalizing(self):
        self.recording_mocks([None, None, None], [None])
        def spawning(*args, **kwargs):
            self.s.begin_shutdown()
            return self.proc
        self.popen.side_effect = spawning
        self.s.run_recording(self.item)
        self.stop.assert_called_once_with(self.proc, 8)
        self.s.finish_recording.assert_not_called()
        self.assertEqual(self.item["status"], "recording")
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_unexpected_exit_retries_under_same_claim_then_finishes(self):
        self.recording_mocks(itertools.repeat(None), [1])
        second = Mock(pid=5253, returncode=0)
        second.poll.side_effect = itertools.chain([None], itertools.repeat(0))
        self.popen.side_effect = [self.proc, second]
        token = self.s.recs[self.item["id"]]["claim"]
        def sleeping(seconds):
            self.assertIn(token, self.s.tuner_claims)
            self.assertEqual(self.s.tuners_in_use(), 1)
            if seconds == 1:
                self.item["end"] = time.time()
        self.s.time.sleep.side_effect = sleeping
        with patch.object(self.s, "recordings_on_mounted_drive", return_value=True):
            self.s.run_recording(self.item)
        self.assertEqual(self.popen.call_count, 2)
        self.s.finish_recording.assert_called_once()
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_recording_spawn_failure_releases_claim(self):
        self.recording_mocks([None, None, None], [])
        self.popen.side_effect = OSError("spawn failed")
        self.s.run_recording(self.item)
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_stale_worker_cannot_remove_replacement_or_release_its_claim(self):
        self.recording_mocks(["drive absent"], [])
        old = self.s.recs[self.item["id"]]
        old["halt"] = True
        self.s.release_tuner("recording", self.item["id"], old["claim"])
        token = self.s.claim_tuner("recording", self.item["id"])
        new = dict(old, claim=token, halt=False, job_token=object())
        self.s.dvr_jobs[self.item["id"]] = self.s.recs[self.item["id"]] = new
        self.s.run_recording(self.item, owner=old)
        self.assertIs(self.s.recs[self.item["id"]], new)
        self.assertIn(token, self.s.tuner_claims)
        self.assertEqual(self.s.tuners_in_use(), 1)

    def lookup_interleaving(self, action, failure=False):
        entered, release = threading.Event(), threading.Event()
        errors = []
        def lookup():
            entered.set()
            if not release.wait(5):
                raise AssertionError("lookup barrier was not released")
            if failure:
                raise OSError("lookup failed after cancellation")
            return [{"guide": "5.1", "url": "http://tuner"}]
        def worker():
            try:
                self.s.run_recording(self.item)
            except BaseException as ex:
                errors.append(ex)
        self.s.get_lineup.side_effect = lookup
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        try:
            self.assertTrue(entered.wait(5), "worker did not enter lookup")
            action()
        finally:
            release.set()
            thread.join(5)
        self.assertFalse(thread.is_alive(), "recording worker leaked")
        self.assertEqual(errors, [])

    def test_cancellation_during_blocking_lookup_prevents_ffmpeg(self):
        self.recording_mocks([None, None, None], [])
        self.s.dvr_save = Mock()
        self.lookup_interleaving(lambda: self.s.dvr_cancel(self.item["id"]))
        self.popen.assert_not_called()
        self.assertTrue(self.item["cancel_requested"])
        self.s.dvr_save.assert_called_once()
        self.assertTrue(self.s.finish_recording.call_args.args[1])
        self.assertFalse(self.s.dvr_jobs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_restart_finalizes_cancelled_recording_without_resuming(self):
        cancelled = dict(self.item, cancel_requested=True, start=time.time()-60,
                         ps=time.time()-60, pe=self.item['end'], name='Fixture channel', title='Fixture program')
        data = json.dumps({"items": [cancelled], "series": []})
        with patch("builtins.open", mock_open(read_data=data)), \
                patch.object(self.s.os, "listdir", return_value=[]), \
                patch.object(self.s, "start_recording") as start, \
                patch.object(self.s, "finish_recording") as finish, \
                patch.object(self.s, "dvr_save"):
            self.s.dvr_load()
        start.assert_not_called()
        finish.assert_called_once_with(cancelled, cancelled=True)

    def test_cancelled_lookup_failure_does_not_sleep_or_retry(self):
        self.recording_mocks([None, None, None], [])
        self.s.dvr_save = Mock()
        self.lookup_interleaving(lambda: self.s.dvr_cancel(self.item["id"]), failure=True)
        self.popen.assert_not_called()
        self.s.time.sleep.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)

    def test_series_deleted_during_lookup_prevents_ffmpeg(self):
        self.item["rule"] = "rule"
        self.s.dvr["series"].append({"id": "rule", "enabled": True})
        self.s.dvr_jobs[self.item["id"]]["plan"] = self.s.recording_plan(self.item)
        self.recording_mocks([None, None, None], [])
        self.s.dvr_save = Mock()
        self.lookup_interleaving(lambda: self.s.series_delete("rule"))
        self.popen.assert_not_called()
        self.assertTrue(self.s.finish_recording.call_args.args[1])
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_deadline_expires_during_lookup_without_launch(self):
        self.recording_mocks([None, None, None], [])
        self.lookup_interleaving(lambda: self.item.update(end=time.time() - 1))
        self.popen.assert_not_called()
        self.assertFalse(self.s.dvr_jobs)

    def test_stale_lookup_worker_cannot_finalize_or_change_replacement(self):
        finish = self.s.finish_recording
        self.recording_mocks([None, None, None], [])
        self.s.finish_recording.side_effect = finish  # exercise the real ownership guard
        old = self.s.dvr_jobs[self.item["id"]]
        new_item = dict(self.item, title="replacement")
        new_owner = {}
        self.s.finalize_playlist = Mock(return_value=None)
        self.s.dvr_save = Mock()
        def replace():
            self.s.release_tuner("recording", self.item["id"], old["claim"])
            token = self.s.claim_tuner("recording", self.item["id"])
            new_owner.update(old, job_token=object(), job=new_item,
                             plan=self.s.recording_plan(new_item), claim=token)
            with self.s.dvr_lock:
                self.s.dvr["items"][:] = [new_item]
                self.s.dvr_jobs[self.item["id"]] = self.s.recs[self.item["id"]] = new_owner
        self.lookup_interleaving(replace)
        self.popen.assert_not_called()
        self.s.finalize_playlist.assert_not_called()
        self.s.dvr_save.assert_not_called()
        self.assertEqual(new_item, dict(self.item, title="replacement"))
        self.assertIs(self.s.recs[self.item["id"]], new_owner)
        self.assertIs(self.s.dvr_jobs[self.item["id"]], new_owner)
        self.assertIn(new_owner["claim"], self.s.tuner_claims)
        self.assertIsNot(old["job_token"], new_owner["job_token"])

    def test_normal_scheduled_startup_and_completion(self):
        finish = self.s.finish_recording
        self.recording_mocks([None, None, None, None], [None, 0])
        old = self.s.recs[self.item["id"]]
        self.s.release_tuner("recording", self.item["id"], old["claim"])
        self.s.dvr_jobs.clear()
        self.s.recs.clear()
        self.item.update(status="scheduled", start=time.time() - 1)
        self.s.threading = SimpleNamespace(Thread=Mock())
        self.s.finish_recording.side_effect = finish
        self.s.recording_storage_problem = Mock(return_value=None)
        self.s.finalize_playlist = Mock(return_value=None)
        self.s.scan_recording = Mock(return_value=(1234, 60))
        self.s.dvr_save = Mock()
        self.s.time.sleep.side_effect = lambda seconds: self.item.update(end=time.time())
        self.s.start_recording(self.item)
        self.assertEqual(self.item["status"], "recording", self.item)
        args = self.s.threading.Thread.call_args.kwargs["args"]
        self.s.run_recording(*args)
        self.assertEqual(self.item["status"], "done")
        self.assertEqual(self.item["dur"], 60)
        self.s.finalize_playlist.assert_called_once()
        self.assertFalse(self.s.dvr_jobs)
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_shutdown_worker_releases_owned_claim_without_launch(self):
        self.recording_mocks([None], [])
        self.s.begin_shutdown()
        self.s.run_recording(self.item)
        self.popen.assert_not_called()
        self.s.finish_recording.assert_not_called()
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_finalization_failure_still_releases_claim(self):
        self.recording_mocks(["drive absent"], [])
        self.s.finish_recording.side_effect = OSError("finalization failed")
        with self.assertRaises(OSError):
            self.s.run_recording(self.item)
        self.assertFalse(self.s.recs)
        self.assertEqual(self.s.tuners_in_use(), 0)

    def test_mount_loss_before_directory_creation(self):
        self.recording_mocks(["drive absent"], [])
        self.s.run_recording(self.item)
        self.s.os.mkdir.assert_not_called()
        self.popen.assert_not_called()

    def test_mount_loss_after_lookup_prevents_writer(self):
        self.recording_mocks([None, None, "drive absent"], [])
        self.s.run_recording(self.item)
        self.popen.assert_not_called()

    def test_retry_checks_mount_and_does_not_relaunch(self):
        self.recording_mocks([None, None, None, "drive absent"], [1])
        self.s.run_recording(self.item)
        self.assertEqual(self.popen.call_count, 1)
        self.assertIn("drive absent", self.s.finish_recording.call_args.args[2])

    def test_disconnect_stops_writer_and_uses_pinned_directory(self):
        self.recording_mocks([None, None, None], [None])
        with patch.object(self.s, "recordings_on_mounted_drive", return_value=False):
            self.s.run_recording(self.item)
        self.stop.assert_called_once_with(self.proc, 15)
        self.assertEqual(self.popen.call_args.kwargs["cwd"], "/proc/self/fd/11")
        self.assertEqual(self.popen.call_args.kwargs["pass_fds"], (11,))
        self.assertEqual(self.s.build_ffmpeg.call_args.args[1], ".")
        self.assertEqual(self.s.finish_recording.call_args.kwargs["outdir"], "/proc/self/fd/11")
        self.assertIn("no longer mounted", self.s.finish_recording.call_args.args[2])

    def test_live_launch_does_not_require_recording_storage(self):
        with patch.object(self.s, "drive_problem", side_effect=AssertionError("DVR check in live path")), \
                patch.object(self.s.shutil, "rmtree"), patch.object(self.s.os, "makedirs"), \
                patch.object(self.s.os, "mkdir"), \
                patch("builtins.open", mock_open()), patch.object(self.s, "build_ffmpeg", return_value=["ffmpeg"]), \
                patch.object(self.s.subprocess, "Popen") as popen:
            self.s.launch("5.1", "http://tuner")
        popen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
