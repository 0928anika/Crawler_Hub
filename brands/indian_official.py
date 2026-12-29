PORTAL_API_VERSION = 1
"""인디안 세정몰 공식 크롤러: 공식 옵션과 상품 상세 원본 수집."""
import ast
import hashlib
import html
import json
import re
from functools import lru_cache
from http.client import HTTPException
from urllib.parse import quote, urlencode, urljoin, urlsplit, parse_qs, unquote
from urllib.request import Request
from urllib.error import HTTPError
from bs4 import BeautifulSoup
from crawler_rules import check_public_image, certificate_error, public_opener

SITE='https://sejungmall.com'
MOBILE='https://m.sejungmall.com'
HOSTS=('sejungmall.com','www.sejungmall.com','m.sejungmall.com')
REVISION='indian-v5'
IMAGE_HOSTS=('sejungmall.com','www.sejungmall.com','cafe24.poxo.com','cafe24img.poxo.com')

class CrawlError(ValueError):pass

def fetch(ctx,url):
    url=quote(url,safe=":/?=&%+;,@!~*'()-._")
    if urlsplit(url).hostname not in HOSTS:raise CrawlError('공식몰 외부 페이지 요청')
    compatible=False
    for attempt in range(3):
        ctx.checkpoint()
        try:
            with public_opener(compatible).open(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=25) as response:
                if urlsplit(response.geturl()).hostname not in HOSTS:raise CrawlError('공식몰 외부 이동')
                data=response.read(8_000_001)
            if len(data)>8_000_000:raise CrawlError('페이지 응답 용량 초과')
            return data.decode('utf-8-sig')
        except HTTPError as exc:
            exc.close()
            if exc.code not in (500,502,503,504) or attempt==2:raise
        except (OSError,HTTPException) as exc:
            cert=certificate_error(exc)
            if cert is not None:
                if compatible or 'basic constraints of ca cert not marked critical' not in str(cert).casefold():raise
                compatible=True
                ctx.log('공식몰 인증서 호환 검증 재시도 · 인증서 체인과 호스트 검증 유지','WARNING')
            if attempt==2:raise
        ctx.log('공식 페이지 일시 오류 재시도: '+url,'WARNING')

def soup(source):return BeautifulSoup(source,'html.parser')

def field(doc,label):
    for row in doc.select('.infoArea tr, .xans-product-detaildesign tr'):
        key,value=row.find('th'),row.find('td')
        if key and value and key.get_text(' ',strip=True)==label and not value.find('select'):
            return value.get_text(' ',strip=True)
    return ''

def model_key(value):
    # Ignore invisible clipboard formatting, but retain all model punctuation.
    return re.sub(r'[\u200b\ufeff\u2060]', '', str(value or '')).strip().upper()


def product_number(link):
    p=urlsplit(link)
    if p.scheme not in ('https','http') or p.hostname not in HOSTS or not p.path.startswith('/product/'):return ''
    if p.path=='/product/detail.html':
        number=parse_qs(p.query).get('product_no',[''])[0]
        return number if re.fullmatch(r'[0-9]+',number) else ''
    match=re.fullmatch(r'/product/[^/]+/(\d+)(?:/category/\d+(?:/display/\d+)?)?/?',p.path)
    return match[1] if match else ''


def product_json(doc):
    # Only the main product's structured data. Do not read recommended product cards.
    for node in doc.select('script[type="application/ld+json"]'):
        if node.find_parent(class_='prdList'):continue
        try:data=json.loads(node.string or '')
        except ValueError:continue
        if isinstance(data,dict) and data.get('@type') in ('ProductGroup','Product'):
            return data
    return {}


def search_site(ctx,code,site):
    queue=[1];seen=set();links={}
    while queue:
        page=queue.pop(0)
        if page in seen:continue
        if len(seen)>=30:raise CrawlError('검색 30페이지 한도 초과')
        seen.add(page)
        params={'keyword':code}
        if page!=1:params['page']=page
        url=site+'/product/search.html?'+urlencode(params)
        doc=soup(fetch(ctx,url))
        scope=doc.select_one('.xans-search-result')
        if scope is None:
            if doc.select_one('.xans-product-searchdata .noData:not(.displaynone)'):
                continue
            raise CrawlError('세정몰 검색 페이지에서 결과 영역 확인 실패 · '+code)
        candidates=[node['href'] for node in scope.select('.name a[href], .prdList .thumbnail a[href]')]
        for node in scope.select('script.product-schema[type="application/ld+json"]'):
            try:card=json.loads(node.string or '')
            except ValueError:continue
            if isinstance(card,dict) and isinstance(card.get('url'),str):candidates.append(card['url'])
        for href in candidates:
            link=urljoin(site,href);number=product_number(link)
            if not number:continue
            if site==MOBILE or urlsplit(link).path!='/product/detail.html':
                link=site+'/product/detail.html?product_no='+number
            links.setdefault(number,link)
        for node in doc.select('.xans-search-paging a[href]'):
            p=urlsplit(urljoin(url,node['href']));q=parse_qs(p.query)
            other=q.get('page',[''])[0]
            if p.hostname not in HOSTS or q.get('keyword')!=[code] or not re.fullmatch('[1-9][0-9]*',other):continue
            other=int(other)
            if other not in seen and other not in queue:queue.append(other)
    return list(links.values())


def retriable(exc):
    if isinstance(exc,HTTPError):return exc.code in (404,410,500,502,503,504)
    return certificate_error(exc) is None


def search(ctx,code):
    try:
        links=search_site(ctx,code,SITE)
        if links:return links
    except (CrawlError,OSError,HTTPException) as exc:
        if not retriable(exc):raise
        ctx.log(f'공식몰 검색 응답 확인 실패 · {exc}','WARNING')
        links=search_site(ctx,code,MOBILE)
        if not links:raise
        return links
    ctx.log('PC 검색 후보 없음 · 공식 모바일몰에서 같은 품번 재확인','INFO')
    return search_site(ctx,code,MOBILE)


def notice_value(doc,label):
    for row in doc.select('#prdDetail #desctable tr'):
        cells=row.find_all(['td','th'],recursive=False)
        if len(cells)==2 and cells[0].get_text(strip=True)==label:
            value=cells[1].get_text(strip=True)
            if value:return value
    return ''


def product_name(doc):
    meta=doc.select_one('meta[property="og:title"][content]')
    return field(doc,'상품명') or (meta['content'].strip() if meta else '') or product_json(doc).get('name','')


def official_model(doc):
    model=field(doc,'모델명') or notice_value(doc,'모델명')
    if model:return model_key(model)
    # No standalone model field: require agreement between the exact name suffix
    # and the model printed in the URL of the official info/size image.
    name=model_key(product_name(doc))
    for node in doc.select('#prdDetail img'):
        p=urlsplit(node.get('ec-data-src') or node.get('data-src') or node.get('src') or '')
        if p.hostname!='images.sejungglobal.com':continue
        match=re.fullmatch(r'/sejung/(?:info|size)/([^/]+)_(?:INFO|S)\.(?:jpe?g|png|webp)',unquote(p.path),re.I)
        if match and name.endswith('_'+model_key(match[1])):return model_key(match[1])
    return ''


def identity(doc,code):
    if not code or official_model(doc)!=code:return None
    raw=product_name(doc)
    if not raw:raise CrawlError('공식 상품명 누락')
    name=re.sub(r'\[[^\]]*\]','',raw)
    for token in [code,'인디안','INDIAN']:
        name=re.sub(r'(?<![A-Z0-9])'+re.escape(token)+r'(?![A-Z0-9])','',name,flags=re.I)
    name=re.sub(r'\s+',' ',name).strip(' -_/')
    return (name or raw),raw

def stock_rows(source):
    match=re.search(r'\b(?:var|let|const)\s+option_stock_data\s*=\s*',source)
    if not match:raise CrawlError('공식 원본 옵션 재고 데이터 없음')
    text=source[match.end():]
    try:
        if text.startswith("'"):
            string=re.match(r"'(?:\\.|[^'\\])*'",text)
            if not string:raise ValueError('잘린 옵션 데이터')
            data=ast.literal_eval(string[0])
        else:
            data,_=json.JSONDecoder().raw_decode(text)
        if isinstance(data,str):data=json.loads(data)
    except (ValueError,SyntaxError,TypeError) as exc:raise CrawlError('공식 옵션 JSON 해석 실패') from exc
    if isinstance(data,dict):data=list(data.values())
    if not isinstance(data,list) or not data:raise CrawlError('공식 옵션 후보 없음')
    return data


def color_label(label):
    match=re.fullmatch(r'(.+?)\s*\(([A-Z0-9]{2,4})\)',label,re.I)
    if match:return dict(color_name=match[1].strip(),color_code=match[2].upper())
    match=re.fullmatch(r'\(([A-Z0-9]{2,4})\)\s*(.+)',label,re.I)
    if match:return dict(color_name=match[2].strip(),color_code=match[1].upper())
    return dict(color_name=label,color_code='')

def option_kind(name):
    key=re.sub(r'\s+','',str(name)).casefold()
    if key in ('색상','컬러','칼라','color','colour'):return 'color'
    if key in ('사이즈','크기','size','치수'):return 'size'
    return ''


def text_options(row):
    if not isinstance(row,dict):return '', ''
    names=row.get('option_name_original') or row.get('option_name')
    if isinstance(names,str):names=names.split('#$%')
    values=row.get('option_value_orginal') or row.get('option_value_original')
    if not isinstance(names,list) or not isinstance(values,list) or len(names)!=len(values):return '', ''
    opts={option_kind(k):str(v).strip() for k,v in zip(names,values) if v is not None}
    return opts.get('color',''),opts.get('size','')


def displayed_options(doc):
    # Buttons show independent axes. Never invent a colour × size combination.
    colors=[];sizes=[];pairs=[]
    for group in doc.select('.xans-product-option [option_title], .infoArea [option_title], [product_type="product_option"][option_title]'):
        axes=[option_kind(x) for x in re.split(r'[-/]',group['option_title'])]
        for node in group.select('li[option_value],option[value]'):
            if node.name=='option' and node['value'] in ('','*','**'):continue
            text=node.get('option_value') or node.get_text(' ',strip=True)
            text=re.sub(r'\s*(?:\[품절\]|\(품절\)|\[일시품절\])\s*$','',text).strip()
            if not text:continue
            if axes==['color']:colors.append(text)
            elif axes==['size']:sizes.append(text)
            elif len(axes)==2 and set(axes)=={'color','size'}:
                sep='-' if '-' in group['option_title'] else '/'
                parts=text.rsplit(sep,1) if axes[0]=='color' else text.split(sep,1)
                if len(parts)==2:
                    opts=dict(zip(axes,parts))
                    pairs.append((opts['color'].strip(),opts['size'].strip()))
    if not colors and not pairs:
        label=re.sub(r'^(?:색상|컬러)\s*[:：]\s*','',notice_value(doc,'색상'))
        if label and not re.search(r'참조|참고|상세|상품설명',label):
            colors=re.split(r'(?<=\))\s*/\s*|\s*,\s*',label)
    return list(dict.fromkeys(colors)),list(dict.fromkeys(sizes)),pairs


def official_price(doc):
    value=amount(field(doc,'판매가'))
    if value:return value
    for prop in ('product:sale_price:amount','product:price:amount'):
        node=doc.select_one('meta[property="'+prop+'"][content]')
        if node and amount(node['content']):return amount(node['content'])
    return None


def palette(source,doc=None,ctx=None,alternate=None):
    colors={};fallback=''
    def add(label,size,price):
        entry=colors.setdefault(label,dict(**color_label(label),sizes=[],prices=[]))
        if size and size not in entry['sizes']:entry['sizes'].append(size)
        if price:entry['prices'].append(price)
    try:rows=stock_rows(source)
    except CrawlError as exc:rows=[];fallback=str(exc)
    for row in rows:
        color,size=text_options(row)
        if not color:
            fallback='일부 옵션 조합 누락'
            continue
        price=amount(row.get('option_price'))
        add(color,size,price)
        if not size or not price:fallback='일부 옵션 사이즈·가격 누락'
    if not fallback:return list(colors.values())

    doc=doc if doc is not None else soup(source)
    # Structured data and visible options can omit sold-out combinations.
    # Check the matching storefront's full stock before using those sources.
    if alternate:
        other=alternate()
        if other:
            try:extra=stock_rows(other[0])
            except CrawlError:extra=[]
            for row in extra:
                color,size=text_options(row)
                if color:add(color,size,amount(row.get('option_price')))
    data=product_json(doc)
    variants=data.get('hasVariant') if data.get('@type')=='ProductGroup' else [data]
    for variant in variants if isinstance(variants,list) else []:
        if not isinstance(variant,dict):continue
        color=variant.get('color')
        if not isinstance(color,str) or not color.strip():continue
        offer=variant.get('offers')
        price=amount(offer.get('price')) if isinstance(offer,dict) and offer.get('priceCurrency','KRW')=='KRW' else None
        add(color.strip(),str(variant.get('size') or '').strip(),price)
    labels,sizes,pairs=displayed_options(doc)
    for label,size in pairs:add(label,size,None)
    for label in labels:
        if label:add(label,'',None)
    if not colors:add('','',None)
    if len(colors)==1:
        for size in sizes:add(next(iter(colors)),size,None)
    page_price=official_price(doc)
    for entry in colors.values():
        if not entry['prices']:entry['prices']=[page_price]
    if ctx is not None:
        ctx.log(f'{fallback} · 세정몰의 다른 공식 상품 정보로 옵션을 재확인했습니다.','WARNING')
        if '' in colors:ctx.log('공식 색상 표기 없음 · 색상은 빈칸으로 보존합니다.','WARNING')
        if any(not c['sizes'] for c in colors.values()):ctx.log('색상별로 확인되지 않은 사이즈는 빈칸으로 보존합니다.','WARNING')
    return list(colors.values())


def public_image_url(base,raw):
    return quote(urljoin(base,str(raw or '').strip()),safe=":/?=&%+;,@!~*'()-._")

def gallery_urls(doc,final):
    urls=[];secondary=[]
    def add(raw):
        if not isinstance(raw,str) or not raw:return
        url=public_image_url(final,raw);p=urlsplit(url)
        if p.hostname not in IMAGE_HOSTS or p.scheme not in ('http','https'):return
        if re.search(r'/web/product/(?:big/|extra/(?:small|big|medium)/)',p.path):
            if url not in urls:urls.append(url)
        elif '/web/product/medium/' in p.path:
            if url not in secondary:secondary.append(url)
    for node in doc.select('.imgArea img, .xans-product-mobileimage img, .xans-product-addimage img, .prdImg img, meta[property="og:image"]'):
        add(node.get('ec-data-src') or node.get('data-src') or node.get('src') or node.get('content'))
    if not urls:
        product=product_json(doc)
        variants=product.get('hasVariant')
        for item in [product]+(variants if isinstance(variants,list) else []):
            if not isinstance(item,dict):continue
            images=item.get('image',[])
            for image in images if isinstance(images,list) else [images]:add(image)
    return urls or secondary


def detail_urls(doc,final,code):
    area=doc.select_one('#prdDetail')
    if area is None:return []
    urls=[]
    for node in area.select('img'):
        url=public_image_url(final,node.get('ec-data-src') or node.get('data-src') or node.get('src'))
        p=urlsplit(url);path=unquote(p.path);filename=path.rsplit('/',1)[-1]
        # Keep model-specific original detail/notice/size images only.
        # Shared notices, brand banners and shipping/returns information are excluded.
        if p.hostname!='images.sejungglobal.com' or not path.startswith('/sejung/'):continue
        if '/banner/' in path.lower():continue
        if not re.fullmatch(re.escape(code)+r'(?:[_-][A-Z0-9가-힣]+)*\.(?:jpe?g|png|webp)',filename,re.I):continue
        if re.search(r'banner|shipping|delivery|교환|배송|반품',path+' '+str(node.get('alt') or ''),re.I):continue
        if url not in urls:urls.append(url)
    return urls

def checked(ctx,url,cache,detail=False):
    key=(url,detail)
    if key not in cache:
        try:
            cache[key]=check_public_image(url,timeout=25,retries=2,max_bytes=64*1024*1024 if detail else 10_000_000,
                                          checkpoint=ctx.checkpoint,tls_compatibility=True)
        except (OSError,HTTPException,SyntaxError,EOFError) as exc:
            raise CrawlError(f'이미지 수신 또는 해독 실패 · {url} · {exc}') from exc
    result=cache[key]
    if result['status']!='accessible':raise CrawlError('이미지 조회 미완료: '+url+' / '+', '.join(result.get('reasons',[])))
    if result.get('format') not in ('JPEG','PNG','WEBP'):raise CrawlError('지원하지 않는 이미지 형식: '+url)
    if not detail and (min(result['width'],result['height'])<500 or max(result['width'],result['height'])/min(result['width'],result['height'])>1.8):raise CrawlError('갤러리 이미지 크기/비율 기준 미달: '+url)
    return result

def other_page(link):
    number=product_number(link)
    if not number:return ''
    site=SITE if urlsplit(link).hostname=='m.sejungmall.com' else MOBILE
    return site+'/product/detail.html?product_no='+number


def verified_page(ctx,link,code):
    source=fetch(ctx,link);doc=soup(source)
    product_id=doc.select_one('meta[property="product:productId"][content]')
    if product_id and product_id['content']!=product_number(link):
        raise CrawlError('상세페이지 상품번호 불일치')
    info=identity(doc,code)
    if not info and not official_model(doc):
        raise CrawlError('상세 모델명 확인 불가')
    return source,doc,info


def alternate_page(ctx,link,code):
    # Both option and gallery recovery can need the same page. Only load it once.
    @lru_cache(maxsize=1)
    def get():
        alt=other_page(link)
        if not alt:return None
        try:
            source,doc,info=verified_page(ctx,alt,code)
            if info:return source,doc,alt
            ctx.log(f'다른 공식 페이지의 모델명이 달라 복구에서 제외했습니다 · {alt}','WARNING')
        except (CrawlError,OSError,HTTPException) as exc:
            ctx.log(f'동일 상품 추가 확인 실패 · {exc} · {alt}','WARNING')
        return None
    return get


def gallery(ctx,doc,final,cache,alternate=None):
    photos=[];seen=set();failed=[];errors=[]
    def check(url):
        try:result=checked(ctx,url,cache)
        except CrawlError as exc:
            errors.append(str(exc));ctx.log(str(exc),'WARNING')
            return False
        digest=hashlib.sha256(result['data']).hexdigest()
        if digest not in seen:seen.add(digest);photos.append(url)
        return True
    urls=gallery_urls(doc,final)
    for url in urls:
        if not check(url):failed.append(url)
    # Desktop extra/small and mobile extra/big use different official CDN URLs
    # but share the file name. Do not synthesize URLs or mix other products.
    if failed or not photos:
        other=(alternate or alternate_page(ctx,final,official_model(doc)))()
        if other:
            _,mobile_doc,alt=other
            missing={urlsplit(url).path.rsplit('/',1)[-1] for url in failed}
            replace_all=not photos
            before=len(photos)
            for url in gallery_urls(mobile_doc,alt):
                if url not in urls and (replace_all or urlsplit(url).path.rsplit('/',1)[-1] in missing):
                    check(url)
            if len(photos)>before:
                ctx.log(f'동일 상품 다른 공식 갤러리에서 사진 {len(photos)-before}장 복구','INFO')
                order={urlsplit(u).path.rsplit('/',1)[-1]:i for i,u in enumerate(urls)}
                photos.sort(key=lambda u:order.get(urlsplit(u).path.rsplit('/',1)[-1],len(urls)))
    if not photos:
        if not errors:raise CrawlError('공식 갤러리 이미지 주소 없음')
        raise CrawlError('유효 공식 갤러리 이미지 없음 · '+errors[-1])
    return photos


def detail(ctx,doc,final,code,cache,photos=()):
    parts=['<p><img src="'+html.escape(url,quote=True)+'" alt="상품 사진" style="display:block;width:100%;height:auto"></p>' for url in dict.fromkeys(photos)]
    urls=detail_urls(doc,final,code)
    if not urls:ctx.log(code+' · 모델별 고시·사이즈 이미지가 없어 검증된 갤러리와 확인 가능한 표만 사용합니다.','WARNING')
    for url in urls:
        try:checked(ctx,url,cache,True)
        except CrawlError as exc:
            ctx.log(f'{code} · 상세 이미지 일부 제외 · {exc}','WARNING')
            continue
        parts.append('<p><img src="'+html.escape(url,quote=True)+'" alt="상품 상세정보"></p>')
    table=doc.select_one('#prdDetail #desctable')
    if table:
        rows=[]
        for tr in table.select('tr'):
            cells=tr.find_all(['td','th'],recursive=False)
            if len(cells)==2:
                key,value=(cell.get_text(' ',strip=True) for cell in cells)
                if key and value:rows.append('<tr><th>'+html.escape(key)+'</th><td>'+html.escape(value)+'</td></tr>')
        if rows:parts.append('<table style="width:100%;border-collapse:collapse"><tbody>'+''.join(rows)+'</tbody></table>')
    if not parts:raise CrawlError('상세페이지에 사용할 수 있는 상품 자료가 없습니다.')
    markup='<div>'+''.join(parts)+'</div>'
    if len(markup.encode('utf-16-le'))//2>32767:raise CrawlError('상세 HTML 엑셀 셀 한도 초과')
    return markup

def extra_slots(photos):
    extras=list(photos[1:10] or photos[:1])
    while len(extras)<5:extras.append(extras[-1])
    return ','.join(extras)

def amount(value):
    match=re.fullmatch(r'\s*(\d+(?:,\d{3})*)(?:\.0+)?\s*(?:원)?\s*',str(value or ''))
    return (int(match[1].replace(',','')) or None) if match else None


def _crawl(ctx):
    code=model_key(ctx.product_code)
    if not code:raise CrawlError('품번이 비어 있습니다')
    ctx.allow_automatic_results=True;matched=0
    ctx.stage('인디안 공식 품번 검색: '+code)
    links=search(ctx,code)
    if not links:raise CrawlError('세정몰 검색 결과에 상품 없음: '+code)
    failures=[]
    for link in links:
        ctx.checkpoint()
        try:
            try:
                source,doc,info=verified_page(ctx,link,code)
            except (CrawlError,OSError,HTTPException) as exc:
                alt=other_page(link)
                if not alt or not retriable(exc):raise
                ctx.log(f'{code} · 상품 페이지 확인 실패 · {exc} · 같은 상품번호로 재확인','WARNING')
                link=alt
                source,doc,info=verified_page(ctx,link,code)
            if info is None:
                ctx.log(f"{code} · 다른 모델 제외 · {official_model(doc) or '모델명 미확인'} · {link}",'INFO')
                continue
            ctx.log(f"{code} · 상세 모델명 일치 · {field(doc,'브랜드') or '브랜드 미표기'} · {link}",'INFO')
            alternate=alternate_page(ctx,link,code)
            colors=palette(source,doc,ctx,alternate)
            cache={}
            wants=(ctx.enabled('main_image') or ctx.enabled('additional_images')) and getattr(ctx,'metadata_only',False) is not True
            photos=gallery(ctx,doc,link,cache,alternate) if wants or ctx.enabled('detail_page') else []
            markup=detail(ctx,doc,link,code,cache,photos) if ctx.enabled('detail_page') else ''
        except (CrawlError,OSError,HTTPException) as exc:
            reason=f'{code} · 상품 확인 실패 · {exc} · {link}'
            failures.append(reason);ctx.log(reason,'WARNING')
            continue
        matched+=1
        record=dict(product_code=code,product_name=info[0],product_url=link,**{'원본 상품명':info[1]})
        if ctx.enabled('regular_price'):record['regular_price']=amount(field(doc,'소비자가'))
        if ctx.enabled('category'):
            path=(n.get_text(' ',strip=True) for n in doc.select('.xans-product-headcategory li:not(.displaynone)'))
            record['category']=' > '.join(part for part in path if part and part.casefold() not in ('home','홈','현재 위치'))
        if markup:record['detail_page']=markup
        ctx.allow_empty_color=not any(c['color_name'] for c in colors)
        if len(colors)==1 or not wants:
            for color in colors:
                row=dict(record,color=color['color_name'],color_name=color['color_name'],color_code=color['color_code'])
                if ctx.enabled('size'):row['size']=','.join(color['sizes'])
                if ctx.enabled('price'):row['price']=color['prices'][0] if len(set(color['prices']))==1 else None
                if wants and ctx.enabled('main_image'):row['main_image']=photos[0]
                if wants and ctx.enabled('additional_images'):row['additional_images']=extra_slots(photos)
                ctx.emit_result(row)
        else:
            choices=[dict(color_name=c['color_name'],color_code=c['color_code'],**({'size':','.join(c['sizes'])} if ctx.enabled('size') else {})) for c in colors]
            if ctx.enabled('size'):
                sizes={','.join(c['sizes']) for c in colors};record['size']=next(iter(sizes)) if len(sizes)==1 else ''
            if ctx.enabled('price'):
                prices={p for c in colors for p in c['prices']};record['price']=next(iter(prices)) if len(prices)==1 else None
            for url in photos:ctx.emit_unmapped(dict(record),choices,url,shared_detail_html=record.get('detail_page',''))
        ctx.log(code+': '+str(len(colors))+'색상, '+str(len(photos))+'사진 수집 완료','SUCCESS')
    if not matched:
        if failures:raise CrawlError(' / '.join(dict.fromkeys(failures)))
        raise CrawlError('세정몰 검색 결과 중 상세 모델명이 정확히 일치하는 상품 없음: '+code)

def crawl(ctx):
    ctx.log('인디안 공식몰 '+REVISION,'INFO')
    try:_crawl(ctx)
    except Exception as exc:ctx.fail_item(str(exc));raise
