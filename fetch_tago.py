#!/usr/bin/env python3
"""TAGO 지하철 시간표 내려받기 (국토교통부, data.go.kr 15098554, 이용허락범위 제한 없음).

내 컴퓨터에서 실행한다. 표준 라이브러리만 쓴다.

  python3 fetch_tago.py            # 키를 물어본다 (화면에 보이지 않고, 어디에도 저장하지 않는다)

받은 응답을 그대로 tago_raw/ 에 저장하고 tago_raw.zip 으로 묶는다.
하루 호출 한도에 걸리면 멈춘다. 다음 날 같은 명령을 다시 실행하면 이어서 받는다.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

BASE = "https://apis.data.go.kr/1613000/"
# (목록 조회, 시간표 조회). 앞의 것이 안 되면 옛 주소를 써 본다.
SERVICES = [("SubwayInfo/GetKwrdFndSubwaySttnList", "SubwayInfo/GetSubwaySttnAcctoSchdulList"),
            ("SubwayInfoService/getKwrdFndSubwaySttnList", "SubwayInfoService/getSubwaySttnAcctoSchdulList")]
# 이미 있는 1~9호선을 뺀 수도권 노선
WANTED = r"분당|수인|공항|우이|신림|서해|경의|중앙|경춘|경강|GTX|수도권광역급행|김포|골드|인천|의정부|용인|에버라인"
ROWS = 1000


class Stop(Exception):
    """더 진행할 수 없을 때. 메시지는 사용자에게 그대로 보여준다."""


def call(path: str, key: str, opener=urllib.request.urlopen, **params) -> dict:
    """한 번 호출해서 응답의 body를 돌려준다. 오류 메시지에 키를 넣지 않는다."""
    query = urllib.parse.urlencode({"serviceKey": key, "_type": "json", "numOfRows": ROWS, **params})
    text = ""
    for attempt in range(4):
        try:
            with opener(f"{BASE}{path}?{query}", timeout=30) as res:
                text = res.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code < 500:
                raise Stop(explain(text, e.code)) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            text = f"연결 실패: {getattr(e, 'reason', e)}"
        time.sleep(2 * attempt + 1)
    try:
        response = json.loads(text)["response"]
        code = str(response["header"]["resultCode"])
        if code not in ("0", "00"):
            raise Stop(explain(f"{code} {response['header'].get('resultMsg', '')}", 200))
        return response["body"]
    except (ValueError, KeyError, TypeError):
        raise Stop(explain(text, 200)) from None


def explain(text: str, status: int) -> str:
    if status == 429 or re.search(r"LIMITED_NUMBER|quota|\b22\b", text):
        return "오늘 호출 한도를 다 썼습니다. 내일 같은 명령을 다시 실행하면 이어서 받습니다."
    if status in (401, 403) or re.search(r"SERVICE_KEY|SERVICE_ACCESS|Unauthorized|Forbidden", text):
        return "키가 아직 등록되지 않았거나 틀렸습니다. 활용신청 직후라면 1~2시간 뒤에 다시 해 보세요."
    return f"예상하지 못한 응답입니다 (HTTP {status}): {' '.join(text.split())[:200]}"


def items(body: dict) -> list[dict]:
    found = (body.get("items") or {})
    found = found.get("item", []) if isinstance(found, dict) else found
    return [found] if isinstance(found, dict) else list(found or [])


def fetch_all(path: str, key: str, opener, **params) -> list[dict]:
    """여러 쪽이면 모두 받는다."""
    out, page = [], 1
    while True:
        body = call(path, key, opener, pageNo=page, **params)
        got = items(body)
        out += got
        if not got or len(out) >= int(body.get("totalCount") or 0):
            return out
        page += 1


def write_json(path: Path, data) -> None:
    """중간에 끊겨도 반쪽 파일이 남지 않게 임시 파일에 쓰고 바꾼다."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def run(key: str, out: Path, days: list[str], wanted: str = WANTED, opener=urllib.request.urlopen,
        pause: float = 0.05) -> tuple[int, int]:
    """반환: (이번에 받은 개수, 전체 개수)."""
    out.mkdir(parents=True, exist_ok=True)
    meta = out / "stations.json"
    if meta.exists():
        saved = json.loads(meta.read_text(encoding="utf-8"))
        stations, timetable = saved["stations"], saved["timetable_path"]
    else:
        for k, (listing, timetable) in enumerate(SERVICES):
            try:
                stations = fetch_all(listing, key, opener, subwayStationName="")
                if stations:
                    break
                raise Stop("역 목록이 비어 있습니다.")
            except Stop:
                if k == len(SERVICES) - 1:
                    raise
        write_json(meta, {"stations": stations, "timetable_path": timetable})

    lines = Counter(str(s.get("subwayRouteName", "")) for s in stations)
    print(f"역 {len(stations)}곳. 노선별 역 수 (★ = 받을 노선):")
    for name, n in sorted(lines.items()):
        print(f"  {'★' if re.search(wanted, name) else ' '} {name or '(노선 이름 없음)'}: {n}")

    jobs = [(s["subwayStationId"], day, way) for s in stations
            if re.search(wanted, str(s.get("subwayRouteName", ""))) for day in days for way in "UD"]
    todo = [j for j in jobs if not (out / f"{'_'.join(j)}.json").exists()]
    print(f"시간표 {len(jobs)}개 중 {len(todo)}개를 받습니다.")
    for n, (sid, day, way) in enumerate(todo, 1):
        rows = fetch_all(timetable, key, opener, subwayStationId=sid, dailyTypeCode=day, upDownTypeCode=way)
        write_json(out / f"{sid}_{day}_{way}.json", rows)
        if n % 25 == 0 or n == len(todo):
            print(f"  {n}/{len(todo)}", flush=True)
        time.sleep(pause)
    return len(todo), len(jobs)


def pack(out: Path) -> Path:
    path = out.with_suffix(".zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.glob("*.json")):
            z.write(f, f.name)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="TAGO 지하철 시간표 내려받기")
    ap.add_argument("--out", type=Path, default=Path("tago_raw"))
    ap.add_argument("--days", default="01", help="01 평일, 02 토요일, 03 일요일 (쉼표로 여러 개)")
    args = ap.parse_args(argv)
    key = (os.environ.get("TAGO_KEY") or getpass.getpass("TAGO 인증키를 붙여넣고 Enter (화면에 보이지 않습니다): ")).strip()
    if not key:
        print("키가 비어 있습니다.")
        return 1
    key = urllib.parse.unquote(key) if "%" in key else key     # Encoding 키와 Decoding 키 둘 다 받는다
    try:
        run(key, args.out, args.days.split(","))
    except Stop as e:
        print(f"멈춤: {e}")
        return 1
    except KeyboardInterrupt:
        print("\n중단했습니다. 다시 실행하면 이어서 받습니다.")
        return 1
    print(f"끝났습니다. 이 파일을 Claude 대화에 올려 주세요: {pack(args.out).resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
