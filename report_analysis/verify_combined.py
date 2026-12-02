"""Cross-check the new industrial/outage-aware arm with the original MILP solver."""
import sys
from dataclasses import replace
import pandas as pd
from report import I, O, SEASONS, episodes

sys.path.insert(0, str(I.parent / 'source' / 'archived_solver'))
from statewide_seasonal import combine_detector_patterns,expected_groups
from statewide_compare import data_from_episodes,optimize
from statewide_validate import certified

def run():
    results=pd.read_csv(O/'experiments.csv')
    expected=results.query("k==9 and multiplier==1 and objective=='outage_robust' and schedule=='seasonal'").iloc[0].selected_by_season.split(' | ')
    train=episodes('industrial_training_episodes')
    candidates = pd.read_csv(I / 'training_sites.csv')
    for season,roster in zip(SEASONS,expected):
        events=train.loc[train.season==season].copy()
        if season=='DJF':
            events.year=events.season_year
        groups=[g for g in expected_groups(range(2020,2025),season) if ((events.region==g[0]) & (events.year==g[1])).any()]
        raw=data_from_episodes(candidates,events,groups)
        data=combine_detector_patterns(replace(raw,weights=raw.weights*(1+events.industrial_score.to_numpy())))
        _,pooled=optimize(data,9,120)
        selected,robust=optimize(data,9,120,robust=True,pooled_floor=.9*pooled['primary']['objective'])
        assert certified(pooled) and certified(robust) and robust['tiebreaks_certified']
        assert ';'.join(selected)==roster,season
    print('All four combined-model rosters matched certified HiGHS solutions.')
if __name__=='__main__':
    run()
