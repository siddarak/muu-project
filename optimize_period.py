"""Compare minute-resolution station-chain steps with leave-one-day-out validation.

The fixed target is the bike count 30 minutes after a known opening count.
All candidates use the same station/day/start observations. Periods that do
not divide 30 use a probability mixture of neighboring whole-step horizons.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import subprocess

import numpy as np
import pandas as pd

from prepare import STATIONS
from stations import fit

ROOT = Path(__file__).resolve().parent
NY = ZoneInfo('America/New_York')
DAYS = [date(2026, 8, n) for n in range(17, 22)]
STEPS = range(1, 16)


def get_archive(task):
    sid, day = task
    cache = ROOT / 'input' / 'raw_week' / f'{sid}_{day}.json'
    if cache.exists():
        return task, json.loads(cache.read_text())['rows']
    url = f'https://ctbk-gbfs-api.hccs-ctbk.workers.dev/api/stations/{sid}/range?date={day}'
    response = subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location',
                               '--max-time', '35', '--retry', '3', url],
                              check=True, capture_output=True)
    cache.parent.mkdir(exist_ok=True)
    cache.write_bytes(response.stdout)
    return task, json.loads(response.stdout)['rows']


def minute_status():
    saved = ROOT/'input/week_minute_counts.csv'
    if saved.exists():
        return pd.read_csv(saved, dtype={'station_id': str, 'day': str})
    tasks = [(sid, day + timedelta(days=shift)) for sid in STATIONS for day in DAYS for shift in (0, 1)]
    tasks = list(dict.fromkeys(tasks))
    with ThreadPoolExecutor(max_workers=8) as pool:
        raw = dict(pool.map(get_archive, tasks))
    rows = []
    for sid in STATIONS:
        for day in DAYS:
            polls = sorted(raw[sid, day] + raw[sid, day+timedelta(days=1)], key=lambda r: r['polled_at'])
            cursor = -1
            opening = datetime.combine(day, time(6), tzinfo=NY)
            for minute in range(961):
                instant = opening + timedelta(minutes=minute)
                stamp = int(instant.timestamp())
                while cursor+1 < len(polls) and polls[cursor+1]['polled_at'] <= stamp:
                    cursor += 1
                p = polls[cursor] if cursor >= 0 else None
                valid = (p is not None and 0 <= stamp-p['polled_at'] <= 120
                         and 0 <= stamp-p['last_reported'] <= 300
                         and all(p.get(k) == 1 for k in ('is_installed','is_renting','is_returning')))
                rows.append((sid, str(day), minute, int(p['num_bikes_available']) if valid else -1))
    frame = pd.DataFrame(rows, columns=['station_id','day','minute','bikes'])
    frame.to_csv(saved, index=False)
    return frame


def run():
    status = minute_status()
    events = pd.read_csv(ROOT/'input/week_events_17_21.csv',dtype={'station_id':str},parse_dates=['time'])
    events['day'] = events.time.dt.date.astype(str)
    events['minute'] = events.time.dt.hour*60 + events.time.dt.minute - 360
    caps = {s['short_name']:s['capacity'] for s in json.loads((ROOT/'input/capacities.json').read_text())['stations']}
    station_days = {(sid,day):g.set_index('minute').bikes for (sid,day),g in status.groupby(['station_id','day'])}
    event_days = {(sid,day):g for (sid,day),g in events.groupby(['station_id','day'])}
    results=[]
    for step in STEPS:
        held=[]
        # Rotate the held-out weekday so each date is scored once for each step size.
        for test_day in DAYS:
            for sid in STATIONS:
                capacity = caps[sid]
                for block in (0, 1):
                    offset = block*480
                    training=[]
                    for day in DAYS:
                        if day == test_day: continue
                        observed = station_days[sid,str(day)]
                        ev = event_days.get((sid,str(day)))
                        for t in range(offset,offset+480-step+1,step):
                            seq=tuple(ev.loc[(ev.minute>=t)&(ev.minute<t+step),'delta']) if ev is not None else ()
                            training.append({'x':int(observed[t]),'y':int(observed[t+step]),'seq':seq})
                    P,_,_=fit(pd.DataFrame(training),capacity)
                    powers=[np.eye(capacity+1)]
                    for _ in range((30//step)+1):powers.append(powers[-1]@P)
                    # A partial last step uses a weighted mix of the two adjacent forecast horizons.
                    n,r=divmod(30,step)
                    forecast=(1-r/step)*powers[n]+(r/step)*powers[n+1]
                    observed=station_days[sid,str(test_day)]
                    for t in range(offset,offset+451,30):
                        x,y=int(observed[t]),int(observed[t+30])
                        if x<0 or y<0:continue
                        p=forecast[x]
                        mean=p@np.arange(capacity+1)
                        held.append({'step_minutes':step,'day':str(test_day),'station_id':sid,'block':block,'start_minute':t,
                                     'actual':y,'forecast':mean,'absolute_error':abs(mean-y),
                                     'persistence_error':abs(x-y),'prob_actual':p[y]})
        results.extend(held)
        print(f'{step:2d} minutes: {len(held)} windows, MAE {np.mean([r["absolute_error"] for r in held]):.3f}',flush=True)
    detail=pd.DataFrame(results)
    detail.to_csv(ROOT/'results/period_heldout_details.csv',index=False)
    summary=detail.groupby('step_minutes').agg(n=('absolute_error','size'),
                    mae=('absolute_error','mean'),persistence_mae=('persistence_error','mean'),
                    mean_probability=('prob_actual','mean')).reset_index()
    summary.to_csv(ROOT/'results/period_heldout_comparison.csv',index=False)
    print(summary.to_string(index=False))


if __name__=='__main__':run()
