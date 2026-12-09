# StockFlow
## Self-Verifying, Fault-Tolerant Omnichannel Fulfilment Engine

Aptos Coding Assessment - Problem 1

StockFlow provides concurrent inventory reservations, durable checkout
recovery and intelligent fulfilment allocation for retail flash sales.

## Quick Start

Requirements: Docker Desktop or Docker Engine with Docker Compose.

```bash
docker compose up --build -d
```

| Service | URL |
|---|---|
| API Replica 1 | http://localhost:8081/docs |
| API Replica 2 | http://localhost:8082/docs |
| Operations Dashboard | http://localhost:8081/dashboard |
| Health Check | http://localhost:8081/health |

Database schema and inventory journal initialization are automatic
when a new PostgreSQL volume is created.

## Architecture

Two FastAPI replicas share a PostgreSQL database. An independent
SQLite-backed mock payment provider stores durable payment outcomes.

The system implements:

- Transactional inventory reservations and safety-stock protection.
- Automatic five-minute reservation expiry.
- Persistent idempotency across API replicas.
- Durable checkout saga with compensation.
- Payment timeout reconciliation.
- Bounded allocation search with decision explanations.
- Parallel recovery workers with database-based coordination.
- Transactional inventory movement journal.
- Independent correctness verification.
- Live operations dashboard.

## API

All reservation and checkout writes require an Idempotency-Key header.

### Reserve Inventory

POST /reservations

Example request:

```json
{
  "lines": [
    {"sku": "A", "quantity": 1}
  ]
}
```

A successful reservation returns HTTP 201 and a reservation ID.
Insufficient inventory returns HTTP 409.

### Checkout

POST /checkout

```json
{
  "reservation_id": "YOUR_RESERVATION_ID"
}
```

Checkout is processed asynchronously. An accepted request returns
HTTP 202 with an order ID.

### Order Status and Allocation

GET /orders/{order_id}

Returns the persisted order status and allocation explanation.

Interactive API documentation is available at /docs.

## Automated Verification

PowerShell:

```powershell
$env:ENABLE_TEST_FAULTS = "1"
docker compose up --build -d
docker compose run --build --rm harness
```

Linux/macOS:

```bash
export ENABLE_TEST_FAULTS=1
docker compose up --build -d
docker compose run --build --rm harness
```

The integrated harness runs:

- Automated regression tests.
- Independent inventory and order verification.
- Allocation differential testing against an exhaustive oracle.
- Inventory journal verification.
- Bounded abstract model checking.

Test fixtures use unique inventory identifiers so the tests can
be executed repeatedly without resetting the database.

Disable fault injection during normal operation.

## Load and Failure Experiments

Generate a deterministic inventory fixture:

```bash
docker compose exec api1 python -m harness.generator
```

Run the standard workload:

```bash
docker compose exec -e LOAD_COUNT=5000 api1 python -m harness.load
```

Run the chaos workload:

```bash
docker compose exec -e LOAD_COUNT=5000 api1 python -m harness.chaos_load
```

While the chaos workload is active, execute in another terminal:

```bash
docker compose kill -s SIGKILL api2
```

Restore the failed replica:

```bash
docker compose up -d api2
```

Independent verification:

```bash
docker compose exec api1 python -m harness.verify
docker compose exec api1 python -m harness.journal_verify
docker compose exec api1 python -m harness.model_check
```

Export generated evidence:

```bash
docker compose cp api1:/code/evidence/. ./evidence/
```

## Observed Experimental Results

All results below originate from actual local Docker executions.

| Metric | Observed Result |
|---|---|
| Automated regression tests | 13/13 passed |
| Allocation oracle comparisons | 500/500 passed |
| Standard workload attempts | 5000 |
| Standard accepted checkouts | 1143 |
| Standard throughput | 73.16 attempts/s |
| Standard p95 latency | 3117.71 ms |
| Successful chaos workload attempts | 5000 |
| Chaos accepted checkouts | 1304 |
| Chaos unique order IDs | 1304 |
| Chaos replay requests | 500 |
| Chaos failover requests | 3646 |
| Chaos throughput | 53.12 attempts/s |
| Chaos p95 latency | 4949.51 ms |
| Chaos remaining reserved units | 0 |
| Large inventory audit | 5805 rows |
| Large journal audit | 27964 events |
| Abstract model states | 95 |
| Abstract model transitions | 120 |
| Fresh deployment verification | Two successful runs |
| Five-minute reservation expiry | Passed |

No invariant violations were detected in the successful verification runs.

The expiry experiment observed a reservation transition from RESERVED
to EXPIRED, restoring the held inventory without another API request.

## Correctness Guarantees and Design

The inventory conservation invariant is:

    initial = available + reserved + sold

Safety stock must satisfy:

    available >= safety

Inventory updates use PostgreSQL transactions and ordered row locks.
The normal reservation path does not require a global inventory lock.

Checkout recovery state is persisted in PostgreSQL. Workers coordinate
through row locking. Unknown payment outcomes are reconciled with
the provider before inventory is released or an order is confirmed.

Allocation prioritizes the number of shipments, then total distance.
The search is bounded and retains a feasible fallback when its budget
is exhausted.

## Evidence

The evidence directory contains generated experimental reports.

Important files:

- load-62dfd7af2fc9.json: standard 5000-attempt workload.
- load-91510f679bb7.json: initial unsuccessful chaos experiment.
- load-9b16250fdc0a.json: successful chaos experiment.
- chaos-third-exit-state.json: replica termination evidence.
- verification.json: large database correctness audit.
- journal.json: inventory journal audit.
- model_check.json: abstract state model verification.
- expiry-test.txt: real-time reservation expiry experiment.
- fresh-deployment/: independent clean deployment reports.
- hot-*.json: hot-SKU performance experiments.

The initial chaos experiment exceeded its recovery waiting budget.
A subsequent experiment was interrupted and is inconclusive.
The final chaos experiment completed with zero remaining reserved units.

Unsuccessful experiments are retained for transparency.

## Hot-SKU Performance Experiment

The experimental reservation fast path can be selected using
HOT_SKU_FAST=1. The default is HOT_SKU_FAST=0.

Observed throughput:

| Experiment | Reservations/s |
|---|---|
| Original baseline | 113.64 |
| Initial fast path | 91.71 |
| Second baseline | 107.48 |
| Hash-distributed fast path | 91.13 |

Both experimental fast paths preserved inventory invariants but
performed worse than their respective baselines. Therefore the
faster baseline remains enabled by default.

A measured hot-SKU performance improvement is not claimed.

## Known Limitations

- The 5000-attempt workload uses a maximum of 100 simultaneous client
  flows, not 5000 simultaneous clients.
- Rejected reservations are included in the workload attempt count.
- The replay workload samples reservation and checkout requests.
- The model checker verifies an abstract model rather than proving
  the complete production implementation.
- Allocation optimality is conditional on the bounded search result.
- Distance values are simplified demonstration inputs.
- The hot-SKU optimization did not achieve a measured speedup.
- Expiry under extreme simultaneous expiration bursts needs further
  performance evaluation.
- The dashboard is a local demonstration, not an authenticated
  production administration system.
- Database credentials and payment simulation are development-only.
- The exact crash-to-recovery duration was not separately instrumented.
- A comprehensive workload-level split-shipment comparison against
  greedy allocation remains to be completed.

## Improvements With Another Week

- Implement and benchmark finer-grained inventory partitioning.
- Improve expiry processing under large expiration bursts.
- Execute a literal 5000-simultaneous-client stress experiment.
- Expand adversarial history and crash-point testing.
- Measure allocation split rates against multiple greedy baselines.
- Introduce realistic customer-to-node distance data.
- Add production authentication, observability and deployment security.

## Project Structure

    app/
        main.py
        checkout.py
        allocator.py
        payment.py
        dashboard.py
        dashboard.html

    harness/
        generator.py
        load.py
        chaos_load.py
        hot_bench.py
        verify.py
        journal.sql
        journal_verify.py
        model_check.py
        run_all.py

    tests/
        test_allocator.py
        test_recovery.py
        test_reserve.py
        test_verification.py

    evidence/
        Experimental reports

    compose.yaml
    Dockerfile
    schema.sql
    requirements.txt

## Shutdown

```bash
docker compose down
```

Persistent volumes are retained. Do not use the -v option unless
you intentionally want to delete the stored database and payment data.

## Final verified results - December 9, 2026

- Automated regression tests: 15/15 passed.
- Synchronized checkout workload: 5000/5000 responses.
- Independent idempotency replay: 500/500 identical.
- Duplicate orders during replay: zero.
- Allocation benchmark: 1000/1000 optimal results.
- Split rate: 71.4% versus nearest greedy 93.9%.
- Coverage greedy split rate: 71.4%.
- Replica crash workload: 5000/5000 responses.
- Accepted unique orders during chaos: 1351.
- Global reserved inventory reached zero in 54.5 seconds.
- Chaos workload completed with zero reserved stock in 91.5 seconds after termination.
- Post-crash audit: 2300 inventory rows, 2442 orders, zero errors.
- Latest evidence: evidence/final/.

These results supersede earlier experimental results.

Known limits: asynchronous HTTP 202 checkout, no demonstrated
hot-SKU throughput gain, client-side concurrency measurement,
and no execution of the external Aptos evaluation harness.

