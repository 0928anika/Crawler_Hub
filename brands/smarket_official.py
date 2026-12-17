PORTAL_API_VERSION = 1
"""에스마켓 (www.smarket.co.kr, 고도몰 멀티브랜드 신발·의류몰) — 자동 색상 매핑

2026-12-17 앱 브라우저로 실사이트 확인(M2503=7853/7854/7855, CD1515=8541, KI5248=9079 등 26개 상품 표본):
- 색상마다 독립 상품(goodsNo). 공식 품번 = 상품 정보의 '자체상품코드'(예 M2503, CD1515, BE5KD3HEX1), 색상 = '컬러'(IVORY / 004 / WWT).
- 검색: goods_search.php?keyword=품번 → 색상별 상품 전부. '품번-색상'으로는 검색 안 됨(앞 품번으로 검색 후 색상 필터).
  일부 상품(예 아디다스 KI5248)은 품번 검색에 안 잡힘 → 상품번호(goodsNo)·상품 URL 입력도 받음.
- 사이즈: select[name=optionSnoInput] 표시값('[품절]' 표기 제거, 품절 포함).
- 가격: hidden set_goods_price(판매가) / set_goods_fixedPrice(정가).
- 사진: .slider_goods_nav 썸네일 t50_{no}_detail_*.jpg → 원본 {no}_detail_*.jpg(600x600). 색상당 1~6장.
  최근 등록 상품(9185~ 등)은 godomall-storage…/goods/{no}/image/detail/(thumb/){no}_detail_*.jpg 형식 — 같이 인정.
- 상세(#detail .txt-manual): 맨 위 공통 배너(data/detail/product_top_*, editor/goods/common-content 이벤트)와
  esmplus sretail/info 공통 가이드는 제외, 상품별 에디터 이미지(data/editor/goods/…, esmplus sretail/SMARKET/…)는 유지.
  상품별 영역에 섞인 가로형 이벤트 배너(예 아디다스 사은품 910x436)는 가로세로비로 제외.
  + '상품필수 정보'(.datail_table th/td 2쌍씩) → 2열 고시표(쇼핑몰 A/S·고객센터 행 제외).
"""
REVISION = '2026-12-17-smarket-2'

import html
import re
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from crawler_rules import check_public_image, gallery_slots, validate_gallery_image

SITE = 'https://www.smarket.co.kr'
SHOP_HOSTS = {'www.smarket.co.kr', 'smarket.co.kr', 'm.smarket.co.kr'}
CDN = re.compile(r'^cdn-saas-web-[\d-]+\.cdn-nhncommerce\.com$')
DETAIL_SKIP = re.compile(r'/data/detail/|/common-content/|/sretail/info/|/data/skin/', re.I)
BANNER_ASPECT = 1.6
NOTICE_SKIP = re.compile(r'A\s*/?\s*S|CS\s*문의|고객센터|문의처', re.I)
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'


def fetch(ctx, url):
    parts = urlsplit(url)
    if parts.hostname not in SHOP_HOSTS or parts.scheme != 'https':
        raise ValueError('에스마켓 공식몰 주소 확인 실패: ' + url)
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with urlopen(Request(url, headers={'User-Agent': UA}), timeout=15) as response:
                final = response.geturl()
                if urlsplit(final).hostname not in SHOP_HOSTS:
                    raise ValueError('에스마켓 공식몰 외부로 이동했습니다.')
                body = response.read(5000001)
                if len(body) > 5000000:
                    raise ValueError('공식 응답 크기 초과')
                return body.decode(response.headers.get_content_charset() or 'utf-8-sig', 'replace'), final
        except OSError:
            if attempt:
                raise


def view_url(number):
    return SITE + '/goods/goods_view.php?' + urlencode({'goodsNo': number})


def search(ctx, keyword):
    first = SITE + '/goods/goods_search.php?' + urlencode({'keyword': keyword})
    pending, seen, numbers = [first], set(), []
    while pending:
        url = pending.pop(0)
        if url in seen:
            continue
        if len(seen) >= 20:
            raise ValueError('공식 검색 페이지 한도 초과')
        seen.add(url)
        source, final = fetch(ctx, url)
        doc = BeautifulSoup(source, 'html.parser')
        for link in doc.select('.goods_list_cont a[href*="goodsNo="]'):
            number = parse_qs(urlsplit(urljoin(final, link['href'])).query).get('goodsNo', [''])[0]
            if number.isdigit() and number not in numbers:
                numbers.append(number)
        for link in doc.select('.pagination a[href]'):
            target = urljoin(final, link['href'])
            parsed = urlsplit(target)
            if parsed.hostname in SHOP_HOSTS and parsed.path == '/goods/goods_search.php' and parse_qs(parsed.query).get('keyword') == [keyword]:
                pending.append(target)
    return numbers


def text_of(node):
    return re.sub(r'\s+', ' ', node.get_text(' ', strip=True)).strip() if node else ''


def info_fields(doc):
    fields = {}
    for dl in doc.select('.item_detail_list dl'):
        key, value = text_of(dl.find('dt')), text_of(dl.find('dd'))
        if key and key not in fields:
            fields[key] = value
    return fields


def brand_of(value):
    # '몰링블링 | MOLING BLING [브랜드 바로가기]' → '몰링블링 | MOLING BLING'
    return re.sub(r'\[\s*브랜드 바로가기\s*\]', '', value or '').strip()


def color_code_of(color):
    return color if re.fullmatch(r'[0-9]{2,4}|[A-Z]{2,3}', color) else ''


def size_label(text):
    text = re.sub(r'\[\s*품절\s*\]', '', text or '')
    text = re.sub(r'\s+', ' ', text).strip()
    return 'FREE' if text.upper() in ('F', 'FF', 'FREE', 'FFF') else text


def sizes_of(doc):
    sizes = []
    for option in doc.select('select[name="optionSnoInput"] option'):
        value = option.get('value', '')
        if not value or value.startswith('='):
            continue
        label = size_label(value.split('^|^')[-1] if '^|^' in value else option.get_text(' ', strip=True))
        if label and label not in sizes:
            sizes.append(label)
    return sizes


def amount(doc, name):
    node = doc.select_one('input[name="%s"]' % name)
    try:
        value = int(float(str(node.get('value', '')).replace(',', ''))) if node else 0
    except ValueError:
        value = 0
    return value or None


def category_of(doc):
    node = doc.select_one('input[name="cateCd"]')
    code = (node.get('value') or '').strip() if node else ''
    if not re.fullmatch(r'\d{3,}', code):
        return ''
    names = {}
    for link in doc.select('a[href*="goods_list.php?cateCd="]'):
        found = re.search(r'cateCd=(\d+)', link['href'])
        label = text_of(link)
        if found and label and found[1] not in names:
            names[found[1]] = label
    trail = [names[code[:i]] for i in range(3, len(code) + 1, 3) if code[:i] in names]
    return ' > '.join(trail)


def gallery_photo(url, number):
    """이 상품번호의 갤러리 원본만. 썸네일 주소는 원본(600x600)으로 바꿈.
    - 예전 상품: cdn-saas-…/data/goods/25/05/22/7855/t50_7855_detail_036.jpg
    - 최근 상품(2026-12~): godomall-storage…/goods/9191/image/detail/thumb/9191_detail_025.jpg"""
    parts = urlsplit(url)
    host, path = parts.hostname or '', parts.path
    if parts.scheme != 'https':
        return ''
    if CDN.match(host) and '/data/goods/' in path:
        path = path.replace('/t50_', '/')
        ok = re.search(r'/' + re.escape(number) + r'/' + re.escape(number) + r'_(?:detail|main|list)_[^/]+$', path)
    elif host == 'godomall-storage.cdn-nhncommerce.com':
        path = path.replace('/image/detail/thumb/', '/image/detail/')
        ok = re.search(r'/goods/' + re.escape(number) + r'/image/detail/' + re.escape(number) + r'_detail_[^/]+$', path)
    else:
        return ''
    return 'https://' + host + path if ok else ''


def gallery_urls(doc, final, number):
    urls = []
    for img in doc.select('.item_photo_info_sec .img_photo_big img, .item_photo_info_sec .slider_goods_nav img'):
        raw = img.get('data-src') or img.get('src') or ''
        url = gallery_photo(urljoin(final, raw), number)
        if url and url not in urls:
            urls.append(url)
    return urls


def detail_allowed(url):
    parts = urlsplit(url)
    host, path = parts.hostname or '', parts.path
    if parts.scheme not in ('http', 'https') or DETAIL_SKIP.search(path):
        return False
    if CDN.match(host):
        return '/smarket' in path and '/data/editor/' in path
    if host in SHOP_HOSTS:
        return path.startswith('/data/editor/')
    if host == 'godomall-storage.cdn-nhncommerce.com':
        return '/editor/goods/' in path
    if host in ('ai.esmplus.com', 'gi.esmplus.com'):
        return path.lower().startswith('/sretail/smarket/')
    return False


def detail_images(ctx, doc, final):
    area = doc.select_one('#detail .detail_explain_box') or doc.select_one('#detail')
    urls, kept = [], []
    for img in area.select('img') if area else []:
        raw = img.get('data-src') or img.get('src') or ''
        url = urljoin(final, raw.strip())
        if url.startswith('http://'):
            url = 'https://' + url[7:]
        if raw and detail_allowed(url) and url not in urls:
            urls.append(url)
    for url in urls:
        result = check_public_image(url, timeout=10, retries=1, checkpoint=ctx.checkpoint)
        if result['status'] != 'accessible':
            ctx.log('상세 이미지 조회 실패로 제외: ' + url + ' / ' + ', '.join(result['reasons']), 'WARNING')
            continue
        width, height = result.get('width') or 0, result.get('height') or 0
        if height and width / height > BANNER_ASPECT:
            ctx.log('상세의 가로형 배너 제외(%dx%d): %s' % (width, height, url), 'INFO')
            continue
        kept.append(url)
    return kept


def notice_table(doc):
    table = doc.select_one('#detail .datail_table table') or doc.select_one('.detail_info_box table')
    pairs = []
    for tr in table.select('tr') if table else []:
        cells = tr.find_all(['th', 'td'], recursive=False)
        for i in range(0, len(cells) - 1, 2):
            if cells[i].name != 'th':
                continue
            key, value = text_of(cells[i]), text_of(cells[i + 1])
            if key and value and not NOTICE_SKIP.search(key) and key not in dict(pairs):
                pairs.append((key, value))
    if not pairs:
        return ''
    rows = ''.join('<tr><th style="width:30%;background:#f5f5f5;border:1px solid #ddd;padding:6px;text-align:left">' + html.escape(k)
                   + '</th><td style="border:1px solid #ddd;padding:6px">' + html.escape(v) + '</td></tr>' for k, v in pairs)
    return '<h3>상품정보고시</h3><table style="width:100%;border-collapse:collapse"><tbody>' + rows + '</tbody></table>'


def detail_body(ctx, doc, final):
    images = detail_images(ctx, doc, final)
    if not images:
        ctx.log('상품별 상세 이미지가 없습니다(공통 배너만 있음): ' + final, 'WARNING')
    notice = notice_table(doc)
    if not notice:
        ctx.log('공식 상품필수 정보 표 없음: 상세에서 생략', 'WARNING')
    body = ''.join('<p><img src="' + html.escape(u, quote=True) + '" alt="상품 상세" style="max-width:100%;height:auto"></p>' for u in images)
    return '<div>' + body + notice + '</div>' if body or notice else ''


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


def parse_input(raw):
    """품번 / 품번-색상 / 상품번호 / 상품 URL → (품번, 색상, 상품번호 목록)."""
    text = str(raw or '').strip()
    if re.match(r'https?://', text, re.I):
        parts = urlsplit(text)
        number = parse_qs(parts.query).get('goodsNo', [''])[0]
        if parts.hostname not in SHOP_HOSTS or not number.isdigit():
            raise ValueError('에스마켓 상품 URL(goods_view.php?goodsNo=…)을 입력하세요.')
        return '', '', [number]
    text = text.upper().replace(' ', '')
    if not re.fullmatch(r'[A-Z0-9]+(?:[-_][A-Z0-9]+)?', text):
        raise ValueError('에스마켓 품번을 입력하세요(예: M2503, CD1515-004, 상품번호 7855).')
    return text, '', []


def candidates(ctx, code):
    """검색 → 자체상품코드 일치. 안 잡히면 '품번-색상' 분리, 짧은 숫자는 상품번호로 재시도."""
    tries = [(code, '')]
    split = re.fullmatch(r'([A-Z0-9]+)[-_]([A-Z0-9]+)', code)
    if split:
        tries = [(split[1], split[2]), (code, '')]
    for style, color in tries:
        numbers = search(ctx, style)
        if numbers:
            return style, color, numbers, True
    if code.isdigit() and len(code) <= 6:
        return '', '', [code], False
    return (tries[0][0], tries[0][1], [], True)


def crawl(ctx):
    raw = str(ctx.product_code).strip()
    code, color_filter, numbers = parse_input(raw)
    ctx.log('에스마켓 코드 버전: ' + REVISION, 'INFO')
    ctx.stage('에스마켓 공식 품번 검색: ' + raw)
    by_search = False
    if not numbers:
        code, color_filter, numbers, by_search = candidates(ctx, code)
    if not numbers:
        message = ('에스마켓 검색 결과 없음: ' + raw + ' (일부 상품은 품번 검색이 안 됩니다. 상품번호나 상품 URL로 다시 입력하세요)')
        ctx.fail_item(message)
        raise ValueError(message)
    emitted, failures = set(), []
    for number in numbers:
        ctx.checkpoint()
        try:
            source, final = fetch(ctx, view_url(number))
        except (ValueError, OSError) as exc:
            failures.append(number + ' / 상품 페이지 조회 실패: ' + str(exc))
            continue
        doc = BeautifulSoup(source, 'html.parser')
        info = info_fields(doc)
        style = info.get('자체상품코드', '').strip().upper()
        color = info.get('컬러', '').strip()
        title = doc.select_one('.item_detail_tit h3')
        if not title or not style:
            if not by_search:
                failures.append(number + ' / 상품 정보(자체상품코드) 없음')
            continue
        if by_search and style != code:
            ctx.log('품번 불일치 검색 결과 제외: ' + style + ' / ' + final, 'INFO')
            continue
        if color_filter and color.upper() != color_filter:
            continue
        key = (style, color)
        if key in emitted:
            continue
        try:
            ctx.stage('에스마켓 색상 수집: ' + style + ' ' + color)
            record = dict(product_code=style, product_name=text_of(title), product_url=final,
                          color=color, color_name=color, color_code=color_code_of(color))
            record['브랜드'] = brand_of(info.get('브랜드', ''))
            if ctx.enabled('size'):
                sizes = sizes_of(doc)
                if not sizes:
                    ctx.log('공식 사이즈 옵션 없음: ' + final, 'WARNING')
                record['size'] = ','.join(sizes)
            if ctx.enabled('price'):
                record['price'] = amount(doc, 'set_goods_price')
            if ctx.enabled('regular_price'):
                record['regular_price'] = amount(doc, 'set_goods_fixedPrice')
            if ctx.enabled('category'):
                record['category'] = category_of(doc)
            if ctx.enabled('detail_page'):
                record['detail_page'] = detail_body(ctx, doc, final)
            if ctx.enabled('main_image') or ctx.enabled('additional_images'):
                main, extras, warning = color_gallery(ctx, gallery_urls(doc, final, number), '색상별 독립 상품 페이지의 공식 갤러리: ' + style + ' ' + color)
                if warning:
                    ctx.log(warning, 'WARNING')
                if ctx.enabled('main_image'):
                    record['main_image'] = main or ''
                if ctx.enabled('additional_images'):
                    record['additional_images'] = ','.join(extras)
            ctx.emit_result(record)
            emitted.add(key)
        except (ValueError, OSError) as exc:
            message = number + ' / ' + str(exc)
            failures.append(message)
            ctx.fail_item(message)
    if failures and not emitted:
        raise RuntimeError('수집 실패: ' + ' / '.join(failures))
    if failures:
        ctx.log('일부 상품 미완료: ' + ' / '.join(failures), 'WARNING')
    if not emitted:
        message = '공식 품번·색상과 일치하는 상품 없음: ' + raw
        ctx.fail_item(message)
        raise ValueError(message)
