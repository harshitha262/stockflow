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
    concurrency=int(os.getenv('LOAD_CONCURRENCY','5000'))
    active=0; peak_active=0
    in_flight=0; peak_in_flight=0
    sem=asyncio.Semaphore(concurrency); history=[]; errors=[]; orders=[]; lat=[]
    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0,connect=120.0),limits=httpx.Limits(max_connections=concurrency,max_keepalive_connections=concurrency)) as client:
        async def post(base,path,body,key):
            nonlocal in_flight, peak_in_flight
            in_flight += 1
            peak_in_flight = max(peak_in_flight,in_flight)
            try:
                r=await client.post(base+path,json=body,headers={'Idempotency-Key':key})
                return r.status_code,r.json()
            finally:
                in_flight -= 1
        prepared = {}
        gate = asyncio.Event()

        async def prepare(i, sku):
            async with preparation_sem:
                base = bases[i % 2]
                key = f'{tag}-r-{i}'
                body = {'lines': [{'sku': sku, 'quantity': 1}]}
                try:
                    result = await post(base, '/reservations', body, key)
                    history.append((base, '/reservations', body, key, result))
                    if result[0] == 201:
                        prepared[i] = (result[1]['reservation_id'], True)
                    elif result == (409, {'error': 'OUT_OF_STOCK', 'sku': sku}):
                        prepared[i] = (str(uuid.uuid5(uuid.NAMESPACE_URL, key)), False)
                    else:
                        errors.append(['prepare', i, result])
                except Exception as e:
                    errors.append(['prepare', i, repr(e)])

        preparation_sem = asyncio.Semaphore(100)
        skus = [tag + f'-FLASH-{rng.randrange(50):02d}' for _ in range(count)]

        preparation_start = time.monotonic()
        await asyncio.gather(*(prepare(i, sku) for i, sku in enumerate(skus)))
        preparation_seconds = time.monotonic() - preparation_start

        print(f'Prepared {len(prepared)}/{count} checkout attempts in {preparation_seconds:.2f}s', flush=True)

        async def attempt(i,sku):
            nonlocal active, peak_active
            async with sem:
                active += 1
                peak_active = max(peak_active,active)
                start=time.monotonic(); base=bases[i%2]
                try:
                    if i not in prepared:
                        return
                    rid, expected_acceptance = prepared[i]
                    await gate.wait()
                    body={'reservation_id':rid}; key=f'{tag}-c-{i}'
                    result=await post(base,'/checkout',body,key)
                    history.append((base,'/checkout',body,key,result))
                    if expected_acceptance and result[0] == 202:
                        orders.append(result[1]['order_id'])
                    elif not expected_acceptance and result == (409, {'error':'RESERVATION_UNAVAILABLE'}):
                        pass
                    else:
                        errors.append(['unexpected_checkout', i, expected_acceptance, result])
                except Exception as e: errors.append([i,repr(e)])
                finally:
                    active -= 1
                    lat.append(time.monotonic()-start)
                    if len(lat)%500==0:
                        print(f'Completed {len(lat)}/{count}',flush=True)
        start=time.monotonic()
        tasks = [asyncio.create_task(attempt(i, sku)) for i, sku in enumerate(skus)]
        await asyncio.sleep(0)
        gate.set()
        await asyncio.gather(*tasks)
        elapsed=time.monotonic()-start
        checkout_history=[x for x in history if x[1]=='/checkout' and x[4][0]==202]
        sample=rng.sample(checkout_history,min(500,len(checkout_history)))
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
    report.update({
        'configured_concurrency':concurrency,
        'preparation_seconds':preparation_seconds,
        'prepared_attempts':len(prepared),
        'valid_reservations':sum(valid for _, valid in prepared.values()),
        'dispatch_mode':'synchronized_checkout_tasks',
        'peak_active_client_flows':peak_active,
        'peak_in_flight_http_calls':peak_in_flight,
        'unique_order_ids':len(set(orders)),
        'replay_scope':'accepted checkout requests'
    })
    report['passed'] = (
        report['passed']
        and len(set(orders)) == len(orders)
        and peak_active == count
        and peak_in_flight == count
        and len(prepared) == count
    )
    Path('evidence').mkdir(exist_ok=True); Path('evidence/concurrency-'+tag+'.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2)); return not report['passed']
if __name__=='__main__': raise SystemExit(asyncio.run(run()))
