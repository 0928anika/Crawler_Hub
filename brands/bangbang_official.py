PORTAL_API_VERSION = 1
"""뱅뱅 공식몰. 썸네일과 본문에서 분리한 개별 컷을 품번별로 검수하고 매핑한다."""
REVISION = 'bangbang-gallery-2'
CONFIG = {'site': 'https://bangbangmall.com',
 'hosts': ('bangbangmall.com', 'www.bangbangmall.com'),
 'brand': '뱅뱅',
 'aliases': ['뱅뱅', 'BANGBANG', 'BANG BANG'],
 'detail_skip': r'cs_info|/(?:intro(?:_\w+)?|size_info)\.\w+$',
 'input': '([A-Z0-9][A-Z0-9-]{2,24}?)(?:_([A-Z0-9]{1,4}))?',
 'format': '색상코드를 제외한 기본 품번(영문 대문자·숫자). 자체상품코드에 색상코드가 있는 상품만 품번_색상코드 지정 가능'}

# ───────────────────────── 공통 도우미 (브랜드 파일마다 동일하게 포함) ─────────────────────────
import hashlib
import html
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit, parse_qs, unquote
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image, UnidentifiedImageError
from crawler_rules import check_public_image
from local_images import crop_url, wing_image_url_allowed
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


def short_source(url):
    """Keep functional query parameters. Drop only fragments and tracking keys."""
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
        return ''
    query = '&'.join(field for field in parts.query.split('&')
                     if not re.match(r'(?:utm_\w+|gclid|fbclid|icid)=', field, re.I))
    source = parts._replace(query=query, fragment='').geturl()
    return quote(source, safe=':/?&=%+~!-_')


def crop_address(source, box, fmt):
    """Use the Hub crop service. Never truncate the source path or coordinates."""
    url = crop_url(source, box, source_format=fmt)
    if not wing_image_url_allowed(url):
        # Zero origins are the default. Quality is optional, the bounds are not.
        url = re.sub(r'&c[xy]=0(?=&|$)', '', url)
        if not wing_image_url_allowed(url):
            url = url.replace('&q=95&', '&')
    return url if wing_image_url_allowed(url) else ''


def photo_regions(image):
    """Separate full-width poses, flat lays and close-ups at white gutters.

    The small color key above the product information is not a full-size shot.
    The black labels on the left mark the common product-information crop.
    """
    w, h = image.size
    mask = image.convert('L').resize((150, h), Image.Resampling.BOX).point(lambda p: 255 if p < 244 else 0)
    pixels = mask.tobytes()
    bands = []
    for y in range(h):
        if pixels.count(255, y * 150, (y + 1) * 150) < 3:
            continue
        if bands and y - bands[-1][1] <= max(2, w // 160):
            bands[-1][1] = y + 1
        else:
            bands.append([y, y + 1])

    boxes = []
    labels = []
    for index, (top, bottom) in enumerate(bands):
        height = bottom - top
        if height < w * .025:
            continue
        region = mask.crop((0, top, 150, bottom))
        left, _, right, _ = region.getbbox()
        if not boxes and .032 * w <= height <= .10 * w and 7 <= left <= 14:
            # Bangbang's text fields begin with a black rounded label.
            if region.crop((11, 0, 32, height)).histogram()[255] > 21 * height * .45:
                labels.append(index)
        if height < .40 * w or height > 1.8 * w or right - left < 20:
            continue
        if region.histogram()[255] < 150 * height * .07:
            continue
        # Give the product breathing room but stop halfway to either
        # neighbour. Never include the next shot, heading or AI caption.
        before = bands[index-1][1] if index else 0
        after = bands[index+1][0] if index + 1 < len(bands) else h
        full_bleed = left <= 2 and right >= 148
        margin = 0 if full_bleed else round(.13 * w)
        y0 = top - min(margin, (top - before) // 2)
        y1 = bottom + min(margin, (after - bottom) // 2)
        if y1 - y0 > 1.8 * w:
            y0, y1 = top, bottom
        # On the older templates close-ups can be just under 500px tall.
        # Trim only empty side margins when a wide region needs it.
        width = min(w, int(1.8 * (y1-y0)))
        x = (w-width) // 2
        if left * w / 150 < x or right * w / 150 > w - x:
            x = 0
        boxes.append(('pose' if full_bleed else 'product', (x, y0, w-x, y1)))

    if len(labels) >= 3 and boxes:
        top = bands[labels[0]][0]
        last = bands[labels[-1]][1]
        stop = boxes[0][1][1]
        if last < stop and stop - last < .55 * w:
            previous = bands[labels[0]-1][1] if labels[0] else 0
            boxes.append(('notice', (0, max(previous, top-w//24), w, stop)))
    return boxes


def collect_photos(ctx, pages, detail_urls):
    """One ordered, verified gallery, independent of color/slot count."""
    cache = {}
    plan = []
    groups = []
    for page in pages:
        doc, final = page['doc'], page['final']
        groups.extend(gallery_groups(ctx, doc, final, page['number']))
        for urls in linked_images(doc, page['text'], final).values():
            for url in urls:
                if not any(url in group for group in groups):
                    groups.append(variants(url))
    for group in groups:
        plan.append(('thumbnail', group, None))

    for source in detail_urls:
        ctx.checkpoint()
        url = short_source(source)
        if not url or not wing_image_url_allowed(url, ctx.log):
            continue
        path = unquote(urlsplit(url).path)
        if re.search(r'(?:_s|_size|size_?chart|size_?guide)\.\w+$', path, re.I):
            if ctx.enabled('detail_page'):
                plan.append(('size', [url], None))
            continue
        if SHOT_NEGATIVE.search(path):
            continue
        result = inspect(ctx, url, cache, DETAIL_MAX_BYTES)
        if result['status'] != 'accessible':
            ctx.log('상세 이미지 열기 실패 · ' + url, 'WARNING')
            continue
        if result['height'] <= 1.8 * result['width']:
            cache[(url, POLICY['max_bytes'])] = result
            plan.append(('product', [url], None))
            continue
        with Image.open(io.BytesIO(result['data'])) as sheet:
            regions = photo_regions(sheet)
        if not regions:
            ctx.log('통이미지의 개별 사진 경계 미확인 · 원본은 제외합니다. ' + url, 'WARNING')
        for role, box in regions:
            if role == 'notice' and not ctx.enabled('detail_page'):
                continue
            address = crop_address(url, box, result['format'])
            if not address:
                ctx.log('크롭 URL 단축 후에도 200자 초과 · 해당 사진 제외', 'WARNING')
                continue
            plan.append((role, [address], (box[2]-box[0], box[3]-box[1])))

    def check(entry):
        role, urls, expected = entry
        for raw in urls:
            url = short_source(raw)
            if not url or not wing_image_url_allowed(url, ctx.log):
                continue
            result = inspect(ctx, url, cache)
            if result['status'] != 'accessible':
                continue
            if expected and (result['width'], result['height']) != expected:
                ctx.log('크롭 응답 크기 불일치 · 사진 제외 ' + url, 'WARNING')
                continue
            if role not in ('size', 'notice') and shot_problem(result, url):
                continue
            return role, url, result['digest']
        return None

    ctx.stage('썸네일과 상세 크롭 사진 확인')
    gallery, info, seen = [], [], set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for entry, checked in zip(plan, pool.map(check, plan)):
            if not checked:
                ctx.log('접근 또는 규격 확인 실패로 제외 · ' + entry[1][0], 'WARNING')
                continue
            role, url, digest = checked
            if digest in seen:
                continue
            seen.add(digest)
            if role in ('size', 'notice'):
                info.append((role, url))
            else:
                gallery.append((role, url))
    ctx.log(f'갤러리 {len(gallery)}장 · 모델컷은 사진 제외하기에서 제외한 후 색상을 매핑해주세요.', 'INFO')
    return gallery, info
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


def build_detail(ctx, gallery, info, notice='', sizes=''):
    # Keep the uncut source out of previews and exports. Size/notice images
    # are separate so the Hub can retain them when it rebuilds a reviewed SKU.
    tags = []
    heading = ''
    for role, url in gallery + sorted(info, key=lambda pair: pair[0] != 'size'):
        if not wing_image_url_allowed(url, ctx.log):
            continue
        if role in ('size', 'notice') and heading != role:
            tags.append('<h3>사이즈 정보</h3>' if role == 'size' else '<h3>상품정보고시</h3>')
            heading = role
        label = {'size': '사이즈표', 'notice': '상품정보고시'}.get(role, '상품 사진')
        tags.append(f'<img src="{html.escape(url, quote=True)}" alt="{label}">')
    if not tags and not notice and not sizes:
        ctx.log('구성할 수 있는 상품 사진과 정보가 없습니다.', 'WARNING')
        return ''
    markup = '<div>' + ''.join(tags) + notice + sizes + '</div>'
    _, overflow = excel_detail(markup)
    if overflow:
        raise CrawlError('상세 HTML을 정리해도 Excel 셀 한도(32,767자) 초과')
    # The review engine reads the headings and alt labels from the raw event.
    # Leave Excel formatting to the SDK when exporting.
    return markup


def finish_failures(ctx, failures, emitted, raw):
    if failures:
        raise RuntimeError('일부 상품/색상 수집 미완료: ' + ' / '.join(failures))
    if not emitted:
        raise CrawlError('정확히 일치하는 공식 상품을 찾지 못했습니다: ' + raw)

# Cafe24 상품 정보와 공식 갤러리
SIZE_DIR = re.compile(r'/web/product/(extra/)?(big|medium|small|tiny)/')
NOT_DETAIL = re.compile(r'xans-product-image|xans-product-addimage|listImg|keyImg|xans-layout|header|footer|sns|'
                        r'xans-product-relation|recent|review|board', re.I)
DETAIL_SKIP = re.compile(r'/common/|/_d1/img/|/web/upload/icon|icon_|ico_|btn_|logo|banner|bn_|cashreceipt|escrow|'
                         r'allat|noimg|no_img|blank|/_wg/|/skin/|echosting|care_|delivery|shipping|cs_info|배송|교환|반품', re.I)
COLOR_TITLE = re.compile(r'색상|컬러|color|colour', re.I)
SIZE_TITLE = re.compile(r'사이즈|size|치수|호수', re.I)
DEFAULT_TIERS = ['.xans-product-additional .guide_contents', '.xans-product-additional',
                 'div#prdDetail, div.prdDetail, .cont_detail, #detail_cont',
                 '[class*=detailArea] .guide_contents, .detaarea .guide_contents']


def variants(url):
    """같은 파일명의 크기 폴더 후보: big → medium → 화면 주소 → small (실제 열리는 첫 주소 사용)."""
    match = SIZE_DIR.search(url)
    if not match:
        return [url]
    extra = match[1] or ''
    swap = lambda size: url[:match.start()] + '/web/product/' + extra + size + '/' + url[match.end():]
    return list(dict.fromkeys([swap('big'), swap('medium'), url, swap('small')]))


def info_rows(doc):
    rows = {}
    for tr in doc.select('.infoArea tr, .xans-product-detaildesign tr'):
        th, td = tr.find('th'), tr.find('td')
        if th and td:
            key = th.get_text(' ', strip=True)
            if key and key not in rows:
                rows[key] = re.sub(r'\s+', ' ', td.get_text(' ', strip=True))
    return rows


def js_value(text, name):
    match = re.search(r'\b(?:var\s+)?' + name + r"""\s*=\s*(['"])(.*?)\1\s*;""", text)
    return match[2].strip() if match else ''


def stock_data(text):
    match = re.search(r"var\s+option_stock_data\s*=\s*'((?:\\.|[^'\\])*)'", text)
    if not match:
        return None
    raw = match[1]
    for parser in (lambda s: json.loads(json.loads('"' + s + '"')),
                   lambda s: json.loads(s.encode().decode('unicode_escape').encode('latin1').decode('utf-8'))):
        try:
            value = parser(raw)
            if isinstance(value, dict):
                return value
        except (ValueError, UnicodeError):
            continue
    raise CrawlError('공식 옵션 재고 데이터(option_stock_data) 해석 실패')


def page_colors(doc, text, notice):
    """공식 옵션 → [(색상 원문, {'sizes':[], 'prices':[], 'image':''})]. 품절 옵션 포함, 숨김 옵션 제외."""
    data = stock_data(text)
    result = {}
    if data:
        for item in data.values():
            if str(item.get('is_display') or 'T') == 'F':
                continue
            names = item.get('option_name_original') or item.get('option_name') or []
            if isinstance(names, str):
                names = [n.strip() for n in names.split('#$%') if n.strip()] or [names]
            values = item.get('option_value_orginal') or item.get('option_value_original') or []
            if not values and item.get('option_value'):
                values = str(item['option_value']).split('-') if len(names) >= 2 else [item['option_value']]
            if not isinstance(values, list):
                values = [values]
            ci = next((i for i, n in enumerate(names) if COLOR_TITLE.search(str(n))), None)
            si = next((i for i, n in enumerate(names) if SIZE_TITLE.search(str(n))), None)
            if ci is None and si is None and len(values) >= 2:
                ci, si = 0, 1
            elif ci is None and si is None:
                si = 0
            color = str(values[ci]).strip() if ci is not None and ci < len(values) else ''
            size = str(values[si]).strip() if si is not None and si < len(values) else ''
            entry = result.setdefault(color, {'sizes': [], 'prices': [], 'image': ''})
            if size and size not in entry['sizes']:
                entry['sizes'].append(size)
            price = amount(item.get('option_price'))
            if price:
                entry['prices'].append(price)
            if item.get('item_image_file') and not entry['image']:
                entry['image'] = str(item['item_image_file'])
    else:
        colors, sizes = [], []
        for select in doc.select('select[option_title]'):
            values = [o.get_text(' ', strip=True) for o in select.select('option') if (o.get('value') or '') not in ('', '*', '**')]
            (colors if COLOR_TITLE.search(select.get('option_title') or '') else sizes).extend(values)
        for color in colors or ['']:
            result.setdefault(color, {'sizes': list(dict.fromkeys(sizes)), 'prices': [], 'image': ''})
    if '' in result and len(result) == 1 and notice.get('색상'):
        result = {notice['색상']: result['']}
    return list(result.items())


def linked_images(doc, text, final):
    """색상 옵션의 공식 연결 이미지(link_image) 또는 색상칩 연결 → {옵션 원문: [URL]}."""
    out = {}
    chips = {}
    match = re.search(r'"aOptionColorchip"\s*:\s*(\{[^{}]*\})', text)
    if match:
        try:
            chips = {k.lower(): v for k, v in json.loads(match[1]).items()}
        except ValueError:
            chips = {}
    for box in doc.select('ul[option_title], select[option_title]'):
        if not COLOR_TITLE.search(box.get('option_title') or ''):
            continue
        for item in box.select('li[option_value], option[link_image]'):
            name = (item.get('option_value') or item.get('value') or item.get_text(strip=True) or '').strip()
            url = item.get('link_image') or ''
            if not url and item.name == 'li':
                styled = item.select_one('[style*=background]')
                hexa = re.search(r'#([0-9a-fA-F]{6})', (styled.get('style') if styled else '') or '')
                url = chips.get('#' + hexa[1].lower(), '') if hexa else ''
            url = absolute(final, url)
            if name and url:
                out.setdefault(name, [])
                if url not in out[name]:
                    out[name].append(url)
    if CONFIG.get('slides'):
        for slide in doc.select('.slide-colors .slide[data-name], .slide[data-name]'):
            name = (slide.get('data-name') or '').strip()
            urls = [absolute(final, img_src(i)) for i in slide.select('img')]
            urls = [u for u in urls if u and not DETAIL_SKIP.search(u)]
            if name and urls:
                for url in urls:
                    out.setdefault(name, [])
                    if url not in out[name]:
                        out[name].append(url)
    return out


def gallery_groups(ctx, doc, final, product_no):
    """대표(og:image 원본 우선) + 추가(/extra/) 그룹. 각 그룹은 같은 사진의 크기 후보."""
    main = []
    for og in doc.select('meta[property="og:image"]'):
        url = absolute(final, og.get('content'))
        if '/web/product/' in url and not url.lower().endswith('.gif'):
            main.append(url)
    for img in doc.select('img.BigImage, .keyImg img, .imgArea .bigImage, .xans-product-image .thumbnail img'):
        if img.find_parent(class_=re.compile(r'xans-product-addimage|listImg')):
            continue
        url = absolute(final, img_src(img))
        if '/web/product/' in url and '/extra/' not in url:
            main.extend(variants(url))
    groups = [list(dict.fromkeys(main))] if main else []
    for img in doc.select('.xans-product-addimage img, .listImg img'):
        url = absolute(final, img_src(img))
        if '/web/product/extra/' in url:
            group = variants(url)
            if group not in groups:
                groups.append(group)
    if CONFIG.get('zoom') and len(groups) < 2:
        try:
            text, zoom_final = get_html(ctx, CONFIG['site'] + '/product/image_zoom2.html?product_no=' + product_no, CONFIG['hosts'])
            for img in soup(text).select('img'):
                url = absolute(zoom_final, img_src(img))
                if '/web/product/' in url:
                    group = variants(url)
                    if not any(set(group) & set(g) for g in groups):
                        groups.append(group)
        except CrawlError as exc:
            ctx.log('확대 이미지 페이지 확인 불가: ' + str(exc), 'WARNING')
    return groups


def detail_parts(ctx, doc, final, style):
    """공식 상세 영역의 이미지(제외 영역 요청 없음) + HTML 고시 + 사이즈 블록."""
    images, figures = [], []
    size_blocks = []
    if CONFIG.get('size_wrap'):
        box = doc.select_one('.size-wrap')
        if box:
            figure = box.select_one('.image-box img')
            figure_url = absolute(final, img_src(figure)) if figure else ''
            table = box.select_one('table')
            notes = [li.get_text(' ', strip=True) for li in box.select('ul li')][:6]
            table_html = copy_table(table) if table else ''
            if table is not None and not table_html:
                raise CrawlError('공식 사이즈표가 있으나 행을 읽지 못했습니다(파싱 실패).')
            if figure_url:
                figures.append(figure_url)
            size_blocks.append(([figure_url] if figure_url else [], table_html, notes))
    for tier in CONFIG.get('detail_tiers') or DEFAULT_TIERS:
        found = []
        for area in doc.select(tier):
            for img in area.select('img'):
                if img.find_parent(class_=NOT_DETAIL) or img.find_parent(class_='size-wrap') or img.find_parent(class_=re.compile(r'^slide')):
                    continue
                url = absolute(final, img_src(img))
                if not url or url in found or url in figures:
                    continue
                path = unquote(urlsplit(url).path)
                if DETAIL_SKIP.search(path) or (CONFIG.get('detail_skip') and re.search(CONFIG['detail_skip'], path, re.I)):
                    continue
                # 외부 호스팅 상세 이미지는 해당 품번이 파일 경로에 있을 때만(다른 상품 공용 이미지 제외)
                if urlsplit(url).hostname and any(urlsplit(url).hostname.endswith(h) for h in CONFIG.get('style_hosts', ())) and style.upper() not in path.upper():
                    continue
                found.append(url)
        if found:
            images = found
            break
    pairs = []
    if CONFIG.get('notice'):
        for tr in doc.select(CONFIG['notice']):
            cells = tr.find_all(['th', 'td'], recursive=False)
            if len(cells) == 2:
                key, value = cells[0].get_text(' ', strip=True), re.sub(r'\s+', ' ', cells[1].get_text(' ', strip=True))
                if key and value and key not in dict(pairs):
                    pairs.append((key, value))
        if doc.select(CONFIG['notice']) and not pairs:
            raise CrawlError('공식 상품정보고시 표가 있으나 항목을 읽지 못했습니다(파싱 실패).')
    return images, pairs, size_blocks


def find_products(ctx, base):
    """공식 검색 결과의 product_no (페이지네이션 30쪽 제한). 최근본/추천 영역 제외."""
    queue = [CONFIG['site'] + '/product/search.html?' + urlencode({'keyword': base})]
    visited, numbers = set(), []
    while queue:
        url = queue.pop(0)
        if url in visited:
            continue
        if len(visited) >= 30:
            raise CrawlError('공식 검색 30페이지 초과')
        visited.add(url)
        text, final = get_html(ctx, url, CONFIG['hosts'])
        doc = soup(text)
        for noise in doc.select('[class*="recent"], [class*="recommend"], [class*="related"], #header, #footer, header, footer'):
            noise.decompose()
        scope = doc.select_one('.xans-search-result') or doc.select_one('.prdList') or doc
        for li in scope.select('li[id^="anchorBoxId_"]'):
            match = re.match(r'anchorBoxId_(\d+)', li.get('id', ''))
            if match and match[1] not in numbers:
                numbers.append(match[1])
        if not scope.select('li[id^="anchorBoxId_"]'):
            for a in scope.select('a[href*="/product/"], a[href*="product_no="]'):
                match = re.search(r'/product/[^/]+/(\d+)/|product_no=(\d+)', a.get('href', ''))
                number = match and (match[1] or match[2])
                if number and number not in numbers:
                    numbers.append(number)
        for a in doc.select('.xans-search-paging a[href]'):
            link = absolute(final, a['href'])
            params = parse_qs(urlsplit(link).query)
            if urlsplit(link).hostname in CONFIG['hosts'] and params.get('keyword') == [base] and link not in visited:
                queue.append(link)
    if not numbers and CONFIG.get('api_search'):
        numbers = api_search(ctx, base)
    return numbers


def api_search(ctx, base):
    """사이트 검색이 JS 외부검색일 때: 공식 메인페이지가 공개하는 Cafe24 프런트 앱 키로 상품명 검색(읽기 전용)."""
    mall, version = CONFIG['api_search']
    text, _ = get_html(ctx, CONFIG['site'] + '/', CONFIG['hosts'])
    keys = list(dict.fromkeys(re.findall(r'(?:client_id|cafe24_app_key)=([A-Za-z0-9]{20,24})', text)))
    found = []
    for key in keys:
        url = ('https://' + mall + '.cafe24api.com/api/v2/products?' + urlencode({'product_name': base, 'display': 'T', 'limit': 100,
               'fields': 'product_no,product_name', 'cafe24_app_key': key, 'cafe24_api_version': version}))
        try:
            data = get_json(ctx, url, (mall + '.cafe24api.com',), headers={'Origin': CONFIG['site']})
        except CrawlError as exc:
            ctx.log('Cafe24 공개 상품 검색 실패: ' + str(exc), 'WARNING')
            continue
        for product in data.get('products') or []:
            if bounded(base, str(product.get('product_name') or '')) and str(product.get('product_no')) not in found:
                found.append(str(product.get('product_no')))
        break
    return found


def identity(doc, text, base, info):
    """공식 자체상품코드·모델·상품명 끝 코드로 정확한 품번 확인 → (style, 색상코드) 또는 None."""
    raw = js_value(text, 'product_name') or info.get('상품명') or ''
    if not raw:
        heading = doc.select_one('.infoArea h2, .infoArea h1, .infoArea h3, .headingArea h2, .headingArea h1')
        raw = heading.get_text(' ', strip=True) if heading else ''
    if not raw:
        og = doc.select_one('meta[property="og:title"]')
        raw = og.get('content', '').strip() if og else ''
    if not raw:
        raise CrawlError('공식 상품명 없음')
    for value in (info.get('자체상품코드') or js_value(text, 'custom_product_code'), info.get('모델명'), info.get('모델')):
        value = str(value or '').strip().upper()
        if not value:
            continue
        match = re.fullmatch(r'([A-Z0-9][A-Z0-9\-]*?)_([A-Z0-9]{1,4})', value)
        style, code = (match[1], match[2]) if match else (value, '')
        if style == base or value == base:
            return raw, style if style == base else value, code
    if bounded(base, raw.upper()):
        match = re.search(r'(?<![A-Z0-9])' + re.escape(base) + r'_([A-Z0-9]{1,4})(?![A-Z0-9])', raw.upper())
        return raw, base, match[1] if match else ''
    return None


def common_value(ctx, values, label):
    values = [v for v in values]
    if values and values[0] not in (None, '') and all(v == values[0] for v in values):
        return values[0]
    if values:
        ctx.log('수동 후보 공통 ' + label + ' 미확정(색상/링크별 값이 다르거나 없음): 빈칸', 'WARNING')
    return '' if label == '사이즈' else None


def crawl(ctx):
    raw = str(ctx.product_code).strip().upper()
    match = re.fullmatch(CONFIG['input'], raw)
    if not match:
        ctx.fail_item('품번 형식 오류: ' + CONFIG['format'])
        raise CrawlError('품번 형식 오류')
    base, requested = match[1], (match.group(2) if match.re.groups >= 2 else None)
    ctx.log(CONFIG['brand'] + ' 코드 버전: ' + REVISION, 'INFO')
    ctx.allow_automatic_results = True
    wants = not ctx.metadata_only
    failures, emitted = [], set()
    pages, details = [], ([], [], [])
    try:
        ctx.stage(CONFIG['brand'] + ' 공식 품번 검색: ' + base)
        for number in find_products(ctx, base):
            ctx.checkpoint()
            url = CONFIG['site'] + '/product/detail.html?product_no=' + number
            try:
                text, final = get_html(ctx, url, CONFIG['hosts'])
                doc = soup(text)
                info = info_rows(doc)
                found = identity(doc, text, base, info)
                if not found:
                    ctx.log('품번 불일치 상품 제외: ' + final, 'INFO')
                    continue
                name_raw, style, page_code = found
                if requested and page_code != requested:
                    ctx.log('지정 색상코드와 다른 상품 링크 제외: ' + final, 'INFO')
                    continue
                for tag in doc.select('link[rel="canonical"], meta[property="og:url"]'):
                    link = absolute(final, tag.get('href') or tag.get('content'))
                    if urlsplit(link).hostname in CONFIG['hosts'] and ('/' + number + '/' in link or 'product_no=' + number in link):
                        final = link
                        break
                notice = {}
                if CONFIG.get('notice'):
                    for tr in doc.select(CONFIG['notice']):
                        cells = tr.find_all(['th', 'td'], recursive=False)
                        if len(cells) == 2:
                            notice[cells[0].get_text(' ', strip=True)] = cells[1].get_text(' ', strip=True)
                options = page_colors(doc, text, notice)
                if page_code and len(options) > 1:
                    mine = [o for o in options if re.match(re.escape(page_code) + r'(\b|/|\s|\(|_|$)', o[0].upper())]
                    options = mine or options
                colors = []
                for original, data in options:
                    cname, ccode = split_color(original)
                    if not ccode and page_code and len(options) == 1:
                        ccode = page_code
                    if not cname and not ccode:
                        continue
                    colors.append(dict(color_entry(cname, ccode), original=original, **data))
                if not colors and page_code:
                    colors = [dict(color_entry('', page_code), original='', sizes=[], prices=[], image='')]
                if not colors:
                    raise CrawlError('공식 색상 후보가 없습니다: ' + final)
                tags = re.findall(r'^\s*\[([^\]]+)\]', name_raw)
                page = dict(doc=doc, text=text, final=final, number=number, style=style, colors=colors,
                            name=clean_name(name_raw, CONFIG['aliases'], [base, style + ('_' + page_code if page_code else '')]),
                            raw_name=name_raw, site_brand=tags[0].strip() if tags and CONFIG.get('title_brand') else '')
                if wants or ctx.enabled('detail_page'):
                    images, pairs, blocks = detail_parts(ctx, doc, final, style)
                    details[0].extend(u for u in images if u not in details[0])
                    if pairs and not details[1]:
                        details[1].extend(pairs)
                    for block in blocks:
                        if block not in details[2]:
                            details[2].append(block)
                pages.append(page)
            except CrawlError as exc:
                message = url + ': ' + str(exc)
                failures.append(message)
                ctx.fail_item(message)
        if not pages:
            if failures:
                raise RuntimeError('상품 링크 수집 미완료: ' + ' / '.join(failures))
            raise CrawlError('정확히 일치하는 공식 상품을 찾지 못했습니다: ' + raw)
        gallery, shared = [], ''
        if wants or ctx.enabled('detail_page'):
            ctx.stage('상세페이지 개별 상품 사진 분리')
            gallery, information = collect_photos(ctx, pages, details[0])
            if ctx.enabled('detail_page'):
                shared = build_detail(ctx, gallery, information, notice_table(details[1]), size_section(details[2]))

        def base_record(page):
            record = dict(product_code=base, product_name=page['name'], product_url=page['final'], **{'원본 상품명': page['raw_name']})
            if page['site_brand']:
                record['사이트 브랜드'] = page['site_brand']
            if ctx.enabled('category'):
                record['category'] = ' > '.join(dict.fromkeys(
                    t for t in (re.sub(r'\s+', ' ', li.get_text(' ', strip=True)) for li in page['doc'].select('.xans-product-headcategory li'))
                    if t and t.lower() not in ('현재 위치', '홈', 'home', '>') and t != page['raw_name']))
            collect_regular_price(ctx, record, page['doc'], 'cafe24')
            if ctx.enabled('detail_page'):
                record['detail_page'] = shared
            return record

        def page_price(page, color):
            if not ctx.enabled('price'):
                return None
            values = set(color['prices'])
            if len(values) == 1:
                return values.pop()
            if len(values) > 1:
                ctx.log(color['label'] + ' 사이즈별 판매가 상이: 빈칸', 'WARNING')
                return None
            node = page['doc'].select_one('#span_product_price_sale') or page['doc'].select_one('#span_product_price_text')
            value = amount(re.sub(r'[^\d]', '', node.get_text(' ', strip=True))) if node else None
            if value is None:
                meta = page['doc'].select_one('meta[property="product:sale_price:amount"]') or page['doc'].select_one('meta[property="product:price:amount"]')
                value = amount(meta.get('content')) if meta else None
            if value is None:
                ctx.log('공식 판매가 확인 불가: 빈칸', 'WARNING')
            return value

        if not wants:
            # A price-only job doesn't request photos or open color mapping.
            for page in pages:
                for color in page['colors']:
                    key = color['color_code'] or 'name:' + color['color_name']
                    if key in emitted:
                        continue
                    record = dict(base_record(page), color=color['label'],
                                  color_name=color['color_name'], color_code=color['color_code'])
                    if ctx.enabled('size'):
                        record['size'] = joined(color['sizes'])
                    if ctx.enabled('price'):
                        record['price'] = page_price(page, color)
                    ctx.emit_result(record)
                    emitted.add(key)
        else:
            if not gallery:
                raise CrawlError('뱅뱅 상품 조회 성공 · 사용 가능한 썸네일 또는 상세 크롭 사진 없음')
            # A linked thumbnail can itself be a model shot. Pre-assigning
            # it would delete the color when its only linked shot is excluded.
            palette = [color for page in pages for color in page['colors']]
            colors = palette_of(palette)
            common = base_record(pages[0])
            if ctx.enabled('regular_price'):
                merge_regular_prices(ctx, common, [base_record(p) for p in pages])
            if ctx.enabled('size'):
                common['size'] = common_value(ctx, [joined(c['sizes']) for c in palette], '사이즈')
                for entry in colors:
                    entry['size'] = joined(size for color in palette
                                           if color['color_name'] == entry['color_name']
                                           and color['color_code'] == entry['color_code']
                                           for size in color['sizes'])
            if ctx.enabled('price'):
                common['price'] = common_value(ctx, [page_price(p, c) for p in pages for c in p['colors']], '판매가')
            ctx.stage('썸네일과 상세 크롭 사진을 수동 매핑 후보로 전송')
            for _, url in gallery:
                ctx.emit_unmapped(common, colors, url, shared_detail_html=shared)
            emitted.add('manual')
        finish_failures(ctx, failures, emitted, raw)
    except Exception as exc:
        if not failures:
            ctx.fail_item(str(exc))
        raise
