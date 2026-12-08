import json, os, random, sys
from itertools import combinations
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

def audit(rows, holds, orders):
    errors=[]; totals=defaultdict(lambda:[0,0]); states={}
    for rid,node,sku,qty,state in holds:
        if qty<=0: errors.append(f'invalid hold {rid}')
        if state in ('RESERVED','CHECKOUT'): totals[node,sku][0]+=qty
        if state=='SOLD': totals[node,sku][1]+=qty
        states[rid]=state
    for node,sku,initial,available,reserved,sold,safety in rows:
        if initial!=available+reserved+sold or available<safety or min(reserved,sold,safety)<0: errors.append(f'conservation/safety {node}/{sku}')
        if totals[node,sku]!=[reserved,sold]: errors.append(f'hold ledger mismatch {node}/{sku}')
    expected={'CONFIRMED':'SOLD','REFUNDED':'RELEASED','PAYMENT_DECLINED':'RELEASED','PENDING':'CHECKOUT','PAID':'CHECKOUT','PAYMENT_UNKNOWN':'CHECKOUT','REFUND_PENDING':'CHECKOUT'}
    for oid,rid,state,res_state in orders:
        if expected.get(state)!=res_state: errors.append(f'order state mismatch {oid}: {state}/{res_state}')
        if state=='CONFIRMED' and states.get(rid)!='SOLD': errors.append(f'missing sold holds {oid}')
    return errors

def oracle(demand, caps, distances):
    feasible=[]
    for k in range(1,len(caps)+1):
        for group in combinations(caps,k):
            if all(sum(caps[n].get(s,0) for n in group)>=q for s,q in demand.items()): feasible.append((k,sum(distances[n] for n in group)))
        if feasible: return min(feasible)
    return None

def differential(seed=42,count=500):
    from app.allocator import allocate
    rng=random.Random(seed); errors=[]
    for i in range(count):
        demand={s:rng.randint(1,5) for s in 'ABC'}
        caps={str(n):{s:rng.randint(0,5) for s in demand} for n in range(rng.randint(1,7))}
        dist={n:rng.randint(1,100) for n in caps}; expected=oracle(demand,caps,dist)
        r=allocate(demand,caps,dist); actual=tuple(r.get('objective',())) or None
        if actual!=expected or r['status']!=('OPTIMAL' if expected else 'INFEASIBLE'): errors.append({'case':i,'expected':expected,'actual':actual})
        used=defaultdict(int); supplied=defaultdict(int)
        for n,s,q in r['plan']: used[n,s]+=q; supplied[s]+=q
        if expected and (dict(supplied)!=demand or any(q>caps[n].get(s,0) for (n,s),q in used.items())): errors.append({'case':i,'invalid_plan':True})
    return errors

def main():
    import psycopg
    with psycopg.connect(os.environ['DATABASE_URL']) as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        rows=c.execute('SELECT node,sku,initial,available,reserved,sold,safety FROM inventory').fetchall()
        holds=c.execute('SELECT h.reservation_id,h.node,h.sku,h.qty,r.status FROM holds h JOIN reservations r ON r.id=h.reservation_id').fetchall()
        orders=c.execute('SELECT o.id,o.reservation_id,o.state,r.status FROM orders o JOIN reservations r ON r.id=o.reservation_id').fetchall()
    errors=audit(rows,holds,orders); diff=differential()
    report={'timestamp':datetime.now(timezone.utc).isoformat(),'seed':42,'inventory_rows':len(rows),'orders':len(orders),'audit_errors':errors,'allocation_cases':500,'allocation_errors':diff,'passed':not(errors or diff)}
    Path('evidence').mkdir(exist_ok=True); Path('evidence/verification.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2)); return 0 if report['passed'] else 1
if __name__=='__main__': sys.exit(main())
