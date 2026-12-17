"""Off-PC test for self_model.py — Oracle's model of itself.

Run on this VM (or on the PC, from source):
    python test_self_model.py
Exits 0 when every check passes, 1 on the first failure.
Uses throwaway temp files, so it never touches Oracle's real
self-model state. Needs no PC, no Windows, no network.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from self_model import SelfModel  # noqa: E402
from workspace import GlobalWorkspace  # noqa: E402


def check(name, condition, detail=""):
    if condition:
        print(f"PASS: {name}")
    else:
        print(f"FAIL: {name} {detail}")
        sys.exit(1)


def fresh():
    tmp = Path(tempfile.mkdtemp())
    return SelfModel(state_file=tmp / "self_model.json")


def main():
    # 1. Seeds: known capabilities with honest starting confidence.
    m = fresh()
    caps = m.capabilities()
    check("seeded capabilities exist",
          "voice_reply" in caps and "lip_sync" in caps)
    check("lip_sync starts low (known broken)",
          caps["lip_sync"]["confidence"] < 0.5,
          f"got {caps['lip_sync']['confidence']}")
    check("never-tried capabilities are marked",
          caps["job_application_submit"]["never_tried"] is True)
    check("explain() states the evidence",
          "successes" in m.explain_capability("voice_reply"))
    check("unknown capability is reported plainly",
          "No record" in m.explain_capability("teleportation"))

    # 2. Confidence moves with evidence — up on success, down
    #    (further) on failure, and never leaves its bounds.
    m = fresh()
    before = m.capability("design_3d")["confidence"]
    m.record_outcome("design_3d", success=True)
    after_win = m.capability("design_3d")["confidence"]
    check("a success raises confidence", after_win > before,
          f"{before} -> {after_win}")
    m.record_outcome("design_3d", success=False)
    after_loss = m.capability("design_3d")["confidence"]
    check("a failure lowers confidence more than a win raised it",
          after_loss < before, f"{before} -> {after_win} -> {after_loss}")
    check("evidence counts are kept",
          m.capability("design_3d")["success"] == 1
          and m.capability("design_3d")["failure"] == 1)
    for _ in range(60):
        m.record_outcome("design_3d", success=False)
    check("confidence never drops below the floor",
          m.capability("design_3d")["confidence"] >= 0.05)
    for _ in range(60):
        m.record_outcome("design_3d", success=True)
    check("confidence never rises above the ceiling",
          m.capability("design_3d")["confidence"] <= 0.98)
    check("a first outcome clears never-tried",
          m.record_outcome("brand_new_skill", success=True) is not None
          and m.capability("brand_new_skill")["never_tried"] is False)
    check("an empty capability name is refused",
          m.record_outcome("", success=True) is None)

    # 3. Current state: activity with why and waiting-on, then clear.
    m = fresh()
    check("idle at first", m.activity() is None)
    m.set_activity("answering Lorenza", "voice call in progress",
                   "Lorenza's next word")
    act = m.activity()
    check("activity records what/why/waiting-on",
          act["what"] == "answering Lorenza"
          and act["why"] == "voice call in progress"
          and act["waiting_on"] == "Lorenza's next word")
    m.set_activity("checking email", "inbox sweep")
    check("closing an activity logs it",
          len(m._activity_log) == 1
          and m._activity_log[0]["what"] == "answering Lorenza")
    m.clear_activity()
    check("clearing leaves Oracle idle", m.activity() is None)

    # 4. Attention (AST-1): shift, history, and a prediction with
    #    a stated basis — and no prediction without history.
    m = fresh()
    pred = m.predict_next_attention()
    check("no prediction without attention history",
          pred["predicted"] is None and pred["confidence"] == 0.0)
    m.attend("voice call", "Lorenza is speaking")
    m.attend("camera", "movement in the room")
    m.attend("voice call", "Lorenza asked a question")
    m.attend("voice call", "Lorenza is still speaking")
    check("attention records the current target",
          m.attention()["target"] == "voice call")
    pred = m.predict_next_attention()
    check("prediction picks the most frequent recent target",
          pred["predicted"] == "voice call", f"got {pred}")
    check("prediction carries a confidence and a basis",
          0.0 < pred["confidence"] <= 1.0 and "basis" in pred
          and "voice call" in pred["basis"])

    # 5. Workspace kinds feed the prediction as a competing
    #    candidate (read-only; the model never posts).
    tmp = Path(tempfile.mkdtemp())
    ws = GlobalWorkspace(capacity=7, state_file=tmp / "w.json",
                         log_file=tmp / "l.json")
    m = fresh()
    m.attend("voice call", "talking")
    check("workspace attaches", m.attach_workspace(ws) is True)
    ws.post("camera", "sighting", "someone at the door", salience=0.9)
    ws.compete()
    ws.broadcast()
    pred = m.predict_next_attention()
    check("workspace kinds appear in the prediction basis",
          "sighting" in pred["basis"], f"got {pred['basis']}")
    check("attaching never posts to the workspace",
          len(ws.contents()) == 1)

    # 6. Body (AE-2): no readings yet is honest; fed readings are
    #    reported; missing sensors show as a dash, never invented.
    m = fresh()
    check("body reports honestly with no readings",
          "no hardware readings yet" in m.body_status().lower())
    check("body() is None before any readings", m.body() is None)
    m.update_body({
        "cpu_temp_c": 62.0, "cpu_util_pct": 34.0,
        "gpu_name": "RTX 4080 Super", "gpu_temp_c": 58.0,
        "gpu_util_pct": 12.0, "gpu_fan_pct": 40.0,
        "ram_util_pct": 45.0, "ram_used_gb": 28.8, "ram_total_gb": 64.0,
        "pump_speed_rpm": 2400, "liquid_temp_c": 31.5,
        "drives": [{"letter": "D:", "free_gb": 1.0, "total_gb": 99.5}],
        "camera": {"state": "PIXY at home, facing the chair"},
        "notes": ["CPU temp source: LibreHardwareMonitor"],
    })
    status = m.body_status()
    check("body status reports the fed readings",
          "62" in status and "RTX 4080 Super" in status
          and "1.0 GB free of 99.5" in status)
    check("missing sensors read as a dash, not a guess",
          m.body()["readings"]["gpu_power_w"] is None
          and "—" in m.body_status())
    m.update_body({"cpu_temp_c": 55.0, "soul": "present"})
    check("unknown reading keys are dropped",
          "soul" not in m.body()["readings"]
          and m.body()["readings"]["cpu_temp_c"] == 55.0)

    # 7. Daily summary: built from stored state, consistent with
    #    the logs; describe() covers the whole model.
    m = fresh()
    m.set_activity("reviewing the day", "evening summary")
    m.attend("review", "end of day")
    m.record_outcome("voice_reply", success=True)
    m.record_outcome("lip_sync", success=False)
    summary = m.daily_summary()
    check("summary names the current activity",
          "reviewing the day" in summary)
    check("summary names the weakest capability",
          "lip_sync" in summary)
    check("summary counts today's outcomes",
          "1 successes, 1 failures" in summary)
    check("summary admits the body has no readings",
          "no hardware readings yet" in summary.lower())
    text = m.describe()
    check("describe() covers activity, attention and body",
          "reviewing the day" in text and "review" in text
          and "Body" in text)

    # 8. Persistence: save, fresh instance, the model survives;
    #    a corrupt file starts from the seeds, not a crash.
    tmp = Path(tempfile.mkdtemp())
    state = tmp / "self_model.json"
    m = SelfModel(state_file=state)
    m.record_outcome("repair_help", success=True)
    m.set_activity("soldering help", "Lorenza asked")
    m.attend("repair", "board on the bench")
    m2 = SelfModel(state_file=state)
    check("self-model survives a restart",
          m2.capability("repair_help")["success"] == 1
          and m2.activity()["what"] == "soldering help"
          and m2.attention()["target"] == "repair")
    state.write_text("{not json", encoding="utf-8")
    m3 = SelfModel(state_file=state)
    check("a corrupt state file starts from the seeds",
          "voice_reply" in m3.capabilities()
          and m3.activity() is None)

    print("\nAll self-model checks passed.")


if __name__ == "__main__":
    main()
