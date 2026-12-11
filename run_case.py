"""첫 테스트 케이스: 석촌고분(9호선) → 홍대입구(2호선), 평일 시간표.

실행: python3 run_case.py
"""
from pathlib import Path

from load_seoul import load
from raptor import search

BASE = Path(__file__).parent / "data"
TT_CSV = BASE / "raw_20260901" / "subway_timetable_20260901.csv"
TR_CSV = BASE / "raw_transfer" / "transfer_distance_time.csv"


def fmt(sec: int) -> str:
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}"


def show(label, result):
    if result is None:
        print(f"{label}: 경로 없음")
        return
    t, segs = result
    print(f"{label}: 도착 {fmt(t)}")
    for seg in segs:
        if seg[0] == "ride":
            _, name, frm, to, dep, arr = seg
            print(f"   승차 {name}  {frm} {fmt(dep)} → {to} {fmt(arr)}")
        else:
            _, frm, to, w = seg
            print(f"   도보 {frm} → {to}  {w}초")


def main():
    tt, codes = load(TT_CSV, TR_CSV, daytype="DAY", transfer_buffer=60)
    tt_local, _ = load(TT_CSV, TR_CSV, daytype="DAY", transfer_buffer=60, include_express=False)

    origins = codes[("9", "석촌고분")]
    dests = codes[("2", "홍대입구")]
    print("출발 정류장:", origins, " 도착 정류장:", dests)
    print("노선 수:", len(tt.routes), "(완행만:", len(tt_local.routes), ")")
    print()

    for hh, mm in [(7, 0), (7, 30), (8, 0), (8, 30), (9, 0), (18, 0), (18, 30)]:
        depart = hh * 3600 + mm * 60
        print(f"=== 출발 {hh:02d}:{mm:02d} ===")
        show("급행 포함", search(tt, list(origins), list(dests), depart))
        show("완행만", search(tt_local, list(origins), list(dests), depart))
        print()


if __name__ == "__main__":
    main()
