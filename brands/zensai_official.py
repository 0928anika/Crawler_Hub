PORTAL_API_VERSION = 1
"""젠사이 (공식 홈페이지) — 자동 색상 매핑 크롤러

색상별 공식 갤러리에서 정지 GIF는 동일 크기 JPG로 변환한 후 검증한다.
"""
REVISION = 'zensai-gallery-3'

# ───────────────────────── 공통 도우미 (브랜드 파일마다 동일하게 포함) ─────────────────────────
import hashlib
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
from local_images import crop_url, wing_image_url_allowed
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


def shot_problem(result, url, context='', *, gif_source=False):
    """대표·추가 후보 규칙. 빈 문자열이면 통과."""
    if result['status'] != 'accessible':
        return '공개 접근/해독 불가(' + result['status'] + '): ' + ', '.join(result.get('reasons') or [])
    width, height, fmt = result.get('width') or 0, result.get('height') or 0, result.get('format')
    if result.get('animated'):
        return '애니메이션 이미지'
    if fmt not in POLICY['formats'] and not (gif_source and fmt == 'GIF'):
        return '정책 외 형식 ' + str(fmt)
    if len(result['data']) > POLICY['max_bytes']:
        return '10,000,000바이트 초과'
    if min(width, height) < POLICY['min_side']:
        return '짧은 변 500px 미만 ' + str(width) + 'x' + str(height)
    if max(width, height) / min(width, height) > POLICY['max_aspect']:
        return '통짜·배너 의심 비율 ' + str(width) + 'x' + str(height)
    if SHOT_NEGATIVE.search(unquote(urlsplit(url).path) + ' ' + str(context or '')):
        return '사이즈표·고시·배너 등 제외 신호'
    return ''


def static_jpeg(ctx, source, info, cache):
    """공개 상품컷만 변환하고, CDN의 포맷 인자 대신 실제 응답을 확인한다."""
    variants = [
        crop_url(source, source_format='GIF'),
        source.replace('://cdn.imweb.me/', '://cdn-optimized.imweb.me/') + '?w=1920&f=jpg',
    ]
    for url in variants:
        if not wing_image_url_allowed(url, ctx.log):
            continue
        result = inspect(ctx, url, cache)
        problem = shot_problem(result, url)
        if not problem and result['format'] == 'JPEG' and (result['width'], result['height']) == (info['width'], info['height']):
            return url, result
        ctx.log('정지 GIF 변환 제외: ' + (problem or '원본 크기의 JPG가 아님') + ' / ' + url, 'WARNING')
    return '', None


def screen_shots(ctx, urls, cache, seen=None, contexts=None):
    """규칙을 통과한 개별 컷 URL 목록(원래 순서). 같은 바이트는 1장만."""
    seen = set() if seen is None else seen
    accepted = []
    for url in urls:
        ctx.checkpoint()
        result = inspect(ctx, url, cache)
        gif_source = result.get('format') == 'GIF' and url.startswith('https://cdn.imweb.me/upload/') and not urlsplit(url).query
        problem = shot_problem(result, url, (contexts or {}).get(url, ''), gif_source=gif_source)
        if problem:
            ctx.log('사진 후보 제외: ' + problem + ' / ' + url, 'WARNING')
            continue
        if gif_source:
            url, result = static_jpeg(ctx, url, result, cache)
            if not url:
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


# ── 상세 HTML: 상품 이미지 + 상품정보고시 + 사이즈표(그림→표→주석) ──
TH = '<th style="border:1px solid #ddd;padding:6px 10px;background:#f6f6f6;text-align:left">'
TD = '<td style="border:1px solid #ddd;padding:6px 10px">'
TABLE = '<table style="width:100%;border-collapse:collapse;font-size:13px"><tbody>'


def notice_table(pairs):
    rows = [(k, v) for k, v in pairs if str(k or '').strip() and str(v or '').strip()]
    if not rows:
        return ''
    body = ''.join('<tr>' + TH + esc(k) + '</th>' + TD + esc(v) + '</td></tr>' for k, v in rows)
    return '<h3>상품정보고시</h3>' + TABLE + body + '</tbody></table>'


def grid_table(rows, header_rows=1):
    """[[셀,...]] 또는 [[(텍스트,colspan,rowspan),...]] → 실제 표."""
    out = []
    for index, row in enumerate(rows):
        cells = []
        for cell in row:
            text, colspan, rowspan = cell if isinstance(cell, tuple) else (cell, 1, 1)
            tag = 'th' if index < header_rows else 'td'
            attrs = (' colspan="' + str(colspan) + '"' if colspan > 1 else '') + (' rowspan="' + str(rowspan) + '"' if rowspan > 1 else '')
            style = TH if tag == 'th' else TD
            cells.append(style.replace('<' + tag, '<' + tag + attrs, 1) + esc(text) + '</' + tag + '>')
        out.append('<tr>' + ''.join(cells) + '</tr>')
    return TABLE + ''.join(out) + '</tbody></table>' if out else ''


def copy_table(node):
    """원본 table의 머리글·단위·rowspan/colspan을 보존해 깨끗한 표로 재구성."""
    rows = []
    header_rows = 0
    for tr in node.select('tr'):
        cells = []
        for cell in tr.find_all(['th', 'td'], recursive=False):
            span = lambda k: int(cell.get(k)) if str(cell.get(k, '')).isdigit() and 1 < int(cell.get(k)) <= 100 else 1
            cells.append((cell.get_text(' ', strip=True), span('colspan'), span('rowspan')))
        if cells and any(c[0] for c in cells):
            if all(c.name == 'th' for c in tr.find_all(['th', 'td'], recursive=False)) and header_rows == len(rows):
                header_rows += 1
            rows.append(cells)
    if len(rows) < 2:
        return ''
    return grid_table(rows, header_rows or 1)


def size_section(blocks):
    """blocks: [(그림URL 목록, 표HTML, 주석 목록)] — 각 묶음에서 그림 먼저, 표, 주석 순."""
    parts = []
    for figures, table, notes in blocks:
        chunk = ''.join('<p><img src="' + html.escape(u, quote=True) + '" alt="사이즈 측정 안내"></p>' for u in figures)
        chunk += table or ''
        chunk += ''.join('<p style="font-size:12px;color:#666">' + esc(n) + '</p>' for n in notes if str(n).strip())
        if chunk:
            parts.append(chunk)
    return '<h3>사이즈 정보</h3>' + ''.join(parts) if parts else ''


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


def build_detail(ctx, images, notice='', sizes=''):
    markup = ''.join('<p><img src="' + html.escape(u, quote=True) + '" alt="상품 상세"></p>' for u in images)
    markup = '<div>' + markup + notice + sizes + '</div>'
    if not images and not notice and not sizes:
        ctx.log('공식 상세 이미지·고시·사이즈표를 찾지 못했습니다. 없는 자료는 만들지 않습니다.', 'WARNING')
        return ''
    if not notice:
        ctx.log('HTML 상품정보고시 표 없음(상세 이미지 안에 포함됐을 수 있음): 생략', 'INFO')
    compact, overflow = excel_detail(markup)
    if overflow:
        raise CrawlError('상세 HTML을 정리해도 Excel 셀 한도(32,767자) 초과')
    return compact


def finish_failures(ctx, failures, emitted, raw):
    if failures:
        raise RuntimeError('일부 상품/색상 수집 미완료: ' + ' / '.join(failures))
    if not emitted:
        raise CrawlError('정확히 일치하는 공식 상품을 찾지 못했습니다: ' + raw)

# ───────────────────────── 젠사이 공식몰 (아임웹, 자동 매핑) ─────────────────────────
# 색상마다 상품(SKU = 품번+영문 색상코드)이 따로 있고 상품명 [색상] 표기 → 색상 1개 = 상품 1개.
SITE = 'https://www.zensai.co.kr'
HOSTS = ('www.zensai.co.kr', 'zensai.co.kr')
ALIASES = ['젠사이', 'ZENSAI']
CODE = re.compile(r'\(\s*([A-Z0-9]{6,})\s*\)\s*$')
SKIP = re.compile(r'vendor-cdn\.imweb\.me|placeholder_image|npay|icon|logo|banner|\.svg|\.ico', re.I)


def key(value):
    return re.sub(r'[\s\-_]', '', str(value or '')).upper()


def mine(sku, base):
    return sku == base or (sku.startswith(base) and re.fullmatch(r'[A-Z]{1,3}', sku[len(base):]) is not None)


def original(url):
    """확대컷과 썸네일이 가리키는 같은 업로드 원본은 한 번만 확인한다."""
    url = url.replace('://cdn-optimized.imweb.me/', '://cdn.imweb.me/')
    parts = urlsplit(url)
    if url.startswith('https://cdn.imweb.me/upload/') and set(parse_qs(parts.query, keep_blank_values=True)) <= {'w', 'f'}:
        return parts._replace(query='').geturl()
    return url


def search_titles(ctx, base):
    text, final = get_html(ctx, SITE + '/search?' + urlencode({'keyword': base}), HOSTS)
    hits = []
    for a in soup(text).select('a[href*="idx="]'):
        match = re.search(r'[?&]idx=(\d+)', a.get('href', ''))
        name = a.get_text(' ', strip=True)
        code = CODE.search(name.upper())
        if match and code and mine(key(code[1]), base) and match[1] not in [h[1] for h in hits]:
            hits.append((absolute(final, a['href'].split('#')[0]), match[1]))
    return hits


def search(ctx, base):
    hits = search_titles(ctx, base)
    if hits:
        return hits
    # 공식 검색은 제목 끝의 코드만 찾기도 한다. 제목에서 빠진 문자만
    # 보완해 후보를 찾되, crawl의 상세 SKU·색상 일치 조건은 그대로 둔다.
    short = re.fullmatch(r'([A-Z]{3}\d[A-Z]{2}\d{2})\d(?:[A-Z]{2,3})?', base)
    prefixed = re.fullmatch(r'V(Z[A-Z]{2}\d[A-Z]{2}\d{3}(?:[A-Z]{2,3})?)', base)
    if short or prefixed:
        query = (short or prefixed)[1]
        ctx.log('검색 결과 없음 · 제목 후보 재조회 후 공식 SKU 대조: ' + query, 'INFO')
        return search_titles(ctx, query)
    return []


def sizes_of(ctx, idx, referer):
    body, _, ctype = fetch(ctx, SITE + '/shop/load_option.cm', HOSTS, data=urlencode({'prod_idx': idx}).encode(),
                           headers={'X-Requested-With': 'XMLHttpRequest', 'Referer': referer,
                                    'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'}, method='POST')
    try:
        data = json.loads(decode(body, ctype))
    except ValueError as exc:
        raise CrawlError('공식 옵션 응답 해석 실패') from exc
    result = []
    for item in soup(data.get('option_html') or '').select('.dropdown-item'):
        anchor = item.select_one('._requireOption') or item
        spans = anchor.select('span.blocked')
        label = (spans[0].get_text(' ', strip=True) if spans else anchor.get_text(' ', strip=True)).strip()
        if label and label not in result:
            result.append(label)  # 품절 표시 옵션도 유지
    return result


def crawl(ctx):
    raw_input = key(ctx.product_code)
    if not re.fullmatch(r'[A-Z0-9]{6,20}', raw_input):
        ctx.fail_item('품번 형식 오류: 기본 품번(예: ZAD4JP403) 또는 품번+색상코드')
        raise CrawlError('품번 형식 오류')
    ctx.log('젠사이 코드 버전: ' + REVISION, 'INFO')
    cache, failures, emitted = {}, [], set()
    try:
        ctx.stage('젠사이 공식 검색: ' + raw_input)
        for link, idx in search(ctx, raw_input):
            ctx.checkpoint()
            try:
                text, final = get_html(ctx, link, HOSTS)
                doc = soup(text)
                ld = {}
                for script in doc.select('script[type="application/ld+json"]'):
                    try:
                        item = json.loads(script.string or script.get_text())
                    except ValueError:
                        continue
                    if isinstance(item, dict) and item.get('@type') == 'Product':
                        ld = item
                        break
                og = doc.select_one('meta[property="og:title"]')
                full = re.sub(r'\s*:\s*ZENSAI.*$', '', str(ld.get('name') or (og.get('content') if og else '') or ''), flags=re.I).strip()
                found = CODE.search(full.upper())
                sku = key(ld.get('sku') or (found[1] if found else ''))
                if not sku:
                    raise CrawlError('공식 SKU(품번) 확인 실패: ' + final)
                split = re.match(r'^(.*?\d)([A-Z]{2,3})$', sku)
                style, cc = (split[1], split[2]) if split else (sku, '')
                if raw_input not in (style, sku):
                    ctx.log('SKU 불일치 제외: ' + sku + ' / ' + final, 'INFO')
                    continue
                name = CODE.sub('', full).strip()
                bracket = re.search(r'\[([^\]]+)\]', name)
                color_name = bracket[1].strip() if bracket else ''
                if bracket:
                    name = (name[:bracket.start()] + name[bracket.end():]).strip()
                color = color_entry(color_name, cc)
                if color['label'] in emitted:
                    continue
                record = dict(product_code=style, product_name=clean_name(name, ALIASES, [style, sku]), product_url=final,
                              color=color['label'], color_name=color['color_name'], color_code=color['color_code'], **{'원본 상품명': full})
                if ctx.enabled('size'):
                    record['size'] = joined(sizes_of(ctx, idx, final))
                offers = ld.get('offers') if isinstance(ld.get('offers'), dict) else {}
                if ctx.enabled('price'):
                    node = doc.select_one('.real_price')
                    record['price'] = amount(re.sub(r'[^\d]', '', node.get_text())) if node and re.search(r'\d', node.get_text()) else amount(offers.get('price'))
                if ctx.enabled('regular_price'):
                    ctx.checkpoint()
                    node = doc.select_one('.sale_price')
                    record['regular_price'] = amount(re.sub(r'[^\d]', '', node.get_text())) if node and re.search(r'\d', node.get_text()) else None
                    if record['regular_price'] is None:
                        ctx.log('독립 정상가(.sale_price 취소선) 없음/0/형식 오류: 빈칸, 나머지 수집 계속', 'WARNING')
                if ctx.enabled('category'):
                    slug = urlsplit(final).path.strip('/').split('/')[0]
                    anchor = next((a for a in doc.select('a[href]') if slug and slug != 'shop_view' and a['href'].rstrip('/') in ('/' + slug, SITE + '/' + slug) and a.get_text(strip=True)), None)
                    record['category'] = anchor.get_text(' ', strip=True) if anchor else ''
                photos = []
                for img in doc.select('#prod_image_list img'):
                    src = original(absolute(final, img.get('xoriginal') or img.get('data-original') or img_src(img)))
                    if src and '/upload/' in src and src not in photos and not SKIP.search(src):
                        photos.append(src)
                body = []
                template = doc.select_one('template#prodDetailPC') or doc.select_one('template#prodDetailMobile')
                if template is not None:
                    for img in soup(template.decode_contents()).select('img'):
                        src = original(absolute(final, img_src(img)))
                        if src and src not in body and src not in photos and not SKIP.search(src):
                            body.append(src)
                if ctx.enabled('main_image') or ctx.enabled('additional_images'):
                    accepted = screen_shots(ctx, photos, cache)
                    if not accepted:
                        ctx.log('대표·추가이미지 미수집: ' + sku + ' / 갤러리 원본 ' + str(len(photos)) + '장, 규격 통과 0장', 'WARNING')
                    main, extras = auto_slots(ctx, accepted, cache, '색상별 상품(SKU ' + sku + ')의 공식 #prod_image_list') if accepted else ('', [])
                    apply_images(ctx, record, main, extras)
                if ctx.enabled('detail_page'):
                    record['detail_page'] = build_detail(ctx, detail_images(ctx, body or photos, cache))
                ctx.emit_result(record)
                emitted.add(color['label'])
            except CrawlError as exc:
                failures.append(link + ': ' + str(exc))
                ctx.fail_item(link + ': ' + str(exc))
        finish_failures(ctx, failures, emitted, raw_input)
    except Exception as exc:
        if not failures:
            ctx.fail_item(str(exc))
        raise
