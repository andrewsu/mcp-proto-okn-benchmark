import pytest

from okn_benchmark.score import NUMERIC_REL_TOL, compare, norm_cell

# The three forms of the same MONDO term observed across servers.
MONDO_FORMS = [
    "MONDO_0000745",
    "obo/MONDO_0000745",
    "http://purl.obolibrary.org/obo/MONDO_0000745",
]


# --- IRI normalization -----------------------------------------------------


@pytest.mark.parametrize("form", MONDO_FORMS)
def test_iri_forms_collapse_to_the_same_local_name(form):
    assert norm_cell(form, normalize_iris=True) == "MONDO_0000745"


@pytest.mark.parametrize("candidate_form", MONDO_FORMS)
def test_a_correct_answer_scores_exact_whatever_the_iri_form(candidate_form):
    reference = [{"d": "http://purl.obolibrary.org/obo/MONDO_0000745"}]
    candidate = [{"disease": candidate_form}]
    c = compare(reference, candidate)
    assert c.normalized.exact
    assert c.iri_normalized


def test_strict_tier_still_sees_the_difference():
    # The gap between tiers is the measurement of how far serializations
    # diverge, so strict must not be quietly normalized away.
    reference = [{"d": "http://purl.obolibrary.org/obo/MONDO_0000745"}]
    candidate = [{"d": "MONDO_0000745"}]
    c = compare(reference, candidate)
    assert c.normalized.exact
    assert not c.strict.exact


def test_curie_and_bare_id_are_iri_like():
    assert norm_cell("obo:MONDO_0000745", normalize_iris=True) == "MONDO_0000745"
    assert norm_cell("UBERON_0001264", normalize_iris=True) == "UBERON_0001264"


@pytest.mark.parametrize(
    "label",
    [
        "chronic obstructive pulmonary disease",
        "pancreas",
        "New Mexico",
        "Homo sapiens",
    ],
)
def test_labels_are_never_normalized(label):
    # Prose must survive untouched, or correct answers turn into false matches.
    assert norm_cell(label, normalize_iris=True) == label


def test_label_containing_a_slash_is_not_mangled():
    value = "cell of the pancreas / islet"
    assert norm_cell(value, normalize_iris=True) == value


# --- the collision guard ---------------------------------------------------


def test_colliding_local_names_disable_normalization():
    # Two genuinely different IRIs with the same local name: normalizing would
    # merge them and score generously, so this question falls back to strict.
    reference = [
        {"x": "http://example.org/a/TERM_1"},
        {"x": "http://other.org/b/TERM_1"},
    ]
    c = compare(reference, reference)
    assert not c.iri_normalized
    assert c.normalized.as_dict() == c.strict.as_dict()


def test_collision_fallback_still_scores_an_identical_answer_exact():
    reference = [
        {"x": "http://example.org/a/TERM_1"},
        {"x": "http://other.org/b/TERM_1"},
    ]
    assert compare(reference, list(reference)).strict.exact


def test_no_collision_when_the_same_iri_repeats():
    reference = [{"x": "http://purl.obolibrary.org/obo/GO_1"}] * 3
    assert compare(reference, list(reference)).iri_normalized


# --- numeric tolerance -----------------------------------------------------


@pytest.mark.parametrize(
    "candidate_value",
    ["27.4", "27.400000000000002", "27.4000000000000000", 27.4],
)
def test_computed_decimals_compare_equal(candidate_value):
    # AVG() and division print differently per engine; the _hard benchmark item
    # returns three such columns, so without this it could never score exact.
    reference = [{"mean": 27.400000000000002}]
    c = compare(reference, [{"mean": candidate_value}])
    assert c.strict.exact


def test_integers_still_compare_exactly():
    assert norm_cell(1) == norm_cell(1.0) == norm_cell("1") == "1"


def test_genuinely_different_numbers_do_not_match():
    assert not compare([{"m": 27.4}], [{"m": 31.9}]).strict.exact


def test_a_decimal_printed_to_fewer_digits_still_matches():
    # Regression. Rounding both sides to a fixed precision converges only when
    # the target is coarser than *both*: rounding an already-5-figure 0.45356 to
    # 6 significant figures is a no-op, so it never met the reference 0.453562.
    # Observed live on spoke-okn_hard, which scored f1=0.00 for a right answer.
    reference = [{"ratio": 0.453562}, {"ratio": 0.424191}]
    c = compare(reference, [{"ratio": 0.45356}, {"ratio": 0.42419}])
    assert c.strict.exact
    assert c.cells_snapped == 2


def test_four_significant_figures_is_accepted_at_any_mantissa():
    # Regression. The tolerance was sized as if 4 significant figures implied a
    # 1e-4 relative error; it is 5e-4/mantissa, so the rule held at mantissa 9
    # and failed at mantissa 4. Observed live: mcp-proto-okn printed 0.4216 for
    # a reference 0.421647 — off by 1.11e-4 — and lost the row.
    for ref, cand in [
        (0.421647, 0.4216),  # mantissa 4, the case that failed
        (0.104729, 0.1047),  # mantissa 1, the worst case for rounding
        (0.998317, 0.9983),  # mantissa 9, which passed even before
    ]:
        assert compare([{"m": ref}], [{"m": cand}]).strict.exact, (ref, cand)


def test_a_last_digit_rounding_disagreement_matches():
    # Two engines rendering the same mean 17.84375 disagree on the final digit.
    assert compare([{"m": 17.8437}], [{"m": 17.8438}]).strict.exact


def test_snapping_is_reported():
    c = compare([{"m": 0.453562}], [{"m": 0.45356}])
    assert c.numeric_snapped
    assert c.cells_snapped == 1
    assert c.numeric_rel_tol == NUMERIC_REL_TOL
    # Nothing to move when the candidate already prints every digit.
    assert compare([{"m": 0.453562}], [{"m": 0.453562}]).cells_snapped == 0


def test_snapping_is_withdrawn_when_the_reference_cannot_separate_its_own_values():
    # Two reference values inside the tolerance: snapping could move a candidate
    # onto the wrong one, so it is disabled rather than applied blind — the same
    # guard _is_injective applies to IRIs.
    reference = [{"m": 2.50001}, {"m": 2.50005}]
    c = compare(reference, [{"m": 2.50002}, {"m": 2.50004}])
    assert not c.numeric_snapped
    assert c.cells_snapped == 0
    assert not c.strict.exact


def test_snapping_does_not_rescue_a_genuinely_different_number():
    # 3 significant figures has lost information, and real data 0.1% apart must
    # stay distinct — the tolerance is not a licence to round answers together.
    assert not compare([{"m": 0.453562}], [{"m": 0.454}]).strict.exact
    assert not compare([{"m": 20.296}], [{"m": 20.31}]).strict.exact


def test_snapping_leaves_integers_and_text_alone():
    c = compare([{"n": 50, "s": "Starr County"}], [{"n": 50, "s": "Starr County"}])
    assert c.strict.exact
    assert c.cells_snapped == 0
    # An integer near a reference decimal is not pulled onto it.
    assert not compare([{"m": 1.00001}], [{"m": 1}]).strict.exact


def test_snapping_feeds_the_column_diagnostic():
    # The diagnostic runs on the snapped candidate, so a rounded decimal no
    # longer shows up as a column with "no counterpart".
    reference = [{"name": "a", "ratio": 0.453562}, {"name": "b", "ratio": 0.424191}]
    candidate = [{"name": "a", "ratio": 0.45356}, {"name": "b", "ratio": 0.42419}]
    assert compare(reference, candidate).columns is None


def test_precision_is_configurable_and_reported():
    c = compare([{"m": 1.2345678}], [{"m": 1.2345679}], precision=3)
    assert c.strict.exact
    assert c.precision_digits == 3
    assert not compare([{"m": 1.2345678}], [{"m": 1.2999}], precision=3).strict.exact


# --- denotation semantics --------------------------------------------------


def test_column_names_and_order_are_ignored():
    reference = [{"a": "x", "b": "y"}]
    assert compare(reference, [{"other": "y", "name": "x"}]).strict.exact


def test_row_order_affects_only_ordered_exact():
    reference = [{"a": "1"}, {"a": "2"}]
    c = compare(reference, [{"a": "2"}, {"a": "1"}])
    assert c.strict.exact
    assert not c.strict.ordered_exact


def test_ordered_exact_when_order_matches():
    reference = [{"a": "1"}, {"a": "2"}]
    assert compare(reference, list(reference)).strict.ordered_exact


def test_partial_overlap_gets_partial_credit():
    c = compare([{"a": "1"}, {"a": "2"}], [{"a": "1"}, {"a": "3"}])
    assert not c.strict.exact
    assert 0 < c.strict.f1 < 1


def test_empty_candidate_scores_zero():
    c = compare([{"a": "1"}], [])
    assert not c.strict.exact
    assert c.strict.f1 == 0.0
    assert c.candidate_rows == 0


def test_both_empty_is_exact():
    assert compare([], []).strict.exact


def test_as_dict_shape():
    d = compare([{"a": "1"}], [{"a": "1"}]).as_dict()
    assert set(d) == {
        "strict",
        "normalized",
        "iri_normalized",
        "reference_rows",
        "candidate_rows",
        "precision_digits",
        "numeric_rel_tol",
        "numeric_snapped",
        "cells_snapped",
        "columns",
    }
    # An exact match needs no explanation.
    assert d["columns"] is None
    assert set(d["strict"]) == {
        "exact",
        "ordered_exact",
        "jaccard",
        "precision",
        "recall",
        "f1",
    }


# --- the column diagnostic -------------------------------------------------
#
# Rows are compared as whole tuples, so one systematically wrong column zeroes
# every row. That is the right score and a useless report: it cannot be told
# apart from a failed query. These cover the distinction.


def zuni(name_field):
    """The observed near-miss: right places, one name field vs another."""
    return [
        {"placeName": name_field(n), "state": s, "prevalence": p, "place": iri}
        for n, s, p, iri in [
            ("Zuni Pueblo", "New Mexico", 11.8, "http://x/loc/3586595"),
            ("Shiprock", "New Mexico", 10.2, "http://x/loc/3572770"),
            ("Chaparral", "New Mexico", 9.1, "http://x/loc/3514250"),
        ]
    ]


def test_one_wrong_column_is_identified():
    ref = zuni(lambda n: n)
    got = zuni(lambda n: f"{n} CDP")
    c = compare(ref, got)

    # The score is unchanged: the denotation really does differ.
    assert not c.normalized.exact
    assert c.normalized.f1 == 0.0

    # But the report can now say why.
    assert c.columns is not None
    assert c.columns.aligned == 3
    assert c.columns.unaligned == ["placeName"]
    assert c.columns.one_field_off
    # The candidate *has* a placeName column; its values are what differ.
    # Reporting it as having "no counterpart" read as a missing column and sent
    # the reader to the SELECT clause instead of the WHERE.
    assert c.columns.named_in_candidate == ["placeName"]
    summary = c.columns.summary()
    assert "all 4 column names match" in summary
    assert "values differ in placeName" in summary
    assert "rows match on the remaining 3" in summary
    assert "no counterpart" not in summary


def test_a_column_the_candidate_never_selected_still_reads_as_missing():
    # The other half of the distinction: this one really is absent, and the
    # fix really is in the SELECT clause.
    ref = [{"a": "1", "b": "2"}]
    got = [{"a": "1"}]
    c = compare(ref, got)
    assert c.columns is not None
    assert c.columns.unaligned == ["b"]
    assert c.columns.named_in_candidate == []
    assert "no counterpart for b" in c.columns.summary()


def test_a_genuinely_wrong_answer_is_not_flattered():
    ref = zuni(lambda n: n)
    got = [{"a": "totally", "b": "different", "c": 1.0, "d": "http://y/1"}]
    c = compare(ref, got)
    assert c.columns is not None
    assert not c.columns.one_field_off


def test_right_rows_wrong_field_needs_both_conditions():
    # Rows that differ beyond the unaligned column must not be reported as a
    # near-miss, or the diagnostic becomes noise.
    ref = zuni(lambda n: n)
    got = zuni(lambda n: f"{n} CDP")
    got[0]["prevalence"] = 99.9
    c = compare(ref, got)
    assert c.columns is not None
    # Two columns now disagree, so this is a different answer -- not one field
    # off. Without the one-column requirement it would discard its way down to
    # the two survivors and report as a near-miss.
    assert len(c.columns.unaligned) == 2
    assert not c.columns.one_field_off


def test_columns_match_by_content_not_by_name():
    # A correct answer may name its variables anything; that is why scoring is
    # by denotation in the first place.
    ref = [{"alpha": "x", "beta": "y"}]
    got = [{"renamed_1": "x", "renamed_2": "z"}]
    c = compare(ref, got)
    assert c.columns is not None
    assert c.columns.unaligned == ["beta"]


def test_no_diagnostic_on_an_exact_match():
    ref = zuni(lambda n: n)
    assert compare(ref, list(ref)).columns is None


def test_no_diagnostic_when_nothing_was_returned():
    assert compare([{"a": "1"}], []).columns is None


def test_extra_candidate_column_does_not_count_as_unaligned():
    # An extra column is harmless; a *missing* reference column is the problem.
    ref = [{"a": "x"}]
    got = [{"a": "x", "spare": "junk"}]
    c = compare(ref, got)
    if c.columns is not None:
        assert c.columns.unaligned == []


# --- column identity -------------------------------------------------------
#
# Rows are compared by denotation so a correct answer may name its variables
# freely. Sorting the values achieves that, but it also makes same-typed columns
# interchangeable: a row reversing source and target sorted identically to the
# original and scored a perfect match. Three corpus questions pair columns that
# way. So sorting is the fallback, used only when the names differ.


def test_swapped_values_are_caught_when_the_names_match():
    ref = [{"sourceProtein": "CDKN2A", "targetProtein": "TP53", "n": 3}]
    swapped = [{"sourceProtein": "TP53", "targetProtein": "CDKN2A", "n": 3}]
    assert not compare(ref, swapped).normalized.exact


def test_column_order_is_still_ignored():
    ref = [{"a": "1", "b": "2", "c": "3"}]
    reordered = [{"c": "3", "a": "1", "b": "2"}]
    assert compare(ref, reordered).normalized.exact


def test_renamed_columns_still_score_by_denotation():
    # The whole reason scoring ignores column names: an agent is free to call
    # its variables anything.
    ref = [{"placeName": "Zuni", "prevalence": 11.8}]
    renamed = [{"x": "Zuni", "y": 11.8}]
    assert compare(ref, renamed).normalized.exact


def test_a_missing_column_falls_back_rather_than_crashing():
    ref = [{"a": "1", "b": "2"}]
    short = [{"a": "1"}]
    assert not compare(ref, short).normalized.exact
