"""Fit, validate and simulate the six five-minute inventory chains."""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse.csgraph import connected_components

from prepare import STATIONS, BLOCKS, TRAIN_END, save_json

SEED = 553026
RUNS = 30000
PRIOR_WEIGHT = 8
NEIGHBOR_RADIUS = 3
MIN_NEIGHBORS = 30
NEIGHBOR_WEIGHT = 16


def station_panel(root, work):
    status = pd.read_csv(root / 'input/august_status.csv', dtype={'station_id': str}, parse_dates=['local_time'])
    feed = json.loads((root / 'input/capacities.json').read_text())
    capacities = {s['short_name']: s['capacity'] for s in feed['stations']}
    # Only recent readings from active stations can define a transition.
    status['valid'] = (status.poll_age_s.between(0, 180) & status.report_age_s.between(0, 300)
                       & status[['is_installed', 'is_renting', 'is_returning']].eq(1).all(axis=1)
                       & status.num_bikes_available.between(0, status.station_id.map(capacities)))
    events = pd.read_csv(work / 'events.csv', dtype={'station_id': str}, parse_dates=['time'])
    # Floor event times so a trip at 07:05 belongs to the interval starting at 07:05.
    events['bin'] = events.time.dt.floor('5min')
    seqs = events.groupby(['station_id', 'bin'], sort=False).delta.agg(tuple).to_dict()
    status['day'] = status.local_time.dt.normalize()
    panel = []
    for (sid, day), rows in status.groupby(['station_id', 'day']):
        rows = rows.sort_values('local_time').reset_index(drop=True)
        assert len(rows) == 193 and rows.local_time.diff().dropna().eq(pd.Timedelta('5min')).all()
        for t in range(192):
            a, b = rows.iloc[t], rows.iloc[t+1]
            block = 'DAY' if t < 96 else 'EVENING'
            # Number the 96 intervals from zero within each block.
            block_t = t if t < 96 else t - 96
            seq = seqs.get((sid, a.local_time), ())
            panel.append({'station_id': sid, 'block': block, 'day': day, 't': block_t, 'time': a.local_time,
                          'arrivals': seq.count(1), 'departures': seq.count(-1), 'seq': seq,
                          'x': int(a.num_bikes_available) if a.valid else -1,
                          'y': int(b.num_bikes_available) if b.valid else -1,
                          'open_docks': int(a.num_docks_available) if a.valid else -1})
    return pd.DataFrame(panel), capacities, status


def fit(intervals, capacity):
    """Replay the trip sequences as a prior. Update it with nearby observed inventory changes."""
    if intervals.empty:
        raise ValueError('A station and block need at least one interval of trip activity to estimate a matrix.')
    states = np.arange(capacity + 1)
    ride_counts = np.zeros((len(states), len(states)), dtype=float)
    # Replay each event sequence from every possible opening inventory.
    for seq in intervals.seq:
        end = states.copy()
        for move in seq:
            end = np.clip(end + move, 0, capacity)
        ride_counts[states, end] += 1
    ride_prior = ride_counts / len(intervals)
    good = intervals[(intervals.x >= 0) & (intervals.y >= 0)]
    x, change = good.x.to_numpy(), (good.y - good.x).to_numpy()
    # Give trip replay eight equivalent observations per starting count.
    counts = PRIOR_WEIGHT * ride_prior.copy(); fixed_counts = counts.copy()
    y = good.y.to_numpy()
    for state in states:
        distance = np.abs(state-x)
        other = distance[distance>0]
        # Count observed outcomes when the actual opening equals this state.
        exact = np.bincount(y[distance==0], minlength=len(states))
        if other.size:
            kth = min(MIN_NEIGHBORS, len(other)) - 1
            radius = max(NEIGHBOR_RADIUS, np.partition(other, kth)[kth])
            nearby = (distance > 0) & (distance <= radius)
            weights = 1 / (1 + distance[nearby])
            shifted = np.clip(state + change[nearby], 0, capacity)
            neighbor = np.bincount(shifted, weights=weights, minlength=len(states)) / weights.sum()
            counts[state] += exact + NEIGHBOR_WEIGHT * neighbor
        else:
            # No nearby evidence: normalize only exact starts and the trip replay prior.
            counts[state] += exact
        # Sensitivity specification: transfer nearby inventory changes, even into unobserved states.
        implied = np.clip(state + change, 0, capacity)
        weights = np.maximum(0, 1 - distance / (NEIGHBOR_RADIUS + 1))
        fixed_counts[state] += np.bincount(implied, weights=weights, minlength=len(states))
    return (counts / counts.sum(axis=1, keepdims=True), ride_prior,
            fixed_counts / fixed_counts.sum(axis=1,keepdims=True))


def stationary(P):
    size = len(P)
    classes = connected_components(P > 0, directed=True, connection='strong', return_labels=False)
    assert classes == 1 and np.any(P.diagonal() > 0)
    # Solve pi P = pi; the last equation requires probabilities to sum to one.
    equations = P.T - np.eye(size); equations[-1] = 1
    rhs = np.zeros(size); rhs[-1] = 1
    pi = np.linalg.solve(equations, rhs)
    assert pi.min() > -1e-10
    pi = np.maximum(0, pi); pi /= pi.sum()
    assert np.max(abs(pi @ P - pi)) < 1e-10 and np.allclose(P.sum(axis=1), 1)
    return pi


def validate(g, P, trip_only, sid, block):
    result = []
    states = np.arange(len(P))
    for horizon in (1, 6):
        starts, ends = [], []
        for _, day in g.groupby('day'):
            path = np.r_[day.x.to_numpy(), day.y.iloc[-1]]
            windows = np.lib.stride_tricks.sliding_window_view(path, horizon + 1)
            # Discard forecasts spanning a missing reading anywhere in the window.
            valid = windows[(windows >= 0).all(axis=1)]
            starts.extend(valid[:, 0]); ends.extend(valid[:, -1])
        starts = np.array(starts, dtype=int); ends = np.array(ends)
        for label, transition in [('inventory + trips', P), ('trips only', trip_only), ('persistence', np.eye(len(P)))]:
            # Each row gives possible ending counts; its weighted mean is the point forecast.
            forecast = (np.linalg.matrix_power(transition, horizon) @ states)[starts]
            err = forecast - ends
            result.append({'station_id': sid, 'block': block, 'minutes': horizon*5, 'model': label,
                           'n': len(err), 'mae': np.abs(err).mean(), 'rmse': np.sqrt(np.mean(err**2)),
                           'absolute_error_sum': np.abs(err).sum(), 'squared_error_sum': np.sum(err**2)})
    return result


def sampler(P):
    cdf = np.cumsum(P, axis=1); cdf[:, -1] = 1
    return (cdf + 2 * np.arange(len(P))[:, None]).ravel(), len(P)


def paths(P, opening, uniforms):
    # Offset each CDF row into its own interval for one vectorised inverse-CDF lookup.
    lookup, size = sampler(P)
    out = np.empty((len(uniforms)+1, uniforms.shape[1]), dtype=np.int16)
    out[0] = opening
    for t, u in enumerate(uniforms):
        key = 2.0 * out[t] + u
        out[t+1] = np.searchsorted(lookup, key, side='right') % size
    return out


def intervention(panel, pair, rng, label, donor_id, minimum_donor):
    """Apply a conditional, bike-conserving 7 am transfer at matched real openings."""
    dock, mid = donor_id, '6492.08'
    donor_name = 'Pier 61' if dock == '6233.04' else 'W 31 St'
    first = panel[(panel.block == 'DAY') & (panel.t == 12)].pivot(index='day', columns='station_id', values=['x','open_docks'])
    first = first[(first.x[dock] >= 0) & (first.x[mid] >= 0) & (first.open_docks[mid] >= 0)]
    # Stratify across days. Each observed opening gets the same weight.
    n_each = int(np.ceil(RUNS / len(first)))
    donor = np.repeat(first.x[dock].to_numpy(), n_each)
    receiver = np.repeat(first.x[mid].to_numpy(), n_each)
    docks = np.repeat(first.open_docks[mid].to_numpy(), n_each)
    transfer = np.where((donor >= minimum_donor) & (receiver <= 10) & (docks >= 5) & (receiver+5 < len(pair[mid])), 5, 0)
    permitted = transfer > 0
    assert np.array_equal(donor + receiver, donor - transfer + receiver + transfer)
    # Use the same random draws for each policy and its baseline.
    du, ru = rng.random((36,len(donor))), rng.random((36,len(donor)))
    baseline = [paths(pair[dock], donor, du), paths(pair[mid], receiver, ru)]
    proposed = [paths(pair[dock], donor-transfer, du), paths(pair[mid], receiver+transfer, ru)]
    rows = []
    for horizon in (6, 36):
        for group, mask in [('all openings', np.ones(len(donor), bool)), ('eligible only', permitted)]:
            if not mask.any():
                continue
            for who in (donor_name, '9 Ave', 'both'):
                ids = {donor_name: [0], '9 Ave': [1], 'both': [0,1]}[who]
                # Five minutes assigned to each endpoint with <=2 bikes, excluding the opening.
                base = sum((baseline[i][1:horizon+1] <= 2).sum(axis=0)*5 for i in ids)
                moved = sum((proposed[i][1:horizon+1] <= 2).sum(axis=0)*5 for i in ids)
                diff = (base-moved)[mask]
                day_effects = (base-moved).reshape(len(first),n_each)[mask.reshape(len(first),n_each)[:,0]]
                # MC uncertainty conditional on the fixed dates. Day heterogeneity is separate.
                mcse = np.sqrt(day_effects.var(axis=1,ddof=1).sum()/n_each)/len(day_effects)
                rows.append({'fit': label, 'donor':donor_name, 'minimum_donor':minimum_donor,
                             'openings': len(first), 'eligible_days': int(permitted.sum()//n_each),
                             'runs': len(donor), 'group':group,'scope':who, 'minutes':horizon*5,
                             'before':base[mask].mean(),'after':moved[mask].mean(),'saved':diff.mean(),
                             'mcse':mcse, 'min_day_saving':day_effects.mean(axis=1).min(),
                             'max_day_saving':day_effects.mean(axis=1).max()})
    return rows


def run_stations(root, work):
    out = root / 'results'; matrix_dir = out / 'matrices'; matrix_dir.mkdir(exist_ok=True)
    panel, caps, status = station_panel(root, work)
    panel.drop(columns='seq').to_csv(out/'five_minute_intervals.csv', index=False)
    rng = np.random.default_rng(SEED)
    stats, distribution, samples, errors, row_examples = [], [], [], [], []
    am_full, am_train = {}, {}
    for sid, station in STATIONS.items():
        for block in BLOCKS:
            g = panel[(panel.station_id == sid) & (panel.block == block)].sort_values(['day','t'])
            C = caps[sid]; state = np.arange(C+1)
            # Fit the validation matrices before Aug 24; refit on all dates for the final model.
            train = g[g.day < TRAIN_END]; test = g[g.day >= TRAIN_END]
            P0, K0, _ = fit(train, C)
            errors.extend(validate(test, P0, K0, sid, block))
            P, K, fixed_P = fit(g, C); pi = stationary(P); fixed_pi = stationary(fixed_P)
            pd.DataFrame(P, index=pd.Index(state,name='from_bikes'), columns=state).to_csv(matrix_dir/f'{sid}_{block}.csv', float_format='%.14g')
            distribution.extend({'station_id':sid,'block':block,'bikes':i,'probability':p} for i,p in enumerate(pi))
            open_counts = g.loc[(g.t==0) & (g.x>=0),'x']; x0 = int(open_counts.median())
            steps = (BLOCKS[block][1] - BLOCKS[block][0]) * 12
            sim = paths(P, x0, rng.random((steps, RUNS)))
            # A simulated shift counts once if any later reading is zero.
            empty_hit = (sim[1:]==0).any(axis=0)
            moments = np.linalg.matrix_power(P,steps)[x0]
            mcse_end = float(sim[-1].std(ddof=1)/np.sqrt(RUNS))
            assert abs(sim[-1].mean()-moments@state) < 6*mcse_end + 1e-6
            good = g[(g.x>=0)&(g.y>=0)]
            change = good.y-good.x; flow = good.arrivals-good.departures
            stats.append({'station_id':sid,'name':station,'block':block,'capacity':C,'x0':x0,
                          'intervals':len(g),'pairs':len(good),'arrivals':g.arrivals.sum(),'departures':g.departures.sum(),
                          'net_per_5min':(g.arrivals-g.departures).mean(),'empty_intervals':int((g.arrivals+g.departures==0).sum()),
                          'change_flow_r':change.corr(flow), 'mean_abs_residual':(change-flow).abs().mean(),
                          'pi_mean':pi@state,'pi_empty':pi[0],'pi_full':pi[-1], 'pi_le2':pi[:3].sum(),
                          'max_observed':int(max(good.x.max(),good.y.max())),
                          'pi_above_max_seen':float(pi[int(max(good.x.max(),good.y.max()))+1:].sum()),
                          'fixed_width_pi_mean':fixed_pi@state,
                          'sim_end_mean':sim[-1].mean(),'exact_end_mean':moments@state,
                          'hit_zero':empty_hit.mean(),'hit_mcse':np.sqrt(empty_hit.mean()*(1-empty_hit.mean())/RUNS),
                          'eq_residual':np.max(np.abs(pi@P-pi))})
            row_examples.append({'station_id':sid,'block':block,'from':x0,
                                 'down':P[x0,:x0].sum(),'same':P[x0,x0],'up':P[x0,x0+1:].sum(),
                                 'expected_next':P[x0]@state})
            for k in range(4):
                samples.extend({'station_id':sid,'block':block,'run':k+1,'minutes':t*5,'bikes':v} for t,v in enumerate(sim[:,k]))
            if block == 'DAY':
                am_train[sid], am_full[sid] = P0, P
    pd.DataFrame(stats).to_csv(out/'station_summary.csv',index=False)
    pd.DataFrame(row_examples).to_csv(out/'transition_examples.csv',index=False)
    pd.DataFrame(distribution).to_csv(out/'stationary.csv',index=False)
    pd.DataFrame(samples).to_csv(out/'sample_paths.csv',index=False)
    pd.DataFrame(errors).to_csv(out/'station_validation.csv',index=False)
    policies = []
    for donor, minimum in [('6233.04',20), ('6331.01',10)]:
        policies += intervention(panel, am_full, rng, 'whole August', donor, minimum)
        policies += intervention(panel[panel.day >= TRAIN_END], am_train, rng, 'pre-Aug24 fit, final six openings', donor, minimum)
    pd.DataFrame(policies).to_csv(out/'transfer_experiment.csv',index=False)
    save_json(out/'station_quality.json',{'boundaries':len(status),'valid_boundaries':int(status.valid.sum()),
              'weekdays':int(panel.day.nunique()),'training_weekdays':int(panel[panel.day<TRAIN_END].day.nunique()),
              'test_weekdays':int(panel[panel.day>=TRAIN_END].day.nunique()),'seed':SEED,'runs':RUNS})
    print('Fitted and checked six station matrices. Simulated the baseline and transfer.', flush=True)
