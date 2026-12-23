"""지하철역 좌표와 역 선택 (역·정류소 선택 방식).

- 좌표: 서울교통공사 '1~8호선 역사 좌표(위경도)' (data.go.kr 15099316, cp949 CSV, 276개 역).
  9호선 2·3단계(언주~중앙보훈병원, 13개)는 호선·역명으로 맞춘다 (load_station_coords_by_name). 9호선 1단계 좌표는 아직 없다.
- 키 매칭: 시간표의 역사코드(예: 0237) = 좌표 파일의 고유역번호(237) 를 4자리로 맞춘 값.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

ENCODING = "cp949"


def load_station_coords(path: Path) -> dict[str, tuple[float, float]]:
    """정류소 ID('호선:역사코드') → (위도, 경도)."""
    text = Path(path).read_bytes().decode(ENCODING)
    out = {}
    for r in csv.DictReader(io.StringIO(text)):
        sid = f"{r['호선'].strip()}:{int(r['고유역번호(외부역코드)']):04d}"
        out[sid] = (float(r["위도"]), float(r["경도"]))
    return out


def find_bus_stops(query: str, names: dict[str, str], limit: int = 30) -> list[tuple[str, str]]:
    """버스 정류소 이름 부분 일치. 정류소 이름이 같은 곳이 많으므로 개수를 제한한다."""
    q = query.replace(" ", "")
    hits = [(sid, disp) for sid, disp in names.items()
            if sid.startswith("B:") and q and q in disp.replace(" ", "")]
    return sorted(hits, key=lambda x: (x[1], x[0]))[:limit]


def find_stations(query: str, names: dict[str, str]) -> list[tuple[str, str]]:
    """역 이름 부분 일치로 후보를 찾는다. names: 정류소 ID → 표시 이름 ('2호선 당산' 형식).

    이름이 같은 역(예: 여러 호선이 지나는 역)은 호선별로 모두 나온다. 선택은 호출자가 한다.
    """
    q = query.replace(" ", "")
    hits = [(sid, disp) for sid, disp in names.items()
            if not sid.startswith("B:") and q and q in disp.replace(" ", "")]
    return sorted(hits, key=lambda x: (x[1], x[0]))


def load_station_coords_by_name(path: Path, names: dict[str, str]) -> tuple[dict, list[str]]:
    """호선·역명으로 맞추는 좌표 파일 (고유역번호가 없는 9호선 2·3단계 등).

    열: 호선, 역명('○○역'), 위도, 경도. 시간표 이름('9호선 석촌고분')과 '역' 접미사를 빼고 맞춘다.
    반환: (정류소 ID → (위도, 경도), 시간표와 맞지 않은 역명 목록).
    """
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode(ENCODING)
    index: dict[tuple[str, str], str] = {}
    for sid, disp in names.items():
        if sid.startswith("B:") or "호선 " not in disp:
            continue
        line, name = disp.split("호선 ", 1)
        index[(line.strip(), name.replace(" ", ""))] = sid

    out: dict[str, tuple[float, float]] = {}
    missing: list[str] = []
    for r in csv.DictReader(io.StringIO(text)):
        line = r["호선"].strip()
        name = r["역명"].strip().replace(" ", "")
        if name.endswith("역"):
            name = name[:-1]
        sid = index.get((line, name))
        if sid is None:
            missing.append(f"{line}호선 {name}")
        else:
            out[sid] = (float(r["위도"]), float(r["경도"]))
    return out, missing


def load_extra_stations(path) -> list[tuple[str, str, float, float]]:
    """시간표 없는 노선의 역 목록 (호선, 역명, 위도, 경도). UTF-8 CSV, 첫 줄은 머리글."""
    import csv
    out = []
    with open(path, encoding="utf-8", newline="") as fh:
        for row in list(csv.reader(fh))[1:]:
            if len(row) < 4 or not row[0] or not row[1]:
                continue
            out.append((row[0].strip(), row[1].strip(), float(row[2]), float(row[3])))
    return out
