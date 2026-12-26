"""Bounded overflow search and two-stop routing. Called inside dispatch transactions."""
from . import config as cfg
from .geo import km, nearest


def under_pressure(db, job):
    # The caller already established that there is no eligible local slot.
    # Count the current job plus at least one other unreserved local pickup.
    waiting = db.execute("""
        SELECT a.lat,a.lng FROM jobs j JOIN orders o ON o.id=j.order_id
        JOIN actors a ON a.id=o.restaurant_id
        WHERE j.order_id<>? AND o.status='READY' AND o.rider_id IS NULL
        AND NOT EXISTS(SELECT 1 FROM demo_sessions d WHERE d.customer=o.customer_id)
        AND NOT EXISTS(SELECT 1 FROM offers f WHERE f.order_id=j.order_id
                       AND f.state IN ('PENDING','ACCEPTED'))""", (job["order_id"],))
    return any(km(job["lat"], job["lng"], *point) <= cfg.RADIUS for point in waiting)


def select_rider(db, job, now, tried):
    args = (db, job["lat"], job["lng"], now, tried, job["demo_rider"])
    candidate = nearest(*args, radius=cfg.RADIUS)
    expanded = min(100, cfg.RADIUS * 1.5)
    if (not candidate and not job["demo_rider"] and expanded > cfg.RADIUS
            and under_pressure(db, job)):
        return nearest(*args, radius=expanded), expanded
    return candidate, None


def plan_pair(db, rider, oid):
    """Only group two accepted orders before either has left the same kitchen."""
    stops = db.execute("""
        SELECT o.id,o.status,o.restaurant_id,o.lat,o.lng,a.lat AS y,a.lng AS x
        FROM offers f JOIN orders o ON o.id=f.order_id
        JOIN actors a ON a.id=o.restaurant_id
        WHERE f.rider_id=? AND f.state='ACCEPTED' LIMIT 3""", (rider,)).fetchall()
    if len(stops) != 2 or any(s["status"] != "READY" for s in stops):
        return
    a, b = stops
    if oid not in (a["id"], b["id"]) or a["restaurant_id"] != b["restaurant_id"]:
        return
    # The inter-stop distance is identical in both permutations.
    (short, first), (long, second) = sorted(
        (km(s["y"], s["x"], s["lat"], s["lng"]), s["id"]) for s in stops)
    length = short + km(a["lat"], a["lng"], b["lat"], b["lng"])
    if length - long <= min(1.0, long * 0.25) + 1e-9:
        db.execute("INSERT INTO batches(first_stop,second_stop,distance_km) VALUES(?,?,?)",
                   (first, second, length))


def prior_stop(db, order):
    row = db.execute("""
        SELECT o.lat,o.lng FROM batches b JOIN orders o ON o.id=b.first_stop
        WHERE b.second_stop=? AND o.rider_id=? AND o.status IN ('READY','PICKED_UP')
        ORDER BY b.id DESC LIMIT 1""", (order["id"], order["rider_id"])).fetchone()
    return tuple(row) if row else None


def itinerary(db, rider, now):
    rows = db.execute("""
        SELECT f.id,f.state,o.id AS oid,o.lat,o.lng,a.lat AS y,a.lng AS x,e.radius_km
        FROM offers f JOIN orders o ON o.id=f.order_id
        JOIN actors a ON a.id=o.restaurant_id
        LEFT JOIN expanded_offers e ON e.offer_id=f.id
        WHERE f.rider_id=? AND (f.state='ACCEPTED' OR
                              (f.state='PENDING' AND f.expires_at>?))
        ORDER BY f.created_at""", (rider, now)).fetchall()
    pending, active, routes = [], {}, []
    for r in rows:
        if r["state"] == "PENDING":
            pending.append(dict(offer_id=r["id"], order_id=r["oid"],
                                surge=r["radius_km"] is not None,
                                radius_km=r["radius_km"] or cfg.RADIUS))
        else:
            active[r["oid"]] = r
    for oid in list(active):
        pairs = db.execute("SELECT * FROM batches WHERE second_stop=? ORDER BY id DESC", (oid,))
        for b in pairs:
            if b["first_stop"] in active and oid in active:
                ids = [b["first_stop"], oid]
                routes.append(dict(order_ids=ids, batched=True,
                                   distance_km=round(b["distance_km"], 3)))
                for stop in ids:
                    del active[stop]
                break
    for oid, r in active.items():
        distance = km(r["y"], r["x"], r["lat"], r["lng"])
        routes.append(dict(order_ids=[oid], batched=False, distance_km=round(distance, 3)))
    return dict(pending=pending, routes=routes)
