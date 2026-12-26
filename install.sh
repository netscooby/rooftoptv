#!/usr/bin/env bash
# Install/update Rooftop TV only. Host drivers and device passthrough belong to the admin.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
UNATTENDED=0
INSTALL_MISSING=0
PREFLIGHT_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --unattended) UNATTENDED=1 ;;
    --install-deps) INSTALL_MISSING=1 ;;
    --preflight) PREFLIGHT_ONLY=1 ;;
    --help) echo 'Usage: sudo ./install.sh [--preflight] [--unattended] [--install-deps]'; exit 0 ;;
    *) echo "ERROR: unknown option $arg" >&2; exit 2 ;;
  esac
done
fail() { echo "FAIL [installer] ERROR: $*" >&2; exit 1; }
# Managed files: source|destination|owner|group|mode|required-or-optional|template.
# @stage entries are generated; @web uses the configured web root.
managed_files=(
  '@stage/nginx|/etc/nginx/sites-available/rooftoptv|root|root|644|required|server/rooftoptv.nginx.conf'
  '@stage/config.json|/etc/rooftoptv/settings/config.json|rooftoptv|rooftoptv|640|required|server/config.json'
  'server/server.py|/opt/rooftoptv/server.py|root|root|755|required'
  'server/nextgen.py|/opt/rooftoptv/nextgen.py|root|root|644|required'
  'server/install-support.py|/opt/rooftoptv/install-support.py|root|root|644|required'
  'server/storage_rules.py|/opt/rooftoptv/storage_rules.py|root|root|644|required'
  'server/prepare-recording-folder.py|/opt/rooftoptv/prepare-recording-folder.py|root|root|644|required'
  'server/preflight.py|/opt/rooftoptv/preflight.py|root|root|644|required'
  'server/media_security.py|/opt/rooftoptv/media_security.py|root|root|644|required'
  'server/capture.py|/opt/rooftoptv/capture.py|root|root|644|required'
  'server/commercials.py|/opt/rooftoptv/commercials.py|root|root|644|required'
  'server/commercial_detector.py|/opt/rooftoptv/commercial_detector.py|root|root|644|required'
  'server/hdhr_web.py|/opt/rooftoptv/hdhr_web.py|root|root|644|required'
  'server/admin_auth.py|/opt/rooftoptv/admin_auth.py|root|root|644|required'
  'tools/hdhr/hdhr_common.py|/opt/rooftoptv/hdhr_common.py|root|root|644|required'
  'tools/hdhr/hdhr_signal_scan.py|/opt/rooftoptv/hdhr_signal_scan.py|root|root|644|required'
  'tools/hdhr/hdhr_tuner_monitor.py|/opt/rooftoptv/hdhr_tuner_monitor.py|root|root|644|required'
  'web/index.html|@web/index.html|root|root|644|required'
  'web/brand-mark.svg|@web/brand-mark.svg|root|root|644|required'
  'web/hls.min.js|@web/hls.min.js|root|root|644|required'
  'web/hls.LICENSE.txt|@web/hls.LICENSE.txt|root|root|644|required'
  'web/status.html|@web/status.html|root|root|644|required'
  'web/config.html|@web/config.html|root|root|644|required'
  'web/hdhr-monitor.html|@web/hdhr-monitor.html|root|root|644|required'
  'web/hdhr-scan.html|@web/hdhr-scan.html|root|root|644|required'
  'web/hdhr.css|@web/hdhr.css|root|root|644|required'
  'web/hdhr.js|@web/hdhr.js|root|root|644|required'
  'web/antenna.html|@web/antenna.html|root|root|644|required'
  'web/antenna.css|@web/antenna.css|root|root|644|required'
  'web/antenna.js|@web/antenna.js|root|root|644|required'
  'server/rooftoptv.service|/etc/systemd/system/rooftoptv.service|root|root|644|required'
  'web/config.html|/opt/rooftoptv/config.html|root|root|644|required'
  '@stage/recording-folders.json|/etc/rooftoptv/recording-folders.json|root|root|644|required'
  '@stage/sudoers|/etc/sudoers.d/rooftoptv-recording-folder|root|root|440|required'
  '@stage/admin-auth.json|/etc/rooftoptv/settings/admin-auth.json|rooftoptv|rooftoptv|600|optional'
  'rooftoptv.apk|@web/rooftoptv.apk|root|root|644|optional'
  '@source|@web/@source_name|root|root|644|optional'
)
# Python is needed to inspect JSON precedence and the actual plan safely. Do not
# bootstrap packages before we can validate that plan and protected storage.
command -v python3 >/dev/null || fail 'Python 3.9+ is required to inspect the install plan. Install python3 first; no packages or paths were changed.'
python3 -B -c 'import sys,ssl,http.server,xml.etree.ElementTree; assert sys.version_info >= (3,9), "Python 3.9+ required"' || fail 'Python 3.9+ with SSL/HTTP/XML is required for preflight; no changes made.'
preflight_args=()
[ "$INSTALL_MISSING" = 0 ] || preflight_args+=(--install-deps)
[ "$UNATTENDED" = 0 ] || preflight_args+=(--unattended)
if [ "$PREFLIGHT_ONLY" = 1 ]; then
  python3 -B server/preflight.py --stage plan "${preflight_args[@]}"
  exit $?
fi
[ "$(id -u)" = 0 ] || fail 'Run as root (sudo ./install.sh).'

# Check all runtime dependencies before changing the deployment. No GPU packages.
nginx_preexisting=0
if command -v nginx >/dev/null || { command -v dpkg-query >/dev/null && [ "$(dpkg-query -W -f='${Status}' nginx 2>/dev/null)" = "install ok installed" ]; }; then
  nginx_preexisting=1
fi
missing=()
for pair in python3:python3 nginx:nginx ffmpeg:ffmpeg ffprobe:ffmpeg comskip:comskip runuser:util-linux mountpoint:util-linux findmnt:util-linux nsenter:util-linux ss:iproute2 sudo:sudo visudo:sudo setfacl:acl getfacl:acl \
            systemctl:systemd getent:libc-bin useradd:passwd groupadd:passwd usermod:passwd \
            install:coreutils timeout:coreutils mktemp:coreutils cp:coreutils ln:coreutils \
            id:coreutils dirname:coreutils tr:coreutils stat:coreutils rm:coreutils touch:coreutils chmod:coreutils; do
  command -v "${pair%%:*}" >/dev/null || missing+=("${pair#*:}")
done
if command -v python3 >/dev/null; then
  python3 -c 'import sys; assert sys.version_info >= (3,9), "Python 3.9+ required"; import ssl, http.server, xml.etree.ElementTree' || fail 'Python 3.9+ with SSL/XML stdlib is required.'
  python3 -c 'import ssl; assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0' 2>/dev/null || missing+=(ca-certificates)
fi
if [ "${#missing[@]}" -gt 0 ]; then
  echo "Missing required packages: ${missing[*]}"
  if [ "$INSTALL_MISSING" = 0 ] && [ "$UNATTENDED" = 0 ] && [ -t 0 ]; then
    read -r -p 'Install these packages with apt-get? [y/N] ' answer
    case "$answer" in y|Y|yes|YES) INSTALL_MISSING=1 ;; esac
  fi
fi
preflight_args=()
[ "$INSTALL_MISSING" = 0 ] || preflight_args+=(--install-deps)
[ "$UNATTENDED" = 0 ] || preflight_args+=(--unattended)
# Stage 1 must finish before apt, account/group creation or directory writes.
python3 -B server/preflight.py --stage plan "${preflight_args[@]}" || fail 'Preflight blockers; deployment unchanged.'
if [ "${#missing[@]}" -gt 0 ]; then
  [ "$INSTALL_MISSING" = 1 ] || fail 'Install the listed packages first, or explicitly use --install-deps. Deployment unchanged.'
  [ -r /etc/os-release ] || fail 'Unknown distribution; install dependencies manually.'
  . /etc/os-release
  case "${ID:-}" in debian|ubuntu) ;; *) fail 'Automatic dependency installation supports Debian/Ubuntu only; install dependencies manually.' ;; esac
  command -v apt-get >/dev/null || fail 'apt-get unavailable; install dependencies manually.'
  apt-get update
  apt-get install -y "${missing[@]}"
  # Only remove the welcome site supplied by this dependency installation.
  if [ "$nginx_preexisting" = 0 ] && [[ " ${missing[*]} " = *" nginx "* ]]; then
    rm -f -- /etc/nginx/sites-enabled/default
  fi
fi
for cmd in python3 nginx ffmpeg ffprobe comskip runuser mountpoint findmnt nsenter ss sudo visudo setfacl getfacl systemctl getent useradd groupadd usermod install timeout mktemp cp ln id dirname tr stat rm touch chmod; do
  command -v "$cmd" >/dev/null || fail "Required command still missing: $cmd"
done
python3 - <<'PYTRUST'
import os,stat
for path in ('/opt', '/opt/rooftoptv', '/etc', '/etc/rooftoptv', '/etc/sudoers.d'):
    if os.path.lexists(path):
        info=os.lstat(path)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise SystemExit('ERROR: privileged helper requires a root-owned directory without group/other write access: '+path)
path='/etc/rooftoptv/recording-folders.json'
if os.path.lexists(path):
    info=os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise SystemExit('ERROR: existing recording-folder policy must be a root-owned regular file without group/other write access: '+path)
PYTRUST
python3 -c 'import sys,ssl; assert sys.version_info >= (3,9); assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0' || fail 'Python/CA certificate verification failed.'
systemctl show-environment >/dev/null || fail 'A running systemd is required (including inside a container).'
python_sources=()
for entry in "${managed_files[@]}"; do
  IFS='|' read -r file destination owner group mode requirement template <<< "$entry"
  [ -z "$template" ] || file="$template"
  [[ "$file" = @* || "$requirement" = optional ]] && continue
  [ -r "$file" ] || fail "Incomplete install package: $file"
  [[ "$file" != *.py ]] || python_sources+=("$file")
done
python3 -c 'import ast,sys; [ast.parse(open(p).read()) for p in sys.argv[1:]]' "${python_sources[@]}"
plan=$(python3 server/install-support.py plan)
mapfile -t paths < <(PLAN="$plan" python3 -c 'import json,os; p=json.loads(os.environ["PLAN"]); print("\n".join(str(p[k]) for k in ("rec","mount","hls","state_parent","state","require_mount","webroot")))')
REC="${paths[0]}"; REC_MOUNT="${paths[1]}"; HLS="${paths[2]}"; STATE_DIR="${paths[3]}"; STATE="${paths[4]}"
REQUIRE_MOUNT="${paths[5]}"
WEBROOT="${paths[6]}"
check_mount() {
  if [ "$REQUIRE_MOUNT" = True ]; then
    [ -n "$REC_MOUNT" ] || fail 'A mount point is required when mount protection is enabled.'
    findmnt -rn --mountpoint "$REC_MOUNT" --output TARGET >/dev/null || fail "recordings drive is not mounted at $REC_MOUNT; DVR remains protected. Deployment unchanged."
    # Catch nested mounts/symlinks onto another filesystem, including before
    # creating a missing recordings folder. Never create through a lost mount.
    REC="$REC" REC_MOUNT="$REC_MOUNT" python3 - <<'PYFS' || fail 'Recordings folder must be on the required mounted filesystem.'
import os
probe=os.path.realpath(os.environ['REC'])
while not os.path.exists(probe):
    probe=os.path.dirname(probe)
if os.stat(probe).st_dev != os.stat(os.environ['REC_MOUNT']).st_dev:
    raise SystemExit(1)
PYFS
  fi
}
check_mount
getent group rooftoptv >/dev/null || groupadd --system rooftoptv
id rooftoptv >/dev/null 2>&1 || useradd --system --gid rooftoptv --home /var/lib/rooftoptv --shell /usr/sbin/nologin rooftoptv
[ "$(id -u rooftoptv)" != 0 ] || fail 'Refusing to run Rooftop TV with a root-UID service account.'
# Existing groups only; absent render/video groups must not prevent software use.
for group in render video; do
  if getent group "$group" >/dev/null; then usermod -a -G "$group" rooftoptv; fi
done
device=$(PLAN="$plan" python3 -c 'import json,os; print(json.loads(os.environ["PLAN"])["config"].get("vaapi_device","/dev/dri/renderD128"))')
device_group=$(stat -c %G "$device" 2>/dev/null || true)
if [ -n "$device_group" ] && [ "$device_group" != root ] && getent group "$device_group" >/dev/null; then
  usermod -a -G "$device_group" rooftoptv
fi
check_mount
# Never recursively chown shared storage or change existing app-directory modes.
for directory in /var/lib/rooftoptv "$HLS" "$STATE_DIR" "$REC"; do
  [ -e "$directory" ] || install -d -o rooftoptv -g rooftoptv -m 755 "$directory"
  if [ ! -d "$directory" ] || ! runuser -u rooftoptv -- test -r "$directory" || ! runuser -u rooftoptv -- test -w "$directory" || ! runuser -u rooftoptv -- test -x "$directory"; then
    printf 'Inspect: sudo namei -l %q\n' "$directory" >&2
    printf 'For a dedicated Rooftop TV directory, correct only this directory (no -R): sudo chown rooftoptv:rooftoptv -- %q && sudo chmod u+rwx -- %q\n' "$directory" "$directory" >&2
    echo 'For shared/custom storage, grant the service account write/traverse access using the intended group or ACL instead. Correct ancestor traversal permissions shown by namei; never recursively chown the shared mount or existing data.' >&2
    fail "rooftoptv needs write and directory traversal access to $directory; existing ownership and permissions were left unchanged."
  fi
done
# An optional XMLTV producer may own this directory; Rooftop TV only reads it.
[ -e /var/lib/rooftoptv/guide ] || install -d -o rooftoptv -g rooftoptv -m 755 /var/lib/rooftoptv/guide
if [ -e "$STATE" ]; then
  runuser -u rooftoptv -- test -r "$STATE" && runuser -u rooftoptv -- test -w "$STATE" || fail "Service account cannot read/write existing DVR state: $STATE"
fi
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
if [ "$UNATTENDED" = 0 ] && [ -t 0 ]; then
  python3 -B server/admin_auth.py --prompt "$stage/admin-auth.json" --existing /etc/rooftoptv/settings/admin-auth.json --owner-uid "$(id -u rooftoptv)" || fail 'Admin password setup failed; deployment files unchanged.'
fi
PLAN="$plan" STAGE="$stage" python3 - <<'PY'
import json,os
from pathlib import Path
p=json.loads(os.environ['PLAN']); d=Path(os.environ['STAGE'])
(d/'config.json').write_text(json.dumps(p['config'],indent=2)+'\n')
(d/'nginx').write_text(p['nginx'])
# Retain administrator-approved locations on upgrades. Never trust the
# service-editable application config as an ongoing privilege allowlist.
policy=Path('/etc/rooftoptv/recording-folders.json')
locations=[dict(path=p['rec'],require_mount=p['require_mount'],mount=p['mount'])]
original=policy.read_text() if policy.exists() else None
current=json.loads(original) if original else dict(locations=locations, forbidden=[p['hls'],p['state_parent']+'/guide',p['state']])
old=current.get('application_exclusions',[])
merged=sorted(set(old) | set(p.get('migrated_exclusions',[])))
if merged: current['application_exclusions']=merged
(d/'recording-folders.json').write_text(original if original and merged==old else json.dumps(current,indent=2)+'\n')
(d/'sudoers').write_text('rooftoptv ALL=(root) NOPASSWD: /usr/bin/python3 -I /opt/rooftoptv/prepare-recording-folder.py\n')
PY
visudo -cf "$stage/sudoers" || fail 'Recording folder sudo policy is invalid.'
for directory in /opt/rooftoptv /etc/rooftoptv /etc/sudoers.d "$WEBROOT" /etc/nginx/sites-available /etc/nginx/sites-enabled; do
  [ -d "$directory" ] || install -d -m 755 "$directory"
done
# Resolve the same manifest for publication, access checks and rollback.
packaged_source_name=$(sed -nE 's@.*href="/(rooftoptv-source-[[:alnum:]_.-]+[.]tar[.]gz)".*@\1@p' web/config.html)
sources=(); targets=(); owners=(); groups=(); modes=()
for entry in "${managed_files[@]}"; do
  IFS='|' read -r source target owner group mode requirement template <<< "$entry"
  case "$source" in
    @stage/*) source="$stage/${source#@stage/}" ;;
    @source) [ -n "$packaged_source_name" ] || continue; source="web/$packaged_source_name" ;;
  esac
  if [[ "$target" = @web/* ]]; then target="$WEBROOT/${target#@web/}"; fi
  if [[ "$target" = */@source_name ]]; then target="${target%/@source_name}/$packaged_source_name"; fi
  if [ "$requirement" = optional ] && [ ! -f "$source" ]; then continue; fi
  [ -r "$source" ] || fail "Incomplete install package: $source"
  for existing in "${targets[@]}"; do
    [ "$existing" != "$target" ] || fail "Duplicate managed destination: $target"
  done
  sources+=("$source"); targets+=("$target"); owners+=("$owner"); groups+=("$group"); modes+=("$mode")
done
fresh=1; [ ! -f /etc/rooftoptv/config.json ] || fresh=0
was_active=0; systemctl is-active --quiet rooftoptv && was_active=1
was_enabled=0; systemctl is-enabled --quiet rooftoptv && was_enabled=1
nginx_active=0; systemctl is-active --quiet nginx && nginx_active=1
install -d -m 700 /var/backups/rooftoptv
backup=$(mktemp -d /var/backups/rooftoptv/install-XXXXXXXX)
chmod 700 "$backup"
rollback="$backup/rollback.sh"
printf '#!/usr/bin/env bash\nset -euo pipefail\n' > "$rollback"
printf 'if [ -e %q ]; then systemctl stop rooftoptv; fi\n' "$backup/activated" >> "$rollback"
all_targets=( "${targets[@]}" /etc/nginx/sites-enabled/rooftoptv /etc/rooftoptv/config.json )
for i in "${!all_targets[@]}"; do
  target="${all_targets[$i]}"
  if [ -e "$target" ] || [ -L "$target" ]; then
    cp -a -- "$target" "$backup/$i"
    printf 'rm -f -- %q\ncp -a -- %q %q\n' "$target" "$backup/$i" "$target" >> "$rollback"
  else
    printf 'rm -f -- %q\n' "$target" >> "$rollback"
  fi
done
printf 'systemctl daemon-reload\n' >> "$rollback"
printf 'if [ -e %q ]; then\n' "$backup/activated" >> "$rollback"
if [ "$was_enabled" = 0 ]; then printf 'systemctl disable rooftoptv || true\n' >> "$rollback"; fi
printf 'nginx -t\n' >> "$rollback"
if [ "$nginx_active" = 1 ]; then printf 'systemctl reload nginx\n' >> "$rollback"; else printf 'systemctl stop nginx\n' >> "$rollback"; fi
if [ "$was_active" = 1 ]; then printf 'if [ -e %q ]; then systemctl start rooftoptv; fi\n' "$backup/activated" >> "$rollback"; fi
printf 'fi\n' >> "$rollback"
chmod 700 "$rollback"
on_exit() {
  status=$?
  trap - EXIT
  if [ "$status" != 0 ]; then
    echo "ERROR: installation failed; restoring deployment from $backup" >&2
    if ! bash "$rollback"; then echo "ERROR: automatic rollback incomplete. Run sudo bash $rollback after correcting validation." >&2; fi
  fi
  rm -rf -- "$stage"
  exit "$status"
}
trap on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
# Validate in the full host configuration before backend/config/Web replacement.
install -m 644 "$stage/nginx" /etc/nginx/sites-available/rooftoptv
ln -sfn /etc/nginx/sites-available/rooftoptv /etc/nginx/sites-enabled/rooftoptv
nginx -t || fail 'nginx validation failed; previous site will be restored. Services were not restarted.'
check_mount
# Publish migrated exclusions before a new privileged helper can be invoked.
if [ -L /etc/rooftoptv/settings ]; then fail 'Settings directory must not be a symlink.'; fi
install -d -o rooftoptv -g rooftoptv -m 750 /etc/rooftoptv/settings
ordered_targets=()
for i in "${!targets[@]}"; do
  [ "${targets[$i]}" != /etc/rooftoptv/recording-folders.json ] || ordered_targets+=("$i")
done
for i in "${!targets[@]}"; do
  [ "${targets[$i]}" = /etc/rooftoptv/recording-folders.json ] || ordered_targets+=("$i")
done
for i in "${ordered_targets[@]}"; do
  [ "$i" != 0 ] || continue
  install -o "${owners[$i]}" -g "${groups[$i]}" -m "${modes[$i]}" "${sources[$i]}" "${targets[$i]}"
done
ln -sfn /etc/rooftoptv/settings/config.json /etc/rooftoptv/config.json
runuser -u rooftoptv -- test -r /opt/rooftoptv/server.py
runuser -u rooftoptv -- test -w /etc/rooftoptv/config.json
runuser -u rooftoptv -- test -r "$WEBROOT/index.html"
nginx_user=$(nginx -T 2>/dev/null | python3 -c 'import re,sys; m=re.search(r"^\s*user\s+(\S+?)(?:\s+\S+)?;",sys.stdin.read(),re.M); print(m[1] if m else "nobody")')
for directory in "$HLS" "$WEBROOT"; do
  runuser -u "$nginx_user" -- test -x "$directory" || fail "nginx account $nginx_user cannot traverse $directory; grant access without changing shared storage ownership."
done
runuser -u "$nginx_user" -- test -r "$WEBROOT/index.html" || fail 'nginx cannot read the installed Web UI.'
# Check every advertised streaming hostname as the service account on every install.
names_status=0
runuser -u rooftoptv -- timeout 60 python3 /opt/rooftoptv/install-support.py streaming-names || names_status=$?
if [ "$names_status" = 2 ] && [ "$INSTALL_MISSING" = 1 ]; then
  if [ -r /etc/os-release ]; then
    . /etc/os-release
    case "${ID:-}" in
      debian|ubuntu)
        apt-get update
        apt-get install -y avahi-daemon libnss-mdns
        systemctl enable --now avahi-daemon
        runuser -u rooftoptv -- timeout 60 python3 /opt/rooftoptv/install-support.py streaming-names || echo 'WARNING: streaming name resolution still fails; follow the advertised-host diagnostic before playback.'
        ;;
      *) echo 'WARNING: configure mDNS or DNS manually on this distribution.' ;;
    esac
  fi
elif [ "$names_status" != 0 ]; then
  echo 'WARNING: streaming hostname preflight did not pass; resolve the diagnostic before playback. Use --install-deps for unresolved .local names on Debian/Ubuntu.'
fi
# Stage 2 verifies the provisioned files, guest mounts and actual selected encoder
# as the service account. Failure restores deployment files before activation.
systemctl daemon-reload
runuser -u rooftoptv -- python3 -B /opt/rooftoptv/admin_auth.py --check /etc/rooftoptv/settings/admin-auth.json || fail 'Admin authentication is not safely readable by the service; activation blocked.'
python3 -B server/preflight.py --stage installed || fail 'Installed preflight failed; service activation blocked.'
if [ "$fresh" = 1 ]; then
  runuser -u rooftoptv -- timeout 150 python3 /opt/rooftoptv/install-support.py guide || echo 'WARNING: initial guide attempt timed out; runtime will retry without reinstalling.'
fi
nginx -t
check_mount
echo 'Activation restarts Rooftop TV: active viewing and recording captures will be interrupted.'
touch "$backup/activated"
systemctl enable rooftoptv
if [ "$nginx_active" = 1 ]; then systemctl reload nginx; else systemctl start nginx; fi
systemctl restart rooftoptv
systemctl is-active --quiet rooftoptv || fail 'Rooftop TV did not become active.'
runuser -u rooftoptv -- python3 /opt/rooftoptv/install-support.py health
trap - EXIT INT TERM
rm -rf -- "$stage"
echo "Done. Default Web port 8108 (existing listen directives retained). Backup/rollback: sudo bash $rollback"
