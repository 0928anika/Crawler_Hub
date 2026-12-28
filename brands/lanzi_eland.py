PORTAL_API_VERSION = 1

from regular_price import collect_regular_price, merge_regular_prices

import hashlib
import html
import io
import json
import re
import statistics
import time
from contextlib import closing, nullcontext
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener, getproxies

from bs4 import BeautifulSoup
from PIL import Image, JpegImagePlugin

SITE = 'https://www.elandmall.co.kr'
BRAND_NO = '1690000175'
CRAWLER_REVISION = '2026-12-28-hdr-offset'
POLICY = {'checked': '2026-11-08', 'source': 'https://marketplace.coupang.com/mba/listing',
          'route': 'WING 웹/엑셀', 'min_side': 500, 'max_bytes': 10000000,
          'formats': ('JPEG', 'PNG', 'WEBP'), 'max_aspect': 1.8,
          'note': '정지 WebP와 비율 1.8은 프로젝트 정책. 등록 승인 보장은 아님.'}
# 실제 조사: LALA25S01 전체 판매자 검색. 링크별 대표사진으로만 배경 판정.
# 상품 상세 통짜 안에 인쇄된 안내문은 이미지 자체의 일부로 유지된다.
# 실제 Hub 화면, 최종 Excel, WING 업로드는 별도 검증 대상이다.


class CrawlError(Exception):
    """현재 입력 행의 수집 오류."""


def open_response(url, connection):
    headers = {'User-Agent': 'Mozilla/5.0'}
    if connection is not None:
        connection.request('GET', Request(url).selector, headers=headers)
        response = connection.getresponse()
        if response.status == 200:
            return response, url
        response.close()
        connection.close()
        if response.status not in (301, 302, 303, 307, 308):
            raise HTTPError(url, response.status, response.reason, response.headers, None)
    response = build_opener().open(Request(url, headers=headers), timeout=20)
    return response, response.geturl()


def fetch(ctx, url, limit=6000000, connection=None):
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https'):
        raise CrawlError('HTTP 이미지/페이지 주소가 아님: ' + url)
    if not (parsed.scheme == 'https' and parsed.netloc == 'item.elandrs.com'
            and parsed.path.startswith('/r/image/item/')):
        connection = None
    attempts = 5 if connection is not None else 3
    for attempt in range(attempts):
        ctx.checkpoint()
        failure = None
        try:
            r, final = open_response(url, connection)
            with r:
                data = r.read(limit + 1)
                if len(data) > limit:
                    if connection is not None:
                        connection.close()
                    raise CrawlError('응답 용량 초과: ' + url)
                if getattr(r, 'length', None):
                    raise ConnectionResetError('응답 본문 수신 중 연결 종료')
                return data, final, r.headers.get('Content-Type', '')
        except HTTPError as e:
            failure = f'HTTP {e.code}: {url}'
            e.close()
            if e.code in (400, 401, 403, 404, 410, 429) or attempt >= 2:
                raise CrawlError(failure) from e
        except (URLError, OSError, HTTPException) as e:
            if connection is not None:
                connection.close()
            failure = f'통신 오류: {url}: {e}'
            if attempt >= 2 and not isinstance(e, ConnectionResetError):
                raise CrawlError(failure) from e
        finally:
            ctx.checkpoint()
        if attempt + 1 == attempts:
            raise CrawlError(failure)
        ctx.log(f'{attempt + 1}차 재시도: ' + failure, 'WARNING')
        time.sleep(.2 * (attempt + 1))
    raise CrawlError('요청 실패: ' + url)


def page(ctx, url):
    data, final, _ = fetch(ctx, url)
    if urlsplit(final).hostname != 'www.elandmall.co.kr':
        raise CrawlError('지정 쇼핑몰 밖으로 이동: ' + final)
    return BeautifulSoup(data.decode('utf-8-sig'), 'html.parser'), final


def search(ctx, code):
    links, seen, signatures = [], set(), set()
    page_no = 1
    while page_no <= 30:
        ctx.stage(f'전체 판매자 상품 검색 {page_no}페이지')
        soup, _ = page(ctx, SITE + '/s/srch?' + urlencode(
            {'q': code, 'size': 100, 'page': page_no, 'from': (page_no - 1) * 100}))
        total_tag = soup.select_one('[data-searchresult-total]')
        if total_tag is None or not re.fullmatch(r'[\d,]+', total_tag.get_text(strip=True)):
            raise CrawlError('검색 결과 건수 없음: 오류/인증 화면 또는 사이트 변경')
        total = int(total_tag.get_text(strip=True).replace(',', ''))
        current = []
        for a in soup.select('a.ui-item__link[href]'):
            u = urljoin(SITE, a['href'])
            p = urlsplit(u)
            q = parse_qs(p.query)
            if p.hostname != 'www.elandmall.co.kr' or p.path != '/i/item' or not q.get('itemNo'):
                continue
            key = (q['itemNo'][0], q.get('lowerVendNo', [''])[0])
            if key not in current:
                current.append(key)
            if u not in links:
                links.append(u)
        signature = tuple(current)
        if total and (not current or signature in signatures):
            raise CrawlError('검색 페이지가 반복되거나 비어 있음: 누락 방지를 위해 중단')
        signatures.add(signature)
        seen.update(current)
        if len(seen) >= total:
            return links
        page_no += 1
    raise CrawlError('검색 30페이지 초과')


def product(ctx, url, code):
    for attempt in range(2):
        soup, final = page(ctx, url)
        parsed = None
        reason = 'itemDetailJson 대입문 없음'
        for script in soup.find_all('script'):
            value = script.string or script.get_text()
            match = re.search(r'\bitemDetailJson\s*=\s*', value)
            if not match:
                continue
            try:
                candidate = json.JSONDecoder().raw_decode(value[match.end():].lstrip())[0]
                data = candidate['itemDetail']
                main = data['itemMain']
                if not isinstance(main, dict):
                    raise TypeError('itemMain이 객체가 아님')
                parsed = data, main
                break
            except (ValueError, KeyError, TypeError) as error:
                reason = '상품 JSON 구조/해석 오류: ' + str(error)
        if parsed is not None:
            data, main = parsed
            if str(main.get('brandNo')) != BRAND_NO:
                ctx.log('다른 브랜드 제외: ' + final, 'INFO')
                return None
            if str(main.get('modelNo', '')).strip().upper() != code:
                ctx.log('다른 공식 품번 제외: ' + str(main.get('modelNo')) + ': ' + final, 'INFO')
                return None
            for target in (url, final):
                query = parse_qs(urlsplit(target).query)
                if str(main.get('itemNo')) != query.get('itemNo', [''])[0]:
                    raise CrawlError('조회 상품 ID와 응답 상품 ID 불일치')
                if query.get('lowerVendNo') and str(main.get('lowerVendNo')) != query['lowerVendNo'][0]:
                    raise CrawlError('조회 링크와 응답 판매자 ID 불일치')
            if not main.get('itemName'):
                raise CrawlError('상품명 누락: ' + final)
            clean_name(main['itemName'], code)
            ctx.log('품번/판매자 확인: ' + final, 'SUCCESS')
            return data, final
        title = soup.title.get_text(' ', strip=True) if soup.title else '(제목 없음)'
        summary = f'{reason}; 응답 제목={title[:160]}; HTML={len(str(soup))}자; 최종 URL={final}'
        if not attempt:
            ctx.log('상품 JSON을 확인하지 못해 1회 재조회: ' + summary, 'WARNING')
            ctx.checkpoint()
            continue
        diagnostic = ''
        output_dir = getattr(ctx, 'output_dir', None)
        if output_dir is not None:
            item_id = parse_qs(urlsplit(url).query).get('itemNo', ['unknown'])[0]
            safe_id = re.sub(r'[^A-Za-z0-9_-]', '_', item_id)
            try:
                root = Path(output_dir)
                root.mkdir(parents=True, exist_ok=True)
                path = root / ('lanzi_debug_' + safe_id + '.html')
                path.write_text(str(soup), encoding='utf-8')
                diagnostic = '; 진단 HTML=' + str(path)
            except OSError as error:
                diagnostic = '; 진단 HTML 저장 실패=' + str(error)
        raise CrawlError('상품 응답에서 필수 JSON을 확인할 수 없습니다. ' + summary + diagnostic)


def options(ctx, main, selected=None):
    params = {'itemNo': main['itemNo'], 'lowerVendNo': main['lowerVendNo'], 'itemTcode': main['itemTcode']}
    if selected is not None:
        params['itemOptionNoList'] = str(selected)
    raw, final, _ = fetch(ctx, SITE + '/v1/item/option/api?' + urlencode(params))
    if urlsplit(final).hostname != 'www.elandmall.co.kr':
        raise CrawlError('옵션 API가 다른 호스트로 이동')
    try:
        data = json.loads(raw)
        if str(data['resultCode']) != '200':
            raise CrawlError('옵션 API 오류: ' + str(data.get('resultMessage')))
        rows = data['data']['itemOption']
        if not isinstance(rows, list) or not rows:
            raise CrawlError('공식 옵션 후보 없음')
        if any(str(o.get('lowerVendNo')) != str(main['lowerVendNo']) or str(o.get('itemNo')) != str(main['itemNo']) for o in rows):
            raise CrawlError('옵션 판매자/상품 ID 불일치')
        return rows
    except (ValueError, KeyError, TypeError) as e:
        raise CrawlError('옵션 JSON 구조 변경') from e


def color_rows(rows):
    result = []
    for o in rows:
        if str(o.get('itemOptionTcode')) != '10':
            raise CrawlError('첫 옵션이 색상인 상품만 지원: 사이트 옵션 구조 확인 필요')
        label = str(o.get('itemOptionName') or '').strip()
        if not label:
            raise CrawlError('공식 색상명 누락')
        # 공식 옵션의 00 WHITE 형식. DB의 itemOptionNo는 색상코드로 쓰지 않는다.
        m = re.fullmatch(r'([A-Z0-9]{2})\s+(.+)', label)
        result.append({'color_name': m[2] if m else label, 'color_code': m[1] if m else ''})
    return result


def clean_name(name, code):
    for token in ('란찌', 'LANZI', code):
        name = re.sub(r'(?<![A-Za-z0-9])' + re.escape(token) + r'(?![A-Za-z0-9])', '', name, flags=re.I)
    name = re.sub(r'\[\s*\]|\(\s*\)', '', name)
    name = re.sub(r'_[^_]+점$', '', name.strip())
    name = re.sub(r'\s+', ' ', name).strip(' _-[]()')
    if not name:
        raise CrawlError('정리 후 실제 상품명이 없음')
    return name


def image_key(url):
    p = urlsplit(html.unescape(url))
    return (p.hostname or '').lower(), p.path.lower()


STUDIO_POLICY = {
    'min_channel': 210, 'min_average': 230, 'color_tolerance': 12,
    'min_border_match': 0.97, 'min_corner_match': 0.95,
}


def studio_background(image):
    """대표 한 장의 바깥 테두리와 모서리만 밝고 균일한지 판정한다."""
    if 'A' in image.getbands() and image.getchannel('A').getextrema()[0] < 255:
        return False, '투명 배경은 밝은 실제 배경으로 확정할 수 없음'
    image = image.convert('RGB')
    image.thumbnail((400, 400))
    width, height = image.size
    pixels = image.load()
    corner_width, corner_height = max(1, width // 20), max(1, height // 20)
    corners = []
    for left, top in ((0, 0), (width-corner_width, 0), (0, height-corner_height), (width-corner_width, height-corner_height)):
        corners.append([pixels[x, y] for x in range(left, left+corner_width) for y in range(top, top+corner_height)])
    samples = [pixel for corner in corners for pixel in corner]
    background = tuple(statistics.median(pixel[channel] for pixel in samples) for channel in range(3))
    if min(background) < STUDIO_POLICY['min_channel'] or sum(background)/3 < STUDIO_POLICY['min_average']:
        return False, f'밝기 부족: 배경 추정 RGB={background}'
    def matches(pixel):
        return max(abs(pixel[channel]-background[channel]) for channel in range(3)) <= STUDIO_POLICY['color_tolerance']
    ratios = [sum(matches(pixel) for pixel in corner)/len(corner) for corner in corners]
    border = [pixels[x, y] for x in range(width) for y in range(height)
              if x < width*.04 or x >= width*.96 or y < height*.04 or y >= height*.96]
    ratio = sum(matches(pixel) for pixel in border)/len(border)
    if ratio < STUDIO_POLICY['min_border_match'] or min(ratios) < STUDIO_POLICY['min_corner_match']:
        return False, f'배경 불균일: RGB={background}, 테두리 일치율={ratio:.3f}, 모서리={ratios}'
    foreground = sum(not matches(pixel) for pixel in image.getdata())/(width*height)
    if foreground < .01:
        return False, '상품이 없는 단색/공백 이미지 의심'
    return True, f'밝고 균일한 배경 RGB={background}, 테두리 일치율={ratio:.3f}'


def seller_exception(ctx, main):
    vendor = getattr(ctx, 'eland_vendor_no', None)
    return bool(vendor) and str(main.get('lowerVendNo') or '').strip().upper() == vendor


def display_color(row):
    return bool(re.fullmatch(r'AA\s+대표(?:칼라|컬러|색상)', str(row.get('itemOptionName') or '').strip(), re.I))


IMAGE_DECODE_ERRORS = (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombError)


def still_format(image, data):
    # Phone Ultra HDR JPEGs contain a small auxiliary gain map. Pillow can
    # report these stills as animated MPOs. Do not accept an arbitrary MPO.
    fmt, animated = image.format, getattr(image, 'is_animated', False)
    if (fmt == 'MPO' and image.n_frames == 2 and b'hdr-gain-map' in data
            and b'GainMap' in data and data.startswith(b'\xff\xd8')):
        width, height = image.size
        try:
            image.seek(1)
        except IMAGE_DECODE_ERRORS:
            # Some store uploads retain a stale MPF offset after the primary
            # JPEG is re-encoded. Check the actual JPEG boundary and decode
            # the auxiliary image independently, never as the main photo.
            boundary = data.rfind(b'\xff\xd9\xff\xd8\xff')
            if boundary < 0:
                raise
            auxiliary = data[boundary + 2:]
            if b'hdr-gain-map' in auxiliary and b'GainMap' in auxiliary:
                # The gain map is a single JPEG. Its own MPF directory may
                # refer back to the parent file, not to this extracted slice.
                with JpegImagePlugin.JpegImageFile(io.BytesIO(auxiliary)) as gain:
                    if gain.mode == 'L' and gain.width < width and gain.height < height:
                        gain.load()
                        return 'JPEG', False
        else:
            if image.mode == 'L' and image.width < width and image.height < height:
                return 'JPEG', False
    return fmt, animated


def usable_photo(info):
    if not info:
        return False
    fmt, width, height, animated, _, signal = info
    return (not signal and fmt in POLICY['formats'] and not animated
            and min(width, height) >= POLICY['min_side']
            and max(width, height) <= POLICY['max_aspect'] * min(width, height))


def image_session():
    # Keep urllib's proxy routing. Direct requests reuse one connection for
    # the batch because the image host often resets new TLS connections.
    if getproxies().get('https'):
        return nullcontext()
    return closing(HTTPSConnection('item.elandrs.com', timeout=20))


def check_photos(ctx, urls, cache):
    pending = [url for url in dict.fromkeys(urls) if url not in cache]
    if pending:
        with image_session() as conn:
            for url in pending:
                cache[url] = image_info(ctx, url, cache, conn)
    return [(url, cache[url][4]) for url in urls if usable_photo(cache[url])]


def studio_gate(ctx, main, cache):
    images = main.get('itemImage') or []
    representatives = [item for item in images if item.get('imageDcode') == '010' and item.get('imagePath')]
    if not representatives:
        if any(item.get('imageDcode') in ('150', '170') for item in images):
            ctx.log(f"매장 사진만 있는 상품 제외 · 예외 판매자 미지정 또는 불일치: {main.get('lowerVendNo')} / {main.get('itemNo')}", 'INFO')
            return False
        raise CrawlError('링크 판정용 공식 대표이미지 010 없음: ' + str(main.get('itemNo')))
    url = urljoin('https://item.elandrs.com/', representatives[0]['imagePath'])
    gate_key = ('studio', url)
    if gate_key in cache:
        passed, reason = cache[gate_key]
        ctx.log(f"링크 {'허용' if passed else '제외'} itemNo={main['itemNo']}: 동일 대표사진 판정 재사용: {reason}", 'INFO')
        return passed
    try:
        with image_session() as conn:
            data, final, content_type = fetch(ctx, url, POLICY['max_bytes'], conn)
    except CrawlError as error:
        ctx.log(f"링크 제외 itemNo={main['itemNo']}: 대표 배경 확인 불가: {error}", 'WARNING')
        return False
    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            fmt, animated = still_format(image, data)
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            passed, reason = studio_background(image)
            signal = content_signal(image)
        if fmt not in POLICY['formats'] or animated or min(width, height) < 500 or max(width, height)/min(width, height) > 1.8 or signal:
            passed, reason = False, '대표이미지 형식/규격/개별 컷 기준 탈락: ' + signal
        cache[url] = (fmt, width, height, animated, hashlib.sha256(data).hexdigest(), signal)
    except IMAGE_DECODE_ERRORS as error:
        raise CrawlError('대표이미지 판정 실패: ' + str(error)) from error
    ctx.log(f"링크 {'허용' if passed else '제외'} itemNo={main['itemNo']}, seller={main['lowerVendNo']}: {reason}: {url}", 'SUCCESS' if passed else 'INFO')
    cache[gate_key] = (passed, reason)
    return passed


def content_signal(im):
    # OCR/의미 인식이 아닌 보수적 보조 검사. 작은 글자 성분이 지배적인
    # 라벨/고시와 전폭 흰 구분선으로 분리된 합성 사진을 제외한다.
    im = im.convert('RGB')
    im.thumbnail((480, 480))
    w, h = im.size
    px = list(im.getdata())
    dark = {i for i, rgb in enumerate(px) if max(rgb) < 170}
    total_dark = len(dark)
    small_count = small_area = 0
    while dark:
        start = dark.pop()
        stack, area = [start], 0
        x0 = x1 = start % w
        y0 = y1 = start // w
        while stack:
            i = stack.pop()
            x, y = i % w, i // w
            area += 1
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for nx, ny in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                j = ny * w + nx
                if 0 <= nx < w and 0 <= ny < h and j in dark:
                    dark.remove(j)
                    stack.append(j)
        if 2 <= area <= 120 and x1-x0 < 32 and y1-y0 < 20:
            small_count += 1
            small_area += area
    if small_count >= 150 and 0 < total_dark < w*h*.16 and small_area > total_dark*.35:
        return '작은 글자 성분이 지배적인 라벨/고시/측정 안내 의심'
    # 밝은 배경 전체가 아닌 내부 구분선 양쪽에 독립 사진 영역이 있는지 확인.
    gray = im.convert('L')
    gray.thumbnail((120, 120))
    for g in (gray, gray.transpose(Image.Transpose.ROTATE_90)):
        a, b = g.size
        values = list(g.getdata())
        for y in range(b//3, b*2//3):
            if sum(v >= 252 for v in values[y*a:(y+1)*a]) < a*.99:
                continue
            upper, lower = values[max(0,y-b//4)*a:y*a], values[(y+1)*a:min(b,y+b//4)*a]
            if upper and lower and sum(v < 220 for v in upper)/len(upper) > .18 and sum(v < 220 for v in lower)/len(lower) > .18:
                return '전폭 흰 구분선 양쪽에 독립 사진 영역: 콜라주 의심'
    return ''


def image_info(ctx, url, cache, connection=None):
    if url in cache:
        return cache[url]
    try:
        data, final, content_type = fetch(ctx, url, POLICY['max_bytes'], connection)
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
            fmt, animated = still_format(im, data)
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            signal = content_signal(im)
        ctx.log(f'이미지 {fmt} {w}x{h}, {len(data)}bytes, animated={animated}, HTTP={content_type}: {url}', 'INFO')
        info = (fmt, w, h, animated, hashlib.sha256(data).hexdigest(), signal)
    except (CrawlError, *IMAGE_DECODE_ERRORS) as e:
        ctx.log(f'이미지 제외: {url}: {e}', 'WARNING')
        info = None
    cache[url] = info
    return info


NOTICE = re.compile(
    r'배송|교환|반품|상담|공지|광고|쿠폰|혜택|케어|세탁|배너|로고|이벤트|매장안내|'
    r'banner|coupon|shipping|delivery|refund|notice|event|promo|logo|care_', re.I)
SELLER_IMAGE = re.compile(
    r'/r/image/item/\d{4}-\d{2}-\d{2}/[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}\.(?:jpe?g|png|webp)', re.I)


def gallery(ctx, main, cache):
    # Do not let a studio 010 cover authorize the store's separate 150/170 photos.
    codes = ('010', '030', '150', '170') if seller_exception(ctx, main) else ('010', '030')
    urls = []
    for item in main.get('itemImage') or []:
        ctx.checkpoint()
        if str(item.get('imageDcode')) not in codes or not item.get('imagePath'):
            continue
        url = urljoin('https://item.elandrs.com/', item['imagePath'])
        label = ' '.join(str(item.get(k) or '') for k in ('imageName', 'imageFileName'))
        label += ' ' + unquote(urlsplit(url).path)
        if NOTICE.search(label) or re.search(
                r'콜라주|사이즈|측정|고시|스와치|collage|measurement|size.?chart|size.?guide', label, re.I):
            ctx.log('갤러리 제외 신호: ' + url, 'WARNING')
            continue
        if url not in urls:
            urls.append(url)
    photos = check_photos(ctx, urls, cache)
    for url in urls:
        if cache[url] and not usable_photo(cache[url]):
            ctx.log('갤러리 제외: ' + (cache[url][5] or '형식/픽셀/애니메이션/비율 기준 탈락') + ': ' + url, 'WARNING')
    return photos


def detail_source(img):
    raw = img.get('ec-data-src') or img.get('data-src') or img.get('data-original') or img.get('src') or ''
    return urljoin(SITE, raw.strip())


def detail(ctx, d, code, cache):
    desc = d.get('itemDesc') or {}
    fragment = BeautifulSoup(html.unescape(desc.get('itemDescdocumentCon') or ''), 'html.parser')
    allow_store = seller_exception(ctx, d['itemMain'])
    notices = set()
    for notice in desc.get('itemAnnounceList') or []:
        doc = BeautifulSoup(html.unescape(notice.get('itemAnnounceCon') or ''), 'html.parser')
        notices.update(image_key(detail_source(img)) for img in doc.find_all('img'))
    parts, store_urls = [], []
    for img in fragment.find_all('img'):
        ctx.checkpoint()
        url = detail_source(img)
        p = urlsplit(url)
        if p.scheme not in ('http', 'https') or image_key(url) in notices:
            continue
        filename = unquote(p.path.rsplit('/', 1)[-1])
        label = ' '.join([filename, img.get('alt') or '', img.get('title') or ''])
        if NOTICE.search(label):
            continue
        if p.scheme == 'http':
            url = 'https:' + url[5:]
        if allow_store and p.netloc == 'item.elandrs.com' and SELLER_IMAGE.fullmatch(p.path):
            if not img.find_parent('a', href=True) and url not in store_urls:
                store_urls.append(url)
            continue
        official = p.netloc == 'img-studio.elandmall.com' and p.path.startswith('/Winstudio/')
        product_photo = bool(re.fullmatch(re.escape(code) + r'(?:[_-][A-Za-z0-9]+)?\.(?:jpg|jpeg|png|webp)', filename, re.I))
        size_guide = bool(re.fullmatch(r'(?:LA|MA)[A-Za-z0-9_-]*SIZE[A-Za-z0-9_-]*\.(?:jpg|jpeg|png|webp)', filename, re.I))
        if not (official and (product_photo or size_guide)):
            continue
        if image_info(ctx, url, cache):
            parts.append(('size' if size_guide else 'photo', '<img src="' + html.escape(url, quote=True) + '">'))
        else:
            ctx.log('상세 이미지 공개 접근/해독 실패: ' + url, 'WARNING')
    if store_urls and not any(kind == 'photo' for kind, _ in parts):
        photos = check_photos(ctx, store_urls, cache)
        ctx.log(f"예외 판매자 상세 상품 사진 {len(photos)}/{len(store_urls)}장 통과", 'INFO')
        parts = [('photo', '<img src="' + html.escape(url, quote=True) + '">') for url, _ in photos] + parts
    return parts


def product_detail(ctx, sources, code, cache):
    # Search order varies. Check studio listings before a store exception
    # even when the store was the first result. Never join seller bodies.
    sources = sorted(sources, key=lambda row: seller_exception(ctx, row[0]['itemMain']))
    sizes = []
    for data, url, _ in sources:
        ctx.checkpoint()
        parts = detail(ctx, data, code, cache)
        if any(kind == 'photo' for kind, _ in parts):
            ctx.log('상세 이미지 출처: ' + url, 'INFO')
            return parts
        if parts and not sizes:
            sizes = parts

    # A size chart on its own is not a product description. Reuse one
    # accepted listing's photos, never the unfiltered HTML or other sellers.
    _, url, photos = max(sources, key=lambda row: (
        not seller_exception(ctx, row[0]['itemMain']), len(row[2])))
    seen = set()
    parts = []
    for photo, digest in photos:
        if digest not in seen:
            seen.add(digest)
            parts.append(('photo', '<img src="' + html.escape(photo, quote=True) + '">'))
    ctx.log(f'사용 가능한 상세 본문이 없어 검증된 갤러리 {len(parts)}장으로 상세 구성: {url}', 'WARNING')
    return parts + sizes


def crawl(ctx):
    ctx.log('란찌 크롤러 버전 ' + CRAWLER_REVISION, 'INFO')
    code = str(ctx.product_code).strip().upper()
    if not re.fullmatch(r'[A-Z0-9]+(?:-[A-Z0-9]+)*', code):
        ctx.fail_item('색상 접미사 없는 기본 품번을 입력하세요.')
        raise CrawlError('기본 품번 형식 오류')
    if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):
        ctx.fail_item('수동 매핑은 대표 또는 추가이미지 선택이 필요합니다.')
        raise CrawlError('매핑용 이미지 수집 미선택')
    products, colors, candidates, sizes, prices, categories = [], [], [], [], [], []
    cache, detail_sources, errors = {}, [], []
    matched = 0
    exception_seen = False
    vendor = getattr(ctx, 'eland_vendor_no', None)
    if vendor:
        ctx.log(f'예외 판매자 {vendor} · 동일 판매자 상품에만 매장 사진 허용', 'INFO')
    try:
        links = search(ctx, code)
        if not links:
            raise CrawlError('이랜드몰 품번 검색 결과가 0건입니다: ' + code + '. 입력 품번을 확인하세요. 대표이미지 배경 판정 전 단계입니다.')
    except CrawlError as e:
        ctx.fail_item(str(e))
        raise
    for url in links:
        ctx.checkpoint()
        ctx.stage('공식 품번/판매자 및 옵션 확인')
        try:
            found = product(ctx, url, code)
            if found is None:
                continue
            d, final = found
            main = d['itemMain']
            matched += 1
            exempt = seller_exception(ctx, main)
            if exempt:
                exception_seen = True
                ctx.log(f"예외 판매자 일치 {vendor} · 상품 {main['itemNo']} · 대표 배경 검사 생략", 'INFO')
            elif not studio_gate(ctx, main, cache):
                continue
            rows = options(ctx, main)
            # Ignore the display-only option alongside real colors. Preserve
            # the original option for listings with no other color to map.
            opts = [row for row in rows if not display_color(row)] or rows
            cs = color_rows(opts)
            photos = gallery(ctx, main, cache)
            if not photos:
                raise CrawlError('갤러리에서 형식·규격·배너 검사를 통과한 상품 사진이 없습니다.')
            item_sizes, item_prices = [], []
            if ctx.enabled('price') or ctx.enabled('size'):
                for opt in opts:
                    ctx.checkpoint()
                    child = options(ctx, main, opt['itemOptionNo'])
                    if any(str(o.get('itemOptionTcode')) != '20' for o in child):
                        raise CrawlError('2단계 색상/사이즈 외 옵션 구조는 미지원')
                    if ctx.enabled('size'):
                        names = list(dict.fromkeys(str(o.get('itemOptionName') or '').strip() for o in child))
                        if not names or not all(names):
                            raise CrawlError('사이즈 옵션명 누락')
                        item_sizes.append(names)
                    if ctx.enabled('price'):
                        values = [o.get('sellPrice') for o in child]
                        if any(not isinstance(v, (int, float)) or v < 0 for v in values):
                            raise CrawlError('사이즈별 판매가 누락')
                        item_prices.extend(values)
        except CrawlError as e:
            message = str(e) + ': ' + url
            errors.append(message)
            ctx.log('일부 상품 제외: ' + message, 'WARNING')
            continue
        products.append((main, final))
        for c in cs:
            if c not in colors:
                colors.append(c)
        candidates.extend(photos)
        sizes.extend(item_sizes)
        prices.extend(item_prices)
        if ctx.enabled('category'):
            categories.append(str(main.get('depth4StandardCategoryName') or ''))
        if exempt:
            ctx.log(f"예외 판매자 {vendor} · 상품 {main['itemNo']} · 갤러리 {len(photos)}장 수집", 'SUCCESS')
        if ctx.enabled('detail_page'):
            source = {'itemMain': main, 'itemDesc': d.get('itemDesc')}
            detail_sources.append((source, final, photos))
    if vendor and not exception_seen:
        ctx.log(f'검색 결과에서 품번 {code}과 예외 판매자 {vendor}가 모두 일치하는 상품을 확인하지 못했습니다.', 'WARNING')
    if not products:
        if errors:
            message = ' / '.join(dict.fromkeys(errors))
        elif not matched:
            message = '검색 결과에 브랜드와 품번이 정확히 일치하는 란찌 상품 없음: ' + code
        else:
            message = f'품번 일치 {matched}건 중 스튜디오컷 기준 통과 상품 없음: {code}'
        if vendor and not exception_seen:
            message += f' / 예외 판매자 {vendor} 일치 상품 미확인'
        ctx.fail_item(message)
        raise CrawlError(message)
    unique, hashes = [], set()
    for url, digest in candidates:
        ctx.checkpoint()
        if digest not in hashes:
            hashes.add(digest)
            unique.append(url)
    main, final = products[0]
    record = {'product_code': code, 'product_name': clean_name(main['itemName'], code), 'product_url': final}
    regular_records = []
    for product_main, _ in products:
        value = {}
        collect_regular_price(ctx, value, product_main, 'eland')
        regular_records.append(value)
    merge_regular_prices(ctx, record, regular_records)
    if ctx.enabled('size'):
        same = bool(sizes) and all(v == sizes[0] for v in sizes)
        record['size'] = ','.join(sizes[0]) if same else ''
        if not same:
            ctx.log('색상/상품 링크별 사이즈가 달라 공통 사이즈는 빈 값', 'WARNING')
    if ctx.enabled('price'):
        record['price'] = prices[0] if prices else None
        if len(set(prices)) > 1:
            ctx.log(f'판매가 차이: 첫 지정 상품/옵션 판매가 {prices[0]}원 선택. 확인한 가격={sorted(set(prices))}. 가격 차이는 성공 처리.', 'WARNING')
    if ctx.enabled('category'):
        record['category'] = categories[0] if categories and len(set(categories)) == 1 else ''
    if ctx.enabled('detail_page'):
        pieces = product_detail(ctx, detail_sources, code, cache)
        markup = ''.join(dict.fromkeys(markup for _, markup in pieces))
        if not markup or len(markup.encode('utf-16-le')) // 2 > 32767:
            message = '상세 HTML이 Excel 셀 32767자 한도 초과' if markup else '선택한 상세 이미지 수집 미완료'
            ctx.fail_item(message)
            raise CrawlError(message)
        record['detail_page'] = markup
    ctx.stage(f'수동 매핑 후보 {len(unique)}장 전달')
    for url in unique:
        ctx.checkpoint()
        ctx.emit_unmapped(dict(record), colors, url, shared_detail_html=record.get('detail_page', ''))
