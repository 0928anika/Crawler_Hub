PORTAL_API_VERSION = 1

import gzip
import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape
from http.client import IncompleteRead
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from crawler_rules import check_public_image, clean_product_name, gallery_slots, validate_gallery_image
from regular_price import amount

SITE = 'https://www.hy-zin.com'
HOSTS = {'hy-zin.com', 'www.hy-zin.com', 'm.hy-zin.com'}
IMAGE_HOSTS = HOSTS | {'hyungji.hgodo.com', 'hyungji1.hgodo.com', 'godomall.speedycdn.net'}
STYLE = r'Y[A-Z0-9]{8}'
CODE = re.compile(f'({STYLE})(?:[_-]?([A-Z0-9]{{2}}))?')
BRANDS = {'YEZAC', '예작'}
MAX_HTML = 5_000_000
EXCLUDE = re.compile(r'/banner/|/icon/|delivery|shipping|coupon|promotion|event|exchange|배송|교환|쿠폰|사은품', re.I)


class ProductError(ValueError):
    pass


def text(node):
    return ' '.join(node.get_text(' ', strip=True).split()) if node else ''


def field(doc, key):
    node = doc.select_one(f'#frmView input[name="{key}"]')
    return node.get('value', '').strip() if node else ''


def product_number(link):
    parts = urlsplit(link)
    if (parts.scheme not in ('http', 'https') or parts.netloc.lower() not in HOSTS
            or parts.path != '/goods/goods_view.php'):
        return ''
    numbers = parse_qs(parts.query).get('goodsNo', [])
    return numbers[0] if len(numbers) == 1 and re.fullmatch('[0-9]+', numbers[0]) else ''


def page(ctx, url):
    for attempt in range(2):
        ctx.checkpoint()
        try:
            req = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Referer': SITE + '/yezac/index.php'})
            with urlopen(req, timeout=12) as response:
                if urlsplit(response.geturl()).hostname not in HOSTS:
                    raise ProductError('하이진닷컴 외부 주소로 이동했습니다.')
                data = response.read(MAX_HTML + 1)
            if data.startswith(b'\x1f\x8b') and len(data) <= MAX_HTML:
                with gzip.GzipFile(fileobj=BytesIO(data)) as stream:
                    data = stream.read(MAX_HTML + 1)
            if len(data) > MAX_HTML:
                raise ProductError('공식몰 페이지 최대 크기 초과')
            ctx.checkpoint()
            return BeautifulSoup(data.decode('utf-8-sig', 'replace'), 'html.parser')
        except HTTPError as exc:
            exc.close()
            if exc.code < 500 or attempt:
                raise ProductError(f'예작 공식몰 HTTP {exc.code} · {url}') from exc
        except (OSError, EOFError, IncompleteRead) as exc:
            if attempt:
                raise ProductError(f'공식몰 응답 확인 실패 · {url} · {exc}') from exc


def search(ctx, style):
    ctx.stage(style + ' 예작 공식몰 품번 검색')
    numbers = []
    for index in range(1, 6):
        url = SITE + '/goods/goods_search.php?' + urlencode({'keyword': style, 'page': index})
        doc = page(ctx, url)
        cards = doc.select('.goods_list_cont .item_cont')
        if not cards:
            if re.search(r'검색결과\s*0\s*개', text(doc.select_one('.search_text_result'))):
                raise ProductError('공식몰 검색 결과 없음 · ' + style)
            raise ProductError('공식몰 검색 결과 영역 확인 실패 · ' + style)
        for card in cards:
            brand = text(card.select_one('.item_brand')).upper()
            if brand and brand not in BRANDS:
                continue
            a = card.select_one('a[href*="goods_view.php?goodsNo="]')
            number = product_number(urljoin(url, a['href'])) if a else ''
            if number and number not in numbers:
                numbers.append(number)
        if not any(str(index + 1) in parse_qs(urlsplit(a['href']).query).get('page', [])
                   for a in doc.select('.pagination a[href]')):
            break
    if not numbers:
        raise ProductError('검색 결과에 예작 상품 없음 · ' + style)
    return numbers


def identity(doc, number):
    tag = doc.select_one('meta[property="og:url"]')
    if tag and product_number(urljoin(SITE, tag.get('content', ''))) != number:
        raise ProductError('공식 상품번호 불일치 · ' + number)
    head = doc.select_one('.item_detail_tit')
    if not head:
        raise ProductError('상품 상세 영역을 확인하지 못했습니다 · ' + number)
    brand = text(head.select_one('.prd_brand')).upper()
    if brand not in BRANDS or field(doc, 'brandCd') not in ('', '002'):
        raise ProductError('예작 공식 상품이 아닙니다 · ' + number)
    code = CODE.fullmatch(text(head.select_one('.prd_id')).upper())
    if not code or not code[2]:
        raise ProductError('공식 품번·색상코드 확인 실패 · ' + number)
    return code.groups()


def notice_values(doc):
    return {text(li.select_one('.infotit')): text(li.select_one('em'))
            for li in doc.select('#detail .goods_info .accordion_cont li')
            if li.select_one('.infotit') and li.select_one('em')}


def useful(value):
    return bool(value) and not re.fullmatch(r'(?:상세|상품|제품|페이지|정보|이미지|설명|참조|참고|확인|별도|표기)+',
                                           re.sub(r'[\s.]+', '', value))


def color_name(doc, number, notice):
    selected = doc.select_one('.color_select_wrap input[name="color"][checked]')
    if selected:
        if selected.get('id') and selected['id'] != 'c' + number:
            raise ProductError('선택된 색상 상품번호가 다릅니다 · ' + number)
        name = selected.get('value', '').strip()
        if name:
            return name
    name = notice.get('색상', '')
    return name if useful(name) else ''


def sizes(doc, notice):
    values = []
    for option in doc.select('#frmView select[name="optionSnoInput"] option[value]'):
        if not option['value']:
            continue
        value = option.get('alt') or text(option)
        value = re.sub(r'\s*(?:\[품절\]|\(품절\))\s*$', '', value)
        size = value.rsplit(':', 1)[-1].strip()
        if size and size not in values:
            values.append(size)
    fallback = notice.get('치수', '')
    return ','.join(values) or (fallback if useful(fallback) else '')


def category(doc, name):
    path = [text(n) for n in doc.select('.location_wrap .location_tit')
            if text(n) not in ('브랜드', '예작', '남성', '신상품', '아울렛', '온라인 단독', '')]
    if path:
        return ' > '.join(path)
    kind = re.search(r'(셔츠|팬츠|베스트|넥타이|머플러|가디건|니트|자켓|재킷|점퍼|코트|수트)$', name)
    return kind[1] if kind else ''


def product_row(ctx, doc, number, style, code, url):
    raw = text(doc.select_one('.item_detail_tit .prd_name h3'))
    notice = notice_values(doc)
    color = color_name(doc, number, notice)
    if not color:
        ctx.log(style + code + ' · 한글 색상명 미확인, 공식 색상코드만 사용합니다.', 'WARNING')
    name = re.sub(r'^\s*\[[^\]]*PICK\]\s*', '', raw, flags=re.I)
    name = clean_product_name(name, ['예작', 'YEZAC'], [style, style + code])
    if color and name.endswith(' ' + color):
        name = name[:-len(color)].strip()
    if not name:
        raise ProductError('공식 상품명 확인 실패 · ' + style + code)
    row = dict(product_code=style, product_name=name, product_url=url, color=color or code,
               color_name=color, color_code=code, **{'원본 상품명': raw})
    if ctx.enabled('size'):
        row['size'] = sizes(doc, notice)
    if ctx.enabled('price'):
        row['price'] = amount(field(doc, 'set_goods_price'))
        if row['price'] is None:
            ctx.log('공식 판매가 미표시 · 판매가를 비워 둡니다.', 'WARNING')
    if ctx.enabled('regular_price'):
        row['regular_price'] = amount(field(doc, 'set_goods_fixedPrice'))
        if row['regular_price'] is None:
            ctx.log('별도 정상가 미표시 · 정상가를 비워 둡니다.', 'WARNING')
    if ctx.enabled('category'):
        row['category'] = category(doc, name)
    if any(ctx.enabled(key) for key in ('main_image', 'additional_images', 'detail_page')):
        pictures(ctx, doc, row, notice)
    return row


def image_urls(doc, selector, full):
    urls = []
    for node in doc.select(selector):
        raw = node.get('data-lazy') or node.get('data-src') or node.get('src')
        if not raw:
            continue
        parts = urlsplit(urljoin(SITE, raw.strip()))
        path = unquote(parts.path)
        if (parts.scheme not in ('http', 'https') or parts.netloc.lower() not in IMAGE_HOSTS
                or EXCLUDE.search(path + ' ' + node.get('alt', ''))):
            continue
        # 구형 파일은 YJESUS534_BL_B, 신형은 YJFWUA755NY_B와 같은 형식이다.
        codes = re.findall(r'(?:^|/)(' + STYLE + r')[_-]?([A-Z0-9]{2})(?=[_./])', path.upper())
        if any(style + color != full for style, color in codes):
            continue
        url = parts._replace(scheme='https', path=quote(parts.path, safe='/%._~-'), fragment='').geturl()
        if len(url) <= 200 and ',' not in url and url not in urls:
            urls.append(url)
    return urls


def detail_html(ctx, body, charts, notice):
    def tag(src, alt):
        return f'<img src="{escape(src, quote=True)}" alt="{alt}" style="display:block;margin:auto;max-width:100%;height:auto">'
    html = ''.join(tag(u, '상품 사진') for u in body)
    if charts:
        html += '<h3>사이즈표</h3>' + ''.join(tag(u, '사이즈표') for u in charts)
    else:
        ctx.log('상품별 공식 사이즈표 미확인 · 별도 표를 만들지 않습니다.', 'WARNING')
    if any(useful(value) for value in notice.values()):
        rows = ''.join('<tr><th style="border:1px solid #ddd;padding:8px;background:#f5f5f5">'
                       + escape(key) + '</th><td style="border:1px solid #ddd;padding:8px">'
                       + escape(value) + '</td></tr>' for key, value in notice.items() if key and value)
        html += '<h3>상품정보고시</h3><table style="border-collapse:collapse;width:100%">' + rows + '</table>'
    else:
        ctx.log('공식 상품정보고시에 구체적인 값이 없어 고시 표를 생략합니다.', 'WARNING')
    return html


def pictures(ctx, doc, row, notice):
    full = row['product_code'] + row['color_code']
    ctx.stage(full + ' 상품 이미지 확인')
    want_gallery = ctx.enabled('main_image') or ctx.enabled('additional_images')
    want_detail = ctx.enabled('detail_page')
    gallery = image_urls(doc, '.item_photo_info_sec .img_photo_big img', full) if want_gallery else []
    body = image_urls(doc, '#detail .image-manual img, #detail .txt-manual img', full) if want_detail else []
    charts = image_urls(doc, '#detail .goods_size img', full) if want_detail else []
    if want_detail and not body:
        body = gallery or image_urls(doc, '.item_photo_info_sec .img_photo_big img', full)
    urls = list(dict.fromkeys(gallery + body + charts))

    def check(url):
        result = check_public_image(url, max_bytes=10_000_000, retries=1, timeout=9,
                                    checkpoint=ctx.checkpoint, tls_compatibility=True)
        if result['status'] != 'accessible':
            return None, None, ' / '.join(result['reasons'])
        if min(result['width'], result['height']) <= 2:
            return None, None, '빈 이미지'
        validation = None
        if url in gallery and url not in charts:
            validation = validate_gallery_image(
                result['data'], role='product_shot', mapping_verified=True, single_shot_verified=True,
                mapping_evidence=full + ' 공식 품번의 개별 색상 상품',
                content_evidence='공식 상품 갤러리 · 사이즈표, 배너, 추천상품 영역 제외')
        return hashlib.sha256(result['data']).digest(), validation, ''

    candidates, seen, available = [], set(), {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url, (digest, validation, problem) in zip(urls, pool.map(check, urls)):
            ctx.checkpoint()
            if not digest:
                ctx.log(f'{full} 이미지 제외 · {problem} · {url}', 'WARNING')
                continue
            available[url] = digest
            if validation and not validation['passed']:
                ctx.log(f'{full} 갤러리 제외 · ' + ' / '.join(validation['reasons']), 'WARNING')
            elif validation and digest not in seen:
                seen.add(digest)
                candidates.append({'url': url, 'validation': validation})
    if want_gallery:
        main, extra, warning = gallery_slots(candidates)
        if warning:
            ctx.log(full + ' · ' + warning, 'WARNING')
        if not main:
            ctx.fail_item(full + ' · 규격을 통과한 공식 상품 사진 없음')
        if ctx.enabled('main_image'):
            row['main_image'] = main or ''
        if ctx.enabled('additional_images'):
            row['additional_images'] = ','.join(extra)
    if want_detail:
        photos = [u for u in body if u in available and u not in charts]
        if not photos:
            ctx.fail_item(full + ' · 상세페이지 본문 이미지 확인 실패')
        row['detail_page'] = detail_html(ctx, photos, [u for u in charts if u in available], notice)


def crawl(ctx):
    query = ctx.product_code.strip()
    number = product_number(query)
    style = requested = None
    if number:
        numbers = [number]
    else:
        match = CODE.fullmatch(query.upper())
        if not match:
            ctx.fail_item('예작 품번 또는 공식 상품 링크를 확인해 주세요. 예시 YJFWUA755, YJFWUA755NY')
            return
        style, requested = match.groups()
        try:
            numbers = search(ctx, style)
        except ProductError as exc:
            ctx.fail_item(str(exc))
            return

    emitted = set()
    errors = []
    for number in numbers:
        ctx.checkpoint()
        url = SITE + '/goods/goods_view.php?goodsNo=' + number
        try:
            doc = page(ctx, url)
            base, color = identity(doc, number)
            if style and base != style:
                continue
            if style and not requested:
                # 일부 검색 결과에서 빠지는 색상은 공식 색상 선택기의 연결을 따라가 재검증한다.
                for radio in doc.select('.color_select_wrap input[name="color"][id]'):
                    target = re.fullmatch(r'c([0-9]+)', radio['id'])
                    if target and target[1] not in numbers and len(numbers) < 40:
                        numbers.append(target[1])
            if (requested and requested != color) or color in emitted:
                continue
            row = product_row(ctx, doc, number, base, color, url)
        except ProductError as exc:
            errors.append(str(exc))
            continue
        ctx.emit_result(row)
        emitted.add(color)
        if requested:
            break
    if errors and not (requested and emitted):
        ctx.fail_item(' / '.join(errors))
    elif not emitted:
        ctx.fail_item(('해당 품번의 공식 색상코드 없음 · ' if requested else '일치하는 예작 품번 없음 · ') + query)
