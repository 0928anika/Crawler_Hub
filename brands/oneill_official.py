PORTAL_API_VERSION = 1
"""오닐 공식몰(oneill.co.kr, Cafe24 / 한성에프아이) — 색상별 상품을 품번으로 모아 자동 수집(세르지오 템플릿 기반).

2026-12-17 실사이트 확인(브라우저):
- 품번 = 상품명 끝 코드 '기본코드-색상코드'(컷오프 슬라브 롱슬리브 티셔츠_브라운 OUTR63201-505). 색상마다 별도 상품, 색상 옵션 1개.
  · OUTR63201 → 7121 NAVY(-915), 7120 BROWN(-505), 7119 BURGUNDY(-420)
- 사이트 검색: 색상코드까지 붙인 코드(OUTR63201-505)는 0건, 기본 코드(OUTR63201)는 전 색상 → 기본 코드로 검색 후 상품명 코드로 대조.
  입력이 기본 코드면 전 색상, '-색상코드'까지 넣으면 그 색상만.
- 출력: 품번 = 기본 코드, 색상코드 = '-' 뒤 숫자(505), 공식 상품코드 = 상품명 코드 전체.
- 사진: og:image big + 상품 이미지 + 추가 이미지(cafe24.poxo.com …/web/product/big·extra/big). 상세 본문 사진은 통이미지라 사진 후보로 안 씀.
- 상세(#prdDetail): 상단 브랜드 화보(banner_brand_*.jpg)·하단 한성몰 배송/교환 안내(/oneill/img/)·화살표 gif 제외,
  상품 상세 통이미지(/oneill/detail/품번-색상.jpg, 소재·사이즈·제조 정보 포함) + 세탁 안내(washingtip_*.jpg)는 유지.
- 사이즈: 옵션값 00M·00L·0XL → M·L·XL(앞자리 0 제거). 카테고리: 상품 경로에서 기획전 항목 제외.
"""

import hashlib
import html
import io
import json
import re
import time
from collections import OrderedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image

from crawler_rules import check_public_image, clean_product_name
from detail_store import excel_detail
from regular_price import collect_regular_price

# ───────────────────────── 사이트 설정 ─────────────────────────
BRAND = '오닐'
REVISION = '2026-12-17-oneill-1'
SITE = 'https://oneill.co.kr'
SITE_HOSTS = ('oneill.co.kr', 'www.oneill.co.kr', 'm.oneill.co.kr')
DETAIL_HOSTS = ('hansungimall.openhost.cafe24.com', 'cafe24.poxo.com', 'ecimg.cafe24img.com') + SITE_HOSTS
DETAIL_SELECTOR = '#prdDetail'
DETAIL_SKIP = re.compile(r'/oneill/img/|banner_brand|/morenvyimg/|de_info_arr', re.I)
BRAND_ALIASES = ['오닐', "O'NEILL", 'ONEILL', '[오닐]']
CODE = re.compile(r'(?<![A-Z0-9])[A-Z]{3,5}\d{4,6}(?:-[A-Z0-9]{2,4})?(?![A-Z0-9-])')  # OUTR63201-505, OMPT63304-505
CODE_SOURCE = 'name'
STYLE = re.compile(r'[A-Z]{3,5}\d{4,6}')  # 색상코드 없는 기본 코드
STYLE_LEN = 0
SEARCH_PREFIX = 0
ALLOW_NAME = False
DEFAULT_COLOR = ''
SEARCH_NOTE = ''
DETAIL_AS_PHOTOS = False  # 상세는 긴 통이미지 + 세탁 안내라 사진 후보로 쓰지 않음
INPUT_HINT = '상품명 끝 품번(예: OUTR63201 또는 OUTR63201-505), 상품번호 또는 오닐 상품 URL을 입력하세요.'

GALLERY_HOSTS = SITE_HOSTS + ('cafe24.poxo.com', 'ecimg.cafe24img.com')
REQUEST_GAP = .6
RETRY_HTTP = (5, 20)
RETRY_CONN = (5, 60)
POLICY = dict(min_side=500, max_bytes=10_000_000, max_aspect=1.8, formats=('JPEG', 'PNG', 'WEBP'))
SIZE_DIR = re.compile(r'/web/product/(extra/)?(big|medium|small|tiny)/')
PNO = re.compile(r'(?:[?&]product_no=|/product/[^/?#]+/)(\d+)(?=[/&#?]|$)', re.I)
NEGATIVE = re.compile(r'size|guide|chart|measure|banner|notice|promotion|intro|사이즈|실측|측정|고시', re.I)
COMMON_SKIP = re.compile(r'/banner|/event|/promotion/|/skin/|btn_|icon|ico_|logo|blank|noimg|\.svg|\.gif$', re.I)


class CrawlError(Exception):
    """현재 입력 행의 수집 오류."""


class Blocked(CrawlError):
    """사이트가 연결을 계속 끊음."""


# ───────────────────────── 통신·검색 ─────────────────────────
def pause(ctx, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        ctx.checkpoint()
        time.sleep(min(.5, max(0, end - time.monotonic())))


def fetch_text(ctx, url, limit=6_000_000):
    """403·429·5xx는 5초·20초 후, 연결끊김은 5초·60초 후 재시도. 그래도 끊기면 Blocked."""
    http_waits, conn_waits = list(RETRY_HTTP), list(RETRY_CONN)
    opener = build_opener()
    while True:
        ctx.checkpoint()
        request = Request(quote(url, safe=':/?&=%+#'), headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'ko-KR,ko;q=0.9,en;q=0.8', 'Referer': SITE + '/'})
        try:
            with opener.open(request, timeout=40) as response:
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
                raise Blocked(BRAND + ' 공식몰이 연결을 계속 끊음(' + type(exc).__name__ + '): ' + url) from exc
            wait = conn_waits.pop(0)
            ctx.log(f'{type(exc).__name__} → {wait}초 후 다시 시도: {url}', 'WARNING')
        else:
            ctx.checkpoint()
            if len(raw) > limit:
                raise CrawlError('응답 용량 초과: ' + url)
            if urlsplit(final).hostname not in SITE_HOSTS:
                raise CrawlError(BRAND + ' 공식몰 밖으로 이동: ' + final)
            for encoding in ('utf-8-sig', 'cp949'):
                try:
                    return raw.decode(encoding), final
                except UnicodeDecodeError:
                    continue
            return raw.decode('utf-8', errors='ignore'), final
        pause(ctx, wait)


CATES = {}  # 검색 결과 링크의 상품번호 → 분류 번호


def search(ctx, keyword):
    """사이트 검색 → 상품번호 목록(검색 결과 순, 최대 3쪽)."""
    numbers = []
    for page in (1, 2, 3):
        text, _ = fetch_text(ctx, SITE + '/product/search.html?keyword=' + quote(keyword) + ('&page=' + str(page) if page > 1 else ''))
        pause(ctx, REQUEST_GAP)
        doc = BeautifulSoup(text, 'html.parser')
        for bad in doc.select('[class*="recent"], [class*="recommend"], [class*="relation"], header, #header, footer, #footer'):
            bad.decompose()
        scope = doc.select_one('.xans-search-result') or doc.select_one('.prdList') or doc
        before = len(numbers)
        for a in scope.select('a[href]'):
            href = html.unescape(a.get('href') or '')
            if '/product/' not in href or 'search.html' in href or 'list.html' in href:
                continue
            found = PNO.search(href)
            if found and found[1] not in numbers:
                numbers.append(found[1])
            cate = re.search(r'/category/(\d+)/', href)
            if found and cate:
                CATES.setdefault(found[1], cate[1])
        pages = {p for p in re.findall(r'[?&]page=(\d+)', text)}
        if len(numbers) == before or str(page + 1) not in pages:
            break
    return numbers


def direct_number(value):
    """'1406' / 공식몰 상품 URL → 상품번호."""
    text = value.strip()
    if '/' in text or 'product_no' in text.lower():
        host = urlsplit(text if '://' in text else 'https://' + text).hostname
        match = PNO.search(text)
        return match[1] if match and host in SITE_HOSTS else ''
    return text if re.fullmatch(r'\d{1,7}', text) else ''


# ───────────────────────── 상세 ─────────────────────────
def js_string(text, name):
    match = re.search(r'var\s+' + name + r"\s*=\s*'((?:[^'\\]|\\.)*)'", text)
    if not match:
        return ''
    value = match[1].replace("\\'", "'")
    if '\\' in value:
        try:
            value = json.loads('"' + re.sub(r'(?<!\\)"', '\\\\"', value) + '"')
        except ValueError:
            pass
    return BeautifulSoup(value, 'html.parser').get_text()


def option_stock(text):
    match = re.search(r"var option_stock_data\s*=\s*'((?:[^'\\]|\\.)*)'", text)
    if not match:
        return {}
    raw = match[1].replace("\\'", "'")
    try:
        data = json.loads(json.loads('"' + raw + '"'))
    except ValueError:
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
    return data if isinstance(data, dict) else {}


def notice_rows(doc):
    """상품정보 표: Cafe24 #desctable, 또는 세르지오 스마트디자인 상세의 SPECIFICATION
    (<span class="csd-spec-label">소재</span><span class="csd-spec-value">…</span>, 2026-12-10 확인)."""
    rows = OrderedDict()
    for item in doc.select('#prdDetail .csd-spec-item'):
        label, value = item.select_one('.csd-spec-label'), item.select_one('.csd-spec-value')
        if label and value:
            key, text = label.get_text(' ', strip=True), re.sub(r'\s+', ' ', value.get_text(' ', strip=True))
            if key and text and key not in rows:
                rows[key] = text
    for tr in doc.select('#desctable tr'):
        cells = tr.find_all(['th', 'td'])
        if len(cells) == 2:
            key = cells[0].get_text(' ', strip=True)
            value = re.sub(r'\s+', ' ', cells[1].get_text(' ', strip=True))
            if key and value and key not in rows:
                rows[key] = value
    return rows


def product_soldout(doc):
    for node in doc.select('.xans-product-action [class*=soldout], .xans-product-action .sub_sold, .btnArea [class*=soldout], #btnSoldout'):
        label = re.sub(r'\s+', '', node.get_text()).upper()
        hidden = any('displaynone' in (p.get('class') or []) or 'display:none' in (p.get('style') or '').replace(' ', '')
                     for p in [node] + [q for q in node.parents if hasattr(q, 'get')])
        if label in ('품절', 'SOLDOUT') and not hidden:
            return True
    return False


SIZE_TITLE = re.compile(r'사이즈|SIZE', re.I)


def size_label(size):
    """오닐 옵션 사이즈 00M·00L·0XL·095 → M·L·XL·95 (앞자리 0만 제거)."""
    return re.sub(r'^0+(?=[0-9A-Z])', '', size or '')


def colors_and_sizes(text, doc):
    """색상 원문 → {'sizes': [...], 'stock': {사이즈: 수량|'있음'|0}}. 품절·숨김 사이즈 포함.
    옵션 순서가 색상·사이즈든 사이즈·색상(TL컬렉션 일부)이든 옵션 이름으로 구분한다."""
    colors = OrderedDict()
    for item in option_stock(text).values():
        names = [str(n) for n in (item.get('option_name_original') or [])]
        values = [str(v).strip() for v in (item.get('option_value_orginal') or item.get('option_value_original') or [])]
        if not values:
            continue
        if len(names) == 2 and len(values) == 2:
            first_size = SIZE_TITLE.search(names[0]) and not SIZE_TITLE.search(names[1])
            color, size = (values[1], values[0]) if first_size else (values[0], values[1])
        elif len(values) == 1 and names and SIZE_TITLE.search(names[0]):
            color, size = '', values[0]
        else:
            color, size = values[0], (values[1] if len(values) > 1 else '')
        color, size = color.strip(), size_label(size.strip())
        sold = (item.get('is_selling') == 'F' or item.get('is_display') == 'F'
                or (item.get('use_stock') and str(item.get('use_soldout')) == 'T' and str(item.get('stock_number')) in ('0', '0.0')))
        entry = colors.setdefault(color, {'sizes': [], 'stock': OrderedDict()})
        if size and size not in entry['sizes']:
            entry['sizes'].append(size)
            quantity = item.get('stock_number')
            entry['stock'][size] = 0 if sold else (int(quantity) if str(quantity or '').isdigit() and item.get('use_stock') else '있음')
    if not colors:
        color_values, size_values = [], []
        for select in doc.select('select[option_title]'):
            if select.get('product_type') == 'addproduct_option':
                continue
            values = [o.get('value', '').strip() for o in select.select('option[value]') if o.get('value', '').strip() not in ('', '*', '**')]
            target = size_values if SIZE_TITLE.search(select.get('option_title') or '') else color_values
            target.extend(v for v in values if v not in target)
        for color in color_values or ([''] if size_values else []):
            colors[color] = {'sizes': list(size_values), 'stock': OrderedDict((s, '확인불가') for s in size_values)}
    if product_soldout(doc):
        for entry in colors.values():
            entry['stock'] = OrderedDict((size, 0) for size in entry['stock'])
    return colors


def price(ctx, doc, text):
    node = doc.select_one('#span_product_price_sale') or doc.select_one('#span_product_price_text')
    match = re.search(r'([\d,]+)', node.get_text(' ', strip=True)) if node else None
    value = match[1].replace(',', '') if match else js_string(text, 'product_price')
    if not value or not value.isdigit() or not int(value):
        ctx.log('공개 KRW 판매가를 확인할 수 없어 판매가는 빈칸입니다.', 'WARNING')
        return None
    return int(value)


def category(doc, cate_no=''):
    # 상품 경로가 기획전(블랙프라이데이 등)으로 잡히는 경우가 많아, 검색 결과 링크의 분류 번호(/category/24/) 이름을 우선 사용
    if cate_no:
        for a in doc.select('a[href]'):
            href = a.get('href') or ''
            if (re.search(r'cate_no=' + cate_no + r'(?:&|$)', href) or re.search(r'/category/[^/]+/' + cate_no + r'/?$', href)) and a.get_text(strip=True):
                return a.get_text(' ', strip=True)
    trail = []
    for li in doc.select('.xans-product-headcategory li'):
        label = li.get_text(' ', strip=True)
        if label and label not in ('홈', 'HOME', 'Home', '현재 위치', '>') and label not in trail and not re.search(r'기획전|★|EVENT', label, re.I):
            trail.append(label)
    return ' > '.join(trail)


def source_of(image):
    for key in ('ec-data-src', 'data-src', 'data-original', 'src'):
        value = (image.get(key) or '').strip()
        if value and not value.startswith('data:'):
            return value
    return ''


def absolute(raw, final):
    if not raw:
        return None
    url = urljoin(final, raw)
    if url.startswith('//'):
        url = 'https:' + url
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or parts.username or parts.password or '..' in unquote(parts.path).split('/'):
        return None
    return parts


def gallery_url(raw, final):
    parts = absolute(raw, final)
    if not parts or parts.hostname not in GALLERY_HOSTS:
        return ''
    path = unquote(parts.path)
    if not SIZE_DIR.search(path) or NEGATIVE.search(path) or not re.search(r'\.(jpe?g|png|webp)$', path, re.I):
        return ''
    return urlunsplit(('https', parts.netloc, parts.path, '', ''))


def big_first(url):
    """Cafe24 갤러리: 같은 사진의 big 원본 → 원래 크기 순서로 확인."""
    match = SIZE_DIR.search(url)
    if not match or match[2] == 'big':
        return [url]
    return [url[:match.start()] + '/web/product/' + (match[1] or '') + 'big/' + url[match.end():], url]


def gallery_groups(doc, final):
    """대표(og:image big 원본) → 상품 이미지 영역 → 추가 이미지 순."""
    groups = []
    sources = [m.get('content', '') for m in doc.select('meta[property="og:image"]')]
    sources += [source_of(i) for i in doc.select('.xans-product-image img, img.BigImage, .keyImg img, .xans-product-addimage img')
                if not i.find_parent(class_=re.compile(r'recent|relation|listitem|review', re.I))]
    for raw in sources:
        url = gallery_url(raw, final)
        if url:
            group = big_first(url)
            if group not in groups and not any(u in g for g in groups for u in group):
                groups.append(group)
    return groups


def detail_area_images(doc):
    images = []
    for area in doc.select(DETAIL_SELECTOR):
        for image in area.select('img'):
            if image in images:
                continue
            # 상세 영역 '안쪽' 부모만 본다(오닐 페이지는 HTML이 덜 닫혀 #prdDetail이 상품 이미지 영역 안으로 파싱됨)
            inner = []
            for parent in image.parents:
                if parent is area:
                    break
                inner.append(parent)
            if any(re.search(r'xans-product-addimage|xans-product-image|review|board|relation', ' '.join(p.get('class') or []), re.I) for p in inner):
                continue
            if 'ThumbImage' in (image.get('class') or []):
                continue
            images.append(image)
    return images


def detail_urls(doc, final):
    """상세 본문 이미지(공통 배너·배송 안내 제외)."""
    urls = []
    for image in detail_area_images(doc):
        parts = absolute(source_of(image), final)
        if not parts or parts.hostname not in DETAIL_HOSTS or COMMON_SKIP.search(parts.path) or DETAIL_SKIP.search(parts.path):
            continue
        url = urlunsplit(('https', parts.netloc, parts.path, parts.query, ''))
        if url not in urls:
            urls.append(url)
    return urls


def code_of(name, details):
    """공식 품번: CODE_SOURCE='name'이면 상품명, 'detail'이면 상세 이미지 파일명에서."""
    if CODE_SOURCE == 'detail':
        for url in details:
            stem = unquote(urlsplit(url).path).rsplit('/', 1)[-1].rsplit('.', 1)[0].upper()
            if CODE.fullmatch(stem):
                return stem
        return ''
    found = [m for m in CODE.findall(name.upper())]
    return found[-1] if found else ''


def parse_product(ctx, number):
    url = SITE + '/product/detail.html?product_no=' + number
    text, final = fetch_text(ctx, url)
    pause(ctx, REQUEST_GAP)
    doc = BeautifulSoup(text, 'html.parser')
    full = re.sub(r'\s+', ' ', js_string(text, 'product_name')).strip()
    if not full:
        node = doc.select_one('.infoArea .name, .headingArea h2, .infoArea h2')
        full = node.get_text(' ', strip=True) if node else ''
    if not full:
        raise CrawlError('상품명 없음')
    details = detail_urls(doc, final)
    code = code_of(full, details)
    raw_colors = colors_and_sizes(text, doc)
    palette = [dict(name=raw, sizes=entry['sizes'], stock=entry['stock']) for raw, entry in raw_colors.items() if raw]
    canonical = doc.select_one('link[rel="canonical"]')
    page = (canonical.get('href') or '').strip() if canonical else ''
    if not page or urlsplit(page).hostname not in SITE_HOSTS:
        page = final
    cleaned = clean_product_name(full, BRAND_ALIASES, [code] if code else []).strip(' _-/') or full
    product = dict(number=number, url=page, code=code, full=full, name=cleaned, palette=palette, notice=notice_rows(doc),
                   details=details, groups=gallery_groups(doc, final))
    if ctx.enabled('price'):
        product['price'] = price(ctx, doc, text)
    if ctx.enabled('category'):
        product['category'] = category(doc, CATES.get(number, ''))
    if ctx.enabled('regular_price'):
        holder = {}
        collect_regular_price(ctx, holder, doc, 'cafe24')
        product['regular_price'] = holder.get('regular_price')
    return product


# ───────────────────────── 사진 후보 검사 ─────────────────────────
def pixels(im):
    flat = getattr(im, 'get_flattened_data', None)
    return list(flat() if flat else im.getdata())


def content_signal(im):
    """규칙 기반 보조 검사(완벽한 의미 인식 아님): 글자 위주 라벨/고시, 전폭 흰 구분선 콜라주."""
    im = im.convert('RGB')
    im.thumbnail((480, 480))
    w, h = im.size
    dark = {i for i, rgb in enumerate(pixels(im)) if max(rgb) < 170}
    total_dark = len(dark)
    small_count = small_area = 0
    while dark:
        stack, area = [dark.pop()], 0
        x0 = y0 = 10 ** 9
        x1 = y1 = -1
        while stack:
            i = stack.pop()
            x, y = i % w, i // w
            area += 1
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                j = ny * w + nx
                if 0 <= nx < w and 0 <= ny < h and j in dark:
                    dark.remove(j)
                    stack.append(j)
        if 2 <= area <= 120 and x1 - x0 < 32 and y1 - y0 < 20:
            small_count += 1
            small_area += area
    if small_count >= 150 and 0 < total_dark < w * h * .16 and small_area > total_dark * .35:
        return '작은 글자 성분이 지배적인 라벨/고시/측정 안내 의심'
    return ''


def candidate(ctx, url, cache):
    """공개 GET + Pillow 해독 + 형식·크기·비율·글자 신호. → (통과 여부, 내용 해시)."""
    if url in cache:
        return cache[url]
    check = check_public_image(url, timeout=10, max_bytes=POLICY['max_bytes'], retries=1, checkpoint=ctx.checkpoint)
    result = (False, '')
    if check['status'] != 'accessible':
        level = 'INFO' if '/web/product/' in url and '/big/' in url else 'WARNING'
        ctx.log(f"후보 제외({check['status']}): {url}: " + '; '.join(check['reasons']), level)
    else:
        data = check['data']
        try:
            with Image.open(io.BytesIO(data)) as im:
                fmt, frames = im.format, getattr(im, 'n_frames', 1)
                im.load()
                w, h = im.size
                reasons = []
                if fmt not in POLICY['formats']:
                    reasons.append('형식 ' + str(fmt))
                if frames > 1:
                    reasons.append('애니메이션')
                if min(w, h) < POLICY['min_side']:
                    reasons.append(f'{w}x{h} 500px 미만')
                elif max(w, h) / min(w, h) > POLICY['max_aspect']:
                    reasons.append(f'{w}x{h} 비율 1.8 초과(통짜·배너 의심)')
                if not reasons:
                    signal = content_signal(im)
                    if signal:
                        reasons.append(signal)
        except (OSError, ValueError) as exc:
            reasons, w, h, fmt = ['이미지 해독 실패 ' + type(exc).__name__], 0, 0, ''
        if reasons:
            ctx.log('후보 제외: ' + ', '.join(reasons) + ': ' + url, 'WARNING')
        else:
            result = (True, hashlib.sha256(data).hexdigest())
    cache[url] = result
    return result


def collect_photos(ctx, products, cache, hashes=None):
    """상품 갤러리 사진(대표 → 추가). 같은 내용 해시는 한 번만."""
    photos, hashes = [], set() if hashes is None else hashes
    groups = []
    for product in products:
        groups.extend(g for g in product['groups'] if g not in groups)
        if DETAIL_AS_PHOTOS:  # 상세 본문 사진(같은 색상) — 비율 1.8 넘는 통이미지·글자 위주 이미지는 검사에서 탈락
            groups.extend([u] for u in product['details'] if [u] not in groups)
    for group in groups:
        ctx.checkpoint()
        for url in group:
            passed, digest = candidate(ctx, url, cache)
            if not passed:
                continue
            if digest not in hashes:
                hashes.add(digest)
                photos.append(url)
            break
    return photos


# ───────────────────────── 상세 HTML ─────────────────────────
def notice_table(products):
    rows = OrderedDict()
    for product in products:
        for key, value in product['notice'].items():
            rows.setdefault(key, value)
    if not rows:
        return ''
    body = ''.join('<tr><th>' + html.escape(k) + '</th><td>' + html.escape(v) + '</td></tr>' for k, v in rows.items())
    return '<h3>상품 정보</h3><table border="1" cellpadding="6" style="border-collapse:collapse;width:100%"><tbody>' + body + '</tbody></table>'


def shared_detail(ctx, products, cache):
    urls = []
    for product in products:
        urls.extend(u for u in product['details'] if u not in urls)
    parts = []
    for url in urls:
        ctx.checkpoint()
        check = cache.get(url) or check_public_image(url, timeout=12, max_bytes=40_000_000, retries=1, checkpoint=ctx.checkpoint)
        cache[url] = check
        if check['status'] == 'accessible':
            parts.append('<img src="' + html.escape(url, quote=True) + '" alt="상품 상세" style="max-width:100%;height:auto;">')
        elif check['status'] == 'unknown':
            raise CrawlError('상세 이미지 확인 중 일시 오류: ' + url + ': ' + '; '.join(check['reasons']))
        else:
            ctx.log(f"상세 이미지 제외(inaccessible): {url}: " + '; '.join(check['reasons']), 'WARNING')
    table = notice_table(products)
    if table:
        parts.append(table)
    if not parts:
        raise CrawlError('상세에 넣을 본문 이미지·고시가 모두 없음')
    compact, overflow = excel_detail(''.join(parts))
    if overflow:
        raise CrawlError('공통 상세 HTML Excel 셀 한도(32,767자) 초과. 원본을 임의 절단하지 않습니다.')
    return compact


def common(values):
    present = [v for v in values if v is not None]
    return present[0] if present and all(v == present[0] for v in present) else None


# ───────────────────────── 입력 해석 ─────────────────────────
def plan(raw):
    """입력 → ('number', 상품번호) / ('code', 정규화 품번) / ('name', 상품명) / (None, 오류문구)."""
    text = re.sub(r'\s+', ' ', raw).strip()
    number = direct_number(text.replace(' ', ''))
    if number:
        return 'number', number
    compact = text.replace(' ', '').upper()
    if CODE.fullmatch(compact) or (STYLE is not None and STYLE.fullmatch(compact)):
        return 'code', compact
    if ALLOW_NAME and len(text) >= 4 and not re.fullmatch(r'[A-Za-z0-9-]+', text):
        return 'name', text
    return None, '품번 형식 오류: ' + INPUT_HINT


def base_code(code):
    """OUTR63201-505 → (OUTR63201, 505). 색상코드 없으면 (코드, '')."""
    base, _, color = (code or '').partition('-')
    return base, color

def keyword_for(kind, value):
    # 오닐 검색은 색상코드 붙은 코드를 못 찾음 → 기본 코드로 검색
    return base_code(value)[0] if kind == 'code' else value


def matches(kind, value, product):
    if kind == 'code':
        code = product['code']
        return bool(code) and (code == value or (base_code(code)[0] == value and STYLE.fullmatch(value) is not None))
    if kind == 'name':
        flat = lambda s: re.sub(r'\s+', '', s).lower()
        return flat(product['full']) == flat(value)
    return True


def style_of(product, value):
    return base_code(product['code'])[0] or ('상품' + product['number'])


def color_code_of(product):
    return base_code(product['code'])[1]


# ───────────────────────── 실행 ─────────────────────────
def crawl(ctx):
    ctx.log(BRAND + ' 크롤러 ' + REVISION, 'INFO')
    ctx.allow_automatic_results = True  # 한 상품 = 한 색상이면 자동 완료, 여러 색상이면 수동 매핑
    want_images = ctx.enabled('main_image') or ctx.enabled('additional_images')
    raw = str(ctx.product_code or '')
    kind, value = plan(raw)
    if kind is None:
        ctx.fail_item(value)
        raise CrawlError(value + ' / ' + raw.strip())
    try:
        if kind == 'number':
            hits = [value]
        else:
            keyword = keyword_for(kind, value)
            ctx.stage(BRAND + ' 공식 검색: ' + keyword)
            hits = search(ctx, keyword)
    except CrawlError as exc:
        ctx.fail_item('검색 실패: ' + str(exc))
        raise
    if not hits:
        message = BRAND + ' 공식 검색 결과 없음(판매 종료·비공개 가능' + (', ' + SEARCH_NOTE if SEARCH_NOTE else '') + '): ' + value
        ctx.fail_item(message)
        raise CrawlError(message)
    products, errors = [], []
    for no in hits[:30]:
        ctx.checkpoint()
        ctx.stage(f'상품 {no} 수집')
        try:
            product = parse_product(ctx, no)
        except Blocked as exc:
            ctx.fail_item(str(exc))
            raise
        except CrawlError as exc:
            errors.append(f'상품 {no}: {exc}')
            ctx.fail_item(errors[-1])
            continue
        if matches(kind, value, product):
            products.append(product)
        else:
            ctx.log(f"상품 {no}: 품번 {product['code'] or '없음'}·상품명이 입력({value})과 달라 제외", 'INFO')
    if not products:
        message = '입력과 정확히 일치하는 상품 없음: ' + value + (' / ' + ' / '.join(errors) if errors else '')
        if not errors:
            ctx.fail_item(message)
        raise CrawlError(message)
    for product in products:
        if not product['palette']:
            product['palette'] = [dict(name=DEFAULT_COLOR, sizes=[], stock=OrderedDict())] if DEFAULT_COLOR else []
        if not product['palette']:
            errors.append(f"상품 {product['number']}: 색상 옵션 없음")
            ctx.fail_item(errors[-1])
    products = [p for p in products if p['palette']]
    if not products:
        raise CrawlError(' / '.join(errors))
    if not want_images:
        message = '이미지 항목(대표/추가)을 하나 이상 선택해야 색상과 사진을 연결할 수 있습니다.'
        ctx.fail_item(message)
        raise CrawlError(message)
    image_cache, detail_cache = {}, {}
    single = [p for p in products if len(p['palette']) == 1]
    multi = [p for p in products if len(p['palette']) > 1]
    # ① 한 상품 = 한 색상: 그 상품 갤러리 = 그 색상 사진 → 자동 완료
    for product in single:
        ctx.checkpoint()
        color = product['palette'][0]
        photos = collect_photos(ctx, [product], image_cache)
        if not photos:
            errors.append(f"상품 {product['number']}: 유효한 상품 사진 없음(공개 접근·500px·비율 1.8 검사 탈락)")
            ctx.fail_item(errors[-1])
            continue
        record = {'product_code': style_of(product, value), 'product_name': product['name'], 'product_url': product['url'],
                  'color': color['name'], 'color_name': color['name'], 'color_code': color_code_of(product),
                  '원본 상품명': product['full'], '공식 상품코드': product['code']}
        if ctx.enabled('main_image'):
            record['main_image'] = photos[0]
        if ctx.enabled('additional_images'):
            extras = (photos[1:] if ctx.enabled('main_image') else photos) or photos[:1]
            while len(extras) < 5:  # 추가이미지 5칸: 모자라면 마지막 사진 반복(사진 1장이면 대표 재사용) — crawler_rules.gallery_slots 규칙
                extras.append(extras[-1])
            record['additional_images'] = ','.join(extras)
            if len(photos) < 2:
                ctx.log(f"{color['name']}: 유효한 상품 사진이 대표 1장뿐이라 추가이미지 5칸에 재사용", 'WARNING')
        if ctx.enabled('size'):
            record['size'] = ','.join(color['sizes'])
            record['색상별 사이즈 재고'] = color['name'] + ': ' + ','.join(f'{k}:{v}' for k, v in color['stock'].items())
        for field in ('price', 'regular_price', 'category'):
            if ctx.enabled(field):
                record[field] = product.get(field)
        if ctx.enabled('detail_page'):
            try:
                record['detail_page'] = shared_detail(ctx, [product], detail_cache)
            except CrawlError as exc:
                errors.append(f"상품 {product['number']}: {exc}")
                ctx.fail_item(errors[-1])
                continue
        ctx.emit_result(record)
        ctx.log(f"{record['product_code']} {color['name']}: 자동 완료(한 상품 한 색상), 사진 {len(photos)}장", 'SUCCESS')
    # ② 한 상품에 여러 색상: 색상별 사진 연결 정보가 없음 → 그 상품 사진 전부를 수동 매핑 후보로
    for product in multi:
        ctx.checkpoint()
        photos = collect_photos(ctx, [product], image_cache)
        if not photos:
            errors.append(f"상품 {product['number']}: 수동 매핑에 쓸 유효한 상품 사진 없음")
            ctx.fail_item(errors[-1])
            continue
        record = {'product_code': style_of(product, value), 'product_name': product['name'], 'product_url': product['url'],
                  '원본 상품명': product['full'], '공식 상품코드': product['code']}
        colors = []
        for color in product['palette']:
            entry = {'color_name': color['name'], 'color_code': ''}
            if ctx.enabled('size'):
                entry['size'] = ','.join(color['sizes'])
            colors.append(entry)
        if ctx.enabled('size'):
            lists = {tuple(c['sizes']) for c in product['palette']}
            record['size'] = ','.join(next(iter(lists))) if len(lists) == 1 else None
            record['색상별 사이즈 재고'] = ' | '.join(c['name'] + ': ' + ','.join(f'{k}:{v}' for k, v in c['stock'].items()) for c in product['palette'])
        for field in ('price', 'regular_price', 'category'):
            if ctx.enabled(field):
                record[field] = product.get(field)
        if ctx.enabled('detail_page'):
            try:
                record['detail_page'] = shared_detail(ctx, [product], detail_cache)
            except CrawlError as exc:
                errors.append(f"상품 {product['number']}: {exc}")
                ctx.fail_item(errors[-1])
                continue
        for url in photos:
            ctx.emit_unmapped(dict(record), [dict(c) for c in colors], url, shared_detail_html=record.get('detail_page', ''))
        ctx.log(f"{record['product_code']}: 색상 {len(colors)}개 → 사진 {len(photos)}장 수동 매핑", 'SUCCESS')
    if errors:
        raise CrawlError('일부 상품 실패. 성공분 보존, 입력 행 미완료: ' + ' / '.join(errors))
