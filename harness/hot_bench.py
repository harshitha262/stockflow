"""Matched reservation-only hot SKU benchmark; isolated stock per trial."""
import asyncio, os, time, uuid, json
from pathlib import Path
import httpx, psycopg

async def run():
    mode=os.environ.get('HOT_SKU_FAST','1'); count=1000
    tag='HOT-'+uuid.uuid4().hex[:12]
    db=os.environ['DATABASE_URL']; bases=[os.environ['TEST_URL'],os.environ['TEST_URL_2']]
    with psycopg.connect(db) as c:
        with c.cursor() as cur:
            cur.executemany('INSERT INTO inventory(node,sku,initial,available,safety) VALUES (%s,%s,101,101,1)',[(f'S{i:03}',tag) for i in range(10)])
    sem=asyncio.Semaphore(100); times=[]; errors=[]; ids=[]
    async with httpx.AsyncClient(timeout=60,limits=httpx.Limits(max_connections=100)) as client:
        async def one(i):
            async with sem:
                t=time.monotonic()
                try:
                    r=await client.post(bases[i%2]+'/reservations',json={'lines':[{'sku':tag,'quantity':1}]},headers={'Idempotency-Key':f'{tag}-{i}'})
                    if r.status_code==201: ids.append(r.json()['reservation_id'])
                    else: errors.append([i,r.status_code,r.text])
                except Exception as e: errors.append([i,repr(e)])
                finally: times.append(time.monotonic()-t)
        start=time.monotonic(); await asyncio.gather(*(one(i) for i in range(count))); elapsed=time.monotonic()-start
    with psycopg.connect(db) as c:
        rows=c.execute('SELECT initial,available,reserved,sold,safety FROM inventory WHERE sku=%s',(tag,)).fetchall()
        held=c.execute("SELECT coalesce(sum(h.qty),0) FROM holds h JOIN reservations r ON r.id=h.reservation_id WHERE h.sku=%s AND r.status='RESERVED'",(tag,)).fetchone()[0]
    valid=all(a==b+d+e and b>=f and d>=0 and e>=0 for a,b,d,e,f in rows) and held==sum(r[2] for r in rows)==len(ids)==count and len(set(ids))==count
    times.sort(); report={'mode':mode,'sku':tag,'attempts':count,'accepted':len(ids),'seconds':elapsed,'throughput':count/elapsed,'p95_ms':times[949]*1000,'invariants':valid,'errors':errors,'passed':valid and not errors}
    Path('evidence').mkdir(exist_ok=True); Path(f'evidence/hot-{mode}-{tag}.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2)); return not report['passed']
if __name__=='__main__': raise SystemExit(asyncio.run(run()))
