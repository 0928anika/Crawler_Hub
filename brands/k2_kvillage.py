PORTAL_API_VERSION = 1
"""K2 공식몰 케이빌리지(k-village.co.kr, 케이투코리아 자사몰) — 색상별 상품을 품번으로 모아 자동 수집.

2026-12-21 실사이트 확인(브라우저):
- 상품코드 = 10자리 '스타일 8자리 + 색상코드 2자리'(KWW26576Z5 = KWW26576 + Z5). 색상마다 별도 상품(/goods/KWW26576Z5).
  · 신발은 색상마다 스타일 번호가 다를 수 있음(플라이하이크 블라스트 2: FUF23G21Z1·FUF23G22W3·FUF23G23W6·FUF23G24C5).
    사이트는 이 색상들을 한 상품의 색상 옵션(colrList)으로 묶어 보여 주므로 그대로 따름.
- 검색: POST /search/result (JSON, X-CSRF-TOKEN = 페이지 <meta name="_csrf">, 세션 쿠키 필요).
  응답 searchResult[].goodsCd·colrList[].colrCd(같은 상품의 다른 색상).
- 상품 페이지: og:title '상품명 (색상)', <input id="sell-price">(상품할인 후·쿠폰 전) / id="tag-price"(정상가),
  groobee.action('VG', {... amt, prc, cateLNm/cateMNm/cateSNm, brandNm ...}), 혜택 팝업 benefit-total(쿠폰 적용가).
  갤러리 #swiper-goods img.target[data-src](원본 1500x2000), 상세 .detail-con.left-con .product-info .pd-photo img(…/k2dims/optimize → 원본),
  실측 사이즈표 #actl-size, MD COMMENT .product-sig.
- API: /goods/api/order/size/{코드}(sizeNm·usflnInvntQnty 온라인·o2oInvntQnty 매장), /goods/api/gvnt/{코드}(상품정보제공고시·세탁 안내).
- 판매가 = 상품할인 반영가(쿠폰 제외). 쿠폰가는 '쿠폰 적용가' 칸에 따로.
"""

import hashlib
import html
import io
import json
import re
import time
from collections import OrderedDict
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image

from crawler_rules import check_public_image, clean_product_name
from detail_store import excel_detail

# ───────────────────────── 사이트 설정 ─────────────────────────
BRAND = 'K2'
REVISION = '2026-12-21-k2-kvillage-2'
SITE = 'https://www.k-village.co.kr'
SITE_HOSTS = ('www.k-village.co.kr', 'k-village.co.kr', 'm.k-village.co.kr')
IMAGE_HOSTS = ('contents.k-village.co.kr',)
BRAND_ALIASES = ['K2', '케이투', '[K2]']
GOODS = re.compile(r'[A-Z][A-Z0-9]{9}')   # KWW26576Z5 (스타일 8 + 색상 2)
STYLE = re.compile(r'[A-Z][A-Z0-9]{7}')   # KWW26576
INPUT_HINT = 'K2 품번(스타일 8자리 예: KWW26576 → 전 색상, 상품코드 10자리 예: KWW26576Z5 → 그 색상만) 또는 케이빌리지 상품 URL을 입력하세요.'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
REQUEST_GAP = .5
RETRY_HTTP = (5, 20)
RETRY_CONN = (5, 60)
POLICY = dict(min_side=500, max_bytes=15_000_000, max_aspect=1.8, formats=('JPEG', 'PNG', 'WEBP'))


class CrawlError(Exception):
    """현재 입력 행의 수집 오류."""


class Blocked(CrawlError):
    """사이트가 연결을 계속 끊음."""


# ───────────────────────── 통신 ─────────────────────────
_OPENER = None
_CSRF = ''


def opener():
    global _OPENER
    if _OPENER is None:
        _OPENER = build_opener(HTTPCookieProcessor(CookieJar()))
    return _OPENER


def pause(ctx, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ctx.checkpoint()
        time.sleep(min(.5, max(0, end - time.monotonic())))


def fetch(ctx, url, data=None, headers=None, limit=8_000_000):
    """GET(또는 data가 있으면 POST). 403·429·5xx는 5초·20초 후, 연결끊김은 5초·60초 후 재시도. → (본문, 최종 URL)."""
    http_waits, conn_waits = list(RETRY_HTTP), list(RETRY_CONN)
    while True:
        ctx.checkpoint()
        request = Request(url, data=data, headers=dict({
            'User-Agent': UA, 'Accept': 'text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8',
            'Accept-Language': 'ko-KR,ko;q=0.9,en;q=0.8', 'Referer': SITE + '/'}, **(headers or {})))
        try:
            with opener().open(request, timeout=40) as response:
                final = response.geturl()
                raw = response.read(limit + 1)
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code not in (403, 429, 500, 502, 503, 504) or not http_waits:
                raise CrawlError(f'HTTP {code}: {url}') from exc
            wait = http_waits.pop(0)
            ctx.log(f'HTTP {code} → {wait}초 후 다시 시도: {url}', 'WARNING')
        except (URLError, TimeoutError, OSError) as exc:
            if not conn_waits:
                raise Blocked(BRAND + ' 공식몰(케이빌리지)이 연결을 계속 끊음(' + type(exc).__name__ + '): ' + url) from exc
            wait = conn_waits.pop(0)
            ctx.log(f'{type(exc).__name__} → {wait}초 후 다시 시도: {url}', 'WARNING')
        else:
            if len(raw) > limit:
                raise CrawlError('응답 용량 초과: ' + url)
            if urlsplit(final).hostname not in SITE_HOSTS:
                raise CrawlError('케이빌리지 밖으로 이동: ' + final)
            return raw.decode('utf-8', errors='replace'), final
        pause(ctx, wait)


def fetch_json(ctx, url, body=None, headers=None):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    extra = {'Accept': 'application/json, text/javascript, */*; q=0.01', 'X-Requested-With': 'XMLHttpRequest'}
    if body is not None:
        extra['Content-Type'] = 'application/json; charset=utf-8'
    text, _ = fetch(ctx, url, data=data, headers=dict(extra, **(headers or {})))
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise CrawlError('JSON 응답 해석 실패: ' + url) from exc
    if not isinstance(value, dict) or str(value.get('code')) != '000':
        raise CrawlError('API 실패(' + str(value.get('code') if isinstance(value, dict) else '') + '): ' + url)
    return value.get('response')


# ───────────────────────── 검색 ─────────────────────────
def csrf_token(ctx, fresh=False):
    """검색 API용 CSRF 토큰(메인 페이지 <meta name="_csrf">)과 세션 쿠키."""
    global _CSRF
    if _CSRF and not fresh:
        return _CSRF
    text, _ = fetch(ctx, SITE + '/')
    pause(ctx, REQUEST_GAP)
    meta = BeautifulSoup(text, 'html.parser').select_one('meta[name="_csrf"]')
    _CSRF = (meta.get('content') or '').strip() if meta else ''
    if not _CSRF:
        raise CrawlError('케이빌리지 검색 토큰(_csrf)을 찾지 못했습니다.')
    return _CSRF


def search(ctx, keyword):
    """공식 검색 → searchResult 목록(최대 40개)."""
    body = dict(searchType='search', searchTerm=quote(keyword), displaySize=40, pageNumber=1, searchLine='N')
    for attempt in (0, 1):
        token = csrf_token(ctx, fresh=bool(attempt))
        try:
            response = fetch_json(ctx, SITE + '/search/result', body=body, headers={'X-CSRF-TOKEN': token})
        except CrawlError as exc:
            if attempt or not re.search(r'HTTP (403|405)', str(exc)):
                raise
            ctx.log('검색 토큰 만료로 보여 새로 받습니다: ' + str(exc), 'WARNING')
            continue
        pause(ctx, REQUEST_GAP)
        return list((response or {}).get('searchResult') or [])
    return []


def codes_for_style(results, style):
    """스타일이 같은 검색 결과 + 그 상품의 색상 옵션(colrList) 코드. 사이트 노출 순서 유지."""
    codes = []
    for item in results:
        code = str(item.get('goodsCd') or '').upper()
        if not (GOODS.fullmatch(code) and code[:8] == style):
            continue
        for color in (item.get('colrList') or []) + [dict(colrCd=code)]:
            value = str(color.get('colrCd') or '').upper()
            if GOODS.fullmatch(value) and value not in codes:
                codes.append(value)
    return codes


# ───────────────────────── 상품 ─────────────────────────
def original(url):
    """…/KWW26576Z5_DF_03.JPG/k2dims/resize/520/… → …/KWW26576Z5_DF_03.JPG (원본)."""
    if not url:
        return ''
    url = html.unescape(url.strip())
    if url.startswith('//'):
        url = 'https:' + url
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or parts.hostname not in IMAGE_HOSTS or '..' in unquote(parts.path).split('/'):
        return ''
    path = re.sub(r'(\.(?:jpe?g|png|webp))/k2dims/.*$', r'\1', parts.path, flags=re.I)
    if not re.search(r'\.(jpe?g|png|webp)$', path, re.I):
        return ''
    return urlunsplit(('https', parts.netloc, path, '', ''))


def groobee(text):
    """groobee.action('VG', {goods:[{ name:'…', code:'…', amt:…, prc:…, cateLNm:'…' … }]}) → dict."""
    start = text.find("groobee.action('VG'")
    if start < 0:
        return {}
    block = text[start:text.find('});', start) + 3]
    block = re.sub(r'(?m)(^|[\s,{])//[^\n]*', r'\1', block)  # 주석(// 판매중: "20" …) 제거, 'https://'는 유지
    found = {}
    for key, value in re.findall(r"(\w+)\s*:\s*('(?:[^'\\]|\\.)*'|-?\d+(?:\.\d+)?)", block):
        if key not in found:
            found[key] = value[1:-1].replace("\\'", "'") if value.startswith("'") else value
    return found


def money(value):
    digits = re.sub(r'[^\d]', '', str(value or ''))
    return int(digits) if digits and int(digits) > 0 else None


def hidden(doc, name):
    node = doc.select_one('input#' + name)
    return (node.get('value') or '').strip() if node else ''


def split_title(title, code):
    """'플라이하이크 블라스트 2 (W6) (Cream)' → ('플라이하이크 블라스트 2', 'Cream')."""
    name, color = title.strip(), ''
    match = re.search(r'\s*\(([^()]*)\)\s*$', name)
    if match:
        name, color = name[:match.start()].strip(), match[1].strip()
    name = re.sub(r'\s*\(\s*' + re.escape(code[-2:]) + r'\s*\)\s*$', '', name).strip()
    return name, color


def size_table(doc):
    """#actl-size(thead 머리 + 행마다 tbody) → 깨끗한 표 HTML."""
    table = doc.select_one('#actl-size')
    if not table:
        return ''
    head = []
    for tr in table.select('thead tr'):
        cells = [c.get_text(' ', strip=True) for c in tr.find_all(['th', 'td'])]
        if any(cells):
            head = cells
            break
    rows = []
    for tr in table.select('tbody tr'):
        cells = [c.get_text(' ', strip=True) for c in tr.find_all(['th', 'td'])]
        if any(cells):
            rows.append(cells)
    if not head or not rows:
        return ''
    cell = lambda tag, v: '<' + tag + ' style="border:1px solid #ccc;padding:6px">' + html.escape(v) + '</' + tag + '>'
    out = '<tr>' + ''.join(cell('th', h) for h in head) + '</tr>' + ''.join('<tr>' + ''.join(cell('td', v) for v in r) + '</tr>' for r in rows)
    return ('<h3>실측 사이즈(cm)</h3><table style="border-collapse:collapse;width:100%;text-align:center"><tbody>' + out + '</tbody></table>')


def md_comment(doc):
    node = doc.select_one('.product-sig')
    text = node.get_text('\n', strip=False) if node else ''
    lines = [re.sub(r'[ \t\u00a0]+', ' ', line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return ''
    return '<h3>MD COMMENT</h3><p>' + '<br>'.join(html.escape(line) for line in lines) + '</p>'


def notice_rows(gvnt, title):
    rows = OrderedDict([('모델명', title)]) if title else OrderedDict()
    items = sorted((gvnt or {}).get('governments') or [], key=lambda g: (int(g.get('gvntItmNo') or 99)))
    for item in items:
        key = str(item.get('commCdNm') or '').strip()
        value = str(item.get('goodsGvntValue') or '').strip()
        if key == '사이즈':
            value = re.sub(r'\[\d{1,3}\]', '', value)  # 95[04],100[05] → 95,100 (내부 사이즈코드 제거)
        if key and value and key not in rows:
            rows[key] = value
    return rows


def notice_table(rows):
    if not rows:
        return ''
    body = ''.join('<tr><th style="border:1px solid #ccc;padding:6px;width:28%;text-align:left">' + html.escape(k) + '</th>'
                   '<td style="border:1px solid #ccc;padding:6px">' + '<br>'.join(html.escape(x.strip()) for x in v.splitlines() if x.strip()) + '</td></tr>'
                   for k, v in rows.items())
    return '<h3>상품정보제공고시</h3><table style="border-collapse:collapse;width:100%"><tbody>' + body + '</tbody></table>'


def sizes_of(entries):
    """size API → (사이즈 목록, {사이즈: 재고(온라인+매장)})."""
    sizes, stock = [], OrderedDict()
    for entry in entries or []:
        name = str(entry.get('sizeNm') or '').strip()
        if not name or name in sizes:
            continue
        sizes.append(name)
        total = 0
        for key in ('usflnInvntQnty', 'o2oInvntQnty'):
            try:
                total += max(0, int(entry.get(key) or 0))
            except (TypeError, ValueError):
                pass
        stock[name] = total
    return sizes, stock


def parse_product(ctx, code):
    url = SITE + '/goods/' + code
    text, final = fetch(ctx, url)
    pause(ctx, REQUEST_GAP)
    doc = BeautifulSoup(text, 'html.parser')
    page_code = hidden(doc, 'goods-cd').upper()
    og = doc.select_one('meta[property="og:title"]')
    title = (og.get('content') or '').strip() if og else ''
    if not title:
        heading = doc.select_one('.product-price .info h2')
        title = heading.get_text(' ', strip=True) if heading else ''
    if page_code != code or not title:
        raise CrawlError('케이빌리지에 상품이 없습니다(판매 종료·비공개 가능): ' + code)
    info = groobee(text)
    name, color = split_title(title, code)
    gvnt = fetch_json(ctx, SITE + '/goods/api/gvnt/' + code)
    pause(ctx, REQUEST_GAP)
    rows = notice_rows(gvnt, title)
    color = color or rows.get('색상', '').strip()  # 화면 표시(상품명 괄호) 우선, 없으면 고시 색상
    if not color:
        raise CrawlError('색상명을 찾지 못했습니다: ' + code)
    sizes, stock = sizes_of(fetch_json(ctx, SITE + '/goods/api/order/size/' + code))
    pause(ctx, REQUEST_GAP)
    gallery = []
    for img in doc.select('#swiper-goods .swiper-slide img.target'):
        src = original(img.get('data-src') or img.get('src'))
        if src and src not in gallery:
            gallery.append(src)
    og_image = doc.select_one('meta[property="og:image"]')
    first = original(og_image.get('content')) if og_image else ''
    if first and first not in gallery:
        gallery.insert(0, first)
    details = []
    for img in doc.select('.detail-con.left-con .product-info .pd-photo img'):
        src = original(img.get('src') or img.get('data-src'))
        if src and src not in details:
            details.append(src)
    benefit = doc.select_one('.benefit-total .price')
    category = ' > '.join(OrderedDict.fromkeys(v for v in (info.get('cateLNm'), info.get('cateMNm'), info.get('cateSNm'), info.get('cateDNm')) if v))
    brand = hidden(doc, 'brand-nm') or info.get('brandNm', '')
    if info.get('status') == 'SS':
        ctx.log(code + ': 사이트 표시 상태 품절/기타(SS)', 'WARNING')
    return dict(code=code, url=SITE + '/goods/' + code, title=title,
                name=clean_product_name(name, BRAND_ALIASES, [code, code[:8]]).strip(' _-/') or name,
                color=color, sizes=sizes, stock=stock, gallery=gallery, details=details, notice=rows,
                size_table=size_table(doc), md=md_comment(doc), category=category, brand=brand,
                price=money(info.get('amt')) or money(hidden(doc, 'sell-price')),
                regular_price=money(info.get('prc')) or money(hidden(doc, 'tag-price')),
                coupon_price=money(benefit.get_text()) if benefit else None)


# ───────────────────────── 사진 ─────────────────────────
def candidate(ctx, url, cache):
    """공개 GET + Pillow 해독 + 형식·크기·비율. → (통과 여부, 내용 해시)."""
    if url in cache:
        return cache[url]
    check = check_public_image(url, timeout=12, max_bytes=POLICY['max_bytes'], retries=1, checkpoint=ctx.checkpoint)
    result = (False, '')
    if check['status'] != 'accessible':
        ctx.log(f"후보 제외({check['status']}): {url}: " + '; '.join(check['reasons']), 'WARNING')
    else:
        data = check['data']
        reasons = []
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


def collect_photos(ctx, product, cache):
    photos, hashes = [], set()
    for url in product['gallery']:
        ctx.checkpoint()
        passed, digest = candidate(ctx, url, cache)
        if passed and digest not in hashes:
            hashes.add(digest)
            photos.append(url)
    return photos


def detail_html(ctx, product, cache):
    parts = []
    for url in product['details']:
        ctx.checkpoint()
        check = cache.get(url) or check_public_image(url, timeout=12, max_bytes=40_000_000, retries=1, checkpoint=ctx.checkpoint)
        cache[url] = check
        if check['status'] == 'accessible':
            parts.append('<img src="' + html.escape(url, quote=True) + '" alt="상품 상세" style="max-width:100%;height:auto;">')
        elif check['status'] == 'unknown':
            raise CrawlError('상세 이미지 확인 중 일시 오류: ' + url + ': ' + '; '.join(check['reasons']))
        else:
            ctx.log('상세 이미지 제외(inaccessible): ' + url + ': ' + '; '.join(check['reasons']), 'WARNING')
    for block in (product['size_table'], notice_table(product['notice'])):  # 상세 = 상품 이미지 + 사이즈표 + 고시만(MD COMMENT 등 설명문 제외)
        if block:
            parts.append(block)
    if not parts:
        raise CrawlError('상세에 넣을 이미지·설명·고시가 모두 없음')
    compact, overflow = excel_detail(''.join(parts))
    if overflow:
        raise CrawlError('상세 HTML Excel 셀 한도(32,767자) 초과. 원본을 임의 절단하지 않습니다.')
    return compact


# ───────────────────────── 입력 해석 ─────────────────────────
def plan(raw):
    """입력 → ('goods', 10자리 코드) / ('style', 8자리 스타일) / (None, 오류문구)."""
    text = re.sub(r'\s+', '', str(raw or ''))
    if '/' in text:
        parts = urlsplit(text if '://' in text else 'https://' + text)
        match = re.search(r'/goods/([A-Za-z0-9]{10})(?:[/?#]|$)', parts.path + ('?' if parts.query else ''))
        if parts.hostname in SITE_HOSTS and match:
            return 'goods', match[1].upper()
        return None, '케이빌리지 상품 URL(/goods/상품코드)이 아닙니다: ' + INPUT_HINT
    value = text.upper()
    if GOODS.fullmatch(value):
        return 'goods', value
    if STYLE.fullmatch(value):
        return 'style', value
    return None, '품번 형식 오류: ' + INPUT_HINT


# ───────────────────────── 실행 ─────────────────────────
def crawl(ctx):
    ctx.log(BRAND + ' 케이빌리지 크롤러 ' + REVISION, 'INFO')
    ctx.allow_automatic_results = True  # 상품 1개 = 색상 1개 → 자동 완료
    raw = str(ctx.product_code or '')
    kind, value = plan(raw)
    if kind is None:
        ctx.fail_item(value)
        raise CrawlError(value + ' / ' + raw.strip())
    if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):
        message = '이미지 항목(대표/추가)을 하나 이상 선택해야 색상과 사진을 연결할 수 있습니다.'
        ctx.fail_item(message)
        raise CrawlError(message)
    if kind == 'goods':
        codes, style = [value], value[:8]
    else:
        style = value
        ctx.stage('케이빌리지 검색: ' + value)
        try:
            codes = codes_for_style(search(ctx, value), value)
        except CrawlError as exc:
            ctx.fail_item('검색 실패: ' + str(exc))
            raise
        if not codes:
            message = '케이빌리지 검색 결과에 품번 ' + value + ' 상품이 없습니다(판매 종료·비공개 가능).'
            ctx.fail_item(message)
            raise CrawlError(message)
        other = [c for c in codes if c[:8] != value]
        ctx.log(value + ': 색상 ' + str(len(codes)) + '개 ' + ', '.join(codes)
                + (' (사이트가 같은 상품 색상으로 묶은 다른 스타일 번호 포함: ' + ', '.join(other) + ')' if other else ''), 'INFO')
    image_cache, detail_cache, errors, done = {}, {}, [], 0
    for code in codes[:30]:
        ctx.checkpoint()
        ctx.stage('상품 ' + code + ' 수집')
        try:
            product = parse_product(ctx, code)
        except Blocked as exc:
            ctx.fail_item(str(exc))
            raise
        except CrawlError as exc:
            errors.append(code + ': ' + str(exc))
            ctx.fail_item(errors[-1])
            continue
        photos = collect_photos(ctx, product, image_cache)
        if not photos:
            errors.append(code + ': 유효한 상품 사진 없음(공개 접근·500px·비율 1.8 검사 탈락)')
            ctx.fail_item(errors[-1])
            continue
        record = {'product_code': style, 'product_name': product['name'], 'product_url': product['url'],
                  'color': product['color'], 'color_name': product['color'], 'color_code': code[-2:],
                  '원본 상품명': product['title'], '공식 상품코드': code, '사이트 브랜드': product['brand'],
                  '쿠폰 적용가': product['coupon_price']}
        if ctx.enabled('main_image'):
            record['main_image'] = photos[0]
        if ctx.enabled('additional_images'):
            extras = (photos[1:] if ctx.enabled('main_image') else photos) or photos[:1]
            while len(extras) < 5:  # 추가이미지 5칸: 모자라면 마지막 사진 반복(crawler_rules.gallery_slots 규칙)
                extras.append(extras[-1])
            record['additional_images'] = ','.join(extras)
        if ctx.enabled('size'):
            record['size'] = ','.join(product['sizes'])
            record['색상별 사이즈 재고'] = product['color'] + ': ' + ','.join(f'{k}:{v}' for k, v in product['stock'].items())
        if ctx.enabled('price'):
            record['price'] = product.get('price')
            if not record['price']:
                ctx.log(code + ': 판매가를 확인하지 못해 빈칸입니다.', 'WARNING')
        if ctx.enabled('regular_price'):
            record['regular_price'] = product.get('regular_price')  # 공식 정상가(tag-price). 미표시면 빈칸, 판매가로 대체하지 않음
        if ctx.enabled('category'):
            record['category'] = product.get('category') or None
        if ctx.enabled('detail_page'):
            try:
                record['detail_page'] = detail_html(ctx, product, detail_cache)
            except CrawlError as exc:
                errors.append(code + ': ' + str(exc))
                ctx.fail_item(errors[-1])
                continue
        ctx.emit_result(record)
        done += 1
        ctx.log(f"{style} {product['color']}({code}): 자동 완료, 사진 {len(photos)}장", 'SUCCESS')
    if errors:
        raise CrawlError(('일부 색상 실패. 성공분 보존, 입력 행 미완료: ' if done else '') + ' / '.join(errors))
