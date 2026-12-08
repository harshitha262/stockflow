"""Concurrent checkout workload; isolated SKU namespace per run."""
import asyncio, os, random, time, uuid, json
from pathlib import Path
import httpx, psycopg
from harness.generator import generate
from harness.verify import audit

async def run():
    tag=uuid.uuid4().hex[:12]; rng=random.Random(42)
    count=int(os.getenv('LOAD_COUNT','5000'))
    bases=[os.getenv('TEST_URL','http://api1:8000'),os.getenv('TEST_URL_2','http://api2:8000')]
    db=os.environ['DATABASE_URL']; rows=generate()
    with psycopg.connect(db) as c:
        with c.cursor() as cur:
            cur.executemany('INSERT INTO inventory(node,sku,initial,available,safety) VALUES (%s,%s,%s,%s,%s)',[(r['node'],tag+'-'+r['sku'],r['initial'],r['initial'],int(i%10==0)) for i,r in enumerate(rows)])
    sem=asyncio.Semaphore(100); history=[]; errors=[]; orders=[]; lat=[]
    async with httpx.AsyncClient(timeout=60,limits=httpx.Limits(max_connections=100)) as client:
        async def post(base,path,body,key):
            last = None
            for attempt_no in range(6):
                target = base if attempt_no == 0 else bases[0]
                try:
                    r = await client.post(target+path,json=body,headers={'Idempotency-Key':key})
                    if r.status_code < 500:
                        return r.status_code,r.json()
                    last = RuntimeError(f'HTTP {r.status_code}')
                except httpx.TransportError as exc:
                    last = exc
                await asyncio.sleep(.2 * (attempt_no+1))
            raise RuntimeError(f'Retries exhausted: {last}')
        async def attempt(i,sku):
            async with sem:
                start=time.monotonic(); base=bases[i%2]
                try:
                    body={'lines':[{'sku':sku,'quantity':1}]}; key=f'{tag}-r-{i}'
                    result=await post(base,'/reservations',body,key)
                    history.append((base,'/reservations',body,key,result))
                    if result[0] not in (201,409): errors.append(['reserve',i,result]); return
                    rid=result[1]['reservation_id'] if result[0]==201 else str(uuid.uuid5(uuid.NAMESPACE_URL,key))
                    body={'reservation_id':rid}; key=f'{tag}-c-{i}'
                    result=await post(base,'/checkout',body,key)
                    history.append((base,'/checkout',body,key,result))
                    if result[0]==202: orders.append(result[1]['order_id'])
                    elif result[0]!=409 or rid=='' : errors.append(['checkout',i,result])
                except Exception as e: errors.append([i,repr(e)])
                finally: lat.append(time.monotonic()-start)
        start=time.monotonic()
        print(f'CHAOS workload started: {tag}', flush=True)
        await asyncio.gather(*(attempt(i,tag+f'-FLASH-{rng.randrange(50):02d}') for i in range(count)))
        elapsed=time.monotonic()-start
        sample=rng.sample(history,min(500,len(history)))
        for base,path,body,key,expected in sample:
            try:
                actual=await post(bases[1-bases.index(base)],path,body,key)
                if actual!=expected: errors.append(['replay',key,expected,actual])
            except Exception as e: errors.append(['replay',key,repr(e)])
        deadline=time.monotonic()+360
        while True:
            with psycopg.connect(db) as c:
                pending=c.execute("SELECT coalesce(sum(reserved),0) FROM inventory WHERE sku LIKE %s",(tag+'-%',)).fetchone()[0]
            if not pending or time.monotonic()>=deadline: break
            await asyncio.sleep(2)
    with psycopg.connect(db) as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        inv=c.execute('SELECT node,sku,initial,available,reserved,sold,safety FROM inventory').fetchall()
        holds=c.execute('SELECT h.reservation_id,h.node,h.sku,h.qty,r.status FROM holds h JOIN reservations r ON r.id=h.reservation_id').fetchall()
        states=c.execute('SELECT o.id,o.reservation_id,o.state,r.status FROM orders o JOIN reservations r ON r.id=o.reservation_id').fetchall()
    errors.extend(audit(inv,holds,states)); lat.sort()
    report={'run':tag,'attempts':count,'checkout_responses':sum(x[1]=='/checkout' for x in history),'accepted':len(orders),'replays':len(sample),'seconds':elapsed,'attempts_per_second':count/elapsed,'latency_ms':{str(p):round(1000*lat[min(len(lat)-1,int(p*len(lat)))],2) for p in (.5,.95,.99)},'reserved_remaining':pending,'errors':errors,'passed':not errors and not pending and len(sample)==500 and sum(x[1]=='/checkout' for x in history)==count}
    Path('evidence').mkdir(exist_ok=True); Path('evidence/load-'+tag+'.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2)); return not report['passed']
if __name__=='__main__': raise SystemExit(asyncio.run(run()))
