PORTAL_API_VERSION = 1
"""K2 공식 케이빌리지(k-village.co.kr): 상품컷만 수집하는 독립 어댑터 — 아이더(eider_official, 같은 케이빌리지 구조)와 같은 방식.

- 기본 품번 8자리 = 같은 스타일의 전 색상(검색 + 상품 페이지 색상 링크), 10자리/상품 링크 = 그 색상만.
- 상품컷 DG/DF만 사용, 모델·홍보 이미지 DM은 대표/추가/상세 모두 제외.
- 상세 = 상품컷 + 제품 설명 + 실측표 + 상품고시. 판매가 = 쿠폰 적용 전 판매가(sell-price), 정상가 = tag-price.
- K2 추가(2026-12-21): 카테고리 .location이 비어 있으면 페이지 분류 데이터(groobee cateLNm>cateMNm>cateSNm) 사용,
  제품 설명(goodsSpeci)이 사이트 HTML 따옴표 오류로 잘리면 화면의 MD COMMENT(.product-sig) 원문 사용.
- 2026-12-22 속도: 상품컷 원본이 장당 0.7~2.2MB(2색상 상품 35MB)라 회사망에서 품번당 1분 이상 걸림.
  크기·형식 검사는 파일 앞부분(Range 64KB)의 JPEG 머리 정보로 하고, 안 되면 예전처럼 원본 전체를 받는다.
"""
import hashlib,html,io,json,re
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
from urllib.parse import urljoin,urlsplit,urlunsplit,urlencode,quote
from urllib.request import Request,build_opener,HTTPCookieProcessor
from urllib.error import HTTPError,URLError
from bs4 import BeautifulSoup
from crawler_rules import check_public_image
from PIL import Image
SITE='https://www.k-village.co.kr'
HOSTS=('www.k-village.co.kr','k-village.co.kr')
IMAGE_HOSTS=('contents.k-village.co.kr','contents.k-emall.com')
REVISION='2026-12-22-k2-header-check-1'
class CrawlError(ValueError):pass


def fetch(ctx,url,data=None):
    if urlsplit(url).hostname not in HOSTS:raise CrawlError('K2 공식몰(케이빌리지) 외부 페이지 요청')
    if not hasattr(ctx,'_k2_opener'):ctx._k2_opener=build_opener(HTTPCookieProcessor(CookieJar()))
    headers={'User-Agent':'Mozilla/5.0'}
    if data is not None:
        headers.update({'Content-Type':'application/json; charset=utf-8','X-Requested-With':'XMLHttpRequest'})
        if getattr(ctx,'_k2_csrf',None):headers['X-CSRF-TOKEN']=ctx._k2_csrf
    for attempt in range(2):
        ctx.checkpoint()
        try:
            request=Request(url,data=json.dumps(data).encode() if data is not None else None,headers=headers)
            with ctx._k2_opener.open(request,timeout=20) as r:
                if urlsplit(r.geturl()).hostname not in HOSTS:raise CrawlError('공식몰 외부 이동')
                raw=r.read(8_000_001)
            if len(raw)>8_000_000:raise CrawlError('공식 응답 용량 초과')
            return raw.decode('utf-8-sig')
        except HTTPError as exc:
            if exc.code not in (500,502,503,504) or attempt:raise CrawlError('공식 요청 HTTP '+str(exc.code)+': '+url) from exc
        except (URLError,OSError,TimeoutError) as exc:
            if attempt:raise CrawlError('공식 요청 통신 실패: '+url) from exc
        ctx.log('공식 요청 일시 오류 재시도: '+url,'WARNING')


def api(ctx,path,data=None):
    try:obj=json.loads(fetch(ctx,SITE+path,data))
    except (ValueError,TypeError) as exc:
        if isinstance(exc,CrawlError):raise
        raise CrawlError('공식 API JSON 확인 실패: '+path) from exc
    if obj.get('code')!='000':raise CrawlError('공식 API 확인 실패: '+path+' / '+str(obj.get('message') or obj.get('code')))
    return obj.get('response')


def search(ctx,base):
    doc=BeautifulSoup(fetch(ctx,SITE+'/search?'+urlencode({'keyword':base})),'html.parser')
    csrf=doc.select_one('meta[name="_csrf"]')
    if not csrf or not csrf.get('content'):raise CrawlError('공식 검색 페이지 확인 실패 (검색 0건 아님)')
    ctx._k2_csrf=csrf['content'];found=[];seen_pages=set()
    for page in range(1,31):
        ctx.stage('K2 공식 검색 '+str(page)+'페이지: '+base)
        result=api(ctx,'/search/result',dict(searchType='search',searchTerm=base,displaySize=50,pageNumber=page,searchLine='N',searchSort='rcmn'))
        if not isinstance(result,dict) or not isinstance(result.get('searchResult'),list):raise CrawlError('공식 검색 응답 구조 변경')
        rows=result['searchResult'];signature=tuple(str(r.get('goodsCd')) for r in rows)
        try:total=int(result['totalSize'])
        except (KeyError,ValueError,TypeError):raise CrawlError('공식 검색 건수 확인 실패')
        if not rows and total:raise CrawlError('공식 검색 응답 부분 누락')
        if rows and signature in seen_pages:raise CrawlError('공식 검색 페이지 반복: 누락 방지를 위해 중단')
        seen_pages.add(signature)
        for row in rows:
            candidates=[str(row.get('goodsCd') or '')]+[str(c.get('colrCd') or '') for c in row.get('colrList') or []]
            for sku in candidates:
                if sku[:-2].upper()==base and re.fullmatch(r'[A-Z0-9]+',sku.upper()) and sku.upper() not in found:found.append(sku.upper())
        if page*50>=total:break
    else:raise CrawlError('공식 검색 30페이지 한도 초과')
    if not found:raise CrawlError('K2 공식 검색에 해당 품번 없음: '+base+' / 다른 품번 추천 상품은 제외')
    return found


def input_code(value):
    value=str(value).strip();parsed=urlsplit(value)
    if parsed.hostname:
        match=re.fullmatch(r'/goods/([A-Za-z0-9]+)',parsed.path)
        if parsed.hostname not in HOSTS or not match:raise CrawlError('K2 케이빌리지 상품 링크를 입력하세요.')
        return match[1].upper(),True
    value=value.upper()
    if not re.fullmatch(r'[A-Z0-9]{8}|[A-Z0-9]{10}',value):raise CrawlError('기본 품번 8자리 또는 색상 포함 품번 10자리/공식 상품 링크를 입력하세요.')
    return value,len(value)==10


def value(doc,ident):
    node=doc.find(id=ident)
    return str(node.get('value') or '').strip() if node else ''


def amount(text):
    text=str(text or '').strip().replace(',','')
    return int(text) if re.fullmatch(r'\d+',text) else None


def color_key(text):
    text=str(text).strip().casefold()
    for short,long in [('l/','light'),('d/','dark'),('m/','melange')]:
        if text.startswith(short):text=long+text[len(short):]
    return re.sub(r'[^a-z0-9가-힣]','',text)


def identity(doc,requested):
    sku=value(doc,'goods-cd').upper()
    if not sku:raise CrawlError('공식 상품 페이지 확인 실패: 상품코드 없음 (상품 없음/접근 오류 확인 필요)')
    if sku!=requested:raise CrawlError('요청한 공식 상품과 응답 품번 불일치: '+requested+' / '+sku)
    brand=value(doc,'brand-nm')
    if not re.search(r'(?<![A-Za-z0-9])K2(?![A-Za-z0-9])|케이투',brand,re.I):raise CrawlError('다른 브랜드 검색 상품 제외: '+sku+' ('+brand+')')
    node=doc.select_one('.product-price .info > h2')
    raw=node.get_text(' ',strip=True) if node else value(doc,'naverpay-name')
    color=value(doc,'colr-nm');name=raw
    trailing=re.search(r'\s*\(([^()]*)\)\s*$',name)
    if trailing and color_key(trailing[1])==color_key(color):name=name[:trailing.start()].strip()
    name=re.sub(r'(?<![A-Za-z0-9가-힣])(?:K2|케이투|'+re.escape(sku)+r'|'+re.escape(sku[:-2])+r')(?![A-Za-z0-9가-힣])','',name,flags=re.I)
    name=re.sub(r'\s+',' ',name).strip(' -_/')
    if not name:raise CrawlError('공식 상품명 없음: '+sku)
    return dict(sku=sku,base=sku[:-2],color_code=sku[-2:],color_name=color,product_name=name,raw_name=raw)


def linked_colors(doc,base):
    result=[]
    for node in doc.select('.product-price .option.color a[href]'):
        parsed=urlsplit(urljoin(SITE,node['href']));match=re.fullmatch(r'/goods/([A-Za-z0-9]+)',parsed.path)
        if parsed.hostname in HOSTS and match and match[1][:-2].upper()==base and match[1].upper() not in result:result.append(match[1].upper())
    return result


def cut_url(raw,sku):
    """Only explicitly published product-cut roles, not position or white background."""
    url=urljoin(SITE,str(raw or ''));parsed=urlsplit(url)
    if parsed.hostname not in IMAGE_HOSTS:return None
    native=parsed.path.split('/k2dims/',1)[0]
    match=re.fullmatch(re.escape(sku)+r'_(DG|DF)_\d+\.(?:jpe?g|png|webp)',native.rsplit('/',1)[-1],re.I)
    if not match:return None
    return quote(url,safe=":/?=&%+;,@!~*'()-._")


def cut_urls(doc,sku,detail=False):
    nodes=doc.select('.product-info .pd-photo img') if detail else doc.select('#swiper-goods img[data-src]')
    output=[];seen=set()
    for node in nodes:
        url=cut_url(node.get('data-src') or node.get('ec-data-src') or node.get('src'),sku)
        if not url:continue
        native=urlsplit(url).path.split('/k2dims/',1)[0].lower()
        if native not in seen:seen.add(native);output.append(url)
    return output


HEADER_BYTES=65536


def header_probe(ctx,url):
    """JPEG 앞부분만 받아 크기·형식·전체 용량 확인(공개 GET, 쿠키·Referer 없음).

    Range를 지원하지 않거나(200), 머리 정보가 64KB 안에 없거나, JPEG가 아니면 None → 원본 전체 검사.
    """
    ctx.checkpoint()
    request=Request(url,headers={'User-Agent':'CrawlerPortal/0.5 image-check','Accept':'image/*','Range':'bytes=0-'+str(HEADER_BYTES-1)})
    try:
        with build_opener().open(request,timeout=15) as response:
            if response.status!=206 or urlsplit(response.geturl()).hostname not in IMAGE_HOSTS:return None
            match=re.fullmatch(r'bytes 0-\d+/(\d+)',str(response.headers.get('Content-Range') or '').strip())
            data=response.read(HEADER_BYTES+1)
    except (HTTPError,URLError,OSError,TimeoutError,ValueError):return None
    if not match or len(data)>HEADER_BYTES:return None
    total=int(match[1])
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format!='JPEG':return None
            width,height=im.size
    except Exception:  # noqa: BLE001 - 잘린 머리/해독 실패는 원본 전체 검사로
        return None
    if not width or not height or total<len(data):return None
    return dict(width=width,height=height,bytes=total,digest=hashlib.sha256(str(total).encode()+b':'+data).hexdigest(),checked='header')


def image_info(ctx,url,cache,gallery=False):
    parsed=urlsplit(url);key=parsed.hostname+parsed.path.split('/k2dims/',1)[0]
    if key not in cache:
        probe=header_probe(ctx,url)
        if probe:cache[key]=probe
    if key not in cache:
        ctx.checkpoint();result=check_public_image(url,timeout=15,retries=1,max_bytes=64*1024*1024,checkpoint=ctx.checkpoint)
        if result['status']!='accessible':raise CrawlError('공식 상품컷 조회 실패: '+url+' / '+', '.join(result.get('reasons',[])))
        if result.get('format') not in ('JPEG','PNG','WEBP') or result.get('animated'):raise CrawlError('정지 상품 이미지 형식 아님: '+url)
        cache[key]=dict(width=result['width'],height=result['height'],bytes=len(result['data']),digest=hashlib.sha256(result['data']).hexdigest())
    info=cache[key]
    if gallery and (min(info['width'],info['height'])<500 or max(info['width'],info['height'])/min(info['width'],info['height'])>1.8 or info['bytes']>10_000_000):raise CrawlError('상품컷 크기/비율 기준 미달: '+url)
    return info


def pictures(ctx,urls,cache,gallery=False):
    def inspect(url):
        try:return url,image_info(ctx,url,cache,gallery),None
        except CrawlError as exc:return url,None,str(exc)
    output=[];seen=set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url,info,error in pool.map(inspect,urls):
            ctx.checkpoint()
            if error:ctx.log(error,'WARNING');continue
            if info['digest'] not in seen:seen.add(info['digest']);output.append(url)
    return output


def size_table(doc):
    source=doc.select_one('#actl-size')
    if not source:return ''
    rows=[]
    for row in source.select('tr'):
        cells=row.find_all(['th','td'],recursive=False)
        if cells and any(cell.get_text(strip=True) for cell in cells):rows.append('<tr>'+''.join('<'+cell.name+'>'+html.escape(cell.get_text(' ',strip=True))+'</'+cell.name+'>' for cell in cells)+'</tr>')
    return '<h3>실측 사이즈</h3><table><tbody>'+''.join(rows)+'</tbody></table>' if len(rows)>1 else ''


def notice_table(doc,government,sku):
    rows=[];labels=set()
    for node in doc.select('#gvnt-info > li'):
        key,val=node.find('strong'),node.find('p')
        if key and val:
            label=key.get_text(' ',strip=True);text=val.get_text(' ',strip=True)
            if label and text:rows.append((label,text));labels.add(label)
    for row in (government or {}).get('governments') or []:
        if row.get('goodsCd') and row['goodsCd']!=sku:raise CrawlError('상품고시 응답 품번 불일치')
        key=str(row.get('commCdNm') or '').strip();text=BeautifulSoup(str(row.get('goodsGvntValue') or ''),'html.parser').get_text('\n',strip=True)
        if key and text and key not in labels:rows.append((key,text));labels.add(key)
    if not rows:return ''
    return '<h3>상품정보제공고시</h3><table><tbody>'+''.join('<tr><th>'+html.escape(key)+'</th><td>'+html.escape(text).replace('\n','<br>')+'</td></tr>' for key,text in rows)+'</tbody></table>'


def product_description(doc):
    """goodsSpeci(숨은 값). 사이트 HTML 따옴표 오류로 잘린 경우 화면의 MD COMMENT 원문이 더 길면 그것을 사용."""
    hidden=value(doc,'goodsSpeci');node=doc.select_one('.product-sig')
    shown='\n'.join(line.strip() for line in (node.get_text('\n') if node else '').splitlines() if line.strip())
    return shown if len(shown)>len(hidden.strip())+5 else hidden.replace('\r\n','\n')


def site_category(doc,raw):
    """.location 경로(아이더와 같음). 비어 있으면 페이지 분류 데이터 groobee.action('VG', {cateLNm, cateMNm, cateSNm})."""
    path=[n.get_text(' ',strip=True) for n in doc.select('.location a') if n.get_text(' ',strip=True) not in ('HOME','홈')]
    if path:return ' > '.join(path)
    start=raw.find("groobee.action('VG'")
    if start<0:return ''
    block=re.sub(r'(?m)(^|[\s,{])//[^\n]*',r'\1',raw[start:raw.find('});',start)+3])
    found={}
    for key,val in re.findall(r"(cate[LMSD]Nm)\s*:\s*'((?:[^'\\]|\\.)*)'",block):found.setdefault(key,val.strip())
    return ' > '.join(dict.fromkeys(found.get(k) for k in ('cateLNm','cateMNm','cateSNm','cateDNm') if found.get(k)))


def detail_markup(ctx,doc,info,photos,cache):
    urls=cut_urls(doc,info['sku'],detail=True)
    body=pictures(ctx,urls,cache) if urls else []
    if not body:body=list(photos)
    if not body:ctx.log('사용 가능한 상품컷 본문 없음: 확인된 텍스트/표만 보존합니다.','WARNING')
    parts=['<p><img src="'+html.escape(url,quote=True)+'" alt="상품컷" style="max-width:100%;height:auto"></p>' for url in body]
    description=product_description(doc)
    if description:parts.append('<h3>제품 설명</h3><p style="text-align:left">'+html.escape(description).replace('\n','<br>')+'</p>')
    table=size_table(doc)
    if table:parts.append(table)
    else:ctx.log('공식 실측표 없음: 별도 표를 생성하지 않습니다.','WARNING')
    try:gov=api(ctx,'/goods/api/gvnt/'+info['sku'])
    except CrawlError as exc:
        if 'HTTP 404' not in str(exc):raise
        ctx.log('공식 상품고시 없음: 화면 원문만 보존합니다.','WARNING');gov={}
    notice=notice_table(doc,gov,info['sku'])
    if notice:parts.append(notice)
    else:ctx.log('공식 상품고시 없음','WARNING')
    return '<div style="text-align:left">'+''.join(parts)+'</div>'


def crawl(ctx):
    try:
        code,single=input_code(ctx.product_code);base=code[:-2] if single else code
        queue=[code] if single else search(ctx,base);seen=set();count=0;cache={}
        while queue:
            ctx.checkpoint();sku=queue.pop(0)
            if sku in seen:continue
            if len(seen)>=100:raise CrawlError('동일 기본 품번 색상 100개 한도 초과')
            seen.add(sku);ctx.stage('K2 상품컷 확인: '+sku)
            raw=fetch(ctx,SITE+'/goods/'+sku);doc=BeautifulSoup(raw,'html.parser');info=identity(doc,sku)
            if info['base']!=base:ctx.log('연관 상품 제외: '+sku,'INFO');continue
            if not single:
                for other in linked_colors(doc,base):
                    if other not in seen and other not in queue:queue.append(other)
            row=dict(product_code=base,product_name=info['product_name'],color=info['color_name'] or info['color_code'],color_name=info['color_name'],color_code=info['color_code'],product_url=SITE+'/goods/'+sku,**{'원본 상품명':info['raw_name'],'공식 전체 품번':sku})
            if ctx.enabled('size'):
                items=api(ctx,'/goods/api/order/size/'+sku)
                if not isinstance(items,list):raise CrawlError('공식 사이즈 옵션 구조 변경: '+sku)
                sizes=[]
                for item in items:
                    if item.get('goodsCd')!=sku:raise CrawlError('사이즈 응답 품번 불일치')
                    name=str(item.get('sizeNm') or '').strip()
                    if name and name not in sizes:sizes.append(name)
                row['size']=','.join(sizes)
                if not sizes:ctx.log('공식 사이즈 옵션 없음: '+sku,'WARNING')
            if ctx.enabled('price'):row['price']=amount(value(doc,'sell-price'))
            if ctx.enabled('regular_price'):row['regular_price']=amount(value(doc,'tag-price'))
            if ctx.enabled('category'):
                row['category']=site_category(doc,raw) or None
            wants=ctx.enabled('main_image') or ctx.enabled('additional_images')
            photos=pictures(ctx,cut_urls(doc,sku),cache,gallery=True) if wants else []
            if wants and not photos:raise CrawlError('모델컷 제외 후 확인된 상품컷 없음: '+sku)
            if ctx.enabled('main_image'):row['main_image']=photos[0]
            if ctx.enabled('additional_images'):
                extra=list(photos[1:6] or photos[:1])
                while len(extra)<5:extra.append(extra[-1])
                row['additional_images']=','.join(extra)
            if ctx.enabled('detail_page'):row['detail_page']=detail_markup(ctx,doc,info,photos,cache)
            ctx.emit_result(row);count+=1
        if not count:raise CrawlError('입력 품번에 해당하는 K2 공식 상품 없음: '+code)
        ctx.log('K2 수집 완료: '+str(count)+'색상 / 모델·홍보 이미지 제외','SUCCESS')
    except Exception as exc:ctx.fail_item(str(exc));raise
