"""Import pipeline: CSV file -> preview -> (confirm) -> transactions.

Nothing is written to the database until commit_import() is called with a
preview, so the UI (Phase 3) and the command line can both show the counts
first and ask for confirmation.

Deduplication (SPEC section 5, step 4): each row gets a fingerprint built
from account, dates, amount, normalized description and an occurrence index,
where the nth identical row within one file gets index n. Two same-price
coffees on one day are therefore both kept, while importing an overlapping
file again inserts nothing new.

Some banks (SoFi) reword a transaction between exports, which changes its
fingerprint. Their rows are compared with the stored ones by running balance
first: see match_by_balance().
"""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import psycopg

from budget.config import archive_dir
from budget.merchant import clean_merchant
from budget.money import parse_cents
from budget.needs_care import needs_care_reason
from budget.parsers import BALANCE_COLUMNS, PARSERS, get_parser
from budget.parsers.base import REWARDS_CREDIT, ParsedRow, describe
from budget.rules import Rule, first_match, load_rules
from budget.transfers import auto_match


@dataclass
class NewRow:
    parsed: ParsedRow
    fingerprint: str
    merchant: str
    rule: Rule | None = None   # the rule that matched, if any (a category rule or a transfer rule)
    needs_care: str | None = None   # e.g. "ATM / cash": decided by hand in Review, never by rules
    stored_description: str | None = None   # a duplicate the bank has reworded: the description already stored

    @property
    def kind(self) -> str | None:
        """What the row will be stored as: the matching rule's kind, else the parser's kind."""
        return self.rule.kind if self.rule else self.parsed.kind

    @property
    def kind_source(self) -> str | None:
        if self.kind is None:
            return None
        return "parser" if self.kind == self.parsed.kind else "rule"

    @property
    def label(self) -> str:
        """Short description for screens, e.g. "purchase" or "needs care (Venmo / Zelle)"."""
        if self.needs_care:
            return f"needs care ({self.needs_care})"
        return describe(self.kind, self.parsed.amount_cents, self.parsed.reason)


@dataclass
class ImportPreview:
    account_id: int
    account_name: str
    purchaser_id: int
    filename: str
    file_bytes: bytes
    file_sha256: str
    rows_in_file: int
    new_rows: list[NewRow]
    duplicate_rows: list[NewRow]
    excluded_rows: list[ParsedRow]
    already_imported_batch_ids: list[int]   # earlier, non-undone batches of this exact file
    balances: list[tuple[date, int]] | None = None  # end-of-day balances from the file, oldest first (assets only)

    @property
    def uncategorized_count(self) -> int:
        """New rows that will need a category in Review (transfers don't have one)."""
        # A transfer rule leaves category_id None but kind "transfer", so it isn't counted.
        # Rows that need care are counted separately (needs_care_count).
        return sum(1 for n in self.new_rows if n.rule is None and n.kind != "transfer" and not n.needs_care)

    @property
    def needs_care_count(self) -> int:
        """New ATM / Venmo / Zelle / check rows: Review's "Needs care" tab, decided by hand."""
        return sum(1 for n in self.new_rows if n.needs_care)

    @property
    def unknown_kind_count(self) -> int:
        """New rows nobody can classify yet (bank rows); Review decides what they are."""
        return sum(1 for n in self.new_rows if n.kind is None)

    @property
    def reworded_count(self) -> int:
        """Duplicates recognised by their running balance although the bank changed the description."""
        return sum(1 for d in self.duplicate_rows if d.stored_description is not None)

    @property
    def transfer_count(self) -> int:
        """New transfer legs (e.g. card payments). They are linked to the other account's leg on import when that's unambiguous."""
        return sum(1 for n in self.new_rows if n.kind == "transfer")


def normalize_description(text: str) -> str:
    return " ".join(text.upper().split())


def fingerprint(account_id: int, row: ParsedRow, occurrence: int) -> str:
    parts = [
        str(account_id),
        row.txn_date.isoformat() if row.txn_date else "",
        row.posted_date.isoformat() if row.posted_date else "",
        str(row.amount_cents),
        normalize_description(row.raw_description),
        str(occurrence),
    ]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def fingerprint_rows(account_id: int, rows: list[ParsedRow]) -> list[tuple[ParsedRow, str]]:
    """Fingerprint each row, numbering identical rows 1, 2, 3... within the file."""
    seen = Counter()
    result = []
    for row in rows:
        key = (row.txn_date, row.posted_date, row.amount_cents, normalize_description(row.raw_description))
        seen[key] += 1
        result.append((row, fingerprint(account_id, row, seen[key])))
    return result


@dataclass
class StoredRow:
    """An already imported transaction, as far as match_by_balance() needs it."""
    fingerprint: str
    txn_date: date | None
    amount_cents: int
    raw_description: str
    balance_cents: int | None


def load_stored_rows(conn: psycopg.Connection, account_id: int, rows: list[ParsedRow],
                     balance_column: str) -> list[StoredRow]:
    """The account's imported transactions on the dates that appear in `rows`.

    The running balance is read from raw_row, so this also works for rows
    imported before balances were used to find duplicates.
    """
    return [
        StoredRow(fp, day, amount, description, parse_cents(balance) if balance and balance.strip() else None)
        for fp, day, amount, description, balance in conn.execute(
            """SELECT fingerprint, txn_date, amount_cents, raw_description, raw_row->>%s
                 FROM transactions
                WHERE account_id = %s AND source = 'import' AND txn_date = ANY(%s)
                ORDER BY id""",
            (balance_column, account_id, [r.txn_date for r in rows]),
        )
    ]


def match_by_balance(account_id: int, rows: list[ParsedRow],
                     stored: list[StoredRow]) -> list[tuple[str, StoredRow | None]]:
    """Pair each row with the stored transaction it repeats, for banks that reword descriptions.

    Returns (fingerprint, stored row or None if the row is new), in the order of `rows`.

    Date and amount must always agree. Beyond that, the surest matches are made first:
      1. same running balance and same description;
      2. same running balance (the bank reworded the row);
      3. same description (the running balance was restated, or is missing).
    A stored transaction is used up once matched, so two real transactions
    that look alike in the file need two stored ones to both be duplicates.
    """
    def description(r):
        return normalize_description(r.raw_description)

    passes = [
        lambda r: None if r.balance_cents is None else (r.balance_cents, description(r)),
        lambda r: r.balance_cents,
        description,
    ]
    matches: list[StoredRow | None] = [None] * len(rows)
    unused = list(stored)
    for key in passes:
        for i, row in enumerate(rows):
            if matches[i] is not None or key(row) is None:
                continue
            for candidate in unused:
                if (candidate.txn_date, candidate.amount_cents, key(candidate)) == \
                        (row.txn_date, row.amount_cents, key(row)):
                    matches[i] = candidate
                    unused.remove(candidate)
                    break

    # A new row takes the first free occurrence number: the usual one may already
    # belong to a different transaction with the same description.
    taken = {s.fingerprint for s in stored}
    result = []
    for row, match in zip(rows, matches):
        if match is not None:
            result.append((match.fingerprint, match))
            continue
        occurrence = 1
        while (fp := fingerprint(account_id, row, occurrence)) in taken:
            occurrence += 1
        taken.add(fp)
        result.append((fp, None))
    return result


def decode_csv(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")  # some banks still export Windows-1252


def detect_account(conn: psycopg.Connection, data: bytes) -> int | None:
    """Guess which active account a file belongs to, or None if unsure.

    An account fits if its parser can read the file. The guess is used only
    when exactly one active account fits; with two accounts from the same
    bank, the user picks. (Masked card numbers inside descriptions are often
    per-merchant virtual numbers, so they are not used.)
    """
    text = decode_csv(data)
    readable: dict[str, bool] = {}
    candidates = []
    for account_id, parser_key in conn.execute(
        "SELECT id, parser_key FROM accounts WHERE active AND parser_key IS NOT NULL ORDER BY id"
    ):
        if parser_key not in readable:
            try:
                PARSERS[parser_key](text)
                readable[parser_key] = True
            except (KeyError, ValueError):
                readable[parser_key] = False
        if readable[parser_key]:
            candidates.append(account_id)
    return candidates[0] if len(candidates) == 1 else None


def end_of_day_balances(rows: list[ParsedRow]) -> list[tuple[date, int]]:
    """The balance at the end of each day, from rows that carry a running balance.

    Within one day the export's own order decides which row came last. Exports
    list rows either newest first or oldest first; the dates tell which. If
    every row is on the same day, newest first is assumed (BCU's order).
    Returned oldest first.
    """
    with_balance = [r for r in rows if r.balance_cents is not None]
    if not with_balance:
        return []
    days = [r.txn_date or r.posted_date for r in with_balance]
    oldest_first = days[0] < days[-1]
    balances: dict[date, int] = {}
    for day, row in zip(days, with_balance):
        if oldest_first or day not in balances:   # keep the day's last row in time
            balances[day] = row.balance_cents
    return sorted(balances.items())


def preview_import(conn: psycopg.Connection, account_id: int, filename: str, data: bytes) -> ImportPreview:
    account = conn.execute(
        "SELECT display_name, parser_key, owner_person_id, account_class FROM accounts WHERE id = %s", (account_id,)
    ).fetchone()
    if account is None:
        raise ValueError(f"No account with id {account_id}")
    account_name, parser_key, owner_id, account_class = account
    if parser_key is None:
        raise ValueError(f"{account_name} has no parser; its transactions are entered by hand")

    parsed = get_parser(parser_key)(decode_csv(data))
    if account_class == "liability":
        # On a credit card, anything that isn't a payment or transfer is a purchase, refund or fee.
        # Rewards credits are the exception: they wait in Review (income vs negative expense is OPEN).
        parsed = [replace(r, kind="expense") if r.kind is None and r.reason != REWARDS_CREDIT else r
                  for r in parsed]
    kept = [r for r in parsed if r.kind != "excluded"]
    excluded = [r for r in parsed if r.kind == "excluded"]

    # For each kept row: its fingerprint, whether it's already stored, and the stored
    # description if the bank has reworded it since.
    identified: list[tuple[str, bool, str | None]] = []
    if parser_key in BALANCE_COLUMNS:
        stored = load_stored_rows(conn, account_id, kept, BALANCE_COLUMNS[parser_key])
        for row, (fp, match) in zip(kept, match_by_balance(account_id, kept, stored)):
            reworded = match is not None and (
                normalize_description(match.raw_description) != normalize_description(row.raw_description))
            identified.append((fp, match is not None, match.raw_description if reworded else None))
    else:
        fingerprints = [fp for _, fp in fingerprint_rows(account_id, kept)]
        existing = {
            r[0]
            for r in conn.execute("SELECT fingerprint FROM transactions WHERE fingerprint = ANY(%s)", (fingerprints,))
        }
        identified = [(fp, fp in existing, None) for fp in fingerprints]

    rules = load_rules(conn)
    new_rows, duplicate_rows = [], []
    for row, (fp, is_duplicate, stored_description) in zip(kept, identified):
        care = needs_care_reason(row.raw_description, row.kind)
        rule = None if care else first_match(rules, row.raw_description, account_id, row.amount_cents,
                                             row.kind, "parser" if row.kind else None)
        merchant = rule.merchant_name if rule and rule.merchant_name else clean_merchant(row.raw_description)
        (duplicate_rows if is_duplicate else new_rows).append(
            NewRow(parsed=row, fingerprint=fp, merchant=merchant, rule=rule, needs_care=care,
                   stored_description=stored_description))
    sha = hashlib.sha256(data).hexdigest()
    earlier = [
        r[0]
        for r in conn.execute(
            "SELECT id FROM import_batches WHERE file_sha256 = %s AND reverted_at IS NULL ORDER BY id", (sha,)
        )
    ]

    return ImportPreview(
        account_id=account_id,
        account_name=account_name,
        purchaser_id=owner_id,
        filename=Path(filename).name,
        file_bytes=data,
        file_sha256=sha,
        rows_in_file=len(parsed),
        new_rows=new_rows,
        duplicate_rows=duplicate_rows,
        excluded_rows=excluded,
        already_imported_batch_ids=earlier,
        # Only asset accounts for now: how a card export states what is owed hasn't been seen yet.
        balances=end_of_day_balances(kept) if account_class == "asset" else [],
    )


def commit_import(conn: psycopg.Connection, preview: ImportPreview, archive: Path | None = None) -> int:
    """Write the batch and its new rows, archive the original file. Returns the batch id.

    Afterwards the transfer matcher links any transfer legs it can (see
    budget/transfers.py), in this file or with rows already imported.

    Everything happens in one database transaction; if archiving the file
    fails, nothing is written.
    """
    archive = archive or archive_dir()
    with conn.transaction():
        batch_id = conn.execute(
            """
            INSERT INTO import_batches
                (account_id, filename, file_sha256, rows_in_file, rows_inserted, rows_duplicate, rows_excluded)
            VALUES (%s, %s, %s, %s, 0, 0, %s)
            RETURNING id
            """,
            (preview.account_id, preview.filename, preview.file_sha256, preview.rows_in_file, len(preview.excluded_rows)),
        ).fetchone()[0]

        inserted = 0
        for new in preview.new_rows:
            row = new.parsed
            cur = conn.execute(
                """
                INSERT INTO transactions
                    (source, account_id, txn_date, posted_date, amount_cents, raw_description, merchant,
                     kind, kind_source, category_id, category_source, rule_id,
                     purchaser_id, fingerprint, import_batch_id, raw_row, parser_hint, needs_care)
                VALUES ('import', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (fingerprint) DO NOTHING
                """,
                (preview.account_id, row.txn_date, row.posted_date, row.amount_cents, row.raw_description,
                 new.merchant, new.kind, new.kind_source,
                 new.rule.category_id if new.rule else None,
                 "rule" if new.rule and new.rule.category_id is not None else None,
                 new.rule.id if new.rule else None,
                 preview.purchaser_id, new.fingerprint, batch_id, json.dumps(row.raw_row), row.reason,
                 new.needs_care),
            )
            inserted += cur.rowcount

        # Balances as the bank states them. A later import of the same day replaces the
        # earlier one (an export taken mid-day may not have had the whole day yet).
        for as_of, balance in preview.balances or []:
            conn.execute(
                """
                INSERT INTO balance_snapshots (account_id, as_of_date, balance_cents, source, import_batch_id)
                VALUES (%s, %s, %s, 'import', %s)
                ON CONFLICT (account_id, as_of_date, source)
                DO UPDATE SET balance_cents = EXCLUDED.balance_cents, import_batch_id = EXCLUDED.import_batch_id
                """,
                (preview.account_id, as_of, balance, batch_id),
            )

        # Link transfer legs to the other account's leg where that's unambiguous (SPEC 6a).
        auto_match(conn)

        # Rows that became duplicates since the preview (rare) count as duplicates.
        duplicates = len(preview.duplicate_rows) + (len(preview.new_rows) - inserted)
        conn.execute(
            "UPDATE import_batches SET rows_inserted = %s, rows_duplicate = %s WHERE id = %s",
            (inserted, duplicates, batch_id),
        )

        archive.mkdir(parents=True, exist_ok=True)
        (archive / f"{batch_id:06d}_{preview.filename}").write_bytes(preview.file_bytes)

    return batch_id


def undo_import(conn: psycopg.Connection, batch_id: int) -> int:
    """Delete the rows a batch inserted (and the balances it recorded) and mark it reverted.
    Returns rows deleted.

    The archived file is kept, so the batch can be re-imported later.
    """
    with conn.transaction():
        batch = conn.execute(
            "SELECT reverted_at FROM import_batches WHERE id = %s FOR UPDATE", (batch_id,)
        ).fetchone()
        if batch is None:
            raise ValueError(f"No import batch {batch_id}")
        if batch[0] is not None:
            raise ValueError(f"Batch {batch_id} was already undone at {batch[0]}")
        deleted = conn.execute("DELETE FROM transactions WHERE import_batch_id = %s", (batch_id,)).rowcount
        conn.execute("DELETE FROM balance_snapshots WHERE import_batch_id = %s", (batch_id,))
        conn.execute("UPDATE import_batches SET reverted_at = now() WHERE id = %s", (batch_id,))
    return deleted

