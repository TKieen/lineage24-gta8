"""Bound the optional Soong checkpoint. Never reuse workers, OTA or device dumps."""
from hashlib import file_digest, sha256
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MAX_SIZE = 1_450_000_000


def identity():
    """Key changes with the source, toolchain and hardware, independently of scheduling."""
    h = sha256(b"gta8-graph-v1\0")
    for folder in ("locks", "configs", "tools", "patches", "build-common", "ci", "scripts"):
        for f in sorted((ROOT / folder).rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts or ".git" in f.parts:
                continue
            if folder == "scripts" and (f.name.startswith("test_") or f.name in (
                    "handoff.py", "preflight.py", "measure.py")):
                continue
            content = f.read_bytes().replace(b"\r\n", b"\n")
            # The checkpoint precedes sharding and worker projection. Keep the
            # scanner, parser and all definitions used to collect the graph.
            if folder == "scripts" and f.name == "plan.py":
                content = (content.split(b"\ndef label(", 1)[0]
                           + content[content.index(b"\ndef build_outputs("):content.index(b"\ndef project_manifests(")]
                           + content[content.index(b"\ndef ninja_path("):content.index(b"\ndef audit_stages(")])
            if folder == "scripts" and f.name == "stage.py":
                content = content.split(b"\ndef pack_support(", 1)[0]
            h.update(str(f.relative_to(ROOT)).encode() + b"\0" + sha256(content).digest())
    info = json.loads((ROOT / "out/hardware/receipt.json").read_bytes())
    h.update(info["hardware_tree_sha256"].encode("ascii"))
    return h.hexdigest()


def digest(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def save(directory, label, graph, members, pack):
    if directory.exists():
        return
    if shutil.disk_usage(graph).free < 11 * 2**30:
        print("Low disk space. Skipping optional graph cache.")
        return
    directory.mkdir()
    archive = directory / "graph.tar.zst"
    pack(graph, archive, members)
    if archive.stat().st_size > MAX_SIZE:
        print(f"Graph archive exceeds cache budget ({archive.stat().st_size} bytes).")
        archive.unlink()
        return
    data = {"key": label, "sha256": digest(archive)}
    (directory / "receipt.json").write_text(json.dumps(data))
    print("Prepared Soong checkpoint", archive.stat().st_size, "bytes", flush=True)


def restore(directory, label, graph, entry):
    receipt = directory / "receipt.json"
    if not receipt.is_file():
        return False
    archive = directory / "graph.tar.zst"
    data = json.loads(receipt.read_bytes())
    if (data["key"] != label or archive.is_symlink() or archive.stat().st_size > MAX_SIZE
            or digest(archive) != data["sha256"]):
        print("Graph cache failed identity or digest checks. Regenerating.")
        return False
    graph.mkdir()
    subprocess.run(["tar", "--extract", "--zstd", "--no-same-owner", "--no-same-permissions",
                    "--file", archive, "--directory", graph], check=True)
    for item in ("graph.dot", "validations.txt", "configured.tar.zst", f"manifests/{entry}"):
        if not (graph / item).is_file() or (graph / item).is_symlink():
            raise ValueError(f"Incomplete graph checkpoint: {item}")
    print("Restored matching Soong graph. Recomputing and checking all worker matrices.", flush=True)
    return True


if __name__ == "__main__":
    print(identity())
