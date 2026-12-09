import pandas as pd

import download_asos
from weather_loader import read_local


def test_station_108_month_boundaries_pagination_and_normalization(tmp_path, monkeypatch):
    def mock_page(params, key):
        assert key == 'test-key'
        assert params['stnIds'] == '108'
        assert params['startHh'] == '00' and params['endHh'] == '23'
        start = pd.to_datetime(params['startDt'], format='%Y%m%d')
        end = pd.to_datetime(params['endDt'], format='%Y%m%d') + pd.Timedelta(hours=23)
        index = pd.date_range(start, end, freq='h')
        size = params['numOfRows']
        offset = (params['pageNo'] - 1) * size
        return {'totalCount': len(index), 'items': {'item': [
            {'tm': str(hour), 'stnId': '108', 'ta': '12.0', 'taQcflg': '0', 'icsr': '0.8'}
            for hour in index[offset:offset + size]
        ]}}

    monkeypatch.setattr(download_asos, '_fetch_page', mock_page)
    output = tmp_path / 'kma_asos_108_2025.csv'
    raw = download_asos.fetch_asos(2025, 'test-key')
    raw.to_csv(output, index=False)
    weather, metadata = read_local(output, 2025)
    assert len(raw) == len(weather) == 8760
    assert metadata['dataset_kind'] == '관측소 관측'
    assert weather.index[0].isoformat() == '2025-01-01T00:00:00+09:00'
    assert weather.index[-1].isoformat() == '2025-12-31T23:00:00+09:00'


def test_parse_portal_xml_with_empty_nighttime_solar():
    page = download_asos._parse_page(b"""
        <response>
          <header><resultCode>00</resultCode></header>
          <body><items><item><stnId>108</stnId><tm>2025-01-01 01:00</tm>
          <ta>-2.1</ta><icsr/></item></items><totalCount>24</totalCount></body>
        </response>
    """)
    assert int(page['totalCount']) == 24
    assert page['items']['item'] == [
        {'stnId': '108', 'tm': '2025-01-01 01:00', 'ta': '-2.1', 'icsr': ''},
    ]
