import pandas as pd,numpy as np,json,yaml
from multiprocessing import Pool
from intraday_rules import *
from stockalerts import fundamentals as fa
m5=pd.read_parquet('data/m5.parquet'); m5['ts']=m5.ts.dt.tz_convert('America/New_York')
m5=m5[m5.Volume.notna()]
d1=pd.read_parquet('data/d1.parquet'); d1=d1[d1.ts>='2024-06-01']
G={t:g for t,g in m5.groupby('ticker')}; Dd={t:g for t,g in d1.groupby('ticker')}
def f(t):
    o=features(G[t],Dd[t]); o['ticker']=t
    return t,o
if __name__=='__main__':
    ts=[t for t in G if t in Dd and t not in('^VIX',) and len(G[t])>2000]
    with Pool(4) as p: F=dict(p.imap_unordered(f,ts,chunksize=8))
    pd.to_pickle(F,'F.pkl')
    info=json.load(open('data/info.json')); fs={t:fa.analyze(i).score for t,i in info.items()}
    print('FUND',fs)
    def stats(T):
        dm=T.groupby('day')[['R','ret']].agg(['sum','count']); 
        r=T.R; g=T.groupby('day').R.sum(); n=T.groupby('day').R.count(); m=r.mean()
        se=np.sqrt(((g-m*n)**2).sum())/n.sum()
        return f"n={len(T)} days={T.day.nunique()} win(target)={np.mean(T.why=='target'):.1%} stop={np.mean(T.why=='stop'):.1%} avgR={m:+.3f} t={m/se:+.2f} ret={T.ret.mean()*1e4:+.1f}bp medrisk={T.riskpct.median():.2%}"
    win=lambda o:(o.minute>=15)&(o.minute<=360)
    for cost in(0,2,5):
        W=pd.concat([simulate(F[t],win(F[t])&(F[t].rvol>=1.3)&(.65*F[t].tech+.35*fs[t]>=70)&(fs[t]>=50),cost_bps=cost).assign(t=t) for t in fs])
        print('WATCHLIST cost/side',cost,stats(W))
    A=pd.concat([simulate(F[t],win(F[t])&(F[t].rvol>=1.3)&(F[t].tech>=60),cost_bps=0).assign(t=t,tech=lambda T:F[t].tech.values[T.i]) for t in ts])
    print('ALL500 tech>=60 cost0',stats(A)); 
    A['b']=pd.cut(A.tech,[0,64,69,74,79,100]); 
    for b,g in A.groupby('b',observed=True): print('  tech',b,stats(g))
    A.to_pickle('A.pkl')
