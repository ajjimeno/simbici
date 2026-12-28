#!/usr/bin/env python3
"""How heavy the 3D view is: draw calls, triangles, time per frame and memory, per route and
graphics preset, on a ride at the simulated trainer's pace.

  python scripts/bench.py [--routes castellon-benicassim-via-verde,ebbetts-pass-east,...]
                          [--quality tablet,low,medium,high] [--seconds 20] [--json out.json]

Draw calls, triangles, geometries and textures are what the scene asks of the graphics card:
the same on any computer, so they compare runs anywhere (this one renders in software). The
times are this computer's JavaScript per frame: ``update`` (everything but drawing: riders,
scenery streaming, camera) and ``draw`` (three.js preparing and sending the frame), mean and
95th percentile. ``first`` is from the ride starting to the first picture (no tile loading),
``load`` to nothing left loading, the nearby imagery sharpened too (scenery from the cache after
the first run). The scenery is kept in a cache of its own between runs
(``--cache``), so only the first run of a route waits for OpenStreetMap.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import readme_shots as rs  # noqa: E402
from smoke_browser import ROOT, Browser, _spawn, find_chrome, free_port, upload, wait_http  # noqa: E402

ROUTES = ["castellon-benicassim-via-verde", "ebbetts-pass-east", "beach-road-st-kilda-mordialloc"]
QUALITIES = ["tablet", "low", "medium", "high"]

# every fetch the page has open, and since when (to tell a stalled load from a slow one)
FETCH_WATCH = """(() => { const f = window.fetch, open = window.__open = new Map(); let n = 0;
  window.fetch = function (u, o) { const id = ++n; open.set(id, [String(u && u.url || u), performance.now()]);
    return f.call(this, u, o).finally(() => open.delete(id)); };
  const cib = window.createImageBitmap, dec = window.__decode = [];
  window.createImageBitmap = function (...a) { const t = performance.now();
    return cib.apply(this, a).finally(() => dec.push(performance.now() - t)); }; })();"""
STUCK = """const now = performance.now(), rows = [...window.__open.values()].map(([u, t]) => `${Math.round((now - t) / 1000)}s ${u}`);
const by = {}; rows.forEach(r => { const k = r.split(' ')[1].split('/').slice(0, 3).join('/'); by[k] = (by[k] || 0) + 1; });
const d = [...window.__decode].sort((a, b) => a - b), pct = (p) => d.length ? Math.round(d[Math.floor(p * (d.length - 1))]) : null;
return JSON.stringify({ decodes: d.length, decode_ms: { p50: pct(0.5), p90: pct(0.9), max: pct(1) }, open: rows.length, by, oldest: rows.sort((a, b) => parseInt(b) - parseInt(a)).slice(0, 8) });"""

# wraps the world's frame and its renderer's draw to time them; `window.__bench` gathers samples
PROBE = """
const w = window.simbici.world, r = w.renderer;
if (!w.__benchFrame) {
  w.__benchFrame = w.frame; const draw = r.render.bind(r);
  r.render = (s, c) => { const t = performance.now(); draw(s, c); window.__bench && window.__bench.draw.push(performance.now() - t); };
  w.frame = function () {
    const t = performance.now(); w.__benchFrame.call(w);
    const b = window.__bench; if (!b) return;
    b.frame.push(performance.now() - t);
    const i = r.info.render; b.calls.push(i.calls); b.tris.push(i.triangles);
  };
}
window.__bench = { frame: [], draw: [], calls: [], tris: [], t0: performance.now() };
"""

# where the triangles are: every visible mesh in the scene (in view or not), grouped by its name
# or its parent's, else its kind; instanced meshes count every instance
BREAKDOWN = """
const by = {}, w = window.simbici.world, names = new Map();
// a material or geometry's name: the world's property (or a property of one of its plain objects) holding it
for (const [k, v] of Object.entries(w)) {
  if (v && (v.isMaterial || v.isBufferGeometry)) names.set(v, k);
  else if (v && typeof v === 'object' && !v.isObject3D && !Array.isArray(v) && !(v instanceof Map))
    for (const [k2, v2] of Object.entries(v)) if (v2 && (v2.isMaterial || v2.isBufferGeometry) && !names.has(v2)) names.set(v2, `${k}.${k2}`);
}
w.scene.traverseVisible((o) => {
  if (!o.isMesh || !o.geometry) return;
  const g = o.geometry, n = Math.min(g.drawRange.count, g.index ? g.index.count : (g.attributes.position ? g.attributes.position.count : 0));
  const inst = o.isInstancedMesh ? o.count : 1;
  const mat = Array.isArray(o.material) ? o.material[0] : o.material;
  let k = o.name || (o.parent && o.parent.name) || names.get(mat) || names.get(g) || '';
  if (!k) k = `${o.isInstancedMesh ? 'instanced ' : ''}${g.type} ${o.material && o.material.type || ''}`;
  const e = by[k] || (by[k] = { tris: 0, meshes: 0 });
  e.tris += n / 3 * inst; e.meshes++;
});
return JSON.stringify(Object.entries(by).sort((a, b) => b[1].tris - a[1].tris).slice(0, 15)
  .map(([k, v]) => [k, Math.round(v.tris / 1000) + 'k', v.meshes]));
"""

REPORT = """
const b = window.__bench, r = window.simbici.world.renderer; window.__bench = null;
const n = Math.min(b.frame.length, b.draw.length);
const upd = b.frame.slice(0, n).map((f, i) => Math.max(0, f - b.draw[i]));
const mean = (a) => a.length ? a.reduce((s, x) => s + x, 0) / a.length : 0;
const p95 = (a) => { const s = [...a].sort((x, y) => x - y); return s.length ? s[Math.floor(0.95 * (s.length - 1))] : 0; };
let objects = 0; window.simbici.world.scene.traverse(() => objects++);
return JSON.stringify({
  frames: b.frame.length, seconds: (performance.now() - b.t0) / 1000,
  update_ms: mean(upd), update_p95: p95(upd), draw_ms: mean(b.draw), draw_p95: p95(b.draw),
  calls: mean(b.calls), triangles: mean(b.tris),
  geometries: r.info.memory.geometries, textures: r.info.memory.textures, objects,
  heap_mb: performance.memory ? performance.memory.usedJSHeapSize / 1048576 : null,
});
"""


async def bench_one(b: Browser, base: str, work: Path, route: str, quality: str, seconds: float, a_timeout: float, a_breakdown: bool = False) -> dict:
    await b.cmd("Page.navigate", url="about:blank")
    await b.cmd("Page.addScriptToEvaluateOnNewDocument",
                source=FETCH_WATCH + f"localStorage.setItem('simbici.quality', '{quality}'); localStorage.setItem('simbici.maxfps', '0');"
                       "localStorage.setItem('simbici.ghost', 'none'); localStorage.setItem('simbici.tour', '1');")
    await b.cmd("Page.navigate", url=base + "/")
    await b.until("window.simbici && window.simbici.app.routes.length", 180, "app boot")
    s = rs.Shooter(b, base, work, work)
    await s.select_route(route)
    t0 = time.time()
    await s.ride()
    first, first_imgs = None, None       # the first picture: no tile loading, the Loading box gone
    while time.time() - t0 < a_timeout:
        if await b.js("return !window.simbici.world.loading && document.querySelector('#loading').classList.contains('hidden');"):
            first = round(time.time() - t0, 1)
            first_imgs = await b.js("return window.__decode.length;")   # images decoded by then (any computer)
            break
        await asyncio.sleep(0.5)
    try:                                 # ... and everything, the nearby imagery sharpened too
        await s.settled("load", 3.0, max(1.0, a_timeout - (time.time() - t0)))
        load = round(time.time() - t0 - 3.0, 1)
    except AssertionError as e:          # measured anyway; the row says what never finished
        print(f"  {e}", flush=True)
        print("  requests still open:", await b.js(STUCK), flush=True)
        load = None
    await b.js(PROBE)
    await asyncio.sleep(seconds)
    if a_breakdown:
        print("  triangles by part:", await b.js(BREAKDOWN), flush=True)
    out = json.loads(await b.js(REPORT))
    await s.send({"cmd": "end", "discard": True})
    return {"route": route, "quality": quality, "first_s": first, "first_images": first_imgs, "load_s": load, **out}


async def main(a) -> list[dict]:
    work = Path(tempfile.mkdtemp(prefix="bench-"))
    home = work / "home"
    home.mkdir()
    cache = Path(a.cache)
    cache.mkdir(parents=True, exist_ok=True)
    (home / "cache").symlink_to(cache.resolve(), target_is_directory=True)
    (home / "companion.json").write_text(json.dumps({"enabled": False, "port": free_port()}), encoding="utf-8")
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, SIMBICI_HOME=str(home), SIMBICI_COMPANION_BIND="127.0.0.1", SIMBICI_KEEP_AWAKE="off", SIMBICI_SAMPLES="0")
    srv = _spawn([sys.executable, "-m", "simbici", "-v", "serve", "--sim", "--no-browser", "--port", str(port)],
                 env=env, cwd=ROOT, stdout=open(work / "server.log", "w", encoding="utf-8"), stderr=subprocess.STDOUT)
    b = None
    rows = []
    try:
        wait_http(base + "/", 60)
        rs.api(base, "PUT", "/api/settings", rs.RIDER)
        routes = [r for r in a.routes.split(",") if r]
        names = {r: upload(base, "routes", ROOT / "simbici" / "samples" / f"{r}.gpx")["name"] for r in routes}
        b = Browser(find_chrome(a.chrome), work, a.window, gl=a.gl)
        await b.start()
        for r in routes:
            for q in [q for q in a.quality.split(",") if q]:
                row = await bench_one(b, base, work, names[r], q, a.seconds, a.load_timeout, a.breakdown)
                row["route"] = r
                rows.append(row)
                print(f"{r[:28]:28} {q:6} first {row['first_s'] if row['first_s'] is not None else '>max':>6} s ({row['first_images'] or '-'} images)  load {row['load_s'] if row['load_s'] is not None else '>max':>6} s  calls {row['calls']:6.0f}  tris {row['triangles'] / 1000:7.0f}k"
                      f"  update {row['update_ms']:5.1f} ms (p95 {row['update_p95']:5.1f})  draw {row['draw_ms']:5.1f} ms"
                      f"  geo {row['geometries']:5}  tex {row['textures']:4}  heap {row['heap_mb'] or 0:5.0f} MB", flush=True)
    finally:
        if b:
            await b.close()
        srv.terminate()
        if a.keep:
            print("kept", work)
        else:
            shutil.rmtree(work, ignore_errors=True)
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--routes", default=",".join(ROUTES), help="sample routes (file names without .gpx)")
    ap.add_argument("--quality", default=",".join(QUALITIES))
    ap.add_argument("--seconds", type=float, default=20.0, help="how long to measure each")
    ap.add_argument("--window", default="1280,720")
    ap.add_argument("--gl", default="swiftshader", choices=["gpu", "swiftshader"])
    ap.add_argument("--cache", default=str(Path(tempfile.gettempdir()) / "simbici-bench-cache"),
                    help="scenery cache kept between runs")
    ap.add_argument("--chrome")
    ap.add_argument("--json", help="also write the rows here")
    ap.add_argument("--load-timeout", type=float, default=600, help="seconds to wait for the scenery before measuring anyway")
    ap.add_argument("--breakdown", action="store_true", help="also list the parts of the scene with the most triangles")
    ap.add_argument("--keep", action="store_true", help="keep the work folder (server.log, browser profile)")
    a = ap.parse_args()
    rows = asyncio.run(main(a))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
