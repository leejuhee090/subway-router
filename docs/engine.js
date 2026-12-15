/* 지하철·버스 경로 탐색 (브라우저용). raptor.py·planner.py·bus_data.py와 같은 계산을 한다.
 * 서버가 필요 없다. 데이터는 data/data.json (export_web_data.py가 만든다).
 * 브라우저와 Node 둘 다에서 쓸 수 있게 만들었다 (web_engine_test.js에서 Node로 검증).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.SubwayEngine = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';
  var INF = Infinity;
  var SAFETY_LEVELS = [['fastest', 1.0], ['robust', 1.5]];
  var MAX_RIDES = 4;

  function PlaceError(message, candidates) {
    this.message = message;
    this.candidates = candidates || [];
  }
  PlaceError.prototype = Object.create(Error.prototype);
  PlaceError.prototype.name = 'PlaceError';

  function fmt(sec) {
    var day = sec >= 86400 ? '익일 ' : '';
    sec = sec % 86400;
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60);
    return day + (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
  }

  function plainName(disp) {
    return disp.replace(/\s*\(\d+\)$/, '').replace(/^\d+호선\s*/, '').replace(/ /g, '');
  }

  // (시각, 이름) 순서의 최소 힙 (도보 단계용)
  function MinHeap() { this.a = []; }
  MinHeap.prototype.size = function () { return this.a.length; };
  MinHeap.prototype._less = function (x, y) { return x[0] < y[0] || (x[0] === y[0] && x[1] < y[1]); };
  MinHeap.prototype.push = function (t, s) {
    var a = this.a, item = [t, s], i = a.length;
    a.push(item);
    while (i > 0) {
      var p = (i - 1) >> 1;
      if (!this._less(item, a[p])) break;
      a[i] = a[p]; i = p;
    }
    a[i] = item;
  };
  MinHeap.prototype.pop = function () {
    var a = this.a, top = a[0], last = a.pop();
    if (a.length) {
      var i = 0, n = a.length;
      for (;;) {
        var l = 2 * i + 1, r = l + 1, m = i;
        var cand = last;
        if (l < n && this._less(a[l], cand)) { m = l; cand = a[l]; }
        if (r < n && this._less(a[r], cand)) { m = r; cand = a[r]; }
        if (m === i) break;
        a[i] = a[m]; i = m;
      }
      a[i] = last;
    }
    return top;
  };

  function Engine(data) {
    var self = this;
    this.names = data.names;
    this.transferBuffer = data.transfer_buffer;
    this.modeBuffers = {};
    data.buffers.forEach(function (b) { self.modeBuffers[b[0] + '|' + b[1]] = b[2]; });
    this.safety = 1.0;
    this.footpaths = data.footpaths;
    this.routes = [];
    this.stopRoutes = new Map();
    this.estimatedNames = new Set();

    data.subway_routes.forEach(function (sr) {
      self._addRoute({ mode: 'subway', name: sr.name, stops: sr.stops, trips: sr.trips,
                       count: sr.trips.length, key: '', estimated: false });
    });
    data.bus_routes.forEach(function (br) {
      var count = br.last >= br.first ? Math.floor((br.last - br.first) / br.headway) + 1 : 0;
      self._addRoute({ mode: 'bus', name: br.name, stops: br.stops, key: br.key,
                       offsets: br.offsets, first: br.first, headway: br.headway,
                       count: count, estimated: !!br.estimated });
    });
  }

  Engine.prototype._addRoute = function (route) {
    var r = this.routes.length;
    this.routes.push(route);
    if (route.estimated) this.estimatedNames.add(route.name);
    var self = this;
    route.stops.forEach(function (s, j) {
      if (!self.stopRoutes.has(s)) self.stopRoutes.set(s, []);
      self.stopRoutes.get(s).push([r, j]);
    });
    if (route.mode === 'subway') {
      // 정류장별 출발시각 색인 (출발시각, 같으면 운행 순번 순서: Python의 안정 정렬과 같다)
      route.order = []; route.deps = [];
      for (var j = 0; j < route.stops.length; j++) {
        var idx = [];
        for (var i = 0; i < route.count; i++) idx.push(i);
        idx.sort(function (a, b) {
          var da = route.trips[a][2 * j + 1], db = route.trips[b][2 * j + 1];
          return da - db || a - b;
        });
        route.order.push(idx);
        route.deps.push(idx.map(function (i) { return route.trips[i][2 * j + 1]; }));
      }
    }
  };

  // 운행 i, 정류장 j의 도착·출발 (초). 버스는 배차간격으로 펼쳐서 계산한다 (bus_data.expand_trips와 같다).
  Engine.prototype.arr = function (route, i, j) {
    if (route.mode === 'bus') return (route.first + i * route.headway) * 60 + route.offsets[j];
    return route.trips[i][2 * j];
  };
  Engine.prototype.dep = function (route, i, j) {
    if (route.mode === 'bus') return (route.first + i * route.headway) * 60 + route.offsets[j];
    return route.trips[i][2 * j + 1];
  };

  // 정류장 j에서 시각 t 이후(포함) 처음 출발하는 운행 번호. 없으면 null.
  Engine.prototype.nextTrip = function (route, j, t) {
    if (route.count === 0) return null;
    if (route.mode === 'bus') {
      var base = route.first * 60 + route.offsets[j], step = route.headway * 60;
      var i = t > base ? Math.ceil((t - base) / step) : 0;
      return i < route.count ? i : null;
    }
    var deps = route.deps[j], lo = 0, hi = deps.length;
    while (lo < hi) {
      var mid = (lo + hi) >> 1;
      if (deps[mid] < t) lo = mid + 1; else hi = mid;
    }
    return lo < deps.length ? route.order[j][lo] : null;
  };

  // 정류장의 (첫 출발, 막차 출발). 운행이 없으면 null.
  Engine.prototype.serviceWindow = function (stop) {
    var self = this, first = null, last = null;
    (this.stopRoutes.get(stop) || []).forEach(function (rj) {
      var route = self.routes[rj[0]], j = rj[1];
      if (route.count === 0) return;
      var f, l;
      if (route.mode === 'bus') { f = self.dep(route, 0, j); l = self.dep(route, route.count - 1, j); }
      else { f = route.deps[j][0]; l = route.deps[j][route.deps[j].length - 1]; }
      first = first === null ? f : Math.min(first, f);
      last = last === null ? l : Math.max(last, l);
    });
    return first === null ? null : [first, last];
  };

  // 환승 여유 표: [이전 수단][다음 수단] (safety가 바뀔 때마다 다시 만든다)
  var MODE_INDEX = { subway: 0, bus: 1 };
  Engine.prototype._buildBufferTable = function () {
    var self = this, tab = [[0, 0], [0, 0]], modes = ['subway', 'bus'];
    modes.forEach(function (from, a) {
      modes.forEach(function (to, b) {
        var base = self.modeBuffers[from + '|' + to];
        if (base === undefined) base = self.transferBuffer;
        tab[a][b] = Math.round(base * self.safety);
      });
    });
    this.bufTab = tab;
  };

  // raptor.search와 같은 RAPTOR 탐색. 반환: {arrival, segs} 또는 null.
  Engine.prototype.search = function (origins, dests, depart) {
    var self = this;
    var cur = new Map();
    origins.forEach(function (s) { cur.set(s, [depart, ['start']]); });
    origins.forEach(function (s) {
      (self.footpaths[s] || []).forEach(function (p) {
        var nb = p[0], w = p[1];
        var t = cur.has(nb) ? cur.get(nb)[0] : INF;
        if (depart + w < t) cur.set(nb, [depart + w, ['walk', s, w]]);
      });
    });
    var best = new Map();
    cur.forEach(function (v, s) { best.set(s, v[0]); });
    var rounds = [cur];
    var marked = new Set(cur.keys());

    for (var round = 0; round < MAX_RIDES; round++) {
      var prev = rounds[rounds.length - 1];
      cur = new Map(prev);

      // 1) 표시된 정류장을 지나는 노선, 노선마다 가장 앞 정차 순번부터
      var queue = new Map();
      Array.from(marked).sort().forEach(function (s) {
        (self.stopRoutes.get(s) || []).forEach(function (rj) {
          var r = rj[0], j = rj[1];
          if (!queue.has(r) || j < queue.get(r)) queue.set(r, j);
        });
      });

      // 2) 노선을 따라가며 승차·하차 갱신
      var newMarked = new Set();
      queue.forEach(function (j0, r) {
        var route = self.routes[r];
        var trip = null, bj = null, bstop = null;
        for (var j = j0; j < route.stops.length; j++) {
          var s = route.stops[j];
          if (trip !== null) {
            var arr = self.arr(route, trip, j);
            var b = best.has(s) ? best.get(s) : INF;
            if (arr < b) {
              cur.set(s, [arr, ['ride', r, trip, bj, bstop, j]]);
              best.set(s, arr);
              newMarked.add(s);
            }
          }
          if (prev.has(s)) {
            var lab = prev.get(s), tPrev = lab[0], why = lab[1];
            var gap = why[0] === 'ride' ? self.bufTab[MODE_INDEX[self.routes[why[1]].mode]][MODE_INDEX[route.mode]] : 0;
            var nt = self.nextTrip(route, j, tPrev + gap);
            if (nt !== null && (trip === null || self.dep(route, nt, j) < self.dep(route, trip, j))) {
              trip = nt; bj = j; bstop = s;
            }
          }
        }
      });

      // 3) 도보 환승 (이번 라운드에서 탑승으로 도착한 정류장에서만)
      var heap = new MinHeap();
      Array.from(newMarked).sort().forEach(function (s) { heap.push(cur.get(s)[0], s); });
      while (heap.size()) {
        var top = heap.pop();  // 가장 이른 (시각, 이름) 항목 (raptor.py의 heapq와 같은 순서)
        var tS = top[0], s = top[1];
        if (tS !== cur.get(s)[0]) continue;  // 더 빠른 시각으로 이미 갱신된 항목
        (self.footpaths[s] || []).forEach(function (p) {
          var nb = p[0], w = p[1];
          var b = best.has(nb) ? best.get(nb) : INF;
          if (tS + w < b) {
            cur.set(nb, [tS + w, ['walk', s, w]]);
            best.set(nb, tS + w);
            newMarked.add(nb);
            heap.push(tS + w, nb);
          }
        });
      }

      rounds.push(cur);
      marked = newMarked;
      if (marked.size === 0) break;
    }

    // 4) 도착 후보 중 가장 빠른 것 (같으면 환승이 적은 쪽)
    var bestT = INF, bestK = null, bestD = null;
    rounds.forEach(function (tau, k) {
      dests.forEach(function (d) {
        if (tau.has(d) && tau.get(d)[0] < bestT) { bestT = tau.get(d)[0]; bestK = k; bestD = d; }
      });
    });
    if (bestK === null) return null;

    // 5) 역추적
    var segs = [], s2 = bestD, k2 = bestK;
    for (;;) {
      var why2 = rounds[k2].get(s2)[1];
      if (why2[0] === 'start') break;
      if (why2[0] === 'walk') {
        segs.push(['walk', why2[1], s2, why2[2]]);
        s2 = why2[1];
      } else {
        var route2 = self.routes[why2[1]], trip2 = why2[2], bj2 = why2[3], bstop2 = why2[4], aj = why2[5];
        segs.push(['ride', route2.name, bstop2, s2, self.dep(route2, trip2, bj2), self.arr(route2, trip2, aj)]);
        s2 = bstop2;
        k2 -= 1;
      }
    }
    segs.reverse();
    return { arrival: bestT, segs: segs };
  };

  Engine.prototype._diagnose = function (origins, depart) {
    var first = null, last = null, self = this;
    origins.forEach(function (s) {
      var w = self.serviceWindow(s);
      if (!w) return;
      first = first === null ? w[0] : Math.min(first, w[0]);
      last = last === null ? w[1] : Math.max(last, w[1]);
    });
    if (first === null) return '출발 정류장의 운행 정보가 없습니다.';
    if (depart > last) return '막차가 지났습니다 (막차 ' + fmt(last) + ').';
    if (depart < first) return '첫차 전입니다 (첫차 ' + fmt(first) + ').';
    return '운행 시간 안인데 경로를 찾지 못했습니다. 데이터 범위를 확인하세요.';
  };

  // planner.plan: 빠른 경로(여유 1.0)와 안전 경로(여유 1.5)
  Engine.prototype.plan = function (origins, dests, depart) {
    var found = {};
    try {
      for (var i = 0; i < SAFETY_LEVELS.length; i++) {
        this.safety = SAFETY_LEVELS[i][1];
        this._buildBufferTable();
        found[SAFETY_LEVELS[i][0]] = this.search(origins, dests, depart);
      }
    } finally {
      this.safety = 1.0;
    }
    var make = function (label) {
      var r = found[label];
      return r ? { label: label, arrival: r.arrival, segments: r.segs } : null;
    };
    var fastest = make('fastest');
    return {
      fastest: fastest,
      robust: make('robust'),
      message: fastest ? '' : (origins.concat(dests).some(function (s) { return s.indexOf('X:') === 0; })
        ? '열차 시간표가 없는 역이 포함되어 열차 경로를 계산할 수 없습니다.'
        : this._diagnose(origins, depart))
    };
  };

  // 역·정류소 이름 찾기 (stations.py의 find_stations / find_bus_stops와 같은 규칙)
  Engine.prototype.findStations = function (query, busOnly, limit) {
    var q = query.replace(/ /g, '');
    if (!q) return [];
    var hits = [], names = this.names;
    Object.keys(names).forEach(function (sid) {
      var isBus = sid.indexOf('B:') === 0;
      if (isBus !== busOnly) return;
      if (names[sid].replace(/ /g, '').indexOf(q) !== -1) hits.push([sid, names[sid]]);
    });
    hits.sort(function (a, b) { return a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0); });
    return limit ? hits.slice(0, limit) : hits;
  };

  // app.py의 resolve와 같은 규칙. 이름이 정해지지 않으면 PlaceError (후보 목록 포함)
  Engine.prototype.resolve = function (query, givenId, label) {
    if (givenId) {
      if (!Object.prototype.hasOwnProperty.call(this.names, givenId)) {
        throw new PlaceError(label + ": 정류소 ID '" + givenId + "'를 찾을 수 없습니다.");
      }
      return [givenId];
    }
    var cands = this.findStations(query, false).concat(this.findStations(query, true, 30));
    if (!cands.length) throw new PlaceError(label + ": '" + query + "'에 해당하는 역·정류소가 없습니다.");
    if (cands.length === 1) return [cands[0][0]];
    var q = query.replace(/ /g, '');
    var exact = cands.filter(function (c) { return c[0].indexOf('B:') !== 0 && plainName(c[1]) === q; });
    if (exact.length) return exact.map(function (c) { return c[0]; });
    var flag = label === '출발' ? '--from-id' : '--to-id';
    throw new PlaceError(label + ": '" + query + "' 후보가 여러 개입니다. " + flag + ' 로 하나를 고르세요.', cands);
  };

  // app.py의 run()과 같은 텍스트 결과
  Engine.prototype.describe = function (srcText, dstText, origins, dests, depart, result) {
    var self = this, names = this.names;
    var nm = function (ids) { return ids.map(function (s) { return names[s] || s; }).join(', '); };
    var out = ['출발 ' + srcText + ' (' + nm(origins) + ') → 도착 ' + dstText + ' (' + nm(dests) + ')',
               '출발 시각 ' + fmt(depart)];
    out.push(this._formatPlan(result.fastest));
    if (result.robust && (!result.fastest || result.robust.arrival !== result.fastest.arrival)) {
      out.push('[robust] 환승 여유를 늘린 경로:');
      out.push(this._formatPlan(result.robust));
    }
    if (result.message) out.push('※ ' + result.message);
    var used = [result.fastest, result.robust].some(function (p) {
      return p && p.segments.some(function (sg) { return sg[0] === 'ride' && self.estimatedNames.has(sg[1]); });
    });
    if (used) out.push("※ 표시된 '(배차 추정)' 버스 구간은 2024년 노선 자료 기반 추정치입니다. 실제 시간표와 다를 수 있습니다.");
    return out.join('\n');
  };

  Engine.prototype._formatPlan = function (plan) {
    var names = this.names, self = this;
    if (!plan) return '경로 없음';
    var lines = ['[' + plan.label + '] 도착 ' + fmt(plan.arrival)];
    plan.segments.forEach(function (sg) {
      if (sg[0] === 'ride') {
        var tag = self.estimatedNames.has(sg[1]) ? ' (배차 추정)' : '';
        lines.push('  승차 ' + sg[1] + tag + ': ' + (names[sg[2]] || sg[2]) + ' ' + fmt(sg[4]) +
                   ' → ' + (names[sg[3]] || sg[3]) + ' ' + fmt(sg[5]));
      } else {
        lines.push('  도보 ' + (names[sg[1]] || sg[1]) + ' → ' + (names[sg[2]] || sg[2]) + ' ' + sg[3] + '초');
      }
    });
    return lines.join('\n');
  };

  // 한 번에: 이름 → 정류소 → 경로 → 텍스트
  Engine.prototype.route = function (src, dst, depart, srcId, dstId) {
    var origins = this.resolve(src, srcId || null, '출발');
    var dests = this.resolve(dst, dstId || null, '도착');
    var result = this.plan(origins, dests, depart);
    return { text: this.describe(src, dst, origins, dests, depart, result), result: result };
  };

  return { Engine: Engine, PlaceError: PlaceError, fmt: fmt };
});
