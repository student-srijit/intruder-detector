"""Logic tests for the rule engine (no GPU / model needed).  Run:  python tests/test_rules.py"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["INTRUDER_NO_DOTENV"] = "1"

from intruder.config import Zone, load_config  # noqa: E402
from intruder.detector import Track  # noqa: E402
from intruder.rules import RuleEngine, in_time_window  # noqa: E402

W, H = 1000, 1000
DAY = datetime(2026, 12, 13, 14, 0)
NIGHT = datetime(2026, 12, 13, 23, 30)


def make(**kw):
    cfg = load_config(zones=[
        Zone("vault", "restricted", [[0.5, 0.5], [1, 0.5], [1, 1], [0.5, 1]]),
        Zone("lobby", "watch", [[0, 0.5], [0.4, 0.5], [0.4, 1], [0, 1]]),
    ], after_hours_enabled=False, **kw)
    return cfg, RuleEngine(cfg)


def person(tid, cx, feet_y, w=60, h=180):
    return Track(tid, (cx - w / 2, feet_y - h, cx + w / 2, feet_y), 0.9)


def test_time_window():
    assert in_time_window(NIGHT, "22:00", "06:00")
    assert in_time_window(datetime(2026, 1, 1, 3, 0), "22:00", "06:00")
    assert not in_time_window(DAY, "22:00", "06:00")
    assert in_time_window(datetime(2026, 1, 1, 12, 0), "09:00", "17:00")


def test_restricted_zone_needs_dwell_and_fires_once_per_entry():
    cfg, eng = make()
    inside, outside = person(1, 750, 800), person(1, 100, 300)
    assert eng.update([inside], 0.0, DAY, (W, H)) == []            # just entered: below zone_min_seconds
    ev = eng.update([inside], 0.6, DAY, (W, H))
    assert [e.type for e in ev] == ["restricted_zone"] and ev[0].zone == "vault"
    assert eng.update([inside], 5.0, DAY, (W, H)) == []            # still inside: no repeat spam
    assert eng.update([inside], 60.0, DAY, (W, H)) == []
    eng.update([outside], 61.0, DAY, (W, H))                       # leaves ...
    eng.update([inside], 62.0, DAY, (W, H))                        # ... and re-enters
    assert len(eng.update([inside], 63.0, DAY, (W, H))) == 1       # new entry = new event


def test_restricted_zone_edge_hovering_is_one_incident():
    cfg, eng = make()                                   # event_cooldown = 20 s
    inside, outside = person(1, 750, 800), person(1, 100, 300)
    eng.update([inside], 0.0, DAY, (W, H))
    assert len(eng.update([inside], 0.6, DAY, (W, H))) == 1
    fired = 0
    for k in range(5):                                  # steps out and back in every 3 s for 15 s
        eng.update([outside], 3.0 * k + 3.0, DAY, (W, H))
        eng.update([inside], 3.0 * k + 4.0, DAY, (W, H))
        fired += len(eng.update([inside], 3.0 * k + 4.7, DAY, (W, H)))
    assert fired == 0, "re-entries inside the cooldown must not alert again"
    eng.update([outside], 30.0, DAY, (W, H)); eng.update([inside], 31.0, DAY, (W, H))
    assert len(eng.update([inside], 31.7, DAY, (W, H))) == 1     # a genuinely new incident later does alert


def test_outside_zone_no_event():
    cfg, eng = make()
    p = person(1, 100, 300)  # top-left, no zone
    for t in range(0, 40):
        assert eng.update([p], float(t), DAY, (W, H)) == []


def test_feet_anchor_not_box_center():
    cfg, eng = make()
    # tall box whose center is in the vault but feet are above it -> must NOT trigger
    p = Track(1, (700, 100, 800, 480), 0.9)
    for t in range(5):
        assert eng.update([p], float(t), DAY, (W, H)) == []


def test_loitering():
    cfg, eng = make(loiter_seconds=8.0)
    p = person(2, 200, 800)
    assert eng.update([p], 0.0, DAY, (W, H)) == []
    assert eng.update([p], 7.0, DAY, (W, H)) == []
    ev = eng.update([p], 8.5, DAY, (W, H))
    assert [e.type for e in ev] == ["loitering"]


def test_loiter_resets_when_leaving():
    cfg, eng = make(loiter_seconds=8.0)
    p_in, p_out = person(2, 200, 800), person(2, 200, 200)
    eng.update([p_in], 0.0, DAY, (W, H))
    eng.update([p_out], 5.0, DAY, (W, H))     # stepped out
    eng.update([p_in], 6.0, DAY, (W, H))      # stepped back in: clock restarts
    assert eng.update([p_in], 12.0, DAY, (W, H)) == []
    assert len(eng.update([p_in], 14.5, DAY, (W, H))) == 1


def test_after_hours():
    cfg = load_config(zones=[], after_hours_enabled=True)
    eng = RuleEngine(cfg)
    p = person(3, 500, 500)
    assert eng.update([p], 0.0, DAY, (W, H)) == []
    ev = eng.update([p], 1.0, NIGHT, (W, H))
    assert [e.type for e in ev] == ["after_hours"]
    assert eng.update([p], 100.0, NIGHT, (W, H)) == []   # once per track, not every cooldown


def test_fall():
    cfg, eng = make(fall_seconds=1.5)
    lying = Track(4, (100, 300, 300, 380), 0.9)   # 200 wide x 80 tall
    assert eng.update([lying], 0.0, DAY, (W, H)) == []
    ev = eng.update([lying], 1.6, DAY, (W, H))
    assert [e.type for e in ev] == ["possible_fall"]
    standing = person(5, 500, 300)
    assert eng.update([standing], 3.0, DAY, (W, H)) == []


def test_state_cleanup():
    cfg, eng = make()
    eng.update([person(9, 750, 800)], 0.0, DAY, (W, H))
    eng.update([], 30.0, DAY, (W, H))
    assert 9 not in eng._seen and not eng._enter


def test_after_hours_cooldown_is_per_camera_not_per_person():
    cfg = load_config(zones=[], after_hours_enabled=True, after_hours_cooldown=300)
    eng = RuleEngine(cfg)
    ev1 = eng.update([person(1, 100, 500), person(2, 300, 500), person(3, 500, 500)], 0.0, NIGHT, (W, H))
    assert [e.type for e in ev1] == ["after_hours"]           # a crowd = ONE alert, not three
    ev2 = eng.update([person(4, 100, 500)], 100.0, NIGHT, (W, H))
    assert ev2 == []                                          # still inside the cooldown
    ev3 = eng.update([person(5, 100, 500)], 400.0, NIGHT, (W, H))
    assert [e.type for e in ev3] == ["after_hours"]           # cooldown over -> alert again


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"\n{len(fns)} tests passed")
