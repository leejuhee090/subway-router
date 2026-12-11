// 브라우저 엔진(docs/engine.js)이 Python 계산(planner.plan)과 같은 결과를 내는지 검증한다.
//   node web_engine_test.js
// 기준값: docs/data/parity.json (export_web_data.py --cases 300 으로 생성)
const fs = require('fs');
const path = require('path');
const { Engine } = require('./docs/engine.js');

const dir = path.join(__dirname, 'docs', 'data');
const data = JSON.parse(fs.readFileSync(path.join(dir, 'data.json'), 'utf8'));
const cases = JSON.parse(fs.readFileSync(path.join(dir, 'parity.json'), 'utf8'));

const t0 = Date.now();
const eng = new Engine(data);
console.log(`엔진 준비 ${Date.now() - t0} ms, 노선 ${eng.routes.length}개`);

let ok = 0, bad = [];
const t1 = Date.now();
for (const c of cases) {
  const res = eng.plan([c.origin], [c.dest], c.depart);
  const f = res.fastest ? res.fastest.arrival : null;
  const r = res.robust ? res.robust.arrival : null;
  // 텍스트(화면에 보이는 결과)까지 같아야 한다
  const names = data.names;
  const text = eng.route(names[c.origin], names[c.dest], c.depart, c.origin, c.dest).text;
  if (f === c.fastest && r === c.robust && text === c.text) ok++;
  else bad.push({ ...c, js_fastest: f, js_robust: r, text_same: text === c.text });
}
console.log(`일치 ${ok}/${cases.length} (${Date.now() - t1} ms)`);
if (bad.length) {
  console.log('불일치 예:', JSON.stringify(bad.slice(0, 5), null, 1));
  process.exitCode = 1;
}
