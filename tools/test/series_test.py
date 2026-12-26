#!/usr/bin/env python3
"""Series-recording scenarios against server.py with a fake guide and lineup (no tuner, no network).  Run: python3 tools/test/series_test.py"""
import atexit, os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "server"))
import server as S

work = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".work")
os.makedirs(work, exist_ok=True)
temp = tempfile.TemporaryDirectory(prefix="rooftoptv-series-", dir=work)
atexit.register(temp.cleanup)
tmp = temp.name
S.cfg.update(state_file=tmp + "/dvr.json", recordings_dir=tmp + "/rec", tuners=2,
             recordings_require_mount=False)
os.makedirs(S.cfg["recordings_dir"])
LINEUP = [{"guide": g, "name": n, "hd": hd, "nextgen": False} for g, n, hd in
          [("5.1", "Example TV", True), ("5.3", "Example TV SD", False), ("11.1", "Example Two", True), ("17.1", "Example Three", True), ("17.2", "Example Three2", False)]]
S.get_lineup = lambda favorites=False: LINEUP
# These are scheduling/guide tests; real storage policy is covered by storage_test.py.
S.drive_problem = lambda: None
fails = 0
def ok(c, m):
    global fails
    print(("PASS " if c else "FAIL ") + m)
    fails += 0 if c else 1

H = 3600
base = int(time.time() // H) * H + 2 * H          # 2 h from now, on the hour
def P(s, t, st="", d="", n=0, dur=H):
    r = {"s": s, "e": s + dur, "t": t, "st": st, "d": d}
    if n: r["n"] = n
    return r
def setguide(ch):
    with S.guide_lock:
        S.guide["channels"] = ch
def items(rule=None):
    return [i for i in S.dvr["items"] if i["status"] == "scheduled" and (rule is None or i.get("rule") == rule)]
def reset():
    S.dvr["items"].clear(); S.dvr["series"].clear()

print("--- new-only show: repeats ignored, one booking per new episode")
reset()
setguide({"5.1": [P(base + d * 86400, "Family Feud", "Ep %d" % d, "x", n=1 if d % 2 == 0 else 2, dur=1800) for d in range(6)]})
r, res = S.series_add({"title": "Family Feud", "new_only": True})
ok(len(items(r["id"])) == 3 and res["added"] == 3, "3 new episodes booked, 3 repeats ignored (%d)" % len(items(r["id"])))
r2, _ = S.series_add({"title": "family feud!", "new_only": True})
ok(r2["id"] == r["id"] and len(S.dvr["series"]) == 1, "adding the same rule again returns the existing rule")

print("--- same game on two channels -> one booking from the HD channel")
reset()
game = "Chiefs at Raiders"
setguide({"5.3": [P(base, "NFL Football", game, "Week 10")], "5.1": [P(base, "NFL Football", game, "Week 10")],
          "17.1": [P(base, "NFL Football", "Packers at Bears", "Week 10")]})
r, _ = S.series_add({"title": "NFL Football"})
its = items(r["id"])
ok(len(its) == 2 and sorted(i["guide"] for i in its) == ["17.1", "5.1"], "2 bookings: Chiefs game once (HD 5.1, not 5.3) + the different game: %s" % [i["guide"] for i in its])

print("--- bare title, no episode info: two channels are two different games")
reset()
setguide({"5.1": [P(base, "NFL Football")], "11.1": [P(base, "NFL Football")]})
r, _ = S.series_add({"title": "NFL Football"})
ok(len(items()) == 2, "no subtitle/description -> not merged")

print("--- tuner limit: 3 different games at once with 2 tuners")
reset()
setguide({"5.1": [P(base, "NFL Football", "A at B", "w")], "11.1": [P(base, "NFL Football", "C at D", "w")], "17.1": [P(base, "NFL Football", "E at F", "w")]})
r, _ = S.series_add({"title": "NFL Football"})
v = S.dvr_view()["series"][0]
ok(len(items()) == 2 and len(v["skipped"]) == 1, "2 booked, 1 reported as skipped: %s" % [x["t"] + " " + x["why"][:30] for x in v["skipped"]])

print("--- keyword rule (Harbor), alternatives, whole words")
reset()
setguide({"11.1": [P(base, "College Football", "Lakeside at Harbor", "League A"),
                   P(base + 4 * H, "College Football", "Riverton at Falcons", "x"),
                   P(base + 8 * H, "College Football", "Lakeside at Harborview", "x"),
                   P(base + 12 * H, "College Football", "Summit at Valley", "x")]})
r, _ = S.series_add({"title": "College Football", "kw": "harbor|falcons"})
ok([i["sub"] for i in items()] == ["Lakeside at Harbor", "Riverton at Falcons"], "only Harbor/Falcons games: %s" % [i["sub"] for i in items()])
r, _ = S.series_add({"kw": "summit"})
ok(any(i["sub"] == "Summit at Valley" for i in items()), "keyword-only rule (no title) works")
try:
    S.series_add({"title": " ", "kw": ""}); ok(False, "empty rule rejected")
except ValueError:
    ok(True, "empty rule rejected")

print("--- user cancels one episode: not re-booked; guide changes are followed")
reset()
setguide({"5.1": [P(base + d * H * 3, "Show", "Ep %d" % d, "x") for d in range(4)]})
r, _ = S.series_add({"title": "Show"})
first = items()[0]
S.dvr_cancel(first["id"])
S.series_scan()
ok(len(items()) == 3 and all(i["sub"] != first["sub"] for i in items()), "cancelled episode stays cancelled after a rescan")
ch = S.guide["channels"]["5.1"]
ch[1] = P(ch[1]["s"] + 1800, "Show", ch[1]["st"], "x")           # moved 30 min later
del ch[2]                                                         # removed from the guide
res = S.series_scan()
subs = sorted((i["sub"], i["ps"]) for i in items())
ok(res["removed"] >= 1 and ("Ep 2", base + 6 * H) not in subs, "removed program's booking is dropped")
ok(any(sub == "Ep 1" and ps == ch[1]["s"] for sub, ps in subs) and len([x for x in subs if x[0] == "Ep 1"]) == 1, "moved program: booking follows the new time")
ok(res is not None, "scan result: %s" % res)

print("--- guide that is shorter than the booking (fallback guide) keeps far bookings")
reset()
setguide({"5.1": [P(base + 3 * 86400, "Show", "Far", "x")]})
r, _ = S.series_add({"title": "Show"})
setguide({"5.1": [P(base, "Other", "", "")]})                    # only covers the next hours
S.series_scan()
ok(len(items()) == 1, "booking beyond the guide's coverage is kept")

print("--- manual recording of the game on the other channel counts as covering it")
reset()
setguide({"5.1": [P(base, "NFL Football", game, "w")], "17.1": [P(base, "NFL Football", game, "w")]})
S.dvr_record({"guide": "17.1", "ps": base, "pe": base + H, "t": "NFL Football", "st": game, "d": "w"})
S.series_add({"title": "NFL Football"})
ok(len(items()) == 1 and items()[0]["guide"] == "17.1", "no second copy booked")

print("--- disable / delete")
reset()
setguide({"5.1": [P(base, "Show", "A", "x")]})
r, _ = S.series_add({"title": "Show"})
ok(len(items()) == 1, "booked")
S.series_toggle(r["id"]); ok(len(items()) == 0, "disabling removes its scheduled bookings")
S.series_toggle(r["id"]); ok(len(items()) == 1, "enabling books again")
S.series_delete(r["id"]); ok(len(items()) == 0 and not S.dvr["series"], "deleting the rule removes its scheduled bookings")

print("--- persistence")
r, _ = S.series_add({"title": "Show", "post": 30})
S.dvr["items"].clear(); S.dvr["series"].clear(); S.dvr_load()
ok(len(S.dvr["series"]) == 1 and S.dvr["series"][0]["post"] == 30, "rules survive a restart")

print("--- Schedules Direct new-episode flag (episode-num newEpisode/true)")
ts = lambda x: time.strftime("%Y%m%d%H%M%S +0000", time.gmtime(x))
t0 = base
xml = ('<tv><channel id="a"><display-name>5.1</display-name></channel>'
       '<programme channel="a" start="%s" stop="%s"><title>X</title><episode-num system="schedulesdirect.org">newEpisode/true</episode-num></programme>'
       '<programme channel="a" start="%s" stop="%s"><title>Y</title><previously-shown/></programme>'
       '<programme channel="a" start="%s" stop="%s"><title>Z</title></programme></tv>') % (ts(t0), ts(t0 + 1800), ts(t0 + 1800), ts(t0 + 3600), ts(t0 + 3600), ts(t0 + 5400))
d = S.parse_guide(xml.encode(), [{"guide": "5.1", "name": "A"}])
ok([r.get("n") for r in d["channels"]["5.1"]] == [1, 2, None], "flags: new=1, repeat=2, unknown none: %s" % [r.get("n") for r in d["channels"]["5.1"]])

print("--- program types from XMLTV categories")
cats = [("Sports event", "sports"), ("Movie", "movie"), ("Newsmagazine", "news"), ("Children", "kids"), ("Sitcom", "comedy"),
        ("Reality", "reality"), ("Documentary", "docs"), ("Crime drama", "drama"), ("Talk", "talk"), ("Weird", None)]
xml = '<tv><channel id="a"><display-name>5.1</display-name></channel>' + "".join(
    '<programme channel="a" start="%s" stop="%s"><title>T%d</title><category>%s</category></programme>' % (ts(t0 + i * 1800), ts(t0 + (i + 1) * 1800), i, c)
    for i, (c, _) in enumerate(cats)) + "</tv>"
d = S.parse_guide(xml.encode(), [{"guide": "5.1", "name": "A"}])
got = [r.get("c") for r in d["channels"]["5.1"]]
ok(got == [w for _, w in cats], "types: %s" % got)
ok(S.guide_type(["Movie", "Drama"]) == "movie" and S.guide_type(["Sports talk"]) == "sports", "movie beats drama, sports beats talk")

print("--- keyword-only rule catches games whatever each network calls them")
reset()
setguide({"5.1": [P(base, "NFL Football", "A at B", "NFL Week 9 game")],
          "11.1": [P(base, "NFL on FOX", "C at D", "An NFL Week 9 game")],
          "17.1": [P(base + 4 * H, "Monday Night Football", "E at F", "The NFL's Monday night game")],
          "17.2": [P(base + 8 * H, "Baseball", "G at H", "Not football")]})
r, _ = S.series_add({"kw": "nfl"})
ok(sorted(i["guide"] for i in items()) == ["11.1", "17.1", "5.1"], "kw 'nfl' matches different titles: %s" % sorted(i["guide"] for i in items()))

print("\n%d failure(s)" % fails)
sys.exit(1 if fails else 0)
