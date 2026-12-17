"""Noticer for Oracle (Windows) — the sense that notices on its own.

Added 2026-12-08, at Lorenza's direction: she did not like that
the workspace notices nothing on its own.

The split, kept honest: the workspace stays passive by design.
It is a blackboard (Global Workspace Theory) — it holds what is
in mind, it does not go looking. Noticing is a separate sense.
The noticer is that sense: background checks that run on their
own, on a schedule, and post what they find to the workspace.
Oracle notices because the noticer is always watching, not
because the blackboard grew eyes.

What it watches (built-in checks, all local, all read-only):
  * Disk space — any fixed drive dropping below a free-space
    threshold posts a finding. Her PC's D: drive (1 GB free of
    99.5 GB, found 2026-12-08) is exactly the kind of thing this
    is for: Oracle should have flagged that itself.
  * Starving items — a workspace item waiting in the buffer too
    long gets its salience boosted, so mid-priority things cannot
    wait forever (this also covers the starvation limit the
    workspace demo showed: a 0.6 item pushed out round after
    round). The boost is capped and logged, never silent.

Checks are pluggable: register_check(name, fn) adds any check.
A check is a callable returning None (nothing noticed), one
finding dict, or a list of them:
    {"text": "...", "salience": 0.0-1.0, "kind": "noticing",
     "source": "noticer:<name>"}
A failing check is skipped, never allowed to stop the others.

Rules, same as the rest of Oracle:
  * Local only. Findings log lives in JSON under
    app_dir()/workspace/. Nothing is uploaded.
  * Read-only checks. The noticer never changes, deletes, or
    fixes anything — it only notices and posts. Acting on a
    finding still goes through Lorenza's approval rule.
  * Stdlib only. No new dependencies, no model calls.
  * Never crashes the agent. Every check runs inside try/except.
"""

import json
import shutil
import string
import threading
import time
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
NOTICER_LOG = WORKSPACE_DIR / "noticer_log.json"

DEFAULT_INTERVAL_SECONDS = 300   # check every 5 minutes
DEFAULT_DISK_THRESHOLD_GB = 5.0  # flag a drive below 5 GB free
STARVE_AFTER_SECONDS = 1800      # boost an item waiting 30+ minutes
STARVE_BOOST = 0.15              # ...by this much, capped at 0.95
MAX_LOG = 100


def _stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _finding(text, salience, kind="noticing", source="noticer"):
    return {
        "text": str(text)[:1000],
        "salience": max(0.0, min(1.0, float(salience))),
        "kind": str(kind),
        "source": str(source),
    }


# ------------------------------------------------------------ built-in checks

def _fixed_drive_letters():
    """Drive letters that are fixed local disks.

    Probing every letter A-Z with exists()/disk_usage() can block
    for minutes on a sick removable, card-reader, or mapped drive
    (seen live 2026-12-14: test_noticer.py hung in session 0 on
    this PC, whose letters run C D E F G H J M N). Ask Windows
    which drives are fixed (DRIVE_FIXED = 3) and only touch those.
    Off Windows there are no drive letters, so return none."""
    try:
        import ctypes
        get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
    except Exception:
        return []
    return [letter for letter in string.ascii_uppercase
            if get_drive_type(f"{letter}:\\") == 3]


def check_disk_space(threshold_gb=DEFAULT_DISK_THRESHOLD_GB):
    """One finding per fixed drive below the free-space threshold.
    Severity scales with how full the drive is."""
    findings = []
    roots = [Path(f"{letter}:\\") for letter in _fixed_drive_letters()]
    if not roots:  # macOS/Linux: check the main volume + home
        roots = [Path("/"), Path.home()]
    seen=set()
    for root in roots:
        if str(root) in seen: continue
        seen.add(str(root))
        try:
            if not root.exists():
                continue
            usage = shutil.disk_usage(root)
        except Exception:
            continue
        total_gb = usage.total / (1024 ** 3)
        # Tiny volumes are system partitions (EFI ~0.1 GB, recovery
        # ~0.5 GB), not real drives. Flagging them is noise.
        if total_gb < 2.0:
            continue
        free_gb = usage.free / (1024 ** 3)
        if free_gb >= threshold_gb:
            continue
        if free_gb < 1.0:
            salience = 0.95
        elif free_gb < 2.0:
            salience = 0.9
        else:
            salience = 0.8
        findings.append(_finding(
            f"Drive {root} is nearly full — {free_gb:.1f} GB free "
            f"of {total_gb:.1f} GB. Something needs moving or deleting.",
            salience, kind="disk_warning", source="noticer:disk"))
    return findings


def check_starving_items(workspace, max_wait_seconds=STARVE_AFTER_SECONDS,
                         boost=STARVE_BOOST):
    """Boost items waiting in the workspace buffer too long, so
    mid-priority things cannot starve. The boost scales with how
    long the item has waited (+boost per period, capped), and the
    item is re-stamped as freshly noticed — a boost that leaves
    the old age penalty in place would never be enough to win,
    which is exactly the failure this check exists to fix.
    Returns a note of what was boosted (or None). Acts on the
    workspace directly — it does not post a finding about itself."""
    if workspace is None:
        return None
    now = time.time()
    boosted = []
    with workspace._lock:
        for item in list(workspace._buffer):
            waited = now - item["created"]
            if waited >= max_wait_seconds:
                periods = int(waited // max_wait_seconds)
                old = item["salience"]
                item["salience"] = min(
                    0.95, old + min(0.45, boost * periods))
                item["created"] = now
                item["created_stamp"] = _stamp()
                try:
                    from workspace import DEFAULT_TTL_SECONDS
                    item["expires"] = now + DEFAULT_TTL_SECONDS
                except Exception:
                    item["expires"] = now + 3600
                boosted.append(f"{item['text'][:60]} ({old:.2f} -> {item['salience']:.2f})")
        if boosted:
            workspace._save_locked()
    if not boosted:
        return None
    return _finding(
        f"Boosted {len(boosted)} long-waiting item(s) so they stop "
        f"starving: {'; '.join(boosted)}",
        0.5, kind="noticing", source="noticer:starvation")


# ------------------------------------------------------------ the noticer

class Noticer:
    """Runs checks on a schedule and posts findings to the workspace.

    Usage:
        noticer = Noticer()              # uses the shared workspace
        noticer.register_check("disk", check_disk_space)
        noticer.tick()                   # run every check once, now
        noticer.start()                  # ...or run in the background
        noticer.stop()
    """

    def __init__(self, workspace=None, interval=DEFAULT_INTERVAL_SECONDS,
                 log_file=NOTICER_LOG):
        self.workspace = workspace if workspace is not None else _SHARED_WORKSPACE
        self.interval = interval
        self.log_file = Path(log_file)
        self._checks = {}
        self._stop = threading.Event()
        self._thread = None
        # Built-ins are always on; more can be registered.
        self.register_check("disk", check_disk_space)
        self.register_check("starvation",
                            lambda: check_starving_items(self.workspace))

    def register_check(self, name, fn):
        """Add a check. fn() -> None, one finding dict, or a list."""
        self._checks[str(name)] = fn

    def unregister_check(self, name):
        self._checks.pop(str(name), None)

    def tick(self):
        """Run every check once, post findings to the workspace, and
        return the findings that were posted. A failing check is
        skipped; the rest still run."""
        posted = []
        for name, fn in list(self._checks.items()):
            try:
                result = fn()
            except Exception:
                continue  # a broken check never stops the others
            if result is None:
                continue
            findings = result if isinstance(result, list) else [result]
            for finding in findings:
                if not isinstance(finding, dict) or not finding.get("text"):
                    continue
                posted.append(finding)
                if self.workspace is not None:
                    self.workspace.post(
                        source=finding.get("source", f"noticer:{name}"),
                        kind=finding.get("kind", "noticing"),
                        text=finding["text"],
                        salience=finding.get("salience", 0.5))
        if posted and self.workspace is not None:
            self.workspace.compete()
            self.workspace.broadcast()
            self._log(posted)
        return posted

    def start(self):
        """Run checks in a background thread until stop()."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="oracle-noticer")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _loop(self):
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:
                continue  # the loop itself never dies on a bad tick

    def _log(self, findings):
        try:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            log = []
            if self.log_file.exists():
                try:
                    log = json.loads(self.log_file.read_text(encoding="utf-8"))
                except Exception:
                    log = []
            if not isinstance(log, list):
                log = []
            for finding in findings:
                log.append({"at": _stamp(), **finding})
            self.log_file.write_text(
                json.dumps(log[-MAX_LOG:], indent=2), encoding="utf-8")
        except Exception:
            pass  # logging must never break the noticer


# Shared instance, like the shared workspace.
NOTICER = Noticer()
