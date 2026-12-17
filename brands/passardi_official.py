PORTAL_API_VERSION = 1
"""파사디(PASSARDI) 공식몰 psdg-passardi.com (고도몰).
자체상품코드 1개 = 색상별 상품 페이지 여러 개(예: P26WSL553M → BLACK 페이지, BEIGE 페이지).
색상 페이지마다 그 색의 사진만 있으므로 색상별 자동 매핑. 한 페이지에 색상이 여러 개면 그 페이지 사진만 수동 매핑.
"""
REVISION = '2026-12-17-passardi-official'


# ───────────────────────── 공통 도우미 (브랜드 파일마다 동일하게 포함) ─────────────────────────
import hashlib
import ast
import html
import io
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit, parse_qs, unquote
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image, UnidentifiedImageError
from crawler_rules import check_public_image, validate_gallery_image, gallery_slots
from detail_store import excel_detail
from regular_price import amount, collect_regular_price, merge_regular_prices

POLICY = {'checked_on': '2026-11-12', 'source': 'https://marketplace.coupang.com/mba/listing',
          'route': 'WING 웹/엑셀', 'min_side': 500, 'max_bytes': 10000000,
          'formats': ('JPEG', 'PNG', 'WEBP'), 'max_aspect': 1.8,
          'note': '정지 WebP·비율 1.8은 프로젝트 보수적 정책이며 WING 공식 비율 제한이 아님. 등록 승인 전체는 보장하지 않음.'}
DETAIL_MAX_BYTES = 30000000
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
# 대표·추가 후보에서 빼는 구체적 신호(파일 경로·alt). 일반 순번 _01/_02는 신호가 아님.
SHOT_NEGATIVE = re.compile(r'size[_-]?(?:guide|chart|info)|sizechart|measure|사이즈|실측|측정|고시|notice|banner|'
                           r'collage|swatch|colorchip|color_chip|logo|icon|cs_info|delivery|shipping|배송|교환|반품|'
                           r'event|coupon|review', re.I)


class CrawlError(Exception):
    """현재 입력 행의 수집 실패."""


def fetch(ctx, url, hosts, *, data=None, headers=None, limit=8000000, timeout=20, method=None):
    """제한된 시간·용량·재시도로 공식 출처만 조회. 4xx는 재시도하지 않는다."""
    url = quote(url, safe=':/?&=%+#,;@!$*()~[]')
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or (hosts and parts.hostname not in hosts):
        raise CrawlError('허용되지 않은 조회 주소: ' + url)
    head = {'User-Agent': UA, 'Accept-Language': 'ko-KR,ko;q=0.9', 'Accept': '*/*'}
    head.update(headers or {})
    failure = ''
    for attempt in range(3):
        ctx.checkpoint()
        try:
            req = Request(url, data=data, headers=head, method=method)
            with build_opener().open(req, timeout=timeout) as response:
                final = response.geturl()
                if hosts and urlsplit(final).hostname not in hosts:
                    raise CrawlError('공식 출처 밖으로 이동: ' + final)
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise CrawlError('응답 최대 용량 초과: ' + url)
                return body, final, response.headers.get('Content-Type', '')
        except HTTPError as exc:
            code = exc.code
            exc.close()
            failure = 'HTTP ' + str(code) + ': ' + url
            if code in (400, 401, 403, 404, 410):
                raise CrawlError(failure) from None
        except (URLError, TimeoutError, OSError) as exc:
            failure = '통신 오류: ' + url + ': ' + str(exc)
        finally:
            ctx.checkpoint()
        if attempt < 2:
            ctx.log(str(attempt + 1) + '/2 재시도: ' + failure, 'WARNING')
    raise CrawlError(failure or ('요청 실패: ' + url))


def decode(body, content_type=''):
    match = re.search(r'charset=([\w-]+)', content_type or '', re.I)
    for encoding in ([match[1]] if match else []) + ['utf-8-sig', 'cp949']:
        try:
            return body.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode('utf-8', errors='replace')


def soup(text):
    return BeautifulSoup(text, 'html.parser')


def get_html(ctx, url, hosts, **kw):
    body, final, ctype = fetch(ctx, url, hosts, **kw)
    return decode(body, ctype), final


def get_json(ctx, url, hosts, **kw):
    headers = dict({'Accept': 'application/json, text/plain, */*'}, **kw.pop('headers', {}))
    body, final, ctype = fetch(ctx, url, hosts, headers=headers, **kw)
    try:
        return json.loads(decode(body, ctype))
    except ValueError as exc:
        raise CrawlError('JSON 응답 해석 실패: ' + url) from exc


def absolute(base, src):
    src = (src or '').strip()
    if not src or src.startswith('data:') or src.startswith('javascript'):
        return ''
    if src.startswith('//'):
        src = 'https:' + src
    url = urljoin(base, src)
    if url.startswith('http://'):
        url = 'https://' + url[7:]
    return url.split('#')[0]


def img_src(tag):
    for key in ('ec-data-src', 'data-src', 'data-original', 'data-lazy', 'src'):
        value = (tag.get(key) or '').strip()
        if value and not value.startswith('data:'):
            return value
    return ''


def esc(value):
    return html.escape(re.sub(r'\s+', ' ', str(value or '')).strip(), quote=True)


def bounded(pattern, text):
    return re.search(r'(?<![A-Za-z0-9])' + re.escape(pattern) + r'(?![A-Za-z0-9])', text or '', re.I) is not None


def clean_name(raw, aliases, codes, drop_tags=True):
    """브랜드명·공식 품번이 실제로 들어 있을 때만 제거. 앞쪽 [행사/브랜드] 태그는 출력 정리로 제거."""
    name = str(raw or '')
    if drop_tags:
        name = re.sub(r'^\s*(?:\[[^\]]*\]\s*)+', '', name)
    for token in sorted({t for t in list(aliases) + list(codes) if t}, key=len, reverse=True):
        name = re.sub(r'[\(\[]\s*' + re.escape(token) + r'(?:[_\-][A-Za-z0-9]{1,4})?\s*[\)\]]', ' ', name, flags=re.I)
        name = re.sub(r'(?<![A-Za-z0-9가-힣])' + re.escape(token) + r'(?:_[A-Za-z0-9]{1,4})?(?![A-Za-z0-9가-힣])', ' ', name, flags=re.I)
    name = re.sub(r'\(\s*\)|\[\s*\]', ' ', name)
    name = re.sub(r'\s+', ' ', name).strip(' -_/|·')
    if not name:
        raise CrawlError('정리 후 실제 상품명이 비었습니다: ' + str(raw))
    return name


def split_color(text):
    """'블랙(BK)'·'(39)Ivory'·'39 Ivory'·'BK_블랙' → (이름, 코드). 근거 없는 숫자는 코드로 보지 않는다."""
    value = re.sub(r'\s+', ' ', str(text or '')).strip()
    for pattern, ni, ci in ((r'^(.+?)\s*\(\s*([A-Za-z0-9]{1,4})\s*\)$', 1, 2),
                            (r'^\(\s*([A-Za-z0-9]{1,4})\s*\)\s*(.+)$', 2, 1),
                            (r'^(\d{2,3})\s+([A-Za-z가-힣].*)$', 2, 1),
                            (r'^([A-Z0-9]{1,4})_(.+)$', 2, 1)):
        match = re.match(pattern, value)
        if match:
            return match[ni].strip(), match[ci].strip().upper()
    return value, ''


def color_entry(name, code=''):
    name, code = str(name or '').strip(), str(code or '').strip()
    if not name and not code:
        raise CrawlError('실제 색상명 또는 색상코드가 없습니다.')
    label = name + ' (' + code + ')' if name and code else name or code
    return {'color_name': name, 'color_code': code, 'label': label}


def palette_of(colors):
    result = []
    for color in colors:
        entry = {'color_name': color['color_name'], 'color_code': color['color_code']}
        if entry not in result:
            result.append(entry)
    if not result:
        raise CrawlError('공식 색상 후보가 없어 수집할 수 없습니다.')
    return result


def joined(values):
    return ','.join(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))


# ── 이미지 검사 ──
def inspect(ctx, url, cache, max_bytes=None):
    """공개 GET(쿠키·Referer 없음) + 실제 바이트 해독. 결과는 URL별 캐시."""
    key = (url, max_bytes or POLICY['max_bytes'])
    if key not in cache:
        ctx.checkpoint()
        result = check_public_image(url, timeout=12, max_bytes=max_bytes or POLICY['max_bytes'], retries=1, checkpoint=ctx.checkpoint)
        if result['status'] == 'accessible':
            try:
                with Image.open(io.BytesIO(result['data'])) as im:
                    result['animated'] = bool(getattr(im, 'is_animated', False))
            except (UnidentifiedImageError, OSError, ValueError):
                result['animated'] = False
            result['digest'] = hashlib.sha256(result['data']).hexdigest()
        cache[key] = result
        ctx.checkpoint()
    return cache[key]


def shot_problem(result, url, context=''):
    """대표·추가 후보 규칙. 빈 문자열이면 통과."""
    if result['status'] != 'accessible':
        return '공개 접근/해독 불가(' + result['status'] + '): ' + ', '.join(result.get('reasons') or [])
    width, height, fmt = result.get('width') or 0, result.get('height') or 0, result.get('format')
    if fmt not in POLICY['formats']:
        return '정책 외 형식 ' + str(fmt)
    if result.get('animated'):
        return '애니메이션 이미지'
    if len(result['data']) > POLICY['max_bytes']:
        return '10,000,000바이트 초과'
    if min(width, height) < POLICY['min_side']:
        return '짧은 변 500px 미만 ' + str(width) + 'x' + str(height)
    if max(width, height) / min(width, height) > POLICY['max_aspect']:
        return '통짜·배너 의심 비율 ' + str(width) + 'x' + str(height)
    if SHOT_NEGATIVE.search(unquote(urlsplit(url).path) + ' ' + str(context or '')):
        return '사이즈표·고시·배너 등 제외 신호'
    return ''


def screen_shots(ctx, urls, cache, seen=None, contexts=None):
    """규칙을 통과한 개별 컷 URL 목록(원래 순서). 같은 바이트는 1장만."""
    seen = set() if seen is None else seen
    accepted = []
    for url in urls:
        ctx.checkpoint()
        result = inspect(ctx, url, cache)
        problem = shot_problem(result, url, (contexts or {}).get(url, ''))
        if problem:
            ctx.log('사진 후보 제외: ' + problem + ' / ' + url, 'WARNING')
            continue
        if result['digest'] in seen:
            continue
        seen.add(result['digest'])
        accepted.append(url)
        ctx.log('사진 후보 채택: ' + str(result['format']) + ' ' + str(result['width']) + 'x' + str(result['height']) + ' / ' + url, 'INFO')
    return accepted


def first_open(ctx, variants, cache):
    """같은 사진의 big→medium→small 등 후보 중 실제 열리는 첫 주소."""
    for url in variants:
        if inspect(ctx, url, cache)['status'] == 'accessible':
            return url
    return ''


def auto_slots(ctx, urls, cache, mapping_evidence):
    """공식 색상 연결이 확인된 사진만 자동 채택. 대표 1 + 추가 5슬롯."""
    candidates = []
    for url in urls:
        result = inspect(ctx, url, cache)
        if result['status'] != 'accessible':
            continue
        validation = validate_gallery_image(result['data'], role='product_shot', mapping_verified=True,
            single_shot_verified=True, mapping_evidence=mapping_evidence,
            content_evidence='공식 상품 갤러리 영역; 형식·픽셀·비율·제외 신호 검사 통과 ' + str(result['width']) + 'x' + str(result['height']))
        candidates.append({'url': url, 'validation': validation})
    main, extras, warning = gallery_slots(candidates)
    if warning:
        ctx.log(warning, 'WARNING')
    return main or '', extras


def apply_images(ctx, record, main, extras):
    if ctx.enabled('main_image'):
        record['main_image'] = main
    if ctx.enabled('additional_images'):
        record['additional_images'] = ','.join(extras)


# 상세는 공식 본문 이미지 원본만 사용한다.
def detail_images(ctx, urls, cache):
    """상세 이미지: 공개 접근 확인. 거부(403/404/HTML)는 해당 파일만 경고 후 생략, 일시 오류는 실패."""
    kept = []
    for url in dict.fromkeys(urls):
        ctx.checkpoint()
        result = inspect(ctx, url, cache, DETAIL_MAX_BYTES)
        if result['status'] == 'accessible':
            kept.append(url)
        elif result['status'] == 'inaccessible':
            ctx.log('상세 이미지 공개 접근 거부/없음 → 해당 파일만 생략: ' + url + ' / ' + ', '.join(result['reasons']), 'WARNING')
        else:
            raise CrawlError('선택한 상세 이미지 확인 미완료(일시 오류): ' + url)
    return kept


def build_detail(ctx, images):
    if not images:raise CrawlError('상세페이지 수집 실패: 공식 상품 본문 이미지 없음')
    markup='<div>'+''.join('<p><img src="'+html.escape(u,quote=True)+'" alt="상품 상세"></p>' for u in images)+'</div>'
    compact,overflow=excel_detail(markup)
    if overflow:raise CrawlError('상세 HTML Excel 셀 한도 초과')
    return compact


def finish_failures(ctx, failures, emitted, raw):
    if failures:
        raise RuntimeError('일부 상품/색상 수집 미완료: ' + ' / '.join(failures))
    if not emitted:
        raise CrawlError('정확히 일치하는 공식 상품을 찾지 못했습니다: ' + raw)

# 파사디 · 공식몰 (고도몰)
SITE = 'https://www.psdg-passardi.com'
HOSTS = ('www.psdg-passardi.com', 'psdg-passardi.com')
BRAND = '파사디'
CODE_RE = re.compile(r'[A-Z][A-Z0-9]{6,15}')


def search(ctx, code):
    """공식 검색(자체상품코드도 검색됨) → 상품번호 목록(중복 제거, 최대 10페이지)."""
    numbers, page = [], 1
    while page <= 10:
        text, final = get_html(ctx, SITE + '/goods/goods_search.php?' + urlencode({'keyword': code, 'page': page}), HOSTS)
        new = 0
        for anchor in soup(text).select('.item_cont a[href*="goodsNo="], .goods_list_cont a[href*="goodsNo="]'):
            match = re.search(r'goodsNo=(\d+)', anchor.get('href', ''))
            if match and match[1] not in numbers:
                numbers.append(match[1])
                new += 1
        if not new:
            break
        page += 1
    return numbers


def product(ctx, number):
    url = SITE + '/goods/goods_view.php?goodsNo=' + number
    text, final = get_html(ctx, url, HOSTS)
    doc = soup(text)
    heading = doc.select_one('.item_detail_tit h3')
    og = doc.select_one('meta[property="og:title"]')
    name = (heading.get_text(' ', strip=True) if heading else '') or (og.get('content', '') if og else '')
    rows = {}
    for dl in doc.select('.item_detail_list dl'):
        dt, dd = dl.select_one('dt'), dl.select_one('dd')
        if dt and dd:
            rows.setdefault(dt.get_text(' ', strip=True), re.sub(r'\s+', ' ', dd.get_text(' ', strip=True)))
    options = []
    select = doc.select_one('select[name="optionSnoInput"]')
    for option in select.select('option') if select else []:
        value = option.get('value') or ''
        if not value:
            continue
        label = value.split('^|^', 1)[1] if '^|^' in value else re.sub(r'\s*:.*$', '', option.get_text(' ', strip=True))
        label = re.sub(r'\s*\[품절\]\s*$', '', label).strip()
        parts = [p.strip() for p in label.split('/') if p.strip()]
        if len(parts) < 2:
            continue
        # 옵션 제목 '사이즈/컬러': 첫 칸=사이즈, 나머지=색상(I/BEIGE·O/WHITE처럼 색상에 '/'가 들어감)
        options.append({'size': parts[0], 'color': '/'.join(parts[1:]), 'soldout': '품절' in option.get_text()})
    title = select.select_one('option').get_text(' ', strip=True) if select and select.select_one('option') else ''
    if options and not re.search(r'사이즈\s*/\s*(컬러|색상)', title):
        ctx.log('옵션 제목이 사이즈/컬러 형식이 아님(' + title + '): 첫 칸=사이즈로 해석', 'WARNING')
    return dict(url=final if 'goodsNo=' + number in final else url, number=number, doc=doc, text=text, name=name,
                code=rows.get('자체상품코드', '').strip().upper(), rows=rows, options=options)


def gallery(page):
    """공식 갤러리: 같은 인덱스는 확대(magnify) 원본 우선, 없으면 detail. 썸네일(thumb) 제외."""
    arrays = {'magnify': {}, 'detail': {}}
    pattern = r"(magnify|detail)KeyID\[(\d+)\]\s*=\s*(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')"
    for match in re.finditer(pattern, page['text']):
        try:
            markup = ast.literal_eval(match[3])
        except (SyntaxError, ValueError):
            continue
        for image in soup(markup).select('img'):
            url = absolute(page['url'], img_src(image))
            if url and '/thumb/' not in url and '/goods/' + page['number'] + '/image/' in url:
                arrays[match[1]][int(match[2])] = url
    result = []
    for index in sorted(set(arrays['magnify']) | set(arrays['detail'])):
        url = arrays['magnify'].get(index) or arrays['detail'].get(index)
        if url not in result:
            result.append(url)
    return result


def body_images(ctx, page):
    """상세 본문(.detail_explain_box) 이미지 원본 주소. 본문에 직접 박힌 이미지(data:)는 주소가 없어 생략."""
    box = page['doc'].select_one('.detail_explain_box .txt-manual') or page['doc'].select_one('.detail_explain_box') or page['doc'].select_one('#detail')
    urls, inline = [], 0
    for img in box.select('img') if box else []:
        raw = img_src(img)
        if (img.get('src') or '').startswith('data:') and not raw:
            inline += 1
            continue
        url = absolute(page['url'], raw)
        if url and url not in urls and not re.search(r'banner|logo|icon|delivery|배송|교환|반품', url, re.I):
            urls.append(url)
    if inline:
        ctx.log('상세 본문에 직접 박힌 이미지 ' + str(inline) + '장(사이즈표 등)은 주소가 없어 생략: ' + page['url'], 'WARNING')
    return urls


def price_of(page):
    """판매가 = 할인적용가(표시될 때) 또는 공식 판매가. 정상가 = 공식 정가, 없으면 할인 전 판매가(할인적용가가 따로 표시될 때만)."""
    listed = amount(re.sub(r'[^\d]', '', page['rows'].get('판매가', '')) or None)
    hidden = page['doc'].select_one('input[name="set_goods_price"]')
    listed = listed or amount(hidden.get('value') if hidden else None)
    discounted = amount(re.sub(r'[^\d]', '', page['rows'].get('할인적용가', '')) or None)
    sale = discounted if discounted and listed and discounted < listed else listed
    return sale, listed, discounted


def regular_of(page):
    fixed = page['doc'].select_one('input[name="set_goods_fixedPrice"]')
    value = amount(fixed.get('value') if fixed else None)
    if value:
        return value
    sale, listed, discounted = price_of(page)
    return listed if discounted and listed and discounted < listed else None


def crawl(ctx):
    raw = re.sub(r'\s+', '', str(ctx.product_code)).upper()
    if not (CODE_RE.fullmatch(raw) or re.fullmatch(r'1\d{9}', raw)):
        ctx.fail_item('품번 형식 오류: 파사디 자체상품코드(예: P26WSL553M) 또는 상품번호(10자리)')
        raise CrawlError('품번 형식 오류')
    ctx.log('파사디 공홈 코드 버전: ' + REVISION, 'INFO')
    ctx.allow_automatic_results = True
    wants = ctx.enabled('main_image') or ctx.enabled('additional_images')
    cache, failures, emitted, pages = {}, [], set(), []
    try:
        ctx.stage('파사디 공식몰 검색: ' + raw)
        numbers = [raw] if raw.isdigit() else search(ctx, raw)
        seen_colors = {}
        for number in numbers:
            try:
                page = product(ctx, number)
            except CrawlError as exc:
                failures.append(number + ': ' + str(exc))
                ctx.fail_item(number + ': ' + str(exc))
                continue
            if not raw.isdigit() and page['code'] != raw:
                if page['code']:
                    ctx.log('자체상품코드 불일치 제외(' + page['code'] + '): ' + page['url'], 'INFO')
                continue
            if not page['options']:
                ctx.log('공식 옵션(사이즈/컬러) 없음 → 제외: ' + page['url'], 'WARNING')
                continue
            colors = list(dict.fromkeys(o['color'] for o in page['options']))
            dup = [c for c in colors if c in seen_colors]
            if dup and len(dup) == len(colors):
                ctx.log('같은 색상(' + ','.join(dup) + ')의 중복 상품 페이지 제외: ' + page['url'] + ' (먼저 찾은 ' + seen_colors[dup[0]] + ' 사용)', 'WARNING')
                continue
            for c in colors:
                seen_colors.setdefault(c, page['url'])
            page['colors'] = colors
            pages.append(page)
        if not pages:
            if failures:
                raise RuntimeError('상품 페이지 수집 미완료: ' + ' / '.join(failures))
            raise CrawlError('자체상품코드가 정확히 일치하는 파사디 상품을 찾지 못했습니다: ' + raw)
        ctx.log('일치 상품 페이지 ' + str(len(pages)) + '개(색상 ' + ','.join(c for p in pages for c in p['colors']) + ')', 'INFO')

        shared = ''
        bodies = {p['number']: body_images(ctx, p) for p in pages}
        if ctx.enabled('detail_page'):
            images = []
            for page in pages:  # 색상별 페이지의 본문 사진을 모두 이어 붙임(같은 주소는 1번)
                images.extend(u for u in bodies[page['number']] if u not in images)
            shared = build_detail(ctx, detail_images(ctx, images, cache))

        def record_of(page, color):
            record = dict(product_code=raw, product_name=clean_name(page['name'], [BRAND, 'PASSARDI'], [raw]),
                          product_url=page['url'], **{'원본 상품명': page['name']})
            if ctx.enabled('size'):
                record['size'] = joined(o['size'] for o in page['options'] if o['color'] == color)
            if ctx.enabled('price'):
                sale, listed, discounted = price_of(page)
                record['price'] = sale
                if sale is None:
                    ctx.log('공식 판매가 확인 불가: 빈칸', 'WARNING')
            if ctx.enabled('regular_price'):
                ctx.checkpoint()
                record['regular_price'] = regular_of(page)
                if record['regular_price'] is None:
                    ctx.log('정가·할인 전 판매가 없음: 정상가 빈칸, 나머지 수집 계속', 'WARNING')
            if ctx.enabled('category'):
                record['category'] = ' > '.join(t.get_text(' ', strip=True) for t in page['doc'].select('.location_wrap .location_tit') if t.get_text(strip=True))
            if ctx.enabled('detail_page'):
                record['detail_page'] = shared
            return record

        manual, palette = [], []
        for page in pages:
            ctx.checkpoint()
            photos = gallery(page) + [u for u in bodies[page['number']] if u not in gallery(page)] if wants else []
            if len(page['colors']) == 1 or not wants:
                for color in page['colors']:
                    if color in emitted:
                        continue
                    record = record_of(page, color)
                    entry = color_entry(color)
                    record.update(color=entry['label'], color_name=entry['color_name'], color_code=entry['color_code'])
                    if wants:
                        accepted = screen_shots(ctx, photos, cache)
                        main, extras = auto_slots(ctx, accepted, cache, '색상별 공식 상품 페이지(옵션 색상 1개: ' + color + ')') if accepted else ('', [])
                        if not main:
                            ctx.log('규격을 통과한 사진 없음: ' + page['url'], 'WARNING')
                        apply_images(ctx, record, main, extras)
                    ctx.emit_result(record)
                    emitted.add(color)
                continue
            palette.extend(color_entry(c) for c in page['colors'] if color_entry(c) not in palette)
            manual.extend((u, page) for u in screen_shots(ctx, photos, cache))
        if manual:
            ctx.stage('수동 색상 매핑 후보 전송')
            first = manual[0][1]
            common = record_of(first, first['colors'][0])
            if ctx.enabled('size'):
                common['size'] = joined(o['size'] for o in first['options'])
            for url, page in manual:
                ctx.emit_unmapped(dict(common), palette_of(palette), url, shared_detail_html=shared)
            emitted.add('manual')
        finish_failures(ctx, failures, emitted, raw)
    except Exception as exc:
        if not failures:
            ctx.fail_item(str(exc))
        raise
