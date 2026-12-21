# Tomato Live architecture

**Proposed design** — One Python codebase with separate API and worker processes. No performance or reliability results are available yet.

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
