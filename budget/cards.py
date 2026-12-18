"""Balance-transfer card amortisation.

A port of the Balance Transfer Cards schedule, which was 400 rows of stored formulas:

    C5 = C4 - D4                                    balance carries down
    D5 = IF(A5 = term, C5, ROUND(C5 * min_pct, 2))  minimum, or the lot in the final month

Generated from the card's parameters here, so changing a term or a rate is one edit rather
than a re-fill.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

PENCE = Decimal("0.01")


@dataclass(frozen=True)
class Instalment:
    month: int
    date: dt.date
    opening: Decimal
    payment: Decimal
    closing: Decimal
    # The rate this instalment was worked out at, as a percentage. Carried on the row
    # rather than left to be looked up again, so a schedule can show where a change landed
    # -- a payment dropping by half with nothing on the row to explain it reads as a bug.
    min_payment_pct: Decimal = Decimal("0")


@dataclass(frozen=True)
class RateChange:
    """A new minimum-payment rate, from `from_period` ('YYYY-MM') until the next one."""

    from_period: str
    min_payment_pct: Decimal


def _period(date: dt.date) -> str:
    """'YYYY-MM'. Spelled out here rather than imported from repo, which would make this
    module depend on the query layer for four characters of formatting."""
    return f"{date.year:04d}-{date.month:02d}"


def rate_on(
    opening_pct: Decimal, changes: "list[RateChange] | tuple[()]", date: dt.date
) -> Decimal:
    """The minimum-payment rate in force on a date, as a percentage.

    The latest change at or before the date wins, and the card's opening rate applies until
    the first one. Months are compared as 'YYYY-MM' strings, which are zero-padded and fixed
    width, so a plain comparison orders them correctly across a year end.
    """
    period = _period(date)
    applicable = [c for c in changes if c.from_period <= period]
    if not applicable:
        return Decimal(opening_pct)
    return Decimal(max(applicable, key=lambda c: c.from_period).min_payment_pct)


def _month_end(start: dt.date, offset: int) -> dt.date:
    import calendar

    month = start.month - 1 + offset
    year = start.year + month // 12
    month = month % 12 + 1
    return dt.date(year, month, calendar.monthrange(year, month)[1])


def schedule(
    opening_balance: Decimal,
    opening_date: dt.date,
    term_months: int,
    min_payment_pct: Decimal,
    rate_changes: "list[RateChange] | tuple[()]" = (),
) -> list[Instalment]:
    """Month-by-month balance and payment until the card clears.

    The final instalment settles whatever is left, which is what the `IF(A5 = term, C5, …)`
    branch does -- the promotional period ends and the balance is due.

    `min_payment_pct` is a percentage, not a fraction: 2.5, not 0.025. Everything that
    names this value now speaks that unit, so no caller can convert it twice or forget to
    convert it at all -- which is how 2.5% came to be stored, and charged, as 3%.

    `min_payment_pct` is the rate the card *opens* on; `rate_changes` steps it from a month
    onwards, for a card whose issuer has given notice. The rate is read per row rather than
    once up front, so a change part way through a term applies from its month and leaves
    everything before it alone -- recomputing the whole schedule at the new rate would
    rewrite payments that have already been made.

    Passing no changes gives exactly the schedule this produced before they existed.
    """
    rows: list[Instalment] = []
    balance = Decimal(opening_balance)

    for month in range(term_months + 1):
        if balance <= 0:
            break
        # The first row carries the opening date itself; from then on, month ends. The
        # workbook does the same -- a payment made during a month shows up in the
        # *following* row's balance, so C5 is the balance after D4 was paid.
        date = opening_date if month == 0 else _month_end(opening_date, month)
        pct = rate_on(min_payment_pct, rate_changes, date)

        if month == term_months:
            payment = balance
        else:
            payment = (balance * (pct / 100)).quantize(PENCE, rounding=ROUND_HALF_UP)
            payment = min(payment, balance)

        closing = balance - payment
        rows.append(
            Instalment(
                month=month,
                date=date,
                opening=balance,
                payment=payment,
                closing=closing,
                min_payment_pct=pct,
            )
        )
        balance = closing

    return rows


def rate_changes_in(rows: list[Instalment]) -> list[Instalment]:
    """The instalments where the rate differs from the one before.

    What a reader wants pointed out: the row the notice takes effect on. The first row is
    never one of these -- it is the rate the card started at, not a change.
    """
    return [
        row for previous, row in zip(rows, rows[1:])
        if row.min_payment_pct != previous.min_payment_pct
    ]


def balance_on(rows: list[Instalment], on: dt.date) -> Decimal:
    """Outstanding balance at a date -- the balance *before* that date's payment.

    Matches the workbook's balance column, where each row shows what is owed at that point
    and the payment beside it is then deducted to give the next row.

    Cards start at different times -- Halifax and MBNA 2 open in June while Barclaycard runs
    from April -- so summing opening balances would total figures from different months.
    """
    if not rows:
        return Decimal("0")
    if on < rows[0].date:
        return rows[0].opening
    if on > rows[-1].date:
        return Decimal("0")  # the final instalment has settled it
    latest = [r for r in rows if r.date <= on]
    return latest[-1].opening


def total_payable(rows: list[Instalment]) -> Decimal:
    return sum((r.payment for r in rows), Decimal("0"))


def payoff_date(rows: list[Instalment]) -> dt.date | None:
    return rows[-1].date if rows else None
