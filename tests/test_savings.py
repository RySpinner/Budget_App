"""Savings page figures: bank & cash change, card change, actually saved, per owner."""

from datetime import date

import pytest

from budget.balances import set_opening_balance
from budget.reports import net_worth
from budget.savings import (
    LINE_KEYS, OTHER_PEOPLE, Group, account_months, group_month, groups, month_for_group, savings_series,
)
from budget.transfers import link

D = date
NOV = D(2026, 11, 1)
LATER = D(2027, 6, 1)      # "today", well after the months tested


@pytest.fixture
def setup(conn, basics):
    """Person A (checking + card), person B (checking), Joint (savings). Opening balances on Oct 31."""
    q = lambda sql, *args: conn.execute(sql, args).fetchone()[0]  # noqa: E731
    a = basics["person"]
    b = q("INSERT INTO people (name) VALUES ('Second Person') RETURNING id")
    joint = q("SELECT id FROM people WHERE name = 'Joint'")

    def account(name, owner, cls="asset", typ="checking"):
        return q("INSERT INTO accounts (display_name, institution, owner_person_id, parser_key, account_class, "
                 "account_type) VALUES (%s, 'Fake', %s, 'bcu', %s, %s) RETURNING id", name, owner, cls, typ)

    ids = {"a": a, "b": b, "joint": joint,
           "a_checking": basics["checking"], "a_card": basics["card"],
           "b_checking": account("B checking", b), "joint_savings": account("Joint savings", joint, typ="savings")}
    # Leave the built-in Cash account out of the picture.
    conn.execute("UPDATE accounts SET opening_balance_cents = 0, opening_balance_date = '2026-10-31'")
    set_opening_balance(conn, ids["a_checking"], 300000, D(2026, 10, 31))
    set_opening_balance(conn, ids["a_card"], 90000, D(2026, 10, 31))       # owes $900
    set_opening_balance(conn, ids["b_checking"], 100000, D(2026, 10, 31))
    set_opening_balance(conn, ids["joint_savings"], 1000000, D(2026, 10, 31))
    return ids


@pytest.fixture
def add(add_card_txn, basics):
    def _add(account_id, amount_cents, day, kind="expense", posted=None):
        category = None
        if kind == "expense":
            category = basics["sub"]
        elif kind == "income":
            category = basics["income"]
        return add_card_txn(account_id=account_id, amount_cents=amount_cents, txn_date=day, posted_date=posted,
                            kind=kind, kind_source="parser" if kind else None,
                            category_id=category, category_source="rule" if category else None)
    return _add


def figures(conn, group, month=NOV):
    return month_for_group(conn, month, group, LATER)


def household():
    return Group("Household", None)


def test_card_float(conn, setup, add):
    """November from the design doc: pay in $6,000, $1,000 charged, last month's $2,500 bill paid."""
    s = setup
    set_opening_balance(conn, s["a_card"], 250000, D(2026, 10, 31))      # October's card spending, still owed
    add(s["a_checking"], -600000, "2026-11-01", kind="income")
    add(s["a_card"], 100000, "2026-11-10")
    out = add(s["a_checking"], 250000, "2026-11-20", kind="transfer")
    arrives = add(s["a_card"], -250000, "2026-11-21", kind="transfer")
    link(conn, out, arrives)

    g = figures(conn, Group("A", frozenset({s["a"]})))
    assert g.held_change_cents == 350000                 # bank up $3,500
    assert g.owed_change_cents == -150000                # cards down $1,500
    assert g.saved_cents == 500000                       # actually saved $5,000
    assert (g.income_cents, g.spending_cents) == (600000, 100000)
    assert g.bank["own_cards"] == -250000                # card bills paid
    assert g.cards["own_bank"] == -250000                # card payments received
    assert g.cards["spending"] == 100000                 # charged
    assert g.in_transit_cents == 0 and not g.provisional
    assert g.savings_rate == (500000, 600000)


def test_household_saved_is_net_worth_change(conn, setup, add):
    s = setup
    add(s["a_checking"], -200000, "2026-11-01", kind="income")
    add(s["b_checking"], 5000, "2026-11-03")
    add(s["a_card"], 7000, "2026-11-04")
    add(s["joint_savings"], -1200, "2026-11-30", kind="income")      # interest
    g = figures(conn, household())
    change = net_worth(conn, D(2026, 11, 30)).net_cents - net_worth(conn, D(2026, 10, 31)).net_cents
    assert g.saved_cents == change == 200000 - 5000 - 7000 + 1200
    assert g.other_people_cents == 0


def test_moving_money_between_people(conn, setup, add):
    """A moves $1,000 into joint savings: not saving or spending for anyone."""
    s = setup
    add(s["a_checking"], -200000, "2026-11-01", kind="income")
    out = add(s["a_checking"], 100000, "2026-11-05", kind="transfer")
    arrives = add(s["joint_savings"], -100000, "2026-11-05", kind="transfer")
    link(conn, out, arrives)

    a = figures(conn, Group("A", frozenset({s["a"]})))
    joint = figures(conn, Group("Joint", frozenset({s["joint"]})))
    house = figures(conn, household())
    assert (a.held_change_cents, a.bank[OTHER_PEOPLE], a.saved_cents) == (100000, -100000, 200000)
    assert (joint.held_change_cents, joint.bank[OTHER_PEOPLE], joint.saved_cents) == (100000, 100000, 0)
    assert (house.bank[OTHER_PEOPLE], house.bank["own_bank"], house.saved_cents) == (0, 0, 200000)


def test_joint_pays_a_persons_card(conn, setup, add):
    s = setup
    out = add(s["joint_savings"], 90000, "2026-11-05", kind="transfer")
    arrives = add(s["a_card"], -90000, "2026-11-06", kind="transfer")
    link(conn, out, arrives)
    a = figures(conn, Group("A", frozenset({s["a"]})))
    assert (a.owed_change_cents, a.cards[OTHER_PEOPLE], a.other_people_cents, a.saved_cents) == (-90000, -90000, 90000, 0)
    assert figures(conn, household()).bank["own_cards"] == -90000


def test_groups_add_up_to_household(conn, setup, add):
    s = setup
    add(s["a_checking"], -200000, "2026-11-01", kind="income")
    add(s["a_card"], 4000, "2026-11-02")
    add(s["b_checking"], 3000, "2026-11-03", kind=None)                 # still in Review
    out = add(s["b_checking"], 50000, "2026-11-04", kind="transfer")
    arrives = add(s["joint_savings"], -50000, "2026-11-04", kind="transfer")
    link(conn, out, arrives)
    add(s["a_checking"], 12000, "2026-11-08", kind="transfer")          # not linked yet
    accounts, _ = account_months(conn, NOV)
    parts = [group_month(accounts, Group(n, frozenset({s[n]})), NOV, D(2026, 11, 30)) for n in ("a", "b", "joint")]
    whole = group_month(accounts, household(), NOV, D(2026, 11, 30))
    for attr in ("held_change_cents", "owed_change_cents", "saved_cents", "income_cents", "spending_cents",
                 "pending_cents", "pending_rows"):
        assert sum(getattr(p, attr) for p in parts) == getattr(whole, attr), attr
    for key in LINE_KEYS:
        if key not in (OTHER_PEOPLE, "own_bank"):       # these move between "other people" and "own" by view
            assert sum(p.bank[key] for p in parts) == whole.bank[key], key
    assert whole.provisional and whole.pending_rows == 2
    assert whole.unsorted_cents == -3000 - 12000


def test_start_plus_lines_equals_end(conn, setup, add):
    s = setup
    add(s["a_checking"], -200000, "2026-11-01", kind="income")
    add(s["a_checking"], 2500, "2026-11-02")
    add(s["a_card"], 4000, "2026-11-02")
    add(s["a_checking"], 900, "2026-11-03", kind=None)
    out = add(s["a_checking"], 30000, "2026-11-29", kind="transfer")     # card payment in transit
    arrives = add(s["a_card"], -30000, "2026-11-28", kind="transfer", posted="2026-12-01")
    link(conn, out, arrives)
    for g in (figures(conn, household()), figures(conn, Group("A", frozenset({s["a"]})))):
        assert g.held_start_cents + sum(g.bank.values()) == g.held_end_cents
        assert g.owed_start_cents + sum(g.cards.values()) == g.owed_end_cents
        assert g.income_cents - g.spending_cents + g.adjustments_cents + g.pending_cents == g.saved_cents
        assert g.in_transit_cents == -30000


def test_opening_balances_inside_and_after_the_month(conn, setup, add):
    s = setup
    set_opening_balance(conn, s["joint_savings"], 500000, D(2026, 11, 15))   # starts mid-month
    add(s["joint_savings"], -1000, "2026-11-10", kind="income")              # before its opening: history
    add(s["joint_savings"], -2000, "2026-11-20", kind="income")
    set_opening_balance(conn, s["b_checking"], 100000, D(2026, 12, 15))      # starts after November
    g = figures(conn, household())
    joint = next(a for a in g.accounts if a.id == s["joint_savings"])
    assert (joint.started_this_month, joint.start_cents, joint.end_cents) == (True, 500000, 502000)
    assert s["b_checking"] not in [a.id for a in g.accounts]
    assert g.accounts_not_started == 1
    assert g.bank["income"] == 2000


def test_current_month_runs_to_today_and_future_is_none(conn, setup, add):
    s = setup
    add(s["a_checking"], 1000, "2026-11-05")
    add(s["a_checking"], 2000, "2026-11-25")
    g = month_for_group(conn, NOV, household(), today=D(2026, 11, 10))
    assert (g.end_day, g.spending_cents) == (D(2026, 11, 10), 1000)
    assert month_for_group(conn, D(2026, 12, 1), household(), today=D(2026, 11, 10)) is None
    series = savings_series(conn, NOV, D(2026, 11, 10), household(), months=3)
    assert [m.month for m in series] == [D(2026, 9, 1), D(2026, 10, 1), NOV]


def test_groups_list(conn, setup):
    labels = [g.label for g in groups(conn)]
    assert labels[0] == "Household" and labels[-1] == "Joint"
    assert set(labels[1:-1]) == {"Test Person", "Second Person"}
