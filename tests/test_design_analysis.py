import numpy as np
import pandas as pd
import pytest

import lighting
from design_analysis import pareto_ids
from prepare_asos import interpolate_short_gaps
from simulator import DEFAULT_OFFICE


def test_pareto_minimizes_both_objectives():
    cases = pd.DataFrame({
        'id': ['a', 'b', 'c', 'd', 'e', 'f'],
        'annual_kwh': [1, 2, 3, 2, 1, 2], 'peak_kw': [4, 2, 2, 5, 4, 3],
    })
    assert pareto_ids(cases) == ['a', 'e', 'b']


def test_measured_ies_direct_illuminance_and_equal_fixture_counts():
    angles, intensity, watts = lighting.photometry()
    assert (angles[0], watts) == (0, 23.5)
    coords = lighting.fixtures(DEFAULT_OFFICE, 'uniform')
    assert len(coords) == len(lighting.fixtures(DEFAULT_OFFICE, 'perimeter')) == 15
    grid = np.array([[1, 1], [9, 5]])
    values = lighting.electric_coefficients(grid, DEFAULT_OFFICE, 'uniform')
    expected_on_axis = intensity[0] * lighting.MAINTENANCE_FACTOR / (3 - 0.8) ** 2
    assert values[0, 0] >= expected_on_axis
    assert values[0].sum() == pytest.approx(values[1].sum())


def test_weather_interpolation_preserves_long_and_night_gaps():
    hours = pd.date_range('2025-09-13 08:00', periods=11, freq='h', tz='Asia/Seoul')
    raw = pd.Series([0, np.nan, 20, np.nan, np.nan, 50, np.nan, np.nan, np.nan, 90, 0],
                    index=hours)
    allowed = pd.Series([False] + [True] * 9 + [False], index=hours)
    result = interpolate_short_gaps(raw, allowed)
    assert pd.isna(result.iloc[1])
    assert result.iloc[3:5].tolist() == [30, 40]
    assert result.iloc[6:9].isna().all()


def test_local_export_keeps_measurement_gaps_for_preprocessing(tmp_path, monkeypatch):
    import sys

    import download_asos
    from weather_loader import annual_index, main

    hours = annual_index(2025)
    raw = pd.DataFrame({'stnId': 108, 'tm': hours.strftime('%Y-%m-%d %H:%M'),
                        'ta': np.nan, 'icsr': 0})
    monkeypatch.setenv(download_asos.ENV_NAME, 'test-key')
    monkeypatch.setattr(download_asos, 'fetch_asos', lambda year, key: raw)
    monkeypatch.setattr(sys, 'argv', ['weather_loader.py', '--export-asos',
                                      '--data-dir', str(tmp_path), '--year', '2025'])
    main()
    exported = pd.read_csv(tmp_path / 'seoul_asos_2025.csv')
    assert len(exported) == 8760 and exported['ta'].isna().all()
