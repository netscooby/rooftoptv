"""Drive the unified Multiview Compose UI against the loopback broker fixture."""
import argparse
from pathlib import Path
import re
import subprocess
import time
from xml.etree import ElementTree as ET

from navigation_revision import absent, expect, options, text, wait_until
from navigation_stress import PACKAGE, Stress


def choose(ui, label):
    nodes = list(ui.ui().iter("node"))
    if any(node.get("text", "").startswith("Tile Actions ·") for node in nodes):
        # Keep navigation within the popup's five-second input deadline.
        choices = [node for node in nodes if node.get("clickable") == "true"
                   and node.get("focusable") == "true" and node.get("package") == PACKAGE]
        current = next((i for i, node in enumerate(choices) if node.get("focused") == "true"), None)
        target = next((i for i, node in enumerate(choices)
                       if any(child.get("text") == label for child in node.iter())), None)
        if current is not None and target is not None:
            key = 20 if target >= current else 19
            keys = [str(key)] * abs(target - current) + ["23"]
            ui.run("shell", "input", "keyevent", *keys)
            return
    for _ in range(14):
        if ui.focus_label(allow_pending=True) == label:
            ui.press(23)
            return
        ui.press(20)
    raise AssertionError(f"Could not focus {label}")


def actions(ui, channel):
    ui.press(23)
    # Give the dialog window time to attach before sending the next input.
    time.sleep(0.6)


def assign(ui, channel):
    expect(ui, "Assign Channel")
    wait_until(lambda: ui.focus_label(allow_pending=True) == ui.state()["airing"][channel],
               f"Guide did not focus {channel}")
    ui.press(23)
    expect(ui, "Assign Channel")
    ui.press(23)
    focus_tile(ui, channel)


def views(ui, count):
    wait_until(lambda: len(ui.state()["viewers"]) == count, f"Expected {count} attached viewers", timeout=45)
    return ui.state()["viewers"]


def mutations(ui):
    return [(item["op"], item["guide"]) for item in ui.state()["requests"] if item["op"] != "ping"]


def focus_tile(ui, channel):
    def selected():
        return any(node.get("content-desc") == f"Tile {channel}" and
                   (node.get("selected") == "true" or node.get("checked") == "true")
                   for node in ui.ui().iter("node"))
    wait_until(selected, f"Tile {channel} did not retain focus")


def grid(ui, count):
    nodes = list(ui.ui().iter("node"))
    assert not any(node.get("text") == "Multiview" or node.get("text", "").startswith("OK:") for node in nodes)
    tiles = [node for node in nodes if node.get("content-desc", "").startswith("Tile ")]
    assert len(tiles) == count
    bounds = [tuple(map(int, re.findall(r"\d+", tile.get("bounds", "")))) for tile in tiles]
    root_top = int(re.findall(r"\d+", nodes[0].get("bounds", ""))[1])
    assert bounds[0][1] - root_top <= 16, bounds  # Top inset at the 960×540 emulator viewport.
    if count == 2:
        assert bounds[0][1] == bounds[1][1] and bounds[0][3] == bounds[1][3], bounds
    elif count == 3:
        assert bounds[2][0] == bounds[0][0] and bounds[2][2] == bounds[1][2], bounds
    elif count == 4:
        assert bounds[0][0] == bounds[2][0] and bounds[1][2] == bounds[3][2], bounds


def offset(ui):
    label = next((match[0] for label in text(ui)
                  if (match := re.search(r"-\d+(?::\d{2}){1,2}$", label))), None)
    assert label is not None, "Single-view controls did not show a time relative to the fixture's end"
    seconds = 0
    for part in label[1:].split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    parser.add_argument("jar", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    if not args.serial.startswith("emulator-"):
        parser.error("Use a disposable emulator")
    args.cadence = 120
    ui = Stress(args)
    started = ui.run("shell", "date '+%m-%d %H:%M:%S.000'")
    assert not ui.state()["viewers"]
    prefs = ET.fromstring(ui.run("shell", "run-as", PACKAGE, "cat", "shared_prefs/rooftoptv.xml"))
    buffer = prefs.find("int[@name='backBufferSec']")
    expect_rebind = buffer is not None and int(buffer.get("value", "0")) > 0
    ui.run("push", str(args.jar), "/data/local/tmp/guide-keys.jar")
    ui.start()
    expect(ui, "TV Guide")
    ui.hold(19, 8)
    ui.press(23)
    choose(ui, "Multiview")
    expect(ui, "Add Screen")
    ui.press(23)
    expect(ui, "Add Screen")
    expect(ui, "Assign Channel")
    ui.press(4)
    expect(ui, "Add Screen")
    assert not ui.state()["viewers"]
    ui.press(4)
    expect(ui, "TV Guide")
    ui.press(4)
    expect(ui, "Add Screen")
    ui.press(4)
    expect(ui, "TV Guide")
    ui.hold(19, 8)
    ui.press(23)
    choose(ui, "Exit Multiview")
    expect(ui, "TV Guide")
    print("PASS guide entry, empty assignment cancellation and browse Back", flush=True)

    ui.hold(19, 8)
    ui.hold(20, 3)
    for _ in range(4):
        if ui.focus_label(allow_pending=True) == ui.state()["airing"]["5.1"]:
            break
        ui.press(19)
    wait_until(lambda: ui.focus_label(allow_pending=True) == ui.state()["airing"]["5.1"],
               "Start this test with channel 5.1 selected")
    ui.press(23)
    expect(ui, "Watch Live")
    ui.press(23)
    original = views(ui, 1)
    absent(ui, "Connecting to channel 5.1...")
    before = mutations(ui)
    time.sleep(12)  # Give the VOD fixture enough position for a rewind.
    ui.press(23)
    expect(ui, "Play/Pause")
    start = offset(ui)
    ui.run("shell", "input", "keyevent", "21", "23")  # -15s from Play/Pause
    wait_until(lambda: offset(ui) > start + 5, "Single-view rewind did not move the playhead")
    for _ in range(8):
        ui.press(22)
    ui.press(23)
    focus_tile(ui, "5.1")
    assert views(ui, 1) == original and mutations(ui) == before
    print("PASS fullscreen entry reuses the recording-backed attachment", flush=True)

    actions(ui, "5.1")
    choose(ui, "Add Screen")
    expect(ui, "Assign Channel")
    ui.hold(20, 2)
    assign(ui, "8.1")
    two = views(ui, 2)
    grid(ui, 2)
    assert original.items() <= two.items()
    second_viewer = next(iter(two.keys() - original.keys()))
    focus_tile(ui, "8.1")
    expect(ui, "Audio")
    actions(ui, "8.1")
    assert "Select Audio" not in text(ui)
    # Renew the popup with held navigation for longer than the original deadline.
    ui.hold(20, 55)
    expect(ui, "Tile Actions · 8.1")
    time.sleep(5.2)
    absent(ui, "Tile Actions · 8.1")
    focus_tile(ui, "8.1")
    actions(ui, "8.1")
    choose(ui, "Add Screen")
    expect(ui, "Assign Channel")
    ui.press(20)
    assign(ui, "9.1")
    three = views(ui, 3)
    grid(ui, 3)
    assert two.items() <= three.items()
    actions(ui, "9.1")
    choose(ui, "Add Screen")
    expect(ui, "Assign Channel")
    ui.press(20)
    assign(ui, "10.1")
    four = views(ui, 4)
    grid(ui, 4)
    assert three.items() <= four.items()
    ui.snapshot("four-tiles", frames=True)
    (ui.output / "four-tiles.codecs.txt").write_text(
        ui.run("shell", "dumpsys", "media.resource_manager"), encoding="utf-8")
    (ui.output / "four-tiles.layers.txt").write_text(
        ui.run("shell", "dumpsys", "SurfaceFlinger", "--list"), encoding="utf-8")
    print("PASS two, three and four tiles with audio following selection", flush=True)

    before = mutations(ui)
    ui.hold(21, 7, 19, 7, 22, 7, 20, 7, 21, 7, 19, 7)
    focus_tile(ui, "5.1")
    actions(ui, "5.1")
    choose(ui, "Captions On")
    actions(ui, "5.1")
    choose(ui, "Zoom Tile")
    expect(ui, "CC")
    ui.press(23)
    expect(ui, "Tile Actions")
    ui.run("shell", "input", "keyevent", "89", "90", "127", "85")  # Rewind, forward, pause, play/pause.
    labels = text(ui)
    assert not labels.intersection({"−15s", "-15s", "+30s", "Live", "LIVE", "Play/Pause"}), labels
    assert not any(re.fullmatch(r"-\d+(?::\d{2}){1,2}", label) for label in labels)
    assert views(ui, 4) == four and mutations(ui) == before
    print("PASS zoom has no timeshift controls or clock and media keys leave viewers attached", flush=True)
    ui.press(20)
    absent(ui, "Tile Actions")
    ui.press(4)
    focus_tile(ui, "5.1")
    for _ in range(3):
        ui.press(4)
        expect(ui, "TV Guide")
        wait_until(lambda: any(node.get("content-desc") == "Live preview 5.1" for node in ui.ui().iter("node")),
                   "Selected tile did not bind its guide preview")
        (ui.output / "guide-preview.png").write_bytes(
            subprocess.check_output([*ui.adb, "exec-out", "screencap", "-p"], timeout=10))
        wait_until(lambda: ui.focus_label(allow_pending=True) == ui.state()["airing"]["5.1"],
                   "Guide did not anchor to the selected tile")
        ui.press(4)
        focus_tile(ui, "5.1")
    assert views(ui, 4) == four and mutations(ui) == before
    print("PASS rapid tile reversals, zoom controls and three guide round trips", flush=True)

    actions(ui, "5.1")
    choose(ui, "Change Channel")
    expect(ui, "Assign Channel")
    ui.press(20)
    assign(ui, "7.1")
    expect(ui, "No tuners available")
    assert views(ui, 3) == {sid: lease for sid, lease in four.items() if sid not in original}
    actions(ui, "7.1")
    choose(ui, "Change Channel")
    expect(ui, "Assign Channel")
    ui.press(4)
    focus_tile(ui, "7.1")
    actions(ui, "7.1")
    choose(ui, "Remove Screen")
    focus_tile(ui, "8.1")
    healthy = views(ui, 3)
    print("PASS recording-backed replacement, tuner denial isolation and assignment cancellation", flush=True)

    focus_tile(ui, "8.1")
    actions(ui, "8.1")
    choose(ui, "Add Screen")
    expect(ui, "Assign Channel")
    ui.hold(19, 2)
    assign(ui, "5.1")
    assert healthy.items() <= views(ui, 4).items()
    focus_tile(ui, "5.1")
    actions(ui, "5.1")
    choose(ui, "Remove Screen")
    assert views(ui, 3) == healthy
    ui.hold(21, 5, 19, 5)
    focus_tile(ui, "8.1")
    print("PASS add and remove a recording-backed tile without changing other viewers", flush=True)

    before = mutations(ui)
    options(ui, offline="8.1")
    wait_until(lambda: "Stream interrupted" in text(ui), "Heartbeat failure did not interrupt the tile", timeout=35)
    options(ui)
    wait_until(lambda: mutations(ui).count(("watch", "8.1")) > before.count(("watch", "8.1")),
               "Interrupted tile did not start recovery", timeout=45)
    absent(ui, "Stream interrupted")
    focus_tile(ui, "8.1")
    other_viewers = {sid: lease for sid, lease in healthy.items() if sid != second_viewer}
    assert other_viewers.items() <= views(ui, 3).items()
    print("PASS interrupted tile recovers while other viewers remain attached", flush=True)
    options(ui, released="8.1")
    expect(ui, "Unable to resume playback")
    remaining = views(ui, 2)
    options(ui)
    actions(ui, "8.1")
    choose(ui, "Retry")
    assert remaining.items() <= views(ui, 3).items()
    actions(ui, "8.1")
    choose(ui, "Stop Playback")
    assert views(ui, 2) == remaining
    ui.press(22)
    focus_tile(ui, "9.1")
    actions(ui, "9.1")
    choose(ui, "Captions On")
    before_exit = mutations(ui)
    actions(ui, "9.1")
    choose(ui, "Exit Multiview")
    wait_until(lambda: len(ui.state()["viewers"]) == 1, "Exit Multiview did not retain exactly one viewer")
    retained = views(ui, 1)
    assert retained.items() <= remaining.items()
    assert mutations(ui)[len(before_exit):] == [("stop", "10.1")]
    ui.fullscreen()
    ui.press(4)
    expect(ui, "TV Guide")
    wait_until(lambda: ui.focus_label(allow_pending=True) == ui.state()["airing"]["9.1"],
               "Retained channel did not anchor the guide")
    ui.press(4)
    ui.fullscreen()
    assert views(ui, 1) == retained
    ui.press(23)
    wait_until(lambda: any(node.get("checked") == "true" and any(child.get("text") == "CC" for child in node.iter())
                           for node in ui.ui().iter("node")), "Retained fullscreen captions lost their enabled state")
    offset(ui)
    expect(ui, "-15s")
    # The same player can re-enter Multiview after being promoted.
    ui.run("shell", "input", "keyevent", *["22"] * 7, "23")
    focus_tile(ui, "9.1")
    actions(ui, "9.1")
    choose(ui, "Add Screen")
    expect(ui, "Assign Channel")
    ui.press(20)
    assign(ui, "10.1")
    assert retained.items() <= views(ui, 2).items()
    ui.press(21)
    focus_tile(ui, "9.1")
    actions(ui, "9.1")
    choose(ui, "Exit Multiview")
    assert views(ui, 1) == retained
    ui.fullscreen()
    ui.press(86)
    views(ui, 0)
    (ui.output / "stopped.codecs.txt").write_text(
        ui.run("shell", "dumpsys", "media.resource_manager"), encoding="utf-8")
    (ui.output / "stopped.layers.txt").write_text(
        ui.run("shell", "dumpsys", "SurfaceFlinger", "--list"), encoding="utf-8")
    print("PASS Exit Multiview retains the selected player and attachment, with captions, through guide Back", flush=True)
    logs = ui.run("shell", f"logcat -d -T '{started}' -v threadtime")
    (ui.output / "logcat.txt").write_text(logs, encoding="utf-8")
    assert not re.search(rf"(?:ANR in |Process: ){re.escape(PACKAGE)}\b", logs)
    players = re.findall(rf"\s{ui.pid}\s+\d+\s+I ExoPlayerImpl:\s+Init\b", logs)
    assert len(players) == 6 + expect_rebind, f"Unexpected player allocations: {len(players)}"
    releases = re.findall(rf"\s{ui.pid}\s+\d+\s+I ExoPlayerImpl:\s+Release\b", logs)
    assert len(releases) == len(players) - 1, "Only the idle single-view player should remain"


if __name__ == "__main__":
    main()
