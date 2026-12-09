import numpy as np
import pandas as pd
import pytest

import weather_loader as loader


@pytest.fixture
def asos():
    hours = loader.annual_index(2025)
    daylight = loader.solar_position(hours)['zenith'].to_numpy() < 90
    return pd.DataFrame({
        '지점': 108, '일시': hours.strftime('%Y-%m-%d %H:%M'),
        '기온(°C)': 13.0, '일사(MJ/m2)': np.where(daylight, 1.8, np.nan),
    })


def test_kma_cp949_priority_conversion_and_cache(tmp_path, asos, monkeypatch):
    def no_network(*args):
        pytest.fail('Local CSV must take priority over API.')

    monkeypatch.setattr(loader, 'fetch_open_meteo', no_network)
    path = tmp_path / 'kma_2025.csv'
    asos.to_csv(path, index=False, encoding='cp949')
    (tmp_path / loader.CACHE_NAME).write_text('stale cache')
    frame, metadata = loader.load_weather(tmp_path, 2025)
    assert len(frame) == 8760
    assert frame.index.equals(loader.annual_index(2025))
    assert metadata['provider'] == '기상청 ASOS'
    assert metadata['night_blank_ghi_zeroed'] > 0
    assert frame['ghi_w_m2'].max() == pytest.approx(500)
    assert frame.iloc[0]['ghi_w_m2'] == 0
    assert (frame[['dni_w_m2', 'dhi_w_m2']] >= 0).all().all()
    path.unlink()
    cached, cached_metadata = loader.load_weather(tmp_path, 2025)
    pd.testing.assert_frame_equal(frame, cached, check_freq=False)
    assert cached_metadata == metadata


def test_api_uses_full_local_year_and_cache(tmp_path, monkeypatch):
    monkeypatch.delenv('KMA_ASOS_SERVICE_KEY', raising=False)
    index = loader.annual_index(2025)
    frame = pd.DataFrame({'temp_c': 11., 'ghi_w_m2': 100.,
                          'dni_w_m2': 50., 'dhi_w_m2': 60.}, index=index)
    calls = []

    def api(year):
        calls.append(year)
        return frame, {'provider': 'Mock ERA5'}

    monkeypatch.setattr(loader, 'fetch_open_meteo', api)
    fetched, metadata = loader.load_weather(tmp_path, 2025)
    cached, _ = loader.load_weather(tmp_path, 2025)
    assert metadata['hours'] == 8760
    assert calls == [2025]
    pd.testing.assert_frame_equal(fetched, cached, check_freq=False)


def test_leap_year_preserves_calendar_and_kst():
    index = loader.annual_index(2024)
    assert len(index) == 8760
    assert not ((index.month == 2) & (index.day == 29)).any()
    assert index[-1].isoformat() == '2024-12-31T23:00:00+09:00'
    assert index[index.get_loc('2024-02-28 23:00') + 1].day == 1


@pytest.mark.parametrize('problem, pattern', [
    ('missing_hour', '1 missing'),
    ('duplicate_hour', 'Duplicate'),
    ('missing_daytime_ghi', 'ghi_w_m2'),
    ('no_seoul_station', 'station 108'),
])
def test_asos_rejects_unusable_observations(tmp_path, asos, problem, pattern):
    if problem == 'missing_hour':
        asos = asos.drop(index=20)
    elif problem == 'duplicate_hour':
        asos = pd.concat([asos, asos.head(1)])
    elif problem == 'missing_daytime_ghi':
        asos.loc[12, '일사(MJ/m2)'] = np.nan
    else:
        asos['지점'] = 100
    path = tmp_path / 'input.csv'
    asos.to_csv(path, index=False)
    with pytest.raises(ValueError, match=pattern):
        loader.read_local(path, 2025)


def test_bad_temperature_qc_is_rejected(tmp_path, asos):
    asos['기온 QC플래그'] = 0
    asos.loc[12, '기온 QC플래그'] = 1
    path = tmp_path / 'input.csv'
    asos.to_csv(path, index=False)
    with pytest.raises(ValueError, match='temp_c'):
        loader.read_local(path, 2025)


def test_asos_mode_fetches_station_data_without_using_era5_cache(tmp_path, asos, monkeypatch):
    import download_asos

    path = tmp_path / 'kma_asos_108_2025.csv'
    calls = []

    def download(directory, year):
        calls.append((directory, year))
        asos.to_csv(path, index=False, encoding='cp949')
        return path

    (tmp_path / loader.CACHE_NAME).write_text('ERA5 placeholder')
    (tmp_path / 'seoul_hourly_weather.json').write_text(
        '{"year":2025,"provider":"Open-Meteo / ECMWF ERA5"}'
    )
    monkeypatch.setattr(download_asos, 'download_year', download)
    _, metadata = loader.load_weather(tmp_path, 2025, source='asos')
    assert calls == [(tmp_path, 2025)]
    assert metadata['provider'] == '기상청 ASOS'
    loader.load_weather(tmp_path, 2025, source='asos')
    assert len(calls) == 1
    loader.load_weather(tmp_path, 2025, refresh=True, source='asos')
    assert len(calls) == 2


def test_auto_falls_back_and_upgrades_when_asos_recovers(tmp_path, asos, monkeypatch, caplog):
    import download_asos

    monkeypatch.setenv(download_asos.ENV_NAME, 'test-key')
    frame = pd.DataFrame({'temp_c': 11., 'ghi_w_m2': 100.,
                          'dni_w_m2': 50., 'dhi_w_m2': 60.}, index=loader.annual_index(2025))
    calls = []

    def download(directory, year):
        calls.append('asos')
        if calls.count('asos') < 4:
            raise RuntimeError('ASOS API returned HTTP 503.')
        path = directory / f'kma_asos_108_{year}.csv'
        asos.to_csv(path, index=False)
        return path

    def era5(year):
        calls.append('era5')
        return frame, {'provider': loader.ERA5_PROVIDER}

    monkeypatch.setattr(download_asos, 'download_year', download)
    monkeypatch.setattr(loader, 'fetch_open_meteo', era5)
    for _ in range(2):
        assert loader.load_weather(tmp_path, 2025)[1]['provider'] == loader.ERA5_PROVIDER
    assert 'HTTP 503' in caplog.text
    with pytest.raises(RuntimeError, match='503'):
        loader.load_weather(tmp_path, 2025, source='asos')
    (tmp_path / 'kma_asos_108_2024.csv').write_text('previous year')
    assert loader.load_weather(tmp_path, 2025)[1]['provider'] == '기상청 ASOS'
    assert calls == ['asos', 'era5', 'asos', 'asos', 'asos']
