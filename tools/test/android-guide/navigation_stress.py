"""Exercise the real Compose guide on a disposable ADB emulator.

Requires a debug APK, the GuideKeyStress dex jar, and playback_fixture.py
running in stress-guide mode. The connected scenarios use the saved fixture URL.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.request import urlopen
from xml.etree import ElementTree as ET


PACKAGE = "com.netscooby.rooftoptv"
REMOTE_JAR = "/data/local/tmp/guide-keys.jar"


class Stress:
    def __init__(self, args):
        self.adb = [args.adb, "-s", args.serial]
        self.output = args.output
        self.output.mkdir(parents=True, exist_ok=True)
        self.port = args.port
        self.state_url = f"http://127.0.0.1:{args.port}/fixture/state"
        self.cadence = args.cadence
        self.pid = None
        self.player_inits = {}

    def run(self, *command):
        return subprocess.check_output([*self.adb, *command], text=True, encoding="utf-8", timeout=45).strip()

    def keys(self, *holds):
        return [*self.adb, "shell", f"CLASSPATH={REMOTE_JAR}", "app_process", "/system/bin",
                "GuideKeyStress", str(self.cadence), *(str(value) for value in holds)]

    def hold(self, *holds):
        subprocess.run(self.keys(*holds), check=True, timeout=90)

    def start(self, fixture=False):
        if not fixture:
            prefs = self.run("shell", "run-as", PACKAGE, "cat", "shared_prefs/rooftoptv.xml")
            saved = ET.fromstring(prefs).find("string[@name='server']")
            assert saved is not None and saved.text == f"http://127.0.0.1:{self.port}", (
                "Connect this disposable emulator to the loopback fixture before running connected scenarios"
            )
        self.run("shell", "am", "force-stop", PACKAGE)
        self.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity", "--ez",
                 "fixtureGuide" if fixture else "unifiedGuide", "true", "--ez", "stressGuide", "true")
        for _ in range(20):
            process = subprocess.run([*self.adb, "shell", "pidof", PACKAGE], capture_output=True,
                                     text=True, timeout=5)
            if process.returncode == 0 and process.stdout.strip():
                self.pid = process.stdout.strip()
                return
            time.sleep(0.1)
        raise AssertionError("App process did not start")

    def ui(self):
        for _ in range(5):
            try:
                result = self.run("shell", "uiautomator", "dump", "/sdcard/guide-stress.xml")
                if "dumped to:" in result:
                    return ET.fromstring(self.run("exec-out", "cat", "/sdcard/guide-stress.xml"))
            except (subprocess.CalledProcessError, ET.ParseError):
                # API 28's shell dumper can exit when Compose changes the accessibility tree.
                pass
        raise AssertionError("Compose window did not become idle for hierarchy inspection")

    def press(self, key):
        self.run("shell", "input", "keyevent", str(key))

    def choose_menu(self, down):
        # A dialog owns its own Compose focus. Let it attach before sending D-pad input.
        self.press(23)
        time.sleep(2)
        for _ in range(down):
            self.press(20)
        self.press(23)

    def fullscreen(self):
        nodes = list(self.ui().iter("node"))
        assert not any(node.get("text") == "TV Guide" for node in nodes), "Guide is still visible"
        assert any(node.get("package") == PACKAGE and node.get("focused") == "true" for node in nodes), (
            "Fullscreen player does not own focus"
        )

    def wait_for_label(self, label, timeout=25):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if any(node.get("text") == label for node in self.ui().iter("node")):
                return
            time.sleep(0.25)
        raise AssertionError(f"Timed out waiting for {label}")

    def checkpoint(self, expected, channel=None):
        assert self.run("shell", "pidof", PACKAGE) == self.pid, "App process exited or restarted"
        ui = self.ui()
        focused = [node for node in ui.iter("node") if node.get("focused") == "true"]
        assert len(focused) == 1, f"Expected one focused control, got {len(focused)}"
        node = focused[0]
        label = " ".join(item.get("text", "") for item in node.iter("node")).strip()
        assert node.get("package") == PACKAGE and label.startswith(expected), (expected, label)
        if expected not in ("Now", "Menu"):
            assert node.get("selected") == "true" or node.get("checked") == "true", (
                f"Focused program is not selected: {label}"
            )
        if channel is not None:
            assert any(item.get("text", "").startswith(channel) for item in ui.iter("node")), channel
        print(f"  focus: {label}", flush=True)

    def focus_label(self, *, allow_pending=False):
        focused = [node for node in self.ui().iter("node") if node.get("focused") == "true"]
        if allow_pending and not focused:
            return None
        assert len(focused) == 1, f"Expected one focused control, got {len(focused)}"
        return " ".join(node.get("text", "") for node in focused[0].iter("node")).strip()

    def snapshot(self, name, frames=False):
        for service in ("meminfo", "gfxinfo") if frames else ("meminfo",):
            (self.output / f"{name}.{service}.txt").write_text(
                self.run("shell", "dumpsys", service, PACKAGE), encoding="utf-8")

    def state(self):
        with urlopen(self.state_url, timeout=5) as response:
            return json.load(response)

    def sweeps(self, name, first, last, count):
        self.run("shell", "dumpsys", "gfxinfo", PACKAGE, "reset")
        self.snapshot(name + "-before")
        for sweep in range(count):
            if sweep == 0:
                with subprocess.Popen(self.keys(20, 165)) as hold:
                    time.sleep(3)
                    self.snapshot(name + "-during")
                    assert hold.wait(timeout=90) == 0, "D-pad hold failed"
            else:
                self.hold(20, 165)
            self.checkpoint(*last)
            self.snapshot(f"{name}-down-{sweep + 1}")
            self.hold(19, 165)
            self.checkpoint("Menu")
            self.hold(20, 2)
            self.checkpoint("Now")
            self.hold(20, 1)
            self.checkpoint(first)
        for reversal in range(3):
            self.hold(20, 16, 19, 8, 20, 8, 19, 17)
            self.checkpoint("Now")
            if reversal < 2:
                self.hold(20, 1)
                self.checkpoint(first)
        self.snapshot(name + "-after", frames=True)
        time.sleep(5)
        self.snapshot(name + "-idle")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial", help="Disposable emulator serial")
    parser.add_argument("jar", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--cadence", type=int, default=55, help="Milliseconds between repeated downs")
    parser.add_argument("--sweeps", type=int, default=2)
    scenarios = parser.add_mutually_exclusive_group()
    scenarios.add_argument("--fixture-only", action="store_true")
    scenarios.add_argument("--connected-only", action="store_true")
    scenarios.add_argument("--preview-only", action="store_true",
                           help="Run connected startup, refresh and preview, skipping the idle-player sweep")
    args = parser.parse_args()
    if not args.serial.startswith("emulator-"):
        parser.error("Use a disposable emulator. The test force-stops the app between scenarios.")
    if args.cadence <= 0 or args.sweeps <= 0:
        parser.error("Cadence and sweep count must be positive.")
    stress = Stress(args)
    stress.run("push", str(args.jar), REMOTE_JAR)
    started = stress.run("shell", "date '+%m-%d %H:%M:%S.000'")
    try:
        if not args.connected_only and not args.preview_only:
            print("No controller or video surface", flush=True)
            stress.start(fixture=True)
            stress.checkpoint("Morning Edition")
            stress.sweeps("no-surface", "Morning Edition", ("", "149.1 Stress Channel 149"), args.sweeps)
            stress.player_inits[stress.pid] = 0
        if args.fixture_only:
            return
        print("Connected guide during delayed startup and refresh", flush=True)
        before = stress.state()
        assert not before["viewers"], "Restart the fixture to clear viewer state from a previous test"
        stress.start()
        stress.run("shell", "dumpsys", "gfxinfo", PACKAGE, "reset")
        stress.hold(20, 32, 19, 36)
        stress.wait_for_label("TV Guide")
        stress.hold(19, 165)
        stress.checkpoint("Menu")
        stress.hold(20, 2)
        stress.checkpoint("Now")
        stress.hold(20, 1)
        stress.checkpoint("Fixture Live Program")
        stress.snapshot("startup-after", frames=True)
        stress.hold(19, 3)
        stress.checkpoint("Menu")
        stress.choose_menu(1)
        stress.run("shell", "dumpsys", "gfxinfo", PACKAGE, "reset")
        stress.hold(20, 46, 19, 56)
        stress.hold(19, 165)
        stress.checkpoint("Menu")
        stress.hold(20, 2)
        stress.checkpoint("Now")
        refreshed = stress.state()
        assert refreshed["guide_requests"] == before["guide_requests"] + 2, refreshed
        assert refreshed["requests"] == before["requests"], refreshed
        stress.hold(20, 1)
        stress.checkpoint("Fixture Live Program")
        stress.snapshot("refresh-after", frames=True)
        if not args.preview_only:
            stress.sweeps("idle-player", "Fixture Live Program", ("Stress Channel 149",), 1)
            stress.hold(20, 1)
        print("Active video preview", flush=True)
        stress.press(19)
        stress.press(19)
        stress.press(23)
        time.sleep(4)
        stress.fullscreen()
        stress.press(4)
        stress.checkpoint("Fixture Live Program")
        attached = stress.state()
        assert len(attached["viewers"]) == 1, attached
        stress.player_inits[stress.pid] = 1
        stress.sweeps("preview", "Fixture Live Program", ("Stress Channel 149",), args.sweeps)
        print("Active preview after three fullscreen round trips", flush=True)
        for _ in range(3):
            stress.press(20)
            stress.press(4)
            stress.fullscreen()
            stress.press(4)
            stress.checkpoint("Fixture Live Program")
        stress.sweeps("preview-returned", "Fixture Live Program", ("Stress Channel 149",), args.sweeps)
        after = stress.state()
        assert after["viewers"] == attached["viewers"], after
        assert after["guide_requests"] == refreshed["guide_requests"], after
        new_requests = after["requests"][len(before["requests"]):]
        assert [request["op"] for request in new_requests if request["op"] != "ping"] == ["watch"], new_requests
        print(f"One Watch and {len(new_requests) - 1} heartbeats. Same viewer attachment throughout.", flush=True)
    finally:
        if stress.pid is not None:
            stress.press(86)  # MEDIA_STOP releases any viewer before the next test.
        logs = stress.run("shell", f"logcat -d -T '{started}' -v threadtime")
        (stress.output / "logcat.txt").write_text(logs, encoding="utf-8")
        fatal = re.search(rf"(?:ANR in |Process: ){re.escape(PACKAGE)}\b", logs)
        assert not fatal, f"App crash or ANR in {stress.output / 'logcat.txt'}"
        for pid, expected in stress.player_inits.items():
            count = len(re.findall(rf"\s{pid}\s+\d+\s+I ExoPlayerImpl:\s+Init\b", logs))
            assert count == expected, f"PID {pid}: expected {expected} Media3 players, found {count}"


if __name__ == "__main__":
    main()
