'use strict';

(() => {
  const byId = id => document.getElementById(id);
  const fmt = (value, digits = 1) => value.toLocaleString('ko-KR', {
    minimumFractionDigits: digits, maximumFractionDigits: digits,
  });
  const date = value => value.slice(0, 16).replace('T', ' ') + ' KST';
  const spec = item => `WWR ${fmt(100 * item.wwr, 0)}% · VLT ${fmt(100 * item.vlt, 0)}% · SHGC ${fmt(item.shgc, 2)} · U ${fmt(item.u_value)} · 디밍 ${item.dimming ? '켬' : '끔'} · 블라인드 ${item.blind === 'off' ? '미사용' : item.blind + ' W/m²'}`;

  function node(tag, text) {
    const element = document.createElement(tag);
    element.textContent = text;
    return element;
  }

  async function init() {
    try {
      const summary = await dashboardData.load('data/results.json');
      if (summary.schema_version !== 4) throw new Error('지원하지 않는 결과 형식입니다.');
      const query = new URLSearchParams(location.search);
      const cases = new Map(summary.cases.map(row => [row.id, row]));
      const selected = cases.get(query.get('case')) ?? cases.get(summary.default_case_id);
      const base = cases.get(query.get('base')) ?? cases.get(summary.reference_case_id);
      const season = Object.hasOwn(summary.weeks, query.get('season')) ? query.get('season') : 'summer';
      const hour = ['0','1','2'].includes(query.get('hour')) ? Number(query.get('hour')) : 1;
      const detail = await dashboardData.profile(summary, selected.id);
      const week = summary.weeks[season];
      byId('report-status').textContent = spec(selected);
      byId('report-baseline').textContent = '기준 조합 · ' + spec(base);
      byId('report-kpis').replaceChildren(...[
        ['연간 전력', fmt(selected.annual_kwh) + ' kWh'],
        ['연간 동시 피크', fmt(selected.peak_kw, 2) + ' kW'],
        ['안쪽 UDI', fmt(selected.udi_pct_rear) + '%'],
      ].map(([label, value]) => {
        const item = document.createElement('div');
        item.append(node('dt', label), node('dd', value));
        return item;
      }));
      byId('report-comparison').replaceChildren(...[
        ['조명 (kWh/년)', fmt(base.lighting_kwh), fmt(selected.lighting_kwh)],
        ['냉방 (kWh/년)', fmt(base.cooling_kwh), fmt(selected.cooling_kwh)],
        ['난방 (kWh/년)', fmt(base.heating_kwh), fmt(selected.heating_kwh)],
        ['피크 시각', date(base.peak_at), date(selected.peak_at)],
      ].map(([label, reference, value]) => {
        const row = document.createElement('tr');
        const heading = node('th', label); heading.scope = 'row';
        row.append(heading, node('td', reference), node('td', value));
        return row;
      }));
      const comparison = detail.weather_comparison;
      const weather = `기상 입력 · ${summary.weather.year}년 ${summary.weather.provider}`;
      byId('report-weather').textContent = comparison
        ? `${weather} · 선택 조합 동시 피크 ${fmt(comparison.peak_kw_asos, 2)} kW (ASOS 기반), ${fmt(comparison.peak_kw_era5, 2)} kW (ERA5)`
        : weather;
      byId('report-map-date').textContent = `작업면 ${summary.lighting_model.fixture.workplane_m} m · ${date(week.timestamps[week.map_indices[hour]])}`;
      for (const [key, layout] of [['a','uniform'], ['b','perimeter']]) {
        const values = detail.seasons[season].maps[layout][hour];
        const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
        const min = Math.min(...values);
        paintMap(byId('report-map-'+key), values, layout, selected, summary.lighting_model);
        byId('report-map-values-'+key).textContent = `평균 ${fmt(mean, 0)} lx · 최저 ${fmt(min, 0)} lx · U₀ ${mean > 0 ? fmt(min/mean, 2) : '—'}`;
      }
      byId('report-content').hidden = false;
      const print = byId('print-report');
      print.disabled = false;
      print.addEventListener('click', () => window.print());
    } catch (error) {
      byId('report-status').textContent = `설계 요약을 불러오지 못했습니다. (${error.message})`;
    }
  }
  init();
})();
