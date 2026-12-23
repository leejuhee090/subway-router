#!/usr/bin/env python3
"""경로 찾기 명령줄 도구. 출발지·도착지는 역 또는 버스 정류소 이름으로 고른다 (공공 데이터만 사용).

예:
  python3 app.py --from 석촌고분 --to 홍대입구 --time 08:00
  python3 app.py --from 당산 --from-id 2:0237 --to 홍대입구 --time 18:30
  python3 app.py --from 잠실역 --to 홍대입구 --time now --realtime   (실시간은 본인 키 필요)

이름이 여러 개로 잡히면 목록을 보여주고 종료한다. 그 ID를 --from-id / --to-id로 다시 지정한다.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from planner import Planner, fmt, format_plan, short_name
from realtime import live_etas
from stations import find_bus_stops

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
FILES = {
    "subway_csv": DATA / "raw_20260901" / "subway_timetable_20260901.csv",
    "transfer_csv": DATA / "raw_transfer" / "transfer_distance_time.csv",
    "station_csv": DATA / "raw_station_coords" / "station_coords.csv",
    "bus_stops": DATA / "raw_bus_stops" / "bus_stops_20261102.xlsx",
    "bus_routes": DATA / "raw_bus_routes" / "route_stops_20261102.xlsx",
    "bus_service": DATA / "raw_bus_service_20261102" / "basic_20261102.xlsx",
    "bus_route_id": DATA / "raw_bus_service_20261102" / "route_id_20261102.xlsx",
    "bus_basic": DATA / "raw_bus_route_info" / "route_basic_2024-04.xlsx",   # 2026 파일이 없을 때만 쓴다
    "extra_stations": DATA / "raw_extra_stations" / "extra_stations.csv",
    "korail_suin": DATA / "raw_korail_20260901" / "suin_bundang_20260822.xlsx",
    "korail_weekday": DATA / "raw_korail_20260901" / "gyeongui_gyeongchun_seohae_weekday_20260901.xlsx",
    "korail_holiday": DATA / "raw_korail_20260901" / "gyeongui_gyeongchun_seohae_holiday_20260901.xlsx",
    "korail_gyeonggang": DATA / "raw_korail_20260901" / "gyeonggang_20260323.xlsx",
    "line9_coords": DATA / "raw_9line_coords" / "서울교통공사_9호선2_3단계_지하철역_위경도_좌표_20260131.csv",
}
KST = timezone(timedelta(hours=9))


def build_planner(files: dict[str, Path] = FILES, daytype: str = "DAY") -> Planner:
    """있는 파일만 쓴다. 버스 파일이 없으면 지하철만으로 계산한다."""
    def have(key):
        return files[key] if files[key].exists() else None

    return Planner.from_csv(
        files["subway_csv"], files["transfer_csv"], daytype=daytype,
        station_coords_csv=have("station_csv"),
        bus_stops_xlsx=have("bus_stops"),
        bus_route_xlsx=have("bus_routes"),
        bus_basic_xlsx=have("bus_basic"),
        bus_service_xlsx=have("bus_service"),
        bus_route_id_xlsx=have("bus_route_id"),
        extra_stations_csv=have("extra_stations"),
        korail_xlsx=[p for k, p in files.items() if k.startswith("korail_") and p.exists()],
        station_name_coords_csvs=[files["line9_coords"]] if files["line9_coords"].exists() else [],
    )


def parse_depart(text: str, now: datetime | None = None) -> int:
    """'08:00' → 28800초. 'now'는 지금(한국 시간) 기준."""
    if text == "now":
        now = now or datetime.now(KST)
        return now.hour * 3600 + now.minute * 60 + now.second
    h, m = text.split(":")
    return int(h) * 3600 + int(m) * 60


class PlaceError(Exception):
    """출발·도착 이름을 하나로 정하지 못했을 때. candidates: [(정류소 ID, 표시 이름)]."""

    def __init__(self, message: str, candidates: list[tuple[str, str]] | None = None):
        super().__init__(message)
        self.candidates = candidates or []


def resolve(planner: Planner, query: str, given_id: str | None, label: str) -> list[str]:
    """이름 → 정류소 ID 목록. 같은 이름의 지하철역(여러 호선)은 모두 출발·도착으로 쓴다.
    그 밖의 여러 후보는 PlaceError로 목록을 돌려주고, 호출자가 ID를 고르게 한다."""
    flag = "--from-id" if label == "출발" else "--to-id"
    if given_id:
        if given_id not in planner.names:
            raise PlaceError(f"{label}: 정류소 ID '{given_id}'를 찾을 수 없습니다.")
        return [given_id]
    cands = planner.find_station(query) + find_bus_stops(query, planner.names)
    if not cands:
        raise PlaceError(f"{label}: '{query}'에 해당하는 역·정류소가 없습니다.")
    if len(cands) == 1:
        return [cands[0][0]]
    # 이름이 정확히 같은 지하철역이 있으면 그 역들(여러 호선 환승역 포함)을 쓴다.
    # 같은 이름의 버스 정류소는 무시한다. 버스 정류소를 쓰려면 --from-id / --to-id 로 지정.
    q = query.replace(" ", "")
    exact_subway = [(sid, disp) for sid, disp in cands
                    if not sid.startswith("B:") and _plain_name(disp) == q]
    if exact_subway and not _split_places(planner, [sid for sid, _ in exact_subway]):
        return [sid for sid, _ in exact_subway]
    cands = exact_subway or cands
    lines = "\n".join(f"  {sid}  {disp}" for sid, disp in cands)
    raise PlaceError(f"{label}: '{query}' 후보가 여러 개입니다. {flag} 로 하나를 고르세요.\n{lines}", cands)


def _plain_name(disp: str) -> str:
    """'9호선 석촌고분' → '석촌고분', '석촌고분역 (24178)' → '석촌고분역'."""
    name = re.sub(r"\s*\(\d+\)$", "", disp)
    return short_name(name).replace(" ", "")


def _split_places(planner: Planner, sids: list[str]) -> bool:
    """이름만 같고 서로 다른 곳인지 (예: 2호선 신촌과 경의중앙선 신촌). 환승 통로로 이어지지 않으면 다른 곳이다."""
    return any(sid[0] in "KX" and not any(nb in sids for nb, _ in planner.tt.footpaths.get(sid, ()))
               for sid in sids) if len(sids) > 1 else False


def run(planner: Planner, src: str, dst: str, depart: int, *, src_id=None, dst_id=None,
        realtime: bool = False, fetch_bus=None, fetch_subway=None) -> str:
    origins = resolve(planner, src, src_id, "출발")
    dests = resolve(planner, dst, dst_id, "도착")
    etas, notes = [], []
    if realtime:
        bus_routes = sorted({r.key for r in planner.tt.routes
                             if r.mode == "bus" and set(r.stops) & set(origins)})
        subway_names = sorted({planner.names[s].split("호선 ", 1)[-1] for s in origins
                               if not s.startswith("B:") and s in planner.names})
        etas, notes = live_etas(planner, origins, bus_routes, subway_names, fetch_bus, fetch_subway)

    result = planner.plan(origins, dests, depart, realtime=etas)
    text = describe(planner, src, dst, origins, dests, depart, result)
    if realtime:
        text += "".join(f"\n{line}" for line in [f"실시간 반영: {len(etas)}건", *(f"※ {n}" for n in notes)])
    return text


def describe(planner: Planner, src: str, dst: str, origins, dests, depart: int, result) -> str:
    """계산 결과를 화면용 텍스트로 바꾼다 (docs/engine.js의 describe와 같은 글자)."""
    out = [f"출발 {src} ({', '.join(planner.names.get(s, s) for s in origins)})"
           f" → 도착 {dst} ({', '.join(planner.names.get(s, s) for s in dests)})",
           f"출발 시각 {fmt(depart)}"]
    estimated = planner.estimated_names
    if result.options:
        for p in result.options:
            out.append("")
            out.append(format_plan(p, planner.names, estimated))
    else:
        out.append("경로 없음")
    if result.fastest is None and any(s.startswith("X:") for s in origins + dests):
        out.append("※ 열차 시간표가 없는 역이 포함되어 열차 경로를 계산할 수 없습니다.")
    elif result.message:
        out.append(f"※ {result.message}")
    used_estimated = any(seg[0] == "ride" and seg[1] in estimated
                         for p in result.options for seg in p.segments)
    if used_estimated:
        out.append("※ 표시된 '(배차 추정)' 버스 구간은 2024년 노선 자료 기반 추정치입니다. 실제 시간표와 다를 수 있습니다.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="지하철·버스 경로 찾기 (공공 데이터)")
    ap.add_argument("--from", dest="src", required=True, help="출발 역 또는 정류소 이름")
    ap.add_argument("--to", dest="dst", required=True, help="도착 역 또는 정류소 이름")
    ap.add_argument("--from-id", help="출발 정류소 ID (예: 9:4132, B:24001)")
    ap.add_argument("--to-id", help="도착 정류소 ID")
    ap.add_argument("--time", default="now", help="출발 시각 HH:MM 또는 now (기본 now)")
    ap.add_argument("--realtime", action="store_true", help="실시간 도착 반영 (SEOUL_BUS_KEY, SEOUL_OPEN_KEY 필요)")
    args = ap.parse_args(argv)

    planner = build_planner()
    depart = parse_depart(args.time)
    try:
        print(run(planner, args.src, args.dst, depart, src_id=args.from_id, dst_id=args.to_id,
                  realtime=args.realtime))
    except PlaceError as e:
        print(e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
