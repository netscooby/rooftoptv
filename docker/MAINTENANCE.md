# Maintain Rooftop TV on Linux Docker

Use this guide for the separate Linux Docker package. Start with the
[installation guide](README.md). Use the
same deployment account, Docker context, Compose project and private setup files
throughout maintenance. Never run the native `install.sh` inside this container.

## Routine checks and shutdown

Run from the active package directory:

```sh
docker compose ps
docker compose logs --tail 100
docker compose exec rooftoptv id
docker compose exec rooftoptv df -h /var/lib/rooftoptv
docker system df
```

Logs and inspection output may contain private addresses and viewing history.
Inspect them privately; do not paste raw output into shared reports.

Before restart, backup, update or storage work, check **Status**, current/scheduled
recordings and MP4 exports. Wait for captures/exports to finish and choose a window
before the next recording. An idle screen alone does not establish idle DVR work.

```sh
docker compose stop
docker compose start --wait
```

`stop` retains the container and volumes. `start` starts that existing container.
`up -d --no-build --wait` creates/reconciles a container from the current Compose
configuration. Use it to apply changed `.env` port/resource values. Do not use
`down --volumes` or volume-pruning commands as routine cleanup; they can delete
the recording library and saved configuration.

The supervisor shuts down both nginx and the backend if either process exits;
Docker's `unless-stopped` policy then restarts the application. A deliberately
stopped container remains stopped until started. The HTTP health check reports
an unhealthy application but does not automatically repair a hung process that
is still running. Host Docker startup must be configured separately; verify
recovery during a planned host reboot before relying on unattended DVR operation.
See [Docker restart policies](https://docs.docker.com/engine/containers/start-containers-automatically/).

## Change a tuner address or server alias

Use Settings to change the tuner address, then restart in an idle window when
requested. Changing `secrets/bootstrap.json` does not replace saved settings.

To add an approved server address/hostname, first make a private configuration
backup. This synthetic example preserves existing aliases and all other settings:

```sh
docker compose exec -T rooftoptv python3 - tv.example.test <<'PY'
import importlib.util
import json
import sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('docker_runtime', '/opt/rooftoptv/docker-runtime.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)
path = Path('/etc/rooftoptv/settings/config.json')
settings = json.loads(path.read_text())
aliases = {runtime.host(value) for value in settings.get('allowed_hosts', [])}
aliases.add(runtime.host(sys.argv[1]))
settings['allowed_hosts'] = sorted(aliases)
runtime.atomic_json(path, settings)
print('Approved server alias saved; restart in an idle window to apply it.')
PY
```

Replace the synthetic hostname with your selected address/name, without a URL or
port. Then use `docker compose restart` in the idle window. nginx regenerates its
Host boundary from the saved configuration on startup. Preserve that configuration
in backups. Changing a bind address in `.env` still requires container recreation;
it does not by itself approve the address in the application.

## Recover a lost Settings password

An operator with Docker access can replace the Settings password without knowing
the old one. Use an interactive terminal; the prompts below do not echo passwords.
Do not add `-T`, put passwords in command arguments, or write them into `.env`.

```sh
docker compose exec rooftoptv python3 -c '
import getpass
import sys
from pathlib import Path
sys.path.insert(0, "/opt/rooftoptv")
from admin_auth import AdminAuth
password = getpass.getpass("New Settings password: ")
confirm = getpass.getpass("Confirm Settings password: ")
if not password or password != confirm:
    raise SystemExit("Enter matching, nonblank passwords; no change saved.")
AdminAuth(Path("/etc/rooftoptv/settings/admin-auth.json")).set_password(password)
print("Settings password replaced. Sign in as admin with the new password.")
'
```

The new credential applies without a service restart. The username stays `admin`;
old browser credentials may need to be cleared or replaced. This changes Settings
protection, not the shared viewer/DVR access model. Re-running setup preserves an
existing saved password; it is not the Docker password-reset procedure.

## Make a private backup

Choose an existing private, persistent backup parent directory outside the package,
source checkout and public/shared folders. Set `ROOFTOPTV_BACKUP_ROOT` to that
directory. Allow space for all recordings and MP4 exports; a second copy on the
same disk does not protect against disk loss. Check idle activity before this block.

```sh
bash <<'SH'
set -euo pipefail
: "${ROOFTOPTV_BACKUP_ROOT:?Set a private persistent backup parent directory}"
test -d "$ROOFTOPTV_BACKUP_ROOT"
umask 077
backup_dir=$(mktemp -d "$ROOFTOPTV_BACKUP_ROOT/rooftoptv-backup-XXXXXXXX")
container_id=$(docker compose ps --quiet rooftoptv)
test -n "$container_id"
image_id=$(docker inspect --format '{{.Image}}' "$container_id")
rollback_image="rooftoptv:rollback-$(date -u +%Y%m%d%H%M%S)"
docker tag "$image_id" "$rollback_image"
printf '%s\n' "$rollback_image" > "$backup_dir/image-tag.txt"
printf '%s\n' "$image_id" > "$backup_dir/image-id.txt"
cp -p .env compose.yaml "$backup_dir/"
cp -a secrets "$backup_dir/"
if [ -f compose.override.yaml ]; then cp -p compose.override.yaml "$backup_dir/"; fi
docker compose config > "$backup_dir/compose.resolved.private.yaml"
docker compose stop
ROOFTOPTV_IMAGE="$rollback_image" docker compose run --rm -T --no-deps --entrypoint tar rooftoptv \
  --exclude=var/lib/rooftoptv/hls -czf - -C / \
  etc/rooftoptv/settings var/lib/rooftoptv > "$backup_dir/volumes.tar.gz"
(cd "$backup_dir" && sha256sum volumes.tar.gz > SHA256SUMS && sha256sum -c SHA256SUMS)
docker compose start --wait
printf 'Private backup directory: %s\n' "$backup_dir"
SH
```

The archive includes configuration, password hashes, DVR state, recordings and
exports. The disposable HLS/guide cache is excluded and can be regenerated.
Retain any additional manually selected Compose files and the matching application
package/source too. If a command fails, the application may remain stopped; fix
the problem before relying on a partial backup, then start the existing container.

The retained image tag protects against rebuilding the default image tag;
it is not an independent image backup. If exact image recovery after host loss
matters, save that image to private storage as well. Retain the matching verified
build package/source, but rebuilding it can pick up changed base-image or OS
dependencies and need not reproduce the old image bytes. Do not run image-pruning
commands that remove the retained rollback image.

## Restore into separate volumes first

Keep the original installation and volumes. Verify the private backup's checksum
with `sha256sum -c SHA256SUMS` in its directory and use only your own trusted backup.
Extract the matching application package into a new directory, then copy the
backup's `.env` and `secrets/` there. Keep site overrides aside until reviewed;
they may publish the original installation's ports.

Use a new, unused Compose project and the retained image. Set
`ROOFTOPTV_BACKUP_DIR` to the particular backup directory created above. These
commands run in the new package directory:

```sh
: "${ROOFTOPTV_BACKUP_DIR:?Set the verified private backup directory}"
restore_project="rooftoptv-restore-$(date -u +%Y%m%d%H%M%S)"
restore_image=$(cat "$ROOFTOPTV_BACKUP_DIR/image-tag.txt")
restore_compose() {
  BIND_ADDRESS=127.0.0.1 WEB_PORT=18118 ROOFTOPTV_IMAGE="$restore_image" \
    docker compose -f compose.yaml -p "$restore_project" "$@"
}
docker image inspect "$restore_image" >/dev/null
for volume in "${restore_project}_config" "${restore_project}_data"; do
  if docker volume inspect "$volume" >/dev/null 2>&1; then
    echo 'Choose a new restore project; an existing volume must not be overwritten.' >&2
    exit 1
  fi
done
restore_compose run --rm -T --no-deps --entrypoint tar rooftoptv \
  -xzf - -C / --no-same-owner < "$ROOFTOPTV_BACKUP_DIR/volumes.tar.gz"
```

This restores into new named volumes and does not start the application. Compare
the restored configuration, DVR entries and media with the private backup before
activation. Schedule a maintenance window for a full startup check: restored
scheduled jobs and series rules are live and can allocate tuners. Stop the
original instance first and do not run both schedulers against the same intended
workload. In a window with no recordings/exports due, start the restored copy:

```sh
restore_compose up -d --no-build --wait
restore_compose ps
```

Check `http://127.0.0.1:18118` on the Linux host, or use a private tunnel. Verify
Settings, completed recordings and representative media playback. Stop the test
copy with `restore_compose stop` before restarting the original. Keep original
volumes until restored settings and recordings work. Restore source/data into a
later version only after checking data-format compatibility. Interrupted active
recordings can require additional recovery steps.

## Update and roll back

Back up the idle installation and retain its image **before** building an update.
Obtain and verify a new Docker bundle and extract it into a new directory using
the [installation procedure](README.md#get-and-verify-the-bundle).
Copy only the retained `.env`, `secrets/`, and reviewed local override files into
the new package. Keep the same Docker context and Compose project name so the
existing named volumes are selected. Do not copy old application payloads.

Stop the old instance in the maintenance window. In the new package directory:

```sh
docker compose config --quiet
docker compose build
docker compose up -d --no-build --wait
docker compose ps
```

The default image tag is `rooftoptv:docker-dev`. If `.env` selects a custom
`ROOFTOPTV_IMAGE`, choose a new update tag; never build over a retained rollback
tag. Verify guide/Settings, saved passwords, DVR/library counts, media playback
and idle Status. Keep the previous package, image and backup until the updated installation works.

To roll application files back, set `ROOFTOPTV_IMAGE` in the active `.env` to the
retained tag recorded in `image-tag.txt`, then run in an idle window:

```sh
docker compose up -d --no-build --wait
```

Use the matching prior Compose configuration if it changed. An image rollback
does not undo data written by a newer version. Restore matching data into separate
volumes if necessary, rather than deleting or overwriting the only working copy.
Check the release notes for data-format compatibility before rollback. Moving
from native installation to Docker requires a separate backup and restore.

## Inspect DVR state after a save error

Check [DVR save errors](../docs/MAINTENANCE.md#dvr-save-errors) before retrying.
Wait for recordings and exports to finish, make a [private backup](#make-a-private-backup)
and stop the container. From the active package directory, list the state and
recovery files in the data volume:

```sh
docker compose stop
docker compose run --rm -T --no-deps --entrypoint sh rooftoptv -c 'ls -l /var/lib/rooftoptv/dvr.json*'
```

Replace the example filename below with the exact copy named in the warning
or logs. Compare the files privately. The command reads both files without
starting the scheduler. A damaged file may fail JSON parsing.

```sh
docker compose run --rm -T --no-deps --entrypoint python3 rooftoptv - dvr.json.rollback-SUFFIX <<'PY'
import difflib, json, sys
from pathlib import Path
root = Path('/var/lib/rooftoptv')
def lines(name):
    return json.dumps(json.loads((root / name).read_text()), indent=2, sort_keys=True).splitlines()
for line in difflib.unified_diff(lines(sys.argv[1]), lines('dvr.json'), lineterm=''):
    print(line)
PY
```

Keep newer bookings and verify the intended state before restarting with
`docker compose start --wait`. For a damaged state file, use the
[recovery reference](../docs/MAINTENANCE.md#dvr-state-could-not-be-loaded)
and [restore into separate volumes](#restore-into-separate-volumes-first).

## Troubleshooting

| Symptom | Check and next action |
| --- | --- |
| Docker permission/connection error | Confirm the intended account and `docker context show`. Ask the administrator to prepare access; never use a world-writable socket. |
| Port already allocated | Inspect the host listener and choose another `WEB_PORT` in `.env`; recreate in an idle window. Do not stop an unrelated application. |
| HTTP 403 by server name/address | Confirm the published bind address and saved `allowed_hosts`. Add the intended alias with the procedure above; keep Host/Origin checks enabled. |
| Settings asks for a password or returns 401 | Use username `admin`; reset the password through the operator procedure if lost. |
| Guide/tuner unavailable | Confirm the tuner is reachable from Docker; prefer its reserved IP over unreliable multicast names. Check metadata and streaming reachability, not just the web port. |
| Healthy status but playback fails | Health checks HTTP only. Check physical tuner capacity, reception, codecs, CPU and logs; begin with an unencrypted ATSC 1.0 station. |
| Container restarts or stays unhealthy | Read `docker compose logs --tail 100`; check setup-file syntax, saved paths, named-volume ownership, free space and image/source provenance. |
| DVR recovery or save warning | [Inspect the state and retained copies](#inspect-dvr-state-after-a-save-error) before retrying. |
| Recording refused or export fails | Check data-volume space and inodes. The 5 GB default guard and export-space budget still apply. Remove recordings through the application only after deciding what to retain. |
| Read-only or permission error | Application files are intentionally read-only. Writable data belongs in its named volumes; verify UID/GID 10001 and the correct project/context. Avoid blanket chmod/chown fixes. |
| Settings change appears ignored | Restart when marked necessary. Bootstrap changes and repeated setup do not overwrite saved configuration. Recreate for Compose/environment changes. |
| Library seems empty after recreation | Stop and check project/context/volume selection. A new project or different Docker engine has a separate store; do not initialize over the original data. |
| Does not return after reboot | Check the host Docker service and whether the container was deliberately stopped. Test unattended startup for the actual host. |

Windows Docker Desktop is not a recommended server installation.

## Uninstall

Back up the configuration and data volumes first. From the package directory,
run `docker compose down` to remove the container and its project network while
retaining named volumes. Keep `.env`, `secrets/`, retained images and backups for
recovery. Avoid `--volumes` and volume-pruning commands unless you deliberately
intend to delete the saved configuration and recording library.
