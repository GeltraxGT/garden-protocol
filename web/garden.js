'use strict';
/* Garden Protocol demo — in-browser simulation mirroring the CONTRACT rules.
   Not the Python core; numbers are illustrative, not benchmark results.
   Zero external resources. Deterministic per seed; the demand trace is a
   pure function of (seed, season), so every policy faces identical demand. */

var SEED = 42;
var BED_COUNT = 6;
var BED_CPU = 100, BED_MEM = 100, NUTRIENT_MAX = 100;
var SEASONS = ['Spring', 'Summer', 'Autumn', 'Winter'];

/* kind: cpu, mem, nutrient draw (negative = produces), base demand count,
   seasonal multipliers [spring, summer, autumn, winter], value, shape. */
var KINDS = {
  api:    { cpu: 18, mem: 14, nutrient: 6,  base: 5, season: [1.0, 1.4, 1.1, 0.8], value: 10, shape: 'circle',  fill: '#4a90d9' },
  cache:  { cpu: 8,  mem: 22, nutrient: -2, base: 3, season: [1.0, 1.3, 1.0, 0.9], value: 7,  shape: 'diamond', fill: '#39b5a8' },
  queue:  { cpu: 10, mem: 12, nutrient: 3,  base: 3, season: [1.1, 0.9, 1.4, 1.0], value: 6,  shape: 'bars',    fill: '#e0a83c' },
  db:     { cpu: 16, mem: 26, nutrient: 9,  base: 3, season: [1.0, 1.1, 1.2, 1.0], value: 11, shape: 'cylinder',fill: '#8a6fd6' },
  worker: { cpu: 22, mem: 12, nutrient: 5,  base: 4, season: [0.9, 0.8, 1.5, 1.2], value: 8,  shape: 'triangle',fill: '#d97b4a' },
  ml:     { cpu: 34, mem: 30, nutrient: 14, base: 2, season: [1.2, 0.7, 1.3, 1.4], value: 14, shape: 'hexagon', fill: '#c94f7c' },
  static: { cpu: 6,  mem: 8,  nutrient: 1,  base: 3, season: [1.0, 1.5, 0.9, 0.7], value: 4,  shape: 'square',  fill: '#7fa653' },
  search: { cpu: 20, mem: 20, nutrient: 8,  base: 2, season: [1.1, 1.2, 1.0, 0.9], value: 9,  shape: 'ring',    fill: '#4a6fd9' }
};
var KIND_NAMES = Object.keys(KINDS);

/* Symmetric companion scores: positive helps, negative harms.
   cache beside api/search: hits spare the origin. queue beside worker:
   work arrives where it is consumed. static beside cache: edge hits.
   db beside queue: writes are smoothed. ml beside api: gpu/cpu bursts add
   latency. ml beside db and search beside db: io-heavy kinds together.
   worker beside worker: cpu contention. */
var COMPANION = {};
function pair(a, b, score) {
  COMPANION[a + '|' + b] = score; COMPANION[b + '|' + a] = score;
}
pair('cache', 'api', 0.9); pair('cache', 'search', 0.7);
pair('queue', 'worker', 0.8); pair('static', 'cache', 0.6);
pair('db', 'queue', 0.5); pair('api', 'db', 0.2);
pair('ml', 'api', -0.9); pair('ml', 'db', -0.6);
pair('search', 'db', -0.7); pair('worker', 'worker', -0.5);
pair('ml', 'ml', -0.4); pair('api', 'api', -0.2);
function companion(a, b) { return COMPANION[a + '|' + b] || 0; }

/* Deterministic RNG (mulberry32). */
function rng(seed) {
  var t = seed >>> 0;
  return function () {
    t += 0x6D2B79F5;
    var r = Math.imul(t ^ (t >>> 15), 1 | t);
    r ^= r + Math.imul(r ^ (r >>> 7), 61 | r);
    return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
  };
}

/* Demand for a season: pure function of seed+season — identical trace for
   garden, binpack and random. Returns [{kind, cpu, mem}...]. */
function demandForSeason(seasonIndex) {
  var rand = rng(SEED * 100003 + seasonIndex * 9176 + 11);
  var phase = seasonIndex % 4;
  var services = [];
  KIND_NAMES.forEach(function (kind) {
    var k = KINDS[kind];
    var count = Math.max(0, Math.round(k.base * k.season[phase] * (0.8 + rand() * 0.5)));
    for (var i = 0; i < count; i++) {
      services.push({ kind: kind, cpu: k.cpu, mem: k.mem, id: kind + '-' + seasonIndex + '-' + i });
    }
  });
  return services;
}
/* Weed spawns: also a pure function of seed+season (which bed, how many). */
function weedSpawnForSeason(seasonIndex) {
  if (seasonIndex === 0) return [];
  var rand = rng(SEED * 7717 + seasonIndex * 31337 + 5);
  var spawns = [];
  var n = Math.floor(rand() * 3); /* 0..2 new weeds */
  for (var i = 0; i < n; i++) spawns.push(Math.floor(rand() * BED_COUNT));
  return spawns;
}
function traceId(seasonIndex) {
  var d = demandForSeason(seasonIndex);
  var counts = {};
  d.forEach(function (s) { counts[s.kind] = (counts[s.kind] || 0) + 1; });
  return KIND_NAMES.map(function (k) { return k + '×' + (counts[k] || 0); }).join(' ');
}

/* ---------- placement policies: place(services, beds, rand) -> Map id->bed */
function fits(bed, s) { return bed.usedCpu + s.cpu <= BED_CPU && bed.usedMem + s.mem <= BED_MEM; }
function put(bed, s) { bed.usedCpu += s.cpu; bed.usedMem += s.mem; bed.occupants.push(s); }

function placeRandom(services, beds, rand) {
  var order = services.slice();
  for (var i = order.length - 1; i > 0; i--) {
    var j = Math.floor(rand() * (i + 1));
    var tmp = order[i]; order[i] = order[j]; order[j] = tmp;
  }
  var assignment = {};
  order.forEach(function (s) {
    for (var b = 0; b < beds.length; b++) {
      if (fits(beds[b], s)) { put(beds[b], s); assignment[s.id] = b; return; }
    }
  });
  return assignment;
}
function placeBinpack(services, beds) {
  var order = services.slice().sort(function (a, b) {
    return (b.cpu + b.mem) - (a.cpu + a.mem) || (a.id < b.id ? -1 : 1);
  });
  var assignment = {};
  order.forEach(function (s) {
    for (var b = 0; b < beds.length; b++) {
      if (fits(beds[b], s)) { put(beds[b], s); assignment[s.id] = b; return; }
    }
  });
  return assignment;
}
function placeGarden(services, beds, prevBedByKind) {
  /* Companion-aware scoring: neighbour help/harm, nutrient balance,
     headroom, and a rotation bonus for leaving last season's bed so the
     soil (quota pool) recovers. Deterministic tie-breaking by bed index. */
  var order = services.slice().sort(function (a, b) {
    return (b.cpu + b.mem) - (a.cpu + a.mem) || (a.id < b.id ? -1 : 1);
  });
  var assignment = {};
  order.forEach(function (s) {
    var best = -1, bestScore = -Infinity;
    beds.forEach(function (bed, b) {
      if (!fits(bed, s)) return;
      var score = 0;
      bed.occupants.forEach(function (o) { score += companion(s.kind, o.kind) * 10; });
      var draw = KINDS[s.kind].nutrient;
      score += draw <= 0 ? 4 : (bed.nutrients >= draw * 4 ? 3 : -6);
      score += (1 - Math.max(bed.usedCpu, bed.usedMem) / 100) * 4; /* headroom */
      if (prevBedByKind[s.kind] !== undefined && prevBedByKind[s.kind] !== b) score += 2.5; /* rotation */
      if (score > bestScore) { bestScore = score; best = b; }
    });
    if (best >= 0) { put(beds[best], s); assignment[s.id] = best; }
  });
  return assignment;
}

/* ---------- shapes: kind is shape + written label, never colour alone */
function shapeSvg(kind) {
  var k = KINDS[kind], f = k.fill, s = '';
  if (k.shape === 'circle') s = '<circle cx="13" cy="13" r="10" fill="' + f + '"/>';
  else if (k.shape === 'diamond') s = '<polygon points="13,2 24,13 13,24 2,13" fill="' + f + '"/>';
  else if (k.shape === 'bars') s = '<rect x="3" y="5" width="4" height="16" fill="' + f + '"/><rect x="11" y="5" width="4" height="16" fill="' + f + '"/><rect x="19" y="5" width="4" height="16" fill="' + f + '"/>';
  else if (k.shape === 'cylinder') s = '<ellipse cx="13" cy="6" rx="10" ry="4" fill="' + f + '"/><rect x="3" y="6" width="20" height="14" fill="' + f + '"/><ellipse cx="13" cy="20" rx="10" ry="4" fill="' + f + '" opacity="0.65"/>';
  else if (k.shape === 'triangle') s = '<polygon points="13,3 24,23 2,23" fill="' + f + '"/>';
  else if (k.shape === 'hexagon') s = '<polygon points="13,2 23,7 23,19 13,24 3,19 3,7" fill="' + f + '"/>';
  else if (k.shape === 'square') s = '<rect x="4" y="4" width="18" height="18" fill="' + f + '"/>';
  else if (k.shape === 'ring') s = '<circle cx="11" cy="11" r="8" fill="none" stroke="' + f + '" stroke-width="4"/><line x1="17" y1="17" x2="24" y2="24" stroke="' + f + '" stroke-width="4"/>';
  return '<svg viewBox="0 0 26 26" aria-hidden="true" focusable="false">' + s + '</svg>';
}
function weedSvg() {
  return '<svg viewBox="0 0 26 26" aria-hidden="true" focusable="false">' +
    '<path d="M13 24 C13 16 13 10 13 4 M13 14 C9 12 6 9 5 5 M13 12 C17 10 20 7 21 3 M13 18 C10 17 7 15 6 12 M13 17 C16 16 19 14 20 11" ' +
    'fill="none" stroke="#9c2b2b" stroke-width="2.4" stroke-linecap="round"/></svg>';
}

/* ---------- simulation state */
var state;
function freshBeds() {
  var beds = [];
  for (var i = 0; i < BED_COUNT; i++) {
    beds.push({ usedCpu: 0, usedMem: 0, nutrients: 65, occupants: [], weeds: 0 });
  }
  return beds;
}
function reset(policy) {
  state = {
    policy: policy, season: -1, beds: freshBeds(),
    totalYield: 0, totalUnplaced: 0, weedLoss: 0, weeded: 0, weedCost: 0,
    moves: 0, depletionEvents: 0, prevBedByKind: {}, log: []
  };
  advance();
}

function advance() {
  state.season += 1;
  var season = state.season;
  var name = SEASONS[season % 4];
  var year = Math.floor(season / 4) + 1;
  var events = [];

  /* soil replenishes between seasons */
  state.beds.forEach(function (bed) {
    bed.nutrients = Math.min(NUTRIENT_MAX, bed.nutrients + 20);
    bed.usedCpu = 0; bed.usedMem = 0; bed.occupants = [];
  });

  /* winter dieback: half the standing weeds die back each winter */
  if (season % 4 === 3) {
    var died = 0;
    state.beds.forEach(function (bed) {
      var before = bed.weeds;
      bed.weeds = Math.floor(bed.weeds / 2);
      died += before - bed.weeds;
    });
    if (died) events.push('Winter dieback killed ' + died + ' weed' +
      (died > 1 ? 's' : '') + '.');
  }

  /* weeds spawn (seeded); unweeded weeds spread to a neighbouring bed */
  var spawns = weedSpawnForSeason(season);
  spawns.forEach(function (b) { state.beds[b].weeds = Math.min(4, state.beds[b].weeds + 1); });
  if (spawns.length) events.push(spawns.length + ' weed' + (spawns.length > 1 ? 's' : '') +
    ' appeared in bed' + (spawns.length > 1 ? 's' : '') + ' ' +
    spawns.map(function (b) { return b + 1; }).join(', ') + '.');
  if (state.policy !== 'garden') {
    var spread = 0;
    state.beds.forEach(function (bed, b) {
      var target = state.beds[(b + 1) % BED_COUNT];
      if (bed.weeds >= 3 && season > 0 && target.weeds < 4) {
        target.weeds += 1; spread += 1;
      }
    });
    if (spread) events.push('Unweeded beds spread ' + spread + ' more weed' +
      (spread > 1 ? 's' : '') + ' to neighbouring beds.');
  }

  /* garden policy weeds, at a yield cost; baselines do not weed */
  var seasonWeedCost = 0;
  if (state.policy === 'garden') {
    var removed = 0;
    state.beds.forEach(function (bed) { removed += bed.weeds; bed.weeds = 0; });
    if (removed) {
      seasonWeedCost = removed * 4;
      state.weeded += removed; state.weedCost += seasonWeedCost;
      events.push('Garden weeded ' + removed + ' weed' + (removed > 1 ? 's' : '') +
        ' at a cost of ' + seasonWeedCost + ' yield units.');
    }
  }

  /* placement on identical seeded demand */
  var demand = demandForSeason(season);
  var rand = rng(SEED * 424243 + season * 101 + 7);
  var assignment;
  if (state.policy === 'garden') assignment = placeGarden(demand, state.beds, state.prevBedByKind);
  else if (state.policy === 'binpack') assignment = placeBinpack(demand, state.beds);
  else assignment = placeRandom(demand, state.beds, rand);

  /* rotation moves: kinds whose (majority) bed changed since last season */
  var bedByKind = {};
  demand.forEach(function (s) {
    if (assignment[s.id] !== undefined && bedByKind[s.kind] === undefined) {
      bedByKind[s.kind] = assignment[s.id];
    }
  });
  var seasonMoves = 0;
  if (season > 0) {
    KIND_NAMES.forEach(function (kind) {
      if (state.prevBedByKind[kind] !== undefined && bedByKind[kind] !== undefined &&
          state.prevBedByKind[kind] !== bedByKind[kind]) seasonMoves += 1;
    });
  }
  state.moves += seasonMoves;
  if (season > 0) events.push(seasonMoves + ' kind' + (seasonMoves === 1 ? '' : 's') +
    ' rotated to a different bed than last season' +
    (state.policy === 'garden' ? ' (rotation lets soil recover).' : '.'));
  state.prevBedByKind = bedByKind;

  /* health + yield + nutrient accounting */
  var seasonYield = 0, healthSum = 0, placed = 0, unplaced = 0, seasonDepletion = 0;
  demand.forEach(function (s) { if (assignment[s.id] === undefined) unplaced += 1; });
  state.beds.forEach(function (bed) {
    var draw = 0;
    bed.occupants.forEach(function (s) { draw += KINDS[s.kind].nutrient; });
    var weedDrain = bed.weeds * 6;
    var available = bed.nutrients;
    var needed = Math.max(0, draw) + weedDrain;
    var sufficiency = needed === 0 ? 1 : Math.min(1, available / needed);
    if (needed > available) seasonDepletion += 1;
    bed.nutrients = Math.max(0, Math.min(NUTRIENT_MAX,
      bed.nutrients - draw - weedDrain));
    if (weedDrain) state.weedLoss += weedDrain;
    var pressure = Math.max(bed.usedCpu, bed.usedMem) / 100;
    bed.occupants.forEach(function (s) {
      var neighbour = 0, n = 0;
      bed.occupants.forEach(function (o) {
        if (o !== s) { neighbour += companion(s.kind, o.kind); n += 1; }
      });
      var health = 0.82 + (n ? (neighbour / n) * 0.35 : 0)
        + (sufficiency - 0.7) * 0.4 - Math.max(0, pressure - 0.8) * 0.5
        - Math.min(bed.weeds, 3) * 0.05;
      health = Math.max(0.15, Math.min(1.15, health));
      s.health = health;
      healthSum += health; placed += 1;
      seasonYield += KINDS[s.kind].value * health;
    });
  });
  seasonYield -= seasonWeedCost;
  state.totalYield += seasonYield;
  state.totalUnplaced += unplaced;
  state.depletionEvents += seasonDepletion;
  if (seasonDepletion) events.push('Nutrients ran short in ' + seasonDepletion +
    ' bed' + (seasonDepletion > 1 ? 's' : '') + ' — plants there are struggling.');
  if (unplaced) events.push(unplaced + ' plant' + (unplaced > 1 ? 's' : '') +
    ' found no bed and earned nothing.');

  state.last = {
    name: name, year: year, demand: demand, placed: placed, unplaced: unplaced,
    seasonYield: seasonYield,
    avgHealth: placed ? healthSum / placed : 0,
    weedsNow: state.beds.reduce(function (a, b) { return a + b.weeds; }, 0)
  };
  state.log = events.concat(state.log).slice(0, 7);
  render();
}

/* ---------- rendering */
function el(id) { return document.getElementById(id); }
function fmt(n) { return Math.round(n).toLocaleString('en-GB'); }
function healthWord(h) { return h >= 0.95 ? 'thriving' : (h >= 0.7 ? 'ok' : 'struggling'); }

function render() {
  var last = state.last;
  el('seasonline').textContent = last.name + ', year ' + last.year +
    ' — season ' + (state.season + 1) + ' · policy: ' + state.policy +
    ' · ' + last.demand.length + ' plants demanded, ' + last.placed + ' placed.';
  el('c-yield').textContent = fmt(state.totalYield) + ' units';
  el('c-yield-words').textContent = 'Yield so far: ' + fmt(state.totalYield) +
    ' value units over ' + (state.season + 1) + ' season' +
    (state.season ? 's' : '') + ' (' + fmt(last.seasonYield) +
    ' this season), after weeding costs. Served demand weighted by value and health.';
  el('c-health').textContent = Math.round(last.avgHealth * 100) + '%';
  el('c-health-words').textContent = 'Average plant health this season is ' +
    Math.round(last.avgHealth * 100) + '% — ' + healthWord(last.avgHealth) +
    ' overall, from neighbours, nutrients and capacity pressure.';
  el('c-unplaced').textContent = last.unplaced + ' (' + state.totalUnplaced + ' total)';
  el('c-weeds').textContent = last.weedsNow + ' in beds';
  el('c-weeds-words').textContent = last.weedsNow === 0
    ? 'No weeds standing. ' + state.weeded + ' weeded so far at a cost of ' +
      state.weedCost + ' yield units; weed nutrient loss so far: ' + state.weedLoss + '.'
    : last.weedsNow + ' weeds are draining nutrients (' + state.weedLoss +
      ' lost so far). Baselines never weed; garden pays to remove them.';

  el('beds').innerHTML = state.beds.map(function (bed, b) {
    var plants = bed.occupants.map(function (s) {
      var w = healthWord(s.health);
      return '<div class="plant ' + w + '" title="' + s.kind + ' — ' + w +
        ' (health ' + Math.round(s.health * 100) + '%)">' + shapeSvg(s.kind) +
        '<span class="kind">' + s.kind + '</span>' +
        '<span class="state">' + w + '</span></div>';
    }).join('');
    var weeds = '';
    for (var i = 0; i < bed.weeds; i++) {
      weeds += '<div class="plant weed" title="weed — drains nutrients">' + weedSvg() +
        '<span class="kind">weed</span><span class="state">draining</span></div>';
    }
    function meter(label, used, max) {
      var pct = Math.min(100, Math.round(used / max * 100));
      return '<div class="meter' + (pct >= 90 ? ' low' : '') + '"><span>' + label +
        '</span><span class="track"><span class="fill" style="display:block;width:' +
        pct + '%"></span></span><span class="val">' + Math.round(used) + ' / ' + max + '</span></div>';
    }
    return '<article class="bed"><header><h3>Bed ' + (b + 1) + '</h3>' +
      '<span class="keys">' + bed.occupants.length + ' plants' +
      (bed.weeds ? ' · ' + bed.weeds + (bed.weeds === 1 ? ' weed' : ' weeds') : '') + '</span></header>' +
      '<div class="soil">' + (plants + weeds || '<span class="empty">fallow — resting this season</span>') + '</div>' +
      '<div class="meters">' + meter('cpu', bed.usedCpu, BED_CPU) +
      meter('memory', bed.usedMem, BED_MEM) +
      meter('soil nutrients', bed.nutrients, NUTRIENT_MAX) + '</div></article>';
  }).join('');

  var counts = {};
  last.demand.forEach(function (s) { counts[s.kind] = (counts[s.kind] || 0) + 1; });
  el('demand').innerHTML = '<table><thead><tr><th>Kind</th><th>Shape</th><th>Plants</th></tr></thead><tbody>' +
    KIND_NAMES.map(function (kind) {
      return '<tr><td><strong>' + kind + '</strong></td><td>' + KINDS[kind].shape +
        '</td><td>' + (counts[kind] || 0) + '</td></tr>';
    }).join('') + '</tbody></table>';
  el('trace').textContent = 'Seeded demand trace for this season: ' + traceId(state.season) +
    '. Switch policy and this exact trace replays — only placement, weeding and rotation differ.';

  el('log').innerHTML = state.log.length
    ? state.log.map(function (line) { return '<li>' + line + '</li>'; }).join('')
    : '<li>A quiet season: nothing to report.</li>';
}

/* ---------- wiring */
var timer = null;
var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
function setPlaying(playing) {
  if (playing && !timer) timer = setInterval(advance, 2000);
  if (!playing && timer) { clearInterval(timer); timer = null; }
  el('play').textContent = timer ? 'Pause' : 'Play';
  el('play').setAttribute('aria-pressed', timer ? 'true' : 'false');
}
function currentPolicy() {
  var checked = document.querySelector('input[name="policy"]:checked');
  return checked ? checked.value : 'garden';
}
function init() {
  el('legend').innerHTML = KIND_NAMES.map(function (kind) {
    return '<div class="plant">' + shapeSvg(kind) + '<span class="kind">' + kind +
      '</span><span class="state">' + KINDS[kind].shape + '</span></div>';
  }).join('');
  el('seed').textContent = SEED;
  document.querySelectorAll('input[name="policy"]').forEach(function (input) {
    input.addEventListener('change', function () { reset(currentPolicy()); });
  });
  el('play').addEventListener('click', function () { setPlaying(!timer); });
  el('step').addEventListener('click', function () { setPlaying(false); advance(); });
  el('reset').addEventListener('click', function () { reset(currentPolicy()); });
  document.addEventListener('keydown', function (event) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    var tag = (event.target && event.target.tagName) || '';
    if (event.key === ' ' && tag !== 'BUTTON' && tag !== 'INPUT') {
      event.preventDefault(); setPlaying(!timer);
    } else if (event.key === 'ArrowRight') { setPlaying(false); advance(); }
    else if (event.key === 'r' || event.key === 'R') { reset(currentPolicy()); }
    else if (event.key === '1' || event.key === '2' || event.key === '3') {
      var value = ['garden', 'binpack', 'random'][Number(event.key) - 1];
      document.querySelector('input[name="policy"][value="' + value + '"]').checked = true;
      reset(value);
    }
  });
  reset('garden');
  el('loading').hidden = true;
  el('app').hidden = false;
  /* Respect reduced motion: start paused, no auto-advance. */
  setPlaying(!reducedMotion);
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else { init(); }
