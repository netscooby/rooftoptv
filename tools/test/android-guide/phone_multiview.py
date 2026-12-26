"""Exercise touch Multiview with the shared owners and a disposable phone emulator."""
import argparse
from pathlib import Path
import re
import time

from navigation_revision import expect, options, text, wait_until
from navigation_stress import PACKAGE, Stress
from phone_navigation import (bounds, captions_enabled, controls, live_delay, screen_size, screenshot,
                              swipe_timeline, tap_node, viewport_time, visible_channels, watchers, watches)


def board(ui):
    return {node.get("content-desc").removeprefix("Tile "): node for node in ui.ui().iter("node")
            if re.fullmatch(r"Tile \d+\.\d+", node.get("content-desc", ""))}


def wait_tiles(ui, *channels):
    wait_until(lambda: tuple(board(ui)) == channels, f"Expected tiles {channels}")


def active(ui):
    return [channel for channel, node in board(ui).items()
            if node.get("selected") == "true" or node.get("checked") == "true"]


def tap_bounds(ui, box):
    x1, y1, x2, y2 = box
    ui.run("shell", "input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))


def info(ui, channel, detail=""):
    return any(label.startswith(f"{channel} ") and (not detail or detail in label) for label in text(ui))


def add(ui, channel):
    if board(ui):
        reveal_board(ui)
    tap_node(ui, "Add channel")
    expect(ui, "Now")
    tap_node(ui, channel)


def reveal_board(ui):
    selected = [node for node in board(ui).values()
                if node.get("selected") == "true" or node.get("checked") == "true"]
    assert len(selected) == 1
    tap_bounds(ui, bounds(selected[0]))


def transient_controls(root):
    labels = {value for node in root.iter("node")
              for value in (node.get("text"), node.get("content-desc"))}
    return {"Multiview", "Tile actions"} & labels


def action(ui, label):
    for _ in range(3):
        reveal_board(ui)
        button = next((node for node in ui.ui().iter("node")
                       if node.get("content-desc") == "Tile actions" or node.get("text") == "Tile actions"), None)
        if button is None:
            continue
        tap_bounds(ui, bounds(button))
        target = next((node for node in ui.ui().iter("node") if node.get("text") == label), None)
        if target is not None:
            tap_bounds(ui, bounds(target))
            return
    raise AssertionError(f"Could not select {label} from the tile actions")


def views(ui, count):
    wait_until(lambda: len(watchers(ui)) == count, f"Expected {count} attached viewers")
    return watchers(ui)


def rotate(ui, landscape):
    ui.run("shell", "settings", "put", "system", "user_rotation", "1" if landscape else "0")
    wait_until(lambda: ((size := screen_size(ui))[0] > size[1]) == landscape, "Display did not rotate")


def inits(ui):
    pid = ui.run("shell", "pidof", PACKAGE)
    log = ui.run("logcat", "-d", "-v", "threadtime", "--pid", pid, "-s", "ExoPlayerImpl")
    return len(re.findall(r"I ExoPlayerImpl:\s+Init\b", log))


def layout(ui, count, landscape):
    cells = [bounds(node) for node in board(ui).values()]
    assert len(cells) == count, cells
    for x1, y1, x2, y2 in cells:
        assert (x2 - x1) > 75 and abs((x2 - x1) / (y2 - y1) - 16 / 9) < 0.12, cells
    first, second = cells[:2]
    if count == 2:
        assert (first[2] <= second[0] and first[1] == second[1]) if landscape else (
            first[3] <= second[1] and first[0] == second[0]), cells
    elif count == 3:
        assert (first[2] <= second[0]) if landscape else (first[3] <= second[1]), cells
        assert (first[2] - first[0]) >= 1.9 * (second[2] - second[0]), cells
    else:
        assert first[2] <= second[0] and first[1] == second[1] and first[3] <= cells[2][1], cells
    screenshot(ui, f"{count}-{'landscape' if landscape else 'portrait'}.png")


def open_board(ui):
    tap_node(ui, "Navigation menu")
    tap_node(ui, "Multiview")


def exercise(ui):
    ui.run("shell", "wm", "size", "420x820")
    ui.run("shell", "settings", "put", "system", "accelerometer_rotation", "0")
    ui.run("shell", "settings", "put", "system", "user_rotation", "0")
    ui.run("logcat", "-c")
    ui.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
    expect(ui, "Now")
    swipe_timeline(ui, -70)
    guide = (visible_channels(ui), viewport_time(ui))
    open_board(ui)
    expect(ui, "Add channel")
    assert not watches(ui) and not watchers(ui)
    tap_node(ui, "Add channel")
    expect(ui, "Now")
    ui.press(4)
    expect(ui, "Add channel")
    assert not watches(ui)

    channels = ["5.1", "8.1", "9.1", "10.1"]
    for count, channel in enumerate(channels, 1):
        add(ui, channel)
        wait_tiles(ui, *channels[:count])
        assert active(ui) == [channel], {key: node.attrib for key, node in board(ui).items()}
        attached = views(ui, count)
        allocations = inits(ui)
        if count > 1:
            layout(ui, count, False)
            rotate(ui, True)
            layout(ui, count, True)
            rotate(ui, False)
        assert watchers(ui) == attached and watches(ui) == channels[:count] and inits(ui) == allocations
    four = views(ui, 4)
    allocations = inits(ui)
    print("PASS empty entry, cancellation, and two, three and four tile layouts in both orientations", flush=True)

    targets = {key: bounds(node) for key, node in board(ui).items()}
    wait_until(lambda: not transient_controls(ui.ui()), "Both controls should hide on inactivity", timeout=9)
    ui.run("shell", "input", "tap", "10", "125")
    assert transient_controls(ui.ui()) == {"Multiview", "Tile actions"}, "A tap away from the tiles did not reveal controls"
    assert {key: bounds(node) for key, node in board(ui).items()} == targets
    tap_bounds(ui, targets["5.1"])
    start = time.monotonic()
    assert transient_controls(ui.ui()) == {"Multiview", "Tile actions"}
    time.sleep(max(0, start + 2.6 - time.monotonic()))
    tap_bounds(ui, targets["8.1"])
    wait_until(lambda: info(ui, "8.1", "Audio"), "Channel info did not follow audio", timeout=4)
    time.sleep(max(0, start + 5.1 - time.monotonic()))
    assert transient_controls(ui.ui()) == {"Multiview", "Tile actions"}, "The old deadline hid the controls after the audio switch"
    wait_until(lambda: not transient_controls(ui.ui()), "Title and three-dot controls did not time out", timeout=7)
    assert not info(ui, "8.1")
    assert active(ui) == ["8.1"], "Control timeout cleared the selected tile"
    tap_bounds(ui, targets["8.1"])
    revealed = ui.ui()
    assert transient_controls(revealed) == {"Multiview", "Tile actions"}, "Re-tapping active tile did not reveal controls"
    more = next(node for node in revealed.iter("node") if node.get("content-desc") == "Tile actions")
    tap_bounds(ui, bounds(more))
    expect(ui, "Zoom")
    time.sleep(5.2)
    expect(ui, "Remove channel")
    ui.press(4)
    assert transient_controls(ui.ui()) == {"Multiview", "Tile actions"}, "Dismissing tile actions did not reset the timer"
    wait_until(lambda: not transient_controls(ui.ui()), "Controls did not hide after dismissing tile actions", timeout=9)
    assert active(ui) == ["8.1"]
    assert watches(ui) == channels
    tap_node(ui, "Tile 5.1")
    action(ui, "Captions On")
    wait_until(lambda: info(ui, "5.1", "CC"), "Caption toggle did not reveal tile info", timeout=4)
    tap_node(ui, "Tile 8.1")
    action(ui, "Close")
    assert active(ui) == ["8.1"]
    tap_node(ui, "Tile 5.1")
    action(ui, "Zoom")
    if "GOT IT" in text(ui):
        tap_node(ui, "GOT IT")
    expect(ui, "Back to Multiview")
    wait_tiles(ui, "5.1")
    assert {"−15s", "Go Live", "Pause"}.isdisjoint(text(ui))
    screenshot(ui, "zoom-portrait.png")
    rotate(ui, True)
    wait_tiles(ui, "5.1")
    expect(ui, "Back to Multiview")
    screenshot(ui, "zoom-landscape.png")
    tap_node(ui, "Tile actions")
    expect(ui, "Captions Off")
    tap_node(ui, "Change channel")
    expect(ui, "Now")
    assert watchers(ui) == four and watches(ui) == channels
    ui.press(4)
    expect(ui, "Back to Multiview")
    wait_tiles(ui, "5.1")
    ui.press(4)
    wait_tiles(ui, *channels)
    assert active(ui) == ["5.1"]
    rotate(ui, False)
    ui.press(4)
    expect(ui, "Now")
    assert (visible_channels(ui), viewport_time(ui)) == guide
    assert watchers(ui) == four and watches(ui) == channels
    ui.press(4)
    wait_tiles(ui, *channels)
    wait_until(lambda: info(ui, "5.1", "CC"), "Guide return did not reveal channel info", timeout=4)
    assert inits(ui) == allocations
    print("PASS shared title and three-dot timeout/reset, audio selection, popup dismissal, zoom and Guide Back",
          flush=True)

    tap_node(ui, "Tile 10.1")
    action(ui, "Remove channel")
    wait_tiles(ui, *channels[:3])
    three = views(ui, 3)
    assert three.items() < four.items()
    tap_node(ui, "Tile 9.1")
    tap_node(ui, "Navigation menu")
    time.sleep(5.2)
    tap_node(ui, "Guide")
    expect(ui, "Now")
    assert watchers(ui) == three
    tap_node(ui, "8.1")
    expect(ui, "Already showing 8.1")
    assert watchers(ui) == three and watches(ui) == channels
    tap_node(ui, "7.1")
    wait_tiles(ui, "5.1", "8.1", "7.1")
    assert active(ui) == ["7.1"]
    expect(ui, "No tuners available")
    other = views(ui, 2)
    assert other.items() < three.items()
    time.sleep(5.1)
    assert "No tuners available" in text(ui) and not info(ui, "7.1")
    assert not transient_controls(ui.ui())
    action(ui, "Retry")
    expect(ui, "No tuners available")
    assert views(ui, 2) == other and watches(ui).count("7.1") == 2
    action(ui, "Change channel")
    expect(ui, "Now")
    assert watchers(ui) == other
    tap_node(ui, "Now")
    listing = ui.state()["airing"]["8.1"]
    tap_node(ui, listing)
    expect(ui, "Watch Live")
    tap_node(ui, "Record")
    expect(ui, "No extra time")
    tap_node(ui, "Record This Program")
    wait_until(lambda: len(ui.state()["schedule_requests"]) == 1, "Program was not submitted")
    assert watchers(ui) == other and watches(ui).count("7.1") == 2
    expect(ui, "Close")
    tap_node(ui, "Close")
    ui.press(4)
    wait_tiles(ui, "5.1", "8.1", "7.1")
    assert active(ui) == ["7.1"] and watchers(ui) == other

    action(ui, "Change channel")
    expect(ui, "Now")
    tap_node(ui, "Now")
    tap_node(ui, ui.state()["airing"]["9.1"])
    expect(ui, "Watch Live")
    tap_node(ui, "Watch Live")
    wait_tiles(ui, "5.1", "8.1", "9.1")
    assert active(ui) == ["9.1"] and other.items() < views(ui, 3).items()
    assert watches(ui) == channels + ["7.1", "7.1", "9.1"]
    options(ui, released="9.1")
    expect(ui, "Unable to resume playback")
    wait_until(lambda: watchers(ui) == other, "Failed tile did not release its viewer")
    options(ui)
    action(ui, "Retry")
    assert other.items() < views(ui, 3).items()
    assert inits(ui) == allocations
    assert ui.state()["recordings"]["active"] == "recording"
    print("PASS both compact Guide paths, recording without replacement, isolated failures, Retry and stable player count", flush=True)

    tap_node(ui, "Tile 5.1")
    before_exit = watches(ui)
    action(ui, "Exit Multiview")
    retained = views(ui, 1)
    assert retained.items() < other.items() and watches(ui) == before_exit
    controls(ui)
    assert captions_enabled(ui)
    tap_node(ui, "Pause")
    expect(ui, "Play")
    tap_node(ui, "−15s")
    wait_until(lambda: (lag := live_delay(ui)) is not None and lag > 12, "Promoted playback lost normal live seek")
    tap_node(ui, "Play")
    tap_node(ui, "Stop")
    expect(ui, "Now")
    views(ui, 0)
    open_board(ui)
    add(ui, "5.1")
    add(ui, "8.1")
    views(ui, 2)
    ui.press(3)
    views(ui, 0)
    before_resume = watches(ui)
    ui.run("shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
    expect(ui, "Now")
    assert watches(ui) == before_resume and not watchers(ui)
    assert ui.state()["recordings"]["active"] == "recording"
    print("PASS promoted attachment and captions, ordinary live rewind, Stop, Home, no foreground autoplay or leaks",
          flush=True)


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
    prefs = ui.run("shell", "run-as", PACKAGE, "cat", "shared_prefs/rooftoptv.xml")
    assert f"http://127.0.0.1:{ui.port}" in prefs
    size = re.search(r"Override size: (\d+x\d+)", ui.run("shell", "wm", "size"))
    rotation = {key: ui.run("shell", "settings", "get", "system", key)
                for key in ("accelerometer_rotation", "user_rotation")}
    ui.run("shell", "am", "force-stop", PACKAGE)
    try:
        exercise(ui)
    except Exception:
        (ui.output / "failure.xml").write_text(ui.run("exec-out", "cat", "/sdcard/guide-stress.xml"), encoding="utf-8")
        screenshot(ui, "failure.png")
        raise
    finally:
        try:
            options(ui)
            ui.press(3)
            views(ui, 0)
        finally:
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
