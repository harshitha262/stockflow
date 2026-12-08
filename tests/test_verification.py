from harness.verify import audit,differential
from harness.generator import generate

def test_oracle(): assert not differential()
def test_auditor_mutations():
    assert not audit([('W','A',3,2,1,0,1)], [('r','W','A',1,'RESERVED')],[])
    assert audit([('W','A',3,3,1,0,1)], [('r','W','A',1,'RESERVED')],[])
    assert audit([('W','A',3,2,1,0,1)], [],[])
    assert audit([('W','A',3,0,3,0,1)], [('r','W','A',3,'RESERVED')],[])
def test_fixture():
    rows=generate(); assert rows==generate(); assert sum(r['initial'] for r in rows)==1200
