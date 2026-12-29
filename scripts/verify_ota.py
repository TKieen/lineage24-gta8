#!/usr/bin/env python3
"""Read-only tests for gta8 block OTAs. No device communication or firmware execution."""
import argparse
import hashlib
import json
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "config/source.json").read_text())
PARTITIONS = ("system", "vendor", "product", "system_ext")


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def signature(path, certificate):
    # AOSP whole-file ZIP footer. CMS integrity is independent of device trust.
    with path.open("rb") as f, tempfile.TemporaryDirectory() as tmp:
        f.seek(-6, 2)
        size, magic, comment = struct.unpack("<HHH", f.read(6))
        need(magic == 65535 and 6 < size <= comment, "No Android whole-file signature")
        n = f.tell() - comment - 2
        f.seek(-comment - 22, 2)
        need(f.read(4) == b"PK\x05\x06", "Bad EOCD")
        f.seek(-size, 2)
        p = Path(tmp)
        (p / "sig.der").write_bytes(f.read(size - 6))
        (p / "cert.pem").write_bytes(certificate)
        cmd = ["openssl", "cms", "-verify", "-binary", "-inform", "DER",
               "-in", "sig.der", "-content", "/dev/stdin", "-nointern", "-certfile",
               "cert.pem", "-noverify"]
        f.seek(0)
        with subprocess.Popen(cmd, cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as proc:
            with proc.stdin as pipe:
                while n:
                    data = f.read(min(n, 2**20))
                    need(data, "Truncated signed content")
                    pipe.write(data)
                    n -= len(data)
            need(proc.wait() == 0, "CMS integrity check failed")


def check_x205_output(z, meta, script):
    """Validate the physical target, including the policy in ci-gta8/ci/device.py."""
    need(meta.get("pre-device") == "gta8", "Candidate is not the SM-X205-only variant")
    need(b'"x207"' not in script and b"Expected SM-X205" in script,
         "Expected the SM-X205 LTE model gate")
    need(not any(name.startswith("x207vendor/") for name in z.namelist()), "X207 overlay in X205 OTA")
    need(b'package_extract_file("vbmeta.img", "/dev/block/by-name/vbmeta")' in script,
         "Expected the vbmeta install action")
    # This checks the shape of the embedded header, not trust in a bootloader key.
    vbmeta = z.read("vbmeta.img")
    need(len(vbmeta) >= 256 and vbmeta[:4] == b"AVB0", "Invalid vbmeta")
    auth, aux, algorithm = struct.unpack_from(">QQI", vbmeta, 12)
    hash_off, hash_len, sig_off, sig_len, key_off, key_len = struct.unpack_from(">6Q", vbmeta, 32)
    need(algorithm > 0 and 256 + auth + aux <= len(vbmeta) and auth % 64 == aux % 64 == 0,
         "Invalid signed vbmeta block sizes")
    need(hash_len and sig_len and key_len and hash_off + hash_len <= auth
         and sig_off + sig_len <= auth and key_off + key_len <= aux,
         "Incomplete vbmeta authentication block")
    need(struct.unpack_from(">I", vbmeta, 120)[0] == 0, "Unexpected vbmeta flags")
    need(any(vbmeta[256 + sig_off:256 + sig_off + sig_len]), "Blank vbmeta signature")
    ops = [line.strip().split() for line in z.read("dynamic_partitions_op_list").decode().splitlines()
           if line.strip() and not line.lstrip().startswith("#")]
    need(ops and ops.pop(0) == ["remove_all_groups"], "Expected full dynamic OTA")
    groups = [row[1:] for row in ops if row[0] == "add_group"]
    need(len(groups) == 1 and groups[0][0] == "group_unisoc" and 0 < int(groups[0][1]) <= 6736052224,
         "Unexpected dynamic group or size")
    size = int(groups[0][1])
    need(all(row[0] in ("add_group", "add", "resize") and len(row) == 3 for row in ops),
         "Unexpected dynamic partition operation")
    added = sorted((row[1], row[2]) for row in ops if row[0] == "add")
    need(added == sorted((part, "group_unisoc") for part in PARTITIONS), "Wrong logical partitions")
    resized = [(row[1], int(row[2])) for row in ops if row[0] == "resize"]
    need(sorted(p for p, _ in resized) == sorted(PARTITIONS)
         and all(n > 0 and n % 4096 == 0 for _, n in resized)
         and sum(n for _, n in resized) <= size, "Invalid logical partition sizes")


def inspect(path, upstream):
    h = digest(path)
    if upstream:
        need(h == CFG["upstream_sha256"] and path.stat().st_size == CFG["upstream_bytes"],
             "Wrong input OTA")
    else:
        need(h != CFG["upstream_sha256"], "Refusing to present upstream as a new build")
    with zipfile.ZipFile(path) as z:
        need(len(z.namelist()) == len(set(z.namelist())), "Duplicate ZIP entries")
        need(z.testzip() is None, "CRC failure")
        for file in ["boot.img", "vbmeta.img", "dynamic_partitions_op_list",
                     "META-INF/com/google/android/update-binary", "gta8_model.sh"]:
            need(z.getinfo(file).file_size > 0, "Missing " + file)
        for part in PARTITIONS:
            for suffix in [".new.dat.br", ".transfer.list"]:
                need(z.getinfo(part + suffix).file_size > 0, "No data for " + part)
            need(z.read(part + ".transfer.list").splitlines()[:1] == [b"4"], "Unexpected OTA")
        meta = dict(l.split("=", 1) for l in z.read("META-INF/com/android/metadata").decode().splitlines() if "=" in l)
        need(meta["ota-type"] == "BLOCK" and meta["post-sdk-level"] == "37", "Not Android 17 block OTA")
        need("gta8" in meta["pre-device"].split(","), "Wrong device")
        need(meta["post-build"].startswith("samsung/lineage_gta8/gta8:17/"), "Wrong fingerprint")
        need("pre-build" not in meta and "pre-build-incremental" not in meta, "Incremental OTA")
        model = z.read("gta8_model.sh")
        script = z.read("META-INF/com/google/android/updater-script")
        need(b"SM-X205" in model and b"x205" in script and b"x200" in script and
             b"not supported" in script and b"abort(" in script, "Missing LTE installer checks")
        need(script.index(b"not supported") < script.index(b"update_dynamic_partitions("),
             "Model check too late")
        boot = z.read("boot.img")
        need(boot[:8] == b"ANDROID!" and len(boot) <= 67108864, "Unexpected boot image")
        size, page = struct.unpack_from("<I", boot, 8)[0], struct.unpack_from("<I", boot, 36)[0]
        need(hashlib.sha256(boot[page:page+size]).hexdigest() == CFG["kernel_sha256"],
             "Kernel differs from pinned baseline")
        if not upstream:
            check_x205_output(z, meta, script)
        cert = z.read("META-INF/com/android/otacert")
    signature(path, cert)
    return {"kind": "upstream" if upstream else "source-build", "zip": path.name, "sha256": h,
            "bytes": path.stat().st_size, "sdk": 37, "device": "gta8", "type": "BLOCK",
            "cms_integrity": True, "boot_tested": False, "recovery_trust_tested": False,
            "x205_only": not upstream, "full_dynamic_layout": not upstream,
            "signed_vbmeta_header": not upstream, "avb_chain_verified": False}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("zip", type=Path)
    ap.add_argument("--upstream", action="store_true")
    args = ap.parse_args()
    print(json.dumps(inspect(args.zip, args.upstream), indent=2))
