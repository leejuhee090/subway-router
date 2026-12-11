"""버스 노선 데이터와 배차간격 기반 운행표 생성.

버스는 공개 시간표가 없다. 그래서 다음으로 운행표를 만든다.
- 첫차·막차·배차간격: 국토부 TAGO 노선정보 (data.go.kr 15098529)
- 정류소 순서와 정류소 간 소요시간: TAGO 경유정류소 API 또는 파일 (아직 미확보)
처음 탈 버스는 실시간 도착정보로 보정하고(realtime.py), 이후 버스는 배차간격으로 추정한다.

BusRouteDef JSON 형식 (파일로 관리할 때):
[{"route_id": "...", "name": "753", "stops": ["B:12390", ...], "offsets_sec": [0, 95, ...],
  "service": {"DAY": {"first": "0600", "last": "2230", "headway": 12}, "SAT": {...}, "END": {...}}}]
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from raptor import Route, Trip


@dataclass
class BusService:
    first_min: int     # 자정 기준 분 (06:00 → 360)
    last_min: int      # 막차 출발 분 (22:30 → 1350)
    headway_min: int
    estimated: bool = False   # 배차간격을 추정했으면 True (파일에 없던 값)


@dataclass
class BusRouteDef:
    route_id: str
    name: str
    stops: list[str]
    offsets_sec: list[int]           # 첫 정류소 출발 기준, 각 정류소 도착까지 초 (stops와 길이 같음)
    service: dict[str, BusService]   # DAY / SAT / END


def hhmm_to_min(s: str) -> int:
    s = s.strip()
    return int(s[:2]) * 60 + int(s[2:4])


def expand_trips(defn: BusRouteDef, daytype: str) -> list[Trip]:
    """첫차~막차 사이를 배차간격으로 잘라 운행 목록을 만든다. 정차시간은 0으로 둔다."""
    svc = defn.service.get(daytype)
    if svc is None or svc.headway_min <= 0:
        return []
    trips = []
    t = svc.first_min
    while t <= svc.last_min:
        base = t * 60
        trips.append(Trip([(base + o, base + o) for o in defn.offsets_sec]))
        t += svc.headway_min
    return trips


def build_bus_routes(defs: list[BusRouteDef], daytype: str) -> list[Route]:
    routes = []
    for d in defs:
        trips = expand_trips(d, daytype)
        if trips and len(d.offsets_sec) == len(d.stops):
            estimated = any(s.estimated for s in d.service.values())
            routes.append(Route(name=d.name, stops=list(d.stops), trips=trips, mode="bus",
                                key=d.route_id, estimated=estimated))
    return routes


def parse_tago_route_info(xml_text: str) -> dict[str, str]:
    """TAGO 노선정보(item) → {필드: 값}. 응답 구조는 키 발급 후 확인 필요."""
    root = ET.fromstring(xml_text)
    item = next(root.iter("item"), None)
    if item is None:
        return {}
    keys = ("startvehicletime", "endvehicletime", "intervaltime", "intervalsattime", "intervalsuntime")
    return {k: (item.findtext(k) or "").strip() for k in keys}


def service_from_tago(info: dict[str, str]) -> dict[str, BusService]:
    """TAGO 필드 → 요일별 운행 정보. 값이 빠진 요일은 제외한다."""
    out = {}
    if not info:
        return out
    first, last = info.get("startvehicletime", ""), info.get("endvehicletime", "")
    if not (first and last):
        return out
    for daytype, key in (("DAY", "intervaltime"), ("SAT", "intervalsattime"), ("END", "intervalsuntime")):
        h = info.get(key, "")
        if h.isdigit() and int(h) > 0:
            out[daytype] = BusService(hhmm_to_min(first), hhmm_to_min(last), int(h))
    return out


def load_route_defs(path: Path) -> list[BusRouteDef]:
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    defs = []
    for r in rows:
        service = {
            k: BusService(hhmm_to_min(v["first"]), hhmm_to_min(v["last"]), int(v["headway"]))
            for k, v in r.get("service", {}).items()
        }
        defs.append(BusRouteDef(r["route_id"], r["name"], list(r["stops"]),
                                list(r["offsets_sec"]), service))
    return defs
