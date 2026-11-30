"""Read the six partitions once. Keep ride summaries, station events and compact OD data."""
from collections import Counter
from pathlib import Path
import json
import os

import numpy as np
import pandas as pd


STATIONS = {'6331.01': 'W 31 St & 7 Ave', '6233.04': 'Pier 61 at Chelsea Piers',
            '6492.08': '9 Ave & W 33 St'}
BLOCKS = {'DAY': (6, 14), 'EVENING': (14, 22)}
TRAIN_END = pd.Timestamp('2026-08-24')
TUNE_START = pd.Timestamp('2026-08-17')
TIME_BANDS = ['00–07', '07–10', '10–16', '16–19', '19–24']


def save_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, allow_nan=False) + '\n')


def count_endpoints(ids, times, weekdays):
    # Count an endpoint under its own station ID and local time.
    hours = times.loc[weekdays].dt.hour
    counts = pd.DataFrame({'station_id': ids.loc[weekdays],
                           'day': hours.between(6, 13), 'evening': hours.between(14, 21),
                           'training': times.loc[weekdays] < TRAIN_END})
    return counts.groupby('station_id').agg(
        total=('day', 'size'), day=('day', 'sum'),
        evening=('evening', 'sum'), training=('training', 'sum'))


def rank_stations(pickup_counts, return_counts, name_votes):
    pickups = pd.concat(pickup_counts).groupby(level=0).sum().add_suffix('_pickups')
    returns = pd.concat(return_counts).groupby(level=0).sum().add_suffix('_returns')
    table = pickups.join(returns, how='outer').fillna(0).astype(int).reset_index()
    # Each station gets its most frequent recorded name. Break name ties alphabetically.
    names = pd.DataFrame([(sid, name, n) for (sid, name), n in name_votes.items()],
                         columns=['station_id', 'name', 'name_observations'])
    names = names.sort_values(['name_observations', 'name'], ascending=[False, True])
    table = table.merge(names.drop_duplicates('station_id'), on='station_id', how='left',
                        validate='one_to_one')
    table['weekday_events'] = table.total_pickups + table.total_returns
    table['through_aug23'] = table.training_pickups + table.training_returns
    table['day_net'] = table.day_returns - table.day_pickups
    table['evening_net'] = table.evening_returns - table.evening_pickups
    table = table.sort_values(['weekday_events', 'station_id'], ascending=[False, True],
                              ignore_index=True)
    table.insert(0, 'rank', np.arange(1, len(table) + 1))
    return table


def trip_files(data_dir=None):
    """Locate the six published partitions in order. Pandas reads gzip directly."""
    if data_dir is None:
        data_dir = os.environ.get('CITIBIKE_DATA_DIR', Path(__file__).resolve().parent / 'input' / 'trips')
    directory = Path(data_dir).expanduser()
    files = []
    for i in range(1, 7):
        csv = directory / f'202608-citibike-tripdata_{i}.csv'
        path = csv if csv.is_file() else csv.with_suffix('.csv.gz')
        if not path.is_file():
            raise FileNotFoundError(f'Missing {csv.name} (or its .gz version) in {directory}')
        files.append(path)
    return files


def prepare(data_dir, results, work):
    files = trip_files(data_dir)
    totals, manifest, hist = Counter(), [], np.zeros(90, dtype=np.int64)
    name_votes, locations = Counter(), {}
    endpoint_counts = {'start': [], 'end': []}
    codebook, packets, events, ride_ids = {}, [], [], []
    schema = list(pd.read_csv(files[0], nrows=0))
    for file in files:
        if list(pd.read_csv(file, nrows=0)) != schema:
            raise ValueError(f'Column mismatch in {file.name}')
        n_raw, n_keep = 0, 0
        for c in pd.read_csv(file, dtype={'ride_id': 'string', 'start_station_id': 'string',
                                          'end_station_id': 'string'}, chunksize=175_000):
            n_raw += len(c)
            # The supplied archive has 16-character hexadecimal ride IDs. Check exactly.
            if c.ride_id.isna().any() or not c.ride_id.str.fullmatch('[0-9A-Fa-f]{16}').all():
                raise ValueError('Missing or unexpected ride ID. Review before counting duplicates.')
            ride_ids.append(c.ride_id.to_numpy(dtype='S16'))
            start = pd.to_datetime(c.started_at, format='mixed', errors='coerce')
            end = pd.to_datetime(c.ended_at, format='mixed', errors='coerce')
            duration = (end - start).dt.total_seconds() / 60
            totals.update({'negative': int((duration < 0).sum()), 'over_180': int((duration > 180).sum()),
                           'invalid_timestamp': int(duration.isna().sum()), 'raw': len(c),
                           'starts_before_august_raw': int((start < '2026-08-01').sum())})
            # The cleaning rule includes trips of exactly zero or 180 minutes.
            ok = duration.between(0, 180)
            c, start, end, duration = c.loc[ok], start[ok], end[ok], duration[ok]
            n_keep += len(c)
            member = c.member_casual.eq('member'); electric = c.rideable_type.eq('electric_bike')
            classic = c.rideable_type.eq('classic_bike'); short = duration < 10
            totals.update({'retained': len(c), 'sum_min': float(duration.sum()),
                           'sum_square_min': float((duration**2).sum()), 'gt20': int((duration > 20).sum()),
                           'member': int(member.sum()), 'member_gt20': int((member & (duration > 20)).sum()),
                           'gt25': int((duration > 25).sum()), 'member_gt25': int((member & (duration > 25)).sum()),
                           'electric': int(electric.sum()), 'electric_min': float(duration[electric].sum()),
                           'classic': int(classic.sum()), 'classic_min': float(duration[classic].sum()),
                           'lt10': int(short.sum()), 'lt10_electric': int((short & electric).sum()),
                           'lt10_classic': int((short & classic).sum()), 'zero_duration': int((duration == 0).sum()),
                           'missing_origin': int(c.start_station_id.isna().sum()),
                           'missing_destination': int(c.end_station_id.isna().sum()),
                           'starts_before_august': int((start < '2026-08-01').sum()),
                           'ends_outside_august': int((end.dt.to_period('M') != '2026-08').sum())})
            hist += np.histogram(duration, bins=np.arange(0, 182, 2))[0]
            # Filter each pickup and return by its own local timestamp.
            for side, times, delta in [('start', start, -1), ('end', end, 1)]:
                ids, names = c[f'{side}_station_id'], c[f'{side}_station_name']
                name_votes.update(pd.DataFrame({'id': ids, 'name': names}).value_counts().to_dict())
                weekdays = (times.dt.to_period('M') == '2026-08') & (times.dt.dayofweek < 5)
                endpoint_counts[side].append(count_endpoints(ids, times, weekdays))
                hour = times.dt.hour
                peak = weekdays & hour.between(6, 21) & ids.isin(STATIONS)
                events.append(pd.DataFrame({'station_id': ids[peak], 'time': times[peak], 'delta': delta}))
            # Reference coordinates only help identify a station at a witnessed pickup.
            # Use the most frequent rounded return coordinate for that ID in this chunk.
            coords = c[['end_station_id', 'end_lat', 'end_lng']].dropna().copy()
            coords = coords[coords.end_lat.between(40.45, 40.95) & coords.end_lng.between(-74.3, -73.65)]
            common = coords.round({'end_lat': 4, 'end_lng': 4}).value_counts()
            for (sid, lat, lon), count in common.items():
                if count > locations.get(sid, (0,))[0]:
                    locations[sid] = (int(count), float(lat), float(lon))
            route_ok = (start >= '2026-08-01') & (start < '2026-09-01') & c.start_station_id.notna() & c.end_station_id.notna()
            rc, rs, re = c.loc[route_ok], start[route_ok], end[route_ok]
            for col in ('start_station_id', 'end_station_id'):
                for sid in rc[col].unique():
                    if sid not in codebook:
                        codebook[sid] = len(codebook)
            # Separate weekday and weekend departure patterns into five time bands each.
            band = np.searchsorted([7, 10, 16, 19], rs.dt.hour, side='right') + 5 * (rs.dt.dayofweek >= 5)
            types = rc.rideable_type.map({'electric_bike': 1, 'classic_bike': 2}).fillna(0)
            packets.append((rc.start_station_id.map(codebook).to_numpy(np.int32),
                            rc.end_station_id.map(codebook).to_numpy(np.int32), np.asarray(band, dtype=np.int8),
                            types.to_numpy(np.int8), rs.dt.day.to_numpy(np.int8), re.dt.day.to_numpy(np.int8)))
        manifest.append({'file': file.name.removesuffix('.gz'), 'raw': n_raw, 'retained': n_keep})
    unique_count = len(np.unique(np.concatenate(ride_ids)))
    totals['duplicate_ride_ids'] = totals['raw'] - unique_count
    if totals['duplicate_ride_ids']:
        raise ValueError(f"{totals['duplicate_ride_ids']} repeated IDs. Review before estimating the model.")
    del ride_ids
    winners = {}
    for (sid, name), count in name_votes.most_common():
        winners.setdefault(sid, name)
    station_meta = sorted([{'id': sid, 'name': winners.get(sid, sid),
                            'coords': list(locations[sid][1:]) if sid in locations else None} for sid in codebook],
                          key=lambda item: codebook[item['id']])
    save_json(work / 'station_catalog.json', station_meta)
    codes = [np.concatenate(pieces) for pieces in zip(*packets)]
    np.savez(work / 'routes.npz', origin=codes[0], dest=codes[1], context=codes[2], bike=codes[3],
             start_day=codes[4], end_day=codes[5])
    totals['route_eligible'] = len(codes[0]); totals['columns'] = len(schema)
    n = totals['retained']; mean = totals['sum_min'] / n
    totals['mean_min'] = mean; totals['variance_min2'] = totals['sum_square_min'] / n - mean**2
    totals['sample_variance_min2'] = totals['variance_min2'] * n / (n - 1)
    pd.DataFrame(manifest).to_csv(results / 'file_counts.csv', index=False)
    save_json(results / 'warmup.json', dict(totals))
    pd.DataFrame({'left_min': np.arange(0,180,2), 'right_min': np.arange(2,182,2), 'rides': hist}).to_csv(results / 'duration_histogram.csv', index=False)
    ranking = rank_stations(endpoint_counts['start'], endpoint_counts['end'], name_votes)
    ranking.to_csv(results / 'station_ranking.csv', index=False)
    top_ten = ranking.head(10).assign(selected=lambda t: t.name.isin(STATIONS.values()))
    top_ten.to_csv(results / 'top10_station_selection.csv', index=False)
    pd.concat(events, ignore_index=True).sort_values(['station_id','time','delta']).to_csv(work / 'events.csv', index=False)
    assert int(hist.sum()) == n and totals['negative'] + totals['over_180'] + totals['invalid_timestamp'] + n == totals['raw']
    print(f'Cleaned {n:,} rides. {len(codes[0]):,} have an August pickup and both station IDs.', flush=True)
