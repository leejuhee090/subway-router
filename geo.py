"""좌표·도보 계산.

- 보행속도 1.2m/s는 서울교통공사 환승 CSV 기준.
- 직선거리 → 실제 보행거리 보정(DETOUR=1.3)은 가정값이다.
"""
from __future__ import annotations

import math
from collections import defaultdict

WALK_SPEED_M_S = 1.2
DETOUR = 1.3
EARTH_R_M = 6371000


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_R_M * math.asin(math.sqrt(h))


def walk_seconds(dist_m: float) -> int:
    return int(round(dist_m * DETOUR / WALK_SPEED_M_S))


def nearby_pairs(points: dict[str, tuple[float, float]], max_m: float = 300):
    """max_m 이내 정류장 쌍 (a, b, 도보초). 격자로 후보를 줄인다."""
    cell = 0.005  # 약 440m: max_m 이내 점은 항상 인접 셀 안에 있다
    grid = defaultdict(list)
    for pid, (la, lo) in points.items():
        grid[(int(la // cell), int(lo // cell))].append(pid)
    out = []
    for pid, (la, lo) in points.items():
        cx, cy = int(la // cell), int(lo // cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for qid in grid.get((cx + dx, cy + dy), ()):
                    if qid <= pid:
                        continue
                    d = haversine_m((la, lo), points[qid])
                    if d <= max_m:
                        out.append((pid, qid, walk_seconds(d)))
    return out
