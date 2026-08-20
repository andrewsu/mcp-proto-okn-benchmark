import json

from okn_benchmark import paths
from okn_benchmark.rescore import rescore
from okn_benchmark.score import compare

CONDITION = "mcp-okn-all-tools__kg-not-named"


def build(
    root,
    *,
    question="spoke-okn_hard",
    truth_rows,
    answers,
    stored_f1=0.9,
    stored_metrics=None,
    truth_json=True,
    condition=CONDITION,
):
    """Lay out a runs tree the way `run` leaves one, with a stale score."""
    # `server_time_s` lives in metrics, and timing.server_s is derived from it —
    # so carrying metrics over verbatim is what preserves server time.
    metrics = stored_metrics or {
        "queries_run": 9,
        "tool_calls": {"query": 9},
        "server_time_s": 6.0,
    }
    attempts = [
        {
            "index": i,
            "exact": False,
            "f1": stored_f1,
            "error": None,
            "metrics": metrics,
            "timing": {"wall_s": 85.0, "server_s": 6.0, "agent_s": 79.0},
        }
        for i in range(1, len(answers) + 1)
    ]
    payload = {
        "meta": {
            "condition": condition,
            "level": "C",
            "kg_hint": "none",
            "server": "mcp-okn",
            "repeat": len(answers),
            "scoring": {"precision_digits": 6, "numeric_rel_tol": 1e-4},
        },
        "summary": {"n": 1, "exact": 0},
        "questions": [
            {
                "id": question,
                "tier": "hard",
                "tags": ["spoke-okn"],
                "skipped": False,
                "error": None,
                "runs": len(answers),
                "exact_count": 0,
                "comparison": {"normalized": {"f1": stored_f1}},
                "timing": {"reference_s": 0.6},
                "attempts": attempts,
            }
        ],
    }
    out = paths.condition_json(root, condition)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload), encoding="utf-8")

    qdir = paths.question_dir(root, question)
    qdir.mkdir(parents=True, exist_ok=True)
    if truth_json:
        paths.ground_truth_json(root, question).write_text(
            json.dumps({"rows": truth_rows, "endpoint": "x", "engine": "QLever"}),
            encoding="utf-8",
        )
    header = ",".join(truth_rows[0])
    body = "\n".join(",".join(str(r[k]) for k in truth_rows[0]) for r in truth_rows)
    paths.ground_truth_csv(root, question).write_text(
        f"{header}\n{body}\n", encoding="utf-8"
    )

    for i, text in enumerate(answers, start=1):
        a = paths.attempt_dir(root, question, condition, i)
        a.mkdir(parents=True, exist_ok=True)
        (a / paths.ANSWER_CSV).write_text(text, encoding="utf-8")
    return root


# The live case: mcp-proto-okn printed 4 significant figures where the answer
# key carries 6, and one value fell outside the tolerance as first sized.
TRUTH = [{"county": "Starr", "ratio": 0.421647}]
ROUNDED = "county,ratio\nStarr,0.4216\n"


def test_a_corrected_tolerance_turns_a_stale_miss_into_a_pass(tmp_path):
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    report = rescore(tmp_path)

    assert report.conditions == 1
    assert report.questions == 1
    assert report.attempts == 1
    assert [str(c) for c in report.changes] == [
        f"{CONDITION} · spoke-okn_hard: f1=0.9000 -> f1=1.0000"
    ]

    stored = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )
    assert stored["questions"][0]["exact_count"] == 1
    assert stored["summary"]["exact"] == 1


def test_result_json_is_rewritten_too(tmp_path):
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    rescore(tmp_path)
    result = json.loads(
        (
            paths.cell_dir(tmp_path, "spoke-okn_hard", CONDITION) / paths.RESULT_JSON
        ).read_text(encoding="utf-8")
    )
    assert result["exact_count"] == 1
    assert result["comparison"]["normalized"]["exact"] is True


def test_timings_and_tool_counts_are_carried_over_untouched(tmp_path):
    # Re-scoring re-judges; it does not re-measure. Recomputing timing here
    # would silently invent numbers no episode produced.
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    rescore(tmp_path)
    q = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )["questions"][0]
    assert q["timing"]["wall_s"] == 85.0
    assert q["timing"]["server_s"] == 6.0
    assert q["timing"]["reference_s"] == 0.6
    assert q["metrics"]["tool_calls"] == {"query": 9}


def test_the_scoring_block_moves_with_the_numbers(tmp_path):
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    rescore(tmp_path)
    meta = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )["meta"]
    # Otherwise the tree claims numbers were produced by a scorer that did not
    # produce them.
    assert meta["scoring"]["numeric_rel_tol"] == 5e-4


def test_an_unchanged_score_reports_no_change(tmp_path):
    build(
        tmp_path,
        truth_rows=TRUTH,
        answers=["county,ratio\nStarr,0.421647\n"],
        stored_f1=1.0,
    )
    report = rescore(tmp_path)
    assert report.changes == []


def test_every_attempt_is_rescored_under_repeats(tmp_path):
    build(
        tmp_path,
        truth_rows=TRUTH,
        answers=[ROUNDED, "county,ratio\nWrong,9.9\n", ROUNDED],
    )
    report = rescore(tmp_path)
    assert report.attempts == 3
    q = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )["questions"][0]
    assert q["exact_count"] == 2
    assert q["runs"] == 3
    assert q["flaky"] is True


def test_a_missing_answer_csv_scores_as_no_submission(tmp_path):
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    (
        paths.attempt_dir(tmp_path, "spoke-okn_hard", CONDITION, 1) / paths.ANSWER_CSV
    ).unlink()
    rescore(tmp_path)
    q = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )["questions"][0]
    assert q["exact_count"] == 0


def test_ground_truth_falls_back_to_the_csv(tmp_path):
    # A tree written before ground_truth.json existed must still re-score.
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED], truth_json=False)
    report = rescore(tmp_path)
    assert len(report.changes) == 1


def test_a_question_without_ground_truth_is_left_alone(tmp_path):
    # Re-scoring against nothing would turn a missing file into a wall of
    # false failures, which reads exactly like a real regression.
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED], truth_json=False)
    paths.ground_truth_csv(tmp_path, "spoke-okn_hard").unlink()
    report = rescore(tmp_path)
    assert report.without_truth == ["spoke-okn_hard"]
    assert report.changes == []


def test_summaries_are_regenerated(tmp_path):
    from okn_benchmark.report import write_summaries

    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    rescore(tmp_path)
    write_summaries(tmp_path)
    assert paths.run_summary_csv(tmp_path).is_file()
    assert "1.0" in paths.run_summary_csv(tmp_path).read_text(encoding="utf-8")


def test_rescoring_is_idempotent(tmp_path):
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    rescore(tmp_path)
    first = paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    second_report = rescore(tmp_path)
    assert second_report.changes == []
    assert (
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8") == first
    )


def test_rescore_matches_scoring_the_files_directly(tmp_path):
    # The whole premise: re-scoring on disk gives what compare() gives.
    build(tmp_path, truth_rows=TRUTH, answers=[ROUNDED])
    rescore(tmp_path)
    direct = compare(TRUTH, [{"county": "Starr", "ratio": "0.4216"}])
    stored = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )["questions"][0]["comparison"]
    assert stored["normalized"]["exact"] == direct.normalized.exact
    assert stored["cells_snapped"] == direct.cells_snapped


def test_a_blocked_episode_shows_up_as_a_change(tmp_path):
    # Regression: the before/after label was keyed on `runs`, which a blocked
    # episode does not move — so excluding one reported "no scores changed",
    # hiding exactly the correction the pass had just made.
    build(
        tmp_path,
        truth_rows=TRUTH,
        answers=[ROUNDED, ROUNDED],
        stored_f1=1.0,
    )
    # Rewrite attempt 2 as an episode that never reached the tools.
    a2 = paths.attempt_dir(tmp_path, "spoke-okn_hard", CONDITION, 2)
    (a2 / paths.ANSWER_CSV).unlink()
    payload = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )
    q = payload["questions"][0]
    q["runs"] = 2
    q["exact_count"] = 1
    q["attempts"][1]["metrics"] = {
        "total_calls": 0,
        "submitted": False,
        "blocked": True,
        "startup_error": "UpstreamError: could not reach http",
    }
    paths.condition_json(tmp_path, CONDITION).write_text(
        json.dumps(payload), encoding="utf-8"
    )

    report = rescore(tmp_path)
    assert len(report.changes) == 1
    line = str(report.changes[0])
    assert "1/1 exact" in line
    assert "1 blocked" in line

    stored = json.loads(
        paths.condition_json(tmp_path, CONDITION).read_text(encoding="utf-8")
    )["questions"][0]
    assert stored["attempted"] == 1
    assert stored["blocked"] == 1
    assert stored["exact_rate"] == 1.0
    assert stored["blocked_reason"] == "UpstreamError: could not reach http"


def test_an_f1_only_movement_is_reported(tmp_path):
    # A scorer change can move partial credit without flipping any pass into a
    # fail. The label was once the exact count alone under repeats, so rescore
    # printed "no scores changed" while a reported mean F1 had in fact shifted.
    from okn_benchmark.rescore import _label

    before = {"runs": 3, "attempted": 3, "exact_count": 2, "f1": 0.8756}
    after = {"runs": 3, "attempted": 3, "exact_count": 2, "f1": 0.8722}
    assert _label(before) != _label(after), "an F1-only change must be visible"
    assert "2/3 exact" in _label(before)


def test_an_unchanged_f1_still_reads_as_no_change(tmp_path):
    from okn_benchmark.rescore import _label

    q = {"runs": 3, "attempted": 3, "exact_count": 2, "f1": 0.6667}
    assert _label(q) == _label(dict(q))
