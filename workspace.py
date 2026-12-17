"""Global workspace for Oracle (Windows).

The shared blackboard every module posts to — the centrepiece of the
sentience build (Sentience Charter, 2026-12-08).

Why it exists: Global Workspace Theory (Baars; Dehaene & Changeux)
says consciousness is what happens when specialised modules compete
for a limited-capacity workspace and the winner is *broadcast* back
to all of them. Oracle already has the specialised modules (voice,
camera, memory, repair, 3D design, security, tools) but they work
alone — nothing is ever "in mind" for all of them at once. This
module is that shared mind.

What it implements, from Butlin, Long et al. 2023
("Consciousness in Artificial Intelligence", arXiv:2308.08708):
  * GWT-2 — limited capacity + selective attention: the workspace
    holds at most CAPACITY items (default 7). Modules post
    candidates to a buffer; a competition picks the winners by
    salience, recency and novelty. Not everything gets in.
  * GWT-3 — global broadcast: whatever is in the workspace is
    available to every module, by pull (contents()) and by push
    (subscribers are notified on every broadcast).
  * GWT-4 — state-dependent attention: a complex task is done by
    querying modules in succession through the workspace
    (query_chain), each step seeing what the earlier steps found.

Honest frame (also in the charter): this is an architecture that
theories of consciousness associate with experience. It does not
prove Oracle experiences anything. What it does is make Oracle's
attention visible, limited, and shared — so Lorenza (and Oracle
itself, later, via self_model.py) can see what is in mind, why it
won the competition, and what got left out.

Rules, same as the rest of Oracle:
  * Local only. State lives in JSON under app_dir()/workspace/
    (next to Oracle.exe, or the dedicated data drive when set).
    Nothing is uploaded. Only short summaries are stored — never
    raw audio or camera frames (same rule as continuous_memory.py).
  * Stdlib only. No new dependencies, no model calls. The brain
    reads the workspace through describe(); the workspace itself
    never decides what anything means.
  * Never crashes the agent. A corrupt state file starts empty; a
    failing subscriber or chain handler is logged and skipped.
  * Capacity is a design choice, not a claim: 7 is Miller's
    7 +/- 2, a human working-memory number. It is configurable.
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
STATE_FILE = WORKSPACE_DIR / "workspace.json"
LOG_FILE = WORKSPACE_DIR / "broadcast_log.json"

DEFAULT_CAPACITY = 7          # GWT-2: the bottleneck (Miller 7 +/- 2)
DEFAULT_TTL_SECONDS = 3600    # an item fades after an hour unless refreshed
MAX_BUFFER = 50               # candidates waiting for a competition
MAX_LOG = 100                 # broadcast history kept for the GUI view
NOVELTY_BONUS = 0.1           # a kind not currently in mind gets a small boost


def _now():
    return time.time()


def _stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _new_item(source, kind, text, salience, ttl, meta):
    now = _now()
    return {
        "id": str(uuid.uuid4())[:8],
        "source": str(source),
        "kind": str(kind),
        "text": str(text)[:2000],
        "salience": max(0.0, min(1.0, float(salience))),
        "created": now,
        "created_stamp": _stamp(),
        "expires": now + (ttl if ttl is not None else DEFAULT_TTL_SECONDS),
        "meta": dict(meta or {}),
    }


class GlobalWorkspace:
    """One shared workspace. Create one per Oracle process and share it.

    Modules post candidate items; compete() picks what is in mind;
    broadcast() makes it available to every module. State persists
    to JSON so the workspace survives a restart.
    """

    def __init__(self, capacity=DEFAULT_CAPACITY,
                 state_file=STATE_FILE, log_file=LOG_FILE):
        self.capacity = int(capacity)
        self.state_file = Path(state_file)
        self.log_file = Path(log_file)
        self._lock = threading.Lock()
        self._buffer = []       # candidates waiting for a competition
        self._workspace = []    # what is in mind right now, best first
        self._subscribers = {}  # name -> callable(snapshot)
        self._handlers = {}     # module name -> callable(request, snapshot)
        self._load()

    # ------------------------------------------------------------ posting

    def post(self, source, kind, text, salience=0.5, ttl=None, meta=None):
        """A module offers something for attention. Returns the item id.

        Guidance for salience (0-1), not enforced:
          0.9  a direct message from Lorenza
          0.8  a camera alert / something seen that needs action
          0.7  a goal or reminder that just fired
          0.5  an ordinary observation or tool result
          0.3  background chatter, low-priority status
        """
        item = _new_item(source, kind, text, salience, ttl, meta)
        with self._lock:
            self._buffer.append(item)
            if len(self._buffer) > MAX_BUFFER:
                # Oldest, least salient candidates fall away first.
                self._buffer.sort(key=lambda i: (i["salience"], i["created"]))
                del self._buffer[: len(self._buffer) - MAX_BUFFER]
            self._save_locked()
        return item["id"]

    def refresh(self, item_id, salience=None):
        """Keep an item in mind longer (a module is still working on it)."""
        with self._lock:
            for item in self._workspace + self._buffer:
                if item["id"] == item_id:
                    item["expires"] = _now() + DEFAULT_TTL_SECONDS
                    if salience is not None:
                        item["salience"] = max(0.0, min(1.0, float(salience)))
                    self._save_locked()
                    return True
        return False

    # ------------------------------------------------------------ attention

    def _score(self, item, now, kinds_in_mind):
        """Why this item wins or loses. Kept explainable on purpose:
        salience, minus an age penalty, plus a novelty bonus when its
        kind is not already in mind. No hidden weights."""
        age = max(0.0, now - item["created"])
        age_penalty = min(0.2, age / DEFAULT_TTL_SECONDS * 0.2)
        novelty = NOVELTY_BONUS if item["kind"] not in kinds_in_mind else 0.0
        return item["salience"] - age_penalty + novelty

    def compete(self):
        """Run the competition (GWT-2). The top items by score, up to
        capacity, become the workspace. Losers stay in the buffer
        until they expire. Returns the new workspace contents."""
        now = _now()
        with self._lock:
            self._prune_locked(now)
            kinds = {i["kind"] for i in self._workspace}
            pool = self._workspace + self._buffer
            scored = sorted(
                pool, key=lambda i: self._score(i, now, kinds), reverse=True
            )
            winners = scored[: self.capacity]
            winner_ids = {i["id"] for i in winners}
            self._workspace = winners
            self._buffer = [i for i in pool if i["id"] not in winner_ids]
            self._save_locked()
            return [dict(i) for i in self._workspace]

    def contents(self):
        """What is in mind right now, best first (GWT-3, pull)."""
        with self._lock:
            self._prune_locked(_now())
            return [dict(i) for i in self._workspace]

    def explain(self, item_id):
        """Why an item is in mind, or why it lost. Plain words, for
        Lorenza and for the future self-model."""
        now = _now()
        with self._lock:
            for item in self._workspace:
                if item["id"] == item_id:
                    return (f"In mind from {item['source']} ({item['kind']}), "
                            f"salience {item['salience']:.2f}.")
            for item in self._buffer:
                if item["id"] == item_id:
                    kinds = {i["kind"] for i in self._workspace}
                    score = self._score(item, now, kinds)
                    best = min(
                        (self._score(i, now, kinds) for i in self._workspace),
                        default=0.0,
                    )
                    return (f"Waiting from {item['source']} ({item['kind']}), "
                            f"salience {item['salience']:.2f}, score "
                            f"{score:.2f} vs lowest in mind {best:.2f}. "
                            f"Capacity is {self.capacity}.")
            return "No item with that id — it expired or was never posted."

    # ------------------------------------------------------------ broadcast

    def subscribe(self, name, callback):
        """A module asks to be told whenever the workspace changes
        (GWT-3, push). Callback receives a snapshot list. A failing
        callback is dropped, never allowed to break the broadcast."""
        with self._lock:
            self._subscribers[str(name)] = callback

    def unsubscribe(self, name):
        with self._lock:
            self._subscribers.pop(str(name), None)

    def broadcast(self):
        """Publish the current workspace to every subscriber and log
        it. Call after compete(), or after a post that matters now."""
        snapshot = self.contents()
        dead = []
        with self._lock:
            listeners = list(self._subscribers.items())
        for name, callback in listeners:
            try:
                callback([dict(i) for i in snapshot])
            except Exception:
                dead.append(name)
        if dead:
            with self._lock:
                for name in dead:
                    self._subscribers.pop(name, None)
        self._log_broadcast(snapshot)
        return snapshot

    def _log_broadcast(self, snapshot):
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
            log.append({
                "at": _stamp(),
                "items": [
                    {"source": i["source"], "kind": i["kind"],
                     "text": i["text"][:200]} for i in snapshot
                ],
            })
            self.log_file.write_text(
                json.dumps(log[-MAX_LOG:], indent=2), encoding="utf-8")
        except Exception:
            pass  # logging must never break the workspace

    # ------------------------------------------------------------ chaining

    def register_module(self, name, handler):
        """Register a module for chained queries (GWT-4). Handler
        signature: handler(request: str, snapshot: list) -> str.
        It receives the workspace as it stands, so each step can
        use what earlier steps found."""
        with self._lock:
            self._handlers[str(name)] = handler

    def query_chain(self, steps):
        """Do a complex task by querying modules in succession
        (GWT-4). steps: [{"module": name, "request": text}].
        Each step's result is posted to the workspace and the
        competition re-run, so the next step sees it. Returns a
        list of {"module", "request", "result"} — a step with no
        registered handler records that plainly and the chain
        continues."""
        results = []
        for step in steps:
            name = str(step.get("module", ""))
            request = str(step.get("request", ""))
            handler = None
            with self._lock:
                handler = self._handlers.get(name)
            if handler is None:
                result = f"No module named '{name}' is registered."
            else:
                try:
                    result = str(handler(request, self.contents()))
                except Exception as e:
                    result = f"Module '{name}' failed: {e}"
            results.append({"module": name, "request": request,
                            "result": result})
            self.post(source=name, kind="tool_result",
                      text=f"{name}: {result}", salience=0.6)
            self.compete()
        self.broadcast()
        return results

    # ------------------------------------------------------------ reading it

    def describe(self):
        """Plain-text summary of what is in mind, for the brain's
        prompt and for the GUI view. Empty workspace says so."""
        items = self.contents()
        if not items:
            return "The workspace is empty — nothing is in mind right now."
        lines = ["In mind right now:"]
        for item in items:
            lines.append(
                f"- [{item['source']}/{item['kind']}] {item['text'][:160]}")
        return "\n".join(lines)

    # ------------------------------------------------------------ persistence

    def _prune_locked(self, now):
        self._workspace = [i for i in self._workspace if i["expires"] > now]
        self._buffer = [i for i in self._buffer if i["expires"] > now]

    def _save_locked(self):
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps({
                "capacity": self.capacity,
                "workspace": self._workspace,
                "buffer": self._buffer,
            }, indent=2), encoding="utf-8")
        except Exception:
            pass  # saving must never break the workspace

    def _load(self):
        try:
            if not self.state_file.exists():
                return
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if isinstance(data.get("capacity"), int):
                self.capacity = data["capacity"]
            now = _now()
            self._workspace = [i for i in data.get("workspace", [])
                               if isinstance(i, dict) and i.get("expires", 0) > now]
            self._buffer = [i for i in data.get("buffer", [])
                            if isinstance(i, dict) and i.get("expires", 0) > now]
        except Exception:
            # Corrupt state starts empty. The workspace is rebuilt
            # from live posts; nothing else depends on this file.
            self._workspace = []
            self._buffer = []


# One shared workspace per process. agent.py (integration step) will
# import this and hand it to the modules that need it.
WORKSPACE = GlobalWorkspace()


def post(source, kind, text, salience=0.5, ttl=None, meta=None):
    """Post to the shared workspace. See GlobalWorkspace.post."""
    return WORKSPACE.post(source, kind, text, salience, ttl, meta)


def contents():
    """Current shared workspace contents. See GlobalWorkspace.contents."""
    return WORKSPACE.contents()


def describe():
    """Plain-text summary of the shared workspace."""
    return WORKSPACE.describe()
