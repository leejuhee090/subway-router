#!/usr/bin/env python3
"""브라우저용 데이터 생성: 공공데이터 원본 → docs/data/data.json (서버 없이 계산하기 위한 파일).

  python3 export_web_data.py            # docs/data/data.json 생성
  python3 export_web_data.py --cases 300  # 자바스크립트 엔진 검증용 기준값(docs/data/parity.json)도 생성

버스는 운행표를 펼치지 않고 정의(정차 순서, 정류소별 오프셋, 첫차·막차·배차)만 내보낸다.
자바스크립트 쪽(docs/engine.js)이 bus_data.expand_trips와 같은 방식으로 펼친다.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import random
from pathlib import Path

from app import FILES, build_planner, describe
from bus_data import expand_trips
from bus_routes import build_route_defs, load_route_stops
from bus_service import load_service_2026
from planner import DEFAULT_BUFFERS

OUT = Path(__file__).resolve().parent / "docs" / "data"
DAYTYPE = "DAY"


def export_bus(planner_names: dict[str, str]):
    service = load_service_2026(FILES["bus_service"], FILES["bus_route_id"])
    defs = build_route_defs(load_route_stops(FILES["bus_routes"]), service)
    out = []
    for d in defs:
        svc = d.service.get(DAYTYPE)
        if svc is None or svc.headway_min <= 0 or len(d.offsets_sec) != len(d.stops):
            continue
        if not expand_trips(d, DAYTYPE):
            continue
        out.append({
            "key": d.route_id, "name": d.name, "stops": list(d.stops),
            "offsets": list(d.offsets_sec), "first": svc.first_min, "last": svc.last_min,
            "headway": svc.headway_min, "estimated": bool(svc.estimated),
        })
    return out


def export_subway(tt):
    out = []
    for r in tt.routes:
        if r.mode != "subway":
            continue
        trips = []
        for t in r.trips:
            flat = []
            for arr, dep in t.times:
                flat.extend((arr, dep))
            trips.append(flat)
        out.append({"name": r.name, "stops": list(r.stops), "trips": trips})
    return out


_planner = None


def solve_case(pick) -> dict:
    o, d, depart = pick
    names = _planner.names
    res = _planner.plan([o], [d], depart)
    return {
        "origin": o, "dest": d, "depart": depart,
        "fastest": res.fastest.arrival if res.fastest else None,
        "robust": res.robust.arrival if res.robust else None,
        "text": describe(_planner, names[o], names[d], [o], [d], depart, res),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=0, help="검증용 기준값 개수 (0이면 생략)")
    ap.add_argument("--out", type=Path, default=OUT, help="저장할 폴더")
    ap.add_argument("--without-korail", action="store_true", help="코레일 시각표를 빼고 만든다 (이용 조건 확인 전 공개용)")
    args = ap.parse_args(argv)
    out = args.out

    planner = build_planner({k: v for k, v in FILES.items()
                             if not (args.without_korail and k.startswith("korail_"))})
    tt = planner.tt
    out.mkdir(parents=True, exist_ok=True)

    footpaths = {s: [[nb, w] for nb, w in lst] for s, lst in tt.footpaths.items() if lst}
    data = {
        "daytype": DAYTYPE,
        "transfer_buffer": tt.transfer_buffer,
        "buffers": [[a, b, secs] for (a, b), secs in DEFAULT_BUFFERS.items()],
        "names": planner.names,
        "subway_routes": export_subway(tt),
        "bus_routes": export_bus(planner.names),
        "footpaths": footpaths,
    }
    path = out / "data.json"
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{path}: {path.stat().st_size / 1e6:.2f} MB, 지하철 노선 {len(data['subway_routes'])}, "
          f"버스 노선 {len(data['bus_routes'])}, 정류소 {len(planner.names)}")

    if args.cases:
        rnd = random.Random(20260901)
        stops = sorted(planner.names)
        subway = [s for s in stops if not s.startswith("B:")]
        bus = [s for s in stops if s.startswith("B:")]
        picks = []
        for _ in range(args.cases):
            pool_o = subway if rnd.random() < 0.5 else bus
            pool_d = subway if rnd.random() < 0.5 else bus
            o, d = rnd.choice(pool_o), rnd.choice(pool_d)
            if o != d:
                picks.append((o, d, rnd.randrange(5 * 3600, 24 * 3600, 60)))
        global _planner
        _planner = planner                       # fork한 프로세스가 적재된 시간표를 그대로 쓴다
        with multiprocessing.get_context("fork").Pool() as pool:
            cases = pool.map(solve_case, picks, chunksize=5)
        (out / "parity.json").write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
        found = sum(1 for c in cases if c["fastest"] is not None)
        print(f"검증 기준값 {len(cases)}개 (경로 있음 {found}개) → {out / 'parity.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
