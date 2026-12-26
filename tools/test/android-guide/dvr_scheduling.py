"""Exercise guide scheduling and series actions through the unified TV interface."""
import argparse
from pathlib import Path

from dvr_navigation import open_library, open_row, select_filter, watch_first_channel
from multiview_navigation import choose, mutations, views
from navigation_revision import absent, expect, options, text, wait_until
from navigation_stress import Stress


def program_action(ui, action):
    ui.press(23)
    choose(ui, action)


def book_program(ui, padding_down=0):
    program_action(ui, "Record")
    expect(ui, "Record This Program")
    ui.press(23)
    expect(ui, "Extra time at the end of the program")
    keys = ["20"] * padding_down
    if keys:
        ui.run("shell", "input", "keyevent", *keys)
    ui.hold(23, 8)


def guide_cancel(ui, question):
    program_action(ui, "Manage Recording")
    expect(ui, question)
    ui.press(20)
    ui.hold(23, 8)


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
    args.cadence = 85
    ui = Stress(args)
    ui.run("push", str(args.jar), "/data/local/tmp/guide-keys.jar")
    options(ui, empty_dvr=0)
    ui.start()
    expect(ui, "TV Guide")
    attached = watch_first_channel(ui)
    ui.press(4)
    expect(ui, "TV Guide")
    ui.run("shell", "input", "keyevent", "20", "20")
    current = ui.focus_label()
    assert current == ui.state()["airing"]["8.1"], current
    book_program(ui, padding_down=1)
    expect(ui, "Manage Recording")
    first = ui.state()["schedule_requests"]
    assert len(first) == 1 and first[0]["guide"] == "8.1" and first[0]["t"] == current
    assert first[0]["ps"] < first[0]["pe"] and first[0]["post"] == 5
    guide_cancel(ui, "Stop the recording now? The server will finalize available media.")
    expect(ui, "Record")
    assert ui.state()["recording_requests"].count(["cancel", "scheduled-1"]) == 1
    assert views(ui, 1) == attached
    print("PASS current guide program, held Select, active stop and unrelated live attachment", flush=True)

    ui.press(22)
    future = ui.focus_label()
    assert future != current and future.startswith("Stress Channel 008 Program"), future
    for failure in ("Recording drive unavailable", "No free tuner"):
        options(ui, schedule_error=failure)
        book_program(ui)
        expect(ui, failure)
        assert ui.focus_label() == future
    options(ui)
    book_program(ui)
    expect(ui, "Manage Recording")
    sent = ui.state()["schedule_requests"]
    assert len(sent) == 4 and all(item["guide"] == "8.1" and item["t"] == future for item in sent[1:])
    assert sent[-1]["ps"] >= first[0]["pe"]
    guide_cancel(ui, "Cancel this scheduled recording?")
    expect(ui, "Record")
    assert ui.state()["recording_requests"].count(["cancel", "scheduled-4"]) == 1

    program_action(ui, "Record")
    expect(ui, "Record Series")
    ui.run("shell", "input", "keyevent", "20", "23")
    expect(ui, "Which episodes?")
    ui.press(23)
    expect(ui, "Which channels?")
    ui.run("shell", "input", "keyevent", "20", "23")
    expect(ui, "Extra time at the end of each recording")
    ui.hold(23, 8)
    wait_until(lambda: len(ui.state()["series"]) == 1, "Series was not created")
    state = ui.state()
    assert state["series_requests"] == [["add", {"title": future, "new_only": False, "guide": "8.1", "post": 0}]]
    rule = state["series"][0]["id"]
    print("PASS future guide identity, storage/tuner errors, cancel and series creation", flush=True)

    open_library(ui)
    for category in ("Scheduled", "Issues", "Completed", "Recording", "All", "Series"):
        select_filter(ui, category)
        assert ui.focus_label() == category
    open_row(ui, future)
    expect(ui, "1 scheduled · 0 recorded")
    choose(ui, "Pause Series")
    expect(ui, "Enable Series")
    assert ui.state()["recordings"]["active"] == "recording"
    choose(ui, "Enable Series")
    expect(ui, "Pause Series")
    choose(ui, "Delete Series")
    expect(ui, "Keep Series")
    choose(ui, "Delete Series")
    expect(ui, "No series rules")
    assert ui.state()["series_requests"][1:] == [["toggle", rule], ["toggle", rule], ["delete", rule]]
    assert ui.state()["recordings"]["active"] == "recording"
    assert views(ui, 1) == attached
    select_filter(ui, "Scheduled")
    select_filter(ui, "Series")
    ui.press(20)
    assert ui.focus_label() == "Series"
    select_filter(ui, "Issues")
    ui.press(20)
    wait_until(lambda: (ui.focus_label() or "").startswith("Failed recording"), "Down did not enter Issues")
    ui.press(19)
    assert ui.focus_label() == "Issues"
    select_filter(ui, "Refresh")
    assert ui.focus_label() == "Refresh"
    ui.press(4)
    expect(ui, "TV Guide")
    ui.press(86)
    views(ui, 0)
    assert [op for op, _ in mutations(ui)] == ["watch", "stop"]
    print("PASS series episode inspection, pause, enable, confirmed delete and DVR header focus", flush=True)


if __name__ == "__main__":
    main()
