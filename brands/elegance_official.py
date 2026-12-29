PORTAL_API_VERSION = 1

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from crawler_rules import check_public_image, clean_product_name, gallery_slots, validate_gallery_image
from regular_price import amount, extract_regular_price

SITE = 'https://www.elegancehandbag.com'
STORES = {'www.elegancehandbag.com', 'elegancehandbag.com', 'www.elegance-paris.co.kr',
          'elegance-paris.co.kr', 'm.elegancehandbag.com', 'm.elegance-paris.co.kr'}
IMAGE_HOSTS = STORES | {'daum34.speedgabia.com', 'daum3422.cafe24.com'}
STYLE = r'[A-Z]{4}\d{2}[A-Z0-9]'
MODEL = re.compile(r'(?<![A-Z0-9])(' + STYLE + r')[-_]?([A-Z])(?![A-Z0-9])', re.I)
BANNER = re.compile(r'/etc/|(?:^|/)(?:ppl|intro|new_pack)\.|delivery|shipping|exchange|return_|'
                    r'notice|banner|coupon|event|promotion|배송|반품|교환|쿠폰|사은품|공지', re.I)
# 2026-12-22 https://marketplace.coupang.com/mba/listing 및 공통 갤러리 검사 기준
GALLERY_LIMIT = 10_000_000


class ProductError(ValueError):
    pass


def text(node):
    return ' '.join(node.stripped_strings) if node else ''


def meta(doc, key):
    node = doc.select_one(f'meta[property="{key}"]')
    return node.get('content', '').strip() if node else ''


def page(ctx, url):
    for attempt in range(2):
        ctx.checkpoint()
        try:
            req = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Referer': SITE + '/'})
            with urlopen(req, timeout=12) as response:
                if urlsplit(response.geturl()).hostname not in STORES:
                    raise ProductError('엘레강스 공식몰 외부로 이동했습니다.')
                data = response.read(5_000_001)
            if len(data) > 5_000_000:
                raise ProductError('엘레강스 페이지 용량 초과')
            ctx.checkpoint()
            return BeautifulSoup(data.decode('utf-8', 'replace'), 'html.parser')
        except HTTPError as exc:
            exc.close()
            if attempt or exc.code < 500:
                raise ProductError(f'공식몰 HTTP {exc.code} · {url}') from exc
        except (OSError, IncompleteRead) as exc:
            if attempt:
                raise ProductError(f'공식몰 통신 실패 · {exc}') from exc


def product_number(link):
    parts = urlsplit(link)
    if parts.scheme not in ('http', 'https') or parts.hostname not in STORES:
        return ''
    if parts.path == '/product/detail.html':
        number = parse_qs(parts.query).get('product_no', [''])[0]
        return number if re.fullmatch(r'[0-9]+', number) else ''
    match = re.match(r'/product/(?:[^/]+/)?([0-9]+)(?:/|$)', parts.path)
    return match[1] if match else ''


def targets(ctx):
    query = ctx.product_code.strip()
    if query.lower().startswith(('https://', 'http://')):
        number = product_number(query)
        if not number:
            raise ProductError('엘레강스 공식 상품 상세 링크를 확인해 주세요.')
        return {number: ''}
    match = re.fullmatch('(' + STYLE + r')(?:[_-]?([A-Z]))?', query.upper())
    if not match:
        raise ProductError('품번 형식 확인 필요 · 예시 JTFH020, JTFH020A, JTFH020_A')
    base, color = match.groups()
    ctx.stage(base + ' 공식몰 품번 검색')
    found = {}
    for index in range(1, 5):
        params = urlencode({'keyword': base, 'page': index})
        doc = page(ctx, SITE + '/product/search.html?' + params)
        cards = doc.select('.xans-search-result li[id^="anchorBoxId_"]')
        if not cards:
            if text(doc.select_one('.searchResult .record strong')) == '0':
                raise ProductError('공식몰 검색 결과 없음 · ' + base)
            raise ProductError('공식몰 검색 결과 영역 확인 실패 · ' + base)
        for card in cards:
            anchor = card.select_one('.name a[href]')
            code = MODEL.search(text(anchor))
            if not code or code[1].upper() != base or (color and code[2].upper() != color):
                continue
            number = product_number(urljoin(SITE, anchor['href']))
            if not number or card['id'] != 'anchorBoxId_' + number:
                raise ProductError('검색 결과 상품 링크 확인 실패 · ' + text(anchor))
            found[number] = base + code[2].upper()
        if not any(str(index + 1) in parse_qs(urlsplit(a['href']).query).get('page', [])
                   for a in doc.select('.xans-search-paging a[href]')):
            break
    if not found:
        raise ProductError('일치하는 공식 품번·색상코드 없음 · ' + query)
    return found


def identity(doc, number, expected):
    if meta(doc, 'product:productId') != number:
        raise ProductError('상세페이지 상품번호 불일치 · ' + number)
    title = text(doc.select_one('.xans-product-detail .headingArea h1'))
    title_model = MODEL.search(title)
    options = {}
    labels = set()
    for node in doc.select('select[option_title="모델명"] option, select[option_title="색상"] option'):
        if node.get('value') in ('*', '**'):
            continue
        label = re.sub(r'\s*(?:\[품절\]|\(품절\))\s*$', '', text(node))
        model = MODEL.match(label)
        if model:
            options[''.join(model.groups()).upper()] = label[model.end():].strip(' _-')
        elif label:
            labels.add(label)
    if len(options) + len(labels) > 1:
        raise ProductError('복수 모델명으로 갤러리 색상 확인 필요 · ' + number)
    title_code = ''.join(title_model.groups()).upper() if title_model else ''
    full = next(iter(options), title_code)
    if not full or (expected and full != expected) or (title_code and full != title_code):
        raise ProductError('공식 상품명·모델명 품번 불일치 · ' + (expected or number))
    name = re.sub(r'^\s*\[[^\]]*(?:PICK|세일|증정)[^\]]*\]\s*', '', title, flags=re.I)
    name = clean_product_name(name, ['엘레강스 파리', '엘레강스', 'Elegance Paris', 'Elégance Paris'],
                              [title_model[0] if title_model else full, full[:-1]])
    if not name:
        raise ProductError('공식 상품명 확인 실패 · ' + full)
    plain_color = next(iter(labels), '') if doc.select_one('select[option_title="색상"]') else ''
    return full, name, options.get(full, plain_color)


def prices(ctx, doc, row):
    if not (ctx.enabled('price') or ctx.enabled('regular_price')):
        return
    original = amount(meta(doc, 'product:price:amount')) or amount(text(doc.select_one('#span_product_price_text')))
    sale = amount(meta(doc, 'product:sale_price:amount'))
    if not sale:
        node = doc.select_one('#span_product_price_sale')
        if node:
            sale = amount(node.find(string=True, recursive=False))
    if ctx.enabled('price'):
        row['price'] = sale or original
        if not row['price']:
            ctx.log('공식 판매가를 확인하지 못했습니다.', 'WARNING')
    if ctx.enabled('regular_price'):
        regular = extract_regular_price(doc, 'cafe24')
        if not regular and sale and original and sale < original:
            regular = original
        row['regular_price'] = regular
        if not regular:
            ctx.log('별도 정상가가 없어 정상가를 비워 둡니다.', 'WARNING')


def category(doc, name):
    # 기본 분류가 ALL 또는 시즌 행사인 상품은 상품명에 명시된 종류만 사용한다.
    path = [text(a) for a in doc.select('.path li a') if text(a) and text(a) != '홈']
    if path and path[0].lower() == 'shop' and len(path) > 1:
        return ' > '.join(path[1:])
    kind = re.search(r'(?:^|\s)([가-힣]*(?:백|지갑|파우치|키링|백팩|벨트|스카프|스트랩))$', name)
    return kind[1] if kind else ''


def gif_path(path):
    return unquote(path).lower().endswith('.gif')


def image_url(raw):
    if not raw:
        return ''
    parts = urlsplit(urljoin(SITE, raw.strip()))
    if (parts.scheme not in ('https', 'http') or parts.netloc.lower() not in IMAGE_HOSTS
            or BANNER.search(unquote(parts.path)) or gif_path(parts.path)):
        return ''
    path = quote(parts.path, safe='/%._~-')
    url = parts._replace(scheme='https', path=path, fragment='').geturl()
    return url if len(url) <= 200 and ',' not in url else ''


def image_sources(doc, selector, full, gallery=False):
    urls = {}
    nodes = doc.select(selector)
    if gallery and not nodes:
        nodes = doc.select('meta[property="og:image"]')
    for node in nodes:
        src = image_url(node.get('data-src') or node.get('ec-data-src') or node.get('src') or node.get('content'))
        if not src:
            continue
        path = unquote(urlsplit(src).path)
        hint = path + ' ' + node.get('alt', '')
        if BANNER.search(hint):
            continue
        if gallery:
            if re.search(r'size|guide|measure|chart|collage|/info\.|사이즈|실측|고시|콜라주', hint, re.I):
                continue
        # 같은 품번의 다른 색상 이미지가 포함된 경우에도 현재 색상의 사진만 남긴다.
        if any(''.join(m.groups()).upper() != full for m in MODEL.finditer(path)):
            continue
        urls[src] = None
    return list(urls)


def pictures(ctx, doc, full, row):
    gallery = []
    body = []
    wants_gallery = ctx.enabled('main_image') or ctx.enabled('additional_images')
    if wants_gallery:
        gallery = image_sources(doc, '.xans-product-addimage img', full, gallery=True)
    if ctx.enabled('detail_page'):
        body = image_sources(doc, '.xans-product-additional.cont img, #prdDetail img', full)
    ctx.stage(full + ' 상품 사진 및 본문 확인')
    candidates, available, seen = [], set(), set()

    def check(url):
        # 긴 상세 이미지는 갤러리의 비율이나 파일 크기 제한을 적용하지 않는다.
        result = check_public_image(url, timeout=9, retries=1, checkpoint=ctx.checkpoint,
                                    max_bytes=GALLERY_LIMIT if url in gallery else 24_000_000,
                                    tls_compatibility=True)
        if result['status'] != 'accessible':
            return None, '', ' / '.join(result['reasons'])
        # A CDN can return a GIF through an extensionless URL or a redirect.
        if result.get('format') == 'GIF' or gif_path(urlsplit(result.get('final_url') or url).path):
            return None, '', 'GIF 이미지'
        validation = None
        if url in gallery:
            validation = validate_gallery_image(
                result['data'], role='product_shot', mapping_verified=True, single_shot_verified=True,
                mapping_evidence=full + ' 단일 모델 상품 페이지',
                content_evidence='공식 상품 갤러리 · 사이즈표와 공통 안내 제외')
        if min(result['width'], result['height']) <= 2:
            return None, '', '빈 이미지'
        return validation, hashlib.sha256(result['data']).digest(), ''

    urls = list(dict.fromkeys(gallery + body))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url, (validation, digest, error) in zip(urls, pool.map(check, urls)):
            ctx.checkpoint()
            if error:
                if error != '빈 이미지':
                    ctx.log(f'{full} 이미지 제외 · {url} · {error}', 'WARNING')
                continue
            available.add(url)
            if validation and not validation['passed']:
                ctx.log(f'{full} 갤러리 제외 · {url} · ' + ' / '.join(validation['reasons']), 'WARNING')
            elif validation and digest not in seen:
                seen.add(digest)
                candidates.append(dict(url=url, validation=validation))
    if wants_gallery:
        main, extra, warning = gallery_slots(candidates)
        if warning:
            ctx.log(full + ' · ' + warning, 'WARNING')
        if ctx.enabled('main_image'):
            row['main_image'] = main or ''
        if ctx.enabled('additional_images'):
            row['additional_images'] = ','.join(extra)
        if not main:
            ctx.fail_item(full + ' · 규격을 통과한 상품 사진이 없습니다.')
    if ctx.enabled('detail_page'):
        details = [url for url in body if url in available]
        info = [url for url in details if re.search(r'/info\.', url, re.I)]
        if not info:
            ctx.log(full + ' · 실측·상품정보 이미지를 확인하지 못했습니다.', 'WARNING')
        if len(details) == len(info):
            ctx.fail_item(full + ' · 상세페이지 상품 본문 이미지 확인 실패')
        row['detail_page'] = '<div style="text-align:center">' + ''.join(
            f'<img src="{escape(src, quote=True)}" style="display:block;max-width:100%;height:auto;margin:auto" alt="">'
            for src in details) + '</div>' if details else ''


def crawl(ctx):
    try:
        products = targets(ctx)
    except ProductError as exc:
        ctx.fail_item(str(exc))
        return
    seen = set()
    for number, expected in products.items():
        ctx.checkpoint()
        if expected in seen:
            continue
        ctx.stage((expected or number) + ' 공식 상품 확인')
        url = SITE + '/product/detail.html?product_no=' + number
        try:
            doc = page(ctx, url)
            full, name, color = identity(doc, number, expected)
        except ProductError as exc:
            ctx.fail_item(str(exc))
            continue
        if not color:
            ctx.log(full + ' · 한글 색상명 미확인, 공식 색상코드만 사용합니다.', 'WARNING')
        row = dict(product_code=full[:-1], product_name=name, color=color or full[-1],
                   color_name=color, color_code=full[-1], product_url=url)
        prices(ctx, doc, row)
        if ctx.enabled('category'):
            row['category'] = category(doc, name)
        if any(ctx.enabled(key) for key in ('main_image', 'additional_images', 'detail_page')):
            pictures(ctx, doc, full, row)
        ctx.emit_result(row)
        seen.add(full)
