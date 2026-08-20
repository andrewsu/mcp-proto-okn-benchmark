import pytest

from okn_benchmark.rqfile import parse_rq, read_rq, tier_of

MULTILINE = """\
#+ summary: Among places in New Mexico with a recorded total population of at least 5,000, return
#+          the 10 with the highest age-adjusted prevalence of chronic obstructive pulmonary
#+          disease, reported as a percentage.
#+ tags:
#+   - spoke-okn

PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?x WHERE { ?x rdfs:label "y" }
"""


def test_multiline_summary_is_joined_not_truncated():
    # Regression: the original parser skipped `#+` continuation lines, so a
    # wrapped summary silently became just its first line — truncating the
    # prompt mid-sentence and changing the question being asked.
    summary, tags, body = parse_rq(MULTILINE)
    assert summary == (
        "Among places in New Mexico with a recorded total population of at least 5,000, "
        "return the 10 with the highest age-adjusted prevalence of chronic obstructive "
        "pulmonary disease, reported as a percentage."
    )
    assert tags == ["spoke-okn"]
    assert body.startswith("PREFIX rdfs:")
    assert "#+" not in body


def test_single_line_summary():
    summary, tags, body = parse_rq(
        "#+ summary: List the names of chemical entities\n"
        "#+ tags:\n"
        "#+   - biobricks-ice\n"
        "\n"
        "SELECT * WHERE { ?s ?p ?o }\n"
    )
    assert summary == "List the names of chemical entities"
    assert tags == ["biobricks-ice"]
    assert body == "SELECT * WHERE { ?s ?p ?o }"


def test_inline_tag_list():
    _, tags, _ = parse_rq("#+ summary: x\n#+ tags: [a, b]\n\nASK {}\n")
    assert tags == ["a", "b"]


def test_multiple_tags():
    _, tags, _ = parse_rq(
        "#+ summary: x\n#+ tags:\n#+   - spoke-okn\n#+   - ubergraph\n\nASK {}\n"
    )
    assert tags == ["spoke-okn", "ubergraph"]


def test_tags_after_summary_do_not_leak_into_summary():
    summary, tags, _ = parse_rq(
        "#+ summary: first line\n#+          second line\n#+ tags:\n#+   - kg\n\nASK {}\n"
    )
    assert summary == "first line second line"
    assert tags == ["kg"]


def test_unknown_directive_ends_the_summary_block():
    # An unmodelled `#+ key: value` must not be swallowed into the summary.
    summary, _, _ = parse_rq("#+ summary: real summary\n#+ author: someone\n\nASK {}\n")
    assert summary == "real summary"


def test_no_header_yields_whole_text_as_body():
    summary, tags, body = parse_rq("SELECT * WHERE { ?s ?p ?o }\n")
    assert summary == ""
    assert tags == []
    assert body == "SELECT * WHERE { ?s ?p ?o }"


def test_comments_in_body_are_preserved():
    _, _, body = parse_rq(
        "#+ summary: x\n\nSELECT * WHERE {\n  # BFO_0000050 = part of\n  ?s ?p ?o\n}\n"
    )
    assert "# BFO_0000050 = part of" in body


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("spoke-okn_hard", "hard"),
        ("spoke-okn_simple", "simple"),
        ("gene-expression-atlas-okn_simple", "simple"),
        ("oard-kg_hard", "hard"),
        # An unseen tier must work with no code change.
        ("spoke-okn_medium", "medium"),
        # No underscore: no tier, always included.
        ("spoke-okn", None),
        # Degenerate forms must not produce an empty-string tier.
        ("_hard", None),
        ("spoke-okn_", None),
    ],
)
def test_tier_is_discovered_from_the_last_underscore(stem, expected):
    assert tier_of(stem) == expected


def test_read_rq_round_trip(tmp_path):
    p = tmp_path / "spoke-okn_hard.rq"
    p.write_text(MULTILINE, encoding="utf-8")
    rec = read_rq(p)
    assert rec.id == "spoke-okn_hard"
    assert rec.tier == "hard"
    assert rec.tags == ["spoke-okn"]
    assert rec.summary.startswith("Among places in New Mexico")
    assert rec.path == p.resolve()
