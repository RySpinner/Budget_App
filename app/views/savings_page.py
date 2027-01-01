"""Savings: did the bank accounts go up or down this month, and how much was actually saved?

For the household, or one owner's accounts (a person, or Joint):
    bank & cash change - change in what the cards owe - money moved in from other people
        = actually saved
Card spending leaves the bank only when the bill is paid, so bank balances on
their own lag spending by about a month; taking the cards into account fixes that.

Groups follow each account's owner. Money moved between two people's accounts
is shown on its own line and is neither saving nor spending.
By posting date, like the balances. Design: docs/design/monthly-savings.md.
"""

from datetime import date

import pandas as pd
import streamlit as st

from app import charts
from app.ui import md
from budget.balances import account_summaries
from budget.db import connect
from budget.money import format_cents
from budget.reports import month_end
from budget.savings import (
    ADJUSTMENT, INCOME, OTHER_PEOPLE, OWN_BANK, OWN_CARDS, SPENDING, UNSORTED, WAITING, groups, month_for_group,
    savings_series,
)
from budget.transactions import months_with_data

mode = "dark" if getattr(st.context.theme, "type", None) == "dark" else "light"
today = date.today()
this_month = today.replace(day=1)


def signed(cents: int) -> str:
    """+$1.00 / -$1.00 / $0.00, for changes."""
    return ("+" if cents > 0 else "") + format_cents(cents)


def up_down(cents: int, up: str = "up", down: str = "down") -> str | None:
    return f"{format_cents(abs(cents))} {up if cents > 0 else down}" if cents else None


def arrow(cents: int) -> str:
    """Streamlit guesses the arrow from a leading minus sign; these deltas are written in words."""
    return "up" if cents > 0 else ("down" if cents < 0 else "off")


def good_if(good: bool) -> str:
    """Delta color. The delta text has no minus sign, so Streamlit treats it as positive:
    "normal" shows it green, "inverse" red."""
    return "normal" if good else "inverse"


def short_date(d: date) -> str:
    return f"{d:%b} {d.day}"


st.title("Savings")
st.caption("Did the bank accounts go up or down, and how much was actually saved once the credit cards are "
           "counted? Card spending only leaves the bank when the bill is paid, usually the next month.")

with connect() as conn:
    months = sorted(set(months_with_data(conn)) | {this_month}, reverse=True)
    group_list = groups(conn)

c1, c2 = st.columns([1, 2])
month = c1.selectbox("Month", months, index=months.index(this_month), format_func=lambda m: m.strftime("%B %Y"))
labels = [g.label for g in group_list]
chosen = c2.segmented_control("Whose money", labels, default=labels[0], key="savings_group") or labels[0]
group = group_list[labels.index(chosen)]
is_household = group.owner_ids is None

with connect() as conn:
    g = month_for_group(conn, month, group, today)
    if g is None:
        st.info("That month hasn't started yet.")
        st.stop()
    summaries = {a.id: a for a in account_summaries(conn, g.end_day, include_inactive=True)}
    series = savings_series(conn, month, today, group)
# Leave out the months before there was anything to show.
while series and not any(a.flows for a in series[0].accounts):
    series.pop(0)

period = (f"{month:%B %Y}" if g.end_day == month_end(month)
          else f"{short_date(month)}–{short_date(g.end_day)}, {g.end_day:%Y} (to today)")
st.caption(f"{period}, by posting date. Start = balances at the end of {short_date(g.start_day)}.")

if not g.accounts:
    st.info(md("No accounts here for this month. Add them, with opening balances, on the **Accounts** page."))
    st.stop()

# ---------------------------------------------------------------------------
# Is anything still uncertain?
# ---------------------------------------------------------------------------
notes = []
if g.pending_rows:
    rows_word = "row" if g.pending_rows == 1 else "rows"
    notes.append(f"{g.pending_rows} {rows_word} still in **Review** (kind not known, or a transfer without its "
                 f"other side): {signed(g.unsorted_cents)} counted in “actually saved” for now.")
if g.in_transit_cents:
    notes.append(f"{signed(g.in_transit_cents)} of transfers between your own accounts post in a different month "
                 "on the other side (e.g. a card payment that reaches the card after the month ends). It evens out "
                 "next month.")
statuses = {i: a.status for i, a in summaries.items()}
off = [a.display_name for a in g.accounts if statuses.get(a.id, "").startswith("⚠")]
if off:
    notes.append("Off from the bank, or changed since reconciled: " + ", ".join(off) + " (see **Accounts**).")
no_opening = [a.display_name for a in g.accounts
              if a.id in summaries and summaries[a.id].opening_balance_date is None and (a.flows or a.end_cents)]
if no_opening:
    notes.append("No opening balance yet for " + ", ".join(no_opening)
                 + ", so they count from $0. Set one on the **Accounts** page.")
if g.accounts_not_started:
    notes.append(f"{g.accounts_not_started} account(s) start after this month and aren't included.")
if notes:
    st.warning(md("**Provisional.** " + " ".join(notes)) if g.provisional else md(" ".join(notes)), icon="⚠️")

# ---------------------------------------------------------------------------
# Headline
# ---------------------------------------------------------------------------
k1, k2, k3, k4 = st.columns(4)
k1.metric("Actually saved" if g.saved_cents >= 0 else "Actually overspent", format_cents(abs(g.saved_cents)),
          help="Bank & cash change minus the change in what the cards owe"
               + ("" if is_household else ", leaving out money moved to or from other people's accounts") + ".")
k2.metric("Bank & cash", format_cents(g.held_end_cents), delta=up_down(g.held_change_cents),
          delta_color=good_if(g.held_change_cents > 0), delta_arrow=arrow(g.held_change_cents), help=f"Checking, savings and cash. {format_cents(g.held_start_cents)} at the start.")
k3.metric("Owed on cards", format_cents(g.owed_end_cents), delta=up_down(g.owed_change_cents),
          delta_color=good_if(g.owed_change_cents < 0), delta_arrow=arrow(g.owed_change_cents), help=f"{format_cents(g.owed_start_cents)} at the start.")
rate = g.savings_rate
k4.metric("Savings rate", f"{round(rate[0] * 100 / rate[1])}%" if rate else "—",
          help="Actually saved as a share of income." + ("" if rate else " No income this month."))

sum_lines = [
    ("Bank & cash change", g.held_change_cents),
    ("− Change in what the cards owe", -g.owed_change_cents),
]
if not is_household:
    sum_lines.append(("+ Moved to other people's accounts" if g.other_people_cents <= 0
                      else "− Moved in from other people's accounts", -g.other_people_cents))
sum_lines.append(("= Actually saved", g.saved_cents))
st.dataframe(pd.DataFrame([{"": name, "Amount": signed(c)} for name, c in sum_lines]),
             hide_index=True, width=420)

# ---------------------------------------------------------------------------
# Why the bank & cash balance changed
# ---------------------------------------------------------------------------
st.header("Why the bank & cash balance changed")
bank_steps = [
    ("Income", g.bank[INCOME]),
    ("Spending (debit, cash)", g.bank[SPENDING]),
    ("Card bills paid", g.bank[OWN_CARDS]),
    ("Between your own accounts", g.bank[OWN_BANK]),
    ("Other people's accounts", g.bank[OTHER_PEOPLE]),
    ("Balance adjustments", g.bank[ADJUSTMENT]),
    ("Still in Review", g.bank[UNSORTED] + g.bank[WAITING]),
]
shown = [(name, c) for name, c in bank_steps if c]
st.caption(md(f"{format_cents(g.held_start_cents)} at the start, {format_cents(g.held_end_cents)} at the end: "
              f"**{signed(g.held_change_cents)}**. Each bar below adds or takes away from that change."))
rows, level = [], 0
for name, c in shown:
    rows.append({"Step": name, "start": level, "end": level + c, "Series": "Money in" if c > 0 else "Money out",
                 "Amount": signed(c)})
    level += c
rows.append({"Step": "Change", "start": 0, "end": level, "Series": "Total", "Amount": signed(level)})
if shown:
    st.altair_chart(charts.waterfall_chart(pd.DataFrame(rows), mode), width="stretch")
with st.expander("Table", expanded=not shown):
    st.dataframe(pd.DataFrame([{"": r["Step"], "Amount": r["Amount"]} for r in rows]),
                 hide_index=True, width="stretch")
if g.bank[OWN_BANK]:
    st.caption("“Between your own accounts” is usually $0 (checking → savings cancels out); "
               "anything left is a transfer whose other side posts in another month.")

charged, paid = g.cards[SPENDING], -(g.cards[OWN_BANK] + g.cards[OTHER_PEOPLE])
if charged or paid or g.owed_change_cents:
    card_change = (f"went {'up' if g.owed_change_cents > 0 else 'down'} by {format_cents(abs(g.owed_change_cents))}"
                   if g.owed_change_cents else "didn't change")
    st.info(md(f"**Cards:** {format_cents(charged)} charged this month (refunds netted), {format_cents(paid)} "
               f"paid off, so what the cards owe {card_change}."))

# ---------------------------------------------------------------------------
# Where "actually saved" comes from
# ---------------------------------------------------------------------------
with st.expander("Where “actually saved” comes from"):
    parts = [
        ("Income", g.income_cents),
        ("− Spending (bank and cards, refunds netted)", -g.spending_cents),
        ("+ Balance adjustments", g.adjustments_cents),
        ("+ Still in Review", g.unsorted_cents),
        ("+ Transfers posting in another month", g.in_transit_cents),
        ("= Actually saved", g.saved_cents),
    ]
    st.dataframe(pd.DataFrame([{"": n, "Amount": signed(c)} for n, c in parts]), hide_index=True, width="stretch")
    st.caption("By posting date, like the balances, so income and spending can differ a little from the "
               "Dashboard's “Money in and out”, which follows purchase dates like the budgets.")

# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
st.header("Accounts")
st.caption("Where the money ended up. Each column is a change in that account's balance: money held for "
           "bank & cash, money owed for cards (so card spending shows as +). Other = balance adjustments and rows "
           "still in Review.")
OWNER_ORDER = {gr.label: i for i, gr in enumerate(group_list)}
table = []
for a in sorted(g.accounts, key=lambda a: (OWNER_ORDER.get(a.owner, 99), a.is_card, a.display_name)):
    if not (a.active or a.start_cents or a.end_cents or a.flows):
        continue
    # Each line as a change in the account's own balance: money held, or money owed on a card.
    own = -1 if a.is_card else 1
    lines = dict.fromkeys(("income", "expense", "transfer", "other"), 0)
    for f in a.flows:
        key = f.kind if f.kind in ("income", "expense", "transfer") else "other"
        lines[key] += own * f.effect_cents
    table.append({
        "Account": a.display_name + (" (started this month)" if a.started_this_month else ""),
        "Owner": a.owner,
        "Held / owed": "owed" if a.is_card else "held",
        "Start": format_cents(a.start_cents),
        "Income": signed(lines["income"]),
        "Spending": signed(lines["expense"]),
        "Transfers": signed(lines["transfer"]),
        "Other": signed(lines["other"]),
        "End": format_cents(a.end_cents),
        "Change": signed(a.change_cents),
        "Bank check": statuses.get(a.id, "—"),
    })
st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")

# ---------------------------------------------------------------------------
# Trend
# ---------------------------------------------------------------------------
st.header("Month by month")
year_so_far = sum(m.saved_cents for m in series if m.month.year == month.year)
st.metric(f"Actually saved in {month:%Y} so far", signed(year_so_far),
          help="Through the chosen month, from the months shown below.")
if any(m.saved_cents for m in series):
    trend = pd.DataFrame([{"Month": m.month.strftime("%b %Y"), "month_start": m.month,
                           "Series": "Saved" if m.saved_cents >= 0 else "Overspent",
                           "cents": m.saved_cents, "Amount": signed(m.saved_cents)} for m in series])
    st.altair_chart(charts.saved_trend_chart(trend, mode), width="stretch")
with st.expander("Table"):
    st.dataframe(pd.DataFrame([
        {"Month": m.month.strftime("%b %Y"), "Actually saved": signed(m.saved_cents),
         "Bank & cash at the end": format_cents(m.held_end_cents), "Bank & cash change": signed(m.held_change_cents),
         "Owed on cards at the end": format_cents(m.owed_end_cents), "Card change": signed(m.owed_change_cents),
         "Provisional": "yes" if m.provisional else ""}
        for m in reversed(series)
    ]), hide_index=True, width="stretch")
