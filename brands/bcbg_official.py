PORTAL_API_VERSION = 1

import hashlib
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup

from crawler_rules import check_public_image, clean_product_name, gallery_slots, validate_gallery_image
from regular_price import amount, collect_regular_price


SITE = 'https://bcbg.co.kr'
HOSTS = {'bcbg.co.kr', 'www.bcbg.co.kr'}
IMAGE_HOSTS = HOSTS | {'bcbg2019.cafe24.com', 'bcbg2019.openhost.cafe24.com'}
LINK = r'https?://(?:www\.)?bcbg\.co\.kr/product/(?:[^/?#\s]+/[0-9]+(?:[/?#]\S*)?|detail\.html\?\S+)'
CATEGORY_BRAND = re.compile(r'(?:BCBG|비씨비지|ALL\s*&\s*SUNDRY|올앤선드리)(?:\s*(?:OUTLET|아울렛))?', re.I)


class ProductError(ValueError):
    """A product could not be identified or a requested field failed."""


def text(node):
    return ' '.join(node.get_text(' ', strip=True).split()) if node else ''


def product_url(number):
    return SITE + '/product/detail.html?product_no=' + number


def product_number(url):
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or parts.netloc.lower() not in HOSTS:
        return None
    if parts.path.lower() == '/product/detail.html':
        values = parse_qs(parts.query.lower()).get('product_no', [])
        return values[0] if len(values) == 1 and re.fullmatch('[0-9]+', values[0]) else None
    match = re.fullmatch(r'/product/[^/]+/([0-9]+)(?:/.*)?', parts.path, re.I)
    return match[1] if match else None


def page(ctx, url):
    for attempt in range(3):
        ctx.checkpoint()
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'ko-KR,ko;q=0.9'})
            with build_opener().open(request, timeout=15) as response:
                if urlsplit(response.geturl()).netloc.lower() not in HOSTS:
                    raise ProductError('공식몰 외부로 이동한 페이지입니다.')
                source = response.read(6_000_001)
                if len(source) > 6_000_000:
                    raise ProductError('공식몰 페이지 크기 초과')
            ctx.checkpoint()
            return BeautifulSoup(source.decode('utf-8-sig', errors='replace'), 'html.parser')
        except HTTPError as exc:
            exc.close()
            if exc.code < 500 or attempt == 2:
                raise ProductError(f'비씨비지 공식몰 HTTP {exc.code} · {url}') from exc
        except (OSError, HTTPException) as exc:
            if attempt == 2:
                raise ProductError(f'공식몰 연결 실패 · {url} · {exc}') from exc
        time.sleep(.3 * (attempt + 1))


def title_model(title):
    # A color belongs to the model in the official title, not to the raw
    # input. In particular, an unsuffixed style can itself end in digits.
    stem, _, full = title.rstrip('★').strip().rpartition(' ')
    full = full.upper()
    if len(full) > 2 and re.fullmatch('[0-9]{2}', full[-2:]):
        return stem, full[:-2], full[-2:]
    return stem, full, ''


def search(ctx, keyword):
    # Search before deciding whether this is a style or a full model.
    # A partial string match in another style is not sufficient.
    pending, visited, hits = [1], set(), {}
    while pending:
        number = pending.pop(0)
        if number in visited:
            continue
        if len(visited) >= 30:
            raise ProductError('공식 검색 페이지 수 초과 · ' + keyword)
        visited.add(number)
        ctx.stage(f'비씨비지 {keyword} 검색 · {number}페이지')
        params = {'keyword': keyword}
        if number > 1:
            params['page'] = number
        doc = page(ctx, SITE + '/product/search.html?' + urlencode(params))
        cards = doc.select('.xans-search-result .prdList > li[id^="anchorBoxId_"]')
        if not cards and not doc.select_one('.noData'):
            raise ProductError('비씨비지 검색 목록을 확인할 수 없습니다. · ' + keyword)
        for card in cards:
            link = card.select_one('.name a[href]')
            if not link:
                continue
            _, base, color = title_model(text(link))
            if keyword not in (base, base + color):
                continue
            product_id = product_number(urljoin(SITE, link['href']))
            if product_id and card['id'] == 'anchorBoxId_' + product_id:
                hits[product_id] = base + color
        for link in doc.select('.xans-search-paging a[href]'):
            query = parse_qs(urlsplit(link['href']).query)
            other = query.get('page', [''])[0]
            if query.get('keyword', [''])[0].upper() == keyword and re.fullmatch('[1-9][0-9]*', other):
                if int(other) not in visited and int(other) not in pending:
                    pending.append(int(other))
    return hits


def resolve(ctx):
    value = str(ctx.product_code).strip()
    if re.fullmatch(LINK, value, re.I):
        # Reconstruct from a numeric ID; never request an arbitrary pasted URL.
        number = product_number(value)
        if number:
            return {number: None}
    if not value:
        raise ProductError('품번이 비어 있습니다.')
    if '://' in value or value.startswith('//'):
        raise ProductError('비씨비지 공식 상품 링크를 확인하세요.')
    raw = value.upper()
    # Accept the existing color shortcuts without imposing a style pattern.
    keyword = re.sub(r'(?<=\S)[_-](?=[0-9]{2}$)', '', raw)
    hits = search(ctx, keyword)
    if not hits and keyword != raw:
        hits = search(ctx, raw)
    if not hits:
        raise ProductError('비씨비지 공식몰 검색 결과에 일치하는 품번 또는 색상이 없습니다. · ' + raw)
    return hits


def field(doc, label):
    return text(doc.select_one(f'.xans-product-detaildesign li[rel="{label}"] .title + span'))


def identity(doc, number, expected):
    meta = doc.select_one('meta[property="product:productId"]')
    if not meta or meta.get('content') != number:
        raise ProductError('상세 상품번호를 확인할 수 없습니다. · ' + number)
    brand = field(doc, '브랜드')
    title = field(doc, '상품명') or text(doc.select_one('.headingArea h1'))
    stem, base, color_code = title_model(title)
    codes = [field(doc, key).upper().rstrip('★').strip() for key in ('모델번호', '자체상품코드')]
    if not base or not any(codes):
        raise ProductError('공식 상품명과 모델번호 확인 실패 · ' + title)
    full = base + color_code
    if (expected and full != expected) or any(value and value != full for value in codes):
        raise ProductError(f'검색 품번과 상품명 또는 공식 모델번호 불일치 · {expected or number} / {full}')
    # The manufacturer is sometimes literally "COLOR". The official title
    # identifies the color, including compound names such as LIGHT M GRAY.
    parts = re.split(r'\s+[-–]\s+', stem)
    if len(parts) < 2 or not parts[-1].strip():
        raise ProductError('공식 상품명에서 색상명 확인 실패 · ' + title)
    color = parts[-1].strip()
    name = re.sub(r'^\[\s*\d{2}(?:SP|SU|FA|FW|WT|SS|AW)\s*\]\s*', '', ' - '.join(parts[:-1]), flags=re.I)
    name = clean_product_name(name, [brand, 'BCBG', '비씨비지'], [full, base])
    if not name:
        raise ProductError('공식 상품명 누락 · ' + full)
    return {'product_code': base, 'product_name': name, 'color': color, 'color_name': color,
            'color_code': color_code, 'product_url': product_url(number), '원본 상품명': title}


def option_rows(doc):
    for script in doc.select('script:not([src])'):
        match = re.search(r"\bvar\s+option_stock_data\s*=\s*'((?:\\.|[^'\\])*)'", script.get_text())
        if not match:
            continue
        try:
            rows = json.loads(json.loads('"' + match[1] + '"'))
        except ValueError:
            continue
        if isinstance(rows, dict):
            return [row for row in rows.values() if isinstance(row, dict)]
    return []


def sizes(doc, number, rows):
    values = []
    for select in doc.select('.xans-product-option select[option_title]'):
        if select.get('option_product_no', number) != number or select['option_title'].strip().upper() not in ('사이즈', 'SIZE'):
            continue
        for opt in select.select('option[value]'):
            if opt['value'].strip() not in ('', '*', '**'):
                values.append(text(opt) or opt['value'])
    for row in rows:
        if str(row.get('option_name')).upper() in ('사이즈', 'SIZE') and row.get('option_value'):
            values.append(str(row['option_value']))
    values = [re.sub(r'\s*\[(?:품절|일시품절|SOLD\s*OUT)\]\s*$', '', v.strip(), flags=re.I) for v in values]
    return ','.join(dict.fromkeys(v for v in values if v))


def category(doc):
    brand = field(doc, '브랜드').upper()
    names = [text(node) for node in doc.select('.xans-product-headcategory ol li a')]
    return ' > '.join(name for name in dict.fromkeys(names) if name and name.upper() != brand and not CATEGORY_BRAND.fullmatch(name)
                      and not re.search(r'쿠폰|COUPON|%|^(?:미드시즌 스타일링|홈|전체|전체보기|신상품|BEST|NEW|OUTLET|OUT OF STOCK|품절|기획전)$', name, re.I))


def optional_fields(ctx, doc, number, row):
    rows = option_rows(doc) if ctx.enabled('size') or ctx.enabled('price') else []
    if ctx.enabled('size'):
        row['size'] = sizes(doc, number, rows)
        if not row['size']:
            ctx.log('사이즈 옵션을 확인하지 못해 빈칸으로 저장합니다.', 'WARNING')
    if ctx.enabled('price'):
        currency = doc.select_one('meta[property="product:price:currency"]')
        price = amount(text(doc.select_one('#span_product_price_text')) or field(doc, '판매가'))
        prices = {amount(item.get('option_price')) for item in rows} - {None}
        if currency and currency.get('content') != 'KRW':
            price = None
        elif len(prices) > 1:
            price = None
        row['price'] = price
        if not price:
            ctx.log('사이즈별 판매가 차이 또는 원화 판매가 미확인 · 판매가 빈칸', 'WARNING')
    collect_regular_price(ctx, row, doc, 'cafe24')
    if ctx.enabled('category'):
        row['category'] = category(doc)
        if not row['category']:
            ctx.log('공식 분류 경로에 상품 카테고리가 없어 빈칸으로 저장합니다.', 'WARNING')


def public_url(raw):
    url = urlsplit(urljoin(SITE, raw.strip()))
    if url.scheme not in ('http', 'https') or url.netloc.lower() not in IMAGE_HOSTS:
        return ''
    value = quote(url._replace(scheme='https', fragment='').geturl(), safe=':/%?=&+~-_.')
    return value if len(value) <= 200 else ''


def image_candidates(doc, full, detail=False):
    if detail:
        nodes = doc.select('#detail2804jds img, #prdDetail img')
    else:
        # The /small/ swatch shows the fabric, not the product. The first
        # og:image is a shared store logo. Only /big/ and gallery shots qualify.
        nodes = doc.select('meta[property="og:image"], .xans-product-addimage img')
    result = []
    for node in nodes:
        for key in ('content', 'ec-data-src', 'data-src', 'data-original', 'src'):
            raw = node.get(key)
            if not raw or raw.startswith('data:'):
                continue
            url = public_url(raw)
            if not url:
                continue
            path = unquote(urlsplit(url).path)
            filename = path.rsplit('/', 1)[-1]
            if detail:
                if not re.fullmatch(re.escape(full) + r'(?:[-_][0-9]+)?\.(?:jpe?g|png|webp)', filename, re.I):
                    continue
            elif not re.fullmatch(r'/web/product/(?:big|extra/(?:big|small|medium))/[\w/-]+\.(?:jpe?g|png|webp)', path, re.I):
                continue
            label = filename + ' ' + (node.get('alt') or '')
            if re.search(r'배너|쿠폰|배송|공지|교환|반품|banner|shipping|notice|coupon', label, re.I):
                continue
            if not detail and re.search(r'사이즈|실측|고시|콜라주|size.?chart|size.?guide|collage', label, re.I):
                continue
            if url not in result:
                result.append(url)
            break
    if not detail:
        result.sort(key=lambda u: '/web/product/big/' not in u)
    return result


def checked(ctx, url, full, detail=False):
    try:
        result = check_public_image(url, timeout=15, max_bytes=40_000_000 if detail else 10_000_000,
                                    retries=1, checkpoint=ctx.checkpoint, tls_compatibility=True)
        if result['status'] != 'accessible' or not public_url(result['final_url']):
            reason = ', '.join(result['reasons']) or '공식 이미지 주소 확인 실패'
            ctx.log(f'{full} 이미지 제외 · {reason} · {url}', 'WARNING')
            return None
        if detail:
            if result['format'] not in ('JPEG', 'PNG', 'WEBP'):
                ctx.log(f'{full} 지원하지 않는 상세 이미지 · {url}', 'WARNING')
                return None
            return url
        validation = validate_gallery_image(
            result['data'], role='product_shot', mapping_verified=True, single_shot_verified=True,
            mapping_evidence=full + ' 공식 모델번호 및 상품명과 일치한 단일 색상 페이지',
            content_evidence='상품 대표 원본 또는 추가 갤러리 · 원단 견본, 상세 본문, 공지, 사이즈표 제외')
        if not validation['passed']:
            ctx.log(full + ' 갤러리 제외 · ' + ', '.join(validation['reasons']) + ' · ' + url, 'WARNING')
            return None
        return {'url': url, 'validation': validation, 'digest': hashlib.sha256(result['data']).digest()}
    except (OSError, HTTPException, SyntaxError, ValueError) as exc:
        ctx.log(f'{full} 이미지 확인 실패 · {exc} · {url}', 'WARNING')
        return None


def photos(ctx, doc, row):
    full = row['product_code'] + row['color_code']
    want_main, want_extra = ctx.enabled('main_image'), ctx.enabled('additional_images')
    if want_main or want_extra:
        ctx.stage(full + ' · 색상별 대표 및 추가 사진 확인')
        urls = image_candidates(doc, full)
        accepted, seen = [], set()
        target = 6 if want_extra else 1
        with ThreadPoolExecutor(max_workers=4) as pool:
            # Check only enough candidates to fill the slots. Order comes
            # from the gallery, independent of download completion order.
            while urls and len(accepted) < target:
                n = min(4, target - len(accepted))
                batch, urls = urls[:n], urls[n:]
                for result in pool.map(lambda u: checked(ctx, u, full), batch):
                    if result and result['digest'] not in seen:
                        accepted.append(result)
                        seen.add(result['digest'])
        main, extras, warning = gallery_slots(accepted)
        if not main:
            raise ProductError(full + ' · 공개 접근 및 이미지 규격 검사를 통과한 상품 사진이 없습니다.')
        if want_main:
            row['main_image'] = main
        if want_extra:
            row['additional_images'] = ','.join(extras)
            if len(accepted) < target:
                ctx.log(warning or full + ' · 추가 사진이 부족해 마지막 유효 컷을 반복했습니다.', 'WARNING')
    if ctx.enabled('detail_page'):
        ctx.stage(full + ' · 색상별 상세 본문 확인')
        urls = image_candidates(doc, full, detail=True)
        if not urls:
            raise ProductError(full + ' · 공식 품번과 일치하는 상세 원본 이미지가 없습니다.')
        tags = []
        for url in urls:
            if not checked(ctx, url, full, detail=True):
                raise ProductError(full + ' · 상세 원본 접근 실패 · ' + url)
            tags.append('<p><img src="' + html.escape(url, quote=True) + '" alt="상품 상세정보"></p>')
        row['detail_page'] = ''.join(tags)


def crawl(ctx):
    try:
        hits = resolve(ctx)
    except ProductError as exc:
        ctx.fail_item(str(exc))
        raise
    emitted, failures = set(), {}
    for number, expected in hits.items():
        ctx.checkpoint()
        if expected in emitted:
            continue
        ctx.stage('비씨비지 상품 정보 확인 · ' + (expected or number))
        try:
            doc = page(ctx, product_url(number))
            row = identity(doc, number, expected)
            full = row['product_code'] + row['color_code']
            optional_fields(ctx, doc, number, row)
            photos(ctx, doc, row)
        except ProductError as exc:
            failures[expected or number] = str(exc)
            ctx.log(str(exc), 'WARNING')
            continue
        ctx.emit_result(row)
        emitted.add(full)
        failures.pop(full, None)
        ctx.log(f"비씨비지 {full} · {row['color_name']} 수집 완료", 'SUCCESS')
    if failures:
        message = ' / '.join(f'{key} · {reason}' for key, reason in failures.items())
        ctx.fail_item(message)
        raise ProductError(message)
