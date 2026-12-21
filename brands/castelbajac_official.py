PORTAL_API_VERSION = 1
import hashlib
import base64
import binascii
import html
import io
from contextlib import contextmanager,nullcontext
import json
import re
import time
import os,sys,subprocess,tempfile
from pathlib import Path
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs,urlencode,urlsplit,urljoin,unquote
from urllib.request import build_opener
from bs4 import BeautifulSoup
from naver_brand_search import search_results
from PIL import Image
from crawler_rules import check_public_image,gallery_slots
SITE='https://brand.naver.com'
STORE='castelbajac'
CHANNEL_UID='2sWDwtZKadOpe9nfngD2U'
REVISION='2026-12-08-castelbajac-7-existing-chrome'

def state_from(source):
    doc = BeautifulSoup(source,'html.parser')
    for node in doc.find_all('script'):
        text = node.get_text()
        match = re.search(r'window\.__PRELOADED_STATE__\s*=\s*',text)
        if match:
            raw = re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b',lambda m:'null' if m[0]=='undefined' else m[0],text[match.end():])
            data = json.JSONDecoder().raw_decode(raw)[0]
            if (data.get('channel') or {}).get('brandUrl') != STORE:
                raise ValueError('지정한 까스텔바작 네이버 공식 스토어의 응답이 아닙니다.')
            return data
    raise ValueError('공개 스토어 데이터가 없습니다. 접근 제한/페이지 구조를 확인하세요.')

class RateLimited(ValueError):
    def __init__(self,endpoint,retry_after=''):
        self.endpoint=endpoint;self.retry_after=retry_after
        super().__init__('네이버 일시적 요청 제한 HTTP 429: '+endpoint+' / 상품 미조회가 아닙니다.')


def retry_seconds(value,fallback):
    try:return max(0,float(value))
    except (ValueError,TypeError):
        try:return max(0,parsedate_to_datetime(value).timestamp()-time.time())
        except (ValueError,TypeError,OverflowError):return fallback


def pause(ctx,page,seconds):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        ctx.checkpoint();page.wait_for_timeout(min(250,max(1,(deadline-time.monotonic())*1000)))
    ctx.checkpoint()


def with_backoff(ctx,page,loader):
    for attempt in range(3):
        try:return loader()
        except RateLimited as exc:
            delay=max(2.5,retry_seconds(exc.retry_after,15*(2**attempt)))
            if attempt==2 or delay>60:
                message='서버 Retry-After '+str(round(delay))+'초' if exc.retry_after else '서버가 제한 해제 시각을 제공하지 않았습니다.'
                raise RateLimited(exc.endpoint+' / 요청 제한이 지속되어 자동 재시도 중단. '+message,exc.retry_after) from exc
            ctx.log('네이버 HTTP 429 요청 제한: %.1f초 대기 후 재시도 (%d/2) / %s'%(delay,attempt+1,exc.endpoint),'WARNING')
            pause(ctx,page,delay)


def navigate_once(ctx,page,url):
    # Pace normal navigation as well as retries. No proxy/session rotation.
    pause(ctx,page,max(0,getattr(page,'_castel_next_request',0)-time.monotonic()))
    ctx.checkpoint();response=page.goto(url,wait_until='domcontentloaded',timeout=30000)
    page._castel_next_request=time.monotonic()+2.5
    ctx.checkpoint()
    if response and response.status==429:raise RateLimited('페이지 '+url,response.headers.get('retry-after',''))
    if response and response.status in (401,403):raise ValueError('네이버 접근 제한 HTTP '+str(response.status)+' / '+url)
    if response and response.status>=400:raise ValueError('네이버 페이지 HTTP '+str(response.status)+' / '+url)
    parsed=urlsplit(page.url)
    if parsed.hostname!='brand.naver.com' or not parsed.path.startswith('/'+STORE+'/'):raise ValueError('지정한 공식 스토어 외부로 이동했습니다.')


def navigate(ctx,page,url):
    return with_backoff(ctx,page,lambda:navigate_once(ctx,page,url))


def wait_data(ctx,page,captured,key):
    deadline=time.monotonic()+25
    while True:
        ctx.checkpoint()
        if captured.get('rate_limit'):raise RateLimited(**captured['rate_limit'])
        if captured.get('error'):raise ValueError(captured['error'])
        if key in captured:return captured[key]
        if time.monotonic()>deadline:raise ValueError('공식 '+key+' 응답 로딩 시간 초과')
        page.wait_for_timeout(100)


def load_product(ctx,page,url,number,wants_detail):
    expected='/n/v2/channels/'+CHANNEL_UID+'/products/'+number
    def attempt():
        captured={}
        def receive(response):
            path=urlsplit(response.url).path
            key='product' if path==expected else 'contents' if path.startswith(expected+'/contents/') and wants_detail else None
            if not key:return
            if response.status==429:
                captured['rate_limit']=dict(endpoint=key.upper()+' '+number,retry_after=response.headers.get('retry-after',''));return
            try:
                if response.status!=200:raise ValueError('공식 '+key+' HTTP '+str(response.status))
                data=response.body()
                if len(data)>6000000:raise ValueError('공식 응답 크기 한도 초과')
                captured[key]=json.loads(data)
            except Exception as exc:captured['error']=str(exc)
        page.on('response',receive)
        try:
            navigate_once(ctx,page,url)
            product=wait_data(ctx,page,captured,'product')
            contents=wait_data(ctx,page,captured,'contents') if wants_detail else None
            return product,contents
        finally:page.remove_listener('response',receive)
    return with_backoff(ctx,page,attempt)


def money(value):
    if isinstance(value,bool):return None
    try:
        number=float(value)
        return int(number) if number>0 and number.is_integer() else None
    except (ValueError,TypeError,OverflowError):return None

def product_name(value,code):
    value=re.sub(r'[\[(]\s*'+re.escape(code)+r'\s*[\])]', ' ', value, flags=re.I)
    value=re.sub(r'(?<![A-Z0-9])'+re.escape(code)+r'(?![A-Z0-9])',' ',value,flags=re.I)
    for alias in ('까스텔바작 본사','까스텔바작','CASTELBAJAC'):
        value=re.sub(r'(?<![A-Za-z0-9가-힣])'+re.escape(alias)+r'(?![A-Za-z0-9가-힣])',' ',value,flags=re.I)
    value=re.sub(r'\(\s*정상가\s*[\d,]+\s*원\s*\)',' ',value)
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


def model_of(product):
    return str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip().upper()


def matches(model,code):
    return model==code or bool(re.fullmatch(re.escape(code)+r'[A-Z0-9]{2}',model))


def discover(ctx,page,code):
    pending=[SITE+'/'+STORE+'/search?'+urlencode({'q':code,'ignoreExp':1})];visited=set();found={};seen=set();total=None
    while pending:
        url=pending.pop(0)
        if url in visited:continue
        if len(visited)>=30:raise ValueError('공식 검색 페이지 한도 초과')
        visited.add(url);navigate(ctx,page,url)
        source=page.content();state=state_from(source)
        if (state.get('channel') or {}).get('channelUid')!=CHANNEL_UID:raise ValueError('공식 스토어 채널 불일치')
        data=search_results(source,state,code,url);rows=data.get('simpleProducts')
        if str(data.get('keyword','')).upper()!=code or not isinstance(rows,list) or not isinstance(data.get('totalCount'),int):
            # CSR search can leave the initial inline state empty or stale.
            # Read declared product links, then verify each actual product model.
            ctx.log('초기 검색 데이터 형식이 달라 화면의 공식 상품 링크를 확인합니다.','INFO')
            visible={}
            for attempt in range(40):
                ctx.checkpoint()
                current=urlsplit(page.url)
                if current.hostname!='brand.naver.com' or current.path.rstrip('/')!='/'+STORE+'/search' or parse_qs(current.query).get('q')!=[code]:
                    raise ValueError('공식 품번 검색 화면 주소 불일치')
                body_text=page.locator('body').inner_text()
                if isinstance(body_text,str) and code.casefold() in body_text.casefold() and '에 대한 검색 결과가 없습니다' in body_text:
                    raise ValueError('[검색 결과 0건] '+code)
                for entry in page.locator('a[href]').evaluate_all("(ns)=>ns.map(n=>({href:n.href,text:[n.innerText,n.textContent,n.getAttribute('aria-label'),n.getAttribute('title'),...Array.from(n.querySelectorAll('img'),im=>im.getAttribute('alt')),n.closest('li')?.innerText].filter(Boolean).join(' ')}))"):
                    if not isinstance(entry,dict):continue
                    href=entry.get('href','');label=entry.get('text','')
                    if not re.search(r'(?<![A-Z0-9])'+re.escape(code)+r'(?:[A-Z0-9]{2})?(?![A-Z0-9])',label,re.I):continue
                    parsed=urlsplit(href)
                    match=re.fullmatch('/'+STORE+r'/products/([0-9]+)/?',parsed.path)
                    if parsed.hostname=='brand.naver.com' and match:
                        visible[match[1]]=SITE+'/'+STORE+'/products/'+match[1]
                if visible:break
                page.wait_for_timeout(250)
            if not visible:raise ValueError('검색 화면에서 요청 품번이 확인되는 상품 카드를 찾지 못했습니다: '+code+' / 접근 제한으로 판정한 오류가 아닙니다.')
            if len(visible)>80:raise ValueError('화면 검색 후보 80개 초과: 검색 범위 확인 필요')
            ctx.log('공식 검색 화면 후보 '+str(len(visible))+'개: 상세 모델명으로 요청 품번을 다시 확인합니다.','INFO')
            return visible
        total=data['totalCount']
        for row in rows:
            number=str(row.get('id') or '')
            if not number.isdecimal():raise ValueError('공식 검색 상품번호 누락')
            seen.add(number)
            if matches(model_of(row),code):found[number]=SITE+'/'+STORE+'/products/'+number
        if len(seen)>=total:break
        for href in page.locator('a[href]').evaluate_all('(ns)=>ns.map(n=>n.href)'):
            parsed=urlsplit(href);q=parse_qs(parsed.query)
            if parsed.hostname=='brand.naver.com' and parsed.path=='/'+STORE+'/search' and q.get('q')==[code] and href not in visited and href not in pending:pending.append(href)
        if not pending:raise ValueError('공식 검색 다음 페이지 확인 실패')
    if not found:raise ValueError(('[검색 결과 0건] ' if total==0 else '[검색 결과는 있으나 동일 품번 없음] ')+code)
    return found


def original_image(raw):
    if not isinstance(raw,str):return ''
    p=urlsplit(raw)
    if p.scheme not in ('http','https') or p.username or p.password or '..' in unquote(p.path).split('/'):return ''
    if p.hostname=='castelgolf.cafe24.com' and p.path.startswith('/BG/'):return re.sub(r'^http:', 'https:', raw)
    if p.hostname=='shop-phinf.pstatic.net' and p.scheme=='https':return raw
    return ''


def detail_original(raw):
    direct=original_image(raw)
    if direct:return direct
    if not isinstance(raw,str):return ''
    parsed=urlsplit(raw)
    if parsed.scheme!='https' or parsed.hostname!='proxy-smartstore.naver.net' or parsed.username or parsed.password or not parsed.path.startswith('/img/'):return ''
    encoded=unquote(parsed.path[len('/img/'):])
    if len(encoded)>16000:return ''
    try:
        decoded=base64.b64decode(encoded+'='*(-len(encoded)%4),altchars=b'-_',validate=True).decode('utf-8')
    except (ValueError,UnicodeError,binascii.Error):return ''
    # The proxy path contains the source URL. Use only our verified public
    # original hosts; never export the expiring proxy query/token.
    decoded=decoded if decoded.startswith(('http://','https://')) else 'https://'+decoded
    return original_image(decoded)


def checked(ctx,url,cache,detail=False):
    if not original_image(url):raise ValueError('확인되지 않은 공식 원본 이미지 주소: '+url)
    key=(url,detail)
    if key not in cache:
        earlier=cache.get((url,False))
        cache[key]=earlier if earlier and earlier['status']=='accessible' else check_public_image(url,timeout=15,retries=1,max_bytes=64*1024*1024 if detail else 10000000,checkpoint=ctx.checkpoint)
    result=cache[key]
    if result['status']!='accessible':raise ValueError('공식 원본 이미지 조회 실패: '+url+' / '+', '.join(result['reasons']))
    return result


def gallery(ctx,product,cache):
    rows=sorted(product.get('productImages') or [],key=lambda r:(r.get('imageType')!='REPRESENTATIVE',r.get('order') or 0))
    accepted=[];seen=set()
    for row in rows:
        if row.get('imageType') not in ('REPRESENTATIVE','OPTIONAL'):continue
        url=row.get('url') or ''
        if not url or url in seen:continue
        seen.add(url);result=checked(ctx,url,cache)
        if result['format'] not in ('JPEG','PNG','WEBP') or min(result['width'],result['height'])<300 or max(result['width'],result['height'])/min(result['width'],result['height'])>1.8:continue
        with Image.open(io.BytesIO(result['data'])) as im:
            if getattr(im,'is_animated',False):continue
        accepted.append(url)
    if not accepted:raise ValueError('공식 대표·추가사진 수집 결과 없음')
    return accepted


def detail_urls(contents,model):
    doc=BeautifulSoup(contents.get('renderContent') or '','html.parser');urls=[]
    for node in doc.select('img'):
        anchor=node.find_parent('a',attrs={'data-linkdata':True});raw=''
        if anchor:
            try:raw=json.loads(anchor['data-linkdata']).get('src') or ''
            except (ValueError,TypeError):pass
        if not raw:raw=node.get('data-src') or node.get('src') or ''
        url=detail_original(raw)
        if not url:
            for candidate in (node.get('data-src'),node.get('src')):
                url=detail_original(candidate)
                if url:break
        if not url:raise ValueError('상세 원본 주소 미확인: '+raw[:180])
        p=urlsplit(url)
        if re.search(r'banner|shipping|delivery|coupon|notice|/event/|배송|교환|반품',p.path,re.I):continue
        if p.hostname=='castelgolf.cafe24.com' and '/'+model+'/' not in p.path:continue
        if url not in urls:urls.append(url)
    if not urls:raise ValueError('해당 상품 상세 본문 이미지 없음')
    return urls


def detail(ctx,contents,model,cache):
    parts=[]
    for url in detail_urls(contents,model):
        checked(ctx,url,cache,True)
        parts.append('<img src="'+html.escape(url,quote=True)+'" alt="상품 상세" style="display:block;width:100%;height:auto;margin:0 auto">')
    return '<div style="width:100%;max-width:780px;margin:0 auto;text-align:center">'+''.join(parts)+'</div>'


def color_info(product,code):
    model=model_of(product);groups=product.get('options') or []
    if any(str(g.get('groupName','')).strip().upper() in ('색상','컬러','COLOR') for g in groups):raise ValueError('색상 복수 옵션 상품: 색상별 사진 연결 구조 확인 필요')
    suffix=model[len(code):] if model.startswith(code) else ''
    if not suffix and re.fullmatch(r'[A-Z]{6}[0-9]{3}[A-Z0-9]{2}',model):suffix=model[-2:]
    name=str(((product.get('productInfoProvidedNoticeView') or {}).get('basic') or {}).get('색상') or '').strip()
    if name in ('상세설명에 표시','상세페이지 참조','상세설명참조'):name=''
    if not suffix and not name:raise ValueError('공식 색상명/색상코드 확인 실패')
    return dict(color=name or suffix,color_name=name,color_code=suffix)


def sizes(product):
    position=next((i+1 for i,g in enumerate(product.get('options') or []) if str(g.get('groupName','')).strip().upper() in ('사이즈','SIZE')),None)
    if position is None:return ''
    return ','.join(dict.fromkeys(str(r.get('optionName'+str(position)) or '') for r in product.get('optionCombinations',[]) if r.get('optionName'+str(position))))


def regular_price(ctx,product):
    m=re.search(r'정상가\s*([0-9,]+)\s*원',str(product.get('name') or ''))
    if m:return money(m[1].replace(',',''))
    ctx.log('공식 독립 정상가 없음: 빈칸','INFO');return None


def chrome_endpoint():
    profile=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'Google/Chrome/User Data' if sys.platform=='win32' else Path.home()/'Library/Application Support/Google/Chrome' if sys.platform=='darwin' else Path.home()/'.config/google-chrome'
    try:
        lines=(profile/'DevToolsActivePort').read_text(encoding='utf-8').splitlines()
        port=int(lines[0]);path=lines[1].strip()
        if 1<=port<=65535 and re.fullmatch(r'/devtools/browser/[A-Za-z0-9-]+',path):return 'ws://127.0.0.1:'+str(port)+path
    except (OSError,ValueError,IndexError):pass
    raise ValueError('기존 Chrome 연결 설정 필요: Chrome의 chrome://inspect/#remote-debugging에서 연결 허용을 켜주세요. 새 Edge나 Chrome 창은 열지 않습니다.')


@contextmanager
def browser_session(ctx,engine):
    if globals().get('_SHARED_CONTEXT') is not None:
        yield _SHARED_CONTEXT
        return
    endpoint=chrome_endpoint()
    ctx.log('까스텔바작 '+REVISION+' / 기존 Chrome 연결: Chrome에 표시되는 허용 버튼을 눌러주세요.','INFO')
    browser=engine.chromium.connect_over_cdp(endpoint,timeout=300000)
    session=browser.new_browser_cdp_session()
    try:session.send('Browser.setDownloadBehavior',{'behavior':'default'})
    finally:session.detach()
    if not browser.contexts:raise ValueError('연결된 Chrome 기본 세션이 없습니다.')
    # Playwright driver shutdown disconnects; never close the user's browser.
    yield browser.contexts[0]


def crawl(ctx):
    if not getattr(ctx,'_broker_worker',False):
        return collect_via_broker(ctx)
    code=str(ctx.product_code).strip().upper()
    if not code:raise ValueError('품번이 비어 있습니다')
    from playwright.sync_api import sync_playwright
    cache={};failures=[];emitted=0
    try:
        with (nullcontext(None) if globals().get('_SHARED_CONTEXT') is not None else sync_playwright()) as engine:
            with browser_session(ctx,engine) as browser:
                page=next((p for p in browser.pages if urlsplit(p.url).hostname=='brand.naver.com' and (urlsplit(p.url).path.rstrip('/')=='/'+STORE or urlsplit(p.url).path.startswith('/'+STORE+'/'))),None)
                if page is None:raise ValueError('연결된 Chrome에서 까스텔바작 공식스토어 탭을 먼저 열어주세요. 다른 탭은 변경하지 않습니다.')
                ctx.stage('까스텔바작 공식 품번 검색: '+code)
                links=discover(ctx,page,code)
                for number,url in links.items():
                    try:
                        ctx.stage('공식 색상별 상품 조회: '+number)
                        product,contents=load_product(ctx,page,url,number,ctx.enabled('detail_page'));model=model_of(product)
                        if str(product.get('id'))!=number or (product.get('channel') or {}).get('channelUid')!=CHANNEL_UID:raise ValueError('공식 상품번호·스토어 불일치')
                        if not matches(model,code):
                            ctx.log('다른 품번 검색 후보 제외: '+number+' / '+model,'INFO');continue
                        color=color_info(product,code)
                        record=dict(product_code=code,product_name=product_name(str(product.get('name') or ''),model),product_url=url,**color)
                        if ctx.enabled('size'):record['size']=sizes(product)
                        if ctx.enabled('price'):record['price']=common_price(ctx,product)
                        if ctx.enabled('regular_price'):record['regular_price']=regular_price(ctx,product)
                        if ctx.enabled('category'):record['category']=str((product.get('category') or {}).get('wholeCategoryName') or '')
                        if ctx.enabled('main_image') or ctx.enabled('additional_images'):
                            photos=gallery(ctx,product,cache)
                            if ctx.enabled('main_image'):record['main_image']=photos[0]
                            extras=photos[1:6] or photos[:1]
                            if ctx.enabled('additional_images'):record['additional_images']=','.join(extras[i%len(extras)] for i in range(5))
                        if ctx.enabled('detail_page'):record['detail_page']=detail(ctx,contents,model,cache)
                        ctx.emit_result(record);emitted+=1
                    except RateLimited:raise
                    except Exception as exc:failures.append(number+' / '+str(exc))
        if failures:raise RuntimeError('일부 상품 수집 미완료: '+' / '.join(failures))
        if not emitted:raise ValueError('공식 동일 품번 수집 결과 없음')
    except Exception as exc:ctx.fail_item(str(exc));raise


def broker_folder():
    home=Path(os.environ.get('CRAWLER_HUB_HOME') or (Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'CrawlerHub'))
    return home/'browser-profiles/castelbajac_official/existing-connection'


def broker_version():return 'castelbajac-persistent-'+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]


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
        except (OSError,ValueError,TimeoutError):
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
                except (OSError,ValueError,TimeoutError):pass
        time.sleep(.2)
    raise ValueError('Chrome 연결 승인 대기 시간이 지났습니다. 연결 허용 창을 확인해주세요. 새 Chrome 창은 열지 않습니다.')



def collect_via_broker(ctx):
    info=ensure_broker(ctx)
    from concurrent.futures import ThreadPoolExecutor
    fields=[f for f in ('size','price','regular_price','category','main_image','additional_images','detail_page') if ctx.enabled(f)]
    pool=ThreadPoolExecutor(max_workers=1)
    future=pool.submit(broker_request,info,'/collect',dict(code=ctx.product_code,fields=fields),600)
    try:
        while not future.done():ctx.checkpoint();time.sleep(.15)
        result=future.result()
    finally:pool.shutdown(wait=False,cancel_futures=True)
    for message,level in result.get('logs',[]):ctx.log(message,level)
    for row in result.get('rows',[]):ctx.emit_result(row)
    if not result.get('ok'):
        error=result.get('error','기존 Chrome 수집 실패');ctx.fail_item(error);raise ValueError(error)


def run_broker():
    global _SHARED_CONTEXT
    from http.server import HTTPServer,BaseHTTPRequestHandler
    from playwright.sync_api import sync_playwright
    import secrets
    folder=broker_folder();folder.mkdir(parents=True,exist_ok=True)
    token=secrets.token_urlsafe(32);version=broker_version();started=time.time()
    class Control:
        _broker_worker=True
        def __init__(self):self.rows=[];self.logs=[];self.fields=[];self.product_code=''
        def enabled(self,key):return key in self.fields
        def checkpoint(self):pass
        def stage(self,message):pass
        def log(self,message,level='INFO'):self.logs.append((str(message),level))
        def fail_item(self,message):self.log(message,'ERROR')
        def emit_result(self,row):self.rows.append(row)
    class Handler(BaseHTTPRequestHandler):
        stop=False
        def log_message(self,*args):pass
        def send(self,data):
            raw=json.dumps(data,ensure_ascii=False).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers()
            try:self.wfile.write(raw)
            except (BrokenPipeError,ConnectionResetError):pass
        def authorized(self):return self.headers.get('X-Crawler-Connection')==token and self.headers.get('Host')=='127.0.0.1:'+str(server.server_port)
        def do_GET(self):
            if not self.authorized():self.send_error(403);return
            self.send(dict(ok=bool(globals().get('_SHARED_CONTEXT')),version=version))
        def do_POST(self):
            if not self.authorized():self.send_error(403);return
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<10000:self.send_error(400);return
            data=json.loads(self.rfile.read(length))
            if self.path=='/stop':Handler.stop=True;self.send(dict(ok=True));return
            if self.path!='/collect':self.send_error(404);return
            ctx=Control();ctx.product_code=str(data.get('code',''));ctx.fields=data.get('fields',[])
            try:crawl(ctx);self.send(dict(ok=True,rows=ctx.rows,logs=ctx.logs))
            except Exception as exc:self.send(dict(ok=False,error=str(exc),rows=ctx.rows,logs=ctx.logs))
    server=HTTPServer(('127.0.0.1',0),Handler);server.timeout=1
    info=dict(port=server.server_port,token=token,version=version,started=started,pid=os.getpid(),ready=False)
    def save():
        target=folder/'connection.json';temp=target.with_suffix('.tmp');temp.write_text(json.dumps(info),encoding='utf-8');temp.replace(target)
    save()
    try:
        with sync_playwright() as engine:
            with browser_session(Control(),engine) as context:
                _SHARED_CONTEXT=context;info['ready']=True;save()
                while not Handler.stop:server.handle_request()
    except Exception as exc:info.update(ready=False,error=str(exc));save()
    finally:_SHARED_CONTEXT=None;server.server_close()


if __name__=='__main__' and sys.argv[1:]==['--existing-chrome-broker']:
    run_broker()
