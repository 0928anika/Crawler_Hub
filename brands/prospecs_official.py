PORTAL_API_VERSION = 1
"""프로스펙스 공식몰: 색상별 상품코드를 검증하여 사진을 자동 연결합니다."""
import hashlib
import html
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image
from regular_price import amount

SITE='https://www.prospecs.com'
HOSTS=('www.prospecs.com','prospecs.com','m.prospecs.com')
IMAGE_HOSTS=HOSTS+('img.prospecs.com','image.prospecs.com')
REVISION='2026-12-10-prospecs-1'
SKU=re.compile(r'P[A-Z0-9]{10}')


class CrawlError(ValueError):pass


def product_url(sku):
    if not SKU.fullmatch(sku):raise CrawlError('공식 전체 상품코드 형식이 아닙니다: '+sku)
    return SITE+'/product.do?'+urlencode({'cmd':'getProductDetail','PROD_CD':sku})


def input_code(value):
    value=str(value or '').strip()
    if value.startswith(('http://','https://')):
        parsed=urlsplit(value);query=parse_qs(parsed.query)
        if parsed.scheme not in ('http','https') or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.path!='/product.do' or query.get('cmd')!=['getProductDetail'] or len(query.get('PROD_CD',[]))!=1:
            raise CrawlError('프로스펙스 공식 상품 링크를 입력하세요.')
        value=query['PROD_CD'][0]
    value=value.upper()
    if not re.fullmatch(r'P[A-Z0-9]{7,10}',value):raise CrawlError('프로스펙스 전체 품번 또는 공통 앞부분 8~10글자를 입력하세요.')
    return value


def fetch(ctx,url,data=None):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or parsed.password:raise CrawlError('공식몰 외부 요청')
    encoded=urlencode(data).encode('utf-8') if data is not None else None
    headers={'User-Agent':'Mozilla/5.0','Accept-Language':'ko-KR,ko;q=0.9','Referer':SITE+'/display.do?cmd=mallMain'}
    if encoded is not None:headers['Content-Type']='application/x-www-form-urlencoded; charset=UTF-8'
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with build_opener().open(Request(url,data=encoded,headers=headers),timeout=25) as response:
                if urlsplit(response.geturl()).hostname not in HOSTS:raise CrawlError('공식몰 외부로 이동했습니다.')
                raw=response.read(8_000_001)
            if len(raw)>8_000_000:raise CrawlError('공식 응답 용량 초과')
            return raw.decode('utf-8-sig')
        except HTTPError as exc:
            status=exc.code;exc.close()
            if status in (401,403,429):raise CrawlError('[공식몰 접근 제한] HTTP '+str(status)+' / 상품 없음이 아닙니다.') from None
            if status in (404,410):raise CrawlError('[공식 상품 페이지 없음] HTTP '+str(status)+' / '+url) from None
            if status not in (500,502,503,504) or attempt:raise CrawlError('공식몰 응답 오류: HTTP '+str(status)) from None
        except (URLError,TimeoutError,OSError) as exc:
            if attempt:raise CrawlError('공식몰 통신 확인 실패: '+str(exc)) from exc
        ctx.log('공식몰 일시 오류 재시도: '+url,'WARNING')


def fetch_json(ctx,url,data=None):
    try:value=json.loads(fetch(ctx,url,data))
    except (ValueError,TypeError) as exc:
        if isinstance(exc,CrawlError):raise
        raise CrawlError('[공식 응답 구조 오류] JSON 응답이 아닙니다.') from exc
    if not isinstance(value,dict):raise CrawlError('[공식 응답 구조 오류] JSON 객체가 아닙니다.')
    return value


def discover(ctx,code):
    if SKU.fullmatch(code):return [code]
    found=[];seen=set();received=0;total=None
    for page in range(1,21):
        ctx.stage('프로스펙스 공식 품번 검색: '+code+' / '+str(page)+'페이지')
        data=fetch_json(ctx,SITE+'/product.do?cmd=getProductAjaxList',{'CURRENT_PAGE':page,'GNB_ID':'search','qt':code})
        rows=data.get('dataList')
        try:count=int(data['TOT_CNT']);current=int(data['CURRENT_PAGE'])
        except (ValueError,TypeError,KeyError) as exc:raise CrawlError('[검색 구조 확인 실패] 공식 검색 결과 수·페이지 미확인') from exc
        if count<0 or not isinstance(rows,list) or current!=page:raise CrawlError('[검색 구조 확인 실패] 공식 검색 결과 형식 불일치')
        if total is not None and count!=total:raise CrawlError('검색 중 상품 수가 변경됐습니다. 다시 실행하세요.')
        total=count;received+=len(rows);new=set()
        for row in rows:
            if not isinstance(row,dict):raise CrawlError('[검색 구조 확인 실패] 상품 행 형식 변경')
            if row.get('PROD_TNM')=='PLANSQ':continue
            sku=str(row.get('PROD_CD') or '').upper()
            if not SKU.fullmatch(sku):continue
            new.add(sku)
            if sku.startswith(code) and sku not in found:found.append(sku)
        if new and new<=seen and received<total:raise CrawlError('공식 검색에서 같은 페이지가 반복되었습니다.')
        seen.update(new)
        if len(found)>120:raise CrawlError('품번 검색 후보 120개 초과: 공통 품번 앞부분을 더 길게 입력하세요.')
        if received>=total:break
        if not rows:raise CrawlError('공식 검색 다음 페이지가 비어 있습니다. 일부만 완료하지 않습니다.')
    else:raise CrawlError('공식 검색 20페이지 한도 초과')
    if not found:
        if total==0:raise CrawlError('[검색 결과 0건] 공식몰에 요청 품번이 없습니다: '+code)
        raise CrawlError('[정확한 품번 불일치] 공식 검색 결과에 요청한 상품코드 없음: '+code)
    return found


def js_value(source,name):
    match=re.search(r'\b(?:const|var|let)\s+'+re.escape(name)+r'\s*=\s*("(?:\\.|[^"\\])*"|[0-9]+)',source)
    return json.loads(match[1]) if match else None


def product_info(source,sku):
    doc=BeautifulSoup(source,'html.parser')
    area=doc.select_one('.prd-detail-page .top-sec .buy-area')
    info={}
    for row in doc.select('.prd-detail-page .detail-info-sec .info-table tr'):
        key,value=row.find('th'),row.find('td')
        if key and value:info[key.get_text(' ',strip=True)]=value.get_text(' ',strip=True)
    if js_value(source,'brandCdInfo')!='P':raise CrawlError('[공식 브랜드 불일치] 프로스펙스 상품이 아닙니다.')
    if js_value(source,'prodCdInfo')!=sku or info.get('상품코드')!=sku:raise CrawlError('[공식 품번 불일치] 요청한 상품코드와 페이지가 다릅니다: '+sku)
    if js_value(source,'setYnInfo') not in (None,'N'):raise CrawlError('추가 구성 선택이 필요한 세트 상품: 개별 상품으로 수집하세요.')
    name=area.select_one('.prd-title') if area else None
    color=info.get('색상','').strip()
    if not name or not name.get_text(strip=True) or not color:raise CrawlError('[상품 응답 확인 실패] 공식 상품명·색상 미확인: '+sku)
    sale=area.select_one('.price-area .sale-price')
    price=amount(sale.get_text(' ',strip=True)) if sale else None
    price=price or amount(js_value(source,'prodPriceInfo'))
    original=area.select_one('.price-area .raw-price')
    regular=amount(original.get_text(' ',strip=True)) if original else None
    category=' > '.join(n.get_text(' ',strip=True) for n in area.select('.breadcrumb li') if n.get_text(strip=True))
    if not category:
        category=' > '.join(str(v) for v in (js_value(source,'mcategoryNmInfo'),js_value(source,'scategoryNmInfo')) if v)
    return doc,dict(product_name=name.get_text(' ',strip=True),color=color,color_name=color,color_code='',price=price,regular_price=regular,category=category)


def sizes(ctx,doc,sku):
    data=fetch_json(ctx,SITE+'/product.do?'+urlencode({'cmd':'getItemStockAjaxList','PROD_CD':sku}))
    rows=data.get('dataList')
    if not isinstance(rows,list):raise CrawlError('[사이즈 응답 확인 실패] 공식 옵션 목록이 아닙니다.')
    result=[];codes=set()
    for row in rows:
        if not isinstance(row,dict) or str(row.get('ITEM_CD') or '')!=sku:raise CrawlError('[옵션 품번 불일치] 다른 상품의 사이즈는 수집하지 않습니다.')
        label=str(row.get('SIZE_NM') or row.get('SIZE_CD') or '').strip()
        codes.add(str(row.get('SIZE_CD') or '').strip())
        if label and label not in result:result.append(label)
    # Retain sold-out UI options, without generating sizes from the measurement table.
    for node in doc.select('.prd-detail-page .top-sec .size-btn-wrap button[data-size]'):
        code=str(node.get('data-size') or '').strip()
        if code in codes:continue
        label=re.sub(r'\s*(?:\[품절\]|\(품절\))\s*$','',node.get_text(' ',strip=True)).strip() or code
        if label and label not in result:result.append(label)
    if not result:raise CrawlError('[공식 사이즈 옵션 없음] 임의의 FREE 사이즈로 대체하지 않습니다: '+sku)
    return ','.join(result)


def image_url(raw):
    raw=str(raw or '').strip()
    if not raw or raw.startswith('data:'):return ''
    url=quote(urljoin(SITE,raw),safe=":/?=&%+;@!~*'()-._")
    parsed=urlsplit(url)
    if parsed.scheme not in ('http','https') or parsed.hostname not in IMAGE_HOSTS or parsed.username or parsed.password:return ''
    if '/prod/error/' in parsed.path:return ''
    return url


def gallery_urls(doc,sku):
    found=[]
    for node in doc.select('.prd-detail-page .top-sec .prd-img-swiper img'):
        url=image_url(node.get('data-src') or node.get('src'))
        if not url:continue
        path=urlsplit(url).path
        if '/prod/' in path and '/'+sku+'/' not in path:raise CrawlError('[사진 품번 불일치] 다른 색상 상품 사진이 포함되어 있습니다.')
        if url not in found:found.append(url)
    # Prefer the declared standalone front shot over lifestyle photos when present.
    found.sort(key=lambda url:0 if re.search('/'+re.escape(sku)+r'_01\.(?:jpe?g|png|webp)(?:/|$)',url,re.I) else 1)
    return found


def checked(ctx,url,cache,detail=False):
    if not image_url(url):raise CrawlError('공식 이미지 주소 미확인: '+url)
    if url not in cache:
        result=check_public_image(url,timeout=20,retries=1,max_bytes=64*1024*1024,checkpoint=ctx.checkpoint)
        cache[url]=result
    result=cache[url]
    if result['status']!='accessible':raise CrawlError('공식 이미지 접근 실패: '+url+' / '+', '.join(result.get('reasons',[])))
    if result.get('format') not in (('JPEG','PNG','WEBP','GIF') if detail else ('JPEG','PNG','WEBP')):raise CrawlError('이미지 실제 형식 미지원: '+url)
    if not detail:
        if len(result['data'])>10_000_000 or min(result['width'],result['height'])<500 or max(result['width'],result['height'])/min(result['width'],result['height'])>1.8:raise CrawlError('갤러리 규격 미달: '+url)
        with Image.open(io.BytesIO(result['data'])) as image:
            if getattr(image,'is_animated',False):raise CrawlError('움직이는 갤러리 사진 제외: '+url)
    return result


def gallery(ctx,doc,sku,cache):
    photos=[];seen=set()
    for url in gallery_urls(doc,sku):
        try:result=checked(ctx,url,cache)
        except CrawlError as exc:ctx.log(str(exc),'WARNING');continue
        digest=hashlib.sha256(result['data']).hexdigest()
        if digest not in seen:photos.append(url);seen.add(digest)
    if not photos:raise CrawlError('[유효한 공식 상품 사진 없음] '+sku)
    return photos


def body_nodes(doc,sku):
    """Support both image-based descriptions and the current modular official page."""
    area=doc.select_one('.prd-detail-page')
    if area is None:raise CrawlError('[상세 본문 영역 없음] '+sku)
    body=area.select_one('.info-img-sec')
    has_body_images=bool(body and any(image_url(n.get('data-src') or n.get('src')) for n in body.select('img')))
    nodes=[]
    summary=area.select_one('.top-sec .prd-summary-info')
    if summary:nodes.append(summary)
    if has_body_images:nodes.append(body)
    else:
        # New official pages describe the product using gallery + features + specs;
        # the old image-strip container is intentionally empty on these pages.
        if area.select_one('.spec-sec, .feature-sec') is None:raise CrawlError('[상세 본문 미확인] 상세 정보 구조를 확인하지 못했습니다: '+sku)
        images=BeautifulSoup('<div></div>','html.parser');wrapper=images.div
        for url in gallery_urls(doc,sku):
            image=images.new_tag('img',src=url);wrapper.append(image)
        nodes.append(wrapper)
        if body and body.get_text(strip=True):nodes.append(body)
    nodes.extend(area.select('.spec-sec, .feature-sec, .size-guide-sec, .detail-info-sec'))
    return nodes


def detail(ctx,doc,sku,cache):
    nodes=body_nodes(doc,sku);output=[];seen=set();images=0
    for node in nodes:
        block=BeautifulSoup(str(node),'html.parser')
        for item in list(block.find_all(['script','style','iframe','video','audio','button','input','form','svg','lottie-player'])):item.decompose()
        for item in list(block.find_all(True)):
            if item.name is None:continue
            if item.name=='img':
                url=image_url(item.get('data-original') or item.get('data-src') or item.get('src'))
                if not url or url in seen:item.decompose();continue
                checked(ctx,url,cache,True);seen.add(url);images+=1
                item.attrs={'src':url,'alt':'상품 상세','style':'display:block;width:100%;height:auto;margin:0 auto;'}
            elif item.name in ('a','span'):item.unwrap()
            elif item.name in ('div','section','p','h1','h2','h3','h4','strong','b','em','i','br','ul','ol','li','table','thead','tbody','tr','th','td'):
                keep={key:value for key,value in item.attrs.items() if key in ('rowspan','colspan') and str(value).isdigit()}
                if item.name=='table':keep['style']='width:100%;border-collapse:collapse;';keep['border']='1'
                if item.name in ('td','th'):keep['style']='padding:6px;border:1px solid #ddd;'
                item.attrs=keep
            else:item.unwrap()
        if block.get_text(strip=True) or block.find('img'):output.append(str(block))
    if not images:raise CrawlError('[상세 이미지 미수집] 표만 있는 결과로 대체하지 않습니다: '+sku)
    return '<div style="max-width:860px;margin:0 auto;">'+''.join(output)+'</div>'


def prefetch(ctx,doc,sku,cache,want_gallery,want_detail):
    urls=gallery_urls(doc,sku) if want_gallery else []
    if want_detail:
        for node in body_nodes(doc,sku):
            urls.extend(image_url(im.get('data-original') or im.get('data-src') or im.get('src')) for im in node.select('img'))
    urls=list(dict.fromkeys(url for url in urls if url))
    if not urls:return
    ctx.stage('공식 이미지 확인: '+str(len(urls))+'장 / 최대 4개 동시 요청')
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(checked,ctx,url,cache,True) for url in urls]
        for future in futures:
            ctx.checkpoint()
            try:future.result()
            except CrawlError:pass  # The normal gallery/detail call reports its own failure.


def crawl(ctx):
    try:
        code=input_code(ctx.product_code);skus=discover(ctx,code);ctx.allow_automatic_results=True
        for sku in skus:
            ctx.stage('프로스펙스 공식 상품 확인: '+sku)
            source=fetch(ctx,product_url(sku));doc,info=product_info(source,sku)
            record={key:info[key] for key in ('product_name','color','color_name','color_code')}
            record.update(product_code=code,product_url=product_url(sku),**{'공식 전체 품번':sku,'원본 상품명':info['product_name']})
            for field in ('price','regular_price','category'):
                if ctx.enabled(field):record[field]=info[field]
            if ctx.enabled('size'):record['size']=sizes(ctx,doc,sku)
            want_gallery=ctx.enabled('main_image') or ctx.enabled('additional_images');want_detail=ctx.enabled('detail_page');cache={}
            prefetch(ctx,doc,sku,cache,want_gallery,want_detail)
            if want_gallery:
                photos=gallery(ctx,doc,sku,cache)
                if ctx.enabled('main_image'):record['main_image']=photos[0]
                if ctx.enabled('additional_images'):
                    extras=photos[1:10] or photos[:1]
                    record['additional_images']=','.join(extras[i%len(extras)] for i in range(max(5,len(extras))))
            if want_detail:record['detail_page']=detail(ctx,doc,sku,cache)
            ctx.emit_result(record)
            ctx.log('수집 완료: '+sku+' / '+info['color_name']+' / 공식 색상별 사진 자동 연결','SUCCESS')
    except Exception as exc:
        ctx.fail_item(str(exc));raise
