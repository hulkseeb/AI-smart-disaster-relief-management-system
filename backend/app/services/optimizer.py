"""Phase 2 allocation optimization. Pure allocation algorithms live here; DB I/O is in allocation_service.py."""
from __future__ import annotations

from collections import defaultdict
from math import ceil

RESOURCE_WEIGHTS = {
    "R001": 1.30,  # rice
    "R002": 1.50,  # drinking water
    "R003": 0.85,  # blanket
    "R004": 1.50,  # medicine
    "R005": 1.30,  # baby food
    "R006": 1.00,  # shelter tent
    "R007": 0.85,  # hygiene kit
}
DISTANCE_PENALTY = 0.015
MAX_DISTANCE_KM = 150.0


def _source_key(s):
    return str(s["Inventory_ID"])


def _zone_key(d):
    return str(d["Zone_ID"])


def _demand_key(d):
    return (str(d["Zone_ID"]), str(d["Resource_ID"]))


def _routes_for_resource(resource_id, demand, stock, distances):
    needs = {str(d["Zone_ID"]): max(0, int(ceil(float(d["Need"]))))
             for d in demand if str(d["Resource_ID"]) == str(resource_id)}
    stores = [s for s in stock if str(s["Resource_ID"]) == str(resource_id) and int(s["Available_Qty"]) > 0]
    routes = []
    for store in stores:
        for zone_id, need in needs.items():
            if need <= 0:
                continue
            dist = distances.get((str(store.get("Zone_ID") or ""), zone_id))
            if dist is None:
                dist = store.get("Distances", {}).get(zone_id)
            if dist is None or float(dist) > MAX_DISTANCE_KM:
                continue
            routes.append((store, zone_id, float(dist)))
    return needs, stores, routes


def solve(demand, stock, distances, weights, min_share=0.60):
    """Solve a separate integer LP per resource. Returns positive allocation lines and metrics.

    A penalized critical_shortfall variable makes the minimum-share rule soft when stock is
    physically insufficient; the returned critical_shortfall is visible to the coordinator.
    """
    try:
        import pulp
    except ImportError as exc:
        raise RuntimeError("PuLP is not installed. Run: pip install pulp") from exc

    lines = []
    objective_total = 0.0
    total_cost = 0.0
    critical_shortfall_total = 0.0
    resources = sorted({str(d["Resource_ID"]) for d in demand})

    for resource_id in resources:
        needs, stores, routes = _routes_for_resource(resource_id, demand, stock, distances)
        if not needs or not stores or not routes:
            continue
        total_need = sum(needs.values())
        if total_need <= 0:
            continue
        problem = pulp.LpProblem(f"allocation_{resource_id}", pulp.LpMaximize)
        x = {}
        for idx, (store, zone_id, dist) in enumerate(routes):
            x[idx] = pulp.LpVariable(
                f"x_{idx}", lowBound=0,
                upBound=max(0, int(store["Available_Qty"])), cat=pulp.LpInteger
            )

        # One shortage slack per critical destination; this records when the configured
        # minimum share cannot be reached because of insufficient or unreachable stock.
        critical_zones = {str(d["Zone_ID"]) for d in demand
                          if str(d["Resource_ID"]) == resource_id and d.get("Critical")}
        slack = {z: pulp.LpVariable(f"critical_shortfall_{i}", lowBound=0)
                 for i, z in enumerate(sorted(critical_zones)) if needs.get(z, 0) > 0}
        unmet = {z: pulp.LpVariable(f"unmet_demand_{i}", lowBound=0)
                 for i, z in enumerate(sorted(needs)) if needs.get(z, 0) > 0}

        for store in stores:
            idxs = [i for i, route in enumerate(routes) if _source_key(route[0]) == _source_key(store)]
            if idxs:
                problem += pulp.lpSum(x[i] for i in idxs) <= int(store["Available_Qty"])
        for zone_id, need in needs.items():
            idxs = [i for i, route in enumerate(routes) if route[1] == zone_id]
            allocated = pulp.lpSum(x[i] for i in idxs) if idxs else 0
            if idxs:
                problem += allocated <= need
            # Explicit shortage variable: it absorbs demand that cannot be met with available stock.
            problem += allocated + unmet[zone_id] >= need
        for zone_id, shortage in slack.items():
            idxs = [i for i, route in enumerate(routes) if route[1] == zone_id]
            allocated = pulp.lpSum(x[i] for i in idxs) if idxs else 0
            problem += allocated + shortage >= float(min_share) * needs[zone_id]

        # Weighted coverage is dimensionless; distance is normalized by total need so the
        # penalty remains comparable across resources with different units/quantities.
        coverage_terms = []
        for idx, (store, zone_id, dist) in enumerate(routes):
            w = float(weights.get(zone_id, 1.0))
            importance = RESOURCE_WEIGHTS.get(resource_id, 1.0)
            coverage_terms.append((w * importance / max(needs[zone_id], 1)) * x[idx])
        distance_term = pulp.lpSum(
            (route[2] / MAX_DISTANCE_KM / max(total_need, 1)) * x[idx]
            for idx, route in enumerate(routes)
        )
        # A large penalty on failure to meet critical minimums, while keeping the model feasible.
        critical_penalty = pulp.lpSum(slack.values()) * 1000.0 / max(total_need, 1)
        shortage_penalty = pulp.lpSum(
            (float(weights.get(z, 1.0)) * RESOURCE_WEIGHTS.get(resource_id, 1.0) /
             max(needs[z], 1)) * unmet[z] * 0.25 for z in unmet
        )
        problem += (pulp.lpSum(coverage_terms) - DISTANCE_PENALTY * distance_term
                    - critical_penalty - shortage_penalty)
        status = problem.solve(pulp.PULP_CBC_CMD(msg=False, timeLimit=30))
        if pulp.LpStatus[status] != "Optimal":
            raise RuntimeError(f"LP solver could not find an optimal plan for resource {resource_id}: {pulp.LpStatus[status]}")

        objective_total += float(pulp.value(problem.objective) or 0)
        critical_shortfall_total += sum(float(pulp.value(v) or 0) for v in slack.values())
        for idx, (store, zone_id, dist) in enumerate(routes):
            qty = int(round(float(pulp.value(x[idx]) or 0)))
            if qty <= 0:
                continue
            need = needs[zone_id]
            zone_info = next(d for d in demand if str(d["Zone_ID"]) == zone_id and str(d["Resource_ID"]) == resource_id)
            lines.append({
                "Inventory_ID": store["Inventory_ID"],
                "Organization_ID": store.get("Organization_ID"),
                "From_Zone_ID": store.get("Zone_ID"),
                "To_Zone_ID": zone_id,
                "Resource_ID": resource_id,
                "Quantity": qty,
                "Distance_Km": round(dist, 2),
                "Priority_Weight": round(float(weights.get(zone_id, 1.0)), 3),
                "Explanation": (
                    f"Send {qty} {zone_info.get('Unit') or 'units'} of {zone_info.get('Resource_Name') or resource_id} "
                    f"from {store.get('Organization_Name') or store['Inventory_ID']} ({dist:.1f} km) to "
                    f"{zone_info.get('Zone_Name') or zone_id}: {zone_info.get('Alert_Level') or 'standard'} priority, "
                    f"gap score {float(zone_info.get('Gap_Score') or 0):.1f}; covers "
                    f"{min(100, qty / max(need, 1) * 100):.1f}% of forecast need."
                ),
                "Need": need,
                "Critical": bool(zone_info.get("Critical")),
            })
            total_cost += qty * float(zone_info.get("Unit_Cost") or 0)

    metrics = calculate_metrics(demand, lines, distances, weights)
    metrics.update({"Objective_Value": round(objective_total, 4), "Total_Cost": round(total_cost, 2),
                    "Critical_Shortfall": round(critical_shortfall_total, 2)})
    return {"lines": lines, "metrics": metrics}


def _allocate_targets(targets, stock, distances, mode):
    """Turn per-zone targets into source-specific shipments, respecting each stock row."""
    remaining = {str(s["Inventory_ID"]): int(s["Available_Qty"]) for s in stock}
    lines = []
    routes = []
    target_rank = {id(t): i for i, t in enumerate(targets)}
    for target in targets:
        for s in stock:
            if str(s["Resource_ID"]) != str(target["Resource_ID"]):
                continue
            d = distances.get((str(s.get("Zone_ID") or ""), str(target["Zone_ID"])))
            if d is None:
                d = s.get("Distances", {}).get(str(target["Zone_ID"]))
            if d is not None and float(d) <= MAX_DISTANCE_KM:
                routes.append((float(d), target_rank[id(target)], s, target))
    if mode == "greedy":
        routes.sort(key=lambda row: (row[1], row[0]))
    else:
        routes.sort(key=lambda row: (row[0], row[1]))
    for dist, _, store, target in routes:
        key = str(store["Inventory_ID"])
        if target["Remaining"] <= 0 or remaining[key] <= 0:
            continue
        qty = min(target["Remaining"], remaining[key])
        if qty <= 0:
            continue
        target["Remaining"] -= qty
        remaining[key] -= qty
        lines.append({
            "Inventory_ID": store["Inventory_ID"], "Organization_ID": store.get("Organization_ID"),
            "From_Zone_ID": store.get("Zone_ID"), "To_Zone_ID": target["Zone_ID"],
            "Resource_ID": target["Resource_ID"], "Quantity": qty, "Distance_Km": round(dist, 2),
            "Priority_Weight": round(float(target.get("Weight", 1)), 3),
            "Explanation": f"{mode}: send {qty} units from {store.get('Organization_Name') or key} "
                           f"({dist:.1f} km) to {target.get('Zone_Name') or target['Zone_ID']}; "
                           f"zone gap score {float(target.get('Gap_Score') or 0):.1f}.",
            "Need": target["Need"], "Critical": target.get("Critical", False),
        })
    return lines


def baseline(method, demand, stock, distances, weights):
    """Greedy, nearest-first and equal-split comparison plans."""
    targets = []
    for d in demand:
        need = max(0, int(ceil(float(d["Need"]))))
        if need:
            targets.append({**d, "Need": need, "Remaining": need,
                            "Weight": float(weights.get(str(d["Zone_ID"]), 1.0))})
    if method == "equal_split":
        by_resource = defaultdict(list)
        for t in targets:
            by_resource[str(t["Resource_ID"])].append(t)
        for resource_targets in by_resource.values():
            for t in resource_targets:
                t["Remaining"] = max(0, int(ceil(sum(x["Need"] for x in resource_targets) / len(resource_targets))))
                t["Need"] = t["Remaining"]
    elif method == "greedy":
        targets.sort(key=lambda t: (not t.get("Critical", False), -t["Weight"], -t["Need"]))
    elif method == "nearest_first":
        nearest = {}
        for t in targets:
            ds = [distances.get((str(s.get("Zone_ID") or ""), str(t["Zone_ID"])))
                  for s in stock if str(s["Resource_ID"]) == str(t["Resource_ID"])]
            valid = [float(v) for v in ds if v is not None and float(v) <= MAX_DISTANCE_KM]
            nearest[(t["Zone_ID"], t["Resource_ID"])] = min(valid) if valid else 1e9
        targets.sort(key=lambda t: (nearest[(t["Zone_ID"], t["Resource_ID"])],
                                    not t.get("Critical", False), -t["Weight"]))
    else:
        raise ValueError("Unknown baseline method")
    lines = _allocate_targets(targets, stock, distances, method)
    metrics = calculate_metrics(demand, lines, distances, weights)
    total_cost = sum(int(l["Quantity"]) * float(next((d.get("Unit_Cost", 0) for d in demand
                      if str(d["Resource_ID"]) == str(l["Resource_ID"])), 0) or 0) for l in lines)
    metrics.update({"Objective_Value": 0.0, "Total_Cost": round(total_cost, 2), "Critical_Shortfall": 0.0})
    return {"lines": lines, "metrics": metrics}


def calculate_metrics(demand, lines, distances, weights):
    needed = defaultdict(int)
    allocated = defaultdict(int)
    critical = set()
    zone_weight = {}
    for d in demand:
        key = (str(d["Zone_ID"]), str(d["Resource_ID"]))
        needed[key] += max(0, int(ceil(float(d["Need"]))))
        zone_weight[str(d["Zone_ID"])] = float(weights.get(str(d["Zone_ID"]), 1.0))
        if d.get("Critical"):
            critical.add(key)
    transport = 0.0
    for line in lines:
        key = (str(line["To_Zone_ID"]), str(line["Resource_ID"]))
        allocated[key] += int(line["Quantity"])
        transport += int(line["Quantity"]) * float(line.get("Distance_Km") or 0)
    total_need = sum(needed.values())
    total_allocated = sum(min(allocated[k], v) for k, v in needed.items())
    zone_coverage = [min(1.0, allocated[k] / v) for k, v in needed.items() if v > 0]
    weighted = sum((min(1.0, allocated[k] / v) * zone_weight.get(k[0], 1.0))
                   for k, v in needed.items() if v > 0)
    critical_cov = [min(1.0, allocated[k] / needed[k]) for k in critical if needed.get(k, 0) > 0]
    return {
        "Coverage_Pct": round(100 * total_allocated / total_need, 2) if total_need else 0.0,
        "Weighted_Coverage": round(weighted, 4),
        "Critical_Coverage_Pct": round(100 * sum(critical_cov) / len(critical_cov), 2) if critical_cov else 100.0,
        "Lowest_Zone_Coverage_Pct": round(100 * min(zone_coverage), 2) if zone_coverage else 0.0,
        "Transport_Unit_Km": round(transport, 2),
        "Allocated_Units": total_allocated,
        "Demand_Units": total_need,
        "Shortage_Units": max(0, total_need - total_allocated),
        "Line_Count": len(lines),
    }
