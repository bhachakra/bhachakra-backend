"""
Bhachakra FastAPI backend.
Exposes REST endpoints over engine.py / panchanga.py / dasha.py.
"""
import swisseph as swe
from fastapi import FastAPI, HTTPException, Query, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from datetime import datetime, timezone
from typing import Optional

from engine import get_planet_position, get_planet_full_position, get_planetary_nodes, NODE_CAPABLE_PLANETS, to_julian_day, PLANETS, ZODIAC_SIGNS, EXTRA_BODIES, _sign_and_nakshatra, AYANAMSAS
from panchanga import get_panchanga
from dasha import get_current_mahadasha, get_antardashas, DashaPeriod
from geocode import search_location, reverse_geocode
from houses import get_house_cusps, HOUSE_SYSTEMS
from aspects import compute_aspects, AspectPoint, DEFAULT_ORB, ASPECTING_BODIES
from pydantic import BaseModel
from supabase import Client
from vargas import compute_varga, VARGA_NAMES
from strength import compute_all as compute_strength, VIMSOPAKA_SCHEMES
from auth import get_current_user_id, get_supabase_client
from kp import get_kp, KP_AYANAMSAS, HORARY_TABLE, transit_windows, rectify_windows, asc_curve
from motion import router as motion_router
from ingress import ingresses
from upcoming import upcoming, NATAL_POINTS

app = FastAPI(title="Bhachakra API")
app.include_router(motion_router)  # /motion - declination and speed over time (motion.py)

# Allow the Expo web dev server (and later, deployed frontend) to call this API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten this once you have a real frontend domain
    allow_methods=["*"],
    allow_headers=["*"],
)

# Compress replies bigger than 1 KB (when the browser accepts it, which all
# do) - JSON shrinks to about a third, which helps most on mobile data
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Default location: Mumbai
DEFAULT_LAT = 19.0760
DEFAULT_LON = 72.8777


def get_ascendant_sign(
    jd_ut: float, lat: float, lon: float, zodiac: str = "sidereal",
    ayanamsa: str = "lahiri", custom_ayanamsa_value: Optional[float] = None,
) -> tuple:
    """Returns (sign_number 1-12, exact_longitude 0-360)."""
    use_custom = zodiac == "sidereal" and ayanamsa == "custom"
    if use_custom and custom_ayanamsa_value is None:
        raise ValueError("custom_ayanamsa_value is required when ayanamsa='custom'")

    flags = 0
    if zodiac == "sidereal" and not use_custom:
        from engine import AYANAMSAS
        swe.set_sid_mode(AYANAMSAS[ayanamsa], 0, 0)
        flags = swe.FLG_SIDEREAL
    # 'A' = Equal house system. The Ascendant itself doesn't depend on which
    # house system code is passed here (only the OTHER 11 cusps do), so any
    # valid code would return the same ascendant_longitude below.
    cusps, ascmc = swe.houses_ex(jd_ut, lat, lon, b'A', flags=flags)
    ascendant_longitude = ascmc[0]
    if use_custom:
        # houses_ex was computed tropically above (flags left at 0), so
        # apply the same manual ayanamsa subtraction used for planets
        ascendant_longitude = (ascendant_longitude - custom_ayanamsa_value) % 360
    sign_index = int(ascendant_longitude // 30)
    return sign_index + 1, ascendant_longitude  # sign is 1-indexed, 1 = Aries


PLANET_ABBR = {
    "sun": "Su", "moon": "Mo", "mercury": "Me", "venus": "Ve", "mars": "Ma",
    "jupiter": "Ju", "saturn": "Sa", "uranus": "Ur", "neptune": "Ne",
    "pluto": "Pl", "rahu": "Ra", "ketu": "Ke",
}

PLANET_SYMBOL = {
    "sun": "☉", "moon": "☽", "mercury": "☿", "venus": "♀", "mars": "♂",
    "jupiter": "♃", "saturn": "♄", "uranus": "♅", "neptune": "♆",
    "pluto": "♇", "rahu": "☊", "ketu": "☋", "chiron": "⚷", "lilith": "⚸",
}
EXTRA_ABBR = {"chiron": "Ch", "lilith": "Li"}


# ---- nakshatras in the tropical zodiac -------------------------------------
# Nakshatras are fixed to the stars: in the tropical zodiac they are still
# worked out from the SIDEREAL position, with the ayanamsa the user chose for
# them (nak_ayanamsa - the app sends its last sidereal choice; Lahiri if none).
# Only the rashis move to tropical. (Sidereal requests are left as they are.)
def nak_offset(jd: float, zodiac: str, nak_ayanamsa: str, nak_custom_value: Optional[float]) -> Optional[float]:
    """Tropical minus sidereal longitude for nak_ayanamsa (None when the
    request is sidereal anyway). Taken from the Sun worked out both ways, so
    it matches the server's own sidereal positions exactly (nutation and all)."""
    if zodiac != "tropical":
        return None
    if nak_ayanamsa == "custom":
        return float(nak_custom_value or 0.0)
    if nak_ayanamsa not in AYANAMSAS:
        nak_ayanamsa = "lahiri"
    trop = get_planet_position(jd, "sun", zodiac="tropical").longitude
    sid = get_planet_position(jd, "sun", zodiac="sidereal", ayanamsa=nak_ayanamsa).longitude
    return (trop - sid) % 360


def fix_nakshatras(rows: list, offset: Optional[float]) -> None:
    """Put the sidereal nakshatra / pada on each row (in place)."""
    if offset is None:
        return
    for r in rows:
        if r.get("longitude") is None:
            continue
        _, _, nak, pada = _sign_and_nakshatra(r["longitude"] - offset, True)
        if "nakshatra" in r:
            r["nakshatra"] = nak
        if "nakshatra_pada" in r:
            r["nakshatra_pada"] = pada


NAK_PARAMS_DOC = "Tropical only: the sidereal ayanamsa nakshatras are worked out with (default lahiri)"


@app.get("/positions")
def positions(
    date: str = Query(..., description="ISO date, e.g. 2026-07-25"),
    time: str = Query("12:00:00", description="Time in HH:MM:SS, UTC"),
    lat: float = Query(DEFAULT_LAT),
    lon: float = Query(DEFAULT_LON),
    zodiac: str = Query("sidereal", pattern="^(sidereal|tropical)$"),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(
        None, description="Degrees to subtract from tropical longitude; required when ayanamsa='custom'"
    ),
    varga: str = Query("d1", description="Divisional chart: d1, d2, d3, d4, d7, d9, d10, d12, d16, d20, d24, d27, d30, d40, d45, d60"),
    nodes: str = Query("true", pattern="^(mean|true)$", description="Rahu/Ketu: mean or true node"),
    extra: str = Query("", description="Comma list of extra points, kept apart in 'extras': chiron, lilith (Western screen)"),
    nak_ayanamsa: str = Query("lahiri", description=NAK_PARAMS_DOC),
    nak_custom_value: Optional[float] = Query(None),
):
    """
    Full planetary position snapshot for a given date/time/location -
    what the North Indian chart (and eventually other views) needs.
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")
    varga = varga.lower()
    if varga not in VARGA_NAMES:
        raise HTTPException(400, f"Unknown varga '{varga}'")

    dt_str = f"{date}T{time}"
    dt = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)

    bodies = list(PLANETS.keys()) + ["rahu", "ketu"]
    result_planets = []
    for body in bodies:
        pos = get_planet_position(jd, body, zodiac=zodiac, ayanamsa=ayanamsa,
                                   custom_ayanamsa_value=custom_ayanamsa_value, node_type=nodes)
        sign_index = ZODIAC_SIGNS.index(pos.sign) + 1  # 1-indexed
        d1_sign, d1_deg = sign_index, pos.sign_deg
        if varga != "d1":
            v = compute_varga(sign_index, pos.sign_deg, varga)
            sign_index, vdeg = v.sign, v.sign_degree
        else:
            vdeg = pos.sign_deg
        result_planets.append({
            "name": body,
            "abbr": PLANET_ABBR[body],
            "symbol": PLANET_SYMBOL[body],
            "sign": sign_index,
            "sign_name": ZODIAC_SIGNS[sign_index - 1],
            "longitude": round(pos.longitude, 4),  # always the real D1 longitude
            "sign_degree": round(vdeg, 2),
            "nakshatra": pos.nakshatra,
            "nakshatra_pada": pos.nakshatra_pada,
            "retrograde": pos.retrograde,
            "speed": round(pos.speed_long, 4),  # deg/day, for the stationary mark
            "d1_sign": d1_sign,
        })

    ascendant_sign, ascendant_longitude = get_ascendant_sign(jd, lat, lon, zodiac, ayanamsa, custom_ayanamsa_value)
    if varga != "d1":
        asc_v = compute_varga(ascendant_sign, ascendant_longitude % 30, varga)
        ascendant_sign = asc_v.sign

    return {
        "date": date,
        "time": time,
        "lat": lat,
        "lon": lon,
        "zodiac": zodiac,
        "ayanamsa": ayanamsa,
        "varga": varga,
        "custom_ayanamsa_value": custom_ayanamsa_value,
        "ascendant_sign": ascendant_sign,
        "ascendant_longitude": round(ascendant_longitude, 4),
        "planets": _with_naks(result_planets, off := nak_offset(jd, zodiac, nak_ayanamsa, nak_custom_value)),
        **({"nak_ayanamsa": nak_ayanamsa, "nak_offset": round(off, 6)} if off is not None else {}),
        **({"extras": extra_points(jd, extra, zodiac, ayanamsa, custom_ayanamsa_value)} if extra else {}),
    }


def _with_naks(rows: list, offset: Optional[float]) -> list:
    fix_nakshatras(rows, offset)
    return rows


def extra_points(jd: float, extra: str, zodiac: str, ayanamsa: str, custom_ayanamsa_value: Optional[float]) -> list:
    """/positions?extra=chiron,lilith - the Western screen's extra points
    (D1 only). A point Swiss Ephemeris can't give (Chiron outside its files'
    1200-3000) is left out."""
    out = []
    for name in [x.strip().lower() for x in extra.split(",") if x.strip()]:
        if name not in EXTRA_BODIES:
            continue
        try:
            pos = get_planet_position(jd, name, zodiac=zodiac, ayanamsa=ayanamsa, custom_ayanamsa_value=custom_ayanamsa_value)
        except Exception:
            continue
        out.append({
            "name": name,
            "abbr": EXTRA_ABBR[name],
            "symbol": PLANET_SYMBOL[name],
            "sign": ZODIAC_SIGNS.index(pos.sign) + 1,
            "longitude": round(pos.longitude, 4),
            "sign_degree": round(pos.sign_deg, 2),
            "retrograde": pos.retrograde if name != "lilith" else False,
            "speed": round(pos.speed_long, 4),
        })
    return out


@app.get("/panchanga")
def panchanga(
    date: str = Query(...),
    time: str = Query("12:00:00"),
    ayanamsa: str = Query("lahiri"),
    # Optional location: when given, vara is counted from sunrise there and
    # sunrise/sunset are returned. Without it, the old midnight-based vara.
    lat: Optional[float] = Query(None, ge=-90, le=90),
    lon: Optional[float] = Query(None, ge=-180, le=180),
):
    dt_str = f"{date}T{time}"
    dt = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)
    p = get_panchanga(jd, ayanamsa=ayanamsa, lat=lat, lon=lon)
    return {
        "date": date,
        "vara": p.vara,
        "tithi_number": p.tithi_number,
        "tithi_name": p.tithi_name,
        "paksha": p.paksha,
        "nakshatra": p.nakshatra,
        "nakshatra_pada": p.nakshatra_pada,
        "yoga": p.yoga,
        "karana": p.karana,
        "vara_basis": p.vara_basis,
        "sunrise": p.sunrise.isoformat().replace("+00:00", "Z") if p.sunrise else None,
        "sunset": p.sunset.isoformat().replace("+00:00", "Z") if p.sunset else None,
    }


@app.get("/kp")
def kp(
    date: str = Query(..., description="Chart date, ISO, e.g. 1988-02-12"),
    time: str = Query("12:00:00", description="Chart time HH:MM:SS, UTC"),
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    ayanamsa: str = Query("kp", description="kp (Krishnamurti) or kp_new"),
    nodes: str = Query("mean", description="mean or true Rahu/Ketu"),
    horary: Optional[int] = Query(None, ge=1, description="KP horary number, any whole number (divided by 249, remainder 0 = 249)"),
    horary_method: str = Query("rising", description="rising (houses of the moment that degree rises) or rotate (the moment's houses turned)"),
    node_agents: str = Query("sign_lord", description="Rahu/Ketu act for: sign_lord (only) or full (also conjoined and aspecting planets)"),
    node_conj: str = Query("sign", description="full: conjoined = sign (same sign) or orb (within node_orb degrees)"),
    node_aspect: str = Query("vedic", description="full: aspects = vedic (whole-sign) or degree (60/90/120/180 within node_orb)"),
    node_orb: float = Query(5.0, gt=0, le=15, description="orb in degrees for the degree-based options"),
):
    """
    Krishnamurti Paddhati for one moment and place: Placidus cusps and
    planets with their sign/star/sub/sub-sub lords, the house each planet
    occupies by cusp, significators (by planet and by house) and the Ruling
    Planets of the moment. See kp.py.
    """
    if ayanamsa not in KP_AYANAMSAS:
        raise HTTPException(status_code=400, detail=f"ayanamsa must be one of {list(KP_AYANAMSAS)}")
    if nodes not in ("mean", "true"):
        raise HTTPException(status_code=400, detail="nodes must be 'mean' or 'true'")
    dt = datetime.fromisoformat(f"{date}T{time}").replace(tzinfo=timezone.utc)
    if horary_method not in ("rising", "rotate"):
        raise HTTPException(status_code=400, detail="horary_method must be 'rising' or 'rotate'")
    if node_agents not in ("sign_lord", "full"):
        raise HTTPException(status_code=400, detail="node_agents must be 'sign_lord' or 'full'")
    if node_conj not in ("sign", "orb") or node_aspect not in ("vedic", "degree"):
        raise HTTPException(status_code=400, detail="node_conj must be sign|orb and node_aspect vedic|degree")
    return get_kp(
        to_julian_day(dt), lat, lon, ayanamsa=ayanamsa, nodes=nodes,
        horary=horary, horary_method=horary_method, node_agent_mode=node_agents,
        node_conj=node_conj, node_aspect=node_aspect, node_orb=node_orb,
    )


@app.get("/kp/transit")
def kp_transit(
    start: str = Query(..., description="UTC start, ISO e.g. 2027-03-12T00:00:00Z"),
    end: str = Query(..., description="UTC end, ISO"),
    body: str = Query("sun", description="sun (month) or moon (day)"),
    lords: str = Query(..., description="comma-separated planets, e.g. venus,moon,jupiter"),
    ayanamsa: str = Query("kp", description="kp (KP Old) or kp_new"),
    match: str = Query("sign_star_sub", description="sign_star_sub (all three lords) or star_sub"),
):
    """KP timing: when the Sun (or Moon) transits where its sign, star and
    sub lords are all among `lords` - the fruitful significators."""
    def parse(v):
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    try:
        a, b = to_julian_day(parse(start)), to_julian_day(parse(end))
    except ValueError:
        raise HTTPException(status_code=400, detail="start/end must be ISO date-times")
    if b <= a:
        raise HTTPException(status_code=400, detail="end must be after start")
    max_days = 3700 if body == "sun" else 400
    if b - a > max_days:
        raise HTTPException(status_code=400, detail=f"at most {max_days} days for the {body}")
    names = [x.strip().lower() for x in lords.split(",") if x.strip()]
    try:
        return transit_windows(a, b, body, names, ayanamsa=ayanamsa, match=match)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/kp/rectify")
def kp_rectify(
    date: str = Query(..., description="Recorded birth date (UTC) YYYY-MM-DD"),
    time: str = Query(..., description="Recorded birth time (UTC) HH:MM:SS"),
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    minutes: float = Query(30, gt=0, le=240, description="search this many minutes either side"),
    lords: str = Query(..., description="the Ruling Planets, comma-separated"),
    ayanamsa: str = Query("kp", description="kp (KP Old) or kp_new"),
    match: str = Query("sign_star_sub", description="sign_star_sub (all three Lagna lords) or star_sub"),
):
    """KP birth-time rectification: the times near the recorded one when the
    Lagna's sign, star and sub lords are all Ruling Planets."""
    try:
        dt = datetime.fromisoformat(f"{date}T{time}+00:00")
    except ValueError:
        raise HTTPException(status_code=400, detail="date/time must be YYYY-MM-DD and HH:MM:SS")
    names = [x.strip().lower() for x in lords.split(",") if x.strip()]
    try:
        return rectify_windows(to_julian_day(dt), lat, lon, minutes, names, ayanamsa=ayanamsa, match=match)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/kp/asc-curve")
def kp_asc_curve(
    date: str = Query(..., description="Recorded birth date (UTC) YYYY-MM-DD"),
    time: str = Query(..., description="Recorded birth time (UTC) HH:MM:SS"),
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    minutes: float = Query(30, gt=0, le=240),
    ayanamsa: str = Query("kp", description="kp (KP Old) or kp_new"),
):
    """Step-by-step BTR: the sidereal Lagna every 10 seconds around the
    recorded birth time."""
    try:
        dt = datetime.fromisoformat(f"{date}T{time}+00:00")
    except ValueError:
        raise HTTPException(status_code=400, detail="date/time must be YYYY-MM-DD and HH:MM:SS")
    try:
        return asc_curve(to_julian_day(dt), lat, lon, minutes, ayanamsa=ayanamsa)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/kp/horary-table")
def kp_horary_table():
    """The 249 KP horary numbers: each one's degree range (sidereal) and its
    sign, star and sub lords."""
    return HORARY_TABLE


@app.get("/dasha")
def dasha(
    date: str = Query(..., description="Birth/chart date, ISO, e.g. 1988-02-13"),
    time: str = Query("12:00:00", description="Birth/chart time HH:MM:SS, UTC"),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(None),
    on: Optional[str] = Query(None, description="ISO datetime (UTC) to mark as 'current'; defaults to now"),
):
    """
    Vimshottari dasha timeline for a chart moment (treated as the birth
    moment): all 9 mahadashas, each with its 9 antardashas, plus which
    mahadasha / antardasha / pratyantardasha is running on `on` (default now).
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")

    birth = datetime.fromisoformat(f"{date}T{time}").replace(tzinfo=timezone.utc)
    jd = to_julian_day(birth)
    moon = get_planet_position(jd, "moon", zodiac="sidereal", ayanamsa=ayanamsa,
                               custom_ayanamsa_value=custom_ayanamsa_value)
    if on:
        now = datetime.fromisoformat(on.replace("Z", "+00:00"))
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
    else:
        now = datetime.now(timezone.utc)

    def pack(p: DashaPeriod):
        return {
            "lord": p.lord.lower(),
            "start": p.start.isoformat(),
            "end": p.end.isoformat(),
            "current": p.start <= now < p.end,
        }

    mahas = get_current_mahadasha(jd, moon.longitude, birth)
    out = []
    current = {"mahadasha": None, "antardasha": None, "pratyantardasha": None}
    for m in mahas:
        item = pack(m)
        antars = get_antardashas(m, whole_mahadasha=True)
        item["antardashas"] = [pack(a) for a in antars]
        out.append(item)
        if item["current"]:
            current["mahadasha"] = pack(m)
            for a in antars:
                if a.start <= now < a.end:
                    current["antardasha"] = pack(a)
                    for pr in get_antardashas(a):
                        if pr.start <= now < pr.end:
                            current["pratyantardasha"] = pack(pr)
                            break
                    break

    return {
        "birth": birth.isoformat(),
        "on": now.isoformat(),
        "moon_longitude": round(moon.longitude, 4),
        "moon_nakshatra": moon.nakshatra,
        "mahadashas": out,
        "current": current,
    }


@app.get("/ingresses")
def get_ingresses(
    planet: str = Query("saturn", pattern="^(sun|moon|mars|mercury|venus|jupiter|saturn|rahu|ketu)$"),
    start: str = Query(..., description="ISO datetime (UTC) to start from, e.g. 1988-02-12T23:45:00"),
    years: float = Query(100, ge=1, le=130),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(None),
    nodes: str = Query("mean", pattern="^(mean|true)$"),
):
    """
    Every sign change of a planet (sidereal) from `start` for `years` years,
    retrograde re-entries included: the sign it starts in, then each
    ingress's moment and the sign entered. Used for Sade Sati / Dhaiya.
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")
    dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)
    # the Moon moves too fast for a 2-day step
    step = 0.1 if planet == "moon" else 0.5 if planet in ("sun", "mercury", "venus") else 2.0
    return ingresses(planet, jd, jd + years * 365.2425, ayanamsa, custom_ayanamsa_value, nodes, step)


@app.get("/upcoming")
def get_upcoming(
    start: str = Query(..., description="ISO datetime (UTC) to start from"),
    days: float = Query(30, ge=1, le=90),
    zodiac: str = Query("sidereal", pattern="^(sidereal|tropical)$"),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(None),
    nodes: str = Query("mean", pattern="^(mean|true)$"),
    natal: Optional[str] = Query(None, description="ISO datetime (UTC) of the birth chart, for its hits"),
    lat: Optional[float] = Query(None),
    lon: Optional[float] = Query(None),
    aspect_system: str = Query("vedic", pattern="^(vedic|western)$"),
):
    """
    The journal band's "Coming up": sky events from `start` for `days` days
    (sign changes, stations, nakshatra changes, amavasya/purnima, eclipses),
    plus - with `natal`, `lat`, `lon` - the slow planets' hits on that birth
    chart in the chosen aspect system. See upcoming.py.
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")

    def jd_of(iso: str) -> float:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return to_julian_day(dt)

    natal_chart = None
    if natal:
        if lat is None or lon is None:
            raise HTTPException(400, "lat and lon are required with natal")
        njd = jd_of(natal)
        _, asc = get_ascendant_sign(njd, lat, lon, zodiac, ayanamsa, custom_ayanamsa_value)
        natal_chart = {
            "asc": asc,
            "lon": {
                p: get_planet_position(njd, p, zodiac=zodiac, ayanamsa=ayanamsa,
                                       custom_ayanamsa_value=custom_ayanamsa_value, node_type=nodes).longitude
                for p in NATAL_POINTS
            },
        }
    return {
        "events": upcoming(jd_of(start), days, zodiac, ayanamsa, custom_ayanamsa_value, nodes,
                           natal_chart, aspect_system),
    }


@app.get("/strength")
def strength_endpoint(
    date: str = Query(..., description="ISO date, e.g. 1988-02-12"),
    time: str = Query("12:00:00", description="Time in HH:MM:SS, UTC"),
    lat: float = Query(DEFAULT_LAT),
    lon: float = Query(DEFAULT_LON),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(None),
    scheme: str = Query("shodasavarga", description="Vimsopaka scheme: shadvarga, saptavarga, dasavarga, shodasavarga"),
):
    """
    Planetary strengths for the chart moment (sidereal, seven grahas):
    Ashtakavarga (BAV per planet + SAV), Vimsopaka Bala (chosen varga scheme)
    and Shadbala (six-fold strength, in virupas and rupas vs. the required minimum).
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")
    if scheme not in VIMSOPAKA_SCHEMES:
        raise HTTPException(400, f"Unknown scheme '{scheme}'")
    dt = datetime.fromisoformat(f"{date}T{time}").replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)
    return compute_strength(jd, lat, lon, ayanamsa, custom_ayanamsa_value, scheme)


@app.get("/positions/detailed")
def positions_detailed(
    date: str = Query(..., description="ISO date, e.g. 2026-07-25"),
    time: str = Query("12:00:00"),
    lat: float = Query(DEFAULT_LAT),
    lon: float = Query(DEFAULT_LON),
    elevation: float = Query(0),
    zodiac: str = Query("sidereal", pattern="^(sidereal|tropical)$"),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(
        None, description="Degrees to subtract from tropical longitude; required when ayanamsa='custom'"
    ),

    nodes: str = Query("true", pattern="^(mean|true)$", description="Rahu/Ketu: mean or true node"),
    nak_ayanamsa: str = Query("lahiri", description=NAK_PARAMS_DOC),
    nak_custom_value: Optional[float] = Query(None),
):
    """
    Full research-grade data table: longitude, latitude, distance, speed,
    declination, right ascension, altitude, azimuth - for every planet + nodes.
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")

    dt_str = f"{date}T{time}"
    dt = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)

    bodies = list(PLANETS.keys()) + ["rahu", "ketu"]
    rows = []
    for body in bodies:
        data = get_planet_full_position(jd, body, lat, lon, elevation, zodiac, ayanamsa,
                                         custom_ayanamsa_value=custom_ayanamsa_value, node_type=nodes)
        data["abbr"] = PLANET_ABBR[body]
        rows.append(data)

    off = nak_offset(jd, zodiac, nak_ayanamsa, nak_custom_value)
    fix_nakshatras(rows, off)
    return {
        "date": date,
        "time": time,
        "lat": lat,
        "lon": lon,
        "zodiac": zodiac,
        "planets": rows,
        **({"nak_ayanamsa": nak_ayanamsa, "nak_offset": round(off, 6)} if off is not None else {}),
    }


@app.get("/houses")
def houses(
    date: str = Query(..., description="ISO date, e.g. 2026-07-25"),
    time: str = Query("12:00:00"),
    lat: float = Query(DEFAULT_LAT),
    lon: float = Query(DEFAULT_LON),
    zodiac: str = Query("sidereal", pattern="^(sidereal|tropical)$"),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(
        None, description="Degrees to subtract from tropical longitude; required when ayanamsa='custom'"
    ),
    house_system: str = Query("whole_sign", pattern="^(placidus|equal|whole_sign|sripati|koch|porphyry|regiomontanus|campanus|topocentric)$"),
    nak_ayanamsa: str = Query("lahiri", description=NAK_PARAMS_DOC),
    nak_custom_value: Optional[float] = Query(None),
):
    """
    House (bhava) cusps for the same date/time/location/ayanamsha used
    everywhere else. house_system picks the calculation method:
    - whole_sign: each house = one full sign (traditional Vedic default)
    - sripati: traditional Vedic Porphyry-based system (see houses.py for
      the Bhava Madhya vs Bhava Sandhi convention notes)
    - placidus / equal: standard Western systems
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")

    dt_str = f"{date}T{time}"
    dt = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)

    cusps = get_house_cusps(
        jd, lat, lon, house_system=house_system, zodiac=zodiac, ayanamsa=ayanamsa,
        custom_ayanamsa_value=custom_ayanamsa_value,
    )

    off = nak_offset(jd, zodiac, nak_ayanamsa, nak_custom_value)
    return {
        "date": date,
        "time": time,
        "lat": lat,
        "lon": lon,
        "zodiac": zodiac,
        "ayanamsa": ayanamsa,
        "house_system": house_system,
        **({"nak_ayanamsa": nak_ayanamsa, "nak_offset": round(off, 6)} if off is not None else {}),
        "houses": _with_naks([
            {
                "house": c.house,
                "longitude": c.longitude,
                "latitude": c.latitude,
                "sign": c.sign,
                "sign_degree": c.sign_degree,
                "nakshatra": c.nakshatra,
                "nakshatra_pada": c.nakshatra_pada,
                "right_ascension": c.right_ascension,
                "declination": c.declination,
                "azimuth": c.azimuth,
                "altitude": c.altitude,
            }
            for c in cusps
        ], off),
    }


@app.get("/nodes")
def planetary_nodes(
    date: str = Query(..., description="ISO date, e.g. 2026-07-25"),
    time: str = Query("12:00:00"),
    zodiac: str = Query("sidereal", pattern="^(sidereal|tropical)$"),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(None),
    frame: str = Query("helio", pattern="^(helio|geo)$"),
    method: str = Query("mean", pattern="^(mean|osculating)$"),
):
    """
    Planetary nodes (Mercury - Pluto): where each planet's orbit crosses the
    ecliptic - the "Show planetary nodes" option of the charts. Heliocentric
    mean nodes by default (osculating for Pluto, as Swiss Ephemeris does).
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")
    dt = datetime.fromisoformat(f"{date}T{time}").replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)

    def point(lon: float, sign_name: str, deg: float, nak: str, pada: int) -> dict:
        return {"longitude": round(lon % 360, 4), "sign_number": ZODIAC_SIGNS.index(sign_name) + 1, "sign_name": sign_name,
                "sign_degree": round(deg, 2), "nakshatra": nak, "nakshatra_pada": pada}

    out = []
    for body in NODE_CAPABLE_PLANETS:
        n = get_planetary_nodes(jd, body, frame=frame, zodiac=zodiac, ayanamsa=ayanamsa, method=method,
                                custom_ayanamsa_value=custom_ayanamsa_value)
        out.append({
            "body": body, "abbr": PLANET_ABBR[body], "symbol": PLANET_SYMBOL[body],
            "ascending": point(n.ascending_longitude, n.sign_asc, n.asc_sign_degree, n.asc_nakshatra, n.asc_nakshatra_pada),
            "descending": point(n.descending_longitude, n.sign_desc, n.desc_sign_degree, n.desc_nakshatra, n.desc_nakshatra_pada),
        })
    return {"date": date, "time": time, "zodiac": zodiac, "frame": frame, "method": method, "nodes": out}


@app.get("/aspects")
def aspects(
    date: str = Query(..., description="ISO date, e.g. 2026-07-25"),
    time: str = Query("12:00:00"),
    lat: float = Query(DEFAULT_LAT),
    lon: float = Query(DEFAULT_LON),
    zodiac: str = Query("sidereal", pattern="^(sidereal|tropical)$"),
    ayanamsa: str = Query("lahiri"),
    custom_ayanamsa_value: Optional[float] = Query(
        None, description="Degrees to subtract from tropical longitude; required when ayanamsa='custom'"
    ),
    house_system: str = Query("whole_sign", pattern="^(placidus|equal|whole_sign|sripati|koch|porphyry|regiomontanus|campanus|topocentric)$"),
    aspect_system: str = Query("western", pattern="^(western|vedic)$"),
    orb_sun: float = Query(DEFAULT_ORB),
    orb_moon: float = Query(DEFAULT_ORB),
    orb_mercury: float = Query(DEFAULT_ORB),
    orb_venus: float = Query(DEFAULT_ORB),
    orb_mars: float = Query(DEFAULT_ORB),
    orb_jupiter: float = Query(DEFAULT_ORB),
    orb_saturn: float = Query(DEFAULT_ORB),
    orb_uranus: float = Query(DEFAULT_ORB),
    orb_neptune: float = Query(DEFAULT_ORB),
    orb_pluto: float = Query(DEFAULT_ORB),
    orb_rahu: float = Query(DEFAULT_ORB),
    orb_ketu: float = Query(DEFAULT_ORB),
    nodes: str = Query("true", pattern="^(mean|true)$", description="Rahu/Ketu: mean or true node"),
):
    """
    Aspects between planets, and between planets and house cusps.
    aspect_system="western": the 5 Ptolemaic aspects, mutual, orb-based.
    aspect_system="vedic": Parashari graha drishti, directional, orb-based
    (see aspects.py for the exact convention used, including the
    documented Rahu/Ketu assumption).
    Each planet's orb only applies when THAT planet is doing the aspecting -
    house cusps have no orb of their own, matching standard practice.
    """
    if ayanamsa == "custom" and custom_ayanamsa_value is None:
        raise HTTPException(400, "custom_ayanamsa_value is required when ayanamsa='custom'")

    dt_str = f"{date}T{time}"
    dt = datetime.fromisoformat(dt_str).replace(tzinfo=timezone.utc)
    jd = to_julian_day(dt)

    orbs = {
        "sun": orb_sun, "moon": orb_moon, "mercury": orb_mercury, "venus": orb_venus,
        "mars": orb_mars, "jupiter": orb_jupiter, "saturn": orb_saturn, "uranus": orb_uranus,
        "neptune": orb_neptune, "pluto": orb_pluto, "rahu": orb_rahu, "ketu": orb_ketu,
    }

    points = []
    for body in list(PLANETS.keys()) + ["rahu", "ketu"]:
        pos = get_planet_position(jd, body, zodiac=zodiac, ayanamsa=ayanamsa,
                                   custom_ayanamsa_value=custom_ayanamsa_value, node_type=nodes)
        points.append(AspectPoint(name=body, kind="planet", longitude=pos.longitude, label=PLANET_ABBR[body],
                                   speed=pos.speed_long))

    cusps = get_house_cusps(jd, lat, lon, house_system=house_system, zodiac=zodiac, ayanamsa=ayanamsa,
                             custom_ayanamsa_value=custom_ayanamsa_value)
    for c in cusps:
        points.append(AspectPoint(name=f"house_{c.house}", kind="house", longitude=c.longitude,
                                   label=f"House {c.house}"))

    result_aspects = compute_aspects(points, orbs, system=aspect_system)

    return {
        "date": date,
        "time": time,
        "aspect_system": aspect_system,
        "house_system": house_system,
        "aspects": [
            {
                "from": a.from_name,
                "from_label": a.from_label,
                "to": a.to_name,
                "to_label": a.to_label,
                "to_kind": a.to_kind,
                "aspect_type": a.aspect_type,
                "symbol": a.symbol,
                "exact_angle": a.exact_angle,
                "orb_used": a.orb_used,
                "applying": a.applying,
            }
            for a in result_aspects
        ],
    }


@app.get("/reverse-geocode")
def reverse_geocode_endpoint(
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
):
    """
    Approximate place name for a lat/lon - the mirror of /geocode. Tries
    live reverse geocoding first, falls back to nearest-city-by-distance
    in the offline dataset. The offline result includes distance_km so the
    frontend can judge whether "near X" is still a fair thing to say for
    genuinely remote coordinates (open ocean, polar regions, etc.).
    """
    return reverse_geocode(lat, lon)


@app.get("/geocode")
def geocode(
    query: str = Query(..., min_length=2, description="Place name to search, e.g. 'Mumbai' or 'Pune'"),
    limit: int = Query(10, ge=1, le=25),
):
    """
    Location search for birth-chart lat/lon lookups. Tries live geocoding
    first (worldwide coverage); transparently falls back to a bundled
    offline city database if there's no internet or the live call fails.
    The response includes which source actually answered, so the frontend
    can show a small "offline results" indicator if it wants to.
    """
    return search_location(query, limit=limit)


class SavedChartIn(BaseModel):
    """Matches ChartsContext.tsx's existing addSavedChart() payload shape
    exactly, so the frontend rewrite only needs to change WHERE this data
    goes (this endpoint instead of AsyncStorage), not its shape."""
    name: str
    dateTimeIso: str
    lat: float
    lon: float
    locationName: str


@app.get("/charts")
def list_charts(user_id: str = Depends(get_current_user_id), db: Client = Depends(get_supabase_client)):
    """
    All of the logged-in user's saved charts, newest first. Row Level
    Security on the saved_charts table means this query physically cannot
    return another user's rows, even if this code had a bug - the
    database itself enforces the boundary, not just this endpoint's logic.
    """
    result = db.table("saved_charts").select("*").order("created_at", desc=True).execute()
    return result.data


@app.post("/charts")
def save_chart(chart: SavedChartIn, user_id: str = Depends(get_current_user_id), db: Client = Depends(get_supabase_client)):
    """Saves a new chart for the logged-in user."""
    result = db.table("saved_charts").insert({
        "user_id": user_id,
        "name": chart.name,
        "date_time_iso": chart.dateTimeIso,
        "lat": chart.lat,
        "lon": chart.lon,
        "location_name": chart.locationName,
    }).execute()
    return result.data[0]


@app.delete("/charts/{chart_id}")
def delete_chart(chart_id: str, user_id: str = Depends(get_current_user_id), db: Client = Depends(get_supabase_client)):
    """
    Deletes one saved chart. No need to manually check chart_id belongs to
    this user before deleting - the RLS delete policy already restricts
    this to rows where user_id matches the caller, so attempting to
    delete someone else's chart id simply deletes zero rows rather than
    needing a manual ownership check here.
    """
    db.table("saved_charts").delete().eq("id", chart_id).execute()
    return {"status": "deleted"}


@app.get("/health")
def health():
    return {"status": "ok"}
