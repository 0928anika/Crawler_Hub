PORTAL_API_VERSION = 1

import hashlib
import html
import json
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs, urlencode
from urllib.request import Request, build_opener, HTTPCookieProcessor
from bs4 import BeautifulSoup, NavigableString
from crawler_rules import check_public_image, validate_gallery_image, gallery_slots, clean_product_name

SITE = 'https://www.byn.kr'
BRAND_PATH = 'mountia'
REVISION = '2026-12-11-mountia-4'
POLICY = dict(checked_on='2026-11-10',source='https://marketplace.coupang.com/mba/listing',min_side=500,max_bytes=10000000,formats=['JPEG','PNG','WEBP'],max_aspect=1.8)
# 블랙야크 공식 어댑터(byn.kr 공통 구조)를 마운티아 브랜드관(hta_brand=mountia)에 적용. 사용자 단독 마운티아 크롤러와 같은 선택자.
# 원본 상품 고시는 텍스트, 숨겨진 사이즈 가이드는 HTML 표로 이미 제공된다.
# 2026-11-20 사용자 단독 크롤러 반영: 마운티아 상품명에는 품번이 없어 사이트 검색이 0건인 경우가 많다
# → 검색 0건이면 마운티아 카테고리 목록(신상·남성·여성·신발·용품·이월)의 썸네일 파일명
#   (…/1MQTSWV010_DV_WMain_list_275_FRONT.jpg)으로 '품번+색상 → 상품번호(pno)' 색인을 만들어 찾는다.
#   품번마다 별도 프로세스로 실행되므로 확인한 공개 색인은 작업 출력 폴더에서도 12시간 재사용한다.
INDEX_CATEGORIES = {'신상': '2011', '남성': '1584', '여성': '1697', '신발': '1715', '용품': '1457', '이월': '1724'}
INDEX_MAX_PAGES = 200
INDEX_TTL = 12 * 3600
INDEX_WAIT = .6
THUMB_CODE = re.compile(r'/([0-9A-Z]{6,})_([0-9A-Z]{2,3})_(?:WMain|WDetail|fMall\d*)_', re.I)
_INDEX = dict(ts=0.0, items={}, pending={}, errors=[])
_OPENER = None
_SESSION_READY = False


def parse(source):
    return BeautifulSoup(source,'html.parser')


def official(url):
    p=urlsplit(url)
    return p.scheme=='https' and p.hostname in ('www.byn.kr','byn.kr') and not p.username and not p.password


def identity(doc,base):
    node=doc.select_one('.prd-desc__code-value')
    if not node:raise ValueError('공식 상품코드 누락: 언어 선택/오류 페이지 또는 형식 변경')
    sku=node.get_text(strip=True).upper();m=re.fullmatch(r'([A-Z0-9]{10})([A-Z0-9]{2})?',sku)
    if not m:raise ValueError('공식 전체 품번 형식 확인 실패: '+sku)
    if m[1]!=base:return None
    code=m[2]
    if not code:
        # Current pages show only the base style. The selected official chip
        # and the current pno's gallery explicitly declare STYLE_COLOR filenames.
        selected=doc.select_one('.prd-info__color-chip--active img')
        match=THUMB_CODE.search(selected.get('data-src') or selected.get('src') or '') if selected else None
        if not match or match[1].upper()!=base or len(match[2])!=2:
            raise ValueError('공식 활성 색상칩에서 품번·색상코드를 확인하지 못했습니다: '+base)
        code=match[2].upper()
        declared=set()
        for image in doc.select('.prd-thumb__item[data-type="image"] img'):
            found=THUMB_CODE.search(image.get('data-src') or image.get('src') or '')
            if found:declared.add((found[1].upper(),found[2].upper()))
        if declared!={(base,code)}:
            raise ValueError('공식 활성 색상칩과 현재 상품 사진의 품번·색상이 일치하지 않습니다: '+base)
        sku=base+code
    canonical = doc.select_one('meta[property="og:url"]')
    if canonical:
        brand = parse_qs(urlsplit(canonical.get('content', '')).query).get('hta_brand')
        if brand and brand != [BRAND_PATH]:return None
    raw_node=doc.select_one('.prd-info__name');raw=raw_node.get_text(' ',strip=True) if raw_node else ''
    color_node=doc.select_one('.prd-info__color-name');color=color_node.get_text(' ',strip=True) if color_node else ''
    name=clean_product_name(raw,['마운티아','MOUNTIA'],[base,sku])
    if not name:raise ValueError('공식 상품명 없음')
    return dict(product_code=base,product_name=name,color=color or code,color_name=color,color_code=code,**{'원본 상품명':raw,'공식 전체 품번':sku})


def linked_colors(doc,final):
    result=[]
    for n in doc.select('.prd-info__color-chip[href]'):
        url=urljoin(final,n['href'])
        if official(url) and urlsplit(url).path.endswith('/shop/detail.php') and parse_qs(urlsplit(url).query).get('pno') and url not in result:result.append(url)
    return result


def search(ctx,base):
    queue=[SITE+'/'+BRAND_PATH+'/shop/search_result.php?'+urlencode({'search_str':base})];seen=set();links=[]
    while queue:
        url=queue.pop(0)
        if url in seen:continue
        if len(seen)>=30:raise ValueError('공식 검색 페이지 안전 한도 초과')
        seen.add(url);source,final=fetch(ctx,url);doc=parse(source)
        for n in doc.select('#prd_basic a[href]'):
            link=urljoin(final,n['href'])
            if official(link) and urlsplit(link).path.endswith('/shop/detail.php') and parse_qs(urlsplit(link).query).get('pno') and link not in links:links.append(link)
        for n in doc.select('#paging_box a[href]'):
            link=urljoin(final,n['href']);p=urlsplit(link)
            if official(link) and p.path.endswith('/shop/search_result.php') and parse_qs(p.query).get('search_str')==[base] and link not in seen and link not in queue:queue.append(link)
            elif 'getProListPage' in n.get('onclick','') or 'getProListPage' in n['href']:
                raise ValueError('추가 검색 페이지의 공개 링크 확인 필요: 누락 방지 중단')
    return links


def thumb_code(anchor):
    """상품 링크 안 → 위로 3단계까지 picweb 썸네일을 찾아 (품번, 색상코드)."""
    box = anchor
    for _ in range(4):
        img = box.select_one('img[src*="picweb"], img[data-src*="picweb"], img[data-original*="picweb"]')
        if img is not None:
            src = img.get('data-src') or img.get('data-original') or img.get('src') or ''
            m = THUMB_CODE.search(src)
            return (m[1].upper(), m[2].upper()) if m else ('', '')
        if box.parent is None:
            break
        box = box.parent
    return ('', '')


def list_items(doc):
    """카테고리 목록 페이지 → [(pno, 품번, 색상코드)]. 추천·최근 본 상품·머리말 영역 제외."""
    for selector in ('.prd-recommend', '#main_recent_list', 'header', 'footer', '.CommonQuickMenu'):
        for node in doc.select(selector):
            node.decompose()
    out = []
    for anchor in doc.select('a[href*="detail.php"]'):
        pno = parse_qs(urlsplit(anchor.get('href', '')).query).get('pno', [''])[0]
        if pno and pno not in [o[0] for o in out]:
            style, color = thumb_code(anchor)
            if style:
                out.append((pno, style, color))
    return out


def index_cache_path(ctx):
    folder = getattr(ctx, 'output_dir', None)
    return Path(folder) / 'mountia-public-index.json' if isinstance(folder, (str, Path)) else None


def load_index(ctx):
    path = index_cache_path(ctx)
    if path is None:
        return False
    try:
        if path.stat().st_size > 5_000_000:
            return False
        data = json.loads(path.read_text('utf-8'))
        age = time.time() - data['ts']
        items = data['items']
        if data['version'] != REVISION or data['site'] != SITE or not 0 <= age < INDEX_TTL or not isinstance(items, dict) or not items:
            return False
        for full, pnos in items.items():
            if not re.fullmatch(r'[A-Z0-9]{12}', full) or not isinstance(pnos, list) or not 1 <= len(pnos) <= 100:
                return False
            if any(not isinstance(pno, str) or not re.fullmatch(r'[A-F0-9]{32}', pno) for pno in pnos):
                return False
        pending = data['pending']
        if not isinstance(pending, dict) or any(number not in INDEX_CATEGORIES.values() or not isinstance(page, int) or not 1 <= page <= INDEX_MAX_PAGES for number, page in pending.items()):
            return False
        _INDEX.update(ts=data['ts'], items=items, pending=pending, errors=[])
        ctx.log('같은 작업에서 확인한 마운티아 공개 품번 색인 재사용', 'INFO')
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def save_index(ctx):
    path = index_cache_path(ctx)
    if path is None or not _INDEX['items']:
        return
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix=path.name+'.', suffix='.tmp', delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(dict(version=REVISION, site=SITE, ts=_INDEX['ts'], items=_INDEX['items'], pending=_INDEX['pending']), handle)
        os.replace(temporary, path)
    except OSError as exc:
        ctx.log('공개 품번 색인 저장 생략: '+str(exc), 'WARNING')
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def has_later_page(doc, final, number, page):
    for anchor in doc.select('#paging_box a[href]'):
        url = urljoin(final, anchor['href'])
        params = parse_qs(urlsplit(url).query)
        value = params.get('page', [''])[0]
        if official(url) and urlsplit(url).path.endswith('/shop/big_section.php') and params.get('cno1') == [number] and value.isdigit() and int(value) > page:
            return True
    return False


def index_matches(full, code):
    return full == code or (len(code) == 10 and len(full) == 12 and full.startswith(code))


def build_index(ctx, code=''):
    fresh = bool(_INDEX['items']) and 0 <= time.time() - _INDEX['ts'] < INDEX_TTL
    if not fresh and not load_index(ctx):
        _INDEX.update(ts=time.time(), items={}, pending={number:1 for number in INDEX_CATEGORIES.values()}, errors=[])
    if (code and any(index_matches(full, code) for full in _INDEX['items'])) or not _INDEX['pending']:
        return _INDEX['items']
    items = _INDEX['items']
    errors = _INDEX['errors'] = []
    ctx.stage('마운티아 공식 목록에서 품번 찾기 · 확인한 페이지는 작업 내 재사용')
    for label, number in INDEX_CATEGORIES.items():
        if number not in _INDEX['pending']:
            continue
        before = sum(len(v) for v in items.values())
        for page in range(_INDEX['pending'][number], INDEX_MAX_PAGES + 1):
            ctx.checkpoint()
            url = SITE + '/shop/big_section.php?' + urlencode(dict(page=page, hta_brand=BRAND_PATH, cno1=number, sort=1))
            try:
                source, final = fetch(ctx, url)
            except Exception as exc:
                message = label + ' ' + str(page) + '쪽 조회 실패: ' + str(exc)
                errors.append(message)
                ctx.log('색인 ' + message, 'WARNING')
                break
            new = 0
            doc = parse(source)
            later = has_later_page(doc, final, number, page)
            for pno, style, color in list_items(doc):
                if len(style) != 10 or len(color) != 2:
                    continue
                bucket = items.setdefault(style + color, [])
                if pno not in bucket:
                    bucket.append(pno)
                    new += 1
            finished = (doc.select_one('#paging_box') is not None and not later) or (not new and not later)
            if finished:
                _INDEX['pending'].pop(number)
            elif page == INDEX_MAX_PAGES:
                errors.append(label + ': 공식 상품 목록 페이지 안전 한도 초과')
            else:
                _INDEX['pending'][number] = page + 1
            # Only public identifiers and the next unread page are persisted.
            # Once a matching pno is found, its official color links provide
            # all variants without scanning unrelated categories first.
            save_index(ctx)
            if code and any(index_matches(full, code) for full in items):
                ctx.log('공식 목록에서 품번 확인: '+code+' / '+label+' '+str(page)+'쪽', 'INFO')
                return items
            if finished or page == INDEX_MAX_PAGES:
                break
            for _ in range(int(INDEX_WAIT * 10)):
                ctx.checkpoint()
                time.sleep(.1)
        ctx.log('색인 ' + label + ': 상품 +' + str(sum(len(v) for v in items.values()) - before), 'INFO')
    if not items:
        raise ValueError('[공식 목록 조회 실패] 마운티아 품번 색인을 만들지 못했습니다. 품번 없음이 아닌 접속·목록 조회 오류입니다. / '+' / '.join(errors))
    return items


def from_index(ctx, code):
    """품번(10자리)만 → 모든 색상, 품번+색상 → 그 색상. 상세 링크 목록."""
    links = []
    for full, pnos in build_index(ctx, code).items():
        if index_matches(full, code):
            for pno in pnos:
                link = SITE + '/' + BRAND_PATH + '/shop/detail.php?' + urlencode(dict(pno=pno))
                if link not in links:
                    links.append(link)
    if not links and _INDEX.get('pending'):
        raise ValueError('[품번 조회 미완료] 공식 목록 일부를 읽지 못해 품번 없음으로 판정할 수 없습니다: '+code+' / '+' / '.join(_INDEX['errors']))
    return links


def find_products(ctx, code):
    links = search(ctx, code)
    if links:
        return links
    ctx.log('사이트 검색 0건(상품명에 품번 없음) → 카테고리 색인으로 찾기: ' + code, 'INFO')
    return from_index(ctx, code)


def sizes(doc):
    result=[]
    for n in doc.select('.prd-info__size-chip'):
        text=n.get_text(' ',strip=True)
        if text and text not in result:result.append(text)
    if not result:raise ValueError('공식 사이즈 옵션 없음')
    return ','.join(result)


def price(ctx,doc,regular=False):
    selector='.prd-info__price-original .prd-info__price-num' if regular else '.prd-info__price-current .prd-info__price-num'
    label='정상가' if regular else '판매가';n=doc.select_one(selector);text=n.get_text(strip=True) if n else ''
    if not regular:
        sell=doc.select_one('[data-sell-price]')  # 공식 판매가 속성(사용자 크롤러 기준) 우선
        if sell and re.fullmatch(r'\d+',str(sell.get('data-sell-price','')).replace(',','')):text=format(int(sell['data-sell-price'].replace(',','')),',')
    elif not n:
        n=doc.select_one('.prd-info__price-origin');text=n.get_text(strip=True) if n else ''
    currency=re.search(r'\bvar\s+currency\s*=\s*[\'"]([^\'"]*)[\'"]',str(doc))
    match=re.fullmatch(r'(\d{1,3}(?:,\d{3})+|\d+)',text)
    if not currency or currency[1]!='원' or not match:
        ctx.log('공식 '+label+' KRW 값 확인 불가: 빈칸 / '+text,'WARNING');return None
    value=int(match[1].replace(',',''))
    if not value:ctx.log('공식 '+label+' 0: 빈칸','WARNING');return None
    return value


def category(doc):
    n=doc.select_one('input[name="toss_cate_name"]')
    return n.get('value','').strip() if n else ''


def gallery_urls(doc,final):
    urls=[]
    for n in doc.select('.prd-thumb__item[data-type="image"] img'):
        raw=n.get('data-src') or n.get('src') or '';url=urljoin(final,raw);p=urlsplit(url)
        if p.scheme not in ('http','https') or not (p.hostname in ('picweb.blackyak.com','cdn.byn.kr') or re.fullmatch(r'picweb\.[a-z0-9.]+',p.hostname or '')) or p.username or p.password:continue
        # 공식 색상칩에도 쓰는 동일 picweb HTTPS 원본의 실제 GET/해독 확인.
        # 파일명/해상도는 바꾸지 않으며 HTTP의 간헐적 응답 지연을 피한다.
        if p.scheme=='http' and (p.hostname or '').startswith('picweb.'):url='https:'+url[5:]
        if re.search(r'banner|coupon|review|ugc|size.?guide|size.?chart|measurement|collage|배너|쿠폰|배송|반품|사이즈|고시|콜라주',p.path+' '+n.get('alt',''),re.I):continue
        if url not in urls:urls.append(url)
    return urls


def detail_shots(source,final,sku,urls):
    """페이지 원문의 그 색상 상세컷(…/{품번}_{색상}_WDetail_view_860_D1.jpg)을 갤러리 뒤에 추가."""
    style,color=sku[:-2],sku[-2:]
    pattern=re.compile(r'(?:https?:)?//picweb\.[a-z0-9.]+/[^"\'\s)<>]*?/'+re.escape(style)+'_'+re.escape(color)+r'_WDetail_view_\d+_[A-Za-z0-9]+\.(?:jpe?g|png)',re.I)
    out=list(urls)
    for m in pattern.finditer(source):
        url=urljoin(final,m.group(0))
        if url.startswith('http://'):url='https://'+url[7:]
        if url not in out:out.append(url)
    return out


def gallery(ctx,urls,code,cache):
    accepted=[];seen=set()
    for url in urls:
        ctx.checkpoint();result=public_image(ctx,url,cache)
        if not result:continue
        validation=validate_gallery_image(result['data'],role='product_shot',mapping_verified=True,single_shot_verified=True,
            mapping_evidence='공식 전체 SKU 확인한 색상별 pno의 prd-thumb 갤러리 '+code,content_evidence='공식 개별 상품 전후면/디테일 컷. 배너·색상칩·리뷰·고시/가이드 별도 영역 제외')
        digest=hashlib.sha256(result['data']).hexdigest()
        if validation['passed'] and digest not in seen:
            seen.add(digest);accepted.append(dict(url=url,validation=validation))
        elif not validation['passed']:ctx.log('갤러리 제외: '+url+' / '+', '.join(validation['reasons']),'WARNING')
    return gallery_slots(accepted)


def notice_pairs(doc):
    for box in doc.select('.prd-notice__accordion'):
        title=box.select_one('.prd-notice__accordion-title')
        if not title or title.get_text(strip=True)!='상품정보제공고시':continue
        area=box.select_one('.prd-notice__dl')
        if not area:return []
        pairs=[]
        for dt in area.find_all('dt',recursive=False):
            dd=dt.find_next_sibling()
            if dd and dd.name=='dd':pairs.append((dt.get_text(' ',strip=True),dd.get_text(' ',strip=True)))
        return pairs
    return []


def table_html(node):
    # 재구성 방식으로 중첩 트리 제거/unwrap 오류와 이벤트 속성 유입을 피한다.
    if isinstance(node,NavigableString):return html.escape(str(node))
    if node.name in ('script','style','iframe','object','embed','form'):return ''
    if node.name=='br':return '<br>'
    children=''.join(table_html(n) for n in node.children)
    if node.name not in ('table','thead','tbody','tfoot','tr','th','td','caption'):return children
    attrs=''
    if node.name in ('th','td'):
        attrs=' style="border:1px solid #ddd;padding:6px"'
        for k in ('rowspan','colspan'):
            value=str(node.get(k,''))
            if value.isdigit() and 0<int(value)<=100:attrs+=' '+k+'="'+value+'"'
    if node.name=='table':attrs=' style="border-collapse:collapse;width:100%"'
    return '<'+node.name+attrs+'>'+children+'</'+node.name+'>'


def detail(ctx,doc,urls,cache):
    parts=[]
    transient_failures = []
    for url in urls:
        ctx.checkpoint()
        if not public_image(ctx,url,cache):
            result = cache.get(url, {})
            if result.get('status') == 'unknown':
                transient_failures.append(url)
                continue
            if any(re.search(r'HTTP (404|410)\b',r) for r in result.get('reasons',[])):
                ctx.log('없는 상품컷 생략: '+url,'WARNING');continue
            raise ValueError('상세용 상품컷 조회 미완료: '+url)
        parts.append('<p><img src="'+html.escape(url,quote=True)+'" alt="상품컷" style="max-width:100%;height:auto"></p>')
    if transient_failures:
        if not parts:
            raise ValueError('상세용 상품컷 확인 실패: '+', '.join(transient_failures))
        ctx.log('재시도 후에도 응답하지 않은 상세 사진 생략: '+', '.join(transient_failures),'WARNING')
    pairs=notice_pairs(doc)
    if pairs:
        parts.append('<h3>상품정보제공고시</h3>')
        for label,value in pairs:
            if not value:ctx.log('고시 원문 값 비어 있음: '+label,'WARNING')
            parts.append('<p><strong>'+html.escape(label)+':</strong> '+html.escape(value)+'</p>')
    else:ctx.log('상품정보제공고시 원문 없음: 생성하지 않음','WARNING')
    guide=doc.select_one('.prd-modal-size__table')
    table=guide.find('table') if guide else None
    if table:
        parts.append('<h3>사이즈 가이드</h3>'+table_html(table))
        unit=guide.select_one('.prd-modal-size__table-desc')
        if unit:parts.append('<p>'+html.escape(unit.get_text(' ',strip=True))+'</p>')
    else:ctx.log('사이즈 가이드 표 없음: 생성하지 않음','WARNING')
    result='<div>'+''.join(parts)+'</div>' if parts else ''
    if len(result.encode('utf-16-le'))//2>32767:raise ValueError('상세 HTML Excel 셀 한도 초과')
    return result


def fetch(ctx, url):
    global _OPENER, _SESSION_READY
    if not official(url):
        raise ValueError('마운티아 공식 홈페이지 외부 URL')
    if _OPENER is None:
        # The brand home sets the public hta_brand/session cookies needed by
        # category navigation. Recreating an opener per request loses them.
        _OPENER = build_opener(HTTPCookieProcessor(CookieJar()))
    home = SITE+'/'+BRAND_PATH+'/'
    if not _SESSION_READY and url != home:
        fetch(ctx, home)
    last = None
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with _OPENER.open(Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': '*/*', 'Referer': home}), timeout=20) as response:
                final = response.geturl()
                if not official(final):
                    raise ValueError('공식 홈페이지 외부 이동')
                data = response.read(8000001)
                if len(data) > 8000000:
                    raise ValueError('공식 응답 최대 용량 초과')
                source = data.decode(response.headers.get_content_charset() or 'utf-8-sig')
                if url == home:
                    _SESSION_READY = True
                return source, final
        except Exception as exc:
            last = exc
            ctx.log('공식 조회 재시도: ' + str(exc), 'WARNING')
        finally:
            ctx.checkpoint()
    raise RuntimeError('공식 조회 실패: ' + str(last))

def public_image(ctx, url, cache):
    if url not in cache:
        cache[url] = check_public_image(url, timeout=10, retries=1, checkpoint=ctx.checkpoint)
    result = cache[url]
    if result['status'] != 'accessible':
        ctx.log('이미지 확인 불가: ' + url + ' / ' + ', '.join(result['reasons']), 'WARNING')
        return None
    return result

def prefetch(ctx, urls, cache):
    missing = [u for u in dict.fromkeys(urls) if u not in cache]
    if len(missing) < 2 or getattr(sys.modules.get('__main__'), 'EMIT_LOCK', None) is None:
        return
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {u: pool.submit(check_public_image, u, timeout=8, retries=0) for u in missing}
        for url, future in futures.items():
            while not future.done():
                ctx.checkpoint()
                time.sleep(.1)
            cache[url] = future.result()
            ctx.checkpoint()
    # 병렬 요청이 끝난 뒤 일시 실패한 원본만 한 장씩 다시 확인한다.
    for url in missing:
        if cache[url]['status'] == 'unknown':
            ctx.log('응답이 지연된 사진 개별 재조회: '+url, 'INFO')
            cache[url] = check_public_image(url, timeout=10, retries=1, checkpoint=ctx.checkpoint)

def crawl(ctx):
    raw=str(ctx.product_code).strip().upper();match=re.fullmatch(r'([A-Z0-9]{10})(?:[_-]?([A-Z0-9]{2}))?',raw)
    if not match:
        ctx.fail_item('기본 품번 10자리 또는 품번+색상코드 2자리로 입력하세요.')
        raise ValueError('입력 품번 형식 오류')
    base,requested=match[1],match[2];emitted=set();seen=set();cache={};failures=[]
    ctx.log('마운티아 코드 버전: '+REVISION,'INFO')
    try:
        ctx.stage('마운티아 공식 검색: '+base);queue=find_products(ctx,base+(requested or ''))
        while queue:
            ctx.checkpoint();url=queue.pop(0);params=parse_qs(urlsplit(url).query);key=params.get('pno',[''])[0]
            if key in seen:continue
            if len(seen)>=100:raise ValueError('상품 색상 페이지 안전 한도 초과')
            seen.add(key)
            try:
                source,final=fetch(ctx,url);doc=parse(source);record=identity(doc,base)
                if record is None:continue
                if not requested:queue.extend(u for u in linked_colors(doc,final) if parse_qs(urlsplit(u).query).get('pno',[''])[0] not in seen and u not in queue)
                code=record['color_code']
                if (requested and code!=requested) or code in emitted:continue
                record['product_url']=final;ctx.stage('마운티아 색상 '+code)
                if ctx.enabled('size'):record['size']=sizes(doc)
                if ctx.enabled('price'):record['price']=price(ctx,doc)
                if ctx.enabled('regular_price'):record['regular_price']=price(ctx,doc,True)
                if ctx.enabled('category'):record['category']=category(doc)
                urls=detail_shots(source,final,record['공식 전체 품번'],gallery_urls(doc,final)) if ctx.enabled('main_image') or ctx.enabled('additional_images') or ctx.enabled('detail_page') else []
                prefetch(ctx,urls,cache)
                if ctx.enabled('main_image') or ctx.enabled('additional_images'):
                    main,extras,warning=gallery(ctx,urls,code,cache)
                    if warning:ctx.log(warning,'WARNING')
                    if ctx.enabled('main_image'):record['main_image']=main or ''
                    if ctx.enabled('additional_images'):record['additional_images']=','.join(extras)
                if ctx.enabled('detail_page'):record['detail_page']=detail(ctx,doc,urls,cache)
                ctx.emit_result(record);emitted.add(code)
            except Exception as exc:
                message=url+': '+str(exc);ctx.fail_item(message);failures.append(message)
        if not emitted and not failures:raise ValueError('정확한 품번/지정 색상 결과 없음: '+raw)
    except Exception as exc:
        if not failures:ctx.fail_item(str(exc))
        raise
    if failures:raise RuntimeError('일부 색상 미완료: '+' / '.join(failures))
