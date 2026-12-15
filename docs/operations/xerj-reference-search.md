# Bounded XERJ reference searches

On XERJ v1.0.0-rc.99, a scoped `xerj search` miss can trigger a second,
unscoped `GET /_cat/indices`. On the shared node that request exceeded 15
seconds even while cluster health was green. A restart did not clear it.
Use the native batch client for scoped lookups that may miss. It also works
with a single query. Use the same prefix as the original autoindex command.

```sh
XERJ_DISABLE_FEEDBACK=true timeout 4 xerj batch-search --input - <<'JSON'
{"prefix":"ahb13agg77413","size":1,"queries":[{"query":"benchmark abort"},{"query":"validate host"},{"query":"TelemetrySampler"}]}
JSON
```

This example uses a local validation index. The expected outcomes in order
are `abstain`, `hits` (validate.yml), and `abstain`. A missing symbol here
says nothing about other indexes or the working tree. Read the returned
citation and verify the current file and line before using a hit.

Only `abstain` indicates a completed search with no hits. Treat exit 124 as
a deadline, exit 3 as an item error, and other nonzero exits as failures.
Keep private queries local. Avoid reranking and global catalog scans.
No service restart or index changes are needed for this client path.

## Single-query contract

For ordinary scoped search and definition lookups in this checkout, request
native JSON once and display each passage with its file and line. A completed
empty result must return promptly. Propagate client errors and reject partial,
malformed or timed-out responses. Preserve explicit JSON, custom options,
other working directories and server invocations unchanged.

The local launcher at ~/.local/bin/xerj delegates ordinary four-argument
search and def calls under this checkout to an installed copy of
scripts/xerj-scoped.py. A question mark means the index supplied no line
number. The original executable remains at ~/.local/bin/xerj-rc99 and
handles server startup and every other command. To undo this local change
while rc.99 is installed, run `mv ~/.local/bin/xerj-rc99 ~/.local/bin/xerj`.
The global catalog endpoint remains slow. For other checkouts or additional
options, append `--json` to the native search or def command.

## Catalog diagnostics

On this rc.99 node with 1,971 active shards, use the name resolver for index discovery.

```sh
curl -fsS --max-time 4 'http://localhost:9200/_resolve/index/*' | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["indices"]))'
```

The resolver returns names and attributes only. Request storage statistics for one exact index with `/_cat/indices/<index>?format=json`. A scoped request completed in 25 ms while the global catalog took 46.14 seconds. Even selecting just the index column exceeded 12 seconds. These measurements are local observations.

A native scoped search may mix file titles with code hits. Preserve the path and title for a file hit without a passage. Reject a hit without any usable text.

Autoindex has a separate startup bottleneck. A single-file run with one worker exited 124 after 45 seconds in the starting phase. A loopback recorder observed GET /, GET /_cat/allocation?format=json (about three seconds), then POST /autoindex-catalog/_search. Replaying its exact 500-row doc_kind=run filter directly exceeded 65 seconds without response bytes (curl 28). The index-specific catalog reported 81,670 documents. The name resolver cannot replace this query because prefix ownership depends on run metadata. Do not bypass ownership validation or delete shared catalog records.

Treat HTTP 200 with `timed_out=true` as an ownership lookup failure, even
when every shard reports success. The 500-row request returned that result
after 60.01 seconds with zero hits. Setting the request body timeout to 90s
still exceeded a 100-second client deadline. Neither result establishes that
a prefix is available.

For diagnosis, inspect the user service journal for `slow search_inner phase
breakdown` on autoindex-catalog. On December 15, 2026 at 06:54:12 UTC, a
one-hit probe spent 17,361 ms in segment_loop, 4 ms in hydrate+corpus and
2 ms in aggs+page. This probe used early termination and cannot establish
ownership. The full request needs separate timing evidence.

## Single-worker reference indexing

The local launcher in this checkout recognizes the following form with
XERJ_URL unset and a lowercase alphanumeric prefix matching the folder name.
Use a fresh prefix and a reviewed folder containing only allowed source files.

```sh
XERJ_DISABLE_FEEDBACK=true timeout 85 xerj autoindex "$HOME/xerj-references/$prefix" --prefix "$prefix" --workers 1
```

The adapter in scripts/xerj-scoped.py forwards to the existing local engine.
It requests the startup run list in document order and requires a complete
exact count with unique IDs, valid roots and prefixes, and all shards
successful before allowing writes. More than 1,500 runs will fail validation.
The native client still evaluates ownership. The temporary loopback URL in
the native client's follow-up examples expires at exit. Omit that URL for
subsequent search and def commands. Other autoindex forms use native rc.99.

A single scoped search or definition request has a 12-second client deadline
to accommodate slow first reads. No automatic retry runs. A named result
can display its name. An identified path-only hit displays an explicit
missing-passage notice, preserving earlier definitions. Incomplete shard
coverage fails the whole lookup even if the failure count is zero.

For identified document hits without passages, the displayed line falls
back to the document's start_line when available. It marks the start of
the indexed section. A match_line takes precedence. Missing shard totals
or successful counts cannot establish complete coverage.
