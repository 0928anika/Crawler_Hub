import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
sys.dont_write_bytecode = True
import venv
import shutil

from local_paths import validate_local
from brand_catalog import verify_published

ROOT = Path(__file__).resolve().parent
from local_paths import user_home
HOME=user_home()
ENV = HOME / 'venv'
PY = ENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
RESTART_CODE = 75  # server.py가 [업데이트 → 재시작] 버튼으로 끝날 때. 같은 창에서 최신 사본으로 다시 실행.


def prepare_requirements():
    req = ROOT / 'requirements.txt'
    stamp = HOME / 'requirements.sha256'
    digest = hashlib.sha256(req.read_bytes()).hexdigest()
    if not PY.exists():
        venv.create(ENV, with_pip=True)
    if not stamp.exists() or stamp.read_text() != digest:
        subprocess.run([str(PY), '-m', 'pip', 'install', '-r', str(req)], check=True)
        stamp.write_text(digest)


def snapshot():
    verify_published(ROOT.parent)
    # Launch an immutable local snapshot; OneDrive updates cannot change a running job.
    code_hash = hashlib.sha256()
    source_files=list(ROOT.rglob('*'))+list((ROOT.parent/'brands').glob('*'))
    for path in sorted(source_files):
        if path.is_file() and '__pycache__' not in path.parts and path.suffix in ('.py','.js','.css','.html','.txt','.json'):
            code_hash.update(str(path.relative_to(ROOT.parent)).encode())
            code_hash.update(path.read_bytes())
    release = HOME / 'releases' / code_hash.hexdigest()[:16]
    if not release.exists():
        staging = HOME / 'releases' / (release.name + '-staging-' + str(os.getpid()))
        staging.mkdir(parents=True,exist_ok=True)
        shutil.copytree(ROOT, staging/'app', dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(ROOT.parent/'brands', staging/'brands',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
        verify_published(staging)
        try:
            staging.rename(release)
        except FileExistsError:
            pass  # Another launcher completed the same immutable release first.
    return release


prepare_requirements()
if '--install-browser' in sys.argv:
    subprocess.run([str(PY), '-m', 'playwright', 'install', 'chromium'], check=True)
else:
    args = sys.argv[1:]
    while True:
        release = snapshot()
        env=dict(os.environ,CRAWLER_HUB_SOURCE_ROOT=str(ROOT),CRAWLER_HUB_BOOTSTRAP='1')
        code = subprocess.run([str(PY), '-B', str(release / 'app' / 'server.py')]+args,env=env).returncode
        if code != RESTART_CODE:
            if code:
                raise SystemExit(code)
            break
        # 같은 창·같은 주소로 다시 켬. 열려 있는 허브 화면이 스스로 새로고침하므로 브라우저는 새로 열지 않음.
        if '--no-browser' not in args:
            args = args + ['--no-browser']
        try:
            prepare_requirements()
        except Exception as exc:
            print('필요 패키지 설치 실패: ' + str(exc), flush=True)
            raise SystemExit(1)
