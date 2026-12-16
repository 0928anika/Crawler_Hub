PORTAL_API_VERSION = 1
"""FILA official Shopify pages: exact style/color, public originals and notices."""
import hashlib
import html
import io
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from urllib.parse import parse_qsl,quote,urlencode,urljoin,urlsplit,urlunsplit

from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image,validate_gallery_image,gallery_slots
from detail_store import excel_detail

SITE='https://www.fila.co.kr'
HOSTS={'www.fila.co.kr','fila.co.kr'}
REVISION='2026-12-16-fila-official-1'
STYLE=r'[A-Z]{2}[0-9]{3}[A-Z]{2}[0-9]{2}[A-Z][0-9]{3}'
HANDLE=re.compile(r'1100('+STYLE+r')([0-9]{3})',re.I)
SKIP=re.compile(r'logo|icon|banner|swatch|size.?chart|notice|delivery|shipping|coupon|gift|event|placeholder',re.I)


class CrawlError(ValueError):pass


def unique(values):return list(dict.fromkeys(value for value in values if value))


def input_code(value):
    value=str(value or '').strip()
    if value.lower().startswith(('http://','https://')):
        parsed=urlsplit(value)
        if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.port not in (None,443):raise CrawlError('휠라 공식 상품 링크를 입력하세요.')
        match=re.fullmatch(r'/products/('+HANDLE.pattern+r')/?',parsed.path,re.I)
        if not match:raise CrawlError('휠라 공식 상품 링크 형식 오류')
        value=match[1][4:]
    value=value.upper()
    if value.startswith('1100') and len(value) in (17,20):value=value[4:]
    if not re.fullmatch(STYLE+r'(?:[0-9]{3})?',value):raise CrawlError('기본 품번 13자리 또는 색상 포함 품번 16자리를 입력하세요. 예: FS264DJ01U003')
    return value[:13],value if len(value)==16 else None


def official_url(raw):
    parsed=urlsplit(urljoin(SITE,str(raw or '')))
    if parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or parsed.password or parsed.port not in (None,443):raise CrawlError('휠라 공식몰 외부 주소')
    return parsed


def product_handle(raw,base):
    try:parsed=official_url(raw)
    except ValueError:return None
    match=re.fullmatch('/products/('+HANDLE.pattern+')/?',parsed.path,re.I)
    return match[1].lower() if match and match[2].upper()==base else None


def search_handles(markup,base):
    doc=BeautifulSoup(markup,'html.parser');title=doc.title.get_text(' ',strip=True) if doc.title else ''
    if re.search(r'검색\s*결과\s*0\s*개',title):return []
    # Shopify's declared search-product handles include colors whose cards
    # are not yet inserted by the site's client-side search controller.
    found=[m[1].lower() for m in re.finditer(r'"handle"\s*:\s*"(1100'+re.escape(base)+r'[0-9]{3})"',markup,re.I)]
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
    doc=BeautifulSoup(markup,'html.parser');match=HANDLE.fullmatch(handle)
    if not match or match[1].upper()!=base:raise CrawlError('요청 품번과 상품 주소 불일치')
    full=base+match[2];main=doc.select_one('[data-crema-product-code][data-url]')
    if main is None or str(main.get('data-crema-product-code','')).upper()!='1100'+full:raise CrawlError('공식 상품코드 확인 실패')
    if product_handle(main.get('data-url'),base)!=handle:raise CrawlError('공식 상품 영역 주소 불일치')
    lds=ld_products(doc);product=next((row for row in lds if row.get('@type')=='Product' and product_handle(row.get('url'),base)==handle),{})
    group=next((row for row in lds if row.get('@type')=='ProductGroup' and product_handle(str(row.get('@id') or '').split('#')[0],base)==handle),{})
    if not product or (product.get('brand') or {}).get('name')!='FILA':raise CrawlError('휠라 공식 상품 데이터 확인 실패')
    shown=re.search(r'색상\s*:\s*([0-9]{3})\s*\(([^)]+)\)',main.get_text(' ',strip=True))
    if not shown or shown[1]!=match[2]:raise CrawlError('공식 상품과 색상코드 불일치')
    color=shown[2].strip()
    if product.get('color') and str(product['color']).strip()!=color:raise CrawlError('상품 JSON과 색상명 불일치')
    offers=product.get('offers') or [];offers=[offers] if isinstance(offers,dict) else offers
    if not offers or any(not isinstance(row,dict) or not str(row.get('sku') or '').upper().startswith('1100'+full) for row in offers):raise CrawlError('색상별 공식 사이즈 옵션 확인 실패')
    variant=json_script(main,'script[data-selected-variant]')
    if variant and not str(variant.get('sku') or '').upper().startswith('1100'+full):raise CrawlError('선택 옵션 품번 불일치')
    gallery=images(main.select_one('.product__media-gallery'),ctx);models=[]
    for section in doc.select('[id*="model_slider"]'):
        for url in images(section,ctx):
            filename=urlsplit(url).path.rsplit('/',1)[-1]
            if re.match(re.escape('1100'+full)+r'[-_]',filename,re.I):models.append(url)
    siblings=unique(product_handle(node.get('data-product-url'),base) for node in main.select('input[data-product-url]'))
    return dict(doc=doc,main=main,product=product,group=group,variant=variant,full=full,code=base,color=color,color_code=match[2],offers=offers,gallery=gallery,models=unique(models),siblings=siblings)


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
    def __init__(self,ctx,page):self.ctx=ctx;self.page=page
    def read(self,url,detail=False):
        parsed=official_url(url)
        if parsed.path!='/search' and not re.fullmatch('/products/'+HANDLE.pattern,parsed.path,re.I):raise CrawlError('공식 검색·상품 주소만 조회합니다.')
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
            context=browser.new_context(locale='ko-KR');page=context.new_page();page.set_default_timeout(8000)
            yield BrowserClient(ctx,page)
        finally:browser.close()


def checked_images(ctx,urls,cache):
    pending=[url for url in unique(urls) if url not in cache]
    def read(url):
        for attempt in range(3):
            result=check_public_image(url,timeout=8,retries=0,max_bytes=30_000_000,checkpoint=ctx.checkpoint)
            if result['status']!='unknown' or attempt==2:break
            for _ in range(5 if attempt==0 else 15):ctx.checkpoint();time.sleep(.1)
        result['attempts']=attempt+1
        if result['status']=='accessible':
            with Image.open(io.BytesIO(result['data'])) as image:
                if getattr(image,'is_animated',False):return url,dict(status='inaccessible',reasons=['움직이는 이미지'])
            result['digest']=hashlib.sha256(result['data']).hexdigest()
        return url,result
    with ThreadPoolExecutor(max_workers=4) as pool:
        for url,result in pool.map(read,pending):ctx.checkpoint();cache[url]=result
    for url in pending:
        if cache[url]['status']!='accessible':ctx.log('공식 이미지 제외: '+url+' / '+', '.join(cache[url].get('reasons',[])),'WARNING')
        elif cache[url].get('attempts',1)>1:ctx.log('이미지 연결 재시도 후 복구: '+str(cache[url]['attempts'])+'회 / '+url,'INFO')


def record_for(ctx,data,page_data,cache):
    product=data['product'];name=str(product.get('name') or '').strip()
    name=re.sub(r'^\s*(?:\[[^\]]*\]\s*)+','',name)
    for token in ('FILA','휠라',data['full'],data['code']):name=re.sub(r'(?<![A-Z0-9가-힣])'+re.escape(token)+r'(?![A-Z0-9가-힣])',' ',name,flags=re.I)
    name=re.sub(r'\s+',' ',name).strip(' _-/')
    if not name:raise CrawlError('공식 상품명 누락')
    record=dict(product_code=data['code'],product_name=name,product_url=page_data['url'],color=data['color'],color_name=data['color'],color_code=data['color_code'],**{'원본 상품명':product['name']})
    if ctx.enabled('size'):
        order=product.get('size') if isinstance(product.get('size'),list) else []
        record['size']=','.join(unique([str(size) for size in order]+[str(row.get('name') or '') for row in data['offers']]))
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
            if validation['passed']:candidates.append(dict(url=url,validation=validation));seen.add(result['digest'])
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
            if result['status']=='accessible' and result['digest'] not in seen:kept.append(url);seen.add(result['digest'])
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
            if full:pending=['1100'+full.lower()]
            else:
                ctx.stage('휠라 공식 기본 품번 검색: '+base)
                search=client.read(SITE+'/search?'+urlencode(dict(q=base,type='product')))
                pending=search_handles(search['html'],base)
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
                    errors.append(str(exc));ctx.fail_item(handle+' / '+str(exc))
                    if '[공식몰 접근 제한]' in str(exc):break
        if errors:raise CrawlError('휠라 일부 색상 수집 미완료: '+' / '.join(errors))
    except Exception as exc:
        if not errors:ctx.fail_item(str(exc))
        raise
