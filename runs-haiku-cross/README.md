# Benchmark results

## What was run

- **Corpus** — `benchmarks` (12 questions)
- **Model** — `claude-haiku-4-5` (requested as `claude-haiku-4-5-20251001`)
- **Effort** — unset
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

*Timed out* counts attempts killed at the 900s agent timeout
having submitted nothing. Those are not wrong answers — they never reached
a verdict — but they still score as non-exact, so a condition with a
high count is reporting reliability as much as accuracy.

| Condition | Questions | Attempts each | Always | Ever | Success rate | Flaky | Timed out |
|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 12 | 3 | 1/12 (8%) | 8/12 (67%) | 36% | 7 | 5 |
| mcp-proto-okn, all tools · KG not named | 12 | 3 | 0/12 (0%) | 5/12 (42%) | 22% | 5 | — |
| mcp-proto-okn, all tools minus 6 tools · KG named | 12 | 3 | 0/12 (0%) | 7/12 (58%) | 25% | 7 | 7 |

## How hard did it have to work?

*Server time* is measured inside the server under test; *agent time* is the
rest of the wall clock, which is the model thinking.

| Condition | Queries | Failed queries | Distinct tools | Wall | Server | Agent |
|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 180.3 | 0.7 | 6 | 4100s | 1085s | 3214s |
| mcp-proto-okn, all tools · KG not named | 192.0 | 0.0 | 8 | 2912s | 798s | 2114s |
| mcp-proto-okn, all tools minus 6 tools · KG named | 313.3 | 0.0 | 5 | 5696s | 1428s | 4267s |

## Which tools did it actually call?

A tool that is never called contributes nothing, whatever the scores say.

| Condition | Tools called | Withheld |
|---|---|---|
| mcp-proto-okn, all tools · KG named | `query` ×174.7, `get_schema` ×21.3, `submit_csv` ×10.7, `multi_graph_query` ×5.7, `get_join_strategy` ×1.0, `list_graphs` ×0.3 | — |
| mcp-proto-okn, all tools · KG not named | `query` ×185.7, `get_schema` ×46.7, `list_graphs` ×25.0, `submit_csv` ×12.3, `route_query` ×9.7, `multi_graph_query` ×6.3, `get_join_strategy` ×1.7, `lookup_uri` ×1.0 | — |
| mcp-proto-okn, all tools minus 6 tools · KG named | `query` ×296.0, `multi_graph_query` ×17.3, `submit_csv` ×11.3, `get_join_strategy` ×4.0, `lookup_uri` ×2.7 | `get_description`, `get_query_template`, `get_schema`, `list_graphs`, `route_query`, `visualize_schema` |

## Why the misses missed

| Condition | Question | Diagnosis |
|---|---|---|
| mcp-proto-okn, all tools · KG named | `biobricks-aopwiki_cross` | 0/3 columns align; no counterpart for symbol, gene, assayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG named | `biomarkerkg_cross` | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG named | `digcfdekg_cross` | 3/4 columns align; no counterpart for weight; rows match on the remaining 3 |
| mcp-proto-okn, all tools · KG named | `gene-expression-atlas-okn_cross` | 0/5 columns align; no counterpart for symbol, atlasGene, log2fc, adjPValue, isletDirection; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG named | `ncipidkg_cross` | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG named | `nde_cross` | 0/4 columns align; no counterpart for diseaseName, disease, datasetCount, treatingCompoundCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG named | `oard-kg_cross` | 0/4 columns align; no counterpart for diseaseName, disease, biomarkerCount, phenotypeCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG named | `prokn_cross` | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG named | `spoke-okn_cross` | 0/3 columns align; no counterpart for geneSymbol, traitName; values differ in weight; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `biobricks-aopwiki_cross` | 0/3 columns align; no counterpart for symbol, gene, assayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `biomarkerkg_cross` | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `digcfdekg_cross` | 0/4 columns align; no counterpart for geneSymbol, gene, diseaseEntryCount; values differ in weight; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `gene-expression-atlas-okn_cross` | 0/5 columns align; no counterpart for symbol, atlasGene, log2fc, adjPValue, isletDirection; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `ncipidkg_cross` | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `nde_cross` | 0/4 columns align; no counterpart for diseaseName, disease, datasetCount, treatingCompoundCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `oard-kg_cross` | 0/4 columns align; no counterpart for diseaseName, disease, biomarkerCount, phenotypeCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `prokn_cross` | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `rdkg_cross` | 0/4 columns align; no counterpart for phenotypeName, phenotype, totalSampleSize, logOddsRatio; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `spoke-genelab_cross` | 0/3 columns align; no counterpart for structure, spaceflightAssayCount, otherAssayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | `spoke-okn_cross` | 0/3 columns align; no counterpart for geneSymbol, traitName; values differ in weight; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `biobricks-aopwiki_cross` | 0/3 columns align; no counterpart for symbol, gene, assayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `biomarkerkg_cross` | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `digcfdekg_cross` | all 4 column names match; values differ in weight; rows match on the remaining 3 |
| mcp-proto-okn, all tools · KG not named | `gene-expression-atlas-okn_cross` | 0/5 columns align; no counterpart for symbol, atlasGene, log2fc, adjPValue, isletDirection; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `ncipidkg_cross` | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `nde_cross` | 0/4 columns align; no counterpart for diseaseName, disease, datasetCount, treatingCompoundCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `oard-kg_cross` | 0/4 columns align; no counterpart for diseaseName, disease, biomarkerCount, phenotypeCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `pankgraph_cross` | 0/3 columns align; no counterpart for processName, process, proteinCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `prokn_cross` | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `rdkg_cross` | 0/4 columns align; no counterpart for phenotypeName, phenotype, totalSampleSize, logOddsRatio; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `spoke-genelab_cross` | 0/3 columns align; no counterpart for structure, spaceflightAssayCount, otherAssayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | `spoke-okn_cross` | 0/3 columns align; no counterpart for geneSymbol, traitName; values differ in weight; rows still differ on the remaining 0 |

> Rows are compared whole, so an answer that finds the right rows and
> differs on a single field scores the same zero as a failed query.
> Read those as a question the prompt underdetermines, not as a
> capability gap.

## What made a difference

| Question | Setting | | | Change |
|---|---|---|---|---|
| What do these 6 tools add? | mcp-proto-okn, KG named | withheld 25% | all tools 36% | **+11%** |
| What is naming the KG worth? | mcp-proto-okn, all tools | KG not named 22% | KG named 36% | **+14%** |

## Question by question

Which question moved is invisible in the aggregates, and on a small
corpus it is most of the information.

### `biobricks-aopwiki_cross`

> For the key event titled "Epithelial Mesenchymal Transition", take the human genes it names as targets, and count for each how many distinct assays whose first experimental group is spaceflight and whose second experimental group is ground control report that gene as differentially expressed with an adjusted p-value at or below 0.05. Return gene symbol, gene IRI, and assay count for the top 10 by descending assay count, breaking ties alphabetically by gene symbol and then by gene IRI.

Answered by `biobricks-aopwiki`, `spoke-genelab`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 2/3 ⚠ | ✗ | 0.97 | 10.7 | `query` ×10.7, `get_schema` ×2, `submit_csv` ×1 | 331s | 238s | 0/3 columns align; no counterpart for symbol, gene, assayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 2/3 ⚠ | ✗ | 0.97 | 13.3 | `query` ×13.3, `get_schema` ×2.7, `list_graphs` ×1.3, `submit_csv` ×1, `route_query` ×0.7 | 273s | 174s | 0/3 columns align; no counterpart for symbol, gene, assayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 1/3 ⚠ | ✗ | 0.33 | 20.7 | `query` ×20.7, `submit_csv` ×1, `get_join_strategy` ×0.3 | 416s | 125s | 0/3 columns align; no counterpart for symbol, gene, assayCount; rows still differ on the remaining 0 |

_The answer key itself runs in 7.8s — the floor any agent query is judged against._

### `biomarkerkg_cross`

> Among proteins recorded both as a clinical biomarker diagnostic for some disease — as opposed to indicating risk, prognosis or ongoing status — and as the target of a key event in an adverse outcome pathway, return the 10 that appear in the most distinct adverse outcome pathways. Return gene symbol, protein accession, and pathway count, ordered by descending pathway count, then alphabetically by gene symbol, then by accession to break ties.

Answered by `biomarkerkg`, `biobricks-aopwiki`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 0/3 | ✗ | 0.01 | 18.3 | `query` ×17.7, `get_schema` ×2, `submit_csv` ×1.3, `multi_graph_query` ×0.7 | 222s | 22s | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 0/3 | ✗ | 0.00 | 16.3 | `query` ×15.7, `list_graphs` ×3.7, `get_schema` ×3, `route_query` ×1, `multi_graph_query` ×0.7, `submit_csv` ×0.7 | 210s | 38s | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 0/3 | ✗ | 0.47 | 40.7 | `query` ×40, `submit_csv` ×1.7, `get_join_strategy` ×1, `multi_graph_query` ×0.7 | 425s | 130s | 0/3 columns align; no counterpart for geneSymbol, accession, pathwayCount; rows still differ on the remaining 0 |

_The answer key itself runs in 0.8s — the floor any agent query is judged against._

### `digcfdekg_cross`

> For genes tied to the trait retinitis pigmentosa by a weighted gene-to-trait association, and that a rare-disease catalogue also links to at least one disease entry, return the top 10 by descending association weight — the numeric score attached to the gene-to-trait link. Return gene symbol, gene IRI, weight, and the number of distinct disease entries that catalogue links the gene to, breaking ties alphabetically by gene symbol and then by gene IRI.

Answered by `digcfdekg`, `rdkg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 2/3 ⚠ | ✗ | 0.87 | 15.7 | `query` ×15.3, `get_schema` ×2, `submit_csv` ×1, `multi_graph_query` ×0.3 | 153s | 24s | 3/4 columns align; no counterpart for weight; rows match on the remaining 3 |
| mcp-proto-okn, all tools · KG not named | 1/3 ⚠ | ✗ | 0.47 | 14.3 | `query` ×14, `get_schema` ×2, `list_graphs` ×2, `submit_csv` ×1, `route_query` ×0.7, `lookup_uri` ×0.3, `multi_graph_query` ×0.3 | 213s | 41s | all 4 column names match; values differ in weight; rows match on the remaining 3 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 2/3 ⚠ | ✗ | 0.67 | 24.3 | `query` ×24, `submit_csv` ×1, `lookup_uri` ×0.7, `get_join_strategy` ×0.3, `multi_graph_query` ×0.3 | 299s | 154s | 0/4 columns align; no counterpart for geneSymbol, gene, diseaseEntryCount; values differ in weight; rows still differ on the remaining 0 |

_The answer key itself runs in 1.0s — the floor any agent query is judged against._

### `gene-expression-atlas-okn_cross`

> For the study with accession E-MTAB-5477, take its differential-expression results with an adjusted p-value at or below 0.05, and keep the genes that a separate source also records as up- or down-regulated in type 1 diabetes in pancreatic beta cells. Return gene symbol, the gene IRI that the study's own results point at, log2 fold change, adjusted p-value, and that recorded direction of change in beta cells, for the top 10 by descending log2 fold change, breaking ties alphabetically by gene symbol and then by that gene IRI.

Answered by `gene-expression-atlas-okn`, `pankgraph`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 0/3 | ✗ | 0.00 | 28.3 | `query` ×27.7, `get_schema` ×2, `submit_csv` ×1, `multi_graph_query` ×0.7 | 342s | 65s | 0/5 columns align; no counterpart for symbol, atlasGene, log2fc, adjPValue, isletDirection; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 0/3 | ✗ | 0.03 | 33.3 | `query` ×33, `get_schema` ×3.3, `route_query` ×1.3, `list_graphs` ×1, `submit_csv` ×1, `multi_graph_query` ×0.3 | 323s | 76s | 0/5 columns align; no counterpart for symbol, atlasGene, log2fc, adjPValue, isletDirection; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 0/3 | ✗ | 0.19 | 42.7 | `query` ×41.7, `get_join_strategy` ×1, `multi_graph_query` ×1, `submit_csv` ×1, `lookup_uri` ×0.3 | 485s | 134s | 0/5 columns align; no counterpart for symbol, atlasGene, log2fc, adjPValue, isletDirection; rows still differ on the remaining 0 |

_The answer key itself runs in 9.7s — the floor any agent query is judged against._

### `ncipidkg_cross`

> Among proteins that take part — on either side — in a curated protein-to-protein signaling relationship annotated with the biological process protein ubiquitination, return the 10 carrying the most distinct annotated natural sequence variants on record elsewhere. Return protein symbol, protein IRI, and variant count, ordered by descending variant count, then alphabetically by protein symbol, then by protein IRI to break ties.

Answered by `ncipidkg`, `prokn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 0/3 | ✗ | 0.23 | 24 | `query` ×22.3, `get_schema` ×2, `multi_graph_query` ×1.7, `submit_csv` ×1, `get_join_strategy` ×0.3 | 343s | 98s | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 0/3 | ✗ | 0.00 | 10.7 | `query` ×10, `list_graphs` ×4.7, `get_schema` ×4.3, `submit_csv` ×1, `multi_graph_query` ×0.7, `route_query` ×0.3 | 213s | 29s | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 1/3 ⚠ | ✗ | 0.67 | 39 | `query` ×37.3, `multi_graph_query` ×1.7, `submit_csv` ×1, `get_join_strategy` ×0.3, `lookup_uri` ×0.3 | 458s | 161s | 0/3 columns align; no counterpart for symbol, protein, variantCount; rows still differ on the remaining 0 |

_The answer key itself runs in 0.6s — the floor any agent query is judged against._

### `nde_cross`

> List all diseases that are both the recorded health condition of at least one catalogued research dataset and treated by at least one compound. Return disease name, disease IRI, the number of distinct datasets, and the number of distinct treating compounds, ordered by descending dataset count, then descending compound count, then alphabetically by disease name to break ties.

Answered by `nde`, `spoke-okn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 2/3 ⚠ | ✗ | 0.69 | 12 | `query` ×11, `get_schema` ×2, `multi_graph_query` ×1, `submit_csv` ×1, `get_join_strategy` ×0.3 | 175s | 43s | 0/4 columns align; no counterpart for diseaseName, disease, datasetCount, treatingCompoundCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 2/3 ⚠ | ✗ | 0.67 | 8.7 | `query` ×7.7, `get_schema` ×3.3, `list_graphs` ×1.7, `get_join_strategy` ×1.3, `multi_graph_query` ×1, `submit_csv` ×1, `route_query` ×0.7 | 175s | 46s | 0/4 columns align; no counterpart for diseaseName, disease, datasetCount, treatingCompoundCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 2/3 ⚠ | ✗ | 0.71 | 21.3 | `query` ×20.7, `submit_csv` ×1, `multi_graph_query` ×0.7, `get_join_strategy` ×0.3 | 264s | 81s | 0/4 columns align; no counterpart for diseaseName, disease, datasetCount, treatingCompoundCount; rows still differ on the remaining 0 |

_The answer key itself runs in 0.3s — the floor any agent query is judged against._

### `oard-kg_cross`

> Among diseases that have both curated biomarkers recorded as diagnostic for them and electronic-health-record-derived associations to phenotypic features, return the 10 with the most distinct diagnostic biomarkers. Return disease name, disease IRI, biomarker count, and the number of distinct associated phenotypic features, ordered by descending biomarker count, then descending phenotype count, then alphabetically by disease name to break ties.

Answered by `oard-kg`, `biomarkerkg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 1/3 ⚠ | ✗ | 0.33 | 7 | `query` ×6, `get_schema` ×2, `multi_graph_query` ×1, `submit_csv` ×0.3 | 423s | 519s | 0/4 columns align; no counterpart for diseaseName, disease, biomarkerCount, phenotypeCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 0/3 | ✗ | 0.00 | 17 | `query` ×16, `get_schema` ×3.7, `list_graphs` ×1.7, `multi_graph_query` ×1, `submit_csv` ×1, `route_query` ×0.3 | 287s | 85s | 0/4 columns align; no counterpart for diseaseName, disease, biomarkerCount, phenotypeCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 0/3 | ✗ | 0.00 | 19.3 | `query` ×18.7, `lookup_uri` ×0.7, `multi_graph_query` ×0.7, `submit_csv` ×0.3 | 720s | 79s | 0/4 columns align; no counterpart for diseaseName, disease, biomarkerCount, phenotypeCount; rows still differ on the remaining 0 |

_The answer key itself runs in 5.0s — the floor any agent query is judged against._

### `pankgraph_cross`

> For the pancreatic-islet gene GCK, list the biological processes it is functionally annotated with, and for each report how many distinct proteins a separate source records as involved in that same process. Return process name, process IRI, and protein count for the top 10 by descending protein count, breaking ties alphabetically by process name and then by process IRI.

Answered by `pankgraph`, `prokn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 1/3 ⚠ | ✗ | 0.33 | 14.7 | `query` ×14.7, `get_schema` ×2, `submit_csv` ×0.3 | 643s | 7s | agent timed out after 900.0s |
| mcp-proto-okn, all tools · KG not named | 1/3 ⚠ | ✗ | 0.33 | 17.3 | `query` ×17, `get_schema` ×5.7, `list_graphs` ×1.7, `submit_csv` ×1, `multi_graph_query` ×0.3, `route_query` ×0.3 | 172s | 39s | 0/3 columns align; no counterpart for processName, process, proteinCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 0/3 | ✗ | 0.00 | 14 | `multi_graph_query` ×11.3, `query` ×2.7 | 900s | 82s | agent timed out after 900.0s |

_The answer key itself runs in 0.5s — the floor any agent query is judged against._

### `prokn_cross`

> Among chemicals recorded as detected at monitored locations and also present in a curated compound catalogue that is matched to them by chemical structure, return the 10 detected at the most distinct locations. Return chemical name, the shared structure identifier, molecular weight, and location count, ordered by descending location count, then alphabetically by chemical name, then by structure identifier to break ties.

Answered by `prokn`, `spoke-okn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 1/3 ⚠ | ✗ | 0.72 | 21 | `query` ×21, `get_schema` ×1.3, `submit_csv` ×1.3, `get_join_strategy` ×0.3 | 276s | 33s | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 0/3 | ✗ | 0.10 | 18.3 | `query` ×17.7, `get_schema` ×4.3, `list_graphs` ×2, `route_query` ×1, `submit_csv` ×1, `multi_graph_query` ×0.7, `get_join_strategy` ×0.3 | 260s | 39s | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 1/3 ⚠ | ✗ | 0.43 | 28.7 | `query` ×28, `submit_csv` ×1, `get_join_strategy` ×0.7, `multi_graph_query` ×0.7 | 258s | 87s | 0/4 columns align; no counterpart for chemicalName, structureKey, molecularWeight, locationCount; rows still differ on the remaining 0 |

_The answer key itself runs in 4.9s — the floor any agent query is judged against._

### `rdkg_cross`

> For Fabry disease, take the phenotypes curated as features of the disease and keep those that also appear in an electronic-health-record co-occurrence association between Fabry disease itself and that phenotype — not an association between the phenotype and some other disease — whose supporting study reports both a total sample size and a log odds ratio. Return phenotype name, phenotype IRI, total sample size, and log odds ratio for the 10 with the largest total sample size, one row per supporting study result, breaking ties alphabetically by phenotype name and then by phenotype IRI.

Answered by `rdkg`, `oard-kg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 1/3 ⚠ | ✗ | 0.33 | 14 | `query` ×14, `get_schema` ×2, `submit_csv` ×0.3 | 661s | 14s | agent timed out after 900.0s |
| mcp-proto-okn, all tools · KG not named | 0/3 | ✗ | 0.47 | 6.3 | `get_schema` ×6.3, `query` ×6.3, `list_graphs` ×1.7, `submit_csv` ×1, `route_query` ×0.7, `lookup_uri` ×0.3 | 181s | 33s | 0/4 columns align; no counterpart for phenotypeName, phenotype, totalSampleSize, logOddsRatio; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 1/3 ⚠ | ✗ | 0.54 | 21.7 | `query` ×21.3, `lookup_uri` ×0.7, `submit_csv` ×0.7, `multi_graph_query` ×0.3 | 536s | 119s | 0/4 columns align; no counterpart for phenotypeName, phenotype, totalSampleSize, logOddsRatio; rows still differ on the remaining 0 |

_The answer key itself runs in 5.1s — the floor any agent query is judged against._

### `spoke-genelab_cross`

> Two sources record which anatomical structures — organs and tissues, not cell types — their experiments examined: a spaceflight research repository, and a separate collection of expression assays that records the structure as a sample attribute. For the structures both sources record, return the 10 appearing in the most distinct assays of the separate collection. Count assays on both sides, and count them as follows. In the spaceflight repository, count every assay recorded against the structure, including the ground, vivarium and basal control assays it runs alongside the flown ones — do not restrict to assays flagged as flown. In the separate collection, count only its assays: that collection records the same sample attribute on its studies as well as on its assays, and the studies must not be counted. Return structure IRI, repository assay count, and separate-collection assay count, ordered by descending separate-collection assay count, then by structure IRI to break ties.

Answered by `spoke-genelab`, `gene-expression-atlas-okn`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 3/3 | ✓ | 1.00 | 7 | `query` ×6.7, `get_schema` ×2, `submit_csv` ×1, `list_graphs` ×0.3, `multi_graph_query` ×0.3 | 127s | 13s |  |
| mcp-proto-okn, all tools · KG not named | 2/3 ⚠ | ✗ | 0.87 | 8 | `query` ×7.3, `get_schema` ×4, `route_query` ×2.3, `list_graphs` ×1, `submit_csv` ×1, `multi_graph_query` ×0.7 | 214s | 11s | 0/3 columns align; no counterpart for structure, spaceflightAssayCount, otherAssayCount; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 1/3 ⚠ | ✗ | 0.63 | 17.3 | `query` ×17.3, `submit_csv` ×0.7 | 567s | 202s | 0/3 columns align; no counterpart for structure, spaceflightAssayCount, otherAssayCount; rows still differ on the remaining 0 |

_The answer key itself runs in 0.5s — the floor any agent query is judged against._

### `spoke-okn_cross`

> Take the genes recorded as associated with cardiomyopathy, and among the weighted gene-to-trait associations recorded for those same genes in a separate source, return the 10 with the highest weight — the numeric score attached to the gene-to-trait link. Return gene symbol, trait name, and weight, one row per gene-and-trait pair, ordered by descending weight, then alphabetically by gene symbol, then by trait name to break ties.

Answered by `spoke-okn`, `digcfdekg`.

Every column is a **per-attempt average**: *Exact* counts attempts that matched, and *Order*, *F1*, *Queries*, *Tools*, *Wall* and *Server* are means over the same attempts. *Order* ticks only if every attempt matched.

| Condition | Exact | Order | F1 | Queries | Tools called | Wall | Server | Notes |
|---|---|---|---|---|---|---|---|---|
| mcp-proto-okn, all tools · KG named | 0/3 | ✗ | 0.47 | 7.7 | `query` ×7.7, `submit_csv` ×1 | 404s | 8s | 0/3 columns align; no counterpart for geneSymbol, traitName; values differ in weight; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools · KG not named | 0/3 | ✗ | 0.00 | 28.3 | `query` ×27.7, `get_schema` ×4, `list_graphs` ×2.7, `submit_csv` ×1.7, `multi_graph_query` ×0.7, `lookup_uri` ×0.3, `route_query` ×0.3 | 391s | 186s | 0/3 columns align; no counterpart for geneSymbol, traitName; values differ in weight; rows still differ on the remaining 0 |
| mcp-proto-okn, all tools minus 6 tools · KG named | 0/3 | ✗ | 0.00 | 23.7 | `query` ×23.7, `submit_csv` ×2 | 369s | 74s | 0/3 columns align; no counterpart for geneSymbol, traitName; values differ in weight; rows still differ on the remaining 0 |

_The answer key itself runs in 18.0s — the floor any agent query is judged against._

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
