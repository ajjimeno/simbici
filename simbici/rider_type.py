"""What kind of rider you are, from your power profile (Coggan's power profile, as Wahoo SYSTM's
4DP or RGT's rider type): your best 5 s (sprint), 1 min (anaerobic), 5 min (VO2max) and your FTP,
each in W/kg, placed between Coggan's "untrained" and "world class" for that duration (0..1): the
bars, where each stands.

The type compares your short bests with your FTP against a typical rider's ratios (5 s about 3.6 x
FTP, 1 min 1.8 x, 5 min 1.18 x): the one furthest above makes a sprinter, a puncheur or a
pursuiter; all of them well below, a time-trialist (strong for long, little punch); none far
from typical, an all-rounder. (Coggan's table alone would make most amateurs time-trialists: its
scale for short efforts is wider than for FTP.) The table is the men's; women's sits about 10-15 %
lower at every duration.
"""
from __future__ import annotations

from typing import Optional, Sequence

# duration (s), key, W/kg untrained, W/kg world class (Coggan, men)
SCALE = [(5, "sprint", 10.17, 24.04), (60, "anaerobic", 5.64, 11.50),
         (300, "vo2max", 2.33, 7.60), (None, "ftp", 1.86, 6.40)]
TYPES = {"sprint": "sprinter", "anaerobic": "puncheur", "vo2max": "pursuiter", "ftp": "time_trialist"}
TYPICAL = {"sprint": 3.6, "anaerobic": 1.8, "vo2max": 1.18}   # a typical rider's best / FTP
STANDS_OUT = 0.12     # this far (a share) from typical makes the type


def profile(curve: Sequence[dict], ftp: Optional[float], weight_kg: Optional[float]) -> Optional[dict]:
    """{"type": "sprinter" | "puncheur" | "pursuiter" | "time_trialist" | "all_rounder",
    "parts": {key: {"wkg", "score" 0..1}}} from a power curve (training.power_curve: "s", "wkg"
    or "w") and FTP; None when the curve lacks a 5 s, 1 min or 5 min best or there is no weight."""
    if not weight_kg or weight_kg <= 0 or not ftp:
        return None
    by_s = {p.get("s"): p for p in curve}
    parts = {}
    for s, key, lo, hi in SCALE:
        if s is None:
            wkg = ftp / weight_kg
        else:
            p = by_s.get(s) or {}
            wkg = p.get("wkg") or ((p.get("w") or 0) / weight_kg)
            if not wkg:
                return None
        parts[key] = {"wkg": round(wkg, 2), "score": round(max(0.0, min(1.0, (wkg - lo) / (hi - lo))), 3)}
    ftp_wkg = parts["ftp"]["wkg"]
    off = {k: parts[k]["wkg"] / ftp_wkg / r - 1.0 for k, r in TYPICAL.items()}
    off["ftp"] = -sum(off.values()) / len(off)        # little punch for the FTP: a time-trialist
    best = max(off, key=off.get)
    kind = TYPES[best] if off[best] >= STANDS_OUT else "all_rounder"
    return {"type": kind, "parts": parts}
