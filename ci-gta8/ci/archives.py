"""Reuse only integrity-pinned public build inputs, never the hardware dump or outputs."""
from pathlib import Path
import os
import sys

base = Path(__file__).resolve().parents[1] / "out"
cache = base / "input-cache"
allowed = ("source-archives", "plan-archives")
limit = 8_000_000_000  # one immutable cache, under the 10 GB default allowance


def link(src, dest):
    if not src.is_file() or src.is_symlink() or src.parent.is_symlink():
        raise ValueError("Unexpected cache path")
    dest.parent.mkdir(exist_ok=True, parents=True)
    os.link(src, dest)


def restore():
    # The fetcher still checks every selected archive's pinned tree or SHA-256.
    for folder in allowed:
        for p in sorted((cache / folder).glob("*")):
            link(p, base / folder / p.name)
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


if __name__ == "__main__":
    {"collect": collect, "restore": restore}[sys.argv[1]]()
