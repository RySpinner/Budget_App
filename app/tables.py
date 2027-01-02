"""Tables whose columns sort by what they hold: money by amount, dates by date.

A table sorts a column by the type of its values, so text like "$1,000.00"
sorts alphabetically. Here money reaches the browser as a number and dates as
dates, and the column's format makes them look right ("$1,000.00", "Nov 2026").

Pages hand over integer cents. They become dollars only here, on their way to
the screen (see `display_dollars` in budget/money.py for the rule).
"""

import pandas as pd
import streamlit as st

from budget.money import cents_from_typed, display_dollars, format_cents


def signed(cents: int) -> str:
    """+$1.00 / -$1.00 / $0.00, for changes."""
    return ("+" if cents > 0 else "") + format_cents(cents)


def display_table(rows: list[dict], money=()) -> pd.DataFrame:
    """Rows as a table, with the `money` columns turned from cents (or None) into dollars to show."""
    table = pd.DataFrame(rows)
    for name in money:
        table[name] = pd.Series([display_dollars(r[name]) for r in rows], dtype="float64")
    return table


def money_column(help: str | None = None):
    return st.column_config.NumberColumn(format="dollar", help=help)


def month_column():
    return st.column_config.DateColumn(format="MMM YYYY")


def day_column():
    return st.column_config.DateColumn(format="MMM D, YYYY")


def show_table(rows: list[dict], *, money=(), changes=(), months=(), days=(), column_config=None, width="stretch"):
    """Show a read-only table. Empty cells show as "—".

    `money` and `changes` name columns of integer cents (`changes` get a + when
    positive); `months` and `days` name columns of dates.
    """
    table = display_table(rows, money=[*money, *changes])
    config = ({name: money_column() for name in money}
              | {name: month_column() for name in months}
              | {name: day_column() for name in days}
              | (column_config or {}))
    if changes:
        # No built-in column format writes "+$5.00", so pandas supplies the text. The value is still a number.
        table = table.style.format({name: lambda dollars: signed(cents_from_typed(dollars)) for name in changes})
    st.dataframe(table, column_config=config, hide_index=True, width=width, placeholder="—")
