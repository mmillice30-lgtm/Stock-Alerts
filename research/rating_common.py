"""Shared helpers for the 0-100 rating tests. Needs daily.pkl from daily_factors.py."""
import pandas as pd,numpy as np,warnings; warnings.filterwarnings('ignore')
from sklearn.linear_model import Ridge
from sklearn.ensemble import HistGradientBoostingRegressor
D=pd.read_pickle('daily.pkl'); O,H,L,C,V,mem,F,spy=(D[k] for k in('O','H','L','C','V','mem','F','spy'))
R=lambda f:f.where(mem).rank(axis=1,pct=True).sub(.5).fillna(0).astype('float32')
prev=C.shift(1); TR=np.maximum(H,prev)-np.minimum(L,prev); ATR=TR.rolling(14).mean()
def stack(fd,y,rows):
    ix=C.index[rows]; m=y.loc[ix].notna()&mem.loc[ix]; mm=m.values
    X=pd.DataFrame({k:v.loc[ix].values[mm] for k,v in fd.items()}); X['y']=y.loc[ix].values[mm]; X['d']=np.repeat(ix.values,mm.sum(1)); return X
def bands(z,nm,win):
    z['s']=z.groupby('d').p.rank(pct=True)*100; z['b']=pd.cut(z.s,[0,20,40,60,80,100],labels=['0-20','20-40','40-60','60-80','80-100'])
    z['w']=z.y>win; z['e']=z.y-z.groupby('d').y.transform('mean'); g=z.groupby('b'); ic=z.groupby('d').apply(lambda q:q.p.corr(q.y,method='spearman')).dropna()
    print(nm,'IC %.4f raw t=%.2f days/dates=%d'%(ic.mean(),ic.mean()/ic.std()*len(ic)**.5,len(ic)),'| win:',(g.w.mean()*100).round(1).tolist(),'| avg bp:',(g.y.mean()*1e4).round(1).tolist(),'| vs peers bp',(g.e.mean()*1e4).round(1).tolist())
def run(X,fs,nm,win,embargo):
    yr=pd.DatetimeIndex(X.d); X['t']=X.y-X.groupby('d').y.transform('mean'); X['t']=X.t.clip(*X.t.quantile([.01,.99]))
    for lab,tr_end,b,e in(('val 2016-20','2015-12-31','2016','2020-12-31'),('TEST 2021-26','2020-12-31','2021','2026-12-31')):
        tr=X[yr<=pd.Timestamp(tr_end)-pd.Timedelta(days=embargo)]; te=X[(yr>=b)&(yr<=e)].copy()
        for mn,m in(('ridge',Ridge(alpha=len(tr)*.02)),('trees',HistGradientBoostingRegressor(max_iter=80,max_depth=3,learning_rate=.05,min_samples_leaf=2000,random_state=0))):
            m.fit(tr[fs],tr.t); te['p']=m.predict(te[fs]); bands(te,f'{nm} {lab} {mn}',win)
            if mn=='ridge': print('    ',dict(zip(fs,(m.coef_*1e4).round(1))))
