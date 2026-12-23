#!/usr/bin/env python3
"""data/ 아래 파일이 있는지, 열 수 있는지, 얼마나 오래됐는지 점검한다.

  python3 check_data.py            # 점검 결과 출력, 문제가 있으면 종료 코드 1
"""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

from app import FILES

TODAY = date(2026, 12, 11)  # 점검 기준일. 바꾸려면 여기를 수정.
STALE_DAYS = 90
MIN_ROWS = {  # 파일이 대략 이 정도 행 수는 있어야 정상이라고 본다 (잘린 다운로드 방지)
    "subway_csv": 400_000,
    "transfer_csv": 100,
    "station_csv": 250,
    "bus_stops": 10_000,
    "bus_routes": 40_000,
    "bus_service": 500,
    "bus_route_id": 500,
    "bus_basic": 500,
    "korail_suin": 100,
    "korail_weekday": 40,
    "korail_holiday": 40,
    "korail_gyeonggang": 20,
    "line9_coords": 10,
    "extra_stations": 100,
}


def file_date(path: Path) -> date | None:
    """파일 이름의 날짜(20261102 또는 2024-04)를 읽는다. 없으면 None."""
    m = re.search(r"(\d{4})(\d{2})(\d{2})", path.name) or re.search(r"(\d{4})-(\d{2})", path.name)
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    d = int(m.group(3)) if m.lastindex and m.lastindex >= 3 else 1
    return date(y, mo, d)


def count_csv_rows(path: Path) -> int:
    with path.open("rb") as f:
        return sum(1 for _ in f)


def count_xlsx_rows(path: Path) -> int:
    from openpyxl import load_workbook

    # read_only 모드는 잘못된 차원 정보를 줄 수 있어(route_basic) 일반 모드로 연다.
    wb = load_workbook(path, data_only=True)
    try:
        ws = wb.worksheets[0]
        return sum(1 for row in ws.iter_rows(values_only=True) if any(c is not None for c in row))
    finally:
        wb.close()


def check() -> int:
    problems = 0
    for key, path in FILES.items():
        if not path.exists():
            print(f"[없음] {key}: {path}")
            problems += 1
            continue
        try:
            rows = count_csv_rows(path) if path.suffix == ".csv" else count_xlsx_rows(path)
        except Exception as e:  # 열 수 없는 파일
            print(f"[오류] {key}: 열 수 없음 ({e})")
            problems += 1
            continue
        size_mb = path.stat().st_size / 1_000_000
        status = "정상"
        if rows < MIN_ROWS[key]:
            status = f"행 수 부족(기대 {MIN_ROWS[key]:,}↑)"
            problems += 1
        fd = file_date(path)
        age_note = ""
        if fd:
            age = (TODAY - fd).days
            age_note = f", 기준일 {fd.isoformat()} ({age}일 전)"
            if age > STALE_DAYS:
                age_note += " ※ 오래됨: 최신 자료 확인 필요"
        print(f"[{status}] {key}: {rows:,}행, {size_mb:.1f}MB{age_note}")
    print("점검 완료:", "문제 없음" if problems == 0 else f"문제 {problems}건")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(check())
