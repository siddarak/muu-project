"""Write LaTeX table rows from the fitted results and compile the authored report."""
from pathlib import Path
import json
import shutil
import subprocess
import tempfile
import pandas as pd


def make_report(root, authors):
    out = root/'results'
    source = root/'report'
    tables = source/'tables'
    tables.mkdir(exist_ok=True)
    def write(name, rows):
        (tables/(name+'.tex')).write_text(''.join(' & '.join(str(item) for item in row)+r' \\'+'\n' for row in rows))
    def load(name):
        return pd.read_csv(out/(name+'.csv'),dtype={'station_id':str})
    def escape(s):
        chars={'&':r'\&','_':r'\_','#':r'\#','%':r'\%','$':r'\$','{':r'\{','}':r'\}'}
        return ''.join(chars.get(c,c) for c in s)
    (tables/'authors.tex').write_text(escape(authors.strip()))
    def pct(val):
        if 0 < val < 0.0005:
            return r'$<0.1$\%'
        return f'{100*val:.1f}'+r'\%'
    w=json.loads((out/'warmup.json').read_text())
    duration_rows, short_rows = [], []
    for kind in ('electric', 'classic'):
        n, minutes = w[kind], w[kind+'_min']
        duration_rows.append([kind.title(), f'{n:,}', f'{60*minutes:,.3f}', f'{minutes/n:.2f}'])
        short = w['lt10_'+kind]
        short_rows.append([kind.title(), f'{short:,}', f'{w["lt10"]:,}', pct(short/w['lt10'])])
    write('warmup', duration_rows)
    write('short_rides', short_rows)
    stats=load('station_summary').set_index(['station_id','block'])
    sens=load('opening_sensitivity').set_index(['station_id','block'])
    ranked = load('top10_station_selection')
    ranking_rows = []
    for row in ranked.itertuples(index=False):
        name = escape(row.name)
        ranking_rows.append([row.rank, row.station_id, name, f'{row.total_pickups:,}',
                             f'{row.total_returns:,}', f'{row.weekday_events:,}',
                             f'{row.day_net:+,}', f'{row.evening_net:+,}'])
    write('stations', ranking_rows)
    stations={'6233.04':'Pier 61','6492.08':'9th Ave','6331.01':'West 31st'}
    intervals = load('five_minute_intervals')
    observed = intervals[intervals.x >= 0].groupby(['station_id','block']).x
    evidence = intervals[(intervals.station_id == '6233.04') & intervals.time.between(
        '2026-08-03 19:50:00', '2026-08-03 19:55:00')].sort_values('time')
    write('pier_intervals', [[r.time[11:16], r.x, r.y, r.arrivals, r.departures] for r in evidence.itertuples()])
    matrix=[]; stationary=[]; simulation=[]
    for sid, name in stations.items():
        for label in ('DAY','EVENING'):
            z=stats.loc[(sid,label)]
            fitted = pd.read_csv(out/'matrices'/f'{sid}_{label}.csv',index_col=0)
            one, twenty = fitted.loc[1].to_numpy(), fitted.loc[20].to_numpy()
            # The groups exhaust each row. Use identical starts to compare all six models.
            matrix.append([name, label.title(), *map(pct, [one[0], one[1], one[2:].sum(),
                           twenty[:20].sum(), twenty[20], twenty[21:].sum()])])
            x = observed.get_group((sid,label))
            stationary.append([name,label.title(),f'{x.mean():.1f}',pct((x == 0).mean()),
                               f'{z.pi_mean:.1f}',pct(z.pi_empty),pct(z.pi_le2),pct(z.pi_full)])
            h=sens.loc[(sid,label)]
            simulation.append([name,label.title(),int(z.x0),pct(z.hit_zero),pct(h.all_openings_risk),f'{int(h.observed_hit_days)}/{int(h.complete_days)}'])
    for name,rows in [('matrix',matrix),('stationary',stationary),('simulation',simulation)]:write(name,rows)
    v=load('station_validation').groupby(['model','minutes'])[['n','absolute_error_sum']].sum()
    write('validation',[[name,*[f'{v.loc[(key,h)].absolute_error_sum/v.loc[(key,h)].n:.2f}' for h in (5,30)]] for key,name in [('inventory + trips','Station chain'),('persistence','Keep current count'),('trips only','Recorded trips alone')]])
    g=load('transfer_experiment')
    write('transfer',[[r.donor,'All 21' if r.fit=='whole August' else 'Final 6',f'{r.eligible_days}/{r.openings}',f'{r.before:.2f}',f'{r.after:.2f}',f'{r.saved:+.2f}'] for r in g.itertuples() if r.minutes==180 and r.scope=='both' and r.group=='all openings'])
    d=load('destination_validation')
    write('destinations',[[['Time only','Pickup station','Pickup station and time','Pickup station, time and bike type'][i],pct(r.top1),pct(r.top5)] for i,r in enumerate(d.itertuples())])
    with tempfile.TemporaryDirectory() as build:
        if shutil.which('tectonic'):
            subprocess.run(['tectonic','--outdir',build,'Citi_Bike_report.tex'],cwd=source,check=True)
        else:
            for _ in range(2):
                subprocess.run(['pdflatex','-halt-on-error','-interaction=nonstopmode',f'-output-directory={build}','Citi_Bike_report.tex'],cwd=source,check=True)
        shutil.copyfile(Path(build)/'Citi_Bike_report.pdf',root/'Citi_Bike_report.pdf')
