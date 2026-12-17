"""The evidence a kill-matrix row records, read as typed items."""
from langadapter import mutation as ev


def test_a_row_without_evidence_reads_as_none():
    assert ev.evidence_of({"id": "m", "status": "killed"}) == ()


def test_a_verification_reads_back_as_recorded():
    verification = ev.Verification(
        verdict=ev.CORRECTED, clock=False,
        recorded=ev.NativeRecord("KILLED", "NORMAL"),
        attempts=(None, ev.NativeRecord("SURVIVED", "NORMAL", reported=True)),
        replaced=True)
    row = {"id": "m", "status": "survived",
           "verification": verification.to_dict()}
    assert ev.evidence_of(row) == (verification,)
    assert row["verification"]["attempts"][0] is None
    assert "output" not in row["verification"]["recorded"]


def test_a_kept_output_is_part_of_the_record():
    record = ev.NativeRecord("KILLED", "NORMAL", output="Segmentation fault")
    assert record.to_dict()["output"] == "Segmentation fault"
    assert ev.NativeRecord.from_dict(record.to_dict()) == record


def test_a_file_attribution_names_the_files_that_kill_alone():
    row = {"id": "m", "status": "killed",
           "killers": ["test_a.py::per_file_adjudication"],
           "adjudication": {"outcome": ev.ATTRIBUTED,
                            "files": {"test_b.py": False, "test_a.py": True,
                                      "test_c.py": None}}}
    (attribution,) = ev.evidence_of(row)
    assert attribution.files == ("test_a.py",)
    assert attribution.verdicts == (("test_a.py", True), ("test_b.py", False),
                                    ("test_c.py", None))
    assert ev.FileAttribution.from_dict(attribution.to_dict()) == attribution


def test_the_timeout_readings_of_the_journal():
    named = {"id": "m", "status": "killed",
             "pre_attribution_status": "timeout",
             "timeout_evidence": ev.NAMED_KILLER,
             "killers": ["t.py::test_a", "t.py::test_b"]}
    hang = {"id": "m", "status": "timeout", "timeout_evidence": ev.HANG,
            "killers": ["t.py::test_slow"], "killer": "t.py::test_slow"}
    cumulative = {"id": "m", "status": "timeout",
                  "timeout_evidence": ev.CUMULATIVE}
    assert ev.evidence_of(named) == (ev.TimeoutEvidence(
        ev.NAMED_KILLER, ("t.py::test_a", "t.py::test_b"), "timeout"),)
    assert ev.evidence_of(hang) == (ev.TimeoutEvidence(
        ev.HANG, ("t.py::test_slow",), "timeout"),)
    assert ev.evidence_of(cumulative) == (ev.TimeoutEvidence(
        ev.CUMULATIVE, (), "timeout"),)


def test_the_methods_read_in_the_order_they_apply():
    row = {"id": "m", "status": "survived",
           "adjudication": {"outcome": ev.POOL_CONTEXT,
                            "files": {"a.py": False, "b.py": False}},
           "verification": {"verdict": ev.UNRESOLVED, "clock": False,
                            "recorded": {"test_outcome": "KILLED"},
                            "attempts": [None, None], "replaced": False}}
    assert [item.kind for item in ev.evidence_of(row)] == [
        "verification", "file_attribution"]


def test_a_crash_observation_reads_as_what_it_is():
    row = {"id": "m", "status": "killed",
           "active_at_end": "t.py::test_crash"}
    assert ev.evidence_of(row) == (ev.CrashObservation("t.py::test_crash"),)
    assert ev.CrashObservation.kind == "crash_observation"
