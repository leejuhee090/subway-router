"""서울시 버스노선별 정류소 파일 (서울 열린데이터 OA-1095, xlsx) → 노선 정의.

열: ROUTE_ID, 노선명, 순번, NODE_ID, ARS_ID, 정류소명, X좌표(경도), Y좌표(위도).
- 정류소 순서는 '순번'으로 정한다. 정류소 ID = 'B:' + ARS_ID.
- 구간 소요시간은 이 파일에 없다. 정류소 간 직선거리 × 보정(1.3) ÷ 가정 속도(기본 15km/h)로 추정한다.
- 첫차·막차·배차간격도 이 파일에 없다. service_by_route로 따로 넣어야 운행표가 만들어진다.
- 노선명은 방향마다 같을 수 있으므로 ROUTE_ID를 노선 키(key)로 함께 쓴다.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from bus_data import BusRouteDef
from geo import DETOUR, haversine_m

DEFAULT_SPEED_KMH = 15.0   # 가정값: 시내버스 평균 속도 (검증 필요)


def load_route_stops(xlsx_path: Path) -> dict[str, dict]:
    """ROUTE_ID → {'name': 노선명, 'stops': [정류소 ID...], 'coords': [(위도, 경도)...]}."""
    import openpyxl

    wb = openpyxl.load_workbook(Path(xlsx_path), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(rows)]
    keys = ("ROUTE_ID", "노선명", "순번", "ARS_ID", "정류소명", "X좌표", "Y좌표")
    c = {k: header.index(k) for k in keys}

    raw: dict[str, dict] = defaultdict(lambda: {"name": "", "items": []})
    for row in rows:
        rid, ars, seq = row[c["ROUTE_ID"]], row[c["ARS_ID"]], row[c["순번"]]
        if rid is None or ars is None or seq is None:
            continue
        rid = str(int(rid)) if isinstance(rid, float) else str(rid).strip()
        r = raw[rid]
        r["name"] = str(row[c["노선명"]]).strip()
        r["items"].append((int(seq), f"B:{str(ars).strip().zfill(5)}",
                           float(row[c["Y좌표"]]), float(row[c["X좌표"]])))
    wb.close()

    out = {}
    for rid, r in raw.items():
        items = sorted(r["items"], key=lambda x: x[0])
        out[rid] = {"name": r["name"],
                    "stops": [i[1] for i in items],
                    "coords": [(i[2], i[3]) for i in items]}
    return out


def build_route_defs(route_stops: dict[str, dict],
                     service_by_route: dict[str, dict] | None = None,
                     speed_kmh: float = DEFAULT_SPEED_KMH) -> list[BusRouteDef]:
    """정류소 순서 → BusRouteDef. 운행 정보가 없는 노선은 운행표가 비어 탐색에 나오지 않는다."""
    service_by_route = service_by_route or {}
    v = speed_kmh * 1000 / 3600          # m/s
    defs = []
    for rid, r in route_stops.items():
        if len(r["stops"]) < 2:
            continue
        offsets = [0]
        for a, b in zip(r["coords"], r["coords"][1:]):
            offsets.append(offsets[-1] + int(round(haversine_m(a, b) * DETOUR / v)))
        defs.append(BusRouteDef(rid, r["name"], list(r["stops"]), offsets,
                                service_by_route.get(rid, {})))
    return defs
