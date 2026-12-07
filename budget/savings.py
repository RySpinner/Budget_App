"""Savings: how each person's (or the household's) accounts changed in a month.

Design: docs/design/monthly-savings.md (agreed 2026-12-07).

Three numbers that always add up, for a group of accounts (one owner, or all):

    bank & cash change  -  change in what the cards owe  -  money moved in from other people
        =  actually saved

For the whole household the "other people" part is $0, so actually saved is
just the change in net worth.

Why the cards matter: card spending leaves the bank when the bill is paid,
usually the next month. Bank balances alone lag the spending by about a month.

Everything is by POSTING date (balance_date), the same basis as the account
balances and the books check, so start + the month's rows = end exactly.

Groups follow the account's OWNER (a person or Joint), not the purchaser of a
row: that's what balances and bank statements follow.

Amounts: every row's effect on the household is -amount_cents (the sign
convention: positive = against the household, for every account). For an
asset that is the change in money held; for a card it is minus the change in
money owed.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

import psycopg

from budget.reports import add_months, as_of_day, month_end

JOINT = "Joint"

# What a row is, seen from its group. Same keys for bank and card accounts.
INCOME = "income"
SPENDING = "spending"
OWN_CARDS = "own_cards"          # transfer whose other side is one of the group's cards
OWN_BANK = "own_bank"            # transfer whose other side is one of the group's bank / cash accounts
OTHER_PEOPLE = "other_people"    # transfer whose other side belongs to someone outside the group
WAITING = "waiting"              # transfer with no other side linked yet (Review)
ADJUSTMENT = "adjustment"        # balance adjustment (Accounts page)
UNSORTED = "unsorted"            # kind not known yet (Review)
LINE_KEYS = (INCOME, SPENDING, OWN_CARDS, OWN_BANK, OTHER_PEOPLE, WAITING, ADJUSTMENT, UNSORTED)


@dataclass
class Flow:
    """One account's rows in the month, summed by kind and by the transfer's other account."""
    kind: str | None
    other_account_id: int | None
    other_owner_id: int | None
    other_class: str | None
    effect_cents: int                # effect on the household: -sum(amount_cents)
    rows: int


@dataclass
class AccountMonth:
    id: int
    display_name: str
    account_class: str               # asset or liability
    account_type: str
    owner_id: int
    owner: str
    active: bool
    started_this_month: bool         # opening balance falls inside the month
    start_cents: int                 # account's own terms: money held (asset) / owed (card)
    end_cents: int
    flows: list[Flow] = field(default_factory=list)

    @property
    def change_cents(self) -> int:
        return self.end_cents - self.start_cents

    @property
    def is_card(self) -> bool:
        return self.account_class == "liability"


@dataclass
class Group:
    """Whose money: a label and the owners it covers (None = everyone: the household)."""
    label: str
    owner_ids: frozenset[int] | None

    def covers(self, owner_id: int | None) -> bool:
        return owner_id is not None and (self.owner_ids is None or owner_id in self.owner_ids)


@dataclass
class GroupMonth:
    group: Group
    month: date
    start_day: date                  # last day of the previous month
    end_day: date                    # month end, or today for the current month
    accounts: list[AccountMonth]
    held_start_cents: int            # bank & cash
    held_end_cents: int
    owed_start_cents: int            # cards
    owed_end_cents: int
    bank: dict[str, int]             # bank & cash lines, as change in money held
    cards: dict[str, int]            # card lines, as change in money owed
    pending_rows: int                # rows still in Review, or transfers waiting for their other side
    accounts_not_started: int        # opening balance after the end of the month (left out)

    @property
    def held_change_cents(self) -> int:
        return self.held_end_cents - self.held_start_cents

    @property
    def owed_change_cents(self) -> int:
        return self.owed_end_cents - self.owed_start_cents

    @property
    def other_people_cents(self) -> int:
        """Money moved in from other people's accounts (negative = moved out to them)."""
        return self.bank[OTHER_PEOPLE] - self.cards[OTHER_PEOPLE]

    @property
    def saved_cents(self) -> int:
        """Bank & cash change - card change - money moved in from other people."""
        return self.held_change_cents - self.owed_change_cents - self.other_people_cents

    # How "saved" breaks down. income - spending + adjustments + pending = saved.
    @property
    def income_cents(self) -> int:
        return self.bank[INCOME] - self.cards[INCOME]

    @property
    def spending_cents(self) -> int:
        """Spending, refunds netted: paid from the bank plus charged on cards."""
        return -self.bank[SPENDING] + self.cards[SPENDING]

    @property
    def adjustments_cents(self) -> int:
        return self.bank[ADJUSTMENT] - self.cards[ADJUSTMENT]

    @property
    def unsorted_cents(self) -> int:
        """Rows still in Review (kind unknown), plus transfers with no other side linked yet."""
        return (self.bank[UNSORTED] - self.cards[UNSORTED]) + (self.bank[WAITING] - self.cards[WAITING])

    @property
    def in_transit_cents(self) -> int:
        """Transfers within the group whose two sides post in different months (e.g. a card
        payment leaving checking on the 31st and reaching the card on the 2nd). $0 otherwise."""
        return (self.bank[OWN_BANK] + self.bank[OWN_CARDS]) - (self.cards[OWN_BANK] + self.cards[OWN_CARDS])

    @property
    def pending_cents(self) -> int:
        return self.unsorted_cents + self.in_transit_cents

    @property
    def provisional(self) -> bool:
        """True while something could still change the figures: Review rows, unlinked or in-transit transfers."""
        return self.pending_rows > 0 or self.pending_cents != 0

    @property
    def savings_rate(self) -> tuple[int, int] | None:
        """(saved, income) for the page to show as a percentage; None without income."""
        return (self.saved_cents, self.income_cents) if self.income_cents > 0 else None


def groups(conn: psycopg.Connection) -> list[Group]:
    """Household first, then each person who owns an account (by name), then Joint."""
    people = conn.execute(
        """SELECT p.id, p.name FROM people p
            WHERE EXISTS (SELECT 1 FROM accounts a WHERE a.owner_person_id = p.id)
            ORDER BY p.name = %s, p.name""",
        (JOINT,),
    ).fetchall()
    return [Group("Household", None)] + [Group(name, frozenset({pid})) for pid, name in people]


def account_months(conn: psycopg.Connection, month: date, through: date | None = None
                   ) -> tuple[list[AccountMonth], int]:
    """Every account's start, end and rows for the month (to `through` if earlier).

    Returns (accounts, number left out because their opening balance is after the month).
    An account whose opening balance falls inside the month starts from that balance.
    """
    end = min(month_end(month), through) if through else month_end(month)
    before = month - timedelta(days=1)       # last day of the previous month
    rows = conn.execute(
        """
        SELECT a.id, a.display_name, a.account_class, a.account_type, a.owner_person_id, p.name, a.active,
               a.opening_balance_date IS NOT NULL AND a.opening_balance_date > %(before)s,
               account_balance(a.id, GREATEST(%(before)s, COALESCE(a.opening_balance_date, %(before)s))),
               account_balance(a.id, %(end)s)
          FROM accounts a JOIN people p ON p.id = a.owner_person_id
         WHERE a.opening_balance_date IS NULL OR a.opening_balance_date <= %(end)s
         ORDER BY a.account_class, a.display_name
        """,
        {"before": before, "end": end},
    ).fetchall()
    accounts = {r[0]: AccountMonth(*r) for r in rows}
    not_started = conn.execute(
        "SELECT count(*) FROM accounts WHERE opening_balance_date > %s", (end,)).fetchone()[0]

    flows = conn.execute(
        """
        SELECT t.account_id, t.kind, o.account_id, oa.owner_person_id, oa.account_class,
               -sum(t.amount_cents)::bigint, count(*)
          FROM transactions t
          JOIN accounts a ON a.id = t.account_id
          LEFT JOIN transactions o ON o.transfer_id = t.transfer_id AND o.id <> t.id
          LEFT JOIN accounts oa ON oa.id = o.account_id
         WHERE t.balance_date <= %(end)s
           AND t.balance_date > GREATEST(%(before)s, COALESCE(a.opening_balance_date, %(before)s))
         GROUP BY 1, 2, 3, 4, 5
        """,
        {"before": before, "end": end},
    ).fetchall()
    for account_id, *rest in flows:
        if account_id in accounts:
            accounts[account_id].flows.append(Flow(*rest))
    return list(accounts.values()), not_started


def classify(flow: Flow, group: Group) -> str:
    """Which line a flow belongs on, seen from `group`."""
    if flow.kind == "income":
        return INCOME
    if flow.kind == "expense":
        return SPENDING
    if flow.kind == "adjustment":
        return ADJUSTMENT
    if flow.kind is None:
        return UNSORTED
    # A transfer.
    if flow.other_account_id is None:
        return WAITING
    if not group.covers(flow.other_owner_id):
        return OTHER_PEOPLE
    return OWN_CARDS if flow.other_class == "liability" else OWN_BANK


def group_month(accounts: list[AccountMonth], group: Group, month: date, end_day: date,
                not_started: int = 0) -> GroupMonth:
    """Sum the group's accounts into the page's lines."""
    mine = [a for a in accounts if group.covers(a.owner_id)]
    bank = dict.fromkeys(LINE_KEYS, 0)
    cards = dict.fromkeys(LINE_KEYS, 0)
    pending_rows = 0
    for a in mine:
        for f in a.flows:
            key = classify(f, group)
            if key in (UNSORTED, WAITING):
                pending_rows += f.rows
            if a.is_card:
                cards[key] -= f.effect_cents     # card terms: change in money owed
            else:
                bank[key] += f.effect_cents      # bank terms: change in money held
    held = [a for a in mine if not a.is_card]
    owed = [a for a in mine if a.is_card]
    return GroupMonth(
        group=group, month=month, start_day=month - timedelta(days=1), end_day=end_day, accounts=mine,
        held_start_cents=sum(a.start_cents for a in held), held_end_cents=sum(a.end_cents for a in held),
        owed_start_cents=sum(a.start_cents for a in owed), owed_end_cents=sum(a.end_cents for a in owed),
        bank=bank, cards=cards, pending_rows=pending_rows, accounts_not_started=not_started,
    )


def month_for_group(conn: psycopg.Connection, month: date, group: Group, today: date) -> GroupMonth | None:
    """The group's figures for a month, to today for the current month. None for a future month."""
    end_day = as_of_day(month, today)
    if end_day is None:
        return None
    accounts, not_started = account_months(conn, month, through=end_day)
    return group_month(accounts, group, month, end_day, not_started)


def savings_series(conn: psycopg.Connection, last_month: date, today: date, group: Group,
                   months: int = 12) -> list[GroupMonth]:
    """The group's figures for each of the last `months` months, oldest first (future months left out)."""
    series = []
    for n in range(months - 1, -1, -1):
        gm = month_for_group(conn, add_months(last_month, -n), group, today)
        if gm is not None:
            series.append(gm)
    return series
