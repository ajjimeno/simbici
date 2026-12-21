"""Race bots: who they are (generated / from a roster) and how they pace themselves."""
import random

import pytest

from simbici.race import bots
from simbici.race.bots import BotBrain, BotContext, generate_bots, make_field
from simbici.race.events import Category, Event, default_categories
from simbici.race.profiles import PROFILE_ID, RiderProfile, category_for

NOW = 1_800_000_000.0


def event(**kw):
    ev, _ = Event.create({"name": "Club race", "route_id": "abcdef12", "start_at": NOW + 3600, **kw}, NOW)
    return ev


def ctx(**kw):
    base = dict(t=100.0, elapsed=100.0, distance=5000.0, to_finish_m=15000.0, speed=10.0, grade=0.0, draft=0.0,
                gap_ahead_m=None, gap_behind_m=None, speed_ahead=None, group_size=1, climb_left_m=None,
                to_sprint_m=None, sprint_kind=None, fmt="road")
    base.update(kw)
    return BotContext(**base)


def brain(ftp=300, weight=75.0, difficulty=1.0, seed=1):
    p = RiderProfile(id="bot-x", name="X", weight_kg=weight, ftp_w=ftp, is_bot=True)
    return BotBrain(p, difficulty, random.Random(seed))


@pytest.mark.parametrize("cat", default_categories())
def test_generated_bots_belong_in_their_category(cat):
    ps = generate_bots(cat, 9, seed=0x1a2b3c)
    assert len(ps) == 9 and len({p.id for p in ps}) == 9
    cats = default_categories()
    for p in ps:
        assert PROFILE_ID.match(p.id) and p.id.startswith(f"bot-{cat.id.lower()}-") and p.id.endswith("-2b3c")
        assert p.is_bot and p.category == cat.id and p.name and p.country and p.kit
        assert RiderProfile.from_dict(p.to_dict()) == p           # a valid profile
        assert bots.DEFAULT_WEIGHTS[0] <= p.weight_kg <= bots.DEFAULT_WEIGHTS[1]
        lo, hi = bots._wkg_range(cat)
        assert lo - 0.05 <= p.wkg <= hi + 0.05
        # the W/kg alone (without the fixed category) still puts them in it
        free = RiderProfile(id=p.id, name=p.name, weight_kg=p.weight_kg, ftp_w=p.ftp_w)
        assert category_for(free, cats) == cat.id or abs(p.wkg - lo) < 0.03 or abs(p.wkg - hi) < 0.03
    spread = sorted(p.wkg for p in ps)
    assert spread[-1] - spread[0] > 0.5                          # spread over the range


def test_generate_bots_is_deterministic_and_avoids_taken_ids():
    cat = default_categories()[1]
    a, b = generate_bots(cat, 5, 42), generate_bots(cat, 5, 42)
    assert [p.to_dict() for p in a] == [p.to_dict() for p in b]
    assert [p.name for p in generate_bots(cat, 5, 43)] != [p.name for p in a]
    c = generate_bots(cat, 5, 42, taken=[a[0].id, a[3].id])
    assert not {a[0].id, a[3].id} & {p.id for p in c} and len({p.id for p in c}) == 5
    assert generate_bots(cat, 0, 42) == []
    odd = generate_bots(Category("X", "X", 0.0, None), 4, 1)       # no limits at all
    assert all(1.5 <= p.wkg <= 4.5 for p in odd)


def test_make_field_takes_roster_bots_first():
    ev = event(bots_per_category=3)
    ev.add_entrant(RiderProfile(id="real-1", name="Ann", weight_kg=60, ftp_w=210), None, NOW)
    roster = [RiderProfile(id="club-1", name="Club One", weight_kg=70, ftp_w=300, is_bot=True),     # A (4.3)
              RiderProfile(id="club-2", name="Club Two", weight_kg=70, ftp_w=150, is_bot=True,
                           category="B"),                                                          # fixed B
              RiderProfile(id="real-1", name="Ann", weight_kg=60, ftp_w=210, is_bot=True),         # signed up
              RiderProfile(id="person", name="Not a bot", weight_kg=70, ftp_w=300)]                # not a bot
    field = make_field(ev, roster, 7)
    assert len(field) == 12 and all(e.is_bot and e.token_hash == "" and e.joined_at == 0 for e in field)
    by_cat = {c.id: [e for e in field if e.category == c.id] for c in ev.categories}
    assert all(len(v) == 3 for v in by_cat.values())
    assert by_cat["A"][0].id == "club-1" and by_cat["B"][0].id == "club-2"
    ids = [e.id for e in field]
    assert len(set(ids)) == 12 and "real-1" not in ids and "person" not in ids
    assert [e.id for e in make_field(ev, roster, 7)] == ids                     # deterministic
    assert make_field(event(bots_per_category=0), roster, 7) == []


def test_brain_power_bounds_and_wprime():
    b = brain(ftp=300, difficulty=1.15)
    assert b.ftp == pytest.approx(345)
    rng = random.Random(5)
    for i in range(3000):                    # random situations: always 0 .. 2.5 ftp
        c = ctx(t=i * 0.25, elapsed=i * 0.25, distance=rng.uniform(0, 20000), to_finish_m=rng.uniform(0, 20000),
                speed=rng.uniform(0, 20), grade=rng.uniform(-12, 15), draft=rng.uniform(0, 0.45),
                gap_ahead_m=rng.choice([None, rng.uniform(0, 199)]), gap_behind_m=rng.choice([None, 3.0]),
                speed_ahead=rng.uniform(0, 20), climb_left_m=rng.choice([None, 2000.0]),
                to_sprint_m=rng.choice([None, rng.uniform(0, 1000)]), sprint_kind=rng.choice(["sprint", "kom"]),
                fmt=rng.choice(["tt", "road"]))
        p = b.power(c, 0.25)
        assert 0 <= p <= 2.5 * b.ftp and 0 <= b.w <= b.w_max


def test_wprime_drains_above_ftp_and_limits_the_bot():
    b = brain(ftp=250)
    full = b.w
    for i in range(400):                    # a long finishing sprint drains the reserve
        b.power(ctx(elapsed=1000 + i * 0.25, to_finish_m=250.0), 0.25)
    assert b.w < 0.1 * full
    assert b.power(ctx(elapsed=1200, grade=8.0, climb_left_m=3000.0, to_finish_m=5000.0), 0.25) <= 0.95 * 250 * 1.03 + 1


def test_power_ramps_smoothly_except_bursts():
    b = brain(ftp=300)
    last = 0.0
    for i in range(200):                    # steady tempo from a standstill: at most 150 W/s
        p = b.power(ctx(elapsed=200 + i * 0.1, fmt="tt", distance=1000 + i, to_finish_m=10000), 0.1)
        assert p - last <= 15.0 + 1e-6
        last = p
    s = brain(ftp=300)
    s._p = 200.0
    assert s.power(ctx(elapsed=500, to_finish_m=200.0), 0.25) > 1.5 * 300 * 0.97     # the sprint is a jump


def test_tt_pacing_follows_the_road():
    def steady(grade, **kw):
        b = brain(ftp=300, seed=3)
        p = 0.0
        for i in range(120):
            p = b.power(ctx(elapsed=i * 0.5, fmt="tt", grade=grade, course=[(0.0, 40000.0)], **kw), 0.5)
        return p
    flat, up, down, steep = steady(0.0), steady(5.0), steady(-3.0), steady(-8.0)
    assert 0.85 * 300 < flat < 1.1 * 300            # about an hour: close to FTP
    assert up > flat > down and steep == 0.0


def test_road_bot_follows_a_wheel_and_sprints_for_the_line():
    b = brain(ftp=300)
    for i in range(80):
        p = b.power(ctx(elapsed=300 + i * 0.25, gap_ahead_m=1.0, speed_ahead=11.0, speed=11.0, draft=0.3,
                        gap_behind_m=1.0, group_size=8), 0.25)
    assert 0.5 * 300 <= p <= 1.05 * 300 * 1.03
    assert b.power_for(11.0, ctx(speed=11.0, draft=0.3)) < b.power_for(11.0, ctx(speed=11.0))   # drafting helps
    b.climber = True
    burst = b.power(ctx(elapsed=400, to_sprint_m=200.0, sprint_kind="kom", grade=6.0), 0.25)
    assert burst >= 1.6 * 300 * 0.97


def test_attacks_on_climbs_more_when_hard():
    def attacks(difficulty, aggression):
        n = 0
        for seed in range(30):
            b = brain(ftp=300, difficulty=difficulty, seed=seed)
            b.aggression = aggression
            for i in range(600):
                b.power(ctx(elapsed=600 + i, distance=5000 + i * 5, grade=7.0, climb_left_m=4000.0 - i * 5,
                            gap_ahead_m=1.0, speed_ahead=5.0, speed=5.0, group_size=5), 1.0)
                if b.mode == "attack" and b.mode_end - (600 + i) > 15:
                    n += 1
                    break
        return n
    assert attacks(1.15, 2.6) > attacks(0.85, 0.3)


def test_same_seed_same_decisions():
    def run(seed):
        b = brain(seed=seed)
        return [round(b.power(ctx(elapsed=i * 0.25, grade=(i % 40) / 4.0, climb_left_m=1000.0,
                                  distance=3000 + i), 0.25), 6) for i in range(500)]
    assert run(9) == run(9) and run(9) != run(10)


def test_bot_ids_are_valid_for_categories_with_a_plus():
    # "A+" is a valid category id but "+" is not allowed in rider ids: the field and tick
    # validators would drop such bots on every client (invisible riders)
    from simbici.race.protocol import clean_field_entry
    ev = event(categories=[{"id": "A+", "name": "A+", "min_wkg": 4.5, "bots": 5},
                           {"id": "Ap", "name": "Ap", "min_wkg": 0, "max_wkg": 4.5, "bots": 5}])
    field = make_field(ev, [], 7)
    assert len(field) == 10 and len({e.id for e in field}) == 10
    for e in field:
        assert PROFILE_ID.match(e.id), e.id
        assert clean_field_entry({"id": e.id, "category": e.category, "name": e.name}) is not None


def test_last_kilometre_effort_counts_the_time_up_a_steep_finish():
    """The reserve is spread over the time left: map metres at the speed along the map."""
    b = brain(ftp=300)
    b._tt_target = 200.0
    here = dict(fmt="tt", elapsed=500, speed=5.0, grade=25.0)
    extra = b._tt(ctx(to_finish_m=900.0, **here)) - b._tt(ctx(to_finish_m=1500.0, **here))
    left_s = 900.0 * (1 + 0.25 ** 2) ** 0.5 / 5.0          # 928 m of road at 5 m/s
    assert extra == pytest.approx(b.w / left_s, rel=1e-6)
