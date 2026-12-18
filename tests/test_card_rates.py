"""A card's minimum-payment rate changing from a future month.

An issuer gives notice that the rate is changing — "reducing from February 2027" — and the
schedule has to step at that month without touching anything before it. The properties worth
pinning are the ones a wrong answer would still look plausible under: a step landing a month
early or late, an earlier instalment quietly recomputed at the new rate, or a saved grid that
silently dropped a row.
"""

import datetime as dt
from decimal import Decimal

import pytest

from budget import cards, reference, repo
from budget.models import Card, CardRate

APRIL = dt.date(2026, 4, 1)


def a_card(session, name="Halifax 2026", pct="2.5", term=12, balance="1000",
           opening=APRIL):
    card = Card(
        name=name, opening_balance=Decimal(balance), opening_date=opening,
        term_months=term, min_payment_pct=Decimal(pct), payment_day=1,
    )
    session.add(card)
    session.flush()
    return card


class TestTheRateInForce:
    def test_the_opening_rate_applies_until_the_first_change(self):
        changes = [cards.RateChange("2027-02", Decimal("1"))]
        assert cards.rate_on(Decimal("2.5"), changes, dt.date(2027, 1, 31)) == Decimal("2.5")

    def test_a_change_applies_from_its_own_month(self):
        changes = [cards.RateChange("2027-02", Decimal("1"))]
        assert cards.rate_on(Decimal("2.5"), changes, dt.date(2027, 2, 1)) == Decimal("1")
        assert cards.rate_on(Decimal("2.5"), changes, dt.date(2027, 2, 28)) == Decimal("1")

    def test_the_latest_change_at_or_before_the_date_wins(self):
        changes = [
            cards.RateChange("2027-02", Decimal("1")),
            cards.RateChange("2027-08", Decimal("0.5")),
        ]
        assert cards.rate_on(Decimal("2.5"), changes, dt.date(2027, 7, 1)) == Decimal("1")
        assert cards.rate_on(Decimal("2.5"), changes, dt.date(2027, 9, 1)) == Decimal("0.5")

    def test_order_does_not_matter(self):
        """The rows arrive from a grid, in whatever order the grid had them."""
        jumbled = [
            cards.RateChange("2027-08", Decimal("0.5")),
            cards.RateChange("2027-02", Decimal("1")),
        ]
        assert cards.rate_on(Decimal("2.5"), jumbled, dt.date(2027, 9, 1)) == Decimal("0.5")

    def test_months_compare_correctly_across_a_year_end(self):
        """'YYYY-MM' is zero-padded and fixed width, so a string comparison is enough --
        but December to January is where a looser format would fail."""
        changes = [cards.RateChange("2027-01", Decimal("1"))]
        assert cards.rate_on(Decimal("2.5"), changes, dt.date(2026, 12, 31)) == Decimal("2.5")
        assert cards.rate_on(Decimal("2.5"), changes, dt.date(2027, 1, 1)) == Decimal("1")

    def test_no_changes_is_the_opening_rate(self):
        assert cards.rate_on(Decimal("2.5"), [], dt.date(2030, 1, 1)) == Decimal("2.5")


class TestTheSchedule:
    def test_no_changes_gives_exactly_what_it_always_did(self):
        plain = cards.schedule(Decimal("1000"), APRIL, 12, Decimal("2.5"))
        with_empty = cards.schedule(Decimal("1000"), APRIL, 12, Decimal("2.5"), [])
        assert [(r.date, r.payment, r.closing) for r in plain] == [
            (r.date, r.payment, r.closing) for r in with_empty
        ]

    def test_the_step_lands_on_the_month_it_was_given(self):
        rows = cards.schedule(
            Decimal("1000"), dt.date(2026, 6, 1), 12, Decimal("2.5"),
            [cards.RateChange("2027-02", Decimal("1"))],
        )
        by_period = {repo.period_of(r.date): r for r in rows}
        assert by_period["2027-01"].min_payment_pct == Decimal("2.5")
        assert by_period["2027-02"].min_payment_pct == Decimal("1")

    def test_instalments_before_the_change_are_untouched(self):
        """Recomputing the whole schedule at the new rate would rewrite payments that have
        already been made."""
        before = cards.schedule(Decimal("1000"), dt.date(2026, 6, 1), 12, Decimal("2.5"))
        after = cards.schedule(
            Decimal("1000"), dt.date(2026, 6, 1), 12, Decimal("2.5"),
            [cards.RateChange("2027-02", Decimal("1"))],
        )
        early = [r for r in after if repo.period_of(r.date) < "2027-02"]
        assert [(r.date, r.payment) for r in early] == [
            (r.date, r.payment) for r in before[: len(early)]
        ]

    def test_a_lower_rate_leaves_more_for_the_final_instalment(self):
        full = cards.schedule(Decimal("1000"), dt.date(2026, 6, 1), 12, Decimal("2.5"))
        reduced = cards.schedule(
            Decimal("1000"), dt.date(2026, 6, 1), 12, Decimal("2.5"),
            [cards.RateChange("2027-02", Decimal("1"))],
        )
        assert reduced[-1].payment > full[-1].payment
        # Still an interest-free transfer: the payments total the balance either way.
        assert cards.total_payable(reduced) == Decimal("1000")

    def test_the_final_instalment_settles_whatever_the_rate(self):
        rows = cards.schedule(
            Decimal("1000"), APRIL, 6, Decimal("2.5"),
            [cards.RateChange("2026-08", Decimal("0"))],
        )
        assert rows[-1].payment == rows[-1].opening
        assert rows[-1].closing == Decimal("0")

    def test_a_rate_of_zero_pays_nothing_until_the_term_ends(self):
        rows = cards.schedule(
            Decimal("1000"), APRIL, 6, Decimal("2.5"),
            [cards.RateChange("2026-05", Decimal("0"))],
        )
        middle = [r for r in rows[1:-1]]
        assert all(r.payment == Decimal("0") for r in middle)
        assert rows[-1].payment == Decimal("975.00")

    def test_several_changes_all_apply(self):
        rows = cards.schedule(
            Decimal("5000"), APRIL, 24, Decimal("2.5"),
            [
                cards.RateChange("2026-10", Decimal("2")),
                cards.RateChange("2027-04", Decimal("1")),
            ],
        )
        seen = {repo.period_of(r.date): r.min_payment_pct for r in rows}
        assert seen["2026-09"] == Decimal("2.5")
        assert seen["2026-10"] == Decimal("2")
        assert seen["2027-03"] == Decimal("2")
        assert seen["2027-04"] == Decimal("1")

    def test_a_change_before_the_card_opened_applies_from_the_start(self):
        rows = cards.schedule(
            Decimal("1000"), APRIL, 6, Decimal("2.5"),
            [cards.RateChange("2020-01", Decimal("1"))],
        )
        assert rows[0].min_payment_pct == Decimal("1")
        assert rows[0].payment == Decimal("10.00")

    def test_a_change_after_the_term_never_applies(self):
        rows = cards.schedule(
            Decimal("1000"), APRIL, 6, Decimal("2.5"),
            [cards.RateChange("2030-01", Decimal("1"))],
        )
        assert all(r.min_payment_pct == Decimal("2.5") for r in rows)

    def test_the_rate_is_reported_on_every_row(self):
        """Carried on the instalment so a page can explain a payment that halves."""
        rows = cards.schedule(Decimal("1000"), APRIL, 6, Decimal("2.5"))
        assert all(r.min_payment_pct == Decimal("2.5") for r in rows)

    def test_rate_changes_in_names_only_the_rows_that_moved(self):
        rows = cards.schedule(
            Decimal("5000"), APRIL, 24, Decimal("2.5"),
            [
                cards.RateChange("2026-10", Decimal("2")),
                cards.RateChange("2027-04", Decimal("1")),
            ],
        )
        moved = cards.rate_changes_in(rows)
        assert [repo.period_of(r.date) for r in moved] == ["2026-10", "2027-04"]

    def test_the_first_row_is_never_called_a_change(self):
        rows = cards.schedule(Decimal("1000"), APRIL, 6, Decimal("2.5"))
        assert cards.rate_changes_in(rows) == []


class TestStoringThem:
    def test_a_rate_is_added_and_read_back(self, session):
        card = a_card(session)
        assert reference.set_card_rate(
            session, card.id, "2027-02", Decimal("1")
        ).ok

        frame = repo.load_card_rates(session)
        assert len(frame) == 1
        assert frame.iloc[0]["card"] == "Halifax 2026"
        assert frame.iloc[0]["from_period"] == "2027-02"
        assert frame.iloc[0]["min_payment_pct"] == Decimal("1")

    def test_an_unknown_card_is_refused(self, session):
        assert not reference.set_card_rate(session, 999, "2027-02", Decimal("1")).ok

    @pytest.mark.parametrize("bad", ["2027", "Feb 2027", "2027-13", "2027-00", ""])
    def test_a_month_that_is_not_one_is_refused(self, session, bad):
        card = a_card(session)
        outcome = reference.set_card_rate(session, card.id, bad, Decimal("1"))
        assert not outcome.ok
        assert "YYYY-MM" in outcome.message

    def test_a_negative_rate_is_refused(self, session):
        """It would mean a payment that increases the balance."""
        card = a_card(session)
        assert not reference.set_card_rate(
            session, card.id, "2027-02", Decimal("-1")
        ).ok

    def test_more_than_a_hundred_percent_is_refused(self, session):
        card = a_card(session)
        assert not reference.set_card_rate(
            session, card.id, "2027-02", Decimal("101")
        ).ok

    def test_zero_is_allowed(self, session):
        card = a_card(session)
        assert reference.set_card_rate(session, card.id, "2027-02", Decimal("0")).ok

    def test_two_rates_for_one_month_on_one_card_are_refused(self, session):
        card = a_card(session)
        assert reference.set_card_rate(session, card.id, "2027-02", Decimal("1")).ok
        outcome = reference.set_card_rate(session, card.id, "2027-02", Decimal("2"))
        assert not outcome.ok
        assert "already has a rate" in outcome.message

    def test_the_same_month_on_a_different_card_is_fine(self, session):
        one = a_card(session, "Halifax 2026")
        two = a_card(session, "MBNA 2026")
        assert reference.set_card_rate(session, one.id, "2027-02", Decimal("1")).ok
        assert reference.set_card_rate(session, two.id, "2027-02", Decimal("1")).ok
        assert len(repo.load_card_rates(session)) == 2

    def test_amending_keeps_the_same_row(self, session):
        card = a_card(session)
        reference.set_card_rate(session, card.id, "2027-02", Decimal("1"))
        stored = repo.load_card_rates(session).iloc[0]

        assert reference.set_card_rate(
            session, card.id, "2027-03", Decimal("0.5"), rate_id=int(stored["id"])
        ).ok

        frame = repo.load_card_rates(session)
        assert len(frame) == 1
        assert frame.iloc[0]["from_period"] == "2027-03"
        assert int(frame.iloc[0]["id"]) == int(stored["id"])

    def test_one_is_removed(self, session):
        card = a_card(session)
        reference.set_card_rate(session, card.id, "2027-02", Decimal("1"))
        stored = repo.load_card_rates(session).iloc[0]

        assert reference.remove_card_rate(session, int(stored["id"])).ok
        assert repo.load_card_rates(session).empty

    def test_removing_one_that_is_not_there(self, session):
        assert not reference.remove_card_rate(session, 999).ok

    def test_they_are_listed_by_card_then_month(self, session):
        one = a_card(session, "MBNA 2026")
        two = a_card(session, "Halifax 2026")
        for period in ("2027-08", "2027-02"):
            reference.set_card_rate(session, one.id, period, Decimal("1"))
            reference.set_card_rate(session, two.id, period, Decimal("1"))

        frame = repo.load_card_rates(session)
        assert list(zip(frame["card"], frame["from_period"])) == [
            ("Halifax 2026", "2027-02"), ("Halifax 2026", "2027-08"),
            ("MBNA 2026", "2027-02"), ("MBNA 2026", "2027-08"),
        ]

    def test_deleting_a_card_takes_its_rates_with_it(self, session):
        card = a_card(session)
        other = a_card(session, "MBNA 2026")
        reference.set_card_rate(session, card.id, "2027-02", Decimal("1"))
        reference.set_card_rate(session, other.id, "2027-02", Decimal("1"))

        outcome = reference.delete_card(session, card.id)

        assert outcome.ok and "1 rate change" in outcome.message
        remaining = repo.load_card_rates(session)
        assert list(remaining["card"]) == ["MBNA 2026"]
        assert session.query(CardRate).count() == 1


class TestSavingTheWholeGrid:
    def row(self, card_id, period, pct):
        return {
            "id": None, "card_id": card_id, "from_period": period,
            "min_payment_pct": Decimal(pct),
        }

    def test_adding_several_at_once(self, session):
        card = a_card(session)
        outcome = reference.replace_card_rates(
            session,
            [self.row(card.id, "2027-02", "1"), self.row(card.id, "2027-08", "0.5")],
        )
        assert outcome.ok
        assert len(repo.load_card_rates(session)) == 2

    def test_a_row_dropped_from_the_grid_is_removed(self, session):
        card = a_card(session)
        reference.replace_card_rates(
            session,
            [self.row(card.id, "2027-02", "1"), self.row(card.id, "2027-08", "0.5")],
        )
        kept = repo.load_card_rates(session)
        first = kept[kept["from_period"] == "2027-02"].iloc[0]

        outcome = reference.replace_card_rates(
            session,
            [{
                "id": int(first["id"]), "card_id": card.id,
                "from_period": "2027-02", "min_payment_pct": Decimal("1"),
            }],
        )

        assert outcome.ok and "1 removed" in outcome.message
        assert list(repo.load_card_rates(session)["from_period"]) == ["2027-02"]

    def test_an_empty_grid_clears_the_lot(self, session):
        card = a_card(session)
        reference.replace_card_rates(session, [self.row(card.id, "2027-02", "1")])

        assert reference.replace_card_rates(session, []).ok
        assert repo.load_card_rates(session).empty

    def test_a_month_freed_by_a_deletion_can_be_reused_in_the_same_save(self, session):
        """Deletions run first for exactly this: moving a change from one card to another,
        or swapping two rows, would otherwise collide with the record on its way out."""
        one = a_card(session, "Halifax 2026")
        two = a_card(session, "MBNA 2026")
        reference.replace_card_rates(session, [self.row(one.id, "2027-02", "1")])

        outcome = reference.replace_card_rates(
            session, [self.row(two.id, "2027-02", "1")]
        )

        assert outcome.ok
        frame = repo.load_card_rates(session)
        assert list(frame["card"]) == ["MBNA 2026"]

    def test_nothing_is_saved_when_any_row_is_bad(self, session):
        """Half a list applied is worse than none: the grid on screen would disagree with
        what is stored, and nothing would say which rows made it."""
        card = a_card(session)
        reference.replace_card_rates(session, [self.row(card.id, "2027-02", "1")])
        before = repo.load_card_rates(session).to_dict("records")

        outcome = reference.replace_card_rates(
            session,
            [self.row(card.id, "2027-03", "1"), self.row(card.id, "nope", "2")],
        )

        assert not outcome.ok
        assert repo.load_card_rates(session).to_dict("records") == before

    def test_the_same_month_twice_in_one_grid_is_refused(self, session):
        card = a_card(session)
        outcome = reference.replace_card_rates(
            session,
            [self.row(card.id, "2027-02", "1"), self.row(card.id, "2027-02", "2")],
        )
        assert not outcome.ok
        assert "two rates" in outcome.message

    def test_a_negative_rate_in_the_grid_is_refused(self, session):
        card = a_card(session)
        outcome = reference.replace_card_rates(
            session, [self.row(card.id, "2027-02", "-1")]
        )
        assert not outcome.ok and "negative" in outcome.message


class TestFeedingTheSchedule:
    def test_the_changes_reach_the_schedule(self, session):
        card = a_card(session, opening=dt.date(2026, 6, 1), term=12)
        reference.set_card_rate(session, card.id, "2027-02", Decimal("1"))

        frame = repo.load_cards(session)
        rates = repo.load_card_rates(session)
        schedules = repo.card_schedules(frame, rates)

        rows = {repo.period_of(r.date): r for r in schedules["Halifax 2026"]}
        assert rows["2027-01"].min_payment_pct == Decimal("2.5")
        assert rows["2027-02"].min_payment_pct == Decimal("1")

    def test_a_card_with_no_changes_is_unaffected(self, session):
        a_card(session, "Halifax 2026")
        changed = a_card(session, "MBNA 2026", opening=dt.date(2026, 6, 1))
        reference.set_card_rate(session, changed.id, "2027-02", Decimal("1"))

        schedules = repo.card_schedules(
            repo.load_cards(session), repo.load_card_rates(session)
        )

        assert all(
            r.min_payment_pct == Decimal("2.5") for r in schedules["Halifax 2026"]
        )

    def test_one_card_s_changes_never_reach_another(self, session):
        one = a_card(session, "Halifax 2026")
        a_card(session, "MBNA 2026")
        reference.set_card_rate(session, one.id, "2027-02", Decimal("1"))

        rates = repo.load_card_rates(session)
        mine = repo.card_rate_changes(rates, one.id)
        theirs = repo.card_rate_changes(
            rates, int(repo.load_cards(session).set_index("name").loc["MBNA 2026", "id"])
        )

        assert len(mine) == 1 and theirs == []

    def test_no_rates_at_all_is_an_empty_list(self, session):
        a_card(session)
        assert repo.card_rate_changes(repo.load_card_rates(session), 1) == []

    def test_card_rate_changes_copes_with_nothing_loaded(self):
        assert repo.card_rate_changes(None, 1) == []


class TestABlankRate:
    """An empty cell in the grid, which is where a silent zero would do real damage.

    `float('nan')` is truthy, so the obvious `value or 0` keeps it rather than replacing
    it, and every comparison against NaN is False -- so a NaN rate passes a `< 0` check,
    passes a `> 100` check, stores, and turns every figure downstream into NaN.
    """

    def test_a_missing_rate_is_refused(self, session):
        card = a_card(session)
        outcome = reference.set_card_rate(session, card.id, "2027-02", None)
        assert not outcome.ok
        assert "needs a minimum %" in outcome.message

    def test_a_nan_rate_is_refused(self, session):
        card = a_card(session)
        outcome = reference.set_card_rate(
            session, card.id, "2027-02", Decimal("NaN")
        )
        assert not outcome.ok
        assert "needs a minimum %" in outcome.message
        assert repo.load_card_rates(session).empty

    def test_a_float_nan_is_refused_too(self, session):
        """What a NumberColumn actually hands back for an empty cell."""
        card = a_card(session)
        assert not reference.set_card_rate(
            session, card.id, "2027-02", float("nan")
        ).ok

    def test_a_blank_in_the_grid_names_the_row(self, session):
        card = a_card(session)
        outcome = reference.replace_card_rates(
            session,
            [{
                "id": None, "card_id": card.id, "from_period": "2027-02",
                "min_payment_pct": float("nan"),
            }],
        )
        assert not outcome.ok
        assert "Halifax 2026 from 2027-02: needs a minimum %" in outcome.message
        assert repo.load_card_rates(session).empty

    def test_text_that_is_not_a_number_is_refused(self, session):
        card = a_card(session)
        assert not reference.set_card_rate(
            session, card.id, "2027-02", "two and a half"
        ).ok

    def test_an_explicit_zero_is_still_allowed(self, session):
        """0% is a real instruction -- 'pay nothing until the term ends'. Rejecting blank
        must not reject someone who meant it."""
        card = a_card(session)
        assert reference.set_card_rate(session, card.id, "2027-02", Decimal("0")).ok
        assert repo.load_card_rates(session).iloc[0]["min_payment_pct"] == Decimal("0")


class TestTheGridTranslation:
    """What the Settings grid hands back, turned into rows for the save.

    `st.data_editor` is a canvas widget AppTest cannot drive, so this is the one part of
    the page that no render test can reach -- which is exactly why it is a function rather
    than inline page code.
    """

    import pandas as pd

    def grid(self, **columns):
        import pandas as pd

        return pd.DataFrame(columns)

    def test_names_become_ids(self):
        rows, unnamed = repo.card_rate_rows(
            self.grid(id=[None], card=["Halifax 2026"], from_period=["2027-02"],
                      min_pct=[1.0]),
            {"Halifax 2026": 7},
        )
        assert unnamed == []
        assert rows == [{
            "id": None, "card_id": 7, "from_period": "2027-02",
            "min_payment_pct": Decimal("1.0"),
        }]

    def test_an_existing_row_keeps_its_id(self):
        rows, _ = repo.card_rate_rows(
            self.grid(id=[3], card=["Halifax 2026"], from_period=["2027-02"],
                      min_pct=[1.0]),
            {"Halifax 2026": 7},
        )
        assert rows[0]["id"] == 3

    def test_a_blank_rate_stays_blank_rather_than_becoming_zero(self):
        """The whole reason this is testable: `nan or 0` is nan, and nan stores."""
        rows, _ = repo.card_rate_rows(
            self.grid(id=[None], card=["Halifax 2026"], from_period=["2027-02"],
                      min_pct=[float("nan")]),
            {"Halifax 2026": 7},
        )
        assert rows[0]["min_payment_pct"] is None

    def test_an_explicit_zero_survives(self):
        rows, _ = repo.card_rate_rows(
            self.grid(id=[None], card=["Halifax 2026"], from_period=["2027-02"],
                      min_pct=[0.0]),
            {"Halifax 2026": 7},
        )
        assert rows[0]["min_payment_pct"] == Decimal("0")

    def test_a_row_with_no_card_is_reported_not_dropped(self):
        """Silently discarding it would be a change the user believes they made."""
        rows, unnamed = repo.card_rate_rows(
            self.grid(id=[None], card=[None], from_period=["2027-02"], min_pct=[1.0]),
            {"Halifax 2026": 7},
        )
        assert rows == []
        assert unnamed == ["2027-02"]

    def test_a_card_that_is_not_in_the_list_is_reported(self):
        rows, unnamed = repo.card_rate_rows(
            self.grid(id=[None], card=["Deleted card"], from_period=["2027-02"],
                      min_pct=[1.0]),
            {"Halifax 2026": 7},
        )
        assert rows == [] and unnamed == ["2027-02"]

    def test_an_empty_grid_gives_an_empty_save(self):
        rows, unnamed = repo.card_rate_rows(
            self.grid(id=[], card=[], from_period=[], min_pct=[]), {"Halifax 2026": 7}
        )
        assert rows == [] and unnamed == []

    def test_the_rows_it_produces_are_what_the_save_accepts(self, session):
        """The two halves meeting: whatever the grid gives, reference takes."""
        card = a_card(session)
        rows, unnamed = repo.card_rate_rows(
            self.grid(id=[None, None], card=["Halifax 2026"] * 2,
                      from_period=["2027-02", "2027-08"], min_pct=[1.0, 0.5]),
            {"Halifax 2026": card.id},
        )
        assert unnamed == []
        assert reference.replace_card_rates(session, rows).ok
        assert list(repo.load_card_rates(session)["from_period"]) == ["2027-02", "2027-08"]

    def test_a_blank_rate_from_the_grid_is_refused_by_the_save(self, session):
        card = a_card(session)
        rows, _ = repo.card_rate_rows(
            self.grid(id=[None], card=["Halifax 2026"], from_period=["2027-02"],
                      min_pct=[float("nan")]),
            {"Halifax 2026": card.id},
        )
        outcome = reference.replace_card_rates(session, rows)
        assert not outcome.ok and "needs a minimum %" in outcome.message
        assert repo.load_card_rates(session).empty
