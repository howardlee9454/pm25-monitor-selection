"""Test cyclic seasonal replacement caps and alternative episode thresholds."""
import sys
import numpy as np
import pandas as pd
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix
from report import I,O,SEASONS,episodes,metrics,read
from experiments import SITES,changes,fit
sys.path.insert(0, str(I.parent / 'source' / 'archived_solver'))
from statewide_labels import extract_reference
from statewide_seasonal_inputs import with_season_year

def capped(train,cap):
    # One site decision and one entry indicator per season/site pair.
    n=4*len(SITES)
    pats=train.groupby(['season','detectors']).weight.sum()
    costs=np.r_[np.zeros(n*2),-pats.to_numpy()]
    rr=[];cc=[];vv=[];lo=[];hi=[]
    def constraint(coefficients,lower,upper):
        for j,v in coefficients.items():
            rr.append(len(lo));cc.append(j);vv.append(v)
        lo.append(lower);hi.append(upper)
    for i,t in enumerate(SEASONS):
        offset=i*len(SITES);previous=((i-1)%4)*len(SITES)
        constraint({offset+j:1 for j in range(len(SITES))},9,9)
        for j in range(len(SITES)):
            constraint({offset+j:1,previous+j:-1,n+offset+j:-1},-np.inf,0)
    constraint({j:1 for j in range(n,2*n)},-np.inf,cap)
    for j,(t,d) in enumerate(pats.index):
        start=SEASONS.index(t)*len(SITES)
        row={start+SITES.index(site):-1 for site in d.split(';')}
        row[2*n+j]=1
        constraint(row,-np.inf,0)
    mat=coo_matrix((vv,(rr,cc)),shape=(len(lo),len(costs))).tocsc()
    result=milp(costs,integrality=np.r_[np.ones(n),np.zeros(len(costs)-n)],bounds=Bounds(0,1),constraints=LinearConstraint(mat,lo,hi),options={'mip_rel_gap':0})
    assert result.success and result.mip_gap<1e-8
    schedule={t:{s for j,s in enumerate(SITES) if result.x[i*len(SITES)+j]>.5} for i,t in enumerate(SEASONS)}
    assert changes(schedule)<=cap and all(len(v)==9 for v in schedule.values())
    training=100*np.average([bool(r.ids & schedule[r.season]) for r in train.itertuples()],weights=train.weight)
    np.testing.assert_allclose(training,-100*result.fun/train.weight.sum())
    return schedule,training

def thresholds():
    assignments = pd.read_csv(I / 'training_sites.csv', index_col='site')
    history = pd.read_csv(I / 'historical_hourly.csv.gz', index_col=0, parse_dates=[0],
                          float_precision='round_trip')[SITES]
    test=pd.read_csv(I/'statewide_hourly_2025.csv.gz',index_col='utc',parse_dates=['utc']).reindex(columns=SITES)
    history=history.loc[history.index.year.isin(range(2020,2025))]
    rows=[]
    for quantile in (.90,.95,.975):
        frames=[]
        for panel,threshold_period in [(history,history),(test,history.loc[history.index.year>=2023])]:
            events,_=extract_reference(panel,threshold_period.quantile(quantile),assignments)
            events=with_season_year(events).query('scored').copy()
            events['ids']=events.detectors.str.split(';').map(set)
            events['industrial_score']=0.
            frames.append(events)
        training,evaluation=frames
        for dep in ['fixed','seasonal']:
            for obj,schedule in fit(training,9,0,dep).items():
                row=dict(quantile=quantile,schedule=dep,objective=obj,training_events=len(training),evaluation_events=len(evaluation),**metrics(evaluation,schedule))
                if quantile==.95:
                    ref=pd.read_csv(O/'consolidated_results.csv').query("test_year==2025 and method=='MILP' and weights=='standard' and schedule==@dep and objective==@obj").iloc[0]
                    assert (len(training),len(evaluation))==(1921,259)
                    np.testing.assert_allclose([row['online_pct'],row['worst_outage_pct']],[ref.online_pct,ref.worst_outage_pct],atol=1e-8)
                rows.append(row)
    pd.DataFrame(rows).to_csv(O/'threshold_sensitivity.csv',index=False)

if __name__=='__main__':
    train=episodes('industrial_training_episodes');test=episodes('industrial_evaluation_episodes')
    rows=[]
    for cap in (0,4,8,12):
        s,training=capped(train,cap)
        rows.append(dict(cap=cap,replacements=changes(s),training_pct=training,selected_by_season=' | '.join(';'.join(sorted(s[t])) for t in SEASONS),**metrics(test,s)))
    pd.DataFrame(rows).to_csv(O/'replacement_caps.csv',index=False)
    thresholds()
