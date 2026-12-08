"""Replay committed inventory snapshots independently of application code."""
import os, json
from pathlib import Path
import psycopg

def replay(events, current):
    states = {}; errors = []
    for event_id, node, sku, before, after in events:
        key = (node, sku)
        if states.get(key) != before:
            errors.append(f'Broken chain at event {event_id}: {key}')
        if after is None:
            states.pop(key, None)
        else:
            if after['initial'] != after['available'] + after['reserved'] + after['sold'] or after['available'] < after['safety'] or min(after['reserved'], after['sold'], after['safety']) < 0:
                errors.append(f'Invalid inventory at event {event_id}')
            states[key] = after
    if states != current:
        errors.append('Journal replay differs from current inventory')
    return errors

def main():
    with psycopg.connect(os.environ['DATABASE_URL']) as c:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        events = c.execute('SELECT id,node,sku,before_state,after_state FROM inventory_journal ORDER BY id').fetchall()
        current = {(n,s):v for n,s,v in c.execute('SELECT node,sku,to_jsonb(i) FROM inventory i')}
    errors = replay(events,current)
    report = {'events':len(events),'inventory_rows':len(current),'errors':errors,'passed':not errors}
    Path('evidence').mkdir(exist_ok=True)
    Path('evidence/journal.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
    return int(bool(errors))

if __name__ == '__main__':
    raise SystemExit(main())
