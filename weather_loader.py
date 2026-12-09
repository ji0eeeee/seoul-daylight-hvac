"""Normalize a complete Seoul weather year and retain its provenance."""

from __future__ import annotations

import argparse
import calendar
import json
import logging
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
import pandas as pd
import pvlib

ROOT = Path(__file__).resolve().parent
LATITUDE, LONGITUDE = 37.5665, 126.9780
TIMEZONE = 'Asia/Seoul'
DEFAULT_YEAR = 2025
CACHE_NAME = 'seoul_hourly_weather.csv'
COLUMNS = ['temp_c', 'ghi_w_m2', 'dni_w_m2', 'dhi_w_m2']
OPEN_METEO = 'https://archive-api.open-meteo.com/v1/archive'
ERA5_PROVIDER = 'Open-Meteo / ECMWF ERA5'
ERA5_VARIABLES = ['temperature_2m', 'shortwave_radiation',
                  'direct_normal_irradiance', 'diffuse_radiation']


def annual_index(year: int) -> pd.DatetimeIndex:
    """Return a local civil year, with Feb 29 excluded when applicable."""
    hours = pd.date_range(f'{year}-01-01', f'{year + 1}-01-01', freq='h',
                          inclusive='left', tz=TIMEZONE, name='timestamp')
    if calendar.isleap(year):
        hours = hours[~((hours.month == 2) & (hours.day == 29))]
    return hours


def solar_position(index: pd.DatetimeIndex) -> pd.DataFrame:
    """Evaluate geometry at the midpoint of the preceding radiation hour."""
    solar = pvlib.solarposition.get_solarposition(
        index - pd.Timedelta(minutes=30), LATITUDE, LONGITUDE
    )
    solar.index = index
    return solar


def validate(frame: pd.DataFrame, year: int) -> pd.DataFrame:
    expected = annual_index(year)
    if frame.index.has_duplicates:
        raise ValueError('Duplicate hourly timestamp(s).')
    frame = frame.sort_index()
    missing = expected.difference(frame.index)
    extra = frame.index.difference(expected)
    if len(missing) or len(extra):
        raise ValueError(f'Expected 8,760 local hours: {len(missing)} missing, '
                         f'{len(extra)} unexpected. First missing: {list(missing[:3])}')
    weather = frame.loc[:, COLUMNS].astype(float)
    invalid = ~np.isfinite(weather.to_numpy())
    if invalid.any():
        row, column = np.argwhere(invalid)[0]
        raise ValueError(f'Missing or invalid {COLUMNS[column]} at {weather.index[row]}.')
    if (weather[COLUMNS[1:]] < 0).any().any():
        raise ValueError('Solar irradiance must be nonnegative.')
    if not weather['ghi_w_m2'].gt(0).any():
        raise ValueError('GHI is zero for the entire year.')
    return weather


def _read_csv(path: Path) -> pd.DataFrame:
    for encoding in ('utf-8-sig', 'cp949'):
        try:
            return pd.read_csv(path, encoding=encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError(f'Unsupported text encoding: {path.name}')


def _timestamps(values: pd.Series) -> pd.DatetimeIndex:
    index = pd.DatetimeIndex(pd.to_datetime(values, format='mixed', errors='raise'))
    if index.hasnans:
        raise ValueError('Missing timestamp(s).')
    return index.tz_localize(TIMEZONE) if index.tz is None else index.tz_convert(TIMEZONE)


def _select_year(frame: pd.DataFrame, year: int) -> pd.DataFrame:
    index = frame.index
    return frame[(index.year == year) & ~((index.month == 2) & (index.day == 29))]


def _column_key(value: str) -> str:
    return re.sub(r'\s+', '', value).lower().replace('㎡', 'm2').replace('²', '2')


def _find_column(headers: dict[str, str], *aliases: str) -> str | None:
    return next((headers[_column_key(name)] for name in aliases
                 if _column_key(name) in headers), None)


def read_local(path: Path, year: int) -> tuple[pd.DataFrame, dict]:
    raw = _read_csv(path)
    headers = {_column_key(name): name for name in raw.columns}
    timestamp = _find_column(headers, 'timestamp', '일시', '관측일시', 'time', 'datetime', 'tm')
    temp = _find_column(headers, 'temp_c', '기온(°C)', '기온(℃)', '기온', 'temperature_2m', 'ta')
    ghi_mj = _find_column(headers, '일사(MJ/m2)', '일사량(MJ/m2)', 'icsr')
    ghi_w = _find_column(headers, 'ghi_w_m2', '일사(W/m2)', '일사량(W/m2)', 'shortwave_radiation', 'ghi')
    if not (timestamp and temp and (ghi_mj or ghi_w)):
        raise ValueError(f'{path.name} must include timestamp, temperature and hourly GHI.')

    station = _find_column(headers, '지점', '지점번호', 'stnId', 'station_id')
    if station:
        raw = raw[pd.to_numeric(raw[station], errors='coerce').eq(108)]
        if raw.empty:
            raise ValueError(f'{path.name} contains no Seoul ASOS station 108 rows.')

    index = _timestamps(raw[timestamp])
    temp_values = pd.to_numeric(raw[temp], errors='coerce')
    temp_qc = _find_column(headers, '기온 QC플래그', 'taQcflg')
    if temp_qc:
        bad_quality = pd.to_numeric(raw[temp_qc], errors='coerce').isin([1, 9])
        temp_values = temp_values.mask(bad_quality)
    ghi_values = pd.to_numeric(raw[ghi_w or ghi_mj], errors='coerce').to_numpy()
    frame = pd.DataFrame({
        'temp_c': temp_values.to_numpy(),
        'ghi_w_m2': ghi_values * (1 if ghi_w else 1e6 / 3600),
    }, index=index.rename('timestamp'))
    dni = _find_column(headers, 'dni_w_m2', 'direct_normal_irradiance')
    dhi = _find_column(headers, 'dhi_w_m2', 'diffuse_radiation')
    if dni and dhi:
        frame['dni_w_m2'] = pd.to_numeric(raw[dni], errors='coerce').to_numpy()
        frame['dhi_w_m2'] = pd.to_numeric(raw[dhi], errors='coerce').to_numpy()

    frame = _select_year(frame, year).sort_index()
    if not frame.empty:
        zenith = solar_position(frame.index)['zenith']
        night_blank = frame['ghi_w_m2'].isna() & (zenith >= 90)
        frame.loc[night_blank, 'ghi_w_m2'] = 0
        if not (dni and dhi):
            components = pvlib.irradiance.erbs(frame['ghi_w_m2'], zenith, frame.index)
            frame['dni_w_m2'] = components['dni']
            frame['dhi_w_m2'] = components['dhi']
    if frame.empty:
        raise ValueError(f'{path.name} contains no data for {year}.')
    metadata = {
        'provider': '기상청 ASOS' if station and ghi_mj else '로컬 기상 CSV',
        'dataset_kind': '관측소 관측' if station and ghi_mj else '사용자 제공 자료',
        'source_url': 'https://data.kma.go.kr/data/grnd/selectAsosRltmList.do?pgmNo=36'
        if station and ghi_mj else None,
        'source_file': path.name,
        'solar_components': 'provided' if dni and dhi else 'Erbs decomposition from GHI',
        'night_blank_ghi_zeroed': int(night_blank.sum()),
    }
    return validate(frame, year), metadata


def open_meteo_url(year: int) -> str:
    return OPEN_METEO + '?' + urlencode({
        'latitude': LATITUDE, 'longitude': LONGITUDE, 'start_date': f'{year}-01-01',
        'end_date': f'{year}-12-31', 'hourly': ','.join(ERA5_VARIABLES),
        'timezone': TIMEZONE, 'models': 'era5',
    })


def fetch_open_meteo(year: int) -> tuple[pd.DataFrame, dict]:
    url = open_meteo_url(year)
    with urlopen(url, timeout=60) as response:
        payload = json.load(response)
    hourly = payload['hourly']
    frame = pd.DataFrame({column: hourly[var] for column, var in zip(COLUMNS, ERA5_VARIABLES)},
                         index=_timestamps(hourly['time']).rename('timestamp'))
    metadata = {
        'provider': ERA5_PROVIDER,
        'dataset_kind': '관측 기반 재분석',
        'source_url': url,
        'grid_latitude': payload['latitude'],
        'grid_longitude': payload['longitude'],
        'grid_elevation_m': payload['elevation'],
        'solar_components': 'provided',
        'attribution': 'ERA5 data: Copernicus Climate Change Service (C3S), via Open-Meteo.',
    }
    return validate(_select_year(frame, year), year), metadata


def load_era5_reference(data_dir: Path, year: int) -> tuple[pd.DataFrame, Path]:
    """Reuse the bundled ERA5 source for both input repair and paired analysis."""
    source = data_dir / 'inputs' / f'era5_{year}.csv'
    if source.exists():
        reference = _read_csv(source)
        reference.index = _timestamps(reference.pop('timestamp')).rename('timestamp')
        return validate(reference, year), source
    reference, _ = fetch_open_meteo(year)
    source.parent.mkdir(parents=True, exist_ok=True)
    reference.to_csv(source, float_format='%.8f')
    return reference, source


def load_weather(data_dir: Path = ROOT / 'data', year: int = DEFAULT_YEAR,
                 refresh: bool = False, source: str = 'auto') -> tuple[pd.DataFrame, dict]:
    """Prefer local observations, then the ASOS API, with ERA5 in auto mode."""
    data_dir = Path(data_dir)
    cache = data_dir / CACHE_NAME
    sidecar = cache.with_suffix('.json')
    originals = sorted(path for path in data_dir.glob('*.csv')
                       if path.name not in {CACHE_NAME, 'case_results.csv'}
                       and not re.fullmatch(r'seoul_asos_\d{4}\.csv', path.name)
                       and (not re.fullmatch(r'kma_asos_108_\d{4}\.csv', path.name)
                            or path.name == f'kma_asos_108_{year}.csv'))
    failures = []
    for original in ([] if refresh and source == 'asos' else originals):
        try:
            weather, metadata = read_local(original, year)
            if source == 'asos' and metadata['provider'] != '기상청 ASOS':
                continue
            break
        except ValueError as exc:
            failures.append(f'{original.name}: {exc}')
    else:
        cached_result = None
        if cache.exists() and not refresh:
            if sidecar.exists():
                metadata = json.loads(sidecar.read_text(encoding='utf-8'))
                if (metadata.get('year') == year
                        and (source == 'auto' or metadata.get('provider') == '기상청 ASOS')):
                    cached = pd.read_csv(cache)
                    cached.index = _timestamps(cached.pop('timestamp')).rename('timestamp')
                    cached_result = (validate(cached, year), metadata)
                    if metadata['provider'] != ERA5_PROVIDER and not metadata.get('gap_fill_source_url'):
                        return cached_result
            elif source == 'auto':
                weather, metadata = read_local(cache, year)
                metadata.update(year=year, timezone=TIMEZONE,
                                requested_latitude=LATITUDE, requested_longitude=LONGITUDE,
                                hours=len(weather), leap_day_removed=calendar.isleap(year))
                return weather, metadata
        from download_asos import ENV_NAME, download_year

        if source == 'asos' or os.getenv(ENV_NAME):
            try:
                path = download_year(data_dir, year)
                weather, metadata = read_local(path, year)
            except (RuntimeError, ValueError) as exc:
                if source == 'asos':
                    raise
                fallback = cached_result[1]['provider'] if cached_result else ERA5_PROVIDER
                logging.warning('ASOS %s unavailable (%s). Using %s.', year, exc, fallback)
            else:
                return _save_weather(weather, metadata, year, cache)
        if cached_result:
            return cached_result
        if failures:
            raise ValueError('No usable local weather CSV. ' + ' | '.join(failures))
        weather, metadata = fetch_open_meteo(year)

    return _save_weather(weather, metadata, year, cache)


def _save_weather(weather: pd.DataFrame, metadata: dict, year: int,
                  cache: Path) -> tuple[pd.DataFrame, dict]:
    metadata.update(year=year, timezone=TIMEZONE,
                    requested_latitude=LATITUDE, requested_longitude=LONGITUDE,
                    hours=len(weather), leap_day_removed=calendar.isleap(year))
    cache.parent.mkdir(parents=True, exist_ok=True)
    weather.to_csv(cache, float_format='%.8f')
    cache.with_suffix('.json').write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    return weather, metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--year', type=int, default=DEFAULT_YEAR)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    parser.add_argument('--source', choices=('auto', 'asos'), default='auto')
    parser.add_argument('--refresh', action='store_true', help='Fetch the API input again.')
    parser.add_argument('--export-asos', action='store_true',
                        help='Download and save raw ASOS observations for local preprocessing.')
    args = parser.parse_args()
    if args.export_asos:
        from download_asos import ENV_NAME, fetch_asos
        key = os.getenv(ENV_NAME)
        if not key:
            parser.exit(1, f'Set {ENV_NAME} before exporting ASOS.\n')
        try:
            raw = fetch_asos(args.year, key)
            stamps = _timestamps(raw['tm'])
            stays = ~((stamps.month == 2) & (stamps.day == 29))
            if not stamps[stays].sort_values().equals(annual_index(args.year)):
                raise ValueError('ASOS export does not cover all local hours.')
            if not pd.to_numeric(raw['stnId'], errors='coerce').eq(108).all():
                raise ValueError('ASOS export contains non-Seoul observations.')
        except (RuntimeError, ValueError) as exc:
            parser.exit(1, f'{exc}\n')
        args.data_dir.mkdir(parents=True, exist_ok=True)
        path = args.data_dir / f'seoul_asos_{args.year}.csv'
        with NamedTemporaryFile(dir=args.data_dir, suffix='.csv.tmp', delete=False) as temporary:
            staging = Path(temporary.name)
        try:
            raw.to_csv(staging, index=False)
            staging.replace(path)
        finally:
            staging.unlink(missing_ok=True)
        print(path)
        return

    try:
        weather, metadata = load_weather(args.data_dir, args.year, args.refresh, args.source)
    except (RuntimeError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    print(f'{len(weather):,} hours | {weather.index[0]} to {weather.index[-1]}')
    print(f'{metadata["provider"]} ({metadata["dataset_kind"]})')


if __name__ == '__main__':
    main()
