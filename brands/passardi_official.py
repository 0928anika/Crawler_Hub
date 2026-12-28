PORTAL_API_VERSION = 1
"""파사디(PASSARDI) 공식몰 psdg-passardi.com (고도몰).
자체상품코드 1개 = 색상별 상품 페이지 여러 개(예: P26WSL553M → BLACK 페이지, BEIGE 페이지).
색상 페이지마다 그 색의 사진만 있으므로 색상별 자동 매핑. 한 페이지에 색상이 여러 개면 그 페이지 사진만 수동 매핑.
"""
REVISION = 'passardi-official-v2'


# ───────────────────────── 공통 도우미 (브랜드 파일마다 동일하게 포함) ─────────────────────────
import hashlib
import ast
import base64
import os
import subprocess
import tempfile
import time
from pathlib import Path
import html
import io
import json
import re
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urljoin, urlsplit, parse_qs, unquote
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image, UnidentifiedImageError
from crawler_rules import check_public_image, validate_gallery_image, gallery_slots
from detail_store import excel_detail
from regular_price import amount

POLICY = {'checked_on': '2026-11-12', 'source': 'https://marketplace.coupang.com/mba/listing',
          'route': 'WING 웹/엑셀', 'min_side': 500, 'max_bytes': 10000000,
          'formats': ('JPEG', 'PNG', 'WEBP'), 'max_aspect': 1.8,
          'note': '정지 WebP·비율 1.8은 프로젝트 보수적 정책이며 WING 공식 비율 제한이 아님. 등록 승인 전체는 보장하지 않음.'}
DETAIL_MAX_BYTES = 30000000
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
# 대표·추가 후보에서 빼는 구체적 신호(파일 경로·alt). 일반 순번 _01/_02는 신호가 아님.
SHOT_NEGATIVE = re.compile(r'size[_-]?(?:guide|chart|info)|sizechart|measure|사이즈|실측|측정|고시|notice|banner|'
                           r'collage|swatch|colorchip|color_chip|logo|icon|cs_info|delivery|shipping|배송|교환|반품|'
                           r'event|coupon|review', re.I)


class CrawlError(Exception):
    """현재 입력 행의 수집 실패."""


def fetch(ctx, url, hosts, *, data=None, headers=None, limit=8000000, timeout=20, method=None):
    """제한된 시간·용량·재시도로 공식 출처만 조회. 4xx는 재시도하지 않는다."""
    url = quote(url, safe=':/?&=%+#,;@!$*()~[]')
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or (hosts and parts.hostname not in hosts):
        raise CrawlError('허용되지 않은 조회 주소: ' + url)
    head = {'User-Agent': UA, 'Accept-Language': 'ko-KR,ko;q=0.9', 'Accept': '*/*'}
    head.update(headers or {})
    failure = ''
    for attempt in range(3):
        ctx.checkpoint()
        try:
            req = Request(url, data=data, headers=head, method=method)
            with build_opener().open(req, timeout=timeout) as response:
                final = response.geturl()
                if hosts and urlsplit(final).hostname not in hosts:
                    raise CrawlError('공식 출처 밖으로 이동: ' + final)
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise CrawlError('응답 최대 용량 초과: ' + url)
                return body, final, response.headers.get('Content-Type', '')
        except HTTPError as exc:
            code = exc.code
            exc.close()
            failure = 'HTTP ' + str(code) + ': ' + url
            if 400 <= code < 500:
                raise CrawlError(failure) from None
        except (OSError, HTTPException) as exc:
            failure = '통신 오류: ' + url + ': ' + str(exc)
        finally:
            ctx.checkpoint()
        if attempt < 2:
            ctx.log(str(attempt + 1) + '/2 재시도: ' + failure, 'WARNING')
    raise CrawlError(failure or ('요청 실패: ' + url))


def decode(body, content_type=''):
    match = re.search(r'charset=([\w-]+)', content_type or '', re.I)
    for encoding in ([match[1]] if match else []) + ['utf-8-sig', 'cp949']:
        try:
            return body.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode('utf-8', errors='replace')


def soup(text):
    return BeautifulSoup(text, 'html.parser')


def get_html(ctx, url, hosts, **kw):
    body, final, ctype = fetch(ctx, url, hosts, **kw)
    return decode(body, ctype), final


def absolute(base, src):
    src = (src or '').strip()
    if not src or src.startswith('data:') or src.startswith('javascript'):
        return ''
    if src.startswith('//'):
        src = 'https:' + src
    url = urljoin(base, src)
    host = urlsplit(url).hostname or ''
    if host not in HOSTS and not host.endswith('.cdn-nhncommerce.com'):
        return ''
    if url.startswith('http://'):
        url = 'https://' + url[7:]
    return url.split('#')[0]


def img_src(tag):
    for key in ('ec-data-src', 'data-src', 'data-original', 'data-lazy', 'src'):
        value = (tag.get(key) or '').strip()
        if value and not value.startswith('data:'):
            return value
    return ''


def esc(value):
    return html.escape(re.sub(r'\s+', ' ', str(value or '')).strip(), quote=True)


def clean_name(raw, aliases, codes, drop_tags=True):
    """브랜드명·공식 품번이 실제로 들어 있을 때만 제거. 앞쪽 [행사/브랜드] 태그는 출력 정리로 제거."""
    name = str(raw or '')
    if drop_tags:
        name = re.sub(r'^\s*(?:\[[^\]]*\]\s*)+', '', name)
    for token in sorted({t for t in list(aliases) + list(codes) if t}, key=len, reverse=True):
        name = re.sub(r'[\(\[]\s*' + re.escape(token) + r'(?:[_\-][A-Za-z0-9]{1,4})?\s*[\)\]]', ' ', name, flags=re.I)
        name = re.sub(r'(?<![A-Za-z0-9가-힣])' + re.escape(token) + r'(?:_[A-Za-z0-9]{1,4})?(?![A-Za-z0-9가-힣])', ' ', name, flags=re.I)
    name = re.sub(r'\(\s*\)|\[\s*\]', ' ', name)
    name = re.sub(r'\s+', ' ', name).strip(' -_/|·')
    if not name:
        raise CrawlError('정리 후 실제 상품명이 비었습니다: ' + str(raw))
    return name


def color_entry(name, code=''):
    name, code = str(name or '').strip(), str(code or '').strip()
    if not name and not code:
        raise CrawlError('실제 색상명 또는 색상코드가 없습니다.')
    label = name + ' (' + code + ')' if name and code else name or code
    return {'color_name': name, 'color_code': code, 'label': label}


def joined(values):
    return ','.join(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))


# ── 이미지 검사 ──
def inspect(ctx, url, cache, max_bytes=None):
    """공개 GET(쿠키·Referer 없음) + 실제 바이트 해독. 결과는 URL별 캐시."""
    # 본문 검증이 끝난 이미지는 갤러리에서도 재사용하고 크기 제한은 shot_problem에서 다시 확인한다.
    if url not in cache:
        ctx.checkpoint()
        try:
            result = check_public_image(url, timeout=12, max_bytes=max_bytes or POLICY['max_bytes'],
                                        retries=1, checkpoint=ctx.checkpoint, tls_compatibility=True)
        except (HTTPException, OSError, EOFError, SyntaxError) as exc:
            result = dict(status='unknown', reasons=[str(exc)])
        if result['status'] == 'accessible':
            try:
                with Image.open(io.BytesIO(result['data'])) as im:
                    result['animated'] = bool(getattr(im, 'is_animated', False))
            except (UnidentifiedImageError, OSError, ValueError):
                result['animated'] = False
            result['digest'] = hashlib.sha256(result['data']).hexdigest()
        cache[url] = result
        ctx.checkpoint()
    return cache[url]


def shot_problem(result, url, context=''):
    """대표·추가 후보 규칙. 빈 문자열이면 통과."""
    if len(url) > 200:
        return '이미지 URL 200자 초과'
    if result['status'] != 'accessible':
        return '공개 접근/해독 불가(' + result['status'] + '): ' + ', '.join(result.get('reasons') or [])
    width, height, fmt = result.get('width') or 0, result.get('height') or 0, result.get('format')
    if fmt not in POLICY['formats']:
        return '정책 외 형식 ' + str(fmt)
    if result.get('animated'):
        return '애니메이션 이미지'
    if len(result['data']) > POLICY['max_bytes']:
        return '10,000,000바이트 초과'
    if min(width, height) < POLICY['min_side']:
        return '짧은 변 500px 미만 ' + str(width) + 'x' + str(height)
    if max(width, height) / min(width, height) > POLICY['max_aspect']:
        return '통짜·배너 의심 비율 ' + str(width) + 'x' + str(height)
    if SHOT_NEGATIVE.search(unquote(urlsplit(url).path) + ' ' + str(context or '')):
        return '사이즈표·고시·배너 등 제외 신호'
    return ''


def screen_shots(ctx, urls, cache, seen=None, contexts=None):
    """규칙을 통과한 개별 컷 URL 목록(원래 순서). 같은 바이트는 1장만."""
    seen = set() if seen is None else seen
    accepted = []
    for url in urls:
        ctx.checkpoint()
        result = inspect(ctx, url, cache)
        problem = shot_problem(result, url, (contexts or {}).get(url, ''))
        if problem:
            ctx.log('사진 후보 제외: ' + problem + ' / ' + url, 'WARNING')
            continue
        if result['digest'] in seen:
            continue
        seen.add(result['digest'])
        accepted.append(url)
        ctx.log('사진 후보 채택: ' + str(result['format']) + ' ' + str(result['width']) + 'x' + str(result['height']) + ' / ' + url, 'INFO')
    return accepted


def auto_slots(ctx, urls, cache, mapping_evidence):
    """공식 색상 연결이 확인된 사진만 자동 채택. 대표 1 + 추가 5슬롯."""
    candidates = []
    for url in urls:
        result = inspect(ctx, url, cache)
        if result['status'] != 'accessible':
            continue
        validation = validate_gallery_image(result['data'], role='product_shot', mapping_verified=True,
            single_shot_verified=True, mapping_evidence=mapping_evidence,
            content_evidence='공식 상품 갤러리 영역; 형식·픽셀·비율·제외 신호 검사 통과 ' + str(result['width']) + 'x' + str(result['height']))
        candidates.append({'url': url, 'validation': validation})
    main, extras, warning = gallery_slots(candidates)
    if warning:
        ctx.log(warning, 'WARNING')
    return main or '', extras


def apply_images(ctx, record, main, extras):
    if ctx.enabled('main_image'):
        record['main_image'] = main
    if ctx.enabled('additional_images'):
        record['additional_images'] = ','.join(extras)


# 상세는 공식 본문 이미지 원본만 사용한다.
def detail_images(ctx, urls, cache):
    """접근 가능한 상세 이미지만 남기고 실패한 파일은 로그에 기록한다."""
    kept = []
    for url in dict.fromkeys(urls):
        ctx.checkpoint()
        result = inspect(ctx, url, cache, DETAIL_MAX_BYTES)
        if result['status'] == 'accessible':
            kept.append(url)
        else:
            ctx.log('상세 이미지 제외 · ' + ', '.join(result['reasons']) + ' · ' + url, 'WARNING')
    return kept


# 파사디 · 공식몰 (고도몰)
SITE = 'https://www.psdg-passardi.com'
HOSTS = ('www.psdg-passardi.com', 'psdg-passardi.com')
BRAND = '파사디'


def model_key(value):
    return re.sub(r'[\u200b\ufeff\u2060]', '', str(value or '')).strip().upper()


def goods_number(url):
    parts = urlsplit(url)
    if parts.hostname in HOSTS and parts.path.rstrip('/') == '/goods/goods_view.php':
        number = parse_qs(parts.query).get('goodsNo', [''])[0]
        if re.fullmatch(r'[0-9]+', number):
            return number
    return ''


def search(ctx, code):
    numbers = []
    for page in range(1, 11):
        url = SITE + '/goods/goods_search.php?' + urlencode({'keyword': code, 'page': page})
        text, final = get_html(ctx, url, HOSTS)
        direct = goods_number(final)
        if direct:
            return list(dict.fromkeys(numbers + [direct]))
        doc = soup(text)
        before = len(numbers)
        for anchor in doc.select('.item_cont a[href*="goodsNo="], .goods_list_cont a[href*="goodsNo="]'):
            number = goods_number(urljoin(final, anchor['href']))
            if number and number not in numbers:
                numbers.append(number)
        if len(numbers) == before or not doc.select_one('.pagination a[href*="page="]'):
            break
    return numbers


def product(ctx, number):
    url = SITE + '/goods/goods_view.php?goodsNo=' + number
    text, final = get_html(ctx, url, HOSTS)
    doc = soup(text)
    heading = doc.select_one('.item_detail_tit h3')
    og = doc.select_one('meta[property="og:title"]')
    name = (heading.get_text(' ', strip=True) if heading else '') or (og.get('content', '') if og else '')
    rows = {}
    for dl in doc.select('.item_detail_list dl'):
        dt, dd = dl.select_one('dt'), dl.select_one('dd')
        if dt and dd:
            rows.setdefault(dt.get_text(' ', strip=True), re.sub(r'\s+', ' ', dd.get_text(' ', strip=True)))
    if goods_number(final) != number or rows.get('상품코드', number) != number:
        raise CrawlError('요청한 상품번호와 상세페이지가 다릅니다 · ' + number)
    options = []
    select = doc.select_one('select[name="optionSnoInput"]')
    title = select.select_one('option').get_text(' ', strip=True) if select and select.select_one('option') else ''
    color_first = re.search(r'(컬러|색상)\s*/\s*사이즈', title)
    for option in select.select('option') if select else []:
        value = option.get('value') or ''
        if not value:
            continue
        label = value.split('^|^', 1)[1] if '^|^' in value else re.sub(r'\s*:.*$', '', option.get_text(' ', strip=True))
        label = re.sub(r'\s*\[품절\]\s*$', '', label).strip()
        parts = [p.strip() for p in label.split('/') if p.strip()]
        if len(parts) < 2:
            continue
        # 색상 안의 슬래시(I/BEIGE 등)는 보존하고 명시된 사이즈만 분리한다.
        size = parts.pop(-1 if color_first else 0)
        options.append({'size': size, 'color': '/'.join(parts)})
    if options and not color_first and not re.search(r'사이즈\s*/\s*(컬러|색상)', title):
        raise CrawlError('사이즈·색상 순서 확인 필요 · ' + title)
    return dict(url=final, number=number, doc=doc, text=text, name=name,
                code=model_key(rows.get('자체상품코드')), rows=rows, options=options)


def gallery(page):
    """공식 갤러리: 같은 인덱스는 확대(magnify) 원본 우선, 없으면 detail. 썸네일(thumb) 제외."""
    arrays = {'magnify': {}, 'detail': {}}
    pattern = r"(magnify|detail)KeyID\[(\d+)\]\s*=\s*(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')"
    for match in re.finditer(pattern, page['text']):
        try:
            markup = ast.literal_eval(match[3])
        except (SyntaxError, ValueError):
            continue
        for image in soup(markup).select('img'):
            url = absolute(page['url'], img_src(image))
            if url and '/thumb/' not in url and '/goods/' + page['number'] + '/image/' in url:
                arrays[match[1]][int(match[2])] = url
    result = []
    for index in sorted(set(arrays['magnify']) | set(arrays['detail'])):
        url = arrays['magnify'].get(index) or arrays['detail'].get(index)
        if url not in result:
            result.append(url)
    return result


def body_images(ctx, page):
    """공식 상세 본문 URL을 모으고 내장 이미지의 원본 바이트는 사이즈표 판독용으로 분리한다."""
    box = page['doc'].select_one('.detail_explain_box .txt-manual') or page['doc'].select_one('.detail_explain_box') or page['doc'].select_one('#detail')
    urls, inline = [], 0
    page['inline'] = []
    for img in box.select('img') if box else []:
        raw = img_src(img)
        if (img.get('src') or '').startswith('data:') and not raw:
            inline += 1
            match = re.match(r'data:image/(?:png|jpe?g|webp);base64,(.+)$', (img.get('src') or '').strip(), re.S)
            if match:
                try:
                    page['inline'].append(base64.b64decode(match[1], validate=False))
                except ValueError:
                    pass
            continue
        url = absolute(page['url'], raw)
        context = unquote(url) + ' ' + str(img.get('alt') or '')
        if url and url not in urls and not re.search(r'banner|logo|icon|delivery|shipping|배송|교환|반품', context, re.I):
            urls.append(url)
    if inline:
        ctx.log(f'본문 내장 이미지 {inline}장 확인 · {page["url"]}', 'INFO')
    return urls


def price_of(page):
    """판매가 = 할인적용가(표시될 때) 또는 공식 판매가. 정상가 = 공식 정가, 없으면 할인 전 판매가(할인적용가가 따로 표시될 때만)."""
    listed = amount(re.sub(r'[^\d]', '', page['rows'].get('판매가', '')) or None)
    hidden = page['doc'].select_one('input[name="set_goods_price"]')
    listed = listed or amount(hidden.get('value') if hidden else None)
    discounted = amount(re.sub(r'[^\d]', '', page['rows'].get('할인적용가', '')) or None)
    sale = discounted if discounted and listed and discounted < listed else listed
    return sale, listed, discounted


def regular_of(page):
    fixed = page['doc'].select_one('input[name="set_goods_fixedPrice"]')
    value = amount(fixed.get('value') if fixed else None)
    if value:
        return value
    sale, listed, discounted = price_of(page)
    return listed if discounted and listed and discounted < listed else None



# ───────── 사이즈표(본문에 직접 박힌 이미지) → 글자 표로 다시 만들기 ─────────
# 파사디 사이즈표는 같은 양식: 'SIZE SPEC' 제목, '(단위 : CM)', 검은 선으로 칸이 나뉜 표(머리행·첫 열 회색), 오른쪽 소재, 아래 안내문.
# 선으로 칸을 찾고 칸마다 Windows 기본 OCR로 읽는다. 숫자 칸이 하나라도 확인되지 않으면 틀린 표를 넣지 않고 생략한다.
POWERSHELL_OCR = r"""
param([string]$Manifest)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$method=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Await($operation,$type){$task=$method.MakeGenericMethod($type).Invoke($null,@($operation));$task.Wait();return $task.Result}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if($null -eq $engine){throw 'Windows OCR language unavailable. Install Korean or English OCR language in Windows Settings.'}
$items=Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8|ConvertFrom-Json
$results=@(foreach($item in $items){
    $stream=$null;$bitmap=$null
    try {
        $file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync([string]$item.path)) ([Windows.Storage.StorageFile])
        $stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines=@($result.Lines | ForEach-Object { $_.Text })
        $words=@(foreach($line in $result.Lines){foreach($w in $line.Words){@{t=$w.Text;x=$w.BoundingRect.X;y=$w.BoundingRect.Y;w=$w.BoundingRect.Width;h=$w.BoundingRect.Height}}})
        @{index=$item.index;text=($lines -join ' ');words=$words;error=''}
    } catch { @{index=$item.index;text='';error=$_.Exception.Message} }
    finally {if($null -ne $stream){$stream.Dispose()};if($null -ne $bitmap){$bitmap.Dispose()}}
})
ConvertTo-Json -InputObject $results -Depth 6 -Compress
"""
MAX_OCR_TILES = 200


def ocr_tiles(ctx, tiles, work):
    """Windows 기본 OCR로 조각 이미지들을 한 번에 읽는다(PowerShell 1회). 윈도우가 아니거나 실패하면 빈 결과."""
    if not tiles:
        return {}
    if os.name != 'nt':
        ctx.log('Windows가 아니어서 사이즈표 OCR을 건너뜁니다 → 사이즈표 생략', 'INFO')
        return {}
    tiles = tiles[:MAX_OCR_TILES]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    items = []
    for i, tile in enumerate(tiles):
        ctx.checkpoint()
        path = work / ('tile_' + str(i) + '.png')
        tile.save(path)
        items.append({'index': i, 'path': str(path.resolve())})
    script = work / 'recognize.ps1'
    script.write_text(POWERSHELL_OCR, encoding='utf-8-sig')
    manifest = work / 'ocr_input.json'
    manifest.write_text(json.dumps(items, ensure_ascii=False), encoding='utf-8')
    command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script.resolve()), '-Manifest', str(manifest.resolve())]
    texts = {}
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(command, stdout=stdout, stderr=stderr, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        deadline = time.monotonic() + min(180, 40 + len(items))
        try:
            while process.poll() is None:
                ctx.checkpoint()
                if time.monotonic() > deadline:
                    raise CrawlError('Windows OCR 시간 초과')
                time.sleep(.1)
            stdout.seek(0)
            stderr.seek(0)
            output = stdout.read().decode('utf-8-sig', errors='replace')
            if process.returncode:
                raise CrawlError('Windows OCR 실패: ' + stderr.read().decode('utf-8', errors='replace')[:300])
            result = json.loads(output)
            for item in result if isinstance(result, list) else [result]:
                words = item.get('words') or []
                words = [words] if isinstance(words, dict) else words
                texts[int(item['index'])] = {'text': str(item.get('text') or ''), 'words': [w for w in words if isinstance(w, dict)]}
                if item.get('error'):
                    ctx.log('OCR 오류: ' + str(item['error'])[:200], 'WARNING')
        except (CrawlError, ValueError, OSError, KeyError) as exc:
            ctx.log(str(exc) + ' → 사이즈표 생략', 'WARNING')
            return {}
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
    return texts


def flat_gray(blob):
    with Image.open(io.BytesIO(blob)) as im:
        if im.width * im.height > 4000000 or max(im.size) > 4096:
            raise ValueError('사이즈표 이미지 크기 초과')
        im = im.convert('RGBA')
        bg = Image.new('RGBA', im.size, (255, 255, 255, 255))
        bg.alpha_composite(im)
        return bg.convert('L')


def runs(flags, min_len=1, gap=0):
    """True 구간들의 (시작, 끝). gap 이하로 떨어진 구간은 합침."""
    out, start = [], None
    for i, f in enumerate(list(flags) + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            if out and start - out[-1][1] <= gap:
                out[-1] = (out[-1][0], i)
            else:
                out.append((start, i))
            start = None
    return [r for r in out if r[1] - r[0] >= min_len]


def chart_grid(gray):
    """검은 칸선으로 표의 가로선·세로선 위치. 표가 아니면 None."""
    w, h = gray.size
    px = gray.load()
    dark = lambda x, y: px[x, y] < 110
    hrows = []
    for y in range(h):
        best = cur = 0
        for x in range(w):
            cur = cur + 1 if dark(x, y) else 0
            best = max(best, cur)
        hrows.append(best > w * 0.3)
    hlines = [((a + b - 1) // 2, a, b) for a, b in runs(hrows)]
    if len(hlines) < 3:
        return None
    top, bottom = hlines[0][0], hlines[-1][0]
    span = bottom - top
    vcols = [sum(1 for y in range(top, bottom + 1) if dark(x, y)) > span * 0.9 for x in range(w)]
    vlines = [((a + b - 1) // 2, a, b) for a, b in runs(vcols)]
    if len(vlines) < 3:
        return None
    return hlines, vlines


def text_lines(gray, box):
    """영역 안의 글자 줄(가로 띠)마다 글자가 있는 좌우 범위까지 잘라낸 상자 목록."""
    x0, y0, x1, y1 = box
    if x1 - x0 < 5 or y1 - y0 < 5:
        return []
    px = gray.load()
    rows = [any(px[x, y] < 160 for x in range(x0, x1)) for y in range(y0, y1)]
    boxes = []
    for a, b in runs(rows, min_len=6, gap=2):
        cols = [any(px[x, y] < 160 for y in range(y0 + a, y0 + b)) for x in range(x0, x1)]
        spans = runs(cols, gap=40)
        if spans:
            boxes.append((x0 + spans[0][0], y0 + a, x0 + spans[-1][1], y0 + b))
    return boxes


def tile(gray, box, inset=0, scale=4.0):
    x0, y0, x1, y1 = box
    crop = gray.crop((x0 + inset, y0 + inset, x1 - inset, y1 - inset))
    if inset:  # 회색 셀 배경만 제거하고 표 바깥의 작은 글자 윤곽은 보존한다.
        crop = crop.point(lambda v: 255 if v > 185 else v)
    factor = max(1.0, min(scale, 140 / max(1, crop.height), 2440 / max(1, crop.width)))
    crop = crop.resize((max(1, round(crop.width * factor)), max(1, round(crop.height * factor))), Image.Resampling.LANCZOS)
    pad = Image.new('RGB', (crop.width + 60, crop.height + 60), 'white')
    pad.paste(crop, (30, 30))
    return pad


def number_cell(text):
    value = re.sub(r'\s+', '', text or '').replace(',', '.').replace('·', '.')
    value = value.translate(str.maketrans({'O': '0', 'o': '0', 'D': '0', 'l': '1', 'I': '1', '|': '1', 'S': '5', 's': '5',
                                           'B': '8', 'Z': '2', 'z': '2', '_': '.', ':': '.'}))
    value = value.strip('.')
    return value if re.fullmatch(r'\d{1,3}(?:\.\d{1,2})?', value) else None


FULL_OCR_MAX = 2500  # Windows OCR 최대 이미지 변(2600px) 이내


def full_chart_image(gray, hlines, vlines):
    """칸선을 지운 표 전체 이미지(확대). Windows OCR은 칸 하나보다 줄 전체를 훨씬 잘 읽는다. → (이미지, 배율)."""
    clean = gray.copy()
    px = clean.load()
    w, h = clean.size
    left, right = max(0, vlines[0][1] - 1), min(w, vlines[-1][2] + 2)
    top, bottom = max(0, hlines[0][1] - 1), min(h, hlines[-1][2] + 2)
    for _, a, b in hlines:  # 표 안의 칸선만 지움(표 밖 글자는 그대로)
        for y in range(max(0, a - 1), min(h, b + 2)):
            for x in range(left, right):
                if px[x, y] < 160:
                    px[x, y] = 255
    for _, a, b in vlines:
        for x in range(max(0, a - 1), min(w, b + 2)):
            for y in range(top, bottom):
                if px[x, y] < 160:
                    px[x, y] = 255
    clean = clean.point(lambda v: 255 if v > 185 else v)  # 회색 칸 배경 → 흰색
    factor = max(1.0, min(2.5, FULL_OCR_MAX / max(w, h)))
    return clean.resize((round(w * factor), round(h * factor)), Image.Resampling.LANCZOS).convert('RGB'), factor


def words_by_cell(words, cells, factor):
    """전체 표 OCR 단어(위치 포함)를 칸 상자에 배정 → {(행, 열): 글자}."""
    found = {}
    for word in words or []:
        try:
            text = str(word.get('t') or '').strip()
            cx = (float(word['x']) + float(word['w']) / 2) / factor
            cy = (float(word['y']) + float(word['h']) / 2) / factor
        except (KeyError, TypeError, ValueError):
            continue
        if not text:
            continue
        for r, row in enumerate(cells):
            for c, (x0, y0, x1, y1) in enumerate(row):
                if x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2:
                    found.setdefault((r, c), []).append((cx, text))
    return {key: ' '.join(t for _, t in sorted(parts)) for key, parts in found.items()}


def words_in_box(words, box, factor):
    """표 전체 OCR 단어 중 글 줄 상자(제목·단위·소재·안내문) 안의 것 → 한 줄 글."""
    x0, y0, x1, y1 = box
    parts = []
    for word in words or []:
        try:
            text = str(word.get('t') or '').strip()
            cx = (float(word['x']) + float(word['w']) / 2) / factor
            cy = (float(word['y']) + float(word['h']) / 2) / factor
        except (KeyError, TypeError, ValueError):
            continue
        if text and x0 - 3 <= cx <= x1 + 3 and y0 - 3 <= cy <= y1 + 3:
            parts.append((cx, text))
    return ' '.join(t for _, t in sorted(parts))


def size_chart_html(ctx, blob, ocr=None):
    """사이즈표 이미지 → HTML(제목·단위·표·소재·안내문). 확인 안 되면 빈 문자열."""
    try:
        gray = flat_gray(blob)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return ''
    grid = chart_grid(gray)
    if not grid:
        ctx.log('본문 내장 이미지가 칸선 있는 표가 아니어서 생략', 'INFO')
        return ''
    hlines, vlines = grid
    w, h = gray.size
    if (len(hlines) - 1) * (len(vlines) - 1) > MAX_OCR_TILES - 3 or any(
            b[1] - a[2] <= 6 for axis in (hlines, vlines) for a, b in zip(axis, axis[1:])):
        ctx.log('사이즈표 칸의 수나 폭을 확인하기 어려워 표를 생략합니다.', 'WARNING')
        return ''
    cells = [[(vlines[c][2], hlines[r][2], vlines[c + 1][1], hlines[r + 1][1]) for c in range(len(vlines) - 1)] for r in range(len(hlines) - 1)]
    top, right, bottom = hlines[0][1], vlines[-1][2], hlines[-1][2]
    side = text_lines(gray, (right + 8, top, w, bottom))
    below = text_lines(gray, (0, bottom + 3, w, h))
    if side:
        # 오른쪽 소재 글은 표 아래까지 이어질 수 있음(소재 4줄 이상). 소재 열은 표 아래까지 따로 읽고,
        # 표 아래 안내문은 소재 열 왼쪽까지만 읽는다(같은 높이의 안내문·소재가 한 줄로 섞이지 않게).
        column = min(box[0] for box in side)
        side = [box for box in text_lines(gray, (column - 4, top, w, h)) if box[0] <= column + 20]
        below = text_lines(gray, (0, bottom + 3, column - 12, h))
    regions = {'above': text_lines(gray, (0, 0, w, top - 2)), 'side': side, 'below': below}
    full, factor = full_chart_image(gray, hlines, vlines)
    tiles, index = [full], {('full',): 0}
    for r, row in enumerate(cells):
        for c, box in enumerate(row):
            index[('cell', r, c)] = len(tiles)
            tiles.append(tile(gray, box, inset=3))
    for name, boxes in regions.items():
        for i, box in enumerate(boxes):
            index[(name, i)] = len(tiles)
            tiles.append(tile(gray, box, scale=3.5))
    # 작은 '총장'은 원본 배율, 긴 항목은 확대 배율에서 잘 읽힌다. 같은 OCR 호출에 두 줄을 더한다.
    x, y = vlines[0][1], hlines[0][2] + 2
    header = gray.crop((x, y, vlines[-1][1], hlines[1][1] - 2))
    header_rows = []
    for scale in (min(2.5, 2440 / header.width), 1.0):
        scaled = header.resize((round(header.width * scale), round(header.height * scale)), Image.Resampling.LANCZOS)
        padded = Image.new('RGB', (scaled.width + 60, scaled.height + 60), 'white')
        padded.paste(scaled, (30, 30))
        header_rows.append((len(tiles), scale))
        tiles.append(padded)
    # 좁은 소재 표기(앞/뒤 등)는 여백을 포함한 작은 배율에서도 읽는다.
    for i, (l, t, r, b) in enumerate(regions['side']):
        index[('label', i)] = len(tiles)
        tiles.append(tile(gray, (max(0, l - 4), max(0, t - 4), min(w, r + 4), min(h, b + 4)), scale=1.2))
    try:
        with tempfile.TemporaryDirectory() as work:
            texts = (ocr or ocr_tiles)(ctx, tiles, work)
    except (OSError, subprocess.SubprocessError) as exc:
        ctx.log('사이즈표 문자 인식 실행 실패 · ' + str(exc), 'WARNING')
        return ''
    if not texts:
        return ''
    text_of = lambda v: str(v.get('text') or '') if isinstance(v, dict) else str(v or '')
    read = lambda key: re.sub(r'\s+', ' ', text_of(texts.get(index[key], ''))).strip()
    full_words = texts.get(0, {}).get('words', []) if isinstance(texts.get(0), dict) else []
    by_words = words_by_cell(full_words, cells, factor)
    headers = []
    for idx, scale in header_rows:
        boxes = [(x0 - x + 30 / scale, 0, x1 - x + 30 / scale, tiles[idx].height / scale)
                 for x0, _, x1, _ in cells[0]]
        result = texts.get(idx)
        if isinstance(result, dict):
            headers.append(words_by_cell(result.get('words', []), [boxes], scale))
    # 칸마다 후보 2개: ① 표 전체 OCR의 단어 위치 ② 칸 하나만 OCR. 숫자 칸은 숫자로 확인되는 쪽, 글자 칸은 비어 있지 않은 쪽.
    table, problems = [], []
    for r in range(len(cells)):
        row = []
        for c in range(len(cells[0])):
            options = [re.sub(r'\s+', ' ', by_words.get((r, c), '')).strip(), read(('cell', r, c))]
            if r == 0:
                readings = [row_text.get((0, c), '').strip(' |') for row_text in headers]
                options = [s for s in readings if re.search('[가-힣A-Za-z]{2}', s)] + options[::-1]
            if r and c:
                value = next((number_cell(o) for o in options if number_cell(o) is not None), None)
                if value is None:
                    problems.append(str(r + 1) + '행 ' + str(c + 1) + '열 "' + ' | '.join(o for o in options if o) + '"')
                row.append(value if value is not None else options[0] or options[1])
            else:
                value = next((o for o in options if o), '')
                if not value:
                    problems.append(('머리행 ' + str(c + 1) + '칸' if r == 0 else str(r + 1) + '행 사이즈') + ' 빈칸')
                row.append(value)
        table.append(row)
    if not problems:
        # 소수점을 놓쳐 35.5가 355로 읽히는 경우 등: 같은 열 값이 중앙값의 절반~두 배를 벗어나면 잘못 읽은 것으로 봄
        for c in range(1, len(table[0])):
            values = sorted(float(table[r][c]) for r in range(1, len(table)))
            middle = values[len(values) // 2]
            for r in range(1, len(table)):
                v = float(table[r][c])
                if middle and not (middle / 2 <= v <= middle * 2):
                    problems.append(str(r + 1) + '행 ' + str(c + 1) + '열 "' + table[r][c] + '"(같은 열 값과 차이 큼)')
    if problems:
        ctx.log('사이즈표 글자 확인 실패(틀린 표를 넣지 않기 위해 생략): ' + ', '.join(problems[:12])
                + ' / 표 전체 OCR 단어 ' + str(len(full_words)) + '개: ' + ' '.join(str(w.get('t')) for w in full_words[:40]), 'WARNING')
        return ''
    # 글 줄(제목·단위·오른쪽 소재·아래 안내문): 줄 하나 OCR이 비면 표 전체 OCR의 같은 위치 단어로
    line = lambda name, i: read((name, i)) or words_in_box(full_words, regions[name][i], factor)
    above = [line('above', i) for i in range(len(regions['above']))]
    title = next((t for t in above if re.search(r'SIZE|사이즈', t, re.I)), 'SIZE SPEC')
    unit = next((t for t in above if '단위' in t), '')
    side = []
    for i in range(len(regions['side'])):
        material = line('side', i)
        small = read(('label', i))
        prefix = re.match(r'^(앞|뒤|표면|이면|배색\d*)\s*:', small)
        if prefix and re.match(r'^.{1,5}:', material) and re.findall(r'\d+', small) == re.findall(r'\d+', material):
            material = prefix[1] + ':' + material.split(':', 1)[1]
        if material:
            side.append(material)
    notes = [t for t in (line('below', i) for i in range(len(regions['below']))) if t]
    if regions['side'] and len(side) < len(regions['side']):
        ctx.log('사이즈표 오른쪽 소재 ' + str(len(regions['side']) - len(side)) + '줄 글자 확인 실패(나머지는 넣음)', 'WARNING')
    if regions['below'] and len(notes) < len(regions['below']):
        ctx.log('사이즈표 아래 안내문 ' + str(len(regions['below']) - len(notes)) + '줄 글자 확인 실패(나머지는 넣음)', 'WARNING')
    if re.fullmatch(r'\(?\s*단위[\s:•.·]*CM\s*\)?\s*[I|]?', unit, re.I):
        unit = '(단위 : CM)'
    notes = [re.sub(r'측정 위[시지]에', '측정 위치에', t).replace('약간의 오자가', '약간의 오차가')
             .replace('단위는 CM이에 ', '단위는 CM이며, ') for t in notes]
    body = ''.join('<tr>' + ''.join(('<th>' if c == 0 else '<td>') + esc(v) + ('</th>' if c == 0 else '</td>') for c, v in enumerate(row)) + '</tr>' for row in table[1:])
    head = '<tr>' + ''.join('<th>' + esc(v) + '</th>' for v in table[0]) + '</tr>'
    markup = ('<h3>' + esc(title) + '</h3>' + ('<p>' + esc(unit) + '</p>' if unit else '')
              + '<table><thead>' + head + '</thead><tbody>' + body + '</tbody></table>'
              + ''.join('<p>' + esc(t) + '</p>' for t in side) + ''.join('<p>' + esc(t) + '</p>' for t in notes))
    ctx.log('사이즈표를 글자 표로 다시 만듦: ' + str(len(table) - 1) + '행 x ' + str(len(table[0])) + '열', 'INFO')
    return markup


def detail_with_tables(ctx, images, tables):
    if not images and not tables:
        raise CrawlError('상세페이지 수집 실패: 공식 상품 본문 이미지 없음')
    markup = '<div>' + ''.join('<p><img src="' + html.escape(u, quote=True) + '" alt="상품 상세"></p>' for u in images) + ''.join(tables) + '</div>'
    compact, overflow = excel_detail(markup)
    if overflow:
        raise CrawlError('상세 HTML Excel 셀 한도 초과')
    return compact


def product_pages(ctx, raw, direct):
    numbers = [direct] if direct else search(ctx, raw)
    if not numbers:
        raise CrawlError('파사디 공식몰 검색 결과 없음 · ' + raw)
    pages, failures, seen_colors = [], [], {}
    for number in numbers:
        try:
            page = product(ctx, number)
        except CrawlError as exc:
            failures.append(number + ' · ' + str(exc))
            ctx.log(failures[-1], 'WARNING')
            continue
        if not direct and page['code'] != raw:
            ctx.log('자체상품코드 불일치 제외 · ' + (page['code'] or '코드 미표기') + ' · ' + page['url'])
            continue
        if not page['options']:
            failures.append(number + ' · 공식 사이즈·색상 옵션 없음')
            ctx.log(failures[-1], 'WARNING')
            continue
        colors = list(dict.fromkeys(o['color'] for o in page['options']))
        if all(c in seen_colors for c in colors):
            ctx.log('같은 색상의 중복 상품 페이지 제외 · ' + page['url'], 'WARNING')
            continue
        for c in colors:
            seen_colors.setdefault(c, page['url'])
        page['colors'] = colors
        pages.append(page)
    if not pages:
        if failures:
            raise CrawlError('상품 페이지 확인 실패 · ' + ' / '.join(failures))
        raise CrawlError('검색 결과 중 자체상품코드가 일치하는 상품 없음 · ' + raw)
    ctx.log('일치 상품 페이지 ' + str(len(pages)) + '개 · ' + ', '.join(seen_colors))
    return pages


def shared_detail(ctx, pages, cache):
    images, tables, seen_charts = [], [], set()
    for page in pages:
        images.extend(u for u in page['body'] if u not in images)
        for blob in page.get('inline', []):
            digest = hashlib.sha256(blob).digest()
            if digest in seen_charts:
                continue
            seen_charts.add(digest)
            markup = size_chart_html(ctx, blob)
            if markup and markup not in tables:
                tables.append(markup)
    kept = detail_images(ctx, images, cache)
    if not kept:
        ctx.log('상세 본문 사진이 없어 검증된 갤러리 사진을 사용합니다.', 'WARNING')
        kept = screen_shots(ctx, dict.fromkeys(u for page in pages for u in gallery(page)), cache)
    return detail_with_tables(ctx, kept, tables)


def record_of(ctx, raw, page, shared):
    record = dict(product_code=raw, product_name=clean_name(page['name'], [BRAND, 'PASSARDI'], [raw, page['code']]),
                  product_url=page['url'], **{'원본 상품명': page['name']})
    if ctx.enabled('price'):
        record['price'] = price_of(page)[0]
        if record['price'] is None:
            ctx.log('공식 판매가 확인 불가 · 빈칸으로 저장합니다.', 'WARNING')
    if ctx.enabled('regular_price'):
        record['regular_price'] = regular_of(page)
        if record['regular_price'] is None:
            ctx.log('정가·할인 전 판매가 없음 · 정상가는 빈칸으로 저장합니다.', 'WARNING')
    if ctx.enabled('category'):
        record['category'] = ' > '.join(t.get_text(' ', strip=True) for t in page['doc'].select('.location_wrap .location_tit') if t.get_text(strip=True))
    if ctx.enabled('detail_page'):
        record['detail_page'] = shared
    return record


def _crawl(ctx):
    value = str(ctx.product_code or '').strip()
    direct = goods_number(value) if value.lower().startswith(('http://', 'https://')) else ''
    raw = direct or model_key(value)
    if not raw:
        raise CrawlError('품번이 비어 있습니다.')
    if re.fullmatch(r'1[0-9]{9}', raw):
        direct = raw
    ctx.log('파사디 공홈 코드 버전 · ' + REVISION)
    ctx.allow_automatic_results = True
    ctx.stage('파사디 공식몰 조회 · ' + raw)
    pages = product_pages(ctx, raw, direct)
    wants = ctx.enabled('main_image') or ctx.enabled('additional_images')
    cache, emitted = {}, set()
    for page in pages:
        page['body'] = body_images(ctx, page) if wants or ctx.enabled('detail_page') else []
    shared = shared_detail(ctx, pages, cache) if ctx.enabled('detail_page') else ''
    for page in pages:
        ctx.checkpoint()
        record = record_of(ctx, raw, page, shared)
        colors = []
        for name in page['colors']:
            if name in emitted:
                continue
            color = color_entry(name)
            if ctx.enabled('size'):
                color['size'] = joined(o['size'] for o in page['options'] if o['color'] == name)
            colors.append(color)
        if not colors:
            continue
        photos = screen_shots(ctx, dict.fromkeys(gallery(page) + page['body']), cache) if wants else []
        if wants and not photos:
            ctx.log('규격을 통과한 사진 없음 · ' + page['url'], 'WARNING')
        # 한 페이지에 여러 색상이 있는 경우에만 해당 사진을 수동 매핑에 보낸다.
        if photos and len(page['colors']) > 1:
            ctx.stage('수동 색상 매핑 후보 전송')
            if ctx.enabled('size'):
                sizes = {entry['size'] for entry in colors}
                record['size'] = next(iter(sizes)) if len(sizes) == 1 else ''
            for url in photos:
                ctx.emit_unmapped(dict(record), colors, url, shared_detail_html=shared)
        else:
            for entry in colors:
                row = dict(record, color=entry['label'], color_name=entry['color_name'], color_code=entry['color_code'])
                if ctx.enabled('size'):
                    row['size'] = entry['size']
                if wants:
                    main, extras = auto_slots(ctx, photos, cache, '색상별 공식 상품 페이지 · ' + entry['label']) if photos else ('', [])
                    apply_images(ctx, row, main, extras)
                ctx.emit_result(row)
        emitted.update(entry['color_name'] for entry in colors)


def crawl(ctx):
    try:
        _crawl(ctx)
    except CrawlError as exc:
        ctx.fail_item(str(exc))
        raise
