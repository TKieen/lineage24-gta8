"""Build one physical SM-X205 stage and exchange its declared outputs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import cast
from zipfile import ZipFile

from graph_inputs import emit_leaves
from input_cache import Download, fetch_group
from plan import (
    BUILD,
    PRODUCT,
    Plan,
    graph_configured,
    ninja_path,
    read_graph,
    scan_manifests,
    select_stage,
    safe_output,
    write_plan,
)
from source_inputs import (
    ARCHIVE_LOCKS,
    SDK_PLATFORM_FILES,
    files,
    generated_api_files,
    historical_platform_files,
    prepare,
    projects,
)
from target import ABI, HOST_ARCH, IMAGE, INPUTS, LOCK, PLAN_ARCHIVE, ROOT, TARGET

OUT = ROOT / "out"
STATE = OUT / "split" / ABI
PLAN = STATE / "plan"
GRAPH = STATE / "plan-graph"
SUPPORT = STATE / "plan-support"
WORK = STATE / "work"
IMAGE_OUTPUT = Path(PRODUCT.removeprefix(BUILD) + IMAGE)
ENTRY = f"combined-{TARGET['lunch'].split('-')[0]}.ninja"
HOST_OPENSSL = Path("prebuilts/build-tools/aosstudio-host-openssl")
MINIDEBUG = [
    "create_minidebuginfo",
    "art-host/create_minidebuginfo",
    "art-host/libc++.so",
]
SUPPORT_ARCHIVES = ["minidebug.tar.zst", "sdk-history.tar.zst", "host-openssl.tar.zst"]
HOST_FRAMEWORK = ["host-framework/jarjar.jar", "host-framework/turbine.jar"]
SDK_HISTORY_FILES = [
    "Android.bp",
    "NOTICE.txt",
    "MediaProvider-LICENSE",
    *(str(path) for path in historical_platform_files()),
    *(f"37.0/public/{name}" for name in SDK_PLATFORM_FILES),
    "current/system/android.jar",
    "tools/core-lambda-stubs.jar",
    "tools/keepanno-annotations.jar",
    "tools/keepanno-LICENSE",
    *(
        f"extensions/22/{scope}/framework-mediaprovider.jar"
        for scope in ("public", "system", "module-lib")
    ),
    *(f"baselines/{path}" for path in generated_api_files()),
]


def output(name: str, value: str) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as stream:
        print(f"{name}={value}", file=stream)


def ensure_disk() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    fs = subprocess.check_output(
        ["findmnt", "-n", "-o", "FSTYPE", "-T", STATE], text=True
    ).strip()
    if fs in {"tmpfs", "ramfs"} or not fs:
        raise ValueError(f"Use a disk-backed build directory: {STATE}")
    if shutil.disk_usage(STATE).free < 8 * 1024**3:
        raise ValueError("The AVD build needs at least 8 GiB of free space in reserve")


def fetch_releases(stage: str) -> None:
    releases = LOCK["releases"]
    entries = {
        role: Download(entry["name"], entry["url"], entry["sha256"])
        for role, entry in releases.items()
    }
    webview = TARGET["webview"]
    entries["webview"] = Download(
        webview["name"], webview["url"], webview["archive_sha256"]
    )
    roles = ["jdk", "webview", "aosp-host-tools", "aosp-host-tools-java",
             "build-tools", "cmdline-tools", "go", "kotlin-compiler"]
    if stage == "plan":
        roles.append("sdk-platform")

    def download(role: str) -> None:
        item = entries[role]
        item.fetch(OUT / "archives" / item.name)

    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(download, roles))


def plan_inputs() -> Path:
    lock = json.loads((ROOT / "locks/inputs.json").read_text())
    inputs = [Download(**entry) for entry in lock["plan_inputs"]]
    directory = OUT / "plan-archives"
    fetch_group(inputs, directory)
    return directory


def source_archives() -> Path:
    directory = OUT / "source-archives"
    groups = [[project.archive for project in projects(lock)] for lock in ARCHIVE_LOCKS]
    groups.append(list(files().values()))
    # Start uncached downloads concurrently instead of serializing toolchains
    # and build projects into separate waves. Each input has a locked digest.
    entries = {}
    for group in groups:
        for item in group:
            if entries.setdefault(item.name, item) != item:
                raise ValueError("Conflicting source archive names")
    items = sorted(entries.values(), key=lambda item: (directory / item.name).is_file())
    fetch_group(items, directory)
    return directory


def build_host_tools(source: Path, host_tools: Path, host_path: Path) -> None:
    scratch = STATE / "bootstrap-tmp"
    scratch.mkdir()
    subprocess.run(
        [
            "bwrap",
            "--unshare-net",
            "--die-with-parent",
            "--clearenv",
            "--ro-bind",
            "/",
            "/",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--bind",
            STATE,
            STATE,
            "--bind",
            scratch,
            "/tmp",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "LC_ALL",
            "C.UTF-8",
            "/bin/bash",
            ROOT / "scripts/build-boot-tools.sh",
            source,
            host_tools,
            host_path,
        ],
        check=True,
    )


def stage_kotlin(source: Path) -> None:
    distribution = INPUTS / "kotlin-compiler/kotlinc"
    compiler = source / "external/kotlinc"
    shutil.copytree(distribution / "bin", compiler / "bin")
    shutil.copytree(distribution / "lib", compiler / "lib", dirs_exist_ok=True)
    shutil.copytree(distribution / "license", compiler / "license")
    shutil.copyfile(distribution / "license/LICENSE.txt", compiler / "LICENSE")
    shutil.copyfile(ROOT / "configs/kotlin.Android.bp", compiler / "Android.bp")


def stage_lint_api(source: Path) -> None:
    distribution = INPUTS / "cmdline-tools/cmdline-tools"
    lint = source / "prebuilts/cmdline-tools"
    notices = lint / "notices"
    notices.mkdir(parents=True)
    shutil.copyfile(ROOT / "configs/lint-api.Android.bp", lint / "Android.bp")
    shutil.copyfile(distribution / "LICENSE", notices / "Apache-2.0.txt")
    shutil.copyfile(source / "external/jsr305/NOTICE", notices / "jsr305.txt")
    for name in (
        "lint/intellij-core-32.5.2.jar",
        "lint/kotlin-compiler-32.5.2.jar",
        "lint/lint-api-32.5.2-source.jar",
        "lint/lint-checks-32.5.2-source.jar",
        "lint/uast-32.5.2.jar",
        "shared/common-32.5.2.jar",
        "shared/guava-33.4.0-jre.jar",
        "shared/jsr305-3.0.2.jar",
        "shared/sdklib-32.5.2.jar",
    ):
        path = Path("lib") / name
        target = lint / path
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(distribution / path, target)
        with ZipFile(target) as jar:
            for member in jar.namelist():
                filename = PurePosixPath(member).name.upper()
                if filename.startswith(("LICENSE", "NOTICE")) and not member.endswith(
                    "/"
                ):
                    key = f"{target.stem}-{member.replace('/', '_')}"
                    (notices / key).write_bytes(jar.read(member))


def stage_r8(source: Path) -> None:
    distribution = INPUTS / "build-tools/build-tools"
    r8 = source / "prebuilts/aosstudio-r8"
    libraries = r8 / "lib"
    libraries.mkdir()
    for jar in sorted((distribution / "lib").glob("r8-*.jar")):
        shutil.copyfile(jar, libraries / jar.name)
    for jar in sorted((distribution / "lib/r8-runtime").glob("*.jar")):
        shutil.copyfile(jar, libraries / jar.name)
    notices = r8 / "notices"
    notices.mkdir()
    for name in ("r8-LICENSE", "r8-LIBRARY-LICENSE"):
        shutil.copyfile(distribution / "licenses" / name, notices / name)
    shutil.copyfile(ROOT / "configs/r8.Android.bp", r8 / "Android.bp")


def build_environment(stage: str, *, prepare_tree: bool = False) -> dict[str, str]:
    if HOST_ARCH != "x86_64":
        raise ValueError("Use an x86_64 Linux runner")
    source = STATE / "source"
    host_tools = STATE / "host-tools"
    host_path = STATE / "host-path"
    env = {
        **os.environ,
        "AVD_BUILDER_ROOT": "/",
        "AVD_WORK_DIR": str(WORK),
        "AVD_SOURCE": str(source),
        "AVD_SDK_HISTORY": str(STATE / "sdk-history"),
        "AVD_HOST_TOOLS": str(host_tools),
        "AVD_HOST_PATH": str(host_path),
    }
    for variable in (
        "AVD_WEBVIEW_ARCHIVE",
        "AVD_RELEASE_CACHE",
        "GH_TOKEN",
    ):
        env.pop(variable, None)
    if prepare_tree:
        fetch_releases(stage)
        subprocess.run(["bash", "scripts/inputs.sh", stage, "--offline"], env=env, check=True)
    env["AVD_GO"] = str((INPUTS / "go").resolve(strict=True))
    if stage == "plan":
        env["AVD_HOST_FRAMEWORK"] = str(SUPPORT / "host-framework")
    if not prepare_tree:
        if not (source / TARGET["kernel"]).is_file() or not host_tools.is_dir():
            raise RuntimeError("Incomplete source preparation")
        return env
    # The host inputs step checked every source archive before opening the container.
    prepare(OUT / "source-archives", source)
    overlay = OUT / "hardware"
    for part in ["device/samsung/gta8", "vendor/samsung/gta8"]:
        if (source / part).exists():
            raise ValueError(f"Unexpected duplicate hardware path: {part}")
        shutil.copytree(overlay / part, source / part, symlinks=True)
    if not (source / TARGET["kernel"]).is_file():
        raise ValueError("Missing the LTE prebuilt Image")
    stage_kotlin(source)
    stage_lint_api(source)
    stage_r8(source)
    openssl = source / HOST_OPENSSL
    openssl.mkdir(parents=True)
    shutil.copyfile(ROOT / "configs/host-openssl.Android.bp", openssl / "Android.bp")
    build_host_tools(source, host_tools, host_path)
    if stage == "plan":
        subprocess.run(
            ["bash", "scripts/build-androidx.sh", source, STATE / "androidx-tools"],
            env=env, check=True,
        )
    return env


def build_plan_support(env: dict[str, str], source: Path, openssl: Path) -> None:
    inputs = OUT / "plan-archives"
    commands = (
        (
            "Prepare the host OpenSSL files",
            "scripts/build-host-openssl.sh",
            [inputs / "openssl-3.5.9.tar.gz", source, openssl / "openssl-3.5.9"],
        ),
        (
            "Build the plan's host Java tools",
            "scripts/build-host-framework.sh",
            [source / "external/jarjar", SUPPORT / "host-framework"],
        ),
        (
            "Generate the SDK history for the plan",
            "scripts/build-sdk-history.sh",
            [inputs, STATE / "sdk-history", source],
        ),
    )
    for description, script, arguments in commands:
        print(description, flush=True)
        subprocess.run(["bash", script, *arguments], env=env, check=True)


def tar_paths(
    root: Path, archive: Path, paths: list[str], *, extract: bool = False
) -> None:
    # Empty export sets can occur for validation-only shards. Still create
    # a valid empty GNU tar so the ordinary handoff remains uniform.
    if extract and not paths:
        return
    members = bytearray()
    for path in paths:
        member = safe_output(path_ok(path))
        if not extract and member.suffix.lower() == ".pem":
            pem = root / member
            if pem.is_symlink():
                raise ValueError(f"Unsupported PEM symlink in stage outputs: {member}")
            with pem.open("rb") as stream:
                if b"PRIVATE KEY-----" in stream.read(8192):
                    raise ValueError(f"Private signing material in stage outputs: {member}")
        members.extend(os.fsencode(member))
        members.append(0)
    root.mkdir(parents=True, exist_ok=True)
    tar = [
        "tar",
        "--extract" if extract else "--create",
        "--sparse",
        "-I",
        "zstd" if extract else "zstd -T2",
        "--file",
        archive,
        "--directory",
        root,
        "--no-recursion",
        "--null",
        "--verbatim-files-from",
        "--files-from=-",
    ]
    if not extract:
        tar.insert(2, "--hard-dereference")
    subprocess.run(tar, input=members, check=True)


def load_plan(directory: Path) -> Plan:
    plan = cast(Plan, json.loads((directory / "plan.json").read_text()))
    if plan["abi"] != ABI:
        raise ValueError(f"Expected a build plan for {ABI}, got {plan['abi']}")
    return plan


def validation_root(targets: set[str]) -> None:
    # A long list of absolute intermediates can exceed execve ARG_MAX in
    # Python, bash or bwrap. A phony collector still visits every validator
    # in one Ninja graph with the original rule dependencies intact.
    with (WORK / "gta8-validators.ninja").open("w") as f:
        print("include " + ninja_path(BUILD + ENTRY), file=f)
        f.write("build gta8_validations_all: phony")
        for path in sorted(targets):
            if not path or any(c in path for c in "\n\r\0"):
                raise ValueError("Invalid validator name")
            f.write(" $\n  " + ninja_path(path))
        f.write("\n")


def generate_graph(env: dict[str, str]) -> list[str]:
    print("Generate the Soong and Kati build graph", flush=True)
    GRAPH.mkdir()
    dot_path = GRAPH / "graph.dot"
    graph_command = ["bash", "scripts/build.sh", "graph"]
    with dot_path.open("xb") as dot:
        subprocess.run(graph_command, env=env, stdout=dot, check=True)
    ninja_root = WORK / "soong-avd-probe"
    validators, manifests = scan_manifests(ninja_root, ENTRY)
    print(f"Scanned {len(manifests)} Ninja manifests and {len(validators)} validator entries", flush=True)
    validations: set[str] = set()
    while True:
        with dot_path.open() as dot:
            graph = read_graph(dot)
        additional = {
            path for output in graph.producer for path in validators.get(output, [])
        } - validations
        if not additional:
            break
        validations.update(additional)
        del graph
        print(f"Expanding {len(validations)} Ninja validation targets", flush=True)
        validation_root(validations)
        with dot_path.open("wb") as dot:
            subprocess.run(
                [*graph_command, "--validators"], env=env, stdout=dot, check=True
            )
    del validators
    print(f"Graph has {len(graph.rules)} actions including aliases", flush=True)
    configured = graph_configured(graph)
    # Reuse both parsed DOT graphs, then release them before launching Ninja.
    # Stream the leaf inventory on stdin to avoid ARG_MAX and per-file shells.
    with TemporaryDirectory(dir=GRAPH) as scratch:
        names = Path(scratch) / "leaves.jsonl"
        seen = set()
        with names.open("w", encoding="ascii") as out:
            emit_leaves(graph, out, seen)
            del graph
            with (WORK / "minidebug.dot").open() as dot:
                support_graph = read_graph(dot)
            emit_leaves(support_graph, out, seen)
            configured.update(graph_configured(support_graph))
            del support_graph, seen
        with names.open("rb") as stream:
            subprocess.run([*graph_command, "--check-inputs"], env=env, stdin=stream, check=True)
    tar_paths(ninja_root, GRAPH / "configured.tar.zst", sorted(configured))
    (GRAPH / "validations.txt").write_text("\n".join(sorted(validations)))
    for member in sorted(manifests):
        copied = GRAPH / "manifests" / safe_output(member)
        copied.parent.mkdir(parents=True, exist_ok=True)
        # All Ninja manifests are on this job's data mount.
        os.link(ninja_root / member, copied)
    return [
        "graph.dot",
        "configured.tar.zst",
        "validations.txt",
        *(f"manifests/{member}" for member in sorted(manifests)),
    ]


def pack_support(env: dict[str, str], *, graph_hit: bool) -> None:
    if graph_hit:
        ninja_root = WORK / "soong-avd-probe"
        shutil.copytree(GRAPH / "manifests", ninja_root)
        extract_archive(GRAPH / "configured.tar.zst", ninja_root)
    subprocess.run(["bash", "scripts/build.sh", "minidebug"], env=env, check=True)
    tar_paths(WORK / "tools", SUPPORT / "minidebug.tar.zst", MINIDEBUG)
    tar_paths(STATE / "sdk-history", SUPPORT / "sdk-history.tar.zst", SDK_HISTORY_FILES)
    subprocess.run(
        [
            "tar",
            "--create",
            "--zstd",
            "--file",
            SUPPORT / "host-openssl.tar.zst",
            "--directory",
            STATE / "source" / HOST_OPENSSL,
            "openssl-3.5.9",
        ],
        check=True,
    )


def extract_archive(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["tar", "--extract", "--zstd", "-f", archive, "-C", destination], check=True
    )


# Adapted for gta8 from aosstudio/avd (ed845b74304e8b01f7cf38704cd9f2ed25305cd3).
# Intermediates are immutable, short-lived Actions artifacts scoped to this run.
from handoff import OTA, filename, path_ok, room, summary


def save_plan(destination: Path) -> None:
    env = build_environment("plan")
    room()
    pack_support(env, graph_hit=(STATE / "graph-restored").exists())
    with (GRAPH / "graph.dot").open() as dot:
        graph = read_graph(dot)
    validations = set((GRAPH / "validations.txt").read_text().splitlines())
    plan = write_plan(graph, validations, GRAPH / "manifests", ENTRY, PLAN)
    if (STATE / "profile-dxj5").exists():
        # Fail before scheduling compilation if the build no longer uses
        # the precise packaging command supported by the DXJ5 profile.
        import sys
        sys.path.insert(0, str(ROOT / "b5"))
        from dxj5_avb import check_recipe
        check_recipe((PLAN / "manifests/build-lineage_gta8.ninja").read_bytes())
        print("DXJ5 image recipe confirmed before dispatching the build stages.", flush=True)
    configured = GRAPH / "configured.tar.zst"
    members = subprocess.check_output(["tar", "-tf", configured, "-I", "zstd"], text=True)
    missing = {
        path for stage in plan["stages"].values() for path in stage["configured"]
    } - {name.removesuffix("/") for name in members.splitlines()}
    if missing:
        raise ValueError(f"Uncovered configured files in graph: {sorted(missing)[:4]}")
    for entry in plan["stages"].values():
        for path in [*entry["configured"], *entry["exports"]]:
            path_ok(path)
    # Keep all portable graph support inside the plan, without exporting host or source trees.
    configured.replace(PLAN / configured.name)
    for name in SUPPORT_ARCHIVES:
        (SUPPORT / name).replace(PLAN / name)
    files = [
        "plan.json", "selection.json", configured.name, *SUPPORT_ARCHIVES,
        *(str(f.relative_to(PLAN)) for f in sorted((PLAN / "manifests").rglob("*"))
          if f.is_file() and not f.is_symlink()),
    ]
    files.append("hardware.sha256")
    (PLAN / "hardware.sha256").write_text(hardware_identity() + "\n")
    tar_paths(PLAN, destination, files)
    room()


def stage_workspace(plan: Path, stage: str, work: Path) -> None:
    selection: dict[str, list[str]] = json.loads((plan / "selection.json").read_text())
    select_stage(plan / "manifests", work, set(selection[stage]), ENTRY)
    configured = load_plan(plan)["stages"][stage]["configured"]
    tar_paths(
        work / "soong-avd-probe", plan / "configured.tar.zst", configured, extract=True
    )


def check_mali_links(tree: Path) -> None:
    """Resolve the two vendor aliases before any filesystem image is signed."""
    import hashlib
    vendor = tree / PRODUCT.removeprefix(BUILD) / "vendor"
    for lib, elf_class, machine in (("lib", 1, 40), ("lib64", 2, 183)):
        directory = vendor / lib
        driver = directory / "egl/libGLES_mali.so"
        if not driver.is_file() or driver.is_symlink() or not driver.resolve().is_relative_to(vendor.resolve()):
            raise ValueError(f"Missing real Mali driver for {lib}: {driver}")
        payload = driver.read_bytes()
        if (payload[:6] != b"\x7fELF" + bytes((elf_class, 1)) or
                int.from_bytes(payload[18:20], "little") != machine or
                any(name + b"\0" not in payload for name in (b"clGetPlatformIDs", b"clGetDeviceIDs"))):
            raise ValueError(f"Unexpected Mali ELF or missing OpenCL interface in {lib}")
        alias = directory / "libOpenCL.so.1.2"
        if not alias.is_symlink() or alias.readlink().as_posix() not in {
                "libGLES_mali.so", "egl/libGLES_mali.so"}:
            raise ValueError(f"Unexpected X205 OpenCL alias: {alias}")
        if alias.readlink().as_posix() == "libGLES_mali.so":
            # The original target does not exist in lib[64]. Only correct this
            # known symlink, never replace or stub a missing shared library.
            new_alias = directory / ".gta8-opencl-link"
            new_alias.symlink_to("egl/libGLES_mali.so")
            new_alias.replace(alias)
        for suffix in ("", ".1", ".1.1", ".1.2"):
            entry = directory / ("libOpenCL.so" + suffix)
            if not entry.is_symlink() or entry.resolve(strict=True) != driver.resolve(strict=True):
                raise ValueError(f"OpenCL chain incomplete: {entry}")
        print(f"Verified {lib} OpenCL aliases -> egl/libGLES_mali.so, SHA-256 {hashlib.sha256(payload).hexdigest()}",
              flush=True)


def register_guest_links(work: Path, paths: list[str]) -> None:
    tree = work / "soong-avd-probe"
    product = PRODUCT.removeprefix(BUILD)
    guest_roots = {
        "apex",
        "data",
        "odm",
        "odm_dlkm",
        "product",
        "optics",
        "prism",
        "system",
        "system_ext",
        "system_dlkm",
        "vendor",
        "vendor_dlkm",
    }
    with (work / "stage.ninja").open("a") as manifest:
        for path in paths:
            if not path.startswith(product):
                continue
            link = tree / safe_output(path)
            if not link.is_symlink():
                continue
            target = link.readlink().parts
            # Ninja follows imported symlinks. Guest paths resolve after boot,
            # and NetBpfLoad reads the version marker with readlink().
            guest_path = (
                len(target) > 1 and target[0] == "/" and target[1] in guest_roots
            )
            apex_version = (
                path == product + "system/etc/source_apex_version"
                and len(target) == 1
                and target[0].isdecimal()
            )
            # Only treat targets as runtime-only if their guest location is
            # genuinely on a dynamic mount. Never ignore a missing host .so.
            guest_parts = PurePosixPath(path.removeprefix(product)).parts
            runtime_relative = False
            if guest_parts and guest_parts[0] in guest_roots and not link.readlink().is_absolute():
                guest = posixpath.normpath(posixpath.join(
                    "/", *guest_parts[:-1], link.readlink().as_posix()
                ))
                runtime_relative = guest.startswith(("/apex/", "/vendor_dlkm/", "/odm_dlkm/"))
            if guest_path or apex_version or runtime_relative:
                print(f"build {ninja_path(BUILD + path)}: phony", file=manifest)


def restore_support(directory: Path) -> None:
    subprocess.run(
        [
            "tar",
            "--extract",
            "--zstd",
            "--no-same-owner",
            "--no-same-permissions",
            "--file",
            directory / "host-openssl.tar.zst",
            "--directory",
            STATE / "source" / HOST_OPENSSL,
            "openssl-3.5.9",
        ],
        check=True,
    )
    tar_paths(
        STATE / "host-tools", directory / "minidebug.tar.zst", MINIDEBUG, extract=True
    )
    tar_paths(
        STATE / "sdk-history",
        directory / "sdk-history.tar.zst",
        SDK_HISTORY_FILES,
        extract=True,
    )



def hardware_identity() -> str:
    receipt = json.loads((OUT / "hardware/receipt.json").read_text())
    value = receipt["hardware_tree_sha256"]
    if (receipt.get("device") != "SM-X205" or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)):
        raise ValueError("Unexpected hardware receipt")
    return value


def build_job(stage: str) -> None:
    restored = json.loads((STATE / "restored.json").read_text())
    if restored["stage"] != stage:
        raise ValueError("Wrong parent set restored")
    if (PLAN / "hardware.sha256").read_text().strip() != hardware_identity():
        raise ValueError("Worker hardware files differ from the plan job")
    plan = load_plan(PLAN)
    info = plan["stages"][stage]
    env = build_environment("build")
    restore_support(PLAN)
    # Parent files have already been downloaded and checked on the host. Only
    # materialize the stage-specific configured files and reduced Ninja manifests.
    stage_workspace(PLAN, stage, WORK)
    tree = WORK / "soong-avd-probe"
    if stage == "image":
        check_mali_links(tree)
        if (STATE / "profile-dxj5").exists():
            import sys
            sys.path.insert(0, str(ROOT / "b5"))
            from dxj5_avb import prepare as prepare_dxj5_image
            prepare_dxj5_image(WORK)
            if (STATE / "profile-r3").exists():
                from r3 import prepare as prepare_r3
                prepare_r3(WORK, STATE)
    register_guest_links(WORK, [p for paths in info["parents"].values() for p in paths])
    room()
    subprocess.run(["bash", "scripts/build.sh", "stage", stage], env=env, check=True)
    destination = STATE / filename(stage)
    if stage == "image":
        # The runner invokes verify_ota.py before upload and again on the receiver.
        image = tree / PRODUCT.removeprefix(BUILD) / OTA
        if not image.is_file() or image.is_symlink():
            raise ValueError(f"Missing {OTA}")
        image.replace(destination)
    else:
        tar_paths(tree, destination, [path_ok(p) for p in info["exports"]])
    room()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build", "matrices", "workspace", "inputs", "source", "tools", "graph", "vendor-links"))
    parser.add_argument("stage")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.command == "workspace":
        if args.directory is None or args.work is None:
            parser.error("workspace requires --directory and --work")
        load_plan(args.directory)
        stage_workspace(args.directory, args.stage, args.work)
        return
    ensure_disk()
    if args.command == "vendor-links":
        if args.stage != "image":
            parser.error("Only the image stage assembles the complete vendor tree")
        check_mali_links(WORK / "soong-avd-probe")
        return
    if args.command == "inputs":
        if args.stage == "plan":
            plan_inputs()
        source_archives()
        return
    if args.command == "source":
        build_environment("plan" if args.stage == "plan" else "build", prepare_tree=True)
        return
    if args.command == "tools" and args.stage == "plan":
        from warm_tools import prepare_tools
        source = STATE / "source"
        prepare_tools(ROOT, STATE, SUPPORT, source / HOST_OPENSSL, build_plan_support,
                      build_environment("plan"))
        return
    if args.command == "graph" and args.stage == "plan":
        import graph_cache
        cache = OUT / "graph-cache"
        label = graph_cache.identity()
        if graph_cache.restore(cache, label, GRAPH, ENTRY):
            (STATE / "graph-restored").touch()
            return
        members = generate_graph(build_environment("plan"))
        try:
            graph_cache.save(cache, label, GRAPH, members, tar_paths)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"Optional graph cache skipped: {type(exc).__name__}", flush=True)
        return
    if args.command == "build":
        if args.stage == "plan":
            save_plan(STATE / filename("plan"))
        else:
            build_job(args.stage)
        return
    if args.stage != "plan":
        parser.error("Only the plan job publishes the matrices")
    plan = load_plan(PLAN)
    matrices = plan["matrices"]
    for name in ("prepare", "platform", "framework-base", "framework-core",
                 "framework-core-system", "framework", "framework-products",
                 "components", "install", "partitions"):
        # A no-op job keeps the dependency chain connected when a wave is empty.
        if not matrices.get(name):
            matrices[name] = ["empty-wave"]
    output("matrices", json.dumps(matrices, separators=(",", ":")))
    summary(f"Computed {len(plan['stages'])} stages for lineage_gta8.")


if __name__ == "__main__":
    main()
