# Tomato architecture

Tomato runs one FastAPI process with a background dispatch thread and a persistent SQLite volume. Restaurants make orders ready through HTTP. Only the worker selects riders. The Jodhpur storefront is an optional client of this API.

## Component diagram

```mermaid
flowchart TD
    User["Customer or restaurant"] --> API["Order API and JWT checks"]
    Pay["Mock payment provider"] --> Hook["Signature verifier"]
    API --> Data[("Orders, payments and events")]
    Hook --> Data
    API --> Jobs[("Due jobs")]
    Rider["Rider app"] --> Geo["GPS ingestion"]
    Geo --> Points[("Positions and R-tree")]
    Jobs --> Worker["Dispatch worker"]
    Points --> Worker
    Worker --> Offers[("Offers and rider slots")]
    Rider --> Accept["Offer acceptance"]
    Offers --> Accept
    Accept --> Data
    Data --> View["Tracking snapshot"]
    Points --> View
    View --> SSE["SSE stream"]
    SSE --> User
    View --> Support["Support tools"]
    Data --> Support
    Support --> User
```

All database shapes refer to tables in the same SQLite file. A single commit can update several of them. The diagram shows data flow. For example, creating a job and changing the order to READY happen in one transaction.

## Lifecycle of one order

1. **Create.** A customer supplies an idempotency key. The server prices menu items in paise and fingerprints the validated request. Repeating the same key and body returns the existing order. Changing the body returns 409. Evaluation accounts can also submit a test total.
2. **Pay.** The webhook handler verifies the timestamp and HMAC over the timestamp, a dot and the exact request bytes. It checks the event type, amount and order state. It commits the event ID, paid flag and audit record together. A paid order remains PLACED until its restaurant accepts it.
3. **Prepare.** The restaurant advances PLACED → ACCEPTED → READY. The final step inserts a durable job. The response does not wait for a rider search.
4. **Offer.** A worker takes a due job under a writer lock. It verifies the order is still READY and unassigned, finds the nearest eligible rider and reserves one slot. The job's next due time becomes the offer deadline.
5. **Accept.** The rider presents their own JWT and offer ID. Inside the transaction the API checks the rider, clock, pending state and freshness. It updates the order only if it is still READY with no rider. A successful acceptance retains the slot, records ASSIGNED, removes the job and considers a paired route. The status remains READY.
6. **Deliver.** Only the assigned rider can advance READY → PICKED_UP → DELIVERED. Delivery releases the slot. Customers can cancel while PLACED or ACCEPTED. The owning restaurant or an admin can also cancel while READY. Cancellation removes the job and closes active offers. Pickup ends the cancellation window.

## Data model

The [executable schema](app/schema.sql) defines the foreign keys, checks and partial unique indexes. IDs are opaque strings, timestamps are Unix seconds and coordinates use latitude and longitude in degrees.

| Records | Key relationships and purpose |
|---|---|
| `actors`, `slots` | Each actor has a role. A rider has one numbered slot per unit of capacity. A slot belongs to exactly one rider. |
| `positions`, `geo` | A rider's internal integer key links the latest GPS fix and its timestamp to one R-tree point. |
| `orders` | Each order links one customer, one restaurant and at most one assigned rider. It stores the drop-off, items, payment state, current status and idempotency fingerprint. |
| `payments` | The provider event ID is the primary key. A unique order ID permits one successful payment per order. |
| `jobs` | At most one row per waiting order. The due-time index supports retries, attempt rounds and offer expiry. |
| `offers` | Many attempts can belong to one order. Each attempt references a specific rider and slot. Active attempts are PENDING or ACCEPTED. |
| `expanded_offers`, `batches` | An expanded offer stores its search radius. A batch stores two ordered stops and their estimated trip distance. Closed stops drop out of the active itinerary. |
| `events` | Append-only application history with a sequence for replay. A unique partial index limits ASSIGNED to one event per order. |
| `limits` | Per-subject support request counter in the current minute. |
| `demo_sessions`, `demo_trips` | An isolated kitchen, rider and customer for a web session, plus automatic delivery controls. The evaluation actor hook uses a separate pool. |

## Three dispatch questions

### What prevents two riders or too many deliveries?

The [worker](app/worker.py) selects and reserves a numbered slot in one `BEGIN IMMEDIATE` transaction. The `active_order` index prevents two concurrent offers for the same order. The `active_slot` index prevents two concurrent uses of one rider slot. Both cover pending and accepted offers, so a capacity-two rider with two unanswered offers is already full.

[Acceptance](app/dispatch.py) also checks how many rows the guarded update changed. A losing request rolls back. The `one_assignment_ever` index protects the permanent assignment event. In-process writers wait in arrival order. SQLite still coordinates separate processes. None of these checks depend on a browser disabling a button.

### What if a rider accepts late?

An offer expires at 30 seconds. The acceptance handler reads the clock after acquiring the writer lock. At or beyond the deadline it returns HTTP 409 even if the worker has not cleaned up yet. The worker marks the offer EXPIRED and tries another eligible rider, excluding previous attempts in this round. If it exhausts the candidates, it waits one second before a new round. Jobs survive process restarts. Accepted trips stay assigned when GPS becomes stale.

### How do location writes scale?

Each ping replaces a single position and R-tree point in one transaction. A five-second interval means 100 active riders produce about 20 position updates per second. Storage for current positions grows with the number of riders, independent of the number of pings. The R-tree narrows the search area, and Haversine distance ranks the candidates using full-precision coordinates. Positions aged 60 seconds or more are excluded. A deterministic rider ID breaks distance ties.

## Routing, tracking and support

- **Surge.** Start within 5 km. If eligible local slots run out and another unreserved READY pickup is nearby, expand to 1.5 times the base radius, up to 100 km. The same freshness and capacity rules apply.
- **Batching.** Two accepted READY orders from the same kitchen can share a trip. The shorter of the two delivery sequences must add at most 1 km and 25% over the longer direct trip. The rider can read the recommended order at `GET /api/riders/{id}/route`. Pickup and delivery remain individual actions.
- **Tracking.** An authorized SSE subscription starts with a snapshot and checks for changes every 0.5 seconds. Reconnecting returns current state. The ETA assumes 20 km/h and multiplies straight-line distance by 1.25. It adds two minutes before pickup and one minute for the first handoff on a paired route. Stale tracking hides coordinates and ETA. Delivery sets ETA to zero.
- **Support.** A local intent classifier selects the question type. The server uses `get_order` to enforce ownership, `get_tracking` for current observations and `classify_delay` for delay questions. Answers use measured state and known timing thresholds. There is no external language model or live traffic feed.

## Deployment and trade-offs

| Choice | Benefit | Limitation and next step |
|---|---|---|
| One replica with SQLite WAL on a mounted volume | A transaction can cover payment, order, queue and reservation changes without distributed locks. | Writes serialize. A single host can fail. For multiple hosts, move the invariants to PostgreSQL with locked job claims and a consistent lock order. |
| Persistent due-time queue | Offers recover after restarts and timeout handling needs no external service. | Idle polling occurs every 100 ms. A worker turn takes up to eight jobs and checks its 20 ms budget between jobs. Measure queue age under bursts. |
| R-tree and latest position | Small storage footprint and precise final distance ranking. | No historical GPS trail or road travel times. A larger fleet could use Redis GEO with timestamp filtering and a routing provider. |
| Snapshot-based SSE | Simple reconnects and no broker. | Rapid intermediate updates can coalesce. Each open stream adds reads. At higher fan-out, publish committed changes through a broker. |
| Evaluation identities and synthetic payments | Reviewers can exercise every role without sharing stored passwords. | Keep evaluation data disposable. Disable these hooks, rotate keys and integrate real identity and payments before accepting real customers. |

## Verification boundary

50,000 orders per day averages about 0.58 creations per second. Peaks, offer polling, location updates and concurrent streams drive the actual load. [RESULTS.md](RESULTS.md) separates local event audits from Railway checks. The corrected fleet client passed locally with an existing backlog. A complete 300-order run on the hosted service remains unverified.

See [README.md](README.md) for setup, evaluation tokens, exact request formats, testing and AI assistance.
