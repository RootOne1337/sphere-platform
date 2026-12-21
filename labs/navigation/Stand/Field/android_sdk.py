"""Install the selected Android development packages into the private H drive SDK.
Run only after local acceptance of the Google Android SDK licence. No system configuration changes.
"""
from pathlib import Path
import hashlib,json,re,shutil,sys,time,urllib.request,zipfile,xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
ROOT=Path('H:/Sphere-Android')
SDK=ROOT/'sdk'
CACHE=ROOT/'cache'
SOURCES=['https://dl.google.com/android/repository/repository2-3.xml','https://dl.google.com/android/repository/sys-img/google_apis/sys-img2-3.xml']
PIX='system-images;android-36;google_apis;x86_64'
WANTED=('platform-tools','emulator',PIX)

def check_path(p):
    if p.resolve()!=p.absolute()or not p.is_relative_to(ROOT):raise RuntimeError('Unexpected SDK location')
    return p
def sha(file,algo):
    with file.open('rb') as f:return hashlib.file_digest(f,algo).hexdigest()
def metadata(wanted):
    selected={}
    for url in SOURCES:
        with urllib.request.urlopen(url,timeout=35)as f:doc=ET.fromstring(f.read())
        for pkg in doc.iter('remotePackage'):
            name=pkg.attrib['path']
            if name not in wanted:continue
            if (ref:=pkg.find('channelRef'))is not None and ref.get('ref')!='channel-0':continue
            if pkg.find('uses-license').attrib['ref']!='android-sdk-license':raise RuntimeError('Check new licence')
            for a in pkg.iter('archive'):
                if a.findtext('host-os')not in('windows',None)or a.findtext('host-arch')in('aarch64','arm64'):continue
                z=a.find('complete')
                filename=z.findtext('url')
                if not re.fullmatch(r'[\w.-]+\.zip',filename):raise ValueError('Unsafe archive path')
                check=z.find('checksum')
                selected[name]=dict(name=name,filename=filename,url=url.rsplit('/',1)[0]+'/'+filename,
                    length=int(z.findtext('size')),algorithm=check.get('type'),digest=check.text.strip())
    if set(selected)!=set(wanted):raise ValueError(set(wanted)-set(selected))
    return selected

def fetch(d):
    p=check_path(CACHE/d['filename'])
    if p.is_file()and sha(p,d['algorithm'])==d['digest']:return p
    if p.exists():raise FileExistsError('Archive differs '+str(p))
    part=check_path(p.with_suffix('.partial'))
    for i in range(5):
        start=part.stat().st_size if part.exists()else 0
        if start==d['length']:break
        try:
            req=urllib.request.Request(d['url'],headers={'Range':f'bytes={start}-'}if start else {})
            with urllib.request.urlopen(req,timeout=60)as src:
                if not src.geturl().startswith('https://'):raise ValueError('Insecure redirect')
                if src.status==200:start=0
                elif src.status!=206 or not src.headers['Content-Range'].startswith(f'bytes {start}-'):raise ValueError('Range mismatch')
                with part.open('ab'if start else'wb')as out:
                    while True:
                        block=src.read(1024**2)
                        if not block:break
                        out.write(block)
                        if out.tell()>d['length']:raise ValueError('Unexpected length')
            if part.stat().st_size==d['length']:break
        except (OSError,TimeoutError)as ex:
            print(d['filename'],'HTTP',str(ex)[:120],flush=True);time.sleep(i+1)
    if not part.is_file()or part.stat().st_size!=d['length']or sha(part,d['algorithm'])!=d['digest']:raise ValueError('Package verification failed '+d['filename'])
    part.rename(p)
    return p
def install(d):
    target=check_path(SDK.joinpath(*d['name'].split(';')))
    marker=CACHE/(d['filename']+'.json')
    required={'emulator':'emulator.exe','platform-tools':'adb.exe'}.get(d['name'],'system.img')
    if (target/required).is_file()and marker.exists()and json.loads(marker.read_text())['digest']==d['digest']:
        print('existing',d['name'],flush=True);return
    if target.exists():raise FileExistsError(target)
    start=time.monotonic();print('fetch',d['name'],d['length'],flush=True)
    file=fetch(d)
    d=dict(d,sha256=sha(file,'sha256'))
    print('verified',d['name'],int(time.monotonic()-start),flush=True)
    stage=check_path(CACHE/('unpack-'+target.name))
    if stage.exists():raise FileExistsError(stage)
    stage.mkdir()
    with zipfile.ZipFile(file)as z:
        size=0
        for item in z.infolist():
            name=item.filename
            if name.split('/')[0]!=target.name or ':'in name or '\\'in name or '..'in name.split('/')or item.external_attr>>28==10:raise ValueError('Unexpected package member '+name[:100])
            size+=item.file_size
        if shutil.disk_usage(ROOT).free<size+26*2**30:raise RuntimeError('Not enough room for AVD')
        z.extractall(stage)
    target.parent.mkdir(parents=True,exist_ok=True)
    check_path(stage/target.name).rename(target);stage.rmdir()
    marker.write_text(json.dumps({**d,'bytesInstalled':size},indent=2))
    print('installed',target.name,size,int(time.monotonic()-start),flush=True)
    if check_path(file).parent==CACHE and file.suffix=='.zip'and sha(file,'sha256')==d['sha256']:file.unlink()
if __name__=='__main__':
    if '--sdk-license-accepted'not in sys.argv:raise RuntimeError('Requires Android SDK licence acceptance')
    for folder in (ROOT,SDK,CACHE):check_path(folder).mkdir(exist_ok=True)
    selected=metadata(WANTED)
    with ThreadPoolExecutor(max_workers=3)as workers:
        for x in workers.map(install,selected.values()):pass
