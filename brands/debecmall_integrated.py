"""대백몰 전 브랜드. 상품코드로 상세를 조회하고 품번은 판매자 코드와 대조한다."""
import hashlib
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from crawler_rules import check_public_image, clean_product_name
from detail_information import meaningful, table_markup

PORTAL_API_VERSION = 1
SITE = 'https://www.debecmall.co.kr'
HOSTS = {'www.debecmall.co.kr', 'debecmall.co.kr', 'm.debecmall.co.kr'}
PRODUCT = '/api/product/'
COMMON = '/api/common/select'
BANNER = re.compile(r'배송|교환|반품|환불|매장안내|고객센터|저작권|banner|delivery|shipping|notice|copyright', re.I)
SIZE = re.compile(r'(?:\d+(?:\.\d+)?(?:cm|mm|호|인치)?|\d+XL|X{0,4}[SL]|M|F|FREE|프리|ONE\s*SIZE|단일사이즈)', re.I)


class DebecError(ValueError):
    pass


def fetch(ctx, route, **params):
    url = SITE + route + '?' + urlencode(params)
    for attempt in range(3):
        ctx.checkpoint()
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
            with urlopen(request, timeout=12) as response:
                data = response.read(8_388_609)
            break
        except (OSError, HTTPException) as exc:
            transient = not isinstance(exc, HTTPError) or exc.code in (500, 502, 503, 504)
            if not transient or attempt == 2:
                raise DebecError(f'대백몰 통신 실패 · {route} · {exc}') from exc
            time.sleep(.4 * (attempt + 1))
    if len(data) > 8_388_608:
        raise DebecError('대백몰 응답 용량 초과 · ' + route)
    try:
        response = json.loads(data.decode('utf-8-sig'))
    except ValueError as exc:
        raise DebecError('대백몰 JSON 응답 확인 실패 · ' + route) from exc
    rows = response.get('result') if isinstance(response, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise DebecError('대백몰 응답 형식 확인 실패 · ' + route)
    return rows


def clean(value):
    return ' '.join(str(value or '').split())


def normalize(value):
    return re.sub(r'\s+', '', clean(value)).upper()


def vendor(row):
    return normalize(row.get('VENDOR_PRODUCT_CODE'))


def product_link(number):
    return SITE + '/?am=prd/dm_prd_detail&Lang=kr&code=' + number


def match_rank(row, code):
    actual = vendor(row)
    if actual == code:
        return 1
    # A numbered re-listing or a separately listed component of a set.
    if code in actual.split('/') or re.fullmatch(re.escape(code) + r'(?:-\d+|\([A-Z.]{1,8}\))', actual):
        return 2
    if not actual and any(re.search(r'(?<![A-Z0-9])' + re.escape(code) + r'(?![A-Z0-9])',
                                    clean(row.get(key)).upper()) for key in ('LONG_LABEL', 'PRODUCT_NAME')):
        return 3
    return 0


def search(ctx, code):
    matches = {}
    seen = 0
    for page in range(1, 51):
        results = fetch(ctx, PRODUCT + 'searchProductPage', q=code, sort='undefined',
                        startMoney='', endMoney='', PAGENUM=page, PAGESIZE=20, c='')
        if not results:
            break
        seen += len(results)
        for row in results:
            rank = match_rank(row, code)
            number = clean(row.get('PRODUCT_CODE'))
            if rank and number.isdecimal():
                matches[number] = rank
        total = clean(results[0].get('TOTALCNT'))
        if (total.isdecimal() and seen >= int(total)) or (not total and len(results) < 20):
            break
    else:
        raise DebecError('검색 결과가 너무 많습니다. 대백몰 상품코드를 입력해 주세요.')
    if not matches:
        if seen:
            raise DebecError('검색 결과는 있으나 일치하는 판매자 품번이 없습니다 · ' + code)
        raise DebecError('대백몰 상품코드·품번 조회 결과 없음 · ' + code)
    return sorted(matches, key=matches.get)


def detail(ctx, number):
    rows = fetch(ctx, PRODUCT + 'prdDetail', productCode=number)
    if not rows:
        return None
    if len(rows) != 1 or clean(rows[0].get('PRODUCT_CODE')) != number or not rows[0].get('PRODUCT_ID'):
        raise DebecError('대백몰 상세 상품코드 또는 상품 ID 불일치 · ' + number)
    return rows[0]


def resolve(ctx):
    value = ctx.product_code.strip()
    link = value.lower().startswith(('http://', 'https://'))
    if link:
        parts = urlsplit(value)
        query = parse_qs(parts.query)
        value = query.get('code', [''])[0]
        if (parts.hostname not in HOSTS or query.get('am') != ['prd/dm_prd_detail']
                or not re.fullmatch(r'[0-9]+', value)):
            raise DebecError('대백몰 상품 상세 링크의 상품코드를 확인해 주세요.')
    code = normalize(value)
    if not code:
        raise DebecError('대백몰 품번 또는 상품코드를 입력해 주세요.')
    if re.fullmatch(r'[0-9]{12}\.0', code):
        code = code[:-2]
    if code.isdecimal():
        ctx.stage('대백몰 상품코드 직접 조회 · ' + code)
        row = detail(ctx, code)
        if row:
            return row, vendor(row) or code
        if link:
            raise DebecError('대백몰 상품코드 조회 결과 없음 · ' + code)
    ctx.stage('대백몰 품번 검색 · ' + code)
    numbers = search(ctx, code)
    for number in numbers:
        row = detail(ctx, number)
        if row and match_rank(row, code):
            if len(numbers) > 1:
                ctx.log(f'품번 후보 {len(numbers)}건 중 검색 순위와 품번 일치도를 기준으로 {number} 선택. 다른 등록건은 상품코드로 조회하세요.', 'WARNING')
            return row, vendor(row) or code
    raise DebecError('검색된 상품의 상세 정보에서 품번을 확인하지 못했습니다 · ' + code)


def attribute(attrs, labels):
    return next((clean(row.get('ATTR_VALUE')) for row in attrs
                 if normalize(row.get('ORDER_NAME')) in labels and meaningful(row.get('ATTR_VALUE'))), '')


def split_option(label, colors):
    for name in sorted(colors, key=len, reverse=True):
        if normalize(label) == normalize(name):
            return label, ''
        if label.casefold().startswith(name.casefold()) and label[len(name):len(name)+1] in (' ', '/', ',', '|'):
            return name, label[len(name):].strip(' /,|')
    if SIZE.fullmatch(label):
        return (colors[0] if len(colors) == 1 else ''), label
    pair = re.fullmatch(r'(.+?)[\s/|,]+([^\s/|,]+)', label)
    if pair and SIZE.fullmatch(pair[2]):
        return pair[1].strip(), pair[2]
    return label, ''


def options(ctx, rows, attrs):
    declared = attribute(attrs, {'색상', '컬러', '색상명'})
    colors = [v.strip() for v in re.split(r'[,，/;·\n]+', declared) if v.strip()]
    variants = {}
    for row in rows:
        label = clean(row.get('SKU_NAME'))
        if not label:
            continue
        name, size = split_option(label, colors)
        sizes = variants.setdefault(name or '색상 미표시', [])
        if size and size not in sizes:
            sizes.append(size)
    if not variants:
        ctx.log('판매 옵션 미표시 · 상품 고시에 있는 색상과 치수만 참고합니다.', 'WARNING')
        variants = {c: [] for c in colors or ['색상 미표시']}
    mismatch = bool(colors and {normalize(c) for c in colors} != {normalize(c) for c in variants})
    if mismatch:
        ctx.log('고시 색상과 현재 판매 옵션이 다릅니다. 판매 옵션만 사용하며 사진을 직접 확인해 주세요.', 'WARNING')
    palette = []
    for name, sizes in variants.items():
        color = dict(color_name=name, color_code='')
        if ctx.enabled('size'):
            color['size'] = ','.join(sizes) or attribute(attrs, {'치수', '사이즈', '규격'})
        palette.append(color)
    return palette, declared, mismatch or len(palette) > 1


def image_url(value):
    parts = urlsplit(urljoin(SITE, clean(value)))
    if (parts.scheme not in ('http', 'https') or parts.hostname not in HOSTS
            or parts.username or parts.password or not re.match(r'^/files/+(PRODUCT|DETAIL)/', parts.path, re.I)):
        return ''
    path = quote(parts.path, safe='/%-._~')
    return SITE + path + ('?' + quote(parts.query, safe='=&%+-._~') if parts.query else '')


def body(attrs):
    markup = '\n'.join(str(a.get('ATTR_VALUE') or '') for a in attrs if a.get('ATTR_NAME') == '상세설명')
    return BeautifulSoup(markup, 'html.parser')


def picture_sources(row, images, doc):
    gallery, content = [], []
    for entry in sorted(images, key=lambda v: int(v.get('SEQ') or 0)):
        url = image_url(entry.get('SIZE_600'))
        if url and url not in gallery:
            gallery.append(url)
    cover = image_url(row.get('SAVED_FILENAME'))
    if cover and cover not in gallery:
        gallery.append(cover)
    for img in doc.select('img'):
        url = image_url(img.get('data-src') or img.get('src'))
        if url and not BANNER.search(url + ' ' + clean(img.get('alt'))) and url not in content:
            content.append(url)
    return gallery, content


def inspect_image(ctx, url, is_body):
    result = check_public_image(url, retries=1, timeout=12, checkpoint=ctx.checkpoint,
                                max_bytes=64*1024*1024 if is_body else 10_000_000)
    if result['status'] != 'accessible':
        return None, False, ', '.join(result.get('reasons', []))
    short, long = sorted((result['width'], result['height']))
    usable = short >= 500 and long <= short * 1.8 and len(url) <= 200
    return hashlib.sha256(result['data']).digest(), usable, ''


def pictures(ctx, row, doc):
    number = clean(row['PRODUCT_CODE'])
    images = fetch(ctx, PRODUCT + 'prdProductImage', product_code=number)
    gallery, content = picture_sources(row, images, doc)
    urls = list(dict.fromkeys(gallery + content))
    ctx.stage(f'대백몰 상품·상세 이미지 {len(urls)}장 확인')
    body_set = set(content)
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks = dict(zip(urls, pool.map(lambda url: inspect_image(ctx, url, url in body_set), urls)))
    photos, details, selected = [], [], set()
    for url in urls:
        digest, usable, reason = checks[url]
        if not digest:
            ctx.log(f'대백몰 이미지 제외 · {reason} · {url}', 'WARNING')
            continue
        if usable and digest not in selected and not re.search(r'size.?chart|사이즈|고시|banner', url, re.I):
            photos.append(url)
            selected.add(digest)
    # Keep the editor's order when an image is also in the gallery.
    displayed = set()
    for url in content:
        digest = checks[url][0]
        if digest and digest not in displayed:
            details.append(url)
            displayed.add(digest)
    return photos, details


def table(pairs):
    rows = ''.join('<tr><th>' + html.escape(k) + '</th><td>' + html.escape(v) + '</td></tr>'
                   for k, v in pairs if k and meaningful(v))
    return table_markup(BeautifulSoup('<table>' + rows + '</table>', 'html.parser').table) if rows else ''


def measurements(doc):
    parts = []
    for node in doc.select('table'):
        if re.search(r'사이즈|실측|가슴둘레|총기장|허리둘레', node.get_text()):
            markup = table_markup(node)
            if markup and markup not in parts:
                parts.append(markup)
    if not parts:
        # Plain text measurements occur next to unrelated shop and shipping notices.
        pairs, basis = [], ''
        for line in doc.stripped_strings:
            line = clean(line).strip('* ')
            if re.fullmatch(r'\(?[^()]{1,18}사이즈\s*기준\)?', line):
                basis = line.strip('()')
            match = re.fullmatch(
                r'((?:가슴|밑단|어깨|소매|팔|허리|엉덩이|허벅지|밑위|암홀|총기장|총장|기장|길이|폭|굽높이)'
                r'(?:둘레|너비|넓이|길이|통|폭)?(?:\s*단면)?)\s*[:：-]?\s*((?:약\s*)?\d+(?:\.\d+)?\s*(?:cm|mm|인치|㎝)?)', line, re.I)
            if match and match.groups() not in pairs:
                pairs.append(match.groups())
        if pairs:
            parts.append(table(([('기준', basis)] if basis else []) + pairs))
    return '<h3>실측 사이즈</h3>' + ''.join(parts) if parts else ''


def detail_html(attrs, doc, urls):
    images = ''.join('<img src="' + html.escape(url, quote=True) +
                     '" alt="상품 상세" style="display:block;width:100%;height:auto;margin:0 auto">' for url in urls)
    size = measurements(doc)
    notice = []
    for attr in attrs:
        key = clean(attr.get('ORDER_NAME'))
        if not key or BANNER.search(key) or re.search(r'연락처|전화번호|A/S|고객상담', key, re.I):
            continue
        value = clean(attr.get('ATTR_VALUE'))
        if meaningful(value) and (key, value) not in notice:
            notice.append((key, value))
    info = table(notice)
    if info:
        info = '<h3>상품정보고시</h3>' + info
    if not (images or size or info):
        return ''
    return ('<div style="width:100%;max-width:860px;margin:0 auto;text-align:center">'
            + images + size + info + '</div>')


def collect(ctx):
    ctx.allow_automatic_results = True
    row, style = resolve(ctx)
    number = clean(row['PRODUCT_CODE'])
    pid = row['PRODUCT_ID']
    brand = clean(row.get('BRAND_NAME'))
    title = clean(row.get('PRODUCT_NAME') or row.get('LONG_LABEL'))
    name = clean_product_name(title, [brand, '대백몰', '대구백화점'], [style, number]) or title
    if not name:
        raise DebecError('대백몰 상품명 미확인 · ' + number)
    ctx.stage('대백몰 옵션 및 상품 정보 · ' + number)
    skus = fetch(ctx, PRODUCT + 'listSkuInfo', productId=pid, saleStatus=row.get('SALE_STATUS') or 'N')
    attrs = fetch(ctx, COMMON, sqlId='product.prd_attr', resultType='list', productId=pid)
    colors, declared, manual = options(ctx, skus, attrs)
    record = dict(product_code=style, product_name=name, product_url=product_link(number),
                  브랜드=brand, **{'대백몰 상품코드': number, '원본 상품명': clean(row.get('LONG_LABEL')) or title,
                              '고시 색상': declared, '원본 옵션': '\n'.join(clean(s.get('SKU_NAME')) for s in skus)})
    if ctx.enabled('size'):
        record['size'] = ','.join(dict.fromkeys(s for c in colors for s in c['size'].split(',') if s))
    if ctx.enabled('price'):
        price = clean(row.get('SALE_PRICE')).replace(',', '')
        record['price'] = int(price) if price.isdecimal() else None
        if not record['price']:
            ctx.log('대백몰 판매가 미표시', 'WARNING')
        if any(s.get('ADDED_PRICE') not in (None, '', 0, '0') for s in skus):
            ctx.log('추가금액 옵션이 있어 기본 판매가를 수집했습니다.', 'WARNING')
    if ctx.enabled('regular_price'):
        # LIST_PRICE / INITIAL_PRICE are not labelled as normal price on the product page.
        value = attribute(attrs, {'정상가', '소비자가', '권장소비자가'})
        digits = value.replace(',', '').removesuffix('원').strip()
        record['regular_price'] = int(digits) if digits.isdecimal() else None
    if ctx.enabled('category') and row.get('TREE_PATH'):
        cats = fetch(ctx, COMMON, resultType='list', sqlId='pool.getUpperCategory',
                     tree_path=row['TREE_PATH'], tree_item_depth=1)
        record['category'] = ' > '.join(clean(c['TREE_ITEM_LABEL']) for c in cats if c.get('TREE_ITEM_LABEL'))
    want_photos = (ctx.enabled('main_image') or ctx.enabled('additional_images')) and not getattr(ctx, 'metadata_only', False)
    photos = []
    if want_photos or ctx.enabled('detail_page'):
        doc = body(attrs)
        photos, details = pictures(ctx, row, doc)
        if want_photos and not photos:
            raise DebecError('대백몰 상품은 조회됐으나 사용 가능한 대표·추가 사진 없음 · ' + number)
        if ctx.enabled('detail_page'):
            record['detail_page'] = detail_html(attrs, doc, details or photos)
            if not details and not photos:
                ctx.log('상세 이미지 없음 · 공개된 실측 및 고시만 사용합니다.', 'WARNING')
    if want_photos and manual:
        for url in photos:
            ctx.emit_unmapped(dict(record), colors, url, shared_detail_html=record.get('detail_page', ''))
    else:
        if want_photos:
            if ctx.enabled('main_image'):
                record['main_image'] = photos[0]
            if ctx.enabled('additional_images'):
                extras = (photos[1:] if ctx.enabled('main_image') else photos) or photos[:1]
                record['additional_images'] = ','.join(extras + [extras[-1]] * max(0, 5 - len(extras)))
        for color in colors:
            ctx.emit_result(dict(record, color=color['color_name'], **color))
    ctx.log(f'{brand} {style} · 상품코드 {number} · 색상 {len(colors)}개 · 상품 사진 {len(photos)}장', 'SUCCESS')


def crawl(ctx):
    try:
        collect(ctx)
    except ValueError as exc:
        ctx.fail_item(str(exc))
