import pytest

from app.services.optimizer import baseline, calculate_metrics, solve


@pytest.fixture
def sample_problem():
    demand = [
        {"Zone_ID": "Z1", "Zone_Name": "Critical zone", "Resource_ID": "R002",
         "Resource_Name": "Water", "Unit": "Bottle", "Unit_Cost": 30,
         "Need": 100, "Critical": True, "Alert_Level": "Critical", "Gap_Score": 90},
        {"Zone_ID": "Z2", "Zone_Name": "Normal zone", "Resource_ID": "R002",
         "Resource_Name": "Water", "Unit": "Bottle", "Unit_Cost": 30,
         "Need": 100, "Critical": False, "Alert_Level": "OK", "Gap_Score": 20},
    ]
    stock = [
        {"Inventory_ID": "I1", "Resource_ID": "R002", "Zone_ID": "S1",
         "Organization_ID": "O1", "Organization_Name": "Store 1", "Available_Qty": 120,
         "Distances": {"Z1": 10, "Z2": 30}},
    ]
    distances = {("S1", "Z1"): 10, ("S1", "Z2"): 30}
    weights = {"Z1": 1.9, "Z2": 1.2}
    return demand, stock, distances, weights


def test_baselines_never_exceed_stock_or_need(sample_problem):
    demand, stock, distances, weights = sample_problem
    for method in ("greedy", "equal_split", "nearest_first"):
        result = baseline(method, demand, stock, distances, weights)
        assert sum(x["Quantity"] for x in result["lines"]) <= 120
        by_zone = {}
        for line in result["lines"]:
            by_zone[line["To_Zone_ID"]] = by_zone.get(line["To_Zone_ID"], 0) + line["Quantity"]
        assert by_zone.get("Z1", 0) <= 100
        assert by_zone.get("Z2", 0) <= 100


def test_metrics_calculate_critical_coverage(sample_problem):
    demand, _, distances, weights = sample_problem
    lines = [{"To_Zone_ID": "Z1", "Resource_ID": "R002", "Quantity": 50, "Distance_Km": 10}]
    metrics = calculate_metrics(demand, lines, distances, weights)
    assert metrics["Coverage_Pct"] == 25.0
    assert metrics["Critical_Coverage_Pct"] == 50.0


def test_lp_requires_pulp_or_returns_feasible_integer_lines(sample_problem):
    demand, stock, distances, weights = sample_problem
    try:
        import pulp  # noqa: F401
    except ImportError:
        with pytest.raises(RuntimeError, match="PuLP is not installed"):
            solve(demand, stock, distances, weights, 0.60)
        return
    result = solve(demand, stock, distances, weights, 0.60)
    assert sum(line["Quantity"] for line in result["lines"]) <= 120
    assert all(isinstance(line["Quantity"], int) for line in result["lines"])
    critical_allocated = sum(line["Quantity"] for line in result["lines"] if line["To_Zone_ID"] == "Z1")
    assert critical_allocated >= 60 or result["metrics"]["Critical_Shortfall"] > 0
