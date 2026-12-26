"""Verify startup, nested focus, fullscreen controls and viewer ownership in the real Compose UI."""
import argparse
import time
from xml.etree import ElementTree as ET
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from navigation_stress import PACKAGE, Stress


def options(ui, **values):
    url = f"http://127.0.0.1:{ui.port}/fixture/options?{urlencode(values)}"
    with urlopen(Request(url, method="POST"), timeout=5) as response:
        assert response.status == 200


def wait_until(check, label, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.3)
    raise AssertionError(label)


def text(ui):
    return {node.get("text") for node in ui.ui().iter("node") if node.get("text")}


def expect(ui, label):
    wait_until(lambda: label in text(ui), label)


def absent(ui, label):
    wait_until(lambda: label not in text(ui), f"{label} is still visible")


def select(ui, direction, count):
    for _ in range(count):
        ui.press(direction)
    ui.press(23)


def operations(ui):
    return [request["op"] for request in ui.state()["requests"] if request["op"] != "ping"]


def check_airing(ui, channel):
    wait_until(lambda: ui.focus_label(allow_pending=True) == ui.state()["airing"][channel],
               f"Current program on {channel} did not get focus")


def selected_program(ui):
    # The overview always renders the full title, including when the history
    # boundary clips the selected grid cell too narrowly to expose its text.
    return next(node.get("text") for node in ui.ui().iter("node")
                if node.get("text", "").startswith("Fixture Live Program"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    parser.add_argument("output", type=Path)
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--adb", default="adb")
    args = parser.parse_args()
    if not args.serial.startswith("emulator-"):
        parser.error("Use a disposable emulator")
    args.cadence = 55
    ui = Stress(args)
    assert not ui.state()["viewers"], "Stop any previous fixture playback before running"
    prefs = ET.fromstring(ui.run("shell", "run-as", PACKAGE, "cat", "shared_prefs/rooftoptv.xml"))
    saved = prefs.find(f"string[@name='lastPlayed:http://127.0.0.1:{ui.port}']")
    initial_channel = saved.text if saved is not None else "5.1"
    options(ui, unavailable=1)
    before = operations(ui)
    ui.start()
    expect(ui, "Guide initialization failed")
    wait_until(lambda: ui.focus_label(allow_pending=True) == "Retry", "Retry did not get initial focus")
    ui.press(22)
    wait_until(lambda: ui.focus_label(allow_pending=True) == "Settings", "Settings did not get focus")
    ui.press(23)
    expect(ui, "Enter the address of your Rooftop TV server")
    ui.press(4)
    expect(ui, "Guide initialization failed")
    options(ui, watch_delay=8)
    ui.press(23)
    labels = text(ui)
    assert "Loading Guide Data..." in labels and "TV Guide" not in labels, labels
    expect(ui, "TV Guide")
    check_airing(ui, initial_channel)
    if initial_channel == "8.1":
        ui.press(19)
        ui.press(19)
        check_airing(ui, "5.1")
    assert operations(ui) == before
    print("PASS startup failure, Settings, slow Retry and Show Guide", flush=True)

    # From the initial program, two past half-hours reach the limit. Holding
    # Left can reach it, but a new press opens the side menu.
    for _ in range(6):
        selected = selected_program(ui)
        ui.press(21)
        labels = text(ui)
        if "Guide filters" in labels:
            break
    assert "Guide filters" in labels, labels
    ui.press(4)
    labels = text(ui)
    assert "Guide filters" not in labels
    focus = [node for node in ui.ui().iter("node") if node.get("focused") == "true"]
    assert len(focus) == 1 and (focus[0].get("selected") == "true" or focus[0].get("checked") == "true"), focus
    assert selected_program(ui) == selected, (focus[0].attrib, selected)
    ui.press(23)
    expect(ui, "Close")
    ui.press(4)
    absent(ui, "Close")
    assert selected_program(ui) == selected
    print("PASS Left-boundary sidebar and program dialog focus", flush=True)

    # With no viewer, Back returns to Now on the selected channel and stays there.
    ui.press(20)
    ui.press(22)
    ui.press(4)
    check_airing(ui, "7.1")
    ui.press(4)
    check_airing(ui, "7.1")
    assert operations(ui) == before
    ui.press(19)
    check_airing(ui, "5.1")
    print("PASS idle Back resets the timeline and retains the selected channel", flush=True)

    ui.press(19)
    ui.press(19)
    options(ui, busy=1, watch_delay=8)
    ui.press(23)
    labels = text(ui)
    assert "Connecting to channel 5.1..." in labels and "TV Guide" not in labels, labels
    expect(ui, "No tuners available")
    options(ui)
    ui.press(23)
    wait_until(lambda: bool(ui.state()["viewers"]), "Retry did not acquire an attachment")
    wait_until(lambda: not text(ui).intersection({"Connecting to channel 5.1...", "Stream interrupted", "Buffering...",
                                                 "No tuners available", "Unable to resume playback", "Retry"}),
               "Retry did not progress")
    attached = ui.state()["viewers"]
    after_retry = operations(ui)
    assert after_retry.count("watch") == before.count("watch") + 2, after_retry
    ui.press(23)
    expect(ui, "Play/Pause")
    ui.press(20)
    absent(ui, "Play/Pause")
    ui.press(23)
    expect(ui, "Play/Pause")
    ui.press(20)
    absent(ui, "Play/Pause")
    for _ in range(3):
        ui.press(4)
        expect(ui, "TV Guide")
        check_airing(ui, "5.1")
        ui.press(20)
        ui.press(22)
        time.sleep(0.25)
        ui.press(4)
        absent(ui, "TV Guide")
        ui.fullscreen()
    assert ui.state()["viewers"] == attached and operations(ui) == after_retry
    print("PASS immediate fullscreen, failed Watch, Retry, OK/Down and Back toggles", flush=True)

    ui.press(4)
    expect(ui, "TV Guide")
    check_airing(ui, "5.1")
    ui.press(20)
    ui.press(20)
    check_airing(ui, "8.1")
    ui.press(23)
    wait_until(lambda: ui.focus_label(allow_pending=True) == "Watch Live", "Watch Live did not get focus")
    options(ui, watch_delay=12)
    ui.press(23)
    expect(ui, "Connecting to channel 8.1...")
    labels = text(ui)
    assert "Connecting to channel 8.1..." in labels and "Connecting to channel 5.1..." not in labels, labels
    options(ui)
    wait_until(lambda: ui.state()["viewers"] and ui.state()["viewers"] != attached, "Channel switch did not attach")
    absent(ui, "Connecting to channel 8.1...")
    time.sleep(10)
    ui.press(4)
    expect(ui, "TV Guide")
    check_airing(ui, "8.1")
    print("PASS channel switch updates connecting status and guide entry", flush=True)
    for _ in range(12):
        ui.press(19)
    ui.press(23)
    expect(ui, "Resume Viewing")
    # TV Guide, Resume, Stop, Refresh, Multiview, Search, Filters, Recordings, Settings
    select(ui, 20, 8)
    expect(ui, "On startup")
    select(ui, 20, 1)
    expect(ui, "Play Last Channel  ✓")
    ui.press(4)
    expect(ui, "Resume Viewing")
    ui.press(4)
    absent(ui, "Resume Viewing")
    ui.press(23)
    expect(ui, "Resume Viewing")
    select(ui, 20, 10)
    wait_until(lambda: not ui.state()["viewers"], "Exit left an attachment active")
    before = operations(ui)
    ui.start()
    wait_until(lambda: bool(ui.state()["viewers"]), "Autoplay did not acquire an attachment")
    wait_until(lambda: "Loading Guide Data..." not in text(ui), "Autoplay did not leave startup")
    ui.fullscreen()
    assert operations(ui) == before + ["watch"], operations(ui)
    print("PASS nested Settings, Exit detach and single Play Last Channel Watch", flush=True)
    ui.press(86)  # MEDIA_STOP, so another run can reuse the fixture.
    wait_until(lambda: not ui.state()["viewers"], "Final Stop left an attachment active")
    for _ in range(12):
        ui.press(19)
    ui.press(23)
    expect(ui, "Settings")
    select(ui, 20, 6)
    expect(ui, "On startup")
    ui.press(23)
    expect(ui, "Show Guide  ✓")
    ui.run("reverse", "--remove", f"tcp:{ui.port}")
    try:
        ui.start()
        expect(ui, "Guide initialization failed")
        wait_until(lambda: ui.focus_label(allow_pending=True) == "Retry",
                   "Retry did not get focus when the server was unreachable")
    finally:
        ui.run("reverse", f"tcp:{ui.port}", f"tcp:{ui.port}")
    print("PASS unreachable server startup", flush=True)


if __name__ == "__main__":
    main()
