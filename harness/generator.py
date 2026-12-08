"""Generate a reproducible 50-SKU, 205-node fixture without modifying the database."""
import random,json
from pathlib import Path

def generate(seed=42):
    rng=random.Random(seed); nodes=[f'W{i}' for i in range(1,6)]+[f'S{i}' for i in range(1,201)]; rows={}
    for _ in range(1200):
        key=(rng.choice(nodes),f'FLASH-{rng.randrange(50):02d}'); rows[key]=rows.get(key,0)+1
    return [{'node':n,'sku':s,'initial':q,'available':q,'safety':0} for (n,s),q in sorted(rows.items())]
if __name__=='__main__':
    Path('evidence').mkdir(exist_ok=True); Path('evidence/fixture.json').write_text(json.dumps(generate(),indent=2)); print('Generated 1200 units')
