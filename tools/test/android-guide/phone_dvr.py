"""Verify the native phone DVR and Status through the loopback playback fixture."""
import argparse
from pathlib import Path
import re

from navigation_revision import absent, expect, options, text, wait_until
from navigation_stress import PACKAGE, Stress
from phone_multiview import rotate
from phone_navigation import captions_enabled, screen_size, screenshot, tap_node, watches


def navigate(ui, label):
    tap_node(ui, "Navigation menu")
    tap_node(ui, label)


def playhead(ui):
    for label in text(ui):
        clock = re.fullmatch(r"(\d+):(\d\d) / (\d+):(\d\d)", label)
        if clock:
            return 60 * int(clock[1]) + int(clock[2])
    return -1


def controls(ui):
    for _ in range(4):
        labels = text(ui)
        if "Stop Playback" in labels:
            return
        if "GOT IT" in labels:
            tap_node(ui, "GOT IT")
        else:
            width, height = screen_size(ui)
            ui.run("shell", "input", "tap", str(width // 2), str(height * 2 // 5))
    raise AssertionError("Recording controls did not open")


def recording_playback(ui):
    navigate(ui, "Recordings")
    expect(ui, "Saved recording")
    assert not watches(ui)
    options(ui, dvr_unavailable=1)
    tap_node(ui, "Refresh")
    expect(ui, "Fixture DVR unavailable")
    options(ui, empty_dvr=1)
    tap_node(ui, "Refresh")
    expect(ui, "No recordings")
    options(ui, empty_dvr=0)
    tap_node(ui, "Refresh")
    expect(ui, "Saved recording")

    tap_node(ui, "Issues")
    expect(ui, "Failed recording")
    expect(ui, "Archive 051")
    expect(ui, "stopped early: the recordings drive is nearly full")
    absent(ui, "Archive 050")
    tap_node(ui, "Completed")
    expect(ui, "Saved recording")
    absent(ui, "Failed recording")

    tap_node(ui, "Saved recording")
    tap_node(ui, "Resume")
    absent(ui, "Loading recording…")
    controls(ui)
    tap_node(ui, "Pause")
    wait_until(lambda: playhead(ui) >= 90, "Resume lost saved position")
    paused = playhead(ui)
    for label, lo, hi in (
        ("−15s", paused - 16, paused - 14), ("+30s", paused + 14, paused + 16), ("−5m", 0, 0),
        ("+5m", 300, 300), ("+30m", 418, 419), ("−30m", 0, 0),
    ):
        tap_node(ui, label)
        wait_until(lambda: lo <= playhead(ui) <= hi, f"Unexpected position after {label}")
    captions = captions_enabled(ui)
    tap_node(ui, "CC")
    assert captions_enabled(ui) != captions
    screenshot(ui, "recording-portrait.png")
    wait_until(lambda: bool(ui.state()["recording_viewers"]), "Missing recording viewer")
    attached = set(ui.state()["recording_viewers"])
    rotate(ui, True)
    controls(ui)
    screenshot(ui, "recording-landscape.png")
    assert set(ui.state()["recording_viewers"]) == attached
    tap_node(ui, "Play")
    tap_node(ui, "Stop Playback")
    wait_until(lambda: not ui.state()["recording_viewers"], "Stop Playback leaked a viewer")
    assert not watches(ui) and ui.state()["recordings"]["active"] == "recording"
    rotate(ui, False)

    tap_node(ui, "Saved recording")
    # Stop updates the resume position and can remove the start-over alternative.
    for label in ("Play From Beginning", "Play"):
        if label in text(ui):
            tap_node(ui, label)
            break
    absent(ui, "Loading recording…")
    controls(ui)
    assert 0 <= playhead(ui) < 30
    ui.press(4)
    if "Close" not in text(ui):
        ui.press(4)
    expect(ui, "Close")
    tap_node(ui, "Close")

    tap_node(ui, "Short recording")
    tap_node(ui, "Play")
    expect(ui, "Playback finished")
    expect(ui, "Close")
    tap_node(ui, "Close")

    width, height = screen_size(ui)
    ui.run("shell", "input", "swipe", str(width // 2), str(height * 4 // 5),
           str(width // 2), str(height // 3), "400")
    archive = sorted(label for label in text(ui) if label.startswith("Archive"))[0]
    tap_node(ui, archive)
    tap_node(ui, "Close")
    expect(ui, archive)
    tap_node(ui, archive)
    tap_node(ui, "Delete Recording…")
    expect(ui, "Delete this recording and its media?")
    tap_node(ui, "Keep recording")
    item_id = f"archive-{int(archive.split()[-1])}"
    assert item_id in ui.state()["recordings"]
    tap_node(ui, "Delete Recording…")
    tap_node(ui, "Delete Recording")
    wait_until(lambda: item_id not in ui.state()["recordings"], "Recording was not deleted")
    print("PASS DVR categories, long-list restoration, playback, all seeks, captions, rotation and completion", flush=True)


def status_and_management(ui):
    navigate(ui, "Status")
    expect(ui, "Tuners 2 / 4")
    expect(ui, "Recording protected")
    expect(ui, "Recording activity")
    assert "null" not in text(ui)
    release_buttons = [n for n in ui.ui().iter("node") if n.get("text") == "Release Tuner"]
    assert len(release_buttons) == 1, "A protected reservation offered Release Tuner"
    tap_node(ui, "Release Tuner")
    tap_node(ui, "Cancel")
    assert not ui.state()["release_requests"]
    tap_node(ui, "Release Tuner")
    tap_node(ui, "Release Tuner")
    expect(ui, "Tuners 1 / 4")
    assert ui.state()["release_requests"] == [{"guide": ["8.1"], "generation": ["status-live"], "mv": ["0"]}]
    assert ui.state()["recordings"]["active"] == "recording"
    navigate(ui, "Settings")
    absent(ui, "Server settings")
    expect(ui, "Sources")
    tap_node(ui, "App settings")
    expect(ui, "Change server address")
    tap_node(ui, "Close")

    navigate(ui, "Recordings")
    tap_node(ui, "Recording")
    tap_node(ui, "Active recording")
    tap_node(ui, "Watch From Start")
    absent(ui, "Loading recording…")
    controls(ui)
    assert 0 <= playhead(ui) < 20
    tap_node(ui, "Stop Playback")
    expect(ui, "Active recording")
    assert ui.state()["recordings"]["active"] == "recording"
    tap_node(ui, "Active recording")
    tap_node(ui, "Stop Recording…")
    expect(ui, "Stop the recording now? The server will finalize available media.")
    tap_node(ui, "Stop Recording")
    wait_until(lambda: ui.state()["recordings"]["active"] == "done", "Recording did not stop")

    tap_node(ui, "Scheduled")
    tap_node(ui, "Future recording")
    tap_node(ui, "Cancel Scheduled Recording…")
    expect(ui, "Cancel this scheduled recording?")
    tap_node(ui, "Cancel Scheduled Recording")
    wait_until(lambda: "schedule" not in ui.state()["recordings"], "Schedule was not canceled")
    print("PASS status and protected release, settings, growing playback and recording confirmations", flush=True)


def schedule_and_series(ui):
    navigate(ui, "Guide")
    expect(ui, "Now")
    listing = ui.state()["airing"]["8.1"]
    tap_node(ui, listing)
    tap_node(ui, "Record")
    expect(ui, "Extra time at end")
    options(ui, schedule_error="Recording drive unavailable")
    tap_node(ui, "Record This Program")
    expect(ui, "Recording drive unavailable")
    options(ui)
    tap_node(ui, "+5 minutes")
    tap_node(ui, "Record This Program")
    wait_until(lambda: len(ui.state()["schedule_requests"]) == 2, "Schedule did not retry")
    request = ui.state()["schedule_requests"][-1]
    assert request["guide"] == "8.1" and request["t"] == listing and request["post"] == 5
    expect(ui, "Recording options")
    tap_node(ui, "Recording options")
    absent(ui, "Record This Program")
    assert len(ui.state()["schedule_requests"]) == 2 and not watches(ui)
    tap_node(ui, "Close")
    tap_node(ui, "Close")

    navigate(ui, "Series")
    tap_node(ui, "Create series")
    tap_node(ui, "Program title")
    ui.run("shell", "input", "text", "Fixture%sSeries")
    screenshot(ui, "series-keyboard.png")
    ui.press(4)
    expect(ui, "Fixture Series")
    tap_node(ui, "Record Series")
    wait_until(lambda: bool(ui.state()["series"]), "Series was not created")
    tap_node(ui, "Fixture Series")
    expect(ui, "Scheduled episodes")
    tap_node(ui, "Pause series")
    wait_until(lambda: not ui.state()["series"][0]["enabled"], "Rule did not pause")
    tap_node(ui, "Enable series")
    wait_until(lambda: ui.state()["series"][0]["enabled"], "Rule did not enable")
    tap_node(ui, "Delete series…")
    expect(ui, "Delete this series rule? Existing recordings will remain.")
    tap_node(ui, "Delete series")
    wait_until(lambda: not ui.state()["series"], "Rule was not deleted")
    assert not watches(ui)
    print("PASS scheduling form, backend error, duplicate protection and series management", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    parser.add_argument("output", type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--port", type=int, default=18766)
    args = parser.parse_args()
    if not args.serial.startswith("emulator-"):
        parser.error("Use a disposable emulator")
    args.cadence = 120
    ui = Stress(args)
    prefs = ui.run("shell", "run-as", PACKAGE, "cat", "shared_prefs/rooftoptv.xml")
    assert f"http://127.0.0.1:{ui.port}" in prefs
    size = re.search(r"Override size: (\d+x\d+)", ui.run("shell", "wm", "size"))
    rotation = {key: ui.run("shell", "settings", "get", "system", key)
                for key in ("accelerometer_rotation", "user_rotation")}
    ui.run("shell", "am", "force-stop", PACKAGE)
    try:
        ui.run("shell", "wm", "size", "420x820")
        ui.run("shell", "settings", "put", "system", "accelerometer_rotation", "0")
        ui.run("shell", "settings", "put", "system", "user_rotation", "0")
        ui.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
        expect(ui, "Now")
        recording_playback(ui)
        status_and_management(ui)
        schedule_and_series(ui)
    except Exception:
        screenshot(ui, "failure.png")
        (ui.output / "failure.xml").write_text(ui.run("exec-out", "cat", "/sdcard/guide-stress.xml"), encoding="utf-8")
        raise
    finally:
        options(ui)
        ui.press(3)
        wait_until(lambda: not ui.state()["recording_viewers"], "Recording viewer leaked during cleanup")
        ui.run("shell", "am", "force-stop", PACKAGE)
        ui.run("shell", "wm", "size", size[1] if size else "reset")
        for key, value in rotation.items():
            if value == "null":
                ui.run("shell", "settings", "delete", "system", key)
            else:
                ui.run("shell", "settings", "put", "system", key, value)
        ui.press(19)


if __name__ == "__main__":
    main()
