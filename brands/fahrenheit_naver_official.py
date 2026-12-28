PORTAL_API_VERSION = 1

import hashlib
import html
import io
import json
import math
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager, ExitStack
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from naver_brand_search import search_results
from PIL import Image
from crawler_rules import check_public_image

SITE = 'https://brand.naver.com'
STORE = 'fahrenheit'
REVISION = 'fahrenheit-existing-chrome-background-1'
POLICY = dict(checked_on='2026-11-12', source='https://marketplace.coupang.com/mba/listing',
              min_side=500, max_bytes=10000000, max_aspect=1.8, formats=['JPEG','PNG','WEBP'],
              note='정지 WebP는 사용자 등록 환경 정책. 비율은 프로젝트 보조 기준.')
# 실제 공식 검색 q=FPFAH4203 -> 13763163321, 모델명과 channelUid 대조.
# 사용자가 열어 둔 공식 스토어 탭에서 상품과 본문 응답만 읽는다.
# 색상은 optionCombinations/options, 사진은 productImages. 색감으로 배정하지 않는다.


class ProductNotFound(ValueError):
    """A valid official search completed without an exact model match."""


def state_from(source):
    doc = BeautifulSoup(source,'html.parser')
    for node in doc.find_all('script'):
        text = node.get_text()
        match = re.search(r'window\.__PRELOADED_STATE__\s*=\s*',text)
        if match:
            raw = re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b',lambda m:'null' if m[0]=='undefined' else m[0],text[match.end():])
            data = json.JSONDecoder().raw_decode(raw)[0]
            if (data.get('channel') or {}).get('brandUrl') != STORE:
                raise ValueError('지정한 파렌하이트 네이버 공식 스토어의 응답이 아닙니다.')
            return data
    raise ValueError('공개 스토어 데이터가 없습니다. 접근 제한/페이지 구조를 확인하세요.')


class RateLimited(ValueError):
    def __init__(self, endpoint, retry_after=''):
        self.endpoint=endpoint
        self.retry_after=retry_after
        super().__init__('네이버 HTTP 429 요청 제한 / '+endpoint)


def retry_seconds(value, fallback):
    value=str(value or '').strip()
    if re.fullmatch(r'[0-9]{1,15}',value):
        return int(value)
    try:
        return max(0,math.ceil(parsedate_to_datetime(value).timestamp()-time.time()))
    except (ValueError,TypeError,OverflowError,OSError):
        return fallback


def pause(ctx,page,seconds,reason=''):
    deadline=time.monotonic()+seconds
    last=None
    while True:
        ctx.checkpoint()
        remaining=deadline-time.monotonic()
        if remaining<=0:return
        if reason and math.ceil(remaining)!=last:
            last=math.ceil(remaining)
            ctx.stage(f'{reason} · {last}초 남음')
        page.wait_for_timeout(min(500,math.ceil(remaining*1000)))


def cooldown_file(ctx):
    # All workers share the broker cooldown, including after a reconnect.
    folder=getattr(ctx,'output_dir',None)
    return folder/'.fahrenheit-retry-at' if isinstance(folder,Path) else None


def respect_cooldown(ctx,page):
    marker=cooldown_file(ctx)
    if marker is None or not marker.is_file():return
    remaining=math.ceil(float(marker.read_text(encoding='ascii'))-time.time())
    if remaining>120:
        raise RateLimited(f'이전 품번의 서버 대기 시간 {remaining}초 남음 · 추가 요청 중단')
    if remaining>0:
        pause(ctx,page,remaining,'네이버 HTTP 429 · 이전 품번 요청 제한 대기')


def handle_limit(ctx,page,error,attempt):
    delay=max(3,retry_seconds(error.retry_after,15*2**attempt))
    marker=cooldown_file(ctx)
    if marker is not None:marker.write_text(str(time.time()+delay),encoding='ascii')
    if attempt>=2 or delay>120:
        raise RateLimited(f'{error.endpoint} / 자동 재시도 중단 · {delay}초 이상 지난 뒤 다시 시도하세요.') from error
    message=f'{error} · {delay}초 대기 후 재시도 ({attempt+1}/2)'
    ctx.log(message,'WARNING')
    pause(ctx,page,delay,f'{error} · 재시도 {attempt+1}/2')
    ctx.stage(f'{error.endpoint} 재시도 {attempt+1}/2')


def navigate(ctx,page,url):
    ctx.checkpoint()
    next_request=getattr(page,'_fahrenheit_next_request',None)
    if isinstance(next_request,(float,int)) and next_request>time.monotonic():
        pause(ctx,page,next_request-time.monotonic())
    if isinstance(page.url,str) and not is_store_tab(page.url):
        raise ValueError('수집 중 파렌하이트 탭이 변경되었습니다. 공식 스토어 탭을 열어두세요.')
    response = page.goto(url,wait_until='domcontentloaded',timeout=30000)
    page._fahrenheit_next_request=time.monotonic()+2.5
    ctx.checkpoint()
    if response and response.status==429:
        raise RateLimited('검색 페이지' if '/search?' in url else '상품 페이지',response.headers.get('retry-after'))
    if response and response.status in (401,403):
        raise ValueError('네이버 접근 제한 HTTP '+str(response.status)+' / 제한을 우회하지 않고 중단합니다.')
    if response and response.status >= 400:
        raise ValueError('네이버 페이지 HTTP '+str(response.status)+' / '+url)
    parsed = urlsplit(page.url)
    if parsed.hostname != 'brand.naver.com' or not parsed.path.startswith('/'+STORE+'/'):
        raise ValueError('지정한 공식 스토어 외부로 이동했습니다.')


def discover(ctx,page,code):
    pending = [SITE+'/'+STORE+'/search?'+urlencode({'q':code,'ignoreExp':1})]
    visited, seen, found = set(),set(),{}
    channel_uid = None
    models = set()
    total = None
    while pending:
        url = pending.pop(0)
        if url in visited:continue
        if len(visited)>=30:raise ValueError('검색 페이지 안전 한도 초과')
        visited.add(url)
        for attempt in range(3):
            try:
                navigate(ctx,page,url)
                break
            except RateLimited as exc:
                handle_limit(ctx,page,exc,attempt)
        source = page.content()
        state = state_from(source)
        search = search_results(source,state,code,url)
        channel_uid = (state.get('channel') or {}).get('channelUid')
        if not channel_uid:raise ValueError('공식 스토어 채널 식별자 누락')
        rows = search.get('simpleProducts')
        if search.get('keyword','').upper()!=code or not isinstance(rows,list) or not isinstance(search.get('totalCount'),int):
            raise ValueError('공식 품번 검색 응답/검색어 확인 실패')
        if total is not None and total!=search['totalCount']:
            raise ValueError('검색 중 상품 수가 변경됐습니다. 다시 실행하세요.')
        total = search['totalCount']
        for row in rows:
            number = str(row.get('id') or '')
            if not number.isdecimal():raise ValueError('공식 검색 상품번호 누락')
            seen.add(number)
            model = str((row.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip().upper()
            models.add(model or '모델명 미표시')
            if model==code:
                found[number] = SITE+'/'+STORE+'/products/'+number
        if len(seen)>=total:break
        for href in page.locator('a[href]').evaluate_all('(ns)=>ns.map(n=>n.href)'):
            parsed = urlsplit(href);q = parse_qs(parsed.query)
            if parsed.hostname=='brand.naver.com' and parsed.path=='/'+STORE+'/search' and q.get('q')==[code] and href not in visited:
                pending.append(href)
        if not pending:raise ValueError('검색 결과는 더 있으나 다음 페이지 링크를 확인할 수 없습니다. 일부만 완료하지 않습니다.')
    if not found:
        if total==0:
            raise ProductNotFound('[검색 결과 0건] '+code+' / 정상 공식 검색 응답 0건')
        raise ProductNotFound('[품번 일치 실패] '+code+' / 검색 '+str(total)+'건은 조회됐으나 공식 모델명이 일치하지 않습니다. 조회 모델명: '+', '.join(sorted(models)))
    ctx.log('공식 검색 확인: '+code+' / 검색 '+str(total)+'건, 정확한 모델명 일치 '+str(len(found))+'건','INFO')
    if not channel_uid:raise ValueError('공식 스토어 채널 식별자 누락')
    return found,channel_uid


def resolve_product(ctx,page,code):
    try:
        links,channel=discover(ctx,page,code)
        return links,channel,code
    except ProductNotFound as original:
        if len(code)<2:raise
        model=code[:-1]
        ctx.log(str(original)+' / 끝자리 한 글자 제외 후 공식 모델 재조회: '+model,'INFO')
        ctx.stage('공식 모델 재조회: '+model)
        try:
            links,channel=discover(ctx,page,model)
        except ProductNotFound as fallback:
            raise ProductNotFound('입력 품번과 끝자리 제외 품번 모두 공식 모델 일치 없음 / '+str(original)+' / '+str(fallback)) from fallback
        ctx.log('공식 모델 확인: '+code+' → '+model,'SUCCESS')
        return links,channel,model


class Retryable419(ValueError):
    pass


def load_product(ctx,page,url,captured):
    for attempt in range(3):
        ctx.checkpoint();captured.clear()
        try:
            navigate(ctx,page,url)
            product=wait_data(ctx,page,captured,'product')
            contents=wait_data(ctx,page,captured,'contents') if ctx.enabled('detail_page') else None
            return product,contents
        except RateLimited as exc:
            handle_limit(ctx,page,exc,attempt)
        except Retryable419 as exc:
            if attempt==2:raise Retryable419(str(exc)+' / 419 재시도 2회 후에도 실패') from exc
            ctx.log(str(exc)+' / 상품 페이지 재시도 '+str(attempt+1)+'/2','WARNING')
            # 일반 페이지 재방문만 수행하며 인증/보안 제한은 우회하지 않는다.
            page.wait_for_timeout((attempt+1)*2000)


def wait_data(ctx,page,captured,key):
    deadline = time.monotonic()+25
    while True:
        ctx.checkpoint()
        if captured.get('rate_limit'):raise captured['rate_limit']
        if captured.get('error'):
            error=captured['error']
            raise error if isinstance(error,Exception) else ValueError(error)
        if key in captured:return captured[key]
        if time.monotonic()>deadline:raise ValueError('공식 '+key+' 응답 로딩 시간 초과')
        page.wait_for_timeout(100)


def color_rows(product):
    groups = product.get('options') or []
    position = next((i+1 for i,v in enumerate(groups) if str(v.get('groupName','')).strip().upper() in ('색상','컬러','COLOR')),None)
    if position is None:raise ValueError('공식 색상 옵션 그룹 확인 실패')
    rows = product.get('optionCombinations') or []
    labels = list(dict.fromkeys(str(row.get('optionName'+str(position)) or '').strip() for row in rows))
    labels = [label for label in labels if label]
    if not labels:raise ValueError('공식 색상 후보 없음')
    colors = []
    for label in labels:
        match = re.fullmatch(r'([A-Z0-9]+)\((.+)\)',label)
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
    value=re.sub(r'\[[^\]]*\]', ' ', value)
    value=re.sub(r'[\[(]\s*'+re.escape(code)+r'\s*[\])]', ' ', value, flags=re.I)
    value=re.sub(r'(?<![A-Z0-9_-])'+re.escape(code)+r'(?![A-Z0-9_-])',' ',value,flags=re.I)
    for alias in ('파렌하이트','FAHRENHEIT'):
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
    parsed = urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in ('shop-phinf.pstatic.net','images.styleid.co.kr'):
        raise ValueError('확인되지 않은 상품 이미지 호스트: '+url)
    key=(url,detail)
    if key not in cache:
        earlier=cache.get((url,False))
        cache[key]=earlier if detail and earlier and earlier['status']=='accessible' else check_public_image(url,timeout=12,retries=1,max_bytes=64*1024*1024 if detail else 10000000,checkpoint=ctx.checkpoint)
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


def detail(ctx,product,contents,code,cache):
    parts,seen=[],set()
    doc=BeautifulSoup(contents.get('renderContent') or '','html.parser')
    for node in doc.select('img'):
        url=node.get('data-src') or node.get('src') or ''
        parsed=urlsplit(url)
        # 실제 상품 폴더만 채택. event, styleid_public/info의 공통/배송/관리 이미지는 요청하지 않음.
        if parsed.hostname!='images.styleid.co.kr' or not parsed.path.startswith('/swnetworks/styleid_img/frht/') or '/'+code+'/' not in parsed.path:continue
        if url in seen:continue
        seen.add(url)
        if public_image(ctx,url,cache,detail=True):parts.append('<p><img src="'+html.escape(url,quote=True)+'" alt="상품 상세" style="max-width:100%;height:auto"></p>')
    if not parts:raise ValueError('품번과 연결된 공식 상세 이미지 수집 실패: '+code)
    value='<div>'+''.join(parts)+'</div>' if parts else ''
    if len(value.encode('utf-16-le'))//2>32767:raise ValueError('상세 HTML Excel 셀 한도 초과')
    return value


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


CHROME_SETUP = '[기존 Chrome 연결 설정 필요] Chrome에서 chrome://inspect/#remote-debugging 연결 허용을 켜고 https://brand.naver.com/fahrenheit 탭을 열어두세요.'


@contextmanager
def naver_browser_session(ctx,setup=CHROME_SETUP):
    import inspect
    from playwright.sync_api import sync_playwright
    endpoint=chrome_endpoint(existing_chrome_profile())
    if not endpoint:raise ValueError(setup)
    ctx.checkpoint()
    ctx.stage('기존 Chrome 연결 승인 대기 · 허용 후 다음 품번에도 같은 연결을 유지합니다')
    with sync_playwright() as runtime:
        options={'timeout':300000}
        if 'no_defaults' in inspect.signature(runtime.chromium.connect_over_cdp).parameters:
            options['no_defaults']=True
        try:
            browser=runtime.chromium.connect_over_cdp(endpoint,**options)
        except Exception as exc:
            raise ValueError('기존 Chrome 연결 실패 · Chrome에서 원격 디버깅 허용 창과 연결 설정을 확인하세요.') from exc
        if not browser.contexts:raise ValueError('기존 Chrome 기본 세션을 찾지 못했습니다.')
        ctx.log('기존 Chrome에 연결했습니다. 품번이 바뀌어도 연결을 유지합니다.','SUCCESS')
        yield browser.contexts[0]


def is_store_tab(url):
    parsed=urlsplit(url)
    return (parsed.scheme=='https' and parsed.hostname=='brand.naver.com'
            and (parsed.path.rstrip('/')=='/'+STORE or parsed.path.startswith('/'+STORE+'/')))


def existing_product_tab(browser):
    for page in browser.pages:
        if is_store_tab(page.url):return page
    raise ValueError('[파렌하이트 탭 필요] 기존 Chrome에서 https://brand.naver.com/fahrenheit 탭을 열어두세요. 다른 탭은 사용하지 않습니다.')


@contextmanager
def background_store_tab(ctx,browser,page=None):
    if page is None:page=existing_product_tab(browser)
    session=None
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


# The hub starts one worker per SKU. Only this local process keeps the approved
# Chrome connection. The worker still owns image validation and all output.
def broker_folder(script=__file__):
    home = Path(os.environ.get('CRAWLER_HUB_HOME') or (Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'CrawlerHub'))
    return home/'browser-profiles'/Path(script).stem/'existing-connection'


def broker_version(script=__file__):
    digest=hashlib.sha256(Path(script).read_bytes())
    if script!=__file__:digest.update(Path(__file__).read_bytes())
    return Path(script).stem+'-'+digest.hexdigest()[:16]


def broker_info(folder=None):
    try:
        info = json.loads(((folder or broker_folder())/'connection.json').read_text('utf-8'))
        if not isinstance(info,dict) or not isinstance(info.get('port'),int) or not 1<=info['port']<=65535:return None
        if not re.fullmatch(r'[A-Za-z0-9_-]{24,100}',info.get('token','')):return None
        return info
    except (OSError,ValueError,TypeError):
        return None


def packet(data):
    return (json.dumps(data,ensure_ascii=False)+'\n').encode('utf-8')


def broker_request(info,action,ctx=None,code=None):
    import socket
    request = dict(token=info['token'],action=action)
    if code is not None:
        request.update(code=code,detail=ctx.enabled('detail_page'))
    with socket.create_connection(('127.0.0.1',info['port']),timeout=5) as sock:
        sock.sendall(packet(request))
        if ctx is not None:sock.settimeout(330)
        with sock.makefile('rb') as stream:
            while True:
                line=stream.readline(32*1024*1024)
                if not line:raise ConnectionError('기존 Chrome 연결이 종료됐습니다. 스토어 탭과 연결 허용 상태를 확인하세요.')
                if not line.endswith(b'\n'):raise ValueError('상품 응답 크기가 로컬 전송 한도를 초과했습니다.')
                event=json.loads(line)
                if 'error' in event:raise ValueError(event['error'])
                if 'result' in event:return event['result']
                if 'stage' in event:ctx.stage(event['stage'])
                elif 'log' in event:ctx.log(event['log'],event['level'])
                elif 'checkpoint' in event:
                    ctx.checkpoint()
                    sock.sendall(b'ok\n')


def ensure_broker(ctx,*,script=__file__,setup=CHROME_SETUP):
    # Keep the browser helper and the approved connection isolated per adapter.
    folder=broker_folder(script)
    folder.mkdir(parents=True,exist_ok=True)
    version=broker_version(script)
    info=broker_info(folder)
    if info:
        try:
            if broker_request(info,'health')==version:
                return info
            broker_request(info,'stop')
        except TimeoutError as exc:
            raise ValueError('기존 Chrome 수집 연결이 사용 중입니다. 잠시 후 다시 시도하세요.') from exc
        except (ConnectionError,ValueError):
            pass
    if not chrome_endpoint(existing_chrome_profile()):
        raise ValueError(setup)
    # Naver jobs are serialized by the hub. A second worker waiting for startup
    # must not start a second CDP connection or prompt for another approval.
    lock=folder/'starting.lock'
    try:
        if time.time()-lock.stat().st_mtime>60:lock.unlink(missing_ok=True)
    except FileNotFoundError:
        pass
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        owner=False
    else:
        owner=True
    try:
        if owner and broker_info(folder) in (None,info):
            flags=getattr(subprocess,'DETACHED_PROCESS',0)|getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0)
            env=dict(os.environ)
            sdk_dir=str(Path(sys.modules['crawler_rules'].__file__).resolve().parent)
            env['PYTHONPATH']=sdk_dir+(os.pathsep+env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
            subprocess.Popen([sys.executable,'-B',str(Path(script).resolve()),'--existing-chrome-broker'],
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             creationflags=flags,start_new_session=os.name!='nt',env=env,cwd=folder)
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            ctx.checkpoint()
            current=broker_info(folder)
            if current and current!=info and current.get('version')==version:
                return current
            time.sleep(.1)
        raise ValueError('기존 Chrome 연결 도우미가 시작되지 않았습니다. 업데이트와 실행 환경을 확인하세요.')
    finally:
        if owner:lock.unlink(missing_ok=True)


def broker_collect(ctx,code):
    info=ensure_broker(ctx)
    ctx.stage('기존 Chrome에서 파렌하이트 수집 · '+code)
    return broker_request(info,'collect',ctx,code)


def run_existing_chrome_broker(*,script=__file__,setup=CHROME_SETUP,collect=None):
    import secrets
    from socketserver import StreamRequestHandler,TCPServer
    folder=broker_folder(script)
    folder.mkdir(parents=True,exist_ok=True)
    token=secrets.token_urlsafe(32)
    version=broker_version(script)

    # All browser operations stay on the same thread. The worker acknowledges
    # checkpoints so pausing or terminating a job also stops new navigations.
    class Handler(StreamRequestHandler):
        timeout=5
        output_dir=folder
        def enabled(self,key):
            return key=='detail_page' and self.detail
        def stage(self,message):
            self.wfile.write(packet(dict(stage=message)))
        def log(self,message,level='INFO'):
            self.wfile.write(packet(dict(log=message,level=level)))
        def checkpoint(self):
            self.wfile.write(packet(dict(checkpoint=True)))
            if self.rfile.readline(4)!=b'ok\n':raise ConnectionAbortedError('수집 작업이 중지되었습니다.')
        def handle(self):
            try:
                data=json.loads(self.rfile.readline(8192))
                if not isinstance(data,dict) or not secrets.compare_digest(str(data.get('token','')),token):return
                action=data.get('action')
                if action=='health':
                    result=version
                elif action=='stop':
                    server.stop=True
                    result=True
                elif action=='collect':
                    code=str(data.get('code') or '').strip().upper()
                    if not code:raise ValueError('품번이 비어 있습니다.')
                    self.connection.settimeout(1800)
                    self.detail=data.get('detail') is True
                    if server.context is not None:
                        # Flush pending CDP events before scanning the user's current tabs.
                        try:server.context.browser.new_browser_cdp_session().detach()
                        except Exception:
                            stack.close()
                            server.context=None
                    if server.context is None:
                        server.context=stack.enter_context(naver_browser_session(self,setup))
                    result=(collect or collect_browser_items)(self,server.context,code)
                else:return
                self.wfile.write(packet(dict(result=result)))
            except (ConnectionError,TimeoutError):
                return
            except Exception as exc:
                self.wfile.write(packet(dict(error=str(exc))))

    class SessionServer(TCPServer):
        def handle_timeout(self):
            self.stop=True

    with SessionServer(('127.0.0.1',0),Handler) as server, ExitStack() as stack:
        server.context=None
        server.stop=False
        server.timeout=1800
        info=dict(token=token,version=version,port=server.server_address[1],pid=os.getpid())
        path=folder/'connection.json'
        temp=folder/('connection-'+str(os.getpid())+'.tmp')
        temp.write_bytes(packet(info))
        temp.replace(path)
        try:
            while not server.stop:
                server.handle_request()
        finally:
            if broker_info(folder)==info:path.unlink(missing_ok=True)


def read_official_product(ctx,page,number,url,channel_uid,model_code):
    captured={}
    expected='/n/v2/channels/'+channel_uid+'/products/'+number

    def receive(response):
        parsed=urlsplit(response.url)
        if parsed.scheme!='https' or parsed.hostname!='brand.naver.com':return
        if parsed.path==expected:key='product'
        elif parsed.path.startswith(expected+'/contents/') and ctx.enabled('detail_page'):key='contents'
        else:return
        try:
            if response.status==429:
                endpoint='상품 정보(product)' if key=='product' else '상세 본문(contents)'
                captured['rate_limit']=RateLimited(endpoint+' '+number,response.headers.get('retry-after'))
                return
            if response.status==419:raise Retryable419('공식 '+key+' HTTP 419')
            if response.status!=200:raise ValueError('공식 '+key+' HTTP '+str(response.status))
            data=response.body()
            if len(data)>6000000:raise ValueError('공식 응답 크기 한도 초과')
            captured[key]=json.loads(data)
        except Exception as exc:
            captured['error']=exc

    page.on('response',receive)
    try:
        ctx.stage('공식 상품 조회: '+number)
        product,contents=load_product(ctx,page,url,captured)
    finally:
        page.remove_listener('response',receive)
    if (str(product.get('id'))!=number or (product.get('channel') or {}).get('channelUid')!=channel_uid
            or str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip().upper()!=model_code):
        raise ValueError('상품번호/공식 모델명/스토어 불일치')
    # Transfer only product fields used by the worker, never the browser session.
    fields=('id','name','options','optionCombinations','salePrice','productImages')
    selected={key:product[key] for key in fields if key in product}
    selected['category']={'wholeCategoryName':(product.get('category') or {}).get('wholeCategoryName')}
    benefits=product.get('benefitsView') or {}
    if 'discountedSalePrice' in benefits:
        selected['benefitsView']={'discountedSalePrice':benefits['discountedSalePrice']}
    return dict(number=number,url=url,model_code=model_code,product=selected,
                contents={'renderContent':(contents or {}).get('renderContent')})


def collect_browser_items(ctx,browser,code):
    items=[]
    with background_store_tab(ctx,browser) as page:
        respect_cooldown(ctx,page)
        ctx.stage('파렌하이트 네이버 공식 품번 검색: '+code)
        links,channel_uid,model_code=resolve_product(ctx,page,code)
        for number,url in links.items():
            try:
                items.append(read_official_product(ctx,page,number,url,channel_uid,model_code))
            except (RateLimited,ConnectionError):
                raise
            except Exception as exc:
                items.append(dict(number=number,error=str(exc)))
    return items


def crawl(ctx):
    code=str(ctx.product_code).strip().upper()
    if not code:raise ValueError('품번이 비어 있습니다.')
    ctx.log('파렌하이트 네이버 공식 '+REVISION,'INFO')
    if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):raise ValueError('수동 매핑은 대표 또는 추가이미지 선택이 필요합니다.')
    failures=[];records=[];palette=[];images=[];fragments=[];cache={}
    try:
        items=broker_collect(ctx,code)
    except Exception as exc:
        ctx.fail_item(str(exc));raise
    for item in items:
        number=item['number']
        if 'error' in item:
            failures.append('상품 '+number+' / '+item['error'])
            continue
        product,contents,model_code=item['product'],item['contents'],item['model_code']
        ctx.checkpoint()
        try:
            colors,color_position,labels=color_rows(product)
            for color,label in zip(colors,labels):
                if ctx.enabled('size'):
                    position=next((i+1 for i,v in enumerate(product.get('options') or []) if str(v.get('groupName','')).strip().upper() in ('사이즈','SIZE')),None)
                    color['size']=','.join(dict.fromkeys(str(row.get('optionName'+str(position)) or '').strip() for row in product.get('optionCombinations',[]) if row.get('optionName'+str(color_position))==label and row.get('optionName'+str(position)))) if position else ''
                if color not in palette:palette.append(color)
            record=dict(product_code=code,product_name=product_name(str(product.get('name') or ''),model_code),product_url=item['url'],**{'공식 모델명':model_code})
            if not record['product_name']:raise ValueError('공식 상품명 누락')
            if ctx.enabled('size'):record['size']=common_sizes(ctx,product,color_position,labels)
            if ctx.enabled('price'):record['price']=common_price(ctx,product)
            if ctx.enabled('regular_price'):
                record['regular_price']=None;ctx.log('독립 정상가 필드 미확인: salePrice를 정상가로 대체하지 않습니다.','WARNING')
            if ctx.enabled('category'):record['category']=str((product.get('category') or {}).get('wholeCategoryName') or '')
            if ctx.enabled('detail_page'):
                markup=detail(ctx,product,contents,model_code,cache)
                if markup and markup not in fragments:fragments.append(markup)
            for image in gallery(ctx,product,cache):
                if image not in images:images.append(image)
            records.append(record)
        except Exception as exc:
            failures.append('상품 '+number+' / '+str(exc))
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


if __name__=='__main__' and sys.argv[1:]==['--existing-chrome-broker']:
    run_existing_chrome_broker()
