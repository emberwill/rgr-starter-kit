# Rewrite and flip probes

A probe asks a local scorer to rank a meaning-preserving rewrite above a small change to the request. The export command drafts lint fixtures when a mapped finding distinguishes the two.

```sh
python checks/rgr_probe.py to-fixtures --out probe-drafts --now 2026-12-05T12:00:00Z
```

Each [probe](../probes/halifax/) has `id`, `job`, `reference`, `rewrite`, `flip`, `flip_type`, `flip_detail` and `why`. A flip changes one constraint by negation, modality, date or time, number, or sentence removal. A rewrite preserves all constraints. Review both before measuring. The included Halifax set has ten pairs.

The `run` subcommand accepts the built-in `difflib` sequence ratio or `token-jaccard` token overlap with `--scorer`. On this set both fail all ten pairs. A tie also fails. Reports show both scores, totals by flip type, and errors. Exit 0 means scoring completed. Exit 2 means bad input or a scorer error.

A local scorer command reads a JSON object with `reference` and `candidate` on stdin and prints one finite number. It runs separately for each candidate with your permissions. The default `--timeout` is ten seconds per invocation. Use `--probes` for a different directory and `--json` for structured output.

Drafts are marked `draft: true`, identify their source probe and live outside the active fixture tree. The exporter lists uncovered probes and reports other unresolved findings on clean drafts as `unexpected_finding`. Review both sides before promoting a pair through the [ratchet](ratchet.md).

A small probe set shows whether a scorer can tell these pairs apart. It doesn't estimate how the scorer will do on your job's real outputs.
