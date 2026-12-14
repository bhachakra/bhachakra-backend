"""
Bhachakra - Krishnamurti Paddhati (KP).

Everything the KP screen shows, for one moment and place:

  cusps        the 12 Placidus cusps (KP's house system), sidereal with the
               KP ayanamsa, each with its sign lord, star lord, sub lord and
               sub-sub lord
  planets      the same lords for every planet, plus the house it occupies
               counted by cusp (not by sign)
  significators
               by planet - which houses each planet signifies, in KP's four
               levels; and by house - which planets signify each house
  ruling planets
               day lord, Lagna sign/star/sub lord and Moon sign/star/sub lord
               at the moment (KP's "RP"), used to judge and time a question

How the subs work: each nakshatra (13°20') is split into 9 subs, one for each
Vimshottari lord, in the dasha order starting from the nakshatra's own lord,
each sub as long as that lord's dasha years out of 120. A sub is split again
the same way into 9 sub-subs. (Over the whole zodiac this gives KP's familiar
table of 249 numbered sub divisions.)
"""
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Dict, List, Optional

import swisseph as swe

from engine import NAKSHATRAS, ZODIAC_SIGNS
from panchanga import _vedic_day

# KP ayanamsas available in Swiss Ephemeris
KP_AYANAMSAS = {
    "kp": swe.SIDM_KRISHNAMURTI,  # KP (Krishnamurti), the original
    "kp_new": getattr(swe, "SIDM_KRISHNAMURTI_VP291", swe.SIDM_KRISHNAMURTI),  # "KP New" (Krishnamurti-Senthilathiban)
}

# Vimshottari order and years - the basis of star and sub lords
DASHA_ORDER = ["ketu", "venus", "sun", "moon", "mars", "rahu", "jupiter", "saturn", "mercury"]
DASHA_YEARS = {"ketu": 7, "venus": 20, "sun": 6, "moon": 10, "mars": 7, "rahu": 18, "jupiter": 16, "saturn": 19, "mercury": 17}

# Lord of each sign, Aries..Pisces
SIGN_LORDS = ["mars", "venus", "mercury", "moon", "sun", "mercury", "venus", "mars", "jupiter", "saturn", "saturn", "jupiter"]

# Lord of each weekday, Sunday..Saturday
DAY_LORDS = ["sun", "moon", "mars", "mercury", "jupiter", "venus", "saturn"]

# The nine KP grahas, in the usual listing order
GRAHAS = ["sun", "moon", "mars", "mercury", "jupiter", "venus", "saturn", "rahu", "ketu"]
OUTER = {"uranus": swe.URANUS, "neptune": swe.NEPTUNE, "pluto": swe.PLUTO}
BODIES = {
    "sun": swe.SUN, "moon": swe.MOON, "mars": swe.MARS, "mercury": swe.MERCURY,
    "jupiter": swe.JUPITER, "venus": swe.VENUS, "saturn": swe.SATURN,
}

NAK_SPAN = 40.0 / 3.0  # 13°20'


def _divide(start: float, span: float, first_lord: str, lon: float):
    """Which of the 9 Vimshottari divisions of [start, start+span) holds lon,
    starting from first_lord. Returns (lord, division_start, division_span)."""
    i0 = DASHA_ORDER.index(first_lord)
    pos = start
    for k in range(9):
        lord = DASHA_ORDER[(i0 + k) % 9]
        length = span * DASHA_YEARS[lord] / 120.0
        if lon < pos + length or k == 8:
            return lord, pos, length
        pos += length
    raise AssertionError("unreachable")


@dataclass
class Lords:
    sign: str
    star: str
    sub: str
    subsub: str


def kp_lords(longitude: float) -> Lords:
    """Sign, star, sub and sub-sub lord of a sidereal longitude."""
    lon = longitude % 360.0
    sign_lord = SIGN_LORDS[int(lon // 30)]
    n = min(int(lon // NAK_SPAN), 26)
    star_lord = DASHA_ORDER[n % 9]
    sub_lord, sub_start, sub_span = _divide(n * NAK_SPAN, NAK_SPAN, star_lord, lon)
    subsub_lord, _, _ = _divide(sub_start, sub_span, sub_lord, lon)
    return Lords(sign_lord, star_lord, sub_lord, subsub_lord)


def _point(longitude: float) -> dict:
    lon = longitude % 360.0
    n = min(int(lon // NAK_SPAN), 26)
    lords = kp_lords(lon)
    return {
        "longitude": round(lon, 4),
        "sign": int(lon // 30) + 1,  # 1-12
        "sign_name": ZODIAC_SIGNS[int(lon // 30)],
        "sign_degree": round(lon % 30, 4),
        "nakshatra": NAKSHATRAS[n],
        "nakshatra_pada": int((lon % NAK_SPAN) // (NAK_SPAN / 4)) + 1,
        "sign_lord": lords.sign,
        "star_lord": lords.star,
        "sub_lord": lords.sub,
        "subsub_lord": lords.subsub,
    }


def house_of(longitude: float, cusps: List[float]) -> int:
    """House (1-12) a longitude falls in, counted by Placidus cusp: house h
    runs from cusp h up to cusp h+1."""
    lon = longitude % 360.0
    for h in range(12):
        start, end = cusps[h], cusps[(h + 1) % 12]
        if (lon - start) % 360.0 < (end - start) % 360.0:
            return h + 1
    return 12  # only reachable through rounding at a cusp


def _placidus_cusps(jd_ut: float, lat: float, lon: float) -> List[float]:
    # KP uses Placidus. Near the poles Placidus has no solution; Swiss
    # Ephemeris then falls back to Porphyry by itself.
    cusps, _ascmc = swe.houses_ex(jd_ut, lat, lon, b"P", swe.FLG_SIDEREAL)
    cusps = list(cusps)
    if len(cusps) == 13:  # older pyswisseph: 1-indexed, cusps[0] unused
        cusps = cusps[1:]
    return [c % 360.0 for c in cusps[:12]]


# Vedic (sign) aspects beyond the 7th, which every planet casts
SPECIAL_ASPECTS = {"mars": (4, 8), "jupiter": (5, 9), "saturn": (3, 10)}
NODE_AGENT_MODES = ("sign_lord", "full")


def _aspects_sign(planet: str, from_sign: int, to_sign: int) -> bool:
    """Does `planet` in from_sign aspect to_sign (whole-sign, Vedic drishti)?"""
    nth = (to_sign - from_sign) % 12 + 1
    return nth == 7 or nth in SPECIAL_ASPECTS.get(planet, ())


NODE_CONJ_MODES = ("sign", "orb")
NODE_ASPECT_MODES = ("vedic", "degree")
DEGREE_ASPECTS = (60, 90, 120, 180)  # sextile, square, trine, opposition


def node_agents(
    planet_sign: Dict[str, int], planet_sign_lord: Dict[str, str], planet_lon: Optional[Dict[str, float]] = None,
    conj: str = "sign", aspect: str = "vedic", orb: float = 5.0,
) -> Dict[str, List[dict]]:
    """Whom Rahu and Ketu act for (KP): the lord of the sign they sit in, the
    planets conjoined with them and the planets aspecting them.

    conj    sign: in the same sign · orb: within `orb` degrees (any sign)
    aspect  vedic: whole-sign Vedic aspects (7th; Mars 4/8, Jupiter 5/9,
            Saturn 3/10) · degree: 60°, 90°, 120° or 180° within `orb`"""
    if conj not in NODE_CONJ_MODES or aspect not in NODE_ASPECT_MODES:
        raise ValueError("conj must be sign|orb, aspect vedic|degree")
    if (conj == "orb" or aspect == "degree") and planet_lon is None:
        raise ValueError("degree-based options need the planets' longitudes")

    def gap(a: str, b: str) -> float:  # angular distance 0-180
        d = abs(planet_lon[a] - planet_lon[b]) % 360.0
        return 360.0 - d if d > 180.0 else d

    out: Dict[str, List[dict]] = {}
    others = [g for g in GRAHAS if g not in ("rahu", "ketu")]
    for node in ("rahu", "ketu"):
        sign = planet_sign[node]
        agents = [{"planet": planet_sign_lord[node], "why": "sign lord"}]
        for g in others:
            conjoined = planet_sign[g] == sign if conj == "sign" else gap(g, node) <= orb
            if conjoined:
                agents.append({"planet": g, "why": "conjoined"})
                continue
            if aspect == "vedic":
                aspecting = planet_sign[g] != sign and _aspects_sign(g, planet_sign[g], sign)
            else:
                aspecting = any(abs(gap(g, node) - a) <= orb for a in DEGREE_ASPECTS)
            if aspecting:
                agents.append({"planet": g, "why": "aspect"})
        # one entry per planet (the sign lord can also be conjoined / aspecting)
        seen: Dict[str, dict] = {}
        for a in agents:
            if a["planet"] in seen:
                if a["why"] not in seen[a["planet"]]["why"]:
                    seen[a["planet"]]["why"] += ", " + a["why"]
            else:
                seen[a["planet"]] = dict(a)
        out[node] = list(seen.values())
    return out


def _significations(
    planet_houses: Dict[str, int], planet_star: Dict[str, str], planet_sign_lord: Dict[str, str], cusps_signs: List[int],
    agents: Optional[Dict[str, List[dict]]] = None,
):
    """KP significators.

    Ownership: a planet owns the houses whose CUSP falls in one of its signs.
    Rahu and Ketu own no sign; as KP has it, they act for the lord of the sign
    they sit in, so they take on that planet's ownership.

    By planet, four levels (strongest first):
      A  houses occupied by the planet's star lord
      B  the house the planet occupies
      C  houses owned by the planet's star lord
      D  houses the planet owns
    By house, the matching four levels:
      1  planets in the star of the occupants of the house
      2  the occupants
      3  planets in the star of the owner of the house
      4  the owner

    agents (Settings → KP → Rahu / Ketu: Full): Rahu and Ketu also act for
    the planets they are conjoined with or aspected by, and for their sign
    lord's occupation too. A node then occupies its own house AND the houses
    its agents occupy, and owns what its agents own - so a planet in a node's
    star picks those houses up as well (levels A and C). By house, the four
    levels are then read the same way from every planet's A-D.
    """
    owns: Dict[str, List[int]] = {g: [] for g in GRAHAS}
    owner_of_house: Dict[int, str] = {}
    for h, sign in enumerate(cusps_signs, start=1):
        lord = SIGN_LORDS[sign - 1]
        owner_of_house[h] = lord
        owns[lord].append(h)
    for node in ("rahu", "ketu"):
        owns[node] = list(owns[planet_sign_lord[node]])

    # the houses each planet occupies: its own - and for a node acting as
    # an agent, its agents' as well
    occupies: Dict[str, List[int]] = {g: [planet_houses[g]] for g in GRAHAS}
    if agents:
        for node in ("rahu", "ketu"):
            ag = [a["planet"] for a in agents[node]]
            occupies[node] = sorted(set([planet_houses[node]] + [planet_houses[x] for x in ag]))
            owns[node] = sorted(set(h for x in ag for h in owns[x]))

    by_planet = {}
    for g in GRAHAS:
        star = planet_star[g]
        a = sorted(set(occupies[star]))
        b = sorted(set(occupies[g]))
        c = sorted(set(owns[star]))
        d = sorted(set(owns[g]))
        every = sorted(set(a + b + c + d))
        by_planet[g] = {"A": a, "B": b, "C": c, "D": d, "all": every}

    if agents:
        # read each house's four levels back from the planets' A-D
        by_house = {}
        for h in range(1, 13):
            by_house[h] = {
                "L1": [g for g in GRAHAS if h in by_planet[g]["A"]],
                "L2": [g for g in GRAHAS if h in by_planet[g]["B"]],
                "L3": [g for g in GRAHAS if h in by_planet[g]["C"]],
                "L4": [g for g in GRAHAS if h in by_planet[g]["D"]],
                "owner": owner_of_house[h],
            }
        return by_planet, by_house

    occupants = {h: [g for g in GRAHAS if planet_houses[g] == h] for h in range(1, 13)}
    in_star_of = lambda lords: [g for g in GRAHAS if planet_star[g] in lords]  # noqa: E731
    by_house = {}
    for h in range(1, 13):
        occ = occupants[h]
        owner = owner_of_house[h]
        by_house[h] = {
            "L1": in_star_of(occ),
            "L2": occ,
            "L3": in_star_of([owner]),
            "L4": [owner],
            "owner": owner,
        }
    return by_planet, by_house


def ruling_planets(jd_ut: float, lat: float, lon: float, asc_lon: float, moon_lon: float, node_sign_lords: Dict[str, str]) -> dict:
    """KP Ruling Planets for the moment. The day runs sunrise to sunrise at the
    place (falls back to the civil weekday where the Sun doesn't rise or set)."""
    day = _vedic_day(jd_ut, lat, lon)
    if day:
        weekday = int(day[0] + lon / 360.0 + 1.5) % 7
        basis = "sunrise"
    else:
        weekday = int(jd_ut + 1.5) % 7
        basis = "civil"
    asc = kp_lords(asc_lon)
    moon = kp_lords(moon_lon)
    rp = {
        "day_lord": DAY_LORDS[weekday],
        "day_basis": basis,
        "lagna_sign_lord": asc.sign,
        "lagna_star_lord": asc.star,
        "lagna_sub_lord": asc.sub,
        "moon_sign_lord": moon.sign,
        "moon_star_lord": moon.star,
        "moon_sub_lord": moon.sub,
    }
    # Strongest first, as KP usually ranks them; each planet listed once
    order = [asc.star, asc.sign, moon.star, moon.sign, DAY_LORDS[weekday], asc.sub, moon.sub]
    seen: List[str] = []
    for p in order:
        if p not in seen:
            seen.append(p)
    rp["ranked"] = seen
    # Rahu / Ketu stand in for the lord of the sign they occupy - so they
    # count as ruling planets when that lord is one
    rp["nodes"] = [n for n in ("rahu", "ketu") if node_sign_lords[n] in seen]
    return rp


# ---- KP horary numbers (1-249) ---------------------------------------------
#
# The 249 numbers are the KP subs in zodiac order from 0° Aries. A sub that
# crosses a sign boundary is split in two there (each part belongs to a
# different sign lord), which turns the 243 subs (27 stars x 9) into 249.
# Worked exactly (fractions), so boundaries such as 30° don't drift.

def _horary_table() -> List[dict]:
    nak = Fraction(40, 3)
    bounds = {Fraction(30 * k) for k in range(12)}
    for n in range(27):
        pos = nak * n
        i0 = n % 9  # the star's lord starts its own subs
        for k in range(9):
            bounds.add(pos)
            pos += nak * DASHA_YEARS[DASHA_ORDER[(i0 + k) % 9]] / 120
    edges = sorted(b for b in bounds if b < 360) + [Fraction(360)]
    table = []
    for i in range(len(edges) - 1):
        start, end = edges[i], edges[i + 1]
        lords = kp_lords(float(start + (end - start) / 2))
        table.append({
            "number": i + 1,
            "start": float(start),
            "end": float(end),
            "sign": int(start // 30) + 1,
            "sign_lord": lords.sign,
            "star_lord": lords.star,
            "sub_lord": lords.sub,
        })
    return table


HORARY_TABLE = _horary_table()
assert len(HORARY_TABLE) == 249, len(HORARY_TABLE)
HORARY_METHODS = ("rising", "rotate")


def horary_number(given: int) -> int:
    """Any whole number -> 1..249: the remainder after dividing by 249, with a
    remainder of 0 counting as 249."""
    r = given % 249
    return 249 if r == 0 else r


def _asc(jd_ut: float, lat: float, lon: float) -> float:
    _cusps, ascmc = swe.houses_ex(jd_ut, lat, lon, b"P", swe.FLG_SIDEREAL)
    return ascmc[0] % 360.0


def _rising_time(jd_ut: float, lat: float, lon: float, target: float) -> Optional[float]:
    """The moment nearest jd_ut (within half a day either side) when the
    sidereal longitude `target` is rising at the place."""
    def gap(jd):  # how far the Ascendant is past the target, -180..180
        return (_asc(jd, lat, lon) - target + 540.0) % 360.0 - 180.0

    step = 5.0 / 1440.0  # 5 minutes - the Ascendant moves well under 30° in that
    best = None
    jd, g = jd_ut - 0.5, gap(jd_ut - 0.5)
    while jd < jd_ut + 0.5:
        jd2 = jd + step
        g2 = gap(jd2)
        # crosses the target going forward (not the jump from +180 to -180)
        if g <= 0 < g2 and g2 - g < 90:
            lo, hi = jd, jd2
            for _ in range(40):
                mid = (lo + hi) / 2
                if gap(mid) <= 0:
                    lo = mid
                else:
                    hi = mid
            t = (lo + hi) / 2
            if best is None or abs(t - jd_ut) < abs(best - jd_ut):
                best = t
        jd, g = jd2, g2
    return best


def get_kp(
    jd_ut: float, lat: float, lon: float, ayanamsa: str = "kp", nodes: str = "mean",
    horary: Optional[int] = None, horary_method: str = "rising", node_agent_mode: str = "sign_lord",
    node_conj: str = "sign", node_aspect: str = "vedic", node_orb: float = 5.0,
) -> dict:
    """The whole KP picture for one moment and place.

    horary: a KP horary number (any whole number; see horary_number). The
    1st cusp then starts where that number's sub starts, and cusps 2-12 come
    from horary_method:
      rising  the Placidus cusps of the moment nearest the question when that
              degree rises at the place (Krishnamurti's way, the usual one)
      rotate  the question moment's own cusps, turned so the 1st cusp sits on
              that degree (every house keeps its size)
    The planets and the Ruling Planets stay those of the real moment.

    node_agent_mode: "sign_lord" - Rahu/Ketu act only for their sign lord
    (its ownership); "full" - also for conjoined and aspecting planets (see
    _significations)."""
    if node_agent_mode not in NODE_AGENT_MODES:
        raise ValueError(f"Unknown node agent mode '{node_agent_mode}'. Choose one of: {list(NODE_AGENT_MODES)}")
    if ayanamsa not in KP_AYANAMSAS:
        raise ValueError(f"Unknown KP ayanamsa '{ayanamsa}'. Choose one of: {list(KP_AYANAMSAS)}")
    swe.set_sid_mode(KP_AYANAMSAS[ayanamsa], 0, 0)
    ayan_value = swe.get_ayanamsa_ut(jd_ut)

    moment_cusps = _placidus_cusps(jd_ut, lat, lon)
    cusp_lons = moment_cusps
    horary_info = None
    if horary is not None:
        if horary_method not in HORARY_METHODS:
            raise ValueError(f"Unknown horary method '{horary_method}'. Choose one of: {list(HORARY_METHODS)}")
        n = horary_number(horary)
        row = HORARY_TABLE[n - 1]
        # a hair (0.004") past the sub's start: the start itself, in floating
        # point, can land a few billionths inside the sub before it
        target = row["start"] + 1e-6
        rises_jd = None
        if horary_method == "rising":
            rises_jd = _rising_time(jd_ut, lat, lon, target)
            if rises_jd is not None:
                cusp_lons = _placidus_cusps(rises_jd, lat, lon)
                cusp_lons[0] = target  # exact, not the search's last digits
        if horary_method == "rotate" or rises_jd is None:
            # also the fallback where the degree never rises (near the poles)
            turn = target - moment_cusps[0]
            cusp_lons = [(c + turn) % 360.0 for c in moment_cusps]
        horary_info = {
            "given": horary,
            "number": n,
            "method": horary_method if (horary_method == "rotate" or rises_jd is not None) else "rotate",
            "start_longitude": round(target, 6),
            "sign": row["sign"],
            "sign_lord": row["sign_lord"],
            "star_lord": row["star_lord"],
            "sub_lord": row["sub_lord"],
            # rising: when that degree rises (UTC, ISO); the houses are of this moment
            "rises_at": swe_jd_to_iso(rises_jd) if rises_jd is not None else None,
        }
    flags = swe.FLG_SWIEPH | swe.FLG_SPEED | swe.FLG_SIDEREAL

    raw = {}
    for key, body in {**BODIES, **OUTER}.items():
        pos, _ = swe.calc_ut(jd_ut, body, flags)
        raw[key] = (pos[0] % 360.0, pos[3])
    node_body = swe.MEAN_NODE if nodes == "mean" else swe.TRUE_NODE
    npos, _ = swe.calc_ut(jd_ut, node_body, flags)
    raw["rahu"] = (npos[0] % 360.0, npos[3])
    raw["ketu"] = ((npos[0] + 180.0) % 360.0, npos[3])

    planets = []
    for key in GRAHAS + list(OUTER):
        lon_p, speed = raw[key]
        p = _point(lon_p)
        p.update({
            "key": key,
            "speed": round(speed, 4),
            # Rahu/Ketu always move backwards - not shown as "retrograde"
            "retrograde": speed < 0 and key not in ("rahu", "ketu"),
            "house": house_of(lon_p, cusp_lons),
            "outer": key in OUTER,  # Uranus/Neptune/Pluto: shown, but not used in significators or RP
        })
        planets.append(p)

    cusps = []
    for h, c in enumerate(cusp_lons, start=1):
        cp = _point(c)
        cp["house"] = h
        cusps.append(cp)

    by_key = {p["key"]: p for p in planets}
    agents = node_agents(
        planet_sign={g: by_key[g]["sign"] for g in GRAHAS},
        planet_sign_lord={g: by_key[g]["sign_lord"] for g in GRAHAS},
        planet_lon={g: by_key[g]["longitude"] for g in GRAHAS},
        conj=node_conj, aspect=node_aspect, orb=node_orb,
    )
    by_planet, by_house = _significations(
        planet_houses={g: by_key[g]["house"] for g in GRAHAS},
        planet_star={g: by_key[g]["star_lord"] for g in GRAHAS},
        planet_sign_lord={g: by_key[g]["sign_lord"] for g in GRAHAS},
        cusps_signs=[c["sign"] for c in cusps],
        agents=agents if node_agent_mode == "full" else None,
    )
    # Ruling Planets: always the real moment's Lagna, even in a horary chart
    rp = ruling_planets(
        jd_ut, lat, lon, moment_cusps[0], by_key["moon"]["longitude"],
        {n: by_key[n]["sign_lord"] for n in ("rahu", "ketu")},
    )

    return {
        "ayanamsa": ayanamsa,
        "ayanamsa_value": round(ayan_value, 6),
        "nodes": nodes,
        "house_system": "placidus",
        "ascendant": cusps[0],
        "cusps": cusps,
        "planets": planets,
        "significators": {"by_planet": by_planet, "by_house": {str(h): v for h, v in by_house.items()}},
        "ruling_planets": rp,
        "horary": horary_info,
        # whom Rahu / Ketu act for; used in the significators only in "full"
        "node_agents": {"mode": node_agent_mode, "conj": node_conj, "aspect": node_aspect, "orb": node_orb, **agents},
    }


def swe_jd_to_iso(jd_ut: float) -> str:
    y, m, d, h = swe.revjul(jd_ut, swe.GREG_CAL)
    secs = int(round(h * 3600))
    if secs >= 86400:  # rounding up past midnight: let the calendar roll over
        y, m, d, _ = swe.revjul(jd_ut + 0.5 / 86400, swe.GREG_CAL)
        secs = 0
    return f"{y:04d}-{m:02d}-{d:02d}T{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}Z"


# ---- KP timing: transits through ruling-planet zones -------------------------

TRANSIT_BODIES = {"sun": swe.SUN, "moon": swe.MOON}
# how far each body moves between checks (well under a sub, so none is missed)
TRANSIT_STEP_DAYS = {"sun": 0.25, "moon": 0.01}


def transit_windows(
    jd_start: float, jd_end: float, body: str, lords: List[str], ayanamsa: str = "kp", match: str = "sign_star_sub",
) -> List[dict]:
    """The stretches between jd_start and jd_end when `body` (sun or moon)
    sits where all of its sign, star and sub lords are in `lords` (KP timing:
    the Sun gives the month, the Moon the day). match="star_sub" ignores the
    sign lord. Boundaries are found to about a minute."""
    if body not in TRANSIT_BODIES:
        raise ValueError(f"Unknown body '{body}'. Choose one of: {list(TRANSIT_BODIES)}")
    if ayanamsa not in KP_AYANAMSAS:
        raise ValueError(f"Unknown KP ayanamsa '{ayanamsa}'. Choose one of: {list(KP_AYANAMSAS)}")
    if match not in ("sign_star_sub", "star_sub"):
        raise ValueError("match must be 'sign_star_sub' or 'star_sub'")
    swe.set_sid_mode(KP_AYANAMSAS[ayanamsa], 0, 0)
    flags = swe.FLG_SWIEPH | swe.FLG_SIDEREAL
    want = set(lords)

    def lords_at(jd):
        lon = swe.calc_ut(jd, TRANSIT_BODIES[body], flags)[0][0]
        return kp_lords(lon)

    def ok(jd):
        L = lords_at(jd)
        need = [L.star, L.sub] + ([L.sign] if match == "sign_star_sub" else [])
        return all(x in want for x in need)

    def edge(a, b, inside_at_a):  # where ok() flips, between a and b
        for _ in range(30):
            m = (a + b) / 2
            if ok(m) == inside_at_a:
                a = m
            else:
                b = m
        return (a + b) / 2

    out: List[dict] = []
    step = TRANSIT_STEP_DAYS[body]
    jd, inside = jd_start, ok(jd_start)
    began = jd_start if inside else None
    while jd < jd_end:
        nxt = min(jd + step, jd_end)
        now_in = ok(nxt)
        if now_in != inside:
            t = edge(jd, nxt, inside)
            if now_in:
                began = t
            else:
                out.append((began, t))
                began = None
            inside = now_in
        jd = nxt
    if inside and began is not None:
        out.append((began, jd_end))

    result = []
    for a, b in out:
        L = lords_at((a + b) / 2)
        result.append({
            "start": swe_jd_to_iso(a), "end": swe_jd_to_iso(b),
            "sign_lord": L.sign, "star_lord": L.star, "sub_lord": L.sub,
        })
    return result


# ---- KP birth-time rectification with the Ruling Planets ---------------------

def rectify_windows(
    jd_birth: float, lat: float, lon: float, minutes: float, lords: List[str],
    ayanamsa: str = "kp", match: str = "sign_star_sub",
) -> List[dict]:
    """Within `minutes` either side of jd_birth, the stretches when the
    Lagna's sign, star and sub lords are all among `lords` (the Ruling
    Planets at the moment of judgment). match="star_sub" ignores the sign
    lord. Each stretch also says whether the Moon's sign and star lords are
    among them (a cross-check). Boundaries are found to about a second."""
    if ayanamsa not in KP_AYANAMSAS:
        raise ValueError(f"Unknown KP ayanamsa '{ayanamsa}'. Choose one of: {list(KP_AYANAMSAS)}")
    if match not in ("sign_star_sub", "star_sub"):
        raise ValueError("match must be 'sign_star_sub' or 'star_sub'")
    swe.set_sid_mode(KP_AYANAMSAS[ayanamsa], 0, 0)
    want = set(lords)

    def lagna(jd):
        return _asc(jd, lat, lon)

    def ok(jd):
        L = kp_lords(lagna(jd))
        need = [L.star, L.sub] + ([L.sign] if match == "sign_star_sub" else [])
        return all(x in want for x in need)

    def edge(a, b, inside_at_a):
        for _ in range(25):
            m = (a + b) / 2
            if ok(m) == inside_at_a:
                a = m
            else:
                b = m
        return (a + b) / 2

    jd0, jd1 = jd_birth - minutes / 1440.0, jd_birth + minutes / 1440.0
    step = 20.0 / 86400.0  # 20 seconds - the Lagna moves about 5 arc-minutes
    spans = []
    jd, inside = jd0, ok(jd0)
    began = jd0 if inside else None
    while jd < jd1:
        nxt = min(jd + step, jd1)
        now_in = ok(nxt)
        if now_in != inside:
            t = edge(jd, nxt, inside)
            if now_in:
                began = t
            else:
                spans.append((began, t))
                began = None
            inside = now_in
        jd = nxt
    if inside and began is not None:
        spans.append((began, jd1))

    flags = swe.FLG_SWIEPH | swe.FLG_SIDEREAL
    out = []
    for a, b in spans:
        mid = (a + b) / 2
        L = kp_lords(lagna(mid))
        moon = kp_lords(swe.calc_ut(mid, swe.MOON, flags)[0][0])
        out.append({
            "start": swe_jd_to_iso(a), "end": swe_jd_to_iso(b),
            "lagna_from": round(lagna(a), 4), "lagna_to": round(lagna(b), 4),
            "sign_lord": L.sign, "star_lord": L.star, "sub_lord": L.sub,
            "moon_sign_lord": moon.sign, "moon_star_lord": moon.star,
            "moon_ok": moon.sign in want and moon.star in want,
            "minutes_from_given": round((mid - jd_birth) * 1440.0, 1),
        })
    return out


def asc_curve(jd_birth: float, lat: float, lon: float, minutes: float, ayanamsa: str = "kp", step_seconds: float = 10.0) -> dict:
    """The sidereal Lagna every `step_seconds` from `minutes` before jd_birth
    to `minutes` after (step-by-step BTR: the app turns a chosen Lagna
    degree back into a time from this). Longitudes are unwrapped - they keep
    counting past 360 - so the curve only ever rises."""
    if ayanamsa not in KP_AYANAMSAS:
        raise ValueError(f"Unknown KP ayanamsa '{ayanamsa}'. Choose one of: {list(KP_AYANAMSAS)}")
    swe.set_sid_mode(KP_AYANAMSAS[ayanamsa], 0, 0)
    n = int(round(2 * minutes * 60 / step_seconds))
    start = jd_birth - minutes / 1440.0
    out, prev = [], None
    for i in range(n + 1):
        a = _asc(start + i * step_seconds / 86400.0, lat, lon)
        if prev is not None:
            while a < prev - 180.0:
                a += 360.0
        out.append(round(a, 6))
        prev = a
    return {
        "start": swe_jd_to_iso(start), "step_seconds": step_seconds,
        "given_index": n // 2, "asc": out,
    }
