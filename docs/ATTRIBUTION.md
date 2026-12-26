# Source and dependency attribution

Project code and documentation are licensed
under [GNU AGPL version 3 only](../LICENSE) (`AGPL-3.0-only`). Copyright (c) 2026
netscooby and Rooftop TV contributors. See the [project notice](../NOTICE).
The repository is [netscooby/rooftoptv](https://github.com/netscooby/rooftoptv).
Each build's complete source archive accompanies its installer/APK.
Bundled dependencies keep their own licenses and notices:

- Browser HLS playback uses hls.js 1.6.15. Its bundled Apache-2.0 license and
  original copyright are in `web/hls.LICENSE.txt`; that file ships with the
  installer. The bundled `web/hls.min.js` SHA-256 is
  `413a83e2bb0c77ed0bf0be105d539d17ef45dfd984a0b13ecd3b14a901383938`.
- Android's `assets/third-party-notices.txt` covers the resolved runtime
  dependencies, including upstream license
  and attribution text. The app's scrollable Licenses and notices reader exposes
  that material offline; merged `META-INF/LICENSE` resources remain in the APK.
  The release's `runtime-dependencies.json` records artifact hashes.
- Gradle wrapper scripts retain their upstream Apache-2.0 copyright/license
  headers. The wrapper distribution checksum is pinned in source.

The application's AGPLv3 license does not replace those third-party terms. Required upstream attribution is preserved in license and NOTICE text.

The commercial-analysis worker invokes the operating system's
Comskip package. Comskip binaries are not bundled in the application, installer
archive or APK; the installer obtains that dependency through the distribution
package manager. Its upstream license and distribution notices remain applicable.

Optional Jellyfin/AC-4/HDR FFmpeg/ffprobe tools are administrator-supplied system
components and are not bundled in the installer, source archive or APK. Their
licenses and distribution terms apply separately.
