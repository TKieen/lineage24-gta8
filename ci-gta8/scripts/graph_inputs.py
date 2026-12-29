# SPDX-License-Identifier: Apache-2.0
"""Check declared Ninja leaves from the OTA, validation and MiniDebugInfo graphs."""
import json
import os
import sys


def emit_leaves(graph, stream, seen):
    # One record per unique external input. No generated or phony outputs.
    for node, sources in graph.inputs.items():
        sample = None
        for name in sources:
            if name in graph.producer or name in seen:
                continue
            seen.add(name)
            if sample is None:
                sample = min(graph.outputs.get(node, ()), default=graph.rules[node])
            stream.write(json.dumps([name, sample], ensure_ascii=True) + "\n")


def check(stream, output):
    # Must run in the actual bwrap mount namespace and /mnt/source cwd.
    count = missing = 0
    for row in stream:
        name, consumer = json.loads(row)
        count += 1
        try:
            os.stat(name)
        except OSError as exc:
            reason = "dangling symlink" if os.path.islink(name) else exc.strerror
            print("GTA8_MISSING", json.dumps({"input": name, "needed_by": consumer,
                                             "reason": reason}), file=output)
            missing += 1
    print(f"Checked {count} declared Ninja leaves, {missing} unavailable.", file=output, flush=True)
    if not count:
        raise ValueError("Empty graph input inventory")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(check(sys.stdin, sys.stderr))
