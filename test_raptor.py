"""합성 데이터 테스트. 실제 서울교통공사 시간표가 아니다 (실데이터는 아직 받지 못함).

가상 노선:
  9호선 하행 완행: 9:O -- 9:M -- 9:D -- 9:W   (6분 간격, O→D 6분)
  9호선 하행 급행: 9:O -- 9:D -- 9:W          (12분 간격, O→D 4분)
  2호선 내선:      2:D -- 2:HJ -- 2:H         (5분 간격, D→H 6분, 출발 :02·:07…)
  당산 환승 도보: 9:D ↔ 2:D 120초
  출발 8:00, 9:O → 2:H 목표.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from raptor import Route, Timetable, Trip, search  # noqa: E402


def hm(h: int, m: int = 0) -> int:
    return h * 3600 + m * 60


def fmt(sec: int) -> str:
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def trips(start_min: int, end_min: int, headway: int, offsets: list[int]) -> list[Trip]:
    out = []
    t = start_min
    while t <= end_min:
        out.append(Trip([((t + o) * 60, (t + o) * 60) for o in offsets]))
        t += headway
    return out


def build(with_express: bool = True, with_up_express: bool = False) -> Timetable:
    tt = Timetable(transfer_buffer=60)
    tt.add_route(Route("9호선 하행 완행", ["9:O", "9:M", "9:D", "9:W"], trips(420, 540, 6, [0, 3, 6, 9])))
    if with_express:
        tt.add_route(Route("9호선 하행 급행", ["9:O", "9:D", "9:W"], trips(420, 540, 12, [0, 4, 7])))
    if with_up_express:
        # 반대 방향 급행 (서쪽 끝 → 당산)
        tt.add_route(Route("9호선 상행 급행", ["9:W", "9:D"], trips(420, 540, 10, [0, 4])))
    tt.add_route(Route("2호선 내선", ["2:D", "2:HJ", "2:H"], trips(422, 540, 5, [0, 3, 6])))
    tt.add_footpath("9:D", "2:D", 120)
    return tt


def test_express_then_transfer_beats_local():
    tt = build(with_express=True)
    t, segs = search(tt, ["9:O"], ["2:H"], depart=hm(8))
    assert t == hm(8, 13), fmt(t)
    assert segs[0] == ("ride", "9호선 하행 급행", "9:O", "9:D", hm(8), hm(8, 4)), segs[0]
    assert segs[1] == ("walk", "9:D", "2:D", 120), segs[1]
    assert segs[2] == ("ride", "2호선 내선", "2:D", "2:H", hm(8, 7), hm(8, 13)), segs[2]


def test_local_only_when_no_express():
    tt = build(with_express=False)
    t, segs = search(tt, ["9:O"], ["2:H"], depart=hm(8))
    assert t == hm(8, 18), fmt(t)
    assert segs[0] == ("ride", "9호선 하행 완행", "9:O", "9:D", hm(8), hm(8, 6)), segs[0]
    assert segs[2] == ("ride", "2호선 내선", "2:D", "2:H", hm(8, 12), hm(8, 18)), segs[2]


def test_direction_agnostic_uses_up_express():
    # 서쪽 끝에서 출발해도 방향과 무관하게 가장 빠른 노선(상행 급행)을 고른다
    tt = build(with_express=True, with_up_express=True)
    t, segs = search(tt, ["9:W"], ["2:H"], depart=hm(8))
    assert t == hm(8, 13), fmt(t)
    assert segs[0] == ("ride", "9호선 상행 급행", "9:W", "9:D", hm(8), hm(8, 4)), segs[0]


def test_unreachable_returns_none():
    tt = build()
    assert search(tt, ["9:O"], ["nowhere"], depart=hm(8)) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
