"""경로 계획 파이프라인: 데이터 적재 → 실시간 보정 → 탐색(빠른 경로·안전 경로) → 결과 정리.

사용 예:
    planner = Planner.from_csv(subway_csv, transfer_csv, bus_defs=defs)
    result = planner.plan(["9:4132"], ["2:0239"], depart=8*3600,
                          realtime=[RealtimeEta("B:12390", "753", 180)])
    print(format_plan(result.fastest, planner.names))
"""
from __future__ import annotations

import threading

from dataclasses import dataclass

from bus_data import build_bus_routes
from geo import nearby_pairs
from raptor import Timetable, search
from realtime import override_next_departure

# 환승 여유(초). 같은 수단 안 환승은 60초, 수단이 바뀌면 더 넉넉히 잡는다. 값은 가정이며 조정 가능.
DEFAULT_BUFFERS = {
    ("subway", "subway"): 60,
    ("subway", "bus"): 180,
    ("bus", "subway"): 180,
    ("bus", "bus"): 240,
}
# 빠른 경로는 기본 여유, 안전 경로는 여유를 1.5배로 늘려 탐색한다.
SAFETY_LEVELS = (("fastest", 1.0), ("robust", 1.5))
NEAR_M = 300  # 이 거리 이내 정류소끼리는 도보 환승으로 연결 (가정)


def fmt(sec: int) -> str:
    day = "익일 " if sec >= 86400 else ""
    sec %= 86400
    return f"{day}{sec // 3600:02d}:{sec % 3600 // 60:02d}"


@dataclass
class Plan:
    label: str
    arrival: int
    segments: list


@dataclass
class PlanResult:
    fastest: Plan | None
    robust: Plan | None
    message: str = ""


class Planner:
    def __init__(self, tt: Timetable, names: dict[str, str] | None = None, max_rides: int = 4):
        self.tt = tt
        self.names = names or {}
        self.max_rides = max_rides
        # 배차간격이 추정치인 버스 노선 이름 (결과 표시용)
        self.estimated_names = {r.name for r in tt.routes if r.mode == "bus" and r.estimated}
        self._lock = threading.Lock()

    @classmethod
    def from_csv(cls, subway_csv, transfer_csv, daytype: str = "DAY", bus_defs=(),
                 bus_stop_names: dict[str, str] | None = None,
                 station_coords_csv=None,
                 stop_coords: dict[str, tuple[float, float]] | None = None,
                 extra_footpaths=(), mode_buffers: dict | None = None, max_rides: int = 4,
                 bus_stops_xlsx=None, bus_route_xlsx=None, bus_service_by_route=None,
                 bus_basic_xlsx=None, bus_service_xlsx=None, bus_route_id_xlsx=None,
                 station_name_coords_csvs=(), extra_stations_csv=None):
        from load_seoul import load as load_subway
        from stations import load_station_coords, load_station_coords_by_name
        from bus_stops import load_bus_stops
        from bus_routes import build_route_defs, load_route_stops
        from bus_service import load_service_2026, load_service_from_basic

        if bus_route_xlsx:
            # 운행 정보 우선순위: 직접 넣은 값 > 2026 노선 기본정보(공식 배차) > 2024 스냅샷(추정 배차)
            if bus_service_xlsx and bus_route_id_xlsx:
                service = load_service_2026(bus_service_xlsx, bus_route_id_xlsx)
            elif bus_basic_xlsx:
                service = load_service_from_basic(bus_basic_xlsx)
            else:
                service = {}
            service = {**service, **(bus_service_by_route or {})}
            bus_defs = list(bus_defs) + build_route_defs(load_route_stops(bus_route_xlsx), service)

        tt, codes = load_subway(subway_csv, transfer_csv, daytype=daytype, transfer_buffer=60)
        tt.mode_buffers = {**DEFAULT_BUFFERS, **(mode_buffers or {})}
        names = {sid: f"{line}호선 {name}" for (line, name), sids in codes.items() for sid in sids}
        # 시간표가 없는 노선의 역: 이름과 좌표만 있다. 열차 경로는 없고, 버스·도보로만 이어진다.
        extra_coords = {}
        if extra_stations_csv:
            from stations import load_extra_stations
            for line, name, lat, lon in load_extra_stations(extra_stations_csv):
                sid = f"X:{line}:{name}"
                names.setdefault(sid, f"{line} {name}")
                extra_coords[sid] = (lat, lon)
        if bus_stops_xlsx:
            bus_coords, bus_names = load_bus_stops(bus_stops_xlsx)
            names.update(bus_names)
            stop_coords = {**bus_coords, **(stop_coords or {})}

        for route in build_bus_routes(list(bus_defs), daytype):
            tt.add_route(route)
            for s in route.stops:
                names.setdefault(s, s)
        names.update(bus_stop_names or {})

        for a, b, secs in extra_footpaths:
            tt.add_footpath(a, b, secs)

        # 버스 정류소와 지하철역을 도보로 잇는다. 지하철끼리는 공식 환승 CSV만 쓴다 (임의 도보 연결 금지).
        coords = {**(load_station_coords(station_coords_csv) if station_coords_csv else {})}
        for path in station_name_coords_csvs:  # 호선·역명으로 맞추는 좌표 (예: 9호선 2·3단계)
            found, _missing = load_station_coords_by_name(path, names)
            coords.update(found)
        coords.update(extra_coords)
        coords.update(stop_coords or {})
        for a, b, secs in nearby_pairs(coords, NEAR_M):
            if a.startswith("B:") or b.startswith("B:"):
                tt.add_footpath(a, b, secs)
        return cls(tt, names, max_rides)

    def find_station(self, query: str) -> list[tuple[str, str]]:
        """역 선택용 후보 목록 (정류소 ID, 표시 이름)."""
        from stations import find_stations
        return find_stations(query, self.names)

    # ---------- 실시간 보정 ----------
    def _apply_realtime(self, realtime, now: int) -> dict:
        saved: dict[int, tuple] = {}
        for rt in realtime or ():
            for ridx, j in self.tt.stop_routes.get(rt.stop_id, ()):
                route = self.tt.routes[ridx]
                # 버스는 ROUTE_ID(key)로, 지하철은 노선 이름 앞부분으로 맞춘다 ("202"가 "2022"에 붙지 않도록)
                if not (rt.route_prefix == route.key
                        or route.name == rt.route_prefix
                        or route.name.startswith(rt.route_prefix + " ")):
                    continue
                if id(route) not in saved:
                    saved[id(route)] = (route, list(route.trips))
                override_next_departure(route, j, now, rt.eta_sec)
        return saved

    @staticmethod
    def _restore(saved: dict) -> None:
        for route, trips in saved.values():
            route.trips = trips
            route.prepare()

    # ---------- 계획 ----------
    def plan(self, origins: list[str], dests: list[str], depart: int, realtime=()) -> PlanResult:
        """실시간 정보는 '지금 출발'일 때만 의미가 있다. 탐색 후 원래 운행표로 되돌린다.

        탐색 중에 tt.safety와 운행표를 바꾸므로, 웹 서버처럼 여러 스레드가 부를 때를 위해 잠근다.
        """
        with self._lock:
            return self._plan_locked(origins, dests, depart, realtime)

    def _plan_locked(self, origins, dests, depart, realtime):
        saved = self._apply_realtime(realtime, depart)
        found = {}
        try:
            for label, safety in SAFETY_LEVELS:
                self.tt.safety = safety
                found[label] = search(self.tt, list(origins), list(dests), depart, self.max_rides)
        finally:
            self.tt.safety = 1.0
            self._restore(saved)

        def make(label):
            r = found[label]
            return Plan(label, r[0], r[1]) if r else None

        fastest = make("fastest")
        message = "" if fastest else self._diagnose(origins, depart)
        return PlanResult(fastest, make("robust"), message)

    def _diagnose(self, origins: list[str], depart: int) -> str:
        first = last = None
        for s in origins:
            w = self.tt.stop_service_window(s)
            if w:
                first = w[0] if first is None else min(first, w[0])
                last = w[1] if last is None else max(last, w[1])
        if first is None:
            return "출발 정류장의 운행 정보가 없습니다."
        if depart > last:
            return f"막차가 지났습니다 (막차 {fmt(last)})."
        if depart < first:
            return f"첫차 전입니다 (첫차 {fmt(first)})."
        return "운행 시간 안인데 경로를 찾지 못했습니다. 데이터 범위를 확인하세요."


def format_plan(plan: Plan | None, names: dict[str, str], estimated=()) -> str:
    """estimated: 배차를 추정한 버스 노선 이름 모음. 해당 구간에 '(배차 추정)'을 붙인다."""
    if plan is None:
        return "경로 없음"
    lines = [f"[{plan.label}] 도착 {fmt(plan.arrival)}"]
    for seg in plan.segments:
        if seg[0] == "ride":
            _, name, frm, to, dep, arr = seg
            tag = " (배차 추정)" if name in estimated else ""
            lines.append(f"  승차 {name}{tag}: {names.get(frm, frm)} {fmt(dep)} → {names.get(to, to)} {fmt(arr)}")
        else:
            _, frm, to, w = seg
            lines.append(f"  도보 {names.get(frm, frm)} → {names.get(to, to)} {w}초")
    return "\n".join(lines)
