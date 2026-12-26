"""Climb names from the passes and peaks at their tops (summits.py)."""
import json

from simbici import summits


def _pts():
    # a straight road north from 38.5, -119.8: ~111 m between points
    return [[38.5 + i * 0.001, -119.8, 1500 + i * 5, i * 111.32] for i in range(101)]


def test_names_from_a_pass_before_a_nearer_peak_and_none_far_off():
    pts = _pts()
    climbs = [{"id": "a", "end_m": 5566}, {"id": "b", "end_m": 11132}, {"id": "c", "end_m": 2226}]
    tops = summits.tops(pts, climbs)
    assert tops[0][0] == "a" and abs(tops[0][1] - 38.55) < 1e-9
    els = [
        {"type": "node", "lat": 38.5502, "lon": -119.8, "tags": {"natural": "peak", "name": "Near Peak"}},       # ~20 m
        {"type": "node", "lat": 38.5515, "lon": -119.8, "tags": {"mountain_pass": "yes", "name": "Ebbetts Pass"}},  # ~170 m: a pass within 250 m of a nearer peak wins
        {"type": "node", "lat": 38.6005, "lon": -119.8, "tags": {"natural": "saddle", "name": "top Saddle"}},   # (capitalised)
        {"type": "node", "lat": 38.5300, "lon": -119.8, "tags": {"natural": "peak"}},                           # no name
        {"type": "node", "lat": 38.5220, "lon": -119.79, "tags": {"natural": "peak", "name": "Far Peak"}},      # ~870 m
        {"type": "way", "tags": {"mountain_pass": "yes", "name": "A way"}},
    ]
    assert summits.build(els, tops) == {"names": {"a": "Ebbetts Pass", "b": "Top Saddle"}}
    q = summits.query_text(tops)
    assert q.count("mountain_pass=yes") == 3 and "around:600,38.550000,-119.800000" in q and q.endswith("out body;")


def test_fetch_caches_and_says_none_when_offline(tmp_path, monkeypatch):
    route = {"id": "r1", "name": "R", "points": _pts()}
    climbs = [{"id": "a", "end_m": 5566}]
    assert summits.fetch(route, [], tmp_path) == {"names": {}}
    calls = []
    monkeypatch.setattr(summits.osm, "overpass", lambda q, urls=None: calls.append(q) or {"elements": [
        {"type": "node", "lat": 38.5503, "lon": -119.8, "tags": {"mountain_pass": "yes", "name": "Monitor Pass"}}]})
    assert summits.fetch(route, climbs, tmp_path) == {"names": {"a": "Monitor Pass"}}
    assert summits.fetch(route, climbs, tmp_path) == {"names": {"a": "Monitor Pass"}} and len(calls) == 1   # cached
    assert json.loads(summits.cache_path(tmp_path, "r1").read_text(encoding="utf-8")) == {"names": {"a": "Monitor Pass"}}

    def down(q, urls=None):
        raise OSError("offline")
    monkeypatch.setattr(summits.osm, "overpass", down)
    other = {"id": "r2", "name": "R2", "points": _pts()}
    assert summits.fetch(other, climbs, tmp_path) is None
    assert summits.fetch(other, climbs, tmp_path) is None      # not asked again for a while
    summits._failed.clear()
