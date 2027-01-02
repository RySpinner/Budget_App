"""SoFi can reword a transaction between exports; the running balance identifies it."""

import pytest

from budget.importer import commit_import, preview_import, undo_import

HEADER = "Date,Description,Type,Amount,Current balance,Status\n"


@pytest.fixture
def sofi(conn, basics):
    return conn.execute(
        "INSERT INTO accounts (display_name, institution, owner_person_id, parser_key, account_class, account_type) "
        "VALUES ('Fake SoFi', 'SoFi', %s, 'sofi', 'asset', 'checking') RETURNING id", (basics["person"],),
    ).fetchone()[0]


@pytest.fixture
def preview(conn, sofi):
    return lambda *lines: preview_import(conn, sofi, "sofi.csv", (HEADER + "\n".join(lines) + "\n").encode())


@pytest.fixture
def load(conn, preview, tmp_path):
    return lambda *lines: commit_import(conn, preview(*lines), archive=tmp_path)


def new(p):
    return [(n.parsed.raw_description, n.parsed.balance_cents) for n in p.new_rows]


def test_reworded_row_is_a_duplicate(conn, sofi, preview, load):
    load("2026-11-02,FAKE CAFE 123,DEBIT_CARD,-8.88,1,091.12,Posted")
    p = preview("2026-11-03,FAKE STORE,DEBIT_CARD,-5,1086.12,Posted",
                "2026-11-02,Fake Cafe Springfield,PURCHASE,-8.88,1091.12,Posted")
    assert new(p) == [("FAKE STORE", 108612)]
    assert [d.stored_description for d in p.duplicate_rows] == ["FAKE CAFE 123"]
    assert p.reworded_count == 1


def test_same_file_again_is_all_duplicates(preview, load):
    lines = ["2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,82.24,Posted", "2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,91.12,Posted"]
    load(*lines)
    p = preview(*lines)
    assert (len(p.new_rows), len(p.duplicate_rows), p.reworded_count) == (0, 2, 0)


def test_same_amount_with_another_balance_is_new(preview, load):
    load("2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,91.12,Posted")
    p = preview("2026-11-02,OTHER CAFE,DEBIT_CARD,-8.88,82.24,Posted",
                "2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,91.12,Posted")
    assert new(p) == [("OTHER CAFE", 8224)]


def test_new_row_with_the_old_description_of_a_reworded_one(conn, sofi, preview, load):
    """The stored coffee was reworded, and a second coffee now carries its old description."""
    load("2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,91.12,Posted")
    lines = ["2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,82.24,Posted", "2026-11-02,Reworded Cafe,PURCHASE,-8.88,91.12,Posted"]
    assert new(preview(*lines)) == [("FAKE CAFE", 8224)]
    load(*lines)     # the fingerprint must not clash with the stored coffee's
    assert conn.execute("SELECT count(*) FROM transactions WHERE account_id = %s", (sofi,)).fetchone()[0] == 2
    assert new(preview(*lines)) == []


def test_balance_that_comes_back_the_same_day(preview, load):
    """+10, -10, +10: two real deposits end on the same balance."""
    first = "2026-11-02,DEPOSIT A,ACH,10,110,Posted"
    back = "2026-11-02,PURCHASE,DEBIT_CARD,-10,100,Posted"
    load(first)
    p = preview("2026-11-02,DEPOSIT B,ACH,10,110,Posted", back, first)
    assert new(p) == [("DEPOSIT B", 11000), ("PURCHASE", 10000)]


def test_restated_balance_falls_back_to_the_description(preview, load):
    load("2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,91.12,Posted")
    assert new(preview("2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,86.12,Posted")) == []


def test_undo_and_import_again_clears_old_duplicates(conn, sofi, preview, load):
    """How to clean up duplicates stored before balances were compared."""
    load("2026-11-02,FAKE CAFE,DEBIT_CARD,-8.88,91.12,Posted")
    later = ["2026-11-03,FAKE STORE,DEBIT_CARD,-5,86.12,Posted", "2026-11-02,Reworded Cafe,PURCHASE,-8.88,91.12,Posted"]
    batch = load(later[0])
    conn.execute(     # the duplicate the old importer would have stored
        """INSERT INTO transactions (source, account_id, txn_date, amount_cents, raw_description, purchaser_id,
                                     fingerprint, import_batch_id, raw_row)
           SELECT source, account_id, txn_date, amount_cents, 'Reworded Cafe', purchaser_id, 'old-duplicate', %s, raw_row
             FROM transactions WHERE account_id = %s AND raw_description = 'FAKE CAFE'""", (batch, sofi))
    undo_import(conn, batch)
    load(*later)
    rows = conn.execute("SELECT raw_description FROM transactions WHERE account_id = %s ORDER BY txn_date", (sofi,)).fetchall()
    assert rows == [("FAKE CAFE",), ("FAKE STORE",)]
