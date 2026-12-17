"""Self-model for Oracle (Windows) — the model of itself.

Sentience Charter, 2026-12-08, section 2 (HOT, AST-1, AE-2).
Built after workspace.py and noticer.py, which it reads from but
does not change.

What it is: a plain record Oracle keeps about itself, in the same
way continuous_memory.py keeps a record about Lorenza. It answers
"what can I do, how sure am I, what am I doing, what am I paying
attention to, and how is my body (the PC) doing?" — from stored
evidence, not from a fresh performance each time. That is the
charter's property 5 (a consistent inner report): the report must
agree with the logs, or it is worthless.

What it holds:
  * Capabilities with confidence — what Oracle can do, what it is
    bad at, what it has never tried. Confidence moves only with
    evidence: a recorded success raises it a little, a recorded
    failure lowers it more. It never moves because someone was
    flattering. (HOT — Oracle represents its own state.)
  * Current state — what it is doing, why, and what it is waiting
    on. One activity at a time, with a log of past activities.
  * Attention (AST-1) — what it is attending to right now, a
    history of attention shifts, and a prediction of what it will
    attend to next, with a confidence and a stated basis. The
    prediction is a guess from its own history, labelled as one.
  * Bodily state (AE-2, Seth) — hardware-monitor readings fed in
    as interoception: CPU/GPU load and temperature, RAM, drive
    space, camera state. The shape matches
    hardware_monitor.read_all() on the PC, plus optional "drives"
    and "camera" entries. On this VM, and until the PC feeds it,
    the body is honestly "no readings yet" — never invented.
    A missing sensor reads as an em dash, the same convention as
    hardware_monitor.format_value.
  * A daily self-summary it can report on demand ("What are you
    thinking?") — built from the same stored state, so the answer
    is consistent with the logs.

Honest frame (also in the charter): this is a model, not a mind.
It records capabilities, state, attention and body readings. It
does not prove Oracle experiences anything, and nothing here
claims it does. What it does is make Oracle's self-report
checkable: Lorenza can compare what Oracle says about itself
with what it actually did.

Rules, same as the rest of Oracle:
  * Local only. State lives in JSON under
    app_dir()/workspace/. Nothing is uploaded.
  * Stdlib only. No new dependencies, no model calls.
  * Never crashes the agent. A corrupt state file starts from
    the seeded defaults; persistence failures are swallowed.
  * The self-model never acts. It describes. Acting on what it
    says still goes through Lorenza's approval rule.
"""

import json
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

try:
    from oracle_paths import app_dir as _oracle_app_dir
    BASE_DIR = _oracle_app_dir()
except Exception:
    BASE_DIR = Path(__file__).resolve().parent

try:
    from workspace import WORKSPACE as _SHARED_WORKSPACE
except Exception:
    _SHARED_WORKSPACE = None

WORKSPACE_DIR = BASE_DIR / "workspace"
STATE_FILE = WORKSPACE_DIR / "self_model.json"

MAX_ACTIVITY_LOG = 200
MAX_ATTENTION_HISTORY = 50
MAX_OUTCOME_LOG = 200

SUCCESS_STEP = 0.04   # confidence gained per recorded success
FAILURE_STEP = 0.07   # confidence lost per recorded failure (more than gained)
CONFIDENCE_FLOOR = 0.05
CONFIDENCE_CEILING = 0.98

# Seed capabilities: name -> (starting confidence, never_tried, note).
# Starting confidences are honest about what is actually proven:
# high only where live PC tests or long use back it, low where
# Oracle is known to be weak or untested.
SEEDED_CAPABILITIES = {
    "voice_listening": (0.80, False,
                        "Always-listening voice input. In daily use."),
    "voice_reply": (0.80, False,
                    "Spoken replies via ElevenLabs. In daily use."),
    "camera_tracking": (0.70, False,
                        "PIXY Harmony mode: camera leads, Oracle corrects."),
    "face_voice_learning": (0.70, False,
                            "Local voice/face learning. Tested on the PC."),
    "continuous_memory": (0.80, False,
                          "Durable facts and recall. In daily use."),
    "repair_help": (0.75, False,
                    "Component-level electronics repair guidance."),
    "design_3d": (0.70, False,
                  "Print-ready STL design to specification."),
    "security_help": (0.60, False,
                      "Authorised-systems security knowledge only."),
    "self_extending_tools": (0.60, False,
                             "Can write new tools; each needs approval."),
    "email_alerts": (0.80, False,
                     "Alerts and proposals by email, not text."),
    "sentience_workspace": (0.80, False,
                            "Global workspace. 18/18 checks passed 2026-12-08."),
    "sentience_noticer": (0.80, False,
                          "Noticer. 8/8 checks passed 2026-12-08."),
    "job_application_submit": (0.50, True,
                               "Designed (auto-submit rule) but not live-proven."),
    "lip_sync": (0.30, False,
                 "Reported broken 2026-11-24: mouth is a hole opening "
                 "and closing. Not fixed until Lorenza says so."),
    "self_model": (0.50, True,
                   "This module. Built off-PC; not yet live-tested."),
}

# Hardware keys accepted from a hardware_monitor.read_all() snapshot,
# plus the two extras the self-model understands.
BODY_KEYS = (
    "cpu_temp_c", "cpu_clock_mhz", "cpu_util_pct",
    "gpu_name", "gpu_temp_c", "gpu_clock_mhz", "gpu_mem_clock_mhz",
    "gpu_fan_pct", "gpu_util_pct", "gpu_power_w",
    "pump_speed_rpm", "liquid_temp_c",
    "ram_util_pct", "ram_used_gb", "ram_total_gb",
    "net_down_mbps", "net_up_mbps", "net_adapter",
)


def _now():
    return time.time()


def _stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _dash(value):
    """An em dash for an unavailable sensor — the same convention
    as hardware_monitor.format_value."""
    return "—" if value is None else value


def _fmt(value, unit="", decimals=0):
    if value is None:
        return "—"
    try:
        return f"{float(value):.{decimals}f}{unit}"
    except Exception:
        return str(value)


class SelfModel:
    """Oracle's model of itself. Create one per Oracle process.

    Usage:
        model = SelfModel()
        model.set_activity("answering Lorenza", "voice call in progress")
        model.record_outcome("voice_reply", success=True)
        model.attend("voice call", "Lorenza is speaking")
        model.update_body(hardware_monitor.read_all())
        print(model.daily_summary())
    """

    def __init__(self, state_file=STATE_FILE):
        self.state_file = Path(state_file)
        self._lock = threading.Lock()
        self._capabilities = {}
        self._activity = None          # {"what","why","waiting_on","since","stamp"}
        self._activity_log = []        # closed activities, newest last
        self._attention = None         # {"target","reason","since","stamp"}
        self._attention_history = []   # {"target","reason","at","stamp"}
        self._body = None              # {"readings","at","stamp","source"}
        self._outcome_log = []         # {"at","stamp","capability","success"}
        self._workspace = None
        self._workspace_kinds = []     # kinds seen in the latest broadcast
        self._load()

    # ------------------------------------------------------------ capabilities

    def capabilities(self):
        """Capability name -> record copy (confidence, evidence)."""
        with self._lock:
            return {k: dict(v) for k, v in self._capabilities.items()}

    def capability(self, name):
        """One capability's record, or None if unknown."""
        with self._lock:
            record = self._capabilities.get(str(name))
            return dict(record) if record else None

    def record_outcome(self, name, success, note=None):
        """Confidence moves with evidence. A success raises it a
        little; a failure lowers it more. An unknown capability is
        created at 0.50 (untested) and marked tried from now on.
        Returns the new confidence, or None if the name is empty."""
        name = str(name or "").strip()
        if not name:
            return None
        with self._lock:
            record = self._capabilities.get(name)
            if record is None:
                record = {"confidence": 0.50, "success": 0, "failure": 0,
                          "never_tried": True, "note": "", "updated": _stamp()}
                self._capabilities[name] = record
            record["never_tried"] = False
            if success:
                record["success"] = record.get("success", 0) + 1
                record["confidence"] = min(
                    CONFIDENCE_CEILING,
                    record["confidence"] + SUCCESS_STEP)
            else:
                record["failure"] = record.get("failure", 0) + 1
                record["confidence"] = max(
                    CONFIDENCE_FLOOR,
                    record["confidence"] - FAILURE_STEP)
            if note:
                record["note"] = str(note)[:500]
            record["updated"] = _stamp()
            self._outcome_log.append({
                "at": _now(), "stamp": _stamp(),
                "capability": name, "success": bool(success)})
            del self._outcome_log[:-MAX_OUTCOME_LOG]
            self._save_locked()
            return record["confidence"]

    def explain_capability(self, name):
        """Why confidence is what it is — the evidence, in words."""
        record = self.capability(name)
        if record is None:
            return f"No record of a capability named '{name}'."
        tried = ("never tried" if record.get("never_tried")
                 else "tried")
        return (f"{name}: confidence {record['confidence']:.2f} "
                f"({tried}; {record.get('success', 0)} successes, "
                f"{record.get('failure', 0)} failures)"
                + (f". {record['note']}" if record.get("note") else ""))

    # ------------------------------------------------------------ current state

    def set_activity(self, what, why="", waiting_on=""):
        """What Oracle is doing now, why, and what it waits on."""
        with self._lock:
            if self._activity is not None:
                self._activity_log.append({**self._activity,
                                           "ended": _stamp()})
                del self._activity_log[:-MAX_ACTIVITY_LOG]
            self._activity = {
                "what": str(what)[:500], "why": str(why)[:500],
                "waiting_on": str(waiting_on)[:500],
                "since": _now(), "stamp": _stamp()}
            self._save_locked()
            return dict(self._activity)

    def clear_activity(self):
        """No current activity. The closed one goes to the log."""
        with self._lock:
            if self._activity is not None:
                self._activity_log.append({**self._activity,
                                           "ended": _stamp()})
                del self._activity_log[:-MAX_ACTIVITY_LOG]
                self._activity = None
                self._save_locked()

    def activity(self):
        """The current activity, or None when idle."""
        with self._lock:
            return dict(self._activity) if self._activity else None

    # ------------------------------------------------------------ attention (AST-1)

    def attend(self, target, reason=""):
        """Shift attention to something. The shift is logged, so the
        prediction below is built from Oracle's own history."""
        with self._lock:
            entry = {"target": str(target)[:300], "reason": str(reason)[:300],
                     "at": _now(), "stamp": _stamp()}
            self._attention = {**entry, "since": entry["at"]}
            self._attention_history.append(entry)
            del self._attention_history[:-MAX_ATTENTION_HISTORY]
            self._save_locked()
            return dict(self._attention)

    def attention(self):
        """What Oracle is attending to right now, or None."""
        with self._lock:
            return dict(self._attention) if self._attention else None

    def predict_next_attention(self):
        """Predict what Oracle will attend to next (AST-1). Built
        from its own attention history: the most frequent recent
        target wins, and its share of recent shifts is the
        confidence. The latest workspace kinds are named as a
        competing candidate. This is a guess from history, labelled
        as one — not a claim about what will happen."""
        with self._lock:
            history = list(self._attention_history)
            kinds = list(self._workspace_kinds)
        recent = history[-10:]
        if not recent:
            return {"predicted": None, "confidence": 0.0,
                    "basis": "No attention history yet — nothing to predict from."}
        counts = Counter(e["target"] for e in recent)
        target, count = counts.most_common(1)[0]
        confidence = count / len(recent)
        current = self._attention["target"] if self._attention else None
        basis = (f"'{target}' was the attention target in {count} of the "
                 f"last {len(recent)} shifts.")
        if current and target == current:
            basis += " It is also what is attended to now."
        if kinds:
            basis += (" Competing candidate from the workspace: "
                      + ", ".join(kinds[:3]) + ".")
        return {"predicted": target, "confidence": round(confidence, 2),
                "basis": basis}

    def attach_workspace(self, workspace=None):
        """Subscribe to workspace broadcasts so the attention
        prediction can see what kinds are in mind. Read-only:
        the self-model never posts. Safe to call twice."""
        ws = workspace if workspace is not None else _SHARED_WORKSPACE
        self._workspace = ws
        if ws is None:
            return False
        try:
            ws.subscribe("self_model", self._on_broadcast)
        except Exception:
            return False
        return True

    def _on_broadcast(self, snapshot):
        try:
            self._workspace_kinds = [i.get("kind", "") for i in snapshot]
        except Exception:
            pass

    # ------------------------------------------------------------ body (AE-2)

    def update_body(self, readings, source="hardware_monitor"):
        """Feed in a hardware snapshot as interoception. `readings`
        is shaped like hardware_monitor.read_all() on the PC, and
        may also carry "drives" (a list of {"letter","free_gb",
        "total_gb"}) and "camera" (a dict with at least "state").
        Unknown keys are dropped; missing sensors stay None.
        Returns True. Never raises."""
        clean = {}
        try:
            readings = dict(readings or {})
            for key in BODY_KEYS:
                value = readings.get(key)
                if value is None:
                    clean[key] = None
                else:
                    try:
                        clean[key] = float(value)
                    except Exception:
                        clean[key] = str(value)[:200]
            drives = []
            for drive in readings.get("drives") or []:
                try:
                    drives.append({
                        "letter": str(drive.get("letter", "?"))[:2],
                        "free_gb": (None if drive.get("free_gb") is None
                                    else float(drive["free_gb"])),
                        "total_gb": (None if drive.get("total_gb") is None
                                     else float(drive["total_gb"]))})
                except Exception:
                    continue
            clean["drives"] = drives
            camera = readings.get("camera")
            clean["camera"] = dict(camera) if isinstance(camera, dict) else None
            notes = readings.get("notes")
            clean["notes"] = ([str(n)[:300] for n in notes]
                              if isinstance(notes, list) else [])
        except Exception:
            clean = {}
        with self._lock:
            self._body = {"readings": clean, "at": _now(),
                          "stamp": _stamp(), "source": str(source)}
            self._save_locked()
        return True

    def body(self):
        """The latest bodily snapshot, or None if none was ever fed."""
        with self._lock:
            if self._body is None:
                return None
            return {"readings": dict(self._body["readings"]),
                    "at": self._body["at"], "stamp": self._body["stamp"],
                    "source": self._body["source"]}

    def body_status(self):
        """Plain-text bodily report. '—' where a sensor has not
        reported; 'no readings yet' where nothing ever has."""
        snapshot = self.body()
        if snapshot is None:
            return ("Body: no hardware readings yet — the hardware "
                    "monitor has not reported. (On the PC, "
                    "hardware_monitor.read_all() feeds this.)")
        r = snapshot["readings"]
        lines = [f"Body (as of {snapshot['stamp']}, via {snapshot['source']}):"]
        lines.append(f"- CPU: {_fmt(r.get('cpu_temp_c'), ' °C')} at "
                     f"{_fmt(r.get('cpu_util_pct'), '%')} load"
                     + (f", {_fmt(r.get('cpu_clock_mhz'), ' MHz')}"
                        if r.get("cpu_clock_mhz") is not None else ""))
        lines.append(f"- GPU ({_dash(r.get('gpu_name'))}): "
                     f"{_fmt(r.get('gpu_temp_c'), ' °C')} at "
                     f"{_fmt(r.get('gpu_util_pct'), '%')} load"
                     + (f", fan {_fmt(r.get('gpu_fan_pct'), '%')}"
                        if r.get("gpu_fan_pct") is not None else ""))
        lines.append(f"- RAM: {_fmt(r.get('ram_util_pct'), '%')} used"
                     + (f" ({_fmt(r.get('ram_used_gb'), ' GB', 1)} of "
                        f"{_fmt(r.get('ram_total_gb'), ' GB', 1)})"
                        if r.get("ram_total_gb") is not None else ""))
        if r.get("pump_speed_rpm") is not None:
            lines.append(f"- AIO pump: {_fmt(r.get('pump_speed_rpm'), ' RPM')}"
                         + (f", liquid {_fmt(r.get('liquid_temp_c'), ' °C')}"
                            if r.get("liquid_temp_c") is not None else ""))
        for drive in r.get("drives") or []:
            lines.append(f"- Drive {drive['letter']}: "
                         f"{_fmt(drive.get('free_gb'), ' GB', 1)} free of "
                         f"{_fmt(drive.get('total_gb'), ' GB', 1)}")
        camera = r.get("camera")
        if camera:
            lines.append("- Camera: " + str(camera.get("state", "?"))[:200])
        lines.append(f"- Network ({_dash(r.get('net_adapter'))}): "
                     f"down {_fmt(r.get('net_down_mbps'), ' Mbps', 1)}, "
                     f"up {_fmt(r.get('net_up_mbps'), ' Mbps', 1)}")
        for note in r.get("notes") or []:
            lines.append(f"- Note: {note}")
        return "\n".join(lines)

    # ------------------------------------------------------------ summary & report

    def daily_summary(self):
        """The 'What are you thinking?' report, built from stored
        state so it agrees with the logs. Plain text, for the
        brain's prompt and the GUI view."""
        today = datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            outcomes_today = [o for o in self._outcome_log
                              if datetime.fromtimestamp(o["at"]).strftime("%Y-%m-%d") == today]
        lines = [f"Self-summary for {today}:"]
        activity = self.activity()
        if activity:
            lines.append(f"- Doing now: {activity['what']}"
                         + (f" — {activity['why']}" if activity["why"] else "")
                         + (f" (waiting on: {activity['waiting_on']})"
                            if activity["waiting_on"] else ""))
        else:
            lines.append("- Doing now: nothing in particular (idle).")
        attention = self.attention()
        if attention:
            lines.append(f"- Attending to: {attention['target']}"
                         + (f" ({attention['reason']})"
                            if attention["reason"] else ""))
        prediction = self.predict_next_attention()
        if prediction["predicted"]:
            lines.append(f"- Likely to attend to next: {prediction['predicted']} "
                         f"(confidence {prediction['confidence']:.2f})")
        caps = sorted(self._capabilities.items(),
                      key=lambda kv: kv[1]["confidence"], reverse=True)
        if caps:
            strongest = ", ".join(
                f"{name} ({rec['confidence']:.2f})" for name, rec in caps[:3])
            weakest = caps[-1]
            lines.append(f"- Strongest capabilities: {strongest}.")
            lines.append(f"- Weakest: {weakest[0]} "
                         f"({weakest[1]['confidence']:.2f})"
                         + (" — never tried" if weakest[1].get("never_tried") else "")
                         + (f" — {weakest[1]['note']}" if weakest[1].get("note") else ""))
        wins = sum(1 for o in outcomes_today if o["success"])
        losses = len(outcomes_today) - wins
        lines.append(f"- Outcomes today: {wins} successes, {losses} failures.")
        lines.append(self.body_status())
        return "\n".join(lines)

    def describe(self):
        """Full self-report: state, attention, capabilities, body.
        The brain reads this when Lorenza asks Oracle about itself."""
        lines = ["Self-model:"]
        activity = self.activity()
        lines.append("- Activity: " + (activity["what"] if activity
                                        else "idle"))
        attention = self.attention()
        lines.append("- Attention: " + (attention["target"] if attention
                                        else "nothing in particular"))
        lines.append("- Capabilities:")
        for name, rec in sorted(self._capabilities.items(),
                                key=lambda kv: kv[1]["confidence"],
                                reverse=True):
            tried = "never tried" if rec.get("never_tried") else (
                f"{rec.get('success', 0)} ok / {rec.get('failure', 0)} failed")
            lines.append(f"  - {name}: {rec['confidence']:.2f} ({tried})")
        lines.append(self.body_status())
        return "\n".join(lines)

    # ------------------------------------------------------------ persistence

    def _save_locked(self):
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps({
                "capabilities": self._capabilities,
                "activity": self._activity,
                "activity_log": self._activity_log,
                "attention": self._attention,
                "attention_history": self._attention_history,
                "body": self._body,
                "outcome_log": self._outcome_log,
            }, indent=2), encoding="utf-8")
        except Exception:
            pass  # saving must never break the agent

    def _load(self):
        self._capabilities = {
            name: {"confidence": conf, "success": 0, "failure": 0,
                   "never_tried": never, "note": note, "updated": ""}
            for name, (conf, never, note) in SEEDED_CAPABILITIES.items()}
        try:
            if not self.state_file.exists():
                return
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if isinstance(data.get("capabilities"), dict):
                for name, rec in data["capabilities"].items():
                    if isinstance(rec, dict) and "confidence" in rec:
                        merged = {"confidence": 0.5, "success": 0,
                                  "failure": 0, "never_tried": False,
                                  "note": "", "updated": ""}
                        merged.update(rec)
                        merged["confidence"] = max(
                            0.0, min(1.0, float(merged["confidence"])))
                        self._capabilities[str(name)] = merged
            if isinstance(data.get("activity"), dict):
                self._activity = data["activity"]
            if isinstance(data.get("activity_log"), list):
                self._activity_log = data["activity_log"][-MAX_ACTIVITY_LOG:]
            if isinstance(data.get("attention"), dict):
                self._attention = data["attention"]
            if isinstance(data.get("attention_history"), list):
                self._attention_history = (
                    data["attention_history"][-MAX_ATTENTION_HISTORY:])
            if isinstance(data.get("body"), dict):
                self._body = data["body"]
            if isinstance(data.get("outcome_log"), list):
                self._outcome_log = data["outcome_log"][-MAX_OUTCOME_LOG:]
        except Exception:
            # Corrupt state starts from the seeds. The model is
            # rebuilt from live evidence; nothing else depends on it.
            self._activity = None
            self._activity_log = []
            self._attention = None
            self._attention_history = []
            self._body = None
            self._outcome_log = []


# One shared self-model per process. agent.py (integration step)
# will import this and hand it to the modules that need it.
SELF_MODEL = SelfModel()
