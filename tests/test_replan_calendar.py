"""Independent day-by-day enumeration: no call to the production calendar in the oracle."""
from itertools import product
import random

from intelligence.optimization.portfolio_replan import reschedule


def task(key, staff, length, net, risk=0, capital=0, stage="assigned"):
    previous = {"start_day": 1 if staff or length else 0, "end_day": max(length, int(bool(staff))),
                "staff": staff, "net_yuan": 10, "deferred": False}
    return {"id": key, "group": key, "site": key, "lead_days": length, "staff": staff, "stage": stage,
            "net_yuan": 10, "risk_hours": risk, "upfront_yuan": capital, "adjusted_net_yuan": net, "before": previous}


def scenario(limit, end, **changes):
    rules = {"staff_limit": limit, "max_lead_days": end, "max_total_risk_hours": None,
             "risk_penalty_yuan": 1, "budget_yuan": 1000, "max_projects": None}
    return rules, {"staff_limit": limit, "as_of_day": 1, "restore_day": None,
                   "remaining_days": {}, "ready_days": {}, **changes}


def brute_force(rows, rules, c):
    end, today = rules["max_lead_days"], c["as_of_day"]
    cap = [0] + [c["staff_limit"] if not c["restore_day"] or d < c["restore_day"]
                 else rules["staff_limit"] for d in range(1, end + 1)]
    jobs, choices = [], []
    for r in rows:
        if r["stage"] == "in_progress":
            for day in range(today, today + c["remaining_days"][r["id"]]):
                cap[day] -= r["staff"]
            continue
        choices.append([None, *range(max(c["ready_days"][r["site"]], today), end - r["lead_days"] + 2)])
        jobs.append(r)
    best, winner = (), None
    for dates in product(*choices):
        active = [r for r, d in zip(jobs, dates) if d]
        if any(r["adjusted_net_yuan"] <= r["risk_hours"] for r in active):
            continue
        available = cap.copy()
        for r, d in zip(jobs, dates):
            if d:
                for day in range(d, d + r["lead_days"]):
                    available[day] -= r["staff"]
        if min(available) < 0:
            continue
        total = sum(r["adjusted_net_yuan"] - r["risk_hours"] for r in active)
        score = (total, -sum(r["risk_hours"] for r in active), -sum(r["upfront_yuan"] for r in active),
                 -sum(r["lead_days"] for r in active), tuple(d is not None for d in dates))
        if score > best:
            best, winner = score, {r["id"] for r in active}
    return winner, best[0]


def check_random(seed, count):
    rng = random.Random(seed)
    for case in range(count):
        length = rng.randint(3, 7)
        today = rng.randint(1, 2)
        rows = [task(str(i), rng.randint(1, 3), rng.randint(1, min(4, length)),
                     rng.randint(-1, 9), rng.randint(0, 2), rng.randint(0, 4)) for i in range(rng.randint(2, 5))]
        release = {r["site"]: rng.randint(1, length + 1) if rng.random() < 0.5 else 1 for r in rows}
        initial = rng.randint(0, 4)
        recovery = rng.choice([None, rng.randint(today + 1, length)])
        remaining = {}
        if initial and rng.random() < 0.5:
            remaining["running"] = rng.randint(1, length - today + 1)
            rows.append(task("running", rng.randint(1, initial), 2, 3, stage="in_progress"))
        full = max(initial, sum(r["staff"] for r in rows))
        rules, c = scenario(full, length, as_of_day=today, staff_limit=initial, ready_days=release,
                            remaining_days=remaining, restore_day=recovery)
        picked, total = brute_force(rows, rules, c)
        trial = reschedule(rows, rules, c)
        assert trial["after"]["risk_adjusted_utility_yuan"] == total, case
        assert {r["id"] for r in trial["items"] if not r["after"]["deferred"] and r["stage"] == "assigned"} == picked
        for day in range(today, length + 1):
            cap = initial if not recovery or day < recovery else full
            working = [r for r in trial["items"] if r["id"] in picked
                       and r["after"]["start_day"] <= day <= r["after"]["end_day"]]
            assert all(day >= release[r["site"]] for r in working)
            if remaining and day < today + remaining["running"]:
                working.append(rows[-1])
            staff = sum(r["staff"] for r in working)
            assert staff <= cap
            periods = [p for p in trial["schedule"] if p["start_day"] <= day <= p["end_day"]]
            assert sum(p["staff"] for p in periods) == staff
            assert len(periods) <= 1


def test_all_subsets_and_start_days():
    check_random(1337, 80)


def test_delayed_twins_are_not_interchangeable_with_early_jobs():
    jobs = [task("a", 1, 2, 9), task("b", 1, 2, 8), task("c", 1, 2, 7)]
    rules, c = scenario(3, 4, staff_limit=1, ready_days={"a": 3, "b": 3, "c": 1})
    trial = reschedule(jobs, rules, c)
    assert trial["after"]["net_yuan"] == 16
    assert [r["after"]["start_day"] for r in trial["items"]] == [3, None, 1]


def test_zero_duration_reserves_staff_but_an_instant_milestone_needs_no_worker():
    rules, c = scenario(1, 3, as_of_day=2, staff_limit=0, restore_day=3)
    trial = reschedule([task("a", 0, 0, 6), task("b", 1, 0, 3), task("c", 0, 2, 2)], rules, c)
    assert [r["after"]["start_day"] for r in trial["items"]] == [0, 3, 2]
    assert trial["after"]["staff_days"] == 1
    assert trial["after"]["net_yuan"] == 11


def test_milestone_needs_a_ready_site_and_no_saving_is_invented():
    rules, c = scenario(0, 0, ready_days={"a": 3})
    plan = reschedule([task("a", 0, 0, 6)], rules, c)
    assert plan["items"][0]["after"]["deferred"]
    assert plan["after"]["net_yuan"] == 0 and not plan["schedule"]


def test_late_release_prunes_impossible_tail_before_searching_earlier_crews():
    from intelligence.optimization.portfolio_schedule import place
    rows = [task(str(i), 1, 1 if i < 3 else i % 5 + 1, 8) for i in range(25)]
    policy = {"staff_limit": 1, "max_lead_days": 100, "schedule_mode": "staggered",
              "_ready": {str(i): 98 if i < 3 else i - 3 for i in range(25)}}
    # A zero deadline makes any entry into the expensive branch search fail.
    assert place(rows, policy, deadline=0) is None
    policy.update(staff_limit=2, _busy=[(100, 1)])
    assert place(rows, policy, deadline=0) is None
