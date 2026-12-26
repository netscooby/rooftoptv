"""Build the allowlisted Linux regression archive without changing application files."""
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PAYLOAD = [
    "docker/runtime.py", "docker/rootless_check.py", "docker/setup.py", "tools/test/docker_test.py",
    "server/hdhr_web.py", "tools/hdhr/hdhr_common.py", "tools/hdhr/hdhr_signal_scan.py", "tools/hdhr/hdhr_tuner_monitor.py",
    "web/hdhr-monitor.html", "web/hdhr-scan.html", "web/hdhr.css", "web/hdhr.js",
    "tools/test/hdhr_web_test.py",
    "tools/test/antenna_test.py", "web/antenna.html", "web/antenna.css", "web/antenna.js",
    "server/media_security.py", "server/admin_auth.py", "server/capture.py", "server/commercials.py", "server/commercial_detector.py", "server/storage_rules.py", "server/server.py", "server/nextgen.py", "server/install-support.py", "server/preflight.py", "server/prepare-recording-folder.py", "server/config.json", "server/rooftoptv.service",
    "server/rooftoptv.nginx.conf",
    "web/index.html", "web/brand-mark.svg", "web/hls.min.js", "web/hls.LICENSE.txt", "web/status.html", "web/config.html", "install.sh",
    "tools/test/admin_auth_test.py", "tools/test/lifecycle_test.py", "tools/test/storage_rules_test.py", "tools/test/identity_test.py",
    "android/app/build.gradle.kts", "android/app/src/main/java/com/netscooby/rooftoptv/Api.kt",
    "tools/test/storage_test.py", "tools/test/guide_fallback_test.py",
    "tools/test/shared_dvr_test.py", "tools/test/preferred_channels_test.py", "tools/test/quality_test.py", "tools/test/diagnostics_test.py",
    "tools/test/nextgen_test.py", "tools/test/preflight_test.py",
    "tools/test/caption_services_test.py", "tools/test/nextgen_caption_test.py",
    "tools/test/nextgen_caption_probe.py", "tools/test/issues_retention_test.py",
    "tools/test/commercial_test.py", "tools/test/commercial_boundary_test.py", "tools/test/commercial_moderate_test.py",
    "tools/test/series_test.py", "tools/test/export_test.py", "tools/test/ui.js",
]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    branch = subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip()
    branch = branch or "(detached HEAD)"
    output = ROOT / "tools/test/.work/bundles"
    output.mkdir(parents=True, exist_ok=True)
    archive = output / "rooftoptv-linux-regression.tar.gz"
    with tempfile.TemporaryDirectory(dir=output, prefix="package-") as temporary:
        bundle = Path(temporary) / "rooftoptv-linux-regression"
        bundle.mkdir()
        commit = subprocess.run(["git","rev-parse","--verify","HEAD"],cwd=ROOT,text=True,capture_output=True)
        manifest = {"branch": branch, "base_commit": commit.stdout.strip() if commit.returncode==0 else None,
            "snapshot": "current working tree; source text normalized to LF", "files": {}}
        for name in PAYLOAD:
            source = (ROOT / name).read_bytes()
            normalized = source.replace(b"\r\n", b"\n")
            destination = bundle / "payload" / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(normalized)
            manifest["files"][name] = {"source_sha256": sha(source), "bundled_sha256": sha(normalized)}
        for name in ("run-tests.sh", "guarded-test.py", "README.md"):
            data = (ROOT / "tools/test/linux-bundle" / name).read_bytes().replace(b"\r\n", b"\n")
            (bundle / name).write_bytes(data)
        (bundle / "LICENSE").write_bytes((ROOT / "LICENSE").read_bytes())
        (bundle / "MANIFEST.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
        files = sorted(p for p in bundle.rglob("*") if p.is_file())
        (bundle / "SHA256SUMS").write_bytes("".join(
            sha(p.read_bytes()) + "  " + p.relative_to(bundle).as_posix() + "\n" for p in files).encode("utf-8"))
        with tarfile.open(archive, "w:gz") as tar:
            for path in [bundle] + sorted(bundle.rglob("*")):
                info = tar.gettarinfo(str(path), arcname=path.relative_to(bundle.parent).as_posix())
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = 0o755 if path.is_dir() or path.name == "run-tests.sh" else 0o644
                if path.is_file():
                    with path.open("rb") as stream:
                        tar.addfile(info, stream)
                else:
                    tar.addfile(info)
    digest = sha(archive.read_bytes())
    archive.with_name(archive.name + ".sha256").write_bytes((digest + "  " + archive.name + "\n").encode("utf-8"))
    print(archive)
    print("SHA-256: " + digest)


if __name__ == "__main__":
    main()
