PORTAL_API_VERSION = 1
"""Tandy Naver official store, using one opt-in existing Chrome connection."""
import base64, hashlib, html, io, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit, unquote
from urllib.request import build_opener
from bs4 import BeautifulSoup
from naver_brand_search import search_results
from PIL import Image, ImageChops, ImageOps, ImageStat
from crawler_rules import check_public_image

SITE = 'https://brand.naver.com'
STORE = 'tandy'
CHANNEL_UID = '2sWDySU6RkJj3EVR1PssD'
REVISION = '2026-12-14-tandy-image-retry-2'


def input_identifier(value):
    code=str(value or '').strip().upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9-]{4,29}',code):raise ValueError('기본 품번만 입력하세요. 수동 색상 매핑 방식입니다.')
    return code


def store_slug(value):
    value=str(value or '').strip().rstrip('/')
    if value not in ('tandy','https://brand.naver.com/tandy'):raise ValueError('탠디 네이버 공식스토어만 수집합니다.')
    if re.fullmatch(r'[A-Za-z0-9_-]{2,60}',value):return value.lower()
    parsed=urlsplit(value)
    if parsed.scheme!='https' or parsed.hostname!='brand.naver.com' or parsed.username or parsed.password:
        raise ValueError('스토어 주소는 https://brand.naver.com/스토어ID 형식으로 입력하세요.')
    parts=parsed.path.strip('/').split('/')
    if not parts or not re.fullmatch(r'[A-Za-z0-9_-]{2,60}',parts[0]):raise ValueError('스토어 ID 확인 실패')
    if len(parts)>1 and not (len(parts)==3 and parts[1]=='products' and parts[2].isdigit()):raise ValueError('스토어 주소 형식 확인 필요')
    return parts[0].lower()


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
        if store and store!=STORE: raise ValueError('지정 스토어와 응답 불일치')
        for key in ('product','simpleProductForDetailPage'):
            value=state.get(key)
            if isinstance(value,dict) and not value.get('id'):
                candidates=[v for v in value.values() if isinstance(v,dict) and v.get('id') and v.get('name')]
                if len(candidates)==1:state[key]=candidates[0]
        return state
    return {}


def verify_product(product,number):
    if str(product.get('id') or '')!=number: raise ValueError('요청한 상품번호와 상세 응답 불일치')
    if (product.get('channel') or {}).get('channelUid')!=CHANNEL_UID:raise ValueError('탠디 공식 판매자 채널 불일치')
    if not str(product.get('name') or '').strip(): raise ValueError('상품명 없음: 접근/상품 응답 확인 필요')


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
    started=time.monotonic();deadline=started+timeout;announced=False;login_seen=False;login_announced=False;resumed=False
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
            if parsed.hostname=='brand.naver.com' and parsed.path=='/'+STORE+'/products/'+number:
                state=state_from(page.content())
                product=next((v for v in (captured.get('product'),state.get('product'),state.get('simpleProductForDetailPage')) if isinstance(v,dict) and str(v.get('id') or '')==number),{})
                if str(product.get('id') or '')==number and product.get('name'):
                    captured.pop('error',None);return state
        except (ValueError,json.JSONDecodeError):
            raise
        except Exception:
            # Page may be navigating while the user completes verification.
            pass
        if not announced and (status in (401,403,429) or time.monotonic()-started>=5):
            ctx.stage('수집용 크롬에서 접속 확인 대기 · 로그인/인증 또는 상품 새로고침 후 자동 계속 (최대 3분)')
            ctx.log('열린 수집용 크롬에서 상품을 정상으로 열어주세요. 접속 제한을 상품 없음으로 처리하지 않습니다. 같은 창은 다음 상품에도 유지됩니다.','WARNING');announced=True
        page.wait_for_timeout(250)
    raise ValueError('[접속 확인 시간 초과] 수집용 크롬에서 상품을 정상으로 연 뒤 다시 실행하세요. 창과 세션은 유지됩니다.')


def existing_product_tab(browser):
    for page in browser.pages:
        parsed=urlsplit(page.url)
        if parsed.hostname=='brand.naver.com' and (parsed.path.rstrip('/')=='/'+STORE or parsed.path.startswith('/'+STORE+'/')):return page
    for page in browser.pages:
        if page.url in ('about:blank','chrome://newtab/','chrome://newtab','chrome://new-tab-page/') or page.url.startswith('chrome://inspect/#remote-debugging'):return page
    raise ValueError('[상품 탭 필요] 기존 Chrome의 현재 탭에서 지정 스토어 상품 페이지를 열어두세요. 다른 사이트의 탭은 바꾸거나 새 창/탭을 만들지 않습니다.')


@contextmanager
def background_store_tab(ctx,browser):
    page=existing_product_tab(browser);session=None
    try:
        try:
            session=browser.new_cdp_session(page)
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
    needs_body=any(ctx.enabled(key) for key in ('detail_page','main_image','additional_images'))
    captured={}
    page=page if page is not None else existing_product_tab(browser)
    def receive(request):
        response=request.response()
        if response is None:return
        parsed=urlsplit(response.url)
        if parsed.hostname!='brand.naver.com':return
        match=re.fullmatch(r'/n/v2/channels/([^/]+)/products/([0-9]+)(/contents(?:/.*)?)?',parsed.path)
        if not match or match[2]!=number:return
        key='contents' if match[3] else 'product'
        if key=='contents' and not needs_body:return
        if response.status!=200:captured['error']='네이버 상품 응답 HTTP '+str(response.status);return
        try:
            raw=response.body()
            if len(raw)>8000000:raise ValueError('네이버 응답 크기 초과')
            data=json.loads(raw)
            if key=='product' and (data.get('channel') or {}).get('channelUid')!=match[1]:raise ValueError('상품 응답 채널 불일치')
            captured[key]=data
        except Exception as exc:captured['error']=str(exc)
    page.on('requestfinished',receive)
    try:
        ctx.stage('네이버 스토어 상품번호 직접 조회: '+number)
        ctx.checkpoint();response=None
        if page.url.split('?')[0].rstrip('/')!=url:response=page.goto(url,wait_until='domcontentloaded',timeout=30000)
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
            ctx.log('판매중지 상품: 공개 상품 응답을 확인했으며 상세 본문 미제공을 표시합니다.','WARNING')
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
            for _ in range(40):
                ctx.checkpoint()
                if captured.get('error'):raise ValueError(captured['error'])
                source=content_html(captured.get('contents')) or content_html(product)
                if source:break
                expand=page.get_by_role('button',name=re.compile(r'^상세(?:정보|설명).*펼쳐보기$'))
                if expand.count():
                    try:expand.first.click(timeout=1500)
                    except Exception:pass
                page.mouse.wheel(0,800);page.wait_for_timeout(250)
            if not source:
                source=''.join(page.locator('.se-main-container').evaluate_all('nodes=>nodes.map(node=>node.outerHTML)'))
            if not source:ctx.log('상세 원본 미로딩: 확인한 대표 갤러리와 상품정보로 계속 검증합니다.','WARNING')
        if ctx.enabled('detail_page'):product['productBasicInfo']=read_basic_information(page,product,ctx)
        return product,source,url
    finally:page.remove_listener('requestfinished',receive)


def collect_browser_items(ctx,browser,identifier):
    with background_store_tab(ctx,browser) as page:
        numbers=resolve_numbers(ctx,browser,identifier,page=page);items=[]
        for number in numbers:
            product,source,url=read_product_page(ctx,browser,number,page=page)
            if not exact_model(product,identifier):continue
            keys=('id','name','channel','category','naverShoppingSearchInfo','optionStandards','options','optionCombinations','productImages','representativeImageUrl','optionalImageUrls','salePrice','discountedSalePrice','benefitsView','productInfoProvidedNoticeView','productBasicInfo','optionUsable','_sourceUnavailable')
            product={k:product[k] for k in keys if k in product}
            ctx.log('공식 상품 데이터 확인: '+number+' / '+str(product.get('name') or '')+' / 옵션 '+str(len(product.get('optionCombinations') or []))+'개 / 본문 '+str(len(source))+'자','INFO')
            items.append({'product':product,'source':source})
        if not items:raise ValueError('스토어 검색 결과에서 정확한 품번 미확인: '+identifier)
        return items


def broker_folder():
    home=Path(os.environ.get('CRAWLER_HUB_HOME') or (Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'CrawlerHub'))
    return home/'browser-profiles/tandy_naver_official/existing-connection'


def broker_version():return 'tandy-'+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]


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


def common_sizes(ctx,product,color_position,labels):
    position = next((i+1 for i,v in enumerate(product.get('options') or []) if str(v.get('groupName','')).strip().upper() in ('사이즈','SIZE')),None)
    if position is None:
        ctx.log('공식 사이즈 옵션 없음','WARNING');return ''
    values = []
    for color in labels:
        sizes = list(dict.fromkeys(str(row.get('optionName'+str(position)) or '') for row in product.get('optionCombinations',[]) if row.get('optionName'+str(color_position))==color))
        values.append([s for s in sizes if s])
    if values and all(value==values[0] for value in values):return ','.join(values[0])
    ctx.log('색상별 사이즈가 달라 수동 매핑의 공통 사이즈는 빈칸으로 저장합니다.','WARNING')
    return ''


def money(value):
    if isinstance(value,bool):return None
    try:
        number=float(value)
        return int(number) if number>0 and number.is_integer() else None
    except (ValueError,TypeError,OverflowError):return None


def common_price(ctx,product):
    values = {row.get('price') for row in product.get('optionCombinations',[])}
    if values!={0}:
        ctx.log('옵션 추가금이 있거나 불명확하여 공통 판매가는 빈칸으로 저장합니다.','WARNING');return None
    benefits = product.get('benefitsView') or {}
    value = benefits.get('discountedSalePrice') if 'discountedSalePrice' in benefits else product.get('salePrice')
    result = money(value)
    if result is None:ctx.log('공식 현재 판매가 확인 불가: 빈칸','WARNING')
    return result


OCR_SCRIPT = r"""[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)

$ProgressPreference='SilentlyContinue'
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1})[0]
function Await($Op,$Type) { $task=$asTask.MakeGenericMethod($Type).Invoke($null,@($Op));$task.Wait();$task.Result }

$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('ko-KR'))
if ($null -eq $engine) { throw 'Korean OCR language is not installed' }
foreach($ImagePath in $ImagePaths) {
try {
$file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
[pscustomobject]@{text=$result.Text} | ConvertTo-Json -Compress
} catch { [pscustomobject]@{error=$_.Exception.Message} | ConvertTo-Json -Compress } finally { if ($bitmap) {$bitmap.Dispose();$bitmap=$null}; if ($stream) {$stream.Dispose();$stream=$null} }

}
"""


def ocr_many(ctx, pictures):
    """One PowerShell/OCR engine for a bounded group; retain every image tile."""
    if not pictures:return []
    with tempfile.TemporaryDirectory(prefix='tandy-naver-ocr-') as folder:
        paths=[];owners=[]
        for owner,picture in enumerate(pictures):
            width=min(1600,max(picture.width,1200))
            scaled=picture.convert('RGB').resize((width,round(picture.height*width/picture.width)))
            for y in range(0,scaled.height,2100):
                ctx.checkpoint()
                path=Path(folder)/(str(len(paths))+'.png')
                scaled.crop((0,y,width,min(y+2300,scaled.height))).save(path)
                paths.append(str(path.resolve()));owners.append(owner)
        script=OCR_SCRIPT
        manifest=Path(folder)/'tiles.json'
        manifest.write_text(json.dumps(paths,ensure_ascii=False),encoding='utf-8')
        script="$ImagePaths=Get-Content -LiteralPath '"+str(manifest.resolve()).replace("'","''")+"' -Raw -Encoding UTF8 | ConvertFrom-Json\n"+script
        command=base64.b64encode(script.encode('utf-16le')).decode('ascii')
        process=subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',command],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        deadline=time.monotonic()+min(120,20+len(paths)*10)
        try:
            while True:
                ctx.checkpoint()
                if time.monotonic()>deadline:raise ValueError('상세 이미지 OCR 검사 시간 초과')
                try:
                    output,error=process.communicate(timeout=.2);break
                except subprocess.TimeoutExpired:pass
            if process.returncode:raise ValueError('Windows 한국어 OCR 검사 실행 실패')
        finally:
            if process.poll() is None:process.kill();process.communicate()
    try:
        tiles=[json.loads(line) for line in output.splitlines() if line.strip()]
        if len(tiles)!=len(owners):raise ValueError('OCR tile count mismatch')
        results=['' for _ in pictures]
        for owner,tile in zip(owners,tiles):
            if 'error' in tile:results[owner]=ValueError('OCR 이미지 검사 실패: '+tile['error'])
            elif not isinstance(results[owner],Exception):results[owner]+=tile['text']+'\n'
        return results
    except (ValueError,KeyError,TypeError) as exc:
        raise ValueError('OCR 결과 형식 확인 실패') from exc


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


MAX_URL=200
CANVAS=1000
IMAGE_HOSTS=('shop-phinf.pstatic.net','shop1.phinf.naver.net','shop2.phinf.naver.net','tandy3500.speedgabia.com')
CROP_ENDPOINT='https://wsrv.nl/'
BANNER=re.compile(r'/common/|notice|shipping|delivery|refund|coupon|collection|natural_leather|banner|event|배송|교환|반품|쿠폰|고객센터|라이브',re.I)
INFO_TEXT=re.compile(r'PRODUCT\s*INFO|상품\s*정보|제품\s*정보|제조\s*(?:국|자)|품질\s*보증|취급\s*주의',re.I)


def exact_model(product,code):
    if any(str(group.get('groupName') or '').strip()=='품번' for group in product.get('options') or []):return False
    model=str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip().upper()
    if model:return model in (code.upper(),code.upper()+'SET')
    return bool(re.search(r'(?<![A-Z0-9])'+re.escape(code)+r'(?![A-Z0-9])',str(product.get('name') or ''),re.I))


def color_rows(product):
    groups=product.get('options') or []
    if any(str(group.get('groupName') or '').strip()=='품번' for group in groups):raise ValueError('여러 품번을 섞은 기획전은 수집하지 않습니다.')
    position=next((i+1 for i,group in enumerate(groups) if str(group.get('groupName') or '').strip().upper() in ('색상','컬러','COLOR')),None)
    if position is None:raise ValueError('공식 색상 옵션 그룹 확인 실패')
    labels=list(dict.fromkeys(str(row.get('optionName'+str(position)) or '').strip() for row in product.get('optionCombinations') or []))
    labels=[label for label in labels if label]
    if not labels:raise ValueError('공식 색상 후보 없음')
    colors=[]
    for label in labels:
        match=re.fullmatch(r'(.+?)\s+[A-Z0-9]+\s+([A-Z][_-][0-9]{2,4})',label,re.I)
        colors.append(dict(color_name=match[1].strip(),color_code=match[2].upper()) if match else dict(color_name=label,color_code=''))
    return colors,position,labels


def product_name(value,code):
    value=re.sub(r'\[(?:N배송|무료배송|탠디)\]',' ',str(value),flags=re.I)
    value=re.sub(r'\b[0-9]+\s*colou?r\s*(?:택\s*1)?',' ',value,flags=re.I)
    for token in ('탠디','TANDY',code,code+'set'):
        value=re.sub(r'(?<![A-Za-z0-9])'+re.escape(token)+r'(?![A-Za-z0-9])',' ',value,flags=re.I)
    return re.sub(r'\s+',' ',value).strip(' _-/')


def source_url(value):
    url=urljoin(SITE,html.unescape(str(value or '')).strip())
    if url.startswith('http:'):url='https:'+url[5:]
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in IMAGE_HOSTS or parsed.username or parsed.password or parsed.port not in (None,443) or '..' in unquote(parsed.path).split('/'):
        raise ValueError('확인되지 않은 탠디 원본 이미지 주소')
    return url


class ImageAccessError(ValueError):
    """An unavailable photo may be omitted; invalid transformations still fail."""


def image_retry_wait(ctx,seconds):
    deadline=time.monotonic()+seconds
    while True:
        ctx.checkpoint();remaining=deadline-time.monotonic()
        if remaining<=0:return
        time.sleep(min(.2,remaining))


def load_asset(ctx,url,cache):
    if url not in cache:
        if not url.startswith(CROP_ENDPOINT+'?'):source_url(url)
        timeout=8 if url.startswith(CROP_ENDPOINT+'?') else 15
        for attempt in range(3):
            result=check_public_image(url,timeout=timeout,retries=0,max_bytes=64*1024*1024,checkpoint=ctx.checkpoint)
            if result['status']=='accessible':break
            if result['status']!='unknown' or attempt==2:
                status='일시적 이미지 연결 실패 (3회 시도)' if result['status']=='unknown' else '이미지 접근·파일 확인 실패'
                raise ImageAccessError(status+': '+url+' / '+', '.join(result.get('reasons',[])))
            delay=(.5,1.5)[attempt]
            ctx.log('일시적 이미지 연결 오류 · '+str(delay)+'초 후 재시도 '+str(attempt+2)+'/3: '+url+' / '+', '.join(result.get('reasons',[])),'WARNING')
            image_retry_wait(ctx,delay)
        with Image.open(io.BytesIO(result['data'])) as image:
            if image.format not in ('JPEG','PNG','WEBP') or getattr(image,'is_animated',False):raise ValueError('정지 상품 이미지 형식 확인 실패')
            if image.width*image.height>80_000_000:raise ValueError('이미지 픽셀 한도 초과')
            image.load();result=dict(result,image=image.convert('RGB'))
        cache[url]=result
    return cache[url]


def image_batch(ctx,entries,operation):
    """Four public image requests at most; retain source order and log on caller."""
    from concurrent.futures import ThreadPoolExecutor
    def run(entry):
        messages=[]
        class Control:
            def checkpoint(self):ctx.checkpoint()
            def log(self,message,level='INFO'):messages.append((message,level))
        try:result=operation(Control(),entry)
        except ImageAccessError as exc:result=exc
        return result,messages
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(run,entry) for entry in entries]
        for future in futures:
            ctx.checkpoint();result,messages=future.result()
            for message,level in messages:ctx.log(message,level)
            yield result


def transform_url(source,box=None):
    source=source_url(source);params=dict(url=source)
    if box is not None:
        if len(box)!=4 or any(type(number) is not int for number in box):raise ValueError('크롭 좌표는 정수 4개여야 합니다.')
        left,top,right,bottom=box
        if min(left,top)<0 or right<=left or bottom<=top:raise ValueError('유효하지 않은 크롭 좌표')
        if left:params['cx']=left
        if top:params['cy']=top
        params.update(cw=right-left,ch=bottom-top)
    params.update(w=CANVAS,h=CANVAS,fit='contain',cbg='fff',output='jpg')
    # ':' and '/' are legal in a query value; keep '?'/'&'/'=' escaped inside
    # the source. This preserves source query semantics without a shortener.
    url=CROP_ENDPOINT+'?'+urlencode(params,safe=':/')+('&precrop' if box is not None else '')
    return url if len(url)<=MAX_URL else None


def square_photo(ctx,source,box,cache):
    original=load_asset(ctx,source,cache);image=original['image']
    if box is not None and (box[2]>image.width or box[3]>image.height):raise ValueError('원본 밖의 크롭 좌표')
    if box is None and image.size==(CANVAS,CANVAS) and original.get('format') in ('JPEG','PNG') and len(original['data'])<=10_000_000 and len(source)<=MAX_URL:
        return source
    url=transform_url(source,box)
    if url is None:
        ctx.log('200자 초과 변환 URL 제외: '+source,'WARNING');return None
    result=load_asset(ctx,url,cache);actual=result['image']
    if actual.size!=(CANVAS,CANVAS) or result.get('format') not in ('JPEG','PNG') or len(result['data'])>10_000_000:raise ValueError('변환 이미지 규격 확인 실패')
    cut=image.crop(box) if box else image
    contained=ImageOps.contain(cut,(CANVAS,CANVAS),Image.Resampling.LANCZOS)
    expected=Image.new('RGB',(CANVAS,CANVAS),'white');expected.paste(contained,((CANVAS-contained.width)//2,(CANVAS-contained.height)//2))
    difference=ImageChops.difference(actual.resize((64,64)),expected.resize((64,64)))
    expected_small=expected.resize((64,64));mask=ImageChops.difference(expected_small,Image.new('RGB',(64,64),'white')).convert('L').point(lambda value:255 if value>20 else 0)
    foreground_difference=sum(ImageStat.Stat(difference,mask=mask).mean)/3 if mask.getbbox() else 0
    if sum(ImageStat.Stat(difference).mean)/3>12 or foreground_difference>18:raise ValueError('URL 크롭/흰 여백 변환 내용 불일치')
    return url


def photo_boxes(image):
    """Use full-width white separators; never infer a shoe/skin color."""
    sample=image.convert('RGB').resize((200,image.height));pixels=sample.load();runs=[];start=None;last=None
    for y in range(sample.height+41):
        marked=y<sample.height and sum(min(pixels[x,y])<235 for x in range(200))>=3
        if marked:
            if start is None:start=y
            last=y
        elif start is not None and y-last>40:
            if last+1-start>=60:runs.append((start,last+1))
            start=None
    boxes=[]
    for index,(top,bottom) in enumerate(runs):
        previous=runs[index-1][1] if index else 0;following=runs[index+1][0] if index+1<len(runs) else image.height
        a=(previous+top)//2 if index else max(0,top-50)
        b=(bottom+following)//2 if index+1<len(runs) else min(image.height,bottom+50)
        # Extremely tall blocks contain a montage/table rather than one cut.
        if b-a>image.width*2:continue
        cut=image.crop((0,a,image.width,b)).convert('RGB')
        mask=ImageChops.difference(cut,Image.new('RGB',cut.size,'white')).convert('L').point(lambda value:255 if value>22 else 0)
        bounds=mask.getbbox()
        if not bounds:continue
        x1,y1,x2,y2=bounds;padding=max(18,round((x2-x1)*.04))
        x1=max(0,x1-padding);x2=min(image.width,x2+padding);y1=max(0,y1-padding);y2=min(cut.height,y2+padding)
        if x2-x1<250 or y2-y1<120:continue
        boxes.append((x1,a+y1,x2,a+y2))
    return boxes


def collect_photos(ctx,product,source,cache):
    candidates=[];seen=set();digests=set();unavailable=[];specs=[];segments=[]
    def omit(exc):
        unavailable.append(str(exc))
        ctx.log('접근 실패 사진 제외 · 다른 사진 수집 계속: '+str(exc),'WARNING')
    def add(url,origin):
        if not url or len(url)>MAX_URL or url in seen:return
        data=load_asset(ctx,url,cache)['data'];digest=hashlib.sha256(data).hexdigest()
        if digest in digests:return
        seen.add(url);digests.add(digest);candidates.append(dict(url=url,origin=origin))
    for row in product.get('productImages') or []:
        if row.get('imageType') not in ('REPRESENTATIVE','OPTIONAL') or not row.get('url'):continue
        url=source_url(row['url'])
        if BANNER.search(unquote(urlsplit(url).path)):continue
        # Retain gallery candidates as well: a gallery image is not assumed to
        # be a model shot, nor silently assigned by its apparent shoe color.
        specs.append((url,None))
    urls=[]
    for node in BeautifulSoup(source or '','html.parser').select('img'):
        raw=node.get('data-src') or node.get('ec-data-src') or node.get('src') or ''
        if not raw or raw.startswith('data:'):continue
        try:url=source_url(raw)
        except ValueError:continue
        if BANNER.search(unquote(urlsplit(url).path)+' '+str(node.get('alt') or '')):continue
        if url not in urls:urls.append(url)
    for offset in range(0,len(urls),4):
        batch=[];pictures=[]
        originals=urls[offset:offset+4]
        for url,picture in zip(originals,image_batch(ctx,originals,lambda control,url:load_asset(control,url,cache)['image'])):
            if isinstance(picture,ImageAccessError):omit(picture);continue
            batch.append(url);pictures.append(picture)
        if not batch:continue
        texts=ocr_many(ctx,pictures)
        for url,image,text in zip(batch,pictures,texts):
            if isinstance(text,Exception):raise ValueError('상세 사진 OCR 확인 실패: '+str(text))
            compact=re.sub(r'\s+','',text)
            if image.height<image.width*2.2 and re.search(r'STYLEVIEW',compact,re.I) and not re.search(r'DETAILVIEW',compact,re.I):
                ctx.log('명시된 STYLE VIEW 연출컷 제외: '+url,'INFO');continue
            if INFO_TEXT.search(text) and image.height<image.width*2.2:
                ctx.log('상품정보 표 이미지는 사진 후보에서 제외: '+url,'INFO');continue
            segments.extend((url,box,image.crop(box)) for box in photo_boxes(image))
    # Start the Windows OCR helper once for several source images' cuts rather
    # than paying process startup separately for each original body image.
    if segments:ctx.stage('상세 사진 '+str(len(segments))+'구간 일괄 검사')
    for offset in range(0,len(segments),16):
        group=segments[offset:offset+16];words=ocr_many(ctx,[cut for _,_,cut in group])
        for (url,box,_),word in zip(group,words):
            if isinstance(word,Exception):raise ValueError('개별 상품컷 OCR 확인 실패: '+str(word))
            if INFO_TEXT.search(word) or BANNER.search(re.sub(r'\s+','',word)):continue
            specs.append((url,box))
    # OCR and source downloads finish before crop requests: shared originals
    # are immutable cached images, while each worker validates its own URL.
    specs=list(dict.fromkeys(specs))
    ctx.stage('상품 사진 '+str(len(specs))+'장 검증 · 최대 4장씩 동시 처리')
    for (url,box),photo in zip(specs,image_batch(ctx,specs,lambda control,spec:square_photo(control,spec[0],spec[1],cache))):
        if isinstance(photo,ImageAccessError):omit(photo);continue
        add(photo,url)
    if not candidates:
        reason=' / 접근 실패 '+str(len(unavailable))+'건 / '+unavailable[-1] if unavailable else ''
        raise ValueError('200자 이하 URL과 상품컷 규격을 통과한 사진이 없습니다.'+reason)
    if unavailable:ctx.log('사진 수집 완료: 정상 '+str(len(candidates))+'장 · 접근 실패로 제외 '+str(len(unavailable))+'건. 사진 제외 화면에서 남은 사진을 확인하세요.','WARNING')
    return candidates


def meaningful(value):
    if value is None or isinstance(value,(dict,list,tuple)):return ''
    text=BeautifulSoup(str(value),'html.parser').get_text(' ',strip=True)
    compact=re.sub(r'\s+','',text)
    if not compact or re.fullmatch(r'[-_*?]+',compact) or re.search(r'\*{3,}',compact):return ''
    if re.search(r'(?:상세|상품설명|이미지).{0,12}(?:참조|참고|확인)|별도표시',compact):return ''
    return text


def information_rows(product):
    result={};aliases={'제품의주소재':'소재','제품주소재':'소재','제품소재':'소재','주요소재신발':'소재','원산지':'제조국','제조사':'제조자','제조자사':'제조자','컬러':'색상','제조일자':'제조연월'}
    shipping=re.compile(r'배송|교환|반품|환불|청약|대금|거래|발송|수령|택배|약관|쿠폰|혜택',re.I)
    def add(key,value):
        if isinstance(value,dict):
            for child,content in value.items():add(str(child),content)
            return
        key=re.sub(r'\s+','',str(key));key=re.sub(r'[()\[\]/_-]','',key)
        if not key or shipping.search(key):return
        key=aliases.get(key,key);text=meaningful(value)
        if key.startswith('AS') and text and not re.search(r'0[0-9]{1,3}[- )]?[0-9]{3,4}[- ]?[0-9]{4}',text):return
        if text:result.setdefault(key,text)
    # Concrete notice values first; placeholders never block the other area.
    for source in (((product.get('productInfoProvidedNoticeView') or {}).get('basic') or {}),product.get('productBasicInfo') or {}):
        for key,value in source.items():add(key,value)
    return list(result.items())


def information_tail(product):
    rows=information_rows(product)
    if not rows:return ''
    return '<h3>상품정보</h3><table><tbody>'+''.join('<tr><th>'+html.escape(key)+'</th><td>'+html.escape(value)+'</td></tr>' for key,value in rows)+'</tbody></table>'


def photo_color(photo,colors):
    if len(colors)==1:return colors[0]
    path=unquote(urlsplit(photo['origin']).path)
    matches=[color for color in colors if color.get('color_code') and re.search(r'(?<![A-Z0-9])'+re.escape(color['color_code'])+r'(?![A-Z0-9])',path,re.I)]
    return matches[0] if len(matches)==1 else None


def crawl(ctx):
    code=input_identifier(ctx.product_code)
    if not any(ctx.enabled(key) for key in ('main_image','additional_images')):raise ValueError('사진 제외 검수에는 대표 또는 추가이미지 선택이 필요합니다.')
    ctx.log('탠디 네이버 공식 '+REVISION,'INFO');failures=[];emitted=0;cache={}
    try:items=broker_collect(ctx,code)
    except Exception as exc:ctx.fail_item(str(exc));raise
    for item in items:
        product=item['product'];number=str(product.get('id') or '')
        try:
            verify_product(product,number)
            if not exact_model(product,code):raise ValueError('요청한 단일 품번 상품이 아닙니다.')
            colors,position,labels=color_rows(product)
            record=dict(product_code=code,product_name=product_name(product.get('name') or '',code),product_url=SITE+'/'+STORE+'/products/'+number)
            if not record['product_name']:raise ValueError('공식 상품명 누락')
            if ctx.enabled('size'):record['size']=common_sizes(ctx,product,position,labels)
            if ctx.enabled('price'):record['price']=common_price(ctx,product)
            if ctx.enabled('regular_price'):record['regular_price']=None
            if ctx.enabled('category'):record['category']=str((product.get('category') or {}).get('wholeCategoryName') or '')
            tail=information_tail(product) if ctx.enabled('detail_page') else ''
            if ctx.enabled('detail_page'):record['detail_page']=tail
            photos=collect_photos(ctx,product,item.get('source') or '',cache)
            for photo in photos:
                mapped=photo_color(photo,colors)
                kwargs=dict(mapped_color=mapped,mapping_evidence='공식 단일 색상 또는 원본 파일의 명시적 색상코드') if mapped is not None else {}
                ctx.emit_unmapped(record,colors,photo['url'],shared_detail_html=tail,**kwargs);emitted+=1
            ctx.log(str(len(photos))+'장 전달 · 복수 색상은 색상 매핑 후 사진 제외에서 검수하세요.','INFO')
        except Exception as exc:failures.append('상품 '+number+' / '+str(exc))
    if failures:
        for reason in failures:ctx.fail_item(reason)
        raise RuntimeError('탠디 수집 미완료: '+' / '.join(failures))
    if not emitted:raise ValueError('검수할 탠디 상품 사진이 없습니다.')


if __name__=='__main__' and '--existing-chrome-broker' in sys.argv:
    run_existing_chrome_broker()
