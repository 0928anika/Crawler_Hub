PORTAL_API_VERSION = 1

import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from playwright.sync_api import Error as BrowserError, TimeoutError as BrowserTimeout

import adidas_official as store
from adidas_official import CrawlError

SITE = 'https://www.adidas.co.kr'
ARTICLE = r'[A-Z]{1,3}[0-9]{3,5}'
ASSET_HOSTS = {'assets.adidas.com', 'assets.adidas.co.kr'}
REVISION = '2026-12-22-adidasgolf-1'


def official_link(value, article=''):
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https') or parts.netloc.lower() not in store.HOSTS:
        return ''
    match = re.fullmatch(r'/(?:[^/]+/)?(' + ARTICLE + r')\.html', parts.path, re.I)
    if not match or (article and match[1].upper() != article):
        return ''
    if any(s in unquote(parts.path).split('/') for s in ('.', '..')):
        return ''
    return SITE + quote(parts.path, safe='/%')


def parse_input(value):
    raw = value.strip()
    if re.fullmatch(ARTICLE, raw.upper()):
        return raw.upper(), ''
    url = official_link(raw)
    if url:
        return url.rsplit('/', 1)[-1].split('.')[0].upper(), url
    raise CrawlError('아디다스골프 품번 또는 한국 공식 상품 링크를 입력해 주세요. 예시 KI1387')


def valid_photo(src, article):
    parts = urlsplit(src)
    if (parts.scheme != 'https' or parts.netloc not in ASSET_HOSTS or
            not parts.path.startswith('/images/') or len(src) > 200 or ',' in src):
        return False
    ids = re.findall(r'(?:^|_)(' + ARTICLE + r')(?=[_.])', unquote(parts.path.split('/')[-1]))
    return not ids or article in ids


def is_golf(product):
    attrs = product.get('attribute_list') or {}
    sports = [attrs.get(key) for key in ('sport', 'sport_ids') if attrs.get(key)]
    # 공식 스포츠 분류가 있으면 상품명에 포함된 단어보다 우선한다.
    if sports:
        return any(re.search(r'golf|골프', str(value), re.I) for value in sports)
    evidence = [attrs.get('collection'), product.get('name')]
    evidence += [b.get('text') for b in product.get('breadcrumb_list') or []]
    return any(re.search(r'golf|골프', str(value), re.I) for value in evidence)


def usable(data, article, need_photos):
    if not isinstance(data, dict) or str(data.get('id', '')).upper() != article:
        return False
    if not data.get('name') or not (data.get('attribute_list') or {}).get('color'):
        return False
    link = (data.get('meta_data') or {}).get('canonical')
    if link and not official_link(urljoin(SITE, link), article):
        return False
    return not need_photos or any(valid_photo(src, article) for src in store.gallery(data))


def node_text(node):
    return ' '.join(node.stripped_strings) if node else ''


def from_display(source, url, article, fields):
    """API에 상품 데이터가 없어도 현재 품번의 실제 상품 영역만 읽는다."""
    canonical = official_link(url, article)
    if not canonical:
        return None
    doc = BeautifulSoup(source, 'html.parser')
    link = doc.select_one('link[rel="canonical"][href]')
    if link and not official_link(urljoin(SITE, link['href']), article):
        return None
    area = doc.select_one('[data-auto-id="pdp"]')
    if not area:
        return None
    name = node_text(area.select_one('[data-auto-id="product-title"]'))
    color = node_text(area.select_one('[data-auto-id="color-label"]'))
    if not name or not color:
        return None
    category = node_text(area.select_one('[data-auto-id="product-category"]'))
    sport = category.split('•')[-1].strip()
    if sport in ('남성', '여성', '남녀공용', '키즈'):
        sport = ''
    crumbs = []
    if 'category' in fields:
        trail = area.select_one('[data-auto-id^="breadcrumbs"]')
        if trail:
            entries = [node_text(li) for li in trail.select('li, a')]
            crumbs = list(dict.fromkeys(c.strip(' /') for c in entries
                                        if c.strip(' /') not in ('', 'Home', '뒤로 가기', '홈')))
    pricing = {}
    if 'price' in fields or 'regular_price' in fields:
        price = node_text(area.select_one('[class*="product-description_product-price"]'))
        amounts = re.findall(r'([0-9][0-9,]*)\s*원', price)
        if amounts and 'price' in fields:
            pricing['currentPrice'] = store.amount(amounts[0])
        if 'regular_price' in fields and len(amounts) > 1 and '정상가' in price:
            pricing['standard_price'] = store.amount(amounts[1])
    sizes = []
    if 'size' in fields:
        for button in area.select('[data-auto-id="size-selector"] button'):
            size = node_text(button.select_one('span')) or node_text(button)
            if size and size != 'AAA' and size not in sizes:
                sizes.append(size)
    photos = []
    if 'photos' in fields:
        for img in area.select('[data-auto-id="image-grid"] img, [data-auto-id="image-viewer__view"] img'):
            src = store.resized(img.get('data-src') or img.get('src', ''))
            if valid_photo(src, article) and store.bounded(article, unquote(urlsplit(src).path)) and src not in photos:
                photos.append(src)
    return dict(id=article, name=name, meta_data={'canonical': canonical},
                attribute_list={'color': color, 'sport': [sport] if sport else []},
                view_list=[{'image_url': src} for src in photos],
                variation_list=[{'size': size} for size in sizes],
                pricing_information=pricing, breadcrumb_list=[{'text': c} for c in crumbs],
                _display_only=True)


def navigate(page, url):
    response = page.goto(url, wait_until='domcontentloaded', timeout=22000)
    if urlsplit(page.url).hostname not in store.HOSTS:
        raise CrawlError('아디다스 공식몰 외부로 이동하여 조회를 중단했습니다.')
    if response and response.status in (403, 429):
        raise CrawlError(f'아디다스 공식몰 접근 제한 HTTP {response.status} · 상품 유무 확인 불가')
    if response and response.status >= 400:
        raise CrawlError(f'아디다스 공식몰 페이지 HTTP {response.status}')


def find_page(page, article, link):
    if not link:
        navigate(page, SITE + '/search?' + urlencode({'q': article}))
        if official_link(page.url, article):
            return
        selector = f'a[href*="/{article}.html" i]'
        try:
            page.locator(selector).first.wait_for(state='attached', timeout=6000)
        except BrowserTimeout:
            if official_link(page.url, article):
                return
        links = page.locator(selector).evaluate_all('(nodes) => nodes.map(a => a.href)')
        link = next((url for url in (official_link(x, article) for x in links) if url), '')
        if not link:
            raise CrawlError('공식몰 검색에서 일치하는 상품 링크를 확인하지 못했습니다 · ' + article)
    navigate(page, link)
    if not official_link(page.url, article):
        raise CrawlError('열린 공식 상품이 요청한 품번과 다릅니다 · ' + article)


def load_remaining_photos(page):
    """수집 전용 탭에서만 더 보기와 지연 로딩을 처리한다."""
    grid = page.locator('[data-auto-id="image-grid"]')
    more = grid.locator('[data-auto-id="image-grid-expand-button"]').first
    try:
        if more.is_visible():
            more.click(timeout=1200)
        pending = grid.locator('img[src^="data:"]')
        for img in grid.locator('img').all()[:16]:
            if (img.get_attribute('src', timeout=600) or '').startswith('data:'):
                img.scroll_into_view_if_needed(timeout=600)
        if pending.count():
            pending.first.wait_for(state='detached', timeout=1200)
    except BrowserError:
        # 쿠키 선택창 등이 가리고 있을 때 이미 표시된 사진만 사용한다.
        pass


def read_product(page, article, fields, *, owned=False):
    photos = 'photos' in fields
    if not official_link(page.url, article):
        return None
    embedded = store.next_product(page.content(), article)
    if usable(embedded, article, photos) and is_golf(embedded):
        if not (embedded.get('meta_data') or {}).get('canonical'):
            embedded['meta_data'] = dict(embedded.get('meta_data') or {}, canonical=page.url)
        return embedded
    try:
        page.locator('[data-auto-id="product-title"]').first.wait_for(state='attached', timeout=5000)
        if photos:
            page.locator('[data-auto-id="image-grid"] img[src*="adidas.com"]').first.wait_for(
                state='attached', timeout=3000)
            if owned:
                load_remaining_photos(page)
        if 'size' in fields:
            page.locator('[data-auto-id="size-selector"] button, [data-auto-id="sold-out-sign-in-button"]').first.wait_for(
                state='attached', timeout=1800)
    except BrowserTimeout:
        pass
    return from_display(page.content(), page.url, article, fields)


def browser_golf(context, data):
    """기존 Chrome 연결을 재사용하되 다른 상품이나 사용자의 탭은 이동시키지 않는다."""
    article, _ = parse_input(data['article'])
    link = official_link(data.get('link') or '', article)
    fields = data['fields']
    need_photos = 'photos' in fields
    pages = [p for p in context.pages if urlsplit(p.url).hostname in store.HOSTS]
    opened = next((p for p in pages if official_link(p.url, article)), None)
    working = getattr(context, '_golf_page', None)
    if working and (working.is_closed() or urlsplit(working.url).hostname not in store.HOSTS):
        working = None
    if not pages:
        working = context.new_page()
        context._golf_page = working
        navigate(working, link or SITE + '/golf')
        pages = [working]
        opened = working if official_link(working.url, article) else None
    failure = ''
    try:
        product = store.browser_json(opened or pages[0], '/api/products/' + article)
        if usable(product, article, need_photos) and is_golf(product):
            return product
    except (CrawlError, BrowserError) as exc:
        if 'HTTP 429' in str(exc):
            raise
        failure = str(exc)
    if not opened:
        if not working:
            working = context.new_page()
            context._golf_page = working
        try:
            find_page(working, article, link)
        except CrawlError as exc:
            if failure and '403' in failure:
                raise CrawlError(f'{failure} / {exc}') from exc
            raise
        opened = working
    product = read_product(opened, article, fields, owned=opened is working)
    if not usable(product, article, need_photos):
        message = '공식 상품 화면에서 품번·색상·사진 확인 실패 · ' + article
        raise CrawlError((failure + ' / ' if failure else '') + message)
    return product


def fetch_article(ctx, article, link):
    photos = any(ctx.enabled(k) for k in ('main_image', 'additional_images', 'detail_page'))
    product = None
    try:
        product = store.get_json(ctx, SITE + '/api/products/' + article, store.HOSTS)
    except CrawlError as exc:
        if 'HTTP 429' in str(exc):
            raise CrawlError('아디다스 요청 제한 HTTP 429 · 추가 조회 중단') from exc
        ctx.log(f'일반 상품 요청 실패 · {exc}', 'WARNING')
    attrs = (product.get('attribute_list') or {}) if isinstance(product, dict) else {}
    missing_sport = not attrs.get('sport') and not attrs.get('sport_ids')
    if not usable(product, article, photos) or (missing_sport and not is_golf(product)):
        ctx.stage('기존 Chrome에서 아디다스골프 공식 상품 확인')
        fields = [key for key in ('size', 'price', 'category') if ctx.enabled(key)]
        if ctx.enabled('regular_price'):
            fields.append('regular_price')
        if photos:
            fields.append('photos')
        product = store.browser_request(ctx, '/golf', dict(article=article, link=link, fields=fields))
    if not usable(product, article, photos):
        raise CrawlError('공식 상품 응답의 품번·색상·사진 확인 실패 · ' + article)
    if not is_golf(product):
        raise CrawlError('공식몰 스포츠 분류가 골프와 다릅니다 · ' + article)
    if product.get('_display_only'):
        ctx.log('공식 상품 화면에서 수집했습니다. 화면에 없는 바코드와 고시는 비워 둡니다.', 'WARNING')
    if link and not (product.get('meta_data') or {}).get('canonical'):
        product['meta_data'] = dict(product.get('meta_data') or {}, canonical=link)
    return product


def load_photos(ctx, article, urls, cache):
    # 같은 이미지가 갤러리와 상세 양쪽에 쓰여도 한 번만 내려받는다.
    urls = [u for u in urls if valid_photo(u, article)]
    accepted = []
    seen = set()

    def inspect(url):
        return store.inspect(ctx, url, cache, store.DETAIL_MAX_BYTES)

    with ThreadPoolExecutor(max_workers=4) as pool:
        for url, result in zip(urls, pool.map(inspect, urls)):
            ctx.checkpoint()
            if result['status'] != 'accessible':
                ctx.log('공식 이미지 제외 · ' + ' / '.join(result['reasons']) + ' · ' + url, 'WARNING')
                continue
            if result['digest'] in seen:
                continue
            seen.add(result['digest'])
            cache[(url, store.POLICY['max_bytes'])] = result
            accepted.append(url)
    if not accepted:
        raise CrawlError('아디다스골프 공식 사진에 접근할 수 없습니다 · ' + article)
    if (ctx.enabled('main_image') or ctx.enabled('additional_images')) and all(
            store.shot_problem(cache[(u, store.POLICY['max_bytes'])], u) for u in accepted):
        ctx.fail_item('규격을 통과하는 개별 상품 사진 없음 · ' + article)
    return accepted


def chart(ctx, product):
    try:
        return store.size_chart(ctx, product)
    except CrawlError as exc:
        ctx.log('공식 사이즈표 조회 실패 · 상품 사진과 고시만 유지합니다 · ' + str(exc), 'WARNING')
        return ''


def crawl(ctx):
    try:
        article, link = parse_input(ctx.product_code)
    except CrawlError as exc:
        ctx.fail_item(str(exc))
        return
    ctx.log('아디다스골프 공식 홈페이지 · ' + REVISION)
    store.collect_article(ctx, article, lambda c, pid: fetch_article(c, pid, link),
                          photo_loader=load_photos, chart_loader=chart)
