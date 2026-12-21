# Tomato Live Backend

Tomato Live is a food delivery API for dispatching riders and tracking orders. When a restaurant marks an order ready, a worker will offer it to the nearest eligible rider. Customers will be able to follow the delivery and see an updated ETA.

**Project status** — Design and repository setup. The API, workers and tests have not yet been implemented or deployed.

[Architecture and trade-offs](ARCHITECTURE.md) · [Development branch](https://github.com/AnilKumarSingh9856/tomato-live-backend/tree/staging)

## Planned features

| Area | Expected behaviour |
| --- | --- |
| Access | JWT authentication for customers, restaurants, riders and admins, with resource ownership checks |
| Orders | Idempotent creation, legal status transitions and cancellation rules |
| Payments | Signed payment webhooks, replay protection and payment confirmation before acceptance |
| Rider location | Five-second pings, nearby rider lookup and a 60-second freshness limit |
| Dispatch | Asynchronous offers with a 30-second deadline, one active rider per order and capacity enforcement |
| Tracking | Server-sent events for location, order status and ETA |
| Support | Order lookup through authorized tool calls and delay classification for operations |

## Architecture

Tomato Live will use a **modular monolith**. FastAPI and Celery will run as separate processes from one Python codebase. They can share business rules and scale separately while shipping together.

When a restaurant marks an order ready, FastAPI will save the order change and a dispatch request in one PostgreSQL transaction. A Celery worker will use Redis GEO to find nearby riders. When a rider accepts, PostgreSQL will enforce the assignment rules even if two requests arrive together.

### Planned code layout

| Path | Responsibility |
| --- | --- |
| `app/modules/` | Group each feature’s routes, business rules, models and queries together. Start with authentication and users. |
| `app/api/` | Register routers and translate application errors into consistent HTTP responses. |
| `app/core/` | Configure settings, logging and common errors. |
| `app/infrastructure/` | Configure PostgreSQL connections, Redis clients and Celery. |

[ADR-001](ARCHITECTURE.md#adr-001) explains why we chose these boundaries, what they cost and when to reconsider them.

## Development

```bash
git clone https://github.com/AnilKumarSingh9856/tomato-live-backend.git
cd tomato-live-backend
git switch staging
```

Use `staging` for integration and `main` for stable changes. The planned stack is Python, FastAPI, PostgreSQL, Redis and Celery.

This revision contains documentation only. Installation commands, an environment template and test accounts will accompany the runnable service. Keep credentials out of Git. The planned OpenAPI documentation path is `/docs`.

## Verification plan

- Race two acceptances for one order and two orders for a rider’s last slot.
- Retry order creation and replay signed payment events. Verify that each business change happens once.
- Simulate 100 moving riders with 200 orders, then run 300 orders over two minutes. Record assignment violations and latency separately.
- Check that customers can only track and ask about their own orders.

## AI usage log

| Stage | Assistance |
| --- | --- |
| Project setup | ChatGPT helped analyze the brief, compare storage and queue options, and draft the initial documentation. |
| Architecture | ChatGPT helped compare module layouts and document the decision and trade-offs in ADR-001. |
