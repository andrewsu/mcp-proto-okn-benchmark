import json

from okn_benchmark import paths, reference
from okn_benchmark.reference import ReferenceResult, ReferenceSet, answer_key_digest
from okn_benchmark.rqfile import RqRecord


def rec(rid, sparql="SELECT * WHERE { ?s ?p ?o }"):
    return RqRecord(
        id=rid, path=None, summary="q", tags=["spoke-okn"], sparql=sparql, tier="simple"
    )


def refset(records, rows=None):
    return ReferenceSet(
        endpoint="https://e/sparql",
        engine="QLever",
        results={
            r.id: ReferenceResult(
                id=r.id, ok=True, row_count=1, elapsed_s=2.7, rows=rows or [{"a": "1"}]
            )
            for r in records
        },
        answer_keys={r.id: answer_key_digest(r) for r in records},
    )


# --- staleness -------------------------------------------------------------
#
# Ground truth is only valid for the queries that produced it. Keying the cache
# on the corpus path alone meant editing a query silently reused the old rows,
# scoring every answer against the wrong target -- a failure indistinguishable
# from a model regression.


def test_editing_an_answer_key_invalidates_the_ground_truth():
    before = [rec("a", "SELECT ?x WHERE { ?x a ?y }")]
    after = [rec("a", "SELECT ?x WHERE { ?x a ?y } LIMIT 10")]
    assert refset(before).stale_for(after) == ["a"]


def test_only_the_edited_question_is_invalidated():
    before = [rec("a", "SELECT 1"), rec("b", "SELECT 2")]
    after = [rec("a", "SELECT 1"), rec("b", "SELECT 2 LIMIT 5")]
    assert refset(before).stale_for(after) == ["b"]


def test_a_subset_of_the_corpus_is_not_stale():
    # A whole-corpus fingerprint would never match a subset, so every
    # `--tier` or `--limit` run reported as stale. This is the bug the first
    # verification run hit immediately.
    records = [rec("a"), rec("b")]
    assert refset(records).stale_for([records[0]]) == []


def test_unchanged_answer_keys_are_not_stale():
    records = [rec("a"), rec("b")]
    assert not refset(records).stale_for(records)


def test_editing_only_prose_does_not_invalidate():
    # The summary is the prompt, not the answer key. Rewording it must not
    # force a rebuild -- that is exactly what was just done to spoke-okn_simple.
    records = [rec("a")]
    reworded = [
        RqRecord(
            id="a",
            path=None,
            summary="a much clearer question",
            tags=["spoke-okn"],
            sparql=records[0].sparql,
            tier="simple",
        )
    ]
    assert not refset(records).stale_for(reworded)


def test_adding_a_question_does_not_invalidate_the_others():
    # A new question simply has no ground truth, which is already a skip.
    assert refset([rec("a")]).stale_for([rec("a"), rec("b")]) == []


def test_digest_depends_only_on_the_query():
    # Renaming a file or reordering a corpus must not force a re-query.
    assert answer_key_digest(rec("a", "SELECT 1")) == answer_key_digest(
        rec("renamed", "SELECT 1")
    )


def test_a_set_without_a_fingerprint_is_not_claimed_stale():
    # Older caches predate fingerprinting; treat them as unverifiable rather
    # than wrong, so an upgrade does not hard-fail every existing run.
    rs = refset([rec("a")])
    rs.answer_keys = {}
    assert rs.stale_for([rec("a", "something else entirely")]) == []


# --- self-contained runs ---------------------------------------------------
#
# A results folder that cannot be read without an external, gitignored cache is
# not a record of anything. Ground truth ships with the run, in both forms.


def test_ground_truth_lands_in_the_question_folder(tmp_path):
    records = [rec("a")]
    reference.save_for(refset(records), records, tmp_path)

    # `save_for` owns both filenames and takes the runs *root*. An earlier
    # signature returned a path and was handed one, producing a directory
    # literally named `ground-truth.json`.
    assert paths.ground_truth_csv(tmp_path, "a").is_file()
    assert paths.ground_truth_json(tmp_path, "a").is_file()
    assert not (tmp_path / "ground_truth.json").is_dir()


def test_ground_truth_json_carries_what_a_csv_cannot(tmp_path):
    records = [rec("a")]
    reference.save_for(refset(records), records, tmp_path)
    payload = json.loads(paths.ground_truth_json(tmp_path, "a").read_text())

    assert payload["engine"] == "QLever"
    assert payload["answer_key"] == records[0].sparql
    assert payload["answer_key_digest"]
    assert payload["rows"] == [{"a": "1"}]
    assert payload["row_count"] == 1
    assert payload["elapsed_s"] == 2.7


def test_ground_truth_csv_sits_beside_the_attempts(tmp_path):
    records = [rec("a")]
    reference.save_for(refset(records), records, tmp_path)
    csv_path = paths.ground_truth_csv(tmp_path, "a")
    cell = paths.cell_dir(tmp_path, "a", "sparql-only__kg-not-named")
    # Diffable against any attempt's answer.csv without leaving the folder.
    assert csv_path.parent == cell.parent


def test_ground_truth_csv_round_trips_to_the_same_rows(tmp_path):
    from okn_benchmark.results import parse_csv
    from okn_benchmark.score import compare

    rows = [
        {"placeName": "Zuni Pueblo", "prevalence": 11.8, "population": 6302},
        {"placeName": "Shiprock", "prevalence": 10.2, "population": 8295},
    ]
    records = [rec("a")]
    reference.save_for(refset(records, rows=rows), records, tmp_path)

    written = parse_csv(paths.ground_truth_csv(tmp_path, "a").read_text())
    # Reading our own ground truth back must score a perfect match, or the CSV
    # is not a faithful rendering of what an answer is compared against.
    assert compare(rows, written).strict.exact


def test_csv_uses_the_answer_keys_select_order(tmp_path):
    from okn_benchmark.results import write_csv

    out = write_csv([{"b": "2", "a": "1"}], ["a", "b"], tmp_path / "g.csv")
    assert out.read_text().splitlines()[0] == "a,b"


def test_csv_falls_back_to_key_order_without_vars(tmp_path):
    from okn_benchmark.results import write_csv

    out = write_csv([{"b": "2", "a": "1"}], None, tmp_path / "g.csv")
    assert out.read_text().splitlines()[0] == "b,a"


def test_csv_renders_booleans_and_blanks_the_way_scoring_reads_them(tmp_path):
    from okn_benchmark.results import write_csv

    out = write_csv(
        [{"x": True, "y": False, "z": None}], ["x", "y", "z"], tmp_path / "g.csv"
    )
    assert out.read_text().splitlines()[1] == "true,false,"


def test_csv_quotes_a_value_containing_a_comma(tmp_path):
    from okn_benchmark.results import parse_csv, write_csv

    rows = [{"name": "Do\u00f1a Ana County, NM"}]
    out = write_csv(rows, ["name"], tmp_path / "g.csv")
    assert parse_csv(out.read_text()) == rows


def test_a_question_without_ground_truth_gets_json_but_no_csv(tmp_path):
    # An absent CSV means "no ground truth", not "zero rows".
    records = [rec("a"), rec("b")]
    reference.save_for(refset([records[0]]), records, tmp_path)

    assert paths.ground_truth_csv(tmp_path, "a").is_file()
    assert not paths.ground_truth_csv(tmp_path, "b").exists()
    payload = json.loads(paths.ground_truth_json(tmp_path, "b").read_text())
    assert "not in this reference set" in payload["error"]


# --- cache location --------------------------------------------------------


def test_cache_is_not_relative_to_the_working_directory():
    # A relative cache root silently produced a different cache depending on
    # where the command was run from.
    assert reference.CACHE_ROOT.is_absolute()
