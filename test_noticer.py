"""Live test for noticer.py — Oracle noticing on its own.

Run on the PC, from source:
    python test_noticer.py
Exits 0 when every check passes, 1 on the first failure.
Uses throwaway temp files, so it never touches Oracle's real
workspace or noticer log.
"""

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from noticer import (  # noqa: E402
    Noticer, check_disk_space, check_starving_items)
from workspace import GlobalWorkspace  # noqa: E402


def check(name, condition, detail=""):
    if condition:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} {detail}")
        sys.exit(1)


def fresh_workspace(capacity=7):
    tmp = Path(tempfile.mkdtemp())
    return GlobalWorkspace(capacity=capacity,
                           state_file=tmp / "workspace.json",
                           log_file=tmp / "broadcast_log.json")


def fresh_noticer(workspace):
    tmp = Path(tempfile.mkdtemp())
    return Noticer(workspace=workspace, interval=0.2,
                   log_file=tmp / "noticer_log.json")


def main():
    # 1. A check that notices something -> it lands in the workspace
    #    without anyone posting directly.
    ws = fresh_workspace()
    n = fresh_noticer(ws)
    n._checks.clear()
    n.register_check("test", lambda: {
        "text": "test finding: something changed",
        "salience": 0.8, "kind": "noticing", "source": "noticer:test"})
    posted = n.tick()
    check("a finding reaches the workspace on its own",
          len(posted) == 1 and any(
              "something changed" in i["text"] for i in ws.contents()))

    # 2. A check that finds nothing posts nothing.
    ws = fresh_workspace()
    n = fresh_noticer(ws)
    n._checks.clear()
    n.register_check("quiet", lambda: None)
    check("silence posts nothing", n.tick() == []
          and ws.contents() == [])

    # 3. A failing check never stops the others.
    ws = fresh_workspace()
    n = fresh_noticer(ws)
    n._checks.clear()

    def broken():
        raise RuntimeError("sensor down")

    n.register_check("broken", broken)
    n.register_check("good", lambda: {
        "text": "good check still ran", "salience": 0.5,
        "kind": "noticing", "source": "noticer:good"})
    posted = n.tick()
    check("a broken check does not stop the rest",
          len(posted) == 1 and "good check" in posted[0]["text"])

    # 4. The disk check fires on this real machine when the
    #    threshold is set impossibly high (proves it reads real disks).
    findings = check_disk_space(threshold_gb=999999)
    check("disk check reads real drives", len(findings) >= 1,
          f"got {len(findings)}")
    print(f"   (disk check found: {findings[0]['text'][:90]})")

    # 5. Starvation boost: an item waiting too long gets louder.
    ws = fresh_workspace(capacity=2)
    ws.post("goals", "goal", "waiting item", salience=0.5)
    ws.post("voice", "user_message", "loud 1", salience=0.8)
    ws.post("voice", "user_message", "loud 2", salience=0.8)
    ws.compete()
    check("waiting item is out of mind before the boost",
          not any("waiting item" in i["text"] for i in ws.contents()))
    with ws._lock:
        for item in ws._buffer:
            if "waiting item" in item["text"]:
                item["created"] -= 3600  # pretend it waited an hour
    note = check_starving_items(ws, max_wait_seconds=1800)
    check("starvation check boosts the waiting item", note is not None)
    ws.compete()
    check("boosted item gets back in mind",
          any("waiting item" in i["text"] for i in ws.contents()),
          f"workspace: {[i['text'] for i in ws.contents()]}")

    # 6. The background loop actually ticks on its own.
    ws = fresh_workspace()
    n = fresh_noticer(ws)
    n._checks.clear()
    calls = []
    n.register_check("counter", lambda: calls.append(1) or None)
    n.start()
    time.sleep(0.7)
    n.stop()
    check("background loop ticks without being asked",
          len(calls) >= 2, f"ticked {len(calls)} times")

    print("\nAll noticer checks passed.")


if __name__ == "__main__":
    main()
