"""Prepare a full weather year from ASOS exports, filling only missing values with ERA5."""

from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd
from pvlib.irradiance import erbs

from download_asos import _parse_page
from weather_loader import (
    CACHE_NAME, DEFAULT_YEAR, ROOT, _read_csv, _save_weather, _timestamps,
    annual_index, load_era5_reference, open_meteo_url, solar_position, validate,
)


def interpolate_short_gaps(series: pd.Series, allowed: pd.Series) -> pd.Series:
    """Fill entire bounded gaps of up to two hours within a local day."""
    missing = series.isna()
    run = missing.ne(missing.shift(fill_value=False)).cumsum()
    result = series.copy()
    axis = series.index
    for _, gap in series[missing].groupby(run[missing]):
        start, end = axis.get_loc(gap.index[0]), axis.get_loc(gap.index[-1])
        if len(gap) > 2 or start == 0 or end == len(axis) - 1:
            continue
        bounds = slice(start - 1, end + 2)
        if (axis[start - 1].date() != axis[end + 1].date()
                or axis[end + 1] - axis[start - 1] != pd.Timedelta(hours=len(gap) + 1)
                or not allowed.iloc[bounds].all()):
            continue
        result.iloc[start:end + 1] = np.linspace(
            series.iloc[start - 1], series.iloc[end + 1], len(gap) + 2
        )[1:-1]
    return result


def prepare(csv: Path, xml: list[Path], year: int, data_dir: Path) -> dict:
    portal = _read_csv(csv).rename(columns={
        '지점': 'stnId', '일시': 'tm', '기온(°C)': 'ta',
        '기온 QC플래그': 'taQcflg', '일사(MJ/m2)': 'icsr',
    })
    fields = ['stnId', 'tm', 'ta', 'taQcflg', 'icsr']
    pages = [pd.DataFrame(_parse_page(path.read_bytes())['items']['item']) for path in xml]
    station = pd.concat([portal.reindex(columns=fields),
                         *(page.reindex(columns=fields) for page in pages)],
                        ignore_index=True)
    station = station[pd.to_numeric(station['stnId'], errors='coerce').eq(108)].copy()
    station.index = _timestamps(station['tm']).rename('timestamp')
    station['temp_c'] = pd.to_numeric(station['ta'], errors='coerce').mask(
        pd.to_numeric(station['taQcflg'], errors='coerce').isin([1, 9])
    )
    station['ghi_w_m2'] = pd.to_numeric(station['icsr'], errors='coerce') * 1e6 / 3600
    index = annual_index(year)
    # Preserve CSV observations when XML overlaps, while allowing either export to fill blanks.
    observed = station[['temp_c', 'ghi_w_m2']].groupby(level=0).first().reindex(index)
    if observed['temp_c'].isna().all() or observed['ghi_w_m2'].isna().all():
        raise ValueError(f'No usable Seoul station 108 temperature or solar records for {year}.')

    bad = {
        field: observed[field].notna() & ~observed[field].between(low, high)
        for field, low, high in (('temp_c', -45, 55), ('ghi_w_m2', 0, 1400))
    }
    for field, outside in bad.items():
        observed.loc[outside, field] = np.nan
    raw_missing = observed.isna().sum().to_dict()
    zenith = solar_position(index)['zenith']
    night_zero = observed['ghi_w_m2'].isna() & (zenith >= 90)
    observed.loc[night_zero, 'ghi_w_m2'] = 0
    before_interpolation = observed.isna()
    for field, allowed in [('temp_c', pd.Series(True, index=index)), ('ghi_w_m2', zenith < 90)]:
        observed[field] = interpolate_short_gaps(observed[field], allowed)
    interpolated = before_interpolation & observed.notna()
    gaps = {field: index[observed[field].isna()] for field in observed.columns}
    metadata = {
        'provider': '기상청 ASOS', 'dataset_kind': '관측소 관측',
        'source_url': 'https://data.kma.go.kr/data/grnd/selectAsosRltmList.do?pgmNo=36',
        'source_file': csv.name, 'supplemental_asos_xml': [path.name for path in xml],
        'station_id': 108, 'asos_csv_hours_in_year': int(index.isin(
            _timestamps(portal.loc[pd.to_numeric(portal['stnId'], errors='coerce').eq(108), 'tm'])
        ).sum()),
        'asos_hours': int(index.isin(station.index).sum()),
        'night_blank_ghi_zeroed': int(night_zero.sum()),
        'quality': {
            'raw_missing_hours': {k: int(v) for k, v in raw_missing.items()},
            'raw_missing_pct': {k: 100 * v / len(index) for k, v in raw_missing.items()},
            'physically_invalid_hours': {k: int(mask.sum()) for k, mask in bad.items()},
            'screened_temperature_qc_observations': int(
                pd.to_numeric(station['taQcflg'], errors='coerce').isin([1, 9]).sum()
            ),
            'interpolated_timestamps': {
                field: [hour.isoformat() for hour in index[interpolated[field]]]
                for field in observed.columns
            },
            'remaining_missing_hours': {k: len(hours) for k, hours in gaps.items()},
        },
        'solar_components': 'Erbs decomposition from GHI',
    }
    inputs = [('station_csv', csv), *(('station_xml', path) for path in xml)]
    if any(len(hours) for hours in gaps.values()):
        era5, reference = load_era5_reference(data_dir, year)
        inputs.append(('gap_fill_era5', reference))
        for field, hours in gaps.items():
            observed.loc[hours, field] = era5.loc[hours, field]
        metadata.update(
            provider='기상청 ASOS + Open-Meteo / ECMWF ERA5',
            dataset_kind='ASOS 관측 · 결측만 ERA5 보완',
            gap_fill_source_url=open_meteo_url(year),
            era5_filled_temperature_hours=len(gaps['temp_c']),
            era5_filled_ghi_hours=len(gaps['ghi_w_m2']),
            era5_filled_hours=len(gaps['temp_c'].union(gaps['ghi_w_m2'])),
            era5_filled_timestamps={
                field: [hour.isoformat() for hour in hours] for field, hours in gaps.items()
            },
        )
    metadata['input_files'] = [
        {'role': role, 'name': path.name, 'sha256': sha256(path.read_bytes()).hexdigest()}
        for role, path in inputs
    ]
    components = erbs(observed['ghi_w_m2'], zenith, index)
    observed['dni_w_m2'] = components['dni']
    observed['dhi_w_m2'] = components['dhi']
    weather = validate(observed, year)
    _, metadata = _save_weather(weather, metadata, year, data_dir / CACHE_NAME)
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', required=True, type=Path)
    parser.add_argument('--xml', action='append', type=Path, default=[])
    parser.add_argument('--year', type=int, default=DEFAULT_YEAR)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    args = parser.parse_args()
    provenance = prepare(args.csv, args.xml, args.year, args.data_dir)
    print(f'{provenance["asos_hours"]:,} ASOS timestamps / {provenance["hours"]:,} model hours')
    for kind in ('temperature', 'ghi'):
        print(f'ERA5-filled {kind}: {provenance.get(f"era5_filled_{kind}_hours", 0)} hours')


if __name__ == '__main__':
    main()
