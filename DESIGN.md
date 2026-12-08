# StockFlow
### Self-Verifying, Fault-Tolerant Omnichannel Fulfilment Engine
Aptos Intern Hiring 2027 | Problem P1

## 1. Architecture and Core Challenge

The central engineering challenge is maintaining inventory correctness
across concurrent requests, independent payment operations and replica
failures, while minimizing fulfilment shipments.

```mermaid
flowchart TD
    C[Clients and Load Harness] --> A[API Replica 1]
    C --> B[API Replica 2]
    A --> D[(PostgreSQL)]
    B --> D
    A --> P[Mock Payment Provider]
    B --> P
    P --> S[(Durable Payment Records)]
    D --> V[Independent Verification]
    D --> O[Operations Dashboard]
```

Both API replicas contain reservation, allocation, expiry and recovery
logic. PostgreSQL acts as the authoritative inventory and checkout
state store. Payment records are persisted independently, allowing
payment outcomes to survive application replica failures.

## 2. Data Model

| Entity | Responsibility |
|---|---|
| Inventory | Node-level available, reserved, sold and safety quantities |
| Reservations | Reservation identity, lifecycle and expiration |
| Holds | Physical inventory associated with each reservation |
| Orders | Persistent checkout saga and allocation explanation |
| Idempotency | Request identity, fingerprint and original response |
| Inventory journal | Transactional before-and-after inventory records |
| Payments and refunds | Durable external payment outcomes |

The primary inventory identity is the combination of node and SKU.
Reservation and order identifiers connect inventory movements to
customer operations.

## 3. Consistency and Allocation

The design uses transactional inventory consistency rather than
replica-local counters. PostgreSQL row-level locks serialize competing
updates to the same inventory without requiring a global inventory
table lock during normal reservations.

The principal invariants are:

    initial = available + reserved + sold
    available >= safety

Inventory is reserved before charging to prevent competing customers
from purchasing the same stock. Persistent idempotency records allow
requests to be replayed across replicas.

Payment processing uses a durable saga rather than a distributed
transaction. Unknown payment outcomes are reconciled before inventory
is released or the order is confirmed.

Allocation is a capacity-constrained combinatorial optimization
problem. Bounded search prioritizes fewer shipments before minimizing
total distance. A feasible fallback limits search cost, and the
allocation explanation communicates the search result.

## 4. Failure Handling

| Failure | Recovery mechanism |
|---|---|
| Concurrent purchase of the last unit | Transactional row locking |
| Abandoned cart | Automatic five-minute expiry |
| Duplicate request | Persistent idempotency response |
| Payment decline | Release reserved inventory |
| Unknown payment outcome | Retain inventory and reconcile provider state |
| Allocation failure after payment | Refund and release inventory |
| Replica termination | Another worker resumes persisted checkout state |

Recovery workers coordinate using database row locks and SKIP LOCKED.
Payment operations use durable identifiers to prevent repeated
financial effects during recovery.

The independent verifier checks inventory conservation, safety stock,
reservation relationships and order consistency. Journal verification
provides an additional check of inventory state transitions.

## 5. Experimental Evidence and Trade-offs

- 13 automated regression tests passed.
- 500 allocation comparisons against an exhaustive oracle passed.
- A 5000-attempt chaos workload completed with 1304 accepted
  checkouts, 500 replay requests and zero remaining reserved units.
- 27964 inventory journal events were verified without detected errors.
- Two consecutive verification runs passed on a fresh deployment.
- Actual five-minute reservation expiry was demonstrated.
- An abstract model explored 95 states and 120 transitions.

Correctness was prioritized over speculative performance improvements.
The experimental hot-SKU fast paths preserved invariants but reduced
throughput, so the faster baseline remains the default.

The workload uses up to 100 simultaneous client flows, rather than
5000 simultaneous clients. The abstract model is not a formal proof
of the complete implementation. A comprehensive split-rate benchmark
and measured hot-SKU throughput improvement remain incomplete.

Production authentication, geographically accurate distance data,
distributed database infrastructure and exhaustive crash-point
testing are outside the current implementation.

Further work would focus on finer-grained inventory partitioning,
expiry throughput, larger simultaneous-client workloads and broader
failure testing without weakening correctness.
