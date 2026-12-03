PORTAL_API_VERSION = 1
"""까스텔바작 네이버 브랜드스토어 (brand.naver.com/castelbajac)

브라우저 없이 공개 JSON만 순서대로 조회 (사용자가 검증한 단독 크롤러 방식, 2026-12):
  1) 검색  /castelbajac/search?q=품번 → __PRELOADED_STATE__.keywordSearch.simpleProducts
           id / productNo / modelName(BGFMTS901BK) / 카테고리 / 대표·추가이미지 / 가격
  2) 상품  /n/v2/channels/{uid}/products/{id}?withWindow=false → 사이즈·색상 옵션·고시정보
  3) 상세  /n/v2/channels/{uid}/products/{id}/contents/{productNo}/PC?isResponsive=true
           실제 이미지 = data-linkdata 의 src (img src 는 1px 자리표시, data-src 는 토큰 프록시)
modelName = 스타일 9자리 + 색상코드 2자리. 9자리 입력 → 전 색상, 11자리 입력 → 그 색상만.
"""
import base64
import binascii
import html
import http.cookiejar
import json
import re
import ssl
import time
from collections import OrderedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener
from bs4 import BeautifulSoup
from crawler_rules import check_public_image

SITE = 'https://brand.naver.com'
STORE = 'castelbajac'
CHANNEL_UID = '2sWDwtZKadOpe9nfngD2U'
REVISION = '2026-12-04-castelbajac-8-direct-json'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36')
RETRY_WAITS = (5, 15, 40)          # 429/490/5xx 차단 시 대기 후 재시도 (초)
PRODUCT_GAP = 1.2                  # 상품 간 간격 (초)
MAX_BODY = 6_000_000
MIN_PX, MAX_PX = 500, 5000


class RateLimited(ValueError):
    def __init__(self, endpoint, status=''):
        self.endpoint = endpoint
        super().__init__('네이버 요청 제한 HTTP ' + str(status) + ': ' + endpoint
                         + ' / 상품 미조회가 아닙니다. 잠시 후 다시 실행하세요.')


def pause(ctx, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        ctx.checkpoint()
        time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
    ctx.checkpoint()


class Client:
    """requests.Session 대신 표준 urllib + 쿠키 유지."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.jar = http.cookiejar.CookieJar()
        self.opener = build_opener(HTTPCookieProcessor(self.jar))
        self.insecure = False

    def _use_insecure(self):
        # 회사 보안 프록시(자체 인증서) 환경: 참고 크롤러와 같이 네이버 조회만 인증서 검증 생략
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        self.opener = build_opener(HTTPCookieProcessor(self.jar), HTTPSHandler(context=context))
        self.insecure = True
        self.ctx.log('회사 네트워크 인증서로 SSL 검증 실패 → 네이버 조회만 검증 생략하고 계속', 'WARNING')

    def get(self, url, referer, json_api=False):
        headers = {'User-Agent': UA, 'Accept-Language': 'ko,en-US;q=0.9,en;q=0.8', 'Referer': referer,
                   'Accept': 'application/json, text/plain, */*' if json_api else
                   'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}
        last = None
        for wait in (0,) + RETRY_WAITS:
            if wait:
                self.ctx.log('네이버 HTTP %s → %d초 대기 후 재시도' % (last, wait), 'WARNING')
                pause(self.ctx, wait)
            self.ctx.checkpoint()
            try:
                with self.opener.open(Request(url, headers=headers), timeout=25) as response:
                    data = response.read(MAX_BODY + 1)
                    final = response.geturl()
            except HTTPError as exc:
                status = exc.code
                exc.close()
                if status in (429, 490, 500, 502, 503, 504):
                    last = status
                    continue
                raise ValueError('네이버 HTTP ' + str(status) + ' / ' + url) from exc
            except URLError as exc:
                if isinstance(exc.reason, ssl.SSLCertVerificationError) and not self.insecure:
                    self._use_insecure()
                    return self.get(url, referer, json_api)
                raise ValueError('네이버 연결 실패: ' + str(exc.reason) + ' / ' + url) from exc
            if len(data) > MAX_BODY:
                raise ValueError('네이버 응답 크기 한도 초과 / ' + url)
            if urlsplit(final).hostname != 'brand.naver.com':
                raise ValueError('네이버 스토어 밖으로 이동됨(로그인·차단 페이지): ' + final)
            text = data.decode('utf-8', 'replace')
            if json_api:
                try:
                    return json.loads(text)
                except ValueError as exc:
                    raise ValueError('네이버 JSON 응답 아님(차단 페이지 가능) / ' + url) from exc
            return text
        raise RateLimited(urlsplit(url).path, last)


# ── 공통 ──
def norm(value):
    return re.sub(r'[^0-9A-Z]', '', str(value or '').upper())


def clean_img(url):
    url = str(url or '').strip()
    if url.startswith('//'):
        url = 'https:' + url
    elif url.startswith('http://'):
        url = 'https://' + url[7:]
    return url.split('?')[0].split('#')[0]


def state_from(source):
    match = re.search(r'window\.__PRELOADED_STATE__\s*=\s*', source or '')
    if not match:
        raise ValueError('__PRELOADED_STATE__ 없음 (페이지 구조 변경 또는 차단 페이지)')
    raw = re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b', lambda m: 'null' if m[0] == 'undefined' else m[0],
                 source[match.end():])
    data = json.JSONDecoder().raw_decode(raw)[0]
    brand = (data.get('channel') or {}).get('brandUrl')
    if brand and brand != STORE:
        raise ValueError('지정한 까스텔바작 네이버 공식 스토어의 응답이 아닙니다.')
    return data


def money(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(str(value).replace(',', ''))
        return int(number) if number > 0 and number.is_integer() else None
    except (ValueError, TypeError, OverflowError):
        return None


def model_of(item):
    return norm((item.get('naverShoppingSearchInfo') or {}).get('modelName'))


def name_codes(item):
    return [norm(c) for c in re.findall(r'[A-Z]{3,}[0-9]{3}[A-Z0-9]*', str(item.get('name') or '').upper())]


def matches(model, code):
    """BGFWDW702 ↔ BGFWDW702BK, BGFWDW702BK ↔ BGFWDW702BK, '2종 택1'(모델명=스타일) ↔ 색상 포함 입력."""
    if not model:
        return False
    if model == code or re.fullmatch(re.escape(code) + r'[A-Z0-9]{2}', model):
        return True
    return len(model) >= 9 and re.fullmatch(re.escape(model) + r'[A-Z0-9]{2}', code) is not None


def item_matches(item, code):
    return any(matches(m, code) for m in [model_of(item)] + name_codes(item) if m)


def split_code(model, code):
    if model.startswith(code) and len(model) > len(code):
        return model[len(code):]
    return model[9:] if len(model) == 11 else ''


def product_name(value, code):
    value = re.sub(r'[\[(]\s*' + re.escape(code) + r'\s*[\])]', ' ', value, flags=re.I)
    value = re.sub(r'(?<![A-Z0-9])' + re.escape(code) + r'(?![A-Z0-9])', ' ', value, flags=re.I)
    for alias in ('까스텔바작 본사', '까스텔바작', 'CASTELBAJAC'):
        value = re.sub(r'(?<![A-Za-z0-9가-힣])' + re.escape(alias) + r'(?![A-Za-z0-9가-힣])', ' ', value, flags=re.I)
    value = re.sub(r'\(\s*정상가[^)]*\)', ' ', value)
    value = re.sub(r'\[\s*\]|\(\s*\)', ' ', value)
    return re.sub(r'\s+', ' ', value).strip(' _-/')


# ── 1) 검색 ──
def search(client, code):
    url = SITE + '/' + STORE + '/search?q=' + quote(code)
    state = state_from(client.get(url, SITE + '/' + STORE))
    rows = (state.get('keywordSearch') or {}).get('simpleProducts')
    if not isinstance(rows, list):
        raise ValueError('공식 검색 응답 형식 확인 실패 (keywordSearch 없음)')
    found = OrderedDict()
    for row in rows:
        number = str(row.get('id') or '')
        if number.isdecimal() and number not in found and item_matches(row, code):
            found[number] = row
    if not found:
        raise ValueError(('[검색 결과는 있으나 동일 품번 없음] ' if rows else '[검색 결과 0건] ') + code)
    return list(found.values())


# ── 2) 상품 API: 옵션·고시 ──
SIZE_RE = re.compile(r'사이즈|SIZE|치수|호수', re.I)
COLOR_RE = re.compile(r'색상|컬러|COLOR|칼라', re.I)


def parse_options(product):
    """→ OrderedDict{색상옵션('' = 색상옵션 없음): [사이즈...]}"""
    combos = product.get('optionCombinations') or []
    groups = [str(g.get('groupName') or '') for g in (product.get('options') or [])]
    if not combos:
        return OrderedDict({'': ['FREE']})
    depth = max((sum(1 for k in ('optionName1', 'optionName2', 'optionName3') if c.get(k)) for c in combos), default=1)
    size_i = color_i = None
    for i, group in enumerate(groups[:depth], 1):
        if size_i is None and SIZE_RE.search(group):
            size_i = i
        elif color_i is None and COLOR_RE.search(group):
            color_i = i
    if size_i is None:
        if depth == 1 and color_i == 1:
            out = OrderedDict()
            for c in combos:
                out.setdefault(str(c.get('optionName1') or '').strip(), ['FREE'])
            return out
        size_i = depth
    if color_i is None and depth > 1:
        color_i = 1 if size_i != 1 else 2
    out = OrderedDict()
    for c in combos:
        size = str(c.get('optionName' + str(size_i)) or '').strip()
        color = str(c.get('optionName' + str(color_i)) or '').strip() if color_i else ''
        if size and size not in out.setdefault(color, []):
            out[color].append(size)
    return out or OrderedDict({'': []})


def sizes(product):
    options = parse_options(product)
    return ','.join(dict.fromkeys(s for values in options.values() for s in values))


NOTICE_KO = OrderedDict([
    ('material', '제품소재'), ('color', '색상'), ('size', '치수'), ('manufacturer', '제조자'),
    ('importer', '수입자'), ('origin', '제조국'), ('madeIn', '제조국'), ('caution', '세탁방법 및 취급시 주의사항'),
    ('packDate', '제조연월'), ('packDateText', '제조연월'), ('warrantyPolicy', '품질보증기준'),
    ('afterServiceDirector', 'A/S 책임자와 전화번호'), ('type', '종류'), ('weight', '중량'),
    ('specification', '주요사양')])


def notice_rows(product):
    view = product.get('productInfoProvidedNoticeView') or {}
    if not isinstance(view, dict):
        return []
    rows = []
    for body in view.values():
        if not isinstance(body, dict):
            continue
        for key, value in body.items():
            label = NOTICE_KO.get(key) or (key if re.search(r'[가-힣]', str(key)) else '')
            text = str(value).strip() if isinstance(value, (str, int)) and not isinstance(value, bool) else ''
            if label and text and not re.fullmatch(r'\*+', text) and label not in [r[0] for r in rows]:
                rows.append((label, text))
        if rows:
            break
    return rows


def notice_color(product):
    name = next((v for k, v in notice_rows(product) if k == '색상'), '')
    return '' if re.search(r'상세|참조|표시', name) else name


def notice_html(rows):
    if not rows:
        return ''
    body = ''.join('<tr><th style="padding:6px 12px;border:1px solid #ddd;background:#f6f6f6;text-align:left;'
                   'white-space:nowrap">' + html.escape(k) + '</th><td style="padding:6px 12px;border:1px solid #ddd;'
                   'white-space:pre-line">' + html.escape(v) + '</td></tr>' for k, v in rows)
    return ('<div style="margin:24px 0;text-align:left"><h3 style="font-size:16px;margin:0 0 8px">상품정보제공고시</h3>'
            '<table style="border-collapse:collapse;font-size:13px;width:100%">' + body + '</table></div>')


# ── 3) 상세 본문 ──
def detail_original(raw):
    raw = str(raw or '').strip()
    parsed = urlsplit(raw if not raw.startswith('//') else 'https:' + raw)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        return ''
    if parsed.hostname == 'proxy-smartstore.naver.net':
        if not parsed.path.startswith('/img/'):
            return ''
        encoded = unquote(parsed.path[len('/img/'):])
        try:
            decoded = base64.b64decode(encoded + '=' * (-len(encoded) % 4), altchars=b'-_').decode('utf-8')
        except (ValueError, UnicodeError, binascii.Error):
            try:
                decoded = base64.b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8')
            except (ValueError, UnicodeError, binascii.Error):
                return ''
        decoded = decoded if decoded.startswith(('http://', 'https://')) else 'https://' + decoded
        return '' if 'proxy-smartstore' in decoded else detail_original(decoded)
    if not re.search(r'\.(jpe?g|png|gif|webp)$', parsed.path, re.I):
        return ''
    return clean_img(raw)


def detail_urls(contents):
    source = (contents or {}).get('renderContent') or ''
    urls = []
    for match in re.finditer(r'data-linkdata="([^"]+)"', source):
        try:
            data = json.loads(html.unescape(match.group(1)))
        except ValueError:
            continue
        url = detail_original(data.get('src') if isinstance(data, dict) else '')
        if url and url not in urls:
            urls.append(url)
    if not urls:   # 예비: 토큰 프록시에 들어 있는 원본, 그다음 일반 img
        for node in BeautifulSoup(source, 'html.parser').find_all('img'):
            url = next((u for u in (detail_original(node.get(a)) for a in ('data-src', 'src')) if u), '')
            if url and url not in urls:
                urls.append(url)
    return urls


def detail_html(ctx, urls, notice, cache):
    parts = []
    for url in urls:
        result = checked(ctx, url, cache, True)
        if result['status'] != 'accessible':
            ctx.log('상세 이미지 https 로 안 열려 제외: ' + url + ' / ' + ', '.join(result['reasons']), 'WARNING')
            continue
        parts.append('<img src="' + html.escape(url, quote=True) + '" alt="상품 상세" '
                     'style="display:block;width:100%;max-width:100%;height:auto;margin:0 auto">')
    body = ''.join(parts) + notice
    return '<div style="width:100%;max-width:900px;margin:0 auto;text-align:center">' + body + '</div>' if body else ''


# ── 이미지 ──
def checked(ctx, url, cache, detail=False):
    key = (url, detail)
    if key not in cache:
        earlier = cache.get((url, False))
        cache[key] = earlier if earlier and earlier['status'] == 'accessible' else check_public_image(
            url, timeout=15, retries=1, max_bytes=64 * 1024 * 1024 if detail else 10_000_000, checkpoint=ctx.checkpoint)
    return cache[key]


def gallery_candidates(item, product):
    urls = [clean_img(item.get('representativeImageUrl'))] + [clean_img(u) for u in (item.get('optionalImageUrls') or [])]
    if not any(urls) and product:
        rows = sorted(product.get('productImages') or [], key=lambda r: (r.get('imageType') != 'REPRESENTATIVE', r.get('order') or 0))
        urls = [clean_img(r.get('url')) for r in rows if r.get('imageType') in ('REPRESENTATIVE', 'OPTIONAL')]
    return list(dict.fromkeys(u for u in urls if u))


def gallery(ctx, urls, cache):
    accepted = []
    for url in urls:
        result = checked(ctx, url, cache)
        if result['status'] != 'accessible':
            ctx.log('사진 조회 실패로 제외: ' + url + ' / ' + ', '.join(result['reasons']), 'WARNING')
            continue
        w, h = result['width'], result['height']
        if result['format'] not in ('JPEG', 'PNG', 'WEBP') or not (MIN_PX <= w <= MAX_PX and MIN_PX <= h <= MAX_PX):
            ctx.log('쿠팡 규격(%d~%dpx) 밖 사진 제외: %s (%sx%s)' % (MIN_PX, MAX_PX, url, w, h), 'INFO')
            continue
        accepted.append(url)
    return accepted


# ── 가격 ──
def sale_price(ctx, item, product):
    for source in (item, product or {}):
        benefits = source.get('benefitsView') or {}
        for value in (benefits.get('discountedSalePrice'), source.get('dispSalePrice'), source.get('salePrice')):
            if money(value):
                if product and {r.get('price') or 0 for r in product.get('optionCombinations') or []} - {0}:
                    ctx.log('옵션별 추가금 있음: 기본 판매가로 저장', 'WARNING')
                return money(value)
    ctx.log('판매가 확인 불가: 빈칸', 'WARNING')
    return None


def regular_price(ctx, item, product=None):
    for source in (item, product or {}):
        m = re.search(r'정상가\s*([0-9,]+)', str(source.get('name') or ''))
        if m:
            return money(m[1])
    ctx.log('상품명에 정상가 표기 없음: 빈칸', 'INFO')
    return None


# ── 상품 1개 → 색상별 행 ──
def collect(ctx, client, item, code, uid, cache):
    number = str(item['id'])
    url = SITE + '/' + STORE + '/products/' + number
    referer = url
    model = model_of(item) or next((c for c in name_codes(item) if matches(c, code)), '')
    ccode = split_code(model, code)
    product = None
    try:
        product = client.get(SITE + '/n/v2/channels/' + uid + '/products/' + number + '?withWindow=false', referer, True)
    except RateLimited:
        raise
    except Exception as exc:
        ctx.log('상품 API 조회 실패(사이즈·고시 없이 진행): ' + number + ' / ' + str(exc), 'WARNING')
    options = parse_options(product) if product else OrderedDict({'': []})
    color_options = [c for c in options if c]
    wanted = code[len(model):] if len(model) == 9 and code.startswith(model) else ''
    contents = None
    if ctx.enabled('detail_page'):
        origin = str(item.get('productNo') or (product or {}).get('productNo') or '')
        if origin.isdecimal():
            try:
                contents = client.get(SITE + '/n/v2/channels/' + uid + '/products/' + number + '/contents/' + origin
                                      + '/PC?isResponsive=true', referer, True)
            except RateLimited:
                raise
            except Exception as exc:
                ctx.log('상세 본문 API 조회 실패: ' + number + ' / ' + str(exc), 'WARNING')
        else:
            ctx.log('원상품번호(productNo) 없음: 상세 본문 생략 ' + number, 'WARNING')
    base = dict(product_code=code[:9] if len(code) == 11 else code,
                product_name=product_name(str(item.get('name') or (product or {}).get('name') or ''), model or code),
                product_url=url)
    if ctx.enabled('price'):
        base['price'] = sale_price(ctx, item, product)
    if ctx.enabled('regular_price'):
        base['regular_price'] = regular_price(ctx, item, product)
    if ctx.enabled('category'):
        base['category'] = str((item.get('category') or (product or {}).get('category') or {}).get('wholeCategoryName') or '')
    photos = []
    if ctx.enabled('main_image') or ctx.enabled('additional_images'):
        photos = gallery(ctx, gallery_candidates(item, product), cache)
        if not photos:
            ctx.log('규격에 맞는 대표·추가사진 없음: ' + number, 'WARNING')
    if ctx.enabled('detail_page'):
        urls = detail_urls(contents) if contents else []
        if contents and not urls:
            ctx.log('상세 본문 이미지 없음: ' + number, 'WARNING')
        base['detail_page'] = detail_html(ctx, urls, notice_html(notice_rows(product or {})), cache)
    rows = []
    if color_options:
        # '2종 택1' 처럼 한 상품 안에 색상 옵션 → 색상별 사진 구분 근거가 없어 사진은 비움
        if photos:
            ctx.log('한 상품에 색상 옵션 %d개: 색상별 사진 구분 불가 → 사진 비움 (%s)' % (len(color_options), number), 'WARNING')
        picked = [c for c in color_options if wanted and (norm(c) == wanted or norm(c).startswith(wanted))]
        if wanted and not picked:
            ctx.log('색상 옵션명에서 요청 색상코드 %s 를 못 찾아 전체 색상 옵션 수집: %s' % (wanted, number), 'WARNING')
        for color in picked or color_options:
            record = dict(base, color=color, color_name=color, color_code=wanted if wanted else '')
            if ctx.enabled('size'):
                record['size'] = ','.join(options[color])
            rows.append(record)
        return rows
    name = notice_color(product or {})
    color = name or ccode
    if not color:
        raise ValueError('색상명/색상코드 확인 실패: ' + number)
    record = dict(base, color=color, color_name=name, color_code=ccode)
    if ctx.enabled('size'):
        record['size'] = ','.join(options.get('', []))
    if photos:
        if ctx.enabled('main_image'):
            record['main_image'] = photos[0]
        if ctx.enabled('additional_images'):
            extras = photos[1:6] or photos[:1]
            record['additional_images'] = ','.join(extras[i % len(extras)] for i in range(5))
    return [record]


def crawl(ctx):
    code = norm(ctx.product_code)
    if not code:
        raise ValueError('품번이 비어 있습니다')
    ctx.log('까스텔바작 ' + REVISION + ' / 브라우저 없이 공개 JSON 직접 조회', 'INFO')
    client = Client(ctx)
    cache = {}
    failures = []
    emitted = 0
    try:
        ctx.stage('까스텔바작 공식 스토어 품번 검색: ' + code)
        items = search(client, code)
        ctx.log('검색 일치 %d개 상품' % len(items), 'INFO')
        for index, item in enumerate(items):
            if index:
                pause(ctx, PRODUCT_GAP)
            number = str(item['id'])
            uid = (item.get('channel') or {}).get('channelUid') or CHANNEL_UID
            try:
                ctx.stage('색상별 상품 조회: ' + (model_of(item) or number))
                for record in collect(ctx, client, item, code, uid, cache):
                    ctx.emit_result(record)
                    emitted += 1
            except RateLimited:
                raise
            except Exception as exc:
                failures.append(number + ' / ' + str(exc))
        if failures:
            raise RuntimeError('일부 상품 수집 미완료: ' + ' / '.join(failures))
        if not emitted:
            raise ValueError('공식 동일 품번 수집 결과 없음')
    except Exception as exc:
        ctx.fail_item(str(exc))
        raise
