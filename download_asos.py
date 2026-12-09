"""Download one Seoul ASOS station year using a user-provided data.go.kr key."""

from __future__ import annotations

import argparse
import calendar
import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import urlopen
from xml.etree import ElementTree as ET

import pandas as pd

from weather_loader import DEFAULT_YEAR, ROOT, read_local

ENDPOINT = 'https://apis.data.go.kr/1360000/AsosHourlyInfoService/getWthrDataList'
ENV_NAME = 'KMA_ASOS_SERVICE_KEY'


def _parse_page(content: bytes) -> dict:
    if content.lstrip().startswith(b'{'):
        payload = json.loads(content).get('response', {})
        code = str(payload.get('header', {}).get('resultCode', ''))
        page = payload.get('body')
    else:
        root = ET.fromstring(content)
        code = root.findtext('./header/resultCode') or root.findtext('.//returnReasonCode', '')
        page = {
            'totalCount': root.findtext('./body/totalCount'),
            'items': {'item': [
                {field.tag: field.text or '' for field in row}
                for row in root.findall('./body/items/item')
            ]},
        }
    if code not in ('00', '0'):
        result_code = code if code.isdigit() else 'unknown'
        raise RuntimeError(f'ASOS API result code {result_code}. Verify service activation and access.')
    if not isinstance(page, dict) or page.get('totalCount') is None:
        raise RuntimeError('ASOS API success response did not include a record count.')
    return page


def _fetch_page(params: dict, key: str) -> dict:
    url = ENDPOINT + '?' + urlencode({**params, 'serviceKey': unquote(key.strip())})
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as response:
                return _parse_page(response.read())
        except HTTPError as exc:
            if exc.code not in (502, 503, 504) or attempt == 2:
                raise RuntimeError(f'ASOS API returned HTTP {exc.code}.') from None
        except URLError:
            if attempt == 2:
                raise RuntimeError('ASOS API was unreachable.') from None
        except (OSError, UnicodeError, json.JSONDecodeError, ET.ParseError):
            raise RuntimeError('ASOS API returned an unreadable response.') from None
        sleep(2 ** attempt)


def fetch_asos(year: int, key: str) -> pd.DataFrame:
    records = []
    fields = ['stnId', 'tm', 'ta', 'taQcflg', 'icsr']
    for month in range(1, 13):
        days = calendar.monthrange(year, month)[1]
        params = {
            'numOfRows': 200, 'dataType': 'XML', 'dataCd': 'ASOS', 'dateCd': 'HR',
            'stnIds': '108', 'startDt': f'{year}{month:02d}01', 'startHh': '00',
            'endDt': f'{year}{month:02d}{days:02d}', 'endHh': '23',
        }
        month_rows = []
        page_number = 1
        while True:
            page = _fetch_page({**params, 'pageNo': page_number}, key)
            batch = (page.get('items') or {}).get('item', [])
            if not batch:
                raise RuntimeError(f'ASOS API returned an empty page for {year}-{month:02d}.')
            month_rows.extend({field: row.get(field, '') for field in fields} for row in batch)
            if len(month_rows) >= int(page['totalCount']):
                break
            if page_number >= days * 24:
                raise RuntimeError('ASOS API pagination did not converge.')
            page_number += 1
        records.extend(month_rows)
    return pd.DataFrame(records, columns=fields)


def download_year(data_dir: Path, year: int) -> Path:
    key = os.environ.get(ENV_NAME)
    if not key:
        raise RuntimeError(f'Set the {ENV_NAME} environment variable before requesting ASOS.')
    data_dir.mkdir(parents=True, exist_ok=True)
    output = data_dir / f'kma_asos_108_{year}.csv'
    with NamedTemporaryFile(dir=data_dir, suffix='.csv.tmp', delete=False) as temp:
        staging = Path(temp.name)
    try:
        fetch_asos(year, key).to_csv(staging, index=False)
        read_local(staging, year)
        staging.replace(output)
    finally:
        staging.unlink(missing_ok=True)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--year', type=int, default=DEFAULT_YEAR)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'data')
    args = parser.parse_args()
    try:
        output = download_year(args.data_dir, args.year)
    except (RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
    print(f'8,760 validated hours saved to {output}')


if __name__ == '__main__':
    main()
