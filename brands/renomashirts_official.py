"""레노마 셔츠&타이 공식몰. 색상별로 게시된 상품과 원본 사진을 연결한다."""
import html
import io
import json
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

from PIL import Image

import the_renoma_official as renoma
from regular_price import amount

PORTAL_API_VERSION = 1
SITE = 'https://www.renomamall.co.kr'
HOSTS = ('renomamall.co.kr', 'www.renomamall.co.kr')
CODE = re.compile(r'([A-Z][A-Z0-9]{2,11}\d)[-_ ]?(\d{3})(?:[-_ ]?([A-Z]{2,3}))?', re.I)
PRODUCT_PATH = re.compile(r'/(?:shirts|accessories|shop_view|\d+)/?', re.I)
CDN = ('cdn-optimized.imweb.me', 'cdn.imweb.me')
Error = renoma.CrawlError


def split_code(value):
    match = CODE.fullmatch(str(value).strip().upper())
    if match:
        return match[1] + '-' + match[2], match[3]


def product_id(link):
    parsed = urlsplit(link)
    if parsed.scheme != 'https' or parsed.netloc.lower() not in HOSTS or not PRODUCT_PATH.fullmatch(parsed.path):
        return None
    ids = parse_qs(parsed.query).get('idx', [])
    if len(ids) == 1 and re.fullmatch('[1-9][0-9]{0,11}', ids[0]):
        return ids[0]


def search(ctx, base, requested):
    source, _ = renoma.get_html(ctx, SITE + '/search?' + urlencode({'keyword': base}), HOSTS)
    doc = renoma.soup(source)
    cards = doc.select('.sw2-result a.sw2-card-name[href]')
    if not cards and not doc.select_one('.sw2-result, .search_widget'):
        raise Error('레노마셔츠 공식몰 검색 결과 영역을 확인할 수 없습니다.')
    hits = {}
    same_style = True
    for node in cards:
        parsed = split_code(node.get_text(strip=True))
        if not parsed or parsed[0] != base or not parsed[1]:
            same_style = False
            continue
        color = parsed[1]
        if requested and requested != color:
            continue
        link = urljoin(SITE, node['href'])
        idx = product_id(link)
        if not idx:
            raise Error('검색 상품의 공식 상세 링크를 확인할 수 없습니다.')
        if color in hits and product_id(hits[color]) != idx:
            raise Error(base + '-' + color + ' 상품이 여러 개입니다. 원하는 공식 상품 링크로 입력하세요.')
        hits[color] = SITE + urlsplit(link).path + '?idx=' + idx
    if not hits:
        raise Error('레노마셔츠 공식몰에서 일치하는 품번·색상을 찾지 못했습니다. ' + base + ('-' + requested if requested else ''))
    # Search filters describe the whole result set. Never borrow a fit from another style.
    tags = {n.get_text(strip=True) for n in doc.select('.sw2-filter .sw2-check-label')} if same_style else set()
    fits = tags & {'일반핏', '슬림핏'}
    return hits, next(iter(fits)) if len(fits) == 1 else ''


def product_info(source, idx, expected):
    doc = renoma.soup(source)
    heading = doc.select_one('#prod_goods_form h1.view_tit, h1.view_tit')
    raw = heading.get_text(' ', strip=True) if heading else ''
    sku = split_code(raw)
    if not sku or not sku[1] or (expected and sku != expected):
        raise Error('상세 품번·색상 불일치: ' + (raw or '상품명 없음'))
    data = re.search(r'\bconst\s+productData\s*=\s*(\{.*?\})\s*;', source)
    product = json.loads(data[1]) if data else {}
    if product and (str(product.get('idx')) != idx or split_code(product.get('name')) != sku):
        raise Error('공식 상세 상품번호 또는 품번이 일치하지 않습니다.')
    category, offer, color_name = [], {}, ''
    for script in doc.select('script[type="application/ld+json"]'):
        try:
            item = json.loads(script.string or '')
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        if item.get('@type') == 'BreadcrumbList':
            category = [n['name'].strip() for n in item.get('itemListElement', []) if n.get('item') and n.get('name')]
        if item.get('@type') == 'Product':
            if split_code(item.get('name')) != sku:
                raise Error('상세 상품명과 공식 상품 데이터의 품번이 다릅니다.')
            offer = item.get('offers') or {}
            if not isinstance(offer, dict):
                offer = {}
            if offer.get('url') and product_id(urljoin(SITE, offer['url'])) != idx:
                raise Error('공식 상품 링크와 상품번호가 일치하지 않습니다.')
            if isinstance(item.get('color'), str):
                color_name = item['color'].strip()
    return doc, sku, raw, product, category, offer, color_name


def item_name(raw, category, fit):
    # The official title is just a SKU. Keep it separately and use the site's category words.
    if '남성 셔츠' in category:
        fit = fit or next((x for x in category if x in ('슬림핏', '일반핏')), '')
        shape = next((x for x in category if x in ('드레스', '캐주얼')), '')
        return ' '.join(x for x in ('남성', fit, shape, '셔츠') if x)
    if '타이' in category:
        return ' '.join(category[category.index('타이') + 1:] + ['타이'])
    return raw


def sizes(ctx, idx, link, sku):
    data = renoma.get_json(ctx, SITE + '/shop/load_option.cm', HOSTS,
                           data=urlencode({'prod_idx': idx}).encode(),
                           headers={'X-Requested-With': 'XMLHttpRequest', 'Referer': link,
                                    'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'})
    if data.get('msg') != 'SUCCESS' or (data.get('prod_name') and split_code(data['prod_name']) != sku):
        raise Error('공식 사이즈 옵션의 상품 정보를 확인할 수 없습니다.')
    options = renoma.soup(data.get('option_html') or '')
    values = []
    for node in options.select('.dropdown-item, select option[value]'):
        label = node.select_one('span.blocked') or node
        value = re.sub(r'\s*[\[(]?품절[\])]?\s*$', '', label.get_text(' ', strip=True))
        if re.fullmatch(r'(?i)(?:\d{2,3}(?:\(\d{2,3}\))?|X{0,3}[SL]|M|FREE|F)', value):
            values.append(value)
    if not values:
        ctx.log('판매 사이즈 옵션이 없어 빈칸으로 유지합니다. ' + '-'.join(sku), 'WARNING')
    return renoma.joined(values)


def original(node):
    url = renoma.absolute(SITE, node.get('xoriginal') or renoma.img_src(node))
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc not in CDN or not parsed.path.startswith('/upload/'):
        return ''
    if set(parse_qs(parsed.query, keep_blank_values=True)) - {'w', 'f'}:
        return ''
    return parsed._replace(netloc='cdn.imweb.me', query='', fragment='').geturl()


def care_label(data):
    """Detect the narrow central label with text above a band of barcode bars."""
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((480, 480))
        gray = image.convert('L').resize((480, 480))
    strip = gray.crop((144, 0, 336, 480)).tobytes()
    text_rows = run = 0
    for y in range(480):
        row = strip[y*192:(y+1)*192]
        edges = sum((a < 148) != (b < 148) for a, b in zip(row, row[1:]))
        if y < 300 and edges >= 20:
            text_rows += 1
        run = run + 1 if y > 240 and edges >= 46 and max(row) - min(row) >= 100 else 0
        if run >= 8 and text_rows >= 30:
            return True
    return False


def collect_images(ctx, doc, record):
    # The carousel only contains the cover. The other individual cuts live inside a lazy template.
    nodes = doc.select('#prod_image_list img')
    body = doc.select_one('template#prodDetailPC') or doc.select_one('template#prodDetailMobile')
    if body:
        nodes += body.find_all('img')
    urls = {}
    for node in nodes:
        url = original(node)
        hint = ' '.join([node.get('alt', ''), node.get('title', '')])
        if url and len(url) <= 200 and not re.search(r'banner|shipping|delivery|배송|교환|반품|쿠폰', url + hint, re.I):
            urls.setdefault(url, hint)
    shots, info, seen = [], [], set()
    for url, hint in urls.items():
        ctx.checkpoint()
        image = renoma.inspect(ctx, url, {})
        if image['status'] != 'accessible':
            ctx.log('공식 이미지 조회 실패: ' + url + ' · ' + ', '.join(image.get('reasons', [])), 'WARNING')
            continue
        if image['digest'] in seen:
            continue
        seen.add(image['digest'])
        reason = renoma.shot_problem(image, url, hint)
        kind = '사이즈 정보' if re.search('사이즈|실측|size', hint, re.I) else ''
        if not kind and (re.search('고시|품질표시|라벨|care label', hint, re.I) or
                         (not reason and care_label(image['data']))):
            kind = '상품정보고시'
        if kind:
            info.append((kind, url))
        elif not reason:
            shots.append(url)
        else:
            ctx.log('상품 사진 제외: ' + reason + ' · ' + url, 'WARNING')
        if shots and not ctx.enabled('additional_images') and not ctx.enabled('detail_page'):
            break
    if not shots:
        raise Error('상품에 사용할 수 있는 공식 개별 사진이 없습니다.')
    if ctx.enabled('main_image'):
        record['main_image'] = shots[0]
    if ctx.enabled('additional_images'):
        # Preserve the full pool for photo review. The common exporter limits output to five.
        extras = shots[1:] or shots[:1]
        record['additional_images'] = ','.join(extras + [extras[-1]] * max(0, 5 - len(extras)))
    if ctx.enabled('detail_page'):
        tail = ''.join('<h3>' + kind + '</h3><img data-photo-review="ignore" src="' +
                       html.escape(url, quote=True) + '" alt="' + kind + '">' for kind, url in info)
        # Keep the information-image hints in the job. The SDK formats the Excel copy separately.
        photos = ''.join('<p><img src="' + html.escape(url, quote=True) + '" alt="상품 사진"></p>' for url in shots)
        record['detail_page'] = '<div>' + photos + tail + '</div>'


def collect(ctx, link, expected=None, fit=''):
    idx = product_id(link)
    source, final = renoma.get_html(ctx, link, HOSTS)
    if product_id(final) != idx:
        raise Error('공식 상품 상세 페이지로 연결되지 않았습니다. ' + link)
    doc, sku, raw, product, category, offer, label = product_info(source, idx, expected)
    base, shade = sku
    record = dict(product_code=base, product_name=item_name(raw, category, fit), product_url=final,
                  color=label or shade, color_name=label, color_code=shade, **{'원본 상품명': raw})
    if ctx.enabled('category'):
        record['category'] = ' > '.join(category)
    if ctx.enabled('size'):
        record['size'] = sizes(ctx, idx, final, sku)
    if ctx.enabled('price'):
        price = doc.select_one('#prod_goods_form .real_price')
        record['price'] = (amount(price.get_text(strip=True)) if price else None) or amount(product.get('price')) or amount(offer.get('price'))
    if ctx.enabled('regular_price'):
        original_price = doc.select_one('#prod_goods_form .sale_price')
        record['regular_price'] = amount(product.get('original_price')) or (amount(original_price.get_text(strip=True)) if original_price else None)
    if any(ctx.enabled(field) for field in ('main_image', 'additional_images', 'detail_page')):
        ctx.stage(raw + ' · 색상별 공식 사진 확인')
        collect_images(ctx, doc, record)
    return record


def crawl(ctx):
    raw = ctx.product_code.strip()
    try:
        idx = product_id(raw)
        if idx:
            records = [collect(ctx, SITE + urlsplit(raw).path + '?idx=' + idx)]
        else:
            parsed = split_code(raw)
            if not parsed:
                raise Error('레노마셔츠 기본 품번, 색상 포함 품번 또는 공식 상품 링크를 입력하세요.')
            base, requested = parsed
            ctx.stage(base + ' · 레노마셔츠 공식몰 검색')
            hits, fit = search(ctx, base, requested)
            records = [collect(ctx, link, (base, color), fit) for color, link in hits.items()]
        for record in records:
            ctx.emit_result(record)
    except (Error, ValueError) as exc:
        ctx.fail_item(str(exc))
        raise
