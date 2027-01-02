"""Table columns hold numbers and dates, so the browser sorts them by value, and typed amounts are saved as cents.

AppTest can't edit data_editor cells, so edits are made by a stand-in editor, as in test_review_notes.py.
"""

from datetime import date
from pathlib import Path

import pandas as pd
import psycopg
import pytest
import streamlit as st
from pandas.api.types import is_numeric_dtype
from streamlit.testing.v1 import AppTest

from app.tables import display_table, signed
from budget.budgets import set_budget
from budget.rules import create_rule
from budget.seed import CATEGORIES_FILE, load_toml, seed_categories
from budget.transactions import add_manual

PAGES = Path(__file__).resolve().parent.parent / "app" / "views"
THIS_MONTH = date.today().replace(day=1)


def test_signed():
    assert [signed(c) for c in (100000, -500, 0)] == ["+$1,000.00", "-$5.00", "$0.00"]


def test_display_table_is_numeric_even_when_empty():
    table = display_table([{"a": 100000, "b": None}, {"a": -500, "b": None}], money=["a", "b"])
    assert table["a"].tolist() == [1000.0, -5.0]
    assert is_numeric_dtype(table["b"])


@pytest.fixture(scope="module")
def db(committed_database_url):
    with psycopg.connect(committed_database_url) as conn:
        seed_categories(conn, load_toml(CATEGORIES_FILE))
        person = conn.execute("INSERT INTO people (name) VALUES ('Pat') RETURNING id").fetchone()[0]
        fuel, transport = (conn.execute("SELECT id FROM categories WHERE name = %s", (n,)).fetchone()[0]
                           for n in ("Fuel", "Transportation"))
        set_budget(conn, transport, THIS_MONTH, 20000)
        create_rule(conn, "fake gas", fuel, min_amount_cents=1000)
        for cents, category in [(100000, fuel), (4500, fuel), (-999, fuel), (2000, None)]:
            add_manual(conn, txn_date=THIS_MONTH, amount_cents=cents, description="Fake shop",
                       purchaser_id=person, category_id=category)
    return committed_database_url


def run(page, db, monkeypatch):
    monkeypatch.setenv("BUDGET_DATABASE_URL", db)
    app = AppTest.from_file(str(PAGES / page), default_timeout=15).run()
    assert not app.exception, app.exception
    return app


@pytest.mark.parametrize("page", ["dashboard_page.py", "savings_page.py", "accounts_page.py", "budgets_page.py",
                                  "rules_page.py", "review_page.py", "transactions_page.py"])
def test_no_amount_or_month_is_shown_as_text(page, db, monkeypatch):
    tables = []
    real_editor, real_dataframe = st.data_editor, st.dataframe
    monkeypatch.setattr(st, "data_editor", lambda t, **k: tables.append(t) or real_editor(t, **k))
    monkeypatch.setattr(st, "dataframe", lambda t, **k: tables.append(t) or real_dataframe(t, **k))
    run(page, db, monkeypatch)
    assert tables
    for table in tables:
        table = getattr(table, "data", table)   # a styled table keeps its values in .data
        for name in table.columns:
            for value in table[name]:
                if isinstance(value, str) and name != "Status":
                    assert not value.lstrip("+-").startswith("$"), (name, value)
                    assert name not in ("Month", "On", "From", "Date"), (name, value)


def edit(monkeypatch, column, change):
    """Make st.data_editor return the table with `change(table)` put in `column`, where the table has it."""
    def fake_editor(table, **kwargs):
        table = table.copy()
        if column in table and column not in kwargs["disabled"]:
            table[column] = pd.Series(change(table), dtype="float64")
        return table
    monkeypatch.setattr(st, "data_editor", fake_editor)


def press(app, label):
    return next(b for b in app.button if b.label == label).click().run()


def test_new_budgets_are_saved_in_cents(db, monkeypatch):
    typed = {"Transportation": 0.0, "Dining & Going Out": 1200.10}
    edit(monkeypatch, "New amount", lambda t: [typed.get(c) for c in t["Category"]])
    app = press(run("budgets_page.py", db, monkeypatch), "Save 2 budgets")
    assert not app.exception and not app.error
    with psycopg.connect(db) as conn:
        saved = dict(conn.execute("SELECT c.name, b.monthly_amount_cents FROM budgets b "
                                  "JOIN categories c ON c.id = b.category_id").fetchall())
    assert saved == {"Transportation": 0, "Dining & Going Out": 120010}


def rule_amounts(db):
    with psycopg.connect(db) as conn:
        return conn.execute("SELECT min_amount_cents, max_amount_cents FROM rules").fetchone()


def test_rule_amounts(db, monkeypatch):
    save = "Save changes and re-run rules"
    edit(monkeypatch, "Max amount", lambda t: [200.10])
    press(run("rules_page.py", db, monkeypatch), save)
    assert rule_amounts(db) == (1000, 20010)     # the minimum was left alone

    edit(monkeypatch, "Max amount", lambda t: [12.345])
    app = press(run("rules_page.py", db, monkeypatch), save)
    assert "fractions of a cent" in app.error[0].value
    assert rule_amounts(db) == (1000, 20010)     # nothing saved

    edit(monkeypatch, "Min amount", lambda t: [None])
    press(run("rules_page.py", db, monkeypatch), save)
    assert rule_amounts(db) == (None, 20010)
