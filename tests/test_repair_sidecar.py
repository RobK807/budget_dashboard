"""Repairing a sidecar that has drifted from the master it describes.

The drift itself is silent -- both files are well-formed, and each is internally consistent.
What it breaks is every route out: the page reads only the sidecar, so a conflict it invents
cannot be cleared by pulling (the checksum refuses) or by pushing (the revision refuses).

So the properties worth pinning are the destructive ones. The master must come out of a
repair byte-for-byte unchanged -- it is the only full copy of the data, and a tool that
relabels it is one `make_engine` away from rewriting its header. And the refusals have to
hold, because the two cases they cover (a corrupt master, a `-wal` with frames in it) are
exactly the ones where relabelling would make the damage permanent.
"""

import datetime as dt
import hashlib
import json
import shutil
from decimal import Decimal

import pytest

from budget import config, repair_sidecar, service, sync
from budget.validation import Candidate


@pytest.fixture
def nas(tmp_path, monkeypatch):
    directory = tmp_path / "nas"
    directory.mkdir()
    monkeypatch.setattr(config, "NAS_DIR", directory)
    return directory


@pytest.fixture
def local(session, tmp_path, monkeypatch):
    db_path = tmp_path / "write.db"
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "BASE_DB_PATH", tmp_path / "budget.base.db")
    return db_path


def add_one(session, amount="10.00"):
    return service.add_transaction(
        session,
        Candidate(
            txn_date=dt.date(2026, 6, 15), type="Debit", amount=Decimal(amount),
            account_from="HSBC", category="Food", classification="Food",
        ),
    )


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def drifted(session, local, nas):
    """A real master, with a sidecar describing a different push.

    Built by pushing for real rather than by hand, so the master is a genuine `VACUUM INTO`
    snapshot with the WAL header a push leaves on it -- the thing whose checksum has to come
    back unchanged.
    """
    add_one(session)
    session.commit()
    result = sync.push(session, local)
    assert result.ok, result.message

    sidecar = nas / sync.META
    was = json.loads(sidecar.read_text(encoding="utf-8"))
    # What the race leaves behind: the revision and checksum of the *other* push.
    sidecar.write_text(
        json.dumps({**was, "revision": was["revision"] - 1, "sha256": "0" * 64}, indent=2),
        encoding="utf-8",
    )
    return nas


class TestTheRepair:
    def test_a_sidecar_that_already_matches_is_left_alone(self, session, local, nas, capsys):
        add_one(session)
        session.commit()
        assert sync.push(session, local).ok
        before = (nas / sync.META).read_bytes()

        assert repair_sidecar.main([]) == 0
        assert "Nothing to repair" in capsys.readouterr().out
        assert (nas / sync.META).read_bytes() == before
        assert not (nas / (sync.META + ".bak")).exists()

    def test_the_drift_is_corrected_from_inside_the_master(self, drifted, capsys):
        master = drifted / sync.MASTER
        expected = sha(master)

        assert repair_sidecar.main([]) == 0

        meta = json.loads((drifted / sync.META).read_text(encoding="utf-8"))
        assert meta["sha256"] == expected
        # Taken from the master's own db_meta, not from this process's idea of the revision.
        assert meta["revision"] == sync._read_counters(master).revision
        assert "Repaired" in capsys.readouterr().out

    def test_the_master_is_not_touched(self, drifted):
        """The property that matters most. `sync._integrity_ok` would have broken it:
        make_engine runs `PRAGMA journal_mode=WAL`, which writes to the header."""
        master = drifted / sync.MASTER
        before, before_mtime = master.read_bytes(), master.stat().st_mtime

        assert repair_sidecar.main([]) == 0

        assert master.read_bytes() == before
        assert master.stat().st_mtime == before_mtime

    def test_the_previous_sidecar_is_kept(self, drifted):
        was = json.loads((drifted / sync.META).read_text(encoding="utf-8"))

        assert repair_sidecar.main([]) == 0

        kept = json.loads((drifted / (sync.META + ".bak")).read_text(encoding="utf-8"))
        assert kept["revision"] == was["revision"]
        assert kept["sha256"] == was["sha256"]

    def test_report_changes_nothing(self, drifted, capsys):
        before = (drifted / sync.META).read_bytes()

        assert repair_sidecar.main(["--report"]) == 0

        assert (drifted / sync.META).read_bytes() == before
        assert not (drifted / (sync.META + ".bak")).exists()
        assert "nothing was changed" in capsys.readouterr().out

    def test_it_is_idempotent(self, drifted):
        assert repair_sidecar.main([]) == 0
        after = (drifted / sync.META).read_bytes()
        assert repair_sidecar.main([]) == 0
        assert (drifted / sync.META).read_bytes() == after

    def test_the_conflict_clears_afterwards(self, session, local, drifted):
        """The point of the exercise: the page stops reporting a conflict that was never
        real, and the genuine unpushed work is still reported as pending.

        One change after the push is what makes it a conflict rather than a plain 'behind' --
        the machine is dirty *and* the sidecar claims a revision it does not recognise.
        """
        add_one(session, "20.00")
        session.commit()
        assert sync.status(session).conflict

        assert repair_sidecar.main([]) == 0

        after = sync.status(session)
        assert not after.conflict
        assert after.local.dirty and after.local.pending == 1
        assert sync.push(session, local).ok


class TestTheRefusals:
    def test_a_corrupt_master_is_not_relabelled(self, drifted, capsys):
        master = drifted / sync.MASTER
        raw = bytearray(master.read_bytes())
        # Inside the file, not past its end: writing beyond the last page only extends it,
        # which SQLite tolerates and integrity_check calls fine.
        start = len(raw) // 2
        raw[start:start + 8000] = b"\x00" * 8000
        master.write_bytes(raw)
        before = (drifted / sync.META).read_bytes()

        assert repair_sidecar.main([]) == 1
        assert "integrity check" in capsys.readouterr().out
        assert (drifted / sync.META).read_bytes() == before

    def test_a_wal_with_frames_in_it_stops_the_repair(self, drifted, capsys):
        """An empty -wal is an orphan and is swept up. One with bytes in it may hold
        committed frames the master does not, and deleting it would lose them."""
        master = drifted / sync.MASTER
        master.with_name(master.name + "-wal").write_bytes(b"not empty")
        before = (drifted / sync.META).read_bytes()

        assert repair_sidecar.main([]) == 1
        assert "not empty" in capsys.readouterr().out
        assert (drifted / sync.META).read_bytes() == before

    def test_an_empty_orphan_pair_is_swept_up(self, drifted):
        master = drifted / sync.MASTER
        master.with_name(master.name + "-wal").write_bytes(b"")
        master.with_name(master.name + "-shm").write_bytes(b"\x00" * 32768)

        assert repair_sidecar.main([]) == 0

        assert not master.with_name(master.name + "-wal").exists()
        assert not master.with_name(master.name + "-shm").exists()

    def test_another_machine_holding_the_lock_stops_the_repair(self, drifted, capsys):
        (drifted / sync.LOCK).write_text(
            json.dumps({"machine": "SOMEONE-ELSE", "mode": "online",
                        "taken_at": dt.datetime.now().isoformat(timespec="seconds")}),
            encoding="utf-8",
        )
        before = (drifted / sync.META).read_bytes()

        assert repair_sidecar.main([]) == 1
        assert "holds the lock" in capsys.readouterr().out
        assert (drifted / sync.META).read_bytes() == before

    def test_no_master_is_not_something_to_repair(self, nas, local, capsys):
        assert repair_sidecar.main([]) == 1
        assert "No master" in capsys.readouterr().out

    def test_an_unreachable_nas_is_reported_not_crashed(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setattr(config, "NAS_DIR", tmp_path / "unmounted" / "budget_db")
        assert repair_sidecar.main([]) == 1
        assert "not reachable" in capsys.readouterr().out


class TestWhoseWorkItIs:
    def test_it_says_so_when_the_master_is_this_machine_s_own_last_push(
        self, drifted, capsys
    ):
        assert repair_sidecar.main(["--report"]) == 0
        assert "byte-identical" in capsys.readouterr().out

    def test_it_warns_when_the_master_may_carry_another_machine_s_work(
        self, drifted, capsys
    ):
        """The ancestor snapshot is what this machine last sent. A master that differs from
        it came from somewhere else, so the repair is still safe but a pull has to come
        before the next push."""
        shutil.copy2(drifted / sync.MASTER, config.BASE_DB_PATH)
        with open(config.BASE_DB_PATH, "r+b") as handle:
            handle.seek(100)
            handle.write(b"\x01")

        assert repair_sidecar.main(["--report"]) == 0
        assert "may carry another machine's work" in capsys.readouterr().out
