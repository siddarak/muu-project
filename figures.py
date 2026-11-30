"""Draw report figures from trip summaries, station readings and model results."""
import os
from pathlib import Path
import tempfile

os.environ.setdefault('MPLCONFIGDIR',str(Path(tempfile.gettempdir())/'orie5530-mpl'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import PowerNorm
from matplotlib.ticker import PercentFormatter
import numpy as np
import pandas as pd

LABELS={'6233.04':'Pier 61','6492.08':'9 Ave & W 33 St','6331.01':'W 31 St & 7 Ave'}
TEAL,ORANGE,BLUE='#00766f','#ae4625','#345e8c'
INK='#182f36'


def transition_figure(matrices):
    """Draw the full five-minute distributions. Each horizontal row sums to one."""
    fig, axes = plt.subplots(2, 3, figsize=(8.2, 4.4), layout='constrained')
    scale = PowerNorm(gamma=0.5, vmin=0, vmax=1)
    for col, (sid, label) in enumerate(LABELS.items()):
        for row, block in enumerate(('DAY', 'EVENING')):
            ax = axes[row, col]
            matrix = matrices[sid, block]
            last = len(matrix) - 1
            image = ax.imshow(matrix, origin='lower', interpolation='nearest', cmap='Blues', norm=scale)
            ax.set(xticks=[0, last//2, last], yticks=[0, last//2, last])
            ax.grid(False)
            if row == 0:
                ax.set_title(label)
            else:
                ax.set_xlabel('Bikes five minutes later')
            if col == 0:
                ax.set_ylabel(block.title() + '\nCurrent bikes')
    colorbar = fig.colorbar(image, ax=axes, ticks=[0, .05, .2, .5, 1], shrink=.85)
    colorbar.ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    colorbar.set_label('Transition probability')
    return fig


def shift_figure(samples, capacities):
    """Show the first four simulated eight-hour shifts at each station and block."""
    fig, axes = plt.subplots(3, 2, figsize=(8, 4.3), layout='constrained', sharex=True)
    for row, (sid, label) in enumerate(LABELS.items()):
        for col, block in enumerate(('DAY', 'EVENING')):
            ax = axes[row, col]
            paths = samples[(samples.station_id == sid) & (samples.block == block)]
            for (_, path), color in zip(paths.groupby('run'), [TEAL, ORANGE, BLUE, '#795177']):
                ax.step(path.minutes, path.bikes, where='post', color=color, alpha=.88, linewidth=1.1)
            cap = capacities[sid]
            ax.set(xlim=(0,480), ylim=(0,cap), yticks=[0,cap//2,cap], xticks=[0,120,240,360,480],
                   title=f'{label}   {block.title()}')
    fig.supylabel('Rentable bikes', fontsize=9)
    fig.supxlabel('Minutes after the start of the block', fontsize=9)
    return fig


def draw(root):
    f=root/'report'/'figures'; f.mkdir(exist_ok=True); r=root/'results'
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.spines.top':False,
             'axes.spines.right':False,'axes.edgecolor':'#9caaa7','xtick.color':INK,'ytick.color':INK,
             'text.color':INK,'axes.labelcolor':INK,'axes.titlesize':10,'axes.labelsize':9,
             'axes.grid':True,'grid.color':'#dbe3df','grid.alpha':0.8,'axes.axisbelow':True,
             'lines.linewidth':1.8,'figure.dpi':160,'savefig.dpi':185})
    def save(fig,name):
        fig.savefig(f/name,facecolor='white'); plt.close(fig)
    obs=pd.read_csv(root/'input/august_status.csv',dtype={'station_id':str},parse_dates=['local_time'])
    valid=(obs.poll_age_s.between(0,180) & obs.report_age_s.between(0,300)
           & obs[['is_installed','is_renting','is_returning']].eq(1).all(axis=1)
           & obs.num_bikes_available.between(0,obs.api_capacity))
    obs=obs[valid].copy(); obs['minute']=obs.local_time.dt.hour*60+obs.local_time.dt.minute
    fig,ax=plt.subplots(figsize=(8.0,2.35),layout='constrained')
    for (sid,label),color in zip(LABELS.items(),[TEAL,ORANGE,BLUE]):
        # Each point is the median available count across weekdays at that local time.
        g=obs[obs.station_id==sid].groupby('minute').num_bikes_available.median()
        ax.plot(g.index,g.values,label=label,color=color,linewidth=2.4)
    ax.axvline(840, color=INK, ls='--', lw=1)
    ticks=np.arange(360,1321,120); ax.set(xticks=ticks,xticklabels=[f'{t//60}:{t%60:02d}' for t in ticks],ylabel='Available bikes',xlim=(360,1320),ylim=(0,None))
    ax.legend(loc='upper left',ncol=3,frameon=False,fontsize=8);save(fig,'observed_mornings.png')
    hist=pd.read_csv(r/'duration_histogram.csv')
    import json
    mean=json.loads((r/'warmup.json').read_text())['mean_min']
    fig,axs=plt.subplots(1,2,width_ratios=(1.8,1),figsize=(8,2.55),layout='constrained',sharey=True)
    for ax,limit,title in zip(axs,[180,40],['All retained rides','Detail of the first 40 minutes']):
        ax.bar(hist.left_min,hist.rides/1000,width=2,align='edge',color=TEAL,edgecolor='white',linewidth=.3)
        ax.axvline(mean,color=ORANGE,lw=1.7,ls='--',label=f'Mean {mean:.1f} min');ax.set(xlim=(0,limit),xlabel='Duration (minutes)',title=title)
    axs[0].set(xticks=np.arange(0,181,30),ylabel='Rides (thousands)');axs[0].legend(frameon=False,loc='upper right');save(fig,'ride_durations.png')
    matrices = {(sid, block): pd.read_csv(r/'matrices'/f'{sid}_{block}.csv', index_col=0).to_numpy()
                for sid in LABELS for block in ('DAY', 'EVENING')}
    save(transition_figure(matrices), 'transition_matrices.png')
    dist=pd.read_csv(r/'stationary.csv',dtype={'station_id':str})
    fig,axs=plt.subplots(1,3,figsize=(8,2.15),layout='constrained',sharey=True)
    for ax,(sid,label) in zip(axs,LABELS.items()):
        for block,color in [('DAY',TEAL),('EVENING',ORANGE)]:
            g=dist[(dist.station_id==sid)&(dist.block==block)];ax.plot(g.bikes,g.probability,label=block.title(),color=color)
        ax.set(title=label,xlabel='Available bikes',xlim=(0,g.bikes.max()),ylim=(0,dist.probability.max()*1.08));ax.yaxis.set_major_formatter(PercentFormatter(1,decimals=0))
    axs[0].set_ylabel('Stationary probability');axs[-1].legend(frameon=False,fontsize=8);save(fig,'stationary.png')
    s = pd.read_csv(r/'station_summary.csv', dtype={'station_id':str})
    capacities = dict(zip(s.station_id, s.capacity))
    samples = pd.read_csv(r/'sample_paths.csv', dtype={'station_id':str})
    save(shift_figure(samples, capacities), 'simulated_paths.png')
