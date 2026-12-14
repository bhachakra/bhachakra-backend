"""
Sign changes (ingresses) of a planet over a stretch of time, sidereal - what
the Vedic Transits tab needs for Sade Sati and Dhaiya: every time Saturn
enters a sign, retrograde re-entries included.

The planet is sampled every `step` days; where the sign differs between two
samples the change is found by halving the gap down to about a minute.
A step of 2 days is safe for Mars and slower (they never cross a sign and
come back within 2 days).
"""
from typing import Optional

from engine import get_planet_position
from kp import swe_jd_to_iso


def _sign(jd: float, body: str, ayanamsa: str, custom: Optional[float], node_type: str) -> tuple[int, bool]:
    p = get_planet_position(jd, body, zodiac="sidereal", ayanamsa=ayanamsa,
                            custom_ayanamsa_value=custom, node_type=node_type)
    return int(p.longitude // 30) % 12, p.speed_long < 0


def ingresses(body: str, jd_start: float, jd_end: float, ayanamsa: str = "lahiri",
              custom: Optional[float] = None, node_type: str = "mean", step: float = 2.0) -> dict:
    """{"start_sign": 1-12, "ingresses": [{"at": iso, "jd": jd, "sign": 1-12, "retrograde": bool}]}"""
    out = []
    jd = jd_start
    sign, _ = _sign(jd, body, ayanamsa, custom, node_type)
    start_sign = sign
    while jd < jd_end:
        nxt = min(jd + step, jd_end)
        s2, _ = _sign(nxt, body, ayanamsa, custom, node_type)
        if s2 != sign:
            lo, hi = jd, nxt
            while hi - lo > 1 / 1440:  # about a minute
                mid = (lo + hi) / 2
                sm, _ = _sign(mid, body, ayanamsa, custom, node_type)
                if sm == sign:
                    lo = mid
                else:
                    hi = mid
            _, retro = _sign(hi, body, ayanamsa, custom, node_type)
            out.append({"at": swe_jd_to_iso(hi), "jd": round(hi, 6), "sign": s2 + 1, "retrograde": retro})
            sign = s2
        jd = nxt
    return {"start_sign": start_sign + 1, "ingresses": out}
