"""Can a rating say which stock goes up? One year, and open to close."""
from rating_common import *
# LONG
fl={k:R(F[k]) for k in F if k not in('rev5','rsi2_low','volspike','sue')}
for h in(126,252):
    y=C.shift(-1-h)/O.shift(-1)-1; rows=np.arange(300,len(C),21)
    X=stack(fl,y,rows); run(X,list(fl),f'LONG {h}d',0,int(h*1.5))
# DAY open->close, features known at the open
y=(C/O-1); lag=lambda f:f.shift(1)
fd={k:R(lag(F[k])) for k in('mom12_1','rev5','rev21','lowvol','trend200','rsi2_low','volspike','roe')}
fd['gap']=R((O/prev-1)/(ATR.shift(1)/prev)); fd['oc1']=R(lag(C/O-1)); fd['on1']=R(lag(O/prev-1)); fd['oc20']=R(lag((C/O-1).rolling(20).mean())); fd['on20']=R(lag((O/prev-1).rolling(20).mean()))
fd['oc250']=R(lag((C/O-1).rolling(250).mean())); fd['on250']=R(lag((O/prev-1).rolling(250).mean()))
X=stack(fd,y,np.arange(300,len(C),2)); run(X,list(fd),'DAY o->c',.0004,5)
