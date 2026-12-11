PORTAL_API_VERSION = 1
"""마운티아 디지털 워크북: 로그인된 기존 Chrome으로 상품 원문을 읽습니다."""
import hashlib,html,io,json,os,re,subprocess,sys,time
from pathlib import Path
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs,urlencode,urljoin,urlsplit,unquote
from urllib.request import build_opener
from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image

SITE='https://digitalworkbook.mountia.com'
HOST='digitalworkbook.mountia.com'
REVISION='2026-12-11-mountia-workbook-2'

# Use Chrome's own authenticated HTTPS connection, like the site's photo button.
# APIRequestContext has a separate TLS client/trust store and may reject a
# certificate chain that the already logged-in Chrome can use normally.
PHOTO_MANIFEST_JS=r'''async (base) => {
    if (location.origin !== 'https://digitalworkbook.mountia.com' ||
        location.pathname.replace(/\/+$/, '') !== '/productview' ||
        (new URL(location.href).searchParams.get('PROD_CD') || '').toUpperCase() !== base)
        return {error: 'origin'};
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 30000);
    try {
        const response = await fetch('/dn/ajax_downloadzip.asp?PROD_CD=' + encodeURIComponent(base), {
            method: 'POST', credentials: 'same-origin', mode: 'same-origin',
            cache: 'no-store', redirect: 'error', signal: controller.signal,
            headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}
        });
        if (!response.ok) return {error: 'http', status: response.status};
        if (Number(response.headers.get('content-length')) > 4000000) return {error: 'large'};
        const text = await response.text();
        if (text.length > 4000000) return {error: 'large'};
        let manifest;
        try { manifest = JSON.parse(text); } catch (_) { return {error: 'json'}; }
        if (!manifest || manifest.status !== 'Y' || !Array.isArray(manifest.files) || !manifest.files.length)
            return {error: 'empty'};
        if (manifest.files.length > 1000) return {error: 'large'};
        const files = [];
        for (const row of manifest.files) {
            if (!row || typeof row.url !== 'string') continue;
            try {
                const source = new URL(row.url, location.href);
                if (!['https:', 'http:'].includes(source.protocol)) continue;
                // Only filenames leave the page. Signed URLs, headers and
                // response bodies must never reach a result or error log.
                files.push({name: String(row.name || ''), source_name: source.pathname.split('/').pop()});
            } catch (_) {}
        }
        return files.length ? {files} : {error: 'empty'};
    } catch (_) {
        return {error: controller.signal.aborted ? 'timeout' : 'network'};
    } finally { clearTimeout(timer); }
}'''


def read_photo_manifest(page,base):
    try:result=page.evaluate(PHOTO_MANIFEST_JS,base)
    except Exception:
        # Do not propagate Playwright call logs, which may include auth headers.
        raise ValueError('[사진 목록 조회 실패] Chrome 상품 탭의 연결이 끊겼거나 페이지가 이동했습니다. 다시 실행하세요.') from None
    if not isinstance(result,dict):raise ValueError('[사진 목록 구조 확인 실패] Chrome 응답 형식을 확인하지 못했습니다.')
    error=result.get('error')
    if error=='origin':raise ValueError('[품번 불일치] 사진 목록 요청 전에 워크북 상품 탭이 변경됐습니다.')
    if error=='http':
        status=result.get('status');status=status if isinstance(status,int) and 100<=status<=599 else '확인 불가'
        raise ValueError('[사진 목록 조회 실패] Chrome 다운로드 목록 HTTP '+str(status)+' / 로그인·접속 상태를 확인하세요.')
    reasons={'json':'로그인 상태 또는 사진 목록 JSON을 확인하세요.','empty':'공식 다운로드 목록에 상품 사진이 없습니다.','large':'공식 사진 목록 응답 최대 용량을 초과했습니다.','timeout':'Chrome 사진 목록 응답이 30초 안에 도착하지 않았습니다.','network':'Chrome에서 사진 목록을 요청하지 못했습니다. 해당 탭의 로그인·HTTPS 접속 상태를 확인하세요.'}
    if error:raise ValueError('[사진 목록 조회 실패] '+reasons.get(error,'Chrome 사진 목록 응답을 확인하지 못했습니다.'))
    files=result.get('files')
    if not isinstance(files,list) or not files or len(files)>1000:raise ValueError('[상품 사진 없음] 워크북 다운로드 목록이 비어 있거나 형식이 다릅니다.')
    return [dict(name=str(row.get('name') or ''),source_name=unquote(str(row.get('source_name') or ''))) for row in files if isinstance(row,dict)]


def input_code(value):
    value=str(value or '').strip()
    if value.startswith(('http://','https://')):
        parsed=urlsplit(value);query=parse_qs(parsed.query)
        if parsed.scheme!='https' or parsed.hostname!=HOST or parsed.username or parsed.password or parsed.path.rstrip('/')!='/productview' or len(query.get('PROD_CD',[]))!=1:raise ValueError('마운티아 디지털 워크북 상품 링크를 입력하세요.')
        value=query['PROD_CD'][0]
    found=re.fullmatch(r'([A-Z0-9]{10})(?:[_-]?([A-Z0-9]{2}))?',value.upper())
    if not found:raise ValueError('기본 품번 10자리 또는 품번+색상코드 2자리를 입력하세요.')
    return found[1],found[2] or ''


def product_url(code):
    base,_=input_code(code)
    return SITE+'/productview/?'+urlencode(dict(GRP_NM='',CLTH_KIND_CD='',SESN_NM='',SEX_CD='',listsort='',sKeyword=base,PLAN_YEAR_NM='',PROD_LINE_NM='',pagepath='search',iPage=1,PROD_CD=base))


def workbook_page(context):
    pages=[p for p in context.pages if urlsplit(p.url).hostname==HOST]
    if not pages:raise ValueError('[로그인한 탭 필요] 기존 Chrome에서 마운티아 디지털 워크북에 로그인한 상품 탭을 열어주세요.')
    return next((p for p in pages if urlsplit(p.url).path.startswith('/productview')),pages[0])


def read_browser_product(context,code,needs_images=True):
    base,_=input_code(code);page=workbook_page(context)
    parsed=urlsplit(page.url);current=(parse_qs(parsed.query).get('PROD_CD') or [''])[0].upper()
    if parsed.path.rstrip('/')!='/productview' or current!=base:
        response=page.goto(product_url(base),wait_until='domcontentloaded',timeout=30000)
        if response and response.status in (401,403,429,999):raise ValueError('[내부망 접근 제한] HTTP '+str(response.status)+' / 로그인·접속 상태를 확인하세요.')
    try:page.locator('.productview .info_1').wait_for(state='attached',timeout=15000)
    except Exception:
        if page.locator('input[type="password"]:visible').count():raise ValueError('[로그인 필요] 기존 Chrome에서 마운티아 내부망에 직접 로그인한 뒤 다시 실행하세요.')
        raise ValueError('[상품 본문 미로딩] 요청 품번의 워크북 상품 정보를 확인하지 못했습니다: '+base)
    source=page.locator('.productview').evaluate('el=>el.outerHTML')
    if len(source.encode('utf-8'))>4_000_000:raise ValueError('워크북 상품 원문 최대 용량 초과')
    doc=BeautifulSoup(source,'html.parser')
    text=doc.select_one('.info_1').get_text(' ',strip=True)
    found=re.search(r'제품코드\s*:\s*([A-Z0-9]+)',text,re.I)
    if not found or found[1].upper()!=base:raise ValueError('[품번 불일치] 요청 품번과 워크북 상품 원문이 다릅니다.')
    names=read_photo_manifest(page,base) if needs_images else []
    for node in doc.select('form,input,textarea,script,style,.info_btns'):node.decompose()
    return {'html':str(doc),'url':page.url,'files':names}


def public_image_url(value):
    url=urljoin(SITE,str(value or '').strip());p=urlsplit(url)
    if p.scheme not in ('http','https') or p.hostname not in ('picweb.blackyak.com','picweb.mountia.com','cdn.byn.kr') or p.username or p.password or p.query or p.fragment:return ''
    if p.scheme=='http':url='https:'+url[5:]
    return url


def parse_product(payload,base):
    doc=BeautifulSoup(payload.get('html') or '','html.parser');area=doc.select_one('.productview')
    if not area:raise ValueError('[상품 본문 없음] 로그인 상태와 워크북 상품 페이지를 확인하세요.')
    title=area.select_one('.title .text_01');info=area.select_one('.info_1')
    if not title or not info:raise ValueError('[상품 정보 구조 확인 실패] 제목·품번 영역이 없습니다.')
    info_text=info.get_text('\n',strip=True);found=re.search(r'제품코드\s*:\s*([A-Z0-9]+)',info_text,re.I)
    if not found or found[1].upper()!=base:raise ValueError('[품번 불일치] 워크북 원문과 요청 품번이 다릅니다.')
    def value(label):
        m=re.search(re.escape(label)+r'\s*:\s*([^\n]+)',info_text)
        return m[1].strip().rstrip(',') if m else ''
    labels={}
    for node in area.select('.clname, .row.img + .row'):
        text=node.get_text(' ',strip=True);m=re.fullmatch(r'(.{1,60}?)\s*\(([A-Z0-9]{2})\)',text)
        if m:labels[m[2]]=m[1].strip()
    image_pattern=re.compile(r'^'+re.escape(base)+r'_([A-Z0-9]{2})_(WMain|WDetail)_view_\d+_([A-Z0-9_-]+)\.(?:jpe?g|png|webp)$',re.I)
    folders={};photos={}
    for node in area.select('.row.img img'):
        url=public_image_url(node.get('data-src') or node.get('src'))
        if not url:continue
        filename=urlsplit(url).path.rsplit('/',1)[-1];match=image_pattern.fullmatch(filename)
        if not match:continue
        color=match[1].upper();folder=url.rsplit('/',1)[0]+'/'
        if color in folders and folders[color]!=folder:raise ValueError('[사진 경로 불일치] 같은 색상의 공식 원본 경로가 다릅니다.')
        folders[color]=folder
        if url not in photos.setdefault(color,[]):photos[color].append(url)
    # Filename declarations come from the site's own download manifest. Join
    # them only to a public folder actually declared for the same style/color.
    # Never invent FRONT/BACK/D1 sequences or export temporary signed URLs.
    for file in payload.get('files') or []:
        if not isinstance(file,dict):raise ValueError('공식 사진 목록 구조 확인 실패')
        filename=str(file.get('source_name') or '');match=image_pattern.fullmatch(filename)
        if not match:continue
        color=match[1].upper()
        if color not in folders:continue
        url=public_image_url(urljoin(folders[color],filename))
        if url and url not in photos.setdefault(color,[]):photos[color].append(url)
    for color,urls in photos.items():
        def rank(url):
            name=urlsplit(url).path.rsplit('/',1)[-1];match=image_pattern.fullmatch(name)
            shot=match[3].upper()
            return (0,0,'') if shot=='FRONT' else (1,0,'') if shot=='BACK' else (2,int(shot[1:]),'') if re.fullmatch(r'D\d+',shot) else (3,0,shot)
        urls.sort(key=rank)
    info2=area.select_one('.info_2');details=info2.get_text('\n',strip=True) if info2 else ''
    match=re.search(r'컬러\s*:\s*([^\n]+)',details)
    colors=[v.strip() for v in match[1].split(',') if v.strip()] if match else list(labels)
    if not colors or any(not re.fullmatch(r'[A-Z0-9]{2}',v) for v in colors):raise ValueError('[공식 색상 없음] 워크북 색상 목록 확인 실패')
    price=area.select_one('.title .text_02');text=price.get_text(' ',strip=True) if price else ''
    normal=int(re.sub(r'[^0-9]','',text)) if re.fullmatch(r'[\s₩￦0-9,]+',text) and re.search(r'[1-9]',text) else None
    pieces=[]
    for selector in ('.info_1','.info_2','.info_script_2','.info_sales_2'):
        node=area.select_one(selector)
        if node:
            lines=node.get_text('\n',strip=True)
            if lines:pieces.append('<p>'+html.escape(lines).replace('\n','<br>')+'</p>')
    return dict(code=base,name=title.get_text(' ',strip=True),colors=[dict(color_code=color,color_name=labels.get(color,'')) for color in dict.fromkeys(colors)],size=value('사이즈'),category=value('제품분류'),regular_price=normal,photos=photos,description=''.join(pieces))


def checked(ctx,url,cache,detail=False):
    if not public_image_url(url):raise ValueError('로그인·서명 없이 접근 가능한 공식 사진 주소가 아닙니다.')
    if url not in cache:cache[url]=check_public_image(url,timeout=15,retries=1,max_bytes=30_000_000,checkpoint=ctx.checkpoint)
    result=cache[url]
    if result['status']!='accessible':raise ValueError('[공개 원본 사진 접근 실패] 임시 서명 주소로 대체하지 않습니다: '+url+' / '+', '.join(result.get('reasons',[])))
    if result.get('format') not in ('JPEG','PNG','WEBP'):raise ValueError('공식 사진 실제 형식 미지원: '+url)
    if not detail:
        if len(result['data'])>10_000_000 or min(result['width'],result['height'])<500 or max(result['width'],result['height'])/min(result['width'],result['height'])>1.8:raise ValueError('갤러리 규격 미달: '+url)
        with Image.open(io.BytesIO(result['data'])) as image:
            if getattr(image,'is_animated',False):raise ValueError('움직이는 갤러리 사진 제외')
    return result


def collect_product(ctx,payload,base,requested=''):
    product=parse_product(payload,base);palette=product['colors']
    if requested:palette=[color for color in palette if color['color_code']==requested]
    if not palette:raise ValueError('[요청 색상 없음] '+base+' / '+requested)
    wants=ctx.enabled('main_image') or ctx.enabled('additional_images');body=ctx.enabled('detail_page');cache={}
    ctx.allow_automatic_results=True
    if ctx.enabled('price'):ctx.log('워크북은 카탈로그 가격만 표시하므로 실판매가는 공백으로 수집합니다.','INFO')
    for color in palette:
        code=color['color_code'];urls=product['photos'].get(code,[])
        if wants or body:
            if not urls:raise ValueError('[색상별 공식 사진 없음] '+base+' / '+code)
            ctx.stage('워크북 공개 원본 사진 확인: '+base+' / '+code+' / '+str(len(urls))+'장')
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures=[pool.submit(checked,ctx,url,cache,True) for url in urls]
                for future in futures:ctx.checkpoint();future.result()
        record=dict(product_code=base,product_name=product['name'],product_url=product_url(base),color=color['color_name'] or code,color_name=color['color_name'],color_code=code,**{'원본 상품명':product['name']})
        if ctx.enabled('size'):
            record['size']=product['size'];record['사이즈 확인 범위']='워크북 상품 공통 사이즈 · 색상별 재고 조합 미제공'
        if ctx.enabled('price'):record['price']=None
        if ctx.enabled('regular_price'):record['regular_price']=product['regular_price']
        if ctx.enabled('category'):record['category']=product['category']
        if wants:
            accepted=[];seen=set()
            for url in urls:
                try:result=checked(ctx,url,cache)
                except ValueError as exc:ctx.log(str(exc),'WARNING');continue
                digest=hashlib.sha256(result['data']).hexdigest()
                if digest not in seen:accepted.append(url);seen.add(digest)
            if not accepted:raise ValueError('[유효한 상품 사진 없음] '+base+' / '+code)
            if ctx.enabled('main_image'):record['main_image']=accepted[0]
            if ctx.enabled('additional_images'):
                extras=accepted[1:10] or accepted[:1]
                record['additional_images']=','.join(extras[i%len(extras)] for i in range(max(5,len(extras))))
        if body:
            record['detail_page']='<div><h3>'+html.escape(product['name'])+'</h3>'+''.join('<p><img src="'+html.escape(url,quote=True)+'" alt="상품 상세" style="display:block;max-width:100%;height:auto"></p>' for url in urls)+product['description']+'</div>'
        ctx.emit_result(record)
        ctx.log('워크북 수집 완료: '+base+' / '+code,'SUCCESS')


def broker_collect(ctx,base):
    from concurrent.futures import ThreadPoolExecutor
    info=ensure_broker(ctx)
    payload={'code':base,'images':any(ctx.enabled(k) for k in ('main_image','additional_images','detail_page'))}
    pool=ThreadPoolExecutor(max_workers=1);future=pool.submit(broker_request,info,'/collect',payload,180)
    try:
        while not future.done():ctx.checkpoint();time.sleep(.15)
        result=future.result()
    finally:pool.shutdown(wait=False,cancel_futures=True)
    if not result.get('ok'):raise ValueError(result.get('error') or '워크북 로그인 연결 수집 실패')
    return result['product']


def run_existing_chrome_broker():
    import secrets
    from http.server import BaseHTTPRequestHandler,HTTPServer
    folder=broker_folder();folder.mkdir(parents=True,exist_ok=True);token=secrets.token_urlsafe(32)
    version=broker_version();started=time.time()
    class Control:
        connection_timeout=300000
        def checkpoint(self):pass
        def stage(self,message):pass
        def log(self,*args):pass
    class Handler(BaseHTTPRequestHandler):
        context=None;stop=False
        def log_message(self,*args):pass
        def reply(self,value):
            raw=json.dumps(value,ensure_ascii=False).encode('utf-8');self.send_response(200);self.send_header('Content-Type','application/json;charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.end_headers()
            try:self.wfile.write(raw)
            except (BrokenPipeError,ConnectionResetError):pass
        def authorized(self):return self.headers.get('X-Crawler-Connection')==token and self.headers.get('Host')=='127.0.0.1:'+str(self.server.server_port)
        def do_GET(self):
            if not self.authorized():return self.send_error(403)
            if self.path=='/health':return self.reply({'ok':bool(Handler.context and Handler.context.browser.is_connected()),'version':version})
            self.send_error(404)
        def do_POST(self):
            if not self.authorized():return self.send_error(403)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<=length<10000:return self.send_error(400)
                raw=self.rfile.read(length)
                if self.path=='/stop':Handler.stop=True;return self.reply({'ok':True})
                if self.path!='/collect':return self.send_error(404)
                data=json.loads(raw);base,_=input_code(data['code'])
                product=read_browser_product(Handler.context,base,bool(data.get('images')))
                return self.reply({'ok':True,'product':product})
            except Exception as exc:self.reply({'ok':False,'error':str(exc)})
    server=HTTPServer(('127.0.0.1',0),Handler);server.timeout=1
    info=dict(port=server.server_port,token=token,version=version,started=started,pid=os.getpid(),ready=False)
    def save():
        path=folder/'connection.json';temp=path.with_suffix('.tmp');temp.write_text(json.dumps(info),encoding='utf-8');temp.replace(path)
    save()
    try:
        with browser_session(Control()) as context:
            Handler.context=context;info['ready']=True;save()
            while not Handler.stop and context.browser.is_connected():server.handle_request()
    except Exception as exc:info.update(ready=False,error=str(exc));save()
    finally:server.server_close()


def crawl(ctx):
    try:
        base,requested=input_code(ctx.product_code)
        ctx.stage('로그인한 마운티아 디지털 워크북 조회: '+base)
        payload=broker_collect(ctx,base);collect_product(ctx,payload,base,requested)
    except Exception as exc:ctx.fail_item(str(exc));raise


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
def browser_session(ctx):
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


def broker_folder():
    home=Path(os.environ.get('CRAWLER_HUB_HOME') or (Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'CrawlerHub'))
    return home/'browser-profiles/mountia_workbook/existing-connection'


def broker_version():return 'mountia-workbook-'+hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]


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


if __name__=='__main__' and sys.argv[1:]==['--existing-chrome-broker']:
    run_existing_chrome_broker()
