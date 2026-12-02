"""Exact 20-site subset comparison, with direct scoring on frozen 2025 labels."""
import itertools
from functools import lru_cache
import numpy as np
import pandas as pd
from report import O,read,episodes,fixed,metrics,SEASONS,save_plot,plt

SITES=sorted(read('industrial_site_scores').site)
@lru_cache(maxsize=2)
def masks(k):
    # combinations iterate in ascending site-ID lexicographic order.
    return np.fromiter((sum(1<<i for i in c) for c in itertools.combinations(range(len(SITES)),k)),dtype=np.int32)
def group_table(events,candidates):
    ids=sorted(set.union(*events.ids))
    compact=np.zeros(len(candidates),dtype=np.int32)
    for j,site in enumerate(ids):
        compact |= ((candidates>>SITES.index(site))&1)<<j
    codes={s:1<<i for i,s in enumerate(ids)}
    patterns=[sum(codes[s] for s in d) for d in events.ids]
    miss=np.bincount(patterns,weights=events.fit_weight,minlength=1<<len(ids))
    # Subset sums yield the mass missed by every possible active roster.
    for j in range(len(ids)):
        blocks=miss.reshape(-1,2,1<<j)
        blocks[:,1,:]+=blocks[:,0,:]
    total=miss[-1]
    covered=total-miss[::-1]
    worst=covered[compact].copy()
    for j in range(len(ids)):
        worst=np.minimum(worst,covered[compact & ~(1<<j)])
    return covered[compact],worst/total
def choose(events,k,strength):
    candidates=masks(k)
    events=events.assign(fit_weight=events.weight*(1+strength*events.industrial_score))
    pooled=np.zeros(len(candidates)); worst=np.ones(len(candidates))
    for _,group in events.groupby(['region','group_year']):
        group_cover,group_worst=group_table(group,candidates)
        pooled+=group_cover
        worst=np.minimum(worst,group_worst)
    pooled/=events.fit_weight.sum()
    best=pooled.max()
    feasible=pooled >= .9*best-1e-10
    robust=feasible & (worst>=worst[feasible].max()-1e-9)
    outputs={}
    for obj,ok in [('pooled',pooled>=best-1e-9),('outage_robust',robust & (pooled>=pooled[robust].max()-1e-9))]:
        mask=candidates[np.flatnonzero(ok)[0]]
        outputs[obj]={s for i,s in enumerate(SITES) if mask & (1<<i)}
    return outputs
def fit(train,k,strength,dep):
    schedules={'pooled':{},'outage_robust':{}}
    for t in (['annual'] if dep=='fixed' else SEASONS):
        group=train if t=='annual' else train.loc[train.season==t]
        picks=choose(group.assign(group_year=group.season_year if t=='DJF' else group.year),k,strength)
        for obj,ids in picks.items():
            schedules[obj].update(fixed(ids) if t=='annual' else {t:ids})
    return schedules
def changes(s):
    return sum(len(s[t]-s[SEASONS[i-1]]) for i,t in enumerate(SEASONS))
def run():
    train=episodes('industrial_training_episodes'); test=episodes('industrial_evaluation_episodes')
    rows=[]
    settings=[(k,0,dep) for k in (3,6,9,12,15,18) for dep in ['fixed','seasonal']]
    settings.extend((9,w,'seasonal') for w in (.5,1,2))
    for k,w,dep in settings:
        for obj,s in fit(train,k,w,dep).items():
            rows.append(dict(k=k,multiplier=w,schedule=dep,objective=obj,replacements=changes(s),
                             selected_by_season=' | '.join(';'.join(sorted(s[t])) for t in SEASONS),**metrics(test,s)))
    results=pd.DataFrame(rows)
    results.to_csv(O/'experiments.csv',index=False)
    ref=pd.read_csv(O/'consolidated_results.csv').query("test_year==2025 and method=='MILP'")
    for r in ref.itertuples():
        match=results.query('k==9 and schedule==@r.schedule and objective==@r.objective').loc[lambda f:f.multiplier==(1 if r.weights=='industrial' else 0)].iloc[0]
        np.testing.assert_allclose([match.online_pct,match.worst_outage_pct,match.priority_pct],[r.online_pct,r.worst_outage_pct,r.priority_pct],atol=1e-8)
    fig,axes=plt.subplots(1,2,figsize=(9,4),sharex=True)
    for (dep,obj),g in results.query('multiplier==0').groupby(['schedule','objective']):
        for ax,col in zip(axes,['online_pct','worst_outage_pct']):
            ax.plot(g.k,g[col],marker='o',linestyle='-' if dep=='seasonal' else '--',color='#00776e' if obj=='pooled' else '#a85a26',label=dep+' '+('statewide' if obj=='pooled' else 'outage-aware'))
            ax.set(xticks=[3,6,9,12,15,18],xlabel='Active monitors',ylim=(-2,102))
    axes[0].set_ylabel('Weighted coverage (%)');axes[0].set_title('Statewide, all online');axes[1].set_title('Worst region, one outage');axes[0].legend(fontsize=8)
    save_plot('budget_sweep')
if __name__=='__main__':
    run()
