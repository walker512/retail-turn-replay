"""Replay explicitly annotated customer requirements without guessing intent."""
from __future__ import annotations
import argparse
import json
import re
import sys
from pathlib import Path

MAX_BYTES = 2_000_000
MAX_EVENTS = 1000
MAX_MINOR = 10**12
FIELDS = {"width", "use", "budget", "channel", "sealed"}
LABEL = re.compile(r"[a-z][a-z0-9-]{0,39}")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
REASONS = {"missing-evidence", "needs-clarification", "no-supported-match"}


def fail(path, message):
    raise ValueError(f"{path}: {message}")


def shape(value, required, path, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) <= set(required) | set(optional):
        fail(path, "unexpected or missing fields")


def value_for(name, value, path):
    if name in {"width", "use", "channel"} and isinstance(value, str) and LABEL.fullmatch(value):
        return value
    if name == "sealed" and type(value) is bool:
        return value
    if name == "budget":
        shape(value, {"currency", "minor"}, path)
        code, minor = value["currency"], value["minor"]
        if isinstance(code, str) and re.fullmatch("[A-Z]{3}", code) and type(minor) is int and 0 <= minor <= MAX_MINOR:
            return {"currency": code, "minor": minor}
    fail(path, "invalid requirement value")


def strings(value, permitted, path):
    if not isinstance(value, list) or any(not isinstance(item, str) or item not in permitted for item in value):
        fail(path, "expected a list of known fields")
    if len(set(value)) != len(value):
        fail(path, "duplicate field")
    return set(value)


def replay(payload):
    """Return deterministic replay output or raise ValueError on invalid input."""
    shape(payload, {"events"}, "$")
    events = payload["events"]
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS:
        fail("events", f"expected 1..{MAX_EVENTS} events")
    state, history, recommendations, abstentions, transitions = {}, [], {}, [], []
    active = None
    for turn, event in enumerate(events, 1):
        path = f"events[{turn - 1}]"
        if not isinstance(event, dict) or type(event.get("turn")) is not int or event["turn"] != turn:
            fail(path, f"expected contiguous turn {turn}")
        kind = event.get("kind")
        if kind == "customer":
            shape(event, {"turn", "kind"}, path, {"set", "clear"})
            updates = event.get("set", {})
            if not isinstance(updates, dict) or not set(updates) <= FIELDS:
                fail(path + ".set", "expected known fields")
            clear = strings(event.get("clear", []), FIELDS, path + ".clear")
            if clear & set(updates) or not (clear or updates):
                fail(path, "require a non-empty patch with disjoint set/clear")
            changed = set()
            for key in sorted(clear | set(updates)):
                previous = state.get(key)
                if key in clear:
                    new = {"status": "cleared"}
                else:
                    new = {"status": "known", "value": value_for(key, updates[key], path + ".set." + key)}
                if previous is None or any(previous.get(k) != v for k, v in new.items()):
                    changed.add(key)
                state[key] = dict(new, source_turn=turn)
            if active is not None and changed & set(active["depends_on"]):
                active["status"] = "stale"
                active["stale_at_turn"] = turn
                active["changed_fields"] = sorted(changed & set(active["depends_on"]))
                transitions.append({"turn": turn, "recommendation_id": active["id"], "status": "stale"})
                active = None
        elif kind == "recommend":
            shape(event, {"turn", "kind", "id", "sku", "depends_on"}, path)
            rid, sku = event["id"], event["sku"]
            if any(not isinstance(v, str) or not IDENTIFIER.fullmatch(v) for v in (rid, sku)) or rid in recommendations:
                fail(path, "invalid SKU or invalid/duplicate recommendation ID")
            fields = strings(event["depends_on"], FIELDS, path + ".depends_on")
            if not fields:
                fail(path + ".depends_on", "recommendations must name dependencies")
            # A missing requirement can never yield an active, apparently confirmed recommendation.
            unknown = sorted(key for key in fields if state.get(key, {}).get("status") != "known")
            status = "missing-requirement" if unknown else "current"
            current = {"id": rid, "sku": sku, "turn": turn, "status": status,
                       "depends_on": {key: state.get(key, {"status": "unset"}) for key in sorted(fields)},
                       "missing_fields": unknown}
            recommendations[rid] = current
            if active is not None:
                active["status"] = "superseded"
                active["superseded_at_turn"] = turn
                transitions.append({"turn": turn, "recommendation_id": active["id"], "status": "superseded"})
            active = current if not unknown else None
            transitions.append({"turn": turn, "recommendation_id": rid, "status": status})
        elif kind == "abstain":
            shape(event, {"turn", "kind", "reason"}, path)
            reason = event["reason"]
            if not isinstance(reason, str) or reason not in REASONS:
                fail(path + ".reason", "unknown abstention reason")
            if active is not None:
                active["status"] = "withdrawn"
                active["withdrawn_at_turn"] = turn
                transitions.append({"turn": turn, "recommendation_id": active["id"], "status": "withdrawn"})
            active = None
            abstentions.append({"turn": turn, "reason": reason})
        else:
            fail(path + ".kind", "expected customer, recommend, or abstain")
        history.append({"turn": turn, "requirements": dict(state),
                        "active_recommendation_id": active["id"] if active else None})
    return {"requirements": state, "timeline": history, "recommendations": list(recommendations.values()),
            "transitions": transitions, "abstentions": abstentions,
            "active_recommendation_id": active["id"] if active else None}


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key}")
        obj[key] = value
    return obj


def invalid_constant(token):
    raise ValueError(f"invalid JSON constant: {token}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="UTF-8 event JSON path, or - for stdin")
    args = parser.parse_args(argv)
    try:
        if args.file == "-":
            data = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            with Path(args.file).open("rb") as source:
                data = source.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError(f"input exceeds {MAX_BYTES} bytes")
        report = replay(json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_constant))
    except (OSError, ValueError, RecursionError) as error:
        print(f"retail-turn-replay: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
