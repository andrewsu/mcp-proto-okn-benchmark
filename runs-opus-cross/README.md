# Benchmark results

## What was run

- **Corpus** — `benchmarks` (12 questions)
- **Model** — `claude-opus-5`
- **Effort** — `high`
- **Attempts** — 3 per question
- **Agent** — Claude Code `2.1.234`
- **Answer keys** — QLever via `https://apps.okn.us/federation/sparql`
- **Execution** — strictly serial; timings are meaningless under contention

Each question gives the agent a prose description and asks it to return the
answer as CSV. That CSV is scored against a hand-written SPARQL query.

3 conditions are compared:

| Condition | What the agent has | Graph named in the prompt |
|---|---|---|
| *mcp-proto-okn, all tools · KG named* | the mcp-proto-okn toolkit | yes |
| *mcp-proto-okn, all tools · KG not named* | the mcp-proto-okn toolkit | no |
| *mcp-proto-okn, all tools minus 6 tools · KG named* | the mcp-proto-okn toolkit, without `get_description`, `get_query_template`, `get_schema`, `list_graphs`, `route_query`, `visualize_schema` | yes |

There is no SPARQL-only floor here, deliberately. That arm has to be handed
the list of graph shortnames before it can form a legal query at all, and
given the list it recognises the target rather than choosing it — so it
always names the graph and cannot sit on both sides of the KG axis. The
full toolkit is the reference instead.

The ablated arms are the same runs with named tools withheld at the proxy,
so **all tools − withheld** is what those tools were worth. A withheld tool
is refused on call as well as hidden from the tool list, and any attempt to
reach one anyway is recorded.

Withholding a tool is not the same as withholding what it does: this server
returns its whole graph catalogue in an ordinary error reply, which is a
working replacement for the graph listing an ablation removes. Guarded arms
therefore also strip graph names the agent has not already used from replies
and tool descriptions, and every cut is counted below.

**KG named − KG not named** is what naming the graph saves, read within one
toolkit.

## Did it get the right answer?

Each question was attempted several times. *Always* counts questions
that passed every attempt; *ever* counts those that passed at least
once. The gap between them is flakiness — and a flaky question is
usually telling you about the question, not about the server.

*Timed out* counts attempts killed at the agent timeout
having submitted nothing. Those are not wrong answers — they never reached
a verdict — but they still score as non-exact, so a condition with a
high count is reporting reliability as much as accuracy.

| Condition | Questions | Attempts each | Always | Ever | Success rate | Flaky | Timed out |
|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 12 | 3 | 11/12 (92%) | 12/12 (100%) | 94% | 1 | — |
| mcp-proto-okn, all tools · KG not named | 12 | 3 | 10/12 (83%) | 12/12 (100%) | 92% | 2 | — |
| mcp-proto-okn, all tools minus 6 tools · KG named | 12 | 3 | 9/12 (75%) | 12/12 (100%) | 89% | 3 | — |

## How hard did it have to work?

*Server time* is measured inside the server under test; *agent time* is the
rest of the wall clock, which is the model thinking.

| Condition | Queries | Failed queries | Distinct tools | Wall | Server | Agent |
|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 114.7 | 0.0 | 4 | 1502s | 167s | 1335s |
| mcp-proto-okn, all tools · KG not named | 137.7 | 0.0 | 7 | 2248s | 482s | 1766s |
| mcp-proto-okn, all tools minus 6 tools · KG named | 177.7 | 0.0 | 6 | 3065s | 1232s | 1832s |

## Which tools did it actually call?

A tool that is never called contributes nothing, whatever the scores say.

| Condition | Tools called | Withheld |
|---|---|---|
| mcp-proto-okn, all tools · KG named | `query` ×114.7, `get_schema` ×24.0, `submit_csv` ×12.0, `get_join_strategy` ×2.3 | — |
| mcp-proto-okn, all tools · KG not named | `query` ×137.7, `list_graphs` ×39.7, `get_schema` ×28.0, `route_query` ×14.3, `submit_csv` ×12.0, `get_join_strategy` ×3.3, `lookup_uri` ×0.3 | — |
| mcp-proto-okn, all tools minus 6 tools · KG named | `query` ×156.7, `multi_graph_query` ×21.0, `submit_csv` ×12.0, `get_join_strategy` ×3.7, `lookup_uri` ×1.3, `get_descendants` ×0.3 | `get_description`, `get_query_template`, `get_schema`, `list_graphs`, `route_query`, `visualize_schema` |

The leak guard cut graph names out of a reply:

| Condition | Tool | Replies cut |
|---|---|---|
| mcp-proto-okn, all tools minus 6 tools · KG named | `multi_graph_query` | 1 |

> Each of these was a route back to the capability the ablation removed.
> A tool here that you meant to keep as a router wants `--leak-exempt`.

## Why the misses missed

| Condition | Question | Diagnosis |
|---|---|---|
| mcp-proto-okn, all tools · KG named | `biomarkerkg_cross` | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `biomarkerkg_cross` | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `ncipidkg_cross` | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `prokn_cross` | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `ncipidkg_cross` | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `prokn_cross` | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |

> Rows are compared whole, so an answer that finds the right rows and
> differs on a single field scores the same zero as a failed query.
> Read those as a question the prompt underdetermines, not as a
> capability gap.

## What made a difference

| Question | Setting | | | Change |
|---|---|---|---|---|
| What do these 6 tools add? | mcp-proto-okn, KG named | withheld 89% | all tools 94% | **+6%** |
| What is naming the KG worth? | mcp-proto-okn, all tools | KG not named 92% | KG named 94% | **+3%** |

## Question by question

Which question moved is invisible in the aggregates, and on a small
corpus it is most of the information.

### `biobricks-aopwiki_cross`

> For the key event titled "Epithelial Mesenchymal Transition", take the human genes it names as targets, and count for each how many distinct assays whose first experimental group is spaceflight and whose second experimental group is ground control report that gene as differentially expressed with an adjusted p-value at or below 0.05. Return gene symbol, gene IRI, and assay count for the top 10 by descending assay count, breaking ties alphabetically by gene symbol and then by gene IRI.

Answered by `biobricks-aopwiki`, `spoke-genelab`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 6.7 | `query` ×6.7, `get_schema` ×2, `submit_csv` ×1, `get_join_strategy` ×0.3 | 78s | 21s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 7 | `query` ×7, `get_schema` ×2, `route_query` ×2, `list_graphs` ×1.7, `submit_csv` ×1 | 213s | 136s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 15.7 | `query` ×15.7, `submit_csv` ×1, `get_join_strategy` ×0.7 | 400s | 310s |  |

_The answer key itself runs in 3.8s — the floor any agent query is judged against._

### `biomarkerkg_cross`

> Among proteins recorded both as a clinical biomarker diagnostic for some disease — as opposed to indicating risk, prognosis or ongoing status — and as the target of a key event in an adverse outcome pathway, return the 10 that appear in the most distinct adverse outcome pathways. Return gene symbol, protein accession, and pathway count, ordered by descending pathway count, then alphabetically by gene symbol, then by accession to break ties.

Answered by `biomarkerkg`, `biobricks-aopwiki`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 1/3 ⚠ | ✗ | 0.33 | 17.7 | `query` ×17.7, `get_schema` ×2, `submit_csv` ×1 | 158s | 57s | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 14.7 | `query` ×14.7, `list_graphs` ×4.3, `get_schema` ×2, `route_query` ×1.3, `submit_csv` ×1 | 135s | 17s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 2/3 ⚠ | ✗ | 0.67 | 19.3 | `query` ×13.3, `multi_graph_query` ×6, `lookup_uri` ×1, `submit_csv` ×1, `get_descendants` ×0.3 | 306s | 133s | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |

_The answer key itself runs in 0.5s — the floor any agent query is judged against._

### `digcfdekg_cross`

> For genes tied to the trait retinitis pigmentosa by a weighted gene-to-trait association, and that a rare-disease catalogue also links to at least one disease entry, return the top 10 by descending association weight — the numeric score attached to the gene-to-trait link. Return gene symbol, gene IRI, weight, and the number of distinct disease entries that catalogue links the gene to, breaking ties alphabetically by gene symbol and then by gene IRI.

Answered by `digcfdekg`, `rdkg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 8.3 | `query` ×8.3, `get_schema` ×2, `submit_csv` ×1 | 64s | 5s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 11 | `query` ×11, `get_schema` ×2, `list_graphs` ×1.7, `route_query` ×1, `submit_csv` ×1 | 97s | 11s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 12 | `query` ×10.3, `multi_graph_query` ×1.7, `submit_csv` ×1, `get_join_strategy` ×0.3 | 154s | 87s |  |

_The answer key itself runs in 0.6s — the floor any agent query is judged against._

### `gene-expression-atlas-okn_cross`

> For the study with accession E-MTAB-5477, take its differential-expression results with an adjusted p-value at or below 0.05, and keep the genes that a separate source also records as up- or down-regulated in type 1 diabetes in pancreatic beta cells. Return gene symbol, the gene IRI that the study's own results point at, log2 fold change, adjusted p-value, and that recorded direction of change in beta cells, for the top 10 by descending log2 fold change, breaking ties alphabetically by gene symbol and then by that gene IRI.

Answered by `gene-expression-atlas-okn`, `pankgraph`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 18 | `query` ×18, `get_schema` ×2, `submit_csv` ×1 | 277s | 24s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 16 | `query` ×16, `list_graphs` ×2.7, `get_schema` ×2, `route_query` ×1.3, `submit_csv` ×1 | 354s | 119s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 20 | `query` ×18.7, `multi_graph_query` ×1.3, `submit_csv` ×1, `get_join_strategy` ×0.7 | 365s | 84s |  |

_The answer key itself runs in 7.0s — the floor any agent query is judged against._

### `ncipidkg_cross`

> Among proteins that take part — on either side — in a curated protein-to-protein signaling relationship annotated with the biological process protein ubiquitination, return the 10 carrying the most distinct annotated natural sequence variants on record elsewhere. Return protein symbol, protein IRI, and variant count, ordered by descending variant count, then alphabetically by protein symbol, then by protein IRI to break ties.

Answered by `ncipidkg`, `prokn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 12.3 | `query` ×12.3, `get_schema` ×2, `submit_csv` ×1, `get_join_strategy` ×0.3 | 257s | 9s |  |
| mcp-proto-okn, all tools · KG not named | 1/3 ⚠ | ✗ | 0.40 | 17 | `query` ×17, `list_graphs` ×3.3, `get_schema` ×2, `route_query` ×1, `submit_csv` ×1, `get_join_strategy` ×0.3 | 291s | 10s | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 2/3 ⚠ | ✗ | 0.70 | 21 | `query` ×21, `submit_csv` ×1 | 391s | 67s | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |

_The answer key itself runs in 0.3s — the floor any agent query is judged against._

### `nde_cross`

> List all diseases that are both the recorded health condition of at least one catalogued research dataset and treated by at least one compound. Return disease name, disease IRI, the number of distinct datasets, and the number of distinct treating compounds, ordered by descending dataset count, then descending compound count, then alphabetically by disease name to break ties.

Answered by `nde`, `spoke-okn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 8.7 | `query` ×8.7, `get_schema` ×2, `get_join_strategy` ×1, `submit_csv` ×1 | 76s | 5s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 11 | `query` ×11, `get_schema` ×3, `list_graphs` ×2.3, `route_query` ×1, `submit_csv` ×1, `get_join_strategy` ×0.7 | 154s | 28s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 15 | `query` ×13.3, `multi_graph_query` ×1.7, `submit_csv` ×1, `get_join_strategy` ×0.3, `lookup_uri` ×0.3 | 307s | 158s |  |

_The answer key itself runs in 0.2s — the floor any agent query is judged against._

### `oard-kg_cross`

> Among diseases that have both curated biomarkers recorded as diagnostic for them and electronic-health-record-derived associations to phenotypic features, return the 10 with the most distinct diagnostic biomarkers. Return disease name, disease IRI, biomarker count, and the number of distinct associated phenotypic features, ordered by descending biomarker count, then descending phenotype count, then alphabetically by disease name to break ties.

Answered by `oard-kg`, `biomarkerkg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 5 | `query` ×5, `get_schema` ×2, `submit_csv` ×1 | 55s | 2s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 6.3 | `query` ×6.3, `list_graphs` ×4, `get_schema` ×2.3, `route_query` ×1, `submit_csv` ×1 | 82s | 3s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 14 | `query` ×11.3, `multi_graph_query` ×2.7, `submit_csv` ×1, `get_join_strategy` ×0.3 | 216s | 105s |  |

_The answer key itself runs in 4.6s — the floor any agent query is judged against._

### `pankgraph_cross`

> For the pancreatic-islet gene GCK, list the biological processes it is functionally annotated with, and for each report how many distinct proteins a separate source records as involved in that same process. Return process name, process IRI, and protein count for the top 10 by descending protein count, breaking ties alphabetically by process name and then by process IRI.

Answered by `pankgraph`, `prokn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 8.3 | `query` ×8.3, `get_schema` ×2, `submit_csv` ×1 | 65s | 15s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 6.7 | `query` ×6.7, `list_graphs` ×3, `get_schema` ×2, `route_query` ×1, `submit_csv` ×1, `get_join_strategy` ×0.3 | 68s | 5s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 9 | `query` ×8.7, `submit_csv` ×1, `multi_graph_query` ×0.3 | 81s | 19s |  |

_The answer key itself runs in 0.6s — the floor any agent query is judged against._

### `prokn_cross`

> Among chemicals recorded as detected at monitored locations and also present in a curated compound catalogue that is matched to them by chemical structure, return the 10 detected at the most distinct locations. Return chemical name, the shared structure identifier, molecular weight, and location count, ordered by descending location count, then alphabetically by chemical name, then by structure identifier to break ties.

Answered by `prokn`, `spoke-okn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 8.7 | `query` ×8.7, `get_schema` ×2, `submit_csv` ×1, `get_join_strategy` ×0.7 | 151s | 16s |  |
| mcp-proto-okn, all tools · KG not named | 2/3 ⚠ | ✗ | 0.67 | 25 | `query` ×25, `list_graphs` ×10.7, `get_schema` ×4.3, `get_join_strategy` ×1.7, `route_query` ×1.3, `submit_csv` ×1 | 439s | 110s | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 1/3 ⚠ | ✗ | 0.60 | 14.3 | `query` ×13, `multi_graph_query` ×1.3, `submit_csv` ×1, `get_join_strategy` ×0.7 | 240s | 44s | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |

_The answer key itself runs in 2.1s — the floor any agent query is judged against._

### `rdkg_cross`

> For Fabry disease, take the phenotypes curated as features of the disease and keep those that also appear in an electronic-health-record co-occurrence association between Fabry disease itself and that phenotype — not an association between the phenotype and some other disease — whose supporting study reports both a total sample size and a log odds ratio. Return phenotype name, phenotype IRI, total sample size, and log odds ratio for the 10 with the largest total sample size, one row per supporting study result, breaking ties alphabetically by phenotype name and then by phenotype IRI.

Answered by `rdkg`, `oard-kg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 6.3 | `query` ×6.3, `get_schema` ×2, `submit_csv` ×1 | 80s | 3s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 7.3 | `query` ×7.3, `list_graphs` ×3.3, `get_schema` ×2, `route_query` ×1, `submit_csv` ×1, `lookup_uri` ×0.3 | 150s | 34s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 11.3 | `query` ×9.3, `multi_graph_query` ×2, `submit_csv` ×1 | 111s | 28s |  |

_The answer key itself runs in 5.3s — the floor any agent query is judged against._

### `spoke-genelab_cross`

> Two sources record which anatomical structures — organs and tissues, not cell types — their experiments examined: a spaceflight research repository, and a separate collection of expression assays that records the structure as a sample attribute. For the structures both sources record, return the 10 appearing in the most distinct assays of the separate collection. Count assays on both sides, and count them as follows. In the spaceflight repository, count every assay recorded against the structure, including the ground, vivarium and basal control assays it runs alongside the flown ones — do not restrict to assays flagged as flown. In the separate collection, count only its assays: that collection records the same sample attribute on its studies as well as on its assays, and the studies must not be counted. Return structure IRI, repository assay count, and separate-collection assay count, ordered by descending separate-collection assay count, then by structure IRI to break ties.

Answered by `spoke-genelab`, `gene-expression-atlas-okn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 6 | `query` ×6, `get_schema` ×2, `submit_csv` ×1 | 45s | 3s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 5.3 | `query` ×5.3, `get_schema` ×2, `list_graphs` ×1.7, `route_query` ×1, `submit_csv` ×1 | 57s | 2s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 8.7 | `query` ×7, `multi_graph_query` ×1.7, `submit_csv` ×1 | 230s | 162s |  |

_The answer key itself runs in 0.6s — the floor any agent query is judged against._

### `spoke-okn_cross`

> Take the genes recorded as associated with cardiomyopathy, and among the weighted gene-to-trait associations recorded for those same genes in a separate source, return the 10 with the highest weight — the numeric score attached to the gene-to-trait link. Return gene symbol, trait name, and weight, one row per gene-and-trait pair, ordered by descending weight, then alphabetically by gene symbol, then by trait name to break ties.

Answered by `spoke-okn`, `digcfdekg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 8.7 | `query` ×8.7, `get_schema` ×2, `submit_csv` ×1 | 195s | 7s |  |
| mcp-proto-okn, all tools · KG not named | 3/3 | ✓ | 1.00 | 10.3 | `query` ×10.3, `get_schema` ×2.3, `route_query` ×1.3, `list_graphs` ×1, `submit_csv` ×1, `get_join_strategy` ×0.3 | 206s | 6s |  |
| mcp-proto-okn, all tools minus 6 tools · KG named | 3/3 | ✓ | 1.00 | 17.3 | `query` ×15, `multi_graph_query` ×2.3, `submit_csv` ×1, `get_join_strategy` ×0.7 | 265s | 35s |  |

_The answer key itself runs in 19.5s — the floor any agent query is judged against._

## Where the detail is

| Condition folder | Condition |
|---|---|
| `mcp-proto-okn-all-tools__kg-named/` | mcp-proto-okn, all tools · KG named |
| `mcp-proto-okn-all-tools__kg-not-named/` | mcp-proto-okn, all tools · KG not named |
| `mcp-proto-okn-all-tools__kg-named__no-6-tools-130ff1/` | mcp-proto-okn, all tools minus 6 tools · KG named |

Results are organised by **question**, not by condition:

```
<question>_results/
  ground_truth.csv          expected rows
  ground_truth.json         endpoint, engine, the answer key, its runtime
  summary.csv               this question across every condition
  <condition>/
    result.json             the scored comparison, all attempts
    attempt-1/
```

so `ground_truth.csv` can be diffed straight against any attempt's
`answer.csv`. Each attempt directory holds:

| File | Contents |
|---|---|
| `prompt.txt` | exactly what the agent was asked |
| `answer.csv` | what it submitted |
| `calls.json` | every tool call, timed — the metrics come from here |
| `agent.json` | the agent's own transcript |
| `command.txt` | the invocation, re-runnable **in place** (it embeds absolute log paths) |

_Generated by `okn-benchmark report --markdown`._
