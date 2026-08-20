from okn_benchmark import graphs, leaks

# The reply that prompted all of this. Trimmed in the middle, but the shape and
# the wording are the server's own: an ordinary error that hands back the whole
# catalogue, which is a working replacement for the tool an ablation withheld.
CATALOGUE = (
    '{"error": "Unknown graph: \'list\'. Available graphs: biobricks-aopwiki, '
    "biobricks-ice, biobricks-mesh, biomarkerkg, digcfdekg, dreamkg, "
    "gene-expression-atlas-okn, ncipidkg, nde, oard-kg, pankgraph, prokn, rdkg, "
    'sawgraph, spoke-genelab, spoke-okn, sudokn, ufokn"}'
)


def test_the_catalogue_reply_loses_every_name():
    """The regression this module exists for."""
    clean, removed = leaks.redact(CATALOGUE)
    assert leaks.find(clean) == set()
    assert "spoke-okn" not in clean
    assert len(removed) >= 15
    # The reply still reads as an error, so the agent learns its call failed
    # rather than silently receiving nothing.
    assert "Unknown graph" in clean


def test_names_the_agent_already_used_survive():
    # multi_graph_query echoing back the graphs it was handed is not a leak --
    # the agent named them, so it plainly had them.
    text = "results for spoke-okn and digcfdekg"
    clean, removed = leaks.redact(text, allow={"spoke-okn", "digcfdekg"})
    assert clean == text
    assert removed == set()


def test_only_the_unseen_names_are_cut():
    clean, removed = leaks.redact("spoke-okn, digcfdekg", allow={"spoke-okn"})
    assert removed == {"digcfdekg"}
    assert "spoke-okn" in clean
    assert "digcfdekg" not in clean


def test_a_shortname_inside_a_word_is_not_a_match():
    # `nde` is a served shortname and also sits inside "understand". A \b-based
    # pattern matched it, which would have redacted ordinary prose.
    assert leaks.find("Call get_schema() first to understand the schema") == set()
    assert leaks.find("the nde graph") == {"nde"}


def test_a_longer_name_is_not_clipped_to_a_shorter_one():
    # spoke-okn prefixes spoke-okn-... ; matching the prefix would both mislabel
    # the name and leave the rest of it in the text.
    assert leaks.find("spoke-okn-extra") == set()
    assert leaks.find("spoke-genelab") == {"spoke-genelab"}


def test_the_named_graph_iri_is_redacted_too():
    # The IRI is how a shortname reaches a SPARQL query, so leaving it would
    # leave the leak.
    iri = graphs.named_graph("spoke-okn")
    clean, removed = leaks.redact(f"GRAPH <{iri}> {{ ?s ?p ?o }}")
    assert removed == {"spoke-okn"}
    assert "spoke-okn" not in clean


def test_redacting_nothing_returns_the_text_unchanged():
    text = "no graph names here at all"
    clean, removed = leaks.redact(text)
    assert clean == text and removed == set()


def test_empty_text_is_handled():
    assert leaks.find("") == set()
    assert leaks.redact("") == ("", set())


def test_every_served_shortname_is_detectable():
    # The guard is only as complete as the list behind it.
    for name in graphs.shortnames():
        assert leaks.find(f"graph {name} here") == {name}, name
