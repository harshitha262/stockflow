"""Capacity-aware allocation with a bounded exact search."""
from itertools import combinations


def allocate(demand, capacities, distances, budget=10000):
    if budget < 0 or not demand or any(q <= 0 for q in demand.values()):
        raise ValueError('Invalid demand or budget')
    nodes = sorted(capacities, key=lambda n: (distances[n], n))
    def plan(group):
        remaining = dict(demand)
        result = []
        for n in group:
            for sku in sorted(remaining):
                qty = min(remaining[sku], max(0, capacities[n].get(sku, 0)))
                if qty:
                    result.append((n, sku, qty))
                    remaining[sku] -= qty
        return None if any(remaining.values()) else result
    def score(p):
        used = {n for n, _, _ in p}
        return len(used), sum(distances[n] for n in used)
    best = plan(nodes)
    if best is None:
        return {'status': 'INFEASIBLE', 'plan': [], 'examined': 0}
    examined = 0
    for size in range(1, score(best)[0]+1):
        for group in combinations(nodes, size):
            if examined >= budget:
                return {'status': 'BEST_KNOWN', 'plan': best, 'objective': score(best), 'examined': examined}
            examined += 1
            if sum(distances[n] for n in group) >= score(best)[1] and size == score(best)[0]:
                continue
            candidate = plan(group)
            if candidate is not None and score(candidate) < score(best):
                best = candidate
        if score(best)[0] == size:
            return {'status': 'OPTIMAL', 'plan': best, 'objective': score(best), 'examined': examined}
    raise AssertionError('Unreachable')
