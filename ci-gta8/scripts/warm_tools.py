"""Reuse SDK history and host support from the same pinned compiler configuration."""
from pathlib import Path
from hashlib import sha256, file_digest
from shutil import copytree
import json
import os


def fingerprint(root):
    h = sha256()
    for folder in ("locks", "configs", "tools", "patches", "scripts", "ci"):
        for f in sorted((root / folder).rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts:
                continue
            if folder in ("scripts", "ci") and f.name not in (
                "release_api.py", "build-androidx.sh", "build-host-framework.sh",
                "build-sdk-history.sh", "build-host-openssl.sh", "setup-debian.sh",
                "run-debian.sh", "warm_tools.py", "source_inputs.py"):
                continue
            h.update(str(f.relative_to(root)).encode() + b"\0" + sha256(f.read_bytes()).digest())
    return h.hexdigest()


def inventory(mapping):
    files = {}
    size = 0
    for label, path in mapping.items():
        if not path.is_dir() or path.is_symlink():
            raise ValueError(f"Missing tool tree {label}")
        for p in sorted(path.rglob("*")):
            if p.is_symlink():
                raise ValueError("Tool cache must contain regular files")
            if not p.is_file():
                continue
            if p.suffix in (".key", ".pem", ".pk8", ".jks", ".p12"):
                raise ValueError("Unexpected signing material")
            size += p.stat().st_size
            with p.open("rb") as f:
                files[label + "/" + str(p.relative_to(path))] = file_digest(f,"sha256").hexdigest()
    return files, size


def prepare_tools(root, state, support, openssl, compile_support, env):
    support.mkdir()
    label = fingerprint(root)
    warm = root / "out" / "sdk-cache"
    receipt = warm / "inputs.json"
    targets = {"sdk": state/"sdk-history", "ssl": openssl/"openssl-3.5.9",
               "jars": support/"host-framework"}
    cached = {key: warm/key for key in targets}
    if receipt.is_file():
        record = json.loads(receipt.read_text())
        if record["label"] == label:
            files, size = inventory(cached)
            if files != record["files"]:
                raise RuntimeError("Invalid host support cache")
            for key, path in targets.items():
                copytree(cached[key], path, copy_function=os.link)
            print("Restored verified SDK/Java/OpenSSL tools", len(files), "files", size, "bytes")
            return
        print("Different SDK inputs. Rebuilding host tools.")
    compile_support(env, state / "source", openssl)
    if not receipt.exists():
        try:
            files, size = inventory(targets)
        except ValueError as exc:
            print("Not caching these host tools:", exc)
            return
        print("Host tool output bytes", size)
        if size > 780_000_000:
            print("Skipping cache to respect this repository's free storage budget.")
            return
        for key,path in targets.items():
            copytree(path, cached[key], copy_function=os.link)
        receipt.write_text(json.dumps({"label": label, "files": files}, sort_keys=True))


if __name__ == "__main__":
    # Key and authenticated inventory still use the same source fingerprint.
    print(fingerprint(Path(__file__).resolve().parents[1]))
