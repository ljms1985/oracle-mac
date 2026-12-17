"""Off-PC test for introspection.py — Oracle's review of its work.

Run on this VM (or on the PC, from source):
    python test_introspection.py
Exits 0 when every check passes, 1 on the first failure.
Uses throwaway temp files, so it never touches Oracle's real
introspection state. Needs no PC, no Windows, no network.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from goals import GoalList  # noqa: E402
from introspection import Introspection  # noqa: E402
from self_model import SelfModel  # noqa: E402


def check(name, condition, detail=""):
    if condition:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} {detail}")
        sys.exit(1)


def fresh():
    tmp = Path(tempfile.mkdtemp())
    return Introspection(state_file=tmp / "introspection.json")


def main():
    # 1. Perceptions (HOT-2): confidence is recorded, and a
    #    low-confidence perception is flagged, not trusted.
    r = fresh()
    good = r.record_perception("face_match", "matched Ashley",
                               confidence=0.92)
    bad = r.record_perception("voice_match", "might be Aiden",
                              confidence=0.3)
    check("perceptions return ids", good is not None and bad is not None)
    check("a confident perception is not flagged",
          all(not p["flagged"] for p in r.perceptions(kind="face_match")))
    check("a low-confidence perception is flagged",
          len(r.flagged_perceptions()) == 1
          and r.flagged_perceptions()[0]["id"] == bad)
    check("an unknown kind is stored as 'other'",
          r.record_perception("telepathy", "a feeling", 0.9) is not None
          and r.perceptions(kind="other") != [])
    check("confidence is clamped to 0-1",
          r.record_perception("other", "overconfident", 1.5) is not None
          and r.perceptions()[0]["confidence"] == 1.0)
    check("an empty perception is refused",
          r.record_perception("other", "   ", 0.9) is None)

    # 2. Predictions (PP-1): expect, observe, match or surprise.
    r = fresh()
    pid = r.expect("Lorenza will ask about the Challenger")
    check("expect returns an id", pid is not None)
    check("open predictions are listed",
          len(r.predictions(open_only=True)) == 1)
    check("an exact match closes without surprise",
          r.observe(pid, "Lorenza will ask about the Challenger")
          and r.predictions()[0]["matched"] is True
          and r.surprises() == [])
    pid2 = r.expect("Lorenza will ask about the Challenger")
    check("a mismatch closes as a surprise",
          r.observe(pid2, "Lorenza asked about the Sonata")
          and r.surprises() != []
          and "Sonata" in r.surprises()[0]["actual"])
    check("an explicit matched flag is honoured",
          r.observe(r.expect("x"), "y", matched=True) is True
          and r.predictions()[0]["matched"] is True)
    check("a closed prediction cannot be observed twice",
          r.observe(pid2, "again") is False)
    check("observing an unknown prediction fails cleanly",
          r.observe("ghost", "nothing") is False)
    check("an empty expectation is refused",
          r.expect("   ") is None)

    # 3. Reviews: written with the three questions, refused empty.
    r = fresh()
    rid = r.write_review(
        what_went_wrong="Assumed the car question was the Challenger.",
        what_surprised="It was the Sonata — I had not checked it.",
        what_to_change="Check both cars before answering.",
        session="2026-12-11 voice call")
    check("a review returns an id", rid is not None)
    review = r.get_review(rid)
    check("a review keeps all three answers",
          "Challenger" in review["what_went_wrong"]
          and "Sonata" in review["what_surprised"]
          and "both cars" in review["what_to_change"])
    check("a review with nothing in it is refused",
          r.write_review() is None)
    check("reviews() lists newest first",
          r.reviews()[0]["id"] == rid)

    # 4. Reviews feed back into the self-model and the goals list.
    tmp = Path(tempfile.mkdtemp())
    model = SelfModel(state_file=tmp / "self_model.json")
    goals = GoalList(state_file=tmp / "goals.json")
    gid = goals.adopt("Clear D:", "D: is full", "ask Lorenza",
                      "D: has 10+ GB free", priority=0.5)
    r = fresh()
    before = model.capability("repair_help")["confidence"]
    rid = r.write_review(
        what_went_wrong="Gave the wrong torque spec for a bolt.",
        what_surprised="Lorenza caught it before I did.",
        what_to_change="Double-check specs against the manual.",
        capability_outcomes=[{"capability": "repair_help",
                              "success": False}],
        goal_feedback=[{"goal_id": gid, "action": "raise_priority",
                        "note": "review: D: is still full"}])
    result = r.apply_review(rid, self_model=model, goals=goals)
    check("applying a review moves self-model confidence",
          model.capability("repair_help")["confidence"] < before,
          f"before {before}")
    check("applying a review acts on the goal list",
          goals.get(gid)["priority"] == 0.6)
    check("apply_review reports what it applied",
          len(result["applied"]) == 2 and result["skipped"] == [])
    check("a review applies only once",
          r.apply_review(rid, self_model=model, goals=goals)["applied"] == []
          and "already applied" in
          r.apply_review(rid, self_model=model, goals=goals)["skipped"])
    check("a missing review is reported, not fatal",
          r.apply_review("ghost")["skipped"] == ["review not found"])
    check("a missing self-model is skipped, not fatal",
          "no self-model given" in
          " ".join(r.apply_review(
              r.write_review(what_went_wrong="x",
                             capability_outcomes=[{"capability": "voice_reply",
                                                  "success": True}]),
              goals=goals)["skipped"]))

    # 5. Beliefs (HOT-3): held with confidence, revised with a
    #    reason, and the revision leaves a trail.
    r = fresh()
    bid = r.set_belief("D: is the drive that is nearly full",
                       confidence=0.9, source="noticer:disk")
    check("a belief returns an id", bid is not None)
    check("beliefs are listed with confidence",
          len(r.beliefs()) == 1 and r.beliefs()[0]["confidence"] == 0.9)
    check("revising a belief keeps the trail",
          r.revise_belief(bid, new_text="D: is full AND H: is filling",
                          new_confidence=0.7,
                          reason="noticer flagged H: too")
          and len(r.get_belief(bid)["revisions"]) == 1
          and r.get_belief(bid)["revisions"][0]["old_text"].startswith("D: is"))
    check("revising an unknown belief fails cleanly",
          r.revise_belief("ghost", new_text="x") is False)
    check("an empty belief is refused",
          r.set_belief("   ", 0.5) is None)

    # 6. describe() reads like a review summary; persistence
    #    survives a restart; a corrupt file starts empty.
    r = fresh()
    r.write_review(what_went_wrong="Missed a deadline.",
                   what_surprised="Lorenza noticed first.",
                   what_to_change="Check the calendar each morning.")
    r.record_perception("camera_sighting", "a blurry shape", 0.2)
    text = r.describe()
    check("describe() covers reviews, surprises and flags",
          "Reviews written: 1" in text
          and "Low-confidence perceptions flagged: 1" in text)
    tmp = Path(tempfile.mkdtemp())
    state = tmp / "introspection.json"
    r = Introspection(state_file=state)
    rid = r.write_review(what_went_wrong="Persistent review.",
                         what_surprised="Still here.",
                         what_to_change="Keep it.")
    bid = r.set_belief("Tests pass on this VM", 0.9)
    r2 = Introspection(state_file=state)
    check("introspection survives a restart",
          r2.get_review(rid) is not None
          and r2.get_belief(bid) is not None)
    state.write_text("{not json", encoding="utf-8")
    r3 = Introspection(state_file=state)
    check("a corrupt state file starts empty",
          r3.reviews() == [] and r3.beliefs() == [])

    print("\nAll introspection checks passed.")


if __name__ == "__main__":
    main()
