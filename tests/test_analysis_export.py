import hashlib
import json

import numpy as np
import pandas as pd

import analyze_shap
import lighting
import prepare_asos
from simulator import DEFAULT_CASE, DEFAULT_OFFICE, prepare_drivers
from weather_loader import ROOT, load_era5_reference, load_weather
from web_export import export_results


def test_grouped_shap_covers_all_cases_and_reconstructs_predictions(monkeypatch):
    original = analyze_shap.GroupKFold
    held_out = []

    class CheckedFolds(original):
        def split(self, X, y=None, groups=None):
            group_ids = np.asarray(groups)
            for train, test in super().split(X, y, groups):
                assert set(group_ids[train]).isdisjoint(group_ids[test])
                held_out.extend(test)
                yield train, test

    monkeypatch.setattr(analyze_shap, 'GroupKFold', CheckedFolds)
    cases = pd.read_csv(ROOT / 'data/case_results.csv', dtype={'blind': str})
    results = analyze_shap.explain(cases)
    assert sorted(held_out) == list(range(len(cases)))
    for result in results.values():
        assert set(result['by_case']) == set(cases['id'])
        assert np.isfinite([result['r2'], result['rmse']]).all()
        np.testing.assert_allclose(sum(result['share_pct'].values()), 100)
        for row in result['by_case'].values():
            np.testing.assert_allclose(row['baseline'] + sum(row['values'].values()),
                                       row['prediction'], atol=.003, rtol=1e-5)
    assert set(results['cooling_peak']['wwr_dimming_interaction']) == set(cases['id'])


def test_prepared_asos_preserves_observations_and_fills_documented_hours(tmp_path, monkeypatch):
    monkeypatch.delenv("KMA_ASOS_SERVICE_KEY", raising=False)
    source = ROOT / 'data'
    raw = next((source / 'inputs').glob('OBS_ASOS_*.csv'))
    supplemental = source / 'inputs/asos_108_20250101.xml'
    era5, reference = load_era5_reference(source, 2025)
    monkeypatch.setattr(prepare_asos, 'load_era5_reference', lambda *_: (era5, reference))
    meta = prepare_asos.prepare(raw, [supplemental], 2025, tmp_path)
    weather, _ = load_weather(tmp_path, 2025)
    assert meta['asos_hours'] == 8737
    assert meta['era5_filled_temperature_hours'] == 23
    assert meta['era5_filled_ghi_hours'] == 18
    assert len(weather) == 8760
    for key, stamps in meta['era5_filled_timestamps'].items():
        periods = pd.to_datetime(stamps, utc=True).tz_convert(weather.index.tz)
        np.testing.assert_allclose(weather.loc[periods, key], era5.loc[periods, key])
    observed = pd.Timestamp('2025-08-06T12:00:00+09:00')
    assert not any(observed.isoformat() in stamps for stamps in meta['era5_filled_timestamps'].values())


def test_ies_layout_matches_exported_map_and_uses_equal_count(monkeypatch):
    monkeypatch.delenv("KMA_ASOS_SERVICE_KEY", raising=False)
    weather, _ = load_weather(ROOT / 'data', 2025)
    drivers = prepare_drivers(weather)
    summary = json.loads((ROOT / 'web/data/results.json').read_text())
    detail = json.loads((ROOT / 'web/data' / summary['profile_files'][DEFAULT_CASE.id]).read_text())
    week = summary['weeks']['summer']
    times = pd.to_datetime([week['timestamps'][i] for i in week['map_indices']], utc=True)
    maps = lighting.calculation_maps(DEFAULT_CASE, drivers, DEFAULT_OFFICE, times)
    assert maps == detail['seasons']['summer']['maps']
    assert len(lighting.fixtures(DEFAULT_OFFICE, 'uniform')) == len(lighting.fixtures(DEFAULT_OFFICE, 'perimeter')) == 15
    assert len(maps['uniform'][1]) == 209
    assert min(maps['perimeter'][1]) - min(maps['uniform'][1]) == 91


def test_export_round_trip_preserves_case_details_and_removes_old_chunks(tmp_path):
    ident = 'synthetic'
    detail = {'baseline': 0, 'prediction': 1, 'values': {'wwr': 1}}
    payload = {
        'profiles': {ident: {'winter': {'cooling': [1]}}},
        'weather_comparison': {'by_case': {ident: {'peak_kw_delta': .3}}},
        'shap': {'cooling_peak': {'by_case': {ident: detail}, 'wwr_dimming_interaction': {ident: .1}, 'r2': .8}},
    }
    export_results(tmp_path, payload)
    summary = json.loads((tmp_path / 'results.json').read_text())
    old_path = tmp_path / summary['profile_files'][ident]
    assert hashlib.sha256(old_path.read_bytes()).hexdigest()[:12] in old_path.name
    case = json.loads(old_path.read_text())
    assert case['seasons'] == payload['profiles'][ident]
    assert case['weather_comparison']['peak_kw_delta'] == .3
    assert case['shap']['cooling_peak'] == detail
    assert case['wwr_dimming_interaction'] == .1
    assert 'profiles' not in summary and 'by_case' not in summary['shap']['cooling_peak']
    payload['profiles'][ident]['winter']['cooling'] = [2]
    export_results(tmp_path, payload)
    assert not old_path.exists()
