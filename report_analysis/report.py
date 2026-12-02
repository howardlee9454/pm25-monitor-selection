"""Rebuild report evidence from archived labels and certified selections."""
from pathlib import Path
from math import fsum
import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

I = Path(__file__).resolve().parent / 'inputs'
O = Path(os.environ.get('PM25_REPORT_OUTPUT_DIR', I.parent / 'outputs'))
O.mkdir(parents=True, exist_ok=True)
SEASONS = ['DJF','MAM','JJA','SON']
def read(name):
    return pd.read_csv(I / (name+'.csv'),float_precision='round_trip')
def episodes(name):
    frame=read(name).query('scored').copy()
    frame['ids']=frame.detectors.str.split(';').map(set)
    return frame
def fixed(ids):
    return {season:set(ids) for season in SEASONS}
def roster(frame):
    return {r.season:set(r.selected_sites.split(';')) for r in frame.itertuples()}
def metrics(frame,schedule):
    hits=[r.ids & schedule[r.season] for r in frame.itertuples()]
    weights=frame.weight.to_numpy()
    caught=np.array(list(map(bool,hits)))
    out={'online_pct':100*np.average(caught,weights=weights)}
    worst=100.
    for region in frame.region.unique():
        group=frame.region.eq(region).to_numpy()
        for site in set.union(*schedule.values()):
            survives=np.array([bool(h-{site}) for h in hits])
            worst=min(worst,100*np.average(survives[group],weights=weights[group]))
    out['worst_outage_pct']=worst
    if 'high_proximity' in frame:
        high=frame.high_proximity.to_numpy()
        out.update(priority_caught=int(caught[high].sum()),priority_total=int(high.sum()),
                   priority_pct=100*np.average(caught[high],weights=weights[high]))
    return out
def greedy(frame,sites,k):
    remaining=frame
    picks=[]
    for _ in range(k):
        gains={s:fsum(remaining.loc[remaining.ids.map(lambda d:s in d),'weight']) for s in sorted(set(sites)-set(picks))}
        new=max(gains,key=gains.get)
        picks.append(new)
        remaining=remaining.loc[~remaining.ids.map(lambda d:new in d)]
    return picks
def save_plot(name):
    plt.tight_layout()
    plt.savefig(O/(name+'.pdf'),bbox_inches='tight')
    plt.savefig(O/(name+'.png'),dpi=200,bbox_inches='tight')
    plt.close()
def run():
    choices=read('yearly_selections')
    refs=read('yearly_comparison')
    fits=read('seasonal_fits').query("window=='long'")
    train=episodes('industrial_training_episodes')
    test=episodes('industrial_evaluation_episodes')
    sites=sorted(read('industrial_site_scores').site)
    rows=[]
    rosters=[]
    def add(year,training,objective,method,weights,deployment,schedule,events):
        size=len(set.union(*schedule.values()))
        assert all(len(s)==9 for s in schedule.values())
        identity=dict(test_year=year,training=training,objective=objective,method=method,weights=weights,schedule=deployment)
        row=dict(**identity,episodes=len(events),distinct_sites=size,**metrics(events,schedule))
        rows.append(row)
        for season,ids in schedule.items():
            rosters.extend(dict(**identity,season=season,site=s) for s in sorted(ids))
        return row
    for (year,obj,dep),group in choices.groupby(['evaluation_year','objective','schedule']):
        e=test if year==2025 else episodes('evaluation_'+str(year))
        row=add(year,'2020–'+str(year-1),obj,'MILP','standard',dep,roster(group),e)
        ref=refs.query('evaluation_year==@year and objective==@obj').iloc[0]
        np.testing.assert_allclose([row['online_pct'],row['worst_outage_pct']],[ref[dep+'_online_pct'],ref[dep+'_worst_outage_pct']],atol=1e-8)
    industrial=roster(read('industrial_fits').query("arm=='industrial'"))
    industrial_result=add(2025,'2020–2024','pooled','MILP','industrial','seasonal',industrial,test)
    ref=read('industrial_results').query("arm=='industrial'").iloc[0]
    np.testing.assert_allclose([industrial_result[k] for k in ['online_pct','worst_outage_pct','priority_pct']],100*ref[['pooled_coverage','worst_outage_coverage','high_proximity_coverage']].astype(float))
    match=[]
    for method in ['Greedy','MILP']:
        for dep in ['fixed','seasonal']:
            schedule={}
            for season in SEASONS:
                period='annual' if dep=='fixed' else season
                subset=train if dep=='fixed' else train.query('season==@season')
                fit=fits.query("objective=='pooled' and period==@period").iloc[0]
                chosen=greedy(subset,sites,9) if method=='Greedy' else fit.selected_sites.split(';')
                schedule[season]=set(chosen)
                if method=='MILP':
                    attained=np.average(subset.ids.map(lambda d:bool(d & set(chosen))),weights=subset.weight)
                    assert fit.certified and abs(attained-fit.upper_bound)<1e-7
            if method=='Greedy':
                add(2025,'2020–2024','pooled',method,'standard',dep,schedule,test)
            online=100*np.average([bool(r.ids & schedule[r.season]) for r in train.itertuples()],weights=train.weight)
            match.append(dict(schedule=dep,method=method,train_pct=online,**metrics(test,schedule)))
    pd.DataFrame(match).to_csv(O/'matched_algorithms.csv',index=False)
    detail=pd.DataFrame(rows)
    detail.to_csv(O/'consolidated_results.csv',index=False)
    tidy=pd.DataFrame(rosters)
    tidy.to_csv(O/'rosters.csv',index=False)
    d=detail.query("test_year==2025 and method=='MILP'").copy()
    d['model']=d.schedule+' '+d.objective.replace({'pooled':'statewide','outage_robust':'outage-aware'})+np.where(d.weights=='industrial',' + industry','')
    d.set_index('model')[['online_pct','worst_outage_pct','priority_pct']].rename(columns={'online_pct':'Statewide','worst_outage_pct':'Worst outage','priority_pct':'Industrial priority'}).plot.barh(figsize=(9,4.8),color=['#536f83','#00776e','#d79043'])
    plt.xlabel('Weighted coverage in 2025 (%)');plt.ylabel('');save_plot('coverage_2025')
    refs.pivot(index='evaluation_year',columns='objective',values='worst_outage_difference_pp').rename(columns={'pooled':'Statewide','outage_robust':'Outage-aware'}).plot.bar(color=['#00776e','#536f83'],rot=0)
    plt.axhline(0,color='black',lw=.8);plt.xlabel('Evaluation year');plt.ylabel('Seasonal minus fixed outage coverage (pp)');save_plot('rotation_by_year')
    base=roster(read('industrial_fits').query("arm=='baseline'"))
    selected=np.array([[int(s in base[t])+2*int(s in industrial[t]) for t in SEASONS] for s in sites])
    from matplotlib.colors import ListedColormap
    fig,ax=plt.subplots(figsize=(6,6.4));ax.imshow(selected,aspect='auto',vmin=0,vmax=3,cmap=ListedColormap(['#eeeeea','#657e97','#d79043','#00776e']))
    ax.set(xticks=range(4),xticklabels=SEASONS,yticks=range(len(sites)),yticklabels=sites,title='Seasonal statewide rosters in 2025')
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=c,label=l) for c,l in [('#657e97','Standard only'),('#d79043','Industrial only'),('#00776e','Both')]],loc='upper center',bbox_to_anchor=(.5,-.06),ncol=3,fontsize=8);save_plot('industrial_rosters')
if __name__=='__main__':
    run()
