# SPDX-License-Identifier: Apache-2.0
"""Fetch one verified, raw r2 OTA and pinned public AOSP tools for recovery-only CI."""
from pathlib import Path
import base64
import hashlib
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.request
import zipfile

REPO = 'TKieen/lineage24-gta8'
RUN = 52678766933
COMMIT = '4881c848a7f451626135c69cfa568b114e17dc08'
ARTIFACT = 18213240863
OTA = 'lineage-24.0-UNOFFICIAL-gta8-SM-X205-DXJ5-B5-r2.zip'
OTA_BYTES = 1575246125
OTA_SHA = '4bf1b6c4e2c637f8a13f74494af89ef4d112ef71fd8aa2b14bc1980edb318a08'
RECOVERY_SHA = '7184153fbc072e30745061e2a2cf1a5e0522d7cc9006266e1ac7fad25f08b9ed'
MK = '4a27dd13adf9846e12d585d6fe99a375ebb58396'
AVB = '01ecfc9c3df4fbe3e785185742f3313252e70a18'
AOSP = 'https://android.googlesource.com/platform/system/tools/mkbootimg/+/' + MK + '/'
AVB_ROOT = 'https://raw.githubusercontent.com/LineageOS/android_external_avb/' + AVB + '/'
TOOLS = {
    'mkbootimg.py': '37d84b3d162e0bc62e36c1f4e1c63c85ea0caa9f29be023eb2f8efe006ad948c',
    'gki/generate_gki_certificate.py': '1bb1feec68a13da18d581aa2c631798f86f6bc10b55d587b2dd31446a0f8a203',
    'unpack_bootimg.py': '06b54dd9a07c5281778e29e234e76f6e3faee8bf0c904a5ef88fdee30eeed12e',
    'avbtool.py': 'aa080bb3dd613cbbcaea410a8cff62225811fc79a4af05613a63ec3acec7ab92',
}
DEV_KEY_BLOB = '26db5c3c06ee75de106e07ca47d7b26d7a1d7c6a'
DEV_PUBLIC_SHA = '7728e30f50bfa5cea165f473175a08803f6a8346642b5aa10913e9d9e6defef6'
KEY_NAME = 'testkey_rsa4096.pem'


def require(value, msg):
    if not value:
        raise ValueError(msg)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def ci_dir():
    require(os.environ.get('GITHUB_ACTIONS') == 'true' and sys.platform == 'linux'
            and os.environ.get('GITHUB_REPOSITORY') == REPO
            and os.environ.get('GITHUB_REF') == 'refs/heads/main'
            and os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch',
            'Run this manual workflow in the intended repository')
    return Path(os.environ['RUNNER_TEMP']).resolve(strict=True) / 'recovery-dxj5'


def retry(operation):
    for attempt in range(4):
        try:
            return operation()
        except (OSError, http.client.IncompleteRead) as ex:
            if attempt == 3:
                raise RuntimeError('Could not fetch the pinned input: ' + type(ex).__name__) from None
            print('Retrying transfer after', type(ex).__name__, flush=True)
            time.sleep(4 * (attempt + 1))


def api(resource):
    req = urllib.request.Request('https://api.github.com/repos/' + REPO + '/actions/' + resource)
    # A single-use download redirect must never receive the repository token.
    req.add_unredirected_header('Authorization', 'Bearer ' + os.environ['GH_TOKEN'])
    req.add_header('Accept', 'application/vnd.github+json')
    return urllib.request.urlopen(req, timeout=150)


def metadata(path):
    def read():
        with api(path) as response:
            return json.load(response)
    return retry(read)


def check_origin(run, item):
    require(run['id'] == RUN and run['head_sha'] == COMMIT and run['head_branch'] == 'main'
            and run['conclusion'] == 'success' and run['status'] == 'completed'
            and run['path'] == '.github/workflows/gta8-dxj5.yml'
            and run['repository']['full_name'] == REPO, 'Unexpected r2 run')
    require(item['id'] == ARTIFACT and item['name'] == OTA and not item['expired']
            and item['workflow_run']['head_sha'] == COMMIT and item['workflow_run']['id'] == RUN
            and item['size_in_bytes'] == OTA_BYTES and item['digest'] == 'sha256:' + OTA_SHA,
            'Unexpected or expired r2 release. No automatic rebuild is permitted.')


def inspect_ota(path):
    require(path.stat().st_size == OTA_BYTES and digest(path) == OTA_SHA, 'Whole OTA integrity check')
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) == 25, 'Unexpected OTA members')
        info = z.getinfo('recovery.img')
        require(info.file_size == 67108864, 'Wrong source recovery size')
        img = z.read(info)
        require(hashlib.sha256(img).hexdigest() == RECOVERY_SHA, 'Not the r2 recovery')
        require(b'getprop("ro.bootloader") == "X205XXS5DXJ5"' in
                z.read('META-INF/com/google/android/updater-script'), 'Wrong OTA profile')
        return img


def source():
    root = ci_dir()
    root.mkdir(mode=0o700)
    check_origin(metadata(f'runs/{RUN}'), metadata(f'artifacts/{ARTIFACT}'))
    print(f'Reusing verified r2 artifact {ARTIFACT} from run {RUN}', flush=True)
    temp = root / 'original.zip'

    def download():
        with api(f'artifacts/{ARTIFACT}/zip') as reply, temp.open('wb') as f:
            require(reply.geturl().startswith('https://'), 'Expected HTTPS download')
            size = 0
            for block in iter(lambda: reply.read(4 * 1024 ** 2), b''):
                size += len(block)
                require(size <= OTA_BYTES, 'Oversized download')
                f.write(block)
                if size % (256 * 1024 ** 2) == 0:
                    print(f'Received {size // 1024 ** 2} MiB of the r2 artifact', flush=True)
            if size != OTA_BYTES:
                raise OSError('Truncated OTA')
    retry(download)
    (root / 'r2.img').write_bytes(inspect_ota(temp))
    temp.unlink()
    print('Verified GitHub provenance, whole OTA SHA-256 and original recovery SHA-256', flush=True)


def public_input(url):
    def read():
        with urllib.request.urlopen(url, timeout=50) as resp:
            data = resp.read(600000)
            require(len(data) < 600000, 'Unexpected public tool size')
            return data
    return retry(read)


def tools():
    root = ci_dir()
    require(digest(root / 'r2.img') == RECOVERY_SHA, 'Input changed')
    fetch_tools(root)


def fetch_tools(root):
    require(root == ci_dir(), 'Expected the hosted recovery working directory')
    fetch_public_tools(root)


def fetch_public_tools(root):
    """Fetch pinned public tools into the caller's isolated job directory."""
    for name, wanted in TOOLS.items():
        if name == 'avbtool.py':
            data = public_input(AVB_ROOT + name)
        else:
            data = base64.b64decode(public_input(AOSP + name + '?format=TEXT').strip(), validate=True)
        require(hashlib.sha256(data).hexdigest() == wanted, 'Unexpected tool ' + name)
        dest = root / name
        dest.parent.mkdir(exist_ok=True)
        dest.write_bytes(data)
    # This published Android test fixture is the r2 signing identity. Never use an OEM key.
    key = public_input(AVB_ROOT + 'test/data/' + KEY_NAME)
    require(len(key) == 3243 and hashlib.sha1(b'blob 3243\0' + key).hexdigest() == DEV_KEY_BLOB,
            'Unexpected public development fixture')
    (root / KEY_NAME).write_bytes(key)
    subprocess.run([sys.executable, '-I', '-B', 'avbtool.py', 'extract_public_key',
                    '--key', KEY_NAME, '--output', 'r2.avbpubkey'], cwd=root, check=True)
    require(digest(root / 'r2.avbpubkey') == DEV_PUBLIC_SHA, 'Development signing identity changed')
    print('Pinned mkbootimg, unpack_bootimg, avbtool and r2 development public key verified.')


if __name__ == '__main__':
    if sys.argv[1:] == ['source']:
        source()
    elif sys.argv[1:] == ['tools']:
        tools()
    else:
        raise SystemExit('Expected source or tools')
