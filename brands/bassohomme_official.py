"""SG Mall exact style lookup, preferring the BASSO.Homme category."""
import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from html import escape
from http.client import HTTPException
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit, urlencode, unquote
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image, clean_product_name, gallery_slots, validate_gallery_image
from local_images import crop_url, wing_image_url_allowed
from regular_price import amount, collect_regular_price

PORTAL_API_VERSION = 1
SITE = 'https://official-sg.co.kr'
STYLE = r'(?:[A-Z]{2}[A-Z0-9]\d[A-Z]{2}\d{2}[A-Z0-9]){1,2}'
CODE = re.compile(r'(' + STYLE + r')(?:_([A-Z0-9]{1,8}))?')
BRAND = re.compile(r'^\s*(?:쿠팡용\s*)?[\[(]?\s*(?:BASSO[. ]*HOMME|바쏘\s*옴므)\s*[\])]?\s*', re.I)
# Only explicit title text supplies the name. Never guess it from the option code.
COLOR = re.compile(
    r'(?:^|\s)((?:(?:라이트|다크|딥|멜란지|미디엄|소프트|페일|스카이|카키|차콜|오프|인디)\s*)?'
    r'(?:블랙|검정|화이트|흰색|아이보리|네이비|그레이|그레이지|차콜|챠콜|브라운|베이지|카멜|'
    r'블루|스카이블루|민트|그린|올리브|카키|레드|와인|핑크|옐로우|퍼플|오렌지|버건디|'
    r'크림|모카|코코아|머스타드|라벤더|바이올렛|실버|골드|멜란지|인디고|샌드|데님블루))$')
KIND = re.compile(r'(?:정장세트|정장|수트|자켓|재킷|코트|점퍼|팬츠|셔츠|니트|가디건|카디건|슬랙스|티셔츠|조끼|베스트|바지|블루종|패딩|스웨터)$')


class ProductError(ValueError):
    pass


def text(node):
    return ' '.join(node.stripped_strings) if node else ''


def meta(doc, name):
    node = doc.find('meta', property=name)
    return node.get('content', '').strip() if node else ''


def page(ctx, url):
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with urlopen(Request(url, headers={'User-Agent': 'CrawlerHub/1.0'}), timeout=12) as response:
                if urlsplit(response.url).netloc != 'official-sg.co.kr':
                    raise ProductError('SG Mall 외부로 이동한 상품입니다.')
                data = response.read(4_000_001)
            if len(data) > 4_000_000:
                raise ProductError('SG Mall 응답 크기 한도 초과')
            return BeautifulSoup(data, 'html.parser')
        except (OSError, HTTPException) as exc:
            if attempt or isinstance(exc, HTTPError) and exc.code < 500:
                raise ProductError('SG Mall 응답 실패 · ' + str(exc)) from exc
            time.sleep(0.4)


def has_code(title, code):
    # Some titles attach the code directly to Hangul. Two concatenated styles
    # constitute one suit, never a match for either individual piece.
    return re.search(r'(?<![A-Z0-9])' + re.escape(code) + r'(?![A-Z0-9])', title, re.I)


def search_hits(ctx, code, *, category=None):
    params = urlencode({'category_no': category, 'keyword': code} if category else {'keyword': code})
    results = page(ctx, SITE + '/product/search.html?' + params)
    cards = results.select('.xans-search-result [id^="anchorBoxId_"]')
    if not cards and not results.select_one('.searchResult, .noData:not(.displaynone)'):
        raise ProductError('SG Mall 검색 결과 화면을 확인하지 못했습니다.')
    hits = set()
    for card in cards:
        number = card['id'].split('_')[-1]
        link = card.select_one('.name a[href]')
        if number.isdigit() and link and has_code(text(link), code):
            hits.add(number)
    return hits


def lookup(ctx, code):
    hits = search_hits(ctx, code, category=50)
    if not hits:
        ctx.stage(code + ' SG Mall 전체 검색')
        hits = search_hits(ctx, code)
        if hits:
            ctx.log(code + ' · 전용관 외 SG Mall 전체 검색에서 품번 일치')
    if not hits:
        raise ProductError(code + ' · SG Mall 전체 검색에서도 정확히 일치하는 품번이 없습니다.')
    if len(hits) > 1:
        raise ProductError(code + ' · 같은 품번의 공식 상품이 여러 개입니다. 상품번호 확인 필요 · ' + ', '.join(sorted(hits)))
    return hits.pop()


def options(doc, labels):
    values = []
    for select in doc.select('select[option_title]'):
        if select['option_title'].strip().upper() not in labels:
            continue
        for node in select.find_all('option'):
            if str(node.get('value', '')).strip() in ('', '*', '**'):
                continue
            # Dependent size selects are disabled until a color is clicked.
            val = re.sub(r'\s*[\[(]품절[\])]\s*$', '', text(node)).strip()
            if val and val not in values:
                values.append(val)
    return values


def identity(doc, number, code, requested):
    title = text(doc.select_one('.headingArea h1, .headingArea h2'))
    if meta(doc, 'product:productId') != number or not has_code(title, code):
        raise ProductError(code + ' · 검색 상품번호 또는 상세 품번 불일치')
    colors = options(doc, {'컬러', '색상', 'COLOR'})
    if len(colors) != 1 or not re.fullmatch('[A-Za-z0-9]{1,8}', colors[0]):
        raise ProductError(code + ' · 단일 품번과 연결되는 공식 컬러 옵션을 확인할 수 없습니다.')
    color_code = colors[0]
    if requested and color_code.upper() != requested:
        raise ProductError(code + ' · 요청한 색상코드가 공식 컬러 옵션과 다릅니다.')
    name = BRAND.sub('', title)
    name = re.sub(r'[\[(]?' + re.escape(code) + r'[\])]?', '', name, flags=re.I)
    name = clean_product_name(name, ['BASSO HOMME', '바쏘옴므', '바쏘 옴므', 'BASSO', '바쏘'], [])
    match = COLOR.search(name)
    color_name = match[1] if match else ''
    if match:
        name = name[:match.start()].strip()
    if not name:
        raise ProductError('공식 상품명 확인 실패')
    return name, color_name, color_code


def category(doc, name):
    parts = [text(a) for a in doc.select('.path a')]
    parts = [p for p in parts if p and p.upper() not in
             ('홈', '신상품', '베스트', 'MENS', 'BASSO.HOMME', 'BASSO', 'ALL', '기획전')]
    if parts:
        return ' > '.join(parts)
    end = KIND.search(name)
    return end[0] if end else ''


def source_images(doc, code):
    covers = []
    for node in doc.select('img.BigImage, img.bigImage, .xans-product-addimage img, meta[property="og:image"]'):
        raw = node.get('ec-data-src') or node.get('src') or node.get('content') or ''
        url = urljoin(SITE, raw)
        p = urlsplit(url)
        if (p.scheme == 'https' and p.netloc in ('ecimg.cafe24img.com', 'official-sg.co.kr')
                and re.search(r'/web/product/(?:big|extra)/', p.path) and wing_image_url_allowed(url)
                and url not in covers):
            covers.append(url)
    body = []
    for node in doc.select('#prdDetail img'):
        raw = node.get('ec-data-src') or node.get('data-src') or node.get('src') or ''
        p = urlsplit(urljoin(SITE, raw))
        if p.netloc != 'sgsegye.cafe24.com' or p.scheme not in ('http', 'https'):
            continue
        if unquote(p.path).upper() == f'/BASSO/PAGE/{code[:2]}/{code}.JPG':
            body.append(p._replace(scheme='https', fragment='').geturl())
    return covers, next(iter(body), '')


def photo_layout(data):
    """Locate SG's framed photo rows, never cut a page into arbitrary equal pieces."""
    with Image.open(BytesIO(data)) as image:
        w, h = image.size
        if w != 860 or not 3200 <= h <= 40000:
            return []
        mask = image.convert('L').point([255 if x < 249 else 0 for x in range(256)])
    bands = mask.resize((1, h), Image.Resampling.BOX)
    def spans(threshold, minimum):
        start = None
        for y in range(h + 1):
            if y < h and bands.getpixel((0, y)) > threshold:
                if start is None:
                    start = y
            elif start is not None:
                if y - start >= minimum:
                    yield start, y
                start = None

    runs = list(spans(140, 350))
    # New layout: optional full-width model shots, cover, front/back pair,
    # full-width fabric sample, square detail photos, then the sizing tables.
    def near(v, target):
        return abs(v - target) <= 3

    for i in range(2, len(runs) - 1):
        (top, bottom), (pair, end_pair), (fabric, end_fabric) = runs[i-2:i+1]
        if not (near(bottom-top, 740) and near(end_pair-pair, 370) and near(end_fabric-fabric, 590)
                and near(fabric-end_pair, 164) and near(runs[i+1][0]-end_fabric, 206)):
            continue
        details = []
        for a, b in runs[i+1:]:
            if not near(b-a, 740) or (details and not near(a-details[-1][3], 20)):
                break
            cols = mask.crop((0, a, w, b)).resize((w, 1), Image.Resampling.BOX)
            edges = [x for x in range(w) if cols.getpixel((x, 0)) >= 64]
            if not edges or not near(edges[0], 69) or not near(edges[-1]+1, 809):
                return []
            details.append((edges[0], a, edges[-1]+1, b))
        if not details or not 2100 <= h - details[-1][3] <= 3000:
            return []
        models = [(0, a, w, b) for a, b in runs[:i-2] if near(b-a, w)]
        return ([('model', box) for box in models] + [('cover', (60, top, 800, bottom)),
                ('description', (0, bottom, w, pair)), ('fabric', (0, fabric, w, end_fabric))] +
                [('shot', box) for box in details] + [('info', (0, details[-1][3], w, h))])

    # Earlier SG layout: 730 px square close-ups, 110 px gutters. Only
    # accept the aligned sequence immediately above the information block.
    if h > 10500 and all(bands.getpixel((0, y)) > 20 for y in range(0, 1280, 20)):
        low = [(a, b) for a, b in spans(8, 520) if b - a <= 733]
        for i in reversed(range(1, len(low))):
            end = low[i][1]
            if not (1650 <= h-end <= 3800 and near(end-low[i][0], 730)):
                continue
            boxes = [(65, end-730, 795, end)]
            for a, b in reversed(low[:i]):
                if not near(boxes[0][1]-b, 110):
                    break
                boxes.insert(0, (65, b-730, 795, b))
            if len(boxes) >= 2:
                return [('shot', box) for box in boxes] + [('info', (0, end, w, h))]
    return []


def read_image(ctx, url, limit=10_000_000, *, crop=False):
    result = check_public_image(url, timeout=10 if crop else 14, retries=2 if crop else 1,
                                max_bytes=limit, checkpoint=ctx.checkpoint)
    if result['status'] != 'accessible':
        ctx.log('이미지 확인 실패 · ' + url + ' · ' + ', '.join(result['reasons']), 'WARNING')
        return None
    return result['data']


PHOTO_ROLES = {'cover', 'model', 'shot'}


def verified_parts(ctx, body, layout, has_cover, detail):
    pieces = []
    for role, box in layout:
        if (role == 'cover' and has_cover) or (not detail and role not in PHOTO_ROLES):
            continue
        url = crop_url(body, box, source_format='JPEG')
        if wing_image_url_allowed(url, ctx.log):
            pieces.append((role, url, box))

    def fetch(piece):
        role, url, box = piece
        data = read_image(ctx, url, crop=True)
        if not data:
            return None
        with Image.open(BytesIO(data)) as image:
            if image.size != (box[2] - box[0], box[3] - box[1]):
                ctx.log('크롭 응답 규격 불일치 · ' + url, 'WARNING')
                return None
        return role, url, data

    # Bound simultaneous transformations of the same source, preserving page order.
    with ThreadPoolExecutor(max_workers=2) as pool:
        parts = [part for part in pool.map(fetch, pieces) if part]
    if detail:
        required = {role for role, _ in layout} - PHOTO_ROLES
        if not required.issubset({role for role, _, _ in parts}):
            # An uncut page still contains the shots. Never offer those same
            # shots as independently removable if the page must stay intact.
            ctx.log('설명 또는 사이즈표 분리 실패 · 상세 원본 유지, 개별 컷 제외 불가', 'WARNING')
            return []
    return parts


def product_photos(ctx, doc, row, code):
    wants_main = ctx.enabled('main_image')
    extras = ctx.enabled('additional_images')
    detail = ctx.enabled('detail_page')
    covers, body = source_images(doc, code)
    candidates, seen = [], set()
    source_ok = False

    def offer(url, data, evidence):
        if not data:
            return False
        check = validate_gallery_image(data, role='product_shot', mapping_verified=True,
            single_shot_verified=True, mapping_evidence=code + ' 단독 상품 · ' + row['color_code'],
            content_evidence=evidence)
        digest = hashlib.sha256(data).digest()
        if not check['passed']:
            ctx.log('상품 사진 제외 · ' + ', '.join(check['reasons']), 'WARNING')
            return False
        if digest in seen:
            return False
        seen.add(digest)
        candidates.append(dict(url=url, validation=check))
        return True

    if wants_main or extras:
        for cover in covers:
            offer(cover, read_image(ctx, cover), 'SG 단일 색상 공식 상품 갤러리')
    layout = []
    if extras or detail or (wants_main and not candidates):
        data = read_image(ctx, body, 32_000_000) if body else None
        if data:
            source_ok = True
            layout = photo_layout(data)
        elif detail:
            ctx.fail_item(code + ' · 이 품번의 상세페이지 이미지를 확인하지 못했습니다.')
        if data and not layout:
            ctx.log('개별 컷 경계가 명확하지 않아 원본 상세 이미지를 유지합니다.', 'WARNING')

    parts = []
    if layout:
        ctx.stage(code + ' 상세 상품컷 확인')
        for role, url, data in verified_parts(ctx, body, layout, bool(candidates), detail):
            ctx.checkpoint()
            if role in PHOTO_ROLES and not offer(url, data, 'SG 상세 원본의 독립 사진 영역'):
                continue
            parts.append((role, url))

    if wants_main or extras:
        main, additional, warning = gallery_slots(candidates)
        if warning:
            ctx.log(warning, 'WARNING')
        if not main:
            ctx.fail_item(code + ' · 등록 가능한 상품 사진이 없습니다.')
        if wants_main:
            row['main_image'] = main or ''
        if extras:
            row['additional_images'] = ','.join(additional)

    if detail:
        if not parts:
            parts = [('original', body)] if source_ok else []
        else:
            available = {url for _, url in parts}
            parts[:0] = [('cover', c['url']) for c in candidates if c['url'] not in available]
        row['detail_page'] = ''.join(image_tag(role, url) for role, url in parts)


def image_tag(role, url):
    labels = {'description': '상품 설명', 'fabric': '소재 정보', 'info': '사이즈표 및 상품정보고시',
              'original': '원본 상세페이지'}
    attr = ' data-photo-review="ignore"' if role in labels else ''
    return f'<img src="{escape(url, quote=True)}" alt="{labels.get(role, "상품 사진")}"{attr}>'


def crawl(ctx):
    value = ctx.product_code.strip().upper()
    match = CODE.fullmatch(value)
    if not match:
        ctx.fail_item('바쏘옴므 품번을 확인하세요. 예) WSB1MP96A 또는 WSB1MP96A_BK')
        return
    code, requested = match.groups()
    try:
        ctx.stage(code + ' 바쏘옴므 전용관 검색')
        number = lookup(ctx, code)
        url = SITE + '/product/detail.html?product_no=' + number
        ctx.stage(code + ' 공식 컬러·품번 확인')
        doc = page(ctx, url)
        name, color, color_code = identity(doc, number, code, requested)
    except ProductError as exc:
        ctx.fail_item(str(exc))
        return
    if not color:
        ctx.log('상품명에 한글 색상이 명시되지 않아 공식 컬러 코드만 사용합니다.', 'WARNING')
    row = dict(product_code=code, product_name=name, color=color or color_code,
               color_name=color, color_code=color_code, product_url=url)
    if ctx.enabled('size'):
        row['size'] = ','.join(options(doc, {'사이즈', 'SIZE'}))
    if ctx.enabled('category'):
        row['category'] = category(doc, name)
    if ctx.enabled('price'):
        row['price'] = (amount(meta(doc, 'product:sale_price:amount'))
                        or amount(text(doc.select_one('#span_product_price_text')))
                        or amount(meta(doc, 'product:price:amount')))
    collect_regular_price(ctx, row, doc, 'cafe24')
    if any(ctx.enabled(field) for field in ('main_image', 'additional_images', 'detail_page')):
        product_photos(ctx, doc, row, code)
    ctx.emit_result(row)
