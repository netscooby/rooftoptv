# Rooftop TV

Self-hosted live TV and DVR for HDHomeRun, with a Linux server, browser client,
and native Android TV and phone app. Watch up to four channels in Multiview,
pause and rewind live TV, schedule recordings and series, export MP4 files, and
skip commercials manually using optional analysis markers.

**Your antenna. Your screens. Your schedule.**

[![Rooftop TV browser guide](docs/images/features/guide.png)](docs/FEATURES.md)

[Explore the features](docs/FEATURES.md) · [Download](https://github.com/netscooby/rooftoptv/releases) · [User guide](docs/USAGE.md)

The current version is **0.2.1-beta**. See the [changelog](docs/CHANGELOG.md)
and release notes for changes.

## Requirements

- A Linux server with systemd; Ubuntu 24.04 on a dedicated host or LXC guest is
  the recommended native setup. Installation needs administrator access.
- A reachable HDHomeRun with scanned, unencrypted channels, plus storage for
  recordings and rewind buffers. See [server sizing](docs/INSTALL.md#server-requirements-and-sizing).
- A browser or Android 8.0 or later device on the same trusted LAN or private VPN.

Viewing and DVR controls are shared. An optional Settings password protects
server configuration; use HTTPS or VPN encryption for password traffic. Read the
[access model](docs/INSTALL.md#access-model-and-deployment-scope) before installation.

## Quick start

1. Download the installer archive and matching checksum from
   [releases](https://github.com/netscooby/rooftoptv/releases), then
   [verify and extract it into a fresh directory](docs/INSTALL.md#2-get-the-package).
2. From that directory, run the readiness check, replacing the synthetic tuner
   address with your own:

   ```sh
   sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=false ./install.sh --preflight --unattended --install-deps
   ```

3. Correct any blockers, then install with the same choices:

   ```sh
   sudo env TUNER_HOST=192.0.2.100 USE_VAAPI=false ./install.sh --unattended --install-deps
   ```

   These commands explicitly select CPU encoding and permit dependency
   installation on Debian/Ubuntu. The packaged GPU default requires separate
   [hardware preparation](docs/INSTALL.md#optional-hardware-acceleration-and-nextgen).
4. Open `http://SERVER-IP:8108`, set the actual tuner count in Server settings,
   and play a channel. Use Server settings to set the optional admin password;
   the unattended install leaves it off on a new server.
5. Install the signed Android APK from the same release, add the server URL as a
   source, and connect. See the [client setup guide](docs/USAGE.md).

For existing installations, follow [updates and backups](docs/MAINTENANCE.md#update-using-the-installer).
For removal, see [server uninstall](docs/MAINTENANCE.md#uninstall-the-native-server).

## Guides

- [Install](docs/INSTALL.md): native setup, storage, GPU and network configuration.
- [Usage](docs/USAGE.md): playback, Multiview, recording, exports and client controls.
- [Settings](docs/SETTINGS.md): defaults, effects and restart requirements.
- [Maintenance](docs/MAINTENANCE.md): backup, updates, Android APK verification, recovery and troubleshooting.
- [Extended guide](docs/EPG.md): optional longer XMLTV listings.
- [Web tools](docs/WEB_TOOLS.md): signal scan, tuner monitor and antenna alignment.
- [Standalone tuner tools](tools/hdhr/README.md): command-line signal tools.

## License and source

Project code and documentation use [AGPLv3 only](LICENSE). Dependencies retain
their [own licenses and notices](docs/ATTRIBUTION.md). Matching source accompanies
the binary downloads and is linked from web Settings and Android notices.
For development, see [source builds](https://github.com/netscooby/rooftoptv/blob/main/docs/BUILD.md)
and the [Android developer guide](https://github.com/netscooby/rooftoptv/blob/main/android/README.md).
