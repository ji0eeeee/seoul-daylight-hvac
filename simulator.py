"""Simulate daylight dimming and ideal hourly HVAC loads for a Seoul office."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib

import lighting

from weather_loader import DEFAULT_YEAR, ROOT, load_weather, solar_position

WWRS = (0.20, 0.35, 0.50, 0.65)
VLTS = (0.40, 0.65)
SHGCS = (0.28, 0.52)
U_VALUES = (1.4, 2.4)
BLINDS = ('off', '250', '450')
FEATURES = ['wwr', 'vlt', 'shgc', 'u_value', 'dimming', 'blind']
END_USES = ['lighting', 'cooling', 'heating']
LIGHTING_ZONES = lighting.ZONES
UDI_MIN_LUX, UDI_MAX_LUX = 300, 2000
SEASONS = {'winter': (12, 1, 2), 'spring': (3, 4, 5),
           'summer': (6, 7, 8), 'autumn': (9, 10, 11)}


@dataclass(frozen=True)
class Office:
    floor_area_m2: float = 60
    south_wall_m2: float = 30
    height_m: float = 3
    opaque_u: float = 0.35
    heat_capacity_wh_m2_k: float = 110
    infiltration_ach: float = 0.25
    occupied_ventilation_ach: float = 0.55
    workplane_m: float = 0.80
    equipment_w_m2: float = 8
    people_w_m2: float = 10
    target_lux: float = 500
    min_light_fraction: float = 0.10
    utilization_factor: float = 0.32
    direct_lm_w: float = 95
    diffuse_lm_w: float = 120
    diffuse_decay_m: float = 3.2
    driver_fixed_power_fraction: float = 0.04
    blind_visible_factor: float = 0.20
    blind_solar_factor: float = 0.35
    cooling_cop: float = 3.2
    heating_cop: float = 2.8


@dataclass(frozen=True)
class Case:
    wwr: float
    vlt: float
    shgc: float
    u_value: float
    dimming: bool
    blind: str

    @property
    def id(self) -> str:
        return (f'W{self.wwr:.2f}-V{self.vlt:.2f}-S{self.shgc:.2f}'
                f'-U{self.u_value:.1f}-D{int(self.dimming)}-B{self.blind}')


REFERENCE_CASE = Case(0.35, 0.65, 0.28, 1.4, False, 'off')
DEFAULT_CASE = Case(0.35, 0.65, 0.28, 1.4, True, 'off')
DEFAULT_OFFICE = Office()


def design_cases() -> list[Case]:
    return [Case(*values) for values in product(
        WWRS, VLTS, SHGCS, U_VALUES, (False, True), BLINDS
    )]


def lighting_zone_centers(office: Office = DEFAULT_OFFICE) -> np.ndarray:
    return lighting.sensor_positions(office)[:, 1]


def prepare_drivers(weather: pd.DataFrame) -> pd.DataFrame:
    solar = solar_position(weather.index)
    aoi_projection = pvlib.irradiance.aoi_projection(
        90, 180, solar['apparent_zenith'], solar['azimuth']
    ).clip(lower=0)
    aoi_projection = aoi_projection.where(solar['apparent_elevation'] > 0, 0)
    direct = aoi_projection * weather['dni_w_m2']
    # Isotropic sky and ground view factors are both 0.5 on the vertical facade.
    diffuse = 0.5 * weather['dhi_w_m2'] + 0.5 * 0.20 * weather['ghi_w_m2']
    midpoint = weather.index - pd.Timedelta(minutes=30)
    occupied = (midpoint.dayofweek < 5) & (midpoint.hour >= 8) & (midpoint.hour < 18)
    zenith = np.deg2rad(solar['apparent_zenith'].to_numpy())
    azimuth = np.deg2rad(solar['azimuth'].to_numpy())
    toward_south = np.maximum(-np.sin(zenith) * np.cos(azimuth), 1e-8)
    sin_elevation = np.maximum(np.cos(zenith), 0)
    return weather.assign(
        south_direct=direct, south_diffuse=diffuse, occupied=occupied,
        direct_horizontal=weather['dni_w_m2'] * sin_elevation,
        sun_dx=np.sin(zenith) * np.sin(azimuth) / toward_south,
        sun_dz=sin_elevation / toward_south,
    )


def simulate(case: Case, drivers: pd.DataFrame, office: Office = DEFAULT_OFFICE) -> pd.DataFrame:
    glazing_area = office.south_wall_m2 * case.wwr
    opaque_area = office.south_wall_m2 - glazing_area
    outdoor = drivers['temp_c'].to_numpy()
    direct = drivers['south_direct'].to_numpy()
    diffuse = drivers['south_diffuse'].to_numpy()
    south_irradiance = direct + diffuse
    occupied = drivers['occupied'].to_numpy()
    threshold = np.inf if case.blind == 'off' else float(case.blind)
    blind_closed = south_irradiance >= threshold
    solar_fraction = np.where(blind_closed, office.blind_solar_factor, 1)

    sensors = lighting.sensor_positions(office)
    daylight, beam_entry = lighting.daylight(sensors, drivers, case, office, blind_closed)
    irradiance_matrix = lighting.electric_coefficients(sensors, office, 'uniform')
    output = lighting.light_output(daylight, irradiance_matrix, office.target_lux,
                                   office.min_light_fraction, case.dimming)
    power_fraction = occupied[:, None] * (office.driver_fixed_power_fraction
                     + (1 - office.driver_fixed_power_fraction) * output)
    lights_w = lighting.photometry()[2] * 5 * power_fraction.sum(axis=1)
    combined_lux = daylight + (output @ irradiance_matrix.T) * occupied[:, None]
    solar_w = south_irradiance * case.shgc * solar_fraction * glazing_area
    equipment_w = office.equipment_w_m2 * office.floor_area_m2 * np.where(occupied, 1, 0.15)
    people_w = occupied * office.people_w_m2 * office.floor_area_m2
    gains_w = lights_w + solar_w + equipment_w + people_w

    # 0.335 Wh/(m³ K) is the volumetric heat capacity of air.
    air_ach = office.infiltration_ach + office.occupied_ventilation_ach * occupied
    conductance = (office.opaque_u * opaque_area + case.u_value * glazing_area
                   + 0.335 * office.floor_area_m2 * office.height_m * air_ach)
    capacity = office.heat_capacity_wh_m2_k * office.floor_area_m2
    decay = np.exp(-conductance / capacity)
    response = -np.expm1(-conductance / capacity) / conductance
    equilibrium = outdoor + gains_w / conductance
    heat_setpoint = np.where(occupied, 21.0, 16.0)
    cool_setpoint = np.where(occupied, 25.0, 30.0)

    # Prepend up to two weeks of end-of-year weather to warm the mass node.
    duration = len(drivers)
    zone = np.empty(duration)
    hvac_w = np.empty(duration)
    previous = 22.0
    for hour in range(-min(duration, 14 * 24), duration):
        free = decay[hour] * previous + (1 - decay[hour]) * equilibrium[hour]
        controlled = min(max(free, heat_setpoint[hour]), cool_setpoint[hour])
        if hour >= 0:
            hvac_w[hour] = (controlled - free) / response[hour]
            zone[hour] = controlled
        previous = controlled

    return pd.DataFrame({
        'lighting_kw': lights_w / 1000,
        'beam_entry': beam_entry.any(axis=1),
        'cooling_kw': np.maximum(-hvac_w, 0) / (office.cooling_cop * 1000),
        'heating_kw': np.maximum(hvac_w, 0) / (office.heating_cop * 1000),
        'hvac_thermal_kw': hvac_w / 1000,
        'zone_c': zone, 'outdoor_c': outdoor, 'daylight_lux': daylight.mean(axis=1),
        **{f'daylight_lux_{name}': daylight[:, i] for i, name in enumerate(LIGHTING_ZONES)},
        **{f'combined_lux_{name}': combined_lux[:, i] for i, name in enumerate(LIGHTING_ZONES)},
        **{f'lighting_power_pct_{name}': 100 * power_fraction[:, i]
           for i, name in enumerate(LIGHTING_ZONES)},
        'blind_closed': blind_closed, 'south_irradiance_w_m2': south_irradiance,
        'solar_gain_kw': solar_w / 1000, 'occupied': occupied,
    }, index=drivers.index)


def summarize(case: Case, hourly: pd.DataFrame, office: Office = DEFAULT_OFFICE) -> dict:
    electric = hourly[[f'{use}_kw' for use in END_USES]]
    total = electric.sum(axis=1)
    occupied_daylight = hourly.loc[hourly['occupied'],
                                   [f'daylight_lux_{name}' for name in LIGHTING_ZONES]]
    da = occupied_daylight.ge(office.target_lux).sum() / max(len(occupied_daylight), 1)
    udi = (occupied_daylight.ge(UDI_MIN_LUX) & occupied_daylight.le(UDI_MAX_LUX)
           ).sum() / max(len(occupied_daylight), 1)
    return {
        'id': case.id, **asdict(case),
        **{f'{use}_kwh': float(electric[f'{use}_kw'].sum()) for use in END_USES},
        'annual_kwh': float(total.sum()),
        'eui_kwh_m2': float(total.sum() / office.floor_area_m2),
        'cooling_peak_kw': float(hourly['cooling_kw'].max()),
        'occupied_direct_sun_hours': int((hourly['occupied'] & hourly['beam_entry']).sum()),
        'peak_kw': float(total.max()), 'peak_at': total.idxmax().isoformat(),
        'cooling_thermal_peak_kw': float((-hourly['hvac_thermal_kw']).clip(lower=0).max()),
        'heating_thermal_peak_kw': float(hourly['hvac_thermal_kw'].clip(lower=0).max()),
        'occupied_blind_hours': int((hourly['occupied'] & hourly['blind_closed']).sum()),
        **{f'da_pct_{name}': float(100 * da.iloc[i]) for i, name in enumerate(LIGHTING_ZONES)},
        **{f'udi_pct_{name}': float(100 * udi.iloc[i]) for i, name in enumerate(LIGHTING_ZONES)},
        **{f'overlit_pct_{name}': float(100 * occupied_daylight.iloc[:, i].gt(UDI_MAX_LUX).sum()
                                      / max(len(occupied_daylight), 1))
           for i, name in enumerate(LIGHTING_ZONES)},
    }


def representative_weeks(weather: pd.DataFrame) -> dict[str, pd.DatetimeIndex]:
    """Choose complete Monday–Sunday reporting weeks closest to seasonal weather medians."""
    candidates = []
    for start in weather.index[(weather.index.dayofweek == 0) & (weather.index.hour == 0)]:
        week = pd.date_range(start, periods=168, freq='h')
        if not week.isin(weather.index).all():
            continue
        sample = weather.loc[week]
        candidates.append({
            'start': start, 'end_month': week[-1].month,
            'temp': sample['temp_c'].mean(), 'ghi': sample['ghi_w_m2'].mean(),
        })
    pool = pd.DataFrame(candidates)
    weeks = {}
    for season, months in SEASONS.items():
        options = pool[pool['start'].dt.month.isin(months) & pool['end_month'].isin(months)]
        values = options[['temp', 'ghi']]
        spread = values.std(ddof=0).replace(0, 1)
        score = (((values - values.median()) / spread) ** 2).sum(axis=1)
        start = options.loc[score.idxmin(), 'start']
        weeks[season] = pd.date_range(start, periods=168, freq='h')
    return weeks


def run_study(weather: pd.DataFrame, include_profiles: bool = True) -> tuple[pd.DataFrame, dict, dict]:
    drivers = prepare_drivers(weather)
    weeks = representative_weeks(weather) if include_profiles else {}
    summaries = []
    profiles = {}
    for case in design_cases():
        hourly = simulate(case, drivers)
        summaries.append(summarize(case, hourly))
        if include_profiles:
            profiles[case.id] = {}
            for season, week in weeks.items():
                sample = hourly.loc[week]
                profiles[case.id][season] = {
                    **{use: sample[f'{use}_kw'].round(4).tolist() for use in END_USES},
                    'daylight_lux': sample['daylight_lux'].round(1).tolist(),
                    'blind_closed': sample['blind_closed'].astype(int).tolist(),
                    'maps': lighting.calculation_maps(case, drivers, DEFAULT_OFFICE, week[[57, 60, 63]]),
                    'workplane': {
                        name: {metric: sample[f'{metric}_{name}'].round().astype(int).tolist()
                               for metric in ('daylight_lux', 'combined_lux', 'lighting_power_pct')}
                        for name in LIGHTING_ZONES
                    },
                }
    week_metadata = {
        season: {'start': week[0].isoformat(), 'end': week[-1].isoformat(),
                 'timestamps': [hour.isoformat() for hour in week],
                 'map_indices': [57, 60, 63],
                 'occupied': drivers.loc[week, 'occupied'].tolist(),
                 'outdoor_c': weather.loc[week, 'temp_c'].round(2).tolist()}
        for season, week in weeks.items()
    }
    return pd.DataFrame(summaries), profiles, week_metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--year', type=int, default=DEFAULT_YEAR)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    parser.add_argument('--source', choices=('auto', 'asos'), default='auto')
    parser.add_argument('--refresh', action='store_true', help='Fetch the API input again.')
    args = parser.parse_args()
    try:
        weather, metadata = load_weather(args.data_dir, args.year, args.refresh, args.source)
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    summaries, _, _ = run_study(weather, include_profiles=False)
    output = args.data_dir / 'case_results.csv'
    summaries.to_csv(output, index=False, float_format='%.8f')
    print(f'{len(summaries)} cases from {metadata["provider"]} saved to {output}')


if __name__ == '__main__':
    main()
