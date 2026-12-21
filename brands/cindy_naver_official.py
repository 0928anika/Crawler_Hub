PORTAL_API_VERSION = 1
"""Cindy Naver official store, using one opt-in existing Chrome connection."""
import base64, hashlib, html, io, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit, unquote
from urllib.request import build_opener
from bs4 import BeautifulSoup
from naver_brand_search import search_results
from PIL import Image
from crawler_rules import check_public_image

SITE = 'https://brand.naver.com'
STORE = 'cindy'
CHANNEL_UID = '2xzpjL0wJKCFp5FU02xQg'
REVISION = '2026-12-14-cindy-existing-chrome-background-1'
POLICY = dict(checked_on='2026-11-12', source='https://marketplace.coupang.com/mba/listing',
              min_side=500, max_bytes=10000000, max_aspect=1.8, formats=['JPEG','PNG','WEBP'],
              note='정지 WebP는 사용자 등록 환경 정책. 비율은 프로젝트 보조 기준.')


def input_identifier(value):
    code=str(value or '').strip().upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9-]{4,29}',code):raise ValueError('기본 품번만 입력하세요. 수동 색상 매핑 방식입니다.')
    return code



def store_slug(value):
    value=str(value or '').strip().rstrip('/')
    if value not in ('cindy','https://brand.naver.com/cindy'):raise ValueError('신디 네이버 공식스토어만 수집합니다.')
    if re.fullmatch(r'[A-Za-z0-9_-]{2,60}',value):return value.lower()
    parsed=urlsplit(value)
    if parsed.scheme!='https' or parsed.hostname!='brand.naver.com' or parsed.username or parsed.password:
        raise ValueError('스토어 주소는 https://brand.naver.com/스토어ID 형식으로 입력하세요.')
    parts=parsed.path.strip('/').split('/')
    if not parts or not re.fullmatch(r'[A-Za-z0-9_-]{2,60}',parts[0]):raise ValueError('스토어 ID 확인 실패')
    if len(parts)>1 and not (len(parts)==3 and parts[1]=='products' and parts[2].isdigit()):raise ValueError('스토어 주소 형식 확인 필요')
    return parts[0].lower()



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
    if (product.get('channel') or {}).get('channelUid')!=CHANNEL_UID:raise ValueError('신디 공식 판매자 채널 불일치')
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
    needs_body=ctx.enabled('detail_page')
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
            if not source:raise ValueError('[상세 본문 미로딩] 공식 상품의 상세 본문 원본을 확인하지 못했습니다.')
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
    return home/'browser-profiles/cindy_naver_official/existing-connection'



def broker_version():return 'cindy-'+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]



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



def color_rows(product):
    groups=product.get('options') or []
    position=next((i+1 for i,value in enumerate(groups) if str(value.get('groupName','')).strip().upper() in ('색상','컬러','COLOR')),None)
    if position is None:raise ValueError('공식 색상 옵션 그룹 확인 실패')
    labels=list(dict.fromkeys(str(row.get('optionName'+str(position)) or '').strip() for row in product.get('optionCombinations') or []))
    labels=[label for label in labels if label]
    if not labels:raise ValueError('공식 색상 후보 없음')
    colors=[]
    for label in labels:
        match=re.fullmatch(r'([A-Z0-9]{1,4})\s*\((.+)\)',label) or re.fullmatch(r'([0-9]{2,3})\s+(.+)',label)
        colors.append(dict(color_code=match[1],color_name=match[2]) if match else dict(color_code='',color_name=label))
    return colors,position,labels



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



def product_name(value,code):
    value=re.sub(r'[\[(]\s*'+re.escape(code)+r'\s*[\])]', ' ', value, flags=re.I)
    value=re.sub(r'(?<![A-Z0-9_-])'+re.escape(code)+r'(?![A-Z0-9_-])',' ',value,flags=re.I)
    for alias in ('신디','CINDY'):
        value=re.sub(r'(?<![A-Za-z0-9가-힣])'+re.escape(alias)+r'(?![A-Za-z0-9가-힣])',' ',value,flags=re.I)
    value=re.sub(r'\[\s*\]|\(\s*\)',' ',value)
    return re.sub(r'\s+',' ',value).strip(' _-/')



def common_price(ctx,product):
    values = {row.get('price') for row in product.get('optionCombinations',[])}
    if values!={0}:
        ctx.log('옵션 추가금이 있거나 불명확하여 공통 판매가는 빈칸으로 저장합니다.','WARNING');return None
    benefits = product.get('benefitsView') or {}
    value = benefits.get('discountedSalePrice') if 'discountedSalePrice' in benefits else product.get('salePrice')
    result = money(value)
    if result is None:ctx.log('공식 현재 판매가 확인 불가: 빈칸','WARNING')
    return result



def public_image(ctx,url,cache,detail=False):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.username or parsed.password or parsed.port not in (None,443) or '..' in unquote(parsed.path).split('/'):
        raise ValueError('확인되지 않은 상품 이미지 주소: '+url)
    hosts=('shop-phinf.pstatic.net','shop1.phinf.naver.net','shop2.phinf.naver.net')
    if parsed.hostname not in hosts and not (detail and parsed.hostname in ('img-studio.elandmall.com','item.elandrs.com','item-imghub.eland.co.kr','proxy-smartstore.naver.net')):
        raise ValueError('확인되지 않은 상품 이미지 호스트: '+url)
    key=(url,detail)
    if key not in cache:
        earlier=cache.get((url,False))
        cache[key]=earlier if detail and earlier and earlier['status']=='accessible' else check_public_image(url,timeout=15,retries=1,max_bytes=64*1024*1024 if detail else 10000000,checkpoint=ctx.checkpoint)
    result=cache[key]
    if result['status']=='unknown':raise ValueError('이미지 통신 확인 미완료: '+url+' / '+', '.join(result['reasons']))
    if result['status']!='accessible':
        ctx.log('이미지 제외: '+url+' / '+', '.join(result['reasons']),'WARNING');return None
    return result



def internal_gutter(image):
    thumb=image.convert('RGB');thumb.thumbnail((160,160))
    for source in (thumb,thumb.transpose(Image.Transpose.ROTATE_90)):
        width,height=source.size;px=source.load()
        white=[sum(min(px[x,y])>=245 for x in range(width))/width for y in range(height)]
        for y in range(int(height*.18),int(height*.82)-1):
            if white[y]>=.98 and white[y+1]>=.98 and any(v<.85 for v in white[:y]) and any(v<.85 for v in white[y+2:]):return True
    return False



def gallery(ctx,product,cache):
    accepted,seen,digests=[],set(),set()
    for row in product.get('productImages') or []:
        ctx.checkpoint();url=str(row.get('url') or '')
        if url in seen or not url:continue
        seen.add(url)
        if row.get('imageType') not in ('REPRESENTATIVE','OPTIONAL') or re.search(r'chart|size|guide|measur|banner|logo|collage|swatch|고시|사이즈|실측',urlsplit(url).path,re.I):
            ctx.log('상품 사진 이외 후보 제외: '+url,'WARNING');continue
        result=public_image(ctx,url,cache)
        if not result:continue
        with Image.open(io.BytesIO(result['data'])) as im:
            width,height=im.size;fmt=im.format;animated=getattr(im,'is_animated',False);im.verify()
        if fmt not in POLICY['formats'] or animated or min(width,height)<500 or max(width,height)/min(width,height)>1.8 or len(result['data'])>10000000:
            ctx.log('갤러리 실제 형식/픽셀/용량/비율 제외: '+url,'WARNING');continue
        with Image.open(io.BytesIO(result['data'])) as im:
            if internal_gutter(im):
                ctx.log('독립 사진 영역 사이 구분 띠: 콜라주 의심 제외 '+url,'WARNING');continue
        digest=hashlib.sha256(result['data']).hexdigest()
        if digest not in digests:accepted.append(url);digests.add(digest)
    if not accepted:raise ValueError('수동 매핑할 유효한 개별 상품 사진이 없습니다.')
    return accepted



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
    with tempfile.TemporaryDirectory(prefix='cindy-naver-ocr-') as folder:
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


DETAIL_HOSTS=('img-studio.elandmall.com','item.elandrs.com','item-imghub.eland.co.kr',
              'shop-phinf.pstatic.net','shop1.phinf.naver.net','shop2.phinf.naver.net')
BANNER=re.compile(r'banner|shipping|delivery|refund|coupon|copyright|notice|event|review|live|라이브|매장|배송|교환|반품|쿠폰|저작권|고객센터|문의사항|상담시간|구매전|구매안내|리뷰|후기요약',re.I)


def detail_candidate(raw):
    url=urljoin(SITE,html.unescape(str(raw or '')).strip())
    if url.startswith('http:'):url='https:'+url[5:]
    parsed=urlsplit(url);fallback=''
    if parsed.hostname=='proxy-smartstore.naver.net':
        if parsed.scheme!='https' or parsed.username or parsed.password or parsed.port not in (None,443) or not parsed.path.startswith('/img/'):
            raise ValueError('공식 이미지 프록시 주소 확인 실패')
        encoded=unquote(parsed.path[len('/img/'):])
        if len(encoded)>4096:raise ValueError('프록시 원본 주소 길이 초과')
        try:decoded=base64.b64decode(encoded+'='*((-len(encoded))%4),altchars=b'-_',validate=True).decode('utf-8')
        except (ValueError,UnicodeError) as exc:raise ValueError('공식 프록시 원본 주소 해독 실패') from exc
        fallback=url;url=decoded if '://' in decoded else 'https://'+decoded
        if url.startswith('http:'):url='https:'+url[5:]
        parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in DETAIL_HOSTS or parsed.username or parsed.password or parsed.port not in (None,443) or '..' in unquote(parsed.path).split('/'):
        raise ValueError('확인되지 않은 신디 본문 이미지 주소')
    return url,fallback


def detail_role(url,code):
    parsed=urlsplit(url);name=unquote(parsed.path.rsplit('/',1)[-1])
    if parsed.hostname=='img-studio.elandmall.com' and parsed.path.startswith('/Winstudio/'):
        if re.fullmatch(r'(?:WO-SIZE|CD[A-Za-z0-9_-]*SIZE[A-Za-z0-9_-]*)\.(?:jpe?g|png|webp)',name,re.I):return 'size'
        if re.fullmatch(re.escape(code)+r'(?:[_-][A-Za-z0-9]+)?\.(?:jpe?g|png|webp)',name,re.I):return 'product'
        return ''
    return 'inspect'


def load_detail(ctx,url,fallback,cache):
    errors=[]
    for candidate in dict.fromkeys([url]+([fallback] if fallback else [])):
        ctx.checkpoint()
        try:
            info=public_image(ctx,candidate,cache,detail=True)
            if not info:continue
            with Image.open(io.BytesIO(info['data'])) as image:
                if image.format not in POLICY['formats'] or getattr(image,'is_animated',False):raise ValueError('정지 상세 이미지 아님')
                if image.width*image.height>80_000_000:raise ValueError('상세 이미지 픽셀 한도 초과')
                image.load()
                return candidate,image.copy()
        except (ValueError,OSError,Image.DecompressionBombError) as exc:errors.append(str(exc))
    raise ValueError('상세 이미지 조회 실패: '+url+(' / '+' / '.join(errors) if errors else ''))


def detail(ctx,product,contents,code,cache):
    doc=BeautifulSoup(contents.get('renderContent') or '','html.parser');entries=[];seen=set()
    for node in doc.select('img'):
        raw=node.get('data-src') or node.get('ec-data-src') or node.get('src') or ''
        if not raw or raw.startswith('data:'):continue
        try:url,fallback=detail_candidate(raw)
        except ValueError as exc:
            ctx.log('본문 출처 제외: '+str(exc),'WARNING');continue
        label=unquote(urlsplit(url).path)+' '+str(node.get('alt') or '')+' '+str(node.get('title') or '')
        if BANNER.search(label):
            ctx.log('공통/셀러 배너 제외: '+url,'INFO');continue
        if url in seen:continue
        seen.add(url);role=detail_role(url,code)
        if not role:
            ctx.log('요청 품번/사이즈와 일치하지 않는 본문 원본 제외: '+url,'INFO');continue
        entries.append((url,fallback,role))
    parts=[];has_product=False
    for offset in range(0,len(entries),4):
        batch=[]
        for index,(url,fallback,role) in enumerate(entries[offset:offset+4],offset):
            chosen,image=load_detail(ctx,url,fallback,cache)
            batch.append((index,chosen,role,image))
        pending=[entry for entry in batch if entry[2]=='inspect']
        texts=ocr_many(ctx,[entry[3] for entry in pending]) if pending else []
        inspected={entry[0]:text for entry,text in zip(pending,texts)}
        for index,url,role,image in batch:
            if role=='inspect':
                text=inspected[index]
                if isinstance(text,Exception):raise ValueError('상세 OCR 확인 실패: '+url+' / '+str(text))
                if BANNER.search(re.sub(r'\s+','',text)):
                    ctx.log('본문 OCR 안내 배너 제외: '+url,'INFO');continue
            has_product=has_product or role!='size'
            parts.append('<p><img src="'+html.escape(url,quote=True)+'" alt="상품 상세" style="max-width:100%;height:auto"></p>')
    if not has_product:return ''
    result='<div>'+''.join(parts)+'</div>'
    if len(result.encode('utf-16-le'))//2>32767:raise ValueError('상세 HTML Excel 셀 한도 초과')
    return result



def crawl(ctx):
    code=input_identifier(ctx.product_code)
    if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):raise ValueError('수동 매핑은 대표 또는 추가이미지 선택이 필요합니다.')
    ctx.log('신디 네이버 공식 '+REVISION,'INFO')
    failures=[];records=[];palette=[];images=[];fragments=[];cache={}
    try:
        items=broker_collect(ctx,code)
    except Exception as exc:
        ctx.fail_item(str(exc));raise
    for item in items:
        product=item['product'];number=str(product.get('id') or '')
        try:
            verify_product(product,number)
            if not exact_model(product,code):raise ValueError('요청 품번과 공식 모델명 불일치')
            colors,color_position,labels=color_rows(product)
            record=dict(product_code=code,product_name=product_name(str(product.get('name') or ''),code),product_url=SITE+'/'+STORE+'/products/'+number)
            if not record['product_name']:raise ValueError('공식 상품명 누락')
            if ctx.enabled('size'):record['size']=common_sizes(ctx,product,color_position,labels)
            if ctx.enabled('price'):record['price']=common_price(ctx,product)
            if ctx.enabled('regular_price'):
                record['regular_price']=None;ctx.log('독립 정상가 필드 미확인: salePrice를 정상가로 대체하지 않습니다.','WARNING')
            if ctx.enabled('category'):record['category']=str((product.get('category') or {}).get('wholeCategoryName') or '')
            if ctx.enabled('detail_page'):
                markup=detail(ctx,product,{'renderContent':item.get('source') or ''},code,cache)
                if not markup:raise ValueError('[상세 본문 미수집] 요청 품번의 공식 본문 이미지를 확인하지 못했습니다.')
                if markup not in fragments:fragments.append(markup)
            accepted=gallery(ctx,product,cache)
            for color in colors:
                if color not in palette:palette.append(color)
            for image in accepted:
                if image not in images:images.append(image)
            records.append(record)
        except Exception as exc:failures.append('상품 '+number+' / '+str(exc))
    if records and images and palette:
        output=dict(records[0])
        for field in ('size','price','category'):
            if ctx.enabled(field) and any(r.get(field)!=records[0].get(field) for r in records):
                output[field]=None if field=='price' else '';ctx.log('상품 링크별 '+field+' 값이 달라 공통 값은 빈칸','WARNING')
        if ctx.enabled('detail_page'):
            output['detail_page']=''.join(fragments)
            if len(output['detail_page'].encode('utf-16-le'))//2>32767:failures.append('공통 상세 HTML Excel 셀 한도 초과')
        if not any('셀 한도' in reason for reason in failures):
            for image in images:
                ctx.checkpoint();ctx.emit_unmapped(output,palette,image,shared_detail_html=output.get('detail_page',''))
    elif not failures:failures.append('상품 사진 또는 공식 색상 후보 수집 결과 없음')
    if failures:
        for reason in failures:ctx.fail_item(reason)
        raise RuntimeError('일부 상품 수집 미완료: '+' / '.join(failures))


if __name__=='__main__' and '--existing-chrome-broker' in sys.argv:
    run_existing_chrome_broker()
