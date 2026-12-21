"""TheAmall EGOIST. Collect verified product galleries for manual color mapping."""
PORTAL_API_VERSION = 1

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape, unescape
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from PIL import Image

from crawler_rules import check_public_image, clean_product_name
from regular_price import amount

SITE = 'https://www.theamall.com'
CDN = 'https://mall.theacdn.com'
HOSTS = {'www.theamall.com', 'mall.theacdn.com'}
# Shared "Night (after dark)" campaign cover, also present on ES4TD002/003.
CAMPAIGN = '/data/editor/202610/7207fbc09e30435f8f7ad661c0316c16.jpg'
NON_PRODUCT = re.compile(r'배송|교환|반품|사은품|공통안내|이벤트|세탁|배너|banner|delivery|shipping|event|coupon|laundry|wash|gift', re.I)
SIZE_IMAGE = re.compile(r'(?:^|/)(?:size|sizechart)[_-]?\d*\.|size-chart|사이즈표', re.I)


class CrawlError(ValueError):
    pass


def fetch(ctx, path, form=None):
    request = Request(SITE + path, data=urlencode(form).encode() if form is not None else None,
                      headers={'User-Agent': 'Mozilla/5.0', 'Referer': SITE + '/'})
    for attempt in range(3):
        ctx.checkpoint()
        try:
            with urlopen(request, timeout=15) as response:
                if urlsplit(response.geturl()).hostname != 'www.theamall.com':
                    raise CrawlError('공식몰 외부로 이동했습니다.')
                data = response.read(12_000_001)
            if len(data) > 12_000_000:
                raise CrawlError('공식몰 상품 응답 용량 초과')
            ctx.checkpoint()
            return data.decode('utf-8-sig')
        except HTTPError as exc:
            exc.close()
            if exc.code not in (500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
        ctx.log('일시적인 통신 오류로 재시도합니다. ' + path, 'WARNING')


def discover(ctx, code):
    page = fetch(ctx, '/goods/search?' + urlencode(dict(cate=1, sword=code)))
    total = re.search(r"""\btotalPage\s*=\s*['"]?(\d+)""", page)
    if not total:
        raise CrawlError('공식몰 검색 응답을 확인할 수 없습니다.')
    pages = int(total[1])
    if pages > 30:
        raise CrawlError('검색 결과가 너무 많습니다. 기본 품번을 확인하세요.')
    if not pages:
        return []
    ids = []
    for node in BeautifulSoup(page, 'html.parser').select('a[data-goods-no][href], li.item a[href]'):
        link = urlsplit(urljoin(SITE, node['href']))
        if link.hostname != 'www.theamall.com' or link.path != '/goods/detail':
            continue
        if node.get('data-page-type', 'SEARCH') != 'SEARCH':
            continue
        brand = node.select_one('.brand')
        if brand and brand.get_text(strip=True).upper() not in ('EGOIST', '에고이스트'):
            continue
        ids.append(parse_qs(link.query).get('gno', [''])[0])
    for number in range(2, pages + 1):
        result = json.loads(fetch(ctx, '/goods/search_goods_ajax', dict(
            spage=number, psize=24, cate=1, addMonth='2 MONTH', psort='sort_asc',
            filterType='', list='', scate=0, sword=code)))
        ids.extend(str(row.get('NO', '')) for row in result['data'])
    return list(dict.fromkeys(gno for gno in ids if gno.isdigit()))


def product(ctx, code):
    ids = discover(ctx, code)
    if not ids:
        raise CrawlError('에고이스트 공홈 검색 결과 없음 · ' + code)
    for gno in ids:
        path = '/goods/detail?' + urlencode(dict(gno=gno, cate=139))
        page = fetch(ctx, path)
        marker = re.search(r'\bvar\s+model\s*=\s*', page)
        if not marker:
            raise CrawlError('공식 상품 데이터 확인 실패 · ' + SITE + path)
        model, _ = json.JSONDecoder().raw_decode(page, marker.end())
        item = model.get('contentsmap') or {}
        if (str(item.get('BRANDIDX')) == '1' and str(item.get('BRANDNAME')).strip().upper() == 'EGOIST'
                and str(item.get('GOODSCODE')).strip().upper() == code
                and str(model.get('var', {}).get('goodsNo')) == gno):
            yield SITE + path, model, page


def values(text):
    return list(dict.fromkeys(v.strip() for v in (text or '').split(',') if v.strip()))


def color(label):
    # stockCode is the site's option index. Never derive codes from color initials.
    match = re.fullmatch(r'(.+?)\s*\(([A-Za-z]{2}|\d{2,3})\)', label)
    if match:
        return dict(color_name=match[1].strip(), color_code=match[2])
    match = re.fullmatch(r'([A-Za-z]{2}|\d{2,3})\s*\((.+)\)', label)
    if match:
        return dict(color_name=match[2].strip(), color_code=match[1])
    return dict(color_name=label, color_code='')


def option_rows(ctx, gno, **params):
    result = json.loads(fetch(ctx, '/common/ajax/optionItem_ajax',
                              dict(gno=gno, closeGoods=0, eventCode='', **params)))
    if not isinstance(result.get('list'), list):
        raise CrawlError('색상별 옵션 응답 확인 실패')
    return result['list']


def option_text(row):
    parts = str(row.get('value') or '').split(':')
    return parts[3].strip() if len(parts) >= 4 else str(row.get('text') or '').strip()


def palette(ctx, model):
    options = {o['optionname']: values(o.get('optionitems')) for o in model.get('goodsOptionList') or []}
    colors = {label: color(label) for label in options.get('색상', [])}
    if not colors:
        raise CrawlError('공식 색상 옵션이 없습니다.')
    sizes = options.get('사이즈', [])
    if not ctx.enabled('size') or not sizes:
        return list(colors.values())
    if len(colors) == 1 or len(sizes) == 1:
        for entry in colors.values():
            entry['size'] = ','.join(sizes)
        return list(colors.values())

    # Global sizes can be a union. Resolve each color separately, retaining sold-out options.
    gno = model['var']['goodsNo']
    try:
        parents = {option_text(row): row for row in option_rows(ctx, gno)}
    except (OSError, ValueError) as exc:
        ctx.log('사이즈 옵션 조회 실패 · ' + str(exc), 'WARNING')
        parents = {}
    for label, entry in colors.items():
        try:
            row = parents[label]
            children = option_rows(ctx, gno, coption=row['value'], prePrice=row['price'], stockCode=row['stockCode'])
            selected = list(dict.fromkeys(option_text(child) for child in children))
            if not selected or not all(selected):
                raise CrawlError('공식 사이즈 목록 없음')
            entry['size'] = ','.join(selected)
        except (OSError, ValueError, KeyError) as exc:
            ctx.log(label + ' 사이즈 확인 실패로 빈칸 처리 · ' + str(exc), 'WARNING')
    return list(colors.values())


def image_url(src):
    url = urljoin(CDN, str(src or '').strip())
    parsed = urlsplit(url)
    if parsed.scheme in ('https', 'http') and parsed.hostname in HOSTS and not parsed.username and not parsed.password:
        return parsed._replace(scheme='https', fragment='').geturl()
    return ''


def image_tag(url):
    return '<img src="' + escape(url, quote=True) + '" style="max-width:100%;height:auto">'


def text(html):
    return ' '.join(BeautifulSoup(str(html or ''), 'html.parser').stripped_strings)


def size_table(model, page):
    groups = {}
    for row in model.get('goodsSizeList') or []:
        labels = tuple(row.get('SIZETITLENAMELIST') or values(row.get('TITLENAME')))
        if labels and row.get('SIZETITLE'):
            groups.setdefault(labels, []).append(row)
    if not groups:
        return ''
    result = ['<h3>실측사이즈</h3>']
    area = BeautifulSoup(page, 'html.parser').select_one('.js-detailer-size-area')
    if area:
        for node in area.select('img[src^="/img/sizeChart/"]'):
            result.append(image_tag(urljoin(SITE, node['src'])))
    for labels, rows in groups.items():
        result.append('<table><thead><tr><th>사이즈(cm)</th>')
        result.extend('<th>' + escape(str(label)) + '</th>' for label in labels)
        result.append('</tr></thead><tbody>')
        for row in rows:
            result.append('<tr><th>' + escape(str(row['SIZETITLE'])) + '</th>')
            for i in range(1, len(labels) + 1):
                cell = row.get('SIZE' + str(i))
                result.append('<td>' + escape('' if cell is None else str(cell)) + '</td>')
            result.append('</tr>')
        result.append('</tbody></table>')
    if area:
        for node in area.select('p'):
            note = node.get_text(' ', strip=True)
            if '측정' in note and not NON_PRODUCT.search(note):
                result.append('<p>' + escape(note) + '</p>')
    return ''.join(result)


def detail(model, page):
    item = model['contentsmap']
    images = {}
    for source in (item.get('CONTENT'), item.get('MOBILE_CONTENT')):
        if not source:
            continue
        images.clear()
        doc = BeautifulSoup(unescape(source) if '<img' not in source.lower() else source, 'html.parser')
        for node in doc.select('img'):
            url = image_url(node.get('data-src') or node.get('src'))
            path = urlsplit(url).path
            label = path + ' ' + str(node.get('alt') or '') + ' ' + str(node.get('title') or '')
            if not re.fullmatch(r'/(?:data/)?external/ego/.+|/data/editor/\d{6}/[^/]+', path, re.I):
                continue
            if path == CAMPAIGN or NON_PRODUCT.search(label) or not re.search(r'\.(?:jpe?g|png|webp|gif)$', path, re.I):
                continue
            images[url] = bool(SIZE_IMAGE.search(label))
        if images and not all(images.values()):
            break
    if not images or all(images.values()):
        raise CrawlError('공식 상세페이지 상품 본문 이미지가 없습니다.')
    parts = [image_tag(url) for url in images]
    if not any(images.values()):
        parts.append(size_table(model, page))
    pairs = []
    for row in model.get('goodsNotifyList') or []:
        key, value = text(row.get('notifyname')), text(row.get('notifydata'))
        if key and value and not re.search('배송|교환|반품|환불', key):
            pairs.append('<tr><th>' + escape(key) + '</th><td>' + escape(value) + '</td></tr>')
    if pairs:
        parts.append('<h3>상품정보고시</h3><table><tbody>' + ''.join(pairs) + '</tbody></table>')
    return ''.join(parts)


def gallery_urls(model):
    item = model['contentsmap']
    if item.get('IMGB'):
        yield '/data/goods/' + item['IMGB'], item.get('IMGBORG')
    for row in model.get('goodsImageList') or []:
        if row.get('goodsno') and str(row['goodsno']) != str(model['var']['goodsNo']):
            continue
        if row.get('imgfname'):
            yield (row.get('imgpath') or '') + row['imgfname'], row.get('imgforiname')


def check_photo(ctx, url):
    result = check_public_image(url, timeout=10, retries=1, checkpoint=ctx.checkpoint, tls_compatibility=True)
    # Some CDN connections reset immediately. Only retry transient resets,
    # never a confirmed missing file, denial or invalid image.
    if result['status'] == 'unknown' and re.search(r'10054|connection reset', str(result['reasons']), re.I):
        result = check_public_image(url, timeout=6, retries=2, checkpoint=ctx.checkpoint, tls_compatibility=True)
    if result['status'] != 'accessible':
        return None, ' / '.join(result['reasons']) or '공개 이미지 확인 실패'
    width, height = result['width'], result['height']
    if (result['format'] not in ('JPEG', 'PNG', 'WEBP') or min(width, height) < 500
            or max(width, height) > 1.8 * min(width, height)):
        return None, f'사진 규격 미달 ({width}×{height})'
    with Image.open(BytesIO(result['data'])) as image:
        if getattr(image, 'is_animated', False):
            return None, '움직이는 이미지'
    return hashlib.sha256(result['data']).digest(), ''


def gallery(ctx, models):
    urls = {}
    for model in models:
        for src, name in gallery_urls(model):
            url = image_url(src)
            label = str(name or '') + ' ' + urlsplit(url).path
            if (url and len(url) <= 200 and not NON_PRODUCT.search(label)
                    and not re.search(r'사이즈|상품고시|size[_-]?chart|measurement|notice|collage', label, re.I)):
                urls[url] = None
    hashes = set()
    photos = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for url, (digest, reason) in zip(urls, pool.map(lambda u: check_photo(ctx, u), urls)):
            ctx.checkpoint()
            if reason:
                ctx.log('갤러리 제외 · ' + reason + ' · ' + url, 'WARNING')
            elif digest not in hashes:
                hashes.add(digest)
                photos.append(url)
    if not photos:
        raise CrawlError('규격을 통과한 공식 갤러리 사진이 없습니다.')
    return photos


def _crawl(ctx):
    code = str(ctx.product_code).strip().upper()
    if not re.fullmatch(r'E[A-Z0-9]{7}', code):
        raise CrawlError('에고이스트 기본 품번 8자리를 입력하세요. 예시 ES4TD007')
    ctx.stage('에고이스트 공식몰 품번 검색')
    matches = list(product(ctx, code))
    if not matches:
        raise CrawlError('브랜드와 품번이 정확히 일치하는 상품이 없습니다. ' + code)
    url, first, _ = matches[0]
    name = re.sub(r'\[[^\]]*\]', ' ', first['contentsmap']['GOODSNAME'])
    name = clean_product_name(name, ['EGOIST', '에고이스트'], [code])
    if not name:
        raise CrawlError('상품명 확인 실패')
    record = dict(product_code=code, product_name=name, product_url=url)
    ctx.stage(code + ' 색상 및 선택 항목 수집')
    colors = {}
    for _, model, _ in matches:
        for entry in palette(ctx, model):
            current = colors.setdefault((entry['color_name'], entry['color_code']), entry)
            if entry.get('size'):
                current['size'] = ','.join(values(current.get('size', '') + ',' + entry['size']))
    options = list(colors.values())
    if ctx.enabled('size'):
        sizes = {entry.get('size') for entry in options}
        if len(sizes) == 1:
            record['size'] = next(iter(sizes))
    models = [model for _, model, _ in matches]

    def common_price(key):
        prices = {amount((model.get('goodsPrice') or {}).get(key)) for model in models}
        if len(prices) == 1 and None not in prices:
            return next(iter(prices))
        ctx.log(('정상가' if key == 'RETAILPRICE' else '판매가') + ' 확인 불가 또는 상품별 가격 상이 · 빈칸 처리', 'WARNING')

    if ctx.enabled('price'):
        record['price'] = common_price('SALEPRICE')
    if ctx.enabled('regular_price'):
        record['regular_price'] = common_price('RETAILPRICE')
    if ctx.enabled('detail_page'):
        record['detail_page'] = ''.join(dict.fromkeys(detail(model, page) for _, model, page in matches))
    if getattr(ctx, 'metadata_only', False):
        ctx.emit_metadata(record, options)
        return
    ctx.stage(code + ' 공식 갤러리 확인')
    photos = gallery(ctx, models)
    for photo in photos:
        ctx.checkpoint()
        ctx.emit_unmapped(dict(record), options, photo, shared_detail_html=record.get('detail_page', ''))
    ctx.log(f'{code} · 색상 {len(options)}개 · 사진 {len(photos)}장 · 수동 색상 매핑', 'SUCCESS')


def crawl(ctx):
    try:
        _crawl(ctx)
    except Exception as exc:
        ctx.fail_item(f'{ctx.product_code} · {exc}')
        raise
