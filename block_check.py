"""Leave-one-day-out comparison of two eight-hour or four four-hour blocks."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from stations import fit


def compare(root):
    status = pd.read_csv(root/'input/week_minute_counts.csv', dtype={'station_id':str,'day':str})
    events = pd.read_csv(root/'input/week_events_17_21.csv', dtype={'station_id':str}, parse_dates=['time'])
    events['day'] = events.time.dt.strftime('%Y-%m-%d')
    events['minute'] = (events.time.dt.hour*60+events.time.dt.minute-360)//5*5
    trips = events.groupby(['station_id','day','minute']).delta.agg(tuple).to_dict()
    capacities = json.loads((root/'input/capacities.json').read_text())['stations']
    scores = []
    for station in capacities:
        sid, cap = station['short_name'], station['capacity']
        readings = status[(status.station_id==sid)&(status.minute%5==0)].pivot(index='day', columns='minute',values='bikes')
        rows = []
        for day, path in readings.iterrows():
            for t in range(0,960,5):
                rows.append((day,t,path[t],path[t+5],trips.get((sid,day,t),())))
        panel = pd.DataFrame(rows,columns=['day','minute','x','y','seq'])
        for day, observed in readings.iterrows():
            # Both block schemes use the same training dates and half-hour targets.
            train = panel[panel.day!=day]
            for groups in (2,4):
                width=960//groups
                matrices=[fit(train[train.minute.between(i,i+width-1)],cap)[0] for i in range(0,960,width)]
                for t in range(0,960,30):
                    x,y=observed[t],observed[t+30]
                    if min(x,y)<0:continue
                    prediction=np.linalg.matrix_power(matrices[t//width],6)[x]@np.arange(cap+1)
                    scores.append((day,sid,groups,t,abs(prediction-y)))
    detail=pd.DataFrame(scores,columns=['day','station_id','blocks','start','error'])
    detail.groupby('blocks').error.agg(['size','mean']).to_csv(root/'results/week_block_check.csv')

if __name__=='__main__':
    compare(Path(__file__).resolve().parent)
