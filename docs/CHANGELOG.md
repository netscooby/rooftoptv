# Changelog

## 0.2.2-beta

- Preserve unattended installation mode in preflight checks and suggested commands.
- Disable the nginx welcome site when installing nginx as a new dependency,
  while preserving sites on existing nginx installations.
- Embed the same complete source archive in native and Docker packages and
  verify its committed contents, file modes and checksum.
- Use versioned Docker release filenames in download and build instructions.

Android version code: 12. Downloads include the signed APK, native installer,
Linux Docker package, matching complete source, checksums and build record.

## 0.2.1-beta

Initial release of live TV and DVR for HDHomeRun with browser and Android clients.

- Live guide, search, captions, pause and rewind, and up to four Multiview tiles.
- Scheduled and series recording, recording playback, and MP4 export.
- Optional commercial analysis with manual skipping.
- Tuner monitor, signal scan, antenna alignment, and shared activity on Status.
- Server controls for tuner capacity, encoding, rewind, recording storage and guide sources.
- Native Linux installation, backups and recovery, plus a separate Linux Docker package.

Android version code: 11. Downloads include the signed APK, native installer,
matching source and checksums. See the
[release notes](https://github.com/netscooby/rooftoptv/releases) for package details.
