"""
"Coming up": what happens in the sky over the next few weeks, and - given a
birth chart - what the slow planets do to it. Feeds the journal band's
"Coming up" view.

Sky events (always):
  sign changes      Sun, Mars, Mercury, Venus, Jupiter, Saturn, Rahu/Ketu
  stations          Mercury..Saturn turning retrograde or direct
  nakshatra changes Jupiter, Saturn, Rahu/Ketu
  amavasya/purnima  Sun-Moon elongation reaching 0 / 180
  eclipses          solar and lunar, anywhere on Earth

Hits on a birth chart (only when natal_* is given), by the slow movers only
(Saturn, Jupiter, Rahu, Ketu, Mars) - faster bodies would add dozens a month:
  vedic    on each sign change: the natal house entered (whole signs from the
           natal lagna), natal points in that sign, and natal points in the
           signs it aspects (graha drishti: all 7th; Mars 4/8, Jupiter 5/9,
           Saturn 3/10; Rahu/Ketu 5/9 as Jupiter, the common view). Plus the
           exact moment it crosses a natal point's degree (conjunction).
  western  the exact moment it makes a major aspect (0/60/90/120/180) to a
           natal point.

Every crossing is found by sampling every half day and halving the gap to
about a minute, as ingress.py does.
"""
from typing import Optional

import swisseph as swe

from engine import get_planet_position, ZODIAC_SIGNS, NAKSHATRAS
from kp import swe_jd_to_iso

STEP = 0.5  # days; the Sun moves ~0.5 deg, the Moon ~6.5 deg in this time
SIGN_BODIES = ["sun", "mars", "mercury", "venus", "jupiter", "saturn", "rahu"]
STATION_BODIES = ["mercury", "venus", "mars", "jupiter", "saturn"]
NAK_BODIES = ["jupiter", "saturn", "rahu"]
HIT_BODIES = ["saturn", "jupiter", "rahu", "ketu", "mars"]
NATAL_POINTS = ["sun", "moon", "mars", "mercury", "venus", "jupiter", "saturn", "rahu", "ketu"]
# graha drishti: houses counted from the planet's own sign (1 = its own sign)
DRISHTI = {"mars": [4, 7, 8], "jupiter": [5, 7, 9], "saturn": [3, 7, 10], "rahu": [5, 7, 9], "ketu": [5, 7, 9]}
WESTERN_ANGLES = {0: "conjunct", 60: "sextile", 90: "square", 120: "trine", 180: "opposite"}
NAME = {
    "sun": "Sun", "moon": "Moon", "mars": "Mars", "mercury": "Mercury", "venus": "Venus",
    "jupiter": "Jupiter", "saturn": "Saturn", "rahu": "Rahu", "ketu": "Ketu", "lagna": "Lagna",
}
NAK_SPAN = 360 / 27


def _ord(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _d180(x: float) -> float:
    """x folded into (-180, 180]."""
    x = x % 360
    return x - 360 if x > 180 else x


class _Track:
    """One body's longitude and speed, sampled over the window (cached)."""

    def __init__(self, body, jd0, jd1, opts):
        self.body, self.opts = body, opts
        self.jds = []
        jd = jd0
        while jd <= jd1 + 1e-9:
            self.jds.append(jd)
            jd += STEP
        self.pos = [self.at(j) for j in self.jds]

    def at(self, jd):
        p = get_planet_position(jd, self.body, **self.opts)
        return p.longitude, p.speed_long


def _refine(f, lo: float, hi: float) -> float:
    """f changes sign between lo and hi (f(lo) < 0 <= f(hi), or the reverse): halve to ~a minute."""
    flo = f(lo) < 0
    while hi - lo > 1 / 1440:
        mid = (lo + hi) / 2
        if (f(mid) < 0) == flo:
            lo = mid
        else:
            hi = mid
    return hi


def _crossings(track: _Track, g, guard: float = 20.0):
    """Moments where g(longitude) - a value folded into (-180, 180] - passes through 0
    (ignoring the jump at +-180, which |g| < guard on both sides rules out)."""
    out = []
    for i in range(len(track.jds) - 1):
        a, b = g(track.pos[i][0]), g(track.pos[i + 1][0])
        if (a < 0) != (b < 0) and abs(a) < guard and abs(b) < guard:
            out.append(_refine(lambda jd: g(track.at(jd)[0]), track.jds[i], track.jds[i + 1]))
    return out


def upcoming(
    jd0: float, days: float, zodiac: str, ayanamsa: str, custom: Optional[float], node_type: str,
    natal: Optional[dict] = None, aspect_system: str = "vedic",
) -> list:
    """Events from jd0 for `days` days, by time. natal = {"asc": lon, "lon": {planet: lon}}."""
    jd1 = jd0 + days
    opts = dict(zodiac=zodiac, ayanamsa=ayanamsa, custom_ayanamsa_value=custom, node_type=node_type)
    tracks = {b: _Track(b, jd0, jd1, opts) for b in set(SIGN_BODIES + STATION_BODIES + HIT_BODIES + ["moon"])}
    events = []

    def add(jd, kind, text, body=None, targets=None):
        events.append({"at": swe_jd_to_iso(jd), "jd": round(jd, 5), "kind": kind, "text": text,
                       "body": body, "targets": targets or []})

    # --- sign changes (Rahu's carries Ketu's, opposite)
    ingress_at = {}  # body -> [(jd, sign 0-11)]
    for b in SIGN_BODIES + ["ketu"]:
        t = tracks[b]
        for i in range(len(t.jds) - 1):
            s0, s1 = int(t.pos[i][0] // 30), int(t.pos[i + 1][0] // 30)
            if s0 != s1:
                jd = _refine(lambda j, s0=s0: 0 if int(t.at(j)[0] // 30) != s0 else -1, t.jds[i], t.jds[i + 1])
                sign = int(t.at(jd)[0] // 30) % 12
                retro = " (retrograde)" if t.at(jd)[1] < 0 and b not in ("rahu", "ketu") else ""
                ingress_at.setdefault(b, []).append((jd, sign, retro))
                if b == "ketu":
                    continue
                if b == "rahu":
                    add(jd, "sign", f"Rahu enters {ZODIAC_SIGNS[sign]}, Ketu {ZODIAC_SIGNS[(sign + 6) % 12]}", b)
                else:
                    add(jd, "sign", f"{NAME[b]} enters {ZODIAC_SIGNS[sign]}{retro}", b)

    # --- stations: speed changes sign
    for b in STATION_BODIES:
        t = tracks[b]
        for i in range(len(t.jds) - 1):
            v0, v1 = t.pos[i][1], t.pos[i + 1][1]
            if (v0 < 0) != (v1 < 0):
                jd = _refine(lambda j: t.at(j)[1], t.jds[i], t.jds[i + 1])
                add(jd, "station", f"{NAME[b]} turns {'retrograde' if v1 < 0 else 'direct'}", b)

    # --- nakshatra changes of the slow planets (sidereal only - nakshatras are sidereal)
    if zodiac == "sidereal":
        for b in NAK_BODIES:
            t = tracks[b]
            for i in range(len(t.jds) - 1):
                n0, n1 = int(t.pos[i][0] // NAK_SPAN), int(t.pos[i + 1][0] // NAK_SPAN)
                if n0 != n1:
                    jd = _refine(lambda j, n0=n0: 0 if int(t.at(j)[0] // NAK_SPAN) != n0 else -1, t.jds[i], t.jds[i + 1])
                    nak = int(t.at(jd)[0] // NAK_SPAN) % 27
                    retro = " (retrograde)" if t.at(jd)[1] < 0 and b != "rahu" else ""
                    add(jd, "nakshatra", f"{NAME[b]} enters {NAKSHATRAS[nak]}{retro}", b)

    # --- amavasya / purnima: Moon - Sun reaches 0 / 180 (the zodiac cancels out)
    sun, moon = tracks["sun"], tracks["moon"]
    for i in range(len(sun.jds) - 1):
        for target, label in ((0, "Amavasya (new moon)"), (180, "Purnima (full moon)")):
            e0 = _d180(moon.pos[i][0] - sun.pos[i][0] - target)
            e1 = _d180(moon.pos[i + 1][0] - sun.pos[i + 1][0] - target)
            if e0 < 0 <= e1 and abs(e0) < 30:
                jd = _refine(lambda j, target=target: _d180(moon.at(j)[0] - sun.at(j)[0] - target), sun.jds[i], sun.jds[i + 1])
                add(jd, "tithi", label, "moon")

    # --- eclipses anywhere on Earth
    try:
        jd = jd0
        while True:
            _, tret = swe.sol_eclipse_when_glob(jd, swe.FLG_SWIEPH)
            if tret[0] > jd1:
                break
            add(tret[0], "eclipse", "Solar eclipse", "sun")
            jd = tret[0] + 1
        jd = jd0
        while True:
            _, tret = swe.lun_eclipse_when(jd, swe.FLG_SWIEPH)
            if tret[0] > jd1:
                break
            add(tret[0], "eclipse", "Lunar eclipse", "moon")
            jd = tret[0] + 1
    except Exception:
        pass  # an eclipse search failing must not take the rest down

    # --- hits on the birth chart
    if natal:
        points = {p: natal["lon"][p] for p in NATAL_POINTS if p in natal["lon"]}
        points["lagna"] = natal["asc"]
        lagna_sign = int(natal["asc"] // 30)
        if aspect_system == "vedic":
            for b in HIT_BODIES:
                for jd, sign, retro in ingress_at.get(b, []):
                    house = (sign - lagna_sign) % 12 + 1
                    over = [p for p, lon in points.items() if int(lon // 30) == sign]
                    aspected = sorted(
                        {p for h in DRISHTI[b] for p, lon in points.items() if int(lon // 30) == (sign + h - 1) % 12},
                        key=list(points).index,
                    )
                    parts = [f"natal {_ord(house)} house"]
                    if over:
                        parts.append("over natal " + ", ".join(NAME[p] for p in over))
                    if aspected:
                        parts.append("aspects natal " + ", ".join(NAME[p] for p in aspected))
                    add(jd, "hit", f"{NAME[b]} enters {ZODIAC_SIGNS[sign]}{retro}: " + "; ".join(parts), b,
                        sorted(set(over + aspected), key=list(points).index))
            # exact conjunctions by degree
            for b in HIT_BODIES:
                for p, lon in points.items():
                    if p == b:
                        continue
                    for jd in _crossings(tracks[b], lambda L, lon=lon: _d180(L - lon)):
                        add(jd, "hit", f"{NAME[b]} conjunct natal {NAME[p]} (exact)", b, [p])
        else:
            # Ketu is always opposite Rahu: by degree its hits only repeat Rahu's
            for b in [h for h in HIT_BODIES if h != "ketu"]:
                for p, lon in points.items():
                    if p == b or p == "ketu":
                        continue
                    for angle, word in WESTERN_ANGLES.items():
                        for side in ((1, -1) if angle not in (0, 180) else (1,)):
                            target = lon + side * angle
                            for jd in _crossings(tracks[b], lambda L, target=target: _d180(L - target)):
                                add(jd, "hit", f"{NAME[b]} {word} natal {NAME[p]} (exact)", b, [p])

    events.sort(key=lambda e: e["jd"])
    return events
