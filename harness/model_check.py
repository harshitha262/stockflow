"""Bounded abstract model: two customers, one sellable unit, durable payment outcomes."""
from collections import deque
from pathlib import Path
import json

# Each customer: NEW, HELD, PENDING, UNKNOWN, PAID, SOLD, RELEASED, REFUND_PENDING, REFUNDED.
def successors(state):
    for i,(s,p) in enumerate(state):
        choices=[]
        occupied=sum(a in ('HELD','PENDING','UNKNOWN','PAID','SOLD','REFUND_PENDING') for a,b in state)
        if s=='NEW' and occupied<1: choices=[('HELD','NONE')]
        elif s=='HELD': choices=[('RELEASED','NONE'),('PENDING','NONE')]
        elif s=='PENDING': choices=[('UNKNOWN','CHARGED'),('UNKNOWN','NOT_CHARGED'),('PAID','CHARGED'),('RELEASED','DECLINED')]
        elif s=='UNKNOWN': choices=[('PAID','CHARGED')] if p=='CHARGED' else [('RELEASED',p)]
        elif s=='PAID': choices=[('SOLD',p),('REFUND_PENDING',p)]
        elif s=='REFUND_PENDING': choices=[('REFUNDED','REFUNDED')]
        for choice in choices:
            nxt=list(state); nxt[i]=choice
            yield tuple(nxt)

def check():
    start=(('NEW','NONE'),)*2
    queue=deque([(start,[])]); seen={start}; edges=0; errors=[]
    while queue:
        state,path=queue.popleft()
        occupied=sum(s in ('HELD','PENDING','UNKNOWN','PAID','SOLD','REFUND_PENDING') for s,p in state)
        if occupied>1 or any((s=='SOLD' and p!='CHARGED') or (s=='RELEASED' and p=='CHARGED') or (s=='REFUNDED' and p!='REFUNDED') for s,p in state):
            errors.append(path+[state])
        for nxt in successors(state):
            edges+=1
            if nxt not in seen:
                seen.add(nxt); queue.append((nxt,path+[state]))
    return {'customers':2,'sellable_units':1,'states':len(seen),'transitions':edges,'errors':errors,'passed':not errors,'scope':'abstract state model, not production implementation'}

if __name__=='__main__':
    report=check(); Path('evidence').mkdir(exist_ok=True); Path('evidence/model_check.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2)); raise SystemExit(not report['passed'])
