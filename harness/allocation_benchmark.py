import json
import random
import time
from pathlib import Path
from app.allocator import allocate

rng = random.Random(42)
cases = []

# Random multi-item orders.
for i in range(900):
    skus = [f"SKU-{j}" for j in range(rng.randint(2, 6))]
    nodes = [f"N{j}" for j in range(rng.randint(3, 12))]
    capacities = {
        n: {s: rng.randint(0, 4) for s in skus}
        for n in nodes
    }
    distances = {n: rng.randint(1, 100) for n in nodes}
    demand = {
        s: rng.randint(1, min(5, sum(
            capacities[n][s] for n in nodes
        )))
        for s in skus
        if sum(capacities[n][s] for n in nodes) > 0
    }
    if not demand:
        demand = {skus[0]: 1}
        capacities[nodes[0]][skus[0]] = 1
    cases.append(("random", demand, capacities, distances))

# Challenging cases based on the fewest-shipments example.
for i in range(100):
    demand = {"A": 1, "B": 1, "C": 1}
    capacities = {
        "W1": {"A": 1, "B": 1},
        "S7": {"C": 1},
        "W2": {"A": 1, "B": 1, "C": 1}
    }
    distances = {
        "W1": rng.randint(6, 15),
        "S7": rng.randint(1, 5),
        "W2": rng.randint(30, 100)
    }
    cases.append(("challenge", demand, capacities, distances))

names = ["nearest_greedy", "coverage_greedy", "stockflow"]
stats = {
    group: {
        n: {"orders": 0, "splits": 0, "shipments": 0, "distance": 0}
        for n in names
    }
    for group in ["overall", "random", "challenge"]
}

errors = []
optimal = 0
start = time.perf_counter()

for i, (group, demand, capacities, distances) in enumerate(cases):
    result = allocate(demand, capacities, distances)

    if result["status"] == "INFEASIBLE":
        errors.append([i, "Unexpected infeasible result"])
        continue

    delivered = {s: 0 for s in demand}
    used = {}

    for node, sku, qty in result["plan"]:
        delivered[sku] += qty
        key = (node, sku)
        used[key] = used.get(key, 0) + qty
        if qty <= 0 or used[key] > capacities[node].get(sku, 0):
            errors.append([i, "Capacity violation"])

    if delivered != demand:
        errors.append([i, "Demand mismatch"])

    objectives = {
        "nearest_greedy": result["nearest_objective"],
        "coverage_greedy": result["coverage_objective"],
        "stockflow": result["objective"]
    }

    if tuple(result["objective"]) > tuple(result["nearest_objective"]):
        errors.append([i, "Worse than nearest greedy"])

    if tuple(result["objective"]) > tuple(result["coverage_objective"]):
        errors.append([i, "Worse than coverage greedy"])

    optimal += int(result["status"] == "OPTIMAL")

    for category in ["overall", group]:
        for name, (shipments, distance) in objectives.items():
            s = stats[category][name]
            s["orders"] += 1
            s["splits"] += int(shipments > 1)
            s["shipments"] += shipments
            s["distance"] += distance

for category in stats.values():
    for s in category.values():
        count = max(1, s["orders"])
        s["split_rate_pct"] = round(100 * s["splits"] / count, 2)
        s["average_shipments"] = round(s["shipments"] / count, 4)
        s["average_distance"] = round(s["distance"] / count, 4)

overall = stats["overall"]
ours = overall["stockflow"]["split_rate_pct"]
nearest = overall["nearest_greedy"]["split_rate_pct"]
coverage = overall["coverage_greedy"]["split_rate_pct"]

report = {
    "seed": 42,
    "cases": len(cases),
    "random_cases": 900,
    "challenge_cases": 100,
    "optimal_results": optimal,
    "seconds": round(time.perf_counter() - start, 4),
    "results": stats,
    "strictly_better_than_nearest": ours < nearest,
    "strictly_better_than_coverage": ours < coverage,
    "errors": errors,
    "passed": not errors and ours <= nearest and ours <= coverage
}

Path("evidence").mkdir(exist_ok=True)
Path("evidence/allocation-benchmark.json").write_text(
    json.dumps(report, indent=2)
)
print(json.dumps(report, indent=2))
