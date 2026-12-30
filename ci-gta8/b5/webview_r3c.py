# SPDX-License-Identifier: Apache-2.0
"""Replace only the rejected ARM64-only WebView, keep the signed multiarch APK intact."""
from pathlib import Path
import gc
import subprocess
import zipfile

import product_report as pair
from recovery_inputs import digest, require

SOURCE = ('https://github.com/ismail-demirbas/android_device_samsung_gta8common/releases/download/'
          'ota-linegeos24-20261219/lineage-24.0-20261219-UNOFFICIAL-gta8.zip')
SOURCE_HASH = '07c699192880652e8ed8c59969f8edb5457f3134eb558a2db6cda0bca87d14c6'
APK_HASH = '08ceb1e387a17d84610072c7851b183e2fa3ca4e16513c808b125f565ffc70d3'


def provider():
    src=Path('upstream.zip')
    subprocess.run(['curl','--fail','--silent','--show-error','--location','--proto','=https',
                    '--retry','3','--max-time','510','-o',str(src),SOURCE],check=True)
    require(src.stat().st_size==1599876670 and digest(src)==SOURCE_HASH,'Upstream release changed')
    pair.unfold('product', upstream=True)
    pair.command('debugfs','-R','dump /app/webview/webview.apk webview.apk','upstream-product.img')
    apk=Path('webview.apk')
    require(apk.stat().st_size==263044334 and digest(apk)==APK_HASH,'Not the verified signed WebView')
    with zipfile.ZipFile(apk) as z:
        require('classes.dex' in z.namelist() and not z.testzip(),'Invalid APK')
        for abi,arch in [('arm64-v8a',183),('armeabi-v7a',40)]:
            info=z.getinfo('lib/'+abi+'/libwebviewchromium.so')
            with z.open(info) as f:
                header=f.read(20)
            require(info.compress_type==0 and header[:4]==b'\x7fELF'
                    and int.from_bytes(header[18:20],'little')==arch,'Unexpected library ABI')
    print('Verified intact Chromium WebView 158.0.8127.92, ARM64 and ARM32',flush=True)


def main():
    root, tool, updater, cert, oldvb, public, password = pair.inputs_for_build()
    provider()
    pair.prepare_product(root,webview=True)
    newvb=pair.sign_root(root,tool,oldvb)
    prod=Path('product.img')
    fresh=digest(prod)
    baseline=Path('original-product.img')
    ops,forward,reverse=pair.differences(baseline,prod,limit_mib=512)
    del reverse
    package=pair.package(root,updater,cert,'webview-r3c',pair.BASE_PRODUCT,fresh,
                         oldvb,newvb,ops,forward)
    print('r3c product SHA-256',fresh,'vbmeta SHA-256',pair.sha(newvb),flush=True)
    require(digest(Path('webview.apk.check'))==APK_HASH,'WebView changed')
    print('Signed recovery package',package.name,package.stat().st_size,digest(package),flush=True)
    del forward
    gc.collect()
    baseline.rename('base-product.img')
    # Build the temporary diagnostic pair only after sealing the public package.
    pair.report_pair(root, tool, updater, cert, newvb, public, password, fresh)


if __name__ == '__main__':
    main()
