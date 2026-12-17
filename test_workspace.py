"""Live test for workspace.py — the global workspace (GWT-2/3/4).

Run on the PC, from source, before anything goes into a build:
    python test_workspace.py
Exits 0 when every check passes, 1 on the first failure.
Uses throwaway temp files, so it never touches Oracle's real
workspace state.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from workspace import GlobalWorkspace  # noqa: E402


def check(name, condition, detail=""):
    if condition:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} {detail}")
        sys.exit(1)


def fresh():
    tmp = Path(tempfile.mkdtemp())
    return GlobalWorkspace(capacity=7,
                           state_file=tmp / "workspace.json",
                           log_file=tmp / "broadcast_log.json")


def main():
    # 1. Bottleneck (GWT-2): 10 candidates, capacity 7.
    ws = fresh()
    for n in range(10):
        ws.post("test", "note", f"item {n}", salience=0.5)
    got = ws.compete()
    check("bottleneck holds 7 of 10", len(got) == 7, f"got {len(got)}")
    check("losers wait in buffer", len(ws._buffer) == 3)

    # 2. Selective attention: a 0.95 item beats a 0.2 item for a slot.
    ws = fresh()
    for n in range(6):
        ws.post("test", "note", f"filler {n}", salience=0.5)
    low_id = ws.post("test", "note", "unimportant", salience=0.2)
    high_id = ws.post("test", "alert", "urgent thing", salience=0.95)
    got = ws.compete()
    ids = {i["id"] for i in got}
    check("high salience wins a slot", high_id in ids)
    check("low salience loses the slot", low_id not in ids)
    check("explain() describes a waiting item",
          "Waiting" in ws.explain(low_id))
    check("explain() describes an in-mind item",
          "In mind" in ws.explain(high_id))

    # 3. Broadcast (GWT-3): a subscriber receives the snapshot.
    ws = fresh()
    seen = []
    ws.subscribe("recorder", lambda snap: seen.append(snap))
    ws.post("voice", "user_message", "hello oracle", salience=0.9)
    ws.compete()
    snap = ws.broadcast()
    check("subscriber got the broadcast",
          len(seen) == 1 and len(seen[0]) == 1
          and seen[0][0]["text"] == "hello oracle")
    check("broadcast returns the snapshot", len(snap) == 1)
    check("broadcast log written", ws.log_file.exists())

    # 4. Chained queries (GWT-4): step 2 sees step 1's result.
    ws = fresh()
    seen_by_second = []

    def vision(request, snapshot):
        return "saw: a red car in the driveway"

    def memory(request, snapshot):
        seen_by_second.append([i["text"] for i in snapshot])
        return "recall: Lorenza's Challenger is red"

    ws.register_module("vision", vision)
    ws.register_module("memory", memory)
    results = ws.query_chain([
        {"module": "vision", "request": "what do you see?"},
        {"module": "memory", "request": "whose car is that?"},
    ])
    check("chain returns both results", len(results) == 2)
    check("chain step 1 result", "red car" in results[0]["result"])
    check("chain step 2 saw step 1 in the workspace",
          seen_by_second and any("red car" in t for t in seen_by_second[0]),
          f"second saw {seen_by_second}")
    check("missing module is reported, chain continues",
          ws.query_chain([{"module": "ghost", "request": "boo"}])[0]["result"].startswith("No module"))

    # 5. Persistence: save, fresh instance, contents survive.
    tmp = Path(tempfile.mkdtemp())
    ws = GlobalWorkspace(capacity=7, state_file=tmp / "w.json",
                         log_file=tmp / "l.json")
    ws.post("camera", "sighting", "Ashley came home", salience=0.8)
    ws.compete()
    ws2 = GlobalWorkspace(capacity=7, state_file=tmp / "w.json",
                          log_file=tmp / "l.json")
    check("workspace survives a restart",
          len(ws2.contents()) == 1
          and ws2.contents()[0]["text"] == "Ashley came home")

    # 6. Expiry: a ttl=0 item is pruned.
    ws = fresh()
    ws.post("test", "note", "already gone", salience=0.9, ttl=0)
    check("expired item is pruned", ws.contents() == [])

    # 7. describe() reads like a mind, and says so when empty.
    ws = fresh()
    check("empty workspace says so", "empty" in ws.describe().lower())
    ws.post("voice", "user_message", "check the Challenger", salience=0.9)
    ws.compete()
    check("describe() names what is in mind",
          "Challenger" in ws.describe())

    # 8. A failing subscriber never breaks the broadcast.
    ws = fresh()
    ws.subscribe("broken", lambda snap: 1 / 0)
    ws.post("test", "note", "still works", salience=0.5)
    ws.compete()
    check("broadcast survives a broken subscriber",
          len(ws.broadcast()) == 1)

    print("\nAll workspace checks passed.")


if __name__ == "__main__":
    main()
