# Rooftop TV on Linux Docker

Use this guide with the separate Linux Docker package. The application runs as
a non-root user without privileged mode. For native Linux installation, see
[Install](../docs/INSTALL.md). Existing server data is not migrated automatically.

## Configuration covered by this guide

Use x86-64 Linux with Docker Engine and CPU encoding. GPU encoding, NextGen
tools and external recording mounts are outside this documented configuration.

## Requirements

| Item | What to prepare |
| --- | --- |
| Host | Linux with working Docker Engine and the Compose plugin. Ubuntu 24.04 x86-64 is the tested baseline. |
| LXC | The hypervisor must already permit Docker nesting. The application installer does not change guest mappings or security policy. |
| Host tools | Python 3.9+, Bash, tar, gzip, curl, and sha256sum. |
| Resources | The Compose defaults are four CPUs and 4 GiB RAM. These are limits, not a guarantee of four simultaneous software encodes. |
| Storage | Local Docker storage with space for images, timeshift, recordings, exports and backups. Named volumes use the Docker host's disk. |
| Network | A trusted LAN or private VPN, a reachable HDHomeRun with channels already scanned, and an available TCP web port. |
| Client | A browser or compatible Android client that can reach the Linux host's published web port. |

At the default full-quality video/audio rates, allow approximately 2.8 GB per
recording hour before overhead. Two hours of rewind can consume about 5.6 GB per
distinct full-quality capture. Add the OS, images, exports and a separate backup
budget. The default recording guard requires 5 GB free; it is not automatic
recording deletion or a limit on live-buffer growth.

### Administrator access versus application privileges

An administrator prepares the Linux host and Docker access once. Use Docker's
[Ubuntu installation instructions](https://docs.docker.com/engine/install/ubuntu/)
or its instructions for your distribution. Check the installed tools:

```sh
docker version
docker compose version
python3 --version
docker info
```

Use the same intended account and Docker context throughout installation and
maintenance. A standard Docker engine normally runs as root. Docker-group access
grants root-equivalent host control; it is not an unprivileged account boundary.
See [Docker's post-installation guidance](https://docs.docker.com/engine/install/linux-postinstall/).
Do not make its socket world-writable or mount it into the application.

Inside the application container, nginx and the backend run as UID/GID 10001,
with all Linux capabilities dropped, no-new-privileges, a read-only root filesystem
and a temporary noexec filesystem. They use neither systemd nor privileged mode.
Only the public web listener is published; the backend stays on loopback.

Use a standard rootful Docker engine with a non-root application container.
Rootless Docker is outside this configuration.

## Get and verify the bundle

Download the Docker archive and its matching checksum from
[releases](https://github.com/netscooby/rooftoptv/releases). Checksums detect changed transfer bytes; they
do not establish an unknown distributor's identity.

For a bundle named `rooftoptv-docker-dev.tar.gz`, place its matching `.sha256` file
beside it. Run from that directory:

```sh
bash <<'SH'
set -euo pipefail
archive="$PWD/rooftoptv-docker-dev.tar.gz"
sha256sum -c "$archive.sha256"
workdir=$(mktemp -d "$PWD/rooftoptv-unpack-XXXXXXXX")
tar -xzf "$archive" -C "$workdir"
printf 'Package directory: %s\n' "$workdir/rooftoptv-docker-dev"
SH
```

Use the actual supplied filename if different. Stop on a checksum error. Enter the
printed package directory before continuing; never extract over an older package.

To build the package yourself, see the
[source-build guide](https://github.com/netscooby/rooftoptv/blob/main/docs/BUILD.md).

## Install and start

In the extracted package directory:

```sh
./setup.sh
docker compose config --quiet
docker compose up -d --build --wait
```

Setup asks for:

- The tuner's reserved IP address or a DNS name that resolves from the container.
  Start with its reserved IP if multicast `.local` names are unreliable.
- Every server IP address or DNS name clients will use. Enter hostnames/addresses
  without `http://`, a path or port; these become approved Host-header aliases.
- An optional Settings password for username `admin`. On a shared trusted network,
  setting one helps protect configuration changes. Viewing and DVR remain shared.

The default published port is **8118**; use `http://<SERVER_ADDRESS>:8118`.
The container's nginx port remains 8108 and its private backend remains 8109.
Only the host-side published port belongs in the client URL.

For unattended first setup, these addresses are synthetic examples:

```sh
./setup.sh --unattended --tuner 192.0.2.100 --host 192.0.2.20 --host tv.example.test --port 8118
docker compose up -d --build --wait
```

Unattended setup initially leaves Settings protection off; add a password in
Settings afterward. Use HTTPS or a VPN for password transport. The package does
not configure TLS, individual viewer accounts or per-user recording permissions.

Keep `secrets/bootstrap.json` and `.env` private and retain them during updates.
The bootstrap contains initial settings and, if chosen, a salted password hash.
Its private host directory protects it; do not broaden that directory's access.
Re-running setup preserves existing files. Once initialized, saved configuration
and rotated passwords in the config volume take precedence over bootstrap values.

### Listener and resource choices

Initial setup accepts `--bind` to select the Linux interface address, or
`--bind 127.0.0.1` for access through a local browser/SSH tunnel. The default
`0.0.0.0` binds all IPv4 interfaces. Keep access restricted to the intended LAN or
VPN. Docker-published ports can bypass some host firewall rules; review the
[Docker firewall guidance](https://docs.docker.com/engine/install/ubuntu/#firewall-limitations).
Do not add public router port forwarding.

The `.env` controls the host listener and optional resource limits:

```dotenv
WEB_PORT=8118
BIND_ADDRESS=0.0.0.0
ROOFTOPTV_CPUS=4
ROOFTOPTV_MEMORY=4g
```

For an existing installation, edit `.env` in place to change these values;
re-running setup with different flags does not overwrite an existing setup.
After checking for active work, apply Compose changes with
`docker compose up -d --no-build --wait`. `docker compose restart` alone does not
recreate a container with changed port mappings or limits.

## Verify the installation

```sh
docker compose ps
docker compose logs --tail 80
curl -fsS http://127.0.0.1:8118/api/info
```

Use your bound address/port if loopback is not bound. A healthy status verifies
nginx-to-backend HTTP health; it does not establish tuner reception or decoded
playback. In the browser:

1. Open the guide and Settings. Confirm the tuner address and CPU encoding.
2. Play an ordinary, unencrypted ATSC 1.0 station. Confirm moving video and audio.
3. Test pause, rewind and Live, then stop playback.
4. Make a short test recording; stop it and play it from the completed library.
5. Check Status and recording/export activity afterward. Add Multiview only after
   single-channel playback works and spare tuners/CPU are available.

Clients use the host address and published port, never a Docker-internal address.
The image includes a matching source download linked from Settings.
It does not include an Android APK. Compose builds the image locally.

## Storage and settings

| Location | Purpose | Retained after recreation? |
| --- | --- | --- |
| Config volume: `/etc/rooftoptv/settings` | Saved configuration and Settings password hash | Yes |
| Data volume: `/var/lib/rooftoptv` | DVR state, recordings, exports and guide/timeshift data | Yes |
| `/var/lib/rooftoptv/recordings` | Default recording folder within the data volume | Yes |
| Host `secrets/` and `.env` | Initial setup and host listener/resource settings | Keep with private backups |
| Container root and `/tmp` | Application files and disposable runtime files | Replaced/discarded |

Fresh named volumes inherit the image's application ownership. No installer needs
to run inside the container. Keep the default Compose project name
`rooftoptv-docker-dev` and the same Docker context: they select the image and volume
stores. An explicitly selected different project creates different volumes; it
does not migrate existing data. See [Compose project names](https://docs.docker.com/compose/how-tos/project-name/).

Start with the named volumes and CPU mode. GPU passthrough and host recording
mounts are outside this configuration. The web **Create folder and grant
access** helper is disabled. Recording folders must stay in dedicated subfolders
of `/var/lib/rooftoptv`, separate from timeshift/state. Changing a recording root
does not move earlier recordings. Never repair this by using privileged mode,
world-writable directories or broad ownership changes on host storage.

Change ordinary server settings in the application. Settings marked as needing
restart take effect after its restart action. Restart stops captures and can
interrupt recordings; choose an idle window. To change server host aliases,
reset a lost password, back up data, update or recover, use the
[Linux Docker maintenance guide](MAINTENANCE.md).

## Next steps

- [Maintenance, backup, restore and troubleshooting](MAINTENANCE.md)

Keep logs, raw diagnostics, backups and exact deployment details private. Any
request for community help should use a manually sanitized description rather
than raw configuration, credentials or viewing/recording history.
