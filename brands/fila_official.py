PORTAL_API_VERSION = 1
"""FILA official Shopify pages: exact style/color, public originals and notices."""
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import parse_qsl,quote,urlencode,urljoin,urlsplit,urlunsplit

from bs4 import BeautifulSoup
from crawler_rules import validate_gallery_image,gallery_slots
from fila_images import check_fila_photo
from detail_store import excel_detail

SITE='https://www.fila.co.kr'
HOSTS={'www.fila.co.kr','fila.co.kr'}
REVISION='2026-12-30-fila-all-lines-1'
PAGE_GAP=1.0  # 색상 페이지 사이 간격(초): 몰아서 요청하면 공홈이 429로 막음
STYLE=r'[A-Z]{2}[0-9]{3}[A-Z]{2}[0-9]{2}[A-Z][0-9]{3}'
# 상품 주소 = 앞번호 4자리 + 품번 + 색상코드 3자리 (2026-12-30 공홈 목록에서 확인)
#   1100 성인 fs264dj01u003·041 / 예전 신발 1xm02348h·063   1200 키즈 fk271jk07x001·260
#   1170 언더웨어 fi254wb13f001·001 / fi263dr07f006-31·639 / fi4bah1447f·lbe   1260 fv4drh1201f·chk
HANDLE=re.compile(r'(1[0-9]{3})([A-Z0-9]{6,17}?)(?:-([0-9]{2}))?([A-Z0-9]{3})',re.I)
LINES={'FI':'1170','FK':'1200','FV':'1260'}
FULL=re.compile('(?:'+STYLE+r'(?:-[0-9]{2})?[0-9]{3}|[A-Z]{2}[0-9][A-Z]{3}[0-9]{4}[A-Z]{4}|[0-9][A-Z]{2}[0-9]{5}[A-Z][0-9]{3})')
BASE=re.compile('(?:'+STYLE+r'|[A-Z]{2}[0-9][A-Z]{3}[0-9]{4}[A-Z]?|[0-9][A-Z]{2}[0-9]{5}[A-Z])')
SKIP=re.compile(r'logo|icon|banner|swatch|size.?chart|notice|delivery|shipping|coupon|gift|event|placeholder',re.I)


class CrawlError(ValueError):pass


def unique(values):return list(dict.fromkeys(value for value in values if value))


def split_handle(handle):
    """상품 주소 → (전체 품번, 기본 품번, 색상코드)."""
    match=HANDLE.fullmatch(str(handle or ''))
    return (match[0][4:].upper(),match[2].upper(),match[4].upper()) if match else None


def same_style(found,wanted):
    """언더웨어 예전 품번은 FI4BAH1447F인데 끝 글자를 빼고 FI4BAH1447로 쓰기도 한다."""
    return found==wanted or bool(re.fullmatch(re.escape(wanted)+'[A-Z]',found)) and not re.fullmatch(STYLE,wanted)


def input_code(value):
    value=str(value or '').strip()
    if value.lower().startswith(('http://','https://')):
        parsed=urlsplit(value)
        if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.port not in (None,443):raise CrawlError('휠라 공식 상품 링크를 입력하세요.')
        match=re.fullmatch('/products/([^/]+)/?',parsed.path,re.I);parts=split_handle(match[1]) if match else None
        if not parts:raise CrawlError('휠라 공식 상품 링크 형식 오류')
        return parts[1],parts[0]
    value=re.sub(r'\s+','',value).upper()
    if value[:4] in ('1100',*LINES.values()) and (FULL.fullmatch(value[4:]) or BASE.fullmatch(value[4:])):value=value[4:]
    if FULL.fullmatch(value):return split_handle('1100'+value)[1],value
    if BASE.fullmatch(value):return value,None
    raise CrawlError('휠라 품번 형식이 아닙니다. 기본 품번(FS264DJ01U003, FK271JK07X001, FI4BAH1447F), 색상 포함 품번(FS264DJ01U003041, FI263DR07F006-31639) 또는 상품 링크를 입력하세요.')


def direct_handle(value,full):
    """입력에 적힌 앞번호를 우선하고, 없으면 품번 첫 두 글자로 정한다."""
    text=str(value or '').strip().upper().split('?')[0].rstrip('/').rsplit('/',1)[-1]
    prefix=text[:4] if text[4:]==full else LINES.get(full[:2],'1100')
    return (prefix+full).lower()


def official_url(raw):
    parsed=urlsplit(urljoin(SITE,str(raw or '')))
    if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.port not in (None,443):raise CrawlError('휠라 공식몰 외부 주소')
    return parsed


def product_handle(raw,base):
    try:parsed=official_url(raw)
    except ValueError:return None
    match=re.fullmatch('/products/([^/]+)/?',parsed.path,re.I);parts=split_handle(match[1]) if match else None
    return match[1].lower() if parts and same_style(parts[1],base) else None


def search_handles(markup,base):
    doc=BeautifulSoup(markup,'html.parser');title=doc.title.get_text(' ',strip=True) if doc.title else ''
    if re.search(r'검색\s*결과\s*0\s*개',title):return []
    # Shopify's declared search-product handles include colors whose cards
    # are not yet inserted by the site's client-side search controller.
    found=[product_handle('/products/'+m[1],base) for m in re.finditer(r'"handle"\s*:\s*"(1[0-9]{3}[A-Z0-9-]+)"',markup,re.I)]
    found += [product_handle(node.get('href'),base) for node in doc.select('a[href*="/products/"]')]
    return sorted(unique(found))


def json_script(doc,selector):
    node=doc.select_one(selector)
    try:return json.loads(node.get_text()) if node else {}
    except ValueError:raise CrawlError('공식 JSON 해석 실패: '+selector)


def ld_products(doc):
    data=[]
    for node in doc.select('script[type="application/ld+json"]'):
        try:value=json.loads(node.get_text())
        except ValueError:continue
        data.extend(value if isinstance(value,list) else [value])
    return [item for item in data if isinstance(item,dict)]


def image_url(raw,ctx=None):
    if not raw or str(raw).startswith('data:'):return ''
    try:parsed=official_url(raw)
    except ValueError:return ''
    if not parsed.path.startswith('/cdn/shop/files/') or '..' in parsed.path.split('/') or SKIP.search(parsed.path):return ''
    # Display thumbnails use crop=center plus width/height. Keep the declared
    # original file and its version; never carry thumbnail clipping into WING.
    params=[(key,value) for key,value in parse_qsl(parsed.query,keep_blank_values=True) if key not in ('crop','width','height')]
    url=urlunsplit(('https','www.fila.co.kr',quote(parsed.path,safe='/%:@!~*()-._'),urlencode(params),''))
    if len(url)>200:
        if ctx:ctx.log('200자 초과 이미지 URL 제외: '+str(len(url))+'자 / '+url,'WARNING')
        return ''
    return url


def images(node,ctx=None):
    if node is None:return []
    return unique(image_url(img.get('data-src') or img.get('data-original') or img.get('src'),ctx) for img in node.select('img'))


def parse_product(markup,handle,base,ctx=None):
    doc=BeautifulSoup(markup,'html.parser');parts=split_handle(handle)
    if not parts or not same_style(parts[1],base):raise CrawlError('요청 품번과 상품 주소 불일치')
    full,style,color_code=parts;sku=handle.upper();main=doc.select_one('[data-crema-product-code][data-url]')
    if main is None or str(main.get('data-crema-product-code','')).upper()!=sku:raise CrawlError('공식 상품코드 확인 실패')
    if product_handle(main.get('data-url'),base)!=handle:raise CrawlError('공식 상품 영역 주소 불일치')
    lds=ld_products(doc);product=next((row for row in lds if row.get('@type')=='Product' and product_handle(row.get('url'),base)==handle),{})
    group=next((row for row in lds if row.get('@type')=='ProductGroup' and product_handle(str(row.get('@id') or '').split('#')[0],base)==handle),{})
    if not product or (product.get('brand') or {}).get('name')!='FILA':raise CrawlError('휠라 공식 상품 데이터 확인 실패')
    shown=re.search(r'색상\s*:\s*([A-Z0-9]{3})\s*\(([^)]+)\)',main.get_text(' ',strip=True))
    if not shown or shown[1]!=color_code:raise CrawlError('공식 상품과 색상코드 불일치')
    color=shown[2].strip()
    if product.get('color') and str(product['color']).strip()!=color:raise CrawlError('상품 JSON과 색상명 불일치')
    offers=product.get('offers') or [];offers=[offers] if isinstance(offers,dict) else offers
    if not offers or any(not isinstance(row,dict) or not str(row.get('sku') or '').upper().startswith(sku) for row in offers):raise CrawlError('색상별 공식 사이즈 옵션 확인 실패')
    variant=json_script(main,'script[data-selected-variant]')
    if variant and not str(variant.get('sku') or '').upper().startswith(sku):raise CrawlError('선택 옵션 품번 불일치')
    gallery=images(main.select_one('.product__media-gallery'),ctx);models=[]
    for section in doc.select('[id*="model_slider"]'):
        for url in images(section,ctx):
            filename=urlsplit(url).path.rsplit('/',1)[-1]
            if re.match(re.escape(sku)+r'[-_]',filename,re.I):models.append(url)
    siblings=unique(product_handle(node.get('data-product-url'),base) for node in main.select('input[data-product-url]'))
    return dict(doc=doc,main=main,product=product,group=group,variant=variant,full=full,code=style,color=color,color_code=color_code,offers=offers,gallery=gallery,models=unique(models),siblings=siblings)


def table(rows,title):
    rows=[(str(k).strip(),str(v).strip()) for k,v in rows if k and v]
    return '<h3>'+html.escape(title)+'</h3><table><tbody>'+''.join('<tr><th>'+html.escape(k)+'</th><td>'+html.escape(v)+'</td></tr>' for k,v in rows)+'</tbody></table>' if rows else ''


def notice_rows(doc):
    for heading in doc.find_all(['h2','h3','summary']):
        if heading.get_text(strip=True)!='상품정보고시':continue
        area=heading.find_parent(class_=re.compile('accordion')) or heading.parent;rows=[]
        for row in area.select('.sub__content'):
            key=row.select_one('.sub__content-heading');value=row.select_one('.sub__content-text')
            if key and value:rows.append((key.get_text(' ',strip=True),value.get_text(' ',strip=True)))
        if rows:return rows
    return []


def fit_rows(doc):
    data=json_script(doc,'script[data-product-filters]');rows=[]
    for key,label in [('fit_unit_cd','핏'),('strch_cntn','신축성'),('thk_cntn','두께'),('fnct_yn','기능성'),('clth_wt_val','무게')]:
        value=str(data.get(key) or '').strip()
        if value and value not in ('0','없음','None') and not re.search('상세.*(?:참고|참조|확인)',value):rows.append((label,value))
    return rows


def clean_size_tables(markup):
    doc=BeautifulSoup(markup or '','html.parser');out=[]
    for node in doc.select('table.js-global-size-table'):
        rows=node.select('tr')
        if len(rows)<2 or not re.search('사이즈|SIZE|총장|가슴|어깨|허리|기장',node.get_text(' ',strip=True),re.I):continue
        content=[]
        for row in rows:
            cells=[]
            for cell in row.find_all(['th','td'],recursive=False):
                span=''.join(' '+key+'="'+str(cell[key])+'"' for key in ('rowspan','colspan') if str(cell.get(key,'')).isdigit() and 1<int(cell[key])<100)
                tag='th' if row.find_parent('thead') else cell.name
                cells.append('<'+tag+span+'>'+html.escape(cell.get_text(' ',strip=True))+'</'+tag+'>')
            content.append('<tr>'+''.join(cells)+'</tr>')
        out.append('<table>'+''.join(content)+'</table>')
    if not out:return ''
    unit=doc.select_one('.fit_product_combined_fit_product__size_unit')
    note=doc.select_one('.fit_product_combined_fit_product__size_description')
    return '<h3>실측 사이즈</h3>'+('<p>'+html.escape(unit.get_text(' ',strip=True))+'</p>' if unit else '')+''.join(out)+('<p>'+html.escape(note.get_text(' ',strip=True))+'</p>' if note else '')


class BrowserClient:
    def __init__(self,ctx,page):self.ctx=ctx;self.page=page;self.reads=0
    def read(self,url,detail=False):
        parsed=official_url(url)
        if parsed.path!='/search' and not (parsed.path.startswith('/products/') and split_handle(parsed.path[10:].rstrip('/'))):raise CrawlError('공식 검색·상품 주소만 조회합니다.')
        for _ in range(int(PAGE_GAP*10) if self.reads else 0):self.ctx.checkpoint();time.sleep(.1)
        self.reads+=1
        self.ctx.checkpoint();response=self.page.goto(url,wait_until='domcontentloaded',timeout=30000);status=response.status if response else None
        if status!=200:
            retry=response.headers.get('retry-after') if response else ''
            reason='[공식 상품 페이지 없음]' if status in (404,410) else '[공식몰 접근 제한]' if status in (401,403,429) else '[공식몰 응답 오류]'
            raise CrawlError(reason+' HTTP '+str(status)+((' · '+retry+'초 후 재시도') if retry else '')+' / '+url)
        current=official_url(self.page.url)
        if current.path.rstrip('/')!=parsed.path.rstrip('/'):raise CrawlError('공식 상품·검색 주소가 다른 페이지로 이동했습니다.')
        if parsed.path.startswith('/products/'):
            self.page.locator('script[data-selected-variant]').wait_for(state='attached',timeout=10000)
        self.ctx.checkpoint();markup=self.page.content();sizes=''
        if detail and parsed.path.startswith('/products/'):
            try:
                for _ in range(6):
                    close=self.page.locator('.notice-popup__dialog.is-open [data-notice-close]')
                    if not close.count():break
                    close.last.click(timeout=1500)
                button=self.page.locator('[data-crema-fit-guide-button] button:visible')
                if button.count():
                    button.first.click(timeout=2000)
                    container=self.page.locator('#CremaReviewDetailModal [data-product-code]').first
                    if not container.count() or container.get_attribute('data-product-code').upper()!=parsed.path.split('/')[-1].upper():raise CrawlError('실측 모달의 상품코드 불일치')
                    iframe=container.locator('iframe').first
                    iframe.wait_for(state='attached',timeout=3000)
                    frame=iframe.element_handle().content_frame()
                    if frame:
                        frame.locator('table.js-global-size-table').first.wait_for(state='attached',timeout=5000)
                        origin=urlsplit(frame.url)
                        if origin.scheme!='https' or not re.fullmatch(r'fit[0-9]*\.cre\.ma',origin.hostname or '') or ('/FIT/PRODUCTS/'+parsed.path.split('/')[-1].upper()+'/') not in origin.path.upper():raise CrawlError('실측 표의 공식 상품 연결 불일치')
                        sizes=clean_size_tables(frame.content())
                if not sizes:self.ctx.log('공식 실측 사이즈 표 미확인: 상품고시의 사이즈와 옵션 원문은 수집합니다.','WARNING')
            except Exception as exc:
                self.ctx.log('공식 실측 사이즈 모달 미로딩: '+str(exc).splitlines()[0],'WARNING')
        return dict(html=markup,url=url,sizes=sizes)


@contextmanager
def browser_client(ctx):
    from playwright.sync_api import sync_playwright,Error
    with sync_playwright() as runtime:
        browser=None;failures=[]
        for options in (dict(channel='msedge'),dict(channel='chrome'),{}):
            try:browser=runtime.chromium.launch(headless=True,**options);break
            except Error as exc:failures.append(str(exc).splitlines()[0])
        if browser is None:raise CrawlError('휠라 수집용 브라우저 실행 실패: '+' / '.join(failures))
        try:
            context=browser.new_context(locale='ko-KR')
            # DOM/JSON and Crema tables remain loaded; gallery media are
            # fetched once by the bounded parallel public-image checker.
            context.route('**/*',lambda route:route.abort() if route.request.resource_type in ('image','media','font') else route.continue_())
            page=context.new_page();page.set_default_timeout(8000)
            yield BrowserClient(ctx,page)
        finally:browser.close()


def checked_images(ctx,urls,cache):
    pending=[url for url in unique(urls) if url not in cache]
    def read(url):
        return url,check_fila_photo(url,checkpoint=ctx.checkpoint)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url,result in pool.map(read,pending):ctx.checkpoint();cache[url]=result
    for url in pending:
        if cache[url]['status']!='accessible':ctx.log('공식 이미지 제외: '+url+' / '+', '.join(cache[url].get('reasons',[])),'WARNING')
        elif cache[url].get('attempts',1)>1:ctx.log('이미지 연결 재시도 후 복구: '+str(cache[url]['attempts'])+'회 / '+url,'INFO')
        for warning in cache[url].get('warnings',[]):
            if 'BasicConstraints' in warning:ctx.log(warning,'INFO')


def record_for(ctx,data,page_data,cache):
    product=data['product'];name=str(product.get('name') or '').strip()
    name=re.sub(r'^\s*(?:\[[^\]]*\]\s*)+','',name)
    for token in ('FILA','휠라',data['full'],data['code']):name=re.sub(r'(?<![A-Z0-9가-힣])'+re.escape(token)+r'(?![A-Z0-9가-힣])',' ',name,flags=re.I)
    name=re.sub(r'\s+',' ',name).strip(' _-/')
    if not name:raise CrawlError('공식 상품명 누락')
    record=dict(product_code=data['code'],product_name=name,product_url=page_data['url'],color=data['color'],color_name=data['color'],color_code=data['color_code'],**{'원본 상품명':product['name']})
    if ctx.enabled('size'):
        order=product.get('size') if isinstance(product.get('size'),list) else []
        # 순서는 Product.size, 값은 실제 옵션명. 가방은 size에 '000(Free) (25*30*11)'처럼 치수가 덧붙어 옵션명과 다르다.
        order=[str(size).strip() for size in order];names=unique([str(row.get('name') or '').strip() for row in data['offers']])
        place=lambda name:next((i for i,size in enumerate(order) if size==name),next((i for i,size in enumerate(order) if size.startswith(name+' ')),len(order)))
        extra=[size for size in order if not any(size==name or size.startswith(name+' ') for name in names)]
        record['size']=','.join(sorted(names+extra,key=place))
    if ctx.enabled('price'):
        prices=[row.get('price') for row in data['offers']]
        valid=[int(float(value)) for value in prices if re.fullmatch(r'[0-9]+(?:\.0+)?',str(value)) and float(value)>0]
        record['price']=valid[0] if len(valid)==len(prices) and len(set(valid))==1 else None
        if record['price'] is None:ctx.log('사이즈별 판매가가 다르거나 불명확해 공통 판매가는 빈칸입니다.','WARNING')
    if ctx.enabled('regular_price'):
        cents=data['variant'].get('compare_at_price');record['regular_price']=cents//100 if type(cents) is int and cents>0 and cents%100==0 else None
        if record['regular_price'] is None:ctx.log('독립 정상가 compare_at_price 없음: 빈칸으로 저장합니다.','WARNING')
    if ctx.enabled('category'):
        tags=[node.get_text(' ',strip=True) for node in data['main'].select('.product__title-tags a')]
        record['category']=' > '.join(unique(tags+[data['group'].get('category','')]))
    want_gallery=ctx.enabled('main_image') or ctx.enabled('additional_images');want_detail=ctx.enabled('detail_page')
    urls=unique((data['gallery'] if want_gallery or want_detail else [])+(data['models'] if want_detail else []))
    if urls:checked_images(ctx,urls,cache)
    if want_gallery:
        candidates=[];seen=set()
        for url in data['gallery']:
            result=cache[url]
            if result['status']!='accessible' or result['digest'] in seen:continue
            validation=validate_gallery_image(result['data'],role='product_shot',mapping_verified=True,single_shot_verified=True,
                mapping_evidence='공식 색상별 상품 '+data['full']+'의 product__media-gallery',content_evidence='공식 상품 갤러리 원본')
            if validation['passed']:candidates.append(dict(url=result.get('image_url',url),validation=validation));seen.add(result['digest'])
            else:ctx.log('대표·추가 이미지 규격 제외: '+url+' / '+', '.join(validation['reasons']),'WARNING')
        main,extras,warning=gallery_slots(candidates)
        if not main:raise CrawlError('해당 색상의 규격 통과 갤러리 사진이 없습니다: '+data['full'])
        if ctx.enabled('main_image'):record['main_image']=main
        if ctx.enabled('additional_images'):record['additional_images']=','.join(extras)
        if warning:ctx.log(warning,'WARNING')
    if want_detail:
        kept=[];seen=set()
        for url in urls:
            result=cache[url]
            if result['status']=='accessible' and result['digest'] not in seen:kept.append(result.get('image_url',url));seen.add(result['digest'])
        if not kept:raise CrawlError('실제 상품 상세 이미지를 확인하지 못했습니다: '+data['full'])
        body='<div>'+''.join('<p><img src="'+html.escape(url,quote=True)+'" style="display:block;max-width:100%;height:auto;margin:auto"></p>' for url in kept)
        body+=table(notice_rows(data['doc']),'상품정보고시')+table(fit_rows(data['main']),'핏 & 스펙')+page_data.get('sizes','')+'</div>'
        compact,overflow=excel_detail(body)
        if overflow:raise CrawlError('상세 HTML이 엑셀 셀 한도를 초과합니다.')
        record['detail_page']=compact
    return record


def crawl(ctx):
    cache={};seen=set();errors=[]
    try:
        base,full=input_code(ctx.product_code);ctx.log('휠라 공홈 '+REVISION,'INFO')
        with browser_client(ctx) as client:
            def find(word):
                ctx.stage('휠라 공식 품번 검색: '+word)
                return search_handles(client.read(SITE+'/search?'+urlencode(dict(q=word,type='product')))['html'],base)
            pending=[direct_handle(ctx.product_code,full)] if full else find(base);searched=not full
            if not pending:raise CrawlError('[공식 검색 결과 없음] 정확한 품번을 찾지 못했습니다: '+base)
            while pending:
                handle=pending.pop(0)
                if handle in seen:continue
                seen.add(handle);ctx.stage('휠라 색상 상품 수집: '+handle[4:].upper())
                try:
                    page=client.read(SITE+'/products/'+handle,detail=ctx.enabled('detail_page'))
                    data=parse_product(page['html'],handle,base,ctx)
                    if not full:pending.extend(sibling for sibling in data['siblings'] if sibling not in seen and sibling not in pending)
                    row=record_for(ctx,data,page,cache);ctx.emit_result(row)
                    ctx.log(data['full']+' · '+data['color']+' 자동 연결 완료','SUCCESS')
                except Exception as exc:
                    if not searched and '[공식 상품 페이지 없음]' in str(exc):
                        searched=True;pending=[found for found in find(full) if split_handle(found)[0]==full and found not in seen]
                        if pending:ctx.log('품번 앞번호가 달라 공식 검색에서 찾은 주소로 수집합니다: '+pending[0],'INFO');continue
                    errors.append(str(exc));ctx.fail_item(handle+' / '+str(exc))
                    if '[공식몰 접근 제한]' in str(exc):break
        if errors:raise CrawlError('휠라 일부 색상 수집 미완료: '+' / '.join(errors))
    except Exception as exc:
        if not errors:ctx.fail_item(str(exc))
        raise
