"""앱 전체 로직 테스트. 키가 필요한 실제 API 호출은 하지 않고, 문서 필드명 기준 합성 응답으로 검증한다."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bus_data import (BusRouteDef, BusService, build_bus_routes, expand_trips,  # noqa: E402
                      load_route_defs, parse_tago_route_info, service_from_tago)
from geo import haversine_m, nearby_pairs, walk_seconds  # noqa: E402
from planner import DEFAULT_BUFFERS, Planner, format_plan  # noqa: E402
from realtime import RealtimeEta  # noqa: E402
from app import PlaceError  # noqa: E402
from raptor import Route, Timetable, Trip, search  # noqa: E402
from realtime import (eta_from_message, fetch_seoul_bus_arrival, override_next_departure,  # noqa: E402
                      parse_seoul_bus_arrival, parse_subway_realtime)

HERE = Path(__file__).parent


def hm(h, m=0):
    return h * 3600 + m * 60


def fmt(sec):
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}"


def make_trips(start_min, end_min, headway, offsets):
    out, t = [], start_min
    while t <= end_min:
        out.append(Trip([((t + o) * 60, (t + o) * 60) for o in offsets]))
        t += headway
    return out


def bus_scenario():
    """버스 간선 100: 정류소 A(B:A) → X(B:X), 10분 소요, 06:00~09:00 10분 간격.
    지하철 9호선: X(9:X) → Y(9:Y), 06:00~09:00 6분 간격, X→Y 5분. X-버스정류소는 120초 도보."""
    tt = Timetable(transfer_buffer=60)
    bus = BusRouteDef("100100118", "간선 100", ["B:A", "B:X"], [0, 600], {"DAY": BusService(360, 540, 10)})
    for r in build_bus_routes([bus], "DAY"):
        tt.add_route(r)
    tt.add_route(Route("9호선 하행", ["9:X", "9:Y"], make_trips(360, 540, 6, [0, 5])))
    tt.add_footpath("B:X", "9:X", 120)
    return tt


# ---------- 버스 데이터 ----------
def test_headway_expansion_count():
    d = BusRouteDef("x", "x", ["a", "b"], [0, 60], {"DAY": BusService(360, 420, 10)})
    assert len(expand_trips(d, "DAY")) == 7          # 06:00, 06:10, ..., 07:00
    assert expand_trips(d, "SAT") == []              # 토요일 운행정보 없음


def test_tago_parse_and_service():
    xml = ("<response><header><resultCode>00</resultCode></header><body><items><item>"
           "<routeid>X</routeid><startvehicletime>0600</startvehicletime>"
           "<endvehicletime>2230</endvehicletime><intervaltime>10</intervaltime>"
           "<intervalsattime>12</intervalsattime><intervalsuntime>15</intervalsuntime>"
           "</item></items></body></response>")
    svc = service_from_tago(parse_tago_route_info(xml))
    assert svc["DAY"] == BusService(360, 1350, 10)
    assert svc["SAT"].headway_min == 12 and svc["END"].headway_min == 15


def test_route_defs_json_roundtrip():
    import json
    rows = [{"route_id": "1", "name": "753", "stops": ["B:1", "B:2"], "offsets_sec": [0, 90],
             "service": {"DAY": {"first": "0600", "last": "0700", "headway": 10}}}]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "routes.json"
        p.write_text(json.dumps(rows), encoding="utf-8")
        defs = load_route_defs(p)
    assert defs[0].service["DAY"] == BusService(360, 420, 10)
    assert len(expand_trips(defs[0], "DAY")) == 7


# ---------- 실시간 파싱 ----------
BUS_XML = """<ServiceResult><msgHeader><headerCd>0</headerCd></msgHeader><msgBody>
<itemList><arrmsg1>3분후</arrmsg1><arsId>12390</arsId><busRouteId>100100118</busRouteId>
<exps1>180</exps1><isLast1>0</isLast1><rtNm>753</rtNm><stNm>구상동사거리</stNm></itemList>
<itemList><arrmsg1>곧 도착</arrmsg1><arsId>12391</arsId><busRouteId>100100119</busRouteId>
<exps1>0</exps1><isLast1>1</isLast1><rtNm>370</rtNm><stNm>테스트정류소</stNm></itemList>
</msgBody></ServiceResult>"""


def test_parse_bus_arrival():
    items = parse_seoul_bus_arrival(BUS_XML)
    assert items[0].eta_sec == 180 and items[0].route_name == "753" and items[0].ars_id == "12390"
    assert items[1].eta_sec == 30 and items[1].last_bus is True   # exps1=0 → 메시지 '곧 도착'으로 대체


def test_eta_from_message():
    assert eta_from_message("3분후") == 180
    assert eta_from_message("출발대기") is None


def test_parse_subway_realtime():
    import json
    body = json.dumps({"errorMessage": {"code": "INFO-000"},
                       "realtimeArrivalList": [{"statnNm": "석촌고분", "trainLineNm": "하행",
                                                "updnLine": "하행", "barvlDt": "120",
                                                "arvlMsg2": "2분후"}]})
    items = parse_subway_realtime(body)
    assert items[0].eta_sec == 120 and items[0].station == "석촌고분"


def test_fetch_requires_key():
    old = os.environ.pop("SEOUL_BUS_KEY", None)
    try:
        try:
            fetch_seoul_bus_arrival("100100118")
            raise AssertionError("키 없이 호출되면 안 됨")
        except RuntimeError:
            pass
    finally:
        if old is not None:
            os.environ["SEOUL_BUS_KEY"] = old


# ---------- 실시간 보정 ----------
def test_realtime_override_shifts_next_bus_and_restores():
    tt = bus_scenario()
    planner = Planner(tt, {"9:X": "X", "9:Y": "Y", "B:A": "A"})
    depart = hm(7, 58)
    base = planner.plan(["B:A"], ["9:Y"], depart).fastest
    assert base.arrival == hm(8, 17), fmt(base.arrival)

    # 버스가 300초 뒤(08:03) 도착한다고 실시간 정보가 알려줌 → 도착이 늦어져야 함
    late = planner.plan(["B:A"], ["9:Y"], depart, realtime=[RealtimeEta("B:A", "간선 100", 300)]).fastest
    assert late.segments[0] == ("ride", "간선 100", "B:A", "B:X", hm(8, 3), hm(8, 13)), late.segments[0]
    assert late.arrival == hm(8, 23), fmt(late.arrival)

    # 보정은 탐색 후 되돌아가야 함
    again = planner.plan(["B:A"], ["9:Y"], depart).fastest
    assert again.arrival == base.arrival


def test_override_helper_moves_only_one_trip():
    r = Route("간선 100", ["B:A", "B:X"], make_trips(360, 540, 10, [0, 10]), mode="bus")
    r.prepare()
    override_next_departure(r, 0, hm(8, 1), 0)   # 다음 운행(08:10)을 08:01로 당김
    deps = sorted(t.times[0][1] for t in r.trips)
    assert deps[deps.index(hm(8, 1))] == hm(8, 1)
    assert hm(8, 10) not in deps                  # 원래 08:10 운행은 옮겨짐
    assert hm(8, 20) in deps                      # 그 뒤 배차는 그대로


# ---------- 안전 여유 / 빠른 경로 vs 안전 경로 ----------
def test_robust_plan_uses_larger_buffer():
    tt = Timetable(transfer_buffer=60)
    tt.add_route(Route("R1", ["9:P", "9:X"], make_trips(480, 480, 60, [0, 6])))   # 08:00 출발, 08:06 X 도착
    tt.add_route(Route("R2", ["9:X", "9:Q"], make_trips(487, 493, 6, [0, 5])))    # 08:07, 08:13 출발
    planner = Planner(tt)
    res = planner.plan(["9:P"], ["9:Q"], hm(8))
    assert res.fastest.arrival == hm(8, 12), fmt(res.fastest.arrival)   # 60초 여유로 08:07 환승
    assert res.robust.arrival == hm(8, 18), fmt(res.robust.arrival)     # 90초 여유 → 08:13 환승


def test_mode_buffer_applied_on_bus_to_subway_same_stop():
    tt = Timetable(transfer_buffer=60, mode_buffers=DEFAULT_BUFFERS)
    tt.add_route(Route("버스", ["B:1", "B:2"], make_trips(480, 480, 60, [0, 6]), mode="bus"))        # 08:06 도착
    tt.add_route(Route("지하철", ["B:2", "9:Q"], make_trips(487, 493, 6, [0, 5]), mode="subway"))    # 08:07, 08:13 출발
    # 버스→지하철 여유 180초 → 08:09 이후 탑승 → 08:07 열차 불가, 08:13 열차(→08:18 도착)
    t, _ = search(tt, ["B:1"], ["9:Q"], hm(8))
    assert t == hm(8, 18), fmt(t)


# ---------- 첫차·막차 ----------
def test_last_bus_message():
    tt = bus_scenario()
    res = Planner(tt).plan(["B:A"], ["9:Y"], hm(23, 30))
    assert res.fastest is None and "막차" in res.message, res.message


def test_first_bus_message():
    tt = bus_scenario()
    res = Planner(tt).plan(["B:A"], ["9:Y"], hm(5, 0))   # 첫차 전 출발 → 첫차(06:00) 탑승으로 계산
    assert res.fastest is not None
    assert res.fastest.segments[0][4] == hm(6, 0), fmt(res.fastest.segments[0][4])
    # 첫차 이전이라 경로가 없는 경우의 메시지도 확인 (출발 정류장이 06:00 이후에만 있는 노선)
    tt2 = Timetable()
    tt2.add_route(Route("늦은 노선", ["9:A", "9:B"], make_trips(600, 700, 10, [0, 5])))  # 10:00부터 운행
    res2 = Planner(tt2).plan(["9:A"], ["9:B"], hm(9, 0))
    assert res2.fastest is not None  # 대기 후 탑승
    res3 = Planner(tt2).plan(["9:B"], ["9:A"], hm(9, 0))  # 역방향 노선 없음 → 경로 없음
    assert res3.fastest is None and res3.message, res3.message


# ---------- 거리·도보 ----------
def test_walk_and_distance():
    d = haversine_m((37.5665, 126.9780), (37.5665, 126.9880))   # 경도 0.01° ≈ 890m
    assert 880 < d < 900, d
    assert walk_seconds(100) == 108                              # 100m × 1.3 ÷ 1.2m/s


def test_nearby_pairs_threshold():
    pts = {"a": (37.5, 127.0), "b": (37.5009, 127.0), "c": (37.52, 127.0)}  # a-b ≈100m, c 멀리
    pairs = nearby_pairs(pts, 300)
    assert [(p, q) for p, q, _ in pairs] == [("a", "b")]


# ---------- 실제 시간표 (실데이터 케이스) ----------
def test_real_case_seongchon_to_hongik():
    csv = HERE / "data" / "raw_20260901" / "subway_timetable_20260901.csv"
    tr = HERE / "data" / "raw_transfer" / "transfer_distance_time.csv"
    if not (csv.exists() and tr.exists()):
        return  # 데이터 없으면 건너뜀
    planner = Planner.from_csv(csv, tr, daytype="DAY")
    res = planner.plan(["9:4132"], ["2:0239"], hm(8))
    assert res.fastest.arrival == hm(8, 48), fmt(res.fastest.arrival)
    assert any(s[0] == "ride" and s[1].startswith("9호선 DOWN 급행") for s in res.fastest.segments)


# ---------- 역 선택·역 좌표 ----------
def test_station_coords_and_lookup():
    from stations import load_station_coords
    coords_csv = HERE / "data" / "raw_station_coords" / "station_coords.csv"
    if not coords_csv.exists():
        return
    coords = load_station_coords(coords_csv)
    assert len(coords) == 276
    lat, lon = coords["2:0237"]                       # 2호선 당산
    assert abs(lat - 37.533877) < 1e-6 and abs(lon - 126.902011) < 1e-6
    tr = HERE / "data" / "raw_transfer" / "transfer_distance_time.csv"
    csv = HERE / "data" / "raw_20260901" / "subway_timetable_20260901.csv"
    planner = Planner.from_csv(csv, tr, daytype="DAY", station_coords_csv=coords_csv)
    hits = planner.find_station("당산")
    assert ("9:4113", "9호선 당산") in hits and ("2:0237", "2호선 당산") in hits, hits
    assert all(not sid.startswith("B:") for sid, _ in hits)


def test_bus_subway_footpath_only_not_subway_pairs():
    # 버스 정류소와 지하철역은 300m 이내면 도보 연결, 지하철끼리는 임의 연결을 만들지 않는다 (환승 CSV만 사용)
    csv = HERE / "data" / "raw_20260901" / "subway_timetable_20260901.csv"
    tr = HERE / "data" / "raw_transfer" / "transfer_distance_time.csv"
    if not (csv.exists() and tr.exists()):
        return
    extra = {"9:X1": (37.5000, 127.0000), "2:X2": (37.5005, 127.0000),   # 두 지하철역 약 55m
             "B:100": (37.5002, 127.0003)}                              # 정류소는 두 역 사이
    planner = Planner.from_csv(csv, tr, daytype="DAY", stop_coords=extra)
    assert any(nb in ("9:X1", "2:X2") for nb, _ in planner.tt.footpaths["B:100"])
    assert all(nb != "2:X2" for nb, _ in planner.tt.footpaths.get("9:X1", []))


# ---------- 버스 정류소 파일 (서울시 버스정류소 위치정보, xlsx) ----------
def test_bus_stops_real_file():
    from bus_stops import load_bus_stops
    xlsx = HERE / "data" / "raw_bus_stops" / "bus_stops_20261102.xlsx"
    if not xlsx.exists():
        return
    coords, names = load_bus_stops(xlsx)
    assert len(coords) == 11223
    assert names["B:00001"].startswith("한강버스.잠실선착장")
    assert all(126.7 < lon < 127.3 and 37.4 < lat < 37.8 for lat, lon in coords.values())


def test_bus_subway_connection_on_real_data():
    xlsx = HERE / "data" / "raw_bus_stops" / "bus_stops_20261102.xlsx"
    csv = HERE / "data" / "raw_20260901" / "subway_timetable_20260901.csv"
    tr = HERE / "data" / "raw_transfer" / "transfer_distance_time.csv"
    sc = HERE / "data" / "raw_station_coords" / "station_coords.csv"
    if not all(p.exists() for p in (xlsx, csv, tr, sc)):
        return
    planner = Planner.from_csv(csv, tr, daytype="DAY", station_coords_csv=sc, bus_stops_xlsx=xlsx)
    bus_links = [(b, nb) for b in planner.tt.footpaths for nb, _ in planner.tt.footpaths[b]
                 if b.startswith("B:") and not nb.startswith("B:")]
    assert len(bus_links) > 1000, len(bus_links)
    assert planner.names["B:00001"].startswith("한강버스")   # 버스 정류소 이름도 표시용으로 들어감
    assert all(not s.startswith("B:") for s, _ in planner.find_station("당산"))


# ---------- 버스 노선별 정류소 파일 (OA-1095, xlsx) ----------
def test_route_stops_real_file():
    from bus_routes import build_route_defs, load_route_stops
    xlsx = HERE / "data" / "raw_bus_routes" / "route_stops_20261102.xlsx"
    if not xlsx.exists():
        return
    rs = load_route_stops(xlsx)
    assert len(rs) > 300, len(rs)
    r = rs["100100039"]
    assert r["name"] == "202" and r["stops"][0] == "B:42067"
    defs = build_route_defs(rs)
    d = next(x for x in defs if x.route_id == "100100039")
    assert len(d.offsets_sec) == len(d.stops) and d.offsets_sec == sorted(d.offsets_sec)
    assert d.service == {}            # 운행 정보는 파일에 없으므로 비어 있어야 함


def test_planner_with_real_bus_routes_and_service():
    base = HERE / "data"
    csv = base / "raw_20260901" / "subway_timetable_20260901.csv"
    tr = base / "raw_transfer" / "transfer_distance_time.csv"
    sc = base / "raw_station_coords" / "station_coords.csv"
    bs = base / "raw_bus_stops" / "bus_stops_20261102.xlsx"
    br = base / "raw_bus_routes" / "route_stops_20261102.xlsx"
    if not all(p.exists() for p in (csv, tr, sc, bs, br)):
        return
    planner = Planner.from_csv(csv, tr, daytype="DAY", station_coords_csv=sc, bus_stops_xlsx=bs,
                               bus_route_xlsx=br,
                               bus_service_by_route={"100100039": {"DAY": BusService(360, 1320, 12)}})
    routes = [r for r in planner.tt.routes if r.key == "100100039"]
    assert routes and routes[0].mode == "bus" and len(routes[0].trips) > 0
    assert routes[0].trips[0].times[0][0] == 360 * 60   # 첫 운행은 06:00 첫 정류소 출발


def test_realtime_matches_route_key_not_prefix():
    planner = Planner(Timetable())
    planner.tt.add_route(Route("202", ["B:1", "B:2"], make_trips(480, 500, 10, [0, 5]), mode="bus", key="100100039"))
    planner.tt.add_route(Route("2022", ["B:1", "B:3"], make_trips(480, 500, 10, [0, 5]), mode="bus", key="100100040"))
    saved = planner._apply_realtime([RealtimeEta("B:1", "202", 60)], hm(8))
    assert sorted(r.name for r, _ in saved.values()) == ["202"]   # "2022" 노선은 건드리지 않음
    planner._restore(saved)


# ---------- 노선 기본정보 (첫차·막차, 배차 추정) ----------
def test_basic_service_real_file_and_planner():
    from bus_service import _hhmm_from_fraction, load_service_from_basic
    assert _hhmm_from_fraction(0.0515) == 5 * 60 + 15 and _hhmm_from_fraction(0.2330) == 23 * 60 + 30
    base = HERE / "data"
    basic = base / "raw_bus_route_info" / "route_basic_2024-04.xlsx"
    if not basic.exists():
        return
    svc = load_service_from_basic(basic)
    assert len(svc) > 500
    d = svc["100100124"]["DAY"]
    assert (d.first_min, d.last_min) == (315, 1410) and 2 <= d.headway_min <= 120
    csv = base / "raw_20260901" / "subway_timetable_20260901.csv"
    tr = base / "raw_transfer" / "transfer_distance_time.csv"
    sc = base / "raw_station_coords" / "station_coords.csv"
    bs = base / "raw_bus_stops" / "bus_stops_20261102.xlsx"
    br = base / "raw_bus_routes" / "route_stops_20261102.xlsx"
    if not all(p.exists() for p in (csv, tr, sc, bs, br)):
        return
    planner = Planner.from_csv(csv, tr, daytype="DAY", station_coords_csv=sc, bus_stops_xlsx=bs,
                               bus_route_xlsx=br, bus_basic_xlsx=basic)
    with_trips = [r for r in planner.tt.routes if r.mode == "bus" and r.trips]
    assert len(with_trips) > 500, len(with_trips)


# ---------- 2026 노선 기본정보 (공식 배차간격, 시트별 요일) ----------
def test_service_2026_synthetic():
    import tempfile
    import openpyxl
    from bus_service import load_service_2026
    tmp_path = Path(tempfile.mkdtemp())
    idmap = tmp_path / "ids.xlsx"
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["노선명", "ROUTEID"])
    ws.append(["0017", 100100124]); ws.append(["1115", 100100999])
    wb.save(idmap)
    basic = tmp_path / "basic.xlsx"
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    cols = ["업체명", "노선번호", "유형", "기점명", "종점명", "인가대수", "배차간격", "거리",
            "운행시간", "최소배차", "최대배차", "첫차시간", "막차시간"]
    wb.create_sheet("평일공동배차").append(cols)
    wb["평일공동배차"].append(["A", "0017", "지선", "x", "y", 9, 13, 14, 70, 9, 17, "05:00", "23:15"])
    wb["평일공동배차"].append(["B", "0017", "지선", "x", "y", 9, 13, 14, 70, 9, 17, "05:00", "23:15"])  # 공동배차 중복
    wb["평일공동배차"].append(["C", "1115", "지선", "x", "y", 6, 13, 12, 60, 9, 20, "05:30", "00:00"])  # 자정 막차
    wb["평일공동배차"].append(["D", "9999", "지선", "x", "y", 6, 13, 12, 60, 9, 20, "05:30", "23:00"])  # ID 없음
    wb.create_sheet("토요일공동배차").append(cols)
    wb["토요일공동배차"].append(["A", "0017", "지선", "x", "y", 9, None, 14, 70, 9, 17, "05:00", "23:15"])  # 배차 없음
    wb.create_sheet("공휴일공동배차").append(cols)
    wb["공휴일공동배차"].append(["A", "0017", "지선", "x", "y", 9, 20, 14, 70, 9, 17, "06:00", "22:00"])
    wb.save(basic)
    svc = load_service_2026(basic, idmap)
    assert set(svc) == {"100100124", "100100999"}
    assert svc["100100124"]["DAY"].first_min == 300 and svc["100100124"]["DAY"].last_min == 23 * 60 + 15
    assert svc["100100124"]["DAY"].headway_min == 13 and svc["100100124"]["DAY"].estimated is False
    assert "SAT" not in svc["100100124"]                         # 배차 없는 요일은 건너뛴다
    assert svc["100100124"]["END"].headway_min == 20
    assert svc["100100999"]["DAY"].first_min == 330 and svc["100100999"]["DAY"].last_min == 24 * 60   # 자정 막차


def test_service_2026_real_files():
    from bus_service import load_service_2026
    base = HERE / "data" / "raw_bus_service_20261102"
    basic, idmap = base / "basic_20261102.xlsx", base / "route_id_20261102.xlsx"
    if not (basic.exists() and idmap.exists()):
        return
    svc = load_service_2026(basic, idmap)
    assert len(svc) >= 700, len(svc)
    d = svc["100100124"]["DAY"]                                  # 노선명 0017
    assert (d.first_min, d.last_min, d.headway_min, d.estimated) == (300, 23 * 60 + 15, 13, False)


# ---------- 시간표 없는 노선의 역 (검색만 되고 열차 경로는 없음) ----------
def test_extra_stations_without_timetable_searchable_not_routable():
    from app import FILES, build_planner, run
    if not (FILES["subway_csv"].exists() and FILES["extra_stations"].exists()):
        return
    files = {k: v for k, v in FILES.items() if not k.startswith("korail_")}
    p = build_planner(files)
    hits = p.find_station("서현")
    assert hits == [("X:수인분당선:서현", "수인분당선 서현")], hits
    text = run(p, "서현", "홍대입구", 8 * 3600, src_id="X:수인분당선:서현", dst_id="2:0239")
    assert "열차 시간표가 없는 역" in text and "08:" not in text.split("출발 시각 08:00")[1], text


# ---------- 코레일 시각표 ----------
def test_korail_sheet_parsing():
    from datetime import time
    from load_korail import parse_sheet
    rows = [
        ("시발역", "죽전  ", "죽전", "죽전", None), ("종착역", "수원시", "수원시", "수원시", None),
        ("열차번호", "K1", "K3", "K5", None),
        ("죽전", "   ", None, None, None), (None, time(8, 0), time(23, 50), time(0, 5), None),
        ("보정", time(8, 3), None, time(0, 8), None), (None, time(8, 3, 30), time(23, 53), time(0, 8, 30), None),
        ("수원시", time(8, 10), time(0, 0), time(0, 15), None), (None, "   ", None, None, None),
        ("시발역", "다음 표", None, None, None), ("종착역", "x", None, None, None), ("열차번호", "K9", None, None, None),
    ]
    local, express, night = parse_sheet(rows)
    assert local == ("K1", False, [(hm(8), hm(8), "죽전"), (hm(8, 3), hm(8, 3) + 30, "보정"),
                                   (hm(8, 10), hm(8, 10), "수원시청")])
    assert express == ("K3", True, [(hm(23, 50), hm(23, 50), "죽전"), (hm(24), hm(24), "수원시청")])   # 보정 통과, 자정
    assert night[2][0][0] == hm(24, 5) and night[2][-1][1] == hm(24, 15)


def test_korail_lines_real_data():
    from app import FILES, PlaceError, build_planner, resolve, run
    if not (FILES["subway_csv"].exists() and FILES["korail_suin"].exists() and FILES["korail_weekday"].exists()):
        return
    p = build_planner()
    assert not [s for s in p.names if s.startswith("X:")]                 # 좌표만 있고 시간표가 없는 역이 남지 않는다
    for r in p.tt.routes:
        if r.name.startswith(("수인분당선", "경의중앙선", "경춘선", "경강선", "서해선")):
            for t in r.trips:
                flat = [x for pair in t.times for x in pair]
                assert flat == sorted(flat), (r.name, flat)
    text = run(p, "선릉", "홍대입구", hm(16, 51))
    assert "[가장 빠름] 17:32 도착 · 41분 · 환승 1회" in text and "수인분당선 선정릉 방면 (왕십리행)" in text, text
    assert "[환승 최소] 17:37 도착" in text, text
    text = run(p, "대곡", "소사", hm(10))
    assert "서해선" in text and "10:28 도착 · 28분 · 환승 없음" in text, text
    assert "수인분당선" in run(p, "서현", "홍대입구", hm(9))
    # 이름만 같고 다른 곳이면 고르게 한다. 환승역이면 함께 쓴다.
    for name in ("신촌", "양평"):
        try:
            resolve(p, name, None, "출발")
            raise AssertionError(f"{name}: 서로 다른 역이라 골라야 함")
        except PlaceError as e:
            assert len(e.candidates) == 2, e.candidates
    assert len(resolve(p, "왕십리", None, "출발")) == 4


def test_walk_does_not_hop_through_bus_stop():
    """버스 정류소를 징검다리로 써서 역 사이 공식 환승시간보다 빨리 갈아타지 않는다."""
    tt = Timetable(transfer_buffer=60)
    tt.add_route(Route("R1", ["9:P", "9:X"], make_trips(480, 480, 60, [0, 5])))
    tt.add_route(Route("R2", ["2:X", "2:Q"], make_trips(487, 499, 6, [0, 5])))     # 08:07, 08:13, 08:19
    tt.add_footpath("9:X", "2:X", 300)
    tt.add_footpath("9:X", "B:1", 50)
    tt.add_footpath("B:1", "2:X", 50)
    t, segs = search(tt, ["9:P"], ["2:Q"], hm(8))
    assert t == hm(8, 18) and ("walk", "9:X", "2:X", 300) in segs, segs


# ---------- 시간표 표기 (자정, 빈 값) ----------
def test_timetable_time_parsing():
    from load_seoul import parse_hms, unwrap_midnight
    assert parse_hms("00:00:00") is None and parse_hms("") is None
    assert parse_hms("24:10:00") == 24 * 3600 + 600          # 자정 이후는 24시 이상 표기
    # 한 운행이 자정을 넘을 때(예: 23:50 → 00:10) 0~12시 시각을 +24시간
    stops = [(23 * 3600 + 3000, 23 * 3600 + 3000, "9:A"), (600, 600, "9:B")]
    out = unwrap_midnight(stops)
    assert [a for a, _, _ in out] == [23 * 3600 + 3000, 24 * 3600 + 600]
    # 자정을 넘지 않는 이른 아침 운행은 그대로
    morning = [(5 * 3600, 5 * 3600, "9:A"), (5 * 3600 + 600, 5 * 3600 + 600, "9:B")]
    assert unwrap_midnight(morning) == morning


# ---------- 실시간 매칭·추정 표시·CLI ----------
def test_subway_route_prefix_mapping():
    from realtime import subway_route_prefix
    assert subway_route_prefix("1005", "상행") == "5호선 UP"
    assert subway_route_prefix("1009", "하행") == "9호선 DOWN"
    assert subway_route_prefix("9999", "상행") is None      # 모르는 호선
    assert subway_route_prefix("1001", "") is None           # 방향 없음


def test_parse_subway_realtime_keeps_subway_id():
    import json
    body = json.dumps({"errorMessage": {"code": "INFO-000"},
                       "realtimeArrivalList": [{"statnNm": "당산", "trainLineNm": "2호선",
                                                "updnLine": "내선", "barvlDt": "60",
                                                "arvlMsg2": "1분후", "subwayId": "1002"}]})
    item = parse_subway_realtime(body)[0]
    assert item.subway_id == "1002" and item.eta_sec == 60


def test_live_etas_uses_fake_fetch_and_reports_failures():
    from realtime import live_etas
    xml = ("<root><itemList><arsId>24001</arsId><stNm>강남역</stNm>"
           "<busRouteId>100100118</busRouteId><rtNm>360</rtNm>"
           "<exps1>180</exps1><arrmsg1>3분후</arrmsg1><isLast1>0</isLast1></itemList></root>")

    etas, notes = live_etas(None, ["B:24001"], ["100100118"], [],
                            fetch_bus=lambda rid: xml, fetch_subway=None)
    assert notes == [] and len(etas) == 1
    assert etas[0].stop_id == "B:24001" and etas[0].eta_sec == 180

    def no_key(rid):
        raise RuntimeError("SEOUL_BUS_KEY 없음")

    etas, notes = live_etas(None, ["B:24001"], ["100100118"], [], fetch_bus=no_key)
    assert etas == [] and any("버스 실시간 생략" in n for n in notes)


def test_format_plan_marks_estimated_bus():
    from planner import Plan
    names = {"B:24001": "강남역", "B:24010": "역삼역"}
    plan = Plan("fastest", 30000, [("ride", "100100118", "B:24001", "B:24010", 28800, 30000)],
                [("bus", "B:24010", "B:24010", 1)])
    tagged = format_plan(plan, names, estimated={"100100118"})
    plain = format_plan(plan, names, estimated=())
    assert "(배차 추정)" in tagged and "(배차 추정)" not in plain


def test_find_bus_stops_partial_and_spaces():
    from stations import find_bus_stops
    names = {"B:24001": "강남역 정류소", "B:24002": "역삼역", "9:4132": "9호선 강남"}
    hits = find_bus_stops("강남 역", names)
    assert [sid for sid, _ in hits] == ["B:24001"]   # 지하철역은 제외


def test_resolve_multi_line_station_and_ambiguous_bus():
    from app import resolve
    from planner import Planner
    from raptor import Timetable
    names = {"2:0237": "2호선 당산", "9:0237": "9호선 당산",
             "B:11111": "강남 정류소 A", "B:22222": "강남 정류소 B"}
    p = Planner(Timetable(), names, 4)
    assert sorted(resolve(p, "당산", None, "출발")) == ["2:0237", "9:0237"]
    assert resolve(p, "당산", "9:0237", "출발") == ["9:0237"]
    try:
        resolve(p, "강남", None, "출발")
        raise AssertionError("버스 후보가 여럿이면 종료해야 함")
    except PlaceError as e:
        assert "후보가 여러 개" in str(e)


def test_parse_depart_hhmm():
    from app import parse_depart
    assert parse_depart("08:05") == 8 * 3600 + 300
    assert 0 <= parse_depart("now") < 86400


def test_run_end_to_end_real_data():
    from app import build_planner, parse_depart, run
    p = build_planner()
    text = run(p, "석촌고분", "홍대입구", parse_depart("08:00"))
    assert "출발 석촌고분" in text.split("\n")[0]
    assert "[가장 빠름" in text or "경로 없음" in text


# ---------- 9호선 2·3단계 좌표 (호선·역명 매칭) ----------
def test_line9_coords_real_file_matches_timetable():
    from app import FILES, build_planner
    from stations import load_station_coords_by_name
    p = build_planner()
    coords, missing = load_station_coords_by_name(FILES["line9_coords"], p.names)
    assert missing == [], missing
    assert len(coords) == 13
    sid = next(s for s in coords if p.names[s] == "9호선 석촌고분")
    lat, lon = coords[sid]
    assert 37.4 < lat < 37.6 and 127.0 < lon < 127.2   # 서울 송파구 범위


def test_line9_coords_unmatched_names_reported():
    import tempfile
    from stations import load_station_coords_by_name
    text = "연번,호선,역번호,역명,위도,경도,데이터기준일자\n1,9,999,없는역역,37.5,127.0,2026-01-31\n"
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
        f.write(text)
        path = f.name
    try:
        coords, missing = load_station_coords_by_name(Path(path), {"9:4132": "9호선 석촌고분"})
    finally:
        os.unlink(path)
    assert coords == {} and missing == ["9호선 없는역"]


# ---------- 웹 API (web.py) ----------
def test_web_api_ok_ambiguous_and_bad_input():
    import types
    from app import build_planner
    from web import Handler
    stub = types.SimpleNamespace(planner=build_planner())
    api = lambda **q: Handler.route_api(stub, {k: [v] for k, v in q.items()})
    ok = api(**{"from": "석촌고분", "to": "홍대입구", "time": "08:00"})
    assert ok["ok"] and "08:48 도착" in ok["text"]
    amb = api(**{"from": "홍대", "to": "석촌고분", "time": "08:00"})
    assert not amb["ok"] and amb["side"] == "from" and len(amb["candidates"]) > 1
    picked = api(**{"from": "홍대", "to": "석촌고분", "time": "08:00", "from_id": "2:0239"})
    assert picked["ok"]
    assert not api(**{"from": "", "to": "홍대입구", "time": "08:00"})["ok"]
    assert not api(**{"from": "석촌고분", "to": "홍대입구", "time": "25xx"})["ok"]


# ---------- 동시 요청·실시간 키 없음 ----------
def test_concurrent_plans_match_serial_result():
    from concurrent.futures import ThreadPoolExecutor
    from app import build_planner, parse_depart, resolve
    p = build_planner()
    o = resolve(p, "석촌고분", None, "출발")
    d = resolve(p, "홍대입구", None, "도착")
    dep = parse_depart("08:00")
    serial = p.plan(o, d, dep).fastest.arrival
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda _: p.plan(o, d, dep).fastest.arrival, range(32)))
    assert all(r == serial for r in results), (serial, set(results))
    assert p.tt.safety == 1.0


def test_run_realtime_without_keys_still_routes():
    import os
    from app import build_planner, parse_depart, run
    old = {k: os.environ.pop(k, None) for k in ("SEOUL_BUS_KEY", "SEOUL_OPEN_KEY")}
    try:
        text = run(build_planner(), "석촌고분", "홍대입구", parse_depart("08:00"), realtime=True)
    finally:
        for k, v in old.items():
            if v is not None:
                os.environ[k] = v
    assert "08:48 도착" in text and "실시간 반영: 0건" in text
    assert "SEOUL_OPEN_KEY" in text  # 키가 없다는 안내가 나와야 함


# ---------- 화면에 보여줄 경로 고르기 ----------
def test_options_show_direct_route_next_to_faster_transfer():
    tt = Timetable(transfer_buffer=60)
    tt.add_route(Route("2호선 OUT 완행", ["2:A", "2:B", "2:C", "2:D"], make_trips(480, 480, 60, [0, 2, 20, 40])))
    tt.add_route(Route("9호선 DOWN 급행", ["2:B", "2:D"], make_trips(485, 485, 60, [0, 10])))
    names = {f"2:{x}": f"2호선 {x}역" for x in "ABCD"}
    res = Planner(tt, names).plan(["2:A"], ["2:D"], hm(8))
    assert [(p.label, p.arrival, p.rides) for p in res.options] == [
        ("가장 빠름", hm(8, 15), 2), ("환승 최소", hm(8, 40), 1)], res.options
    assert res.options[0].arrival == res.fastest.arrival
    text = format_plan(res.options[1], names)
    assert text == ("[환승 최소] 08:40 도착 · 40분 · 환승 없음\n"
                    "  2호선 B역 방면 (D역행): A역 08:00 → D역 08:40 (3정거장)"), text


def test_options_hide_much_slower_direct_route():
    tt = Timetable(transfer_buffer=60)
    tt.add_route(Route("2호선 OUT 완행", ["2:A", "2:B", "2:D"], make_trips(480, 480, 60, [0, 2, 90])))
    tt.add_route(Route("9호선 DOWN 급행", ["2:B", "2:D"], make_trips(485, 485, 60, [0, 10])))
    res = Planner(tt).plan(["2:A"], ["2:D"], hm(8))
    assert [p.label for p in res.options] == ["가장 빠름"]


def test_options_add_relaxed_transfer_when_different():
    tt = Timetable(transfer_buffer=60)
    tt.add_route(Route("R1", ["9:P", "9:X"], make_trips(480, 480, 60, [0, 6])))
    tt.add_route(Route("R2", ["9:X", "9:Q"], make_trips(487, 493, 6, [0, 5])))
    res = Planner(tt).plan(["9:P"], ["9:Q"], hm(8))
    assert [(p.label, p.arrival) for p in res.options] == [
        ("가장 빠름 · 환승 최소", hm(8, 12)), ("환승 여유", hm(8, 18))]


def test_seolleung_to_hongdae_real_data():
    from app import FILES, build_planner, run
    if not FILES["subway_csv"].exists():
        return
    p = build_planner()
    text = run(p, "선릉", "홍대입구", hm(16, 51))
    assert "17:37 도착" in text and "역삼 방면 (성수행)" in text and "OUT" not in text, text


# ---------- TAGO 내려받기 (응답은 흉내 낸 것) ----------
def test_fetch_tago_resumes_and_hides_key():
    import contextlib
    import io
    import json
    import tempfile
    from pathlib import Path
    from urllib.parse import parse_qs, urlparse
    import fetch_tago
    calls, limit = [], [3]

    def reply(body, code="00"):
        return io.BytesIO(json.dumps({"response": {"header": {"resultCode": code}, "body": body}}).encode())

    def opener(url, timeout):
        q = parse_qs(urlparse(url).query, keep_blank_values=True)
        assert q["serviceKey"] == ["SECRET+/="]
        if "SttnList" in url:
            page = int(q["pageNo"][0])       # 두 쪽으로 나뉜 목록
            rows = [{"subwayStationId": "A1", "subwayRouteName": "신분당선"}, {"subwayStationId": "B1", "subwayRouteName": "2호선"}]
            return reply({"items": {"item": rows[page - 1]}, "totalCount": 2})
        if len(calls) >= limit[0]:
            return reply({}, "22")
        calls.append((q["subwayStationId"][0], q["dailyTypeCode"][0], q["upDownTypeCode"][0]))
        return reply({"items": "", "totalCount": 0} if calls[-1][2] == "D" else {"items": {"item": [{"depTime": "053000"}]}, "totalCount": 1})

    with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as printed:
        out = Path(d) / "tago_raw"
        try:
            fetch_tago.run("SECRET+/=", out, ["01", "02"], opener=opener, pause=0)
            raise AssertionError("한도에서 멈춰야 함")
        except fetch_tago.Stop as e:
            assert "한도" in str(e)
        limit[0] = 99
        assert fetch_tago.run("SECRET+/=", out, ["01", "02"], opener=opener, pause=0) == (1, 4)   # 남은 것만
        assert calls == [("A1", "01", "U"), ("A1", "01", "D"), ("A1", "02", "U"), ("A1", "02", "D")]
        assert json.loads((out / "A1_01_U.json").read_text()) == [{"depTime": "053000"}]
        saved = "".join(f.read_text() for f in out.glob("*"))
        assert "SECRET" not in saved + printed.getvalue()
        assert fetch_tago.pack(out).exists()


if __name__ == "__main__":
    ok = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            ok += 1
            print("PASS", name)
    print(f"{ok} tests passed")
