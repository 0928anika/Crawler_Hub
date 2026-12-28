"""레노마셔츠 네이버 브랜드스토어. 사용자가 열어 둔 공식 탭 안에서만 조회한다."""
import html
import json
import re
import sys
import time
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from bs4 import BeautifulSoup

import fahrenheit_naver_official as chrome
import naver_smartstore_integrated as naver
from naver_brand_search import search_list, search_results
from renomashirts_official import split_code

if TYPE_CHECKING:
    from playwright.sync_api import Page

PORTAL_API_VERSION = 1
SITE = 'https://brand.naver.com/renomashirts'
STORE = 'renomashirts'
SETUP = 'Chrome에서 chrome://inspect/#remote-debugging 연결을 허용하고 ' + SITE + ' 탭을 열어두세요.'
NUMBER = r'[1-9][0-9]{5,19}'
SKU = r'(?=[A-Z0-9_-]*[0-9])(?=[A-Z0-9_-]*[A-Z])[A-Z0-9][A-Z0-9_-]{2,37}[A-Z0-9]'
STYLE = re.compile(r'(?<![A-Z0-9])[A-Z][A-Z0-9]{2,11}\d[-_ ]?\d{3}(?:[-_]?[A-Z]{2,3})?(?![A-Z0-9])', re.I)
FIELDS = ('id', 'name', 'category', 'naverShoppingSearchInfo', 'options', 'optionCombinations',
          'optionStandards', 'optionUsable', 'productImages', 'representativeImageUrl',
          'optionalImageUrls', 'salePrice', 'discountedSalePrice', 'productInfoProvidedNoticeView')


def product_number(link):
    parsed = urlsplit(link)
    if parsed.scheme != 'https' or parsed.netloc.lower() != 'brand.naver.com':
        return None
    match = re.fullmatch('/' + STORE + '/products/(' + NUMBER + ')/?', parsed.path)
    return match[1] if match else None


def identifier(value):
    value = str(value or '').strip()
    number = product_number(value)
    if number:
        return number
    code = value.upper()
    if re.fullmatch(NUMBER, code) or re.fullmatch(SKU, code):
        return code
    raise ValueError('품번, 네이버 상품번호 또는 레노마셔츠 공식 스토어의 상품 링크를 입력하세요.')


def model_name(product):
    return str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip().upper()


def title_style(product):
    codes = set(STYLE.findall(str(product.get('name') or '').upper()))
    return next(iter(codes)) if len(codes) == 1 else ''


def matches(product, code):
    """An explicit model wins over loosely related codes in the product title."""
    model = model_name(product)
    style = split_code(code)
    if style:
        actual = split_code(model or title_style(product))
        return bool(actual and actual[0] == style[0] and
                    (not style[1] or not actual[1] or style[1] == actual[1]))
    if model:
        return model == code
    return bool(re.search(r'(?<![A-Z0-9_-])' + re.escape(code) + r'(?![A-Z0-9_-])',
                          str(product.get('name') or ''), re.I))


def is_store(url):
    parsed = urlsplit(url)
    return (parsed.scheme == 'https' and parsed.netloc.lower() == 'brand.naver.com'
            and parsed.path.split('/')[1:2] == [STORE])


def navigate(ctx, page: 'Page', url):
    ctx.checkpoint()
    wait = getattr(page, '_renoma_next', 0)
    if isinstance(wait, float) and wait > time.monotonic():
        chrome.pause(ctx, page, wait - time.monotonic())
    if not is_store(page.url) or not is_store(url):
        raise ValueError('레노마셔츠 탭이 변경되었습니다. 다른 탭은 사용하지 않습니다.')
    response = page.goto(url, wait_until='domcontentloaded', timeout=30000)
    page._renoma_next = time.monotonic() + 2.5
    ctx.checkpoint()
    if response and response.status == 429:
        raise chrome.RateLimited('스토어 페이지', response.headers.get('retry-after'))
    if response and response.status >= 400:
        raise ValueError('네이버 페이지 HTTP ' + str(response.status) + ' / ' + url)
    if not is_store(page.url) or urlsplit(page.url).path.rstrip('/') != urlsplit(url).path:
        raise ValueError('네이버 공식 스토어 주소 불일치 또는 접근 인증 필요')
    state = page.evaluate("""() => {
        const s = window.__PRELOADED_STATE__ || {};
        const {brandUrl, url, channelUid} = s.channel || {};
        return {channel: {brandUrl, url, channelUid}, keywordSearch: s.keywordSearch,
                keyword: s.keywordSearchCondition?.keyword,
                queries: window.__QUERY_STATE__?.queries?.filter(q =>
                    q.queryKey?.[0] === 'keywordSearch' && q.queryKey?.[1] === 'list')};
    }""")
    channel = state['channel']
    if (channel.get('brandUrl') or channel.get('url')) != STORE or not channel.get('channelUid'):
        raise ValueError('레노마셔츠 공식 스토어 채널 확인 실패. 크롬 탭의 접속 상태를 확인하세요.')
    return state


def rendered_search(ctx, page, query):
    """Only use a card's own label. Empty or unrelated links are not search results."""
    for _ in range(32):
        ctx.checkpoint()
        text = page.locator('body').inner_text()
        if re.search('비정상적인 접근|접속이 제한|접근이 제한|서비스 접속이 불가', text):
            raise ValueError('네이버 검색 접근 제한. 크롬 탭의 접속 상태를 확인하세요.')
        if re.search(r"""['‘“"]\s*""" + re.escape(query) + r"""\s*['’”"]\s*에\s*대한\s*검색\s*결과가\s*없""", text, re.I):
            return [], False
        entries = page.locator('a[href]').evaluate_all("""nodes => nodes.map(a => ({
            href: a.href, name: [a.textContent, a.title, a.getAttribute('aria-label'),
                a.querySelector('img')?.alt].filter(Boolean).join(' ')
        }))""")
        rows = [dict(id=product_number(e['href']), name=e['name']) for e in entries
                if product_number(e['href']) and matches(e, query)]
        if rows:
            return rows, True
        page.wait_for_timeout(250)
    raise ValueError('검색 목록에서 정확한 품번을 확인할 수 없습니다. 상품번호 또는 상품 링크로 조회하세요.')


def search(ctx, page, query, requested):
    seen, found, owner, total = set(), {}, None, None
    for index in range(1, 11):
        url = SITE + '/search?' + urlencode(dict(q=query, page=index, ignoreExp=1))
        state = navigate(ctx, page, url)
        uid = state['channel']['channelUid']
        if owner and owner != uid:
            raise ValueError('검색 중 공식 스토어 채널이 변경되었습니다.')
        owner = uid
        if (parse_qs(urlsplit(page.url).query).get('q') != [query]
                or (state.get('keyword') or query).strip().upper() != query):
            raise ValueError('네이버가 요청 품번을 다른 검색어로 변경했습니다. 상품번호로 조회하세요.')
        # Hydrated data may share a script with other state assignments.
        if state.get('queries'):
            result = search_list(state['queries'], state, query, url)
        else:
            result = search_results(page.content(), state, query, url)
        rows = result.get('simpleProducts')
        if rows is None and not result:
            rows, has_cards = rendered_search(ctx, page, query)
            following = page.locator('a[href]').evaluate_all('ns => ns.map(a => a.href)') if has_cards else []
            more = any(is_store(link) and urlsplit(link).path.rstrip('/') == '/'+STORE+'/search'
                       and parse_qs(urlsplit(link).query).get('q') == [query]
                       and parse_qs(urlsplit(link).query).get('page') == [str(index+1)] for link in following)
        else:
            count = result.get('totalCount')
            if (not isinstance(rows, list) or type(count) is not int or count < len(rows)
                    or (result.get('keyword') or '').strip().upper() != query
                    or str(result.get('page') or index) != str(index) or (total is not None and total != count)):
                raise ValueError('네이버 검색어·결과 수·페이지 일치 확인 실패')
            total = count
        before = len(seen)
        for row in rows:
            number = str(row.get('id') or '')
            if not re.fullmatch(NUMBER, number) or (row.get('channel') or {}).get('channelUid', uid) != uid:
                raise ValueError('검색 상품번호 또는 공식 판매자 채널 불일치')
            seen.add(number)
            if matches(row, requested):
                found[number] = uid
        if total is not None:
            more = len(seen) < total
        if not more:
            return found
        if len(seen) <= before:
            raise ValueError('공식 검색 결과의 다음 페이지를 확인하지 못했습니다.')
    raise ValueError('검색 페이지가 너무 많습니다. 상품번호나 상품 링크를 입력하세요.')


def resolve(ctx, page, code):
    if code.isdigit():
        return {code: None}
    style = split_code(code)
    queries = [style[0], style[0].replace('-', ''), code] if style else [code]
    for query in dict.fromkeys(queries):
        ctx.stage('레노마셔츠 공식 스토어 품번 검색 · ' + query)
        found = search(ctx, page, query, code)
        if found:
            return found
    raise ValueError('공식 스토어 검색 결과에 일치하는 품번이 없습니다. ' + code)


def content_html(data):
    for key in ('renderContent', 'detailContent', 'productDetailContent', 'content'):
        value = data.get(key)
        if isinstance(value, str) and re.search(r'<(?:div|p|img|table|section|html)\b', value, re.I):
            return value
    return ''


def read_product(ctx, page, number, owner):
    url = SITE + '/products/' + number
    captured = {}
    detail = ctx.enabled('detail_page')

    def receive(request):
        parsed = urlsplit(request.url)
        if parsed.scheme != 'https' or parsed.netloc != 'brand.naver.com':
            return
        path = re.fullmatch(r'/n/v2/channels/([^/]+)/products/' + number + r'(/contents(?:/.*)?)?', parsed.path)
        if not path or (path[2] and not detail):
            return
        key = 'contents' if path[2] else 'product'
        try:
            response = request.response()
            if response.status == 429:
                raise chrome.RateLimited('상품 ' + number, response.headers.get('retry-after'))
            if response.status != 200:
                raise ValueError('상품 응답 HTTP ' + str(response.status))
            data = response.body()
            if len(data) > 8000000:
                raise ValueError('네이버 상품 응답 크기 초과')
            captured[key] = (path[1], json.loads(data))
        except Exception as exc:
            captured['error'] = exc

    ctx.stage('레노마셔츠 상품 확인 · ' + number)
    page.on('requestfinished', receive)
    try:
        state = navigate(ctx, page, url)
        uid = state['channel']['channelUid']
        if owner and owner != uid:
            raise ValueError('검색과 상세 페이지의 공식 채널 불일치')
        initial = page.evaluate("""id => {
            const s = window.__PRELOADED_STATE__ || {};
            for (const data of [s.product, s.simpleProductForDetailPage]) {
                const p = data?.[id] || data;
                if (String(p?.id) === id && p.name) return p;
            }
            return {};
        }""", number)
        source = ''
        for attempt in range(48):
            ctx.checkpoint()
            if product_number(page.url) != number:
                raise ValueError('조회 중 레노마셔츠 상품 탭이 변경되었습니다.')
            if 'error' in captured:
                raise captured['error']
            if any(channel != uid for channel, _ in captured.values()):
                raise ValueError('상품 또는 상세 본문 응답의 공식 채널 불일치')
            product = captured.get('product', (None, initial))[1]
            if product and (product.get('optionCombinations') or product.get('optionStandards')
                            or product.get('optionUsable') is False or 'product' in captured):
                channel = product.get('channel') or {}
                if (str(product.get('id')) != number or channel.get('channelUid') != uid
                        or channel.get('brandUrl', STORE) != STORE or not str(product.get('name') or '').strip()):
                    raise ValueError('상품번호·상품명·공식 판매자 채널 확인 실패')
                if not detail:
                    break
                source = content_html(captured.get('contents', (None, {}))[1]) or content_html(product)
                if source:
                    break
                if attempt % 6 == 0:
                    expand = page.get_by_role('button', name=re.compile('^상세(?:정보|설명).*펼쳐보기$'))
                    if expand.count() and expand.first.is_visible():
                        expand.first.click(timeout=2000)
                    page.mouse.wheel(0, 800)
            page.wait_for_timeout(250)
        else:
            raise ValueError('상품 옵션 또는 상세 본문을 불러오지 못했습니다. ' + number)
        selected = {key: product[key] for key in FIELDS if key in product}
        selected['benefitsView'] = {'discountedSalePrice': (product.get('benefitsView') or {}).get('discountedSalePrice')}
        selected['productBasicInfo'] = naver.parse_basic_information(page.content())
        return dict(product=selected, source=source, number=number, url=url)
    finally:
        page.remove_listener('requestfinished', receive)


def collect_browser_items(ctx, browser, code):
    page = next((tab for tab in browser.pages if is_store(tab.url)), None)
    if page is None:
        raise ValueError('레노마셔츠 탭 필요 · ' + SETUP)
    with chrome.background_store_tab(ctx, browser, page):
        chrome.respect_cooldown(ctx, page)
        try:
            items = []
            for number, uid in resolve(ctx, page, code).items():
                item = read_product(ctx, page, number, uid)
                if not code.isdigit() and not matches(item['product'], code):
                    raise ValueError('검색 품번과 상세 모델명 불일치 · ' + number)
                items.append(item)
            return items
        except chrome.RateLimited as exc:
            # Honor Retry-After across subsequent workers without repeating a blocked request.
            chrome.handle_limit(ctx, page, exc, attempt=2)


def broker_collect(ctx, code):
    info = chrome.ensure_broker(ctx, script=__file__, setup=SETUP)
    return chrome.broker_request(info, 'collect', ctx, code)


def color_parts(label):
    label = label.strip()
    suffix = re.fullmatch(r'(.+?)\s*[\[(]([A-Z0-9]{2,3})[\])]', label)
    prefix = re.fullmatch(r'([A-Z0-9]{2,3})\s*\(([^()]+)\)', label)
    spaced = re.fullmatch(r'([A-Z0-9]{2})[ _-]+(.+)', label)
    if suffix:
        return suffix[1].strip(), suffix[2]
    if prefix or spaced:
        match = prefix or spaced
        return match[2].strip(), match[1]
    return label, ''


def options(product, source, shade):
    """Preserve stock-zero sizes. A color suffix cannot label a shared gallery."""
    groups = product.get('options') or []
    standards = product.get('optionStandards') or []
    if not product.get('optionCombinations') and product.get('optionUsable') and not standards:
        raise ValueError('공식 구매 옵션을 불러오지 못했습니다.')
    kinds = {naver.option_kind(g.get('groupName')) for g in groups}
    kinds.update(naver.option_kind(g.get('optionGroupName')) for g in standards)
    fixed = naver.fixed_option_color(product)
    data = product
    if 'color' not in kinds and re.search(r'[,;/，\n]', fixed):
        raise ValueError('고시에 여러 색상이 있지만 개별 구매 색상을 확인할 수 없습니다.')
    if not fixed and shade and kinds <= {'size'}:
        # Supply the verified suffix only to the option reader. Keep the original notice intact.
        data = dict(product, productInfoProvidedNoticeView={'basic': {'색상': shade}})
    palette, deltas = naver.option_palette(data, source)
    if len(palette) > 1 and not product.get('optionCombinations'):
        sizes = {o.get('optionName') for o in standards if naver.option_kind(o.get('optionGroupName')) == 'size'}
        if len(sizes) > 1:
            raise ValueError('색상별 구매 사이즈 조합을 확인할 수 없습니다.')
    for row in palette:
        if not row['color_code']:
            row['color_name'], row['color_code'] = color_parts(row['color_name'])
        if len(palette) == 1 and shade:
            if row['color_code'] and row['color_code'] != shade:
                raise ValueError('모델 색상코드와 구매 옵션의 색상코드가 다릅니다.')
            row['color_code'] = shade
            if row['color_name'] == shade:
                row['color_name'] = ''
        if not (row['color_name'] or row['color_code']):
            raise ValueError('공식 옵션, 고시 또는 모델명의 색상 정보를 확인할 수 없습니다.')
    return palette, deltas


def gallery(ctx, product, cache):
    images = product.get('productImages') or []
    if not images:
        urls = [product.get('representativeImageUrl')] + list(product.get('optionalImageUrls') or [])
        images = [dict(url=url, imageType='OPTIONAL' if i else 'REPRESENTATIVE') for i, url in enumerate(urls) if url]
    candidates = []
    for image in sorted(images, key=lambda row: row.get('imageType') != 'REPRESENTATIVE'):
        url = str(image.get('url') or '')
        if len(url) > 200 or ',' in url:
            ctx.log('사진 URL 길이 또는 구분자 확인 필요 · 후보에서 제외', 'WARNING')
            continue
        candidates.append(image)
    return naver.gallery(ctx, {'productImages': candidates}, cache)


def detail_markup(ctx, product, source, cache):
    doc = BeautifulSoup(source, 'html.parser')
    area = doc.select_one('.se-main-container') or doc
    parts = []
    seen = set()
    excluded = re.compile('banner|event|coupon|shipping|delivery|배송|교환|반품|택배|환불|고객센터|쿠폰|리뷰', re.I)
    for node in area.select('img, p, table, h2, h3, h4'):
        if node.name in ('h2', 'h3', 'h4'):
            title = node.get_text(' ', strip=True)
            if title and not excluded.search(title):
                parts.append('<h3>' + html.escape(title) + '</h3>')
        elif node.name == 'img':
            component = node.find_parent(class_='se-image') or node
            for url in naver.body_image_urls(str(component)):
                if url in seen or excluded.search(unquote(urlsplit(url).path) + ' ' + str(node.get('alt') or '')):
                    continue
                seen.add(url)
                if not naver.public_image(ctx, url, cache, detail=True):
                    raise ValueError('상품 상세 이미지 접근 실패 · ' + url)
                alt = html.escape(str(node.get('alt') or ''), quote=True)
                parts.append('<p><img src="' + html.escape(url, quote=True) + '" alt="' + alt + '"></p>')
        elif node.name == 'table' and not node.find_parent('table'):
            rows = []
            for tr in node.select('tr'):
                cells = ['<'+cell.name+'>'+html.escape(cell.get_text(' ', strip=True))+'</'+cell.name+'>'
                         for cell in tr.find_all(['th','td'], recursive=False)]
                if cells and not excluded.search(''.join(cells)):
                    rows.append('<tr>' + ''.join(cells) + '</tr>')
            if rows:
                if node.caption:
                    parts.append('<h3>' + html.escape(node.caption.get_text(' ', strip=True)) + '</h3>')
                parts.append('<table>' + ''.join(rows) + '</table>')
        elif node.name == 'p' and not node.find_parent('table'):
            text = node.get_text(' ', strip=True).replace('\u200b', '').strip()
            if text and not excluded.search(text):
                parts.append('<p>' + html.escape(text) + '</p>')
    if not parts:
        raise ValueError('상품 상세 본문에 사용할 이미지나 설명이 없습니다.')
    return '<div>' + ''.join(parts) + naver.notice_table(ctx, product) + '</div>'


def prepare(ctx, code, item):
    product, source = item['product'], item['source']
    model = model_name(product)
    official = model or title_style(product)
    style = split_code(official)
    title = split_code(title_style(product))
    if style and not style[1] and title and title[0] == style[0]:
        style = title
    requested = split_code(code)
    if code.isdigit():
        if code != item['number']:
            raise ValueError('요청한 네이버 상품번호 불일치')
    elif not matches(product, code):
        raise ValueError('요청 품번과 공식 모델명 불일치')
    if str(product.get('id')) != item['number'] or product_number(item['url']) != item['number']:
        raise ValueError('상세 링크와 네이버 상품번호 불일치')
    palette, deltas = options(product, source, style[1] if style else None)
    shared = len(palette) > 1
    if requested and requested[1]:
        palette = [c for c in palette if c['color_code'] == requested[1]]
        if not palette:
            raise ValueError('요청 색상코드를 공식 구매 옵션에서 확인할 수 없습니다.')
    sku = style[0] if style else official or code
    record = dict(product_code=sku, product_name=product['name'].strip(), product_url=item['url'],
                  **{'공식 모델명': model, '네이버 상품번호': item['number']})
    if ctx.enabled('category'):
        record['category'] = (product.get('category') or {}).get('wholeCategoryName') or ''
    if ctx.enabled('price'):
        if deltas and len(set(deltas)) > 1:
            ctx.log('옵션별 추가금이 달라 공통 판매가를 비워 둡니다.', 'WARNING')
            record['price'] = None
        else:
            record['price'] = naver.selected_price(ctx, product, deltas)
    if ctx.enabled('regular_price'):
        record['regular_price'] = naver.selected_regular_price(product)
    cache = {}
    wants = (ctx.enabled('main_image') or ctx.enabled('additional_images')) and not ctx.metadata_only
    photos = gallery(ctx, product, cache) if wants else []
    if ctx.enabled('detail_page'):
        record['detail_page'] = detail_markup(ctx, product, source, cache)
    return record, palette, photos, shared


def emit(ctx, record, palette, photos, shared):
    if shared and photos:
        choices = [dict(color_name=c['color_name'], color_code=c['color_code'],
                        **({'size': c['size']} if ctx.enabled('size') else {})) for c in palette]
        if ctx.enabled('size'):
            sizes = {c['size'] for c in palette}
            record['size'] = next(iter(sizes)) if len(sizes) == 1 else ''
        for url in photos:
            ctx.emit_unmapped(dict(record), choices, url, shared_detail_html=record.get('detail_page', ''))
        return
    for color in palette:
        row = dict(record, color=color['color_name'] or color['color_code'],
                   color_name=color['color_name'], color_code=color['color_code'])
        if ctx.enabled('size'):
            row['size'] = color['size']
        if photos and ctx.enabled('main_image'):
            row['main_image'] = photos[0]
        if photos and ctx.enabled('additional_images'):
            extras = photos[1:] or photos[:1]
            row['additional_images'] = ','.join(extras + [extras[-1]] * max(0, 5-len(extras)))
        ctx.emit_result(row)


def crawl(ctx):
    try:
        ctx.allow_automatic_results = True
        code = identifier(ctx.product_code)
        items = broker_collect(ctx, code)
        if not items:
            raise ValueError('레노마셔츠 공식 상품 응답이 없습니다.')
        results = [prepare(ctx, code, item) for item in items]
        for result in results:
            emit(ctx, *result)
    except Exception as exc:
        ctx.fail_item(str(exc))
        raise


if __name__ == '__main__' and sys.argv[1:] == ['--existing-chrome-broker']:
    chrome.run_existing_chrome_broker(script=__file__, setup=SETUP, collect=collect_browser_items)
