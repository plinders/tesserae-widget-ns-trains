"""Invented NS responses, in the real response shape, relative to now.

They go through the same parsing as live data, so a sample board exercises the
real code. Times and incidents are made up; station codes are real.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

STATIONS = {
    "UT": ("Utrecht Centraal", "8400621"),
    "UTZL": ("Utrecht Zuilen", "8400613"),
    "MAS": ("Maarssen", "8400419"),
    "BKL": ("Breukelen", "8400133"),
    "ASB": ("Amsterdam Bijlmer ArenA", "8400074"),
    "ASA": ("Amsterdam Amstel", "8400057"),
    "ASD": ("Amsterdam Centraal", "8400058"),
    "ZD": ("Zaandam", "8400731"),
    "WD": ("Woerden", "8400702"),
    "GD": ("Gouda", "8400258"),
    "RTD": ("Rotterdam Centraal", "8400530"),
}
LINE = ["UT", "UTZL", "MAS", "BKL", "ASB", "ASA", "ASD"]


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S%z")


def _station(code: str) -> dict[str, Any]:
    name, uic = STATIONS[code]
    return {"name": name, "stationCode": code, "uicCode": uic, "countryCode": "NL"}


def _trip(
    planned: datetime,
    *,
    intercity: bool,
    track: str,
    number: str,
    delay: int = 0,
    new_track: str | None = None,
    cancelled: bool = False,
) -> dict[str, Any]:
    ride = 27 if intercity else 41
    arrive = planned + timedelta(minutes=ride)
    late = timedelta(minutes=delay)
    category = "Intercity" if intercity else "Sprinter"
    return {
        "status": "CANCELLED" if cancelled else "NORMAL",
        "legs": [
            {
                "travelType": "PUBLIC_TRANSIT",
                "cancelled": cancelled,
                "alternativeTransport": False,
                "product": {"type": "TRAIN", "number": number, "longCategoryName": category},
                "origin": {
                    **_station("UT"),
                    "plannedDateTime": _iso(planned),
                    "actualDateTime": _iso(planned + late),
                    "plannedTrack": track,
                    "actualTrack": new_track or track,
                },
                "destination": {
                    **_station("ASD"),
                    "plannedDateTime": _iso(arrive),
                    "actualDateTime": _iso(arrive + late),
                },
                "stops": [{"name": STATIONS[c][0], "uicCode": STATIONS[c][1]} for c in LINE],
            }
        ],
    }


def _event(
    kind: str,
    number: str,
    codes: list[str],
    title: str,
    label: str,
    start: datetime,
    end: datetime,
    *,
    active: bool,
    impact: int,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "id": number,
        "type": kind,
        "title": title,
        "isActive": active,
        "start": _iso(start),
        "end": _iso(end),
        "impact": {"value": impact},
        "publicationSections": [{"section": {"stations": [_station(c) for c in codes]}}],
        "timespans": [{"start": _iso(start), "end": _iso(end), "situation": {"label": label}}],
    }
    if kind == "DISRUPTION":
        event["expectedDuration"] = {"endTime": _iso(end)}
    return event


def payloads(name: str, now: datetime) -> tuple[dict[str, Any], list[Any], list[Any]]:
    """``(trips, disruptions at the origin, disruptions at the destination)``."""
    base = now.replace(second=0, microsecond=0) + timedelta(minutes=6)
    trouble = name == "trouble"
    trips = []
    for i in range(8):
        extra: dict[str, Any] = {}
        if trouble and i in (0, 3):
            extra = {"cancelled": True}
        elif trouble and i == 1:
            extra = {"delay": 12, "new_track": "7"}
        elif i == 1:
            extra = {"delay": 4}
        trips.append(
            _trip(
                base + timedelta(minutes=15 * i),
                intercity=i % 2 == 0,
                track="5" if i % 2 == 0 else "2",
                number=str(3600 + i),
                **extra,
            )
        )
    if trouble:
        line = _event(
            "DISRUPTION",
            "sample-1",
            [*LINE, "ZD"],
            "Utrecht Centraal - Amsterdam Centraal.",
            "Due to a signal failure: fewer trains between Breukelen and Amsterdam Centraal.",
            now - timedelta(minutes=40),
            now + timedelta(minutes=95),
            active=True,
            impact=3,
        )
        south = _event(
            "DISRUPTION",
            "sample-2",
            ["UT", "WD", "GD", "RTD"],
            "Utrecht Centraal - Rotterdam Centraal.",
            "Due to a broken-down train: fewer trains between Woerden and Gouda.",
            now - timedelta(minutes=10),
            now + timedelta(minutes=50),
            active=True,
            impact=2,
        )
        return {"trips": trips}, [line, south], [line]
    if name == "works":
        start = (now + timedelta(days=2)).replace(hour=1, minute=0, second=0, microsecond=0)
        works = _event(
            "MAINTENANCE",
            "sample-3",
            LINE,
            "Utrecht Centraal - Amsterdam Centraal.",
            "Due to engineering works: buses replace trains between Breukelen and Amsterdam Bijlmer ArenA.",
            start,
            start + timedelta(days=2, hours=3),
            active=False,
            impact=5,
        )
        return {"trips": trips}, [works], [works]
    return {"trips": trips}, [], []


def departures(name: str, now: datetime) -> dict[str, Any]:
    """The station board at Utrecht Centraal."""
    base = now.replace(second=0, microsecond=0) + timedelta(minutes=4)
    lines = [
        ("Rotterdam Centraal", "Intercity", "9", ["Gouda", "R'dam Alexander"]),
        ("Groningen", "Intercity", "11", ["Amersfoort C.", "Zwolle", "Assen"]),
        ("Eindhoven Centraal", "Intercity", "18", ["'s-Hertogenbosch"]),
        ("Tiel", "Sprinter", "15", ["Houten", "Culemborg", "Geldermalsen"]),
        ("Amsterdam Centraal", "Intercity", "5", ["Bijlmer ArenA", "Amstel"]),
        ("Leiden Centraal", "Sprinter", "12", ["Woerden", "Alphen a/d Rijn"]),
    ]
    trouble = name == "trouble"
    items = []
    for i in range(12):
        direction, category, track, via = lines[i % len(lines)]
        planned = base + timedelta(minutes=5 * i)
        delay = 12 if trouble and i == 1 else 4 if i == 2 else 0
        items.append(
            {
                "direction": direction,
                "plannedDateTime": _iso(planned),
                "actualDateTime": _iso(planned + timedelta(minutes=delay)),
                "plannedTrack": track,
                "actualTrack": "10" if trouble and i == 1 else track,
                "product": {"type": "TRAIN", "number": str(i), "longCategoryName": category},
                "cancelled": trouble and i in (0, 4),
                "routeStations": [{"mediumName": stop} for stop in via],
                "messages": [],
            }
        )
    return {"payload": {"departures": items}}
