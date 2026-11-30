"""Compare a median opening, observed daily openings, and actual empty readings."""
import numpy as np
import pandas as pd


def compare(root):
    out = root/'results'
    panel = pd.read_csv(out/'five_minute_intervals.csv',dtype={'station_id':str})
    rows = []
    for (sid, block), g in panel.groupby(['station_id','block']):
        p = pd.read_csv(out/'matrices'/f'{sid}_{block}.csv',index_col=0).values
        steps = g.t.nunique()
        # Stay positive on readings 1 through 96. The opening itself is excluded.
        survival = p[:,1:] @ np.linalg.matrix_power(p[1:,1:],steps-1) @ np.ones(len(p)-1)
        risk = 1-survival
        openings = g[g.t.eq(0) & g.x.ge(0)].x
        complete = g.groupby('day').filter(lambda a: a.y.ge(0).all() and a.iloc[0].x>=0)
        # Count days that reached zero at least once after the opening reading.
        observed = complete.groupby('day').y.min().eq(0)
        rows.append(dict(station_id=sid,block=block,median=int(openings.median()),
                         median_risk=risk[int(openings.median())],all_openings_risk=risk[openings].mean(),
                         observed_hit_days=int(observed.sum()),complete_days=len(observed),
                         opening_min=int(openings.min()),opening_max=int(openings.max())))
    pd.DataFrame(rows).to_csv(out/'opening_sensitivity.csv',index=False)
