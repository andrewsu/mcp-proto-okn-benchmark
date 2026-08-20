"""Benchmark harness for MCP servers over the Proto-OKN knowledge graphs.

A benchmark corpus is a directory of ``.rq`` files. Each pairs a prose
``#+ summary:`` — the PROMPT given to the agent under test — with a hand-written
SPARQL query, the ANSWER KEY. The harness:

1. runs the answer keys against the OKN federation endpoint to build ground
   truth (:mod:`okn_benchmark.reference`);
2. puts an agent in front of an MCP server through a filtering proxy
   (:mod:`okn_benchmark.proxy`), which decides how much of that server the agent
   is allowed to see;
3. scores the CSV the agent submits against the ground truth
   (:mod:`okn_benchmark.score`).

The proxy is what makes the ablation possible: it re-exposes a chosen subset of
the server's tools, strips or forwards the server's MCP instructions, injects the
``submit_csv`` answer channel, and times every call.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
