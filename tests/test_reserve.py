import os, uuid
from concurrent.futures import ThreadPoolExecutor
import httpx
BASE=os.getenv('TEST_URL','http://localhost:8081')
OTHER=os.getenv('TEST_URL_2','http://localhost:8082')
def test_last_unit_and_replay():
    keys=[str(uuid.uuid4()),str(uuid.uuid4())]
    def request(i):
        return httpx.post([BASE,OTHER][i]+'/reservations',json={'lines':[{'sku':'B','quantity':1}]},headers={'Idempotency-Key':keys[i]},timeout=30)
    with ThreadPoolExecutor(2) as ex:
        results=list(ex.map(request,range(2)))
    assert sorted(r.status_code for r in results)==[201,409]
    for i,r in enumerate(results):
        replay=request(i)
        assert (replay.status_code,replay.json())==(r.status_code,r.json())
