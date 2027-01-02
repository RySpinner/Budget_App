"""Notes on the Review page. AppTest can't edit data_editor cells, so the
editor is replaced by one that returns the table with the edits made."""

from pathlib import Path

import psycopg
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from budget.seed import CATEGORIES_FILE, load_toml, seed_categories

PAGE = Path(__file__).resolve().parent.parent / "app" / "views" / "review_page.py"


@pytest.fixture(scope="module")
def db(committed_database_url):
    with psycopg.connect(committed_database_url) as conn:
        seed_categories(conn, load_toml(CATEGORIES_FILE))
    return committed_database_url


@pytest.fixture
def rows(db):
    """Three uncategorized rows (C already has a note) and one check; returns description -> id."""
    with psycopg.connect(db) as conn:
        conn.execute("DELETE FROM transactions")
        person = conn.execute("INSERT INTO people (name) VALUES ('P') ON CONFLICT (name) DO UPDATE "
                              "SET name = EXCLUDED.name RETURNING id").fetchone()[0]
        cash = conn.execute("SELECT id FROM accounts WHERE account_type = 'cash'").fetchone()[0]
        return {
            name: conn.execute(
                "INSERT INTO transactions (source, account_id, txn_date, amount_cents, raw_description, merchant, "
                "kind, kind_source, purchaser_id, needs_care, note) VALUES ('manual', %s, '2026-10-20', 4000, %s, %s, "
                "'expense', 'manual', %s, %s, %s) RETURNING id", (cash, name, name, person, care, note),
            ).fetchone()[0]
            for name, care, note in [("SHOP A", None, None), ("SHOP B", None, None), ("SHOP C", None, "old note"),
                                     ("CHECK 1", "paper check", None)]
        }


def save(db, monkeypatch, button, edits):
    """Open the page with `edits` ({row id: {column: value}}) made, press a button, return the page."""
    def fake_editor(table, **kwargs):
        assert "Note" not in kwargs["disabled"]
        table = table.copy().astype(object)
        for txn_id, values in edits.items():
            for column, value in values.items():
                if column == "Category":
                    value = next(o for o in kwargs["column_config"]["Category"]["type_config"]["options"]
                                 if value in str(o))
                table.loc[table["id"] == txn_id, column] = value
        return table

    monkeypatch.setenv("BUDGET_DATABASE_URL", db)
    monkeypatch.setattr(st, "data_editor", fake_editor)
    app = AppTest.from_file(str(PAGE), default_timeout=10).run()
    assert not app.exception
    app = next(b for b in app.button if b.key == button).click().run()
    assert not app.exception
    return app


def stored(db, txn_id):
    with psycopg.connect(db) as conn:
        return conn.execute("SELECT note, category_id IS NOT NULL, raw_description FROM transactions WHERE id = %s",
                            (txn_id,)).fetchone()


def test_notes_saved_with_and_without_category(db, rows, monkeypatch):
    app = save(db, monkeypatch, "save_uncategorized", {
        rows["SHOP A"]: {"Category": "Coffee", "Note": " beans "},
        rows["SHOP B"]: {"Note": "ask about this"},
    })
    assert stored(db, rows["SHOP A"]) == ("beans", True, "SHOP A")
    assert stored(db, rows["SHOP B"]) == ("ask about this", False, "SHOP B")
    assert stored(db, rows["SHOP C"]) == ("old note", False, "SHOP C")
    assert app.success[0].value == "Saved 2 rows. 1 row got a note only and stays here until it has a category."


def test_existing_note_kept_or_cleared(db, rows, monkeypatch):
    save(db, monkeypatch, "save_uncategorized", {rows["SHOP C"]: {"Category": "Coffee"}})
    assert stored(db, rows["SHOP C"])[:2] == ("old note", True)
    with psycopg.connect(db) as conn:
        conn.execute("UPDATE transactions SET category_id = NULL, category_source = NULL WHERE id = %s",
                     (rows["SHOP C"],))
    save(db, monkeypatch, "save_uncategorized", {rows["SHOP C"]: {"Note": None}})
    assert stored(db, rows["SHOP C"])[:2] == (None, False)


def test_needs_care_note_without_category(db, rows, monkeypatch):
    save(db, monkeypatch, "save_care", {rows["CHECK 1"]: {"Note": "plumber"}})
    assert stored(db, rows["CHECK 1"])[:2] == ("plumber", False)


def test_saved_message_does_not_shift_the_page(db, rows, monkeypatch):
    """If it did, the browser would rebuild the tables on the next edit."""
    def position_of_tabs(app):
        return next(i for i, item in app.main.children.items()
                    if app.tabs[0] in getattr(item, "children", {}).values())

    app = save(db, monkeypatch, "save_uncategorized", {rows["SHOP A"]: {"Note": "x"}})
    assert app.success
    with_message = position_of_tabs(app)
    app.run()
    assert not app.success
    assert position_of_tabs(app) == with_message
