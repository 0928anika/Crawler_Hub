PORTAL_API_VERSION = 1
"""ABC마트 온라인몰 (abcmart.a-rt.com) — 자동 색상 매핑 + 여러 색상 상품은 수동 매핑

2026-12-30 앱 브라우저로 실사이트 확인(컨버스·나이키·조던·아디다스 자사 상품, 앨빈클로·바켄·로아드로아 입점 상품):
- 화면이 쓰는 JSON 3개만 사용(로그인·쿠키 불필요, X-Requested-With 헤더가 없으면 HTML 오류 화면이 옴).
  검색 /display/search-word/result-total/list?searchWord=…&channel=10001 · 상품 /product/info · 상세 /product/info/detail
- 자사 상품(상품코드 101…): 색상마다 상품코드가 다르고 스타일코드는 같을 수 있음(나이키 DR6091 = 4색).
  → 스타일코드 하나로 색상별 행이 모두 자동 완료. 나이키·조던은 색상코드가 숫자(104)라 색상명은 검색 정보의 BEIGE를 씀.
- 입점 상품(700…): 한 페이지에 색상 옵션이 여러 개. 색상별 사진 연결 정보가 없음 → 사진을 색상 매핑 화면으로 보냄.
- 옵션: optnSetupTypeCode 10001 = 색상(optnName) × 사이즈(addOptn2Text), 10000 = 한 단계(사이즈 또는 색상).
- 가격: displayProductPrice = 화면 판매가(sellAmt와 다를 수 있음), normalAmt = 정가. 쿠폰 적용가는 쓰지 않음.
- 상세: 판매자 이미지 + 브랜드 사이즈 변환표 이미지 + 상품정보제공 고시. 입점사 공통 안내(교환·고객센터·브랜드 소개)는 제외.
- 그랜드스테이지(10002) 전용 상품은 ABC마트 채널에서 검색되지 않음 → 사유를 알려 주고 종료.
"""
REVISION = '2026-12-30-abcmart-1'

import hashlib
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup, NavigableString

from crawler_rules import check_public_image, clean_product_name, validate_gallery_image
from detail_information import table_markup

SITE = 'https://abcmart.a-rt.com'
SHOP_HOSTS = {'abcmart.a-rt.com', 'm.abcmart.a-rt.com'}
CHANNEL, GRAND_STAGE = '10001', '10002'
PAGE_GAP = 0.4          # 요청 사이 간격(초): 품번을 많이 넣어도 사이트에 몰아 보내지 않음
MAX_SEARCH_PAGES = 5
EMPTY = re.compile(r'^(?:내용\s*없음|없음|-|\.)?$')
VAGUE = re.compile(r'멀티|multi|전체|상세|참[고조]|별도|내용\s*없음|옵션', re.I)
# 입점사 공통 안내(교환·배송·고객센터·브랜드 소개·이벤트)와 여백. 파일명 기준이며 제외할 때마다 기록에 남김.
COMMON_IMAGE = re.compile(r'customer_?center|brand_s\d|brand_?(?:banner|introduction)|^[a-z]+_info(?:\(new\))?\.|^notice|delivery|shipping|coupon'
                          r'|_pdp_(?:campaign|channel|event|pvh)|^(?:[a-z]{2}_|detail_)?(?:top|bottom|blank)\.|배송|교환|반품|고객센터|공지|이벤트', re.I)
SIZE = r'\d?X{0,4}[SML]|X{1,4}[SL]|\dXL|LXL|ML|NS'
SIZE_WORD = re.compile(r'^(?:\d{1,3}(?:\.\d)?(?:\s*(?:mm|cm|호|세|inch|"))?|\d{1,3}\s*[-~/]\s*\d{1,3}|' + SIZE + r'|\d{2,3}\s*\([A-Z0-9 /.-]+\)|'
                       r'[SML]\s*[/~-]\s*(?:[SML]|XL)|(?:[A-Z]|X+L|X+S)\s*\(\s*\d{2,3}\s*\)|F|FF|FREE|ONE\s*SIZE|OS|프리|단일|단품)$', re.I)
JOINED = re.compile(r'^(.*[가-힣)])[\s_/-]*(' + SIZE + r'|FREE|\d{2,3})$', re.I)  # '블랙S'처럼 붙여 쓴 옵션
COLOR_WORD = re.compile(r'(?:다크|라이트|딥|오프|멜란지|DARK|LIGHT|OFF)?[\s-]*(?:블랙|화이트|네이비|그레이|차콜|베이지|아이보리|브라운|카키|레드|블루|그린|핑크|퍼플|옐로우?|오렌지|민트|와인|크림|실버|골드|'
                        r'BLACK|WHITE|NAVY|GR[AE]Y|CHARCOAL|BEIGE|IVORY|BROWN|KHAKI|RED|BLUE|GREEN|PINK|PURPLE|YELLOW|ORANGE|MINT|WINE|CREAM|SILVER|GOLD)', re.I)


class CrawlError(Exception):
    pass


# ───────────────────────── 요청 ─────────────────────────
def pause(ctx, seconds):
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        ctx.checkpoint()
        time.sleep(min(left, 0.1))


def api(ctx, path, **query):
    url = SITE + path + '?' + urlencode(query)
    failure = ''
    for attempt in range(2):
        pause(ctx, PAGE_GAP if not attempt else 2)
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json',
                                            'X-Requested-With': 'XMLHttpRequest'})
            with urlopen(request, timeout=15) as response:
                if urlsplit(response.geturl()).hostname not in SHOP_HOSTS:
                    raise CrawlError('ABC마트가 다른 주소로 보냈습니다(접속 제한 가능). 잠시 뒤 다시 실행하세요: ' + response.geturl())
                raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise CrawlError('ABC마트 응답 크기 초과: ' + url)
            return json.loads(raw.decode('utf-8', 'replace'))
        except HTTPError as exc:
            if exc.code in (401, 403, 429):
                raise CrawlError(f'ABC마트가 접속을 막았습니다(HTTP {exc.code}). 작업을 멈추고 시간을 두고 다시 실행하세요.') from exc
            failure = f'HTTP {exc.code}'
        except ValueError:
            failure = 'JSON이 아닌 응답'
        except OSError as exc:
            failure = str(exc)
    raise CrawlError('ABC마트 응답 실패 · ' + failure + ' · ' + url)


def product_url(number):
    return SITE + '/product/new?prdtNo=' + number


def plain(value):
    return re.sub(r'\s+', ' ', html.unescape(str(value or ''))).strip()


def compact(value):
    return re.sub(r'[^0-9A-Z가-힣]', '', plain(value).upper())


# ───────────────────────── 입력·검색 ─────────────────────────
def parse_input(raw):
    """→ (상품코드, 스타일코드). 둘 중 하나만 채움."""
    text = str(raw or '').strip()
    if re.match(r'https?://', text, re.I):
        parts = urlsplit(text)
        number = parse_qs(parts.query).get('prdtNo', [''])[0]
        if parts.hostname not in SHOP_HOSTS or not re.fullmatch(r'\d{10}', number):
            raise CrawlError('ABC마트 상품 링크(abcmart.a-rt.com/product/new?prdtNo=…)를 입력하세요.')
        return number, ''
    text = re.sub(r'\s+', ' ', text).upper()
    if re.fullmatch(r'[17]0\d{8}', text):
        return text, ''
    if len(compact(text)) < 4 or not re.fullmatch(r'[0-9A-Z가-힣][0-9A-Z가-힣 _./+()-]*', text):
        raise CrawlError('ABC마트 스타일코드(예: A10349C, DR6091-104), 상품코드 10자리 또는 상품 링크를 입력하세요.')
    return '', text


def search(ctx, word):
    """→ (검색 행, 그랜드스테이지 검색 건수). 상품명 유사 결과도 섞여 오므로 호출한 쪽에서 코드로 대조."""
    rows, page, other = [], 1, 0
    while page <= MAX_SEARCH_PAGES:
        data = api(ctx, '/display/search-word/result-total/list', searchWord=word, page=page, perPage=30, sort='point',
                   tabGubun='total', searchPageGubun='product', channel=CHANNEL, resultChannel=CHANNEL)
        if not isinstance(data, dict) or 'SEARCH_COUNT' not in data:
            raise CrawlError('ABC마트 검색 응답 형식이 달라졌습니다: ' + word)
        found = [r for r in data.get('SEARCH') or [] if isinstance(r, dict)]
        rows += found
        other = int((data.get('GROUP_COUNT_CHNNL_NO') or {}).get(GRAND_STAGE) or 0)
        if not found or len(rows) >= int(data['SEARCH_COUNT'] or 0):
            break
        page += 1
    return rows, other


def find_products(ctx, number, style):
    """→ [(상품코드, 검색 행)], 색상 지정값"""
    if number:
        rows, _ = search(ctx, number)
        return [(number, next((r for r in rows if str(r.get('PRDT_NO')) == number), {}))], ''
    tries = [(style, '')]
    split = re.fullmatch(r'(.+?)[-_ ]([0-9A-Z]{1,6})', style)
    if split and len(compact(split[1])) >= 4:
        tries.append((split[1], split[2]))
    grand = 0
    for base, color in tries:
        rows, other = search(ctx, base)
        grand = max(grand, other)
        same = [r for r in rows if compact(r.get('STYLE_INFO')) == compact(base)]
        if not same and not color:  # 사이트가 'CW2288-111'처럼 색상까지 등록한 경우 앞부분만 입력해도 찾음
            same = [r for r in rows if re.match(re.escape(plain(base)) + r'[-_ ]', plain(r.get('STYLE_INFO')).upper())]
        if same:
            unique = {str(r.get('PRDT_NO')): r for r in same}
            return list(unique.items()), color
        if rows:
            ctx.log(f'{base}: 검색 {len(rows)}건은 스타일코드가 달라 제외', 'INFO')
    raise CrawlError('ABC마트에서 스타일코드를 찾지 못했습니다: ' + style
                     + (f' (그랜드스테이지에는 {grand}건 있음 — 이 크롤러는 ABC마트 채널만 수집)' if grand else ''))


# ───────────────────────── 색상·사이즈 ─────────────────────────
def number_code(value):
    return bool(re.fullmatch(r'\d{1,4}', value))


def product_color(ctx, info, row, detail):
    """한 상품 = 한 색상일 때 (색상명, 색상코드). 사이트에 적힌 값만 사용."""
    official, group = plain(info.get('prdtColorInfo')), plain(row.get('COLOR_ID'))
    if number_code(official):  # 나이키·조던: 상품 화면 색상코드가 숫자뿐
        return ('' if VAGUE.search(group) else group), official
    if official and not VAGUE.search(official):
        return official, ''
    noticed = next((plain(n.get('prdtAddInfo')) for n in detail.get('notice') or [] if plain(n.get('infoNotcName')) == '색상'), '')
    if noticed and not VAGUE.search(noticed) and len(noticed) <= 40:
        return noticed, ''
    name = plain(info.get('prdtName'))
    tail = re.search(r'\(([^()]*)\)\s*$', name) or re.search(r'[-\s]([^-\s]+)$', name)  # '비니 (네이비)' · 'BALL CAP-BLACK'
    if tail and COLOR_WORD.fullmatch(tail[1].strip()):
        ctx.log(f'색상 표시가 "{official or group}"뿐이라 상품명 끝의 색상을 사용: {tail[1].strip()}', 'INFO')
        return tail[1].strip(), ''
    return ('' if VAGUE.search(group) else group) or official or group, ''


def options(ctx, info):
    """→ (사이즈 목록, {색상명: 사이즈 목록}). 품절 사이즈도 포함.

    optnSetupTypeCode만 믿지 않음: 10001(두 단계)인데 둘째 값이 비어 있는 입점 상품이 많다."""
    rows = [o for o in info.get('productOption') or [] if o.get('useYn') != 'N' and plain(o.get('optnName'))]
    rows.sort(key=lambda o: o.get('sortSeq') or 0)
    if any((o.get('optionPrice') or {}).get('optnAddAmt') for o in rows):
        ctx.log('옵션별 추가금이 있는 상품입니다. 판매가는 추가금 없는 기본가입니다.', 'WARNING')
    two_level = info.get('optnSetupTypeCode') == '10001'
    pairs = [(plain(o['optnName']), plain(o.get('addOptn2Text')) if two_level else '') for o in rows]
    names = list(dict.fromkeys(n for n, _ in pairs))
    seconds = list(dict.fromkeys(s for _, s in pairs if s))
    if not names:
        return [], {}
    if not seconds and all(SIZE_WORD.match(n) for n in names):
        return names, {}
    if not seconds and all(JOINED.match(n) for n in names):
        pairs = [JOINED.match(n).groups() for n in names]
    elif not seconds and any(SIZE_WORD.match(n) for n in names):
        ctx.log('사이즈가 아닌 옵션이 섞여 있습니다. 사이즈를 확인하세요: ' + ', '.join(names), 'WARNING')
        return names, {}
    elif seconds and all(SIZE_WORD.match(n) for n in names):
        if any(SIZE_WORD.match(s) for s in seconds):
            ctx.log('두 단계 옵션이 모두 사이즈 형태입니다. 첫 단계만 넣었으니 확인하세요: ' + ', '.join(seconds), 'WARNING')
            return names, {}
        pairs = [(s, n) for n, s in pairs if s]  # 사이즈 → 색상 순서로 등록된 상품
    colors = {}
    for color, size in pairs:
        sizes = colors.setdefault(color.strip(), [])
        if size and size not in sizes:
            sizes.append(size)
    if not any(colors.values()):
        ctx.log('옵션이 색상(종류)만 있고 사이즈는 사이트에 표시되지 않습니다: ' + ', '.join(colors), 'WARNING')
    return [], colors


# ───────────────────────── 사진·상세 ─────────────────────────
def gallery(ctx, info, number):
    photos = [p for p in info.get('productImageExtra') or info.get('productImage') or [] if p.get('fileType', 'I') == 'I']
    photos.sort(key=lambda p: p.get('prdtRltnFileSeq') or 0)
    urls = list(dict.fromkeys(u for p in photos if (u := safe_url(p.get('imageUrl')))))

    def check(url):
        result = check_public_image(url, timeout=10, retries=1, checkpoint=ctx.checkpoint)
        if result['status'] != 'accessible':
            return '', ', '.join(result['reasons'])
        verdict = validate_gallery_image(result['data'], role='product_shot', mapping_verified=True, single_shot_verified=True,
                                         mapping_evidence='ABC마트 상품코드 ' + number + '의 상품 사진',
                                         content_evidence='공식 상품 사진 영역의 개별 컷')
        return ('', ', '.join(verdict['reasons'])) if not verdict['passed'] else (hashlib.sha256(result['data']).hexdigest(), '')

    kept, seen = [], set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url, (digest, reason) in zip(urls, pool.map(check, urls)):
            if not digest:
                ctx.log('사진 제외 · ' + reason + ' · ' + url, 'WARNING')
            elif digest not in seen:
                seen.add(digest)
                kept.append(url)
    return kept


def safe_url(value):
    url = plain(value)
    parts = urlsplit(urljoin(SITE, url)) if url else None
    if not parts or parts.scheme not in ('http', 'https') or not parts.hostname:
        return ''
    path = re.sub(r'/{2,}', '/', parts.path)
    return quote(parts._replace(path=path, fragment='').geturl(), safe=':/?&=%+._~-()')


def picture(url, label):
    return ('<img src="' + html.escape(url, quote=True) + '" alt="' + label
            + '" style="display:block;width:100%;max-width:900px;height:auto;margin:0 auto">')


def editor_parts(ctx, markup):
    """판매자가 올린 상세(이미지·글·표)를 순서대로. 스크립트·영상·링크는 버림."""
    for _ in range(3):  # 이스케이프된 채 저장된 상품이 많음
        if '<' in markup or '&lt;' not in markup:
            break
        markup = html.unescape(markup)
    doc = BeautifulSoup(markup, 'html.parser')
    for node in doc(['script', 'style', 'iframe', 'video', 'noscript', 'form']):
        node.decompose()
    parts, seen, words = [], set(), []

    def flush():
        line = plain(' '.join(words))
        words.clear()
        if line:
            parts.append('<p style="line-height:1.8">' + html.escape(line) + '</p>')

    def walk(node):
        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child) is NavigableString and child.strip():
                    words.append(str(child))
                continue
            if child.name == 'img':
                flush()
                url = safe_url(child.get('src') or child.get('data-src'))
                if not url or url in seen:
                    continue
                seen.add(url)
                if COMMON_IMAGE.search(unquote(urlsplit(url).path).rsplit('/', 1)[-1]):
                    ctx.log('입점사 공통 안내 이미지 제외: ' + url, 'INFO')
                    continue
                if url.startswith('http://'):  # 등록용은 https만: 같은 주소가 https로 열릴 때만 바꿈
                    secure = 'https://' + url[7:]
                    if check_public_image(secure, timeout=8, retries=0, checkpoint=ctx.checkpoint)['status'] == 'accessible':
                        url = secure
                    else:
                        ctx.log('상세 이미지가 https로 열리지 않아 http 주소 유지: ' + url, 'WARNING')
                parts.append(picture(url, '상품 상세'))
            elif child.name == 'table' and not child.select_one('img'):
                flush()
                table = table_markup(child)
                if table:
                    parts.append(table)
            else:
                block = child.name in ('p', 'div', 'li', 'center', 'h1', 'h2', 'h3', 'h4', 'br')
                if block:
                    flush()
                walk(child)
                if block:
                    flush()
    walk(doc)
    flush()
    return parts


def detail_html(ctx, detail, number):
    parts = editor_parts(ctx, str((detail.get('detail') or {}).get('prdtDtlInfo') or ''))
    if not parts:
        ctx.log(number + ': 판매자 상세 본문이 비어 있습니다.', 'WARNING')
    chart = safe_url((detail.get('sizeGuide') or {}).get('imageUrl')) if detail.get('sizeChartDispYn') != 'N' else ''
    if chart:
        parts += ['<h3>사이즈 변환표</h3>', picture(chart, '사이즈 변환표')]
    rows = [(plain(n.get('infoNotcName')), plain(n.get('prdtAddInfo'))) for n in detail.get('notice') or []]
    rows = [(k, v) for k, v in rows if k and not EMPTY.match(v)]
    if rows:
        cell = 'border:1px solid #ddd;padding:8px;text-align:left'
        parts += ['<h3>상품정보제공 고시</h3>', '<table style="border-collapse:collapse;width:100%"><tbody>'
                  + ''.join(f'<tr><th style="width:28%;background:#f6f6f6;{cell}">{html.escape(k)}</th><td style="{cell}">{html.escape(v)}</td></tr>' for k, v in rows)
                  + '</tbody></table>']
    else:
        ctx.log(number + ': 상품정보제공 고시가 없습니다.', 'WARNING')
    return '<div style="max-width:900px;margin:0 auto">' + ''.join(parts) + '</div>' if parts else ''


# ───────────────────────── 실행 ─────────────────────────
def positive(value):
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def load(ctx, number):
    info = api(ctx, '/product/info', prdtNo=number)
    if not isinstance(info, dict) or str(info.get('prdtNo')) != number:
        raise CrawlError('ABC마트에 없는 상품이거나 판매가 종료됐습니다: ' + number)
    return info


def collect_product(ctx, number, row, info, detail, shared_style=False):
    style = plain(info.get('styleInfo'))
    if not re.search(r'\d', style):  # 입점사가 스타일코드 칸에 '모자'·'베이직'을 넣은 상품
        ctx.log(f'{number}: 스타일코드가 "{style}"라 품번 대신 상품코드를 사용합니다.', 'WARNING')
        style = number
    brand = plain((info.get('brand') or {}).get('brandName'))
    raw_name = plain(info.get('prdtName'))
    if not raw_name:
        raise CrawlError(number + ': 상품명 없음')
    record = {'product_code': style, 'product_name': clean_product_name(raw_name, [brand] if brand else [], [style, number]) or raw_name,
              'product_url': product_url(number), '원본 상품명': raw_name, '브랜드': brand, '상품코드': number}
    sizes, colors = options(ctx, info)
    if ctx.enabled('price'):
        record['price'] = positive(info.get('displayProductPrice'))
    if ctx.enabled('regular_price'):
        record['regular_price'] = positive((info.get('productPrice') or {}).get('normalAmt'))
        if record['regular_price'] is None:
            ctx.log(number + ': 정상가 미표시 → 빈칸', 'WARNING')
    if ctx.enabled('category'):
        record['category'] = plain(info.get('stdCtgrNameInline'))
    if ctx.enabled('detail_page'):
        record['detail_page'] = detail_html(ctx, detail, number)
    want_main, want_extra = ctx.enabled('main_image'), ctx.enabled('additional_images')
    photos = []
    if want_main or want_extra:
        photos = gallery(ctx, info, number)
        if not photos:
            raise CrawlError(f'{style} ({number}): 쓸 수 있는 상품 사진이 없습니다.')

    if len(colors) > 1:
        if shared_style and style != number:  # 같은 스타일코드의 다른 상품과 색상 매핑이 섞이지 않게
            style = record['product_code'] = number
            ctx.log(f'{number}: 스타일코드가 같은 상품이 여러 개라 품번 대신 상품코드로 구분합니다.', 'WARNING')
        palette = [dict(color_name=n, color_code='', **({'size': ','.join(s)} if ctx.enabled('size') else {})) for n, s in colors.items()]
        if ctx.enabled('size'):
            lists = {tuple(s) for s in colors.values()}
            record['size'] = ','.join(next(iter(lists))) if len(lists) == 1 else None
        if not photos:
            ctx.emit_metadata(record, palette)
        for url in photos:
            ctx.emit_unmapped(dict(record), [dict(c) for c in palette], url, shared_detail_html=record.get('detail_page', ''))
        ctx.log(f'{style}: 한 페이지에 색상 {len(palette)}개 → 사진 {len(photos)}장을 색상 매핑 화면에서 연결하세요.', 'SUCCESS')
        return

    name = code = ''
    if colors:
        option, sizes = next(iter(colors.items()))
        if COLOR_WORD.search(option) or VAGUE.search(plain(info.get('prdtColorInfo')) or '멀티'):
            name = option
    if not name:
        name, code = product_color(ctx, info, row, detail)
    if not name and not code:
        raise CrawlError(f'{style} ({number}): 색상 정보 없음')
    if not name:
        ctx.log(f'{style}: 색상명이 없어 색상코드 {code}만 표시합니다.', 'WARNING')
    elif VAGUE.search(name):
        ctx.log(f'{style}: 사이트가 색상을 "{name}"로만 표시합니다. 색상명을 확인하세요.', 'WARNING')
    record.update(color=f'{name} ({code})' if name and code else name or code, color_name=name, color_code=code)
    if ctx.enabled('size'):
        record['size'] = ','.join(sizes)
    if want_main:
        record['main_image'] = photos[0]
    if want_extra:
        extras = ((photos[1:] if want_main else photos) or photos[:1])[:5]
        if len(photos) == 1:
            ctx.log(style + ': 사진이 1장뿐이라 추가이미지에 다시 사용합니다.', 'WARNING')
        record['additional_images'] = ','.join(extras + [extras[-1]] * (5 - len(extras)))
    ctx.emit_result(record)


def crawl(ctx):
    ctx.allow_automatic_results = True  # 상품 하나 = 색상 하나면 자동 완료
    ctx.log('ABC마트 크롤러 ' + REVISION, 'INFO')
    try:
        number, style = parse_input(ctx.product_code)
        ctx.stage('ABC마트 검색 · ' + (number or style))
        found, wanted = find_products(ctx, number, style)
    except CrawlError as exc:
        ctx.fail_item(str(exc))
        return
    done, errors, offered = {}, [], []
    for no, row in found:
        ctx.stage('ABC마트 상품 확인 · ' + no)
        try:
            info = load(ctx, no)
            official, group = plain(info.get('prdtColorInfo')), plain(row.get('COLOR_ID'))
            offered.append(official or group or no)
            if wanted and compact(wanted) not in (compact(official), compact(group)):
                continue
            key = (compact(info.get('styleInfo')), compact(official), compact(group))
            if compact(official) and not VAGUE.search(official) and key in done:
                ctx.log(f'{no}: {done[key]}과 스타일코드·색상이 같은 재등록 상품이라 제외', 'WARNING')
                continue
            if info.get('sellStatCode') != '10001':
                ctx.log(f'{no}: 판매중 상태가 아닙니다(상태 {info.get("sellStatCode")}). 표시된 정보로 수집합니다.', 'WARNING')
            need_detail = ctx.enabled('detail_page') or not official or bool(VAGUE.search(official))  # 고시의 색상 확인용
            detail = api(ctx, '/product/info/detail', prdtNo=no) if need_detail else {}
            collect_product(ctx, no, row, info, detail if isinstance(detail, dict) else {}, len(found) > 1)
            done[key] = no
        except CrawlError as exc:
            errors.append(str(exc))
            if '접속을 막았습니다' in str(exc) or '접속 제한' in str(exc):
                break
    if not done and not errors:
        errors.append(f'{style}: 지정한 색상 {wanted}이 없습니다. 사이트 색상: ' + ', '.join(offered))
    for message in errors:
        ctx.fail_item(message)
