import pytest

from okn_benchmark import graphs
from okn_benchmark.corpus import CorpusError, load

BODY = "\nSELECT * WHERE { ?s ?p ?o }\n"


def write(dirpath, name, summary="a question", tags=("spoke-okn",), body=BODY):
    text = f"#+ summary: {summary}\n"
    if tags:
        text += "#+ tags:\n" + "".join(f"#+   - {t}\n" for t in tags)
    (dirpath / name).write_text(text + body, encoding="utf-8")


def test_loads_records_sorted_and_discovers_tiers(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq")
    write(tmp_path, "spoke-okn_hard.rq")
    write(tmp_path, "oard-kg_medium.rq", tags=("oard-kg",))

    c = load(str(tmp_path))
    assert [r.id for r in c.records] == [
        "oard-kg_medium",
        "spoke-okn_hard",
        "spoke-okn_simple",
    ]
    # A tier nobody wrote code for must simply appear.
    assert c.tiers() == {"hard": 1, "medium": 1, "simple": 1}


def test_non_rq_files_are_ignored(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq")
    (tmp_path / "README_simple.md").write_text("notes", encoding="utf-8")
    (tmp_path / "comunica-results.json").write_text("{}", encoding="utf-8")
    assert [r.id for r in load(str(tmp_path)).records] == ["spoke-okn_simple"]


def test_select_by_tier(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq")
    write(tmp_path, "spoke-okn_hard.rq")
    c = load(str(tmp_path))
    assert [r.id for r in c.select(tier="hard")] == ["spoke-okn_hard"]
    assert len(c.select()) == 2


def test_select_unknown_tier_names_what_is_available(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq")
    c = load(str(tmp_path))
    with pytest.raises(CorpusError, match="simple"):
        c.select(tier="nonexistent")


def test_untiered_record_is_in_every_selection(tmp_path):
    write(tmp_path, "spoke-okn.rq")
    write(tmp_path, "spoke-okn_hard.rq")
    c = load(str(tmp_path))
    assert {r.id for r in c.select(tier="hard")} == {"spoke-okn", "spoke-okn_hard"}


def test_select_limit(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq")
    write(tmp_path, "oard-kg_simple.rq", tags=("oard-kg",))
    assert len(load(str(tmp_path)).select(limit=1)) == 1


def test_exclude_drops_a_question_by_id(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq")
    write(tmp_path, "ubergraph_simple.rq", tags=("ubergraph",))
    c = load(str(tmp_path))
    assert [r.id for r in c.select(exclude=["ubergraph_simple"])] == [
        "spoke-okn_simple"
    ]


def test_exclude_is_a_glob_so_one_pattern_covers_every_tier(tmp_path):
    write(tmp_path, "ubergraph_simple.rq", tags=("ubergraph",))
    write(tmp_path, "ubergraph_hard.rq", tags=("ubergraph",))
    write(tmp_path, "spoke-okn_simple.rq")
    c = load(str(tmp_path))
    assert [r.id for r in c.select(exclude=["ubergraph_*"])] == ["spoke-okn_simple"]


def test_exclude_applies_before_limit(tmp_path):
    # Otherwise the cap counts questions that were never going to run, and
    # `--limit 2 --exclude x` quietly runs one.
    write(tmp_path, "a_simple.rq")
    write(tmp_path, "b_simple.rq")
    write(tmp_path, "c_simple.rq")
    c = load(str(tmp_path))
    assert [r.id for r in c.select(limit=2, exclude=["a_*"])] == [
        "b_simple",
        "c_simple",
    ]


def test_a_pattern_matching_nothing_is_an_error(tmp_path):
    # The failure mode this guards: a typo excludes nothing, looks exactly like
    # success, and the question is found in the results afterwards.
    write(tmp_path, "spoke-okn_simple.rq")
    c = load(str(tmp_path))
    with pytest.raises(CorpusError, match="ubergaph"):
        c.select(exclude=["ubergaph_*"])


def test_a_pattern_outside_the_tier_is_not_an_error(tmp_path):
    # It matches the corpus, just not this selection. Excluding a hard-tier
    # question from a simple-tier run is a reasonable thing to write once and
    # reuse across both.
    write(tmp_path, "spoke-okn_simple.rq")
    write(tmp_path, "ubergraph_hard.rq", tags=("ubergraph",))
    c = load(str(tmp_path))
    assert [r.id for r in c.select(tier="simple", exclude=["ubergraph_*"])] == [
        "spoke-okn_simple"
    ]


def test_excluding_everything_is_an_error(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq")
    c = load(str(tmp_path))
    with pytest.raises(CorpusError, match="nothing to run"):
        c.select(exclude=["*"])


def test_unknown_tag_is_rejected(tmp_path):
    # A typo'd shortname returns an empty result rather than an error at the
    # endpoint, so it must be caught here or it looks like a failed benchmark.
    write(tmp_path, "spoke-okn_simple.rq", tags=("spoke-oknn",))
    with pytest.raises(CorpusError, match="unknown KG shortname"):
        load(str(tmp_path))


def test_missing_summary_is_rejected(tmp_path):
    (tmp_path / "spoke-okn_simple.rq").write_text(
        "#+ tags:\n#+   - spoke-okn\n" + BODY, encoding="utf-8"
    )
    with pytest.raises(CorpusError, match="no `#\\+ summary:`"):
        load(str(tmp_path))


def test_missing_tags_is_rejected(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq", tags=())
    with pytest.raises(CorpusError, match="no `#\\+ tags:`"):
        load(str(tmp_path))


def test_missing_body_is_rejected(tmp_path):
    write(tmp_path, "spoke-okn_simple.rq", body="\n")
    with pytest.raises(CorpusError, match="no query body"):
        load(str(tmp_path))


def test_empty_directory_is_rejected(tmp_path):
    with pytest.raises(CorpusError, match=r"no \.rq files"):
        load(str(tmp_path))


def test_missing_directory_is_rejected(tmp_path):
    with pytest.raises(CorpusError, match="not found"):
        load(str(tmp_path / "nope"))


def test_served_shortnames_are_loaded():
    names = graphs.shortnames()
    assert "spoke-okn" in names
    assert "ubergraph" in names
    assert names == tuple(sorted(names))
    assert not any(n.startswith("#") for n in names)
    assert graphs.unknown(["spoke-okn", "bogus"]) == ["bogus"]
    assert len(graphs.digest()) == 12
