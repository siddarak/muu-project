"""Optional refresh of the bundled five-minute observations from the public GBFS archive."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import csv
import json
import subprocess


ROOT = Path(__file__).resolve().parent
NY = ZoneInfo('America/New_York')
IDS = ('6331.01', '6233.04', '6492.08')
ARCHIVE = 'https://ctbk-gbfs-api.hccs-ctbk.workers.dev/api/stations'
FIELDS = ['num_bikes_available', 'num_docks_available', 'num_bikes_disabled',
          'num_docks_disabled', 'is_renting', 'is_returning', 'is_installed']


def get_day(task):
    station_id, day = task
    responses=[]
    for utc_day in (day, day + timedelta(days=1)):
        url = f'{ARCHIVE}/{station_id}/range?date={utc_day}'
        response = subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location',
                                   '--max-time', '35', '--retry', '3', url], check=True, capture_output=True)
        responses.append(json.loads(response.stdout))
    # The 10 pm New York endpoint is on the following UTC date.
    polls = sorted((r for payload in responses for r in payload['rows']), key=lambda r: r['polled_at'])
    result, cursor = [], -1
    opening = datetime.combine(day, time(6), tzinfo=NY)
    for step in range(193):
        instant = opening + timedelta(minutes=5 * step)
        stamp = int(instant.timestamp())
        # Use the last poll available by the boundary; later polls would use future data.
        while cursor + 1 < len(polls) and polls[cursor + 1]['polled_at'] <= stamp:
            cursor += 1
        row = polls[cursor] if cursor >= 0 else {}
        result.append({'station_id': station_id, 'station_uuid': responses[0]['station_id'],
                       'local_time': instant.strftime('%Y-%m-%d %H:%M'),
                       'api_capacity': responses[0].get('capacity'),
                       'poll_age_s': stamp - row['polled_at'] if row else None,
                       'report_age_s': stamp - row['last_reported'] if row else None,
                       **{f: row.get(f) for f in FIELDS}})
    return result


if __name__ == '__main__':
    days = [date(2026, 8, d) for d in range(1, 32) if date(2026, 8, d).weekday() < 5]
    with ThreadPoolExecutor(max_workers=6) as pool:
        daily = list(pool.map(get_day, [(s, d) for s in IDS for d in days]))
    rows = [row for group in daily for row in group]
    target = ROOT / 'input' / 'august_status.csv'
    target.parent.mkdir(exist_ok=True)
    with target.with_suffix('.tmp').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0]); writer.writeheader(); writer.writerows(rows)
    target.with_suffix('.tmp').replace(target)
    print(f'{len(rows):,} boundaries from {len(daily)} station-days saved to {target}')
