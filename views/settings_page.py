"""Settings -- replaces the six Add/Remove UserForms and the Control tab.

Every one of those forms opened with a warning that it would overwrite all months from the
chosen one onwards. None of that applies here: nothing is stored positionally, so adding an
account is an INSERT with a start date and earlier months are untouched by construction.
"""

from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal

import pandas as pd
import streamlit as st

from budget import reference, repo, sync, ui

data = ui.page_header(
    "Settings", "Accounts, categories, classifications and the year's parameters."
)

with ui.session() as session:
    state = sync.status(session)
    counts = reference.usage(session)

# Reference-data edits require being in sync (DESIGN.md 6.3.2). Inserting a transaction
# merges cleanly across machines; changing the lists both sides refer to does not.
if state.local.mode == sync.OFFLINE:
    st.warning(
        "**Read-only while checked out for offline use.** Transactions merge across "
        "machines; changes to the accounts and lists both machines refer to do not. "
        "Check in on the Sync page first."
    )
    READ_ONLY = True
else:
    READ_ONLY = False


def status_of(row) -> str:
    if row["valid_to"] is None:
        return "Open"
    return f"Closed {pd.to_datetime(row['valid_to']):%d %b %Y}"


def show_outcome(outcome) -> None:
    if outcome.ok:
        st.success(outcome.message)
        for w in outcome.warnings:
            st.info(w)
        ui.load_all.clear()
        ui.auto_push("the settings change")
    else:
        st.error(outcome.message)


# Alphabetical, case-insensitively, like every other list in the app. The sections had
# accreted in the order they were built, which meant Cards sat between Cycling and Monthly
# figures for no reason a reader could infer. Streamlit renders into whichever tab a block
# is attached to, so the `with` blocks below stay grouped by subject.
(
    tab_accounts,
    tab_cards,
    tab_categories,
    tab_classes,
    tab_cycling,
    tab_general,
    tab_monthly,
    tab_salary,
    tab_savings,
) = st.tabs(
    ["Accounts", "Cards", "Categories", "Classifications", "Cycling", "General",
     "Monthly figures", "Salary", "Savings targets"]
)

# ---------------------------------------------------------------------------- accounts

with tab_accounts:
    accounts = data["accounts"].copy()
    accounts["status"] = accounts.apply(status_of, axis=1)
    accounts["used by"] = accounts["id"].map(lambda i: counts["account"].get(i, 0))
    accounts["kind"] = accounts["type"].map(
        {"bank": "Bank account", "credit_card": "Credit card"}
    )

    st.dataframe(
        repo.sort_human(
            accounts[["name", "short_code", "kind", "status", "used by",
                      "is_savings", "is_investment", "is_isa", "interest_net"]],
            by="name",
        ),
        width="stretch",
        hide_index=True,
        column_config={
            "name": "Account",
            "short_code": "Code",
            "kind": "Type",
            "status": "Status",
            "used by": st.column_config.NumberColumn("Transactions", format="%d"),
            "is_savings": st.column_config.CheckboxColumn("Savings"),
            "is_investment": st.column_config.CheckboxColumn("Investment"),
            "is_isa": st.column_config.CheckboxColumn("ISA"),
            "interest_net": st.column_config.CheckboxColumn(
                "Interest net",
                help="Ticked where interest arrives already taxed. Left clear it is gross.",
            ),
        },
    )

    st.markdown("**How interest is paid**")
    st.caption(
        "Whether an account's interest arrives already taxed, which decides whether tax "
        "should be taken off again. Almost everything is gross, so this flags the "
        "exceptions. It drives the "
        "interest table under **Savings and investments**."
    )
    interest_frame = repo.sort_human(
        accounts[accounts["kind"] == "Bank account"][["id", "name", "interest_net"]],
        by="name",
    ).copy()
    interest_frame["interest_net"] = (
        interest_frame["interest_net"].fillna(False).astype(bool)
    )
    edited_interest = st.data_editor(
        interest_frame,
        width="stretch",
        hide_index=True,
        disabled=["id", "name"] if not READ_ONLY else True,
        column_order=["name", "interest_net"],
        column_config={
            "name": "Account",
            "interest_net": st.column_config.CheckboxColumn("Paid net of tax"),
        },
        key="interest_basis_editor",
    )
    if st.button("Save interest basis", disabled=READ_ONLY):
        changed = 0
        outcome = reference.Outcome(True, "Nothing changed.")
        with ui.session() as session, session.begin():
            for _, row in edited_interest.iterrows():
                was = bool(
                    interest_frame.loc[
                        interest_frame["id"] == row["id"], "interest_net"
                    ].iloc[0]
                )
                if bool(row["interest_net"]) != was:
                    outcome = reference.update_account(
                        session, int(row["id"]), interest_net=bool(row["interest_net"])
                    )
                    changed += 1
        if changed:
            show_outcome(outcome)
        else:
            st.info("Nothing changed.")

    st.divider()

    with st.expander("Add an account", expanded=False):
        st.caption(
            "Available from the date you choose. Earlier months are untouched — the account "
            "simply has no transactions in them."
        )
        with st.form("add_account"):
            row1 = st.columns(4)
            name = row1[0].text_input("Name")
            code = row1[1].text_input("Short code", help="e.g. HFX, BAAM")
            kind = row1[2].selectbox("Type", ["Bank account", "Credit card"])
            available = row1[3].date_input(
                "Available from", value=dt.date.today().replace(day=1), format="DD/MM/YYYY"
            )

            row2 = st.columns(4)
            savings = row2[0].checkbox("Savings account")
            savings_limit = row2[1].number_input(
                "Savings limit (£)", min_value=0.0, step=100.0,
                help="0 for no cap",
            )
            investment = row2[2].checkbox("Investment account")
            investment_limit = row2[3].number_input(
                "Investment limit (£)", min_value=0.0, step=100.0
            )
            isa = st.checkbox("Counts towards the ISA allowance")

            if st.form_submit_button("Add account", type="primary", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    _, outcome = reference.add_account(
                        session,
                        name=name,
                        short_code=code,
                        account_type="bank" if kind == "Bank account" else "credit_card",
                        valid_from=available,
                        is_savings=savings,
                        savings_limit=Decimal(str(savings_limit)) or None,
                        is_investment=investment,
                        investment_limit=Decimal(str(investment_limit)) or None,
                        is_isa=isa,
                    )
                show_outcome(outcome)

    with st.expander("Amend, close or reopen an account"):
        chosen = st.selectbox(
            "Account", ui.alphabetical(accounts["name"]), key="edit_account"
        )
        record = accounts[accounts["name"] == chosen].iloc[0]
        used = counts["account"].get(int(record["id"]), 0)
        st.caption(
            f"{used} transaction(s) reference this account. "
            + ("Closing keeps it available for the months it was used in."
               if used else "It has never been used, so it can be deleted outright.")
        )

        st.markdown("**Rename**")
        st.caption(
            "Applies to history as well as new entries. Transactions reference the account "
            "by id, not by name, so every existing one follows automatically — nothing is "
            "re-pointed and no history is rewritten."
        )
        with st.form("rename_account"):
            rename_cols = st.columns([2, 1, 1])
            new_name = rename_cols[0].text_input("New name", value=str(record["name"]))
            new_code = rename_cols[1].text_input(
                "Short code", value=str(record["short_code"])
            )
            rename_cols[2].write("")
            if rename_cols[2].form_submit_button("Rename", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    outcome = reference.update_account(
                        session, int(record["id"]),
                        name=new_name, short_code=new_code,
                    )
                show_outcome(outcome)

        st.divider()

        # The date an account opened decides which months its targets and its seed count in
        # -- a target dated before it is ignored, because a pot cannot be asked to save
        # anything in a month it did not exist in. Editable because the two are entered
        # separately and can disagree by a month: a one-off recorded against the month the
        # money was expected, on an account opened the month it actually arrived.
        st.markdown("**Available from**")
        st.caption(
            "The month this account opened. Targets and the seed count only from here, so "
            "moving it earlier brings an out-of-range target back into the reckoning. It "
            "cannot be set later than the account's first transaction."
        )
        with st.form("account_valid_from"):
            from_cols = st.columns([1, 1, 2])
            opened = from_cols[0].date_input(
                "Available from",
                value=pd.to_datetime(record["valid_from"]).date()
                if pd.notna(record["valid_from"])
                else dt.date.today(),
                format="DD/MM/YYYY",
                key="account_opened",
            )
            from_cols[1].write("")
            if from_cols[1].form_submit_button("Save date", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    outcome = reference.update_account(
                        session, int(record["id"]), valid_from=opened
                    )
                show_outcome(outcome)

        st.divider()

        left, right = st.columns(2)
        with left:
            st.markdown("**Close from a date**")
            closes = st.date_input(
                "Closed from", value=dt.date.today(), format="DD/MM/YYYY", key="close_acc"
            )
            if st.button("Close account", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    outcome = reference.retire(
                        session, "account", int(record["id"]), closes
                    )
                show_outcome(outcome)

        with right:
            st.markdown("**Reopen or delete**")
            if st.button("Reopen", disabled=READ_ONLY or record["valid_to"] is None):
                with ui.session() as session, session.begin():
                    outcome = reference.reinstate(session, "account", int(record["id"]))
                show_outcome(outcome)
            if st.button(
                "Delete permanently", disabled=READ_ONLY or used > 0,
                help="Only possible for an account that has never been used",
            ):
                with ui.session() as session, session.begin():
                    outcome = reference.delete(session, "account", int(record["id"]))
                show_outcome(outcome)

# -------------------------------------------------------------------------- categories

with tab_categories:
    categories = data["categories"].copy()
    categories["status"] = categories.apply(status_of, axis=1)
    categories["used by"] = categories["id"].map(lambda i: counts["category"].get(i, 0))

    st.dataframe(
        repo.sort_human(
            categories[["grouping", "name", "spend_type", "status", "used by"]],
            by=["grouping", "name"],
        ),
        width="stretch",
        hide_index=True,
        column_config={
            "name": "Category",
            "grouping": "Grouping",
            "spend_type": "Eligible transactions",
            "status": "Status",
            "used by": st.column_config.NumberColumn("Transactions", format="%d"),
        },
    )

    groupings = ui.alphabetical(categories["grouping"])

    with st.expander("Add a category"):
        with st.form("add_category"):
            row = st.columns(4)
            name = row[0].text_input("Name")
            grouping = row[1].selectbox("Grouping", groupings)
            spend_type = row[2].selectbox(
                "Eligible transactions", reference.SPEND_TYPES,
                help="Credit-only categories reject Debits, and vice versa",
            )
            available = row[3].date_input(
                "Available from", value=dt.date.today().replace(day=1),
                format="DD/MM/YYYY", key="cat_from",
            )
            if st.form_submit_button("Add category", type="primary", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    _, outcome = reference.add_category(
                        session, name, grouping, spend_type, available
                    )
                show_outcome(outcome)

    with st.expander("Amend, close or reopen a category"):
        chosen = st.selectbox(
            "Category", ui.alphabetical(categories["name"]), key="edit_category"
        )
        record = categories[categories["name"] == chosen].iloc[0]
        used = counts["category"].get(int(record["id"]), 0)
        st.caption(f"{used} transaction(s) reference this category.")

        edit_col, close_col = st.columns(2)
        with edit_col:
            st.markdown("**Amend**")
            new_grouping = st.selectbox(
                "Grouping", groupings,
                index=groupings.index(record["grouping"])
                if record["grouping"] in groupings else 0,
                key="cat_grouping",
            )
            new_spend = st.selectbox(
                "Eligible transactions", reference.SPEND_TYPES,
                index=reference.SPEND_TYPES.index(record["spend_type"])
                if record["spend_type"] in reference.SPEND_TYPES else 0,
                key="cat_spend",
            )
            if st.button("Save changes", disabled=READ_ONLY, key="save_cat"):
                with ui.session() as session, session.begin():
                    outcome = reference.update_category(
                        session, int(record["id"]),
                        grouping=new_grouping, spend_type=new_spend,
                    )
                show_outcome(outcome)

        with close_col:
            st.markdown("**Close or reopen**")
            closes = st.date_input(
                "Closed from", value=dt.date.today(), format="DD/MM/YYYY", key="close_cat"
            )
            if st.button("Close category", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    outcome = reference.retire(
                        session, "category", int(record["id"]), closes
                    )
                show_outcome(outcome)
            if st.button(
                "Reopen", disabled=READ_ONLY or record["valid_to"] is None, key="reopen_cat"
            ):
                with ui.session() as session, session.begin():
                    outcome = reference.reinstate(session, "category", int(record["id"]))
                show_outcome(outcome)

# --------------------------------------------------------------------- classifications

with tab_classes:
    classes = data["classifications"].copy()
    classes["status"] = classes.apply(status_of, axis=1)
    classes["used by"] = classes["id"].map(lambda i: counts["classification"].get(i, 0))

    st.caption(
        "Direction is the multiplier applied to a classification's totals — only Excess "
        "uses −1. Rollover controls whether a month's closing balance carries forward."
    )
    st.dataframe(
        repo.sort_human(
            classes[["name", "direction", "rollover", "status", "used by"]], by="name"
        ),
        width="stretch",
        hide_index=True,
        column_config={
            "name": "Classification",
            "direction": st.column_config.NumberColumn("Direction", format="%d"),
            "rollover": "Rollover",
            "status": "Status",
            "used by": st.column_config.NumberColumn("Transactions", format="%d"),
        },
    )

    with st.expander("Add a classification"):
        with st.form("add_class"):
            row = st.columns(4)
            name = row[0].text_input("Name")
            direction = row[1].selectbox(
                "Direction", [1, -1],
                help="−1 inverts the sign of this classification's totals, as Excess does",
            )
            rollover = row[2].selectbox("Rollover", reference.ROLLOVERS)
            available = row[3].date_input(
                "Available from", value=dt.date.today().replace(day=1),
                format="DD/MM/YYYY", key="class_from",
            )
            spend = st.checkbox("Counts as spending", value=True)
            if st.form_submit_button(
                "Add classification", type="primary", disabled=READ_ONLY
            ):
                with ui.session() as session, session.begin():
                    _, outcome = reference.add_classification(
                        session, name, int(direction), rollover, available, spend
                    )
                show_outcome(outcome)

    with st.expander("Amend, close or reopen a classification"):
        chosen = st.selectbox(
            "Classification", ui.alphabetical(classes["name"]), key="edit_class"
        )
        record = classes[classes["name"] == chosen].iloc[0]
        used = counts["classification"].get(int(record["id"]), 0)
        st.caption(f"{used} transaction(s) reference this classification.")

        edit_col, close_col = st.columns(2)
        with edit_col:
            st.markdown("**Amend**")
            new_rollover = st.selectbox(
                "Rollover", reference.ROLLOVERS,
                index=reference.ROLLOVERS.index(record["rollover"])
                if record["rollover"] in reference.ROLLOVERS else 0,
                key="class_rollover",
            )
            new_direction = st.selectbox(
                "Direction", [1, -1],
                index=0 if int(record["direction"]) == 1 else 1,
                key="class_direction",
            )
            if st.button("Save changes", disabled=READ_ONLY, key="save_class"):
                with ui.session() as session, session.begin():
                    outcome = reference.update_classification(
                        session, int(record["id"]),
                        rollover=new_rollover, direction=int(new_direction),
                    )
                show_outcome(outcome)

        with close_col:
            st.markdown("**Close or reopen**")
            closes = st.date_input(
                "Closed from", value=dt.date.today(), format="DD/MM/YYYY", key="close_class"
            )
            if st.button("Close classification", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    outcome = reference.retire(
                        session, "classification", int(record["id"]), closes
                    )
                show_outcome(outcome)
            if st.button(
                "Reopen", disabled=READ_ONLY or record["valid_to"] is None, key="reopen_class"
            ):
                with ui.session() as session, session.begin():
                    outcome = reference.reinstate(
                        session, "classification", int(record["id"])
                    )
                show_outcome(outcome)

# ------------------------------------------------------------------------------ cycling

with tab_cycling:
    st.caption(
        "What a day's cycling saves, by kind — the fare a ride avoided. Each rate is stored "
        "against the date it took effect, and a day is valued at the rate in force on that "
        "day, so raising a fare applies from here on and leaves earlier rides at what they "
        "were actually worth."
    )

    rates = data["cycling_rates"]
    if rates.empty:
        st.info("No rates set. Nothing ridden will score a saving until there are.")
    else:
        shown = rates.copy()
        shown["kind"] = shown["kind"].str.title()
        st.dataframe(
            ui.money_table(
                repo.sort_human(shown, by=["kind", "effective_from"]),
                ["amount"],
                labels={"kind": "Kind", "effective_from": "From", "amount": "Saving per day"},
            ),
            width="stretch",
            hide_index=True,
        )

    with st.form("cycling_rate"):
        fields = st.columns(3)
        kind = fields[0].selectbox(
            "Kind", ["commute", "band", "gym"], format_func=str.title,
            help="A day flagged more than once counts once, at the highest of these",
        )
        rate_from = fields[1].date_input(
            "From", value=dt.date(2026, 4, 1), format="DD/MM/YYYY", key="rate_from"
        )
        rate_amount = fields[2].number_input(
            "Saving per day (£)", min_value=0.0, step=0.10, format="%.2f"
        )
        if st.form_submit_button("Save rate", type="primary", disabled=READ_ONLY):
            with ui.session() as session, session.begin():
                outcome = reference.set_cycling_rate(
                    session, kind, rate_from, Decimal(str(rate_amount))
                )
            show_outcome(outcome)

    if not rates.empty:
        options = list(rates.itertuples(index=False))
        chosen_rate = st.selectbox(
            "Remove a rate",
            options=range(len(options)),
            format_func=lambda i: (
                f"{options[i].kind.title()} from "
                f"{options[i].effective_from:%d %b %Y} — {ui.money(options[i].amount)}"
            ),
            key="remove_rate",
        )
        if st.button("Remove rate", disabled=READ_ONLY):
            row = options[chosen_rate]
            with ui.session() as session, session.begin():
                outcome = reference.remove_cycling_rate(
                    session, row.kind, row.effective_from
                )
            show_outcome(outcome)

# -------------------------------------------------------------------------------- cards

with tab_cards:
    st.caption(
        "Balance-transfer cards, tracked for payoff. These are separate from the credit "
        "cards transactions are recorded against, which is why they carry their own "
        "borrowed amount rather than deriving one from the ledger."
    )

    cards = data["cards"]
    if cards.empty:
        st.info("No cards yet.")
    else:
        shown = repo.sort_human(cards, by="name").copy()
        shown["min_pct"] = shown["min_payment_pct"].astype(float).round(2)
        st.dataframe(
            ui.money_table(
                shown[["name", "credit_limit", "opening_balance", "opening_date",
                       "term_months", "payment_day", "min_pct"]],
                ["credit_limit", "opening_balance"],
                labels={
                    "name": "Card", "credit_limit": "Credit limit",
                    "opening_balance": "Amount borrowed", "opening_date": "Date of borrowing",
                    "term_months": "Term (months)", "payment_day": "Payment day",
                    "min_pct": "Minimum %",
                },
                formats={"min_pct": "{:,.2f}"},
            ),
            width="stretch",
            hide_index=True,
        )
        st.caption(
            "The term runs from the date of borrowing, so a 13-month transfer taken out "
            "in June clears the following July."
        )

    with st.expander("Add a card"):
        with st.form("add_card"):
            row_one = st.columns(3)
            card_name = row_one[0].text_input("Name")
            card_limit = row_one[1].number_input(
                "Credit limit (£)", min_value=0.0, step=500.0, format="%.2f"
            )
            card_borrowed = row_one[2].number_input(
                "Amount borrowed (£)", min_value=0.0, step=500.0, format="%.2f"
            )

            row_two = st.columns(4)
            card_date = row_two[0].date_input(
                "Date of borrowing", value=dt.date.today().replace(day=1),
                format="DD/MM/YYYY", key="card_date",
            )
            card_term = row_two[1].number_input(
                "Term (months)", min_value=1, max_value=120, value=12, step=1, format="%d",
                help="The promotional period. The final instalment settles the balance.",
            )
            card_pay_day = row_two[2].number_input(
                "Payment day", min_value=1, max_value=31, value=1, step=1, format="%d"
            )
            card_min = row_two[3].number_input(
                "Minimum % ", min_value=0.0, max_value=100.0, value=2.5, step=0.25,
                format="%.2f", help="Of the outstanding balance, each month",
            )

            if st.form_submit_button("Add card", type="primary", disabled=READ_ONLY):
                with ui.session() as session, session.begin():
                    _, outcome = reference.add_card(
                        session,
                        name=card_name,
                        opening_balance=Decimal(str(card_borrowed)),
                        opening_date=card_date,
                        term_months=int(card_term),
                        # Stored as a fraction, which is what the amortisation expects and
                        # how the workbook's S column held it; shown as a percentage.
                        min_payment_pct=Decimal(str(card_min)),
                        payment_day=int(card_pay_day),
                        credit_limit=Decimal(str(card_limit)) or None,
                    )
                show_outcome(outcome)

    if not cards.empty:
        with st.expander("Amend or remove a card"):
            chosen_card = st.selectbox(
                "Card", ui.alphabetical(cards["name"]), key="edit_card"
            )
            card = cards[cards["name"] == chosen_card].iloc[0]

            with st.form("edit_card_form"):
                row_one = st.columns(3)
                new_name = row_one[0].text_input("Name", value=str(card["name"]))
                new_limit = row_one[1].number_input(
                    "Credit limit (£)", min_value=0.0, step=500.0, format="%.2f",
                    value=float(card["credit_limit"] or 0),
                )
                new_borrowed = row_one[2].number_input(
                    "Amount borrowed (£)", min_value=0.0, step=500.0, format="%.2f",
                    value=float(card["opening_balance"]),
                )

                row_two = st.columns(4)
                new_date = row_two[0].date_input(
                    "Date of borrowing", value=card["opening_date"], format="DD/MM/YYYY",
                    key="edit_card_date",
                )
                new_term = row_two[1].number_input(
                    "Term (months)", min_value=1, max_value=120, step=1, format="%d",
                    value=int(card["term_months"]),
                )
                new_pay_day = row_two[2].number_input(
                    "Payment day", min_value=1, max_value=31, step=1, format="%d",
                    value=int(card["payment_day"] or 1),
                )
                new_min = row_two[3].number_input(
                    "Minimum %", min_value=0.0, max_value=100.0, step=0.25, format="%.2f",
                    value=round(float(card["min_payment_pct"]), 2),
                )

                if st.form_submit_button("Save card", disabled=READ_ONLY):
                    with ui.session() as session, session.begin():
                        outcome = reference.update_card(
                            session, int(card["id"]),
                            name=new_name,
                            credit_limit=Decimal(str(new_limit)) or None,
                            opening_balance=Decimal(str(new_borrowed)),
                            opening_date=new_date,
                            term_months=int(new_term),
                            payment_day=int(new_pay_day),
                            min_payment_pct=Decimal(str(new_min)),
                        )
                    show_outcome(outcome)

            if st.button("Remove card", disabled=READ_ONLY, key="remove_card"):
                with ui.session() as session, session.begin():
                    outcome = reference.delete_card(session, int(card["id"]))
                show_outcome(outcome)
            st.caption(
                "Removing is a real delete: cards carry no transactions, so there is no "
                "history to orphan. A card's rate changes go with it."
            )

    # ---- minimum payment changes -----------------------------------------------------

    if not cards.empty:
        st.divider()
        st.subheader("Minimum payment changes")
        st.caption(
            "The **Minimum %** on a card above is the rate it opens on. Where an issuer "
            "has given notice of a change, add a row here: the new rate applies from the "
            "month shown and holds until the next change, or to the end of the term. Add "
            "as many as you need — the instalments before a change are left exactly as "
            "they were. Clear a row with the bin to remove a change."
        )

        card_names = ui.alphabetical(cards["name"])
        card_ids = dict(zip(cards["name"], cards["id"]))
        card_rates = data.get("card_rates")

        # The months worth offering: from the earliest card's opening to the latest payoff,
        # plus a year. Beyond a card's own term a change can never apply, but the list is
        # shared by every card, so it has to span the longest-running one.
        opening = min(repo.period_of(d) for d in cards["opening_date"])
        latest = max(
            repo.month_add(repo.period_of(row["opening_date"]), int(row["term_months"]))
            for _, row in cards.iterrows()
        )
        month_options = repo.period_range(
            opening, repo.month_add(max(latest, repo.period_of(dt.date.today())), 12)
        )

        rate_frame = pd.DataFrame(
            [
                {
                    "id": int(row["id"]),
                    "card": row["card"],
                    "from_period": row["from_period"],
                    "min_pct": round(float(row["min_payment_pct"]), 2),
                }
                for _, row in (
                    card_rates.iterrows() if card_rates is not None
                    and not card_rates.empty else []
                )
            ],
            columns=["id", "card", "from_period", "min_pct"],
        )

        edited_rates = st.data_editor(
            rate_frame,
            width="stretch",
            hide_index=True,
            num_rows="fixed" if READ_ONLY else "dynamic",
            disabled=["id"] if not READ_ONLY else True,
            column_order=["card", "from_period", "min_pct"],
            column_config={
                "card": st.column_config.SelectboxColumn(
                    "Card", options=card_names, required=True
                ),
                "from_period": st.column_config.SelectboxColumn(
                    "From", options=month_options, required=True,
                    help="The month the new rate starts. A month and year, not a date — "
                         "the schedule is monthly.",
                ),
                "min_pct": st.column_config.NumberColumn(
                    "Minimum %", min_value=0.0, max_value=100.0, step=0.25,
                    format="%.2f", help="Of the outstanding balance, from that month on.",
                ),
            },
            key="card_rate_editor",
        )

        if st.button("Save rate changes", disabled=READ_ONLY, key="save_card_rates"):
            # Names to ids, and nothing else. In repo so it can be tested directly:
            # st.data_editor is a canvas widget that AppTest cannot drive, so logic left
            # inline here is logic no test can reach.
            rows, unnamed = repo.card_rate_rows(edited_rates, card_ids)

            if unnamed:
                outcome = reference.Outcome(
                    False, "Nothing saved — pick a card for: " + ", ".join(unnamed)
                )
            else:
                with ui.session() as session, session.begin():
                    outcome = reference.replace_card_rates(session, rows)
            show_outcome(outcome)

# ----------------------------------------------------------------------- monthly figures

with tab_monthly:
    st.caption(
        "The two things that vary by month: the daily allowance that feeds a "
        "classification's running total, and the target spend for each category. Both are "
        "held per month, so a new month starts from what was set rather than from whatever "
        "a template happened to carry."
    )

    monthly_period = ui.month_select(
        "Month", data["all_periods"], key="monthly_period",
    )

    allowances = data["allowances"]
    budgets = data["budgets"]
    classifications = data["classifications"]
    categories_all = data["categories"]

    # A month with nothing stored inherits the most recent month that has something, so a
    # new month opens with a sensible starting point rather than a blank sheet.
    def most_recent_with(frame: pd.DataFrame, before: str) -> str | None:
        if frame.empty:
            return None
        earlier = sorted({p for p in frame["period"] if p < before})
        return earlier[-1] if earlier else None

    allowance_here = allowances[allowances["period"] == monthly_period]
    allowance_source = monthly_period
    if allowance_here.empty:
        fallback = most_recent_with(allowances, monthly_period)
        if fallback:
            allowance_here = allowances[allowances["period"] == fallback]
            allowance_source = fallback

    st.subheader("Daily allowance")
    if allowance_source != monthly_period:
        st.caption(
            f"Nothing stored for {repo.period_label(monthly_period)} — showing "
            f"{repo.period_label(allowance_source)}'s figures as a starting point. Saving "
            "writes them to the month you have chosen."
        )

    allowance_rows = []
    for _, cls in classifications.iterrows():
        match = allowance_here[allowance_here["classification"] == cls["name"]]
        allowance_rows.append(
            {
                "id": int(cls["id"]),
                "classification": cls["name"],
                "daily": float(match["daily_amount"].iloc[0]) if not match.empty else 0.0,
            }
        )
    allowance_frame = repo.sort_human(pd.DataFrame(allowance_rows), by="classification")

    edited_allowances = st.data_editor(
        allowance_frame,
        width="stretch",
        hide_index=True,
        disabled=["id", "classification"] if not READ_ONLY else True,
        column_order=["classification", "daily"],
        column_config={
            "classification": "Classification",
            "daily": ui.editable_money(
                "Per day", "Added to the running total on every day of the month"
            ),
        },
        key=f"allowance_editor_{monthly_period}",
    )

    st.subheader("Target spend by category")
    budget_here = budgets[budgets["period"] == monthly_period]
    budget_source = monthly_period
    if budget_here.empty:
        fallback = most_recent_with(budgets, monthly_period)
        if fallback:
            budget_here = budgets[budgets["period"] == fallback]
            budget_source = fallback
    if budget_source != monthly_period:
        st.caption(
            f"Showing {repo.period_label(budget_source)}'s targets as a starting point."
        )

    targets_by_category = (
        budget_here.set_index("category")["expected"].to_dict()
        if not budget_here.empty
        else {}
    )
    budget_rows = [
        {
            "id": int(cat["id"]),
            "grouping": cat["grouping"],
            "category": cat["name"],
            "target": float(targets_by_category.get(cat["name"], 0) or 0),
        }
        for _, cat in categories_all.iterrows()
    ]
    budget_frame = repo.sort_human(
        pd.DataFrame(budget_rows), by=["grouping", "category"]
    )

    edited_budgets = st.data_editor(
        budget_frame,
        width="stretch",
        hide_index=True,
        disabled=["id", "grouping", "category"] if not READ_ONLY else True,
        column_order=["grouping", "category", "target"],
        column_config={
            "grouping": "Grouping",
            "category": "Category",
            "target": ui.editable_money("Target"),
        },
        key=f"budget_editor_{monthly_period}",
        height=420,
    )

    if st.button(
        f"Save {repo.period_label(monthly_period)}", type="primary", disabled=READ_ONLY
    ):
        with ui.session() as session, session.begin():
            for _, row in edited_allowances.iterrows():
                reference.set_allowance(
                    session, monthly_period, int(row["id"]),
                    Decimal(str(row["daily"] or 0)),
                )
            for _, row in edited_budgets.iterrows():
                reference.set_budget(
                    session, monthly_period, int(row["id"]),
                    Decimal(str(row["target"] or 0)),
                )
            outcome = reference.Outcome(
                True, f"Saved figures for {repo.period_label(monthly_period)}."
            )
        show_outcome(outcome)

# ------------------------------------------------------------------------------ salary

with tab_salary:
    st.caption(
        "What a payslip is made of, beyond the tax bands. These are policy rather than pay — "
        "how much of base goes into the pension, what the car allowance is worth — and they "
        "are kept deliberately apart from the thresholds and allowances on the **Salary → "
        "Tax bands** tab, so editing one cannot disturb the other."
    )

    params = repo.salary_parameters(data["settings"])

    with st.form("salary_parameters"):
        st.markdown("**Deductions and allowances**")
        row = st.columns(3)
        pension_rate = row[0].number_input(
            "Pension (% of base)", min_value=0.0, max_value=100.0, step=0.5,
            format="%.2f", value=float(params["pension_rate"]),
            help="Charged on base salary only — the car allowance is not pensionable.",
        )
        home_working = row[1].number_input(
            "Home working allowance (£/month)", min_value=0.0, step=1.0, format="%.2f",
            value=float(params["home_working_allowance"]),
            help="Paid on top and not taxable, so it passes straight through to net pay.",
        )
        holiday_pay = row[2].number_input(
            "Holiday pay (£/month)", min_value=0.0, step=1.0, format="%.2f",
            value=float(params["holiday_pay_monthly"]),
            help="Deducted before tax. A month with a recorded payslip uses that figure "
                 "instead of this one.",
        )

        st.markdown("**Car allowance**")
        st.caption(
            "A percentage of base salary up to a threshold and a lower one above it. "
            + (
                # The worked example is the real base salary, which is the one figure this
                # section exists to explain and the one the privacy switch is there to hide.
                ""
                if ui.private()
                else "On a base of £118,905 that is 12% of £50,000 plus 5% of £68,905 — "
                     "£9,445.25 a year. "
            )
            + "Derived rather than stored, so a pay rise moves it automatically."
        )
        car = st.columns(3)
        car_threshold = car[0].number_input(
            "Threshold (£)", min_value=0.0, step=1000.0, format="%.2f",
            value=float(params["car_allowance_threshold"]),
        )
        car_lower = car[1].number_input(
            "Rate up to the threshold (%)", min_value=0.0, max_value=100.0, step=0.5,
            format="%.2f", value=float(params["car_allowance_lower_rate"]),
        )
        car_upper = car[2].number_input(
            "Rate above the threshold (%)", min_value=0.0, max_value=100.0, step=0.5,
            format="%.2f", value=float(params["car_allowance_upper_rate"]),
        )

        if st.form_submit_button("Save salary parameters", type="primary",
                                 disabled=READ_ONLY):
            with ui.session() as session, session.begin():
                for key, value in (
                    ("pension_rate", pension_rate),
                    ("home_working_allowance", home_working),
                    ("holiday_pay_monthly", holiday_pay),
                    ("car_allowance_threshold", car_threshold),
                    ("car_allowance_lower_rate", car_lower),
                    ("car_allowance_upper_rate", car_upper),
                ):
                    outcome = reference.set_setting(session, key, value)
            show_outcome(outcome)

    # What the parameters currently produce, so a change can be checked before it matters.
    profiles = data["salary_profiles"]
    if not profiles.empty:
        base = repo.base_in_force(profiles, dt.date.today())
        if base is not None:
            allowance = repo.car_allowance(base, params)
            pension = base * params["pension_rate"] / repo.HUNDRED
            st.divider()
            st.markdown("**On the salary currently in force**")
            summary = pd.DataFrame(
                [
                    {"line": "Base salary", "annual": base, "monthly": base / 12},
                    {"line": "Car allowance", "annual": allowance,
                     "monthly": allowance / 12},
                    {"line": "Home working allowance",
                     "annual": params["home_working_allowance"] * 12,
                     "monthly": params["home_working_allowance"]},
                    {"line": "Pension", "annual": -pension, "monthly": -pension / 12},
                    {"line": "Holiday pay",
                     "annual": -params["holiday_pay_monthly"] * 12,
                     "monthly": -params["holiday_pay_monthly"]},
                ]
            )
            st.dataframe(
                ui.money_table(
                    summary, ["annual", "monthly"],
                    labels={"line": "", "annual": "Annual", "monthly": "Monthly"},
                    mask=ui.private(),
                ),
                width="stretch",
                hide_index=True,
            )
            st.caption(
                "Deductions are shown negative. NI and PAYE are charged on base plus car "
                "allowance less pension and holiday pay — the home working allowance is "
                "outside the tax calculation entirely."
            )

# ---------------------------------------------------------------------- savings targets

with tab_savings:
    st.caption(
        "How much should go into each pot every month. These drive the 'Required' columns on "
        "the Savings and investments page, which accumulate: a month that falls short raises "
        "the bar for the next one."
    )

    plan = data["savings_plan"]
    pots = data["accounts"][
        data["accounts"]["is_savings"].astype(bool)
        | data["accounts"]["is_investment"].astype(bool)
    ]
    pots = repo.sort_human(pots, by="name")

    # ---- the plan, per account, effective-dated ------------------------------------
    st.markdown("**The plan**")
    st.caption(
        "Per account and effective-dated. Saving against a date that has no set yet "
        "creates one and leaves the earlier figures intact for the months they applied to. "
        "A pot being wound down needs an explicit **0**, not a blank: a blank carries the "
        "previous figure forward."
    )

    stored_dates = repo.plan_dates(plan)
    # The set in force *now*, not the last one stored. The plan runs ahead of itself -- there
    # is a revision dated May 2027 -- and opening on that would show a future set as though
    # it were current.
    started = [d for d in stored_dates if d <= dt.date.today()]
    current = (
        started[-1] if started
        else (stored_dates[0] if stored_dates else dt.date.today().replace(day=1))
    )

    # Every revision is kept, so an earlier plan can be read back rather than reconstructed.
    # The dropdown is the stored ones; the date picker beside it is for starting a new set,
    # which is the only case where a date that is not already in the list makes sense.
    NEW = "Start a new revision…"
    date_cols = st.columns([2, 1, 2])
    choice = date_cols[0].selectbox(
        "Revision",
        options=[NEW] + list(reversed(stored_dates)),
        index=(list(reversed(stored_dates)).index(current) + 1) if stored_dates else 0,
        format_func=lambda d: (
            d if isinstance(d, str)
            else f"{d:%d %b %Y}"
            + ("  ← in force" if d == current else "")
            + ("  (future)" if d > dt.date.today() else "")
        ),
        key="plan_revision",
    )
    if choice == NEW:
        plan_from = date_cols[1].date_input(
            "From", value=dt.date.today().replace(day=1), format="DD/MM/YYYY",
            key="plan_effective_new",
        )
    else:
        plan_from = choice
        date_cols[1].caption("")
        date_cols[1].caption(f"Editing {plan_from:%d %b %Y}")

    date_cols[2].caption("")
    date_cols[2].caption(
        f"{len(stored_dates)} revision(s) stored: "
        + (", ".join(f"{d:%d/%m/%Y}" for d in stored_dates) or "none")
        + ". Earlier ones stay as they are — a past month keeps the plan it was measured "
        "against."
    )

    # An empty plan is either a genuinely empty table or a dashboard reading somewhere other
    # than you think, and those look identical on screen. Rather than guess, say which file
    # was opened and what is in it -- counted here and now, not from the cached read, so a
    # disagreement between the two is itself the answer.
    if not stored_dates:
        st.warning(
            "**No savings plan was loaded.** If you are expecting targets here, the figures "
            "below say which database was read and what it contains."
        )
        import sqlite3

        from budget import config

        def count(table: str) -> str:
            try:
                conn = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True)
                try:
                    return f"{conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]:,}"
                finally:
                    conn.close()
            except Exception as exc:  # noqa: BLE001
                return f"unreadable ({type(exc).__name__})"

        import hashlib
        import platform

        def identity() -> str:
            """The file's own fingerprint, so this can be compared against diagnose.bat --
            two processes disagreeing about one path is settled by the bytes, not by
            argument."""
            try:
                raw = config.DB_PATH.read_bytes()
                return hashlib.sha256(raw).hexdigest()[:32]
            except OSError as exc:
                return f"unreadable ({type(exc).__name__})"

        st.code(
            "\n".join(
                [
                    f"machine           {platform.node()}",
                    f"database          {config.DB_PATH}",
                    f"exists            {config.DB_PATH.exists()}",
                    f"BUDGET_DB_PATH    {os.environ.get('BUDGET_DB_PATH', '(not set)')}",
                    f"sha256            {identity()}",
                    f"savings_plan      {count('savings_plan')} row(s) in the file",
                    f"loaded into page  {len(plan):,} row(s)",
                    f"transactions      {count('txn')} row(s) in the file",
                    f"fingerprint       {ui.db_fingerprint()}",
                ]
            ),
            language="text",
        )
        st.caption(
            "If **savings_plan** has rows in the file but none loaded into the page, the "
            "read is stale — use **Refresh data** in the sidebar. If the file itself has "
            "none, the plan needs entering. If the path is not the one you expect, something "
            "is overriding it."
        )

    in_force = repo.plan_in_force(plan, plan_from).set_index("account")
    plan_rows = [
        {
            "id": int(row["id"]),
            "account": row["name"],
            "kind": "Investments" if row["is_investment"] else "Savings",
            "amount": (
                float(in_force.loc[row["name"], "amount"])
                if row["name"] in in_force.index
                else 0.0
            ),
        }
        for _, row in pots.iterrows()
    ]

    edited_plan = st.data_editor(
        pd.DataFrame(plan_rows),
        width="stretch",
        hide_index=True,
        disabled=["id", "account", "kind"] if not READ_ONLY else True,
        column_order=["account", "kind", "amount"],
        column_config={
            "account": "Account",
            "kind": "Counts towards",
            "amount": ui.editable_money("Monthly target"),
        },
        key=f"savings_plan_editor_{plan_from}",
    )

    totals = edited_plan.groupby("kind")["amount"].sum().to_dict()
    st.caption(
        f"That set totals **{ui.money(totals.get('Savings', 0))}** into savings and "
        f"**{ui.money(totals.get('Investments', 0))}** into investments each month — "
        f"{ui.money(sum(totals.values()))} altogether. The overview below is this sum, not a "
        "second figure typed beside it. A **negative** target is allowed and means what it "
        "says: money leaving that pot, usually because it is going into another one, where "
        "the matching positive target sits."
    )

    buttons = st.columns([1, 1, 3])
    if buttons[0].button("Save the plan", type="primary", disabled=READ_ONLY,
                         key="save_plan"):
        with ui.session() as session, session.begin():
            for _, row in edited_plan.iterrows():
                reference.set_savings_plan(
                    session, int(row["id"]), plan_from,
                    Decimal(str(row["amount"] or 0)),
                )
            outcome = reference.Outcome(
                True, f"Plan saved, in force from {plan_from:%d %b %Y}."
            )
        show_outcome(outcome)

    if buttons[1].button(
        "Remove this revision",
        disabled=READ_ONLY or plan_from not in stored_dates,
        key="drop_plan",
        help="Deletes every target dated from this day, so the previous set applies again.",
    ):
        with ui.session() as session, session.begin():
            outcome = reference.remove_savings_plan_date(session, plan_from)
        show_outcome(outcome)

    # ---- one-offs ------------------------------------------------------------------
    st.markdown("**One-off additions and withdrawals**")
    st.caption(
        "A lump sum planned into or out of a pot in a single month, and not again — a "
        "windfall going in, or a deposit coming out. Folding one into the plan above would "
        "misstate every month after it, and leaving it out means the target is knowingly "
        "wrong for the month it lands in. These are **netted into** the monthly target for "
        "their month. Negative means money coming out."
    )

    adjustments = data["savings_adjustments"]
    if adjustments.empty:
        st.caption("None recorded.")
    else:
        shown = adjustments.copy()
        shown["month"] = shown["period"].map(repo.period_label)
        st.dataframe(
            ui.money_table(
                repo.sort_human(shown, by=["period", "account"])[
                    ["month", "account", "amount", "note"]
                ],
                ["amount"],
                labels={"month": "Month", "account": "Account", "amount": "Amount",
                        "note": "Note"},
            ),
            width="stretch",
            hide_index=True,
        )

    with st.form("savings_adjustment"):
        fields = st.columns([1, 1, 1, 2])
        with fields[0]:
            one_off_period = ui.month_select(
                "Month", data["all_periods"], key="one_off_period",
            )
        one_off_account = fields[1].selectbox(
            "Account", ui.alphabetical(pots["name"]), key="one_off_account",
        )
        one_off_amount = fields[2].number_input(
            "Amount (£)", step=100.0, format="%.2f", value=0.0,
            help="Negative for money coming out of the pot.",
        )
        one_off_note = fields[3].text_input(
            "Note", placeholder="e.g. deposit for the flat", key="one_off_note"
        )
        if st.form_submit_button("Add one-off", disabled=READ_ONLY):
            account_id = int(pots.loc[pots["name"] == one_off_account, "id"].iloc[0])
            with ui.session() as session, session.begin():
                _, outcome = reference.add_savings_adjustment(
                    session, one_off_period, account_id,
                    Decimal(str(one_off_amount)), one_off_note or None,
                )
            show_outcome(outcome)

    if not adjustments.empty:
        options = list(adjustments["id"])
        indexed = adjustments.set_index("id")
        drop = st.selectbox(
            "Remove a one-off",
            options=options,
            format_func=lambda i: (
                f"{repo.period_label(indexed.loc[i, 'period'])} · "
                f"{indexed.loc[i, 'account']} · {ui.money(indexed.loc[i, 'amount'])}"
                + (f" · {indexed.loc[i, 'note']}" if indexed.loc[i, "note"] else "")
            ),
            key="drop_one_off",
        )
        if st.button("Remove one-off", disabled=READ_ONLY, key="do_drop_one_off"):
            with ui.session() as session, session.begin():
                outcome = reference.remove_savings_adjustment(session, int(drop))
            show_outcome(outcome)

    # ---- the expected return -------------------------------------------------------
    st.markdown("**Expected investment return**")
    with st.form("investment_return"):
        rate_cols = st.columns([1, 3])
        annual = rate_cols[0].number_input(
            "Annual (%)",
            value=float(repo.investment_return_rate(data["settings"]) * 100),
            min_value=0.0, max_value=100.0, step=0.25, format="%.2f",
        )
        monthly = repo.monthly_rate(Decimal(str(annual)) / 100)
        rate_cols[1].caption("")
        rate_cols[1].caption(
            f"Compounds to **{ui.percent(monthly * 100, 4)}%** a month — the plan's "
            "`=(1+L4)^(1/12)-1`, not the annual figure over twelve, which would overstate "
            "the month and compound past the rate it started from."
        )
        if st.form_submit_button("Save the return", disabled=READ_ONLY):
            with ui.session() as session, session.begin():
                outcome = reference.set_setting(
                    session, repo.INVESTMENT_RETURN_KEY, str(annual)
                )
            show_outcome(outcome)

    # ---- the derived overview ------------------------------------------------------
    with st.expander("The resulting monthly overview"):
        st.caption(
            "Derived from the plan above, not entered. Holding a headline figure separately "
            "from the per-account amounts that make it up would mean the two could be "
            "changed apart and quietly disagree, so there is only one of them."
        )
        st.dataframe(
            ui.money_table(
                data["savings_targets"].assign(
                    month=data["savings_targets"]["period"].map(repo.period_label)
                )[["month", "savings", "investments"]],
                ["savings", "investments"],
                labels={"month": "Month", "savings": "Savings target",
                        "investments": "Investments target"},
            ),
            width="stretch",
            hide_index=True,
        )

    st.divider()
    st.subheader("Earmarked savings")
    st.caption(
        "Pots that are nominally saved but already spoken for. They are excluded from the "
        "'available' column so the figure means money that is genuinely spare. Flagging the "
        "accounts means the column follows when a pot is added or stops being earmarked."
    )

    excluded_frame = data["accounts"][data["accounts"]["is_savings"].astype(bool)].copy()
    excluded_frame["excluded"] = (
        excluded_frame["exclude_from_savings"].fillna(False).astype(bool)
    )
    edited_excluded = st.data_editor(
        repo.sort_human(excluded_frame[["id", "name", "excluded"]], by="name"),
        width="stretch",
        hide_index=True,
        disabled=["id", "name"] if not READ_ONLY else True,
        column_order=["name", "excluded"],
        column_config={
            "name": "Savings account",
            "excluded": st.column_config.CheckboxColumn("Earmarked"),
        },
        key="excluded_editor",
    )
    if st.button("Save earmarking", disabled=READ_ONLY, key="save_excluded"):
        with ui.session() as session, session.begin():
            for _, row in edited_excluded.iterrows():
                outcome = reference.update_account(
                    session, int(row["id"]), exclude_from_savings=bool(row["excluded"])
                )
        show_outcome(outcome)

    st.divider()
    st.subheader("Target seed amounts")
    st.caption(
        "What each pot had already been credited towards its target before this record "
        "begins. The cumulative target counts up from here rather than from zero — it is "
        "measured against a balance, and these pots had years of contributions in them "
        "before any of this was recorded. Left at nothing, every month reads as tens of "
        "thousands ahead of target, because a total starting at zero is being compared "
        "with a balance that never did."
    )

    seed_frame = data["accounts"][
        data["accounts"]["is_savings"].astype(bool)
        | data["accounts"]["is_investment"].astype(bool)
    ].copy()
    seed_frame["kind"] = seed_frame["is_investment"].astype(bool).map(
        {True: "Investments", False: "Savings"}
    )
    seed_frame["seed"] = ui.to_float(seed_frame, ["savings_seed"])["savings_seed"].fillna(0.0)
    edited_seeds = st.data_editor(
        repo.sort_human(seed_frame[["id", "name", "kind", "seed"]], by="name"),
        width="stretch",
        hide_index=True,
        disabled=["id", "name", "kind"] if not READ_ONLY else True,
        column_order=["name", "kind", "seed"],
        column_config={
            "name": "Account",
            "kind": "Counts towards",
            # step, not format, is what constrains what can be typed: at 100 the
            # column would only take whole hundreds however it was displayed.
            "seed": st.column_config.NumberColumn(
                "Seed", format="%.2f", min_value=0.0, step=0.01
            ),
        },
        key="seed_editor",
    )
    seed_totals = edited_seeds.groupby("kind")["seed"].sum().to_dict()
    st.caption(
        f"Savings seed £{seed_totals.get('Savings', 0):,.2f} · "
        f"Investments seed £{seed_totals.get('Investments', 0):,.2f}"
    )
    if st.button("Save seed amounts", disabled=READ_ONLY, key="save_seeds"):
        with ui.session() as session, session.begin():
            for _, row in edited_seeds.iterrows():
                outcome = reference.update_account(
                    session, int(row["id"]),
                    savings_seed=Decimal(str(row["seed"])) if row["seed"] else None,
                )
        show_outcome(outcome)

# ----------------------------------------------------------------------------- general

with tab_general:
    st.caption("Settings that apply everywhere rather than to one page.")
    settings = data["settings"]

    with st.form("general"):
        row = st.columns(4)
        tax_year = row[0].number_input(
            "Tax year", min_value=2000, max_value=2100,
            value=int(settings.get("tax_year", dt.date.today().year)),
            help="The April in which the financial year starts",
        )
        user = row[1].text_input("User", value=settings.get("user", ""))
        month_start = row[2].number_input(
            "Month start day", min_value=1, max_value=28,
            value=int(settings.get("month_start_day", 1)),
        )
        # Stored as the workbook's fraction (1 = 100%) so any formula carried over still
        # matches; shown as a percentage because that is how it reads, and to two decimal
        # places because a retention of 87.5% is as plausible as one of 100%.
        # The unit lives in the label: st.number_input rejects '%%' in a format string.
        excess_pct = row[3].number_input(
            "Excess retention (%)", min_value=0.0, max_value=100.0, step=0.25,
            format="%.2f",
            value=round(float(settings.get("excess_retention", 1)) * 100, 2),
            help="Share of a month's excess carried forward. Stored as a fraction, so "
                 "100% is saved as 1.",
        )

        # Month dropdowns run from the first month anything is recorded against to the
        # current one. This is how far past it they also offer, for the figures that are set
        # before the month arrives -- next month's savings target, a projection.
        look_forward = st.number_input(
            "Look forward (months)", min_value=0, max_value=36, step=1, format="%d",
            value=int(settings.get("look_forward_months", 12)),
            help="How many months beyond the current one the month lists and the Trends "
                 "projection offer.",
        )

        if st.form_submit_button("Save", type="primary", disabled=READ_ONLY):
            with ui.session() as session, session.begin():
                for key, value in (
                    ("tax_year", tax_year), ("user", user),
                    ("month_start_day", month_start),
                    ("excess_retention", excess_pct / 100),
                    ("look_forward_months", int(look_forward)),
                ):
                    outcome = reference.set_setting(session, key, value)
            show_outcome(outcome)

    st.divider()

    # ---- credit card billing days ---------------------------------------------------
    st.subheader("Credit card billing")
    st.caption(
        "The day the statement is issued and the day the direct debit is taken. They "
        "drive the 'outstanding' figure on the Month page, which is the spending not yet on "
        "a statement."
    )

    card_accounts = data["accounts"][data["accounts"]["type"] == "credit_card"].copy()
    if card_accounts.empty:
        st.info("No credit card accounts.")
    else:
        billing = repo.sort_human(
            card_accounts[["id", "name", "statement_day", "payment_day"]], by="name"
        ).copy()
        for column in ("statement_day", "payment_day"):
            billing[column] = billing[column].astype("Int64")

        edited_billing = st.data_editor(
            billing,
            width="stretch",
            hide_index=True,
            disabled=["id", "name"] if not READ_ONLY else True,
            column_order=["name", "statement_day", "payment_day"],
            column_config={
                "name": "Card",
                "statement_day": st.column_config.NumberColumn(
                    "Statement day", min_value=1, max_value=31, step=1, format="%d"
                ),
                "payment_day": st.column_config.NumberColumn(
                    "Payment day", min_value=1, max_value=31, step=1, format="%d"
                ),
            },
            key="billing_editor",
        )
        if st.button("Save billing days", disabled=READ_ONLY, key="save_billing"):
            with ui.session() as session, session.begin():
                for _, row in edited_billing.iterrows():
                    outcome = reference.update_account(
                        session, int(row["id"]),
                        statement_day=(
                            int(row["statement_day"])
                            if pd.notna(row["statement_day"]) else None
                        ),
                        payment_day=(
                            int(row["payment_day"])
                            if pd.notna(row["payment_day"]) else None
                        ),
                    )
            show_outcome(outcome)

    st.divider()

    # ---- per-account monthly targets ------------------------------------------------
    st.subheader("Account targets")
    st.caption(
        "How much an account should hold in a month, shown against its balance on the "
        "Summary page. A target carries forward until another replaces it, so a month you "
        "have not visited uses the most recent set rather than nothing."
    )

    target_period = ui.month_select(
        "Month", data["all_periods"], key="account_target_period",
    )
    stored_targets = data["account_targets"]
    # Seeded with whatever applies to the month rather than with zeros. Typing over an
    # inherited figure is the common edit; re-keying four unchanged ones to correct a fifth
    # was not, and a grid of zeros invited saving them by accident.
    here, inherited_from = repo.targets_in_force(stored_targets, target_period)
    by_account_id = dict(zip(here["account_id"], here["amount"])) if not here.empty else {}
    carried = inherited_from is not None and inherited_from != target_period

    bank_accounts = data["accounts"][data["accounts"]["type"] == "bank"]
    target_frame = repo.sort_human(
        pd.DataFrame(
            [
                {
                    "id": int(row["id"]),
                    "account": row["name"],
                    "target": float(by_account_id.get(int(row["id"]), 0) or 0),
                }
                for _, row in bank_accounts.iterrows()
            ]
        ),
        by="account",
    )

    if carried:
        st.info(
            f"{repo.period_label(target_period)} has no targets of its own, so these are "
            f"carried forward from {repo.period_label(inherited_from)} — which is what the "
            "Summary page shows for it. Saving writes them against "
            f"{repo.period_label(target_period)}, which only matters if you change one."
        )

    edited_account_targets = st.data_editor(
        target_frame,
        width="stretch",
        hide_index=True,
        disabled=["id", "account"] if not READ_ONLY else True,
        column_order=["account", "target"],
        column_config={"account": "Account", "target": ui.editable_money("Target")},
        key=f"account_target_editor_{target_period}",
        height=420,
    )

    if st.button(
        "Save account targets", disabled=READ_ONLY, key="save_account_targets"
    ):
        with ui.session() as session, session.begin():
            for _, row in edited_account_targets.iterrows():
                amount = Decimal(str(row["target"] or 0))
                # Zero means 'no target' rather than 'a target of nothing', so the row is
                # dropped instead of stored -- otherwise every account would appear on the
                # Summary table whether or not it was being tracked.
                reference.set_account_target(
                    session, target_period, int(row["id"]),
                    amount if amount else None,
                )
            outcome = reference.Outcome(
                True, f"Targets for {repo.period_label(target_period)} saved."
            )
        show_outcome(outcome)

    st.divider()

    # ---- the payments behind each target --------------------------------------------
    #
    # Edited as a grid rather than a form: this is a list people scan and adjust a figure in,
    # and a form would mean retyping a row to change one number. The id column travels with
    # each row so a deletion or a reorder still maps to the right record -- st.data_editor
    # keys its edits by *position*, which is only safe if position is not what identifies the
    # row to us.
    st.subheader("Account commitments")
    st.caption(
        "The standing payments each account has to cover, and the day of the month each "
        "one goes. These are shown on the Summary page under the account targets, with a "
        "running total so a balance can be read against the day it is needed rather than "
        "the month. A day of 31 lands on the last day of a shorter month."
    )

    with ui.session() as session:
        commitments = repo.load_account_commitments(session)

    # ---- when each account's cycle starts --------------------------------------------
    st.markdown("**Cycle start day**")
    st.caption(
        "The day each account is funded. Commitments are ordered and counted down from "
        "it, so an account funded on the 19th covers the 19th to the 18th rather than a "
        "calendar month — a payment on the 4th belongs to the cycle that began the month "
        "before. Blank means the 1st."
    )

    cycle_frame = repo.sort_human(
        pd.DataFrame(
            [
                {
                    "id": int(row["id"]),
                    "account": row["name"],
                    "start": (
                        int(row["commitment_start_day"])
                        if pd.notna(row.get("commitment_start_day"))
                        else repo.DEFAULT_COMMITMENT_START_DAY
                    ),
                }
                for _, row in data["accounts"][
                    data["accounts"]["type"] == "bank"
                ].iterrows()
            ]
        ),
        by="account",
    )

    edited_cycles = st.data_editor(
        cycle_frame,
        width="stretch",
        hide_index=True,
        disabled=["id", "account"] if not READ_ONLY else True,
        column_order=["account", "start"],
        column_config={
            "account": "Account",
            "start": st.column_config.NumberColumn(
                "Starts on the", min_value=1, max_value=31, step=1, format="%d",
                help="Day of the month the account is funded.",
            ),
        },
        key="commitment_cycle_editor",
    )

    if st.button("Save cycle days", disabled=READ_ONLY, key="save_cycle_days"):
        # Checked before anything is written: a bad row part way down would otherwise
        # commit the accounts above it and report a failure for the lot.
        wanted = {
            int(row["id"]): (
                int(row["start"]) if pd.notna(row["start"])
                else repo.DEFAULT_COMMITMENT_START_DAY
            )
            for _, row in edited_cycles.iterrows()
        }
        outside = [
            name for name, day in (
                (edited_cycles.set_index("id").loc[i, "account"], d)
                for i, d in wanted.items()
            )
            if not 1 <= day <= 31
        ]
        if outside:
            outcome = reference.Outcome(
                False, "Nothing saved — a day between 1 and 31 is needed for: "
                + ", ".join(outside)
            )
        else:
            with ui.session() as session, session.begin():
                for account_id, day in wanted.items():
                    reference.update_account(
                        session, account_id, commitment_start_day=day
                    )
            outcome = reference.Outcome(True, "Cycle start days saved.")
        show_outcome(outcome)

    commitment_accounts = ui.alphabetical(data["accounts"]["name"])
    account_ids = dict(zip(data["accounts"]["name"], data["accounts"]["id"]))

    commitment_frame = pd.DataFrame(
        [
            {
                "id": int(row["id"]),
                "account": row["account"],
                "name": row["name"],
                "amount": float(row["amount"]),
                "day": int(row["day"]),
            }
            for _, row in commitments.iterrows()
        ],
        columns=["id", "account", "name", "amount", "day"],
    )

    edited_commitments = st.data_editor(
        commitment_frame,
        width="stretch",
        hide_index=True,
        num_rows="fixed" if READ_ONLY else "dynamic",
        disabled=["id"] if not READ_ONLY else True,
        column_order=["account", "name", "amount", "day"],
        column_config={
            "account": st.column_config.SelectboxColumn(
                "Account", options=commitment_accounts, required=True
            ),
            "name": st.column_config.TextColumn("Item", required=True),
            "amount": ui.editable_money("Amount"),
            "day": st.column_config.NumberColumn(
                "Day", min_value=1, max_value=31, step=1, format="%d",
                help="Day of the month. 31 falls back to the last day of a shorter month.",
            ),
        },
        key="account_commitment_editor",
        height=420,
    )

    if st.button(
        "Save commitments", disabled=READ_ONLY, key="save_account_commitments"
    ):
        # The grid speaks in account *names*; everything below the page speaks in ids. That
        # translation is all this does -- the checking and the add/amend/remove reconcile
        # belong together in one place, and that place is reference.
        rows = []
        unknown = []
        for _, row in edited_commitments.iterrows():
            account = row.get("account")
            if account is None or pd.isna(account) or account not in account_ids:
                unknown.append(str(row.get("name") or "a row"))
                continue
            day = row.get("day")
            rows.append(
                {
                    "id": int(row["id"]) if pd.notna(row.get("id")) else None,
                    "account_id": int(account_ids[account]),
                    "name": row.get("name"),
                    "amount": Decimal(str(row.get("amount") or 0)),
                    "day": int(day) if pd.notna(day) else None,
                }
            )

        if unknown:
            outcome = reference.Outcome(
                False, "Nothing saved — pick an account for: " + ", ".join(unknown)
            )
        else:
            with ui.session() as session, session.begin():
                outcome = reference.replace_account_commitments(session, rows)
        show_outcome(outcome)

    if not commitments.empty:
        total = commitments["amount"].sum()
        st.caption(
            f"{len(commitments)} commitment(s) across "
            f"{commitments['account'].nunique()} account(s), {ui.money(total)} a month."
        )

    st.divider()

    # ---- transfer rules for the bank import -----------------------------------------
    #
    # Only ever a fallback. When both banks' files are imported together the two halves of a
    # movement are matched on amount and date, which needs nothing configured here and cannot
    # be confused by wording. These are for the other case: an account not being imported, or
    # a movement whose other half falls outside the window.
    st.subheader("Transfer rules")
    st.caption(
        "How **Import → Bank files** recognises a movement between two of your own accounts. "
        "A bank describes only its own side, so 'HSBC CARD PYMT DD' says money left HSBC and "
        "nothing about where it went. Each rule names the account on the other side. "
        "Matching is a case-insensitive **substring** of the description, so keep patterns "
        "distinctive — and note that a rule cannot tell two cards apart if the bank words "
        "both payments identically, which is why importing both files together is better. "
        "Anything with no rule and no matching movement elsewhere is recorded as the plain "
        "debit or credit the bank called it."
    )

    with ui.session() as session:
        import_rules = repo.load_import_rules(session)

    if import_rules.empty:
        st.info(
            "No rules yet. Transfers between accounts you import together are still matched "
            "on amount and date — these are only needed for the ones you do not."
        )
    else:
        st.dataframe(
            import_rules[["pattern", "account", "note"]].rename(
                columns={"pattern": "If the description contains",
                         "account": "Other account", "note": "Note"}
            ),
            width="stretch",
            hide_index=True,
        )

    with st.form("import_rule"):
        rule_row = st.columns([2, 2, 2])
        rule_pattern = rule_row[0].text_input(
            "If the description contains", placeholder="e.g. HSBC CARD PYMT",
            help="Matched anywhere in the description, ignoring case.",
        )
        rule_account = rule_row[1].selectbox(
            "Other account", options=ui.alphabetical(data["accounts"]["name"]),
            key="import_rule_account",
            help="One of your own accounts. A movement whose far side belongs to somebody "
                 "else needs no rule — it is recorded as a plain debit or credit.",
        )
        rule_note = rule_row[2].text_input("Note", placeholder="optional")
        if st.form_submit_button("Save rule", type="primary", disabled=READ_ONLY):
            lookup = dict(zip(data["accounts"]["name"], data["accounts"]["id"]))
            with ui.session() as session, session.begin():
                outcome = reference.set_import_rule(
                    session, rule_pattern, int(lookup[rule_account]), rule_note or None
                )
            show_outcome(outcome)

    if not import_rules.empty:
        by_id = import_rules.set_index("id")
        drop_rule = st.selectbox(
            "Remove a rule",
            options=list(import_rules["id"]),
            format_func=lambda i: (
                f"{by_id.loc[i, 'pattern']} → {by_id.loc[i, 'account']}"
            ),
            key="remove_import_rule",
        )
        if st.button("Remove rule", disabled=READ_ONLY, key="do_remove_import_rule"):
            with ui.session() as session, session.begin():
                outcome = reference.remove_import_rule(session, int(drop_rule))
            show_outcome(outcome)

st.divider()
st.caption(
    "Adding or closing anything here never rewrites a month. An account is identified by "
    "name rather than by a position, so months already recorded are left as they are."
)
