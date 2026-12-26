"""Cycling physics: turns rider power into virtual speed on a given grade."""
from __future__ import annotations

import math
from dataclasses import dataclass

G = 9.80665


def horizontal_speed(v: float, grade_pct: float) -> float:
    """How fast a rider at road speed v (m/s, along the slope) moves along a route. Routes
    measure distance on the map (horizontal), like their grades (rise over run), so 1 km
    of a 25 % climb is 1031 m of road: v * cos(atan(grade))."""
    return v / math.sqrt(1.0 + (grade_pct / 100.0) ** 2)


@dataclass
class BikeModel:
    mass_kg: float = 84.0          # rider + bike
    cda: float = 0.32
    crr: float = 0.004
    efficiency: float = 0.97
    wheel_inertia_kg: float = 1.2  # equivalent rotating mass

    def air_density(self, altitude_m: float) -> float:
        return 1.225 * math.exp(-max(0.0, altitude_m) / 8500.0)

    def resist_force(self, v: float, grade_pct: float, altitude_m: float = 0.0, wind: float = 0.0) -> float:
        theta = math.atan(grade_pct / 100.0)
        gravity = self.mass_kg * G * math.sin(theta)
        rolling = self.mass_kg * G * math.cos(theta) * self.crr
        va = v + wind
        aero = 0.5 * self.air_density(altitude_m) * self.cda * va * abs(va)
        return gravity + rolling + aero

    def step(self, v: float, power_w: float, grade_pct: float, dt: float, altitude_m: float = 0.0,
             wind: float = 0.0) -> float:
        """Advance speed v (m/s) by dt seconds, in sub-steps of at most 50 ms.

        Each sub-step splits the two effects: the pedals add kinetic energy at the power
        they deliver, exactly (v -> sqrt(v^2 + 2*P*eff*h/m), true from a standstill too,
        where a force P/v would be infinite), between two half steps of the resisting
        forces (wind: the headwind, m/s; negative a tailwind). No floor on the speed is needed, so a crawl up a very steep road (150 W
        up 20 %, 3.2 km/h) rides at its steady speed instead of stalling."""
        m_eff = self.mass_kg + self.wheel_inertia_kg
        n = max(1, int(math.ceil(dt / 0.05)))
        h = dt / n
        push = 2.0 * max(0.0, power_w) * self.efficiency * h / m_eff
        for _ in range(n):
            v = max(0.0, v - 0.5 * self.resist_force(v, grade_pct, altitude_m, wind) / m_eff * h)
            v = math.sqrt(v * v + push)
            v = max(0.0, v - 0.5 * self.resist_force(v, grade_pct, altitude_m, wind) / m_eff * h)  # no rolling back
        return v

    def steady_speed(self, power_w: float, grade_pct: float, altitude_m: float = 0.0) -> float:
        """Speed where power balances resistance (bisection)."""
        lo, hi = 0.0, 40.0
        for _ in range(60):
            mid = (lo + hi) / 2
            need = self.resist_force(mid, grade_pct, altitude_m) * mid / self.efficiency
            if need > power_w:
                hi = mid
            else:
                lo = mid
        return lo
