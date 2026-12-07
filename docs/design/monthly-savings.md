# Design proposal: "Savings" page (where the money went this month)

Status: **agreed and built** 2026-12-07 (phase 11c). The owner accepted every
proposed answer in section 7. SPEC.md sections 7, 8 and 10 now point here; calls
made while building are DECISIONS.md #146–152.

## 1. What it answers

For a month, for **person A, person B, Joint, or the household**:

1. Did the bank accounts (checking, savings, cash) go up or down, and by how much?
2. Which accounts moved, and why (pay in, spending, card payments, money moved between people)?
3. How much was **actually saved**, once the credit cards are taken into account?

## 2. Why bank balances alone can mislead

Credit-card spending doesn't leave the bank when it happens. It leaves when the
card is paid, usually the following month. So the bank balance on its own lags
the spending by about a month:

| (fake numbers) | October | November |
|---|---|---|
| Pay in | $6,000 | $6,000 |
| Spent on cards | $2,500 | $1,000 |
| Card bill paid from checking (last month's spending) | $1,000 | $2,500 |
| **Bank balances change** | **+$5,000** | **+$3,500** |
| Owed on cards change | +$1,500 | −$1,500 |
| **Actually saved** (bank change − card change) | **+$3,500** | **+$5,000** |

October *looks* better in the bank, but November is the month that actually
saved more. The difference is the card "float": spending already done but not
yet paid.

So the page shows three numbers side by side, and they always add up:

```
  Bank & cash change          +$5,000   (what you asked for: did the accounts go up?)
- Card balances change        +$1,500   (spending charged but not yet paid off)
= Actually saved              +$3,500   (= change in net worth = income − spending)
```

"Actually saved" is the same as the Dashboard's net-worth change, and (once
Review is empty) the same as income − spending. The books check (DECISIONS
#135) already proves those agree, so nothing new has to be trusted.

**Effect on the rest of the app:** none. Credit-card spending is already counted
once, on the day of the purchase, in the spending reports. A card payment from
checking is a transfer and never counts as spending (SPEC §2.8). This page just
looks at the same rows from the accounts' side instead of the categories' side.

## 3. Whose money: grouping by account owner

Every account already has an owner: person A, person B, or Joint. A group's
figures are the sum of the accounts it owns.

- **Household** = A + B + Joint.
- A transfer between two accounts in the **same group** (A's checking → A's
  savings) cancels inside the group. It's shown as "moved into savings", not
  as saving or spending.
- A transfer between **different groups** (A's checking → Joint savings, or Joint
  checking paying A's card) makes one group go down and the other go up. It's
  shown on its own line, **"Moved to/from other people's accounts"**, so a person
  moving money into the joint account doesn't look like they overspent. In the
  Household view those lines cancel to $0.
- Cards belong to their owner too, so "actually saved" for a person includes
  their own cards. Who *made* a purchase (`purchaser`) stays a spending-report
  idea; this page follows the account owner, because that's what balances and
  the bank statements follow (question Q2).

Check that always holds (and gets a test): A + B + Joint = Household, line by line.

## 4. Page layout

New page **Savings** (`app/views/savings_page.py`, url `/savings`), next to
Accounts in the menu.

**Top controls:** month picker (default: current month, to date) and a segmented
control: *Household · A · B · Joint*.

**a. Headline tiles** (household terms: up is positive)

| Bank & cash | Owed on cards | Actually saved | Savings rate |
|---|---|---|---|
| $41,200 → $44,700, **+$3,500** | $2,100 → $1,400, **−$700** | **+$4,200** | 70% of income |

Up/down words and an arrow alongside any color, as elsewhere (DECISIONS #32).

**b. "Why the bank & cash balance changed"**: a waterfall chart (with a table view)
for the chosen group's checking, savings and cash accounts:

```
Start of month (bank & cash)               $41,200
+ Income (pay, interest, …)               + $6,000
− Spending paid directly (debit, cash)    −   $800
− Card bills paid                         − $1,700
± Moved to/from other people's accounts   +     $0
± Balance adjustments                     +     $0
± Not sorted yet (Review)                 +     $0
= End of month                             $44,700
```

Under it, one line connecting to the cards:
*"Also charged on cards this month: $1,000 (paid off: $1,700), so card balances
went down $700. Actually saved: $3,500 + $700 = $4,200 (= $6,000 income − $800 − $1,000 spending)."*

**c. Accounts table**, grouped by owner:

| Account | Owner | Start | Money in | Money out | Moved between accounts | End | Change | Bank check |
|---|---|---|---|---|---|---|---|---|
| A checking | A | $3,200 | $3,000 | $1,700 | −$1,000 | $3,500 | +$300 | ✓ Matches the bank |
| A savings | A | $10,000 | $12 | $0 | +$1,000 | $11,012 | +$1,012 | No bank balance yet |
| Joint card | Joint | owes $900 | — | $1,000 charged | $900 paid | owes $1,000 | owes +$100 | ⚠ Off by $12.00 |

This answers *where* the savings ended up (e.g. "most of it went into A savings").

**d. Trend:** last 12 months, "actually saved" per month as columns, with the
bank & cash total as a line. Plus a "this year so far" total.

**e. How sure are these numbers:** the same warnings the Dashboard has, scoped
to the group: accounts with no opening balance, accounts off from the bank,
rows still in Review, transfers waiting for their other side. While any of these
apply, the headline says *"provisional"*.

## 5. How it's computed (no new tables, no migration)

All from existing data, by **posting date** (`balance_date`), the same basis as
the balances and the books check, so start + flows = end exactly. (That's why
the income/spending lines here can differ by a few days' worth from the
Dashboard's "Money in and out", which follows purchase dates like budgets.
The page says so.)

New module `budget/savings.py`, roughly:

- `account_month(conn, month, through)` → per account: start balance (end of the
  previous month), end balance (end of month, or `through`), and the month's rows
  summed by kind: income, expense, transfer, adjustment, unknown. Transfers are
  split by the **other leg's account**: same owner vs other owner, and for bank
  accounts, card payments vs other moves.
- `group_month(rows, owner)` → sums the above for A, B, Joint or everyone. For the
  Household group, "moved to/from other people" is $0 by construction.
- `savings_series(conn, last_month, owner)` → 12 months of the headline figures.

Reuses `account_balance()`, `as_of_day()` and the opening-balance rules
(DECISIONS #123, #134). Money stays in integer cents end to end; the savings rate
is the only ratio and is computed for display only.

Tests (fake data): bank change − card change = net-worth change for every group;
A + B + Joint = Household; a cross-group transfer moves the per-person figures
and cancels in Household; a card bill paid next month shifts bank change but not
"actually saved"; start + flows = end for every account.

## 6. Not in scope here

- Investment accounts (phase 14) will slot in as more "held" accounts; money
  moved into them will show as saved automatically.
- Splitting Joint into each person's share (see Q1).
- Goals/targets ("save $1,000 a month"); easy to add later as a line on the trend.

## 7. Questions for the owner

- **Q1. Joint accounts:** show Joint as its own group (proposed), or split it 50/50
  into each person's figures?
- **Q2. Card spending per person:** follow the card's **owner** (proposed: matches
  the bank statements and reconciles), or the **purchaser** of each row?
- **Q3. Headline order:** lead with "Actually saved" (proposed) or "Bank & cash change"?
- **Q4. Placement:** a new **Savings** page (proposed), or a bigger section on the Dashboard?
- **Q5. Current month:** count it to today (proposed, like the net-worth figure),
  or only show finished months?
