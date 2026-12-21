"""Verify the cold-start test inputs. Does not launch an emulator, grant an app rights or contact the game service."""
from Field import *
import hashlib
from Field.android_sdk import CACHE as INSTALLATIONS
SHA='967a989823cfade0a02de9b978edce26f9ad779d34d6af018e1707a4d38fa1af'
APP=MOBILE.parent/'apk/emulator-base.apk'
MIRROR=MOBILE.parent/'external/com.br.top/files'
def verify(cache,manifest,apk):
    rows={}
    for line in manifest.read_text('ascii').splitlines():
        checksum,file=line.split(None,1)
        if not file.startswith('./')or file[2:] in rows:raise ValueError('Invalid device manifest')
        rows[file[2:]]=checksum.lower()
    if digest(apk)!=SHA:raise ValueError('The test targets 16.116.0')
    source={x.relative_to(cache).as_posix():digest(x) for x in cache.rglob('*')if x.is_file()and x.resolve()==x.absolute()}
    if source!=rows or len(source)!=177 or source.get('launcher.apk')!=SHA:raise ValueError('Device and mirror differ')
    return dict(count=len(source),bytes=sum((cache/n).stat().st_size for n in source),
                folderSha256=hashlib.sha256(json.dumps(source,sort_keys=True).encode()).hexdigest(),
                apk=SHA,version='16.116.0',equal=True)
def inventory():
    reports={}
    for api,file in [(30,'mirror-checksums.txt'),(36,'mirror36-checksums.txt')]:
        reports[str(api)]=verify(MIRROR,INSTALLATIONS/file,APP)
    if reports['30']!=reports['36']:raise ValueError('Unmatched tests')
    packages=[read(p)for p in sorted(INSTALLATIONS.glob('*.zip.json'))]
    return dict(scopedTo='com.br.top',source=reports['36'],apiWithVerifiedCache=[30,36],
      packages=[{k:p[k]for k in ('name','filename','length','sha256','url')}for p in packages],
      observations={'30':'ARM64 SIGILL. ARMv7 launched renderer, exited before scene. Same with full cache.',
                    '33':'INSTALL_FAILED_NO_MATCHING_ABIS',
                    '36':'ARM64. Offline launcher shows 405 before and after installing all 177 files. No in-world Android frame.'},
      screenshots={n:digest(HOME/'reports'/n)for n in ('start36-no-cache.png','after36-full-cache.png')})
if __name__=='__main__':
    data=inventory();save('android-check',data)
    print(data['source']['count'],data['source']['bytes'],len(data['packages']))
