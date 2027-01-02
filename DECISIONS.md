# Decisions

Calls made while building that SPEC.md didn't settle. SPEC.md stays the source of
truth for requirements; this file records *how* things were decided and what is
worth a second look.

- **Review** = made by Claude, not yet confirmed by the owner. Reassess when convenient.
- **Decided** = confirmed by the owner (date in brackets).

When an item is confirmed or changed, move it to *Decided* (or update SPEC.md if it
changes a requirement). Newest items go at the end of each section.

---

## Review (made by Claude, not yet confirmed)

### Data model and database (Phase 1)
1. **Migrations:** plain numbered SQL files plus a small runner (`budget/migrate.py`), not Alembic. Chosen for readability.
2. **Rules enforced by the database itself:**
   - Categories are limited to two levels.
   - Transactions, splits and rules must point at a subcategory.
   - Budgets go on top-level categories, and `effective_from` must be the 1st of a month.
   - Card rows must have a card, an import batch and a fingerprint. Manual rows must have none of these and no posted date.
   - `category_id` and `category_source` are both set or both empty.
3. **Manual-category protection is also a database trigger.** A rule can never overwrite a `manual` category, even if app code has a bug.
4. **Split totals are checked by a deferred database trigger**, at commit, so splits can be replaced within one transaction. Changing the parent amount is checked too.
5. **Manual entries have no fingerprint** (NULL). Dedup only applies to card rows.
6. **`import_batches.file_sha256` is not unique.** Re-importing a file after undoing it is allowed; the app warns "already imported" instead.
7. **PostgreSQL 15 or newer is required.** The schema uses `UNIQUE NULLS NOT DISTINCT`. 17 is recommended to match current Raspberry Pi OS.
8. **The seed only inserts, never updates.** If `seed/local.toml` disagrees with an existing card, it prints a warning. Existing rows are changed in the database (and later in a Settings page).

### Importing (Phases 2–3)
9. **Excluded rows are not stored as transactions.** Only their count is saved, in `import_batches.rows_excluded`. The rows themselves survive only in the archived CSV.
10. **Citi's single `Date` column is treated as the transaction date.** `posted_date` stays NULL for Citi rows.
11. **Every Citi Credit becomes a negative amount,** whatever sign Citi uses.
12. **Citi exclusion patterns:** payments match `AUTOPAY`, `AUTO-PMT`, or `PAYMENT … THANK YOU`; then `BALANCE TRANSFER`, then rewards wording. Pending rows (Status = Pending) are excluded. The AUTOPAY pattern is confirmed by a real row; the others, and the refund format, are still guesses (see TODO.md, "Credits").
13. **Merchant cleanup:**
    - strips processor prefixes (`SQ *`, `TST*`, …), masked card numbers, `null`, and trailing numbers and state codes;
    - removes `#1234` store numbers;
    - keeps the bank's capitalisation.
14. **Archived files** are named `<batch id, 6 digits>_<original filename>`. The default folder is `archive/` in the project, configurable in `secrets.toml`.
15. **Undoing an import deletes its rows**, including any categories, notes or splits added since. The page warns first. The archived file is kept.
16. **Card auto-detection** happens only when exactly one active card's parser can read the file. The masked number in Citi descriptions is NOT used (see Decided).

### Rules and review (Phase 4)
17. **Rule order:** lower priority number first, then oldest rule first; the first match wins.
18. **Matching:**
    - `contains` and `exact` ignore case and treat runs of spaces as one.
    - `regex` uses Python syntax and ignores case.
19. **Re-running rules after edits** moves each rule-categorized row to whichever rule now matches it, or back to Review if none matches. Manual rows are never touched. Merchant names a rule set earlier are *not* reverted.
    - *Alternative:* keep the old category when no rule matches any more.
20. **A rule's `merchant_name` replaces the cleaned merchant name**, both at import and when rules are re-run.
21. **"Save as rule" from Review:**
    - The suggested pattern is the longest run of the merchant's leading words that appears in the bank description.
    - New rules get priority 100.
    - The new rule is applied only to rows still uncategorized.
22. **Categories chosen in Review or Transactions count as `manual`.**

### Transactions page (Phase 5)
23. **The `spending_lines` view and budget functions were built in Phase 5** (migration 0002), not Phase 6 as SPEC lists, because the Transactions page needed them.
24. **Budget-to-date** = monthly budget × day ÷ days in month, using exact decimals and rounded to the nearest cent.
25. **Running totals follow the filters.** With a card, purchaser or subcategory filter on, they add up only the rows shown, and the page says so.
26. **The Transactions page opens on the current month**, which may be empty early in a month.
27. **A split needs at least two lines.** Split transactions are left out of the Review queue, because their categories live on the split lines.
28. **Manual entries** use the typed description as both `raw_description` and `merchant`.

### Budgets and Dashboard (Phase 6)
31. **Annual subscriptions and lumpy expenses (both OPEN in SPEC §7)** currently get no special handling. Every charge counts in the month it happened, which is SPEC's "simpler, default" for subscriptions. Nothing is left out of the pace view. Revisit once these are decided (TODO.md).
32. **Budget status** per category:
    - *Over budget* if spent > monthly budget;
    - else *Over pace* if spent > budget-to-date;
    - else *On pace*;
    - *No budget* if none is set.
    It's shown with an icon and a label, never color alone.
33. **Pace is measured as of:** today for the current month, the last day for past months, and not at all for future months.
34. **"Spent this month"** is the month's total so far, including uncategorized spending. The "Budgeted categories vs pace" headline only counts categories that have a budget.
35. **Chart amounts:** charts get integer cents and turn them into "$" axis labels inside the chart (in the browser). Tooltips use the exact text from `format_cents`, so no money is converted to floating point in Python.
36. **Colors:** each top-level category keeps a fixed color, based on its position in the category order, and Uncategorized is gray. The palette passed the colorblind-safety checker in both light and dark mode. Every chart has a table view, as the checker's contrast warning requires.
37. **Budget changes apply "from month X onward"** and can be set for any month from 12 back to 12 ahead. Deleting a history row makes the previous amount apply again.
38. **The Dashboard is the app's start page.** Import moved to `/import`.

### Citi parsing fixes
39. **Reading Citi's unquoted CSV:** each row is read from both ends.
    - Status and date come from the left.
    - The amount comes from the right, gluing split thousands groups back on: ` -$ 1` + `878.69` becomes −$1,878.69, and the Excel version `($1)` + `587.82` becomes −$1,587.82.
    - An empty field just before the amount means it was in the Credit column.
    - Everything in between is the description, so commas inside descriptions also work.
    - Parentheses or a minus sign mean negative.
    - *Known blind spot:* a description whose last comma-separated piece is a short number (e.g. `STORE, 12`) followed by an amount like `345.00` would be misread as `12,345.00`. This is unlikely; revisit if it ever shows up.
40. **`raw_row` for Citi** keeps the fields exactly as read, under the five column names, plus any overflow in order under `_extra`. Nothing in it is re-joined.

### Deployment (Phase 7)
41. **Login:**
    - The password is stored only as a salted PBKDF2 hash (Python standard library).
    - "Remember me" is a signed token (expiry + HMAC) in a cookie that lasts 30 days. A tiny browser script writes the cookie, because Streamlit can't set cookies itself.
    - The cookie is readable by page scripts (not HttpOnly). That's acceptable for a home app; the token holds no password and stops working when the password changes.
    - A wrong password waits 1 second, to slow down guessing.
42. **The password is required by default.** The app refuses to run without one unless `require_password = false` is set, which is meant only for a development laptop.
43. **Page files moved from `app/pages/` to `app/views/`.** Streamlit automatically lists a `pages/` folder before the login check runs, which let logged-out visitors open pages. A browser test confirms every page URL now shows only the login screen.
44. **Backup retention:**
    - 14 daily and 12 monthly dumps, on the Pi and mirrored to the remote (`rsync --delete`).
    - Original CSVs are only ever added to the remote copy, never deleted.
    - A run fails, so systemd shows it as failed, if the off-Pi copy fails or no destination is set.
45. **Restore testing is manual** (`restore-test.sh`, suggested every month or two), not on a timer.
46. **The backup job runs as the `budget` user**, with the database password in `~budget/.pgpass` and its own SSH key. It doesn't run as root.
47. **Systemd hardening:** `NoNewPrivileges`, `ProtectSystem=full`, `PrivateTmp`. The app binds to `0.0.0.0:8501` (LAN only, behind the router; never port-forwarded).

### Chase parser
48. **Row type comes from Chase's own Type column** ("Sale" and "Payment" confirmed with real rows; the others follow Chase's usual export):
    - Sale → purchase
    - Return → refund
    - Payment → excluded (card payment)
    - Fee → purchase (interest and fees count as spending)
    - Adjustment → purchase or refund by its sign, except rewards wording (`REDEMPTION`, `REDEEM`, `CASH BACK`, `REWARDS`), which is excluded as a rewards redemption.
49. **Chase's sign is flipped** (Chase: charges negative). Transaction Date becomes `txn_date` and Post Date becomes `posted_date`, so months follow the transaction date.
50. **Chase's own Category column is kept in `raw_row` but not used.** It could later pre-fill category suggestions in Review.
51. **A comma in a Chase description is re-joined,** on the assumption that the last four columns (Category, Type, Amount, Memo) never contain commas.

### v2 SPEC: accounts and double-entry lite (written 2026-11-06, not yet built)
52. **"Double-entry lite":**
    - Every transaction sits in one account, and its other side is either a category or another household account (a transfer).
    - A transfer has two linked legs that must sum to zero.
    - Balances are reconciled against bank-reported snapshots.
    - No journals, and no debits/credits in the UI.
53. **The v1 sign convention is kept for all accounts:** positive = against the household (money out of an asset, or more owed on a card). Existing rows need no sign migration.
54. **Card payments are stored from v2 on,** as the card's leg of a transfer, instead of being excluded (this changes #9 for payments). Re-importing old card files backfills them. Pending rows stay excluded.
55. **A built-in "Cash" account** holds hand-entered cash spending. Existing manual entries move into it.
56. **Unambiguous transfers are linked automatically** (one candidate on each side, opposite amount, different accounts, within 5 days). Everything else goes to Review. Money sent to people/places we don't track is expense or income, not a transfer.
57. **A new transaction `kind`:** expense, income or transfer, with a refund being a negative expense. It has its own `kind_source`, and manual choices are protected like categories. Parsers may set it when the bank says what a row is (e.g. Chase's Type column).
58. **Income categories** live in the same table, marked `kind = income`, starting with Income › Paycheck, Interest, Refunds & reimbursements, General. Budgets apply only to expense categories.
59. **Accounts have a class** (asset or liability) **and a type** (checking, savings, cash, credit_card; reserved: brokerage, retirement, loan). Investment accounts will be value-only, through balance snapshots.
60. **v2 phase order:** 8 accounts foundation → 9 bank parsers → 10 transfer matching → 11 reports and Accounts page → 12 PINNED special types; the IOU ledger becomes phase 13.

### Phase 8 as built (accounts foundation)
61. **Existing data:** card ids are kept as account ids, so old import fingerprints still match. All existing rows become `expense` (kind source `parser` for imported rows, `manual` for hand-entered ones), and manual rows move into the Cash account.
62. **Re-importing old card files is safe and fills in the card payments,** which are now stored as transfer legs. Everything already imported shows up as a duplicate.
63. *(Superseded 2026-11-14: currency rewards credits will be stored; see Decided.)* **Rewards credits are still excluded** until SPEC's open question (income or negative expense) is decided. Pending rows are excluded as before.
64. **A manual entry without a category is recorded as an expense** awaiting a category, not as "kind unknown", because the form is mostly for cash spending.
65. **Choosing a category sets the kind:** an income category makes the row income. "Transfer between our accounts" is offered as a choice next to the categories in Review and Transactions, rather than as a separate Kind field. Saving a *rule* for a transfer comes in phase 9.
66. **Categorizing a linked transfer leg by hand dissolves the link,** and the other leg goes back to unmatched. Deleting a leg (e.g. undoing an import) does the same.
67. **The Transactions page shows spending by default,** with a Kind filter for income, transfers, unknown or everything. Running totals add up whatever is shown.
68. **`local.toml` uses `[[account]]` entries** (display_name, institution, type, last4, owner, optional parser_key). Old `[[card]]` entries still work as credit cards.

### Credit union card parser (2026-11-06)
69. **Parser key `bcu`** (renamed from `credit_union` at the owner's request, 2026-11-06).
70. **Payments are found by description** ("PAYMENT - THANK YOU"), since there is no Type column. The Transaction ID ends in ":PAYMENT" for the payment, but for purchases it ends in the first 8 letters of the merchant, so it isn't a reliable type.
71. **Any other positive amount is a refund** (a negative expense). Rewards wording (REDEMPTION, CASH BACK) is excluded like the other cards. Unconfirmed until a real refund and rewards row turn up.
72. **Dedup uses our usual fingerprint, not the credit union's Transaction ID.** The Transaction ID looks unique per row and could be a better key, but every other parser uses the same fingerprint. The ID is kept in raw_row, so this can change later.
73. **Pending rows:** no Status column, so we don't know whether pending charges appear in the export. If they do and later change, they could import twice.
74. **The Account ID column isn't used to pick the account.** The format alone tells the credit union apart from Citi and Chase. Matching on Account ID would separate two accounts at the same credit union; worth doing in phase 9 if checking uses the same export.
75. **Merchant cleanup strips a trailing "REF #nnnn"** (for every institution); raw_description keeps it.

### Amex parser (2026-11-06)
76. ~~Amex benefit statement credits count as refunds~~ Confirmed by the owner 2026-11-06 (see Decided).
77. **Membership Rewards credits are excluded,** like the other cards' rewards, until the rewards question is settled.
78. **Payments are found by description** ("... PAYMENT - THANK YOU"); there is no Type column.
79. **Only the full 11-column Amex export is accepted** (the one with Extended Details). If Amex offers a shorter download (just Date, Description, Amount), it would need adding.
80. **Merchant cleanup drops a padded store number glued to the city** ("000000CHICAGO" becomes "CHICAGO"). "HLU*HULUPLUS HULU.COM/BILL" is left as it is; a rule can set a nicer merchant name.

### Phase 9, part 1: BCU checking (2026-11-07)
81. **One `bcu` parser for both the BCU card and BCU checking.** It's the same export format. The parser now leaves rows it can't classify as *unknown*. The importer turns unknown rows into expenses on a credit card (everything there that isn't a payment is a purchase, refund or fee); in checking they stay unknown and go to Review. The BCU card behaves exactly as before.
82. **BCU checking classification by description:**
    - "Pmt to card" is a transfer (card payment);
    - "DIR DEP" (direct deposit) is income, without a category yet;
    - everything else is unknown.
    Unknown rows aren't spending until someone gives them a category (or, later, a rule does). They show in Review, not in the Dashboard's Uncategorized total.
83. **Balance snapshots:** the last balance of each day in the file is saved. The file's date order decides which row is last; same-day-only files are assumed newest first. A later import of the same day replaces the earlier balance (a mid-day export may not have the whole day).
84. **Snapshots belong to their import batch** (migration 0005), so undoing an import removes them. Caveat: if a later batch re-saved a day, undoing that later batch removes the day's balance even though the earlier file also had it. Re-importing restores it.
85. **Only asset accounts get balance snapshots for now.** No card export with a balance has been seen, and whether it would show what's owed as positive or negative is unknown.
86. **Merchant cleanup for bank rows:**
    - an ACH entry uses its company name ("CO: MY JOB …" becomes "MY JOB");
    - a leading "Deposit", "Deposit ACH" or "Withdrawal" is dropped;
    - a masked card number with a dash ("XXXXXXXXXXXX-1234") counts as noise.
87. **Money into checking shows as negative** (a paycheck is -$2,000.00), because the app's single sign convention is "positive = money out / against us". That is correct for the database but may read oddly on screen. Showing bank amounts as money in = positive is a display choice for phase 11 (cash flow and balances); please say if it bothers you sooner.
88. **Which account a file is for:** the BCU card and BCU checking files look the same, so the Import page can't pick between them; you choose the account. The Account ID column could tell them apart later (#74).

### Phase 9, part 2: transfer rules (2026-11-07)
89. **A rule sets either a category or "transfer"** (stored as `rules.is_transfer`, with an optional `counterpart_account_id`; migration 0006). There are no "kind only" rules (e.g. "income, category to be decided"); a category already implies the kind, as SPEC §4 describes.
90. **The counterpart is only a hint for phase 10's matcher.** A rule never links two rows itself, and nothing uses the hint yet.
91. **What a transfer rule may touch:**
    - rows of unknown kind;
    - rows a rule had set;
    - the parser's expense/income rows: the rule wins, as category rules already do over the parser;
    - the parser's own transfers (card payments), where it only adds the counterpart hint and the kind stays "parser".
    Category rules still never touch the parser's transfers.
92. **A hand-marked transfer can still get a transfer rule's hint** (rule_id set; the kind stays manual). Rules never touch rows linked into a transfer, nor split rows (apply_rules didn't skip split rows before; it does now).
93. **When a rule stops matching** (deactivated, edited or deleted), the row goes back to Review and a kind only the rule gave it is cleared. On a credit card the kind goes back to "expense" (the card default) rather than unknown.
94. **Saving a rule from Review for a transfer limits the rule to that row's account** (category rules from Review still apply to any account). "Pmt to card" means something different in checking than it would on a card. The Review table gained an **Other account** column for the counterpart.
95. **"Re-run" counts say "sorted"** instead of "categorized", since a rule may now mark a transfer rather than set a category.

### SoFi checking parser (2026-11-14)
96. **Parser key `sofi`**, for SoFi checking. If SoFi savings uses the same export, the same parser should read it.
97. **SoFi's own Type column decides the kind where it can.** Only `DIRECT_DEPOSIT` is mapped (to income, direct deposit). That value is a guess, not seen yet. Every other Type stays unknown and goes to Review, including the two seen: `DIRECT_PAY` (the SoFi Plus fee, money out) and `BONUS` (the welcome bonus). Card payments are also found by description ("Pmt to card", "PAYMENT ... THANK YOU"), as for BCU, until SoFi's wording is known.
98. ~~SoFi welcome bonus goes to Review and is categorized as income~~ Confirmed by the owner 2026-11-14 (see Decided).
99. **Status: only "Posted" rows are imported.** "Pending" (assumed wording) and any other status are excluded, and their balances aren't used for snapshots.
100. **Unquoted thousands commas are handled by reading the row from both ends** (as for Citi). Amount and Current balance are re-joined from their pieces. If the split can't be worked out with certainty, the row is refused with an error instead of guessed. None of this has been seen yet: the sample had small, unquoted whole-dollar amounts.

### Double-entry review (2026-11-14)
Proposed in a review of how close the design is to double-entry bookkeeping. Written into SPEC.md, but the details weren't individually confirmed:
101. **Generated legs for accounts without a CSV** (Cash, loans, value-only investments). Without them, an ATM withdrawal or an investment contribution would stay "unmatched" forever, because the other account never has an imported row.
102. **"Equity" entries:** opening balances, balance adjustments and (later) investment market changes count toward net worth but never toward spending, income or cash flow.
103. **Balances use the posted date** where there is one; budgets keep the transaction date. Otherwise a charge made on the 30th and posted on the 2nd shows as a false reconciliation difference.
104. **Reconciled-through date per account,** with a warning before edits or import undos touch reconciled rows, instead of strict bookkeeping's "never delete, only reverse".
105. **Books-balance check:** monthly change in net worth = income − expenses + adjustments, with Review shown as an "unassigned" total.
106. **Currency rewards credits on credit cards go to Review** (kind unknown) rather than defaulting to expense like other unknown card rows (#81), because income vs. negative expense is still OPEN.
    - Built 2026-11-14. The parser's `reason` is now stored as `transactions.parser_hint` (migration 0007), so when a rule lets go of a card rewards row it returns to unknown, not expense (#93). Rows imported before 0007 have no hint.
    - **Points-only = a rewards-worded row with a $0.00 amount.** That's the only form a "points" row could take in a dollar export; none has been seen yet.
    - The same rewards wording as before decides what a rewards row is, in each parser. A refund from a store with "REWARDS" in its name would be caught too; it would land in Review, so nothing is miscounted.
107. **Deliberately not done:** a full journal/postings rewrite, debits and credits in the UI, accrual bills (payables). One row per bank line stays, since dedup and raw data depend on it.

### Phase 10 as built: transfer matching and Review tabs (2026-11-14)
108. **Automatic linking needs:** another account, the exact opposite amount, dates (`effective_date`) at most 5 days apart, and exactly one candidate *on each side*. At least one row must already be a transfer (from the parser, a rule or a person). **Two rows of unknown kind are never linked automatically,** since a matching amount could be a coincidence.
109. **A transfer rule's "Other account" is used from both sides:** a row's candidates must be in the account its rule names, and a candidate's own rule (if any) must name this row's account.
110. **A row of unknown kind that the matcher links becomes a transfer with kind source `match`** (new in migration 0008). If the link goes (import undone, unlinked by hand), it goes back to unknown, enforced by a database trigger.
111. **`transfers.matched_by`:** `auto` = unique match; `rule` = a rule's Other account decided it (or generated the leg); `manual` = linked in Review.
112. **Unlinking by hand stops automatic re-linking** of those rows (`no_auto_match`). Linking them by hand again clears it.
113. **Linking by hand** offers rows up to 10 days apart, of any kind. A row that was spending or income becomes a transfer (a manual choice, so rules leave it alone); the list says "(now spending)" so that's visible.
114. **Generated legs for accounts without a CSV:**
    - same date, opposite amount, the original row's purchaser;
    - described as "From <account>" or "To <account>";
    - created from Review ("New entry in Cash"), or automatically when a transfer rule's Other account has no CSV (e.g. an "ATM" rule pointing at Cash);
    - can't be edited or deleted directly ("change or unlink the original row");
    - deleted when their link is undone, or when the original row is deleted (e.g. import undone).
115. **"Not a transfer" in Unmatched transfers means choosing a category,** not "back to unknown". A category is a manual choice, so a transfer rule can't simply mark the row as a transfer again.
116. **Needs care (SPEC §5a)** is spotted from the bank description:
    - `ATM` (but not "ATM FEE", which is ordinary spending);
    - `VENMO`, `ZELLE`, `CASH APP`;
    - `CHECK 1234` / `CHK #1234` (not "CHECKCARD").
    Rows the parser calls a transfer are never flagged. Flagged rows are skipped by rules and by automatic linking.
    - Older rows get flagged when rules are re-run.
    - On a credit card a flagged row still defaults to spending (kind "expense") with no category, so it counts in the Dashboard's "Uncategorized" total until decided.
117. **Needs care tab:** choose a category (plus an optional note) or Transfer. A transfer then goes to Unmatched transfers, where an ATM withdrawal can get "New entry in Cash". No rules can be saved from this tab. The full bank description is shown, because merchant cleanup drops check numbers.
118. **When the matcher runs:** after each import, after rules are re-run, and when a row is marked as a transfer by hand (Review or Transactions).
119. **The Review page lists links from the last 60 days** (in an expander under Unmatched transfers) with an Unlink button.
120. **Matching uses `effective_date`** (the transaction date when there is one). Balances in phase 11a will use the posted date (#103); matching doesn't need to.

### SoFi date format (2026-11-14)
121. **SoFi dates are YYYY-MM-DD** (e.g. 2026-11-13), at the owner's request (2026-11-14). The parser still accepts M/D/YYYY, the format of the first sample, in case an export or an Excel-saved copy uses it. Both give the same fingerprint, so mixing them doesn't create duplicates.

### Phase 11a as built: reconciliation and the Accounts page (2026-11-15)
122. **A row counts toward its account's balance on `balance_date`:** the posted date if the bank gave one, else the transaction date (a generated column, migration 0009). Budgets and spending keep using `effective_date`.
123. **The opening balance is the balance at the end of its date,** like a bank-stated balance:
    - rows on or before that day are already included in it;
    - with no opening balance, the account starts at $0 before its first row;
    - asking for a balance before the opening date gives "unknown".
124. **Balances are shown in each account's own terms,** both as positive numbers: money *held* for checking, savings and cash; money *owed* for credit cards. Transaction amounts elsewhere keep the database sign (#87 is still open for those).
125. **Difference = bank's balance − computed balance**, on the bank's date. The "latest" bank balance is the most recent date; if one day has several, a statement wins over a typed-in balance, which wins over an imported one.
126. **Balance adjustments** are a new transaction kind, `adjustment`:
    - entered by hand on the Accounts page, dated on the bank balance's day, with an optional note;
    - described as "Balance adjustment", with the account owner as purchaser;
    - never spending, income or a transfer, so they're kept out of Review, rules and transfer matching;
    - can't be categorized or split, only deleted (Transactions page, Kind → Balance adjustments);
    - must be dated after the opening balance date.
    - **Not offered while the account has no opening balance**, since the difference then usually just means the account didn't start at $0.
127. **"Reconciled through" can only be set on a day whose bank balance matches.** It doesn't lock anything; it adds warnings:
    - undoing an import asks first and says how many of its rows fall in the reconciled period;
    - deleting a manual entry in that period warns before the Delete button;
    - adding a manual entry in that period warns afterwards, in the confirmation message (the entry form has no confirm step);
    - category, note and purchaser edits don't warn, because they don't change balances;
    - the Accounts page flags "⚠ Changed since reconciled" when the balance on that day no longer matches.
128. **Accounts can be added and edited on the Accounts page:**
    - types offered are checking, savings, cash and credit card (brokerage, retirement and loan come later);
    - once an account has transactions it can't switch between an asset type and a credit card;
    - there's no delete, only "Active" off.
129. **A shortcut sets the opening balance from the bank's earliest stated balance** (e.g. the first day of an imported checking file). With the BCU fake data, every later day then matched the bank's own running balance.
130. **Credit cards reconcile against statement balances typed in by hand,** since no card export seen so far has a balance column (#90).
131. **Reconciliation warnings on the Dashboard are left for phase 11b,** with net worth and cash flow.

### Phase 11b as built: cash flow, net worth and the books check (2026-11-15)
132. **Cash flow follows the purchase date (`effective_date`), like budgets:**
    - income = income rows (split lines count);
    - spending = expense rows, with refunds netted and uncategorized spending included;
    - saved = income − spending;
    - transfers and balance adjustments never count;
    - rows of unknown kind aren't counted but are reported next to it ("Not counted yet: …").
133. **The new Dashboard figures use household terms:** money in, money saved and net worth going up are positive. Transaction amounts elsewhere keep the database sign (#87).
134. **Net worth = money held − money owed,** from the computed balances (posted dates):
    - accounts whose opening balance is after the day are left out, with a note;
    - accounts with no opening balance count from $0, and the Dashboard names them;
    - inactive accounts are included (a closed account's balance should be $0 anyway).
135. **The books check uses posting dates (`balance_date`),** the same basis as balances, so it adds up exactly:
    - change in net worth = income − spending + adjustments + rows still in Review + transfer legs that don't cancel within the month (unmatched, or in transit) + opening balances of accounts starting that month;
    - rows on or before an account's opening date are left out (they're history already in the opening balance);
    - an "unexplained" remainder should always be $0 and is shown as an error if not;
    - for the current month it runs to today, like the net worth figure.
    Because of the date basis, its income and spending can differ slightly from the cash-flow figures.
136. **Dashboard layout:**
    - a warning near the top lists accounts that are off from the bank or changed since reconciled;
    - "Money in and out" and "Net worth" come after the spending sections, followed by an accounts table and the books check in an expander.
137. **Charts:**
    - cash flow is grouped columns, income in palette slot 1 (blue) and spending in slot 2 (orange); the pair passed the palette validator in light and dark mode;
    - net worth is a single line starting from $0;
    - both have a table view and hover tooltips.

### Manual entries and the opening balance (2026-11-15)
138. **Manual-entry amounts use the same sign as the Transactions table:** money out (spending) positive, money in negative, so interest received is entered as −5.00.
    - The help text now says so.
    - A sign flip for income categories was added and then reverted the same day. The owner was already entering income as negative, so flipping would have broken that.
    - Making money in read as positive everywhere is the still-open display question (#87).
139. **The Accounts page now says how many transactions are dated on or before the opening balance date.** Those rows don't change the balance, since the opening balance (end of that day) already includes them, and nothing used to point that out. This came up when hand-entered interest in a savings account with no CSV seemed "not counted".
140. **Manual entries can be edited** (Transactions page: choose the row, then "Edit this manual entry"): date, amount, description and account. Category, note and purchaser stay in the table, as for any row.
    - Imported rows can't be edited; they keep what the bank says.
    - Not editable here either: rows the app created as a transfer's other side (change the original) and balance adjustments (delete and re-add on the Accounts page).
    - Changing the amount of a split entry needs the split removed first. Date, description and account can still change.
    - **Transfer entries:**
      - changing the amount or account undoes the link first, since the two sides would no longer cancel out;
      - the matcher then runs after any edit to a transfer entry, so it re-links (or newly links) when the other side is clear, and the confirmation says which happened;
      - a row the app created for the transfer moves to the new date with it.
    - Editing in a reconciled period gives the same after-the-fact warning as adding an entry.

### Sharing local.toml between machines (2026-11-15)
141. **`local.toml` is kept in the database** (table `shared_files`, migration 0010) so two dev machines on one database can share it. `python -m budget.local_sync push | pull | status`. It's a general name/content table so another small untracked file could use it later, but only `local.toml` is wired up.
142. **`secrets.toml` is deliberately not stored there.** It holds the credentials needed to reach the database, and the login hash and cookie secret. The database copy of `local.toml` does hold names and last 4 digits, same as the people and accounts tables.
143. **`pull` refuses to replace a different local file** unless `--force`, which keeps `local.toml.bak` (gitignored). **`push` always replaces** the database copy (after checking it parses as TOML) and does not detect that another machine changed it first; `status` and `pull` first are the safeguard. Last-writer-wins was chosen to keep it simple for two users; say if you want a conflict check.
144. **Seeding is unchanged:** it still reads the file on disk and only inserts. Pulling a new `local.toml` doesn't add anything to the database until `python -m budget.seed`.
145. **Branches:** work now goes `feature branch -> dev -> main`. `dev` was created from `main` on 2026-11-15.

### Capital One parser (2026-11-16)
146. **Parser key `capital-one`** (with a hyphen, at the owner's request).
147. **Debit/Credit columns:** a Debit is a purchase (positive), a Credit is negative. A row with both filled, or neither, is refused, since an unquoted thousands comma ("1,234.56") would split an amount into two and could otherwise be misread.
148. **Payments are found by description,** not Category (Capital One's "Payment/Credit" covers payments, cash back and refunds): `AUTOPAY`, `PYMT` or `PAYMENT ... THANK YOU` -> transfer (card payment). Only `AUTOPAY PYMT` has been seen; the rest are guesses.
149. **Cash back / REWARD(S)** goes through `rewards_row` (stored, waits in Review; $0 = points only, excluded). The "CREDIT-CASH BACK REWARD" row has been seen. Income vs negative expense stays OPEN.
150. **Everything else is an expense** (a Credit is a refund; interest and fees are expenses, #decided 2026-11-01). Pending rows are assumed not to be in the export (unconfirmed).
151. **A trailing comma on a row is ignored** (the sample had one), but an unquoted comma in a description is re-joined: with 8 fields, the last empty one is dropped only if the Debit position holds an amount, not a category name.

### Apple Card parser (2026-11-16)
152. **Parser key `apple-card`.** Apple's Type column decides the kind: Payment -> transfer (card payment); Purchase, Credit, Debit and Installment -> expense (a Credit such as a return is negative = a refund); any other Type -> unknown (an expense on a card). Only Payment, Purchase, Debit and Credit have been seen.
153. **Daily Cash Adjustment is treated as a rewards row** (kind unknown, reason "rewards credit", waits in Review), not as spending and not as a transfer. It is the clawback of Daily Cash earned on a returned purchase: the cash was paid into another account (not on the card), then charged back here. Review it with the same treatment as the cash-back deposit on the other account (income vs negative expense is still OPEN), so the pair nets to zero; the return itself (-$89.48 in the sample) stays a plain refund. Alternative if the owner prefers: plain expense, which would overstate spending by the clawback.
154. **A row with a different number of columns than the header is refused** (e.g. an unquoted "1,234.56"), not guessed at. Whether Apple quotes thousands has not been seen.
155. **Merchant, Category and Purchased By are kept in raw_row only.** Apple's cleaned Merchant isn't used (the importer's own cleaning of the Description applies); Purchased By could later suggest the person.

### Phase 11c as built: Savings page (2026-12-07)
156. **"Actually saved" includes balance adjustments and rows still pending** (Review rows, unlinked transfers, transfers whose two sides post in different months), so bank change − card change always adds up. While any are present the page says **Provisional** and lists them. The breakdown expander shows income − spending + adjustments + pending = saved.
157. **An account whose opening balance falls inside the month starts from that balance**; one that opens after the month is left out and counted in a note.
158. **The bank step chart shows the month's change, built up from $0** (income, spending, card bills, moves, adjustments, Review), ending in a "Change" bar. Start and end bars were tried first, but a $30,000 balance dwarfed the steps; start and end are given in the caption instead. Money in is palette slot 1 (blue), money out slot 2 (orange), the same validated pair as cash flow; the total is neutral gray. Every chart has a table view.
159. **Accounts table columns are changes in each account's own balance** (held for bank & cash, owed for cards), so card spending shows as +. "Other" = balance adjustments and rows still in Review.
160. **"Whose money" lists Household, then each person who owns at least one account, then Joint.**
161. **The trend skips leading months with no rows** (before any data), and "saved in <year> so far" adds up the months shown through the chosen month.
162. **The "Bank check" column uses reconciliation as of the month's last day** (the same status labels as the Accounts page).

### SoFi duplicates by running balance (2027-01-02)
163. **Only SoFi uses the running balance to find duplicates** (`BALANCE_COLUMNS` in `budget/parsers/__init__.py`). BCU also has a running balance, but no rewording has been seen there.
164. **Date and amount must still match.** Balance alone isn't enough, since an account can return to the same balance. If SoFi also changes a row's *date* between exports, that row still imports twice.
165. **The description is still the fallback** when no stored row has that balance, so a balance SoFi restates later (e.g. a late row slotted into an earlier day) doesn't bring old rows in again.
166. **The first version imported is kept:** description, type, category and edits don't change when a reworded copy turns up. The Import page says how many duplicates were reworded.
167. **No migration, and duplicates already in the database are not removed.** The balance is read from `raw_row`, so older imports are recognised too. To clear existing duplicates: undo the later SoFi import and import its file again (this drops edits made to that import's rows).

### Notes on the Review page (2027-01-02)
168. **The editable column is Note, not the bank description,** which is raw data and stays read-only. Uncategorized now has it, as Needs care already did.
169. **A note is saved even if the row gets no category;** the row stays in the queue with its note. This now applies to Needs care too, where such a note used to be lost on Save. Unmatched transfers isn't a table and has no note field.

### Review page: tables reloading and dropdowns jumping (2027-01-02)
170. **The "Saved" message has a permanent slot** (`banner`). Before, its disappearance on the next edit shifted the page and the browser rebuilt the table.
171. **Review tables are shown at full height, with Save above them.** Streamlit (1.50 to 1.69 checked) scrolls an open dropdown back to the top when the mouse leaves the table, so the menu should stay within it. It can still happen in the last 8 or so rows; typing part of the category name avoids it. Picking categories outside the table would remove it completely, but is slower for many rows.

### Sorting in tables (2027-01-02)
172. **Money, month and date columns hold real numbers and dates**, formatted by the column (`app/tables.py`). This needs Streamlit 1.52 or newer, for the text shown in empty cells.
173. **Empty cells sort as zero** (between negative and positive amounts) and empty dates sort first. That's how Streamlit sorts; it can't be changed from Python.
174. **Editable amounts (Rules min/max, Budgets "New amount") are number columns.** Recent Streamlit versions ignore an entry with "$" or a comma and leave the cell as it was, so the help text says to leave them out. Fractions of a cent give an error on Save.
175. **Split amounts are still text.** Streamlit doesn't sort tables where rows can be added, so a number column would gain nothing there.
176. **Cells that mixed two things were separated:** Accounts has "Bank balance" and "Bank balance date"; the reconciliation history has "Difference" (an amount) and "Check" (✓ Matches / ⚠ Off / before the opening balance).

### Not yet addressed
30. **Categories and people** can only be edited with SQL or the seed file for now. SPEC's Settings page has no phase assigned. (Accounts can be edited on the Accounts page since phase 11a.)

---

## Decided (confirmed by the owner)

- **[2027-01-02] Floats may display money, never calculate it.** Whole cents stay the smallest unit, and all arithmetic uses the integers. Replaces the blanket "never use floats for amounts" rule, so that table columns can sort by value (CLAUDE.md; details: #172–176).
- **[2027-01-02] SoFi duplicates are found with the "Current balance" column,** because SoFi can change a transaction's description and type between exports (details: #163–167).
- **[2026-11-01] Starting taxonomy:** seed the SPEC §4 table as-is. The taxonomy itself is still OPEN until both partners confirm.
- **[2026-11-01] People and cards** live in the untracked `seed/local.toml`. The committed example file uses placeholders.
- **[2026-11-01] Interest and fees count as spending** (not excluded). SPEC §5 updated.
- **[2026-11-01] "Fees & Interest" is a subcategory under Discretionary**, "for now". Revisit if it causes headaches.
- **[2026-11-01] The masked card number in Citi descriptions** (`XXXXXXXXXXXX1234`) is probably a per-merchant virtual number, not the card's last 4. Don't use it to identify the card.
- **[2026-11-01] The trailing blank rows in the Citi sample** came from hand-editing the file. The parser skips blank rows anywhere anyway.
- **[2026-11-01] Development laptop is Windows (PowerShell).** Docs give Windows and Mac/Linux commands.
- **[2026-11-01] Seed warns** when `local.toml` disagrees with an existing card.
- **[2026-11-01] Citi's real CSV format** (as downloaded, viewed in Notepad): descriptions are quoted, amounts are not. A credit looks like ` -$ 1,878.69`, and its thousands comma splits it across two columns. Handle it in the parser (#39) rather than asking the owner to clean files.
- **[2026-11-01] Files opened and saved in Excel change format:** amounts become `($1,587.82)`-style (also split), quotes are dropped, the header gains a trailing comma, and dates lose leading zeros. The parser accepts both, and both give the same fingerprints. Still, import the original download, not an Excel-saved copy.
- **[2026-11-06] Scope extends to checking and savings accounts** (v2), with income, transfers, balances and net worth. SPEC.md rewritten; built before the IOU ledger.
- **[2026-11-06] A "Joint" person** owns joint accounts and is the purchaser of joint purchases.
- **[2026-11-06] Bookkeeping style:** thorough, "double-entry" style, but not overwhelming for household use (interpreted as #52).
- **[2026-11-06] "Accounts" are generic, with subtypes,** so investment accounts can be added later. Bank accounts are the focus now.
- **[2026-11-06] Venmo/Zelle, ATM withdrawals and paper checks are in scope but PINNED:** designed separately (SPEC §5a and phase 12), with extra review.
- **[2026-11-01] Chase CSV format** (real download): `Transaction Date,Post Date,Description,Category,Type,Amount,Memo`. Unix line endings, no quotes, no `$` or thousands commas; charges are negative (e.g. `-8.88`) with Type `Sale`.
- **[2026-11-01] Chase autopay rows** look like `AUTOMATIC PAYMENT - THANK`, with Type `Payment`, a positive amount and an empty Chase category. They're excluded as card payments (confirmed with a real row).
- **[2026-11-01] Pi:** Raspberry Pi 5 running Raspberry Pi OS 64-bit.
- **[2026-11-01] Off-Pi backups** go to a Mac / Linux machine / NAS, pushed nightly by the Pi with rsync over SSH.
- **[2026-11-01] Access away from home: not sure yet.** Home network only for now; Tailscale steps are written up as optional (docs/deploy.md §12).
- **[2026-11-01] Login is remembered for 30 days** per browser.
- **[2026-11-01] Citi autopay rows** look like `AUTOPAY <digits>RAUTOPAY AUTO-PMT`, with the amount in Credit as a negative. They're excluded as card payments.
- **[2026-11-14] Anything that posts in real currency is stored**, including discounts and cash-value rewards credits, so balances reconcile. The earlier rewards exclusion was only meant to keep out *points*; points-only rows stay excluded for now and may be tracked later. Pending rows and non-transaction lines are still excluded. Whether rewards are income or a negative expense is still OPEN.
- **[2026-11-14] Phase 11 is split:** 11a reconciliation and the Accounts page first, then 11b cash flow, net worth and Dashboard reports.
- **[2026-11-14] Split lines may point at a category or another account** (planned for phase 12), so one row can be part transfer and part expense: loan payments, Venmo fees, cash back. Loan accounts are designed in phase 12. Phase 10's matcher must not assume a transfer is always a whole row.
- **[2026-11-06] Card benefit statement credits are refunds** (negative spending), e.g. Amex's "$120 Disney Streaming Credit" -$10 offsets the Hulu charge. This does not settle the separate rewards / cash-back question (still OPEN).
- **[2026-12-07] Savings page** (design: docs/design/monthly-savings.md): Joint is its own group (not split 50/50); per-person figures follow the card/account **owner**, not the purchaser; the headline leads with "actually saved"; it's a new page, not a Dashboard section; the current month counts up to today.
- **[2026-11-14] Bank bonuses (e.g. SoFi's welcome bonus) are income.** They are not excluded like card rewards. The parser leaves them for Review, where they get an income category (e.g. Income › General) or a rule. This does not settle the card rewards / cash-back question (still OPEN).
