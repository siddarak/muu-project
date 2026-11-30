"""Estimate destination probabilities from facts available at pickup and score future rides."""
import base64
from collections import defaultdict
import gzip
import json

import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix

from prepare import save_json

ORIGIN_STRENGTH = 20
TYPE_STRENGTH = 80
TIME_GRID = [20, 80, 200]
TOP = 5


class Counts:
    def __init__(self, data, mask, n, typed=True):
        o, d, c, b = (data[key][mask] for key in ['origin','dest','context','bike'])
        def table(oi, di):
            return coo_matrix((np.ones(len(di),dtype=np.int32),(oi,di)),shape=(n,n)).tocsr()
        # Rows are pickup stations and columns are return stations.
        self.all = table(o, d)
        self.period = []; self.typed = {}
        for period in range(10):
            sel = c == period
            origins, ends, bikes = o[sel], d[sel], b[sel]
            self.period.append(table(origins, ends))
            if typed:
                for vehicle in (0,1,2):
                    ok = bikes == vehicle
                    self.typed[period,vehicle] = table(origins[ok], ends[ok])
        self.size = n; self.rides = len(d)


def probs(counts, prior, strength):
    # The prior contributes more when few rides match the requested group.
    return (counts + strength * prior) / (counts.sum(axis=-1,keepdims=True) + strength)


def best(p):
    # Descending probability. Exact ties among the top candidates break by station index.
    # Offsets only resolve the top-five boundary when probabilities are numerically tied.
    priority = p - np.arange(p.shape[1]) * (1e-17 / p.shape[1])
    idx = np.argpartition(-priority, TOP-1, axis=1)[:, :TOP]
    order = np.lexsort((idx, -np.take_along_axis(p, idx, axis=1)), axis=1)
    idx = np.take_along_axis(idx, order, axis=1)
    return idx, np.take_along_axis(p, idx, axis=1)


def update_metrics(m, obs, top, mass, coords, geo):
    n_by_origin = np.asarray(obs.sum(axis=1)).ravel()
    n = int(n_by_origin.sum())
    if not n:
        return
    rows = np.repeat(np.arange(len(top)), TOP)
    # Count observed returns at each suggested destination, weighted by trip frequency.
    hits = np.asarray(obs[rows, top.ravel()]).ravel().reshape(top.shape)
    m['n'] += n; m['hit1'] += int(hits[:,0].sum()); m['hit3'] += int(hits[:,:3].sum()); m['hit5'] += int(hits.sum())
    m['predicted5_sum'] += np.dot(n_by_origin, mass.sum(axis=1))
    if geo:
        obs = obs.tocoo()
        a = coords[top[obs.row,0]]; b = coords[obs.col]
        valid = np.isfinite(a).all(axis=1) & np.isfinite(b).all(axis=1)
        lat1, lon1 = a[valid].T; lat2, lon2 = b[valid].T
        hav = np.sin((lat2-lat1)/2)**2 + np.cos(lat1)*np.cos(lat2)*np.sin((lon2-lon1)/2)**2
        distance = 12742000*np.arcsin(np.sqrt(np.clip(hav,0,1)))
        m['geo_n'] += int(obs.data[valid].sum()); m['within500'] += int(obs.data[valid][distance <= 500].sum())


def stage(train, check, catalog, beta_values, tune=False, build=False, calibration=None):
    n = len(catalog)
    coords = np.radians(np.array([s['coords'] or [np.nan, np.nan] for s in catalog]))
    prior = np.asarray(train.all.sum(axis=0),dtype=float).ravel() / train.rides
    uniform = 1 / np.count_nonzero(prior)
    def adjusted(values, label):
        weight = (calibration or {}).get(label,1)
        return weight * values + (1-weight) * uniform
    metrics = defaultdict(lambda: defaultdict(float))
    lookup = {'stations':catalog,'p':{},'fallback':{},'beta':int(beta_values[0]), 'n':train.rides} if build else None
    def score(label, obs, p, geo=False):
        ids, vals = best(p)
        update_metrics(metrics[label], obs, ids, vals, coords, geo)
    for c in range(10):
        global_period = probs(np.asarray(train.period[c].sum(axis=0),dtype=float), prior, 40)
        if build:
            ids, vals = best(global_period)
            vals = adjusted(vals,'Time only')
            lookup['fallback'][str(c)] = [int(train.period[c].sum()), *[v for i,p in zip(ids[0],vals[0]) for v in (int(i),round(float(p),7))]]
        for lo in range(0,n,96):
            sl = slice(lo,min(lo+96,n)); a = train.all[sl].toarray(); cp = train.period[c][sl].toarray()
            origin = probs(a, prior, ORIGIN_STRENGTH)
            if check is not None and not tune:
                score('Time only',check.period[c][sl],np.broadcast_to(global_period,origin.shape),True)
                score('Origin only',check.period[c][sl],origin,True)
            for beta in beta_values:
                p = probs(cp,origin,beta)
                p[a.sum(axis=1)==0] = global_period
                if check is not None:
                    name = f'beta={beta}' if tune else 'Origin + time'
                    score(name,check.period[c][sl],p,not tune)
                if tune:
                    continue
                for bike in (0,1,2):
                    typed_counts = None if bike==0 else train.typed[c,bike][sl].toarray()
                    prediction = p if bike == 0 else probs(typed_counts, p, TYPE_STRENGTH)
                    if check is not None:
                        score('Origin + time + observed bike type', check.typed[c,bike][sl], prediction, True)
                    if build:
                        ix,pv = best(prediction)
                        pv = adjusted(pv, 'Origin + time' if bike==0 else 'Origin + time + observed bike type')
                        support = (cp if bike==0 else typed_counts).sum(axis=1)
                        assert np.allclose(prediction.sum(axis=1),1) and np.all(pv.sum(axis=1) <= 1.0000001)
                        rows = lookup['p'].setdefault(f'{c},{bike}',[])
                        rows.extend([[int(sup), *[v for i,val in zip(indices,values) for v in (int(i),round(float(val),7))]]
                                     for sup, indices, values in zip(support,ix,pv)])
    return {key:dict(value) for key,value in metrics.items()}, lookup


def make_lookup_page(root, lookup):
    station_totals = np.asarray(lookup.pop('_origin_totals')).ravel()
    for s,count in zip(lookup['stations'], station_totals): s['rides'] = int(count)
    packed = gzip.compress(json.dumps(lookup, separators=(',',':'), ensure_ascii=False).encode(), mtime=0)
    (root/'results/destination_lookup.json.gz').write_bytes(packed)
    template = (root/'lookup_template.html').read_text()
    (root/'destination_finder.html').write_text(template.replace('@@DATA@@',base64.b64encode(packed).decode()))


def run_destinations(root, work):
    out = root/'results'
    with np.load(work/'routes.npz') as data:
        rides = {k:data[k] for k in data.files}
    catalog = json.loads((work/'station_catalog.json').read_text()); n = len(catalog)
    s,e = rides['start_day'], rides['end_day']
    # Do not train on labels whose arrival would still be in the future at the cutoff.
    early = Counts(rides,(s<=16)&(e<=16),n)
    dev = Counts(rides,(s>=17)&(e<=23),n)
    tuning,_ = stage(early,dev,catalog,TIME_GRID,tune=True)
    beta = max(TIME_GRID,key=lambda k: tuning[f'beta={k}']['hit5'])
    dev_scores,_ = stage(early,dev,catalog,[beta]); base_mass = TOP/np.count_nonzero(np.asarray(early.all.sum(axis=0)))
    calibration = {}
    for label,val in dev_scores.items():
        actual, predicted = val['hit5']/val['n'], val['predicted5_sum']/val['n']
        calibration[label] = float(np.clip((actual-base_mass)/(predicted-base_mass),0,1))
    sizes = {'tuning_train':early.rides,'tuning_valid':dev.rides}
    del early,dev
    train = Counts(rides,(s<=23)&(e<=23),n)
    test = Counts(rides,s>=24,n)
    scores,_ = stage(train,test,catalog,[beta])
    sizes.update({'train_through_23':train.rides,'test_24_31':test.rides,
                  'crossing_split':int(((s<=23)&(e>=24)).sum()),
                  'unseen_origin_test_rides':int(test.all[np.asarray(train.all.sum(axis=1)).ravel()==0].sum()),
                  'unseen_destination_test_rides':int(test.all[:,np.asarray(train.all.sum(axis=0)).ravel()==0].sum())})
    test_uniform = TOP / np.count_nonzero(np.asarray(train.all.sum(axis=0)))
    del train,test
    # Refit the delivered lookup on August after scoring the held-out rides.
    full = Counts(rides,np.ones(len(s),bool),n)
    _, lookup = stage(full,None,catalog,[beta],build=True,calibration=calibration)
    total_o = np.asarray(full.all.sum(axis=1)).ravel(); lookup['_origin_totals']=total_o
    lookup['accuracy'] = {k:scores[label]['hit5']/scores[label]['n'] for k,label in
                          [('time','Time only'),('originTime','Origin + time'),('typed','Origin + time + observed bike type')]}
    make_lookup_page(root,lookup)
    sizes.update({'all_eligible':full.rides,'origins':int(np.sum(total_o>0)),
                  'destinations':int(np.sum(np.asarray(full.all.sum(axis=0)).ravel()>0)),
                  'best_beta':int(beta),'origin_strength':ORIGIN_STRENGTH,'type_strength':TYPE_STRENGTH})
    examples=[]
    for sid in ('6331.01','6233.04','6492.08'):
        i=next(i for i,s in enumerate(catalog) if s['id']==sid)
        row=lookup['p']['1,0'][i]
        for k in range(TOP):
            dest=lookup['stations'][row[1+2*k]]
            examples.append({'from_id':sid,'origin':catalog[i]['name'],'day_type':'weekday', 'period':'07–10',
                             'bike_type':'unknown','matching_rides':row[0], 'rank':k+1,'dest_id':dest['id'],
                             'destination':dest['name'],'p':row[2+2*k]})
    pd.DataFrame(examples).to_csv(out/'destination_examples.csv',index=False)
    rows=[]
    for label,val in scores.items():
        rows.append({'model':label,'test_rides':int(val['n']), **{f'top{k}':val[f'hit{k}']/val['n'] for k in (1,3,5)},
                     'raw_predicted_top5_mass':val['predicted5_sum']/val['n'],
                     'predicted_top5_mass':calibration[label]*val['predicted5_sum']/val['n']+(1-calibration[label])*test_uniform,
                     'geo_rides':int(val['geo_n']),
                     'within_500m_of_top1':val['within500']/val['geo_n']})
    assert all(r['test_rides']==sizes['test_24_31'] for r in rows)
    pd.DataFrame(rows).to_csv(out/'destination_validation.csv',index=False)
    save_json(out/'destination_fit.json',{'counts':sizes,'tuning':tuning,'calibration_weights':calibration})
    print(f'Validated destination predictions on {sizes["test_24_31"]:,} rides; fitted lookup for {sizes["origins"]:,} pickup stations.',flush=True)
