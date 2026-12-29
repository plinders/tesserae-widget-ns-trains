"""Server tests. No network: urlopen is replaced throughout."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import time
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
KEY = "test-key-value"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"ns_{name}", PLUGIN / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server = _load("server")
samples = _load("samples")
NOW = datetime(2026, 12, 28, 8, 0, tzinfo=server.TZ)


class NS:
    """Stands in for the NS API: a payload or an exception per path."""

    def __init__(self, trips, at_from=(), at_to=()):
        self.answers = {
            "trips": trips,
            "departures": trips,
            "station/UT": list(at_from) if isinstance(at_from, (list, tuple)) else at_from,
            "station/ASD": list(at_to) if isinstance(at_to, (list, tuple)) else at_to,
            "station/GD": [],
            "stations": {
                "payload": [
                    {"code": code, "namen": {"lang": name}}
                    for code, (name, _) in samples.STATIONS.items()
                ]
            },
        }
        self.requests = []

    def __call__(self, req, timeout):
        self.requests.append(req)
        path = req.full_url.split("/api/")[1].split("?")[0].split("/", 1)[1]
        path = path.removeprefix("disruptions/")
        answer = self.answers[path]
        if isinstance(answer, int):
            raise urllib.error.HTTPError(req.full_url, answer, "x", {}, None)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode())


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_now", lambda: NOW)

    def _run(api, settings=None, fresh=False, **options):
        monkeypatch.setattr(server.urllib.request, "urlopen", api)
        return server.fetch(
            options,
            {"api_key": KEY} if settings is None else settings,
            ctx={"data_dir": str(tmp_path), "fresh": fresh},
        )

    return _run


def trips(name="normal"):
    return samples.payloads(name, NOW)[0]


def event(codes, kind="DISRUPTION", active=True, start=-1, end=2, **extra):
    item = samples._event(
        kind,
        extra.pop("id", "1"),
        codes,
        "Title.",
        "Text.",
        NOW + timedelta(hours=start),
        NOW + timedelta(hours=end),
        active=active,
        impact=3,
    )
    return {**item, **extra}


def test_trains_use_planned_time_plus_delay(run):
    out = run(NS(trips()))
    first, second = out["trains"][:2]
    assert (first["time"], first["delay"], first["track"]) == ("08:06", 0, "5")
    assert (second["time"], second["delay"]) == ("08:21", 4)
    assert (out["from"], out["to"], out["alerts"]) == ("Utrecht Centraal", "Amsterdam Centraal", [])


def test_cancellation_and_platform_change(run):
    out = run(NS(trips("trouble")))
    assert out["trains"][0]["cancelled"]
    assert out["trains"][1]["track_changed"] and out["trains"][1]["track"] == "7"


def test_cancelled_leg_marks_trip_cancelled(run):
    payload = trips()
    payload["trips"][0]["legs"][0]["cancelled"] = True
    assert run(NS(payload))["trains"][0]["cancelled"]


def test_departed_trains_are_dropped_but_late_ones_kept(run):
    gone = samples._trip(NOW - timedelta(minutes=10), intercity=True, track="1", number="1")
    late = samples._trip(
        NOW - timedelta(minutes=10), intercity=True, track="1", number="2", delay=15
    )
    out = run(NS({"trips": [gone, late]}))
    assert [t["number"] for t in out["trains"]] == ["2"]


def test_walk_time_hides_trains_you_would_miss(run):
    assert run(NS(trips()), walk_minutes=10)["trains"][0]["time"] == "08:21"


def test_same_train_listed_twice_is_shown_once(run):
    payload = trips()
    payload["trips"].append(payload["trips"][0])
    assert len(run(NS(payload))["trains"]) == 8


@pytest.mark.parametrize(
    ("codes", "scope"),
    [
        (["UT", "MAS", "ASD", "ZD"], "route"),
        # Neither end is named: only the stops of the trains reveal this one.
        (["MAS", "BKL"], "route"),
        (["UT"], "route"),
        (["UT", "WD", "GD", "RTD"], "nearby"),
    ],
)
def test_scope(run, codes, scope):
    assert [a["scope"] for a in run(NS(trips(), [event(codes)]))["alerts"]] == [scope]


def test_consequence_narrows_the_affected_stretch(run):
    item = event(["UT", "ASD", "ZD"])
    item["publicationSections"][0]["consequence"] = {
        "section": {"stations": [samples._station("ASD"), samples._station("ZD")]}
    }
    assert run(NS(trips(), [item]))["alerts"][0]["scope"] == "nearby"


def stations(*codes):
    return {"stations": [{"stationCode": code, "uicCode": f"uic-{code}"} for code in codes]}


@pytest.mark.parametrize(
    ("line", "stretch", "shown"),
    [
        # Reported at the origin because its through trains go there.
        (["RTD", "DT", "GV"], ["RTD", "DT", "GV"], False),
        (["HT", "EHV", "VL"], ["EHV", "VL"], False),
        (["RTD", "GD", "UT"], ["RTD", "GD"], True),
        # Far down a line that starts at the origin.
        (["UT", "AMF", "ZL", "GN"], ["ZL", "GN"], True),
        (["ZD", "ASD"], ["ZD", "ASD"], True),
        # Unknown location: show it.
        ([], [], True),
    ],
)
def test_only_lines_through_either_end_are_nearby(run, line, stretch, shown):
    sections = [{"section": stations(*line), "consequence": {"section": stations(*stretch)}}]
    item = event([], publicationSections=sections)
    assert [a["scope"] for a in run(NS(trips(), [item]))["alerts"]] == ["nearby"] * shown


def test_trouble_beyond_the_destination_is_left_out(run):
    assert run(NS(trips(), [], [event(["ASD", "ZD"])]))["alerts"] == []


def test_route_trouble_reported_only_at_destination_is_shown_once(run):
    item = event(["BKL", "ASD"])
    assert len(run(NS(trips(), [], [item]))["alerts"]) == 1
    assert len(run(NS(trips(), [item], [item]), fresh=True)["alerts"]) == 1


def test_scope_without_trips(run):
    out = run(NS(503, [event(["UT", "ASD"]), event(["UT", "RTD"], id="2")]))
    assert out["trains_error"] and [a["scope"] for a in out["alerts"]] == [
        "route",
        "nearby",
    ]


@pytest.mark.parametrize(("days", "shown"), [(1, False), (3, True), (0, False)])
def test_planned_works_window(run, days, shown):
    works = event(["UT", "ASD"], kind="MAINTENANCE", active=False, start=48, end=72)
    alerts = run(NS(trips(), [works]), planned_days=days)["alerts"]
    assert bool(alerts) is shown
    assert not shown or alerts[0]["active"] is False


def test_works_between_two_timespans_are_not_active(run):
    works = event(["UT", "ASD"], kind="MAINTENANCE", start=-48, end=48)
    spans = [(-48, -24), (24, 48)]
    works["timespans"] = [
        {
            "start": samples._iso(NOW + timedelta(hours=a)),
            "end": samples._iso(NOW + timedelta(hours=b)),
            "situation": {"label": str(a)},
        }
        for a, b in spans
    ]
    alert = run(NS(trips(), [works]))["alerts"][0]
    assert (alert["active"], alert["text"]) == (False, "24")


def test_active_disruption_past_its_estimate_stays_without_end(run):
    alert = run(NS(trips(), [event(["UT", "ASD"], start=-3, end=-1)]))["alerts"][0]
    assert alert["active"] and alert["end"] is None


def test_passed_disruption_is_not_active(run):
    item = event(["UT", "ASD"], phase={"id": "4", "label": "Disruption passed"})
    assert run(NS(trips(), [item]))["alerts"][0]["active"] is False


def test_calamity_comes_first(run):
    calamity = {
        "id": "c",
        "type": "CALAMITY",
        "isActive": True,
        "title": "No trains today",
    }
    alerts = run(NS(trips(), [event(["UT", "ASD"]), calamity]))["alerts"]
    assert alerts[0]["kind"] == "calamity"


def board(name="normal"):
    return samples.departures(name, NOW)


def test_board_lists_every_direction(run):
    api = NS(board())
    out = run(api, mode="departures")
    first = out["trains"][0]
    assert (first["time"], first["direction"], first["track"]) == (
        "08:04",
        "Rotterdam Centraal",
        "9",
    )
    assert first["via"][0] == "Gouda"
    assert out["board"] and out["from"] == "Utrecht Centraal"
    assert len({t["direction"] for t in out["trains"]}) == 6
    urls = [req.full_url.split("/api/")[1].split("?")[0] for req in api.requests]
    assert urls == ["v2/departures", "v3/disruptions/station/UT", "v2/stations"]


def test_board_names_its_station_and_asks_for_the_list_once(run):
    api = NS(board())
    for fresh in (False, True, True):
        assert run(api, mode="departures", from_station="gd", fresh=fresh)["from"] == "Gouda"
    assert sum("v2/stations" in req.full_url for req in api.requests) == 1


@pytest.mark.parametrize("answer", [403, OSError("no route"), [], {"payload": [3, {"code": "GD"}]}])
def test_board_without_station_list_shows_the_code(run, tmp_path, answer):
    api = NS(board())
    api.answers["stations"] = answer
    for _ in range(3):
        out = run(api, mode="departures", from_station="GD", fresh=True)
        assert out["from"] == "GD" and out["trains"] and out["alerts_ok"]
    assert sum("v2/stations" in req.full_url for req in api.requests) == 1


def test_failed_station_list_is_asked_for_again_later(run, tmp_path):
    api = NS(board())
    good, api.answers["stations"] = api.answers["stations"], 503
    assert run(api, mode="departures", from_station="GD")["from"] == "GD"
    file = tmp_path / "stations.json"
    os.utime(file, (file.stat().st_mtime - 11 * 60,) * 2)
    api.answers["stations"] = good
    assert run(api, mode="departures", from_station="GD")["from"] == "Gouda"
    # An old list outlives a failed renewal.
    os.utime(file, (time.time() - 40 * 24 * 3600,) * 2)
    api.answers["stations"] = 503
    assert run(api, mode="departures", from_station="GD")["from"] == "Gouda"


def test_route_without_trains_still_names_both_stations(run):
    out = run(NS({"trips": []}))
    assert (out["from"], out["to"]) == ("Utrecht Centraal", "Amsterdam Centraal")


def test_board_delay_platform_change_and_cancellation(run):
    trains = run(NS(board("trouble")), mode="departures")["trains"]
    assert trains[0]["cancelled"]
    late = next(t for t in trains if t["delay"] == 12)
    assert late["track_changed"] and late["track"] == "10"


def test_board_walk_time_and_message(run):
    payload = board()
    payload["payload"]["departures"][1]["messages"] = [{"text": "Not beyond Zwolle"}]
    out = run(NS(payload), mode="departures", walk_minutes=5)
    assert (out["trains"][0]["time"], out["trains"][0]["message"]) == ("08:09", "Not beyond Zwolle")


@pytest.mark.parametrize(
    ("codes", "scope"), [(["UT", "WD", "RTD"], "route"), (["GD", "RTD"], "nearby")]
)
def test_board_scope(run, codes, scope):
    item = event(["UT", "WD", "GD", "RTD"])
    item["publicationSections"][0]["consequence"] = {"section": stations(*codes)}
    assert [a["scope"] for a in run(NS(board(), [item]), mode="departures")["alerts"]] == [scope]


@pytest.mark.parametrize("payload", [{}, [], {"payload": []}, {"payload": {"departures": [{}, 3]}}])
def test_board_odd_payloads_do_not_crash(run, payload):
    assert run(NS(payload), mode="departures")["trains"] == []


def test_failed_disruption_call_is_not_reported_as_all_clear(run):
    out = run(NS(trips(), 503))
    assert out["alerts_ok"] is False and out["trains"]


def test_both_failing_gives_a_readable_error(run):
    offline = OSError("no route")
    assert run(NS(offline, offline))["error"] == "Could not reach NS travel information."


@pytest.mark.parametrize(("code", "word"), [(401, "key"), (429, "limit"), (404, "station")])
def test_http_errors_are_explained(run, code, word):
    assert word in run(NS(code, code))["error"]


def test_missing_key_and_bad_station_make_no_request(run):
    api = NS(trips())
    assert "API key" in run(api, settings={})["error"]
    assert "station code" in run(api, from_station="../x")["error"]
    assert "different" in run(api, to_station="ut")["error"]
    assert api.requests == []


def test_key_goes_in_header_only_and_never_to_the_panel(run, tmp_path):
    api = NS(trips())
    out = run(api)
    assert len(api.requests) == 3
    for req in api.requests:
        assert req.get_header("Ocp-apim-subscription-key") == KEY
        assert KEY not in req.full_url
    assert KEY not in json.dumps(out)
    assert all(KEY not in f.read_text() for f in tmp_path.iterdir())


def _age_cache(folder, seconds):
    for file in folder.iterdir():
        os.utime(file, (time.time() - seconds,) * 2)


def test_cache_is_reused_then_bypassed_when_fresh(run):
    api = NS(trips())
    run(api)
    run(api)
    assert len(api.requests) == 3
    run(api, fresh=True)
    assert len(api.requests) == 6


def test_outage_uses_recent_answer_and_says_so(run, tmp_path):
    run(NS(trips()))
    _age_cache(tmp_path, 10 * 60)
    out = run(NS(503, 503, 503))
    assert out["stale"] and out["now"] == "07:50" and out["trains"]
    _age_cache(tmp_path, 60 * 60)
    assert "error" in run(NS(503, 503, 503))


@pytest.mark.parametrize("payload", [{}, [], {"trips": None}, {"trips": [{}, {"legs": [{}]}, 3]}])
def test_odd_payloads_do_not_crash(run, payload):
    assert run(NS(payload, [{}, 3, {"type": "NEW"}]))["trains"] == []


@pytest.mark.parametrize("name", ["normal", "trouble", "works"])
def test_samples_need_no_key(run, name):
    out = run(NS(500, 500, 500), settings={}, source=f"sample_{name}")
    assert out["sample"] and out["trains"]


def test_manifest_matches_strings():
    manifest = json.loads((PLUGIN / "plugin.json").read_text())
    keys = [
        set(json.loads((PLUGIN / f"strings/{x}.json").read_text())) for x in manifest["locales"]
    ]
    assert keys[0] == keys[1]


def test_client_does_not_paint_text_with_the_page_background():
    """Canvas pages set ``--bg`` to transparent, which made the text on the
    disruption banner invisible."""
    client = (PLUGIN / "client.js").read_text(encoding="utf-8")
    assert "var(--bg" not in client
