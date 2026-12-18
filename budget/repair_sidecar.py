"""Make the NAS sidecar describe the master it actually sits beside.

`budget.meta.json` is the only thing the Sync page reads to decide where the master is --
opening the master over SMB just to ask its revision is exactly what the design avoids. That
makes the sidecar authoritative, and it makes a sidecar that has drifted from the master
unfixable from the page: every button reads the same wrong answer.

The symptom is a pull refused with **"Downloaded copy does not match the recorded checksum"**,
usually under a red **Conflict** banner. Both come from the same drift. The conflict is not
real -- the revision in the sidecar belongs to a different push from the file beside it, so
`base_revision` and `nas.revision` disagree about a master this machine may well have sent
itself.

How the two come apart
----------------------
`push` stages through one fixed path, `budget.db.incoming`, with no machine or process in the
name. Two dashboards running at once -- easily done, since closing the browser tab does not
reliably stop the server -- both push after every write, and their staging files are the same
file. One push verifies its own upload, the other overwrites it, and the first promotes what
the second wrote and then records *its* revision and *its* checksum. Master and sidecar are
then from different pushes, each internally consistent and describing the other's work.

What this does, and does not, touch
-----------------------------------
Only the sidecar. The master is read, never written -- and read with plain `sqlite3` in
read-only mode, never through `make_engine`, because connecting runs `PRAGMA journal_mode=WAL`
and that *writes to the header*. Doing so to the master would change the very bytes being
checksummed and strand a `-wal`/`-shm` pair beside it, which is how a stale pair gets there in
the first place.

So the repair cannot lose data: it changes no row anywhere. What it changes is a claim about
which revision the master is, and it takes that claim from inside the master rather than
inventing one.

Run with:  python -m budget.repair_sidecar            # inspect, then repair
           python -m budget.repair_sidecar --report   # say what it would do, change nothing
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

from budget import config
from budget.schema import SCHEMA_VERSION, stored_version
from budget.sync import MASTER, META, _read_counters, _sha256, machine_name, read_lock, read_nas


def integrity_of(db_path: Path) -> str:
    """`PRAGMA integrity_check` without writing to the file.

    `sync._integrity_ok` goes through `make_engine`, which is right for a local staging file
    and wrong for the master: it would modify what it was asked to verify.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()


def master_machine(db_path: Path) -> str | None:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT machine FROM db_meta WHERE id = 1").fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def orphaned_sidecars(master: Path) -> list[Path]:
    """`-wal`/`-shm` left beside the master by something that opened it in place.

    The master is only ever copied, so nothing should ever have opened it where it lies. A
    non-empty `-wal` is the one case worth stopping for: it could hold committed frames that
    the master itself does not yet have, and deleting it would lose them.
    """
    return [
        p for p in (master.with_name(master.name + s) for s in ("-wal", "-shm"))
        if p.exists()
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--report", action="store_true",
        help="say what would change and write nothing",
    )
    args = parser.parse_args(argv)

    nas = read_nas()
    if not nas.reachable:
        print(f"NAS not reachable at {config.NAS_DIR}.")
        return 1
    if not nas.has_master:
        print(f"No master at {config.NAS_DIR / MASTER}. Nothing to repair.")
        return 1

    master = config.NAS_DIR / MASTER
    actual = _sha256(master)

    print(f"master    : {master}")
    print(f"            {master.stat().st_size:,} bytes, sha256 {actual[:16]}...")
    print(f"sidecar   : revision {nas.revision}, sha256 "
          f"{(nas.sha256 or '(none)')[:16]}..., schema {nas.schema_version}")

    if nas.sha256 == actual:
        print("\nThe sidecar already matches the master. Nothing to repair.")
        print("If the Sync page still shows a conflict, it is a real one.")
        return 0

    # Everything below is the drift case. Establish that the master is worth describing
    # before describing it -- a corrupt master should be restored from budget.db.bak, not
    # relabelled.
    verdict = integrity_of(master)
    if verdict != "ok":
        print(f"\nThe master fails its integrity check: {verdict}")
        print("Do not repair the sidecar. Recover the master from budget.db.bak first.")
        return 1

    counters = _read_counters(master)
    version = stored_version(master)
    pushed_by = master_machine(master) or nas.machine or machine_name()

    print(f"\nThe master is intact and holds revision {counters.revision}, schema {version},")
    print(f"pushed by {pushed_by}. The sidecar describes a different push.")

    if version > SCHEMA_VERSION:
        print(f"\nIt also needs schema {version} and this code has {SCHEMA_VERSION}.")
        print("Update this machine before repairing: the sidecar would invite a pull "
              "this code cannot read.")
        return 1

    # Whose work is in there. Not a condition of the repair -- correcting a label cannot lose
    # a row -- but it decides what the user should do next, so it is worth saying.
    base = config.BASE_DB_PATH
    if base.exists() and _sha256(base) == actual:
        print("\nThis machine's own ancestor snapshot is byte-identical to the master, so "
              "the master is this machine's last push and holds nothing it does not have.")
    else:
        print("\nNote: the master does not match this machine's ancestor snapshot, so it may "
              "carry another machine's work. Pull after repairing, before pushing.")

    lock = read_lock()
    if lock and not lock.mine:
        print(f"\nRefusing: {lock.machine} holds the lock (since {lock.taken_at}).")
        print("Repairing under another machine's push would relabel a moving target.")
        return 1

    strays = orphaned_sidecars(master)
    removable, keep = [], []
    for stray in strays:
        (keep if stray.name.endswith("-wal") and stray.stat().st_size else removable).append(stray)
    if keep:
        print(f"\nRefusing: {keep[0].name} is not empty ({keep[0].stat().st_size:,} bytes).")
        print("It may hold committed frames the master does not. Do not delete it blind -- "
              "copy the master and its -wal together and open the copy.")
        return 1

    corrected = {
        "revision": counters.revision,
        "machine": pushed_by,
        "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "sha256": actual,
        "schema_version": version,
    }

    print("\nwould write:" if args.report else "\nwriting:")
    print(f"  revision       {nas.revision} -> {counters.revision}")
    print(f"  sha256         {(nas.sha256 or '(none)')[:16]}... -> {actual[:16]}...")
    print(f"  schema_version {nas.schema_version} -> {version}")
    for stray in removable:
        print(f"  remove         {stray.name} "
              f"({stray.stat().st_size:,} bytes, orphaned -- the master is never opened in place)")

    if args.report:
        print("\n--report: nothing was changed.")
        return 0

    backup = config.NAS_DIR / (META + ".bak")
    backup.write_text(json.dumps({
        "revision": nas.revision, "machine": nas.machine,
        "updated_at": nas.updated_at, "sha256": nas.sha256,
        "schema_version": nas.schema_version,
    }, indent=2), encoding="utf-8")

    (config.NAS_DIR / META).write_text(json.dumps(corrected, indent=2), encoding="utf-8")
    for stray in removable:
        stray.unlink(missing_ok=True)

    print(f"\nRepaired. The previous sidecar is {backup.name}, beside the master.")
    print("Open Manage -> Sync: the conflict should be gone and any local work shown as "
          "pending. Push it as usual.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
