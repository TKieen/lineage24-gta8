#!/usr/bin/env python3
"""Verified CI transfers and an explicit, digest-pinned image-only recovery path."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import IncompleteRead
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "out/split/arm64-v8a"
PLAN = STATE / "plan"
TREE = STATE / "work/soong-avd-probe"
SHARE = STATE / "handoff"
OTA = "lineage_gta8-ota.zip"
CHUNK = 2**20
RESERVE = 8 * 2**30
STAGE = re.compile(r"[a-z0-9][a-z0-9_-]{0,95}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
KEYS = (".jks", ".keystore", ".pfx", ".pk8", ".p12", ".key", ".key.pem", ".priv", ".private")


def check(condition, msg):
    if not condition:
        raise ValueError(msg)


def path_ok(name):
    parsed = PurePosixPath(name)
    check(bool(parsed.parts) and not parsed.is_absolute() and ".." not in parsed.parts
          and not re.search(r"[\x00-\x1f]", name), "Unsafe handoff member")
    check(not name.lower().endswith(KEYS) and not {".git", ".ssh", ".gnupg"}.intersection(parsed.parts),
          "Refusing credentials or signing material in stage outputs")
    return name


def run_info():
    repo = os.environ["GITHUB_REPOSITORY"]
    run = os.environ["GITHUB_RUN_ID"]
    commit = os.environ["GITHUB_SHA"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    check(re.fullmatch(r"[\w.-]+/[\w.-]+", repo) and run.isdecimal() and attempt.isdecimal()
          and re.fullmatch(r"[0-9a-f]{40}", commit), "Bad run identity")
    check(os.environ["GITHUB_REF"] == "refs/heads/main" and
          os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch", "Manual main run required")
    return dict(repo=repo, run=run, commit=commit, attempt=int(attempt), product="lineage_gta8")


def summary(value):
    print(value, flush=True)
    if filename := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(filename, "a") as f:
            print(value, file=f)


def output(k, value):
    check("\n" not in value and "\r" not in value, "Bad output value")
    with open(os.environ["GITHUB_OUTPUT"], "a") as f:
        print(f"{k}={value}", file=f)


def room(n=0):
    check(shutil.disk_usage(STATE).free > n + RESERVE, "8 GiB reserve reached during handoff")


def sha(f):
    return hashlib.file_digest(f, "sha256").hexdigest()


def filename(stage):
    return OTA if stage == 'image' else f'{stage}.tar.zst'


def seal(stage):
    """Only the tightly scoped upload directory is passed to upload-artifact."""
    check(STAGE.fullmatch(stage), "Invalid stage")
    item = STATE / filename(stage)
    check(item.is_file() and not item.is_symlink() and item.stat().st_size > 0, "Missing stage file")
    with item.open("rb") as f:
        digest = sha(f)
    plan = digest if stage == 'plan' else os.environ["GTA8_PLAN_SHA256"]
    check(DIGEST.fullmatch(plan), "Plan digest missing")
    data = dict(**run_info(), stage=stage, file=item.name, bytes=item.stat().st_size,
                sha256=digest, plan=plan)
    SHARE.mkdir()
    item.replace(SHARE / item.name)
    (SHARE / "receipt.json").write_text(json.dumps(data, sort_keys=True) + "\n")
    if stage == "plan":
        output("digest", digest)
    summary(f"Export {stage}: {data['bytes']:,} bytes. SHA-256 {digest}")


def github(path):
    # Add an unredirected header only for requests to api.github.com.
    # The single-use HTTPS artifact redirect must not get the repository token.
    req = Request("https://api.github.com/repos/" + run_info()["repo"] + "/actions/" + path)
    req.add_unredirected_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    req.add_header("Accept", "application/vnd.github+json")
    return urlopen(req, timeout=180)


def inventory():
    here = run_info()
    rows = {}
    for page in range(1, 21):
        path = f"runs/{here['run']}/artifacts?per_page=100&page={page}"
        with github(path) as res:
            batch = json.load(res)["artifacts"]
        for artifact in batch:
            m = re.fullmatch(r"gta8-([a-z0-9][a-z0-9_-]{0,95})-try([0-9]+)", artifact["name"])
            if not m or artifact.get("expired"):
                continue
            stage, att = m.group(1), int(m.group(2))
            if att > here["attempt"] or (stage in rows and att < rows[stage][0]):
                continue
            wr = artifact.get("workflow_run")
            if wr:
                check(str(wr["id"]) == here["run"] and wr["head_sha"] == here["commit"],
                      "Foreign artifact")
            rows[stage] = att, artifact
        if len(batch) < 100:
            break
    return rows


def get_artifact(row, dest):
    att, entry = row
    artifact_id = int(entry["id"])
    n = int(entry["size_in_bytes"])
    expected = entry["digest"].removeprefix("sha256:")
    check(n > 0 and DIGEST.fullmatch(expected), "Invalid artifact metadata")
    # Remove only this function's temporary, unverified partial transfer on retry.
    dest.unlink(missing_ok=True)
    room(n)
    acc = hashlib.sha256()
    with github(f"artifacts/{artifact_id}/zip") as reply, dest.open("wb") as f:
        check(reply.url.startswith("https://"), "Expected HTTPS artifact")
        while chunk := reply.read(CHUNK):
            f.write(chunk)
            acc.update(chunk)
            check(f.tell() <= n, "Artifact exceeds declared size")
    if dest.stat().st_size != n:
        raise IncompleteRead(b"", n - dest.stat().st_size)
    check(acc.hexdigest() == expected, "Artifact SHA-256 mismatch")
    return att


def stream_tar(stream, target, allow):
    """Read one verified zstd tar from a ZIP. Extract only the graph-selected paths."""
    target.mkdir(parents=True, exist_ok=True)
    cmd = ["tar", "--extract", "--zstd", "--no-same-owner", "--no-same-permissions",
           "--file=-", "--directory", str(target)]
    with tempfile.TemporaryDirectory(dir=STATE) as td:
        if allow is not None:
            if not allow:
                return
            selection = Path(td) / "files"
            with selection.open("xb") as f:
                for name in allow:
                    f.write(os.fsencode(path_ok(name)) + b"\0")
            cmd += ["--no-recursion", "--null", "--verbatim-files-from", "--files-from", str(selection)]
        # The plan is an allowlisted archive from this same run and SHA; never restore on another run.
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}
        # GNU tar and its zstd child do not need the GitHub API credential.
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, start_new_session=True, env=env) as p:
            try:
                count = 0
                while block := stream.read(CHUNK):
                    if count % 8 == 0:
                        room()
                    p.stdin.write(block)
                    count += 1
                p.stdin.close()
                check(p.wait() == 0, "Parent unpack failed")
                room()
            except BaseException:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGTERM)
                raise


def download_one(stage, row, local):
    for attempt in range(4):
        try:
            return get_artifact(row, local)
        except (HTTPError, URLError, TimeoutError, IncompleteRead, ConnectionError) as err:
            if attempt == 3:
                raise RuntimeError(f"Could not read '{stage}' artifact ({type(err).__name__})") from None
            time.sleep(5 * (attempt + 1))


def restore_one(stage, row, plan_digest, allow, *, origin=None, download=None):
    check(STAGE.fullmatch(stage), "Bad dependency")
    here = run_info() if origin is None else dict(origin)
    with tempfile.TemporaryDirectory(dir=STATE) as td:
        local = Path(td) / "parent.zip"
        if download is None:
            source_attempt = download_one(stage, row, local)
        else:
            file, future = download
            source_attempt = future.result()
            file.replace(local)
        with ZipFile(local) as z:
            member = filename(stage)
            check(sorted(z.namelist()) == sorted([member, "receipt.json"]), "Unexpected artifact members")
            check(z.getinfo("receipt.json").file_size <= 4096, "Bad receipt size")
            proof = json.loads(z.read("receipt.json"))
            check(proof["plan"] == plan_digest, "Parent was built from a different plan")
            check(proof["bytes"] == z.getinfo(member).file_size > 0, "Stage length mismatch")
            check(0 < source_attempt <= here["attempt"], "Invalid run attempt")
            here["attempt"] = source_attempt
            check(all(proof[k] == v for k, v in here.items()), "Wrong workflow ID or commit")
            check(proof["stage"] == stage and proof["file"] == member, "Wrong stage")
            with z.open(member) as f:
                digest = sha(f)
            check(digest == proof["sha256"], "Payload SHA-256 mismatch")
            if stage == "plan":
                check(digest == plan_digest, "The downloaded plan does not match plan job output")
            if stage == "image":
                room(proof["bytes"])
                with z.open(member) as f, (STATE / member).open("xb") as dest:
                    shutil.copyfileobj(f, dest, CHUNK)
            else:
                with z.open(member) as f:
                    stream_tar(f, PLAN if stage == "plan" else TREE, allow)
        summary(f"Restored {stage} from attempt {source_attempt}: {proof['bytes']:,} bytes. SHA-256 verified.")


def restore_prefetched(parents, catalog, digest, origin):
    """Overlap up to three verified downloads. Extraction stays strictly serial."""
    names = [p for p, paths in parents.items() if paths]
    check(origin is not None and set(names) | {"plan"} == set(catalog), "Frozen inputs required")
    sizes = sorted((int(catalog[p][1]["size_in_bytes"]) for p in names), reverse=True)
    room(sum(sizes[:3]))
    summary(f"Prefetching three inputs at a time. Restoring {len(names)} parents in verified order.")
    with tempfile.TemporaryDirectory(dir=STATE) as temp, ThreadPoolExecutor(max_workers=3) as pool:
        active = {}
        for i, parent in enumerate(names):
            for name in names[i:i+3]:
                if name not in active:
                    check(STAGE.fullmatch(name), "Invalid parent stage")
                    file = Path(temp) / (name + ".zip")
                    active[name] = file, pool.submit(download_one, name, catalog[name], file)
            restore_one(parent, catalog[parent], digest, parents[parent], origin=origin,
                        download=active.pop(parent))


def frozen_image_inputs(stage, digest):
    """Resume the final packaging job from exactly the 28 inputs already used by run 8."""
    here = run_info()
    check(stage == "image" and here["repo"] == "TKieen/lineage24-gta8", "Image recovery only")
    lock = json.loads((ROOT.parent / "config/package-8.json").read_text())
    check(lock["run"] == "52569146700" and lock["commit"] == "0de4f88633d183f42d6998749a385bf651ed1fe9"
          and digest == lock["plan"] == "bb80e10145a972a75c1636e6e06b541847cd3d6aca0039f4e885b9e3960beb89",
          "Unrecognized plan snapshot")
    for path, expected in lock["source"].items():
        actual = subprocess.check_output(
            ["git", "-C", str(ROOT.parent), "rev-parse", "HEAD:" + path_ok(path)],
            text=True, env={"PATH": "/usr/bin:/bin"}
        ).strip()
        check(actual == expected, f"Different build input {path}")
    check(len(lock["artifacts"]) == 28 and "plan" in lock["artifacts"], "Incomplete packaging inputs")
    origin = dict(here, run=lock["run"], commit=lock["commit"], attempt=1)
    rows = {
        name: (1, dict(id=a["id"], size_in_bytes=a["bytes"], digest="sha256:" + a["sha256"]))
        for name, a in lock["artifacts"].items()
    }
    summary(f"Restoring only exact prior inputs from {origin['run']}, commit {origin['commit']}.")
    return origin, rows


def restore(stage):
    """Only the runner's host reads Actions artifacts; no token enters the build container."""
    STATE.mkdir(parents=True, exist_ok=True)
    room()
    digest = os.environ["GTA8_PLAN_SHA256"]
    check(DIGEST.fullmatch(digest) and STAGE.fullmatch(stage), "Bad plan SHA-256 or stage name")
    catalog = {}
    origin = None
    if os.environ.get("GTA8_FROZEN_IMAGE_INPUTS") == "true":
        origin, catalog = frozen_image_inputs(stage, digest)
    def get(name):
        nonlocal catalog
        if origin is not None:
            check(name in catalog, "Undeclared frozen input " + name)
            return catalog[name]
        for attempt in range(4):
            if name in catalog:
                return catalog[name]
            if attempt:
                time.sleep(5 * attempt)
            try:
                catalog = inventory()
            except (HTTPError, URLError, TimeoutError, IncompleteRead, ConnectionError) as err:
                if attempt == 3:
                    raise RuntimeError(f"Cannot list this run's artifacts ({type(err).__name__})") from None
        if name not in catalog:
            raise RuntimeError(f"Missing or expired dependency {name}. Start a fresh workflow run.")
        return catalog[name]

    if stage == "verify":
        restore_one("image", get("image"), digest, None)
        return
    restore_one("plan", get("plan"), digest, None, origin=origin)
    plan = json.loads((PLAN / "plan.json").read_text())
    check(plan["abi"] == "arm64-v8a", "Not an arm64-v8a plan")
    parents = plan["stages"][stage]["parents"]
    if origin is not None:
        check({p for p, paths in parents.items() if paths} | {"plan"} == set(catalog),
              "Frozen transfer list differs from the authenticated plan")
    for parent, paths in parents.items():
        check(parent not in ("plan", "image", "verify") and parent != stage, "Invalid parent stage")
        check(parent in plan["stages"], "Unknown parent")
        check(set(paths).issubset(plan["stages"][parent]["exports"]), "Dependency is not exported")
    if origin is not None and os.environ.get("GTA8_B5_PREFETCH") == "true":
        restore_prefetched(parents, catalog, digest, origin)
    else:
        for parent, paths in parents.items():
            if paths:
                restore_one(parent, get(parent), digest, paths, origin=origin)
    restored = {"stage": stage, "plan": digest}
    (STATE / "restored.json").write_text(json.dumps(restored))
    summary(f"Ready for {stage}. Free space {shutil.disk_usage(STATE).free / 2**30:.2f} GiB.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("seal", "restore"))
    parser.add_argument("stage")
    args = parser.parse_args()
    run_info()
    if args.command == "restore":
        restore(args.stage)
    else:
        seal(args.stage)
