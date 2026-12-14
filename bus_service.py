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


# ── 2026 노선 기본정보 (서울 열린데이터 OA-15066, 기준 2026-11-24 수정) ────────
# 파일: 서울시버스노선기본정보(20261102).xlsx — 시트별 요일 구분, 배차간격·첫차·막차가 실제 값이다.
# 노선번호(예: '0017', '1115')는 노선명이며, 노선ID 파일(OA-15262 '서울시버스노선ID정보')로 ROUTEID에 연결한다.
SHEET_DAYTYPE = {"평일공동배차": "DAY", "토요일공동배차": "SAT", "공휴일공동배차": "END"}


def _hhmm_text(v) -> int | None:
    """'05:30' → 330분. 빈 값·형식 오류면 None. '00:00'은 자정(0분)이다."""
    if v is None:
        return None
    s = str(v).strip()
    if len(s) < 4 or ":" not in s:
        return None
    try:
        h, m = s.split(":")
        h, m = int(h), int(m)
    except ValueError:
        return None
    if not (0 <= h <= 47 and 0 <= m <= 59):
        return None
    return h * 60 + m


def load_service_2026(basic_xlsx: Path, route_id_xlsx: Path) -> dict[str, dict[str, BusService]]:
    """ROUTE_ID → {'DAY'|'SAT'|'END': BusService}. 배차간격은 공식 값(estimated=False).

    - 같은 노선번호가 여러 업체 행으로 나온다(공동배차). 시간·배차가 같아서 첫 행을 쓴다.
      같은 번호인데 값이 다르면 먼저 나온 행을 쓴다(현재 데이터에는 그런 경우가 없다).
    - 배차간격·첫차·막차 중 하나라도 비어 있으면 그 요일은 건너뛴다.
    - 막차가 첫차보다 이르면 자정을 넘긴 것으로 본다('00:00' 막차 → 24:00).
    """
    import openpyxl

    id_wb = openpyxl.load_workbook(Path(route_id_xlsx), data_only=True, read_only=True)
    name_to_id: dict[str, str] = {}
    for i, row in enumerate(id_wb.worksheets[0].iter_rows(values_only=True)):
        if i == 0 or row[0] is None or row[1] is None:
            continue
        name_to_id.setdefault(str(row[0]).strip(), str(int(row[1])))
    id_wb.close()

    wb = openpyxl.load_workbook(Path(basic_xlsx), data_only=True, read_only=True)
    out: dict[str, dict[str, BusService]] = {}
    seen: set[tuple[str, str]] = set()
    for sheet, daytype in SHEET_DAYTYPE.items():
        rows = wb[sheet].iter_rows(values_only=True)
        header = [str(h).strip() if h is not None else "" for h in next(rows)]
        c = {k: header.index(k) for k in ("노선번호", "배차간격", "첫차시간", "막차시간")}
        for row in rows:
            num = row[c["노선번호"]]
            if num is None:
                continue
            num = str(num).strip()
            rid = name_to_id.get(num)
            if rid is None:
                continue                            # 노선ID 목록에 없는 노선은 쓰지 않는다
            first = _hhmm_text(row[c["첫차시간"]])
            last = _hhmm_text(row[c["막차시간"]])
            try:
                headway = int(round(float(row[c["배차간격"]])))
            except (TypeError, ValueError):
                headway = 0
            if first is None or last is None or headway <= 0:
                continue
            if last < first:                        # 막차가 자정을 넘김
                last += 24 * 60
            if (rid, daytype) in seen:          # 공동배차 중복 행: 먼저 나온 행만 쓴다
                continue
            seen.add((rid, daytype))
            out.setdefault(rid, {})[daytype] = BusService(first, last, headway, estimated=False)
    wb.close()
    return out
