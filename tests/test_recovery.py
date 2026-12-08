import os, time, uuid
import httpx, psycopg, pytest
BASE=os.getenv('TEST_URL','http://localhost:8081')
OTHER=os.getenv('TEST_URL_2','http://localhost:8082')
PAY=os.getenv('PAYMENT_URL','http://payment:8000')

def post(base,path,body,key):
    return httpx.post(base+path,json=body,headers={'Idempotency-Key':key},timeout=10)

@pytest.mark.parametrize('mode,expected,charged',[('success','CONFIRMED','CHARGED'),('decline','PAYMENT_DECLINED','DECLINED'),('unknown_charged','CONFIRMED','CHARGED'),('unknown_not_charged','PAYMENT_DECLINED','NOT_CHARGED'),('allocation_failure','REFUNDED','CHARGED')])
def test_recovery(mode,expected,charged):
    sku='test-'+uuid.uuid4().hex
    with psycopg.connect(os.environ['DATABASE_URL']) as c:
        c.execute('INSERT INTO inventory(node,sku,initial,available,safety) VALUES (%s,%s,3,3,2)',('S7',sku))
    r=post(BASE,'/reservations',{'lines':[{'sku':sku,'quantity':1}]},str(uuid.uuid4()))
    assert r.status_code==201,r.text
    body={'reservation_id':r.json()['reservation_id'],'test_mode':mode}
    key=str(uuid.uuid4())
    r=post(OTHER,'/checkout',body,key)
    assert r.status_code==202,r.text
    oid=r.json()['order_id']
    replay=post(BASE,'/checkout',body,key)
    assert (replay.status_code,replay.json())==(202,r.json())
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        status=httpx.get(BASE+'/orders/'+oid,timeout=5).json()['status']
        if status in ('CONFIRMED','PAYMENT_DECLINED','REFUNDED'): break
        time.sleep(.2)
    assert status==expected
    assert httpx.get(PAY+'/charge/'+oid).json()['outcome']==charged
    with psycopg.connect(os.environ['DATABASE_URL']) as c:
        row=c.execute('SELECT available,reserved,sold FROM inventory WHERE sku=%s',(sku,)).fetchone()
        assert row==((2,0,1) if expected=='CONFIRMED' else (3,0,0))
        assert c.execute('SELECT count(*) FROM orders WHERE reservation_id=%s',(body['reservation_id'],)).fetchone()[0]==1
    if expected=='REFUNDED':
        assert httpx.post(PAY+'/refund/'+oid).json()['outcome']=='REFUNDED'
