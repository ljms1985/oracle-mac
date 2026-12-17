"""Intrinsic goals for Oracle (Windows) — charter section 3 (AE-1, HOT-3).

Built after self_model.py, which it reads from but does not change.

What it is: the list of things Oracle has adopted on its own —
from what the noticer noticed, from a pattern in Lorenza's day,
from its own reviews — each with a reason, a next step, and a
stop condition. Goals are how Oracle pursues something without
being told (AE-1). They are also where belief-guided agency
lives (HOT-3): a goal is a belief ("this is worth doing") plus
an action selection ("this is the next step"), and both get
revised when the evidence says they were wrong.

The rule that governs everything here, from the charter:
goals surface as PROPOSALS to Lorenza, never as silent action.
A goal starts as "proposed". It only becomes "active" when
Lorenza (or the agent, at integration time, by his standing
rules) approves it — and nothing is applied without a clear
yes. A proposed goal is a suggestion on the table, not work
already done.

Competing goals are weighed against each other, openly: the
ranking is priority first, active before proposed, oldest
first among equals. Flexible response to conflict is part of
the indicator, not a bug — so the weighing is explainable,
and a goal that loses the weighing is paused, not deleted.

Each goal carries:
  * text — what the goal is
  * reason — why Oracle adopted it (the evidence, in words)
  * next_step — the single next thing to do
  * stop_condition — when the goal is done, in words, plus an
    optional stop_check callable (kept in memory only, never
    persisted — callables cannot live in JSON; the agent
    re-registers them at startup)
  * source — where it came from ("noticer:disk", "self_model",
    "introspection", "lorenza"...)
  * priority — 0.0 to 1.0
  * status — proposed, active, paused, done, dropped
  * history — a dated log of everything that happened to it

Honest frame (also in the charter): a goal list is not a will.
These are structured reminders with reasons attached, ranked
by stated rules. Whether that counts as agency is for the
field — and for Lorenza — to judge. What the list does is make
Oracle's pursuits visible and revisable, instead of silent.

Rules, same as the rest of Oracle:
  * Local only. State lives in JSON under
    app_dir()/workspace/. Nothing is uploaded.
  * Stdlib only. No new dependencies, no model calls.
  * Never crashes the agent. A corrupt state file starts
    empty; a failing stop check is skipped, never fatal.
  * Goals never act on their own. They propose. The approval
    rule still governs everything a goal would change.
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
STATE_FILE = WORKSPACE_DIR / "goals.json"

MAX_HISTORY = 50
MAX_GOALS = 200

STATUSES = ("proposed", "active", "paused", "done", "dropped")
ACTIONS = ("raise_priority", "lower_priority", "drop", "change_next_step")


def _now():
    return time.time()


def _stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _new_goal(text, reason, next_step, stop_condition, source, priority):
    now = _now()
    return {
        "id": str(uuid.uuid4())[:8],
        "text": str(text)[:1000],
        "reason": str(reason)[:1000],
        "next_step": str(next_step)[:1000],
        "stop_condition": str(stop_condition)[:1000],
        "source": str(source),
        "priority": max(0.0, min(1.0, float(priority))),
        "status": "proposed",
        "created": now,
        "created_stamp": _stamp(),
        "updated": _stamp(),
        "history": [{"at": _stamp(), "note": "Adopted as a proposal."}],
    }


class GoalList:
    """Oracle's intrinsic goals. Create one per Oracle process.

    Usage:
        goals = GoalList()
        gid = goals.adopt("Clear space on D:", "noticer flagged D: at "
                          "1 GB free", "Ask Lorenza which games to move",
                          "D: has 10+ GB free", source="noticer:disk",
                          priority=0.8)
        goals.approve(gid)   # Lorenza said yes
        goals.advance(gid, "Lorenza picked two games to move")
        goals.complete(gid, "D: now has 12 GB free")
    """

    def __init__(self, state_file=STATE_FILE):
        self.state_file = Path(state_file)
        self._lock = threading.Lock()
        self._goals = {}        # id -> goal dict
        self._stop_checks = {}  # id -> callable, in memory only
        self._load()

    # ------------------------------------------------------------ adopting

    def adopt(self, text, reason, next_step, stop_condition,
              source="self", priority=0.5, stop_check=None):
        """Adopt a goal as a PROPOSAL. Returns the goal id, or None
        if the text is empty. A proposal is a suggestion, not work
        already done — it becomes active only on approve()."""
        text = str(text or "").strip()
        if not text:
            return None
        goal = _new_goal(text, reason, next_step, stop_condition,
                         source, priority)
        with self._lock:
            self._goals[goal["id"]] = goal
            if callable(stop_check):
                self._stop_checks[goal["id"]] = stop_check
            if len(self._goals) > MAX_GOALS:
                # Oldest finished goals fall away first.
                finished = sorted(
                    (g for g in self._goals.values()
                     if g["status"] in ("done", "dropped")),
                    key=lambda g: g["created"])
                for old in finished[: len(self._goals) - MAX_GOALS]:
                    self._goals.pop(old["id"], None)
                    self._stop_checks.pop(old["id"], None)
            self._save_locked()
        return goal["id"]

    def adopt_from_finding(self, finding, next_step, stop_condition,
                           priority=None):
        """Turn a noticer finding into a proposed goal. The finding
        is the reason; its salience becomes the priority unless
        one is given. Returns the goal id, or None."""
        if not isinstance(finding, dict) or not finding.get("text"):
            return None
        salience = finding.get("salience", 0.5)
        try:
            salience = float(salience)
        except Exception:
            salience = 0.5
        return self.adopt(
            text=finding["text"],
            reason=f"Noticed by {finding.get('source', 'noticer')}: "
                   f"{finding['text']}",
            next_step=next_step,
            stop_condition=stop_condition,
            source=str(finding.get("source", "noticer")),
            priority=salience if priority is None else priority)

    # ------------------------------------------------------------ reading

    def get(self, goal_id):
        """One goal, or None."""
        with self._lock:
            goal = self._goals.get(str(goal_id))
            return dict(goal) if goal else None

    def all(self, status=None):
        """All goals, oldest first — or only one status."""
        with self._lock:
            goals = sorted(self._goals.values(),
                           key=lambda g: g["created"])
            if status is not None:
                goals = [g for g in goals if g["status"] == status]
            return [dict(g) for g in goals]

    def proposals(self):
        """Goals waiting on Lorenza — the ones to surface."""
        return self.all(status="proposed")

    # ------------------------------------------------------------ lifecycle

    def _transition(self, goal_id, status, note):
        with self._lock:
            goal = self._goals.get(str(goal_id))
            if goal is None or status not in STATUSES:
                return False
            goal["status"] = status
            goal["updated"] = _stamp()
            goal["history"].append({"at": _stamp(), "note": str(note)[:500]})
            del goal["history"][:-MAX_HISTORY]
            self._save_locked()
            return True

    def approve(self, goal_id):
        """Lorenza said yes: a proposal becomes active work."""
        return self._transition(goal_id, "active",
                                "Approved — became active.")

    def decline(self, goal_id, reason=""):
        """Lorenza said no: the proposal is dropped, with the
        reason kept. A dropped goal is a record, not a failure."""
        return self._transition(goal_id, "dropped",
                                f"Declined. {reason}".strip())

    def pause(self, goal_id, reason=""):
        return self._transition(goal_id, "paused",
                                f"Paused. {reason}".strip())

    def resume(self, goal_id):
        return self._transition(goal_id, "active", "Resumed.")

    def advance(self, goal_id, note, next_step=None):
        """Record progress. Optionally set the next step."""
        with self._lock:
            goal = self._goals.get(str(goal_id))
            if goal is None:
                return False
            goal["history"].append({"at": _stamp(),
                                    "note": str(note)[:500]})
            del goal["history"][:-MAX_HISTORY]
            if next_step is not None:
                goal["next_step"] = str(next_step)[:1000]
            goal["updated"] = _stamp()
            self._save_locked()
            return True

    def complete(self, goal_id, note=""):
        """The stop condition was met. The goal is done, with a
        note saying how."""
        return self._transition(goal_id, "done",
                                f"Completed. {note}".strip())

    def drop(self, goal_id, reason=""):
        """Abandoned without Lorenza declining it — e.g. the
        reason behind it turned out to be wrong."""
        return self._transition(goal_id, "dropped",
                                f"Dropped. {reason}".strip())

    def check_stops(self):
        """Ask every active goal's stop check whether its stop
        condition is met. A goal whose check says yes is marked
        done. A failing check is skipped, never fatal. Returns
        the ids completed."""
        done = []
        with self._lock:
            checks = list(self._stop_checks.items())
        for goal_id, check in checks:
            goal = self.get(goal_id)
            if goal is None or goal["status"] != "active":
                continue
            try:
                met = bool(check())
            except Exception:
                continue
            if met:
                if self.complete(goal_id, "Stop condition met."):
                    done.append(goal_id)
        return done

    # ------------------------------------------------------------ weighing (AE-1)

    def weigh(self):
        """Rank the live goals (active first, then proposed), so
        competing goals are weighed openly. Score = priority,
        with active goals getting a small bonus for already being
        approved work; ties break oldest first. Paused, done and
        dropped goals are not ranked. Returns goal copies with a
        "score" key, best first. The rule is stated, not hidden."""
        with self._lock:
            live = [dict(g) for g in self._goals.values()
                    if g["status"] in ("active", "proposed")]
        scored = []
        for goal in live:
            score = goal["priority"]
            if goal["status"] == "active":
                score = min(1.0, score + 0.1)
            goal["score"] = round(score, 2)
            scored.append(goal)
        scored.sort(key=lambda g: (-g["score"], g["created"]))
        return scored

    def next_goal(self):
        """The top-ranked live goal, or None when there is none."""
        ranked = self.weigh()
        return ranked[0] if ranked else None

    # ------------------------------------------------------------ feedback

    def apply_feedback(self, goal_id, action, note="", value=None):
        """Apply review feedback to a goal (charter: reviews feed
        back into the goals list). action is one of ACTIONS.
        "change_next_step" takes the new step as `value`.
        Returns True when applied."""
        if action not in ACTIONS:
            return False
        with self._lock:
            goal = self._goals.get(str(goal_id))
            if goal is None:
                return False
            if action == "raise_priority":
                goal["priority"] = min(1.0, goal["priority"] + 0.1)
                entry = f"Priority raised to {goal['priority']:.2f}."
            elif action == "lower_priority":
                goal["priority"] = max(0.0, goal["priority"] - 0.1)
                entry = f"Priority lowered to {goal['priority']:.2f}."
            elif action == "drop":
                goal["status"] = "dropped"
                entry = "Dropped on review feedback."
            else:  # change_next_step
                if value is None:
                    return False
                goal["next_step"] = str(value)[:1000]
                entry = f"Next step changed to: {goal['next_step']}"
            if note:
                entry += f" ({note})"
            goal["history"].append({"at": _stamp(), "note": entry[:500]})
            del goal["history"][:-MAX_HISTORY]
            goal["updated"] = _stamp()
            self._save_locked()
            return True

    # ------------------------------------------------------------ reading it

    def describe(self):
        """Plain-text summary of the goals, for the brain and GUI."""
        live = self.weigh()
        if not live:
            return "No live goals — nothing adopted or proposed right now."
        lines = ["Goals (best first):"]
        for goal in live:
            lines.append(
                f"- [{goal['status']}] {goal['text'][:120]} "
                f"(priority {goal['priority']:.2f}, score {goal['score']:.2f})")
            lines.append(f"    Next: {goal['next_step'][:120]}")
            lines.append(f"    Stop when: {goal['stop_condition'][:120]}")
        return "\n".join(lines)

    # ------------------------------------------------------------ persistence

    def _save_locked(self):
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps({
                "goals": list(self._goals.values()),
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
            goals = data.get("goals", [])
            if not isinstance(goals, list):
                return
            for goal in goals:
                if isinstance(goal, dict) and goal.get("id"):
                    # Stop checks are callables: they cannot be
                    # persisted, and are re-registered at startup.
                    self._goals[str(goal["id"])] = goal
        except Exception:
            # Corrupt state starts empty. Goals are re-adopted
            # from live findings; nothing else depends on them.
            self._goals = {}


# One shared goal list per process. agent.py (integration step)
# will import this and hand it to the modules that need it.
GOALS = GoalList()
