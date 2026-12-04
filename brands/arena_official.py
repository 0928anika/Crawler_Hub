PORTAL_API_VERSION = 1
"""아레나 공식몰: 색상별 자체상품코드와 실제 공개 이미지·옵션을 사용합니다."""
import ast,hashlib,html,json,re
from io import BytesIO
from PIL import Image
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request,build_opener
from urllib.error import HTTPError,URLError
from urllib.parse import urljoin,urlsplit,urlencode,parse_qs,quote
from bs4 import BeautifulSoup
from crawler_rules import check_public_image

SITE='https://arena.co.kr'
HOSTS=('arena.co.kr','www.arena.co.kr','arenakorea1.cafe24.com')
IMAGE_HOSTS=HOSTS+('multi-sports.co.kr','www.multi-sports.co.kr','cafe24.poxo.com','cafe24img.poxo.com')
REVISION='2026-12-04-arena-official-1'
class CrawlError(ValueError):pass


def fetch(ctx,url):
    if urlsplit(url).hostname not in HOSTS:raise CrawlError('아레나 공식몰 외부 페이지 요청')
    url=quote(url,safe=":/?=&%+;,@!~*'()-._")
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with build_opener().open(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=20) as response:
                if urlsplit(response.geturl()).hostname not in HOSTS:raise CrawlError('아레나 공식몰 외부 이동')
                raw=response.read(10_000_001)
            if len(raw)>10_000_000:raise CrawlError('공식 페이지 응답 용량 초과')
            return raw.decode('utf-8-sig')
        except HTTPError as exc:
            if exc.code not in (500,502,503,504) or attempt:raise CrawlError('공식 요청 HTTP '+str(exc.code)+': '+url) from exc
        except (URLError,TimeoutError,OSError) as exc:
            if attempt:raise CrawlError('공식 통신 실패 (검색 0건 아님): '+str(exc)) from exc
        ctx.log('공식 요청 일시 오류 재시도: '+url,'WARNING')


def soup(source):return BeautifulSoup(source,'html.parser')


def field(doc,label):
    for node in doc.select('.xans-product-detaildesign [data-title]'):
        if node.get('data-title')==label:
            value=node.select_one('.desc')
            if value:return value.get_text(' ',strip=True)
    for row in doc.select('.xans-product-detaildesign tr'):
        key,value=row.find('th'),row.find('td')
        if key and value and key.get_text(' ',strip=True)==label:return value.get_text(' ',strip=True)
    return ''


def product_number(value):
    parsed=urlsplit(str(value))
    if not parsed.hostname:return ''
    if parsed.hostname not in HOSTS:raise CrawlError('아레나 공식 상품 링크를 입력하세요.')
    if not parsed.path.startswith('/product/'):raise CrawlError('아레나 상품 상세 링크를 입력하세요.')
    number=(parse_qs(parsed.query).get('product_no') or [''])[0]
    match=re.search(r'/product/[^/]+/(\d+)(?:/|$)',parsed.path)
    return number if number.isdigit() else match[1] if match else ''


def search(ctx,code):
    number=product_number(code)
    if number:return [SITE+'/product/detail.html?product_no='+number]
    queue=[SITE+'/product/search.html?'+urlencode({'keyword':code})];seen=set();links=[]
    while queue:
        url=queue.pop(0)
        if url in seen:continue
        if len(seen)>=30:raise CrawlError('공식 검색 30페이지 한도 초과')
        seen.add(url);ctx.stage('아레나 공식 검색: '+code)
        doc=soup(fetch(ctx,url));area=doc.select_one('.xans-search-result')
        if area is None:raise CrawlError('공식 검색 화면 접근/구조 확인 실패 (검색 0건 아님)')
        for node in area.select('.name a[href]'):
            link=urljoin(url,node['href'])
            if product_number(link) and link not in links:links.append(link)
        for node in doc.select('.xans-search-paging a[href],.ec-base-paginate a[href]'):
            if node['href'].startswith('#'):continue
            link=urljoin(url,node['href']);parsed=urlsplit(link);query=parse_qs(parsed.query)
            if parsed.hostname in HOSTS and query.get('keyword')==[code] and (query.get('page') or [''])[0].isdigit():
                normalized=SITE+'/product/search.html?'+urlencode({'keyword':code,'page':query['page'][0]})
                if normalized not in seen and normalized not in queue:queue.append(normalized)
    return links


def notice_pairs(doc):
    result=[];seen=set()
    for row in doc.select('#prdDetail .productInfoBox .productInfo__line'):
        key,value=row.select_one('.div2'),row.select_one('.div3')
        if key and value:
            label=key.get_text(' ',strip=True);text=value.get_text(' ',strip=True)
            if label and text and label not in seen:seen.add(label);result.append((label,text))
    return result


def identity(doc,wanted):
    raw=field(doc,'상품명');sku=field(doc,'자체상품코드').upper()
    notice=dict(notice_pairs(doc));notice_sku=notice.get('상품코드(품번)','').upper()
    if not raw:raise CrawlError('공식 상품 화면 확인 실패: 상품명 없음 (상품 없음/접근 오류 구분 필요)')
    if not sku:sku=notice_sku
    if sku and notice_sku and sku!=notice_sku:raise CrawlError('공식 자체상품코드와 본문 품번 불일치: '+sku+' / '+notice_sku)
    if wanted and sku and sku[:9]!=wanted[:9]:return None
    match=re.fullmatch(r'([A-Z][0-9][A-Z0-9]{7})([A-Z0-9]{3})',sku)
    if not match:raise CrawlError('공식 품번/색상코드 형식 확인 실패: '+sku)
    base,color=match.groups()
    if wanted and wanted not in (base,sku):return None
    name=re.sub(r'(?<![A-Za-z0-9])(?:ARENA|아레나)(?:\s+X\b)?(?![A-Za-z0-9])','',raw,flags=re.I)
    for code in (sku,base):name=re.sub(r'(?<![A-Za-z0-9])'+re.escape(code)+r'(?![A-Za-z0-9])','',name,flags=re.I)
    name=re.sub(r'\s+',' ',name).strip(' -_/')
    if not name:raise CrawlError('정리한 상품명 없음')
    return dict(sku=sku,base=base,color_code=color,color_name=notice.get('색상',''),product_name=name,raw_name=raw)


def stock_sizes(source,number):
    match=re.search(r"\bvar\s+option_stock_data\s*=\s*('(?:\\.|[^'\\])*')",source)
    if not match:
        if re.search(r"\bvar\s+has_option\s*=\s*'F'",source):return ''
        raise CrawlError('공식 사이즈 옵션 원본 데이터 미확인')
    try:rows=json.loads(ast.literal_eval(match[1]))
    except (ValueError,SyntaxError,TypeError) as exc:raise CrawlError('공식 옵션 JSON 확인 실패') from exc
    if not isinstance(rows,dict):raise CrawlError('공식 옵션 구조 변경')
    sizes=[]
    for row in rows.values():
        names=row.get('option_name_original') or [];values=row.get('option_value_orginal') or row.get('option_value_original') or []
        if len(names)!=len(values):raise CrawlError('공식 옵션 이름/값 구조 오류')
        for key,value in zip(names,values):
            if re.search(r'사이즈|규격|size',str(key),re.I) and str(value).strip() and str(value).strip() not in sizes:sizes.append(str(value).strip())
    return ','.join(sizes)


def amount(text):
    match=re.fullmatch(r'\s*(?:₩|KRW)?\s*([\d,]+)\s*원?\s*',str(text or ''))
    return int(match[1].replace(',','')) if match else None


def sale_price(doc):
    node=doc.select_one('#span_product_price_sale')
    if node:
        text=''.join(str(n) for n in node.contents if isinstance(n,str)).strip()
        if amount(text) is not None:return amount(text)
    return amount(field(doc,'판매가'))


def image_url(base,raw):return quote(urljoin(base,str(raw or '').strip()),safe=":/?=&%+;,@!~*'()-._")


def is_own(url,sku):
    parsed=urlsplit(url)
    return parsed.hostname in IMAGE_HOSTS and ('/'+sku+'/' in parsed.path or bool(re.fullmatch(re.escape(sku)+r'(?:[_-]\d+)?\.(?:webp|jpe?g|png)',parsed.path.rsplit('/',1)[-1],re.I)))


def gallery_urls(doc,final,sku):
    urls=[]
    for node in doc.select('.imgArea img,meta[property="og:image"]'):
        if any(re.search(r'addproduct|relation|recommend',str(parent.get('class','')),re.I) for parent in node.parents if getattr(parent,'attrs',None)):continue
        raw=node.get('ec-data-src') or node.get('data-src') or node.get('src') or node.get('content')
        if not raw:continue
        url=image_url(final,raw);parsed=urlsplit(url)
        local=parsed.hostname in HOSTS and re.search(r'^/web/product/(?:big|medium|small|extra/(?:big|medium|small))/',parsed.path)
        if (is_own(url,sku) or local) and not re.search(r'banner|notice|review|size|guide|coupon|배송|교환|반품',parsed.path,re.I) and url not in urls:urls.append(url)
    return urls


def detail_urls(doc,final,sku):
    area=doc.select_one('#prdDetail .cont') or doc.select_one('#prdDetail')
    if area is None:raise CrawlError('공식 상세 본문 영역 확인 실패')
    urls=[]
    for node in area.select('img'):
        raw=node.get('ec-data-src') or node.get('data-src') or node.get('src')
        if not raw or str(raw).startswith('data:'):continue
        url=image_url(final,raw);parsed=urlsplit(url);path=parsed.path
        if parsed.hostname not in IMAGE_HOSTS or not re.search(r'\.(?:webp|jpe?g|png|gif)$',path,re.I):continue
        if re.search(r'/banner/|/notice/notice\.|banner\.(?:jpe?g|png|webp)|shipping|delivery|coupon|review|배송|교환|반품|쿠폰',path,re.I):continue
        common=parsed.hostname in ('multi-sports.co.kr','www.multi-sports.co.kr') and bool(re.search(r'/arena/(?:arena_new/(?:fabric|wash|size)/|detail/(?:fit_guide|size)/)|/arena/arena_new/notice/innerbra_notice\.',path,re.I))
        local=parsed.hostname in HOSTS and path.startswith('/web/upload/NNEditor/')
        if (is_own(url,sku) or common or local) and url not in urls:urls.append(url)
    return urls


def checked(ctx,url,cache,detail=False):
    if url not in cache:
        result=check_public_image(url,timeout=15,retries=1,max_bytes=64*1024*1024 if detail else 10_000_000,checkpoint=ctx.checkpoint)
        if result['status']!='accessible':raise CrawlError('이미지 조회 미완료: '+url+' / '+', '.join(result.get('reasons',[])))
        if result.get('format') not in ('JPEG','PNG','WEBP','GIF'):raise CrawlError('실제 이미지 형식 확인 실패: '+url)
        with Image.open(BytesIO(result['data'])) as image:animated=bool(getattr(image,'is_animated',False))
        cache[url]=dict(animated=animated,width=result['width'],height=result['height'],format=result['format'],bytes=len(result['data']),digest=hashlib.sha256(result['data']).hexdigest())
    info=cache[url]
    if not detail and (info['animated'] or info['format']=='GIF' or min(info['width'],info['height'])<500 or max(info['width'],info['height'])/min(info['width'],info['height'])>1.8 or info['bytes']>10_000_000):raise CrawlError('상품 이미지 크기/비율/형식 기준 미달: '+url)
    return info


def pictures(ctx,urls,cache,detail=False):
    def inspect(url):
        try:return url,checked(ctx,url,cache,detail),''
        except CrawlError as exc:return url,None,str(exc)
    result=[];seen=set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url,info,error in pool.map(inspect,urls):
            ctx.checkpoint()
            if error:
                if detail and not re.search(r'HTTP (?:404|410)\b',error):raise CrawlError(error)
                ctx.log(error,'WARNING');continue
            if info['digest'] not in seen:seen.add(info['digest']);result.append(url)
    return result


def clean_table(table):
    copy=soup(str(table))
    for node in copy.select('script,style,iframe,form'):node.decompose()
    for node in copy.find_all(True):node.attrs={k:v for k,v in node.attrs.items() if k in ('rowspan','colspan')}
    return str(copy) if copy.get_text(strip=True) else ''


def detail_markup(ctx,doc,final,info,cache,photos):
    body=pictures(ctx,detail_urls(doc,final,info['sku']),cache,True)
    if not body:
        body=photos or pictures(ctx,gallery_urls(doc,final,info['sku']),cache)
        ctx.log('별도 상세 이미지 없음: 검증된 상품 사진과 실제 상품정보로 구성합니다.','WARNING')
    parts=['<p><img src="'+html.escape(u,quote=True)+'" style="max-width:100%;height:auto" alt="상품 상세"></p>' for u in body]
    for table in doc.select('#prdDetail .cont table'):
        if not re.search(r'배송|교환|반품|쿠폰|결제',table.get_text(' ',strip=True)):parts.append(clean_table(table))
    pairs=notice_pairs(doc)
    if pairs:parts.append('<h3>상품정보</h3><table><tbody>'+''.join('<tr><th>'+html.escape(k)+'</th><td>'+html.escape(v)+'</td></tr>' for k,v in pairs)+'</tbody></table>')
    return '<div style="text-align:left">'+''.join(parts)+'</div>'


def extra_slots(photos):
    extras=list(photos[1:6] or photos[:1])
    while len(extras)<5:extras.append(extras[-1])
    return ','.join(extras)


def crawl(ctx):
    try:
        value=str(ctx.product_code).strip();number=product_number(value);wanted='' if number else value.upper()
        if not number and not re.fullmatch(r'[A-Z][0-9][A-Z0-9]{7}(?:[A-Z0-9]{3})?',wanted):raise CrawlError('기본 품번 9자리 또는 색상 포함 12자리/공식 상품 링크를 입력하세요.')
        links=search(ctx,wanted or value)
        if not links:raise CrawlError('아레나 공식 검색 0건: '+value)
        seen=set();colors=set();count=0;cache={}
        for link in links:
            no=product_number(link)
            if no in seen:continue
            seen.add(no);source=fetch(ctx,link);doc=soup(source)
            if number:
                published=[product_number(n.get('href') or n.get('content') or '') for n in doc.select('link[rel="canonical"],meta[property="og:url"]')]
                if number not in published:raise CrawlError('요청한 공식 상품번호와 응답 페이지 불일치: '+number)
            info=identity(doc,wanted)
            if info is None:ctx.log('입력 품번과 다른 추천 상품 제외: '+link,'INFO');continue
            if info['sku'] in colors:continue
            colors.add(info['sku']);ctx.stage('아레나 공식 색상 '+info['sku'])
            record=dict(product_code=info['base'],product_name=info['product_name'],color=info['color_name'] or info['color_code'],color_name=info['color_name'],color_code=info['color_code'],product_url=SITE+'/product/detail.html?product_no='+no,**{'원본 상품명':info['raw_name'],'공식 전체 품번':info['sku']})
            if ctx.enabled('size'):record['size']=stock_sizes(source,no)
            if ctx.enabled('price'):record['price']=sale_price(doc)
            if ctx.enabled('regular_price'):record['regular_price']=amount(field(doc,'소비자가'))
            if ctx.enabled('category'):
                record['category']=' > '.join(dict.fromkeys(n.get_text(' ',strip=True) for n in doc.select('.xans-product-headcategory li a') if n.get_text(' ',strip=True) not in ('','홈','현재 위치')))
            wants=ctx.enabled('main_image') or ctx.enabled('additional_images')
            photos=pictures(ctx,gallery_urls(doc,link,info['sku']),cache) if wants else []
            if wants and not photos:raise CrawlError('규격을 통과한 해당 색상의 공식 상품 사진 없음: '+info['sku'])
            if ctx.enabled('main_image'):record['main_image']=photos[0]
            if ctx.enabled('additional_images'):record['additional_images']=extra_slots(photos)
            if ctx.enabled('detail_page'):record['detail_page']=detail_markup(ctx,doc,link,info,cache,photos)
            ctx.emit_result(record);count+=1
        if not count:raise CrawlError('검색 결과는 있으나 입력 품번/색상과 일치하는 공식 상품 없음: '+value)
        ctx.log('아레나 수집 완료: '+str(count)+'색상','SUCCESS')
    except Exception as exc:ctx.fail_item(str(exc));raise
