'use strict';

const byId = (id) => document.getElementById(id);
const number = (value, places = 0) => new Intl.NumberFormat('ko-KR', {
  minimumFractionDigits: places, maximumFractionDigits: places,
}).format(value);
const uses = ['lighting', 'cooling', 'heating'];
const useNames = {lighting: '조명', cooling: '냉방', heating: '난방'};
const useColors = {lighting: '#436abc', cooling: '#2f7779', heating: '#b77a38'};
const seasonNames = {winter: '겨울', spring: '봄', summer: '여름', autumn: '가을'};
const zoneNames = {window: '창가', middle: '중앙', rear: '안쪽'};
const zoneColors = {window: '#244aab', middle: '#307479', rear: '#695a89'};
const featureNames = {
  wwr: '창면적비 (WWR)', vlt: '가시광선 투과율', shgc: '일사열 취득계수',
  u_value: '열관류율', dimming: '주광 디밍', blind: '블라인드 기준',
};
const selectedColor = '#244aab';
const baselineColor = '#8a9ab6';
const gridColor = '#dfe5ee';
const charts = {};
const defaults = {season: 'summer', shapMode: 'local', comparison: 'fixed', illuminance: 'daylight_lux',
  mapMode: 'layout', mapHour: 1, interactionMode: 'simulated'};
const state = {...defaults};
let results;
let caseIndex;

function caseKey(spec) {
  return results.feature_order.map((feature) => spec[feature]).join('|');
}

function dateLabel(timestamp) {
  return timestamp.slice(0, 16).replace('T', ' ');
}

function options(id, values, current, onChange) {
  const container = byId(id);
  for (const [value, label] of values) {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.value = String(value);
    button.textContent = label;
    button.addEventListener('click', () => onChange(value));
    container.append(button);
  }
  press(id, current);
}

function press(id, value) {
  for (const button of byId(id).querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.value === String(value)));
  }
}

function bindControls(defaultCase) {
  const values = (feature) => [...new Set(results.cases.map((item) => item[feature]))];
  options('wwr-options', values('wwr').map((item) => [item, number(100 * item) + '%']),
    defaultCase.wwr, (value) => setFeature('wwr', value));
  options('blind-options', values('blind').map((item) => [item, item === 'off' ? '미사용' : item]),
    defaultCase.blind, (value) => setFeature('blind', value));
  for (const feature of ['vlt', 'shgc', 'u_value']) {
    const select = byId(feature);
    select.setAttribute('aria-label', featureNames[feature]);
    for (const item of values(feature)) {
      const label = feature === 'u_value' ? number(item, 1)
        : feature === 'vlt' ? number(item * 100) + '%' : number(item, 2);
      select.add(new Option(label, item));
    }
    select.addEventListener('change', () => setFeature(feature, Number(select.value)));
  }
  byId('dimming').addEventListener('change', (event) => setFeature('dimming', event.target.checked));
  byId('comparison').addEventListener('change', (event) => {
    state.comparison = event.target.value;
    update();
  });
  for (const control of ['season-options', 'map-season']) {
    options(control, Object.entries(seasonNames), state.season, setSeason);
  }
  options('illuminance-options', [['daylight_lux', '주광만'], ['combined_lux', '전기조명 포함']],
    state.illuminance, (value) => {
      state.illuminance = value;
      press('illuminance-options', value);
      drawLighting(currentPair().selected);
    });
  options('map-mode', [['layout', '배치 비교'], ['baseline', '기준·선택'], ['daylight', '주광·합산']],
    state.mapMode, (value) => {
      state.mapMode = value;
      press('map-mode', value);
      drawMaps(currentPair());
    });
  options('map-hour', [[0, '09시'], [1, '12시'], [2, '15시']], state.mapHour, (value) => {
    state.mapHour = value;
    press('map-hour', value);
    drawMaps(currentPair());
  });
  options('interaction-mode', [['simulated', '시뮬레이션'], ['shap', 'SHAP 쌍 기여도']],
    state.interactionMode, (value) => {
      state.interactionMode = value;
      press('interaction-mode', value);
      drawInteraction();
    });
  options('shap-options', [['local', '선택 조합'], ['global', '전체 조합']], state.shapMode, (value) => {
    state.shapMode = value;
    press('shap-options', value);
    drawShap(currentPair().selected);
  });
  byId('reset').addEventListener('click', () => {
    Object.assign(state, defaultCase, defaults);
    drawInteraction();
    syncControls();
    update();
  });
  syncControls();
}

function setSeason(season) {
  state.season = season;
  press('season-options', season);
  press('map-season', season);
  const pair = currentPair();
  drawWeekly(pair);
  drawLighting(pair.selected);
  drawMaps(pair);
}

function syncControls() {
  press('wwr-options', state.wwr);
  press('blind-options', state.blind);
  press('season-options', state.season);
  press('map-season', state.season);
  press('illuminance-options', state.illuminance);
  press('shap-options', state.shapMode);
  press('map-mode', state.mapMode);
  press('map-hour', state.mapHour);
  press('interaction-mode', state.interactionMode);
  for (const feature of ['vlt', 'shgc', 'u_value']) byId(feature).value = state[feature];
  byId('dimming').checked = state.dimming;
  byId('comparison').value = state.comparison;
}

function setFeature(feature, value) {
  state[feature] = value;
  syncControls();
  update();
}

function currentPair() {
  const selected = caseIndex.get(caseKey(state));
  const base = state.comparison === 'matched'
    ? caseIndex.get(caseKey({...state, dimming: false}))
    : results.cases.find((item) => item.id === results.reference_case_id);
  return {selected, base};
}

function delta(id, selected, base) {
  const element = byId(id);
  if (!base || Math.abs(selected - base) < 1e-8) {
    element.textContent = '기준 대비 변동 없음';
    element.dataset.direction = 'same';
    return;
  }
  const percent = 100 * (selected - base) / base;
  element.dataset.direction = percent < 0 ? 'down' : 'up';
  element.textContent = `${percent < 0 ? '↓' : '↑'} ${number(Math.abs(percent), 1)}% 기준 대비`;
}

function kpis({selected, base}) {
  for (const [id, metric, decimals] of [
    ['annual', 'annual_kwh', 0], ['peak', 'peak_kw', 2], ['lighting', 'lighting_kwh', 0],
  ]) {
    byId(id + '-value').textContent = number(selected[metric], decimals);
    delta(id + '-delta', selected[metric], base[metric]);
  }
  byId('baseline-peak-time').textContent = dateLabel(base.peak_at);
  byId('selected-peak-time').textContent = dateLabel(selected.peak_at);
  const glass = (item) => `WWR ${number(item.wwr * 100)}% · VLT ${number(item.vlt * 100)}% · SHGC ${number(item.shgc, 2)} · U ${number(item.u_value, 1)}`;
  byId('scenario-description').textContent = `${glass(selected)} · 디밍 ${selected.dimming ? '켬' : '끔'} · 블라인드 ${selected.blind === 'off' ? '미사용' : selected.blind + ' W/m²'}`;
  byId('reference-caption').textContent = `${glass(base)} · 디밍 끔 · 블라인드 ${base.blind === 'off' ? '미사용' : base.blind + ' W/m²'}`;
}

function renderChart(id, type, data, options = {}) {
  const common = {
    responsive: true, maintainAspectRatio: false, animation: false,
    plugins: {
      legend: {display: false},
      tooltip: {backgroundColor: '#182945', padding: 10, cornerRadius: 7},
    },
  };
  const config = Chart.helpers.merge({}, [common, options]);
  if (charts[id]) {
    charts[id].data = data;
    charts[id].options = config;
    charts[id].update('none');
  } else {
    charts[id] = new Chart(byId(id), {type, data, options: config});
  }
}

const legend = {display: true, position: 'bottom', labels: {
  usePointStyle: true, pointStyle: 'circle', boxWidth: 7, boxHeight: 7, padding: 14,
}};
const categoryAxis = {grid: {display: false}, border: {display: false}};
const tickDays = ['월', '화', '수', '목', '금', '토', '일'];
const weekAxis = {...categoryAxis, ticks: {autoSkip: false, minRotation: 0, maxRotation: 0,
  callback: (value) => value % 24 === 0 ? tickDays[value / 24] : null}};
const scale = (unit) => ({beginAtZero: true, grid: {color: gridColor}, border: {display: false},
  title: {display: true, text: unit}, ticks: {maxTicksLimit: 6},
});

function drawAnnual({selected, base}) {
  renderChart('annual-chart', 'bar', {
    labels: uses.map((use) => useNames[use]),
    datasets: [
      {label: '비교 기준', data: uses.map((use) => base[use + '_kwh']), backgroundColor: baselineColor},
      {label: '선택 조합', data: uses.map((use) => selected[use + '_kwh']), backgroundColor: selectedColor},
    ].map((dataset) => ({...dataset, barPercentage: 0.82, maxBarThickness: 32, borderRadius: 4})),
  }, {
    scales: {x: categoryAxis, y: scale('kWh/년')},
    plugins: {legend, tooltip: {callbacks: {label: (item) => `${item.dataset.label}  ${number(item.raw, 1)} kWh`}}},
  });
}

function drawPeak({selected, base}) {
  renderChart('peak-chart', 'bar', {
    labels: ['비교 기준', '선택 조합'],
    datasets: [{label: '동시 피크 전력', data: [base.peak_kw, selected.peak_kw],
      backgroundColor: [baselineColor, selectedColor], maxBarThickness: 44, borderRadius: 4}],
  }, {
    scales: {x: categoryAxis, y: scale('kW')},
    plugins: {tooltip: {callbacks: {label: (item) => `${number(item.raw, 2)} kW`}}},
  });
}

function drawWeekly({selected, base}) {
  const week = results.weeks[state.season];
  const profile = results.profiles[selected.id][state.season];
  const ref = results.profiles[base.id][state.season];
  byId('week-date').textContent = `${week.start.slice(0, 10)} ~ ${week.end.slice(0, 10)} · 168시간`;
  const datasets = uses.map((use) => ({
    label: useNames[use], data: profile[use], borderColor: useColors[use],
    backgroundColor: useColors[use] + 'ac', stack: 'selected', fill: 'stack',
  }));
  datasets.push({
    label: '기준 총전력', data: ref.lighting.map((value, i) => value + ref.cooling[i] + ref.heating[i]),
    borderColor: '#354f75', backgroundColor: '#354f75', borderDash: [5, 4], yAxisID: 'reference',
    order: -1, fill: false,
  });
  const maxPower = Math.max(...datasets[3].data,
    ...profile.lighting.map((value, i) => value + profile.cooling[i] + profile.heating[i]));
  renderChart('weekly-chart', 'line', {
    labels: week.timestamps.map(dateLabel),
    datasets: datasets.map((dataset) => ({...dataset, pointRadius: 0, pointHoverRadius: 3, borderWidth: 1.6})),
  }, {
    interaction: {mode: 'index', intersect: false},
    scales: {
      x: weekAxis,
      y: {...scale('kW'), stacked: true, max: Math.max(1, Math.ceil(maxPower))},
      reference: {axis: 'y', min: 0, max: Math.max(1, Math.ceil(maxPower)), display: false},
    },
    plugins: {legend, tooltip: {callbacks: {
      label: (item) => `${item.dataset.label}  ${number(item.raw, 2)} kW`,
      afterBody: (items) => {
        const index = items[0].dataIndex;
        return [`외기온 ${number(week.outdoor_c[index], 1)} °C`,
          `실내 주광 조도 ${number(profile.daylight_lux[index])} lx`,
          `블라인드 ${profile.blind_closed[index] ? '닫힘' : '열림'}`];
      },
    }}},
  });
}

function drawLighting(selected) {
  const week = results.weeks[state.season];
  const {workplane} = results.profiles[selected.id][state.season];
  const {target_lux: target, zones, udi_lux: udi} = results.lighting_model;
  byId('lighting-week').textContent = `${seasonNames[state.season]} 대표 주간 · ${week.start.slice(0, 10)} ~ ${week.end.slice(0, 10)} · 재실 시간`;
  byId('da-threshold').textContent = `≥ ${number(target)} lx`;
  byId('udi-range').textContent = `${number(udi[0])}–${number(udi[1])} lx`;
  const rows = zones.map(({id, distance_m}) => {
    const row = document.createElement('tr');
    const header = document.createElement('th');
    header.scope = 'row';
    header.textContent = `${zoneNames[id]} · ${number(distance_m)} m`;
    header.style.setProperty('--zone-color', zoneColors[id]);
    row.append(header);
    for (const metric of ['da', 'udi', 'overlit']) {
      const cell = document.createElement('td');
      cell.textContent = `${number(selected[`${metric}_pct_${id}`], 1)}%`;
      row.append(cell);
    }
    return row;
  });
  byId('lighting-metrics').replaceChildren(...rows);
  byId('direct-entry').textContent = `블라인드 개방 시 대표점 직달일사 침입 ${number(selected.occupied_direct_sun_hours)} 재실시간`;
  const datasets = zones.map(({id}) => ({
    label: zoneNames[id],
    data: workplane[id][state.illuminance].map((value, i) => week.occupied[i] ? value : null),
    borderColor: zoneColors[id], backgroundColor: zoneColors[id],
    pointRadius: 0, pointHoverRadius: 3, borderWidth: 1.8,
  }));
  datasets.push({
    label: `목표 ${number(target)} lx`, data: week.timestamps.map(() => target),
    borderColor: '#586d88', backgroundColor: '#586d88', borderDash: [4, 4], borderWidth: 1,
    pointRadius: 0, pointHoverRadius: 0,
  });
  const maxLux = Math.max(target, ...zones.flatMap(({id}) =>
    workplane[id].combined_lux.filter((_, i) => week.occupied[i])));
  renderChart('illuminance-chart', 'line', {labels: week.timestamps.map(dateLabel), datasets}, {
    interaction: {mode: 'index', intersect: false},
    scales: {x: weekAxis, y: {...scale('lx'), max: Math.ceil(maxLux / 250) * 250}},
    plugins: {legend, tooltip: {
      filter: (item) => item.datasetIndex < zones.length && week.occupied[item.dataIndex],
      callbacks: {label: (item) => {
        const zone = zones[item.datasetIndex].id;
        const power = workplane[zone].lighting_power_pct[item.dataIndex];
        return `${item.dataset.label} ${number(item.raw)} lx · 정격 조명 전력의 ${power}%`;
      }},
    }},
  });
}

const luxPalette = [[0, [239, 242, 247]], [233, [87, 143, 204]],
  [466, [37, 70, 152]], [700, [19, 34, 76]]];

function luxColor(value) {
  const upper = luxPalette.findIndex(([threshold]) => threshold > value);
  if (upper === -1) return 'rgb(19, 34, 76)';
  const [min, from] = luxPalette[upper - 1];
  const [max, to] = luxPalette[upper];
  const weight = (value - min) / (max - min);
  return `rgb(${from.map((channel, i) => Math.round(channel + weight * (to[i] - channel))).join(',')})`;
}

function paintMap(canvas, values, layout, scenario) {
  const context = canvas.getContext('2d');
  const model = results.lighting_model;
  const [xs, ys] = model.grid;
  const [width, depth] = model.room;
  const left = 40, top = 33, scale = 38;
  const mapWidth = 460, mapHeight = 305;
  context.setTransform(canvas.width / mapWidth, 0, 0, canvas.height / mapHeight, 0, 0);
  const cellWidth = (xs[1] - xs[0]) * scale;
  const cellHeight = (ys[1] - ys[0]) * scale;
  context.clearRect(0, 0, mapWidth, mapHeight);
  context.fillStyle = '#f2f5fa';
  context.fillRect(left, top, width * scale, depth * scale);
  values.forEach((lx, index) => {
    const x = xs[index % xs.length], y = ys[Math.floor(index / xs.length)];
    context.fillStyle = luxColor(lx);
    context.fillRect(left + x * scale - cellWidth / 2, top + y * scale - cellHeight / 2,
      cellWidth + 0.5, cellHeight + 0.5);
  });
  context.strokeStyle = '#91a6cf';
  context.setLineDash([4, 4]);
  for (const y of [depth / 3, 2 * depth / 3]) {
    context.beginPath();
    context.moveTo(left, top + y * scale);
    context.lineTo(left + width * scale, top + y * scale);
    context.stroke();
  }
  context.setLineDash([]);
  context.strokeStyle = '#354c70';
  context.strokeRect(left, top, width * scale, depth * scale);
  context.lineWidth = 4;
  context.beginPath();
  context.moveTo(left + width * 0.1 * scale, top);
  context.lineTo(left + width * 0.9 * scale, top);
  context.stroke();
  context.lineWidth = 1;
  for (const [x, y] of model.layouts[layout]) {
    context.beginPath();
    context.arc(left + x * scale, top + y * scale, 4, 0, Math.PI * 2);
    context.fillStyle = 'white';
    context.fill();
    context.strokeStyle = '#142a4d';
    context.stroke();
  }
  context.fillStyle = '#45536a';
  context.font = '12px sans-serif';
  context.textAlign = 'center';
  context.fillText(`남향 창면 · WWR ${number(100 * scenario.wwr)}%`, left + width * scale / 2, 21);
  context.fillText(`폭 ${width} m · 깊이 ${depth} m`, left + width * scale / 2, top + depth * scale + 24);
  canvas.onpointermove = (event) => {
    const rect = canvas.getBoundingClientRect();
    const x = (event.clientX - rect.left) * mapWidth / rect.width;
    const y = (event.clientY - rect.top) * mapHeight / rect.height;
    const column = Math.round(((x - left) / scale - xs[0]) / (xs[1] - xs[0]));
    const row = Math.round(((y - top) / scale - ys[0]) / (ys[1] - ys[0]));
    canvas.title = xs[column] !== undefined && ys[row] !== undefined
      ? `x ${xs[column]} m · 깊이 ${ys[row]} m · ${number(values[row * xs.length + column])} lx` : '';
  };
}

function drawMaps({selected, base}) {
  const current = results.profiles[selected.id][state.season].maps;
  const reference = results.profiles[base.id][state.season].maps;
  const week = results.weeks[state.season];
  const panels = {
    layout: [['기본 균등 배치', current.uniform, 'uniform', selected],
      ['외곽 분산 배치', current.perimeter, 'perimeter', selected]],
    baseline: [['기준 조합 · 기본 배치', reference.uniform, 'uniform', base],
      ['선택 조합 · 기본 배치', current.uniform, 'uniform', selected]],
    daylight: [['주광만', current.daylight, 'uniform', selected],
      ['주광 + 전기조명', current.uniform, 'uniform', selected]],
  }[state.mapMode];
  const {fixture} = results.lighting_model;
  byId('fixture-spec').textContent = `${fixture.name} · 15대 × ${fixture.rated_w} W · ${number(fixture.lumens)} lm/대 · ${number(fixture.cct_k)} K · 작업면 ${fixture.workplane_m} m`;
  byId('fixture-link').href = fixture.product_url;
  byId('map-date').textContent = `${dateLabel(week.timestamps[week.map_indices[state.mapHour]])} KST · 작업면 ${fixture.workplane_m} m`;
  byId('hero-comparison').textContent = state.mapMode === 'layout'
    ? '기본 균등 배치 → 외곽 분산 배치'
    : panels.map(([title]) => title).join(' → ');
  panels.forEach(([title, data, layout, scenario], i) => {
    const key = i === 0 ? 'a' : 'b';
    const values = data[state.mapHour];
    const average = values.reduce((total, value) => total + value, 0) / values.length;
    const min = Math.min(...values);
    const max = Math.max(...values);
    const uniformity = average > 0 ? number(min / average, 2) : '—';
    byId(`hero-uniformity-${key}`).textContent = uniformity;
    byId(`map-title-${key}`).textContent = title;
    byId(`map-stats-${key}`).textContent = `평균 ${number(average)} lx · 최소 ${number(min)} lx · 최대 ${number(max)} lx · U₀ ${uniformity}`;
    paintMap(byId(`map-${key}`), values, layout, scenario);
  });
}

function tableRow(label, values) {
  const row = document.createElement('tr');
  const name = document.createElement('th');
  name.scope = 'row';
  name.textContent = label;
  row.append(name);
  for (const value of values) {
    const cell = document.createElement('td');
    cell.textContent = value;
    row.append(cell);
  }
  return row;
}

function drawWeather(selected) {
  const comparison = results.weather_comparison;
  const metrics = [
    ['조명', 'lighting_kwh', 'kWh'],
    ['냉방', 'cooling_kwh', 'kWh'],
    ['난방', 'heating_kwh', 'kWh'],
    ['합계', 'annual_kwh', 'kWh'],
    ['동시 피크', 'peak_kw', 'kW'],
  ];
  if (comparison) {
    const row = comparison.by_case[selected.id];
    const relativeDelta = (key) => {
      const baseline = row[`${key}_era5`];
      if (!baseline) return '—';
      const pct = 100 * row[`${key}_delta`] / baseline;
      return `${pct > 0 ? '+' : ''}${number(pct, 1)}%`;
    };
    byId('weather-summary').textContent = `ERA5 대비 ASOS 기반 편차 · 연간 합계 ${relativeDelta('annual_kwh')} · 동시 피크 ${relativeDelta('peak_kw')} · 기온 평균절대편차 ${number(comparison.temperature_mae_c, 2)} °C · 주간 GHI 평균절대편차 ${number(comparison.ghi_daytime_mae_w_m2, 1)} W/m²`;
    byId('weather-metrics').replaceChildren(...metrics.map(([label, key, unit]) => {
      const digits = unit === 'kW' ? 2 : 1;
      return tableRow(`${label} (${unit})`, ['asos', 'era5', 'delta'].map((kind) =>
        `${kind === 'delta' && row[`${key}_delta`] > 0 ? '+' : ''}${number(row[`${key}_${kind}`], digits)}`));
    }));
  } else {
    byId('weather-summary').textContent = 'ASOS 기반 입력이 있을 때 같은 시나리오의 ERA5 결과가 표시됩니다.';
    byId('weather-metrics').replaceChildren();
  }
  const quality = results.weather.quality;
  byId('weather-quality').hidden = !quality;
  if (quality) {
    const interpolated = Object.values(quality.interpolated_timestamps).flat().length;
    const screened = Object.values(quality.physically_invalid_hours).reduce((a, b) => a + b, 0)
      + quality.screened_temperature_qc_observations;
    const weather = results.weather;
    byId('weather-inputs').textContent = `서울 ASOS ${weather.station_id}번 · 관측 CSV ${number(weather.asos_csv_hours_in_year)}시간 · API XML 병합 후 ${number(weather.asos_hours)} 관측 시각 · 입력 파일 SHA-256은 결과 JSON에 있습니다.`;
    byId('weather-quality-text').textContent = `원자료 결측률은 기온 ${number(quality.raw_missing_pct.temp_c, 2)}%, GHI ${number(quality.raw_missing_pct.ghi_w_m2, 2)}%입니다. 야간 GHI 0 처리 ${number(results.weather.night_blank_ghi_zeroed)}건, 이상값·QC 제외 ${screened}건, 단기 보간 ${interpolated}건, ERA5 보완 기온 ${results.weather.era5_filled_temperature_hours || 0}시간·GHI ${results.weather.era5_filled_ghi_hours || 0}시간입니다.`;
  }
  const benchmark = results.eui_benchmark;
  const area = results.lighting_model.room.reduce((a, b) => a * b);
  byId('eui-metrics').replaceChildren(...uses.map((use) => {
    const range = benchmark.end_uses[use];
    return tableRow(useNames[use], [number(selected[`${use}_kwh`] / area, 1), `${range.p10}–${range.p90}`]);
  }), tableRow('모델 합계', [number(selected.eui_kwh_m2, 1), '—']));
  byId('benchmark-link').href = benchmark.source_url;
}

function drawPareto(selected) {
  const frontierIds = new Set(results.pareto_ids);
  const point = (item) => ({x: item.annual_kwh, y: item.peak_kw, id: item.id});
  const all = results.cases.filter((item) => !frontierIds.has(item.id)).map(point);
  const frontier = results.pareto_ids.map((id) => point(results.cases.find((item) => item.id === id)));
  byId('pareto-summary').textContent = `192개 조합 중 파레토 해 ${frontier.length}개 · 선택 조합 ${number(selected.annual_kwh, 1)} kWh/년, ${number(selected.peak_kw, 2)} kW`;
  renderChart('pareto-chart', 'scatter', {datasets: [
    {data: all, label: '나머지 조합', backgroundColor: '#7b8da989', pointRadius: 3},
    {data: frontier, label: '파레토 해', showLine: true, borderColor: '#2c715f',
      backgroundColor: '#2c715f', pointRadius: 6},
    {data: [point(selected)], label: '선택 조합', backgroundColor: '#244aab', pointRadius: 8},
  ]}, {
    onClick: (_event, active, chart) => {
      if (!active.length) return;
      const {datasetIndex, index} = active[0];
      const id = chart.data.datasets[datasetIndex].data[index].id;
      Object.assign(state, results.cases.find((item) => item.id === id));
      syncControls();
      update();
    },
    scales: {x: {...scale('kWh/년'), beginAtZero: false}, y: {...scale('kW'), beginAtZero: false}},
    plugins: {legend, tooltip: {callbacks: {label: ({raw}) =>
      `${number(raw.x, 1)} kWh/년 · ${number(raw.y, 2)} kW`}}},
  });
}

function drawInteraction() {
  const rows = results.dimming_dependence;
  const shap = state.interactionMode === 'shap';
  const start = rows[0], end = rows.at(-1);
  byId('interaction-summary').textContent = shap
    ? `냉방 피크 대리모델 R² ${number(results.shap.cooling_peak.r2, 3)} · 쌍 기여도 2 × Φ(WWR, 디밍)`
    : `디밍의 평균 냉방 피크 절감 · WWR ${number(100 * start.wwr)}%에서 ${number(start.off_kw - start.on_kw, 2)} kW, WWR ${number(100 * end.wwr)}%에서 ${number(end.off_kw - end.on_kw, 2)} kW`;
  renderChart('interaction-chart', 'line', {
    labels: rows.map((row) => `${number(100 * row.wwr)}%`),
    datasets: [['off', '디밍 끔', '#244aab'], ['on', '디밍 켬', '#286a66']].map(([key, label, color]) => ({
      label, data: rows.map((row) => row[`${shap ? 'shap_' : ''}${key}_kw`]),
      borderColor: color, backgroundColor: color, pointRadius: 4,
    })),
  }, {
    scales: {x: {...categoryAxis, title: {display: true, text: 'WWR'}},
      y: {...scale(shap ? 'SHAP 쌍 기여도 (kW)' : '냉방 피크 (kW)'), beginAtZero: false}},
    plugins: {legend},
  });
}

function drawShap(selected) {
  const local = state.shapMode === 'local';
  const ordered = [...results.feature_order].sort((a, b) =>
    results.shap.annual.share_pct[b] - results.shap.annual.share_pct[a]);
  const definitions = [
    ['annual', '연간 전력', selectedColor], ['peak', '동시 피크', '#537479'],
  ];
  const datasets = definitions.map(([key, label, color]) => {
    const stats = results.shap[key];
    const values = local ? stats.by_case[selected.id].values : stats.mean_abs;
    const magnitude = local ? Object.values(values).reduce((sum, value) => sum + Math.abs(value), 0) : 1;
    const shares = local ? ordered.map((feature) => magnitude ? 100 * Math.abs(values[feature]) / magnitude : 0)
      : ordered.map((feature) => stats.share_pct[feature]);
    return {label, data: shares, rawValues: ordered.map((feature) => values[feature]),
      unit: stats.unit, backgroundColor: color, borderRadius: 3, maxBarThickness: 13};
  });
  const annual = results.shap.annual;
  const peak = results.shap.peak;
  byId('shap-note').textContent = local
    ? `선택 조합의 검증 폴드 예측은 ${number(annual.by_case[selected.id].prediction)} kWh/년 · ${number(peak.by_case[selected.id].prediction, 2)} kW입니다. 각 막대에서 기여도의 방향과 원 단위를 확인할 수 있습니다.`
    : '192개 홀드아웃 예측의 평균 절대 SHAP입니다. 연간 전력과 피크 전력이 각자 100%가 되도록 환산했습니다.';
  renderChart('shap-chart', 'bar', {labels: ordered.map((feature) => featureNames[feature]), datasets}, {
    indexAxis: 'y',
    scales: {x: scale('SHAP 기여도 비중 (%)'), y: categoryAxis},
    plugins: {legend, tooltip: {callbacks: {label: (item) => {
      const value = item.dataset.rawValues[item.dataIndex];
      const sign = local && value >= 0 ? '+' : '';
      return `${item.dataset.label}  ${number(item.raw, 1)}% · ${sign}${number(value, 2)} ${item.dataset.unit}`;
    }}}},
  });
}

function update() {
  const pair = currentPair();
  kpis(pair);
  drawAnnual(pair);
  drawPeak(pair);
  drawWeekly(pair);
  drawLighting(pair.selected);
  drawMaps(pair);
  drawWeather(pair.selected);
  drawPareto(pair.selected);
  drawShap(pair.selected);
}

function displayMetadata() {
  const weather = results.weather;
  byId('hero-year').textContent = weather.year + '년';
  byId('hero-hours').textContent = number(weather.hours) + '시간';
  byId('hero-cases').textContent = number(results.cases.length) + '개';
  byId('source-text').textContent = `${weather.provider} · ${weather.dataset_kind} · ${weather.year}년 KST`;
  if (weather.era5_filled_hours) {
    byId('source-text').textContent += ` · ERA5 보완 기온 ${weather.era5_filled_temperature_hours}시간, 일사 ${weather.era5_filled_ghi_hours}시간`;
  }
  if (weather.source_url) {
    byId('source-link').href = weather.source_url;
    byId('source-link').hidden = false;
  }
  for (const [key, title, unit] of [['annual', '연간 전력', 'kWh/년'], ['peak', '동시 피크', 'kW']]) {
    const metrics = results.shap[key];
    const row = document.createElement('div');
    row.className = 'metric';
    const name = document.createElement('strong');
    name.textContent = title;
    row.append(name, `R² ${number(metrics.r2, 3)} · RMSE ${number(metrics.rmse, 2)} ${unit}`);
    byId('model-metrics').append(row);
  }
  const peakR2 = results.shap.peak.r2;
  const peakFit = peakR2 > 0
    ? `홀드아웃 동시 피크의 변동 중 약 ${number(100 * peakR2, 1)}%를 설명합니다`
    : '홀드아웃 평균을 사용하는 기준 예측보다 설명력이 낮거나 같습니다';
  byId('peak-r2-note').textContent = `피크 대리모델(R² ${number(peakR2, 3)})은 ${peakFit}. 설계 판단에는 원 시뮬레이션의 피크값을 사용하세요.`;
  const note = document.createElement('p');
  note.className = 'chart-footnote';
  note.textContent = '유리·창면적 조합을 묶어 4겹 교차검증했습니다. SHAP은 대리모델의 예측을 설명하며, 화면의 전력 지표와 그래프는 물리 시뮬레이션 결과입니다.';
  byId('peak-r2-note').after(note);
}

const navGroups = {
  '#profiles': '#scenario-results',
  '#lighting-analysis': '#workplane-map',
  '#importance': '#tradeoffs',
  '#dimming-interaction': '#tradeoffs',
};

function updateNavigation() {
  const target = navGroups[location.hash] || location.hash;
  for (const link of document.querySelectorAll('.nav nav a')) {
    if (link.hash === target) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  }
}

window.addEventListener('hashchange', updateNavigation);
byId('retry-load').addEventListener('click', () => location.reload());

async function initialize() {
  try {
    if (!window.Chart) throw new Error('차트 라이브러리를 불러오지 못했습니다.');
    Chart.defaults.font.family = 'Geist, Noto Sans KR, Malgun Gothic, sans-serif';
    Chart.defaults.font.size = 11;
    Chart.defaults.color = '#54627a';
    const response = await fetch('./data/results.json');
    if (!response.ok) throw new Error(`결과 데이터 요청 실패 (HTTP ${response.status})`);
    results = await response.json();
    if (results.schema_version !== 3) throw new Error('지원하지 않는 결과 데이터 형식입니다.');
    caseIndex = new Map(results.cases.map((item) => [caseKey(item), item]));
    const defaultCase = results.cases.find((item) => item.id === results.default_case_id);
    Object.assign(state, defaultCase);
    bindControls(defaultCase);
    displayMetadata();
    for (const id of ['scenario-results', 'workplane-map', 'hero-highlight']) byId(id).hidden = false;
    update();
    drawInteraction();
    byId('status').hidden = true;
    updateNavigation();
    if (location.hash) {
      document.getElementById(location.hash.slice(1))?.scrollIntoView();
    }
  } catch (error) {
    for (const id of ['scenario-results', 'workplane-map', 'hero-highlight']) byId(id).hidden = true;
    byId('status').dataset.state = 'error';
    byId('status-message').textContent = error.message;
    byId('retry-load').hidden = false;
  }
}

initialize();
