PORTAL_API_VERSION = 1
"""푸마 공식 온라인몰(kr.puma.com, Salesforce Commerce Cloud) — 품번(스타일 6자리)·색상코드(2자리) 자동 수집.

2026-12-21 실사이트 확인(브라우저):
- 품번 표기 408735-04 = 스타일 408735 + 색상 04. 상품 URL /kr/ko/pd/<아무 슬러그>/408735.html?dwvar_408735_color=04 (정식 슬러그로 이동).
- 색상·사이즈·가격·분류·소재·사이즈표: Product-Variation JSON
  /on/demandware.store/Sites-KR-Site/ko_KR/Product-Variation?pid=408735&dwvar_408735_color=04&quantity=1
  · variationAttributes[color|size].values[] (id·displayValue·selectable=false면 재고없음)
  · price.sales.value(판매가)·price.list.value(할인 시 정상가, 할인 없으면 null)
  · analyticsData.subSection1~3(분류), material[](소재), sizeSpecTable[]('크기|길이|…' cm), manufacturerInfo
  · 색상 없이 pid만 주면 HTTP 500 → 스타일만 입력하면 상품 페이지에서 색상코드를 먼저 찾음.
- 색상별 사진: 상품 페이지 ld+json Product.image[] (…/global/408735/04/sv01/fnd/KOR/fmt/png/…).
  images.puma.com(Cloudinary) 변환을 f_jpg/b_rgb:fafafa/w_1500(쉼표 없음)으로 바꿔 JPEG 1500x1500으로 받음.
- 공식 상품정보고시는 소재 정보만 제공(제조국·제조자 등 없음) → 고시 표에는 실제 있는 '제품 소재'만.
"""

import hashlib
import html
import io
import json
import re
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from PIL import Image

from crawler_rules import check_public_image
from detail_store import excel_detail

# ───────────────────────── 사이트 설정 ─────────────────────────
BRAND = '푸마'
REVISION = '2026-12-23-puma-parallel-images-1'
SITE = 'https://kr.puma.com'
SITE_HOSTS = ('kr.puma.com',)
IMAGE_HOST = 'images.puma.com'
VARIATION = SITE + '/on/demandware.store/Sites-KR-Site/ko_KR/Product-Variation'
IMAGE_TRANSFORM = 'f_jpg/b_rgb:fafafa/w_1500'  # 쉼표 없는 변환: 추가이미지 칸은 쉼표로 구분되므로 URL에 쉼표 금지
LEADING_BRAND = re.compile(r'^\s*(?:PUMA|푸마)\s+(?![xX×]\s)', re.I)  # '푸마 X 질샌더'(협업명)는 그대로
INPUT_HINT = '푸마 품번(스타일 6자리 예: 408735 → 전 색상, 색상 지정 예: 408735-04 / 408735_04 / 40873504) 또는 푸마 상품 URL을 입력하세요.'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
REQUEST_GAP = .5
IMAGE_WORKERS = 4
RETRY_HTTP = (5, 20)
RETRY_CONN = (5, 60)
POLICY = dict(min_side=500, max_bytes=15_000_000, max_aspect=1.8, formats=('JPEG', 'PNG', 'WEBP'))


class CrawlError(Exception):
    """현재 입력 행의 수집 오류."""


class NotFound(CrawlError):
    """공식몰에 없는 품번·색상."""


class Blocked(CrawlError):
    """사이트가 연결을 계속 끊음."""


# ───────────────────────── 통신 ─────────────────────────
def pause(ctx, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ctx.checkpoint()
        time.sleep(min(.5, max(0, end - time.monotonic())))


def fetch(ctx, url, accept='text/html,application/xhtml+xml,*/*;q=0.8', limit=8_000_000):
    """GET → (본문, 최종 URL). 404·410은 NotFound, 403·429·5xx는 5초·20초 후, 연결끊김은 5초·60초 후 재시도."""
    http_waits, conn_waits = list(RETRY_HTTP), list(RETRY_CONN)
    while True:
        ctx.checkpoint()
        request = Request(url, headers={'User-Agent': UA, 'Accept': accept, 'Accept-Language': 'ko-KR,ko;q=0.9',
                                        'Referer': SITE + '/kr/ko/home', 'X-Requested-With': 'XMLHttpRequest' if 'json' in accept else ''})
        try:
            with urlopen(request, timeout=40) as response:
                final = response.geturl()
                raw = response.read(limit + 1)
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (404, 410):
                raise NotFound(f'HTTP {code}: {url}') from exc
            if code not in (403, 429, 500, 502, 503, 504) or not http_waits:
                raise CrawlError(f'HTTP {code}: {url}') from exc
            wait = http_waits.pop(0)
            ctx.log(f'HTTP {code} → {wait}초 후 다시 시도: {url}', 'WARNING')
        except (URLError, TimeoutError, OSError) as exc:
            if not conn_waits:
                raise Blocked('푸마 공식몰이 연결을 계속 끊음(' + type(exc).__name__ + '): ' + url) from exc
            wait = conn_waits.pop(0)
            ctx.log(f'{type(exc).__name__} → {wait}초 후 다시 시도: {url}', 'WARNING')
        else:
            if len(raw) > limit:
                raise CrawlError('응답 용량 초과: ' + url)
            if urlsplit(final).hostname not in SITE_HOSTS:
                raise CrawlError('푸마 공식몰 밖으로 이동: ' + final)
            return raw.decode('utf-8', errors='replace'), final
        pause(ctx, wait)


def variation(ctx, style, color):
    """Product-Variation JSON의 product. 없는 색상이면 NotFound."""
    url = f'{VARIATION}?pid={style}&dwvar_{style}_color={color}&quantity=1'
    try:
        text, _ = fetch(ctx, url, accept='application/json, text/javascript, */*; q=0.01')
    except CrawlError as exc:
        if re.search(r'HTTP 500', str(exc)):
            raise NotFound(f'푸마 공식몰에 {style}-{color} 상품이 없습니다(판매 종료·비공개 가능).') from exc
        raise
    pause(ctx, REQUEST_GAP)
    try:
        product = json.loads(text).get('product') or {}
    except ValueError as exc:
        raise CrawlError('상품 정보(JSON) 해석 실패: ' + url) from exc
    if str(product.get('masterID') or '') != style or str(product.get('selectedColor') or '') != color:
        raise NotFound(f'푸마 공식몰에 {style}-{color} 상품이 없습니다(응답 상품 {product.get("masterID")}-{product.get("selectedColor")}).')
    return product


def product_page(ctx, style, color=None):
    url = f'{SITE}/kr/ko/pd/x/{style}.html' + (f'?dwvar_{style}_color={color}' if color else '')
    text, final = fetch(ctx, url)
    pause(ctx, REQUEST_GAP)
    if not re.search(r'/' + style + r'\.html', urlsplit(final).path):
        raise NotFound(f'푸마 공식몰에 품번 {style} 상품이 없습니다(이동: {final}).')
    return text


def color_codes_in_page(text, style):
    found = []
    for code in re.findall(r'dwvar_' + style + r'_color(?:=|&#x3D;|%3D)(\d{2})', text):
        if code not in found:
            found.append(code)
    return found


# ───────────────────────── 해석 ─────────────────────────
def attribute(product, name):
    return next((a for a in product.get('variationAttributes') or [] if a.get('id') == name), {}) or {}


def plain_name(value):
    """'에이셉 라키 X 푸마 스웨이드 <br>A$AP ROCKY X PUMA Suede' → 줄바꿈 태그 제거, 맨 앞 브랜드명만 제거."""
    text = BeautifulSoup(re.sub(r'<br\s*/?>', ' ', str(value or ''), flags=re.I), 'html.parser').get_text(' ')
    text = re.sub(r'\s+', ' ', html.unescape(text)).strip()
    return LEADING_BRAND.sub('', text).strip() or text


def image_url(raw, style, color):
    """ld+json 사진 → JPEG 1500px. 다른 색상·다른 호스트 사진은 버림."""
    parts = urlsplit(str(raw or '').strip())
    path = unquote(parts.path)
    match = re.search(r'/global/(' + style + r'/' + color + r'(?:/[A-Za-z0-9]+)?)/fnd/([A-Z]{3})/fmt/(?:png|jpg|jpeg)', path)
    if parts.scheme != 'https' or parts.hostname != IMAGE_HOST or not match:
        return ''
    return f'https://{IMAGE_HOST}/image/upload/{IMAGE_TRANSFORM}/global/{match[1]}/fnd/{match[2]}/fmt/png'


def gallery(text, style, color):
    doc = BeautifulSoup(text, 'html.parser')
    urls = []
    for script in doc.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict) or item.get('@type') != 'Product':
                continue
            for raw in item.get('image') or []:
                url = image_url(raw, style, color)
                if url and url not in urls:
                    urls.append(url)
    return urls


def size_table(rows):
    """sizeSpecTable ['크기|길이|너비', '25|25|10', …] → 표 HTML (전부 빈 열은 생략)."""
    table = [str(r).split('|') for r in rows or [] if str(r).strip()]
    if len(table) < 2:
        return ''
    width = max(len(r) for r in table)
    table = [r + [''] * (width - len(r)) for r in table]
    keep = [i for i in range(width) if i == 0 or any(r[i].strip() for r in table[1:])]
    if len(keep) < 2:
        return ''
    cell = lambda tag, v: '<' + tag + ' style="border:1px solid #ccc;padding:6px">' + html.escape(v.strip()) + '</' + tag + '>'
    body = ''.join('<tr>' + ''.join(cell('th' if n == 0 else 'td', r[i]) for i in keep) + '</tr>' for n, r in enumerate(table))
    return '<h3>사이즈표(cm)</h3><table style="border-collapse:collapse;width:100%;text-align:center"><tbody>' + body + '</tbody></table>'


def notice_table(product):
    """공식 고시 자료(소재·제조사 정보)만 2열 표로. 없는 항목은 만들지 않음."""
    rows = OrderedDict()
    material = [str(m).strip() for m in product.get('material') or [] if str(m).strip()]
    if material:
        rows['제품 소재'] = material
    info = product.get('manufacturerInfo') or {}
    if isinstance(info, dict):
        for key, value in info.items():
            text = BeautifulSoup(str(value or ''), 'html.parser').get_text(' ', strip=True)
            if text:
                rows[str(key)] = [text]
    if not rows:
        return ''
    body = ''.join('<tr><th style="border:1px solid #ccc;padding:6px;width:28%;text-align:left">' + html.escape(k) + '</th>'
                   '<td style="border:1px solid #ccc;padding:6px">' + '<br>'.join(html.escape(v) for v in values) + '</td></tr>'
                   for k, values in rows.items())
    return '<h3>상품정보고시</h3><table style="border-collapse:collapse;width:100%"><tbody>' + body + '</tbody></table>'


def product_link(product, color):
    selected = attribute(product, 'color')
    for value in selected.get('values') or []:
        if str(value.get('id')) == color and value.get('urlProductShowNoSize'):
            url = str(value['urlProductShowNoSize'])
            return url if url.startswith('http') else SITE + url
    style = product.get('masterID')
    return f'{SITE}/kr/ko/pd/x/{style}.html?dwvar_{style}_color={color}'


def money(value):
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


# ───────────────────────── 사진 ─────────────────────────
def candidate(ctx, url, cache):
    """공개 GET + Pillow 해독 + 형식·크기·비율. → (통과 여부, 내용 해시)."""
    if url in cache:
        return cache[url]
    check = check_public_image(url, timeout=15, max_bytes=POLICY['max_bytes'], retries=1, checkpoint=ctx.checkpoint)
    result = (False, '')
    if check['status'] != 'accessible':
        ctx.log(f"후보 제외({check['status']}): {url}: " + '; '.join(check['reasons']), 'WARNING')
    else:
        data, reasons = check['data'], []
        try:
            with Image.open(io.BytesIO(data)) as im:
                fmt, frames = im.format, getattr(im, 'n_frames', 1)
                w, h = im.size
                if fmt not in POLICY['formats']:
                    reasons.append('형식 ' + str(fmt))
                if frames > 1:
                    reasons.append('애니메이션')
                if min(w, h) < POLICY['min_side']:
                    reasons.append(f'{w}x{h} 500px 미만')
                elif max(w, h) / min(w, h) > POLICY['max_aspect']:
                    reasons.append(f'{w}x{h} 비율 1.8 초과')
        except (OSError, ValueError) as exc:
            reasons = ['이미지 해독 실패 ' + type(exc).__name__]
        if reasons:
            ctx.log('후보 제외: ' + ', '.join(reasons) + ': ' + url, 'WARNING')
        else:
            result = (True, hashlib.sha256(data).hexdigest())
    cache[url] = result
    return result


def passing_photos(ctx, urls, cache):
    todo = [u for u in dict.fromkeys(urls) if u not in cache]
    if len(todo) > 1:  # 4장씩 동시에 검사해 캐시에 넣고, 아래에서 원래 순서대로 고른다
        with ThreadPoolExecutor(max_workers=IMAGE_WORKERS) as pool:
            list(pool.map(lambda u: candidate(ctx, u, cache), todo))
    photos, hashes = [], set()
    for url in urls:
        ctx.checkpoint()
        passed, digest = candidate(ctx, url, cache)
        if passed and digest not in hashes:
            hashes.add(digest)
            photos.append(url)
    return photos


def detail_html(photos, product):
    parts = ['<img src="' + html.escape(url, quote=True) + '" alt="상품 사진" style="max-width:100%;height:auto;">' for url in photos]
    for block in (notice_table(product), size_table(product.get('sizeSpecTable'))):
        if block:
            parts.append(block)
    if not parts:
        raise CrawlError('상세에 넣을 사진·고시·사이즈표가 모두 없음')
    compact, overflow = excel_detail(''.join(parts))
    if overflow:
        raise CrawlError('상세 HTML Excel 셀 한도(32,767자) 초과. 원본을 임의 절단하지 않습니다.')
    return compact


# ───────────────────────── 입력 해석 ─────────────────────────
def plan(raw):
    """입력 → (스타일 6자리, 색상 2자리 또는 None) / (None, 오류문구)."""
    text = str(raw or '').strip()
    if '/' in text:
        parts = urlsplit(text if '://' in text else 'https://' + text)
        match = re.search(r'/(\d{6})\.html$', parts.path)
        if parts.hostname not in SITE_HOSTS or not match:
            return None, '푸마 상품 URL(…/408735.html?dwvar_408735_color=04)이 아닙니다: ' + INPUT_HINT
        style = match[1]
        color = (parse_qs(parts.query).get(f'dwvar_{style}_color') or [''])[0]
        return style, color if re.fullmatch(r'\d{2}', color) else None
    match = re.fullmatch(r'(\d{6})(?:[\s_-]?(\d{2}))?', text)
    if not match:
        return None, '품번 형식 오류: ' + INPUT_HINT
    return match[1], match[2]


# ───────────────────────── 실행 ─────────────────────────
def crawl(ctx):
    ctx.log(BRAND + ' 공식몰 크롤러 ' + REVISION, 'INFO')
    ctx.allow_automatic_results = True  # 공식 색상코드별 사진(/global/스타일/색상/) → 자동 완료
    raw = str(ctx.product_code or '')
    style, color = plan(raw)
    if style is None:
        ctx.fail_item(color)
        raise CrawlError(color + ' / ' + raw.strip())
    if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):
        message = '이미지 항목(대표/추가)을 하나 이상 선택해야 색상과 사진을 연결할 수 있습니다.'
        ctx.fail_item(message)
        raise CrawlError(message)
    pages = {}
    try:
        if color:
            first = variation(ctx, style, color)
            codes = [color]
        else:
            ctx.stage('푸마 공식몰 품번 ' + style + ' 색상 확인')
            page = product_page(ctx, style)
            found = color_codes_in_page(page, style)
            if not found:
                raise NotFound(f'푸마 공식몰 품번 {style} 페이지에서 색상코드를 찾지 못했습니다.')
            first = variation(ctx, style, found[0])
            codes = [str(v.get('id')) for v in attribute(first, 'color').get('values') or [] if re.fullmatch(r'\d{2}', str(v.get('id')))] or found
            ctx.log(f'{style}: 색상 {len(codes)}개 ' + ', '.join(f'{style}-{c}' for c in codes), 'INFO')
    except CrawlError as exc:
        ctx.fail_item(str(exc))
        raise
    products = {str(first.get('selectedColor')): first}
    image_cache, errors, done = {}, [], 0
    for code in codes[:30]:
        ctx.checkpoint()
        ctx.stage(f'상품 {style}-{code} 수집')
        try:
            product = products.get(code) or variation(ctx, style, code)
            page = pages.get(code) or product_page(ctx, style, code)
        except Blocked as exc:
            ctx.fail_item(str(exc))
            raise
        except CrawlError as exc:
            errors.append(f'{style}-{code}: {exc}')
            ctx.fail_item(errors[-1])
            continue
        color_name = str(product.get('selectedColorDisplayValue') or '').strip() or next(
            (str(v.get('displayValue') or '') for v in attribute(product, 'color').get('values') or [] if str(v.get('id')) == code), '')
        photos = passing_photos(ctx, gallery(page, style, code), image_cache)
        if not photos:
            errors.append(f'{style}-{code}: 유효한 상품 사진 없음(공식 색상 사진 없음 또는 500px·비율 검사 탈락)')
            ctx.fail_item(errors[-1])
            continue
        record = {'product_code': style, 'product_name': plain_name(product.get('productName')),
                  'product_url': product_link(product, code), 'color': color_name or code,
                  'color_name': color_name, 'color_code': code, '공식 품번': f'{style}-{code}'}
        if ctx.enabled('main_image'):
            record['main_image'] = photos[0]
        if ctx.enabled('additional_images'):
            extras = (photos[1:] if ctx.enabled('main_image') else photos) or photos[:1]
            if len(photos) == 1:
                ctx.log(f'{style}-{code}: 유효 사진이 1장뿐이라 추가이미지에도 같은 사진을 씁니다.', 'WARNING')
            passed = list(extras)
            while len(extras) < 5:  # 추가이미지 5칸: 모자라면 통과한 사진을 차례로 반복
                extras.append(passed[len(extras) % len(passed)])
            record['additional_images'] = ','.join(extras)
        if ctx.enabled('size'):
            sizes = attribute(product, 'size').get('values') or []
            record['size'] = ','.join(str(v.get('displayValue') or '').strip() for v in sizes if str(v.get('displayValue') or '').strip())
            record['사이즈 재고'] = ','.join(f"{str(v.get('displayValue')).strip()}:{'있음' if v.get('selectable') else '재고없음'}" for v in sizes if v.get('displayValue'))
            if not sizes:
                ctx.log(f'{style}-{code}: 사이즈 옵션 없음(단일 사이즈 상품일 수 있음)', 'WARNING')
        price = product.get('price') or {}
        if ctx.enabled('price'):
            record['price'] = money((price.get('sales') or {}).get('value'))
        if ctx.enabled('regular_price'):
            record['regular_price'] = money((price.get('list') or {}).get('value'))  # 할인 상품만 공식 정상가 표시. 없으면 빈칸
        if ctx.enabled('category'):
            analytics = product.get('analyticsData') or {}
            parts = [str(analytics.get(k) or '').strip() for k in ('subSection1', 'subSection2', 'subSection3')]
            record['category'] = ' > '.join(OrderedDict.fromkeys(p for p in parts if p and p.lower() not in ('undefined', 'null', 'none'))) or None
        if ctx.enabled('detail_page'):
            try:
                record['detail_page'] = detail_html(photos, product)
            except CrawlError as exc:
                errors.append(f'{style}-{code}: {exc}')
                ctx.fail_item(errors[-1])
                continue
            if not product.get('sizeSpecTable'):
                ctx.log(f'{style}-{code}: 공식 사이즈표 없음 → 상세에서 생략', 'WARNING')
        ctx.emit_result(record)
        done += 1
        ctx.log(f'{style}-{code} {color_name}: 자동 완료, 사진 {len(photos)}장', 'SUCCESS')
    if errors:
        raise CrawlError(('일부 색상 실패. 성공분 보존, 입력 행 미완료: ' if done else '') + ' / '.join(errors))
