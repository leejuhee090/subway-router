#!/usr/bin/env python3
"""폰에서 써 보는 간단한 웹 화면. 표준 라이브러리만 쓴다 (공공 데이터만 사용).

  python3 web.py                  # 이 컴퓨터에서만 접속 (http://127.0.0.1:8000)
  python3 web.py --host 0.0.0.0   # 같은 Wi-Fi의 폰에서 http://<이 컴퓨터 IP>:8000 으로 접속

화면: 출발·도착 이름과 출발 시각을 넣으면 경로를 보여준다.
이름이 여러 개로 잡히면 후보 버튼을 보여주고, 누르면 그 ID로 다시 찾는다.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from app import PlaceError, build_planner, parse_depart, run

PAGE = """<!DOCTYPE html>
<html lang="ko"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>지하철·버스 경로 찾기</title>
<style>
  body { font-family: -apple-system, "Malgun Gothic", sans-serif; margin: 0; padding: 16px;
         max-width: 560px; margin-inline: auto; color: #222; background: #fafafa; }
  h1 { font-size: 20px; margin: 4px 0 14px; }
  label { display: block; font-size: 14px; margin-top: 10px; }
  input { width: 100%; box-sizing: border-box; font-size: 17px; padding: 10px;
          border: 1px solid #bbb; border-radius: 8px; margin-top: 4px; }
  button { font-size: 16px; padding: 12px; border: 0; border-radius: 8px;
           background: #1f6feb; color: #fff; width: 100%; margin-top: 16px; }
  #cands button { background: #fff; color: #1f6feb; border: 1px solid #1f6feb;
                  font-size: 14px; padding: 8px; margin-top: 6px; text-align: left; }
  #result { white-space: pre-wrap; background: #fff; border: 1px solid #ddd; border-radius: 8px;
            padding: 12px; margin-top: 16px; font-size: 14px; line-height: 1.5; display: none; }
  #error { color: #b00020; margin-top: 12px; font-size: 14px; white-space: pre-wrap; }
  .hint { color: #777; font-size: 12px; margin-top: 18px; }
</style></head>
<body>
<h1>지하철·버스 경로 찾기</h1>
<form id="f">
  <label>출발 (역 또는 정류소 이름)
    <input id="from" name="from" required autocomplete="off" placeholder="예: 석촌고분"></label>
  <label>도착 (역 또는 정류소 이름)
    <input id="to" name="to" required autocomplete="off" placeholder="예: 홍대입구"></label>
  <label>출발 시각
    <input id="time" name="time" type="time"></label>
  <button type="submit">경로 찾기</button>
</form>
<div id="cands"></div>
<div id="error"></div>
<div id="result"></div>
<p class="hint">평일 시간표 기준. 버스는 2026년 11월 배차간격으로 계산합니다.</p>
<script>
(function () {
  var f = document.getElementById('f');
  var t = document.getElementById('time');
  var now = new Date();
  t.value = ('0' + now.getHours()).slice(-2) + ':' + ('0' + now.getMinutes()).slice(-2);
  var state = { fromId: '', toId: '' };

  function show(id, text) { document.getElementById(id).textContent = text; }

  function search() {
    show('error', ''); show('cands', ''); document.getElementById('result').style.display = 'none';
    var q = new URLSearchParams({ from: document.getElementById('from').value,
                                  to: document.getElementById('to').value,
                                  time: t.value || 'now' });
    if (state.fromId) q.set('from_id', state.fromId);
    if (state.toId) q.set('to_id', state.toId);
    fetch('/api/route?' + q.toString()).then(function (r) { return r.json(); }).then(function (d) {
      if (!d.ok) {
        show('error', d.error);
        if (d.candidates && d.candidates.length) {
          var box = document.getElementById('cands');
          d.candidates.forEach(function (c) {
            var b = document.createElement('button');
            b.type = 'button';
            b.textContent = c.name + '  (' + c.id + ')';
            b.onclick = function () {
              if (d.side === 'from') state.fromId = c.id; else state.toId = c.id;
              search();
            };
            box.appendChild(b);
          });
        }
        return;
      }
      var res = document.getElementById('result');
      res.textContent = d.text; res.style.display = 'block';
    }).catch(function (e) { show('error', '요청 실패: ' + e); });
  }

  f.addEventListener('submit', function (e) {
    e.preventDefault();
    state = { fromId: '', toId: '' };
    search();
  });
})();
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    planner = None  # main()에서 한 번 만든다

    def log_message(self, fmt, *args):  # 접속 기록은 조용히
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        if url.path == "/api/route":
            self._send(200, json.dumps(self.route_api(parse_qs(url.query)), ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
            return
        self._send(404, "찾을 수 없습니다".encode("utf-8"), "text/plain; charset=utf-8")

    def route_api(self, q: dict) -> dict:
        def one(key: str, default: str = "") -> str:
            return (q.get(key) or [default])[0].strip()

        src, dst = one("from"), one("to")
        if not src or not dst:
            return {"ok": False, "error": "출발과 도착을 모두 입력하세요."}
        try:
            depart = parse_depart(one("time", "now") or "now")
        except ValueError:
            return {"ok": False, "error": "시각은 HH:MM 형식으로 입력하세요."}
        try:
            text = run(self.planner, src, dst, depart,
                       src_id=one("from_id") or None, dst_id=one("to_id") or None)
        except PlaceError as e:
            side = "from" if str(e).startswith("출발") else "to"
            return {"ok": False, "error": str(e).split("\n")[0], "side": side,
                    "candidates": [{"id": sid, "name": disp} for sid, disp in e.candidates]}
        except Exception:  # 예상 밖의 오류: 기록은 남기고 화면에는 짧게 알린다
            import traceback
            traceback.print_exc()
            return {"ok": False, "error": "계산 중 오류가 났습니다. 입력을 확인하고 다시 시도하세요."}
        return {"ok": True, "text": text}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="폰에서 쓰는 경로 찾기 웹 화면")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 이면 같은 Wi-Fi의 기기에서 접속 가능")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)

    t0 = time.time()
    Handler.planner = build_planner()
    print(f"데이터 적재 {time.time() - t0:.1f}초", file=sys.stderr)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"http://{args.host}:{args.port} 에서 실행 중 (종료: Ctrl+C)", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
