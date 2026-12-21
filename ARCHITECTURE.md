# Tomato Live architecture

## ADR-001

**Adopt a modular monolith with feature modules and shared infrastructure**

**Accepted on 22 December 2026** · Implementation planned. No load or reliability tests have run yet.

### Context

A single developer is building a delivery backend for one city. The brief describes 50,000 orders per day and an evaluation run of 300 orders in two minutes with 100 riders. These are workload targets. Daily volume alone cannot tell us peak traffic or database contention.

The hardest decision happens when a rider accepts an offer. The order must still be available, the offer must still be valid and the rider must have capacity. Two requests can compete for the same order or the last slot on the same rider. Those checks and writes need one transaction. Finding a nearby rider, by contrast, can happen asynchronously.

### Decision

Release one Python application. Run FastAPI and Celery in separate processes so that slow matching jobs stay outside the HTTP request. Organize business logic by feature and share infrastructure configuration. Each process owns its connections and pools.

The hybrid layout combines feature ownership with layers inside a module where useful. For example, keep offer acceptance rules in dispatch, SQL locking queries in its repository and HTTP parsing in its router. Add a repository when it isolates meaningful queries. A simple module can start with fewer files.

### Module boundaries

| Owner | Responsibility | Boundary |
| --- | --- | --- |
| Auth and users | Credentials, identities and role checks | Each feature checks access to its own resources. |
| Orders and payments | Orders owns lifecycle transitions. Payments verifies and records provider events. | Payments exposes payment state. Orders decides whether acceptance is legal. |
| Restaurants and riders | Pickup locations, rider capacity and presence | Dispatch requests candidate and capacity data through module interfaces. |
| Dispatch | Matching, offers and assignments | The acceptance workflow owns the transaction across order, offer and rider checks. |
| Tracking and support | Live updates, ETA and grounded answers | Read authorized order data through module interfaces. |

FastAPI routes and Celery tasks call services. Services never import routers or tasks. Cross-module calls use the owning module’s public operations. Participating repositories share the workflow’s transaction and leave the commit to the caller. Keep feature rules out of shared configuration and infrastructure.

### Alternatives and consequences

| Option | What it simplifies | Cost for Tomato Live |
| --- | --- | --- |
| Global folders for routes, models and services | Fewer conventions at the start. The same database transactions remain possible. | Changing offer expiry spans unrelated directories and makes ownership harder to see. |
| Feature modules with shared infrastructure (selected) | Keep matching and expiry rules together, reuse them across entry points and coordinate writes in PostgreSQL. | Shared releases and database resources couple modules. Review imports and cross-module writes to prevent bypassing business rules. |
| Independently deployed services with separate stores | Isolate failures and release busy components independently. | Splitting orders, riders and assignments across stores would require a new consistency protocol or moving those decisions under one owner. |

The strongest drawback is shared failure impact. Adding workers can exhaust database connections needed by the API. Bound worker concurrency and connection pools, then measure API latency, lock waits and queue age together during the simulator run.

### When to revisit

Consider extracting location ingestion if five-second pings repeatedly delay acceptance after tuning and separating worker resources. Consider a separate support service if provider outages still disrupt dispatch after isolating support tasks. Keep assignment and capacity checks together unless a replacement passes the same concurrency and crash-recovery tests.

## Planned runtime

```mermaid
flowchart TD
    Clients -->|HTTP| API[FastAPI]
    API -->|Orders and outbox events| DB[(PostgreSQL)]
    API -->|Rider pings| GEO[(Redis GEO)]
    DB --> Publisher[Outbox publisher]
    Publisher --> Queue[Redis broker]
    Queue --> Worker[Celery worker]
    Worker -->|Nearby riders| GEO
    Worker -->|Offers and retries| DB
    API -->|Location updates| Events[Redis Pub/Sub]
    Publisher -->|Committed status updates| Events
    Events --> API
    API -->|SSE| Clients
```

## Data ownership

| Store | Records | Integrity rule |
| --- | --- | --- |
| PostgreSQL | Users, restaurants, riders and orders | Only authorized actors can change an order through a legal transition |
| PostgreSQL | Idempotency keys and payment events | Scope request keys by customer and deduplicate provider event IDs |
| PostgreSQL | Offers and assignments | Keep assignment history and enforce one active assignment per order with a partial unique index |
| PostgreSQL | Outbox events | Save dispatch intent in the same transaction as the READY transition |
| Redis | Rider coordinates and last-seen timestamps | Exclude stale riders during selection, even before cleanup runs |

## Dispatch and acceptance

1. A restaurant moves a paid, accepted order to READY. The API commits the status and outbox event together.
2. The publisher queues a Celery task. The worker queries Redis GEO around the pickup point, filters stale or full riders and records a time-limited offer. Redelivered jobs must check for an existing offer or assignment.
3. On acceptance, lock the order, offer and rider in a consistent order. Check ownership, order state and the deadline against the database clock after acquiring locks. Count active assignments while holding the rider lock. Every assignment writer must follow this locking protocol.
4. If capacity remains, create the assignment and accept the offer in one transaction. Reject expired offers even if the timer task is late. Expiry processing should try the next eligible rider only if the order is still unassigned.
5. End the assignment on delivery or an allowed cancellation. Reconcile ready orders with no active offer or assignment after worker or broker failures.

## Trade-offs

- PostgreSQL serializes competing writes for the same rider. Short transactions keep unrelated riders independent. Keep network calls outside the locks.
- Redis GEO avoids storing every ping in PostgreSQL. After a Redis restart, require fresh pings before offering work. Geographic distance approximates proximity and does not account for road conditions.
- The outbox adds a publisher and retry logic. A crash after publishing can duplicate a task, so consumers must tolerate retries.
- Redis Pub/Sub can lose messages. On reconnect, authorize the customer again and send a current tracking snapshot before streaming updates.

## Open decisions

Define the dispatch radius, cancellation permissions, retry policy and ETA assumptions before implementing the corresponding endpoints.
