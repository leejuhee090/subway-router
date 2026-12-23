"""지하철·버스 경로 탐색: RAPTOR 알고리즘.

- 방향 구분 없이 모든 노선을 같은 방식으로 탐색한다. 반대 방향 급행도 빠르면 자동으로 선택된다.
- 환승 횟수(라운드)별로 정류장 도착 최단시각을 갱신한다.
- 하차 후 다른 열차·버스를 탈 때는 (이전 수단 → 다음 수단)별 여유시간을 적용한다.
  여유시간에 safety 배수를 곱해 '안전 경로'를 찾을 수 있다.
- 도보 환승은 도보 소요시간 자체가 여유이므로 추가 여유를 두지 않는다.
"""
from __future__ import annotations

import bisect
import heapq
from collections import defaultdict
from dataclasses import dataclass, field

INF = float("inf")


@dataclass
class Trip:
    """운행 1회. times[j] = (도착초, 출발초), 정차 순서 j번째 정류장 기준.
    초는 자정 기준이며 24시 이상은 다음날 (예: 24:10 → 87000)."""
    times: list[tuple[int, int]]


@dataclass
class Route:
    """정차 순서가 같은 운행들의 묶음. mode는 'subway' 또는 'bus'."""
    name: str
    stops: list[str]
    trips: list[Trip] = field(default_factory=list)
    mode: str = "subway"
    key: str = ""      # 노선 고유 키 (버스는 ROUTE_ID). 실시간 매칭에 쓴다.
    estimated: bool = False   # 운행 정보(배차간격)가 추정치이면 True
    _order: list = field(default_factory=list, repr=False)
    _deps: list = field(default_factory=list, repr=False)

    def prepare(self) -> None:
        """정류장별 출발시각 정렬 색인을 만든다 (이진 탐색용)."""
        self._order, self._deps = [], []
        for j in range(len(self.stops)):
            order = sorted(range(len(self.trips)), key=lambda t: self.trips[t].times[j][1])
            self._order.append(order)
            self._deps.append([self.trips[t].times[j][1] for t in order])

    def next_trip(self, j: int, t: int) -> int | None:
        """정류장 j에서 시각 t 이후(포함) 처음 출발하는 운행 인덱스. 없으면 None."""
        k = bisect.bisect_left(self._deps[j], t)
        return self._order[j][k] if k < len(self._order[j]) else None


class Timetable:
    def __init__(self, transfer_buffer: int = 60, mode_buffers: dict | None = None, safety: float = 1.0):
        self.routes: list[Route] = []
        self.stop_routes: dict[str, list[tuple[int, int]]] = defaultdict(list)  # 정류장 -> (노선, 정차순번)
        self.footpaths: dict[str, list[tuple[str, int]]] = defaultdict(list)    # 정류장 -> (이웃, 도보초)
        self.transfer_buffer = transfer_buffer              # 기본 여유(초)
        self.mode_buffers = dict(mode_buffers or {})        # {(이전수단, 다음수단): 여유초}
        self.safety = safety                                # 여유 배수 (1.0 = 빠른 경로)

    def buffer(self, from_mode: str, to_mode: str) -> int:
        base = self.mode_buffers.get((from_mode, to_mode), self.transfer_buffer)
        return int(round(base * self.safety))

    def add_route(self, route: Route) -> None:
        route.prepare()
        r = len(self.routes)
        self.routes.append(route)
        for j, s in enumerate(route.stops):
            self.stop_routes[s].append((r, j))

    def add_footpath(self, a: str, b: str, secs: int) -> None:
        self.footpaths[a].append((b, secs))
        self.footpaths[b].append((a, secs))

    def stop_service_window(self, stop: str) -> tuple[int, int] | None:
        """정류장의 (첫 출발초, 막차 출발초). 운행 정보가 없으면 None."""
        first = last = None
        for r, j in self.stop_routes.get(stop, []):
            deps = self.routes[r]._deps[j]
            if not deps:
                continue
            first = deps[0] if first is None else min(first, deps[0])
            last = deps[-1] if last is None else max(last, deps[-1])
        return None if first is None else (first, last)


def search(tt: Timetable, origins: list[str], dests: list[str], depart: int, max_rides: int = 4):
    """출발 정류장 집합 → 도착 정류장 집합 중 가장 빨리 도착하는 경로. 반환: (도착초, 구간 리스트) 또는 None."""
    options = search_options(tt, origins, dests, depart, max_rides)
    return options[0][:2] if options else None


def search_options(tt: Timetable, origins: list[str], dests: list[str], depart: int, max_rides: int = 4) -> list:
    """탑승 횟수별 최단 도착 경로 중, 더 많이 타는 만큼 더 빨리 도착하는 것만 모은다.

    반환: [(도착초, 구간 리스트, 상세 리스트), ...]. 빠른 순서이고, 뒤로 갈수록 늦지만 덜 갈아탄다.
    상세는 구간과 순서가 같다: 탑승이면 (수단, 다음 정차역, 종착역, 이동 정거장 수), 도보면 None.
    구간: ('walk', 출발역, 도착역, 도보초) / ('ride', 노선명, 승차역, 하차역, 출발초, 도착초)
    """
    # 라벨 = (도착초, 이유). 이유: ('start',) | ('walk', 앞역, 도보초) | ('ride', 노선, 운행, 승차순번, 승차역, 하차순번)
    cur: dict[str, tuple[int, tuple]] = {s: (depart, ("start",)) for s in origins}
    for s in origins:
        for nb, w in tt.footpaths.get(s, []):
            if depart + w < cur.get(nb, (INF, None))[0]:
                cur[nb] = (depart + w, ("walk", s, w))
    best = {s: v[0] for s, v in cur.items()}
    rounds = [cur]          # rounds[k] = 최대 k번 탑승했을 때의 정류장 라벨
    marked = set(cur)

    for _ in range(max_rides):
        prev = rounds[-1]
        cur = dict(prev)

        # 1) 이번 라운드에서 탐색할 노선: 표시된 정류장을 지나는 노선 중 가장 앞 정차역부터
        queue: dict[int, int] = {}
        for s in sorted(marked):  # 정렬해서 실행 순서를 고정한다 (set 순서에 따라 결과가 달라지지 않도록)
            for r, j in tt.stop_routes.get(s, []):
                if r not in queue or j < queue[r]:
                    queue[r] = j

        # 2) 노선을 따라가며 승차·하차 갱신
        new_marked: set[str] = set()
        for r, j0 in queue.items():
            route = tt.routes[r]
            trip = bj = bstop = None
            for j in range(j0, len(route.stops)):
                s = route.stops[j]
                if trip is not None:
                    arr = route.trips[trip].times[j][0]
                    if arr < best.get(s, INF):
                        cur[s] = (arr, ("ride", r, trip, bj, bstop, j))
                        best[s] = arr
                        new_marked.add(s)
                if s in prev:
                    t_prev, why = prev[s]
                    gap = tt.buffer(tt.routes[why[1]].mode, route.mode) if why[0] == "ride" else 0
                    nt = route.next_trip(j, t_prev + gap)
                    if nt is not None and (
                        trip is None or route.trips[nt].times[j][1] < route.trips[trip].times[j][1]
                    ):
                        trip, bj, bstop = nt, j, s

        # 3) 도보 환승: 이번 라운드에서 탑승으로 도착한 정류장에서 걷는다.
        #    도보로 닿는 곳도 시각 순서(같으면 정류장 이름 순)로 다시 넓혀서, 실행 순서와 무관하게 최단 도보 시각을 얻는다.
        heap = [(cur[s][0], s) for s in sorted(new_marked)]
        heapq.heapify(heap)
        while heap:
            t_s, s = heapq.heappop(heap)
            if t_s != cur[s][0]:
                continue  # 더 빠른 시각으로 이미 갱신된 항목
            root = s   # 걷기 시작한 정류장
            while cur[root][1][0] == "walk":
                root = cur[root][1][1]
            via_stop = s.startswith("B:") and not root.startswith("B:")
            for nb, w in tt.footpaths.get(s, []):
                if via_stop and not nb.startswith("B:"):
                    continue  # 역 → 버스 정류소 → 다른 역으로 걸어서 공식 환승시간을 건너뛰지 않는다
                if t_s + w < best.get(nb, INF):
                    cur[nb] = (t_s + w, ("walk", s, w))
                    best[nb] = t_s + w
                    new_marked.add(nb)
                    heapq.heappush(heap, (t_s + w, nb))

        rounds.append(cur)
        marked = new_marked
        if not marked:
            break

    # 4) 탑승 횟수(k)를 늘려 가며, 앞의 결과보다 빨라질 때만 후보로 남긴다
    options, best_t = [], INF
    for k, tau in enumerate(rounds):
        best_d = None
        for d in dests:
            if d in tau and tau[d][0] < best_t:
                best_t, best_d = tau[d][0], d
        if best_d is not None:
            options.append((best_t, *_trace(tt, rounds, k, best_d)))
    options.reverse()
    return options


def _trace(tt: Timetable, rounds: list, k: int, dest: str) -> tuple[list, list]:
    """라벨을 거꾸로 따라가 (구간 리스트, 상세 리스트)를 만든다."""
    segs: list[tuple] = []
    details: list = []
    s = dest
    while True:
        _, why = rounds[k][s]
        if why[0] == "start":
            break
        if why[0] == "walk":
            _, frm, w = why
            segs.append(("walk", frm, s, w))
            details.append(None)
            s = frm
        else:
            _, r, trip, bj, bstop, aj = why
            route = tt.routes[r]
            segs.append((
                "ride", route.name, bstop, s,
                route.trips[trip].times[bj][1], route.trips[trip].times[aj][0],
            ))
            details.append((route.mode, route.stops[bj + 1], route.stops[-1], aj - bj))
            s, k = bstop, k - 1
    segs.reverse()
    details.reverse()
    return segs, details
