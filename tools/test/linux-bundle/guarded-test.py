"""Run a trusted fixture suite with parent-process filesystem/network safety checks.

This supplements the suites' mocks; it is not an OS sandbox for arbitrary code.
"""
import os
from pathlib import Path
import runpy
import sys


def main():
    scratch = Path(sys.argv[1]).resolve()
    work = scratch / "work"
    suite = sys.argv[2]
    if suite not in ("tools/test/docker_test.py", "tools/test/admin_auth_test.py", "tools/test/hdhr_web_test.py", "tools/test/antenna_test.py", "tools/test/storage_rules_test.py", "tools/test/identity_test.py", "tools/test/preflight_test.py", "tools/test/nextgen_test.py", "tools/test/shared_dvr_test.py", "tools/test/preferred_channels_test.py", "tools/test/quality_test.py", "tools/test/lifecycle_test.py", "tools/test/storage_test.py", "tools/test/guide_fallback_test.py",
                     "tools/test/caption_services_test.py", "tools/test/nextgen_caption_test.py", "tools/test/issues_retention_test.py",
                     "tools/test/commercial_test.py", "tools/test/commercial_boundary_test.py", "tools/test/commercial_moderate_test.py"):
        raise SystemExit("Only the packaged regression suites may be run")
    if not work.is_dir() or not (scratch / "tmp").is_dir():
        raise SystemExit("Expected an isolated work/ and tmp/ tree")
    os.chdir(work)

    def writable(path):
        if isinstance(path, int):
            return  # existing file descriptors, including captured stdout/stderr
        resolved = Path(os.fsdecode(path)).resolve()
        if resolved != scratch and scratch not in resolved.parents:
            raise PermissionError("Test attempted a write outside its temporary tree: " + str(resolved))

    def audit(event, args):
        if event.startswith("socket."):
            raise PermissionError("Network/socket access is forbidden in this test bundle")
        if event == "open":
            path, mode, flags = args
            if (mode and any(c in mode for c in "wax+")) or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                writable(path)
        elif event in ("os.mkdir", "os.remove", "os.rmdir", "os.chmod", "os.chown", "os.utime", "os.truncate", "shutil.rmtree"):
            writable(args[0])
        elif event in ("os.rename", "os.link"):
            writable(args[0])
            writable(args[1])
        elif event == "os.symlink":
            writable(args[1])
        elif event == "subprocess.Popen":
            executable, argv, cwd, env = args
            # The suites launch fixture Bash, Python assertion probes, and an optional
            # Node assertion probe. FFmpeg/service/tuner commands must stay mocked.
            if executable is None:  # Windows reports the command line instead
                if isinstance(argv, (tuple, list)):
                    executable = argv[0]
                else:
                    command = argv.lstrip()
                    executable = command.split('"', 2)[1] if command.startswith('"') else command.split(None, 1)[0]
            name = Path(os.fsdecode(executable)).name.lower().removesuffix(".exe")
            if name not in ("bash", "sh", "python", "python3", "python3.12", "node") and executable != sys.executable:
                raise PermissionError("Unexpected real subprocess in test bundle: " + name)
            if cwd is not None:
                writable(cwd)

    sys.addaudithook(audit)
    sys.path.insert(0, str(work / "tools/test"))
    sys.argv = [str(work / suite), "-v"]
    runpy.run_path(str(work / suite), run_name="__main__")


if __name__ == "__main__":
    main()
