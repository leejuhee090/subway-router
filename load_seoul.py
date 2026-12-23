"""서울교통공사 열차운행시각표 CSV + 환승 소요시간 CSV → Timetable 변환.

실제 다운로드 파일(기준 20260901)에서 확인한 사항:
- 인코딩 cp949
- 열 이름: 고유번호, 호선, 역사코드, 역사명, 주중주말, 방향, 급행여부, 열차코드, 열차도착시간, 열차출발시간, 출발역, 도착역
- 시각 형식 HH:MM:SS, 첫 정차역은 도착시간이 비어 있고 마지막 정차역은 출발시간이 비어 있음
- 환승 CSV: 호선, 환승역명, 환승노선("9호선" 형식), 환승거리, 환승소요시간 ("MM:SS")
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from pathlib import Path

from raptor import Route, Timetable, Trip

ENCODING = "cp949"
# 환승 CSV에서 옛 표기로 적힌 노선
TRANSFER_LINE = {("수서", "국철"): "수인분당선", ("석계", "경원선"): "1호선"}


def parse_hms(s: str | None) -> int | None:
    """'HH:MM:SS' → 초. 빈 값과 '00:00:00'은 시각 없음(None)으로 본다.
    실제 자정 이후 열차는 24:xx 표기이고, 00:00:00은 코레일 구간 등에서 빈 값을 채운 자리표시자다."""
    s = (s or "").strip()
    if not s or s in ("00:00:00", "00:00"):
        return None
    p = [int(x) for x in s.split(":")]
    return p[0] * 3600 + p[1] * 60 + (p[2] if len(p) > 2 else 0)


def unwrap_midnight(stops: list) -> list:
    """자정을 넘는 열차: 다음날 0~12시 표기를 +24시간으로 옮긴다 (예: 23:50 → 00:10 이면 00:10 → 24:10).

    stops = [(도착초, 출발초, 정류소ID), ...]. 한 운행의 시각 범위가 12시간을 넘으면 자정을 넘긴 것으로 본다.
    """
    lo = min(min(a, d) for a, d, _ in stops)
    hi = max(max(a, d) for a, d, _ in stops)
    if hi - lo <= 12 * 3600:
        return stops
    fix = lambda t: t + 86400 if t < 12 * 3600 else t  # noqa: E731
    out = [(fix(a), fix(d), s) for a, d, s in stops]
    return sorted(out, key=lambda x: (x[0], x[1]))


def read_csv(path: Path) -> list[dict]:
    return list(csv.DictReader(io.StringIO(Path(path).read_bytes().decode(ENCODING))))


def load(timetable_csv: Path, transfer_csv: Path, daytype: str = "DAY",
         transfer_buffer: int = 60, include_express: bool = True, korail_paths=()):
    """반환: (Timetable, codes) — codes[(호선, 역사명)] = {정류장ID, ...}. 정류장ID = '호선:역사코드'.

    korail_paths가 있으면 코레일 노선도 함께 넣는다 (load_korail 참고, 정류장ID = 'K:호선:역명').
    """
    trains: dict[tuple, list] = defaultdict(list)
    codes: dict[tuple, set] = defaultdict(set)

    for r in read_csv(timetable_csv):
        if r["주중주말"] != daytype:
            continue
        if not include_express and r["급행여부"] == "1":
            continue
        dep = parse_hms(r["열차출발시간"])
        arr = parse_hms(r["열차도착시간"])
        arr = dep if arr is None else arr
        dep = arr if dep is None else dep
        if arr is None:
            continue
        line, sid = r["호선"], f"{r['호선']}:{r['역사코드']}"
        codes[(line, r["역사명"])].add(sid)
        trains[(line, r["방향"], r["급행여부"], r["열차코드"])].append((arr, dep, sid))

    # 같은 정차 순서를 가진 열차끼리 하나의 노선(Route)으로 묶는다
    patterns: dict[tuple, list[Trip]] = defaultdict(list)
    for (line, direction, express, _code), stops in trains.items():
        stops = unwrap_midnight(stops)
        stops.sort(key=lambda x: (x[0], x[1]))
        seq = tuple(s for _, _, s in stops)
        if len(seq) < 2:
            continue
        patterns[(line, direction, express, seq)].append(Trip([(a, d) for a, d, _ in stops]))

    tt = Timetable(transfer_buffer=transfer_buffer)
    for (line, direction, express, seq), trip_list in patterns.items():
        kind = "급행" if express == "1" else "완행"
        tt.add_route(Route(f"{line}호선 {direction} {kind}", list(seq), trip_list))

    if korail_paths:
        from load_korail import assumed_transfers, load_korail
        for route in load_korail(korail_paths, daytype, codes):
            tt.add_route(route)
        for a, b, secs in assumed_transfers(codes):
            tt.add_footpath(a, b, secs)

    for r in read_csv(transfer_csv):
        name = r["환승역명"]
        a_line = r["호선"]
        b_line = TRANSFER_LINE.get((name, r["환승노선"]), r["환승노선"]).replace("호선", "")
        mm, ss = r["환승소요시간"].strip().split(":")
        secs = int(mm) * 60 + int(ss)
        for a in codes.get((a_line, name), ()):
            for b in codes.get((b_line, name), ()):
                tt.add_footpath(a, b, secs)

    return tt, codes
