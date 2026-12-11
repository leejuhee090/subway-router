"""서울시 노선 기본정보 스냅샷 → 노선별 운행 정보 (첫차·막차·배차간격 추정).

파일: 서울 열린데이터 OA-15262 '2024년1~4월1일기준_서울시노선기본정보.xlsx' (기준일 2024-01-01).
열: STDR_DE, ROUTE_ID, ROUTE_NM, ROUTE_ABRV, DSTNC(km), ROUTE_TY, SSTTN_NM, ESTTN_NM,
    CARALC(차량 대수로 추정), FIRCAR_TM, LSTCAR_TM, GROUP_NM.

주의
- 첫차·막차는 2024년 기준이다. 현재 시간표와 다를 수 있다.
- 파일에는 배차간격이 없다. 그래서 '왕복시간 ÷ 차량 대수'로 추정한다 (왕복 = 거리×2 ÷ 가정 속도).
  이 값은 추정치이며 실제 배차와 다를 수 있다.
- 요일 구분이 없어서 평일(DAY)만 만든다.
"""
from __future__ import annotations

from pathlib import Path

from bus_data import BusService

ASSUMED_SPEED_KMH = 15.0    # 가정: 시내버스 평균 속도
HEADWAY_MIN_MAX = 120       # 추정이 이보다 길면 잘못된 값으로 보고 제외 (가정)


def _hhmm_from_fraction(v) -> int | None:
    """0.0515 → 05:15 (분). 파일에 '0.HHMM' 형태로 저장되어 있다."""
    if v is None or v == "":
        return None
    s = f"{float(v):.4f}"              # '0.0515'
    if not s.startswith("0.") or len(s) < 6:
        return None
    h, m = int(s[2:4]), int(s[4:6])
    if h > 23 or m > 59:
        return None
    return h * 60 + m


def load_service_from_basic(xlsx_path: Path, speed_kmh: float = ASSUMED_SPEED_KMH) -> dict[str, dict]:
    """ROUTE_ID → {'DAY': BusService, ...}. 첫차·막차가 없거나 배차를 추정할 수 없으면 제외한다."""
    import openpyxl

    wb = openpyxl.load_workbook(Path(xlsx_path), data_only=True)   # 읽기 전용 모드는 dimension이 잘못돼 쓰지 않는다
    ws = wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(rows)]
    c = {k: header.index(k) for k in ("ROUTE_ID", "DSTNC", "CARALC", "FIRCAR_TM", "LSTCAR_TM")}

    out: dict[str, dict] = {}
    for row in rows:
        rid = row[c["ROUTE_ID"]]
        if rid is None:
            continue
        rid = str(rid).strip()
        first = _hhmm_from_fraction(row[c["FIRCAR_TM"]])
        last = _hhmm_from_fraction(row[c["LSTCAR_TM"]])
        try:
            dist = float(row[c["DSTNC"]])
            cars = float(row[c["CARALC"]])
        except (TypeError, ValueError):
            continue
        if first is None or last is None or dist <= 0 or cars <= 0:
            continue
        if last < first:                 # 막차가 자정을 넘김
            last += 24 * 60
        round_trip_min = dist * 2 / (speed_kmh / 60)     # km ÷ (km/분)
        headway = round(round_trip_min / cars)
        if headway < 2 or headway > HEADWAY_MIN_MAX:
            continue
        out[rid] = {"DAY": BusService(first, last, headway, estimated=True)}
    wb.close()
    return out
