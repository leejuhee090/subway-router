"""코레일 '전동열차 시각표' 엑셀 → 노선(Route) 변환. 수인분당선·경의중앙선·경춘선·서해선·경강선.

출처: 한국철도공사 홈페이지 > 열차운임/시간표 (https://www.korail.com/ticket/reserve/train-timeTable)

실제 파일에서 확인한 사항:
- 시트 하나가 한 방향이다. 열 하나가 열차 한 편이고, A열에 시발역·종착역·열차번호와 역 이름이 있다.
- 역마다 두 줄이다. 첫 줄(역 이름이 있는 줄)이 도착, 다음 줄이 출발.
- 급행이 통과하는 역은 출발 줄에만 시각이 있다. 정차가 아니므로 뺀다.
- 역 이름은 세 글자로 줄여 적혀 있어서 정식 이름으로 바꾼다 (ALIASES).
- '망우직결선 하행' 시트 아래쪽에는 같은 표가 한 번 더 있다. 첫 표만 읽는다.
- ITX-청춘은 좌석 운임을 따로 내는 열차라서 넣지 않는다.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import time
from pathlib import Path

from load_seoul import unwrap_midnight
from raptor import Route, Trip

KORAIL_LINES = ("수인분당선", "경의중앙선", "경춘선", "경강선", "서해선")
SHEET_LINES = {"경의중앙선": "경의중앙선", "경의선": "경의중앙선", "경춘선": "경춘선",
               "망우직결선": "경춘선", "서해선": "서해선"}

# 다른 노선과 선로·승강장을 같이 쓰는 역은 그 노선의 역으로 본다 (호선, 역명) → 역을 가진 호선
SHARED = {
    **{("서해선", n): "경의중앙선" for n in (
        "능곡", "대곡", "곡산", "백마", "풍산", "일산", "탄현", "야당", "운정", "금릉", "금촌",
        "월롱", "파주", "문산", "운천", "임진강")},
    **{("경춘선", n): "경의중앙선" for n in ("망우", "상봉", "중랑", "회기", "청량리")},
    ("경춘선", "광운대"): "1호선",
}

# 엑셀의 줄임말 → 정식 역명. 노선마다 다른 것은 (호선, 줄임말)로 적는다.
ALIASES = {
    "신인천": "인천", "남동인": "남동인더스파크", "인천논": "인천논현", "소래포": "소래포구",
    "신길온": "신길온천", "신수원": "수원", "수원시": "수원시청", "매탄권": "매탄권선", "대모산": "대모산입구",
    "구룡역": "구룡", "강남구": "강남구청", "로데오": "압구정로데오",
    "1양정": "양정", "1양원": "양원", "효창공": "효창공원앞", "홍대입": "홍대입구", "디엠시": "디지털미디어시티",
    "항공대": "한국항공대", "서울": "서울역", "평내호": "평내호평",
    "신초지": "초지", "시흥능": "시흥능곡", "시흥청": "시흥시청", "신신현": "신현", "신신천": "신천",
    "시흥대": "시흥대야", "신소사": "소사", "부천종": "부천종합운동장", "신김포": "김포공항",
    "신판교": "판교", "신이매": "이매", "경광주": "경기광주", "도예촌": "신둔도예촌", "세종릉": "세종대왕릉",
}
# 좌표 자료(2021)의 역 이름 → 지금 이름
RENAMED = {"화전": "한국항공대", "서울역(경의선)": "서울역", "수원(분당)": "수원"}

# 공식 환승시간 자료에 없는 환승역. 시간은 가정값이다.
SAME_PLATFORM_SEC, DEFAULT_TRANSFER_SEC = 60, 240
SAME_PLATFORM = [("4호선", "수인분당선", n) for n in (
    "오이도", "정왕", "신길온천", "안산", "초지", "고잔", "중앙", "한대앞")]
ASSUMED_TRANSFERS = [
    ("9호선", "수인분당선", "선정릉"), ("1호선", "수인분당선", "수원"), ("1호선", "수인분당선", "인천"),
    ("1호선", "경의중앙선", "회기"), ("1호선", "경의중앙선", "용산"), ("3호선", "경의중앙선", "대곡"),
    ("8호선", "경의중앙선", "구리"), ("8호선", "경춘선", "별내"), ("수인분당선", "경강선", "이매"),
    ("1호선", "서해선", "소사"), ("4호선", "서해선", "초지"), ("수인분당선", "서해선", "초지"),
    ("7호선", "서해선", "부천종합운동장"), ("9호선", "서해선", "김포공항"),
]


def _seconds(value) -> int | None:
    return value.hour * 3600 + value.minute * 60 + value.second if isinstance(value, time) else None


def parse_sheet(rows: list[tuple]) -> list[tuple[str, bool, list]]:
    """시트 하나 → [(열차번호, 급행 여부, [(도착초, 출발초, 역명), ...]), ...]."""
    label = [str(r[0]).strip() if r and r[0] is not None else "" for r in rows]
    head = label.index("열차번호")
    end = next((i for i in range(head + 1, len(rows)) if label[i] == "시발역"), len(rows))
    stations = [i for i in range(head + 1, end) if label[i]]
    trains = []
    for c in range(1, len(rows[head])):
        number = str(rows[head][c] or "").strip()
        if not number:
            continue
        cells = []
        for i in stations:
            arr = _seconds(rows[i][c])
            dep = _seconds(rows[i + 1][c]) if i + 1 < end else None
            if arr is not None or dep is not None:
                cells.append((arr, dep, ALIASES.get(label[i], label[i])))
        stops = []
        for k, (arr, dep, name) in enumerate(cells):
            if arr is None and 0 < k:       # 도착 시각이 없으면 통과역
                continue
            stops.append((dep if arr is None else arr, arr if dep is None else dep, name))
        if len(stops) < 2:
            continue
        if stops[0][0] < 3 * 3600:          # 자정 이후에 출발하는 열차는 전날 운행의 연장이다
            stops = [(a + 86400, d + 86400, s) for a, d, s in stops]
        trains.append((number, len(stops) < len(cells), unwrap_midnight(stops)))
    return trains


def load_korail(paths, daytype: str, codes: dict) -> list[Route]:
    """노선 목록을 만들고, codes에 (호선, 역명) → {ID}를 더한다.

    역 ID는 'K:호선:역명'. codes의 1~9호선 키는 load_seoul과 같이 숫자만 쓴다 ('1', '파주').
    """
    import openpyxl

    def station(line: str, name: str) -> str:
        owner = SHARED.get((line, name), line)
        found = codes.get((owner.replace("호선", ""), name))
        if not found:
            found = codes[(owner, name)] = {f"K:{owner}:{name}"}
        codes[(line, name)] = found
        return min(found)

    patterns: dict[tuple, list[Trip]] = defaultdict(list)
    for path in paths:
        book = openpyxl.load_workbook(path, data_only=True, read_only=True)
        in_file = "holiday" if "holiday" in Path(path).name else "weekday" if "weekday" in Path(path).name else ""
        for sheet in book:
            title = sheet.title.replace(" ", "")
            holiday = in_file == "holiday" or "휴일" in title
            if title.startswith("ITX") or holiday != (daytype != "DAY"):
                continue
            line = next((v for k, v in SHEET_LINES.items() if title.startswith(k)), None)
            if line is None:
                line = "수인분당선" if Path(path).name.startswith("suin") else "경강선"
            direction = "UP" if "상행" in title else "DOWN"
            for _number, express, stops in parse_sheet(list(sheet.iter_rows(values_only=True))):
                seq = tuple(station(line, s) for _, _, s in stops)
                patterns[(line, direction, "급행" if express else "완행", seq)].append(
                    Trip([(a, d) for a, d, _ in stops]))
        book.close()
    return [Route(f"{line} {direction} {kind}", list(seq), trips)
            for (line, direction, kind, seq), trips in patterns.items()]


def assumed_transfers(codes: dict):
    """공식 자료에 없는 환승역의 (역 ID, 역 ID, 초)."""
    for pairs, secs in ((SAME_PLATFORM, SAME_PLATFORM_SEC), (ASSUMED_TRANSFERS, DEFAULT_TRANSFER_SEC)):
        for a_line, b_line, name in pairs:
            for a in codes.get((a_line.replace("호선", ""), name), ()):
                for b in codes.get((b_line.replace("호선", ""), name), ()):
                    yield a, b, secs
