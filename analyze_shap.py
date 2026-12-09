"""Run the study, validate grouped XGBoost models and export the portfolio assets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import shap
from sklearn.metrics import r2_score, root_mean_squared_error
from sklearn.model_selection import GroupKFold
from xgboost import XGBRegressor

import lighting
from design_analysis import BENCHMARK, dimming_dependence, pareto_ids, weather_comparison
from simulator import (
    DEFAULT_CASE, DEFAULT_OFFICE, END_USES, FEATURES, LIGHTING_ZONES, REFERENCE_CASE,
    UDI_MAX_LUX, UDI_MIN_LUX, lighting_zone_centers, run_study,
)
from weather_loader import DEFAULT_YEAR, ROOT, load_weather

TARGETS = {'annual': ('annual_kwh', 'kWh/yr'), 'peak': ('peak_kw', 'kW'),
           'cooling_peak': ('cooling_peak_kw', 'kW')}
FEATURE_LABELS = {
    'wwr': 'WWR', 'vlt': 'VLT', 'shgc': 'SHGC', 'u_value': 'U-value',
    'dimming': 'Dimming', 'blind': 'Blind threshold',
}
COLORS = dict(lighting='#875bde', cooling='#267ce1', heating='#ed9251')
INK, MUTED, GRID = '#172239', '#506078', '#e1e7f0'


def explain(cases: pd.DataFrame) -> dict:
    features = cases[FEATURES].copy()
    features['dimming'] = features['dimming'].astype(int)
    features['blind'] = features['blind'].map({'250': 0, '450': 1, 'off': 2})
    # Hold out all six control variants of each WWR and glazing combination together.
    groups = cases.groupby(['wwr', 'vlt', 'shgc', 'u_value'], sort=True).ngroup()
    splits = list(GroupKFold(n_splits=4, shuffle=True, random_state=42).split(features, groups=groups))
    output = {}
    for key, (target, unit) in TARGETS.items():
        y = cases[target].to_numpy()
        predictions = np.empty(len(cases))
        base_values = np.empty(len(cases))
        contributions = np.empty(features.shape)
        fold_metrics = []
        interaction = np.zeros(len(cases))
        for fold, (train, test) in enumerate(splits, start=1):
            model = XGBRegressor(
                n_estimators=350, max_depth=3, learning_rate=0.05, min_child_weight=2,
                subsample=0.92, colsample_bytree=0.95, objective='reg:squarederror',
                random_state=42, n_jobs=2,
            )
            model.fit(features.iloc[train], y[train])
            predictions[test] = model.predict(features.iloc[test])
            explainer = shap.TreeExplainer(model, feature_perturbation='tree_path_dependent')
            explanation = explainer(features.iloc[test])
            if key == 'cooling_peak':
                pair_values = explainer.shap_interaction_values(features.iloc[test])
                interaction[test] = 2 * pair_values[:, FEATURES.index('wwr'), FEATURES.index('dimming')]
            base_values[test] = explanation.base_values
            contributions[test] = explanation.values
            if not np.allclose(base_values[test] + contributions[test].sum(axis=1),
                               predictions[test], atol=0.003, rtol=1e-5):
                raise RuntimeError(f'SHAP additivity failed for {target}, fold {fold}.')
            fold_metrics.append({
                'fold': fold, 'test_cases': len(test),
                'r2': float(r2_score(y[test], predictions[test])),
                'rmse': float(root_mean_squared_error(y[test], predictions[test])),
            })

        mean_abs = np.abs(contributions).mean(axis=0)
        output[key] = {
            'unit': unit, 'r2': float(r2_score(y, predictions)),
            'rmse': float(root_mean_squared_error(y, predictions)), 'folds': fold_metrics,
            'mean_abs': dict(zip(FEATURES, mean_abs.tolist())),
            'share_pct': dict(zip(FEATURES, (100 * mean_abs / mean_abs.sum()).tolist())),
            'by_case': {
                case_id: {'baseline': float(base_values[i]), 'prediction': float(predictions[i]),
                          'values': dict(zip(FEATURES, contributions[i].tolist()))}
                for i, case_id in enumerate(cases['id'])
            },
        }
        if key == 'cooling_peak':
            output[key]['wwr_dimming_interaction'] = dict(zip(cases['id'], interaction.tolist()))
    return output


def style_axis(ax, ylabel: str) -> None:
    ax.set_ylabel(ylabel, color=MUTED)
    ax.tick_params(colors=MUTED, length=0, pad=7)
    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_visible(False)


def save_figure(fig, path: Path) -> None:
    fig.savefig(path, dpi=170, bbox_inches='tight', facecolor='white', pad_inches=0.22)
    plt.close(fig)


def make_figures(cases: pd.DataFrame, profiles: dict, weeks: dict, results: dict,
                 metadata: dict, assets: Path) -> None:
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'text.color': INK})
    pair = cases.set_index('id').loc[[REFERENCE_CASE.id, DEFAULT_CASE.id]]
    year = metadata['year']
    fig, ax = plt.subplots(figsize=(8.4, 4.5), layout='constrained')
    bottoms = np.zeros(2)
    for use in END_USES:
        values = pair[f'{use}_kwh'].to_numpy()
        ax.bar([0, 1], values, bottom=bottoms, color=COLORS[use], label=use.title(), width=0.46)
        for pos, value in enumerate(values):
            ax.text(pos, bottoms[pos] + value / 2, f'{value:,.0f}', ha='center',
                    va='center', color='white', weight='bold')
        bottoms += values
    for pos, total in enumerate(bottoms):
        ax.text(pos, total + max(bottoms) * 0.028, f'{total:,.0f} kWh', ha='center',
                color=INK, weight='bold')
    ax.set_ylim(0, max(bottoms) * 1.17)
    ax.set_xticks([0, 1], ['No dimming', 'Daylight dimming'])
    ax.set_title(f'{year} Seoul | Annual electricity by end use', loc='left', weight='bold', pad=38)
    ax.legend(ncol=3, frameon=False, loc='lower left', bbox_to_anchor=(-0.02, 1.00))
    ax.grid(axis='y', color=GRID)
    style_axis(ax, 'Electricity (kWh/year)')
    save_figure(fig, assets / 'annual_energy.png')

    fig, axes = plt.subplots(2, 1, figsize=(10.5, 6.2), sharex=True, layout='constrained')
    ymax = max(sum(np.array(profiles[case][season][use]) for use in END_USES).max()
               for case in (REFERENCE_CASE.id, DEFAULT_CASE.id)
               for season in ('winter', 'summer'))
    for ax, season in zip(axes, ('winter', 'summer')):
        reference = profiles[REFERENCE_CASE.id][season]
        selected = profiles[DEFAULT_CASE.id][season]
        hours = np.arange(168)
        ax.stackplot(hours, *[selected[use] for use in END_USES],
                     colors=list(COLORS.values()), labels=[use.title() for use in END_USES],
                     alpha=0.83)
        ax.plot(hours, sum(np.array(reference[use]) for use in END_USES),
                linestyle='--', color=INK, linewidth=1.25, label='Total without dimming')
        ax.set_title(f'{season.title()} week  /  {weeks[season]["start"][:10]}',
                     loc='left', weight='bold', pad=10)
        ax.set(xlim=(0, 167), ylim=(0, ymax * 1.08))
        ax.grid(axis='both', color=GRID)
        style_axis(ax, 'Electric demand (kW)')
    axes[0].legend(loc='upper right', frameon=False, ncol=2)
    axes[-1].set_xticks(np.arange(7) * 24, ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
    save_figure(fig, assets / 'weekly_profiles.png')

    fig, ax = plt.subplots(figsize=(8.4, 4.75), layout='constrained')
    order = sorted(FEATURES, key=results['annual']['share_pct'].get)
    y = np.arange(len(order))
    for key, color, offset, label in (
        ('annual', '#2266db', 0.18, 'Annual electricity'),
        ('peak', '#e88947', -0.18, 'Coincident peak'),
    ):
        ax.barh(y + offset, [results[key]['share_pct'][feature] for feature in order],
                height=0.32, color=color, label=label)
    ax.set_yticks(y, [FEATURE_LABELS[feature] for feature in order])
    ax.set_title('What drives annual use and peak demand?', loc='left', pad=35, weight='bold')
    ax.legend(ncol=2, frameon=False, loc='lower left', bbox_to_anchor=(-0.02, 1.00))
    ax.grid(axis='x', color=GRID)
    style_axis(ax, '')
    ax.set_xlabel('Share of mean absolute held-out SHAP (%)', color=MUTED)
    save_figure(fig, assets / 'shap_comparison.png')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--year', type=int, default=DEFAULT_YEAR)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    parser.add_argument('--web-dir', type=Path, default=ROOT / 'web')
    parser.add_argument('--source', choices=('auto', 'asos'), default='auto')
    parser.add_argument('--refresh', action='store_true', help='Fetch the API input again.')
    args = parser.parse_args()
    try:
        weather, metadata = load_weather(args.data_dir, args.year, args.refresh, args.source)
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    cases, profiles, weeks = run_study(weather)
    shap_results = explain(cases)
    comparison = weather_comparison(weather, cases, args.data_dir, args.year) if (
        metadata['provider'].startswith('기상청 ASOS')
    ) else None
    assets = args.web_dir / 'assets'
    web_data = args.web_dir / 'data'
    assets.mkdir(parents=True, exist_ok=True)
    web_data.mkdir(parents=True, exist_ok=True)
    cases.to_csv(args.data_dir / 'case_results.csv', index=False, float_format='%.8f')
    make_figures(cases, profiles, weeks, shap_results, metadata, assets)
    about = {
        **metadata,
        'weather_statistics': {
            'temperature_mean_c': float(weather['temp_c'].mean()),
            'horizontal_solar_kwh_m2': float(weather['ghi_w_m2'].sum() / 1000),
        },
    }
    payload = {
        'schema_version': 3, 'weather': about, 'feature_order': FEATURES,
        'lighting_model': {
            'target_lux': DEFAULT_OFFICE.target_lux,
            'fixture': {
                'name': lighting.PRODUCT_NAME, 'product_url': lighting.PRODUCT_URL,
                'ies_url': lighting.IES_URL, 'lumens': 3600, 'cct_k': 4000,
                'rated_w': lighting.photometry()[2], 'workplane_m': DEFAULT_OFFICE.workplane_m,
                'maintenance_factor': lighting.MAINTENANCE_FACTOR,
            },
            'room': list(lighting.dimensions(DEFAULT_OFFICE)),
            'grid': [axis.tolist() for axis in lighting.workplane(DEFAULT_OFFICE)],
            'layouts': {layout: lighting.fixtures(DEFAULT_OFFICE, layout).tolist()
                        for layout in lighting.LAYOUTS},
            'udi_lux': [UDI_MIN_LUX, UDI_MAX_LUX],
            'zones': [
                {'id': name, 'distance_m': float(distance)}
                for name, distance in zip(LIGHTING_ZONES, lighting_zone_centers())
            ],
        },
        'feature_labels': FEATURE_LABELS, 'reference_case_id': REFERENCE_CASE.id,
        'default_case_id': DEFAULT_CASE.id, 'cases': cases.to_dict('records'),
        'weeks': weeks, 'profiles': profiles, 'shap': shap_results,
        'pareto_ids': pareto_ids(cases),
        'weather_comparison': comparison, 'eui_benchmark': BENCHMARK,
        'dimming_dependence': dimming_dependence(
            cases, shap_results['cooling_peak']['wwr_dimming_interaction']
        ),
    }
    (web_data / 'results.json').write_text(
        json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n',
        encoding='utf-8',
    )
    print(f'{len(weather):,} hours | {len(cases)} cases | {metadata["provider"]}')
    for key, result in shap_results.items():
        print(f'{key}: R² {result["r2"]:.4f} | RMSE {result["rmse"]:.4f} {result["unit"]}')


if __name__ == '__main__':
    main()
