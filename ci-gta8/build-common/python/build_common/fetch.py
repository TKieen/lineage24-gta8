# SPDX-License-Identifier: Apache-2.0
"""Download build inputs and verify them before installing them in the cache."""

from collections.abc import Callable
from hashlib import file_digest, sha256
import logging
from os import environ
from pathlib import Path
from shutil import which
import subprocess
from tarfile import TarError
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit



LOGGER = logging.getLogger(__name__)


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def fetch_verified(
    target: Path,
    url: str,
    expected: str,
    *,
    checksum: Callable[[Path], str] = sha256_file,
    transform: Callable[[bytes], bytes] | None = None,
    before_download: Callable[[], None] | None = None,
) -> None:
    """Fetch a locked HTTPS input without using or publishing any shared registry cache.

    ``before_download`` runs immediately before starting the upstream download.
    Callers can use it to rate-limit origin requests. Cache hits return before
    the callback runs.
    """
    if target.is_file() and checksum(target) == expected:
        return
    if not url.startswith("https://"):
        raise ValueError(f"Expected an HTTPS URL: {url}")
    parsed_url = urlsplit(url)
    logged_url = parsed_url._replace(
        netloc=parsed_url.netloc.rsplit("@", 1)[-1], query="", fragment=""
    ).geturl()

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".download-", dir=target.parent) as scratch:
        work = Path(scratch)
        download = work / "download"
        download.mkdir()
        temporary = download / target.name
        if before_download is not None:
            before_download()
        result = subprocess.run(
            [
                "curl",
                "--disable",
                "--fail",
                "--silent",
                "--show-error",
                "--location",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--retry",
                "3",
                "--output",
                temporary,
                url,
            ],
            check=True,
            stdout=None,
            text=True,
        )
        if transform is not None:
            temporary.write_bytes(transform(temporary.read_bytes()))
        if checksum(temporary) != expected:
            raise ValueError(f"SHA-256 mismatch for {url}")
        temporary.replace(target)
        print(f"Downloaded {target} from {logged_url}", flush=True)
