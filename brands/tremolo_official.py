PORTAL_API_VERSION = 1
"""트레몰로 공식몰(tremoloofficial.com, 세정 Cafe24) — 하이브리드 색상 매핑

2026-12-17 앱 브라우저로 실사이트 확인(상품 22개 표본, TRNFU3Z9411=2684 등):
- 상품마다 색상 1개(색상별로 품번이 따로 있음). 상품명 끝 '_품번'(예 TR저지 자켓_TRNFU3Z9411)으로 품번 확인.
  모델명·브랜드 항목은 없음. 품번 검색 결과가 없으면 검색 결과 영역 자체가 없음.
- 옵션: option_stock_data 이름 ['색상','사이즈'] 값 ['NAVY(56)','095'].
  정장 SET 상품은 ['상의','하의'] 사이즈 조합이며 색상 옵션·상품명 품번이 없음(품번은 상세 이미지 폴더 TGBGA3W9511_SET).
  → SET은 '품번_SET'(예 TGBGA3W9511_SET)으로 입력하면 상의 품번으로 검색 후 SET만 고름. 상품번호(2761)·URL도 가능.
- 가격: 상품정보 표 '판매가'(쿠폰 적용 '최적할인가'는 사용 안 함) / '소비자가'.
- 사진: .imgArea 의 product/big(대표, 1200x1600) + extra/big(추가). product/small 은 대표의 목록용 사본이라 제외.
- 상세(#prdDetail): images.sejungglobal.com/sejung/TREMOLO/{품번}/{품번}_5x·6x·7x·D, /sejung/info/{품번}_INFO,
  /sejung/size/{품번}_S 만 사용. 상단 브랜드 배너·공지(banner/header, banner/notice)와 배송 배너(banner/footer) 제외.
  #desctable 고시는 '상세참조'뿐인 행을 빼고 남는 행만 표로.
- 2026 신상품(예 TCHAL26F8421 = 3919 브라운·3920 블루): 상품명 '…_품번(색상)', 색상마다 페이지가 따로 있지만
  옵션에는 두 색상이 다 있음. 상세 폴더는 품번+색상코드(TCHAL26F842153) → 상품명 괄호 색상·폴더 색상코드로
  그 페이지의 색상만 골라 자동 연결.
"""
import ast
import hashlib
import html
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from crawler_rules import check_public_image

SITE = 'https://tremoloofficial.com'
HOSTS = ('tremoloofficial.com', 'www.tremoloofficial.com', 'm.tremoloofficial.com')
IMAGE_HOSTS = ('ecimg.cafe24img.com', 'tremoloofficial.com', 'www.tremoloofficial.com')
DETAIL_HOST = 'images.sejungglobal.com'
REVISION = '2026-12-17-tremolo-2'
# '…_TRNFU3Z9411' 또는 2026 신상품 '…_TCHAL26F8421(블루)'(괄호 = 그 페이지의 색상)
NAME_CODE = re.compile(r'[_\s]([A-Z]{2,4}[A-Z0-9]{5,12}(?:_SET)?)\s*(?:\(([^()]+)\))?\s*$', re.I)
UNKNOWN = re.compile(r'^(?:상세\s*(?:참조|참고|설명|페이지)|-|없음)$')


class CrawlError(ValueError):
    pass


def fetch(ctx, url):
    url = quote(url, safe=":/?=&%+;,@!~*'()-._")
    if urlsplit(url).hostname not in HOSTS:
        raise CrawlError('공식몰 외부 페이지 요청')
    for attempt in range(3):
        ctx.checkpoint()
        try:
            with build_opener().open(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=25) as response:
                final = response.geturl()
                if urlsplit(final).hostname not in HOSTS:
                    raise CrawlError('공식몰 외부 이동')
                data = response.read(8_000_001)
            if len(data) > 8_000_000:
                raise CrawlError('페이지 응답 용량 초과')
            return data.decode('utf-8-sig'), final
        except HTTPError as exc:
            if exc.code in (404, 410):
                raise CrawlError('상품 페이지 없음(HTTP ' + str(exc.code) + '): ' + url) from exc
            if exc.code not in (500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
        ctx.log('공식 페이지 일시 오류 재시도: ' + url, 'WARNING')


def soup(source):
    return BeautifulSoup(source, 'html.parser')


def field(doc, label):
    for row in doc.select('.infoArea tr, .xans-product-detaildesign tr'):
        key, value = row.find('th'), row.find('td')
        if key and value and key.get_text(' ', strip=True) == label and not value.find('select'):
            return value.get_text(' ', strip=True)
    return ''


def product_url(number):
    return SITE + '/product/detail.html?' + urlencode({'product_no': number})


def number_of(link):
    parts = urlsplit(link)
    query = parse_qs(parts.query).get('product_no', [''])[0]
    if query.isdigit():
        return query
    match = re.search(r'/product/[^/]+/(\d+)(?:/|$)', unquote(parts.path))
    return match[1] if match else ''


def search(ctx, code):
    queue = [SITE + '/product/search.html?' + urlencode({'keyword': code})]
    seen, numbers = set(), []
    while queue:
        url = queue.pop(0)
        if url in seen:
            continue
        if len(seen) >= 20:
            raise CrawlError('검색 20페이지 한도 초과')
        seen.add(url)
        source, final = fetch(ctx, url)
        doc = soup(source)
        scope = doc.select_one('.xans-search-result')
        if scope is None:
            return numbers  # 검색 결과 0건이면 결과 영역 자체가 없음
        for node in scope.select('.prdList .name a[href]'):
            link = urljoin(final, node['href'])
            number = number_of(link)
            if urlsplit(link).hostname in HOSTS and number and number not in numbers:
                numbers.append(number)
        for node in doc.select('.xans-search-paging a[href]'):
            link = urljoin(url, node['href'])
            query = parse_qs(urlsplit(link).query)
            page = (query.get('page') or [''])[0]
            if query.get('keyword') == [code] and page.isdigit():
                link = SITE + '/product/search.html?' + urlencode({'keyword': code, 'page': str(int(page))})
                if link not in seen and link not in queue:
                    queue.append(link)
    return numbers


def detail_images(doc, final):
    area = doc.select_one('#prdDetail')
    urls = []
    for node in area.select('img') if area else []:
        raw = node.get('ec-data-src') or node.get('data-src') or node.get('src') or ''
        url = quote(urljoin(final, raw.strip()), safe=":/?=&%+;,@!~*'()-._")
        if url.startswith('http://'):
            url = 'https://' + url[7:]
        if urlsplit(url).hostname == DETAIL_HOST and url not in urls:
            urls.append(url)
    return urls


def folder_code(urls):
    for url in urls:
        match = re.match(r'/sejung/TREMOLO/([A-Za-z0-9_]+)/', unquote(urlsplit(url).path), re.I)
        if match:
            return match[1].upper()
    return ''


def product_code(name, urls):
    """상품명 끝 품번 → 없으면(정장 SET 등) 상세 이미지 품번 폴더."""
    match = NAME_CODE.search(name or '')
    return match[1].upper() if match else folder_code(urls)


def name_color_hint(name):
    match = NAME_CODE.search(name or '')
    return (match[2] or '').strip() if match else ''


def page_color(colors, code, name, urls):
    """옵션에 여러 색상이 있어도 이 페이지 색상이 확인되면 그 색상만. 상세 폴더 '품번+색상코드' → 상품명 괄호 색상 순."""
    folder = folder_code(urls)
    suffix = folder[len(code):] if folder.startswith(code) and folder != code else ''
    hint = name_color_hint(name)
    for test in (lambda c: suffix and c['color_code'] == suffix.upper(),
                 lambda c: hint and c['color_name'].replace(' ', '').upper() == hint.replace(' ', '').upper()):
        found = [c for c in colors if test(c)]
        if len(found) == 1:
            return found
    return colors


def clean_name(raw, code):
    name = re.sub(r'\[[^\]]*\]', '', raw)
    for token in (code, code.replace('_SET', ''), 'TREMOLO', '트레몰로'):
        if token:
            name = re.sub(r'(?<![A-Z0-9])' + re.escape(token) + r'(?![A-Z0-9])', '', name, flags=re.I)
    return re.sub(r'\s+', ' ', name).strip(' -_/') or raw.strip()


def stock_rows(source):
    match = re.search(r"\bvar\s+option_stock_data\s*=\s*('(?:\\.|[^'\\])*')", source)
    if not match:
        raise CrawlError('공식 원본 옵션 재고 데이터 없음')
    try:
        data = json.loads(ast.literal_eval(match[1]))
    except (ValueError, SyntaxError, TypeError) as exc:
        raise CrawlError('공식 옵션 JSON 해석 실패') from exc
    if not isinstance(data, dict) or not data:
        raise CrawlError('공식 옵션 후보 없음')
    return list(data.values())


NAME_COLORS = ('네이비', '블랙', '차콜', '다크그레이', '그레이', '베이지', '브라운', '카멜', '블루', '화이트', '아이보리', '카키',
               '그린', '와인', '버건디', '네이비스트라이프', '실버', '라이트그레이', '다크네이비')


def name_color(name):
    """색상 옵션이 없는 정장 SET: 상품명 속 색상 단어(가장 긴 것). 없으면 빈칸."""
    found = [c for c in NAME_COLORS if c in (name or '')]
    return max(found, key=len) if found else ''


def color_label(label):
    match = re.fullmatch(r'(.+?)\s*\(([A-Z0-9]{1,4})\)', label, re.I)
    if match:
        return dict(color_name=match[1].strip(), color_code=match[2].upper())
    return dict(color_name=label, color_code='')


def palette(source):
    """[{color_name, color_code, sizes, prices}] — SET(상의/하의)은 색상 없이 '상의 …/하의 …' 한 묶음."""
    colors, tops, bottoms, set_prices = {}, [], [], []
    for row in stock_rows(source):
        names = row.get('option_name_original') or row.get('option_name')
        values = row.get('option_value_orginal') or row.get('option_value_original')
        if not isinstance(names, list) or not isinstance(values, list) or len(names) != len(values):
            raise CrawlError('공식 옵션 이름/값 구조 변경')
        opts = {str(k).strip(): str(v).strip() for k, v in zip(names, values)}
        price = row.get('option_price')
        if '상의' in opts or '하의' in opts:
            for bucket, key in ((tops, '상의'), (bottoms, '하의')):
                if opts.get(key) and opts[key] not in bucket:
                    bucket.append(opts[key])
            set_prices.append(price)
            continue
        color = opts.get('색상') or opts.get('컬러') or ''
        size = opts.get('사이즈') or ''
        if not color:
            raise CrawlError('공식 색상 옵션 누락: ' + ', '.join(opts))
        entry = colors.setdefault(color, dict(**color_label(color), sizes=[], prices=[]))
        if size and size not in entry['sizes']:
            entry['sizes'].append(size)
        entry['prices'].append(price)
    if tops or bottoms:
        size = ' / '.join(part for part in ('상의 ' + ','.join(tops) if tops else '', '하의 ' + ','.join(bottoms) if bottoms else '') if part)
        colors['SET'] = dict(color_name='', color_code='', sizes=[size], prices=set_prices, set=True)
    return list(colors.values())


def gallery_urls(doc, final):
    """대표(product/big) + 추가(extra/big). 같은 파일명의 extra/small은 extra/big이 없을 때만."""
    urls, stems = [], set()
    nodes = doc.select('.imgArea img')
    for kind in ('/web/product/big/', '/web/product/extra/big/', '/web/product/extra/small/'):
        for node in nodes:
            raw = node.get('ec-data-src') or node.get('data-src') or node.get('src') or ''
            url = quote(urljoin(final, raw.strip()), safe=":/?=&%+;,@!~*'()-._")
            parts = urlsplit(url)
            stem = parts.path.rsplit('/', 1)[-1]
            if parts.hostname in IMAGE_HOSTS and kind in parts.path and stem not in stems:
                stems.add(stem)
                urls.append(url)
    return urls


def checked(ctx, url, cache, detail=False):
    key = (url, detail)
    if key not in cache:
        cache[key] = check_public_image(url, timeout=25, retries=2, max_bytes=64 * 1024 * 1024 if detail else 10_000_000,
                                        checkpoint=ctx.checkpoint)
    result = cache[key]
    if result['status'] != 'accessible':
        raise CrawlError('이미지 조회 미완료: ' + url + ' / ' + ', '.join(result.get('reasons', [])))
    if result.get('format') not in ('JPEG', 'PNG', 'WEBP'):
        raise CrawlError('지원하지 않는 이미지 형식: ' + url)
    if not detail:
        w, h = result['width'], result['height']
        if min(w, h) < 500 or max(w, h) / min(w, h) > 1.8:
            raise CrawlError('갤러리 이미지 크기/비율 기준 미달(%dx%d): %s' % (w, h, url))
    return result


def gallery(ctx, doc, final, cache):
    photos, seen = [], set()
    for url in gallery_urls(doc, final):
        try:
            result = checked(ctx, url, cache)
        except CrawlError as exc:
            ctx.log(str(exc), 'WARNING')
            continue
        digest = hashlib.sha256(result['data']).hexdigest()
        if digest not in seen:
            seen.add(digest)
            photos.append(url)
    if not photos:
        raise CrawlError('유효 공식 갤러리 이미지 없음')
    return photos


def detail_urls(urls, code):
    keep = []
    for url in urls:
        path = unquote(urlsplit(url).path)
        filename = path.rsplit('/', 1)[-1]
        if not path.startswith('/sejung/') or '/banner/' in path.lower():
            continue
        if not re.fullmatch(re.escape(code) + r'(?:[_-][A-Z0-9가-힣]+)*\.(?:jpe?g|png|webp)', filename, re.I):
            continue
        if re.search(r'shipping|delivery|교환|배송|반품', path, re.I):
            continue
        keep.append(url)
    return keep


def notice_table(doc):
    rows = []
    for tr in doc.select('#prdDetail #desctable tr'):
        cells = tr.find_all(['td', 'th'], recursive=False)
        if len(cells) != 2:
            continue
        key, value = (cell.get_text(' ', strip=True) for cell in cells)
        if key and value and not UNKNOWN.match(value) and not re.search(r'문의|A\s*/?\s*S', key):
            rows.append('<tr><th style="width:30%;background:#f5f5f5;border:1px solid #ddd;padding:6px;text-align:left">'
                         + html.escape(key) + '</th><td style="border:1px solid #ddd;padding:6px">' + html.escape(value) + '</td></tr>')
    return '<table style="width:100%;border-collapse:collapse"><tbody>' + ''.join(rows) + '</tbody></table>' if rows else ''


def detail(ctx, doc, final, code, cache):
    urls = detail_urls(detail_images(doc, final), code)
    if not urls:
        raise CrawlError('공식 품번 상세 이미지 없음: ' + code)
    parts = []
    for url in urls:
        checked(ctx, url, cache, True)
        parts.append('<p><img src="' + html.escape(url, quote=True) + '" alt="상품 상세정보" style="max-width:100%;height:auto"></p>')
    parts.append(notice_table(doc))
    markup = '<div>' + ''.join(parts) + '</div>'
    if len(markup.encode('utf-16-le')) // 2 > 32767:
        raise CrawlError('상세 HTML 엑셀 셀 한도 초과')
    return markup


def extra_slots(photos):
    extras = list(photos[1:6] or photos[:1])
    while len(extras) < 5:
        extras.append(extras[-1])
    return ','.join(extras)


def amount(value):
    match = re.search(r'([\d,]+)\s*원', value or '')
    number = int(match[1].replace(',', '')) if match else 0
    return number or None


def category(doc):
    crumbs = [n.get_text(' ', strip=True) for n in doc.select('.xans-product-headcategory li')]
    return ' > '.join(c for c in crumbs if c and c not in ('홈', 'HOME', '현재 위치'))


def parse_input(raw):
    text = str(raw or '').strip()
    if re.match(r'https?://', text, re.I):
        parts = urlsplit(text)
        number = number_of(text)
        if parts.hostname not in HOSTS or not number:
            raise CrawlError('트레몰로 공식몰 상품 URL을 입력하세요.')
        return '', [number]
    text = text.upper().replace(' ', '')
    if not text:
        raise CrawlError('품번이 비어 있습니다')
    if text.isdigit() and len(text) <= 6:
        return '', [text]  # 상품번호(정장 SET 등 품번 검색이 안 되는 상품)
    if not re.fullmatch(r'[A-Z0-9_-]+', text):
        raise CrawlError('품번(예: TRNFU3Z9411), 상품번호 또는 상품 URL을 입력하세요.')
    return text, []


def collect(ctx, number, code, cache):
    source, final = fetch(ctx, product_url(number))
    doc = soup(source)
    raw = field(doc, '상품명')
    if not raw:
        raise CrawlError('공식 상품명 누락: ' + final)
    images = detail_images(doc, final)
    actual = product_code(raw, images)
    if code and actual != code:
        ctx.log('품번 불일치 검색 결과 제외: ' + (actual or '품번 없음') + ' / ' + raw, 'INFO')
        return 0
    if not actual:
        raise CrawlError('상품명과 상세 이미지에서 품번을 확인할 수 없습니다: ' + raw)
    canonical = doc.select_one('link[rel="canonical"]')
    link = canonical['href'] if canonical and canonical.get('href') and urlsplit(canonical['href']).hostname in HOSTS else final
    colors = palette(source)
    if len(colors) > 1:
        picked = page_color(colors, actual, raw, images)
        if len(picked) == 1:
            ctx.log('옵션에 ' + str(len(colors)) + '색상이 있지만 이 페이지 색상만 수집: ' + picked[0]['color_name'] + '(' + picked[0]['color_code'] + ')', 'INFO')
        colors = picked
    hint = name_color_hint(raw)
    name = clean_name(re.sub(r'\(\s*' + re.escape(hint) + r'\s*\)\s*$', '', raw) if hint else raw, actual)
    record = {'product_code': actual, 'product_name': name, 'product_url': link, '원본 상품명': raw}
    if ctx.enabled('price'):
        record['price'] = amount(field(doc, '판매가'))
    if ctx.enabled('regular_price'):
        record['regular_price'] = amount(field(doc, '소비자가'))
    if ctx.enabled('category'):
        record['category'] = category(doc)
    if ctx.enabled('detail_page'):
        folder = folder_code(images)
        record['detail_page'] = detail(ctx, doc, final, folder if folder.startswith(actual) else actual, cache)
    wants = ctx.enabled('main_image') or ctx.enabled('additional_images')
    photos = gallery(ctx, doc, final, cache) if wants else []
    if len(colors) == 1 or not wants:
        for color in colors:
            if color.get('set'):
                color = dict(color, color_name=name_color(raw) or '단일색상')
                ctx.log('정장 SET: 색상 옵션이 없어 상품명의 색상(' + color['color_name'] + ')을 쓰고 상의/하의 사이즈를 함께 기재합니다.', 'WARNING')
            row = dict(record, color=color['color_name'], color_name=color['color_name'], color_code=color['color_code'])
            if ctx.enabled('size'):
                row['size'] = ','.join(color['sizes'])
            if ctx.enabled('main_image'):
                row['main_image'] = photos[0]
            if ctx.enabled('additional_images'):
                row['additional_images'] = extra_slots(photos)
            ctx.emit_result(row)
    else:
        choices = [dict(color_name=c['color_name'], color_code=c['color_code'],
                        **({'size': ','.join(c['sizes'])} if ctx.enabled('size') else {})) for c in colors]
        if ctx.enabled('size'):
            sizes = {','.join(c['sizes']) for c in colors}
            record['size'] = next(iter(sizes)) if len(sizes) == 1 else ''
        for url in photos:
            ctx.emit_unmapped(dict(record), choices, url, shared_detail_html=record.get('detail_page', ''))
    ctx.log(actual + ': ' + str(len(colors)) + '색상, 사진 ' + str(len(photos)) + '장 수집', 'SUCCESS')
    return 1


def _crawl(ctx):
    code, numbers = parse_input(ctx.product_code)
    ctx.allow_automatic_results = True
    ctx.stage('트레몰로 공식 품번 검색: ' + (code or numbers[0]))
    if code:
        numbers = search(ctx, code)
        if not numbers and code.endswith('_SET'):
            numbers = search(ctx, code[:-4])  # 정장 SET은 '품번_SET'으로 검색이 안 되고 상의 품번으로 함께 검색됨
        if not numbers:
            raise CrawlError('공홈 검색 결과 없음: ' + code + ' (정장 SET 등 품번 검색이 안 되는 상품은 상품번호나 상품 URL로 입력하세요)')
    cache, matched, failures = {}, 0, []
    for number in numbers:
        ctx.checkpoint()
        try:
            matched += collect(ctx, number, code, cache)
        except (CrawlError, OSError) as exc:
            if not code:
                raise
            failures.append(number + ' / ' + str(exc))  # 검색 결과 중 한 상품 실패로 나머지를 버리지 않음
    if failures:
        ctx.log('검색 결과 일부 조회 실패: ' + ' / '.join(failures), 'WARNING')
    if not matched:
        raise CrawlError('공홈 검색 후 정확한 품번 일치 없음: ' + code + (' / ' + ' / '.join(failures) if failures else ''))


def crawl(ctx):
    ctx.log('트레몰로 공식몰 ' + REVISION, 'INFO')
    try:
        _crawl(ctx)
    except Exception as exc:
        ctx.fail_item(str(exc))
        raise
