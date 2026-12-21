PORTAL_API_VERSION = 1

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape, unescape
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from crawler_rules import check_public_image, clean_product_name
from regular_price import amount


SITE = 'https://www.dennismall.co.kr'
DETAIL = '/goods/goods_detail.html'
HOSTS = {'dennismall.co.kr', 'www.dennismall.co.kr'}
SKU = r'[A-Z0-9]{5,24}'
BANNER = re.compile(r'notice|intro|banner|delivery|shipping|exchange|return|coupon|event|배송|교환|반품|공지|사은품', re.I)


class ProductError(Exception):
    """상품 조회와 수집 실패 사유를 개별 품번 로그에 전달한다."""


def text(node):
    return node.get_text(' ', strip=True) if node else ''


def page(ctx, url, params=None, referer=SITE):
    headers = {'User-Agent': 'Mozilla/5.0', 'Referer': referer}
    if params is not None:
        headers['X-Requested-With'] = 'XMLHttpRequest'
    request = Request(url, data=urlencode(params).encode() if params is not None else None, headers=headers)
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with urlopen(request, timeout=10) as response:
                raw = response.read(5_000_001)
            ctx.checkpoint()
            if len(raw) > 5_000_000:
                raise ProductError('공식몰 페이지 용량 초과 · ' + url)
            return BeautifulSoup(raw.decode('utf-8-sig', 'replace'), 'html.parser')
        except HTTPError as exc:
            exc.close()
            if attempt or exc.code < 500:
                raise ProductError(f'공식몰 HTTP {exc.code} · {url}') from exc
        except (OSError, IncompleteRead) as exc:
            if attempt:
                raise ProductError(f'공식몰 통신 실패 · {url} · {exc}') from exc


def search(ctx, sku):
    referer = SITE + '/goods/goods_list.html?kwd=' + sku
    for number in range(1, 11):
        params = dict(currentPage=number, pagesize=20, cate1='', cate2='', cate3='', sort='', kwd=sku)
        doc = page(ctx, SITE + '/goods/ajax_goods_list.html', params, referer)
        total = doc.select_one('#totolcnt')
        if not total or not total.get('value', '').isdigit():
            raise ProductError('품번 검색 응답 형식 확인 실패 · ' + sku)
        for link in doc.select('.product .product_title a[href]'):
            # 공식 목록의 {link} 자리에는 사이트 스크립트가 상세 경로를 삽입한다.
            match = re.fullmatch(r'(?:\{link\}|/goods/goods_detail\.html\?gidx=)(\d+)', link['href'])
            if not match:
                continue
            title = text(link).upper()
            if re.search(r'(?<![A-Z0-9])' + re.escape(sku) + r'(?![A-Z0-9])', title):
                return match[1]
        if number * 20 >= int(total['value']):
            return None
    raise ProductError('검색 결과가 너무 많습니다. 전체 품번이나 상품 링크를 입력하세요.')


def product(ctx, query):
    requested = color = ''
    if query.lower().startswith(('http://', 'https://')):
        parts = urlsplit(query)
        ids = parse_qs(parts.query).get('gidx', [])
        if (parts.netloc.lower() not in HOSTS or parts.path != DETAIL or len(ids) != 1
                or not re.fullmatch(r'[0-9]+', ids[0])):
            raise ProductError('데니스골프 공식몰 상품 상세 링크를 입력하세요.')
        gidx = ids[0]
    else:
        match = re.fullmatch(f'({SKU})(?:[_-]([A-Z0-9]{{1,4}}))?', query.upper())
        if not match:
            raise ProductError('품번 또는 데니스골프 공식몰 상세 링크를 입력하세요.')
        requested, color = match.groups()
        ctx.stage('데니스골프 품번 검색 · ' + requested)
        gidx = search(ctx, requested)
        if not gidx:
            raise ProductError('공식몰에서 일치하는 품번을 찾지 못했습니다 · ' + requested)
    url = SITE + DETAIL + '?gidx=' + gidx
    ctx.stage('공식 상품과 색상 확인 · ' + gidx)
    doc = page(ctx, url)
    title = text(doc.select_one('h4.product_title'))
    number = doc.select_one('input[name="gidx"]')
    if not title or not number or number.get('value') != gidx:
        raise ProductError('상품 상세 조회 실패 또는 상품번호 불일치 · ' + url)
    script = '\n'.join(node.get_text() for node in doc.find_all('script') if not node.get('src'))
    code = re.search(r"goods_cd\s*:\s*['\"](" + SKU + r")['\"]", script, re.I)
    suffix = re.search(r'(?:_|\s)(' + SKU + r')\s*$', title, re.I)
    sku = (code or suffix)[1].upper() if code or suffix else ''
    if not sku or (requested and sku != requested) or (suffix and suffix[1].upper() != sku and '_' in title):
        raise ProductError(f'공식 상품 품번 불일치 · {requested or gidx} / {sku or title}')
    title = re.sub(r'[_\s-]*' + re.escape(sku) + r'\s*$', '', title, flags=re.I)
    name = clean_product_name(title, ['데니스골프', '데니스', 'DENNIS GOLF', 'DENNIS'], [sku])
    name = re.sub(r'^\d{2}(?:SS|FW)\s*신상\s*', '', name, flags=re.I)
    if not name:
        raise ProductError('공식 상품명 확인 실패 · ' + sku)
    return doc, script, dict(product_code=sku, product_name=name, product_url=url), gidx, color


def options(ctx, doc, script, gidx, requested, url):
    colors = {}
    for node in doc.select('.color-opt input[name="color"][value]'):
        values = node['value'].split('^')
        if len(values) < 2:
            continue
        code, name = values[0].strip().upper(), values[1].strip()
        if code and name:
            colors[code] = dict(color_name=name, color_code=code)
    if not colors:
        raise ProductError('공식 색상 옵션을 확인할 수 없습니다 · ' + url)
    if requested and requested not in colors:
        raise ProductError('공식 옵션에 없는 색상코드 · ' + requested)
    selected = [colors[requested]] if requested else list(colors.values())
    if ctx.enabled('size'):
        flag = re.search(r"""saleyn\s*:\s*['"]([YN])['"]""", script, re.I)
        ctx.stage('색상별 사이즈 조회')
        for color in selected:
            code = color['color_code']
            if not flag:
                raise ProductError('사이즈 조회 조건을 확인할 수 없습니다 · ' + url)
            data = dict(gidx=gidx, color_cd=code, saleyn=flag[1])
            result = page(ctx, SITE + '/goods/ajax_get_size.html', data, url)
            # 품절 옵션도 원래 순서에 포함한다. ^ 뒤의 숫자는 재고 수량이다.
            sizes = [o['value'].split('^', 1)[0].strip() for o in result.select('input[name="size"][value]')]
            color['size'] = ','.join(dict.fromkeys(filter(None, sizes)))
            if not color['size']:
                ctx.log(code + ' 공식 사이즈 옵션 없음 · 빈칸으로 저장합니다.', 'WARNING')
    return selected, set(colors)


def image_url(raw):
    if not raw.strip():
        return ''
    parts = urlsplit(urljoin(SITE, unescape(raw.strip())))
    if parts.scheme not in ('https', 'http') or parts.netloc.lower() not in HOSTS | {'jackfield.diskn.com'}:
        return ''
    if BANNER.search(unquote(parts.path).split('/')[-1]):
        return ''
    return quote(parts._replace(fragment='').geturl(), safe=':/?&=%+~@;!-_()')


def photos(doc, script):
    links = [node.get('src', '') for node in doc.select('#detail-img, img[name="detail-img-thumb"]')]
    # 공식 공유 카드가 갤러리와 다른 색상의 대표 사진을 담는 상품도 있다.
    links.extend(re.findall(r"""imageUrl\s*:\s*['"](https?://[^'"]+)['"]""", script))
    return list(dict.fromkeys(filter(None, map(image_url, links))))


def photo_code(url, sku):
    filename = unquote(urlsplit(url).path).rsplit('/', 1)[-1].upper()
    # 품번_DN, 품번_DN(1), 품번_DN_1000, 품번 LM 1 등. 숫자만 붙은 공통 컷은 매핑하지 않는다.
    found = re.fullmatch(re.escape(sku) + r'[_ -]+([A-Z]{2,3})(?:[_ -]+(\d+)|\((\d+)\))?\.(?:JPE?G|PNG|WEBP)', filename)
    if not found:
        return '', 3
    # 단독 상품 정면, 번호가 붙은 컷, 공유용 대표 사진 순으로 정렬한다.
    rank = 2 if found[2] == '1000' else 1 if found[3] or (found[2] and found[2] != '1') else 0
    return found[1], rank


def checked_images(ctx, gallery, body):
    def check(url):
        is_detail = url in body
        for attempt in range(2):
            try:
                result = check_public_image(url, timeout=12, retries=2, checkpoint=ctx.checkpoint,
                                            max_bytes=50_000_000 if is_detail else 10_000_000,
                                            tls_compatibility=True)
                break
            except IncompleteRead as exc:
                if attempt:
                    return None, '이미지 응답 중단 · ' + str(exc)
        if result['status'] != 'accessible':
            return None, ' / '.join(result['reasons'])
        if not is_detail:
            w, h = result['width'], result['height']
            if min(w, h) < 500 or max(w, h) > 1.8 * min(w, h) or result['format'] not in ('JPEG', 'PNG', 'WEBP'):
                return None, f'갤러리 규격 미달 · {w}×{h}'
        return hashlib.sha256(result['data']).digest(), ''

    urls = list(dict.fromkeys(gallery + body))
    accepted = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url, (digest, error) in zip(urls, pool.map(check, urls)):
            ctx.checkpoint()
            if digest:
                accepted[url] = digest
            else:
                ctx.log('이미지 제외 · ' + url + ' · ' + error, 'WARNING')
    return accepted


def assign(ctx, urls, accepted, sku, codes):
    unique = {}
    for url in urls:
        if url not in accepted:
            continue
        code, rank = photo_code(url, sku)
        if code and code not in codes:
            ctx.log('공식 옵션과 일치하지 않는 사진 코드 제외 · ' + code, 'WARNING')
            continue
        if not code and len(codes) == 1:
            code = next(iter(codes))
        digest = accepted[url]
        if digest not in unique:
            unique[digest] = (url, code, rank)
        else:
            previous, old_code, old_rank = unique[digest]
            if old_code and code and old_code != code:
                unique[digest] = (previous, '', 3)
            elif rank < old_rank:
                unique[digest] = (url, code, rank)
    return [(url, code) for url, code, _ in sorted(unique.values(), key=lambda photo: photo[2])]


def collect(ctx):
    doc, script, record, gidx, requested = product(ctx, ctx.product_code.strip())
    sku = record['product_code']
    colors, codes = options(ctx, doc, script, gidx, requested, record['product_url'])
    if ctx.enabled('price'):
        sale = doc.select_one('input[name="sale_price"]')
        record['price'] = amount(sale.get('value') if sale else None) or amount(text(doc.select_one('.description-items .price')))
        if not record['price']:
            ctx.log('공식 판매가 없음 · 빈칸으로 저장합니다.', 'WARNING')
    if ctx.enabled('regular_price'):
        record['regular_price'] = amount(text(doc.select_one('del.del-price')))
        if not record['regular_price']:
            ctx.log('독립 정상가 없음 · 빈칸으로 저장합니다.', 'WARNING')

    gallery, body = [], []
    if not ctx.metadata_only:
        gallery = photos(doc, script)
        gallery = [url for url in gallery if len(url) <= 200]
        if requested:
            gallery = [url for url in gallery if photo_code(url, sku)[0] in ('', requested)]
    if ctx.enabled('detail_page'):
        body = list(dict.fromkeys(filter(None, (image_url(n['src']) for n in doc.select('.goods-detail-img img[src]')))))
    if body or gallery:
        ctx.stage(f'{sku} 공식 사진 확인 · 갤러리 {len(gallery)}장 / 본문 {len(body)}장')
    accepted = checked_images(ctx, gallery, body)
    if ctx.enabled('detail_page'):
        detail = [url for url in body if url in accepted]
        if not detail:
            raise ProductError('상품 상세 본문 이미지를 확인할 수 없습니다 · ' + sku)
        record['detail_page'] = '<div>' + ''.join('<img src="' + escape(url, quote=True) + '">' for url in detail) + '</div>'
        if len(detail) != len(body):
            ctx.fail_item(f'{sku} 상세 본문 이미지 일부 확인 실패 · {len(detail)}/{len(body)}장')
    if ctx.metadata_only:
        ctx.emit_metadata(record, colors)
        return

    candidates = assign(ctx, gallery, accepted, sku, codes)
    if not candidates:
        raise ProductError('사용 가능한 공식 갤러리 사진이 없습니다 · ' + sku)
    by_code = {c['color_code']: c for c in colors}
    linked = {code: [url for url, label in candidates if label == code] for code in by_code}
    if all(linked.values()):
        for code, color in by_code.items():
            urls = linked[code]
            row = dict(record, **color, color=color['color_name'])
            if ctx.enabled('main_image'):
                row['main_image'] = urls[0]
            if ctx.enabled('additional_images'):
                extras = urls[1:6] or urls[:1]
                if len(urls) == 1:
                    ctx.log(code + ' 단독 사진 1장 · 대표 사진을 추가 사진에도 사용합니다.', 'WARNING')
                row['additional_images'] = ','.join(extras + [extras[-1]] * (5 - len(extras)))
            ctx.emit_result(row)
        ctx.log(f'{sku} 공식 색상 {len(colors)}개 사진 자동 연결', 'SUCCESS')
        return

    ctx.log('사진에 색상코드가 없는 옵션은 색상 매핑 화면에서 확인하세요.', 'WARNING')
    if ctx.enabled('size'):
        sizes = {color['size'] for color in colors}
        record['size'] = next(iter(sizes)) if len(sizes) == 1 else ''
    for url, code in candidates:
        ctx.emit_unmapped(dict(record), colors, url, shared_detail_html=record.get('detail_page', ''),
                          mapped_color=by_code.get(code),
                          mapping_evidence='공식 사진 파일명의 품번 및 색상코드 · ' + code if code else '')


def crawl(ctx):
    ctx.allow_automatic_results = True
    try:
        collect(ctx)
    except ProductError as error:
        ctx.fail_item(str(error))
