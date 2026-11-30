"""Query either fitted model without rereading the trip files."""
import argparse
import csv
from datetime import datetime
import gzip
import json
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent


def station_match(stations, query):
    target = query.strip().casefold()
    matches = [i for i,s in enumerate(stations) if target in (s['id'].casefold(), s['name'].casefold())]
    if len(matches) != 1:
        raise SystemExit('Enter an exact station name or ID. The HTML finder can search partial names.')
    return matches[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode',required=True)
    for mode in ('destination','inventory'):
        p = modes.add_parser(mode)
        p.add_argument('--station', required=True, help='Exact station ID or name (destination also accepts unknown)')
        p.add_argument('--at',required=True, help='Local New York pickup or forecast start, e.g. 2026-08-24T08:00')
        if mode == 'destination':
            p.add_argument('--bike',choices=('unknown','electric','classic'),default='unknown')
        else:
            p.add_argument('--bikes',type=int,required=True,help='Observed available bikes now')
            p.add_argument('--minutes',type=int,default=30,help='Forecast horizon in five-minute increments')
    a = parser.parse_args()
    when = datetime.fromisoformat(a.at)
    if when.tzinfo is not None:
        when = when.astimezone(ZoneInfo('America/New_York'))
    if a.mode == 'destination':
        with gzip.open(ROOT/'results/destination_lookup.json.gz','rt') as f: model=json.load(f)
        catalog=model['stations']; c=sum(when.hour >= split for split in (7,10,16,19))+5*(when.weekday()>=5)
        if a.station.casefold()=='unknown':
            row=model['fallback'][str(c)]; label='Citywide (unknown origin)'
        else:
            i=station_match(catalog,a.station); b=('unknown','electric','classic').index(a.bike)
            if catalog[i]['rides']==0: raise SystemExit('This station has no recorded pickups. Use --station unknown for the citywide estimate.')
            row=model['p'][f'{c},{b}'][i]; label=catalog[i]['name']
        print(f'{label} | {when:%A %H:%M} New York | {row[0]:,} matching August rides')
        for rank in range(5):
            s=catalog[row[rank*2+1]]; print(f"{rank+1}. {s['name']} ({s['id']})   {row[rank*2+2]:.1%}")
        print(f'All other destinations: {1-sum(row[2::2]):.1%}')
    else:
        import numpy as np
        info=json.loads((ROOT/'input/capacities.json').read_text())['stations']
        options=[{'id':s['short_name'],'name':s['name']} for s in info]
        i=station_match(options,a.station); sid=options[i]['id']; cap=info[i]['capacity']
        minute=when.hour*60+when.minute
        # Choose the fitted block from New York clock time in minutes after midnight.
        block='DAY' if 360<=minute<840 else 'EVENING' if 840<=minute<1320 else None
        close=840 if block=='DAY' else 1320
        if when.weekday()>=5 or not block or when.minute%5 or when.second or when.microsecond or a.minutes<=0 or a.minutes%5 or minute+a.minutes>close:
            raise SystemExit('Use a weekday five-minute boundary and a positive five-minute horizon wholly within 06–14 or 14–22.')
        if not 0<=a.bikes<=cap: raise SystemExit(f'Available bikes must be between 0 and {cap}.')
        with (ROOT/f'results/matrices/{sid}_{block}.csv').open() as f:
            rows=csv.reader(f); next(rows); P=np.array([[float(x) for x in row[1:]] for row in rows])
        p=np.linalg.matrix_power(P,a.minutes//5)[a.bikes]; cdf=np.cumsum(p)
        print(f'{options[i]["name"]} | {a.bikes} currently available | {a.minutes}-minute forecast')
        print(f'Expected {p @ np.arange(cap+1):.1f} bikes; median {np.searchsorted(cdf,0.5)}; central 80% interval {np.searchsorted(cdf,0.1)}–{np.searchsorted(cdf,0.9)}.')
        print(f'Probability of zero bikes at the forecast time: {p[0]:.1%}; two or fewer: {p[:3].sum():.1%}.')


if __name__=='__main__': main()
