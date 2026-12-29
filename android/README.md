# Rooftop TV Android development

The current version is `0.2.2-beta` / version code 12.
Download the selected signed APK and matching source from
[releases](https://github.com/netscooby/rooftoptv/releases).
Distribution is manual sideloading; there is no store or automatic update channel.

For installation, connecting a phone/TV and everyday playback/recording, see the
[User Guide](../docs/USAGE.md). Server setup is in the [Install Guide](../docs/INSTALL.md).

Application ID: `com.netscooby.rooftoptv`. Display name: Rooftop TV.
Minimum Android: **8.0 / API 26**; target API 34; JDK 17.

Run `./android/gradlew.bat -p android --no-daemon :app:assembleDebug` from
the root with JAVA_HOME, ANDROID_HOME and GRADLE_USER_HOME configured. On
Linux/macOS use `./android/gradlew` instead. Add `--offline` when dependencies
are already cached.
Output: `android/app/build/outputs/apk/debug/app-debug.apk`. The normal debug
signature is for development only. Release signing uses the permanent Rooftop TV identity; its keystore and password
stay outside the repository.

A signed release must explicitly supply all four environment variables
`ROOFTOPTV_KEYSTORE`, `ROOFTOPTV_STORE_PASSWORD`, `ROOFTOPTV_KEY_ALIAS` and
`ROOFTOPTV_KEY_PASSWORD`, with a keystore outside the repository. Release builds
reject incomplete signing inputs. With all inputs absent, release output is unsigned
and cannot be installed; it never falls back to debug signing.

Debug and release builds share one application ID. Switching signing keys can
require an uninstall, which removes local preferences. Keep the distribution key
for app updates and store keystores and credentials outside source.

License notices display `rooftoptv-source-<versionName>.tar.gz`, derived from
the installed app version. For version 0.2.2-beta that is
`rooftoptv-source-0.2.2-beta.tar.gz`; it accompanies the APK and is served
from the installed web root.

Android normally blocks in-place downgrades to a lower version code. A downgrade may require uninstalling and losing local Sources
and preferences, despite using the same signer. Plan that consequence before
sideloading; server data is separate. See the
[rollback guidance](../docs/MAINTENANCE.md#android-updates-and-rollback).

## Release signing

Release builds require the four environment variables listed above and an
external keystore. With JDK 17 and SDK/build-tools 34.0.0, run:

```powershell
./android/gradlew.bat -p android --no-daemon :app:assembleRelease
```

The output is
`android/app/build/outputs/apk/release/app-release.apk`.

The Windows signing helper accepts an external signing directory:

```powershell
./tools/android_release.ps1 -Build -SigningDirectory 'PATH/TO/EXTERNAL-SIGNING-DIRECTORY'
```

It verifies the permanent certificate, package ID and non-debuggable state and
copies the signed APK, checksum, public certificate and verification report to
`tools/test/.work/releases/`. The distribution APK is `rooftoptv-release.apk`.
The official certificate's public SHA-256 fingerprint is:

```text
26480d981bd2a4bfe2fbe42ac788d7875683ce99893ea8350cd893de8b19057b
```

Updates must retain their signing identity and increase `versionCode`. Keep
keystores and passwords outside source and build logs. Run release lint before
distribution.

## Artwork and dependency notices

Launcher artwork has separate sources: `assets/launcher.svg` supplies the phone
icon; `assets/wordmark.svg` supplies the startup artwork with tagline; and
`assets/tv-launcher.svg` supplies the centered TV launcher logo/name without a
tagline. The manifest's `android:banner` selects the TV launcher PNG. Regenerate
only that banner from the repository root with
`node tools/brand_assets.js --tv-banner-only` (requires developer-toolchain sharp).

After dependency changes, run `:app:writeRuntimeInventory`, then
`python tools/generate_android_notices.py`. Review the generated
`app/src/main/assets/third-party-notices.txt` and rebuild both variants. The
client exposes it in **Settings → Licenses and notices**; the asset includes the
resolved component versions and bundled upstream license/notice texts. The viewer
uses a scrollable component list and scrollable detail text, with list focus and
position restored on Back. All texts remain available offline. Required
META-INF license resources are merged rather than excluded. Guava is explicitly
pinned to the patched Android version in the app's dependencies.


Use Android logcat for troubleshooting.

## Client data and dependency maintenance

Client preferences are device-local. Cloud backup and Android device transfer
are disabled; normal app updates retain local data. Server media and settings
are separate.

Review Media3 `UnstableApi` opt-ins and the method-scoped AndroidX key-dispatch
suppression when updating those dependencies. Run release lint after dependency changes.

## Reproducing a release

Check out the selected release tag into a clean repository. Replace
`RELEASE_TAG` below with that tag and `RELEASE_VERSION` with its version without
the leading `v`. Use JDK 17, Android SDK/build-tools 34.0.0 and
the pinned Gradle wrapper/dependencies; use Microsoft JDK 17.0.21 for the matching Windows toolchain. Keep the permanent signing key outside the repository. Build without
editing version numbers or generated notices.

```powershell
git checkout --detach RELEASE_TAG
git status --porcelain
# Set JAVA_HOME, ANDROID_HOME, GRADLE_USER_HOME and PATH for the toolchain.
./android/gradlew.bat -p android --offline --no-daemon :app:clean
./tools/android_release.ps1 -Build -SigningDirectory 'ABSOLUTE-EXTERNAL-SIGNING-DIRECTORY'
python tools/build_source_package.py --output tools/test/.work/releases/rooftoptv-source-RELEASE_VERSION.tar.gz
python tools/build_install_package.py --require-clean --apk tools/test/.work/releases/rooftoptv-release.apk --source tools/test/.work/releases/rooftoptv-source-RELEASE_VERSION.tar.gz --output tools/test/.work/releases/rooftoptv-install-RELEASE_VERSION.tar.gz
python tools/build_install_package.py --verify tools/test/.work/releases/rooftoptv-install-RELEASE_VERSION.tar.gz
```

The signing helper verifies the non-debuggable package and permanent certificate,
and emits the APK checksum and public verification files. Release-mode installer
builds reject dirty/untracked source and read committed Git bytes, so checkout
line endings do not alter the manifest. The archive uses sorted entries, fixed
timestamps/ownership and LF text. Rebuilding with the exact same APK and commit
must produce the same archive checksum. Android byte-for-byte reproducibility is
checked separately with independent clean builds on the recorded toolchain; do
not assume that other JDK/SDK/Gradle versions produce identical APK bytes.

For reproducible APKs, `dependenciesInfo.includeInApk=false` omits encrypted
SDK metadata that can vary between builds.

Retain the frozen APK, installer, outer checksums, public certificate/signature
report and release record together outside build-output directories. The build record identifies the commit/tag, toolchain and artifact hashes. It
contains no signing credentials. Preserve these artifacts instead of silently replacing a
release asset with a later rebuild.

The installer publishes its explicit bundled `rooftoptv.apk` to the configured web
root. Verify both that member's SHA-256 and the downloaded `/rooftoptv.apk` against
the frozen signed APK. A download check is read-only and needs no service restart.
Installing an older package/APK is a separate recovery action: inspect retained
installer rollback scripts and use the same permanent Android signing identity.
Do not move an existing release tag or regenerate the signing key for recovery.

The matching `rooftoptv-source-VERSION.tar.gz` is a complete archive of raw blobs from the
tagged tree, including AGPLv3, notices, build/install scripts and client/server
source. `python tools/freeze_release.py --tag RELEASE_TAG --repository OWNER/REPOSITORY --comparison-apk FIRST-CLEAN-BUILD.apk` builds that archive and the
clean installer from the already verified signed APK, validates the embedded
license/notices, and emits `release-record.json` and `SHA256SUMS`. Run it from a
clean tagged checkout after signing and `:app:writeRuntimeInventory`. It refuses
to overwrite an existing frozen output directory. Keep the source archive next
to the binary downloads and retain the source offers in web Settings and Android notices. The tag has a leading `v`; download filenames use the version without it.
See [source package builds](../docs/BUILD.md) for the source-offer contract.
