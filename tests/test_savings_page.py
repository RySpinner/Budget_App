"""Smoke tests for the Savings page."""

from datetime import date, timedelta
from pathlib import Path

import psycopg
import pytest
from streamlit.testing.v1 import AppTest

from budget.balances import set_opening_balance
from budget.transactions import add_manual
from budget.transfers import link

PAGE = Path(__file__).resolve().parent.parent / "app" / "views" / "savings_page.py"


@pytest.fixture(scope="module")
def db(committed_database_url):
    first = date.today().replace(day=1)
    before = first - timedelta(days=1)
    with psycopg.connect(committed_database_url) as conn:
        q = lambda sql, *args: conn.execute(sql, args).fetchone()[0]  # noqa: E731
        pat = q("INSERT INTO people (name) VALUES ('Pat') RETURNING id")
        joint = q("SELECT id FROM people WHERE name = 'Joint'")

        def account(name, owner, cls, typ):
            return q("INSERT INTO accounts (display_name, institution, owner_person_id, account_class, account_type)"
                     " VALUES (%s, 'Fake', %s, %s, %s) RETURNING id", name, owner, cls, typ)

        checking = account("Pat checking", pat, "asset", "checking")
        card = account("Pat card", pat, "liability", "credit_card")
        savings = account("Joint savings", joint, "asset", "savings")
        conn.execute("UPDATE accounts SET opening_balance_cents = 0, opening_balance_date = %s", (before,))
        set_opening_balance(conn, checking, 300000, before)
        set_opening_balance(conn, card, 50000, before)
        set_opening_balance(conn, savings, 1000000, before)
        income = q("INSERT INTO categories (name, kind) VALUES ('Fake Income', 'income') RETURNING id")
        pay = q("INSERT INTO categories (name, parent_id) VALUES ('Fake Pay', %s) RETURNING id", income)
        add_manual(conn, txn_date=first, amount_cents=-200000, description="Fake employer",
                   purchaser_id=pat, category_id=pay, account_id=checking)
        add_manual(conn, txn_date=first, amount_cents=4500, description="Fake shop", purchaser_id=pat,
                   account_id=card)
        out = add_manual(conn, txn_date=first, amount_cents=100000, description="To savings", purchaser_id=pat,
                         account_id=checking)
        arrives = add_manual(conn, txn_date=first, amount_cents=-100000, description="From checking",
                             purchaser_id=pat, account_id=savings)
        link(conn, out, arrives)
    return committed_database_url


def run(db, monkeypatch):
    monkeypatch.setenv("BUDGET_DATABASE_URL", db)
    return AppTest.from_file(str(PAGE), default_timeout=15).run()


def test_household(db, monkeypatch):
    app = run(db, monkeypatch)
    assert not app.exception, app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Actually saved"] == "$1,955.00"            # $2,000 pay - $45 on the card
    assert metrics["Bank & cash"] == "$15,000.00"              # 3,000 + 10,000 + 2,000 pay
    assert metrics["Owed on cards"] == "$545.00"
    assert metrics["Savings rate"] == "98%"
    assert any(h.value == "Why the bank & cash balance changed" for h in app.header)


def test_one_person(db, monkeypatch):
    app = run(db, monkeypatch)
    app.button_group[0].set_value("Pat").run()
    assert not app.exception, app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Bank & cash"] == "$4,000.00"               # moved $1,000 into joint savings
    assert metrics["Actually saved"] == "$1,955.00"            # the move isn't spending
    summary = app.dataframe[0].value
    lines = dict(zip(summary.iloc[:, 0], summary["Amount"]))
    assert lines["+ Moved to other people's accounts"] == "+$1,000.00"
