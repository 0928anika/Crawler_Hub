PORTAL_API_VERSION = 1
"""Palm Springs official Naver store. Clean body photos and remote crop URLs only."""
import hashlib, html, io, json, re, time, base64, os, subprocess, tempfile, sys, math
from pathlib import Path
from contextlib import contextmanager
from urllib.request import build_opener
from urllib.parse import urlsplit, unquote, urlencode, urljoin, parse_qs
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from naver_brand_search import search_results
from PIL import Image, ImageChops, ImageOps
from crawler_rules import check_public_image
from local_images import wing_image_url_allowed
SITE='https://brand.naver.com'
STORE='palmsprings_'
CHANNEL_UID='2zzSqBx7eUOc9TIlYvKFC'
CROP_ENDPOINT='https://wsrv.nl/'
IMAGE_HOST='images.sejungglobal.com'

def money(value):
    if isinstance(value,bool):return None
    try:
        number=float(value)
        return int(number) if number>0 and number.is_integer() else None
    except (ValueError,TypeError,OverflowError):return None


def parse_basic_information(markup):
    doc=BeautifulSoup(markup,'html.parser');result={}
    heading=doc.find(lambda node:node.name in ('strong','h2','h3','h4') and node.get_text(strip=True)=='상품정보')
    if heading:
        area=heading.parent
        for _ in range(5):
            listing=area.find('ul',recursive=False)
            if listing:
                for row in listing.find_all('li',recursive=False):
                    cells=row.find_all(['div','span'],recursive=False)
                    if len(cells)<2:continue
                    key=cells[0].get_text(' ',strip=True)
                    for button in cells[1].select('button,svg'):button.decompose()
                    value=cells[1].get_text(' ',strip=True)
                    if key and len(key)<80 and value:result.setdefault(key,value)
                break
            if area.parent is None:break
            area=area.parent
    for table in doc.select('table'):
        declared=[cell.get_text(' ',strip=True) for cell in table.select('th')]
        if not any(key in ('상품번호','상품상태','제조사','브랜드','모델명','원산지','제품소재') for key in declared):continue
        for row in table.select('tr'):
            cells=row.find_all(['th','td'],recursive=False)
            for index in range(0,len(cells)-1,2):
                key=cells[index].get_text(' ',strip=True);value=cells[index+1].get_text(' ',strip=True)
                if key and len(key)<80 and value:result.setdefault(key,value)
    return result


def read_basic_information(page,product,ctx=None):
    heading=page.get_by_text('상품정보',exact=True)
    try:
        if heading.count():heading.first.scroll_into_view_if_needed(timeout=3000)
        expand=page.get_by_role('button',name='상품정보 펼쳐보기',exact=True)
        if expand.count() and expand.first.get_attribute('aria-expanded')!='true':expand.first.click(timeout=3000,no_wait_after=True)
    except Exception as exc:
        if ctx:ctx.log('상품정보 펼치기 지연: 현재 보이는 정보와 고시로 계속 수집 / '+str(exc).splitlines()[0],'WARNING')
    result=parse_basic_information(page.content())
    shopping=product.get('naverShoppingSearchInfo') or {}
    for key,value in [('브랜드',shopping.get('brandName')),('모델명',shopping.get('modelName'))]:
        if value:result.setdefault(key,value)
    return result


def store_slug(value):
    value=str(value or '').strip().rstrip('/')
    if value not in ('palmsprings_','https://brand.naver.com/palmsprings_'):raise ValueError('팜스프링스 네이버 공식스토어만 수집합니다.')
    if re.fullmatch(r'[A-Za-z0-9_-]{2,60}',value):return value.lower()
    parsed=urlsplit(value)
    if parsed.scheme!='https' or parsed.hostname!='brand.naver.com' or parsed.username or parsed.password:
        raise ValueError('스토어 주소는 https://brand.naver.com/스토어ID 형식으로 입력하세요.')
    parts=parsed.path.strip('/').split('/')
    if not parts or not re.fullmatch(r'[A-Za-z0-9_-]{2,60}',parts[0]):raise ValueError('스토어 ID 확인 실패')
    if len(parts)>1 and not (len(parts)==3 and parts[1]=='products' and parts[2].isdigit()):raise ValueError('스토어 주소 형식 확인 필요')
    return parts[0].lower()


def input_identifier(value):
    value=str(value or '').strip()
    if value.startswith(('http://','https://')):
        parsed=urlsplit(value)
        match=re.fullmatch(r'/palmsprings_/products/([1-9][0-9]{5,19})/?',parsed.path)
        if parsed.scheme!='https' or parsed.hostname!='brand.naver.com' or parsed.username or parsed.password or not match:raise ValueError('팜스프링스 네이버 공식 상품 링크가 아닙니다.')
        value=match[1]
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{1,59}',value):raise ValueError('상품번호 또는 영문·숫자 품번을 입력하세요.')
    return value


def exact_model(product,code):
    model=str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip()
    if model:return model.upper()==code.upper()
    return bool(re.search(r'(?<![A-Z0-9])'+re.escape(code)+r'(?![A-Z0-9])',str(product.get('name') or ''),re.I))


def search_url(identifier,page=1):
    # The official "original query" link uses ignoreExp=1 to disable Hangul expansion.
    return SITE+'/'+STORE+'/search?'+urlencode({'q':identifier,'page':page,'ignoreExp':1})


def navigate_search(ctx,page,identifier,url):
    for attempt in range(2):
        ctx.checkpoint();response=page.goto(url,wait_until='domcontentloaded',timeout=30000)
        if response and response.status>=400:raise ValueError('[검색 접근 제한] 네이버 HTTP '+str(response.status)+' / 상품 없음이 아닙니다.')
        page.wait_for_timeout(250);current=urlsplit(page.url)
        if current.hostname!='brand.naver.com' or current.path.rstrip('/')!='/'+STORE+'/search' or parse_qs(current.query).get('q')!=[identifier]:
            raise ValueError('[검색 접근 실패] 공식 품번 검색 주소 불일치 또는 로그인·접근 인증 필요')
        source=page.content()
        state=state_from(source)
        if (state.get('channel') or {}).get('channelUid')!=CHANNEL_UID:raise ValueError('공식 검색 스토어 채널 불일치')
        condition=state.get('keywordSearchCondition') or {}
        effective=str(condition.get('keyword') or '').strip()
        if not effective or effective.casefold()==identifier.casefold():
            state['keywordSearch']=search_results(source,state,identifier,url)
            return state
        if attempt:raise ValueError('[검색어 원문 확인 실패] 네이버가 요청 품번을 다른 검색어로 변환했습니다: '+identifier+' → '+effective)
        ctx.log('네이버 검색어 자동 변환 감지: '+identifier+' → '+effective+' / 입력 품번 그대로 다시 검색합니다.','INFO')
        url=search_url(identifier,int((parse_qs(current.query).get('page') or ['1'])[0]))


def empty_search_query(text):
    match=re.search(r"['‘’\"“”]\s*([^'‘’\"“”]+?)\s*['‘’\"“”]\s*에\s*대한\s*검색\s*결과가\s*없습니다",text)
    return match[1].strip() if match else None


def resolve_numbers(ctx,browser,identifier,page=None):
    if re.fullmatch(r'[1-9][0-9]{5,19}',identifier):return [identifier]
    page=page if page is not None else existing_product_tab(browser);numbers=[];seen=set();total=None
    pending=[search_url(identifier)];visited=set()
    while pending:
        url=pending.pop(0)
        if url in visited:continue
        if len(visited)>=10:raise ValueError('공식 검색 페이지 10개 확인 한도 초과')
        visited.add(url);state=navigate_search(ctx,page,identifier,url)
        search=state.get('keywordSearch') or {};rows=search.get('simpleProducts')
        if isinstance(rows,list) and isinstance(search.get('totalCount'),int) and str(search.get('keyword') or '').upper()==identifier.upper():
            total=search['totalCount']
            for row in rows:
                number=str(row.get('id') or '')
                if number.isdigit():seen.add(number)
                if number.isdigit() and exact_model(row,identifier) and number not in numbers:numbers.append(number)
            if len(seen)>=total:break
            if not rows:raise ValueError('공식 검색 결과의 다음 페이지를 확인하지 못했습니다.')
        else:
            # Naver now leaves the initial inline search state empty on CSR pages.
            # Inspect only cards whose own label contains the exact requested model.
            visible=[];retried_original=False
            for attempt in range(40):
                ctx.checkpoint();text=page.locator('body').inner_text()
                empty_query=empty_search_query(text)
                if empty_query and empty_query.casefold()!=identifier.casefold():
                    if retried_original:raise ValueError('[검색어 원문 확인 실패] 요청 품번이 아닌 검색 결과입니다: '+empty_query)
                    ctx.log('자동 변환된 검색 결과를 제외하고 원래 품번으로 다시 검색합니다: '+identifier,'INFO')
                    navigate_search(ctx,page,identifier,url);retried_original=True;continue
                if empty_query and empty_query.casefold()==identifier.casefold():
                    raise ValueError('[검색 결과 0건] 정상 공식 검색 결과에 품번이 없습니다: '+identifier)
                entries=page.locator('a[href]').evaluate_all("ns=>ns.map(n=>({href:n.href,text:[n.innerText,n.textContent,n.getAttribute('aria-label'),n.getAttribute('title'),...Array.from(n.querySelectorAll('img'),im=>im.getAttribute('alt')),n.closest('li')?.innerText].filter(Boolean).join(' ')}))")
                visible=matching_search_cards(entries,identifier)
                if visible:break
                page.wait_for_timeout(250)
            if not visible:raise ValueError('[검색 결과 미로딩/정확한 품번 미확인] 상품 없음으로 판정하지 않습니다: '+identifier)
            for number in visible:
                seen.add(number)
                if number not in numbers:numbers.append(number)
        if len(numbers)>80:raise ValueError('정확한 품번 검색 후보 80개 확인 한도 초과')
        for href in page.locator('a[href]').evaluate_all('ns=>ns.map(n=>n.href)'):
            target=urlsplit(href);query=parse_qs(target.query)
            page_number=(query.get('page') or [''])[0]
            if target.hostname=='brand.naver.com' and target.path.rstrip('/')=='/'+STORE+'/search' and query.get('q')==[identifier] and re.fullmatch(r'[1-9][0-9]*',page_number):
                next_url=search_url(identifier,int(page_number))
                if next_url not in visited and next_url not in pending:pending.append(next_url)
        if total is not None and len(seen)<total and not pending:raise ValueError('공식 검색 결과의 다음 페이지를 확인하지 못했습니다.')
    if not numbers:
        if total==0:raise ValueError('[검색 결과 0건] 정상 공식 검색 결과에 품번이 없습니다: '+identifier)
        raise ValueError('[정확한 품번 불일치] 검색 '+str(total)+'건에서 공식 모델명·상품명 일치 상품 없음: '+identifier)
    return numbers


def matching_search_cards(entries,identifier):
    found=[]
    for entry in entries:
        if not isinstance(entry,dict):continue
        if not re.search(r'(?<![A-Z0-9])'+re.escape(identifier)+r'(?![A-Z0-9])',entry.get('text',''),re.I):continue
        parsed=urlsplit(entry.get('href',''));match=re.fullmatch('/'+STORE+r'/products/([0-9]+)/?',parsed.path)
        if parsed.scheme=='https' and parsed.hostname=='brand.naver.com' and not parsed.username and not parsed.password and match and match[1] not in found:found.append(match[1])
    return found


def state_from(source):
    for script in BeautifulSoup(source,'html.parser').find_all('script'):
        text=script.get_text();match=re.search(r'window\.__PRELOADED_STATE__\s*=\s*',text)
        if not match: continue
        raw=re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b',lambda m:'null' if m[0]=='undefined' else m[0],text[match.end():])
        state=json.JSONDecoder().raw_decode(raw)[0]
        store=(state.get('channel') or {}).get('brandUrl') or (state.get('channel') or {}).get('url')
        if store and str(store).lower()!=STORE.lower(): raise ValueError('지정 스토어와 응답 불일치')
        for key in ('product','simpleProductForDetailPage'):
            value=state.get(key)
            if isinstance(value,dict) and not value.get('id'):
                candidates=[v for v in value.values() if isinstance(v,dict) and v.get('id')]
                if len(candidates)==1:state[key]=candidates[0]
        return state
    return {}


def verify_product(product,number):
    if str(product.get('id') or '')!=number: raise ValueError('요청한 상품번호와 상세 응답 불일치')
    if (product.get('channel') or {}).get('channelUid')!=CHANNEL_UID:raise ValueError('팜스프링스 공식 판매자 채널 불일치')
    if not str(product.get('name') or '').strip(): raise ValueError('상품명 없음: 접근/상품 응답 확인 필요')


def color_value(label):
    label=str(label).strip()
    for pattern,ni,ci in ((r'^(.+?)\s*\(\s*([A-Za-z0-9]{1,4})\s*\)$',1,2),
                          (r'^([A-Za-z0-9]{1,4})\s*\(\s*([^()]+)\s*\)$',2,1),
                          (r'^\(?([A-Za-z0-9]{1,4})\)?\s*[_ /-]?\s*([가-힣].*)$',2,1)):
        match=re.fullmatch(pattern,label)
        if match:return dict(color_name=match[ni].strip(),color_code=match[ci].upper())
    if re.fullmatch(r'[A-Z]{2,3}|[0-9]{2,3}',label):return dict(color_name='',color_code=label)
    return dict(color_code='',color_name=label)


def notice_value(product,key):
    value=((product.get('productInfoProvidedNoticeView') or {}).get('basic') or {}).get(key)
    if not isinstance(value,str):return ''
    value=value.strip()
    if not value or value in ('-', '--', '상세정보 확인') or re.search(r'상세.*(?:참조|참고|확인)|이미지.*참조',value):return ''
    return value


def option_palette(product):
    groups=product.get('options') or []
    colorpos=next((i+1 for i,g in enumerate(groups) if str(g.get('groupName','')).strip().casefold() in ('색상','컬러','color','colour')),None)
    sizepos=next((i+1 for i,g in enumerate(groups) if str(g.get('groupName','')).strip().casefold() in ('사이즈','size')),None)
    rows=product.get('optionCombinations') or [];colors={};deltas=[]
    if rows:
        if any(i+1 not in (colorpos,sizepos) for i in range(len(groups))): raise ValueError('색상/사이즈 외 복합 옵션: 구조 확인 필요')
        fixed=notice_value(product,'색상')
        for row in rows:
            label=str(row.get('optionName'+str(colorpos)) or '').strip() if colorpos else fixed
            if not label: raise ValueError('공식 색상 옵션/고시 색상 미확인')
            color=colors.setdefault(label,dict(color_value(label),size=[]))
            size=str(row.get('optionName'+str(sizepos)) or '').strip() if sizepos else ''
            if size and size not in color['size']:color['size'].append(size)
            deltas.append(row.get('price'))
    else:
        standards=product.get('optionStandards') or []
        labels=list(dict.fromkeys(str(o.get('optionName') or '').strip() for o in standards if str(o.get('optionGroupName','')).strip().casefold() in ('색상','컬러','color','colour')))
        sizes=list(dict.fromkeys(str(o.get('optionName') or '').strip() for o in standards if str(o.get('optionGroupName','')).strip().casefold() in ('사이즈','size')))
        labels=[v for v in labels if v];sizes=[v for v in sizes if v]
        scope='색상별 옵션'
        if not labels:
            fixed=notice_value(product,'색상')
            if not fixed:
                if not groups and not standards:
                    return [dict(color_name='',color_code='',size='',size_scope='선택 옵션·고시 색상 없음: 색상과 사이즈 공백 보존')],[]
                raise ValueError('공식 색상 옵션/고시 색상 미확인: 실제 색상 원문이 필요합니다.')
            labels=[fixed];scope='상품고시 색상·치수 (선택 옵션 없음)'
            if not sizes:
                declared=notice_value(product,'치수')
                if declared:sizes=[declared]
        elif len(labels)>1 and len(sizes)>1:
            scope='상품 전체 옵션 목록 · 색상별 사이즈 조합 미확인'
        colors={label:dict(color_value(label),size=sizes,size_scope=scope) for label in labels}
    return [dict(v,size=','.join(v['size'])) for v in colors.values()],deltas


def selected_price(ctx,product,deltas):
    base=money(product.get('discountedSalePrice')) or money((product.get('benefitsView') or {}).get('discountedSalePrice')) or money(product.get('salePrice'))
    if deltas and all(isinstance(v,(int,float)) and not isinstance(v,bool) for v in deltas) and len(set(deltas))==1 and base:
        return money(base+deltas[0])
    if base:ctx.log('상품 표시 판매가 사용. 색상별 추가금 조합 미확인 시 추가금은 합산하지 않습니다.','WARNING')
    return base


def selected_regular_price(product):
    # Verified against the product header's <del> labelled '할인 전 가격'.
    # salePrice is the independently supplied before-discount amount; do not
    # reverse-calculate it from the percentage or copy a non-discounted price.
    original=money(product.get('salePrice'))
    selling=money(product.get('discountedSalePrice')) or money((product.get('benefitsView') or {}).get('discountedSalePrice'))
    return original if original and selling and original>selling else None


def existing_chrome_profile():
    if sys.platform=='win32':return Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'Google/Chrome/User Data'
    if sys.platform=='darwin':return Path.home()/'Library/Application Support/Google/Chrome'
    return Path.home()/'.config/google-chrome'


def chrome_endpoint_once(profile):
    # Only Chrome's documented opt-in discovery file. Never copy cookies/profiles.
    try:
        lines=(profile/'DevToolsActivePort').read_text('utf-8').splitlines()
        port=int(lines[0]);path=lines[1].strip()
        if not 1<=port<=65535 or not re.fullmatch(r'/devtools/browser/[A-Za-z0-9-]+',path):return None
        return 'ws://127.0.0.1:'+str(port)+path
    except (OSError,ValueError,IndexError):return None


def chrome_endpoint(profile):
    for attempt in range(3):
        endpoint=chrome_endpoint_once(profile)
        if endpoint:return endpoint
        if attempt<2:time.sleep(.15)
    return None


@contextmanager
def naver_browser_session(ctx):
    from playwright.sync_api import sync_playwright
    ctx.checkpoint();endpoint=chrome_endpoint(existing_chrome_profile())
    if not endpoint:
        raise RuntimeError('[기존 Chrome 연결 설정 필요] 새 창은 열지 않습니다. 로그인한 Chrome에서 chrome://inspect/#remote-debugging 연결 허용을 켠 뒤 실행하세요.')
    ctx.stage('로그인한 기존 Chrome 연결 · Chrome에 연결 허용 창이 뜨면 직접 허용하세요')
    with sync_playwright() as runtime:
        import inspect
        kwargs={'timeout':getattr(ctx,'connection_timeout',300000)}
        if 'no_defaults' in inspect.signature(runtime.chromium.connect_over_cdp).parameters:kwargs['no_defaults']=True
        browser=runtime.chromium.connect_over_cdp(endpoint,**kwargs)
        session=browser.new_browser_cdp_session()
        try:session.send('Browser.setDownloadBehavior',{'behavior':'default'})
        finally:session.detach()
        if not browser.contexts:raise RuntimeError('기존 Chrome 기본 세션을 찾지 못했습니다.')
        browser.contexts[0].set_default_timeout(10000)
        browser.contexts[0].set_default_navigation_timeout(30000)
        ctx.log('기존 Chrome 로그인 세션에 연결했습니다. 새 브라우저/프로필을 만들지 않습니다.','SUCCESS')
        try:yield browser.contexts[0]
        finally:ctx.log('수집 연결만 해제했습니다. 기존 Chrome과 로그인 세션은 유지합니다.','INFO')


def wait_access(ctx,page,number,status,captured,timeout=180):
    if status in (404,410):raise ValueError('[상품 페이지 없음] HTTP '+str(status)+' / '+number)
    if status is not None and status>=400 and status not in (401,403,429):raise ValueError('네이버 페이지 응답 오류: '+str(status))
    deadline=time.monotonic()+timeout;announced=False;login_seen=False;login_announced=False;resumed=False
    while time.monotonic()<deadline:
        ctx.checkpoint()
        if page.is_closed():raise ValueError('[수집창 닫힘] 로그인 중에는 수집용 크롬 창을 유지해주세요. 다시 실행하면 같은 프로필을 사용합니다.')
        try:
            parsed=urlsplit(page.url)
            if parsed.hostname in ('nid.naver.com','nid.naver.net'):
                login_seen=True
                if not login_announced:
                    ctx.stage('네이버 로그인 대기 · 수집용 크롬에서 직접 로그인하세요 (최대 3분)')
                    ctx.log('네이버가 로그인을 요구했습니다. 직접 로그인한 뒤 같은 창을 유지하면 원래 상품으로 복귀합니다.','WARNING');login_announced=True;announced=True
            elif login_seen and not resumed and (parsed.hostname in ('naver.com','www.naver.com') or parsed.hostname=='brand.naver.com' and parsed.path.rstrip('/')=='/'+STORE):
                ctx.stage('로그인 후 원래 상품으로 복귀: '+number)
                captured.clear();page.goto(SITE+'/'+STORE+'/products/'+number,wait_until='domcontentloaded',timeout=30000)
                resumed=True;continue
            on_product=parsed.hostname=='brand.naver.com' and parsed.path.lower().rstrip('/')=='/'+STORE+'/products/'+number
            if on_product or (captured.get('product') or {}).get('name'):
                state=state_from(page.content()) if on_product else {}
                product=next((v for v in (captured.get('product'),state.get('product'),state.get('simpleProductForDetailPage')) if isinstance(v,dict) and str(v.get('id') or '')==number),{})
                if str(product.get('id') or '')==number and product.get('name'):
                    captured.pop('error',None);return state
        except (ValueError,json.JSONDecodeError):
            raise
        except Exception:
            # Page may be navigating while the user completes verification.
            pass
        if not announced:
            ctx.stage('수집용 크롬에서 접속 확인 대기 · 로그인/인증 또는 상품 새로고침 후 자동 계속 (최대 3분)')
            ctx.log('열린 수집용 크롬에서 상품을 정상으로 열어주세요. 접속 제한을 상품 없음으로 처리하지 않습니다. 같은 창은 다음 상품에도 유지됩니다.','WARNING');announced=True
        page.wait_for_timeout(250)
    try:where=urlsplit(page.url);where=(where.hostname or '')+where.path
    except Exception:where='확인 불가'
    raise ValueError('[접속 확인 시간 초과] 수집용 크롬에서 상품을 정상으로 연 뒤 다시 실행하세요. 창과 세션은 유지됩니다. / 현재 탭: '+where+' / 상품 응답 '+('있음' if captured.get('product') else '없음'))


def parse_notice_markup(markup):
    doc=BeautifulSoup(markup,'html.parser');rows=[]
    for tr in doc.select('tr'):
        cells=tr.find_all(['th','td'],recursive=False)
        if len(cells)>=2:rows.append((cells[0].get_text(' ',strip=True),cells[1].get_text(' ',strip=True)))
    for li in doc.select('li'):
        children=li.find_all(recursive=False)
        if len(children)>=2:rows.append((children[0].get_text(' ',strip=True),children[1].get_text(' ',strip=True)))
    for dt in doc.select('dt'):
        dd=dt.find_next_sibling('dd')
        if dd:rows.append((dt.get_text(' ',strip=True),dd.get_text(' ',strip=True)))
    result={}
    for key,value in rows:
        if key=='재화등의 배송방법에 관한 정보':continue
        if key and value and len(key)<80 and key not in result:result[key]=value
    return result


def enrich_notice(ctx,page,product):
    if notice_value(product,'색상') and not ctx.enabled('detail_page'):return
    has_color=any(str(o.get('optionGroupName','')).strip().casefold() in ('색상','컬러','color','colour') and str(o.get('optionName') or '').strip() for o in product.get('optionStandards') or [])
    if not ctx.enabled('detail_page') and has_color:return
    ctx.checkpoint()
    product['productBasicInfo']=read_basic_information(page,product,ctx)
    button=page.get_by_role('button',name='상품정보제공고시 보기',exact=True)
    if not button.count():return
    dialog=None
    try:
        button.click(timeout=7000)
        dialog=page.locator('[role="dialog"]').filter(has_text=re.compile(r'상품정보\s*제공고시')).last
        dialog.wait_for(state='visible',timeout=7000)
        basic=parse_notice_markup(dialog.evaluate('(el)=>el.outerHTML'))
        if basic:product['productInfoProvidedNoticeView']={'basic':basic}
    except Exception as exc:
        ctx.log('상품고시 추가 로딩 미완료: '+str(exc).splitlines()[0],'WARNING')
    finally:
        if dialog is not None:
            try:
                close=dialog.get_by_role('button',name='닫기',exact=True)
                if close.count():close.click(timeout=3000)
            except Exception:pass
        ctx.checkpoint()


STORE_TAB_HOSTS=('brand.naver.com','m.brand.naver.com')
TAB_WAIT=3.0  # 탭을 막 연 직후 연결 목록 갱신을 기다리는 시간(초). 그래도 없으면 새 탭을 엶


def is_store_tab(url):
    parsed=urlsplit(str(url or ''));path=parsed.path.lower().rstrip('/')
    return parsed.hostname in STORE_TAB_HOSTS and (path=='/'+STORE or path.startswith('/'+STORE+'/'))


def connected_pages(browser):
    """연결된 크롬의 모든 세션(창 묶음) 탭. 기본 세션 탭이 먼저."""
    pages=list(browser.pages)
    try:
        owner=browser.browser
        for context in (owner.contexts if owner else []):
            if context is browser:continue
            for page in context.pages:
                if page not in pages:pages.append(page)
    except Exception:pass
    return pages


def describe_tabs(pages):
    seen=[]
    for page in pages:
        try:parsed=urlsplit(page.url)
        except Exception:continue
        if parsed.scheme in ('chrome-extension','devtools'):continue
        label=(parsed.hostname or parsed.scheme or '?')+parsed.path[:40]
        if label not in seen:seen.append(label)
    return ', '.join(seen[:8]) or '없음'


def existing_product_tab(browser,wait=None,ctx=None,open_new=True):
    deadline=time.monotonic()+(TAB_WAIT if wait is None else wait)
    while True:
        pages=connected_pages(browser)
        for page in pages:
            if is_store_tab(page.url):return page
        for page in pages:
            if page.url in ('about:blank','chrome://newtab/','chrome://newtab','chrome://new-tab-page/') or page.url.startswith('chrome://inspect/#remote-debugging'):return page
        if time.monotonic()>=deadline:break
        time.sleep(0.5)
    seen=describe_tabs(connected_pages(browser))
    if open_new:
        # 열어둔 스토어 탭이 연결 목록에 안 보여도(다른 창 묶음·잠든 탭 등) 수집이 멈추지 않게,
        # 연결된 크롬에 수집용 새 탭을 하나 열어 스토어로 이동. 사용자가 쓰던 다른 사이트 탭은 건드리지 않음.
        try:
            page=browser.new_page()
            page.goto(SITE+'/'+STORE,wait_until='domcontentloaded',timeout=30000)
            if ctx:ctx.log('스토어 탭을 찾지 못해 연결된 크롬에 수집용 새 탭을 열었습니다. (크롤러가 본 탭: '+seen+')','WARNING')
            return page
        except Exception as exc:
            seen+=' / 새 탭 열기 실패: '+str(exc).splitlines()[0][:120]
    raise ValueError('[상품 탭 필요] 연결된 크롬에서 brand.naver.com/'+STORE+' 탭을 찾지 못했습니다. 허용 버튼을 누른 그 크롬 창에서 스토어 페이지를 열어두세요(시크릿 창·다른 크롬 프로필 제외). / 크롤러가 본 탭: '+seen)


@contextmanager
def background_store_tab(ctx,browser):
    page=existing_product_tab(browser,ctx=ctx);session=None
    try:
        try:
            session=(browser if page in browser.pages else page.context).new_cdp_session(page)
            # no_defaults preserves the user's Chrome settings, but also skips
            # Playwright's focus emulation. Hidden tabs otherwise pause rAF and
            # delay Naver's lazy content and locator actionability checks.
            session.send('Emulation.setFocusEmulationEnabled',{'enabled':True})
            session.send('Page.setWebLifecycleState',{'state':'active'})
        except Exception as exc:
            raise ValueError('[백그라운드 수집 설정 실패] 스토어 탭 활성 상태를 설정하지 못했습니다: '+str(exc)) from exc
        ctx.log('스토어 탭 백그라운드 수집 활성화 · 다른 탭이나 프로그램에서 작업할 수 있습니다.','INFO')
        yield page
    finally:
        if session is not None:
            try:session.send('Emulation.setFocusEmulationEnabled',{'enabled':False})
            except Exception:pass
            try:session.detach()
            except Exception:pass


def content_html(value):
    if isinstance(value,str):return value if re.search(r'<(?:div|p|img|table|section|html)\b',value,re.I) else ''
    if not isinstance(value,dict):return ''
    for key in ('renderContent','detailContent','productDetailContent','content'):
        result=content_html(value.get(key))
        if result:return result
    return ''


def read_product_page(ctx,browser,number,page=None):
    url=SITE+'/'+STORE+'/products/'+number
    needs_body=any(ctx.enabled(k) for k in ('detail_page','main_image','additional_images'))
    captured={}
    page=page if page is not None else existing_product_tab(browser)
    def receive(request):
        response=request.response()
        if response is None:return
        parsed=urlsplit(response.url)
        if parsed.hostname!='brand.naver.com':return
        # 네이버가 상품 API 경로를 바꿔도(/n/v2 → /i/v2, channels 없는 경로) 상품번호로 받음
        match=re.fullmatch(r'/[a-z]+/v[0-9]+/(?:channels/([^/]+)/)?products/([0-9]+)(/contents(?:/.*)?)?',parsed.path)
        if not match or match[2]!=number:return
        key='contents' if match[3] else 'product'
        if key=='contents' and not needs_body:return
        if response.status!=200:captured['error']='네이버 상품 응답 HTTP '+str(response.status);return
        try:
            raw=response.body()
            if len(raw)>8000000:raise ValueError('네이버 응답 크기 초과')
            data=json.loads(raw)
            if key=='product' and match[1] and (data.get('channel') or {}).get('channelUid')!=match[1]:raise ValueError('상품 응답 채널 불일치')
            if key=='product' and str(data.get('id') or '')!=number:return
            captured[key]=data
        except Exception as exc:captured['error']=str(exc)
    page.on('requestfinished',receive)
    try:
        ctx.stage('네이버 스토어 상품번호 직접 조회: '+number)
        ctx.checkpoint();response=None
        if page.url.split('?')[0].rstrip('/').lower()!=url.lower():response=page.goto(url,wait_until='domcontentloaded',timeout=30000)
        else:
            initial=state_from(page.content())
            candidate=initial.get('product') or initial.get('simpleProductForDetailPage') or {}
            if not (str(candidate.get('id') or '')==number and (candidate.get('optionCombinations') or candidate.get('optionStandards'))):response=page.reload(wait_until='domcontentloaded',timeout=30000)
        ctx.checkpoint();status=response.status if response else 200
        current_source=page.content()
        if '현재 판매중지된 상품' in BeautifulSoup(current_source,'html.parser').get_text(' ',strip=True):
            initial=state_from(current_source)
            stopped=initial.get('simpleProductForDetailPage') or {}
            verify_product(stopped,number)
            stopped['_sourceUnavailable']='판매중지: 공홈에서 상세 본문 미제공'
            stopped['productBasicInfo']=read_basic_information(page,stopped,ctx)
            ctx.log('판매중지 상품: 공개된 기본 정보만 수집하며 상세 미제공을 표시합니다.','WARNING')
            return stopped,'',url
        state=wait_access(ctx,page,number,status,captured)
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            ctx.checkpoint()
            if captured.get('error'):raise ValueError(captured['error'])
            state=state_from(page.content())
            if captured.get('product'):break
            candidate=state.get('product') or state.get('simpleProductForDetailPage') or {}
            if candidate.get('optionCombinations') or candidate.get('optionStandards'):captured['product']=candidate;break
            page.wait_for_timeout(100)
        product=next((v for v in (captured.get('product'),state.get('product'),state.get('simpleProductForDetailPage')) if isinstance(v,dict) and str(v.get('id') or '')==number),{})
        verify_product(product,number)
        source=''
        if needs_body:
            for _ in range(25):
                ctx.checkpoint()
                if captured.get('error'):raise ValueError(captured['error'])
                source=content_html(captured.get('contents')) or content_html(product)
                if source:break
                area=page.locator('.se-main-container').first
                if area.count():source=area.evaluate('(el)=>el.outerHTML');break
                expand=page.get_by_role('button',name=re.compile(r'^상세(?:정보|설명).*펼쳐보기$'))
                if expand.count():
                    try:expand.first.click(timeout=1500)
                    except Exception:pass
                page.mouse.wheel(0,800);page.wait_for_timeout(250)
            if not source:raise ValueError('[상세 본문 미로딩] 사은품 없는 상품컷과 본문 원본을 확인하지 못했습니다.')
        enrich_notice(ctx,page,product)
        return product,source,url
    finally:page.remove_listener('requestfinished',receive)


def collect_browser_items(ctx,browser,identifier):
    with background_store_tab(ctx,browser) as page:
        numbers=resolve_numbers(ctx,browser,identifier,page=page);items=[]
        for number in numbers:
            product,source,url=read_product_page(ctx,browser,number,page=page)
            if not identifier.isdigit() and not exact_model(product,identifier):continue
            keys=('id','name','channel','category','naverShoppingSearchInfo','optionStandards','options','optionCombinations','productImages','representativeImageUrl','optionalImageUrls','salePrice','discountedSalePrice','benefitsView','productInfoProvidedNoticeView','productBasicInfo','optionUsable','_sourceUnavailable')
            product={k:product[k] for k in keys if k in product}
            ctx.log('공식 상품 데이터 확인: '+number+' / '+str(product.get('name') or '')+' / 옵션 '+str(len(product.get('optionCombinations') or []))+'개 / 본문 '+str(len(source))+'자','INFO')
            items.append({'product':product,'source':source})
        if not items:raise ValueError('스토어 검색 결과에서 정확한 품번 미확인: '+identifier)
        return items


def broker_folder():
    home=Path(os.environ.get('CRAWLER_HUB_HOME') or (Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'CrawlerHub'))
    return home/'browser-profiles/palmsprings_naver_official/existing-connection'


def broker_version():return 'palmsprings-'+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]


def compatible_broker_versions():return {broker_version()}


def broker_info():
    try:
        data=json.loads((broker_folder()/'connection.json').read_text('utf-8'))
        if not isinstance(data.get('port'),int) or not 1<=data['port']<=65535 or not re.fullmatch(r'[A-Za-z0-9_-]{24,100}',data.get('token','')):return None
        return data
    except (OSError,ValueError,TypeError):return None


def broker_request(info,path,payload=None,timeout=5):
    from urllib.request import Request,ProxyHandler
    url='http://127.0.0.1:'+str(info['port'])+path
    data=json.dumps(payload).encode('utf-8') if payload is not None else None
    req=Request(url,data=data,headers={'X-Crawler-Connection':info['token'],'Content-Type':'application/json'})
    with build_opener(ProxyHandler({})).open(req,timeout=timeout) as response:
        raw=response.read(10000000)
    return json.loads(raw)


def broker_alive(info):
    pid=info.get('pid')
    if not isinstance(pid,int) or pid<=0:return False
    try:
        if os.name=='nt':
            import ctypes
            kernel=ctypes.windll.kernel32;kernel.OpenProcess.restype=ctypes.c_void_p
            handle=kernel.OpenProcess(0x1000,False,pid)
            if not handle:return False
            try:
                code=ctypes.c_ulong()
                return bool(kernel.GetExitCodeProcess(ctypes.c_void_p(handle),ctypes.byref(code))) and code.value==259
            finally:kernel.CloseHandle(ctypes.c_void_p(handle))
        os.kill(pid,0);return True
    except (OSError,ValueError):return False


def ensure_broker(ctx):
    folder=broker_folder();folder.mkdir(parents=True,exist_ok=True);version=broker_version();info=broker_info();launched_at=None
    if info and info.get('ready'):
        try:
            health=broker_request(info,'/health')
            if health.get('ok') and health.get('version') in compatible_broker_versions():return info
            broker_request(info,'/stop',{},timeout=5)
        except Exception:
            if info.get('version') in compatible_broker_versions() and broker_alive(info):
                raise ValueError('기존 Chrome 수집 연결이 응답 대기 중입니다. 잠시 후 재시도하세요. 중복 연결은 만들지 않습니다.')
    pending=bool(info and not info.get('ready') and not info.get('error') and info.get('version') in compatible_broker_versions() and broker_alive(info))
    if not pending:
        lock=folder/'starting.lock'
        try:
            handle=os.open(str(lock),os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.close(handle)
        except FileExistsError:
            if time.time()-lock.stat().st_mtime>350:lock.unlink(missing_ok=True);raise ValueError('이전 연결 시작 대기가 만료됐습니다. 다시 실행하세요.')
        else:
            try:
                launched_at=time.time()
                flags=getattr(subprocess,'DETACHED_PROCESS',0)|getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0)
                env=dict(os.environ);sdk_dir=str(Path(sys.modules['crawler_rules'].__file__).resolve().parent);env['PYTHONPATH']=sdk_dir+(os.pathsep+env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
                subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'--existing-chrome-broker'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags,start_new_session=os.name!='nt',env=env)
            finally:lock.unlink(missing_ok=True)
    ctx.stage('기존 Chrome 연결 승인 대기 · 허용 후 다음 품번에도 같은 연결을 유지합니다')
    deadline=time.monotonic()+330
    while time.monotonic()<deadline:
        ctx.checkpoint();info=broker_info()
        if info and info.get('version') in compatible_broker_versions() and (launched_at is None or info.get('started',0)>=launched_at):
            if info.get('error'):raise ValueError('기존 Chrome 연결 실패: '+info['error'])
            if info.get('ready'):
                try:
                    if broker_request(info,'/health').get('ok'):return info
                except Exception:pass
        time.sleep(.2)
    raise ValueError('Chrome 연결 승인 대기 시간이 지났습니다. 연결 허용 창을 확인해주세요. 새 Chrome 창은 열지 않습니다.')


def broker_collect(ctx,number):
    from concurrent.futures import ThreadPoolExecutor
    info=ensure_broker(ctx);ctx.stage('연결된 기존 Chrome에서 상품 수집: '+number)
    payload={'store':STORE,'number':number,'fields':[k for k in ('detail_page','main_image','additional_images','size','price') if ctx.enabled(k)]}
    pool=ThreadPoolExecutor(max_workers=1);future=pool.submit(broker_request,info,'/collect',payload,240)
    try:
        while not future.done():ctx.checkpoint();time.sleep(.15)
        result=future.result()
    finally:pool.shutdown(wait=False,cancel_futures=True)
    for event in result.get('logs',[]):ctx.log(event['message'],event.get('level','INFO'))
    if not result.get('ok'):raise ValueError(result.get('error') or '기존 Chrome 상품 수집 실패')
    return result['items']


def run_existing_chrome_broker():
    global STORE
    import secrets
    from http.server import BaseHTTPRequestHandler,HTTPServer
    folder=broker_folder();folder.mkdir(parents=True,exist_ok=True)
    token=secrets.token_urlsafe(32);version=broker_version();started=time.time()
    class Control:
        fields=set();logs=[];connection_timeout=0
        def checkpoint(self):pass
        def enabled(self,key):return key in self.fields
        def stage(self,message):pass
        def log(self,message,level='INFO'):self.logs.append({'message':str(message),'level':level})
    control=Control()
    class Handler(BaseHTTPRequestHandler):
        browser=None;stop=False
        def log_message(self,*args):pass
        def send_json(self,value,status=200):
            data=json.dumps(value,ensure_ascii=False).encode('utf-8');self.send_response(status);self.send_header('Content-Type','application/json;charset=utf-8');self.send_header('Content-Length',str(len(data)));self.end_headers()
            try:self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError):pass
        def authorized(self):return self.headers.get('X-Crawler-Connection')==token and self.headers.get('Host')=='127.0.0.1:'+str(self.server.server_port)
        def do_GET(self):
            if not self.authorized():return self.send_json({'error':'접근 불가'},403)
            if self.path=='/health':return self.send_json({'ok':bool(Handler.browser and Handler.browser.browser and Handler.browser.browser.is_connected()),'version':version})
            self.send_json({'error':'잘못된 요청'},404)
        def do_POST(self):
            global STORE
            if not self.authorized():return self.send_json({'error':'접근 불가'},403)
            if self.path=='/stop':
                length=int(self.headers.get('Content-Length','0'))
                if not 0<=length<10000:return self.send_json({'error':'잘못된 요청 크기'},400)
                self.rfile.read(length);Handler.stop=True;return self.send_json({'ok':True})
            if self.path!='/collect':return self.send_json({'error':'잘못된 요청'},404)
            control.logs=[]
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<10000:raise ValueError('잘못된 요청 크기')
                data=json.loads(self.rfile.read(length));STORE=store_slug(data.get('store'));identifier=input_identifier(data.get('number',''));control.fields=set(data.get('fields') or [])
                items=collect_browser_items(control,Handler.browser,identifier)
                return self.send_json({'ok':True,'items':items,'logs':control.logs})
            except Exception as exc:return self.send_json({'ok':False,'error':str(exc),'logs':control.logs})
    server=HTTPServer(('127.0.0.1',0),Handler);server.timeout=30
    info={'port':server.server_port,'token':token,'version':version,'started':started,'pid':os.getpid(),'ready':False}
    def save():
        path=folder/'connection.json';temp=path.with_suffix('.tmp');temp.write_text(json.dumps(info),encoding='utf-8');temp.replace(path)
    save()
    try:
        with naver_browser_session(control) as browser:
            Handler.browser=browser;info['ready']=True;save()
            while not Handler.stop:server.handle_request()
    except Exception as exc:info.update(ready=False,error=str(exc));save()
    finally:server.server_close()


GIFT_TEXT=re.compile(r'사은품|증정|freegift|구매시.{0,15}마스크',re.I)


def product_model(product):
    model=str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip().upper()
    if not re.fullmatch(r'[A-Z0-9_-]{3,40}',model):
        raise ValueError('공식 모델명 확인 실패: 이미지와 품번을 대조할 수 없습니다.')
    return model


def product_name(value,model):
    value=re.sub(r'\[팜스프링스\]|PALMSPRINGS|팜스프링스',' ',str(value),flags=re.I)
    value=re.sub(r'(?<![A-Z0-9])'+re.escape(model)+r'(?![A-Z0-9])',' ',value,flags=re.I)
    return re.sub(r'\s+',' ',value).strip(' _-/|')


def body_assets(source,model):
    """Only originals actually declared by this official product. Never guess siblings."""
    found=[];seen=set()
    for node in BeautifulSoup(source or '', 'html.parser').select('img'):
        url=str(node.get('data-original') or node.get('data-src') or node.get('src') or '').strip()
        if url.startswith('//'):url='https:'+url
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.hostname!=IMAGE_HOST or parsed.username or parsed.password or parsed.port not in (None,443):continue
        if unquote(parsed.path)!=parsed.path or '..' in parsed.path.split('/'):continue
        path=parsed.path;role=None
        if path=='/sejung/banner/header/PALMSPRINGS.jpg':role='header'
        elif re.fullmatch('/sejung/PALMSPRINGS/'+re.escape(model)+'/'+re.escape(model)+r'_[A-Za-z0-9_-]+\.(?:jpg|jpeg|png)',path,re.I):role='photo'
        elif path=='/sejung/info/'+model+'_INFO.jpg':role='info'
        elif path=='/sejung/size/'+model+'_S.jpg':role='size'
        if role and url not in seen:found.append((url,role));seen.add(url)
    if not any(role=='photo' for _,role in found):
        raise ValueError('[공식 본문 상품컷 없음] 요청 품번의 개별 상품 사진 원본을 확인하지 못했습니다.')
    return found


def crop_url(source,box,*,square=False):
    parsed=urlsplit(source)
    if parsed.scheme!='https' or parsed.hostname!=IMAGE_HOST or parsed.username or parsed.password or parsed.port not in (None,443) or not parsed.path.startswith('/sejung/') or '..' in unquote(parsed.path).split('/'):
        raise ValueError('공식 상세 원본 이외의 주소는 크롭할 수 없습니다.')
    if len(box)!=4 or any(type(n) is not int for n in box):raise ValueError('크롭 좌표는 정수 4개여야 합니다.')
    left,top,right,bottom=box
    if min(left,top)<0 or right<=left or bottom<=top:raise ValueError('유효하지 않은 크롭 좌표')
    params=dict(url=source)
    if not square or left:params['cx']=left
    if not square or top:params['cy']=top
    params.update(cw=right-left,ch=bottom-top,output='jpg')
    if square:params.update(w=1000,h=1000,fit='contain',cbg='fff')
    return CROP_ENDPOINT+'?'+urlencode(params,safe=':/')+('&precrop' if square else '')


def load_asset(ctx,url,cache):
    if url not in cache:
        result=check_public_image(url,timeout=20,retries=1,max_bytes=32*1024*1024,checkpoint=ctx.checkpoint)
        if result['status']!='accessible':
            label='[URL 크롭 변환 실패]' if url.startswith(CROP_ENDPOINT) else '[공식 원본 이미지 접근 실패]'
            raise ValueError(label+' '+url+' / '+', '.join(result.get('reasons',[])))
        with Image.open(io.BytesIO(result['data'])) as image:
            if image.format not in ('JPEG','PNG','WEBP') or getattr(image,'is_animated',False):raise ValueError('정지 상품 이미지 형식이 아닙니다: '+url)
            result['image']=image.convert('RGB')
        cache[url]=result
    return cache[url]


OCR_SCRIPT=r'''$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1})[0]
function Await($Op,$Type) {$task=$asTask.MakeGenericMethod($Type).Invoke($null,@($Op));$task.Wait();$task.Result}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('ko-KR'))
if($null -eq $engine){throw '한국어 OCR 언어팩을 확인하세요.'}
foreach($ImagePath in $ImagePaths){
try {
    $file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
    $stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $lines=@(foreach($line in $result.Lines){
        $words=@($line.Words)
        if($words.Count){
            $left=($words|ForEach-Object {$_.BoundingRect.X}|Measure-Object -Minimum).Minimum
            $top=($words|ForEach-Object {$_.BoundingRect.Y}|Measure-Object -Minimum).Minimum
            $right=($words|ForEach-Object {$_.BoundingRect.X+$_.BoundingRect.Width}|Measure-Object -Maximum).Maximum
            $bottom=($words|ForEach-Object {$_.BoundingRect.Y+$_.BoundingRect.Height}|Measure-Object -Maximum).Maximum
            @{text=$line.Text;box=@($left,$top,$right,$bottom)}
        }
    })
    @{text=$result.Text;lines=$lines}|ConvertTo-Json -Depth 5 -Compress
} catch {@{error=$_.Exception.Message}|ConvertTo-Json -Compress}
finally {if($bitmap){$bitmap.Dispose();$bitmap=$null};if($stream){$stream.Dispose();$stream=$null}}
}
'''


def recognize(ctx,pictures):
    if not pictures:return []
    owners=[];paths=[]
    with tempfile.TemporaryDirectory(prefix='palmsprings-ocr-') as folder:
        for owner,image in enumerate(pictures):
            scale=min(1,1200/image.width);width=round(image.width*scale)
            scaled=image.resize((width,round(image.height*scale)))
            for y in range(0,scaled.height,2100):
                ctx.checkpoint();path=Path(folder)/(str(len(paths))+'.png')
                scaled.crop((0,y,width,min(y+2300,scaled.height))).save(path)
                paths.append(str(path));owners.append((owner,scale,y))
        manifest=Path(folder)/'tiles.json';manifest.write_text(json.dumps(paths),encoding='utf-8')
        script="$ImagePaths=Get-Content -LiteralPath '"+str(manifest).replace("'","''")+"' -Raw -Encoding UTF8|ConvertFrom-Json\n"+OCR_SCRIPT
        command=base64.b64encode(script.encode('utf-16le')).decode('ascii')
        process=subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',command],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        deadline=time.monotonic()+min(150,25+len(paths)*8)
        try:
            while True:
                ctx.checkpoint()
                if time.monotonic()>deadline:raise ValueError('사은품 영역 OCR 확인 시간 초과')
                try:output,error=process.communicate(timeout=.2);break
                except subprocess.TimeoutExpired:pass
            if process.returncode:raise ValueError('한국어 OCR 실행 실패: '+error[-400:])
        finally:
            if process.poll() is None:process.kill();process.communicate()
    tiles=[json.loads(line) for line in output.splitlines() if line.strip()]
    if len(tiles)!=len(owners):raise ValueError('사은품 검사 OCR 결과 수 불일치')
    results=[dict(text='',lines=[]) for _ in pictures]
    for tile,(owner,scale,y) in zip(tiles,owners):
        if tile.get('error'):raise ValueError('사은품 검사 OCR 실패: '+tile['error'])
        result=results[owner];result['text']+=tile.get('text','')+'\n'
        for line in tile.get('lines') or []:
            x1,y1,x2,y2=line['box']
            result['lines'].append(dict(text=line['text'],box=[x1/scale,(y1+y)/scale,x2/scale,(y2+y)/scale]))
    return results


def orange_bands(image):
    """Detect the full-width orange gift panel, including its narrow side borders."""
    width=min(500,image.width)
    sample=image.resize((width,image.height));pixels=sample.load();flags=[]
    for y in range(sample.height):
        count=sum(r>180 and 70<g<200 and b<130 and r>g*1.2 for r,g,b in (pixels[x,y] for x in range(width)))
        flags.append(count>=width*.08)
    runs=[];start=None;last=None
    for y,on in enumerate(flags+[False]*9):
        if on:
            if start is None:start=y
            last=y
        elif start is not None and y-last>6:
            if last+1-start>=image.width*.12:runs.append((start,last+1))
            start=None
    return runs


def detail_bands(image,ocr):
    gift=[line for line in ocr['lines'] if GIFT_TEXT.search(re.sub(r'\s+','',line['text']))]
    if not gift:
        if GIFT_TEXT.search(re.sub(r'\s+','',ocr['text'])):raise ValueError('사은품 문구 좌표를 확인하지 못했습니다.')
        return [(0,image.height)]
    orange=orange_bands(image);removed=[]
    for line in gift:
        center=(line['box'][1]+line['box'][3])/2
        band=next((b for b in orange if b[0]<=center<=b[1]),None)
        if band is None:raise ValueError('사은품 영역의 안전한 경계를 확인하지 못했습니다. 원본은 출력하지 않습니다.')
        if band not in removed:removed.append(band)
    kept=[(0,image.height)]
    for a,b in sorted(removed):
        a=max(0,a-2);b=min(image.height,b+2)
        kept=[part for start,end in kept for part in ((start,min(end,a)),(max(start,b),end)) if part[1]-part[0]>=40]
    return kept


def photo_box(image,ocr,palette):
    if GIFT_TEXT.search(re.sub(r'\s+','',ocr['text'])):return None
    codes={c['color_code'].upper() for c in palette if c['color_code']}
    labels=[line for line in ocr['lines'] if line['text'].strip().upper() in codes and line['box'][0]<image.width*.2 and line['box'][3]<image.height*.15]
    top=math.ceil(max((line['box'][3]+16 for line in labels),default=0))
    width,height=image.width,image.height-top
    if min(width,height)<500 or max(width,height)/min(width,height)>1.8:return None
    return (0,top,width,image.height)


def verified_crop(ctx,source,box,cache,*,square=True):
    original=load_asset(ctx,source,cache)['image'];left,top,right,bottom=box
    if right>original.width or bottom>original.height:raise ValueError('원본 이미지 밖의 크롭 좌표')
    url=crop_url(source,box,square=square)
    if not wing_image_url_allowed(url,ctx.log):return None
    result=load_asset(ctx,url,cache);actual=result['image']
    expected=original.crop(box)
    if square:
        contained=ImageOps.contain(expected,(1000,1000),Image.Resampling.LANCZOS)
        expected=Image.new('RGB',(1000,1000),'white')
        expected.paste(contained,((1000-contained.width)//2,(1000-contained.height)//2))
    if actual.size!=expected.size:raise ValueError('URL 크롭 응답 크기 불일치: '+url)
    # Verify content as well as dimensions: an upstream service may ignore crop parameters.
    a=actual.resize((48,48));b=expected.resize((48,48))
    diff=ImageChops.difference(a,b)
    from PIL import ImageStat
    if sum(ImageStat.Stat(diff).mean)/3>12:raise ValueError('URL 크롭 응답 내용 불일치: '+url)
    if len(result['data'])>10000000:raise ValueError('크롭 이미지 용량 10MB 초과')
    return url


def collect_assets(ctx,source,model,palette,want_photos,want_detail):
    assets=body_assets(source,model)
    if not want_detail:assets=[pair for pair in assets if pair[1]=='photo']
    cache={}
    ctx.stage('공식 본문 원본 확인: '+str(len(assets))+'장 / 최대 4개 동시 요청')
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(lambda pair:load_asset(ctx,pair[0],cache),assets):ctx.checkpoint()
    ctx.stage('사은품·색상 표기 검사')
    texts=recognize(ctx,[cache[url]['image'] for url,_ in assets]);photos=[];parts=[];requests=[];seen=set()
    for (url,role),ocr in zip(assets,texts):
        ctx.checkpoint();image=cache[url]['image']
        if role=='photo' and want_photos:
            box=photo_box(image,ocr,palette)
            if box is not None:
                digest=hashlib.sha256(cache[url]['data']).hexdigest()
                if digest not in seen:requests.append((url,box,True));seen.add(digest)
            else:ctx.log('매핑 사진 제외: 사은품 문구 또는 개별컷 규격 미달 / '+url,'WARNING')
        if want_detail:
            bands=detail_bands(image,ocr)
            if bands==[(0,image.height)]:parts.append((url,role))
            else:
                ctx.log('상세 사은품 배너 제거: '+url,'SUCCESS')
                for start,end in bands:
                    index=len(requests);requests.append((url,(0,start,image.width,end),False));parts.append((index,role))
    ctx.stage('사은품 없는 URL 크롭 검증: '+str(len(requests))+'장')
    with ThreadPoolExecutor(max_workers=4) as pool:
        converted=list(pool.map(lambda pair:verified_crop(ctx,pair[0],pair[1],cache,square=pair[2]),requests))
    # Detail crop entries refer to their request index; photo entries are all other requests.
    detail_indexes={part for part,role in parts if isinstance(part,int)}
    photos=[url for index,url in enumerate(converted) if url and index not in detail_indexes]
    rendered=[]
    for part,role in parts:
        url=converted[part] if isinstance(part,int) else part
        if url and wing_image_url_allowed(url,ctx.log):rendered.append((url,role))
    if want_photos and not photos:raise ValueError('[사은품 없는 상품컷 없음] 통과한 본문 개별 상품컷이 없습니다. 사은품 원본으로 대체하지 않습니다.')
    if want_detail and not any(role=='photo' for url,role in rendered):raise ValueError('[상세 본문 미수집] 실제 상품 사진이 없는 본문은 출력하지 않습니다.')
    markup='<div>'+''.join('<p><img src="'+html.escape(url,quote=True)+'" style="max-width:100%;height:auto"></p>' for url,role in rendered)+'</div>' if want_detail else ''
    ctx.log('상품컷 '+str(len(photos))+'장 · 본문 '+str(len(rendered))+'장 · 사은품 대표사진 및 배송 배너 제외','SUCCESS')
    return photos,markup


def collect_one(ctx,number,loaded):
    product,source,url=loaded;verify_product(product,number)
    model=product_model(product);palette,deltas=option_palette(product)
    if not palette or any(not(c['color_name'] or c['color_code']) for c in palette):raise ValueError('공식 색상 옵션 확인 실패')
    name=product_name(product['name'],model)
    if not name:raise ValueError('공식 상품명 확인 실패')
    record=dict(product_code=model,product_name=name,product_url=url,**{'원본 상품명':product['name'],'상품번호':number})
    if ctx.enabled('size'):record['size']=','.join(dict.fromkeys(s for c in palette for s in c['size'].split(',') if s))
    if ctx.enabled('price'):
        record['price']=selected_price(ctx,product,deltas) if not deltas or len(set(deltas))==1 else None
        if deltas and len(set(deltas))>1:ctx.log('옵션별 추가금이 달라 공통 판매가는 공백으로 수집합니다.','WARNING')
    if ctx.enabled('regular_price'):record['regular_price']=selected_regular_price(product)
    if ctx.enabled('category'):record['category']=str((product.get('category') or {}).get('wholeCategoryName') or '')
    want_photos=ctx.enabled('main_image') or ctx.enabled('additional_images');want_detail=ctx.enabled('detail_page')
    photos,body=collect_assets(ctx,source,model,palette,want_photos,want_detail) if want_photos or want_detail else ([], '')
    if want_detail:record['detail_page']=body
    if want_photos:
        choices=palette if ctx.enabled('size') else [{k:v for k,v in c.items() if k!='size'} for c in palette]
        for photo in photos:ctx.emit_unmapped(record,choices,photo,shared_detail_html=body)
    else:
        ctx.allow_automatic_results=True
        for color in palette:
            row=dict(record,color=color['color_name'] or color['color_code'],color_name=color['color_name'],color_code=color['color_code'])
            if ctx.enabled('size'):row['size']=color['size']
            ctx.emit_result(row)


def crawl(ctx):
    try:
        identifier=input_identifier(ctx.product_code)
        items=broker_collect(ctx,identifier)
        if not items:raise ValueError('[검색 결과 0건] 공식 스토어에 요청 품번이 없습니다: '+identifier)
        for item in items:
            product=item['product'];number=str(product.get('id') or '')
            verify_product(product,number)
            if not identifier.isdigit() and not exact_model(product,identifier):raise ValueError('요청한 품번과 공식 상품 모델명 불일치')
            collect_one(ctx,number,(product,item.get('source',''),SITE+'/'+STORE+'/products/'+number))
    except Exception as exc:
        ctx.fail_item(str(exc));raise


if __name__=='__main__' and sys.argv[1:]==['--existing-chrome-broker']:
    run_existing_chrome_broker()
