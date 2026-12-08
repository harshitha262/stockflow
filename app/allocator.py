"""Bounded capacity-aware branch and bound; shipments before distance."""

def allocate(demand, capacities, distances, budget=10000):
    if budget < 0 or not demand or any(q <= 0 for q in demand.values()):
        raise ValueError('Invalid demand or budget')
    skus = sorted(demand)
    nodes = sorted(capacities, key=lambda n: (distances[n], n))
    def plan(group):
        rem = dict(demand); out = []
        for n in group:
            for s in skus:
                q = min(rem[s], max(0, capacities[n].get(s, 0)))
                if q: out.append((n,s,q)); rem[s] -= q
        return None if any(rem.values()) else out
    def score(p):
        used = {n for n,s,q in p}
        return len(used), sum(distances[n] for n in used)
    nearest = plan(nodes)
    if nearest is None:
        return {'status':'INFEASIBLE','plan':[],'examined':0}
    best = nearest
    rem = dict(demand); group = []; unused = set(nodes)
    while any(rem.values()):
        n = min(unused, key=lambda n: (-sum(min(rem[s],max(0,capacities[n].get(s,0))) for s in skus),distances[n],n))
        unused.remove(n); group.append(n)
        for s in skus: rem[s] = max(0,rem[s]-max(0,capacities[n].get(s,0)))
    greedy = plan(group)
    if score(greedy)<score(best): best=greedy
    examined=0; pruned=0; exhausted=False
    def result(status):
        return {'status':status,'plan':best,'objective':score(best),'examined':examined,'pruned':pruned,'nearest_objective':score(nearest),'coverage_objective':score(greedy),'shipment_optimal':status=='OPTIMAL' or score(best)[0]==1,'distance_optimal':status=='OPTIMAL'}
    if budget==0: return result('BEST_KNOWN')
    for n in nodes:
        p=plan([n])
        if p is not None:
            best=p; return result('OPTIMAL')
    nodes=[n for n in nodes if any(capacities[n].get(s,0)>0 for s in skus)]
    # Explicit stack avoids recursion limits. Remaining capacity bounds are admissible.
    stack=[(0,(),tuple(demand[s] for s in skus))]
    while stack:
        if examined>=budget: exhausted=True; break
        i,chosen,remaining=stack.pop(); examined+=1
        if not any(remaining):
            p=plan(chosen)
            if score(p)<score(best): best=p
            continue
        tail=nodes[i:]
        lower=0; impossible=False
        for s,r in zip(skus,remaining):
            if not r: continue
            amounts=[max(0,capacities[n].get(s,0)) for n in tail]
            if sum(amounts)<r: impossible=True; break
            m=max(amounts); lower=max(lower,(r+m-1)//m)
        if impossible or len(chosen)+lower>score(best)[0] or not tail:
            pruned+=1; continue
        if len(chosen)+lower==score(best)[0] and all(distances[n]>=0 for n in nodes):
            if sum(distances[n] for n in chosen)+sum(sorted(distances[n] for n in tail)[:lower])>=score(best)[1]:
                pruned+=1; continue
        n=nodes[i]
        new=tuple(max(0,r-max(0,capacities[n].get(s,0))) for s,r in zip(skus,remaining))
        stack.append((i+1,chosen,remaining))
        if new!=remaining: stack.append((i+1,chosen+(n,),new))
    return result('BEST_KNOWN' if exhausted else 'OPTIMAL')
