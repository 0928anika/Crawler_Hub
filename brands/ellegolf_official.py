PORTAL_API_VERSION = 1
"""엘르골프 (DLM1947 공식몰 www.dlm1947.com, ELLE GOLF 카테고리 cateCd=016) — 자동 색상 매핑(01 프롬프트)

pat_official(같은 몰 PAT 브랜드)과 같은 고도몰 구조. 2026-12-03 앱 브라우저로 실사이트 확인(6M45231=1000023212, 6K72003, 6J65201):
- 품번: .item_detail_tit .prd-goodscd(예 6M45231), 브랜드 .prd-brand = 'ELLE GOLF'(같은 몰의 PAT 등 다른 브랜드 제외).
- 색상: optionNo_0 '블랙(199)'(괄호 숫자 = 공식 색상코드), option data-img-src(img_s/{품번}_{코드}_01.jpg)와
  같은 파일명의 갤러리 img_l 사진(2000x3000)으로 색상 연결. 색상당 갤러리 사진은 1장뿐(추가이미지는 그 컷 반복, 경고 기록).
- 사이즈: goods_ps.php option_select(색상별, 품절 포함, 노출 y).
- 상세: 본문 product/{품번}*.jpg + HTML 상품고시(.product-info-wrap dl: 색상·사이즈·세탁방법·제조사·제조국·품질보증기준·
  A/S 책임자·제품코드·원단정보) → 2열 표 + 사이즈(.size-file-img 측정 그림 → .size-chart-wrap 표 → 단위·유의사항).
"""
REVISION = '2026-12-03-ellegolf-1'

import html
import json
import re
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from crawler_rules import check_public_image, gallery_slots, validate_gallery_image

SITE = 'https://www.dlm1947.com'
SHOP_HOSTS = {'www.dlm1947.com', 'dlm1947.com'}
IMAGE_HOSTS = SHOP_HOSTS | {'ellegotr8125.cdn-nhncommerce.com'}


def fetch(ctx, url, data=None):
    if urlsplit(url).hostname not in SHOP_HOSTS or urlsplit(url).scheme != 'https':
        raise ValueError('DLM1947 공식몰 주소 확인 실패')
    headers = {'User-Agent': 'Mozilla/5.0'}
    if data is not None:
        headers.update({'X-Requested-With': 'XMLHttpRequest', 'Referer': SITE + '/goods/goods_view.php'})
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with urlopen(Request(url, data=data, headers=headers), timeout=15) as response:
                final = response.geturl()
                if urlsplit(final).hostname not in SHOP_HOSTS:
                    raise ValueError('DLM1947 공식몰 외부로 이동했습니다.')
                body = response.read(5000001)
                if len(body) > 5000000:
                    raise ValueError('공식 응답 크기 초과')
                return body.decode(response.headers.get_content_charset() or 'utf-8-sig'), final
        except OSError:
            if attempt:
                raise


def search(ctx, code):
    first = SITE + '/goods/goods_search.php?' + urlencode({'keyword': code})
    pending, seen, products = [first], set(), {}
    while pending:
        url = pending.pop(0)
        if url in seen:
            continue
        if len(seen) >= 30:
            raise ValueError('공식 검색 페이지 한도 초과')
        seen.add(url)
        source, final = fetch(ctx, url)
        doc = BeautifulSoup(source, 'html.parser')
        for link in doc.select('.goods_list_cont .item_cont a[href]'):
            target = urlsplit(urljoin(final, link['href']))
            number = parse_qs(target.query).get('goodsNo', [''])[0]
            if target.hostname in SHOP_HOSTS and target.path == '/goods/goods_view.php' and number.isdigit():
                products[number] = SITE + target.path + '?' + urlencode({'goodsNo': number})
        for link in doc.select('.pagination a[href]'):
            target = urljoin(final, link['href'])
            parsed = urlsplit(target)
            if parsed.hostname in SHOP_HOSTS and parsed.path == '/goods/goods_search.php' and parse_qs(parsed.query).get('keyword') == [code]:
                pending.append(target)
    return products


def product_images(doc, selector, final):
    for node in doc.select(selector):
        raw = node.get('data-src') or node.get('src')
        if raw:
            url = urljoin(final, raw)
            if urlsplit(url).hostname in IMAGE_HOSTS and urlsplit(url).scheme == 'https':
                yield url


def color_options(doc):
    for option in doc.select('.prd-option-wrap dl'):
        label = option.find('dt')
        if label and label.get_text(strip=True) == '색상':
            return [node for node in option.select('select option[value]') if node['value'].strip()]
    return []


def size_options(ctx, doc, number, color):
    for group in doc.select('.prd-option-wrap dl'):
        label = group.find('dt')
        if not label or label.get_text(strip=True) != '사이즈':
            continue
        values = [n['value'].strip() for n in group.select('select option[value]') if n['value'].strip()]
        if values:
            return ','.join(dict.fromkeys(values))
        if not color:
            return ''
        payload = urlencode({'mode': 'option_select', 'optionVal[]': color, 'optionKey': '0',
                             'goodsNo': number, 'mileageFl': ' c'}).encode()
        source, _ = fetch(ctx, SITE + '/goods/goods_ps.php', payload)
        result = json.loads(source)
        if str(result.get('nextKey')) != '1' or not isinstance(result.get('nextOption'), list):
            raise ValueError('공식 색상별 사이즈 응답 확인 실패')
        flags = result.get('optionViewFl') or []
        return ','.join(dict.fromkeys(str(v) for i, v in enumerate(result['nextOption'])
                                      if v and (i >= len(flags) or flags[i] == 'y')))
    return ''


def price(doc, selector):
    node = doc.select_one(selector)
    value = node.get_text(strip=True).replace(',', '') if node else ''
    return int(value) if value.isdecimal() and int(value) else None


def text_of(node):
    return re.sub(r'\s+', ' ', node.get_text(' ', strip=True)).strip() if node else ''


def notice_table(doc):
    """공식 PRODUCT INFO(.product-info-wrap dl dt/dd) → 항목·값 2열 표. 같은 영역이 PC/모바일 두 번 있어 첫 영역만."""
    box = doc.select_one('.product-info-wrap')
    pairs = []
    for dl in box.select('dl') if box else []:
        key, value = text_of(dl.find('dt')), text_of(dl.find('dd'))
        if key and value and key not in dict(pairs):
            pairs.append((key, value))
    if box and not pairs:
        raise ValueError('공식 상품고시(PRODUCT INFO)가 있으나 항목을 읽지 못했습니다(파싱 실패).')
    if not pairs:
        return ''
    rows = ''.join('<tr><th style="width:30%;background:#f5f5f5;border:1px solid #ddd;padding:6px;text-align:left">' + html.escape(k) +
                   '</th><td style="border:1px solid #ddd;padding:6px">' + html.escape(v) + '</td></tr>' for k, v in pairs)
    return '<h3>상품정보고시</h3><table style="width:100%;border-collapse:collapse"><tbody>' + rows + '</tbody></table>'


def size_section(doc, final):
    """측정 그림(.size-file-img) → 공식 사이즈표(.size-chart-wrap table, 머리글·단위 보존) → 유의사항(짧은 주석)."""
    wrap = doc.select_one('.size-chart-wrap')
    if not wrap:
        return ''
    parts = ['<h3>사이즈</h3>']
    figure = doc.select_one('.size-file-img img')
    if figure is not None:
        url = urljoin(final, figure.get('data-src') or figure.get('src') or '')
        if urlsplit(url).hostname in IMAGE_HOSTS:
            parts.append('<p><img src="' + html.escape(url, quote=True) + '" alt="사이즈 측정 위치" style="max-width:100%;height:auto"></p>')
    unit = wrap.select_one('.find-tit em')
    if unit:
        parts.append('<p>' + html.escape(text_of(unit)) + '</p>')
    table = wrap.find('table')
    rows = []
    for tr in table.find_all('tr') if table else []:
        cells = []
        for cell in tr.find_all(['th', 'td'], recursive=False):
            span = ''.join(' %s="%s"' % (a, cell[a]) for a in ('rowspan', 'colspan') if str(cell.get(a, '')).isdigit())
            cells.append('<%s%s style="border:1px solid #ddd;padding:4px">%s</%s>' % (cell.name, span, html.escape(text_of(cell)), cell.name))
        if cells:
            rows.append('<tr>' + ''.join(cells) + '</tr>')
    if table is not None and not rows:
        raise ValueError('공식 사이즈표가 있으나 행을 읽지 못했습니다(파싱 실패).')
    if rows:
        parts.append('<table style="width:100%;border-collapse:collapse;text-align:center"><tbody>' + ''.join(rows) + '</tbody></table>')
    notes = [text_of(li) for li in wrap.select('.chart-guide li')][:4]
    if notes:
        parts.append('<ul>' + ''.join('<li>' + html.escape(n) + '</li>' for n in notes) + '</ul>')
    return ''.join(parts)


def detail_body(ctx, doc, final, code):
    urls = []
    for url in product_images(doc, '#detail .detail_explain_box .txt-manual img, .detail_explain_box .txt-manual img', final):
        path = PurePosixPath(urlsplit(url).path)
        if path.parent.name.lower() == 'product' and re.fullmatch(
                re.escape(code) + r'(?:[_-][A-Za-z0-9_-]+)?', path.stem, re.I):
            if url not in urls:
                urls.append(url)
    if not urls:
        ctx.log('품번이 확인되는 상세 본문 이미지가 없습니다.', 'WARNING')
    body = ''.join('<p><img src="' + html.escape(url, quote=True)
                   + '" alt="상품 상세" style="max-width:100%;height:auto"></p>' for url in urls)
    notice, sizes = notice_table(doc), size_section(doc, final)
    if not notice:
        ctx.log('공식 상품고시(PRODUCT INFO) 영역 없음: 상세에서 생략', 'WARNING')
    if not sizes:
        ctx.log('공식 사이즈표(SIZE INFO) 영역 없음: 상세에서 생략', 'WARNING')
    return body + notice + sizes


def color_gallery(ctx, urls, evidence):
    accepted = []
    for url in urls:
        result = check_public_image(url, timeout=8, retries=1, checkpoint=ctx.checkpoint)
        if result['status'] != 'accessible':
            ctx.log('상품 사진 조회 실패: ' + url + ' / ' + ', '.join(result['reasons']), 'WARNING')
            continue
        validation = validate_gallery_image(
            result['data'], role='product_shot', mapping_verified=True, single_shot_verified=True,
            mapping_evidence=evidence, content_evidence='공식 상품 사진 영역의 개별 컷')
        if validation['passed']:
            accepted.append(dict(url=url, validation=validation))
        else:
            ctx.log('갤러리 규격 제외: ' + url + ' / ' + ', '.join(validation['reasons']), 'WARNING')
    return gallery_slots(accepted)


def crawl(ctx):
    code = str(ctx.product_code).strip().upper()
    if not re.fullmatch(r'[A-Z0-9]+', code):
        raise ValueError('엘르골프 품번을 입력하세요(예: 6M45231).')
    ctx.log('엘르골프 코드 버전: ' + REVISION, 'INFO')
    ctx.stage('엘르골프 공식 품번 검색: ' + code)
    emitted = set()
    failures = []
    for number, url in search(ctx, code).items():
        ctx.checkpoint()
        source, final = fetch(ctx, url)
        doc = BeautifulSoup(source, 'html.parser')
        item_code = doc.select_one('.item_detail_tit .prd-goodscd')
        brand = doc.select_one('.item_detail_tit .prd-brand')
        title = doc.select_one('.item_detail_tit h3')
        if not item_code or item_code.get_text(strip=True).upper() != code:
            continue
        if not brand or brand.get_text(strip=True).upper() != 'ELLE GOLF' or not title:
            ctx.log('ELLE GOLF가 아닌 상품 제외: ' + final, 'INFO')
            continue
        common = dict(product_code=code, product_name=title.get_text(' ', strip=True), product_url=final)
        heading = doc.select_one('meta[property="og:title"]')
        if heading and heading.get('content'):
            common['원본 상품명'] = heading['content'].strip()
        if ctx.enabled('price'):
            common['price'] = price(doc, '.price-box .prd-price strong')
        if ctx.enabled('regular_price'):
            common['regular_price'] = price(doc, '.price-box .prd-price-custom del span')
        if ctx.enabled('category'):
            common['category'] = ' > '.join(n.get_text(' ', strip=True) for n in doc.select('.location_wrap .location_tit a') if n.get_text(strip=True))
        if ctx.enabled('detail_page'):
            common['detail_page'] = detail_body(ctx, doc, final, code)
        wants_images = ctx.enabled('main_image') or ctx.enabled('additional_images')
        photos = list(dict.fromkeys(product_images(doc, '.item_photo_info_sec #mainImage img, .item_photo_info_sec .slider_goods_nav img', final))) if wants_images else []
        for option in color_options(doc):
            value = option['value'].strip()
            match = re.fullmatch(r'(.*?)\s*\(([0-9]+)\)', value)
            color, color_code = (match[1].strip(), match[2]) if match else (value, '')
            if value in emitted:
                continue
            try:
                ctx.stage('엘르골프 색상 수집: ' + value)
                record = dict(common, color=color, color_name=color, color_code=color_code)
                if ctx.enabled('size'):
                    record['size'] = size_options(ctx, doc, number, value)
                if wants_images:
                    thumb = PurePosixPath(urlsplit(option.get('data-img-src', '')).path).name
                    mapped = [photo for photo in photos if thumb and PurePosixPath(urlsplit(photo).path).name == thumb]
                    main, extras, warning = color_gallery(ctx, mapped, '공식 색상 옵션 썸네일과 동일 파일명: ' + value)
                    if warning:
                        ctx.log(warning, 'WARNING')
                    if ctx.enabled('main_image'):
                        record['main_image'] = main or ''
                    if ctx.enabled('additional_images'):
                        record['additional_images'] = ','.join(extras)
                ctx.emit_result(record)
                emitted.add(value)
            except (ValueError, OSError) as exc:
                message = value + ' / ' + str(exc)
                failures.append(message)
                ctx.fail_item(message)
    if failures:
        raise RuntimeError('일부 색상 미완료: ' + ' / '.join(failures))
    if not emitted:
        message = '공식 ELLE GOLF 품번과 색상 옵션을 확인할 수 없습니다: ' + code
        ctx.fail_item(message)
        raise ValueError(message)
