# Build Rooftop TV from source

These instructions are for source builds. To install a published package, use
the [installation guide](INSTALL.md). Android compilation, permanent signing
identity and independent clean-build comparison are described in the
[Android developer guide](../android/README.md).

## Build a matching source and native package

Use a clean committed checkout. For a modified build, change `versionName` and
increase `versionCode` in `android/app/build.gradle.kts`, then run
`python3 tools/sync_version.py --write`. This synchronizes the generated backend
banner, web version and source-archive names; CI checks for drift. Update the
documentation and changelog for the release, then commit the changes before
building. API protocol and persisted schema versions are independent of the
product version. Keep the source filename version equal to the APK version.
The Settings source link is local: the installer publishes the supplied archive
to the same web root. Android notices name the matching archive supplied with
the APK; no repository hostname is embedded in that filename.

From the source root, substitute the version and the independently verified
signed APK path:

```sh
version=0.2.2-beta
workdir=tools/test/.work/packages
mkdir -p "$workdir"
python3 tools/build_source_package.py --output "$workdir/rooftoptv-source-$version.tar.gz"
python3 tools/build_install_package.py --require-clean \
  --apk /PATH/TO/VERIFIED.apk \
  --source "$workdir/rooftoptv-source-$version.tar.gz" \
  --output "$workdir/rooftoptv-install-$version.tar.gz"
python3 tools/build_install_package.py --verify "$workdir/rooftoptv-install-$version.tar.gz"
```

The source builder includes every committed file and preserves its bytes and
executable mode. It rejects a dirty checkout or mismatched source filename and
runs the archive privacy gate. The native builder includes only its explicit
payload plus the supplied APK and matching source. Only known text formats
receive LF normalization; images and archives remain unchanged.

## Freeze a release

Use a new annotated tag for the same clean commit as both independently built
signed APKs. The tag includes `v`; download filenames use the version without it.
After writing the Android runtime inventory, run:

```sh
python3 tools/freeze_release.py --tag vVERSION --repository OWNER/REPOSITORY \
  --comparison-apk /PATH/TO/FIRST-CLEAN-BUILD.apk
```

The repository argument determines the hosted source URL in the build record;
it has no default tied to a particular repository. The freezer checks local
Settings, NOTICE and Android source offers, includes matching source in the
installer, verifies the permanent APK signer and emits checksums and a build
record. It refuses to overwrite an existing frozen directory. Creating or
uploading a release is a separate action.

## Build a Docker package

Use a clean checkout with Git and Python 3.9+ available. Reuse the matching source
archive built above; if building only Docker, generate that archive once first:

```sh
python3 tools/build_source_package.py --output tools/test/.work/packages/rooftoptv-source-0.2.2-beta.tar.gz
python3 tools/build_docker_package.py \
  --source tools/test/.work/packages/rooftoptv-source-0.2.2-beta.tar.gz \
  --output tools/test/.work/packages/rooftoptv-docker-dev.tar.gz
python3 tools/build_docker_package.py \
  --source tools/test/.work/packages/rooftoptv-source-0.2.2-beta.tar.gz \
  --verify tools/test/.work/packages/rooftoptv-docker-dev.tar.gz
```

These commands build and verify a development package. For distribution, use
a clean checkout at the annotated tag matching the app version. Supply the
tag explicitly and require release classification when checking the download:

```sh
python3 tools/build_docker_package.py --release-tag v0.2.2-beta \
  --source tools/test/.work/packages/rooftoptv-source-0.2.2-beta.tar.gz \
  --output tools/test/.work/packages/rooftoptv-docker-0.2.2-beta.tar.gz
python3 tools/build_docker_package.py --require-release \
  --source tools/test/.work/packages/rooftoptv-source-0.2.2-beta.tar.gz \
  --verify tools/test/.work/packages/rooftoptv-docker-0.2.2-beta.tar.gz
```

Generate the canonical source archive once and supply that same file to the native
and Docker builders and as the separate source download. The Docker builder
checks its filename, directory structure, committed bytes and executable modes,
then embeds it unchanged. Verification with `--source` compares the exact archive
bytes. Its SHA-256 must match the separate source download and its published
checksum. Docker-specific commit/classification metadata stays in the package-root
`SOURCE_SNAPSHOT.json`, outside the canonical source archive.

The package contains its runtime and matching complete source. The versioned
Docker download extracts to `rooftoptv-docker-dev`; keep that directory layout and
the existing Compose project/image names during upgrades. Extract it into
a fresh directory and follow [Docker installation](../docker/README.md). Build
the image from that extracted package to use its intended build context.

## Verification before distribution

Run the [test suites](../tools/test/README.md), check version synchronization and
inspect the final documents and package contents. Privacy checks cover more than
credentials: deployment details, identities and viewing history must also be
reviewed. Use synthetic fixtures, and keep raw diagnostics outside distributed files.

```sh
python3 tools/sync_version.py --check
python3 tools/privacy_check.py
python3 tools/privacy_check.py --history
python3 tools/privacy_check.py --archive /PATH/TO/DISTRIBUTABLE
git config core.hooksPath .githooks
```

Repeat the archive check for each distributable; it inspects nested source,
installer and APK contents. The hooks run local commit/push gates; CI and the
release freezer enforce independent gates. Do not bypass a failure.

For an additional local privacy baseline, select an ignored JSON denylist with
`ROOFTOPTV_PRIVACY_DENYLIST` or local Git setting `privacy.denylist`. Verify that
file is ignored before saving values; never commit or print them. Local
`privacy.python` can select a Python executable for the hooks.

Trusted main push/manual CI in the canonical repository requires protected secret
`PRIVACY_DENYLIST_JSON` and fails closed when it is unavailable. Fork-owned main
runs and ordinary pull requests use public privacy checks without that secret.
Do not expose the baseline through `pull_request_target`. Commit/tag identities
must use placeholder email domains, except the exact public GitHub merge-bot
address accepted by the scanner. Automated checks supplement manual inspection of documents, metadata, logs
and assets.
