"""Paired weather sensitivity, end-use benchmarks and Pareto analysis."""

from pvlib.irradiance import erbs

from simulator import END_USES, run_study
from weather_loader import load_era5_reference, solar_position

BENCHMARK = {
    'source_url': 'https://doi.org/10.3390/en13123050',
    'sample': 48, 'table': 12,
    'end_uses': {
        'lighting': {'p10': 9.6, 'median': 16.7, 'p90': 39.3},
        'cooling': {'p10': 13.2, 'median': 20.1, 'p90': 67.4},
        'heating': {'p10': 24.2, 'median': 48.5, 'p90': 101.6},
    },
}


def weather_comparison(primary, cases, data_dir, year):
    reference, _ = load_era5_reference(data_dir, year)
    reference = reference.copy()
    # Decompose both sources identically for a GHI/temperature source comparison.
    zenith = solar_position(reference.index)['zenith']
    components = erbs(reference['ghi_w_m2'], zenith, reference.index)
    reference[['dni_w_m2', 'dhi_w_m2']] = components[['dni', 'dhi']].to_numpy()
    alternative, _, _ = run_study(reference, include_profiles=False)
    metrics = ['annual_kwh', 'peak_kw', 'cooling_peak_kw',
               *(f'{use}_kwh' for use in END_USES)]
    paired = cases.set_index('id')[metrics].join(alternative.set_index('id')[metrics],
                                                 lsuffix='_asos', rsuffix='_era5')
    for metric in metrics:
        paired[f'{metric}_delta'] = paired[f'{metric}_asos'] - paired[f'{metric}_era5']
    paired.to_csv(data_dir / 'weather_comparison.csv', float_format='%.8f')
    temperature_delta = primary['temp_c'] - reference['temp_c']
    ghi_delta = primary['ghi_w_m2'] - reference['ghi_w_m2']
    return {
        'by_case': paired.to_dict('index'),
        'mean_abs_delta': {metric: float(paired[f'{metric}_delta'].abs().mean()) for metric in metrics},
        'temperature_bias_c': float(temperature_delta.mean()),
        'temperature_mae_c': float(temperature_delta.abs().mean()),
        'ghi_daytime_mae_w_m2': float(ghi_delta[zenith < 90].abs().mean()),
        'ghi_annual_delta_kwh_m2': float(ghi_delta.sum() / 1000),
    }


def pareto_ids(cases):
    values = cases[['annual_kwh', 'peak_kw']].to_numpy()
    dominated = ((values[None, :, :] <= values[:, None, :]).all(axis=2)
                 & (values[None, :, :] < values[:, None, :]).any(axis=2)).any(axis=1)
    return cases.loc[~dominated].sort_values(['annual_kwh', 'peak_kw'])['id'].tolist()


def dimming_dependence(cases, cooling_shap):
    rows = cases.assign(interaction=cases['id'].map(cooling_shap))
    grouped = rows.groupby(['wwr', 'dimming'])[['cooling_peak_kw', 'interaction']].mean()
    return [
        {'wwr': float(wwr), 'off_kw': float(grouped.loc[(wwr, False), 'cooling_peak_kw']),
         'on_kw': float(grouped.loc[(wwr, True), 'cooling_peak_kw']),
         'shap_off_kw': float(grouped.loc[(wwr, False), 'interaction']),
         'shap_on_kw': float(grouped.loc[(wwr, True), 'interaction'])}
        for wwr in sorted(rows['wwr'].unique())
    ]
