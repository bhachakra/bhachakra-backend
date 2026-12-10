"""
Planet motion over time - declination and speed, day by day, around a moment.

Used by the app's "Motion" panel: one call returns, for every planet, its
declination and its speed at evenly spaced times from `days` before the
moment to `days` after it, so the app can draw whether a value is rising,
falling, peaking or turning.

Declination is equatorial, so it does not depend on the zodiac or ayanamsa.
Speed is ecliptic longitude per day; the sidereal and tropical speeds differ
only by the ayanamsa's drift (about 0.00014 deg/day), so tropical is used.
Rahu/Ketu: mean or true node, as asked (?nodes=, default true).
"""
from datetime import datetime, timezone

import swisseph as swe
from fastapi import APIRouter, HTTPException, Query

from engine import PLANETS, to_julian_day

router = APIRouter()

# Each body's TOP forward speed (deg/day, measured over 1990-2030), so speed
# can be shown as "% of its top speed": 100% = as fast as it ever goes,
# 0% = stationary, below 0 = retrograde. The same scale suits every planet,
# from the Moon to Pluto (dividing by MEAN speed does not: the outer planets'
# speed swings far more than their tiny mean, giving +-700%).
# The nodes normally move BACKWARDS, so their reference is their top
# backward speed: their usual motion reads as a positive %, like the others.
TOP_SPEED = {
    "sun": 1.0197,
    "moon": 15.3847,
    "mercury": 2.2016,
    "venus": 1.2588,
    "mars": 0.7913,
    "jupiter": 0.2420,
    "saturn": 0.1301,
    "uranus": 0.0624,
    "neptune": 0.0423,
    "pluto": 0.0404,
    "rahu": -0.2446,
    "ketu": -0.2446,
}

MAX_POINTS = 400


@router.get("/motion")
def motion(
    date: str = Query(..., description="ISO date (UT), e.g. 2026-07-25"),
    time: str = Query("12:00:00", description="UT time"),
    days: float = Query(30, gt=0, le=1830, description="how far before and after the moment"),
    points: int = Query(241, ge=11, le=MAX_POINTS, description="number of samples across the whole range"),
    nodes: str = Query("true", pattern="^(mean|true)$", description="Rahu/Ketu: mean or true node"),
):
    try:
        dt = datetime.fromisoformat(f"{date}T{time}").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(400, "date/time not understood")
    jd0 = to_julian_day(dt)
    start = jd0 - days
    step = (2 * days) / (points - 1)
    jds = [start + i * step for i in range(points)]

    flags_eq = swe.FLG_SWIEPH | swe.FLG_SPEED | swe.FLG_EQUATORIAL
    flags_ec = swe.FLG_SWIEPH | swe.FLG_SPEED

    node_id = swe.TRUE_NODE if nodes == "true" else swe.MEAN_NODE
    bodies = {**PLANETS, "rahu": node_id, "ketu": node_id}
    out = {}
    for name, body_id in bodies.items():
        # the mean node moves at one steady pace, which then reads as 100%
        top = -0.0530 if (name in ("rahu", "ketu") and nodes == "mean") else TOP_SPEED[name]
        decl, speed, pct = [], [], []
        for jd in jds:
            eq, _ = swe.calc_ut(jd, body_id, flags_eq)
            ec, _ = swe.calc_ut(jd, body_id, flags_ec)
            d = eq[1]
            s = ec[3]
            if name == "ketu":
                d = -d  # the point opposite Rahu on the ecliptic
            decl.append(round(d, 4))
            speed.append(round(s, 5))
            pct.append(round(100 * s / top, 1))
        out[name] = {"declination": decl, "speed": speed, "speed_pct": pct, "top_speed": top}

    return {
        "moment_jd": jd0,
        "start_jd": start,
        "step_days": step,
        "points": points,
        # obliquity at the moment - the Sun's greatest declination, drawn as the
        # "out of bounds" guide lines
        "obliquity": round(swe.calc_ut(jd0, swe.ECL_NUT)[0][0], 4),
        "planets": out,
    }
