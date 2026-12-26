# Rooftop TV portable Linux regression bundle

The bundle captures allowlisted source and tests from the current working tree,
including uncommitted changes.
Packaging supports any branch and detached PR checkouts. `MANIFEST.json` records
the branch (or detached HEAD), base commit and source/bundled file hashes.
The application source in your checkout is not modified by packaging or execution.
This is test input, not an installation or deployment package.

## Requirements

Ubuntu 24.04 with Python 3.12, Bash, and ordinary coreutils (`cp`, `id`, `mktemp`, `rm`).
Python 3.9+ is sufficient for these suites. No pip packages, root, FFmpeg, tuner,
nginx, systemd, Android SDK, or Rooftop TV installation is required.
Node is optional: without it the lifecycle suite skips its UI-harness exit-code check.
The actual Linux directory-symlink test should run, not skip.

## Transfer from Windows

Transfer the `.tar.gz` and adjacent `.sha256` file to an ordinary user's home directory
on the Ubuntu test machine. Set `$bundle` to the archive produced by
`python tools/test/build_linux_bundle.py` and replace `TEST_HOST` with your host:

```powershell
$bundle = 'PATH/TO/BUNDLE.tar.gz'
scp $bundle TEST_HOST:~/
scp "$bundle.sha256" TEST_HOST:~/
```

## Run on Ubuntu

Set `archive` to the transferred filename, without changing the checksum file's
recorded name:

```sh
cd ~
archive="BUNDLE.tar.gz"
sha256sum -c "$archive.sha256"
tar -xzf "$archive"
cd rooftoptv-linux-regression
sha256sum -c SHA256SUMS
bash ./run-tests.sh
```

Run without sudo. The runner rejects root, checks prerequisites, copies the payload
to a unique `rooftoptv-regression.*` directory under `TMPDIR` (default `/tmp`), runs the packaged suites, and cleans that
directory on normal completion, failure, SIGINT, or SIGTERM. It returns nonzero on
any suite's failure. SIGKILL/power loss cannot run cleanup traps; a leftover
directory with that exact prefix can be removed by its owner after confirming no
test is still running.

If `/tmp` has `noexec`, run `TMPDIR=/var/tmp bash ./run-tests.sh` on an executable
temporary filesystem. Synthetic executable fixtures require that permission;
do not relax the existing mount restriction. Docker runtime tests cover address
validation, persistent settings/passwords, storage boundaries and the optional
Docker restart behavior without running Docker or contacting a tuner.

The runner reports the current test counts and returns nonzero for a failing
suite. Without Node, the optional UI check skips. Guide service responses and
time are simulated.
The separate client recovery browser/JVM tests run from the repository checkout.
The POSIX process test starts disposable Python children in new sessions and signals
only their process groups; it never launches FFmpeg or contacts a tuner. Windows
skips this case as well as real symlink replacement. Error logs during injected
failure scenarios are expected; unittest's final summary and exit status are decisive.
The bundle directory remains unchanged and can be made read-only before execution.

## Isolation and scope

- No network listeners, production ports, HTTP tuner requests, or real FFmpeg processes.
- All test state, logs, media markers, and installer destinations are under the
  disposable temporary tree. Existing temp/configuration environment overrides are
  cleared; Python bytecode writes are disabled.
- The included `payload/install.sh` is **fixture data only**. Do not run it directly.
  Storage tests rewrite deployment paths (including the installer support helper) and use shell functions mocking package,
  mount, user, ownership, nginx, and service operations before sourcing that copy.
- `guarded-test.py` rejects Python socket access, filesystem mutations outside the
  scratch tree, and unexpected real executables. These checks supplement trusted test
  mocks, not an OS sandbox for arbitrary/malicious scripts or their child processes.
- No writes to installed application paths or existing recording storage.
  No service/package installation or configuration changes. Standard-library/runtime
  files are read normally; this is not a chroot.
- The series/export/UI scripts are included because lifecycle tests inspect their assertion
  helpers. Their full recording/browser scenarios are not executed.
- This verifies mocked process concurrency, real generation-directory cleanup,
  Linux alias operations, and installer/DVR safeguards. It does not validate nginx
  delivery, real FFmpeg signals, VAAPI, captions, physical drive removal, or hardware.
  Guide checks execute the production parser/worker with fake HDHomeRun responses
  and an accelerated clock, including unreadability at an unchanged XMLTV mtime.

Report the test output, exit status, Ubuntu/Python versions, and bundle SHA-256.
Never include credentials or private signing material in reports.
