"""지센 공식몰. 색상별 상품 페이지의 자체상품코드가 사진 연결 기준이다."""
import hashlib
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from crawler_rules import check_public_image, clean_product_name, validate_gallery_image
from detail_information import table_markup
from regular_price import collect_regular_price

PORTAL_API_VERSION = 1
SITE = 'https://zishen.com'
SHOP = {'zishen.com', 'www.zishen.com', 'm.zishen.com'}
CODE = re.compile(r'([A-Z0-9]+)_([A-Z0-9]+)')
IMAGE_HOSTS = SHOP | {'image.wivismall.com', 'image.wivis.com'}
COMMON = re.compile(r'notice|banner|shipping|delivery|return|coupon|copyright|brand_s\d+|/washimages/|배송|교환|반품|공지', re.I)


class ProductError(Exception):
    pass


def text(node):
    return ' '.join(node.stripped_strings) if node else ''


def product_url(number):
    return SITE + '/product/detail.html?product_no=' + number


def product_no(url):
    parts = urlsplit(urljoin(SITE, url))
    if parts.hostname not in SHOP or not parts.path.startswith('/product/'):
        return ''
    number = parse_qs(parts.query).get('product_no', [''])[0]
    if not number:
        match = re.match(r'/product/[^/]+/(\d+)(?:/|$)', parts.path)
        number = match[1] if match else ''
    return number if re.fullmatch('[0-9]+', number) else ''


def page(ctx, url):
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=12) as response:
                if urlsplit(response.geturl()).hostname not in SHOP:
                    raise ProductError('지센 상품 페이지 외부로 이동했습니다.')
                raw = response.read(6_000_001)
            if len(raw) > 6_000_000:
                raise ProductError('상품 페이지 응답 용량 초과')
            return BeautifulSoup(raw.decode('utf-8', 'replace'), 'html.parser')
        except OSError as exc:
            if attempt or (isinstance(exc, HTTPError) and exc.code < 500):
                raise ProductError(f'지센 통신 실패 · {url} · {exc}') from exc


def search(ctx, base, wanted):
    # Use only search cards. Recommendations elsewhere on a zero-result page are unrelated.
    numbers, pending, seen = [], [1], set()
    while pending:
        n = pending.pop(0)
        if n in seen:
            continue
        seen.add(n)
        query = {'keyword': base}
        if n > 1:
            query['page'] = n
        doc = page(ctx, SITE + '/product/search.html?' + urlencode(query))
        cards = doc.select('#search-result-product [id^="anchorBoxId_"], .xans-search-result [id^="anchorBoxId_"]')
        if not cards:
            if any(re.search(r'검색\s*결과가\s*없습니다', s.get_text()) for s in doc.select('script')) or doc.select_one('.noData:not(.displaynone)'):
                break
            raise ProductError('지센 검색 응답에서 상품 목록을 확인할 수 없습니다.')
        for card in cards:
            thumb = card.select_one('img[alt]')
            hint = re.search(r'\b([A-Z0-9]+)_([A-Z0-9]+)\s*$', thumb['alt'].upper()) if thumb else None
            if hint and (hint[1] != base or (wanted and hint[2] != wanted)):
                continue
            number = card['id'].removeprefix('anchorBoxId_')
            if re.fullmatch('[0-9]+', number) and number not in numbers:
                numbers.append(number)
        for link in doc.select('.xans-search-paging a[href]'):
            value = parse_qs(urlsplit(link['href']).query).get('page', [''])[0]
            if value.isdecimal() and int(value) == n + 1:
                pending.append(n + 1)
                break
    return numbers


def option_rows(doc):
    for script in doc.find_all('script'):
        match = re.search(r"""var\s+option_stock_data\s*=\s*'(.*?)'\s*;""", script.get_text(), re.S)
        if not match:
            continue
        try:
            stock = json.loads(json.loads('"' + match[1] + '"'))
        except ValueError:
            continue
        if not isinstance(stock, dict):
            continue
        for entry in stock.values():
            if not isinstance(entry, dict) or entry.get('is_display') == 'F':
                continue
            values = entry.get('option_value_orginal') or entry.get('option_value_original')
            names = entry.get('option_name_original') or str(entry.get('option_name') or '').split('#$%')
            if isinstance(values, list) and isinstance(names, list):
                yield {str(k).strip().lower(): str(v).strip() for k, v in zip(names, values)}
        return


def option_values(doc, keys):
    for group in doc.select('.infoArea [option_title]'):
        if group['option_title'].strip().lower() in keys:
            for option in group.select('li[option_value], option[value]'):
                value = (option.get('option_value') or text(option)).strip()
                if value and option.get('value', 'ok') not in ('', '*', '**'):
                    yield value


def options(doc, code, need_size):
    colors = ('color', '색상', '컬러')
    sizes = ('size', '사이즈', '치수')
    name, found = '', []
    for row in option_rows(doc):
        value = next((row[k] for k in colors if k in row), '')
        prefix, _, label = value.partition('/')
        if prefix.strip().upper() != code:
            continue
        name = label.strip() or name
        if need_size:
            size = next((row[k] for k in sizes if k in row), '')
            if size and size not in found:
                found.append(size)
    if not name:
        for value in option_values(doc, colors):
            prefix, _, label = value.partition('/')
            if prefix.strip().upper() == code:
                name = label.strip()
                break
    if need_size and not found:
        found = list(dict.fromkeys(option_values(doc, sizes)))
    return name, ','.join(found)


def other_options(doc):
    """색상·사이즈가 아닌 선택 옵션(예: 디자인 = 기모 기본 / 기모 롱 (+4cm))."""
    found = {}
    for group in doc.select('.infoArea [option_title]'):
        title = group['option_title'].strip()
        if title and title.lower() not in ('color', '색상', '컬러', 'size', '사이즈', '치수'):
            values = list(dict.fromkeys(option_values(doc, (title.lower(),))))
            if values:
                found[title] = values
    return found


def sale_price(doc):
    for selector in ('#span_product_price_sale', 'meta[property="product:sale_price:amount"]',
                     '#span_product_price_text', 'meta[property="product:price:amount"]'):
        node = doc.select_one(selector)
        if node:
            match = re.search(r'\d[\d,]*', node.get('content') or text(node))
            if match:
                amount = int(match[0].replace(',', ''))
                if amount > 0:
                    return amount
    return None


def image_url(value):
    if not value:
        return ''
    parts = urlsplit(urljoin(SITE, value.strip()))
    host = parts.hostname or ''
    if not (host in IMAGE_HOSTS or host.endswith(('.wivismall.com', '.cafe24.com', '.poxo.com'))):
        return ''
    if parts.scheme not in ('http', 'https') or parts.username or parts.password:
        return ''
    return quote(parts._replace(fragment='').geturl(), safe=':/?&=%+._~-')


def source(node):
    for attr in ('ec-data-src', 'data-replace', 'data-original', 'data-src', 'src'):
        url = image_url(node.get(attr))
        if url:
            return url
    return ''


def gallery_urls(doc, sku):
    cover = doc.select_one('meta[property="og:image"]')
    candidates = [image_url(cover.get('content'))] if cover else []
    for tag in doc.select('.imgArea img.BigImage, .imgArea img.ThumbImage, .xans-product-addimage img'):
        url = source(tag)
        path = urlsplit(url).path
        if not url or COMMON.search(path) or re.search(r'icon|logo|size|collage|guide|/web/upload/', path, re.I):
            continue
        # Cafe24's first small image is a duplicate of og:image, with an unrelated hash.
        if '/web/product/small/' in path and any(candidates):
            continue
        file_code = re.match(r'([A-Z0-9]{8}_[A-Z0-9]{2})_', path.rsplit('/', 1)[-1].upper())
        if file_code and file_code[1] != sku:
            continue
        if url not in candidates:
            candidates.append(url)
    return [url for url in candidates if url and not COMMON.search(url) and len(url) <= 200]


def verify(ctx, url, sku):
    result = check_public_image(url, timeout=9, retries=1, checkpoint=ctx.checkpoint)
    if result['status'] != 'accessible':
        return None, ' / '.join(result.get('reasons', []))
    data = result['data']
    check = validate_gallery_image(
        data, role='product_shot', mapping_verified=True, single_shot_verified=True,
        mapping_evidence='지센 자체상품코드 ' + sku + '의 색상별 상품 페이지',
        content_evidence='공식 대표 사진 또는 해당 상품의 썸네일 갤러리에서 공통 안내와 다른 품번 제외')
    if not check['passed']:
        return None, ' / '.join(check['reasons'])
    return hashlib.sha256(data).digest(), ''


def gallery(ctx, doc, sku):
    urls = gallery_urls(doc, sku)
    photos, seen = [], set()
    want_extras = ctx.enabled('additional_images')
    if want_extras:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda u: verify(ctx, u, sku), urls))
    else:
        results = (verify(ctx, u, sku) for u in urls)
    for url, (digest, reason) in zip(urls, results):
        if not digest:
            ctx.log(f'{sku} 갤러리 제외 · {reason} · {url}', 'WARNING')
        elif digest not in seen:
            seen.add(digest)
            photos.append(url)
            if not want_extras:
                break
    if not photos:
        raise ProductError(f'{sku} 공식 상품은 있으나 사용 가능한 갤러리 이미지가 없습니다.')
    fields = {}
    if ctx.enabled('main_image'):
        fields['main_image'] = photos[0]
    if want_extras:
        # Keep every verified candidate in the raw job. The portal exports five slots.
        extras = photos[1:] or photos[:1]
        if len(photos) == 1:
            ctx.log(f'{sku} 단일 사진을 추가이미지에도 사용합니다.', 'WARNING')
        fields['additional_images'] = ','.join(extras + [extras[-1]] * max(0, 5 - len(extras)))
    return fields


def picture(url, label):
    return '<img src="' + html.escape(url, quote=True) + '" alt="' + label + '" style="display:block;width:100%;height:auto;margin:0 auto">'


def detail_html(doc):
    body = doc.select_one('#prdDetail #wivis_detail') or doc.select_one('#prdDetail')
    if not body:
        return ''
    images, charts, diagrams = [], [], []
    seen = set()
    for node in body.select('img'):
        url = source(node)
        if not url or url in seen or COMMON.search(url):
            continue
        seen.add(url)
        path = urlsplit(url).path
        if '/NEWSIZE/' in path.upper():
            diagrams.append(picture(url, '사이즈 측정 그림'))
        elif re.search(r'_SIZE(?:_?\d+)?\.', path, re.I):
            charts.append(picture(url, '사이즈 정보'))
        else:
            images.append(picture(url, '상품 상세'))
    size, notice = [], []
    for table in body.select('table'):
        value = text(table)
        if re.search(r'제품소재|제조사|제조국|품질보증|혼용률', value):
            section = notice
        elif re.search(r'사이즈|총기장|어깨너비|허리둘레', value):
            section = size
        else:
            continue
        markup = table_markup(table)
        if markup and markup not in section:
            section.append(markup)
    parts = images + charts
    if not charts and size:
        parts.extend(['<h3>사이즈 정보</h3>', *diagrams, *size])
    if notice:
        parts.extend(['<h3>상품정보고시</h3>', *notice])
    if not parts:
        return ''
    return '<div style="width:100%;max-width:860px;margin:0 auto;text-align:center">' + ''.join(parts) + '</div>'


def record_for(ctx, doc, number, sku):
    base, code = sku.split('_')
    raw_name = text(doc.select_one('.infoArea tr.product_name_css td')) or text(doc.title)
    raw_name = re.sub(r'^(?:\s*\[(?:[^\]]*PICK[^\]]*|\d{2}(?:FW|SS))\]\s*)+', '', raw_name, flags=re.I)
    name = clean_product_name(raw_name, ['지센', 'ZISHEN'], [sku, base])
    if not name:
        raise ProductError(sku + ' 공식 상품명 미확인')
    color, sizes = options(doc, code, ctx.enabled('size'))
    if not color:
        ctx.log(sku + ' 색상명 미표시 · 공식 색상코드만 사용합니다.', 'WARNING')
    record = dict(product_code=base, product_name=name, product_url=product_url(number),
                  color=color or code, color_name=color, color_code=code)
    if ctx.enabled('size'):
        record['size'] = sizes
        for title, values in other_options(doc).items():
            ctx.log(f"{sku} 색상·사이즈 외에 '{title}' 옵션이 더 있습니다(결과에는 안 들어감): " + ', '.join(values), 'WARNING')
    if ctx.enabled('price'):
        record['price'] = sale_price(doc)
    collect_regular_price(ctx, record, doc, 'cafe24')
    if ctx.enabled('category'):
        crumbs = [text(a) for a in doc.select('#pathNavigation li:not(.displaynone) a')]
        record['category'] = ' > '.join(c for c in crumbs if c and c not in ('홈', 'Home'))
    if ctx.enabled('main_image') or ctx.enabled('additional_images'):
        ctx.stage(sku + ' 색상별 갤러리 확인')
        record.update(gallery(ctx, doc, sku))
    if ctx.enabled('detail_page'):
        record['detail_page'] = detail_html(doc)
        if not record['detail_page']:
            ctx.log(sku + ' 공식 상세 본문 미확인', 'WARNING')
    return record


def crawl(ctx):
    try:
        collect(ctx)
    except ProductError as error:
        ctx.fail_item(str(error))


def collect(ctx):
    raw = ctx.product_code.strip()
    direct = raw.lower().startswith(('http://', 'https://'))
    if direct:
        number = product_no(raw)
        if not number:
            raise ProductError('지센 공식 상품 링크에서 상품 번호를 확인할 수 없습니다.')
        numbers, base, wanted = [number], '', ''
    else:
        ctx.stage('지센 공식몰 품번 검색')
        base, _, wanted = raw.upper().partition('_')
        numbers = search(ctx, base, wanted)
    emitted, errors = set(), []
    for number in numbers:
        ctx.stage('지센 상품 확인 · ' + number)
        try:
            doc = page(ctx, product_url(number))
            sku = text(doc.select_one('#detail_ma_product_code, tr.ma_product_code_css td')).upper()
            if not CODE.fullmatch(sku):
                raise ProductError(f'상품 {number} 자체상품코드 미확인')
            style, color = sku.split('_')
            if not direct and (style != base or (wanted and color != wanted)):
                continue
            if sku not in emitted:
                ctx.emit_result(record_for(ctx, doc, number, sku))
                emitted.add(sku)
        except ProductError as error:
            errors.append(str(error))
    if errors:
        raise ProductError(' / '.join(errors))
    if not emitted:
        raise ProductError('지센 공식몰 일치 상품 미조회 · ' + raw)
