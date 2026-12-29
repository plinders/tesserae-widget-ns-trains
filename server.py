"""ns_trains: next NS trains between two stations or all departures from one,
plus disruptions.

Three calls to the NS Reisinformatie API per refresh for a route: trips, and the
disruptions at each end of it. A station board needs two. Trains and disruptions fail independently, so
the panel can still warn about a disruption when the planner is down, and never
claims "no disruptions" when it could not ask.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

API = "https://gateway.apiportal.ns.nl/reisinformatie-api/api"
USER_AGENT = "tesserae/0.1 (+ns_trains)"
HTTP_TIMEOUT_S = 10
# Short enough that the panel's refresh button gets current data.
FRESH_S = 60
# How long the last good answer may stand in for a failed call.
STALE_MAX_S = 45 * 60
# Station names hardly ever change.
NAMES_KEEP_S = 30 * 24 * 3600
NAMES_RETRY_S = 10 * 60
TZ = ZoneInfo("Europe/Amsterdam")
STATION_CODE = re.compile(r"^[A-Z]{1,7}$")
PHASE_PASSED = "4"


class NSError(Exception):
    """A failure whose message is written for the person reading the panel."""


def _now() -> datetime:
    return datetime.now(TZ)


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=TZ)
    return parsed.astimezone(TZ)


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(low, min(high, number))


# ---- NS API ---------------------------------------------------------------


def _request(path: str, params: dict[str, str], key: str, language: str) -> Any:
    url = f"{API}/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "Ocp-Apim-Subscription-Key": key,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "Accept-Language": language,
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        if err.code in (401, 403):
            raise NSError("NS refused the API key. Check it in this widget's settings.") from err
        if err.code == 429:
            raise NSError("NS request limit reached. Try again later.") from err
        if err.code in (400, 404):
            raise NSError("NS does not know this station or route.") from err
        raise NSError("NS travel information is not working right now.") from err
    except (OSError, ValueError) as err:
        raise NSError("Could not reach NS travel information.") from err


def _cached(cache: Path, fresh: bool, load: Any) -> tuple[Any, float]:
    """Return ``(payload, age in seconds)``.

    Falls back to the last good answer when the call fails, for as long as
    STALE_MAX_S. After that the failure is the more honest thing to show.
    """
    saved, age = None, float("inf")
    with contextlib.suppress(OSError, ValueError):
        age = max(0.0, time.time() - cache.stat().st_mtime)
        saved = json.loads(cache.read_text(encoding="utf-8"))
    if saved is not None and not fresh and age < FRESH_S:
        return saved, age
    try:
        payload = load()
    except NSError:
        if saved is not None and age < STALE_MAX_S:
            return saved, age
        raise
    with contextlib.suppress(OSError):
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(payload), encoding="utf-8")
    return payload, 0.0


def _station_names(cache: Path, load: Any) -> dict[str, str]:
    """Station names by code, from NS's station list.

    A station board answer does not name its own station. Without the list the
    code has to do, so a failure here is not worth an error.
    """
    names: dict[str, str] = {}
    with contextlib.suppress(OSError, ValueError):
        saved = json.loads(cache.read_text(encoding="utf-8"))
        names = saved if isinstance(saved, dict) else {}
        if time.time() - cache.stat().st_mtime < NAMES_KEEP_S:
            return names
    written = time.time()
    try:
        payload = load()
        items = payload.get("payload") if isinstance(payload, dict) else None
        for item in items if isinstance(items, list) else []:
            name = (item.get("namen") or {}).get("lang") if isinstance(item, dict) else None
            if name and item.get("code"):
                names[str(item["code"]).upper()] = str(name)
    except NSError:
        # Keep what there is and ask again soon, but not at every refresh.
        written += NAMES_RETRY_S - NAMES_KEEP_S
    with contextlib.suppress(OSError):
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(names), encoding="utf-8")
        os.utime(cache, (written, written))
    return names


# ---- Trips ----------------------------------------------------------------


def _trip_list(payload: Any) -> list[dict[str, Any]]:
    trips = payload.get("trips") if isinstance(payload, dict) else None
    return [trip for trip in trips or [] if isinstance(trip, dict)]


def _train(trip: dict[str, Any]) -> dict[str, Any] | None:
    legs = [leg for leg in trip.get("legs") or [] if isinstance(leg, dict)]
    rides = [leg for leg in legs if leg.get("travelType", "PUBLIC_TRANSIT") == "PUBLIC_TRANSIT"]
    if not rides:
        return None
    first, last = rides[0], rides[-1]
    origin, destination = first.get("origin") or {}, last.get("destination") or {}
    planned = _parse_time(origin.get("plannedDateTime"))
    if planned is None:
        return None
    actual = _parse_time(origin.get("actualDateTime")) or planned
    arrival = _parse_time(destination.get("actualDateTime") or destination.get("plannedDateTime"))
    planned_track = str(origin.get("plannedTrack") or "")
    track = str(origin.get("actualTrack") or planned_track)
    product = first.get("product") or {}
    status = str(trip.get("status") or "")
    return {
        "time": planned.strftime("%H:%M"),
        "departs": actual.isoformat(),
        "delay": max(0, int((actual - planned).total_seconds() // 60)),
        "arrives": arrival.strftime("%H:%M") if arrival else "",
        "track": track,
        "track_changed": bool(planned_track and track != planned_track),
        "category": str(product.get("longCategoryName") or product.get("displayName") or ""),
        "number": str(product.get("number") or ""),
        "changes": len(rides) - 1,
        "cancelled": status == "CANCELLED" or any(leg.get("cancelled") for leg in rides),
        "missed": status == "CHANGE_NOT_POSSIBLE",
        "bus": any(
            leg.get("alternativeTransport") or (leg.get("product") or {}).get("type") == "BUS"
            for leg in rides
        ),
    }


def _trains(payload: Any, earliest: datetime) -> list[dict[str, Any]]:
    """Trains still to catch, one row per departure, in departure order."""
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for trip in _trip_list(payload):
        train = _train(trip)
        if train is None or datetime.fromisoformat(train["departs"]) < earliest:
            continue
        # The planner lists the same train again for each onward option.
        key = (train["time"], train["number"])
        if key not in best or train["changes"] < best[key]["changes"]:
            best[key] = train
    return sorted(best.values(), key=lambda t: (t["departs"], t["changes"]))


def _direct_route(payload: Any) -> set[str]:
    """UIC codes of every station on the direct trains, passed ones included.

    Trip stops carry no station code, only a UIC code, and an Intercity skips
    the small stations a disruption may name, hence the union over all trains.
    """
    codes: set[str] = set()
    for trip in _trip_list(payload):
        legs = trip.get("legs") or []
        if len(legs) != 1:
            continue
        for stop in legs[0].get("stops") or []:
            if stop.get("uicCode"):
                codes.add(str(stop["uicCode"]))
    return codes


# ---- Station board --------------------------------------------------------


def _departure(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    planned = _parse_time(item.get("plannedDateTime"))
    if planned is None:
        return None
    actual = _parse_time(item.get("actualDateTime")) or planned
    planned_track = str(item.get("plannedTrack") or "")
    track = str(item.get("actualTrack") or planned_track)
    product = item.get("product") or {}
    messages = [str(m.get("text") or "") for m in item.get("messages") or []]
    return {
        "time": planned.strftime("%H:%M"),
        "departs": actual.isoformat(),
        "delay": max(0, int((actual - planned).total_seconds() // 60)),
        "direction": str(item.get("direction") or ""),
        "via": [str(s.get("mediumName") or "") for s in item.get("routeStations") or []],
        "message": next((m for m in messages if m), ""),
        "track": track,
        "track_changed": bool(planned_track and track != planned_track),
        "category": str(product.get("longCategoryName") or ""),
        "number": str(product.get("number") or ""),
        "changes": 0,
        "cancelled": bool(item.get("cancelled")),
        "missed": False,
        "bus": product.get("type") == "BUS",
    }


def _departures(payload: Any, earliest: datetime) -> list[dict[str, Any]]:
    inner = payload.get("payload") if isinstance(payload, dict) else None
    items = inner.get("departures") if isinstance(inner, dict) else None
    trains = [train for train in map(_departure, items or []) if train]
    return sorted(
        (t for t in trains if datetime.fromisoformat(t["departs"]) >= earliest),
        key=lambda t: t["departs"],
    )


# ---- Disruptions ----------------------------------------------------------


def _affected(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Stations actually affected.

    A section names the whole line; its consequence, when present, names the
    stretch where trains are missing.
    """
    stations: list[dict[str, Any]] = []
    for part in item.get("publicationSections") or []:
        consequence = (part.get("consequence") or {}).get("section") or {}
        section = part.get("section") or {}
        stations += consequence.get("stations") or section.get("stations") or []
    return stations


def _on_route(item: dict[str, Any], ends: set[str], route: set[str]) -> bool:
    affected, hits = set(), set()
    for station in _affected(item):
        uic, code = str(station.get("uicCode") or ""), str(station.get("stationCode") or "")
        affected.add(uic or code)
        if code in ends or uic in route:
            hits.add(uic or code)
    # Sharing one station with a longer stretch means another line that
    # happens to start here. A problem at a single station on the route counts.
    # On a station board there is no route: anything that reaches the station counts.
    return len(hits) >= 2 or (len(hits) == 1 and (len(affected) == 1 or len(ends) == 1))


def _is_local(item: dict[str, Any], ends: set[str]) -> bool:
    """Whether the disrupted line itself runs through either end of the route.

    NS lists everything that touches a through train under a station, however
    far away. The affected stretch is too strict a test, since trouble near
    Groningen on the line from Utrecht leaves out Utrecht, so this looks at
    the whole line.
    """
    line = {
        str(station.get("stationCode") or "")
        for part in item.get("publicationSections") or []
        for station in (part.get("section") or {}).get("stations") or []
    }
    # Without stations there is no telling, and a needless line on the panel
    # beats a missing one.
    return not line or bool(line & ends)


def _timespan(item: dict[str, Any], now: datetime) -> tuple[dict[str, Any], bool]:
    """The timespan that matters now, and whether it is happening."""
    spans = [s for s in item.get("timespans") or [] if isinstance(s, dict)]
    whole = {"start": item.get("start"), "end": item.get("end")}
    if item.get("type") != "MAINTENANCE":
        # Disruptions often outlive their estimate, so the end time is no
        # reason to call one finished: NS's own flag decides.
        return (spans[-1] if spans else whole), bool(item.get("isActive"))
    if not spans:
        return whole, bool(item.get("isActive"))
    upcoming = []
    for span in spans:
        start, end = _parse_time(span.get("start")), _parse_time(span.get("end"))
        if end is not None and end <= now:
            continue
        if start is None or start <= now:
            return span, True
        upcoming.append((start, span))
    if upcoming:
        return min(upcoming, key=lambda pair: pair[0])[1], False
    return {}, False


def _alert(
    item: dict[str, Any], ends: set[str], route: set[str], now: datetime, planned_days: int
) -> dict[str, Any] | None:
    kind = str(item.get("type") or "").upper()
    title = str(item.get("title") or "").strip().rstrip(".")
    if kind == "CALAMITY":
        if not item.get("isActive"):
            return None
        return {
            "id": str(item.get("id") or title),
            "kind": "calamity",
            "scope": "route",
            "active": True,
            "title": title,
            "text": str(item.get("description") or "").strip(),
            "start": None,
            "end": None,
            "impact": 5,
        }
    if kind not in ("DISRUPTION", "MAINTENANCE"):
        return None

    span, active = _timespan(item, now)
    start = _parse_time(span.get("start"))
    if not active:
        horizon = now + timedelta(days=planned_days)
        if kind != "MAINTENANCE" or start is None or not now < start <= horizon:
            return None
    end = _parse_time((item.get("expectedDuration") or {}).get("endTime") or span.get("end"))
    if end is not None and end <= now:
        end = None
    # "Disruption passed": worth a line while trains recover, not a banner.
    passed = str((item.get("phase") or {}).get("id") or "") == PHASE_PASSED
    on_route = _on_route(item, ends, route)
    return {
        "id": str(item.get("id") or title),
        "kind": kind.lower(),
        "scope": "route" if on_route else "nearby",
        "active": active and not passed,
        "title": title,
        "text": str((span.get("situation") or {}).get("label") or "").strip(),
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
        "impact": _int((item.get("impact") or {}).get("value"), 0, 0, 5),
    }


def _alerts(
    at_from: Any, at_to: Any, ends: set[str], route: set[str], now: datetime, planned_days: int
) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for items, route_only in ((at_from, False), (at_to, True)):
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            alert = _alert(item, ends, route, now, planned_days)
            # Trouble beyond the destination is not "around" the start.
            if alert is None or (route_only and alert["scope"] != "route"):
                continue
            if alert["scope"] == "nearby" and not _is_local(item, ends):
                continue
            found.setdefault(alert["id"], alert)
    return sorted(
        found.values(),
        key=lambda a: (
            a["kind"] != "calamity",
            a["scope"] != "route",
            not a["active"],
            -a["impact"],
            a["start"] or "",
        ),
    )


# ---- Entry point ----------------------------------------------------------


def _samples() -> Any:
    path = Path(__file__).resolve().parent / "samples.py"
    spec = importlib.util.spec_from_file_location("_tesserae_plugins.ns_trains.samples", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _station_name(payload: Any, end: str) -> str:
    """The name of a station as the trips give it, or nothing."""
    for trip in _trip_list(payload):
        legs = trip.get("legs") or []
        if legs:
            station = legs[0 if end == "origin" else -1].get(end) or {}
            if station.get("name"):
                return str(station["name"])
    return ""


def fetch(
    options: dict[str, Any], settings: dict[str, Any], *, ctx: dict[str, Any]
) -> dict[str, Any]:
    source = str(options.get("source") or "live")
    from_code = str(options.get("from_station") or "UT").strip().upper()
    to_code = str(options.get("to_station") or "ASD").strip().upper()
    for code in (from_code, to_code):
        if not STATION_CODE.match(code):
            return {
                "error": f"'{code}' is not an NS station code. "
                "Utrecht Centraal is UT, Amsterdam Centraal is ASD."
            }
    board = options.get("mode") == "departures"
    if from_code == to_code and not board:
        return {"error": "Pick two different stations."}
    language = "nl" if options.get("language") == "nl" else "en"
    walk = _int(options.get("walk_minutes"), 0, 0, 180)
    planned_days = _int(options.get("planned_days"), 3, 0, 60)
    now = _now()

    trips: Any = {}
    at_from: Any = []
    at_to: Any = []
    trains_error = ""
    alerts_ok = True
    age = 0.0
    names: dict[str, str] = {}

    if source.startswith("sample_"):
        from_code, to_code = "UT", "ASD"
        trips, at_from, at_to = _samples().payloads(source.removeprefix("sample_"), now)
        if board:
            trips, at_to = _samples().departures(source.removeprefix("sample_"), now), []
        names = {code: name for code, (name, _) in _samples().STATIONS.items()}
    else:
        key = str(settings.get("api_key") or "").strip()
        if not key:
            return {"error": "Add your NS API key in Settings, Widgets, NS Trains."}
        data_dir = Path(ctx["data_dir"])
        fresh = bool(ctx.get("fresh"))

        def call(name: str, path: str, params: dict[str, str]) -> tuple[Any, float]:
            return _cached(
                data_dir / f"{name}.json", fresh, lambda: _request(path, params, key, language)
            )

        try:
            if board:
                trips, trips_age = call(
                    f"departures_{from_code}_{language}",
                    "v2/departures",
                    {"station": from_code, "maxJourneys": "25", "lang": language},
                )
            else:
                trips, trips_age = call(
                    f"trips_{from_code}_{to_code}_{language}",
                    "v3/trips",
                    {
                        "fromStation": from_code,
                        "toStation": to_code,
                        # One earlier option: a delayed train may still be coming.
                        "previousAdvices": "1",
                        "nextAdvices": "8",
                        "passing": "true",
                        "lang": language,
                    },
                )
            age = max(age, trips_age)
        except NSError as err:
            trains_error = str(err)
        try:
            at_from, from_age = call(
                f"disruptions_{from_code}_{language}", f"v3/disruptions/station/{from_code}", {}
            )
            age = max(age, from_age)
            if not board:
                at_to, to_age = call(
                    f"disruptions_{to_code}_{language}", f"v3/disruptions/station/{to_code}", {}
                )
                age = max(age, to_age)
        except NSError as err:
            alerts_ok = False
            if trains_error:
                return {"error": str(err)}
        if not _station_name(trips, "origin"):
            names = _station_names(
                data_dir / "stations.json", lambda: _request("v2/stations", {}, key, language)
            )

    earliest = now + timedelta(minutes=walk)
    ends = {from_code} if board else {from_code, to_code}
    return {
        "board": board,
        "now": (now - timedelta(seconds=round(age))).strftime("%H:%M"),
        "today": now.date().isoformat(),
        "stale": age >= 5 * 60,
        "sample": source.startswith("sample_"),
        "from": _station_name(trips, "origin") or names.get(from_code, from_code),
        "to": _station_name(trips, "destination") or names.get(to_code, to_code),
        "trains": _departures(trips, earliest) if board else _trains(trips, earliest),
        "trains_error": trains_error,
        "alerts": _alerts(at_from, at_to, ends, _direct_route(trips), now, planned_days),
        "alerts_ok": alerts_ok,
    }
