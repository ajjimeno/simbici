import json

from simbici import segments
from simbici.route import part_of, ride_plan


def _route(n=200, step=50.0):
    # flat, a 2 km climb at 6 % (km 3-5), down 120 m (km 5-7), a 1.5 km climb at 7 % (km 7-8.5), flat to km 10
    pts = []
    for i in range(n + 1):
        d = i * step
        e = 100 + 0.06 * max(0.0, min(d, 5000) - 3000) - 0.06 * max(0.0, min(d, 7000) - 5000) + 0.07 * max(0.0, min(d, 8500) - 7000)
        pts.append([38.0 + i * 1e-4, -119.0, e, d])
    return {"id": "r1", "name": "Hills", "points": pts, "distance_m": pts[-1][3]}


def test_part_cuts_and_rebases():
    r = _route()
    climbs = segments.find_climbs(r["points"])
    assert len(climbs) == 2
    p = part_of(r, 2500, 9000, climbs)
    assert p["id"] == "r1:part:2500-9000" and p["base_id"] == "r1" and p["part"] == [2500.0, 9000.0]
    assert p["points"][0][3] == 0 and abs(p["points"][-1][3] - 6500) < 0.2 and p["distance_m"] == 6500
    assert abs(p["points"][0][2] - 100) < 0.01                 # interpolated at the cut
    assert [c["id"] for c in p["part_climbs"]] == [c["id"] for c in climbs]   # both wholly inside, same ids
    assert p["part_climbs"][0]["start_m"] == climbs[0]["start_m"] - 2500
    only_second = part_of(r, 6000, 10000, climbs)
    assert [c["id"] for c in only_second["part_climbs"]] == [climbs[1]["id"]]
    assert "(km 6.0-10.0)" in only_second["name"]


def test_whole_or_tiny_parts_are_the_route_and_a_loops_part_is_not_a_loop():
    r = _route()
    assert part_of(r, 0, r["points"][-1][3]) is r
    assert part_of(r, 4000, 4050) is r
    loop = dict(r, loop=True)
    p = part_of(loop, 1000, 5000)                        # (the Death Ride starts and ends in one park)
    assert p is not loop and p["loop"] is False and p["distance_m"] == 4000
    assert part_of(loop, 0, loop["points"][-1][3]) is loop
    up_and_back = ride_plan(p, True, 1, False)           # and out and back like any road
    assert abs(up_and_back.data["points"][-1][3] - 8000) < 1


def test_climb_records_count_on_parts_and_the_whole_route(tmp_path):
    r = _route()
    climbs = segments.find_climbs(r["points"])
    cid = climbs[1]["id"]

    def save(aid, route_id, part, t):
        s = {"id": aid, "route_id": route_id, "segments": [{"id": cid, "time_s": t}]}
        if part:
            s["part"] = part
        (tmp_path / f"{aid}.json").write_text(json.dumps({"summary": s, "samples": []}), encoding="utf-8")
    save("20270101-080000", "r1", None, 400)
    save("20270102-080000", "r1:part:6000-10000", [6000, 10000], 380)
    save("20270103-080000", "other", None, 100)
    whole = segments.best_times(tmp_path, "r1", climbs)
    assert whole[cid]["time_s"] == 380 and whole[cid]["shift"] == -6000      # the part ride starts 6 km in
    part = part_of(r, 2500, 9000, climbs)
    b = segments.best_times(tmp_path, "r1", part["part_climbs"], part_from=2500)
    assert b[cid]["time_s"] == 380 and b[cid]["shift"] == -3500


def test_part_keeps_the_whole_routes_sprints_inside_it():
    r = {"id": "r", "name": "R", "points": [[0, i * 100 / 111320.0, 10.0, i * 100.0] for i in range(121)]}
    sprints = [{"id": "s1000-1500", "start_m": 1000.0, "end_m": 1500.0}, {"id": "s9000-9500", "start_m": 9000.0, "end_m": 9500.0}]
    p = part_of(r, 800, 5000, [], sprints)
    assert p["part_sprints"] == [{"id": "s1000-1500", "start_m": 200.0, "end_m": 700.0}]
    assert "part_sprints" not in part_of(r, 800, 5000, [])
