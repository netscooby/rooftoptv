"""Exercise the default touch interface and shared live owner on a disposable emulator."""
import argparse
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree as ET

from navigation_revision import absent, expect, options, text, wait_until
from navigation_stress import PACKAGE, Stress


def bounds(node):
    return tuple(map(int, re.findall(r"[0-9]+", node.get("bounds", ""))))


def tap_node(ui, label):
    node = next((node for node in ui.ui().iter("node") if label in (node.get("text"), node.get("content-desc"))), None)
    assert node is not None, f"Missing touch target {label}"
    x1, y1, x2, y2 = bounds(node)
    assert x2 > x1 and y2 > y1, f"Touch target is clipped: {label}"
    ui.run("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))


def visible_channels(ui):
    return {node.get("text"): bounds(node) for node in ui.ui().iter("node")
            if re.fullmatch(r"\d+\.\d+", node.get("text") or "") and bounds(node) != (0, 0, 0, 0)}


def program_cells(ui, prefix):
    return [node for node in ui.ui().iter("node")
            if node.get("clickable") == "true" and any((child.get("text") or "").startswith(prefix) for child in node)]


def viewport_time(ui):
    return next(label for label in text(ui) if " · " in label)


def swipe_timeline(ui, pixels):
    width, height = screen_size(ui)
    x = width - 22 if pixels < 0 else 110
    y = height // 3
    ui.run("shell", "input", "swipe", str(x), str(y), str(x + pixels), str(y), "800")


def live_tv(ui):
    tap_node(ui, "Navigation menu")
    tap_node(ui, "Live TV")


def screen_size(ui):
    x1, y1, x2, y2 = bounds(next(ui.ui().iter("node")))
    return x2 - x1, y2 - y1


def controls(ui):
    for _ in range(5):
        nodes = list(ui.ui().iter("node"))
        labels = {node.get("text") for node in nodes}
        if "Channels" in labels:
            return
        target = next((node for node in nodes if node.get("text") == "GOT IT"), nodes[0])
        x1, y1, x2, y2 = bounds(target)
        ui.run("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
    raise AssertionError("Tap did not reveal playback controls")


def live_delay(ui):
    labels = text(ui)
    if "LIVE" in labels:
        return 0
    lag = next((re.fullmatch(r"-(\d+):(\d\d)", label) for label in labels
                if re.fullmatch(r"-\d+:\d\d", label)), None)
    return int(lag[1]) * 60 + int(lag[2]) if lag else None


def captions_enabled(ui):
    return any(node.get("checked") == "true" and any(child.get("text") == "CC" for child in node.iter())
               for node in ui.ui().iter("node"))


def watchers(ui):
    return dict(ui.state()["viewers"])


def watches(ui):
    return [event["guide"] for event in ui.state()["requests"] if event["op"] == "watch"]


def set_prefs(ui, xml):
    cmd = f"run-as {PACKAGE} sh -c 'cat > shared_prefs/rooftoptv.xml'"
    subprocess.run([*ui.adb, "shell", "-T", cmd], input=xml, text=True, encoding="utf-8", check=True)


def screenshot(ui, filename):
    image = subprocess.check_output([*ui.adb, "exec-out", "screencap", "-p"], timeout=15)
    (ui.output / filename).write_bytes(image)


def exercise(ui):
    ui.run("shell", "wm", "size", "420x820")
    ui.run("shell", "settings", "put", "system", "accelerometer_rotation", "0")
    ui.run("shell", "settings", "put", "system", "user_rotation", "0")
    ui.run("logcat", "-c")
    ui.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
    expect(ui, "Now")
    width, height = screen_size(ui)
    assert width < height, (width, height)
    assert not watches(ui) and not watchers(ui)
    portrait = visible_channels(ui)
    assert 8 <= len(portrait) <= 12, portrait
    assert {"Options", "Earlier", "Later", "Live TV"}.isdisjoint(text(ui))
    screenshot(ui, "guide-portrait.png")

    tap_node(ui, "Navigation menu")
    expect(ui, "Recordings")
    expect(ui, "Multiview")
    tap_node(ui, "Search")
    expect(ui, "Search guide")
    ui.press(4)
    expect(ui, "Now")
    options(ui, unavailable=1)
    tap_node(ui, "Navigation menu")
    tap_node(ui, "Refresh guide")
    expect(ui, "Guide offline · showing last listings")
    options(ui)
    tap_node(ui, "Refresh")
    absent(ui, "Guide offline · showing last listings")

    tap_node(ui, "Guide filters, All Channels")
    tap_node(ui, "Favorites")
    assert set(visible_channels(ui)) == {"5.1"}
    tap_node(ui, "Guide filters, Favorites")
    tap_node(ui, "HD Only")
    assert "7.1" not in visible_channels(ui) and "8.1" in visible_channels(ui)
    tap_node(ui, "Guide filters, HD Only")
    tap_node(ui, "All Channels")
    tap_node(ui, "Guide filters, All Channels")
    tap_node(ui, "Program type")
    tap_node(ui, "Movies")
    expect(ui, "No channels match these filters")
    tap_node(ui, "Guide filters, All Channels, Movies")
    tap_node(ui, "Clear program type")
    assert "7.1" in visible_channels(ui)
    tap_node(ui, "Guide filters, All Channels")
    tap_node(ui, "Program type")
    tap_node(ui, "Sports")
    assert set(visible_channels(ui)) == {"5.1"}
    tap_node(ui, "Guide filters, All Channels, Sports")
    tap_node(ui, "Clear program type")

    airing = ui.state()["airing"]["5.1"]
    labels_before = text(ui)
    swipe_timeline(ui, -150)
    assert visible_channels(ui) == portrait, "Horizontal swipe moved the fixed channel column"
    labels_after = text(ui)
    assert labels_before != labels_after, "Timeline labels did not move"
    assert not watches(ui)
    wait_until(lambda: any(label.startswith("Fixture Live Program 049") for label in text(ui)),
               "Future program did not appear after synchronized swipe")
    future = next(label for label in labels_after if label.startswith("Fixture Live Program 049"))
    tap_node(ui, future)
    expect(ui, "Scheduled")
    expect(ui, "Close")
    assert "Watch Live" not in text(ui)
    ui.press(4)
    expect(ui, "Now")
    assert any(node.get("checked") == "true" or node.get("selected") == "true"
               for node in program_cells(ui, future)), "Closing details lost the program selection"
    tap_node(ui, "Now")

    ui.run("shell", "settings", "put", "system", "user_rotation", "1")
    wait_until(lambda: (size := screen_size(ui))[0] > size[1], "Guide did not rotate to landscape")
    landscape = text(ui)
    assert sum(label.startswith("Fixture Live Program ") for label in landscape) > sum(
        label.startswith("Fixture Live Program ") for label in labels_before), landscape
    assert {"Options", "Earlier", "Later", "Live TV"}.isdisjoint(landscape)
    short = bounds(program_cells(ui, "Fixture Live Program 049")[0])
    long = bounds(program_cells(ui, "Fixture Live Program 050")[0])
    assert abs((long[2] - long[0]) / (short[2] - short[0]) - 3) < 0.1, (short, long)
    assert abs(short[2] - long[0]) <= 1, (short, long)
    screenshot(ui, "guide-landscape.png")
    ui.run("shell", "settings", "put", "system", "user_rotation", "0")
    wait_until(lambda: (size := screen_size(ui))[0] < size[1], "Guide did not return to portrait")
    print("PASS compact portrait density, landscape span, pinned channels, horizontal timeline, filters and Now", flush=True)
    tap_node(ui, airing)
    expect(ui, "Synthetic stress listing.")
    assert not watches(ui)
    tap_node(ui, "Watch Live")
    wait_until(lambda: len(watchers(ui)) == 1, "Initial viewer was not attached")
    attached = watchers(ui)
    wait_until(lambda: not any(label.startswith("Connecting to channel") for label in text(ui)),
               "Phone did not render live video")
    controls(ui)
    tap_node(ui, "CC")
    wait_until(lambda: captions_enabled(ui), "The CC toggle did not enable captions")
    controls(ui)
    tap_node(ui, "Pause")
    expect(ui, "Play")
    tap_node(ui, "−15s")
    wait_until(lambda: (lag := live_delay(ui)) is not None and lag > 12,
               "Rewind did not move behind the live edge")
    rewound = live_delay(ui)
    assert watchers(ui) == attached
    tap_node(ui, "Go Live")
    tap_node(ui, "Play")
    wait_until(lambda: (lag := live_delay(ui)) is not None and lag <= rewound - 6,
               "Go Live did not move the playhead toward the current live position")

    ui.run("shell", "settings", "put", "system", "user_rotation", "1")
    wait_until(lambda: (size := screen_size(ui))[0] > size[1], "Display did not rotate to landscape")
    wait_until(lambda: "Buffering…" not in text(ui), "Video did not render after rotation")
    controls(ui)
    assert captions_enabled(ui)
    screenshot(ui, "live-landscape.png")
    ui.run("shell", "settings", "put", "system", "user_rotation", "0")
    wait_until(lambda: (size := screen_size(ui))[0] < size[1], "Display did not return to portrait")
    assert watchers(ui) == attached and watches(ui) == ["5.1"]
    print("PASS portrait guide, future/details, pause, rewind, Go Live, captions and rotation with the same viewer",
          flush=True)

    controls(ui)
    ui.press(4)
    absent(ui, "Channels")
    # The bar can auto-hide while the API 28 accessibility dump is in flight.
    if "Now" not in text(ui):
        ui.press(4)
    expect(ui, "Now")
    # Move the guide clock and scroll to keep an identifiable row on screen.
    swipe_timeline(ui, -140)
    width, height = screen_size(ui)
    ui.run("shell", "input", "swipe", str(width // 2), str(height * 3 // 4),
           str(width // 2), str(height // 3), "450")
    before = visible_channels(ui)
    before_time = viewport_time(ui)
    assert before
    live_tv(ui)
    absent(ui, "Now")
    ui.press(4)
    expect(ui, "Now")
    assert before == visible_channels(ui)
    assert before_time == viewport_time(ui)
    live_tv(ui)
    controls(ui)
    tap_node(ui, "Channels")
    expect(ui, "Choose channel")
    options(ui, busy=1)
    target = next(label for label in text(ui) if label.startswith("8.1  "))
    tap_node(ui, target)
    expect(ui, "No tuners available")
    assert watchers(ui) == {}
    options(ui)
    tap_node(ui, "Retry")
    wait_until(lambda: len(watchers(ui)) == 1, "Retry did not attach a viewer")
    assert watches(ui) == ["5.1", "8.1", "8.1"]
    print("PASS system Back, guide scroll restoration, channel switch, capacity failure and explicit Retry", flush=True)

    wait_until(lambda: not any(label.startswith("Connecting to channel") for label in text(ui)),
               "Retry did not restore video")
    options(ui, offline="8.1")
    wait_until(lambda: watches(ui).count("8.1") > 2, "Connection interruption did not trigger bounded recovery", timeout=44)
    options(ui)
    wait_until(lambda: len(watchers(ui)) == 1, "Connection recovery left an unexpected number of viewers")
    ui.press(3)
    wait_until(lambda: not watchers(ui), "Home did not release the active viewer")
    num_watches = len(watches(ui))
    ui.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
    expect(ui, "Now")
    assert not watchers(ui) and len(watches(ui)) == num_watches
    live_tv(ui)
    expect(ui, "Choose channel")
    tap_node(ui, "5.1  Fixture Live")
    wait_until(lambda: len(watchers(ui)) == 1, "A viewer was not attached after Home")
    wait_until(lambda: not any(label.startswith("Connecting to channel") for label in text(ui)),
               "Live video did not render after Home")
    controls(ui)
    tap_node(ui, "Stop")
    expect(ui, "Now")
    wait_until(lambda: not watchers(ui), "On-screen Stop did not release the viewer")
    app_pid = ui.run("shell", "pidof", PACKAGE)
    log = ui.run("logcat", "-d", "-v", "threadtime", "--pid", app_pid, "-s", "ExoPlayerImpl")
    assert len(re.findall(r"I ExoPlayerImpl:\s+Init\b", log)) == 1, log
    print("PASS connection recovery, Home and explicit Stop cleanup, no foreground autoplay and one Media3 player", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    parser.add_argument("output", type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    if not args.serial.startswith("emulator-"):
        parser.error("Use a disposable emulator")
    args.cadence = 120
    ui = Stress(args)
    prefs_file = "shared_prefs/rooftoptv.xml"
    source_prefs = ui.run("shell", "run-as", PACKAGE, "cat", prefs_file)
    prefs = ET.fromstring(source_prefs)
    assert prefs.findtext("string[@name='server']") == f"http://127.0.0.1:{ui.port}"
    screen = ui.run("shell", "wm", "size")
    old_size = re.search(r"Override size: ([0-9]+x[0-9]+)", screen)
    rotation = {name: ui.run("shell", "settings", "get", "system", name)
                for name in ("accelerometer_rotation", "user_rotation")}
    old_autoplay = prefs.find("boolean[@name='playLastChannel']")
    if old_autoplay is None:
        old_autoplay = ET.SubElement(prefs, "boolean", name="playLastChannel")
    old_autoplay.set("value", "true")
    saved_channel = prefs.find(f"string[@name='lastPlayed:http://127.0.0.1:{ui.port}']")
    if saved_channel is None:
        saved_channel = ET.SubElement(prefs, "string", name=f"lastPlayed:http://127.0.0.1:{ui.port}")
    saved_channel.text = "5.1"
    ui.run("shell", "am", "force-stop", PACKAGE)
    set_prefs(ui, ET.tostring(prefs, encoding="unicode"))
    try:
        exercise(ui)
    finally:
        try:
            options(ui)
            ui.press(3)
            wait_until(lambda: not watchers(ui), "Fixture viewer remained after app was backgrounded")
        finally:
            ui.run("shell", "am", "force-stop", PACKAGE)
            set_prefs(ui, source_prefs)
            ui.run("shell", "wm", "size", old_size[1] if old_size else "reset")
            for name, value in rotation.items():
                if value == "null":
                    ui.run("shell", "settings", "delete", "system", name)
                else:
                    ui.run("shell", "settings", "put", "system", name, value)
            ui.press(19)  # The next remote regression needs the emulator out of touch mode.


if __name__ == "__main__":
    main()
