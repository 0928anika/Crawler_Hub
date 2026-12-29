"""요하넥스 공식몰. 검색어를 다양하게 시도하되 실제 품번은 상세에서 대조한다."""
import hashlib
import html
import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from crawler_rules import check_public_image, clean_product_name
from regular_price import amount, collect_regular_price

PORTAL_API_VERSION = 1
SITE = 'https://johanex.co.kr'
SHOPS = {'johanex.co.kr', 'www.johanex.co.kr', 'm.johanex.co.kr'}
SEPARATORS = re.compile(r'[\s_./‐‑‒–—―−-]+')


class ProductError(ValueError):
    pass


def text(node):
    return node.get_text(' ', strip=True) if node else ''


def meta(doc, key):
    tag = doc.select_one(f'meta[property="{key}"], meta[name="{key}"]')
    return tag.get('content', '').strip() if tag else ''


def compact(value):
    return SEPARATORS.sub('', unicodedata.normalize('NFKC', value).strip().upper())


def search_terms(value):
    """Never change a letter, digit, or leading zero when building aliases."""
    raw = unicodedata.normalize('NFKC', value).strip().upper()
    code = compact(raw)
    terms = [raw, code, SEPARATORS.sub('-', raw)]
    # J6D1R-22 is indexed with a hyphen, while Z4C9S-100 is indexed without it.
    suffix = re.search(r'(?<=[A-Z])\d+[A-Z]*$', code)
    if suffix:
        split = suffix.start()
        terms.append(code[:split] + '-' + code[split:])
        # Keep the entire number. The last digit can be a separately
        # indexed revision, e.g. J4D1C-21-1, even when entered as J4D1C211.
        if re.fullmatch(r'\d{3,}', suffix[0]):
            stem, tail = code[:split], code[split:]
            terms.extend((stem + '-' + tail[:-1] + '-' + tail[-1], code[:-1] + '-' + tail[-1]))
    return list(dict.fromkeys(q for q in terms if q))


def input_value(raw):
    raw = raw.strip()
    if not raw.lower().startswith(('http://', 'https://')):
        return raw, ''
    parsed = urlsplit(raw)
    if parsed.hostname not in SHOPS:
        raise ProductError('요하넥스 공식몰 링크를 입력해주세요.')
    query = parse_qs(parsed.query)
    if parsed.path == '/product/search.html' and query.get('keyword'):
        return query['keyword'][0].strip(), ''
    number = query.get('product_no', [''])[0]
    match = re.match(r'/product/[^/]+/([0-9]+)(?:/|$)', parsed.path)
    if match:
        number = match[1]
    if parsed.path.startswith('/product/') and re.fullmatch('[0-9]+', number):
        return '', number
    raise ProductError('요하넥스 상품 번호 또는 검색어가 없는 링크입니다.')


def page(ctx, url):
    for attempt in range(2):
        ctx.checkpoint()
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urlopen(request, timeout=12) as response:
                if urlsplit(response.geturl()).hostname not in SHOPS:
                    raise ProductError('요하넥스 공식몰 외부로 이동했습니다.')
                data = response.read(6_000_001)
            if len(data) > 6_000_000:
                raise ProductError('요하넥스 페이지 용량 초과')
            return BeautifulSoup(data.decode('utf-8', 'replace'), 'html.parser')
        except HTTPError as exc:
            exc.close()
            if exc.code < 500 or attempt:
                raise ProductError(f'요하넥스 HTTP {exc.code} · {url}') from exc
        except (OSError, IncompleteRead) as exc:
            if attempt:
                raise ProductError(f'요하넥스 통신 실패 · {url} · {exc}') from exc


def search(ctx, term):
    params = {'keyword': term}
    number = 1
    while True:
        ctx.stage(f'요하넥스 품번 검색 · {term} · {number}페이지')
        doc = page(ctx, SITE + '/product/search.html?' + urlencode(params))
        cards = doc.select('.xans-search-result [id^="anchorBoxId_"], #search-result-product [id^="anchorBoxId_"]')
        if not cards:
            empty = text(doc.select_one('.noData:not(.displaynone)'))
            if text(doc.select_one('.searchResult .record strong')) == '0' or re.search(r'검색\s*결과가\s*없', empty):
                return
            raise ProductError('요하넥스 검색 결과 형식 확인 실패 · ' + term)
        for card in cards:
            pid = card['id'].removeprefix('anchorBoxId_')
            if pid.isdecimal():
                yield pid
        number += 1
        links = doc.select('.xans-search-paging a[href]')
        if not any(str(number) in parse_qs(urlsplit(a['href']).query).get('page', []) for a in links):
            return
        params['page'] = number


def image_url(value):
    if not value:
        return ''
    url = urljoin(SITE, value.strip())
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
        return ''
    return quote(url, safe=':/?&=%+~,@;!-_')


def image(node):
    return image_url(node.get('ec-data-src') or node.get('data-src') or node.get('src'))


def body_images(doc):
    photos = []
    for node in doc.select('#prdDetail img'):
        url = image(node)
        if not url:
            continue
        path = unquote(urlsplit(url).path)
        if re.search(r'/JOHANEX1/|/(?:in|out)\d*\.\w+$|banner|delivery|shipping|notice|copyright|배송|교환|반품', path, re.I):
            continue
        if url not in photos:
            photos.append(url)
    return photos


def model_number(doc, body, variant_term=''):
    for node in doc.select('#detail_ma_product_code, .ma_product_code_css .dpi_content, .model_css .dpi_content'):
        if text(node):
            return text(node).upper()
    # A body may be one sheet or several parts. The item directory and
    # filename must agree, e.g. Z4C9V100/Z4C9V-100_02.jpg.
    found = {}
    for url in body:
        path = unquote(urlsplit(url).path)
        if path.count('/') < 2:
            continue
        folder, filename = path.rsplit('/', 2)[-2:]
        stem = filename.rsplit('.', 1)[0]
        if not folder or not re.search(r'\d', folder):
            continue
        if compact(folder) in (compact(stem), compact(re.sub(r'[_-]\d+$', '', stem))):
            found[compact(folder)] = folder.upper()
    if len(found) != 1:
        return ''
    model = next(iter(found.values()))
    # Shared images may omit the revision and place the hyphen differently
    # (Z6D1U303-1 -> Z6D1U-303). An explicit model above always takes priority.
    if variant_term and compact(model) == compact(variant_term.rsplit('-', 1)[0]):
        return variant_term
    return model


def find_product(ctx, value, direct):
    expected = compact(value)
    typed = SEPARATORS.sub('-', unicodedata.normalize('NFKC', value).strip())
    seen, errors, mismatches = set(), [], []
    for term in ([''] if direct else search_terms(value)):
        candidates = [direct] if direct else search(ctx, term)
        variant_term = ''
        # Require a unique full-code search hit. Don't reinterpret a padded
        # model like Z6D1V1000 as Z6D1V100-0 unless the user supplied "-0".
        if re.search(r'\d{2,}-\d$', term) and (not term.endswith('-0') or typed.endswith('-0')):
            candidates = list(dict.fromkeys(candidates))
            if len(candidates) == 1:
                variant_term = term
        for pid in candidates:
            key = (pid, bool(variant_term))
            if key in seen:
                continue
            seen.add(key)
            url = SITE + '/product/detail.html?product_no=' + pid
            ctx.stage('요하넥스 상세 품번 확인 · ' + pid)
            try:
                doc = page(ctx, url)
                if meta(doc, 'product:productId') not in ('', pid):
                    raise ProductError('상세 상품번호 불일치 · ' + pid)
                body = body_images(doc)
                model = model_number(doc, body, variant_term)
                if not model:
                    raise ProductError('공식 상세 품번 확인 불가 · ' + pid)
                if direct or compact(model) == expected:
                    # One product sheet can be shared by a regular item and
                    # a 1+1 bundle with unrelated 선택1/선택2 option pairs.
                    colors = palette(doc, ctx.enabled('size'))
                    return doc, url, model, body, colors
                if model not in mismatches:
                    mismatches.append(model)
            except ProductError as exc:
                errors.append(str(exc))
    if errors:
        raise ProductError(' / '.join(errors[:3]))
    if mismatches:
        raise ProductError(f'요하넥스 검색 결과 있음 · 품번 전체 불일치 · 입력 {value} · 상세 {", ".join(mismatches[:3])}')
    raise ProductError('요하넥스 공식몰 검색 결과 0건 · ' + value)


COLOR = {'COLOR', 'COLOUR', '색상', '컬러'}
SIZE = {'SIZE', '사이즈', '치수'}


def option_rows(doc):
    for script in doc.find_all('script'):
        match = re.search(r"var\s+option_stock_data\s*=\s*'(.*?)'\s*;", script.get_text(), re.S)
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
            names = entry.get('option_name_original') or str(entry.get('option_name', '')).split('#$%')
            values = entry.get('option_value_orginal') or entry.get('option_value_original')
            if isinstance(names, list) and isinstance(values, list):
                yield {str(k).strip().upper(): str(v).strip() for k, v in zip(names, values)}
        return


def option_values(doc, labels):
    for group in doc.select('.infoArea [option_title]'):
        if group['option_title'].strip().upper() not in labels:
            continue
        for node in group.select('li[option_value], option[value]'):
            if node.get('value') in ('', '*', '**'):
                continue
            value = (node.get('option_value') or text(node)).strip()
            if value:
                yield re.sub(r'\s*\[품절\]$', '', value)


def palette(doc, with_size):
    groups = {}
    for row in option_rows(doc):
        label = next((v for k, v in row.items() if k in COLOR), '')
        if label:
            sizes = groups.setdefault(label, [])
            size = next((v for k, v in row.items() if k in SIZE), '')
            if size and size not in sizes:
                sizes.append(size)
    if not groups:
        sizes = list(dict.fromkeys(option_values(doc, SIZE)))
        groups = dict.fromkeys(option_values(doc, COLOR), sizes)
    if not groups:
        raise ProductError('요하넥스 상품 조회 성공 · 색상 옵션 확인 불가')
    result = []
    for label, sizes in groups.items():
        # Different seasons use 블랙(BK) and 블랙(039). Keep the option's
        # own code as text so leading zeroes survive mapping and Excel export.
        suffix = re.search(r'\s*\(\s*([A-Za-z0-9]+)\s*\)$', label)
        name = label[:suffix.start()].strip() if suffix else label
        color = dict(color_name=name or label, color_code=suffix[1] if suffix else '')
        if with_size:
            color['size'] = ','.join(sizes)
        result.append(color)
    return result


def category(doc):
    path = [text(n) for n in doc.select('.path li a, .xans-product-headcategory ol li a')]
    labels = [v for v in path if v and v.upper() not in ('홈', 'HOME')]
    if labels:
        return ' > '.join(dict.fromkeys(labels))
    keywords = [v.strip() for v in meta(doc, 'keywords').split(',')]
    return keywords[-1] if keywords[-3:-1] == ['', '요하넥스'] else ''


def gallery(doc):
    photos = [image_url(meta(doc, 'og:image'))]
    photos.extend(image(i) for i in doc.select('.imgArea img.ThumbImage, .imgArea img.BigImage, .xans-product-addimage img'))
    return list(dict.fromkeys(url for url in photos if url and len(url) <= 200))


def verified_photos(ctx, urls):
    def check(url):
        info = check_public_image(url, timeout=10, retries=1, checkpoint=ctx.checkpoint)
        if info['status'] != 'accessible':
            return None
        w, h = info['width'], info['height']
        if min(w, h) < 500 or max(w, h) > 1.8 * min(w, h) or info['format'] not in ('JPEG', 'PNG', 'WEBP'):
            return None
        return hashlib.sha256(info['data']).digest()

    distinct = {}
    with ThreadPoolExecutor(max_workers=4) as workers:
        for url, digest in zip(urls, workers.map(check, urls)):
            if digest:
                distinct.setdefault(digest, url)
            else:
                ctx.log('공식 갤러리에서 접근 또는 규격 확인 실패 · ' + url, 'WARNING')
    if not distinct:
        raise ProductError('요하넥스 상품 조회 성공 · 등록 가능한 갤러리 사진 없음')
    return list(distinct.values())


def detail_html(urls):
    return ''.join('<img src="' + html.escape(url, quote=True) +
                   '" alt="상품 상세" style="display:block;width:100%;max-width:860px;height:auto;margin:0 auto">'
                   for url in urls)


def collect(ctx):
    value, direct = input_value(ctx.product_code)
    if not value and not direct:
        raise ProductError('요하넥스 품번을 입력해주세요.')
    doc, link, model, body, colors = find_product(ctx, value, direct)
    code = value.upper() if value else model
    ctx.log(f'공식 품번 확인 · {model} · {link}')
    name = text(doc.select_one('.infoArea .product_name_css .dpi_content')) or meta(doc, 'og:title')
    name = re.sub(r'^\s*\[Online Exclusive\]\s*', '', name, flags=re.I)
    name = clean_product_name(name, ['요하넥스', 'JOHANEX'], [code, model])
    if not name:
        raise ProductError('요하넥스 상품명 미확인 · ' + model)
    record = dict(product_code=code, product_name=name, product_url=link)
    if any(not c['color_code'] for c in colors):
        ctx.log('색상코드가 표시되지 않은 옵션은 색상명만 수집합니다.')
    if ctx.enabled('price'):
        record['price'] = (amount(text(doc.select_one('#span_product_price_sale')))
                           or amount(text(doc.select_one('#span_product_price_text')))
                           or amount(meta(doc, 'product:sale_price:amount'))
                           or amount(meta(doc, 'product:price:amount')))
    collect_regular_price(ctx, record, doc, 'cafe24')
    if ctx.enabled('category'):
        record['category'] = category(doc)
    if ctx.enabled('detail_page'):
        if not body:
            ctx.log('공식 상세 본문 미확인 · 공식 갤러리로 구성합니다.', 'WARNING')
        record['detail_page'] = detail_html(body or gallery(doc))
    if ctx.metadata_only:
        ctx.emit_metadata(record, colors)
        return

    ctx.stage(model + ' 공식 갤러리 확인')
    photos = verified_photos(ctx, gallery(doc))
    if len(colors) == 1:
        color = colors[0]
        record.update(color, color=color['color_name'] or color['color_code'])
        if ctx.enabled('main_image'):
            record['main_image'] = photos[0]
        if ctx.enabled('additional_images'):
            extras = (photos[1:] or photos) if ctx.enabled('main_image') else photos
            record['additional_images'] = ','.join(extras + [extras[-1]] * max(0, 5 - len(extras)))
        ctx.emit_result(record)
        return

    # ProductGroup repeats one cover for several colors and omits sold-out variants.
    # Do not infer a photo-to-color relationship from its order or first variant.
    if ctx.enabled('size'):
        record['size'] = ','.join(dict.fromkeys(s for c in colors for s in c['size'].split(',') if s))
    for url in photos:
        ctx.emit_unmapped(record, colors, url, shared_detail_html=record.get('detail_page', ''))


def crawl(ctx):
    ctx.allow_automatic_results = True
    try:
        collect(ctx)
    except ProductError as exc:
        ctx.fail_item(str(exc))
        raise
