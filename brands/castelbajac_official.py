PORTAL_API_VERSION = 1
import hashlib
import base64
import binascii
import html
import io
from contextlib import contextmanager
import json
import re
import time
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs,urlencode,urlsplit,urljoin,unquote
from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image,gallery_slots
SITE='https://brand.naver.com'
STORE='castelbajac'
CHANNEL_UID='2sWDwtZKadOpe9nfngD2U'
REVISION='2026-12-04-castelbajac-7-api-fallback'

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


def wait_data(ctx,page,captured,key,seconds=25):
    deadline=time.monotonic()+seconds
    while True:
        ctx.checkpoint()
        if captured.get('rate_limit'):raise RateLimited(**captured['rate_limit'])
        if captured.get('error'):raise ValueError(captured['error'])
        if key in captured:return captured[key]
        if time.monotonic()>deadline:raise ValueError('공식 '+key+' 응답 로딩 시간 초과')
        page.wait_for_timeout(100)


FETCH_JS='''async (u)=>{const r=await fetch(u,{credentials:'include',headers:{accept:'application/json, text/plain, */*'}});
return {status:r.status,retry:r.headers.get('retry-after')||'',text:(await r.text()).slice(0,6000001)}}'''


def page_json(ctx,page,path,label):
    """화면이 공식 API를 스스로 부르지 않을 때(2026-12 네이버 화면 개편 이후 확인) 같은 페이지에서 같은 공식 API를 한 번 직접 조회."""
    ctx.checkpoint();answer=page.evaluate(FETCH_JS,SITE+path);ctx.checkpoint()
    if answer['status']==429:raise RateLimited(label,answer.get('retry') or '')
    if answer['status']!=200:raise ValueError('공식 '+label+' HTTP '+str(answer['status']))
    if len(answer['text'])>6000000:raise ValueError('공식 응답 크기 한도 초과')
    return json.loads(answer['text'])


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
            try:product=wait_data(ctx,page,captured,'product',15)
            except ValueError as exc:
                if '시간 초과' not in str(exc):raise
                ctx.log('화면이 상품 API를 부르지 않음 → 같은 페이지에서 공식 상품 API 직접 조회: '+number,'INFO')
                product=page_json(ctx,page,expected+'?withWindow=false','PRODUCT '+number)
            contents=None
            if wants_detail:
                try:contents=wait_data(ctx,page,captured,'contents',8)
                except ValueError as exc:
                    if '시간 초과' not in str(exc):raise
                    origin=str(product.get('productNo') or '')
                    if not origin.isdecimal():raise ValueError('공식 원상품번호(productNo) 없음: 상세 조회 불가')
                    ctx.log('상세 본문 API 직접 조회: '+number,'INFO')
                    contents=page_json(ctx,page,expected+'/contents/'+origin+'/PC?isResponsive=true','CONTENTS '+number)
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
    pending=[SITE+'/'+STORE+'/search?'+urlencode({'q':code})];visited=set();found={};seen=set();total=None
    while pending:
        url=pending.pop(0)
        if url in visited:continue
        if len(visited)>=30:raise ValueError('공식 검색 페이지 한도 초과')
        visited.add(url);navigate(ctx,page,url);state=state_from(page.content())
        if (state.get('channel') or {}).get('channelUid')!=CHANNEL_UID:raise ValueError('공식 스토어 채널 불일치')
        data=state.get('keywordSearch') or {};rows=data.get('simpleProducts')
        if str(data.get('keyword','')).upper()!=code or not isinstance(rows,list) or not isinstance(data.get('totalCount'),int):raise ValueError('공식 검색 응답 형식 확인 실패')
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


NOISE_API=re.compile(r'/ambulance/|/product-logs/|/aitems/|/recommends/|/reviews/|/review-events/|/keeps|/keep-stores|/marketing|'
                     r'/live/|/talktalk/|/bundle-deliveries/|/vertical-inventory|/naver-membership|/pay/|/search-keyword/|'
                     r'/target-condition/|/relation-products/|/bs-product-collection/|/simple-products|/lounges/|/browser-cache/|'
                     r'/ranking-nudge|/grade-benefits|/customer-collects/|/delivery-address|/todayDispatch|/simulator-prediction')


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


def detail_urls(contents,model,skipped=None):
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
        if not url:
            # 만료 토큰 프록시 등 공식 원본으로 풀 수 없는 이미지는 그 한 장만 제외(상품 전체 실패로 만들지 않음)
            if skipped is not None:skipped.append(raw[:180]);continue
            raise ValueError('상세 원본 주소 미확인: '+raw[:180])
        p=urlsplit(url)
        if re.search(r'banner|shipping|delivery|coupon|notice|/event/|배송|교환|반품',p.path,re.I):continue
        if p.hostname=='castelgolf.cafe24.com' and '/'+model+'/' not in p.path:continue
        if url not in urls:urls.append(url)
    if not urls:raise ValueError('해당 상품 상세 본문 이미지 없음')
    return urls


def detail(ctx,contents,model,cache):
    parts=[];skipped=[]
    urls=detail_urls(contents,model,skipped)
    for raw in skipped:ctx.log('상세 이미지 원본 주소 확인 불가로 이 이미지만 제외: '+raw,'WARNING')
    for url in urls:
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


@contextmanager
def browser_session(ctx,engine):
    ctx.log('까스텔바작 '+REVISION+' / Edge 실행 (기존 성공 방식)','INFO')
    try:browser=engine.chromium.launch(headless=True,channel='msedge')
    except Exception as exc:raise ValueError('Microsoft Edge 실행 실패: '+str(exc)) from exc
    try:yield browser.new_context()
    finally:browser.close()


def crawl(ctx):
    code=str(ctx.product_code).strip().upper()
    if not code:raise ValueError('품번이 비어 있습니다')
    from playwright.sync_api import sync_playwright
    cache={};failures=[];emitted=0
    try:
        with sync_playwright() as engine:
            with browser_session(ctx,engine) as browser:
                page=browser.pages[0] if browser.pages else browser.new_page();page.set_default_timeout(15000)
                def route(request):
                    parsed=urlsplit(request.request.url);path=parsed.path
                    if request.request.resource_type in ('image','media','font'):return request.abort()
                    if parsed.hostname=='brand.naver.com' and path.startswith('/n/'):
                        # 화면 설정·회원·카테고리 API를 막으면 화면이 상품 API를 부르지 않는 경우가 있어(2026-12) 분석·추천·리뷰 등만 차단
                        if NOISE_API.search(path):return request.abort()
                        if '/contents/' in path and not ctx.enabled('detail_page'):return request.abort()
                    return request.continue_()
                page.route('**/*',route);ctx.stage('까스텔바작 공식 품번 검색: '+code)
                links=discover(ctx,page,code)
                for number,url in links.items():
                    try:
                        ctx.stage('공식 색상별 상품 조회: '+number)
                        product,contents=load_product(ctx,page,url,number,ctx.enabled('detail_page'));model=model_of(product)
                        if str(product.get('id'))!=number or (product.get('channel') or {}).get('channelUid')!=CHANNEL_UID or not matches(model,code):raise ValueError('공식 상품번호·스토어·품번 불일치')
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
