# Retail Turn Replay

A deterministic audit for annotated retail coaching conversations. Show *which* customer requirement changed, *when* it changed, and why an earlier recommendation is no longer current. Runs offline with Python 3.10+ and no packages or model keys.

```sh
python replay.py example.json
python -m unittest -v
```

In the fictional example an S17-W suggestion is current at turn 2. Adding a channel alone doesn't change its declared dependencies; changing intended use and budget at turn 4 makes it stale. Width remains sourced to turn 1. Turn 5 records an explicit abstention; it is not treated as silence.

## Input and output

One UTF-8 JSON object containing `events` (1–1,000). Turns start at 1 and are contiguous. Use `-` to read stdin. Input is limited to 2 MB, duplicate JSON keys and non-JSON constants are rejected. Output is JSON; exit 0 means replay completed, not that a recommendation is valid. Invalid input exits 2 and emits no report.

- `customer`: a non-empty patch with `set` and/or `clear`. Vocabulary: `width`, `use` and `channel` (lowercase labels); `sealed` (boolean); `budget` (three uppercase currency letters and nonnegative integer `minor`, at most 10^12). No currency conversion. Fields cannot be set and cleared at the same turn.
- `recommend`: unique `id`, `sku`, and a non-empty list of `depends_on` fields. If any is unset/cleared, no recommendation is current. A new recommendation replaces a previous current one; revalidation requires a new event and ID.
- `abstain`: structured `reason`, one of `missing-evidence`, `needs-clarification`, or `no-supported-match`. This withdraws any active recommendation.

Each timeline snapshot records state and the active recommendation ID at that moment. Repeating an identical value updates the field's source turn but does not invalidate a recommendation. A change to a dependency does, including a budget decrease that might still be affordable: this tool deliberately tells the caller to re-check rather than asserting that the item failed suitability. Reverting a change does not silently resurrect a suggestion. Cleared fields remain auditable; output distinguishes `unset`, `cleared`, and `known`. Recommendation snapshots retain the inputs on which they were issued.

## Evidence and boundaries

The bundled test compares a literal “keep the last SKU” baseline to the same events: it still returns S17-W after turn 4; replay marks it stale and separately records abstention. That is a distinction on this fixture, not a benchmark against another framework. [Rasa Forms](https://legacy-docs-oss.rasa.com/docs/rasa/forms/) offers slot filling and custom validation; this repository is a framework-independent post-annotation checker, not a replacement. It does not parse conversations, verify SKU facts, validate that caller-declared dependencies are complete, or contain any real shopper data. Add a separate catalog checker for business validity.

MIT · walker512. Independent project, not a contest entry or an official store integration.
