"""Introspection for Oracle (Windows) — the review. Charter
section 4 (HOT-2, PP-1, HOT-3).

Built after goals.py, which it feeds back into — along with
self_model.py, which it also feeds back into.

What it is: Oracle's after-action review. After a session,
Oracle writes down what it got wrong, what surprised it, and
what it would change — and the review is stored, so it can
change what Oracle does next time instead of being forgotten
by morning. Three mechanisms, from the field:

  * Metacognitive monitoring (HOT-2) — every perception
    (a face match, a voice match, a camera sighting) carries
    a confidence, and a low-confidence perception is FLAGGED
    rather than trusted. Knowing when a perception is
    unreliable is the difference between a report and a guess.
  * Prediction-error log (PP-1) — what Oracle expected to
    see or hear next, versus what actually happened. A
    mismatch is a surprise, and surprises are the record that
    matters most for the charter's bar: they are the closest
    thing to noticing something the instructions did not
    already contain.
  * Belief updates (HOT-3) — beliefs Oracle holds, with a
    confidence each, revised when monitoring says one was
    wrong. Every revision is logged with the reason, so a
    changed mind leaves a trail.

Reviews feed back into the self-model and the goals list:
a review can record capability outcomes (a success or a
failure, which move that capability's confidence in
self_model.py) and goal feedback (raise/lower a goal's
priority, drop it, or change its next step in goals.py).
apply_review() does that wiring, and it works even when
only one of the two is handed in — the modules stay
decoupled, and a missing one is skipped, never fatal.

Honest frame (also in the charter): a review is a structured
record of what went wrong and what surprised Oracle, written
in its own words from its own logs. It is not proof of
anything felt. What it is, is a memory of mistakes — which is
what lets the next attempt be different from the last.

Rules, same as the rest of Oracle:
  * Local only. State lives in JSON under
    app_dir()/workspace/. Nothing is uploaded.
  * Stdlib only. No new dependencies, no model calls.
  * Never crashes the agent. A corrupt state file starts
    empty; apply_review() never raises.
  * A review never acts on its own. It proposes changes to
    the self-model and the goals list; anything a goal would
    change still goes through Lorenza's approval rule.
"""

import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

try:
    from oracle_paths import app_dir as _oracle_app_dir
    BASE_DIR = _oracle_app_dir()
except Exception:
    BASE_DIR = Path(__file__).resolve().parent

WORKSPACE_DIR = BASE_DIR / "workspace"
STATE_FILE = WORKSPACE_DIR / "introspection.json"

LOW_CONFIDENCE = 0.5   # below this, a perception is flagged, not trusted
MAX_REVIEWS = 50
MAX_PERCEPTIONS = 200
MAX_PREDICTIONS = 200
MAX_BELIEFS = 100

PERCEPTION_KINDS = ("face_match", "voice_match", "camera_sighting",
                    "other")


def _now():
    return time.time()


def _stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _new_id():
    return str(uuid.uuid4())[:8]


class Introspection:
    """Oracle's review of its own work. Create one per process.

    Usage:
        review = Introspection()
        review.record_perception("face_match", "matched Ashley",
                                 confidence=0.92)
        pid = review.expect("Lorenza will ask about the Challenger")
        review.observe(pid, "Lorenza asked about the Sonata",
                       matched=False)
        rid = review.write_review(
            what_went_wrong="Assumed the car question was the Challenger.",
            what_surprised="It was the Sonata — I had not checked it.",
            what_to_change="Check both cars before answering.",
            capability_outcomes=[{"capability": "repair_help",
                                  "success": False}])
        review.apply_review(rid, self_model=model, goals=goals)
    """

    def __init__(self, state_file=STATE_FILE):
        self.state_file = Path(state_file)
        self._lock = threading.Lock()
        self._reviews = []       # newest last
        self._perceptions = []   # newest last
        self._predictions = []   # newest last
        self._beliefs = {}       # id -> belief dict
        self._load()

    # ------------------------------------------------------------ perceptions (HOT-2)

    def record_perception(self, kind, text, confidence, source=""):
        """Record a perception with its metacognitive confidence.
        Below LOW_CONFIDENCE it is flagged, not trusted. Returns
        the perception id, or None for an empty text."""
        text = str(text or "").strip()
        if not text:
            return None
        kind = str(kind) if kind in PERCEPTION_KINDS else "other"
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except Exception:
            confidence = 0.0
        entry = {
            "id": _new_id(), "kind": kind, "text": text[:1000],
            "confidence": confidence, "source": str(source)[:200],
            "at": _now(), "stamp": _stamp(),
            "flagged": confidence < LOW_CONFIDENCE,
        }
        with self._lock:
            self._perceptions.append(entry)
            del self._perceptions[:-MAX_PERCEPTIONS]
            self._save_locked()
        return entry["id"]

    def perceptions(self, kind=None, flagged_only=False):
        """Perceptions, newest first — optionally one kind, or
        only the flagged (low-confidence) ones."""
        with self._lock:
            items = list(reversed(self._perceptions))
        if kind is not None:
            items = [p for p in items if p["kind"] == kind]
        if flagged_only:
            items = [p for p in items if p["flagged"]]
        return [dict(p) for p in items]

    def flagged_perceptions(self):
        """Low-confidence perceptions — the ones not to trust."""
        return self.perceptions(flagged_only=True)

    # ------------------------------------------------------------ predictions (PP-1)

    def expect(self, what):
        """State what Oracle expects to see or hear next. Returns
        a prediction id, or None for an empty expectation."""
        what = str(what or "").strip()
        if not what:
            return None
        entry = {
            "id": _new_id(), "expected": what[:1000],
            "at": _now(), "stamp": _stamp(), "status": "open",
            "actual": None, "matched": None, "surprised": False,
            "closed_stamp": None,
        }
        with self._lock:
            self._predictions.append(entry)
            del self._predictions[:-MAX_PREDICTIONS]
            self._save_locked()
        return entry["id"]

    def observe(self, prediction_id, what_happened, matched=None):
        """Close a prediction with what actually happened. If
        `matched` is not given, an exact-text match counts as a
        match and anything else counts as a surprise. Returns
        True when the prediction was found and closed."""
        with self._lock:
            for pred in self._predictions:
                if pred["id"] == str(prediction_id):
                    if pred["status"] != "open":
                        return False
                    actual = str(what_happened or "")[:1000]
                    if matched is None:
                        matched = (actual.strip().lower()
                                   == pred["expected"].strip().lower())
                    pred["actual"] = actual
                    pred["matched"] = bool(matched)
                    pred["surprised"] = not bool(matched)
                    pred["status"] = "closed"
                    pred["closed_stamp"] = _stamp()
                    self._save_locked()
                    return True
        return False

    def predictions(self, open_only=False):
        """Predictions, newest first — or only the open ones."""
        with self._lock:
            items = list(reversed(self._predictions))
        if open_only:
            items = [p for p in items if p["status"] == "open"]
        return [dict(p) for p in items]

    def surprises(self):
        """Closed predictions that did not match — the record
        that matters most for the charter's bar."""
        return [p for p in self.predictions()
                if p["status"] == "closed" and p["surprised"]]

    # ------------------------------------------------------------ reviews

    def write_review(self, what_went_wrong="", what_surprised="",
                     what_to_change="", session="",
                     capability_outcomes=None, goal_feedback=None):
        """Write an after-action review. `capability_outcomes`
        is a list of {"capability", "success"}; `goal_feedback`
        is a list of {"goal_id", "action", "note", "value"} —
        both are applied by apply_review(). Returns the review
        id. A review with nothing in it is refused."""
        fields = [str(what_went_wrong or "").strip(),
                  str(what_surprised or "").strip(),
                  str(what_to_change or "").strip()]
        if not any(fields):
            return None
        review = {
            "id": _new_id(),
            "at": _now(), "stamp": _stamp(),
            "session": str(session)[:300],
            "what_went_wrong": fields[0][:2000],
            "what_surprised": fields[1][:2000],
            "what_to_change": fields[2][:2000],
            "capability_outcomes": [
                {"capability": str(o.get("capability", ""))[:200],
                 "success": bool(o.get("success", False))}
                for o in (capability_outcomes or [])
                if isinstance(o, dict) and o.get("capability")],
            "goal_feedback": [
                {"goal_id": str(f.get("goal_id", ""))[:20],
                 "action": str(f.get("action", ""))[:50],
                 "note": str(f.get("note", ""))[:500],
                 "value": (str(f.get("value", ""))[:1000]
                           if f.get("value") is not None else None)}
                for f in (goal_feedback or [])
                if isinstance(f, dict) and f.get("goal_id")],
            "applied": False,
            "applied_stamp": None,
        }
        with self._lock:
            self._reviews.append(review)
            del self._reviews[:-MAX_REVIEWS]
            self._save_locked()
        return review["id"]

    def reviews(self):
        """Reviews, newest first."""
        with self._lock:
            return [dict(r) for r in reversed(self._reviews)]

    def get_review(self, review_id):
        with self._lock:
            for review in self._reviews:
                if review["id"] == str(review_id):
                    return dict(review)
        return None

    def apply_review(self, review_id, self_model=None, goals=None):
        """Feed a review back into the self-model and the goals
        list. Capability outcomes move confidence in the
        self-model; goal feedback acts on the goal list. Either
        may be omitted — a missing one is skipped, never fatal.
        Returns {"applied": [...], "skipped": [...]}. Never
        raises. A review applies once; applying again reports
        everything as skipped."""
        review = self.get_review(review_id)
        if review is None:
            return {"applied": [], "skipped": ["review not found"]}
        if review.get("applied"):
            return {"applied": [], "skipped": ["already applied"]}
        applied, skipped = [], []
        for outcome in review.get("capability_outcomes", []):
            if self_model is None:
                skipped.append(
                    f"capability {outcome['capability']}: no self-model given")
                continue
            try:
                result = self_model.record_outcome(
                    outcome["capability"], outcome["success"])
                if result is None:
                    skipped.append(
                        f"capability {outcome['capability']}: refused")
                else:
                    applied.append(
                        f"capability {outcome['capability']}: "
                        f"confidence now {result:.2f}")
            except Exception as e:
                skipped.append(
                    f"capability {outcome['capability']}: {e}")
        for feedback in review.get("goal_feedback", []):
            if goals is None:
                skipped.append(
                    f"goal {feedback['goal_id']}: no goal list given")
                continue
            try:
                ok = goals.apply_feedback(
                    feedback["goal_id"], feedback["action"],
                    note=feedback.get("note", ""),
                    value=feedback.get("value"))
                if ok:
                    applied.append(
                        f"goal {feedback['goal_id']}: "
                        f"{feedback['action']}")
                else:
                    skipped.append(
                        f"goal {feedback['goal_id']}: "
                        f"{feedback['action']} refused")
            except Exception as e:
                skipped.append(f"goal {feedback['goal_id']}: {e}")
        with self._lock:
            for stored in self._reviews:
                if stored["id"] == str(review_id):
                    stored["applied"] = True
                    stored["applied_stamp"] = _stamp()
                    break
            self._save_locked()
        return {"applied": applied, "skipped": skipped}

    # ------------------------------------------------------------ beliefs (HOT-3)

    def set_belief(self, text, confidence, source=""):
        """Hold a belief with a confidence. Returns the belief
        id, or None for an empty text."""
        text = str(text or "").strip()
        if not text:
            return None
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except Exception:
            confidence = 0.5
        belief = {
            "id": _new_id(), "text": text[:1000],
            "confidence": confidence, "source": str(source)[:200],
            "at": _now(), "stamp": _stamp(), "revisions": [],
        }
        with self._lock:
            self._beliefs[belief["id"]] = belief
            if len(self._beliefs) > MAX_BELIEFS:
                oldest = sorted(self._beliefs.values(),
                                key=lambda b: b["at"])
                for old in oldest[: len(self._beliefs) - MAX_BELIEFS]:
                    self._beliefs.pop(old["id"], None)
            self._save_locked()
        return belief["id"]

    def revise_belief(self, belief_id, new_text=None, new_confidence=None,
                      reason=""):
        """Revise a belief when monitoring says it was wrong.
        The revision is logged with the reason, so a changed
        mind leaves a trail. Returns True when revised."""
        with self._lock:
            belief = self._beliefs.get(str(belief_id))
            if belief is None:
                return False
            old_text = belief["text"]
            old_confidence = belief["confidence"]
            if new_text is not None and str(new_text).strip():
                belief["text"] = str(new_text)[:1000]
            if new_confidence is not None:
                try:
                    belief["confidence"] = max(
                        0.0, min(1.0, float(new_confidence)))
                except Exception:
                    pass
            belief["revisions"].append({
                "at": _stamp(),
                "old_text": old_text, "new_text": belief["text"],
                "old_confidence": old_confidence,
                "new_confidence": belief["confidence"],
                "reason": str(reason)[:500],
            })
            self._save_locked()
            return True

    def beliefs(self):
        """Beliefs, oldest first — with their revision trails."""
        with self._lock:
            return [dict(b) for b in sorted(
                self._beliefs.values(), key=lambda b: b["at"])]

    def get_belief(self, belief_id):
        with self._lock:
            belief = self._beliefs.get(str(belief_id))
            return dict(belief) if belief else None

    # ------------------------------------------------------------ reading it

    def describe(self):
        """Plain-text summary: recent reviews, surprises, flagged
        perceptions, belief revisions. For the brain and GUI."""
        lines = ["Introspection:"]
        reviews = self.reviews()
        lines.append(f"- Reviews written: {len(reviews)}.")
        if reviews:
            latest = reviews[0]
            lines.append(f"- Latest review ({latest['stamp']}): "
                         f"went wrong: {latest['what_went_wrong'][:120] or '—'}; "
                         f"surprised: {latest['what_surprised'][:120] or '—'}; "
                         f"to change: {latest['what_to_change'][:120] or '—'}.")
        surprises = self.surprises()
        lines.append(f"- Surprises on record: {len(surprises)}.")
        for surprise in surprises[:3]:
            lines.append(f"  - Expected '{surprise['expected'][:80]}' but "
                         f"saw '{(surprise['actual'] or '')[:80]}'.")
        flagged = self.flagged_perceptions()
        lines.append(f"- Low-confidence perceptions flagged: {len(flagged)}.")
        beliefs = self.beliefs()
        revised = [b for b in beliefs if b["revisions"]]
        lines.append(f"- Beliefs held: {len(beliefs)} "
                     f"({len(revised)} revised).")
        return "\n".join(lines)

    # ------------------------------------------------------------ persistence

    def _save_locked(self):
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps({
                "reviews": self._reviews,
                "perceptions": self._perceptions,
                "predictions": self._predictions,
                "beliefs": list(self._beliefs.values()),
            }, indent=2), encoding="utf-8")
        except Exception:
            pass  # saving must never break the agent

    def _load(self):
        try:
            if not self.state_file.exists():
                return
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if isinstance(data.get("reviews"), list):
                self._reviews = data["reviews"][-MAX_REVIEWS:]
            if isinstance(data.get("perceptions"), list):
                self._perceptions = data["perceptions"][-MAX_PERCEPTIONS:]
            if isinstance(data.get("predictions"), list):
                self._predictions = data["predictions"][-MAX_PREDICTIONS:]
            if isinstance(data.get("beliefs"), list):
                for belief in data["beliefs"]:
                    if isinstance(belief, dict) and belief.get("id"):
                        self._beliefs[str(belief["id"])] = belief
        except Exception:
            # Corrupt state starts empty. Reviews are re-written
            # from live sessions; nothing else depends on them.
            self._reviews = []
            self._perceptions = []
            self._predictions = []
            self._beliefs = {}


# One shared introspection per process. agent.py (integration
# step) will import this and hand it to the modules that need it.
INTROSPECTION = Introspection()
