"""Cards -- replaces the Balance Transfer Cards tab.

The workbook stored 400 rows of amortisation formulas. Here the schedule is generated from
each card's parameters, so changing a term or a minimum-payment rate is one edit.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pandas as pd
import plotly.express as px
import streamlit as st

from budget import cards as cards_module
from budget import repo, ui

data = ui.page_header("Cards", "Balance-transfer cards and how they pay off.")

cards = data["cards"]

if cards.empty:
    st.info("No cards yet — add one under **Settings → Cards**.")
    st.stop()

cards = repo.sort_human(cards, by="name")
rates = data.get("card_rates")

# Built in repo so this page and anything else reading a schedule agree: one that applied
# the rate changes and one that did not would both look plausible and disagree by months.
schedules = repo.card_schedules(cards, rates)

# ------------------------------------------------------------------------- headline

# As of today, not the sum of opening balances: the cards start in different months, so
# adding their openings would total figures from different points in the year.
today = dt.date.today()
outstanding = sum(
    (cards_module.balance_on(rows, today) for rows in schedules.values()), Decimal("0")
)
remaining = sum(
    (
        sum((r.payment for r in rows if r.date > today), Decimal("0"))
        for rows in schedules.values()
    ),
    Decimal("0"),
)
final = max(
    (cards_module.payoff_date(rows) for rows in schedules.values() if rows), default=None
)

cols = st.columns(3)
ui.metric(cols[0], "Outstanding today", ui.money(outstanding))
ui.metric(cols[1], "Left to repay", ui.money(remaining))
# A payoff date is a plan, not a balance -- nothing about it is worth hiding.
ui.metric(cols[2], "Clear by", final.strftime("%b %Y") if final else "—", sensitive=False)

st.divider()

# --------------------------------------------------------------------------- summary

def next_payment(rows) -> Decimal:
    """The next instalment falling due, not the first one ever made.

    The two differ once a card is part-way through its term, and by a long way in the final
    month -- the closing instalment settles the whole remaining balance.
    """
    upcoming = [r for r in rows if r.date > today]
    return upcoming[0].payment if upcoming else Decimal("0")


summary = cards.copy()
summary["next_payment"] = summary["name"].map(lambda n: next_payment(schedules[n]))
summary["clears"] = summary["name"].map(
    lambda n: cards_module.payoff_date(schedules[n])
)
summary["balance_today"] = summary["name"].map(
    lambda n: cards_module.balance_on(schedules[n], today)
)
# The rate in force *today*, not the one the card opened on. Where a card has had a change
# those differ, and the opening rate would describe a payment nobody is making any more.
summary["min_pct"] = summary.apply(
    lambda row: round(
        float(
            cards_module.rate_on(
                row["min_payment_pct"],
                repo.card_rate_changes(rates, int(row["id"])),
                today,
            )
        ),
        2,
    ),
    axis=1,
)

st.dataframe(
    ui.money_table(
        summary[["name", "opening_date", "opening_balance", "balance_today", "next_payment",
                 "min_pct", "term_months", "payment_day", "credit_limit", "clears"]],
        ["opening_balance", "balance_today", "next_payment", "credit_limit"],
        labels={
            "name": "Card", "opening_date": "Started",
            "opening_balance": "Borrowed", "balance_today": "Today",
            "next_payment": "Next payment", "min_pct": "Minimum %",
            "term_months": "Term (months)", "payment_day": "Payment day",
            "credit_limit": "Credit limit", "clears": "Clears",
        },
        formats={"min_pct": "{:,.2f}"},
    ),
    width="stretch",
    hide_index=True,
)

st.caption(
    "The term runs from each card's own opening date, so a 13-month transfer taken out in "
    "June clears the following July. **Minimum %** is the rate in force today, which is not "
    "the rate a card opened on once its issuer has given notice of a change. The final "
    "instalment settles whatever is left: the promotional term ends and the balance falls "
    "due. Parameters are under **Settings → Cards**."
)

# ------------------------------------------------------------------- rate changes due

upcoming = []
for _, row in cards.iterrows():
    changes = repo.card_rate_changes(rates, int(row["id"]))
    for change in changes:
        # The rate this step comes down *from*, which is the one in force the month before
        # it. Today's rate would be the same figure on every row of a card -- and wrong on
        # any change but the next one, since a later step starts from its predecessor.
        year, month = (int(p) for p in repo.month_add(change.from_period, -1).split("-"))
        before = cards_module.rate_on(
            row["min_payment_pct"], changes, dt.date(year, month, 1)
        )
        upcoming.append(
            {
                "card": row["name"],
                "from": repo.period_label(change.from_period),
                "pct": round(float(change.min_payment_pct), 2),
                "period": change.from_period,
                "future": change.from_period > repo.period_of(today),
                "was": round(float(before), 2),
            }
        )

if upcoming:
    changes = pd.DataFrame(upcoming).sort_values(["period", "card"])
    ahead = changes[changes["future"]]
    st.markdown("##### Minimum payment changes")
    st.dataframe(
        ui.money_table(
            changes[["card", "from", "was", "pct"]],
            [],
            labels={
                "card": "Card", "from": "From", "was": "Rate until then",
                "pct": "Rate from then",
            },
            formats={"was": "{:,.2f}", "pct": "{:,.2f}"},
        ),
        width="stretch",
        hide_index=True,
    )
    st.caption(
        f"{len(ahead)} still ahead of today. A change applies from the month shown and "
        "holds until the next one, so the instalments before it are left exactly as they "
        "were — the schedule below shows the rate each payment was worked out at. Set "
        "these under **Settings → Cards → Minimum payment changes**."
        if len(ahead)
        else "All of these have already taken effect. The schedule below shows the rate "
             "each payment was worked out at."
    )
    st.divider()

st.divider()

# ------------------------------------------------------------------------ projection

st.subheader("Balances over time")

frames = []
for name, rows in schedules.items():
    for row in rows:
        frames.append(
            {"card": name, "date": row.date, "balance": float(row.closing),
             "payment": float(row.payment)}
        )
projection = pd.DataFrame(frames)

if not projection.empty:
    # These charts are about what is still to pay, so they start here rather than at the
    # oldest card's opening date -- a schedule that begins eighteen months back spends most
    # of its width on balances already cleared. The months before it are still reachable,
    # since a card taken out last year is the one whose history you want to check.
    projection["period"] = projection["date"].map(repo.period_of)
    months = sorted(projection["period"].unique())
    this_month = repo.period_of(today)
    from_month = ui.month_select(
        "From", months,
        default=this_month if this_month in months else None,
        key="cards_from_month",
        help="Defaults to the current month. Pick an earlier one to see what has already "
             "been repaid.",
    )
    projection = projection[projection["period"] >= from_month]

    fig = px.line(
        projection, x="date", y="balance", color="card",
        labels={"balance": "Balance (£)", "date": "", "card": ""},
    )
    fig.update_layout(hovermode="x unified", margin=dict(t=10))
    st.plotly_chart(ui.money_axis(fig), width="stretch")

    fig = px.bar(
        projection, x="date", y="payment", color="card",
        labels={"payment": "Total payment (£)", "date": "", "card": ""},
    )
    fig.update_layout(margin=dict(t=10), barmode="stack", hovermode="x unified")
    st.plotly_chart(ui.money_axis(fig), width="stretch")
    st.caption(
        "Segmented by card, so a spike can be read back to the card causing it — the end of "
        "a promotional term, where the remaining balance is settled in one payment."
    )

st.divider()

# -------------------------------------------------------------------------- schedule

st.subheader("Schedule")

chosen = st.selectbox("Card", ui.alphabetical(cards["name"]))
rows = schedules[chosen]

detail = pd.DataFrame(
    [
        {"month": r.month, "date": r.date, "opening": r.opening,
         "payment": r.payment, "min_pct": round(float(r.min_payment_pct), 2),
         "closing": r.closing}
        for r in rows
    ]
)
st.dataframe(
    ui.money_table(
        detail, ["opening", "payment", "closing"],
        labels={"month": "#", "date": "Date", "opening": "Opening",
                "payment": "Payment", "min_pct": "Minimum %", "closing": "Closing"},
        formats={"min_pct": "{:,.2f}"},
    ),
    width="stretch",
    hide_index=True,
    height=420,
)

stepped = cards_module.rate_changes_in(rows)
if stepped:
    st.caption(
        "Rate changes on this card: "
        + ", ".join(
            f"**{row.date:%b %Y}** to {float(row.min_payment_pct):,.2f}%"
            for row in stepped
        )
        + ". The final instalment settles the balance whatever the rate, so a change in "
        "the last month moves the payments before it rather than the last one."
    )
