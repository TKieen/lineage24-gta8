"""Reuse only integrity-pinned public build inputs, never the hardware dump or outputs."""
from pathlib import Path
import os
import sys

base = Path(__file__).resolve().parents[1] / "out"
cache = base / "input-cache"
allowed = ("source-archives", "plan-archives")
limit = 7_100_000_000  # Three fixed caches together stay under the 10 GB default allowance.


def link(src, dest):
    if not src.is_file() or src.is_symlink() or src.parent.is_symlink():
        raise ValueError("Unexpected cache path")
    dest.parent.mkdir(exist_ok=True, parents=True)
    os.link(src, dest)


def restore(root=cache):
    # The fetcher still checks every selected archive's pinned tree or SHA-256.
    for folder in allowed:
        for p in sorted((root / folder).glob("*")):
            dest = base / folder / p.name
            if not dest.exists():
                link(p, dest)
    print("Restored pinned input candidates. Checksums will be verified.")


def collect():
    total = count = 0
    items = [p for folder in allowed for p in (base / folder).glob("*") if p.is_file()]
    # Prefer reusable small requests. Do not capture files outside the two lock stores.
    for p in sorted(items, key=lambda f: (f.stat().st_size, f.name)):
        if total + p.stat().st_size > limit:
            break
        link(p, cache / p.parent.name / p.name)
        count += 1
        total += p.stat().st_size
    print(f"Selected {count}/{len(items)} immutable inputs ({total} bytes).")
    if not count:
        raise ValueError("Missing source inputs")


extra = base / "large-inputs"


def extra_inputs():
    # The first cache holds ~6.58 GB compressed. Keep a single extra key
    # and cap its total raw files to 2 GB. Include only missing large downloads.
    n = 0
    for folder in allowed:
        for p in sorted((base / folder).glob("*"), key=lambda x: -x.stat().st_size):
            if (cache / folder / p.name).exists() or not p.is_file():
                continue
            if n + p.stat().st_size <= 2_000_000_000:
                link(p, extra / folder / p.name)
                n += p.stat().st_size
    print(f"Selected {n} additional public input bytes")
    with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
        print("nonempty=" + str(n > 0).lower(), file=stream)


if __name__ == "__main__":
    {"collect": collect, "restore": restore, "extra": extra_inputs,
     "reuse-extra": lambda: restore(extra)}[sys.argv[1]]()
