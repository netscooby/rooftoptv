"""Exercise the unified TV DVR library and Media3 player against the loopback fixture."""
import argparse
from pathlib import Path
import re

from multiview_navigation import choose, mutations, views
from navigation_revision import absent, expect, options, text, wait_until
from navigation_stress import Stress


def select_filter(ui, label):
    filters = ["All", "Recording", "Scheduled", "Completed", "Issues", "Series", "Refresh", "Back to Guide"]
    for _ in range(25):
        current = ui.focus_label(allow_pending=True)
        if current in filters:
            offset = filters.index(label) - filters.index(current)
            key = "22" if offset >= 0 else "21"
            ui.run("shell", "input", "keyevent", *([key] * abs(offset)), "23")
            return
        ui.press(19)
    raise AssertionError(f"Could not reach filter {label}")


def guide_menu(ui):
    ui.hold(19, 12)
    ui.press(23)


def open_library(ui):
    guide_menu(ui)
    choose(ui, "Recordings")
    expect(ui, "Recordings")


def confirm_with_held_select(ui):
    wait_until(lambda: ui.focus_label(allow_pending=True) == "Keep Recording", "Safe confirmation focus")
    ui.press(20)
    ui.hold(23, 8)


def open_row(ui, prefix):
    focus = ui.focus_label(allow_pending=True)
    if focus in {"All", "Recording", "Scheduled", "Completed", "Issues", "Series", "Refresh"}:
        ui.press(20)
    wait_until(lambda: (ui.focus_label(allow_pending=True) or "").startswith(prefix), f"{prefix} not focused")
    ui.press(23)
    expect(ui, prefix)


def playhead(ui):
    label = next(label for label in text(ui) if " / " in label and "recording" in label.lower())
    elapsed = label.rsplit("  ·  ", 1)[-1].split(" / ")[0]
    seconds = 0
    for part in elapsed.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


def captions_selected(ui):
    for node in ui.ui().iter("node"):
        if node.get("clickable") == "true" and any(child.get("text") == "CC" for child in node.iter()):
            return node.get("selected") == "true" or node.get("checked") == "true"
    raise AssertionError("Caption control not found")


def duration(ui):
    label = next((label for label in text(ui) if " / " in label and "recording" in label.lower()), "")
    if not label:
        ui.press(23)
        return 0
    minutes, seconds = re.search(r"/\s*(\d+):(\d\d)", label).groups()
    return int(minutes) * 60 + int(seconds)


def watch_first_channel(ui):
    ui.hold(19, 5)
    ui.hold(20, 3)
    ui.press(23)
    expect(ui, "Watch Live")
    ui.press(23)
    attachment = views(ui, 1)
    absent(ui, "Connecting to channel 5.1...")
    return attachment


def requests(ui):
    return ui.state()["recording_requests"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    parser.add_argument("jar", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    if not args.serial.startswith("emulator-"):
        parser.error("Use the disposable emulator and synthetic fixture")
    args.cadence = 120
    ui = Stress(args)
    ui.run("push", str(args.jar), "/data/local/tmp/guide-keys.jar")
    options(ui, empty_dvr=1, dvr_unavailable=1)
    ui.start()
    expect(ui, "TV Guide")
    open_library(ui)
    expect(ui, "Recordings unavailable: Fixture DVR unavailable")
    options(ui, empty_dvr=1)
    select_filter(ui, "Refresh")
    expect(ui, "No recordings in this view")
    options(ui, empty_dvr=0)
    select_filter(ui, "Refresh")
    open_row(ui, "Saved recording")
    expect(ui, "Fixture episode")
    expect(ui, "Saved position 1:30")
    assert not mutations(ui)
    ui.press(4)
    ui.press(4)
    expect(ui, "TV Guide")
    print("PASS unavailable, empty and populated library with no Watch", flush=True)

    attached = watch_first_channel(ui)
    ui.press(4)
    expect(ui, "TV Guide")
    open_library(ui)
    open_row(ui, "Saved recording")
    assert views(ui, 1) == attached
    choose(ui, "Resume")
    views(ui, 0)
    absent(ui, "Recordings")
    absent(ui, "Buffering...")
    ui.press(23)
    expect(ui, "Play/Pause")
    assert playhead(ui) >= 90
    ui.press(23)
    paused = playhead(ui)
    ui.run("shell", "input", "keyevent", "21", "23")
    assert playhead(ui) <= paused - 12
    captions_before = captions_selected(ui)
    ui.hold(22, 6)
    ui.run("shell", "input", "keyevent", "23", "21")
    assert captions_selected(ui) != captions_before
    ui.press(4)
    ui.press(4)
    expect(ui, "Saved recording")
    wait_until(lambda: ["rstop", "saved"] in requests(ui), "DVR report was not closed")
    assert not ui.state()["recording_viewers"]
    choose(ui, "Play From Beginning")
    absent(ui, "Recordings")
    absent(ui, "Buffering...")
    ui.press(23)
    expect(ui, "Play/Pause")
    assert playhead(ui) < 30
    ui.press(23)
    ui.run("shell", "input", "keyevent", "22", "22", "22", "23")
    assert duration(ui) - playhead(ui) <= 2
    ui.run("shell", "input", "keyevent", "21", "21", "21", "21", "21", "21", "23")
    assert playhead(ui) <= 1
    ui.run("shell", "input", "keyevent", *["22"] * 7, "23")
    wait_until(lambda: requests(ui).count(["rstop", "saved"]) >= 2, "Stop Playback did not release its viewer")
    wait_until(lambda: (ui.focus_label(allow_pending=True) or "").startswith("Saved recording"), "Stop did not restore the row")
    player_log = ui.run("logcat", "-d", "-v", "threadtime", "--pid", ui.pid, "-s", "ExoPlayerImpl")
    assert len(re.findall(r"I ExoPlayerImpl:\s+Init\b", player_log)) == 1, player_log
    print("PASS live detach, player reuse, resume, pause, seek, captions, start over and Back", flush=True)

    open_row(ui, "Saved recording")
    options(ui, dvr_rejected=1)
    choose(ui, "Delete")
    expect(ui, "Delete this recording and its files?")
    choose(ui, "Delete")
    expect(ui, "Recording update failed: Fixture rejected recording update")
    assert requests(ui).count(["delete", "saved"]) == 1
    options(ui)
    choose(ui, "Delete")
    expect(ui, "Delete this recording and its files?")
    choose(ui, "Delete")
    absent(ui, "Delete")
    assert requests(ui).count(["delete", "saved"]) == 2

    select_filter(ui, "Scheduled")
    open_row(ui, "Future recording")
    choose(ui, "Cancel Recording")
    expect(ui, "Cancel this scheduled recording?")
    confirm_with_held_select(ui)
    expect(ui, "No recordings in this view")
    assert requests(ui).count(["cancel", "schedule"]) == 1

    select_filter(ui, "Recording")
    open_row(ui, "Active recording")
    choose(ui, "Watch From Start")
    absent(ui, "Recordings")
    absent(ui, "Buffering...")
    ui.press(23)
    expect(ui, "Play/Pause")
    assert playhead(ui) < 12, "Watch From Start opened near the live edge"
    initial_duration = duration(ui)
    ui.press(23)
    wait_until(lambda: duration(ui) > initial_duration, "Growing timeline did not advance", timeout=15)
    ui.press(86)
    open_row(ui, "Active recording")
    choose(ui, "Stop Recording")
    expect(ui, "Stop the recording now? The server will finalize available media.")
    choose(ui, "Stop Recording")
    expect(ui, "No recordings in this view")
    assert requests(ui).count(["cancel", "active"]) == 1

    select_filter(ui, "Completed")
    # Previously focused completed row may have been removed by deletion.
    open_row(ui, "Active recording")
    expect(ui, "Stopped early")
    expect(ui, "Play")
    ui.press(4)
    select_filter(ui, "Issues")
    open_row(ui, "Failed recording")
    expect(ui, "Tuner unavailable")
    assert "Play" not in text(ui)
    ui.press(4)
    ui.press(20)
    open_row(ui, "Archive 051")
    expect(ui, "stopped early: the recordings drive is nearly full")
    expect(ui, "Play")
    ui.press(4)
    select_filter(ui, "Completed")
    ui.press(20)
    wait_until(lambda: (ui.focus_label(allow_pending=True) or "").startswith("Active recording"), "Completed selection was lost")
    ui.press(20)
    open_row(ui, "Unavailable recording")
    ui.run("logcat", "-c")
    choose(ui, "Play")
    wait_until(lambda: "Response code: 404" in ui.run("logcat", "-d", "-s", "ExoPlayerImplInternal"),
               "Media3 did not report the missing playlist", timeout=35)
    # API 28's UIAutomator can return a null root for the black error screen.
    options(ui, dvr_recovered=1)
    ui.press(23)
    absent(ui, "Buffering...")
    ui.press(23)
    expect(ui, "Play/Pause")
    ui.press(86)
    wait_until(lambda: (ui.focus_label(allow_pending=True) or "").startswith("Unavailable recording"),
               "Stop did not restore the recovered recording row")
    ui.press(20)
    open_row(ui, "Short recording")
    choose(ui, "Play")
    absent(ui, "Recordings")
    wait_until(lambda: ["rstop", "short"] in requests(ui), "Finished recording did not release its viewer")
    expect(ui, "Short recording")
    expect(ui, "Play")
    ui.press(4)
    ui.hold(20, 15)
    label = ui.focus_label()
    assert label.startswith("Archive"), label
    ui.press(23)
    expect(ui, "Play")
    ui.press(4)
    wait_until(lambda: ui.focus_label(allow_pending=True) == label, "Archive focus did not restore")
    ui.press(4)
    expect(ui, "TV Guide")
    assert not ui.state()["recording_viewers"]
    assert [op for op, _ in mutations(ui)] == ["watch", "stop"]
    print("PASS mutations, growing playback, error recovery, completion and long-list focus", flush=True)
    assert watch_first_channel(ui) != attached
    ui.press(4)
    expect(ui, "TV Guide")
    guide_menu(ui)
    choose(ui, "Exit Rooftop TV")
    views(ui, 0)
    assert [op for op, _ in mutations(ui)] == ["watch", "stop", "watch", "stop"]
    print("PASS explicit return to live and viewer cleanup on exit", flush=True)


if __name__ == "__main__":
    main()
