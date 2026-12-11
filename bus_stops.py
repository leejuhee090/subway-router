"""서울시 버스정류소 위치정보 로더 (서울 열린데이터 OA-15067, 파일 xlsx).

열: NODE_ID, ARS_ID, 정류소명, X좌표(경도), Y좌표(위도), 정류소타입.
- ARS_ID는 5자리 문자열(앞자리 0 유지). 정류소 ID = 'B:' + ARS_ID 로 쓴다.
- 좌표는 WGS84 도 단위로 보인다 (서울 범위 안에서 위도 37.4~37.7, 경도 126.8~127.2).
"""
from __future__ import annotations

from pathlib import Path


def load_bus_stops(xlsx_path: Path, include_types: set[str] | None = None):
    """반환: (정류소 ID → (위도, 경도), 정류소 ID → 표시 이름)."""
    import openpyxl

    wb = openpyxl.load_workbook(Path(xlsx_path), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(rows)]
    col = {name: header.index(name) for name in ("ARS_ID", "정류소명", "X좌표", "Y좌표", "정류소타입")}

    coords, names = {}, {}
    for row in rows:
        ars, name, lon, lat, typ = (row[col[k]] for k in ("ARS_ID", "정류소명", "X좌표", "Y좌표", "정류소타입"))
        if ars is None or lon is None or lat is None:
            continue
        if include_types and typ not in include_types:
            continue
        sid = f"B:{str(ars).strip().zfill(5)}"
        coords[sid] = (float(lat), float(lon))
        names[sid] = f"{name} ({str(ars).strip().zfill(5)})"
    wb.close()
    return coords, names
