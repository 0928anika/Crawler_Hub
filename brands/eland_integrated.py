"""이랜드몰 품번 검색. 사용자가 지정한 판매자의 상품과 해당 상품 옵션만 수집한다."""
PORTAL_API_VERSION = 1

import html
import json
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from crawler_rules import check_public_image, clean_product_name
from regular_price import amount, collect_regular_price
from schema import sanitized_html


SITE = 'https://www.elandmall.co.kr'
IMAGE_BASE = 'https://item.elandrs.com/'
SELLER = re.compile(r'(?:LV[0-9]{8}|CN[0-9]{6})')
PAGE_SIZE = 100
MAX_BYTES = 8_000_000


class CollectionError(RuntimeError):
    pass


def seller_ids(value):
    parts = re.split(r'[\s,;，、]+', str(value or '').strip().upper())
    if not all(SELLER.fullmatch(part) for part in parts):
        raise CollectionError('이랜드몰 판매자번호를 확인하세요. 예: LV17008491, CN003546')
    return list(dict.fromkeys(parts))


def get(ctx, path, params):
    url = SITE + path + '?' + urlencode(params)
    for attempt in range(3):
        ctx.checkpoint()
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urlopen(request, timeout=15) as response:
                if urlsplit(response.geturl()).hostname != 'www.elandmall.co.kr':
                    raise CollectionError('이랜드몰 외부로 이동한 응답입니다.')
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise CollectionError('이랜드몰 응답이 허용 크기를 초과했습니다.')
            ctx.checkpoint()
            return raw.decode('utf-8-sig')
        except (OSError, HTTPException) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
                if exc.code not in (429, 500, 502, 503, 504):
                    raise CollectionError(f'이랜드몰 HTTP {exc.code} · {path}') from exc
            if attempt == 2:
                raise CollectionError(f'이랜드몰 요청 실패 · {path} · {exc}') from exc
            time.sleep(0.4 * (attempt + 1))


def listing_key(href):
    link = urlsplit(urljoin(SITE, href))
    query = parse_qs(link.query, keep_blank_values=True)
    items, sellers = query.get('itemNo', []), query.get('lowerVendNo', [])
    if (link.hostname != 'www.elandmall.co.kr' or link.path != '/i/item'
            or len(items) != 1 or not re.fullmatch('[0-9]+', items[0])
            or len(sellers) != 1 or not sellers[0]):
        raise CollectionError('검색 상품의 상품번호 또는 판매자번호를 확인할 수 없습니다.')
    return items[0], sellers[0]


def search(ctx, code, sellers):
    found = {seller: [] for seller in sellers}
    seen = set()
    total = None
    for page_number in range(1, 101):
        ctx.stage(f'이랜드몰 {code} 검색 · {page_number}페이지')
        page = BeautifulSoup(get(ctx, '/s/srch', {
            'q': code, 'size': PAGE_SIZE, 'page': page_number, 'from': len(seen)
        }), 'html.parser')
        counter = page.select_one('[data-searchresult-total]')
        count = counter.get_text(strip=True).replace(',', '') if counter else ''
        if not count.isdecimal():
            raise CollectionError('검색 건수 확인 실패 · 이랜드몰 응답을 확인하세요.')
        if total is not None and total != int(count):
            raise CollectionError('검색 중 결과 건수가 변경됐습니다. 다시 실행하세요.')
        total = int(count)
        if not total:
            raise CollectionError(f'{code} · 이랜드몰 검색 결과 0건')
        before = len(seen)
        for anchor in page.select('#searchPageList a.ui-item__link[href]'):
            item, seller = listing_key(anchor['href'])
            if (item, seller) in seen:
                continue
            seen.add((item, seller))
            if seller in found:
                found[seller].append(item)
        if len(seen) >= total:
            break
        if before == len(seen):
            raise CollectionError('검색 목록이 비었거나 반복됩니다. 일부 결과를 확인할 수 없습니다.')
    else:
        raise CollectionError('검색 100페이지 초과 · 품번을 확인하세요.')
    matches = [(item, seller) for seller, items in found.items() for item in items]
    if not matches:
        raise CollectionError(f'{code} · 검색 {total}건 중 지정 판매자 상품 없음 ({", ".join(sellers)})')
    ctx.log(f'{code} · 검색 {total}건 중 지정 판매자 {len(matches)}건 · 나머지 상세 조회 제외')
    return matches


def matches_model(code, main):
    model = str(main.get('modelNo') or '').strip().upper()
    token = re.escape(code)
    title = str(main.get('itemName') or '').upper()
    if not model:
        return bool(re.search(r'(?<![A-Z0-9])' + token + r'(?![A-Z0-9])', title))
    if re.fullmatch(token + r'(?:[_-][A-Z0-9]{1,3})?', model):
        return True
    # 일부 입점사는 모델번호에 색상코드를 붙이고 제목에만 구분자를 표시한다.
    suffix = re.fullmatch(token + r'([0-9]{2})', model)
    return bool(suffix and re.search(r'(?<![A-Z0-9])' + token + r'[_-]' + suffix[1] + r'(?![A-Z0-9])', title))


def product(ctx, item, seller, code):
    ctx.stage(f'{seller} · 상품 {item} 확인')
    raw = get(ctx, '/i/item', {'itemNo': item, 'lowerVendNo': seller})
    match = re.search(r'\bconst\s+itemDetailJson\s*=\s*', raw)
    if not match:
        raise CollectionError('상품 상세 데이터 누락 · 삭제 또는 접근 제한 여부를 확인하세요.')
    try:
        data = json.JSONDecoder().raw_decode(raw, match.end())[0]['itemDetail']
        main = data['itemMain']
        if not isinstance(main, dict):
            raise TypeError
    except (KeyError, TypeError, ValueError) as exc:
        raise CollectionError('상품 상세 응답 형식이 변경됐습니다.') from exc
    if str(main.get('itemNo')) != item or main.get('lowerVendNo') != seller:
        raise CollectionError('상세 응답의 상품번호 또는 판매자번호 불일치')
    if not matches_model(code, main):
        ctx.log(f'{seller} · {item} 품번 불일치 제외 · {main.get("modelNo") or "품번 미확인"}', 'WARNING')
        return None
    if not main.get('itemName') or not main.get('itemTcode'):
        raise CollectionError('상품명 또는 옵션 조회용 상품 유형이 없습니다.')
    return data


def options(ctx, main, parent=None):
    params = {key: main[key] for key in ('itemNo', 'lowerVendNo', 'itemTcode')}
    if parent is not None:
        params['itemOptionNoList'] = parent
    try:
        data = json.loads(get(ctx, '/v1/item/option/api', params))
        if str(data['resultCode']) != '200':
            raise CollectionError('이랜드몰 옵션 조회 실패 · ' + str(data.get('resultMessage', '')))
        rows = data['data']['itemOption']
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise TypeError
    except (TypeError, ValueError, KeyError) as exc:
        raise CollectionError('이랜드몰 옵션 응답 형식이 변경됐습니다.') from exc
    own = [row for row in rows if row.get('lowerVendNo') == main['lowerVendNo']
           and str(row.get('itemNo')) == str(main['itemNo'])]
    if len(own) != len(rows):
        ctx.log(f'다른 판매자 또는 다른 상품의 옵션 {len(rows) - len(own)}개 제외', 'WARNING')
    if rows and not own:
        raise CollectionError('조회한 상품·판매자에 해당하는 옵션이 없습니다.')
    return own


def color(label):
    match = re.fullmatch(r'\(([A-Za-z0-9]{1,4})\)\s*(.+)', label) or re.fullmatch(
        r'([0-9]{2}|[A-Z][0-9]|[0-9][A-Z]|[A-Z]{2})\s+(.+)', label)
    if match:
        return dict(color_name=match[2].strip(), color_code=match[1])
    suffix = re.fullmatch(r'(.+?)\s*\(([A-Za-z0-9]{1,3})\)', label)
    if suffix:
        return dict(color_name=suffix[1], color_code=suffix[2])
    return dict(color_name=label, color_code='')


def single_color(data):
    notices = (data.get('itemDesc') or {}).get('itemProvideMntList') or []
    labels = {str(field.get('itemProvideMntArtiCon') or '').strip() for field in notices
              if field.get('itemProvideMntArtiName') in ('색상', '색상명', '컬러')}
    label = next(iter(labels)) if len(labels) == 1 else ''
    if not label or re.search(r'[,;|\n]|\s/|/\s|참조|참고|상세|별도|이미지|확인|해당없음', label):
        raise CollectionError('실제 색상 옵션 또는 고시의 단일 색상을 확인할 수 없습니다.')
    return label


def collect_options(ctx, data, record):
    main = data['itemMain']
    rows = options(ctx, main)
    rows = [row for row in rows if not re.fullmatch(
        r'AA\s*대표(?:칼라|컬러|색상)', str(row.get('itemOptionName') or '').strip(), re.I)]
    size_only = not rows or all(str(row.get('itemOptionTcode')) == '20' for row in rows)
    if size_only:
        rows_by_label = [(single_color(data), rows)]
    else:
        rows_by_label = []
        for row in rows:
            label = str(row.get('itemOptionName') or '').strip()
            if not label or str(row.get('itemOptionTcode')) not in ('10', '99'):
                raise CollectionError('첫 옵션의 색상을 확인할 수 없습니다.')
            children = []
            if ctx.enabled('size') or ctx.enabled('price'):
                if not row.get('itemOptionNo'):
                    raise CollectionError('색상 하위 옵션 조회 번호 누락')
                children = options(ctx, main, row['itemOptionNo'])
            rows_by_label.append((label, children))
    palette, originals, sizes = [], [], []
    prices = [amount(main.get('sellprice'))] if ctx.enabled('price') else []
    if ctx.enabled('price') and not size_only:
        prices.extend(amount(row['sellPrice']) for row in rows if row.get('sellPrice') is not None)
    for label, children in rows_by_label:
        entry = color(label)
        originals.append(label)
        group_sizes = []
        for row in children:
            size = str(row.get('itemOptionName') or '').strip()
            if not size or str(row.get('itemOptionTcode')) not in ('20', '99'):
                raise CollectionError('사이즈 옵션 형식을 확인할 수 없습니다.')
            originals.append(label + ' / ' + size)
            if ctx.enabled('size'):
                group_sizes.append(size)
                sizes.append(size)
            if ctx.enabled('price') and row.get('sellPrice') is not None:
                prices.append(amount(row['sellPrice']))
        if ctx.enabled('size'):
            entry['size'] = ','.join(dict.fromkeys(group_sizes))
        palette.append(entry)
    record['원본 옵션'] = '\n'.join(dict.fromkeys(originals))
    if ctx.enabled('size'):
        record['size'] = ','.join(dict.fromkeys(sizes))
    if ctx.enabled('price'):
        record['price'] = prices[0] if len(set(prices)) == 1 else None
        if record['price'] is None:
            ctx.log('판매가가 없거나 옵션별 가격이 달라 빈칸으로 표시합니다.', 'WARNING')
    return palette


def gallery(ctx, main, cache):
    images = []
    for image in main.get('itemImage') or []:
        path = image.get('imagePath')
        if not path or str(image.get('imageDcode')) not in ('010', '030'):
            continue
        url = quote(urljoin(IMAGE_BASE, path), safe=":/?&=%+@,;()")
        if urlsplit(url).hostname != 'item.elandrs.com' or url in images:
            continue
        if re.search(r'banner|logo|size.?chart|collage|배송|실측|사이즈표|고시', path, re.I):
            continue
        if url not in cache:
            check = check_public_image(url, checkpoint=ctx.checkpoint)
            width, height = check.get('width', 0), check.get('height', 0)
            cache[url] = (check['status'] == 'accessible' and check['format'] in ('JPEG', 'PNG', 'WEBP')
                          and min(width, height) >= 500 and max(width, height) <= min(width, height) * 1.8)
        if cache[url]:
            images.append(url)
        else:
            ctx.log('갤러리 이미지 접근 또는 규격 확인 실패 · ' + url, 'WARNING')
    if not images:
        raise CollectionError('지정 판매자의 사용 가능한 상품 이미지가 없습니다.')
    return images


def detail_html(data):
    desc = data.get('itemDesc') or {}
    doc = BeautifulSoup(html.unescape(desc.get('itemDescdocumentCon') or ''), 'html.parser')
    for image in doc.select('img'):
        src = image.get('ec-data-src') or image.get('data-original') or image.get('data-src') or image.get('src')
        label = str(src or '') + ' ' + str(image.get('alt') or '')
        if (not src or src.startswith('data:') or
                (re.search(r'banner|shipping|delivery|refund|coupon|배송|교환|반품|쿠폰|/CO/(notice|top\d*|brand|bottom)\.', label, re.I)
                 and not re.search(r'size|gosi|사이즈|고시', label, re.I))):
            image.decompose()
            continue
        image['src'] = urljoin(SITE, src)
    return sanitized_html(str(doc))


def collect(ctx, code, item, seller, data, cache):
    main = data['itemMain']
    title = str(main['itemName']).strip()
    clean_title = re.sub(r'[_\s-]+(?:NC)?[가-힣A-Za-z0-9]{1,12}점\s*$', '', title)
    name = clean_product_name(clean_title.replace('_', ' '), [str(main.get('brandName') or '')],
                              [code, str(main.get('modelNo') or '').replace('_', ' ')])
    url = SITE + '/i/item?' + urlencode({'itemNo': item, 'lowerVendNo': seller})
    record = {'product_code': code, 'product_name': name or title, 'product_url': url,
              '판매자번호': seller, '상품번호': item, '원본 상품명': title}
    ctx.stage(f'{seller} · {item} 옵션 확인')
    palette = collect_options(ctx, data, record)
    collect_regular_price(ctx, record, main, 'eland')
    if ctx.enabled('category'):
        record['category'] = main.get('depth4StandardCategoryName')
    if ctx.enabled('detail_page'):
        record['detail_page'] = detail_html(data)
        if not record['detail_page']:
            ctx.log(f'{seller} · {item} 상세 본문 미확보', 'WARNING')
    if ctx.metadata_only:
        ctx.emit_metadata(record, palette)
        return
    ctx.stage(f'{seller} · {item} 상품 사진 확인')
    only = palette[0] if len(palette) == 1 else None
    for url in gallery(ctx, main, cache):
        ctx.emit_unmapped(record, palette, url, shared_detail_html=record.get('detail_page', ''),
                          mapped_color=only, mapping_evidence='해당 판매 상품의 단일 색상' if only else '')


def collect_listings(ctx):
    sellers = seller_ids(ctx.item.get('판매자번호'))
    code = ctx.product_code.strip().upper()
    if not re.fullmatch(r'[A-Z0-9가-힣][A-Z0-9가-힣._/+()-]*', code):
        raise CollectionError('이랜드몰 검색용 품번을 확인하세요.')
    collected = 0
    cache = {}
    errors = []
    for item, seller in search(ctx, code, sellers):
        ctx.checkpoint()
        try:
            data = product(ctx, item, seller, code)
            if data is not None:
                collect(ctx, code, item, seller, data, cache)
                collected += 1
        except CollectionError as exc:
            errors.append(f'{seller} · {item} · {exc}')
    if errors:
        raise CollectionError(f'{code} · 지정 판매자 상품 {len(errors)}건 확인 실패 · ' + ' / '.join(errors))
    if not collected:
        raise CollectionError(f'{code} · 지정 판매자의 일치하는 품번이 없습니다.')
    ctx.log(f'{code} · 지정 판매자 상품 {collected}건 수집', 'SUCCESS')


def crawl(ctx):
    try:
        collect_listings(ctx)
    except CollectionError as exc:
        ctx.fail_item(str(exc))
        raise
