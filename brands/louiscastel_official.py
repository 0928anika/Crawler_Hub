"""루이까스텔 공식몰. 색상명이 명시된 사진만 자동 연결한다."""
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape
from http.client import IncompleteRead
from io import BytesIO
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from PIL import Image

from crawler_rules import check_public_image, clean_product_name
from regular_price import amount, collect_regular_price

PORTAL_API_VERSION = 1
SITE = 'https://vlco.co.kr'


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
            with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=12) as response:
                data = response.read(6_000_001)
            if len(data) > 6_000_000:
                raise ProductError('루이까스텔 페이지 용량 초과')
            return BeautifulSoup(data.decode('utf-8', 'replace'), 'html.parser')
        except HTTPError as exc:
            exc.close()
            if exc.code < 500 or attempt:
                raise ProductError(f'루이까스텔 HTTP {exc.code} · {url}') from exc
        except (OSError, IncompleteRead) as exc:
            if attempt:
                raise ProductError(f'루이까스텔 통신 실패 · {exc}') from exc


def product_numbers(ctx, query):
    if query.lower().startswith(('http://', 'https://')):
        parts = urlsplit(query)
        if parts.hostname in ('vlco.co.kr', 'www.vlco.co.kr', 'm.vlco.co.kr'):
            number = parse_qs(parts.query).get('product_no', [''])[0]
            if re.fullmatch('[0-9]+', number):
                return [number]
            match = re.match(r'/product/[^/]+/([0-9]+)(?:/|$)', parts.path)
            if match:
                return [match[1]]
        raise ProductError('루이까스텔 공식몰 상품 링크를 확인해주세요.')
    ctx.stage('루이까스텔 공식몰 품번 검색')
    doc = page(ctx, SITE + '/product/search.html?' + urlencode({'keyword': query.upper()}))
    cards = doc.select('.xans-search-result [id^="anchorBoxId_"]')
    if not cards:
        if doc.select_one('.xans-search-result, .xans-search-resultempty') or '검색결과가 없습니다' in str(doc):
            raise ProductError('루이까스텔 검색 결과 없음 · ' + query)
        raise ProductError('루이까스텔 검색 응답 확인 실패 · ' + query)
    numbers = []
    for card in cards:
        sku = text(card.select_one('[rel="자체상품코드"] .m_item'))
        number = card['id'].split('_')[-1]
        if number.isdigit() and (not sku or sku.upper() == query.upper()):
            numbers.append(number)
    return list(dict.fromkeys(numbers))


def product(ctx, query):
    direct = query.lower().startswith(('https://', 'http://'))
    for number in product_numbers(ctx, query):
        ctx.stage('루이까스텔 상품 확인 · ' + number)
        url = SITE + '/product/detail.html?product_no=' + number
        doc = page(ctx, url)
        sku = text(doc.select_one('.infoArea tr[rel="자체상품코드"] td, .infoArea .code')).upper()
        if not sku or meta(doc, 'product:productId') not in ('', number):
            raise ProductError('공식몰 상품 정보 확인 실패 · ' + number)
        if direct or sku == query.upper():
            return doc, sku, url
    raise ProductError('루이까스텔 일치 품번 미조회 · ' + query)


def option_groups(doc):
    """Read the storefront's visible combinations, preserving leading zeroes."""
    for script in doc.select('script'):
        match = re.search(r"var\s+option_stock_data\s*=\s*'(.*?)'\s*;", script.get_text(), re.S)
        if not match:
            continue
        try:
            stock = json.loads(json.loads('"' + match[1] + '"'))
        except ValueError:
            break
        groups = {}
        if not isinstance(stock, dict):
            break
        for row in stock.values():
            if not isinstance(row, dict) or row.get('is_display') == 'F':
                continue
            values = row.get('option_value_orginal') or row.get('option_value_original') or []
            names = row.get('option_name_original') or []
            if not isinstance(values, list) or not isinstance(names, list):
                continue
            pair = dict(zip(names, values))
            color = next((str(v).strip() for k, v in pair.items() if '색상' in k or '컬러' in k), '')
            size = next((str(v).strip() for k, v in pair.items() if '사이즈' in k or '치수' in k), '')
            if color:
                sizes = groups.setdefault(color, [])
                if size and size not in sizes:
                    sizes.append(size)
        if groups:
            return groups
    colors, sizes = [], []
    for group in doc.select('.infoArea [option_title]'):
        title = group['option_title']
        if not re.search('색상|컬러|사이즈|치수', title):
            continue
        choices = colors if re.search('색상|컬러', title) else sizes
        for node in group.select('option[value], li[option_value]'):
            value = (node.get('option_value') or node.get('value') or '').strip()
            if value and not value.startswith('*') and value not in choices:
                choices.append(value)
    return {color: sizes for color in colors}


def image_url(raw):
    src = urljoin(SITE, (raw or '').strip())
    parts = urlsplit(src)
    if (parts.scheme in ('http', 'https') and parts.hostname
            and parts.path.lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif'))):
        return src
    return ''


def images(doc):
    gallery = [image_url(meta(doc, 'og:image'))]
    gallery.extend(image_url(n.get('src')) for n in doc.select('.xans-product-addimage img.ThumbImage'))
    body, slides = [], {}
    for img in doc.select('#prdDetail img'):
        src = image_url(img.get('ec-data-src') or img.get('data-src') or img.get('src'))
        if not src or re.search(r'lc_logo|banner|delivery|shipping|notice|copyright|배송|반품',
                                src + img.get('alt', ''), re.I):
            continue
        if src not in body:
            body.append(src)
        slide = img.find_parent(class_='slide')
        if slide and slide.get('data-name'):
            name = slide['data-name'].strip()
            slides.setdefault(name, []).append(src)
    return list(dict.fromkeys(filter(None, gallery))), slides, body


def palette(groups, slides, sku, with_size):
    result = []
    for name, sizes in groups.items():
        # Only a named slide can associate a file suffix with a specific option.
        codes = {m[1].upper() for url in slides.get(name, [])
                 if (m := re.search('/' + re.escape(sku) + r'([A-Z0-9])_(?:thumb|detail)\d+\.', url, re.I))}
        entry = dict(color_name=name, color_code=next(iter(codes)) if len(codes) == 1 else '')
        if with_size:
            entry['size'] = ','.join(sizes)
        result.append(entry)
    return result


def detail_html(urls):
    tags = ''.join(f'<img src="{escape(src, quote=True)}" alt="상품 상세" '
                   'style="display:block;width:100%;height:auto;margin:0 auto">' for src in urls)
    return '<div style="width:100%;max-width:860px;margin:0 auto;text-align:center">' + tags + '</div>' if tags else ''


def spans(projection, threshold, gap, minimum):
    start = last = None
    for index, value in enumerate(projection):
        if value < threshold:
            continue
        if last is not None and index - last > gap:
            if last + 1 - start >= minimum:
                yield start, last + 1
            start = None
        if start is None:
            start = index
        last = index
    if start is not None and last + 1 - start >= minimum:
        yield start, last + 1


def garment_boxes(data):
    """Older VLCO sheets place separated front/back views and colorways above the size chart."""
    with Image.open(BytesIO(data)) as image:
        width, height = image.size
        if height < 3 * width or width < 600 or width * height > 30_000_000:
            return []
        upper = image.crop((0, 0, width, int(height * .42)))
        mask = upper.convert('L').point(lambda value: 255 if value < 225 else 0)
    rows = mask.resize((1, mask.height), Image.Resampling.BOX).tobytes()
    boxes = []
    for top, bottom in spans(rows, 3, 5, width * .17):
        h = bottom - top
        if h > .6 * width or top < 10 or bottom >= mask.height:
            continue
        strip = mask.crop((0, top, width, bottom))
        cols = strip.resize((width, 1), Image.Resampling.BOX).tobytes()
        segments = list(spans(cols, 4, 6, width * .025))
        if not segments or len(segments) > 5:
            continue
        # Reject captions, rectangular photos, asymmetric photo/text panels and tables.
        widths = [right - left for left, right in segments]
        if min(widths) < max(.12 * width, .8 * max(widths)) or max(widths) > .5 * width:
            continue
        if abs(segments[0][0] + segments[-1][1] - width) > width * .1:
            continue
        if not all(.30 < strip.crop((l, 0, r, h)).histogram()[255] / (h * (r - l)) < .94
                   for l, r in segments):
            continue
        pad = min(round(h * .055), top, segments[0][0], width - segments[-1][1])
        for (_, right), (left, _) in zip(segments, segments[1:]):
            pad = min(pad, (left - right) // 2)
        boxes.extend((l - pad, top - pad, r - l + 2 * pad, h + 2 * pad) for l, r in segments)
    return boxes[:10]


def crop_urls(src, data):
    if urlsplit(src).hostname not in ('vlco.co.kr', 'www.vlco.co.kr', 'louiscastel.speedgabia.com'):
        return []
    urls = []
    for x, y, w, h in garment_boxes(data):
        query = urlencode(dict(url=src, cx=x, cy=y, cw=w, ch=h, w=600, h=600,
                               fit='contain', cbg='fff', output='jpg'), safe=':/')
        url = 'https://wsrv.nl/?' + query + '&precrop'
        if len(url) <= 200:
            urls.append(url)
    return urls


def checked_photos(ctx, urls):
    def check(url):
        info = check_public_image(url, timeout=9, retries=1, checkpoint=ctx.checkpoint)
        if info['status'] != 'accessible':
            return None
        w, h = info['width'], info['height']
        if min(w, h) < 500 or max(w, h) > 1.8 * min(w, h) or info['format'] not in ('JPEG', 'PNG', 'WEBP'):
            return None
        return hashlib.sha256(info['data']).digest()

    photos = {}
    unique = list(dict.fromkeys(u for u in urls if len(u) <= 200))
    if unique:
        with ThreadPoolExecutor(max_workers=4) as workers:
            for url, digest in zip(unique, workers.map(check, unique)):
                if digest:
                    photos[url] = digest
    return photos


def gallery(ctx, choices, gallery_urls, slides, body):
    """Prefer the labeled per-color galleries. Keep unlabeled shots for manual review."""
    named = {c['color_name']: slides.get(c['color_name'], []) for c in choices}
    photos = checked_photos(ctx, [src for urls in named.values() for src in urls])
    by_color = {}
    for name, urls in named.items():
        distinct = {}
        for url in urls:
            if url in photos:
                distinct.setdefault(photos[url], url)
        by_color[name] = list(distinct.values())
    if all(by_color.values()):
        return by_color, {}

    shared = checked_photos(ctx, gallery_urls)
    if not photos and (len(choices) > 1 or not shared):
        # A color lineup in one tall image is not necessarily in option order.
        for src in body[:3]:
            result = check_public_image(src, timeout=12, retries=1, checkpoint=ctx.checkpoint)
            if result['status'] != 'accessible':
                continue
            try:
                crops = crop_urls(src, result['data'])
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
            if crops:
                checked = checked_photos(ctx, crops)
                shared.update(checked)
                if checked:
                    break
    assigned = {url: name for name, urls in by_color.items() for url in urls}
    candidates = {}
    seen = set()
    for url in [*assigned, *shared]:
        digest = photos.get(url) or shared[url]
        if digest not in seen:
            candidates[url] = assigned.get(url)
            seen.add(digest)
    if not candidates:
        raise ProductError('루이까스텔 상품 사진 확인 실패')
    if len(choices) == 1:
        return {choices[0]['color_name']: list(candidates)}, {}
    if len(candidates) < len(choices):
        ctx.log('옵션보다 상품 사진이 적습니다. 매핑 시 색상별 사진을 확인해주세요.', 'WARNING')
    return {}, candidates


def collect(ctx):
    doc, sku, url = product(ctx, ctx.product_code.strip())
    raw = text(doc.select_one('.infoArea tr[rel="상품명"] td')) or meta(doc, 'og:title')
    name = clean_product_name(re.sub(r'^\s*\[리오더\]\s*', '', raw), ['루이까스텔', 'LOUISCASTEL'], [sku])
    if not name:
        raise ProductError('루이까스텔 상품명 확인 실패 · ' + sku)
    record = dict(product_code=sku, product_name=name, product_url=url)
    groups = option_groups(doc)
    gallery_urls, slides, body = images(doc)
    if not groups and slides:
        groups = {name: [] for name in slides if name}
        ctx.log('판매 옵션이 표시되지 않아 공식 사진에 명시된 색상만 수집하고 사이즈는 비워둡니다.', 'WARNING')
    if not groups:
        raise ProductError('루이까스텔 색상 옵션 확인 실패 · ' + sku)
    colors = palette(groups, slides, sku, ctx.enabled('size'))
    if ctx.enabled('price'):
        record['price'] = (amount(text(doc.select_one('#span_product_price_sale')))
                           or amount(meta(doc, 'product:sale_price:amount'))
                           or amount(text(doc.select_one('#span_product_price_text')))
                           or amount(meta(doc, 'product:price:amount')))
    collect_regular_price(ctx, record, doc, 'cafe24')
    if ctx.enabled('category'):
        record['category'] = ' > '.join(text(a) for a in doc.select('.path li a')
                                        if text(a) and text(a) not in ('홈', 'Home'))
    if ctx.enabled('detail_page'):
        record['detail_page'] = detail_html(body or gallery_urls)
        if not body:
            ctx.log('상세 본문 미확인 · 상품 갤러리로 구성합니다.', 'WARNING')
    if ctx.metadata_only or not (ctx.enabled('main_image') or ctx.enabled('additional_images')):
        ctx.emit_metadata(record, colors)
        return

    ctx.stage(sku + ' 색상별 상품 사진 확인')
    linked, candidates = gallery(ctx, colors, gallery_urls, slides, body)
    if linked:
        for color in colors:
            urls = linked[color['color_name']]
            row = dict(record, **color, color=color['color_name'])
            if ctx.enabled('main_image'):
                row['main_image'] = urls[0]
            if ctx.enabled('additional_images'):
                extra = urls[1:] or urls
                row['additional_images'] = ','.join(extra + [extra[-1]] * max(0, 5 - len(extra)))
            ctx.emit_result(row)
        return
    if ctx.enabled('size'):
        record['size'] = ','.join(dict.fromkeys(size for sizes in groups.values() for size in sizes))
    for src, label in candidates.items():
        match = next((c for c in colors if c['color_name'] == label), None)
        ctx.emit_unmapped(dict(record), colors, src, shared_detail_html=record.get('detail_page', ''),
                          mapped_color=match, mapping_evidence='공식몰 색상별 사진 · ' + label if match else '')


def crawl(ctx):
    ctx.allow_automatic_results = True
    try:
        collect(ctx)
    except ProductError as error:
        ctx.fail_item(str(error))
