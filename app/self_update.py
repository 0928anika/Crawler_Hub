"""허브 화면의 [업데이트] 버튼: 실행 중에 GitHub 최신 코드를 원본 폴더에 받아 적용.

- 크롤러(brands/*)는 허브가 원본 폴더에서 바로 읽고 작업 시작 때 사본을 뜨므로, 받으면 바로(다음 작업부터) 적용.
- 허브 본체(app/*)는 실행 시점 사본(releases/)으로 돌기 때문에 재시작이 필요 → [재시작] 버튼으로 같은 창에서 다시 켬.
  (Crawler_Hub_Windows.bat → bootstrap.py 로 켠 경우만 자동 재시작. bootstrap이 종료 코드 75를 받으면 새 사본으로 다시 실행)
- git으로 받은 폴더(.git 있음)는 git pull --ff-only, 아니면 tools/update_from_github.py(ZIP) 와 같은 방식.
"""
import importlib.util
import os
import shutil
import subprocess
import threading
from pathlib import Path

RESTART_CODE = 75
CORE_PREFIXES = ('app/',)
APPLIES_NOW = ('brands/', 'docs/', 'tests/', 'tools/')
_LOCK = threading.Lock()
_STATE = {'restart_pending': False}  # 받았지만 아직 재시작 안 한 본체 변경


def source_root():
    """원본(업데이트 대상) 폴더 = app 폴더의 상위. releases 사본이 아니라 CRAWLER_HUB_SOURCE_ROOT 기준."""
    app = Path(os.environ.get('CRAWLER_HUB_SOURCE_ROOT') or Path(__file__).resolve().parent).resolve()
    return app.parent


def restart_supported():
    return os.environ.get('CRAWLER_HUB_BOOTSTRAP') == '1'


def find_git():
    found = shutil.which('git')
    if found:
        return found
    base = Path(os.environ.get('LOCALAPPDATA', '')) / 'GitHubDesktop'
    for candidate in sorted(base.glob('app-*/resources/app/git/cmd/git.exe'), reverse=True) if base.is_dir() else []:
        return str(candidate)
    return None


def default_branch(home):
    configured = os.environ.get('CRAWLER_HUB_UPDATE_BRANCH', '').strip()
    if configured:
        return configured
    return 'develop' if str(Path(home).name).lower().endswith('-develop') else 'Oberon'


def _run(git, root, *args, timeout=180):
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    done = subprocess.run([git, *args], cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, creationflags=flags)
    if done.returncode:
        raise ValueError('git ' + ' '.join(args) + ' 실패: ' + (done.stderr or done.stdout).strip()[-400:])
    return done.stdout.strip()


def git_update(root, git):
    before = _run(git, root, 'rev-parse', 'HEAD')
    branch = _run(git, root, 'rev-parse', '--abbrev-ref', 'HEAD')
    _run(git, root, 'pull', '--ff-only')
    after = _run(git, root, 'rev-parse', 'HEAD')
    files = _run(git, root, 'diff', '--name-only', before, after).splitlines() if before != after else []
    return branch, [f.strip().replace('\\', '/') for f in files if f.strip()], 0


def zip_update(root, branch):
    script = root / 'tools' / 'update_from_github.py'
    if not script.is_file():
        raise ValueError('업데이트 도구가 없습니다(tools/update_from_github.py). 업데이트 BAT로 한 번 실행해주세요.')
    spec = importlib.util.spec_from_file_location('crawler_hub_updater', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = []
    try:
        changed, moved = module.update(root, branch, changed_paths=files)
    except TypeError:
        # 예전 업데이트 도구(바뀐 파일 목록 미지원): 개수만 알 수 있음 → 본체 변경으로 간주해 재시작 권장
        changed, moved = module.update(root, branch)
        files = ['app/(알 수 없음)'] if changed else []
    return branch, files, moved


def summarize(files, branch, moved=0):
    core = [f for f in files if f.startswith(CORE_PREFIXES)]
    brands = sorted({Path(f).stem for f in files if f.startswith('brands/') and f.endswith(('.py', '.json'))})
    launchers = [f for f in files if '/' not in f and f.lower().endswith(('.bat', '.command', '.bat.new'))]
    return dict(ok=True, branch=branch, changed=len(files), moved=moved, files=files[:200], core_changed=bool(core),
                core_files=core[:50], brands=brands, launchers=launchers,
                restart_supported=restart_supported(), up_to_date=not files and not moved)


def update(home, active_jobs=()):
    """원본 폴더를 최신으로. 진행 중인 작업은 시작 때 사본을 떠서 돌기 때문에 영향 없음."""
    if not _LOCK.acquire(blocking=False):
        raise ValueError('이미 업데이트 중입니다. 잠시 후 다시 눌러주세요.')
    try:
        root = source_root()
        if not (root / 'app' / 'bootstrap.py').is_file():
            raise ValueError('허브 원본 폴더를 찾지 못했습니다: ' + str(root))
        git = find_git() if (root / '.git').exists() else None
        if git:
            branch, files, moved = git_update(root, git)
        else:
            branch, files, moved = zip_update(root, default_branch(home))
        result = summarize(files, branch, moved)
        _STATE['restart_pending'] = _STATE['restart_pending'] or result['core_changed']
        result['restart_pending'] = _STATE['restart_pending']
        result['active_jobs'] = len(list(active_jobs))
        return result
    finally:
        _LOCK.release()
