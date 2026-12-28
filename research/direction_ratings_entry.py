"""Does the open-to-close rating survive buying later in the day? Needs H.pkl, X.pkl and F.pkl."""
from rating_common import *
lag=lambda f:f.shift(1); s=(ATR.shift(1)/prev)
fd={'gap':R((O/prev-1)/s),'rev5':R(lag(F['rev5'])),'oc1':R(lag(C/O-1)),'on1':R(lag(O/prev-1)),'oc20':R(lag((C/O-1).rolling(20).mean())),'on20':R(lag((O/prev-1).rolling(20).mean())),'oc250':R(lag((C/O-1).rolling(250).mean())),'on250':R(lag((O/prev-1).rolling(250).mean())),'roe':R(lag(F['roe']))}
fs=list(fd); X=stack(fd,C/O-1,np.arange(300,len(C),1)); yr=pd.DatetimeIndex(X.d)
tr=X[yr<='2020-12-31']; t=tr.y-tr.groupby('d').y.transform('mean'); m=Ridge(alpha=len(tr)*.02).fit(tr[fs],t.clip(*t.quantile([.01,.99])))
A=stack(fd,C/O-1,np.arange(len(C)-800,len(C))); mm=(mem&(C/O-1).notna()).iloc[-800:].values; A['ticker']=np.tile(C.columns.values,(800,1))[mm]; A['p']=m.predict(A[fs])
import sys
def out(z,nm):
    z['q']=pd.cut(z.groupby('d').p.rank(pct=True)*100,[0,10,20,40,60,80,90,100],labels=False); z['e']=z.y-z.groupby('d').y.transform('mean')
    dd=z.pivot_table(index='d',columns='q',values='e'); top=dd[6]; sp=dd[6]-dd[0]; g=z.groupby('q'); tt=lambda x:x.mean()/x.std()*len(x)**.5
    print(f'{nm:22} days {len(dd)} win>4bp',((g.y.apply(lambda v:(v>.0004).mean()))*100).round(1).tolist(),'avg bp',(g.y.mean()*1e4).round(1).tolist(),'top vs peers t=%.1f top-bottom t=%.1f'%(tt(top),tt(sp)))
out(A.copy(),'open->close 2023-26')
h=pd.read_pickle('H.pkl')[['ticker','day','n','no','last','Close','dopen','atrp','spyrs','vw']]
for n in(0,1,2,3):
    k=h[h.n==n]; z=A.drop(columns='y').merge(k,left_on=['ticker','d'],right_on=['ticker','day']); z['y']=z['last']/z.no-1; out(z,f'entry hour bar {n} 24-26')
    z['p2']=(z.Close/z.dopen-1)/z.atrp; z['p']=z.groupby('d').p.rank(pct=True)-z.groupby('d').p2.rank(pct=True); out(z,'   + buy weak-so-far')
f5=pd.read_pickle('X.pkl')
m5=pd.read_pickle('F.pkl'); r=[]
for t,o in m5.items():
    if t in('SPY','QQQ'): continue
    last=o.groupby('day').price.last()
    for mi in(5,15,30):
        q=o[o.minute==mi]; r.append(pd.DataFrame({'ticker':t,'d':pd.to_datetime(q.day),'mi':mi,'y':last.reindex(q.day).values/q.next_open.values-1}))
r=pd.concat(r).dropna()
for mi in(5,15,30): out(A.drop(columns='y').merge(r[r.mi==mi],on=['ticker','d']),f'entry {mi} min, 56d')
