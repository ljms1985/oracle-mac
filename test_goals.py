"""Off-PC test for goals.py — Oracle's intrinsic goals.

Run on this VM (or on the PC, from source):
    python test_goals.py
Exits 0 when every check passes, 1 on the first failure.
Uses throwaway temp files, so it never touches Oracle's real
goals state. Needs no PC, no Windows, no network.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from goals import GoalList  # noqa: E402


def check(name, condition, detail=""):
    if condition:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} {detail}")
        sys.exit(1)


def fresh():
    tmp = Path(tempfile.mkdtemp())
    return GoalList(state_file=tmp / "goals.json")


def main():
    # 1. A goal starts as a PROPOSAL — never as silent action.
    g = fresh()
    gid = g.adopt("Clear space on D:", "noticer flagged D: at 1 GB free",
                  "Ask Lorenza which games to move", "D: has 10+ GB free",
                  source="noticer:disk", priority=0.8)
    check("adopt returns an id", gid is not None)
    goal = g.get(gid)
    check("a new goal is a proposal, not active work",
          goal["status"] == "proposed")
    check("the proposal carries reason, next step, stop condition",
          goal["reason"] and goal["next_step"] and goal["stop_condition"])
    check("proposals() surfaces it for Lorenza",
          len(g.proposals()) == 1)
    check("empty text is refused", g.adopt("", "r", "n", "s") is None)

    # 2. Lifecycle: approve -> advance -> complete; decline drops.
    g = fresh()
    gid = g.adopt("Test goal", "testing", "do the thing", "thing is done")
    check("approve moves a proposal to active",
          g.approve(gid) and g.get(gid)["status"] == "active")
    check("advance records progress and a new next step",
          g.advance(gid, "half done", next_step="finish the thing")
          and g.get(gid)["next_step"] == "finish the thing"
          and len(g.get(gid)["history"]) >= 2)
    check("complete marks the stop condition met",
          g.complete(gid, "thing is done")
          and g.get(gid)["status"] == "done")
    gid2 = g.adopt("Unwanted goal", "testing", "n", "s")
    check("decline drops a proposal with the reason kept",
          g.decline(gid2, "Lorenza said no")
          and g.get(gid2)["status"] == "dropped"
          and "Lorenza said no" in g.get(gid2)["history"][-1]["note"])
    check("unknown ids fail cleanly",
          g.approve("ghost") is False and g.get("ghost") is None)

    # 3. Pause and resume keep the goal alive.
    g = fresh()
    gid = g.adopt("Paused goal", "testing", "n", "s")
    g.approve(gid)
    check("pause holds the goal",
          g.pause(gid, "waiting on Lorenza") and
          g.get(gid)["status"] == "paused")
    check("a paused goal is not ranked",
          all(x["id"] != gid for x in g.weigh()))
    check("resume returns it to active",
          g.resume(gid) and g.get(gid)["status"] == "active")

    # 4. Adopting from a noticer finding: the finding is the
    #    reason, its salience is the priority.
    g = fresh()
    gid = g.adopt_from_finding(
        {"text": "Drive D: is nearly full — 1.0 GB free of 99.5 GB",
         "salience": 0.95, "kind": "disk_warning",
         "source": "noticer:disk"},
        next_step="Ask Lorenza which games to move",
        stop_condition="D: has 10+ GB free")
    goal = g.get(gid)
    check("a finding becomes a proposed goal",
          goal is not None and goal["status"] == "proposed")
    check("finding salience becomes the priority",
          goal["priority"] == 0.95, f"got {goal['priority']}")
    check("finding source is kept",
          goal["source"] == "noticer:disk")
    check("a finding without text is refused",
          g.adopt_from_finding({"salience": 0.9}, "n", "s") is None)

    # 5. Stop checks: a met condition completes the goal; a
    #    failing check is skipped, never fatal.
    g = fresh()
    state = {"free_gb": 1.0}
    gid = g.adopt("Clear D:", "D: is full", "move games",
                  "D: has 10+ GB free", priority=0.8,
                  stop_check=lambda: state["free_gb"] >= 10)
    g.approve(gid)
    check("an unmet stop condition completes nothing",
          g.check_stops() == [] and g.get(gid)["status"] == "active")
    state["free_gb"] = 12.0
    done = g.check_stops()
    check("a met stop condition completes the goal",
          done == [gid] and g.get(gid)["status"] == "done")

    def broken():
        raise RuntimeError("sensor down")

    gid2 = g.adopt("Broken check", "testing", "n", "s",
                   stop_check=broken)
    g.approve(gid2)
    check("a failing stop check is skipped, not fatal",
          g.check_stops() == [] and g.get(gid2)["status"] == "active")

    # 6. Weighing (AE-1): priority first, active before proposed,
    #    oldest first among equals — stated, not hidden.
    g = fresh()
    low = g.adopt("Low goal", "testing", "n", "s", priority=0.3)
    high = g.adopt("High goal", "testing", "n", "s", priority=0.9)
    mid = g.adopt("Mid goal", "testing", "n", "s", priority=0.6)
    g.approve(mid)  # active gets a small bonus, but not over high
    ranked = g.weigh()
    check("weighing ranks by priority, active first among equals",
          [x["id"] for x in ranked] == [high, mid, low],
          f"got {[x['id'] for x in ranked]}")
    check("scores are stated on each goal",
          all("score" in x for x in ranked))
    check("next_goal() is the top-ranked goal",
          g.next_goal()["id"] == high)
    check("done and dropped goals are not ranked",
          g.complete(high, "done") and
          all(x["id"] != high for x in g.weigh()))
    g2 = fresh()
    check("next_goal() is None with no live goals",
          g2.next_goal() is None)

    # 7. Review feedback feeds back into the goals list.
    g = fresh()
    gid = g.adopt("Feedback goal", "testing", "old step", "s",
                  priority=0.5)
    check("feedback raises priority",
          g.apply_feedback(gid, "raise_priority", "review said so")
          and g.get(gid)["priority"] == 0.6)
    check("feedback lowers priority",
          g.apply_feedback(gid, "lower_priority")
          and g.get(gid)["priority"] == 0.5)
    check("feedback changes the next step",
          g.apply_feedback(gid, "change_next_step",
                           value="new step")
          and g.get(gid)["next_step"] == "new step")
    check("feedback drops a goal",
          g.apply_feedback(gid, "drop", "no longer worth it")
          and g.get(gid)["status"] == "dropped")
    check("an unknown action is refused",
          g.apply_feedback(gid, "teleport") is False)
    check("feedback on an unknown goal fails cleanly",
          g.apply_feedback("ghost", "drop") is False)

    # 8. describe() reads like a list of pursuits; persistence
    #    survives a restart; a corrupt file starts empty.
    g = fresh()
    g.adopt("Describe me", "testing", "next thing", "done when done",
            priority=0.7)
    check("describe() names the goal and its next step",
          "Describe me" in g.describe() and "next thing" in g.describe())
    tmp = Path(tempfile.mkdtemp())
    state = tmp / "goals.json"
    g = GoalList(state_file=state)
    gid = g.adopt("Persistent goal", "testing", "n", "s", priority=0.6)
    g2 = GoalList(state_file=state)
    check("goals survive a restart",
          g2.get(gid) is not None
          and g2.get(gid)["text"] == "Persistent goal")
    state.write_text("{not json", encoding="utf-8")
    g3 = GoalList(state_file=state)
    check("a corrupt state file starts empty",
          g3.all() == [])

    print("\nAll goals checks passed.")


if __name__ == "__main__":
    main()
