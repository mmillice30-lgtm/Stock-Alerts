import pandas as pd,numpy as np,time
d=pd.read_parquet('data/d1.parquet'); d=d[(d.ts>='2003-01-01')&~d.ticker.isin(['^VIX','QQQ'])]
d['ts']=pd.to_datetime(d.ts).dt.tz_localize(None).dt.normalize()
k=d['Adj Close']/d.Close
P={c:(d[c]*k if c not in('Volume',) else d[c]) for c in('Open','High','Low','Close','Volume')}
def pv(s): return pd.DataFrame({'ts':d.ts,'t':d.ticker,'v':s}).pivot(index='ts',columns='t',values='v').astype('float32')
O,H,L,C,V=(pv(P[c]) for c in('Open','High','Low','Close','Volume')); raw=pv(d.Close)
spy=C.pop('SPY'); cols=C.columns; O,H,L,V,raw=(x[cols] for x in(O,H,L,V,raw))
con=pd.read_csv('data/constituents.csv'); con['t']=con.Symbol.str.replace('.','-'); add=pd.to_datetime(con.set_index('t')['Date added'],errors='coerce').reindex(cols)
sec=con.set_index('t')['GICS Sector'].reindex(cols)
mem=pd.DataFrame(C.index.values[:,None]>=add.values[None,:],index=C.index,columns=cols)&C.notna()
r=C.pct_change(fill_method=None)
F={}
F['mom12_1']=C.shift(21)/C.shift(252)-1
F['mom6_1']=C.shift(21)/C.shift(126)-1
F['hi52']=C/H.rolling(252).max()
F['trend200']=C/C.rolling(200).mean()-1
F['rev5']=-(C/C.shift(5)-1)
F['rev21']=-(C/C.shift(21)-1)
g=r.clip(lower=0).ewm(alpha=.5).mean(); l=(-r.clip(upper=0)).ewm(alpha=.5).mean(); F['rsi2_low']=-(100-100/(1+g/l))
F['lowvol']=-r.rolling(60).std()
F['lowmax']=-r.rolling(21).max()
F['volspike']=V/V.rolling(20).mean()
# sec fundamentals, known only after the filing date
s=pd.read_parquet('data/sec.parquet'); s['start']=pd.to_datetime(s.start); s['end']=pd.to_datetime(s.end); s['filed']=pd.to_datetime(s.filed)
s['days']=(s.end-s.start).dt.days
M={'Revenues':'rev','RevenueFromContractWithCustomerExcludingAssessedTax':'rev','SalesRevenueNet':'rev','GrossProfit':'gp','NetIncomeLoss':'ni','OperatingIncomeLoss':'oi','Assets':'at','StockholdersEquity':'eq','NetCashProvidedByUsedInOperatingActivities':'cfo'}
s['m']=s.concept.map(M); s=s[s.m.notna()&s.ticker.isin(cols)]
def asof(x):  # latest period known at each date
    x=x.sort_values(['filed','end']); x=x[x.end>=x.groupby('ticker').end.cummax()]
    x=x.drop_duplicates(['ticker','filed'],keep='last')
    p=x.pivot(index='filed',columns='ticker',values='v').reindex(columns=cols)
    ix=p.index.union(C.index); return p.reindex(ix).ffill(limit=400).reindex(C.index).shift(1)
def ann(m): # trailing-12-month: annual filings or annual + ytd - prior ytd is complex; use quarters where present
    q=s[(s.m==m)&s.days.between(80,100)].sort_values('filed').drop_duplicates(['ticker','end'],keep='first')
    a=s[(s.m==m)&s.days.between(350,380)].sort_values('filed').drop_duplicates(['ticker','end'],keep='first')
    return q,a
def annual(m,lag=0):
    a=ann(m)[1].sort_values(['ticker','end']).copy(); a['v']=a.groupby('ticker').val.shift(lag); return asof(a[a.v.notna()][['ticker','end','filed','v']])
inst=lambda m,lag=0:(lambda a:asof(a.assign(v=a.groupby('ticker').val.shift(lag)).dropna(subset=['v'])[['ticker','end','filed','v']]))(s[(s.m==m)&s.days.isna()].sort_values('filed').drop_duplicates(['ticker','end'],keep='first').sort_values(['ticker','end']))
at=inst('at'); eq=inst('eq'); ni=annual('ni'); cfo=annual('cfo'); rev=annual('rev'); gp=annual('gp'); oi=annual('oi')
F['roa']=ni/at; F['oper_prof']=oi/at; F['gross_prof']=gp/at; F['accruals_low']=-(ni-cfo)/at; F['roe']=ni/eq.where(eq>0)
F['rev_growth']=rev/annual('rev',1)-1; F['margin']=ni/rev; F['asset_growth_low']=-(annual('at') if 0 else at/inst('at',4)-1); F['low_debt']=eq/at
q=ann('ni')[0].sort_values(['ticker','end']).copy(); dq=q.val-q.groupby('ticker').val.shift(4); q['v']=dq/dq.groupby(q.ticker).transform(lambda x:x.shift(1).rolling(8,min_periods=4).std()); 
F['sue']=asof(q.dropna(subset=['v'])[['ticker','end','filed','v']])
F={k:v.where(mem).replace([np.inf,-np.inf],np.nan).astype('float32') for k,v in F.items()}
pd.to_pickle(dict(F=F,O=O,H=H,L=L,C=C,V=V,mem=mem,spy=spy,sec=sec),'daily.pkl')
per={'2005-15':('2005','2015-12-31'),'2016-20':('2016','2020-12-31'),'2021-26':('2021','2026-12-31')}
fw={h:(C.shift(-1-h)/O.shift(-1)-1).where(mem) for h in(5,21)}
step=C.index[::5]
print('avg stocks',mem.loc['2010'].sum(axis=1).mean(),mem.loc['2024'].sum(axis=1).mean())
print(f"{'IC (rank corr, weekly)':18}",*[f'{p}/{h}d' .rjust(15) for h in(5,21) for p in per])
for k,f in F.items():
    out=[]
    for h in(5,21):
        ic=f.loc[step].rank(axis=1).corrwith(fw[h].loc[step].rank(axis=1).where(f.loc[step].notna()),axis=1)
        for a,b in per.values():
            z=ic[a:b].dropna(); eff=len(z)/max(1,h/5); out.append(f"{z.mean():+.3f}({z.mean()/z.std()*eff**.5:+.1f})".rjust(15) if len(z)>20 else 'n/a'.rjust(15))
    print(f'{k:18}',*out)
