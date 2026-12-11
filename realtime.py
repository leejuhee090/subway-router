"""실시간 도착정보: 파싱, 조회, 탐색 전 보정.

- 조회 함수는 환경변수의 본인 키가 있을 때만 동작한다 (없으면 RuntimeError).
  SEOUL_BUS_KEY  : 서울특별시 버스도착정보조회 (data.go.kr 15000314)
  SEOUL_OPEN_KEY : 서울 열린데이터광장 지하철 실시간 도착 (swopenapi)
- 파싱 필드명은 공공데이터포털 문서 기준. 실제 응답은 키 발급 후 확인해야 한다.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from raptor import Route, Trip


@dataclass
class BusEta:
    ars_id: str
    stop_name: str
    route_id: str
    route_name: str
    eta_sec: int | None      # 첫번째 도착예정 버스까지 남은 초
    msg: str
    last_bus: bool


@dataclass
class SubwayEta:
    station: str
    line: str
    direction: str
    eta_sec: int | None
    msg: str
    subway_id: str = ""     # 1001=1호선 … 1009=9호선 (서울 열린데이터 subwayId)


@dataclass
class RealtimeEta:
    """지금 시각 기준, 정류소에서 해당 노선의 다음 차량까지 남은 초.
    route_prefix: 버스는 ROUTE_ID, 지하철은 노선 이름 앞부분 (예: '2호선 IN')."""
    stop_id: str
    route_prefix: str
    eta_sec: int


# 서울 열린데이터 subwayId → 호선 번호 (1001~1009). 1~9호선만 쓴다.
SUBWAY_LINE_BY_ID = {f"100{i}": str(i) for i in range(1, 10)}
# 실시간 방향 → 시간표 방향 코드. 상행/하행은 UP/DOWN, 내선/외선은 IN/OUT으로 가정.
# 실제 노선별 대응은 검증 필요 (2호선 내선=IN 등).
SUBWAY_DIRECTION = {"상행": "UP", "하행": "DOWN", "내선": "IN", "외선": "OUT"}


def subway_route_prefix(subway_id: str, updn: str) -> str | None:
    line = SUBWAY_LINE_BY_ID.get(str(subway_id))
    d = SUBWAY_DIRECTION.get((updn or "").strip())
    if not line or not d:
        return None
    return f"{line}호선 {d}"


def eta_from_message(msg: str | None) -> int | None:
    """'3분후' → 180, '곧 도착' → 30. '출발대기' 등 시간을 알 수 없으면 None."""
    if not msg:
        return None
    m = re.search(r"(\d+)\s*분", msg)
    if m:
        return int(m.group(1)) * 60
    if "곧" in msg or "진입" in msg:
        return 30
    return None


def parse_seoul_bus_arrival(xml_text: str) -> list[BusEta]:
    root = ET.fromstring(xml_text)
    out = []
    for item in root.iter("itemList"):
        def g(tag: str) -> str:
            return (item.findtext(tag) or "").strip()
        exps = g("exps1")
        eta = int(exps) if exps.isdigit() and int(exps) > 0 else eta_from_message(g("arrmsg1"))
        out.append(BusEta(g("arsId"), g("stNm"), g("busRouteId"), g("rtNm"),
                          eta, g("arrmsg1"), g("isLast1") == "1"))
    return out


def parse_subway_realtime(json_text: str) -> list[SubwayEta]:
    data = json.loads(json_text)
    err = data.get("errorMessage") or {}
    code = str(err.get("code", "INFO-000"))
    if code not in ("INFO-000", ""):
        raise RuntimeError(f"지하철 실시간 API 오류: {code} {err.get('message', '')}")
    out = []
    for it in data.get("realtimeArrivalList") or []:
        b = str(it.get("barvlDt", ""))
        eta = int(b) if b.isdigit() else eta_from_message(it.get("arvlMsg2"))
        out.append(SubwayEta(it.get("statnNm", ""), it.get("trainLineNm", ""),
                             it.get("updnLine", ""), eta, it.get("arvlMsg2", ""),
                             str(it.get("subwayId", ""))))
    return out


def live_etas(planner, origin_stop_ids, bus_route_ids, subway_station_names,
              fetch_bus=None, fetch_subway=None):
    """출발 정류소와 노선에 맞는 실시간 ETA 목록과 경고 메시지를 돌려준다.

    키가 없거나 호출이 실패하면 해당 부분을 건너뛰고 경고만 남긴다 (경로 계산은 계속한다).
    fetch_bus(route_id) → XML 문자열, fetch_subway(station) → JSON 문자열 (테스트 때 바꿔 끼운다).
    """
    fetch_bus = fetch_bus or fetch_seoul_bus_arrival
    fetch_subway = fetch_subway or fetch_subway_realtime
    etas: list[RealtimeEta] = []
    notes: list[str] = []
    stops = set(origin_stop_ids)

    for rid in bus_route_ids:
        try:
            items = parse_seoul_bus_arrival(fetch_bus(rid))
        except RuntimeError as e:
            notes.append(f"버스 실시간 생략 ({rid}): {e}")
            continue
        for it in items:
            sid = f"B:{it.ars_id}"
            if sid in stops and it.eta_sec is not None:
                etas.append(RealtimeEta(sid, it.route_id, it.eta_sec))

    for name in subway_station_names:
        try:
            items = parse_subway_realtime(fetch_subway(name))
        except RuntimeError as e:
            notes.append(f"지하철 실시간 생략 ({name}): {e}")
            continue
        for it in items:
            prefix = subway_route_prefix(it.subway_id, it.direction)
            if not prefix or it.eta_sec is None:
                continue
            line = prefix.split("호선")[0]
            for sid, disp in planner.names.items():
                if disp == f"{line}호선 {it.station}" and sid in stops:
                    etas.append(RealtimeEta(sid, prefix, it.eta_sec))
    return etas, notes


def _get(url: str, timeout: int = 15) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read().decode("utf-8")


def fetch_seoul_bus_arrival(route_id: str, key: str | None = None) -> str:
    key = key or os.environ.get("SEOUL_BUS_KEY")
    if not key:
        raise RuntimeError("SEOUL_BUS_KEY 환경변수가 없습니다 (본인 인증키 필요).")
    q = urllib.parse.urlencode({"serviceKey": key, "busRouteId": route_id})
    return _get(f"http://ws.bus.go.kr/api/rest/arrive/getArrInfoByRouteAll?{q}")


def fetch_subway_realtime(station: str, key: str | None = None) -> str:
    key = key or os.environ.get("SEOUL_OPEN_KEY")
    if not key:
        raise RuntimeError("SEOUL_OPEN_KEY 환경변수가 없습니다 (본인 인증키 필요).")
    url = (f"http://swopenapi.seoul.go.kr/api/subway/{key}/json/realtimeStationArrival/0/5/"
           f"{urllib.parse.quote(station)}")
    return _get(url)


def override_next_departure(route: Route, j: int, now: int, eta_sec: int) -> bool:
    """실시간 도착 예정(now + eta_sec)을 정류장 j에서 다음 운행에 반영한다.

    다음 예정 운행 하나만 옮기고, 그 뒤 운행은 원래 배차를 유지한다.
    """
    idx = route.next_trip(j, now)
    if idx is None:
        return False
    dep = route.trips[idx].times[j][1]
    delta = (now + eta_sec) - dep
    trips = list(route.trips)
    trips[idx] = Trip([(a + delta, d + delta) for a, d in route.trips[idx].times])
    route.trips = trips
    route.prepare()
    return True
