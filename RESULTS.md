# Tomato verification · 26 December 2026

The application revision for these checks is [5dcf500](https://github.com/Manaswi-prog/tomato-dispatch/commit/5dcf5006b092cbf8e15ba2d900391548bcb8b59c). This is a single-host evaluation service with synthetic users and mock payments.

## Integration suite

All **20 tests passed** on Python 3.12.16 with SQLite 3.55.0. [Test output](evidence/tests.txt) includes concurrent acceptance, duplicate payments, capacity, late offers, order permissions, tracking, support, demo isolation, two-stop planning, cancellation, surge and a 128-ping write burst racing dispatch. Run `python -m unittest discover -v`.

## Current workload

The [fleet check](evidence/live-dispatch.mjs) seeds 100 moving riders with two slots each, five kitchens and 50 customers. It schedules 300 orders over 90 seconds and requires every delivery within 120 seconds. Each order uses an idempotency key, payment signature and normal role transitions. The script checks order IDs, rider ownership, unique acceptances and deliveries. Each rider finishes its accepted offers before polling again. These are simulated trips with a 1.2-second pause after pickup.

Use Node 22 or later against your own disposable evaluation instance.

```sh
TARGET_URL=http://127.0.0.1:8000 node evidence/live-dispatch.mjs
```

The [local run and database audit](evidence/local-final.json) recorded 300 assigned and delivered, 1,749 location updates, peak occupancy of two, no duplicate assignments and no capacity violations. The client finished in 95.960 s. The 95th percentile time from READY to the first offer was 1.069 s. The maximum was 2.578 s. The audit replays committed events in database sequence using `scripts.simulate.audit`. This run used a fresh SQLite file on a memory-backed filesystem.

## Railway evaluation service

[Storefront](https://tomato-api-evaluation-8174d10f.up.railway.app/) · [Swagger](https://tomato-api-evaluation-8174d10f.up.railway.app/docs) · [Layout check](https://tomato-api-evaluation-8174d10f.up.railway.app/eval/layout) · [Check results](evidence/railway.json)

| Check | Result on the deployed application |
|---|---|
| Health | HTTP 200 and embedded worker healthy |
| Contract | Idempotent creation, signed payment, replay rejection, assignment, delivery and grounded support passed |
| Two-stop delivery and surge | Closer destination first, third slot blocked, 7.5 km fallback confirmed |
| Storefront | Automatic checkout, tracker, delivery and support passed. Manual restaurant and rider actions showed Delivered in Admin |
| Responsive layouts | The same-origin Chromium previews at 320, 390 and 768 px passed horizontal fit and panel checks. Physical devices were outside this check |
| HTTP telemetry | Railway observed zero 5xx responses across 7,435 requests in its initial five-minute check |
| 300-order fleet | **Unverified on Railway.** The first attempt hit HTTP 503 while waiting for SQLite. The second ended with an order-ID mismatch |

The original live client accepted every offer it saw in the area. Comparing the two deployments' status request paths found 11 earlier test orders advancing on the new deployment. Five new orders had only two successful status updates when the run ended. The client counted unrelated trips toward its stopping condition. The checked-in client now filters offers against the IDs it creates before accepting them, and checks the returned IDs at acceptance and delivery. Use a clean evaluation environment for a fresh end-to-end result. No conclusion about 50,000 sustained daily orders follows from these measurements.


## Local rerun with a prior queue

To reproduce the live mismatch, a fresh local API was seeded with eleven paid READY orders at the same kitchen coordinates before the new fleet started. The corrected client ignored all eleven older orders. It assigned and delivered all 300 new orders in **106.536 seconds** with 100 riders, 1,982 location pings and a peak of two accepted offers per rider. This is a [local client result](evidence/local-backlog.json). It does not replace an independent live check. Set `TEST_CENTER='{"lat":23.2599,"lng":77.4126}'` to use a fixed point when reproducing a backlog.

## Earlier local HTTP workloads

Each run used a fresh local SQLite file, Uvicorn on loopback, generated JWTs and signed mock payments. The first two scenarios used one embedded worker. The final burst used two independent worker processes against one database. Rider capacity was two in every run.

| Scenario | 300 orders | 200 orders | Two workers |
|---|---:|---:|---:|
| Riders | 100 | 100 | 10 |
| Arrival schedule | 120 s | 20 s | All at once |
| Simulated trip time | 4 s | 4 s | 2 s |
| Location pings | 2,700 | 600 | 16 |
| Assigned and delivered | 300 | 200 | 30 |
| Duplicate assignments | 0 | 0 | 0 |
| Capacity violations | 0 | 0 | 0 |
| Peak active orders per rider | 2 | 2 | 2 |
| READY to first offer, p95 | 0.148 s | 1.237 s | 2.236 s |
| READY to first offer, maximum | 1.329 s | 1.543 s | 2.245 s |
| READY to acceptance, p95 | 1.106 s | 4.558 s | 2.875 s |
| Full elapsed time including deliveries and polling shutdown | 133.97 s | 27.96 s | 6.92 s |

For the 300-order run, 119.626 seconds elapsed between the first and last PLACED events. The last assignment was recorded 128.435 seconds after the first order and the last delivery at 132.889 seconds. The two-minute window applies to arrivals. The process continued until every simulated trip finished.

The database audit counts ASSIGNED events per order and replays assignments and deliveries in commit sequence to detect capacity overflows. It checks that all simulated IDs were assigned and delivered. These scenarios use a controlled fleet with no unrelated orders or cancellations.

[300-order output](evidence/run-300.json) · [200-order output](evidence/run-200.json) · [Two-worker output](evidence/run-two-workers.json)

## Earlier independent checks

- Live SSE demo. The stream reflected READY, PICKED_UP, movement from a 213-second ETA to a 34-second ETA and DELIVERED with no live GPS. Both support questions returned the observed PICKED_UP state.
- Real timeout. With two online riders, the EXPIRED event occurred 30.043 seconds after the first OFFERED event. The old offer returned HTTP 409 and the second rider accepted. The automated test also verifies late acceptance when cleanup has been deliberately delayed.
- Two-worker burst. The first twenty slots filled. Later jobs could use slots as earlier trips finished. Run with RUN_WORKER=0, two instances of python -m app.worker and the following workload.

```sh
python -m scripts.simulate --riders 10 --orders 30 --seconds 0 --trip-seconds 2 --audit-db
```

## Scope of the earlier runs

These are local simulations. They do not validate a public deployment, real network latency, large simultaneous SSE audiences, a full day at city scale or the evaluator's private client. The simulator moves riders along synthetic paths and compresses trips. The ETA is a distance estimate. Docker, the reverse proxy and the GitHub Actions workflow were provided as configuration and have not been executed here.
