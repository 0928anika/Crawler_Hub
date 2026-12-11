"""AI 색상 자동 매핑 (Claude API 비전).

수동 매핑 작업의 품번마다 [색상 옵션 목록 + 사진들]을 Claude에게 보내 사진별 색상을 판정한다.
- 모든 사진을 확신(high)으로 판정하고 모든 색상에 사진이 1장 이상이면 → 그 품번은 검토 없이 저장(완료).
- 그 밖에는 판정 결과를 미리 선택만 해 두고(저장 안 함) 매핑 화면에서 사람이 확인.
- 모든 품번이 완료되면 '매핑 완료 · 결과 재구성'까지 자동으로 실행.
사용자가 이미 저장한 품번(사람이 확정한 색상)은 건드리지 않는다.

API 키는 이 PC의 사용자 폴더(ai_mapping.json)에만 저장하고 화면·로그에는 끝 4자리만 보인다.
외부 패키지 없이 urllib로 Messages API를 호출한다.
"""
import base64
import io
import json
import threading
import time
from copy import deepcopy
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image

import color_mapping
import local_images
from storage import HOME, atomic_json

API_URL = 'https://api.anthropic.com/v1/messages'
API_VERSION = '2023-06-01'
MODELS = ('claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5')
DEFAULT_MODEL = 'claude-sonnet-5-5'
MAX_SIDE = 768          # 사진 긴 변을 줄여 보냄(색 판정에는 충분, 비용 절감)
CHUNK = 16              # 한 번에 보내는 사진 수
MAX_PHOTOS = 48         # 품번당 최대 사진 수(넘으면 앞쪽만 판정하고 나머지는 검토로)
SETTINGS_FILE = 'ai_mapping.json'
RUNS = {}
RUNS_LOCK = threading.Lock()


# ───────────────────────── 설정 ─────────────────────────
def _read():
    try:
        return json.loads((HOME / SETTINGS_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def public_settings():
    data = _read()
    key = str(data.get('api_key') or '')
    return dict(has_key=bool(key), key_hint=('…' + key[-4:]) if key else '', model=data.get('model') or DEFAULT_MODEL,
                auto=bool(data.get('auto', True)), models=list(MODELS))


def save_settings(payload):
    data = _read()
    if payload.get('clear_key'):
        data.pop('api_key', None)
    key = str(payload.get('api_key') or '').strip()
    if key:
        if not key.startswith('sk-ant-') or len(key) < 30 or any(c.isspace() for c in key):
            raise ValueError('Claude API 키 형식이 아닙니다(sk-ant-로 시작).')
        data['api_key'] = key
    if payload.get('model'):
        if payload['model'] not in MODELS:
            raise ValueError('지원하지 않는 모델입니다.')
        data['model'] = payload['model']
    if 'auto' in payload:
        data['auto'] = bool(payload['auto'])
    atomic_json(HOME / SETTINGS_FILE, data)
    return public_settings()


def enabled_for_auto():
    data = _read()
    return bool(data.get('api_key')) and bool(data.get('auto', True))


# ───────────────────────── 실행 상태 ─────────────────────────
def status(job):
    with RUNS_LOCK:
        run = RUNS.get(job.id)
        return deepcopy(run) if run else dict(state='idle')


def start(job, origin='button'):
    if job.state in ('running', 'pausing', 'paused', 'stopping', 'saving'):
        raise ValueError('수집을 마친 뒤 AI 매핑을 실행하세요.')
    if not color_mapping.is_manual(job):
        raise ValueError('수동 색상 매핑 작업에서만 실행할 수 있습니다.')
    if not _read().get('api_key'):
        raise ValueError('Claude API 키를 먼저 저장하세요.')
    with RUNS_LOCK:
        if RUNS.get(job.id, {}).get('state') == 'running':
            return deepcopy(RUNS[job.id])
        RUNS[job.id] = dict(state='running', origin=origin, done=0, total=0, auto_completed=0, review=0, skipped=0,
                            errors=[], message='AI 색상 판정 준비', started=time.time(), finalized=False)
    threading.Thread(target=_run_safe, args=(job,), daemon=True).start()
    return status(job)


def _update(job, **values):
    with RUNS_LOCK:
        RUNS[job.id].update(values)


def _log(job, text, level='INFO'):
    try:
        job.log('[AI 매핑] ' + text, level)
    except Exception:
        pass


def _run_safe(job):
    try:
        run(job)
    except Exception as exc:  # 어떤 오류든 화면에 보이게
        _update(job, state='error', message='AI 매핑 실패: ' + str(exc))
        _log(job, 'AI 매핑 실패: ' + str(exc), 'ERROR')


# ───────────────────────── 사진 준비 ─────────────────────────
def _image_bytes(job, image):
    if image.get('asset_path'):
        return local_images.fs_path(local_images.asset_path(job, image['asset_path'])).read_bytes()
    url = str(image.get('url') or '')
    if not url.startswith(('http://', 'https://')):
        raise ValueError('사진 주소 없음')
    request = Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
                                    'Accept': 'image/avif,image/webp,image/*,*/*;q=0.8'})
    with urlopen(request, timeout=25) as response:
        data = response.read(15_000_001)
    if len(data) > 15_000_000:
        raise ValueError('사진 용량 초과')
    return data


def _encode(data):
    with Image.open(io.BytesIO(data)) as im:
        im.seek(0)
        rgb = im.convert('RGBA')
        canvas = Image.new('RGB', rgb.size, 'white')
        canvas.paste(rgb, mask=rgb.getchannel('A'))
        canvas.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        canvas.save(out, 'JPEG', quality=85)
        return base64.b64encode(out.getvalue()).decode('ascii')


# ───────────────────────── Claude 호출 ─────────────────────────
TOOL = {
    'name': 'assign_colors',
    'description': '사진별로 보이는 색상 옵션과 확신도, 색상별 대표 사진을 기록한다.',
    'input_schema': {
        'type': 'object',
        'properties': {
            'photos': {'type': 'array', 'items': {'type': 'object', 'properties': {
                'photo': {'type': 'integer', 'description': '사진 번호(1부터)'},
                'kind': {'type': 'string', 'enum': ['product', 'not_product'],
                         'description': 'product: 이 상품의 색상을 판별할 수 있는 사진. not_product: 사이즈표·글자 안내·다른 상품·색 판별 불가'},
                'colors': {'type': 'array', 'items': {'type': 'integer'}, 'description': '사진에 실제로 보이는 이 상품의 색상 옵션 번호(여러 색이 함께 보이면 모두)'},
                'confidence': {'type': 'string', 'enum': ['high', 'medium', 'low']},
                'reason': {'type': 'string', 'description': '한 줄 근거'}},
                'required': ['photo', 'kind', 'colors', 'confidence']}},
            'main': {'type': 'array', 'items': {'type': 'object', 'properties': {
                'color': {'type': 'integer'}, 'photo': {'type': 'integer'}}, 'required': ['color', 'photo']},
                'description': '색상 옵션마다 대표이미지로 가장 좋은 사진(그 색 하나만 보이는 정면 상품컷 우선)'}},
        'required': ['photos', 'main']}}

GUIDE = """당신은 쇼핑몰 상품 사진을 색상 옵션별로 분류하는 검수자입니다.
- 각 사진에 실제로 보이는 이 상품의 색상 옵션 번호를 고르세요. 여러 벌이 함께 보이면 보이는 색을 모두 고르세요.
- 색상명이 영어·한글·약어로 달라도 같은 색이면 고르세요(블랙=BLACK=BK, 네이비=NAVY=NY, L베이지=라이트 베이지, D그레이=다크 그레이, M=멜란지 등).
- 사이즈표·실측·소재/세탁 안내·글자 위주 이미지·다른 상품·색을 판별할 수 없는 확대컷은 kind=not_product로 하세요.
- confidence: high는 사람이 봐도 틀릴 가능성이 거의 없을 때만. 비슷한 색(네이비/블랙, 아이보리/크림/화이트, 베이지/카키/그레이, 차콜/블랙)끼리 애매하거나
  조명·필터 때문에 확신이 없으면 medium 또는 low로 하세요. 옵션에 없는 색으로 보이면 colors를 비우고 low로 하세요.
- 모든 사진에 대해 빠짐없이 답하고, main에는 색상 옵션마다 대표 사진 1장을 고르세요(그 색이 보이는 사진이 없으면 생략)."""


def _call(job, key, model, content):
    body = json.dumps(dict(model=model, max_tokens=4000, tools=[TOOL], tool_choice={'type': 'tool', 'name': 'assign_colors'},
                           messages=[{'role': 'user', 'content': content}])).encode('utf-8')
    waits = [5, 15, 40]
    while True:
        request = Request(API_URL, data=body, method='POST', headers={
            'x-api-key': key, 'anthropic-version': API_VERSION, 'content-type': 'application/json'})
        try:
            with urlopen(request, timeout=180) as response:
                data = json.loads(response.read())
            break
        except HTTPError as exc:
            detail = exc.read()[:500].decode('utf-8', 'replace')
            code = exc.code
            exc.close()
            if code in (401, 403):
                raise ValueError('Claude API 키가 거부되었습니다(HTTP ' + str(code) + '). 키를 확인하세요.')
            if code in (429, 500, 502, 503, 504, 529) and waits:
                wait = waits.pop(0)
                _log(job, f'Claude API HTTP {code} → {wait}초 후 다시 시도', 'WARNING')
                time.sleep(wait)
                continue
            raise ValueError(f'Claude API 오류 HTTP {code}: {detail}')
        except (URLError, TimeoutError, OSError) as exc:
            if waits:
                wait = waits.pop(0)
                _log(job, f'Claude API 연결 실패({type(exc).__name__}) → {wait}초 후 다시 시도', 'WARNING')
                time.sleep(wait)
                continue
            raise ValueError('Claude API에 연결할 수 없습니다(인터넷·회사망 차단 확인): ' + type(exc).__name__)
    usage = data.get('usage') or {}
    for block in data.get('content') or []:
        if block.get('type') == 'tool_use' and block.get('name') == 'assign_colors':
            return block.get('input') or {}, usage
    raise ValueError('Claude 응답에 판정 결과가 없습니다.')


def judge_group(job, key, model, group):
    """품번 1개 판정 → {image_id: dict(colors=[color_id], kind, confidence, reason)}, {color_id: main image_id}."""
    colors = group['colors']
    options = '\n'.join(f'{n}) {c.get("label") or c.get("color_name") or c.get("color_code")}' for n, c in enumerate(colors, 1))
    images = group['images'][:MAX_PHOTOS]
    verdicts, mains, tokens = {}, {}, 0
    for start in range(0, len(images), CHUNK):
        chunk = images[start:start + CHUNK]
        content = [{'type': 'text', 'text': GUIDE + f'\n\n품번: {group["code"]}\n상품명: {group.get("name") or ""}\n색상 옵션:\n{options}\n\n'
                                                   f'아래 사진 {len(chunk)}장을 판정하세요.'}]
        numbered = []
        for image in chunk:
            try:
                data = _encode(_image_bytes(job, image))
            except Exception as exc:
                verdicts[image['id']] = dict(colors=[], kind='error', confidence='low', reason='사진을 열 수 없음: ' + str(exc)[:80])
                continue
            numbered.append(image)
            content.append({'type': 'text', 'text': f'사진 {len(numbered)}'})
            content.append({'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': data}})
        if not numbered:
            continue
        result, usage = _call(job, key, model, content)
        tokens += int(usage.get('input_tokens') or 0) + int(usage.get('output_tokens') or 0)
        for row in result.get('photos') or []:
            try:
                image = numbered[int(row['photo']) - 1]
            except (KeyError, ValueError, TypeError, IndexError):
                continue
            ids = [colors[int(n) - 1]['id'] for n in row.get('colors') or [] if isinstance(n, int) and 1 <= n <= len(colors)]
            verdicts[image['id']] = dict(colors=list(dict.fromkeys(ids)), kind=row.get('kind', 'product'),
                                         confidence=row.get('confidence', 'low'), reason=str(row.get('reason') or '')[:200])
        for row in result.get('main') or []:
            try:
                color = colors[int(row['color']) - 1]['id']
                image = numbered[int(row['photo']) - 1]['id']
            except (KeyError, ValueError, TypeError, IndexError):
                continue
            mains.setdefault(color, image)
    for image in group['images']:
        verdicts.setdefault(image['id'], dict(colors=[], kind='product', confidence='low', reason='판정 결과 없음'))
    return verdicts, mains, tokens


def decide(group, verdicts, mains):
    """→ (auto: bool, assignments {image_id:[color_id]}, orders {color_id:[image_id]}, note)."""
    order = [i['id'] for i in group['images']]
    sure = {iid: v['colors'] for iid, v in verdicts.items() if v['kind'] == 'product' and v['confidence'] == 'high' and v['colors']}
    suggest = {iid: v['colors'] for iid, v in verdicts.items() if v['kind'] == 'product' and v['confidence'] in ('high', 'medium') and v['colors']}
    all_sure = all(v['confidence'] == 'high' and (v['kind'] == 'not_product' or v['colors']) for v in verdicts.values())
    covered = all(any(c['id'] in ids for ids in sure.values()) for c in group['colors'])
    auto = bool(group['colors']) and all_sure and covered
    chosen = sure if auto else suggest
    orders = {}
    for color in group['colors']:
        cid = color['id']
        photos = [iid for iid in order if cid in chosen.get(iid, [])]
        if not photos:
            continue
        main = mains.get(cid) if mains.get(cid) in photos else None
        if main is None:  # 그 색 하나만 보이는 사진을 대표로
            main = next((iid for iid in photos if chosen[iid] == [cid]), photos[0])
        orders[cid] = [main] + [iid for iid in photos if iid != main]
    assignments = {}
    for cid, photos in orders.items():
        for iid in photos:
            assignments.setdefault(iid, []).append(cid)
    if auto:
        note = 'AI 판정: 모든 사진 확신 → 자동 완료'
    else:
        missing = [c.get('label') or c.get('color_name') for c in group['colors'] if not any(c['id'] in ids for ids in sure.values())]
        unsure = sum(1 for v in verdicts.values() if v['confidence'] != 'high')
        note = 'AI 판정: 검토 필요(' + ', '.join(filter(None, [f'확신 낮은 사진 {unsure}장' if unsure else '',
                                                              ('사진 없는 색상 ' + '/'.join(missing)) if missing else ''])) + ')'
    return auto, assignments, orders, note


# ───────────────────────── 실행 ─────────────────────────
def run(job):
    settings = _read()
    key, model = settings.get('api_key'), settings.get('model') or DEFAULT_MODEL
    if not key:
        raise ValueError('Claude API 키가 없습니다.')
    with job.data_lock:
        view = color_mapping.snapshot(job)
        state = color_mapping.read_state(job)
    targets = []
    for group in view['groups']:
        saved = state.get('groups', {}).get(group['id'], {})
        if group['complete'] or (saved.get('confirmed') and not saved.get('ai')):
            continue  # 이미 완료했거나 사람이 저장한 품번은 그대로
        if not group['colors'] or not group['images']:
            continue
        targets.append(group)
    _update(job, total=len(targets), skipped=len(view['groups']) - len(targets), message=f'AI 판정 대상 {len(targets)}개 품번 · 모델 {model}')
    _log(job, f'시작: 대상 {len(targets)}개 품번(이미 완료·수동 저장 {len(view["groups"]) - len(targets)}개 제외), 모델 {model}')
    results, tokens = [], 0
    for index, group in enumerate(targets, 1):
        _update(job, message=f'{index}/{len(targets)} {group["code"]} 판정 중 (사진 {len(group["images"])}장)')
        try:
            verdicts, mains, used = judge_group(job, key, model, group)
        except ValueError as exc:
            if '키가 거부' in str(exc) or '연결할 수 없습니다' in str(exc):
                raise
            with RUNS_LOCK:
                RUNS[job.id]['errors'].append(f'{group["code"]}: {exc}')
            _log(job, f'{group["code"]}: {exc}', 'WARNING')
            _update(job, done=index)
            continue
        tokens += used
        auto, assignments, orders, note = decide(group, verdicts, mains)
        results.append(dict(group_id=group['id'], signature=group['signature'], auto=auto, assignments=assignments, orders=orders,
                            note=note, verdicts=verdicts, colors=[c['id'] for c in group['colors']]))
        _log(job, f'{group["code"]}: {note}', 'SUCCESS' if auto else 'INFO')
        _update(job, done=index, tokens=tokens)
        if len(results) >= 10:  # 중간 저장(오래 걸려도 진행분 보존)
            _apply(job, results)
            results = []
    if results:
        _apply(job, results)
    with job.data_lock:
        view = color_mapping.snapshot(job)
    finalized = False
    if view['groups'] and all(g['complete'] for g in view['groups']) and not view['finalized']:
        try:
            color_mapping.finalize(job, dict(expected_revision=view['revision']))
            finalized = True
            _log(job, '모든 품번 자동 완료 → 매핑 완료 · 결과 재구성까지 실행', 'SUCCESS')
        except ValueError as exc:
            _log(job, '자동 결과 재구성 실패(매핑 화면에서 완료를 눌러주세요): ' + str(exc), 'WARNING')
    with RUNS_LOCK:
        run_state = RUNS[job.id]
        review = sum(1 for g in view['groups'] if not g['complete'])
        run_state.update(state='done', finalized=finalized, review=review, auto_completed=run_state.get('auto_completed', 0),
                         message=('AI 매핑 완료' + (' · 결과 재구성 완료' if finalized else f' · 검토 필요 {review}개 품번')
                                  + (f' · 오류 {len(run_state["errors"])}건' if run_state['errors'] else '')))
    _log(job, f'끝: 자동 완료 {RUNS[job.id]["auto_completed"]}개, 검토 필요 {review}개, 사용 토큰 약 {tokens:,}')


def _apply(job, results):
    """판정 결과를 매핑 저장 파일에 반영. 자동 완료 품번은 확정(confirmed), 나머지는 미리 선택만."""
    with job.data_lock:
        view = color_mapping.snapshot(job)
        state = color_mapping.read_state(job)
        groups = {g['id']: g for g in view['groups']}
        applied = auto = 0
        for result in results:
            group = groups.get(result['group_id'])
            if group is None or group['signature'] != result['signature']:
                continue  # 그 사이 사진 구성이 바뀜
            saved = state.setdefault('groups', {}).get(group['id'])
            if saved and saved.get('confirmed') and not saved.get('ai'):
                continue  # 판정 중 사람이 저장함
            valid = {c['id'] for c in group['colors']}
            assignments = {iid: [c for c in ids if c in valid] for iid, ids in result['assignments'].items()}
            assignments = {iid: ids for iid, ids in assignments.items() if ids}
            orders = {cid: ids for cid, ids in result['orders'].items() if cid in valid}
            confirmed = sorted(orders) if result['auto'] and set(orders) == valid else []
            state['groups'][group['id']] = dict(assignments=assignments, orders=orders, confirmed=confirmed, image_signature=group['signature'],
                                                all_photos=True, ai=dict(auto=bool(confirmed), note=result['note'], at=int(time.time()),
                                                                         verdicts=result['verdicts']))
            applied += 1
            auto += bool(confirmed)
        if not applied:
            return
        state.update(revision=view['revision'] + 1, finalized=False, fingerprint=view['fingerprint'])
        atomic_json(job.dir / 'color_mapping.json', state)
        job._mapping_view_cache = None
    with RUNS_LOCK:
        RUNS[job.id]['auto_completed'] = RUNS[job.id].get('auto_completed', 0) + auto
