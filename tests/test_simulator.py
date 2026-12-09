from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from simulator import (
    DEFAULT_CASE, DEFAULT_OFFICE, REFERENCE_CASE, design_cases, prepare_drivers,
    representative_weeks, simulate, summarize,
)
from weather_loader import annual_index


def drivers(temperature: float) -> pd.DataFrame:
    hours = annual_index(2025)[:168]
    occupied = (hours.dayofweek < 5) & (hours.hour >= 9) & (hours.hour <= 18)
    return pd.DataFrame({
        'temp_c': temperature, 'south_direct': np.where(occupied, 360., 0),
        'south_diffuse': np.where(occupied, 100., 0), 'occupied': occupied,
        'direct_horizontal': 0., 'sun_dx': 0., 'sun_dz': 0.8,
    }, index=hours)


def test_full_factorial_design_is_complete():
    cases = design_cases()
    assert len(cases) == len({case.id for case in cases}) == 192
    assert DEFAULT_CASE in cases and REFERENCE_CASE in cases


def test_dimming_reduces_lighting_and_cooling_heat_gain():
    hot = drivers(36.)
    on = simulate(DEFAULT_CASE, hot)
    off = simulate(REFERENCE_CASE, hot)
    assert np.all(on['lighting_kw'] <= off['lighting_kw'])
    assert on['lighting_kw'].sum() < off['lighting_kw'].sum()
    assert on['cooling_kw'].sum() < off['cooling_kw'].sum()
    pd.testing.assert_series_equal(on['solar_gain_kw'], off['solar_gain_kw'])
    np.testing.assert_allclose(
        (off['cooling_kw'] - on['cooling_kw']).sum() * DEFAULT_OFFICE.cooling_cop,
        (off['lighting_kw'] - on['lighting_kw']).sum(), atol=0.2,
    )


def test_dimming_can_raise_heating():
    cold = drivers(-14.)
    dimming = simulate(DEFAULT_CASE, cold)
    reference = simulate(REFERENCE_CASE, cold)
    assert dimming['heating_kw'].sum() > reference['heating_kw'].sum()
    assert dimming.loc[dimming['occupied'], 'zone_c'].min() >= 21.
    assert dimming.loc[~dimming['occupied'], 'zone_c'].min() >= 16.


def test_blind_reduces_solar_gain_and_daylight():
    hot = drivers(36.)
    shaded = simulate(replace(DEFAULT_CASE, blind='250'), hot)
    open_windows = simulate(DEFAULT_CASE, hot)
    assert shaded['blind_closed'].sum() == hot['occupied'].sum()
    assert shaded['daylight_lux'].sum() < open_windows['daylight_lux'].sum()
    assert shaded['solar_gain_kw'].sum() < open_windows['solar_gain_kw'].sum()
    assert shaded['lighting_kw'].sum() > open_windows['lighting_kw'].sum()


def test_zero_daylight_and_coincident_peak():
    test_weather = drivers(36.).assign(south_direct=0., south_diffuse=0.)
    hourly = simulate(DEFAULT_CASE, test_weather)
    baseline = simulate(REFERENCE_CASE, test_weather)
    assert hourly['daylight_lux'].eq(0).all()
    assert (hourly['lighting_kw'] <= baseline['lighting_kw']).all()
    occupied = hourly.loc[hourly['occupied']]
    assert occupied.filter(like='combined_lux').ge(495).all().all()
    row = summarize(DEFAULT_CASE, hourly)
    uses = hourly[['lighting_kw', 'cooling_kw', 'heating_kw']]
    assert row['annual_kwh'] == pytest.approx(uses.to_numpy().sum())
    assert row['peak_kw'] == pytest.approx(uses.sum(axis=1).max())
    assert pd.Timestamp(row['peak_at']) == uses.sum(axis=1).idxmax()


def test_workplane_zones_and_independent_dimming():
    sunny = drivers(24.).assign(south_direct=110., south_diffuse=43.)
    controlled = simulate(DEFAULT_CASE, sunny)
    baseline = simulate(REFERENCE_CASE, sunny)
    light = controlled.loc[controlled['occupied']]
    assert (light['daylight_lux_window'] > light['daylight_lux_middle']).all()
    assert (light['daylight_lux_middle'] > light['daylight_lux_rear']).all()
    assert (light['lighting_power_pct_window'] < light['lighting_power_pct_rear']).all()
    assert controlled.loc[~controlled['occupied'], 'lighting_kw'].eq(0).all()

    for zone in ('window', 'middle', 'rear'):
        assert light[f'combined_lux_{zone}'].gt(light[f'daylight_lux_{zone}']).all()
        assert (light[f'combined_lux_{zone}']
                < baseline.loc[baseline['occupied'], f'combined_lux_{zone}']).all()
        assert summarize(DEFAULT_CASE, controlled)[f'da_pct_{zone}'] == (
            summarize(REFERENCE_CASE, baseline)[f'da_pct_{zone}']
        )


def test_reporting_hour_and_representative_weeks():
    hours = annual_index(2025)
    weather = pd.DataFrame({'temp_c': 20, 'ghi_w_m2': 100, 'dni_w_m2': 50,
                            'dhi_w_m2': 50}, index=hours)
    solar = prepare_drivers(weather)
    assert not solar.loc['2025-01-06 08:00', 'occupied']
    assert solar.loc['2025-01-06 09:00', 'occupied']
    assert not solar.loc['2025-01-06 19:00', 'occupied']
    assert solar.loc['2025-01-06 00:00', 'south_direct'] == 0
    weeks = representative_weeks(weather)
    assert len(weeks) == 4
    assert all(len(week) == 168 and week[0].dayofweek == 0 for week in weeks.values())
