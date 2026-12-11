# 지하철·버스 경로 탐색 — 작업 현황

**폰에서 바로 열기 (서버 없음, 계산은 기기 안에서):** https://leejuhee090.github.io/subway-router/

처음 열 때 데이터(약 5MB)를 받습니다. 이후 경로 계산은 기기 안에서만 합니다.

방식: 출발지·도착지는 **역·정류소 목록에서 고르는 방식**입니다. 장소 이름 검색(지오코딩)은 쓰지 않으며, 공공 데이터만 사용합니다.

## 구성
| 파일 | 역할 |
|---|---|
| `raptor.py` | RAPTOR 탐색. 방향 무관 최단 도착, 수단별 환승 여유, 안전 배수, 정류장 운행 구간 |
| `load_seoul.py` | 서울교통공사 시간표 CSV + 환승 CSV → 탐색 입력. 자정 표기와 빈 값 처리 |
| `stations.py` | 1~8호선 역 좌표 로드, 9호선 2·3단계 좌표 로드(호선·역명 매칭), 역·정류소 이름으로 찾기 (선택용) |
| `bus_stops.py` | 서울시 버스정류소 위치 xlsx (11,223개, 정류소 ID `B:` + ARS_ID) |
| `bus_routes.py` | 서울시 노선별 정류소 xlsx → 노선 정의 (정류소 순서, 거리 기반 구간시간 추정, 노선 키 ROUTE_ID) |
| `bus_service.py` | 서울시 노선 기본정보 (2024 스냅샷) → 첫차·막차, 배차간격 추정 |
| `bus_data.py` | 버스 운행표 생성(첫차~막차, 배차간격), TAGO 응답 파싱, JSON 로더 |
| `realtime.py` | 서울 버스·지하철 실시간 응답 파싱, 호출 함수(본인 키 필요), 다음 차량 ETA 반영 |
| `geo.py` | 거리, 도보시간, 근접 정류소 쌍 |
| `planner.py` | 적재 → 실시간 보정 → 빠른 경로·안전 경로 탐색 → 결과 정리, 첫차·막차 안내 |
| `docs/index.html`, `docs/engine.js` | GitHub Pages용 정적 페이지. 서버 없이 같은 계산을 브라우저에서 수행 |
| `docs/data/data.json` | 페이지용 데이터 (`export_web_data.py`로 생성, 공공데이터 파생물) |
| `export_web_data.py` | 원본 데이터 → `docs/data/data.json`, 검증 기준값 `docs/data/parity.json` |
| `web_engine_test.js` | 브라우저 엔진이 Python 계산과 같은 결과를 내는지 검증 (Node) |
| `web.py` | 폰에서 쓰는 웹 화면 (표준 라이브러리만 사용). 출발·도착·시각 입력, 후보 선택, 경로 표시 |
| `app.py` | 명령줄 실행 도구. 역·정류소 이름으로 출발·도착을 고르고 경로를 출력. `--realtime`은 본인 키 필요 |
| `check_data.py` | `data/` 파일 존재·열림·행 수·기준일 점검. 90일 넘은 자료에 경고 |
| `run_case.py` | 첫 테스트 케이스 (석촌고분 → 홍대입구, 평일) |
| `test_raptor.py`, `test_app.py` | 테스트 42개 (RAPTOR 4 + 앱 38, 합성 데이터와 실제 파일 케이스). 전부 통과 + 엔진 검증 300/300 (`web_engine_test.js`) |

## 페이지 데이터 다시 만들기 (원본 데이터가 있어야 함)
```bash
python3 export_web_data.py --cases 300   # docs/data/data.json, parity.json 생성 (약 2분)
node web_engine_test.js                  # 엔진 결과가 Python과 300/300 일치하는지 확인
```
정적 페이지는 `docs/` 폴더를 그대로 올리면 된다 (GitHub Pages: main 브랜치, /docs 폴더).

## 실행
```bash
cd /home/user/subway-router
pip install -r requirements.txt   # openpyxl (xlsx 읽기)
python3 test_raptor.py && python3 test_app.py   # 테스트
python3 check_data.py                            # 데이터 점검
python3 run_case.py                              # 실데이터 케이스
python3 app.py --from 석촌고분 --to 홍대입구 --time 08:00
python3 app.py --from 석촌고분 --to 홍대입구 --time now
python3 web.py                  # 이 컴퓨터에서 http://127.0.0.1:8000
python3 web.py --host 0.0.0.0   # 같은 Wi-Fi의 폰: http://<이 컴퓨터 IP>:8000
```
폰 접속: 컴퓨터와 폰을 같은 Wi-Fi에 연결한 뒤 컴퓨터의 IP 주소(예: 192.168.0.12)를 폰 브라우저에 입력합니다. 방화벽이 8000 포트를 막으면 허용해야 합니다. 서버는 로컬 네트워크에서만 쓰세요. 인터넷에 공개하는 용도가 아닙니다.
`app.py` 규칙:
- 이름이 정확히 같은 지하철역이 있으면 그 역을 쓴다 (여러 호선 환승역이면 모두 출발·도착으로 쓴다). 같은 이름의 버스 정류소는 무시한다.
- 그 밖에 후보가 여럿이면 목록을 보여주고 종료한다. `--from-id` / `--to-id`로 ID(예: `9:4132`, `B:24001`)를 골라 다시 실행한다.
- `--time`은 `HH:MM` 또는 `now`(한국 시간). 결과에 '(배차 추정)'이 붙은 버스 구간이 있으면 추정 경고를 함께 낸다.
```python
from pathlib import Path
from planner import Planner, format_plan
d = Path("data")
p = Planner.from_csv(
    d / "raw_20260901/subway_timetable_20260901.csv",
    d / "raw_transfer/transfer_distance_time.csv",
    daytype="DAY",
    station_coords_csv=d / "raw_station_coords/station_coords.csv",
    bus_stops_xlsx=d / "raw_bus_stops/bus_stops_20261102.xlsx",
    bus_route_xlsx=d / "raw_bus_routes/route_stops_20261102.xlsx",
    bus_basic_xlsx=d / "raw_bus_route_info/route_basic_2024-04.xlsx",
)
print(p.find_station("당산"))                       # [('2:0237', '2호선 당산'), ('9:4113', '9호선 당산')]
r = p.plan(["9:4132"], ["2:0239"], depart=8 * 3600)  # 석촌고분 → 홍대입구
print(format_plan(r.fastest, p.names)); print(format_plan(r.robust, p.names))
```

## 알고리즘 목록
(도보 환승: 탑승으로 도착한 정류장에서 도보로 닿는 곳을 시각 순서로 넓힌다. 실행 순서에 따라 결과가 달라지지 않도록 고쳤다.)
1. **최단 도착 경로 (RAPTOR)**: 환승 횟수별로 정류장 도착 최단시각을 갱신. 방향과 급행 여부를 구분하지 않는다.
2. **환승 여유**: 열차에서 내린 뒤 다른 수단을 탈 때만 둔다. 기본값(초): 지하철→지하철 60, 지하철→버스 180, 버스→지하철 180, 버스→버스 240 (가정값).
3. **도보 환승**: 지하철끼리는 공식 환승 CSV만 사용한다. 버스 정류소와 지하철역은 300m 이내면 도보로 잇는다 (1.2m/s, 직선거리×1.3 가정). 도보에는 추가 여유를 두지 않는다.
4. **안전 경로**: 여유 × 1.5로 다시 탐색한다. 빠른 경로가 놓치기 쉬운 환승을 피한 결과를 함께 보여준다.
5. **실시간 보정**: 지금 출발일 때만 의미가 있다. 정류소에서 다음 차량의 예정 도착(초)을 그 노선의 다음 운행에 반영하고, 탐색 후 원래 운행표로 되돌린다. 버스는 ROUTE_ID로, 지하철은 노선 이름으로 맞춘다.
6. **버스 배차 추정**: 첫차~막차 사이를 배차간격으로 펼친다. 배차간격은 왕복시간 ÷ 차량 대수로 추정한다 (속도 15km/h 가정).
7. **첫차·막차 안내**: 경로가 없으면 막차가 지났는지, 첫차 전인지 알려준다. 첫차 전에 출발하면 첫차를 기다려 계산한다.
8. **역·정류소 선택**: 역 이름 부분 일치로 후보를 찾는다. 같은 이름의 역이 여러 호선이면 모두 보여준다. 버스 정류소는 선택 목록에 넣지 않는다 (지하철 역만).
9. **시간표 표기 처리**: 자정을 넘는 열차는 24시 이상으로 적혀 있다. 한 운행이 12시간 넘게 걸치면 0~12시 표기를 다음날로 옮긴다. `00:00:00`은 실제 자정이 아니라 빈 값을 채운 자리표시자로 보고 없는 시각으로 처리한다.

## 실행 확인된 것
- 석촌고분 → 홍대입구 (평일, 실제 시간표)
  - 07:00 출발 → 07:45 (완행만 07:52)
  - 08:00 출발 → 08:48 (완행만 08:53). 상행 완행 → 석촌에서 하행 급행 → 당산 → 2호선
  - 18:00 출발 → 18:47 (안전 경로 18:48)
  - 23:50 출발 → 익일 00:48
- 무작위 버스 정류소 30곳 × 목적지 2곳 × 출발 2회 (총 116개 경로): 시간 순서가 모두 맞고(도착 ≥ 출발, 구간 순서 정상), 100개에 버스 구간이 들어간다.
  - 예: 묵2동주민센터 → 7호선 먹골 → 태릉입구 → 버스 2114 → 봉화산 → 6호선 연신내 → 합정 → 2호선 홍대입구 (08:00 출발, 08:41 도착)
- 1~8호선 역 좌표 276개를 시간표 역사코드와 맞춤.
- 테스트 40개 통과 (`test_raptor.py` 4, `test_app.py` 36). `app.py` CLI로 석촌고분 → 홍대입구 08:00 → 08:48 재현 확인.

## 데이터 현황
| 데이터 | 상태 |
|---|---|
| 지하철 시간표 (서울교통공사, 15098251, 기준 20260901) | 받음 |
| 환승 소요시간 (서울교통공사, 15044419) | 받음 |
| 1~8호선 역 좌표 (서울교통공사, 15099316, 2025-08-14 기준) | 받음 |
| 서울 버스 정류소 위치 (서울시, OA-15067, 20261102.xlsx, 11,223개) | 받음 (`data/raw_bus_stops/`) |
| 서울 버스 노선별 정류소 (OA-1095, 20261102.xlsx, 41,831행) | 받음 (`data/raw_bus_routes/`) |
| 서울 버스 노선 기본정보 (OA-15262, 2024-01-01 기준 스냅샷, seq 25) | 받음 (`data/raw_bus_route_info/`). 첫차·막차는 2024년 기준. 배차간격 없음 → 추정 |
| 9호선 2·3단계 역 좌표 (서울교통공사, OA-22447, 2026-01-31 기준) | 받음 (`data/raw_9line_coords/`). 언주~중앙보훈병원 13개, 호선·역명으로 맞춤 |
| 9호선 1단계(개화~신논현) 역 좌표 | **없음**. 서울 열린데이터에서 찾은 다른 역 목록·좌표 후보(OA-22449, 22497, 22501, 22462, 22500, 22477)는 좌표 파일이 아니었다 |
| 버스 실시간 도착 (서울시, data.go.kr 15000314) | 문서만 확인, 키 필요 |
| 지하철 실시간 도착 (서울 열린데이터) | 키 필요 |
| TAGO 노선정보 (15098529) | 문서만 확인, 키 필요 (배차간격·첫막차 정확 값) |

## 확인 안 된 것 / 한계
- **운행 정보가 2024년 기준이다.** 첫차·막차는 2024-01-01 기준 값이다. 현재 시간표와 다를 수 있다.
- **배차간격은 추정치다.** 파일에 배차간격이 없어 '왕복시간 ÷ 차량 대수'로 계산했다. 왕복시간은 거리×2 ÷ 15km/h 가정이다. 정확한 값은 TAGO나 실시간 API가 필요하다. 추정값은 2~116분 범위다.
- **운행 정보가 있는 노선은 587개(노선 정류소 파일 715개 중)다.** 나머지 노선은 운행표가 비어서 탐색에 나오지 않는다.
- **구간 소요시간은 추정이다.** 정류소 간 거리 × 1.3 ÷ 15km/h. 신호·정체·정차 시간은 반영하지 않았다.
- **9호선 1단계(개화~신논현) 역은 좌표가 없다.** 좌표가 없는 역은 버스와 도보로 잇지 않는다. 9호선 2·3단계 13개 역은 좌표가 있다.
- **11월 9호선 시간표 반영 여부** 미확인 (파일 기준일 20260901, 카탈로그 수정일 2026-09-14).
- 실시간은 다음 1대만 반영한다. 그 뒤 지연은 모델링하지 않았다. 안전 배수는 통계 모델이 아니라 근사치다.
- 혼잡도, 운행 취소, 우회 노선은 다루지 않는다.
- **가정값 목록 (실데이터로 아직 검증 안 됨)**
  - 지하철 방향 매핑: 상행→UP, 하행→DOWN, 내선→IN, 외선→OUT (`realtime.py`의 `SUBWAY_DIRECTION`). 실시간 응답으로 확인 필요.
  - 환승 여유 60/180/240초, 도보 우회계수 1.3, 근접 300m, 버스 속도 15km/h.
  - 버스 배차간격은 2024년 자료로 추정. 현재 운행과 다를 수 있다.
- 자료 기준일: 지하철 시간표 2026-09-01 (101일 전, 최신 자료 확인 필요), 노선 기본정보 2024-04 (오래됨). `check_data.py`가 이 경고를 출력한다.

## 데이터 파일 위치 (저장소에 없음, 따로 받아서 넣기)
`data/`는 저장소에 올리지 않았습니다. 아래 경로에 파일을 넣고 `python3 check_data.py`로 확인하세요.

| 경로 (`data/` 아래) | 내용 | 받는 곳 |
|---|---|---|
| `raw_20260901/subway_timetable_20260901.csv` | 지하철 시간표 (cp949) | 공공데이터포털 15098251 |
| `raw_transfer/transfer_distance_time.csv` | 환승 소요시간 | 공공데이터포털 15044419 |
| `raw_station_coords/station_coords.csv` | 1~8호선 역 좌표 | 공공데이터포털 15099316 (받은 파일 이름을 이 이름으로 바꾸기) |
| `raw_9line_coords/서울교통공사_9호선2_3단계_지하철역_위경도_좌표_20260131.csv` | 9호선 2·3단계 역 좌표 | [서울 열린데이터광장 OA-22447](https://data.seoul.go.kr/dataList/OA-22447/F/1/datasetView.do) (파일 2번) |
| `raw_bus_stops/bus_stops_20261102.xlsx` | 버스 정류소 위치 | 서울 열린데이터광장 OA-15067 |
| `raw_bus_routes/route_stops_20261102.xlsx` | 노선별 정류소 | 서울 열린데이터광장 OA-1095 |
| `raw_bus_route_info/route_basic_2024-04.xlsx` | 노선 기본정보 (2024-01-01 스냅샷) | 서울 열린데이터광장 OA-15262 (seq 25) |

9호선 2·3단계 파일은 명령으로도 받을 수 있습니다 (확인된 방법):
```bash
mkdir -p data/raw_9line_coords
curl -s -X POST -H "Referer: https://data.seoul.go.kr/" \
  --data-urlencode "infId=OA-22447" --data-urlencode "seqNo=2" \
  --data-urlencode "seq=2" --data-urlencode "infSeq=2" \
  "https://datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do?&useCache=false" \
  -o "data/raw_9line_coords/서울교통공사_9호선2_3단계_지하철역_위경도_좌표_20260131.csv"
```

## 데이터 받기 메모
- data.go.kr 파일: `/data/<id>/fileData.do` → `/tcs/dss/selectFileDataDownload.do`(POST) → `/cmm/cmm/check-limit.json` → `/cmm/cmm/fileDownload.do`. 캡차가 요구되면 받지 않는다.
- 서울 열린데이터 파일: 페이지의 `downloadFile(seq)` → `datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do` (POST: infId, infSeq, seq). infSeq는 페이지 폼(frmFile)의 값을 쓴다. 값이 틀리면 "잘못된 접근" 응답이 온다.
- 프록시 연결이 자주 끊겨서 `--retry`와 `--cacert /root/.ccr/ca-bundle.crt`를 썼다.
- 일부 xlsx는 읽기 전용 모드에서 행 수가 잘못 나온다(dimension 오류). `openpyxl.load_workbook(path, data_only=True)`로 연다.
