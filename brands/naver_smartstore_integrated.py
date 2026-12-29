PORTAL_API_VERSION = 1
import hashlib, html, io, json, re, time, base64, binascii, os, subprocess, tempfile
import sys
from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager
from urllib.request import build_opener
from urllib.error import URLError
from urllib.parse import urlsplit, unquote, urlencode, urljoin, parse_qs
from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image, gallery_slots
from naver_store import SHOPPING, WINDOW, store_url
SITE = 'https://smartstore.naver.com'
STORE = 'ncsongpa269'
POLICY = dict(min_side=500,max_bytes=10000000,max_aspect=1.8,formats=['JPEG','PNG','WEBP'])

def money(value):
    if isinstance(value,bool):return None
    try:
        number=float(value)
        return int(number) if number>0 and number.is_integer() else None
    except (ValueError,TypeError,OverflowError):return None


def public_image(ctx,url,cache,detail=False):
    parsed = urlsplit(url)
    external=False
    if parsed.scheme!='https' or parsed.username or parsed.password or '..' in unquote(parsed.path).split('/') or not (external or parsed.hostname in ('shop-phinf.pstatic.net','shop1.phinf.naver.net','shop2.phinf.naver.net')):
        raise ValueError('확인되지 않은 상품 이미지 호스트: '+url)
    key=(url,detail)
    if key not in cache:
        earlier=cache.get((url,not detail))
        cache[key]=earlier if earlier and earlier['status']=='accessible' and (detail or len(earlier.get('data',b''))<=10000000) else check_public_image(url,timeout=12,retries=1,max_bytes=64*1024*1024 if detail else 10000000,checkpoint=ctx.checkpoint)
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


def gallery(ctx,product,cache,require=True):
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
    if require and not accepted:raise ValueError('공식 갤러리에서 규격을 통과한 상품 사진이 없습니다.')
    return accepted

OCR_SCRIPT = r"""[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)

$ProgressPreference='SilentlyContinue'
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1})[0]
function Await($Op,$Type) { $task=$asTask.MakeGenericMethod($Type).Invoke($null,@($Op));$task.Wait();$task.Result }

$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new('ko-KR'))
if ($null -eq $engine) { throw 'Korean OCR language is not installed' }
foreach($ImagePath in $ImagePaths) {
try {
$file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
[pscustomobject]@{text=$result.Text} | ConvertTo-Json -Compress
} catch { [pscustomobject]@{error=$_.Exception.Message} | ConvertTo-Json -Compress } finally { if ($bitmap) {$bitmap.Dispose();$bitmap=$null}; if ($stream) {$stream.Dispose();$stream=$null} }

}
"""

def ocr_many(ctx, pictures):
    """Decode only the tiles in progress, preserving every pixel and tile order."""
    if not pictures:return []
    from concurrent.futures import ThreadPoolExecutor
    with tempfile.TemporaryDirectory(prefix='smartstore-body-ocr-') as folder:
        def prepare(owner):
            ctx.checkpoint()
            tiles=[]
            with Image.open(io.BytesIO(pictures[owner])) as picture:
                width=min(1200,picture.width)
                scaled=picture.convert('RGB').resize((width,round(picture.height*width/picture.width)))
            with scaled:
                for y in range(0,scaled.height,2100):
                    ctx.checkpoint()
                    path=Path(folder)/(str(owner)+'-'+str(y)+'.png')
                    with scaled.crop((0,y,width,min(y+2300,scaled.height))) as tile:
                        # Temporary local files. Lossless PNG without compression work.
                        tile.save(path,compress_level=0)
                    tiles.append(str(path.resolve()))
            return tiles
        paths=[];owners=[]
        with ThreadPoolExecutor(max_workers=2) as pool:
            for owner,tiles in enumerate(pool.map(prepare,range(len(pictures)))):
                paths.extend(tiles);owners.extend([owner]*len(tiles))
        script=OCR_SCRIPT
        manifest=Path(folder)/'tiles.json'
        manifest.write_text(json.dumps(paths,ensure_ascii=False),encoding='utf-8')
        script="$ImagePaths=Get-Content -LiteralPath '"+str(manifest.resolve()).replace("'","''")+"' -Raw -Encoding UTF8 | ConvertFrom-Json\n"+script
        command=base64.b64encode(script.encode('utf-16le')).decode('ascii')
        process=subprocess.Popen(['powershell.exe','-NoProfile','-NonInteractive','-EncodedCommand',command],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',errors='replace',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        deadline=time.monotonic()+min(120,20+len(paths)*10)
        try:
            while True:
                ctx.checkpoint()
                if time.monotonic()>deadline:raise ValueError('상세 이미지 OCR 검사 시간 초과')
                try:
                    output,error=process.communicate(timeout=.2);break
                except subprocess.TimeoutExpired:pass
            if process.returncode:raise ValueError('Windows 한국어 OCR 검사 실행 실패')
        finally:
            if process.poll() is None:process.kill();process.communicate()
    try:
        tiles=[json.loads(line) for line in output.splitlines() if line.strip()]
        if len(tiles)!=len(owners):raise ValueError('OCR tile count mismatch')
        results=['' for _ in pictures]
        for owner,tile in zip(owners,tiles):
            if 'error' in tile:results[owner]=ValueError('OCR 이미지 검사 실패: '+tile['error'])
            elif not isinstance(results[owner],Exception):results[owner]+=tile['text']+'\n'
        return results
    except (ValueError,KeyError,TypeError) as exc:
        raise ValueError('OCR 결과 형식 확인 실패') from exc


BODY_NON_PRODUCT = re.compile(r'사이즈표|실측|사이즈가이드|상품정보|상품고시|상품품질|제품소재|제조국|제조자|세탁방법|취급주의|고객센터|배송|교환|반품|쿠폰|구매안내|품질보증|sizechart|sizeguide|careinstruction|shipping|delivery|refund|coupon',re.I)


def body_image_urls(source):
    doc=BeautifulSoup(source or '', 'html.parser');area=doc.select_one('.se-main-container') or doc;found=[]
    for node in area.select('img'):
        declared={};component=node.find_parent(class_='se-image')
        anchor=component.select_one('[data-linkdata]') if component else None
        if anchor:
            try:declared=json.loads(anchor.get('data-linkdata') or '{}')
            except (ValueError,TypeError):pass
        url=str(declared.get('src') or node.get('data-src') or node.get('src') or '').strip()
        if url.startswith('//'):url='https:'+url
        if urlsplit(url).hostname not in ('shop-phinf.pstatic.net','shop1.phinf.naver.net','shop2.phinf.naver.net'):continue
        if url not in found:found.append(url)
    return found


def image_texts(ctx,urls,cache):
    """Share OCR between the detail HTML and gallery without retaining decoded originals."""
    missing=[u for u in urls if cache[(u,True)].get('ocr_words') is None]
    if missing:
        words=ocr_many(ctx,[cache[(u,True)]['data'] for u in missing])
        if len(words)!=len(missing):raise ValueError('상세 이미지 OCR 검사 개수 불일치')
        for url,text in zip(missing,words):
            if isinstance(text,Exception):raise ValueError('배송/판매자 안내 이미지 검사 미완료: '+str(text))
            cache[(url,True)]['ocr_words']=text
    return [cache[(u,True)]['ocr_words'] for u in urls]


OCR_BATCH_SIZE=16


def body_gallery(ctx,source,cache,skip_digests=()):
    eligible=[]
    for url in body_image_urls(source):
        if re.search(r'chart|size|guide|measur|banner|logo|collage|swatch|고시|사이즈|실측|배송',unquote(urlsplit(url).path),re.I):continue
        result=public_image(ctx,url,cache,True)
        if not result:continue
        digest=hashlib.sha256(result['data']).hexdigest()
        if digest in skip_digests:continue  # Already accepted in the gallery. HTML is independent.
        with Image.open(io.BytesIO(result['data'])) as im:
            if im.format not in POLICY['formats'] or getattr(im,'is_animated',False) or min(im.size)<500 or max(im.size)/min(im.size)>1.8 or len(result['data'])>10000000:
                ctx.log('상세 후보 제외: 개별 컷 형식/크기/비율 조건 미달 / '+url,'INFO');continue
            if internal_gutter(im):ctx.log('상세 후보 제외: 여러 컷 구분 띠 / '+url,'INFO');continue
            eligible.append((url,digest))
    kept=[]
    for offset in range(0,len(eligible),OCR_BATCH_SIZE):
        batch=eligible[offset:offset+OCR_BATCH_SIZE];ctx.stage('상세 개별 상품컷 검사 '+str(offset+1)+'/'+str(len(eligible)))
        texts=image_texts(ctx,[url for url,_ in batch],cache)
        for (url,digest),text in zip(batch,texts):
            compact=re.sub(r'\s+','',text)
            if BODY_NON_PRODUCT.search(compact) or sum(word in compact for word in ('어깨','가슴','허리','총장','밑단'))>=2:
                ctx.log('상세 후보 제외: 사이즈/고시/안내 이미지 / '+url,'INFO');continue
            kept.append((url,digest))
    return kept


def photo_candidates(ctx,product,source,cache):
    urls=gallery(ctx,product,cache,require=False);seen=set()
    for url in urls:
        result=cache.get((url,False))
        if result and result.get('data'):seen.add(hashlib.sha256(result['data']).hexdigest())
    thumbs=len(urls);added=0
    for url,digest in body_gallery(ctx,source,cache,seen):
        if url not in urls and digest not in seen:urls.append(url);seen.add(digest);added+=1
    if not urls:raise ValueError('썸네일·상세 본문에서 통과한 개별 상품컷 없음')
    ctx.log('사진 매핑 후보: 썸네일 '+str(thumbs)+'장 + 상세 개별컷 '+str(added)+'장','SUCCESS')
    return urls


def cell(value):
    if isinstance(value,dict):return '<br>'.join(html.escape(str(k))+': '+cell(v) for k,v in value.items())
    if isinstance(value,list):return '<br>'.join(cell(v) for v in value)
    return html.escape(str(value if value is not None else ''))


def information_key(key):
    key=re.sub(r'\s+','',str(key)).rstrip(':：')
    aliases={'제조일자':'제조연월','제조년월':'제조연월','제조일':'제조연월',
             '주요소재':'제품소재','소재':'제품소재','재질':'제품소재','소재및혼용률':'제품소재',
             '원산지':'제조국'}
    return aliases.get(key,key)


def information_quality(value):
    text=re.sub(r'\s+','',str(value if value is not None else ''))
    if not text or text in ('-','--') or re.search(r'\*{2,}|＊{2,}|[●•]{2,}',text):return 0
    if re.search(r'상세.*(?:참조|참고|확인|표기|기재)|^(?:상품)?상세(?:페이지|정보|설명)?$',text):return 1
    return 2


def merged_information(product):
    merged={};keys={}
    for source in (product.get('productBasicInfo') or {},(product.get('productInfoProvidedNoticeView') or {}).get('basic') or {}):
        for key,value in source.items():
            canonical=information_key(key)
            if not canonical:continue
            if canonical in keys:
                previous=keys[canonical]
                if information_quality(value)>information_quality(merged[previous]):merged[previous]=value
            else:keys[canonical]=key;merged[key]=value
    return merged


def parse_basic_information(markup):
    doc=BeautifulSoup(markup,'html.parser');result={}
    heading=doc.find(lambda node:node.name in ('strong','h2','h3','h4') and node.get_text(strip=True)=='상품정보')
    if heading:
        area=heading.parent
        for _ in range(5):
            listing=area.find('ul',recursive=False)
            if listing:
                for row in listing.find_all('li',recursive=False):
                    cells=row.find_all(['div','span'],recursive=False)
                    if len(cells)<2:continue
                    key=cells[0].get_text(' ',strip=True)
                    for button in cells[1].select('button,svg'):button.decompose()
                    value=cells[1].get_text(' ',strip=True)
                    if key and len(key)<80 and value:result.setdefault(key,value)
                break
            if area.parent is None:break
            area=area.parent
    for table in doc.select('table'):
        declared=[cell.get_text(' ',strip=True) for cell in table.select('th')]
        if not any(key in ('상품번호','상품상태','제조사','브랜드','모델명','원산지','제품소재') for key in declared):continue
        for row in table.select('tr'):
            cells=row.find_all(['th','td'],recursive=False)
            for index in range(0,len(cells)-1,2):
                key=cells[index].get_text(' ',strip=True);value=cells[index+1].get_text(' ',strip=True)
                if key and len(key)<80 and value:result.setdefault(key,value)
    return result


def read_basic_information(page,product,ctx=None):
    heading=page.get_by_text('상품정보',exact=True)
    try:
        if heading.count():heading.first.scroll_into_view_if_needed(timeout=3000)
        expand=page.get_by_role('button',name='상품정보 펼쳐보기',exact=True)
        if expand.count() and expand.first.get_attribute('aria-expanded')!='true':expand.first.click(timeout=3000,no_wait_after=True)
    except Exception as exc:
        if ctx:ctx.log('상품정보 펼치기 지연: 현재 보이는 정보와 고시로 계속 수집 / '+str(exc).splitlines()[0],'WARNING')
    result=parse_basic_information(page.content())
    shopping=product.get('naverShoppingSearchInfo') or {}
    for key,value in [('브랜드',shopping.get('brandName')),('모델명',shopping.get('modelName'))]:
        if value:result.setdefault(key,value)
    return result


def notice_table(ctx, product):
    values=merged_information(product)
    rows=[]
    for key,value in values.items():
        if information_key(key)=='상품번호':continue
        text=str(value if value is not None else '').strip()
        if not text or text in ('-', '--') or re.search(r'\*{2,}|＊{2,}|[●•]{2,}',text):continue
        if re.search(r'A\s*/?\s*S|책임자|전화|연락처|배송|택배|교환|반품|환불|판매자|고객센터|청약철회|소비자피해|분쟁처리|거래에 관한 약관',str(key),re.I):continue
        if re.search(r'배송|택배|교환|반품|환불',text):continue
        rows.append('<tr><th>'+html.escape(str(key))+'</th><td>'+cell(value)+'</td></tr>')
    if not rows:
        ctx.log('공개 상품고시 없음: 표 생략','WARNING');return ''
    return '<h3>상품정보 및 상품정보제공고시</h3><table border="1" cellpadding="8" style="width:100%;border-collapse:collapse"><tbody>'+''.join(rows)+'</tbody></table>'


def product_number(value):
    value=str(value).strip()
    if not re.fullmatch(r'[1-9][0-9]{5,19}',value): raise ValueError('품번 대신 네이버 상품번호 숫자만 입력하세요.')
    return value

def store_slug(value):
    value=str(value or '').strip().rstrip('/')
    if re.fullmatch(r'[A-Za-z0-9_-]{2,60}',value):return value.lower()
    parsed=urlsplit(value)
    if parsed.scheme=='https' and parsed.netloc=='smartstore.naver.com':
        product=re.fullmatch(r'/([A-Za-z0-9_-]{2,60})/products/[0-9]+/?',parsed.path)
        if product:return product[1].lower()
    return store_url(value).removeprefix(SITE+'/')


def store_home():
    return STORE if STORE.startswith(SHOPPING+'/') else SITE+'/'+STORE


def window_store():
    return WINDOW.fullmatch(urlsplit(STORE).path) if STORE.startswith(SHOPPING+'/') else None


def product_url(number):
    number=product_number(number)
    window=window_store()
    if window:return SHOPPING+'/window-products/'+window[1]+'/'+number
    return store_home()+'/products/'+number


def input_identifier(value):
    value=str(value or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{1,59}',value):raise ValueError('상품번호 또는 영문·숫자 품번을 입력하세요.')
    return value


def exact_model(product,code):
    model=str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip()
    if model.upper()==code.upper():return True
    return bool(re.search(r'(?<![A-Z0-9])'+re.escape(code)+r'(?![A-Z0-9])',str(product.get('name') or ''),re.I))


def window_model(product,identifier,model):
    """A Window seller can enter the whole display name in the model field."""
    if not identifier.isdigit() and exact_model(product,identifier):
        return identifier.upper()
    if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{1,59}',model):return model
    for text in (model,product.get('name') or ''):
        codes={word.upper() for word in re.findall(r'(?<![A-Za-z0-9_-])[A-Za-z0-9][A-Za-z0-9_-]{4,59}(?![A-Za-z0-9_-])',text)
               if re.search('[a-zA-Z]',word) and re.search('[0-9]',word)}
        if codes:return next(iter(codes)) if len(codes)==1 else ''
    return ''


def window_search(ctx,page,identifier):
    """Only inspect this store's results. Recommendation links are out of scope."""
    vertical,channel_id=window_store().groups()
    ctx.stage('쇼핑윈도 매장 품번 검색 · '+identifier)
    search_url=store_home()+'/search'
    response=page.goto(search_url+'?'+urlencode({'q':identifier}),wait_until='domcontentloaded',timeout=30000)
    if response and response.status>=400:
        raise ValueError('[쇼핑윈도 검색 접근 실패] HTTP '+str(response.status))
    selector='[class*="storeSearchWrapper_wrap_product_list"] a[href*="/window-products/"], a[data-nlog-area="sthschpage.pd"][href]'
    path=re.compile('/window-products/'+re.escape(vertical)+r'/([1-9][0-9]{5,19})/?')
    rows={};stable=0
    for attempt in range(40):
        ctx.checkpoint()
        current=urlsplit(page.url)
        if current.hostname in ('nid.naver.com','nid.naver.net'):
            raise ValueError('[쇼핑윈도 로그인 필요] 수집용 Chrome에서 네이버에 로그인해주세요.')
        if page.url.split('?')[0].rstrip('/')!=search_url or parse_qs(current.query).get('q')!=[identifier]:
            raise ValueError('쇼핑윈도 매장 또는 검색어 불일치')
        links=page.locator(selector).evaluate_all("""nodes => nodes.map(n =>
            [n.href, n.getAttribute('data-nlog-params') || '{}'])""")
        previous=len(rows)
        for link,params in links:
            parsed=urlsplit(link)
            match=path.fullmatch(parsed.path)
            if parsed.scheme!='https' or parsed.netloc!='shopping.naver.com' or not match:continue
            try:meta=json.loads(params)
            except ValueError:meta={}
            if meta.get('content_source_origin')=='chnl_no' and str(meta.get('content_source'))!=channel_id:continue
            if meta.get('content_id_origin')=='chnl_prod_no' and str(meta.get('content_id'))!=match[1]:continue
            rows[match[1]]=meta.get('slot_dtl_chnl_prod_nm') or ''
        if rows:
            # The window list loads more cards on scroll, without numbered links.
            if len(rows)<20:break
            stable=stable+1 if len(rows)==previous else 0
            if stable>=4:break
            page.locator(selector).last.evaluate('el=>el.scrollIntoView({block:"center"})',timeout=3000)
        elif attempt%3==0:
            text=page.locator('body').inner_text()
            if re.search(r'검색된\s*상품이\s*없|검색\s*결과가\s*없',text):
                raise ValueError('[쇼핑윈도 매장 검색 결과 0건] '+identifier)
            if re.search('비정상적인 접근|접속이 제한|접근이 제한|서비스 접속이 불가',text):
                raise ValueError('[쇼핑윈도 검색 접근 제한] 수집용 Chrome을 확인해주세요.')
        page.wait_for_timeout(250)
    if not rows:raise ValueError('[쇼핑윈도 검색 응답 확인 실패] 지정 매장의 상품 목록 미확인 · '+identifier)
    exact=[number for number,name in rows.items() if exact_model({'name':name},identifier)]
    # Product names can omit the model. In that case verify the detail field.
    return exact or list(rows)


def resolve_numbers(ctx,browser,identifier,catalog=None,page=None):
    if re.fullmatch(r'[1-9][0-9]{5,19}',identifier):return [identifier]
    if page is None:page=existing_product_tab(browser)
    if window_store():return window_search(ctx,page,identifier)
    numbers=[];seen=set()
    pending=SITE+'/'+STORE+'/search?'+urlencode({'q':identifier,'page':1})
    for index in range(1,11):
        ctx.checkpoint()
        response=page.goto(pending,wait_until='domcontentloaded',timeout=30000)
        if response and response.status>=400:raise ValueError('[검색 접근 제한] 네이버 HTTP '+str(response.status)+' / 상품 없음이 아닙니다.')
        current=urlsplit(page.url)
        if current.hostname!='smartstore.naver.com':raise ValueError('[검색 접근 실패] 로그인·접근 인증이 필요합니다.')
        if current.path.rstrip('/')!='/'+STORE+'/search':raise ValueError('[검색 응답 확인 실패] 지정 스토어 검색 화면이 아닙니다.')
        data=state_from(page.content()).get('keywordSearch') or {}
        rows=data.get('simpleProducts')
        if (str(data.get('keyword') or '').casefold()==identifier.casefold() and
            isinstance(rows,list) and isinstance(data.get('totalCount'),int) and
            str(data.get('page') or 1)==str(index) and (rows or not data['totalCount'])):
            # The page also contains recommendations. Only walk actual search rows.
            ids=[str(row.get('id') or '') for row in rows if isinstance(row,dict)]
            if catalog is not None:
                catalog.update((str(row['id']),row) for row in rows if isinstance(row,dict) and row.get('id') and exact_model(row,identifier))
            page_size=data.get('pageSize') or len(rows)
            more=isinstance(page_size,int) and index*page_size<data['totalCount']
            pending=SITE+'/'+STORE+'/search?'+urlencode({'q':identifier,'page':index+1}) if more else None
            if not data['totalCount'] and not numbers:raise ValueError('[스토어 검색 결과 0건] '+identifier)
        else:
            # Client-rendered results may arrive after DOMContentLoaded.
            ids=[];pending=None
            for _ in range(24):
                ctx.checkpoint()
                links=page.locator('a[href]').evaluate_all('(nodes) => nodes.map(n => n.href)')
                for link in links:
                    parsed=urlsplit(link)
                    if parsed.scheme!='https' or parsed.netloc!='smartstore.naver.com':continue
                    match=re.fullmatch('/'+re.escape(STORE)+r'/products/([0-9]+)/?',parsed.path)
                    if match:ids.append(match[1])
                    if parsed.path.rstrip('/')=='/'+STORE+'/search':
                        query=parse_qs(parsed.query)
                        if query.get('q')==[identifier] and query.get('page')==[str(index+1)]:pending=link
                if ids:break
                message=page.locator('body').inner_text()
                if any(word in message for word in ('비정상적인 접근','접속이 제한','접근이 제한','서비스 접속이 불가')):
                    raise ValueError('[검색 접근 제한] 네이버 검색 화면을 열 수 없습니다.')
                if re.search(r'검색\s*결과가\s*없',message):raise ValueError('[스토어 검색 결과 0건] '+identifier)
                page.wait_for_timeout(250)
        before=len(numbers)
        for number in ids:
            if number.isdigit() and number not in seen:
                seen.add(number);numbers.append(number)
        if not pending or len(numbers)==before:break
    if not numbers:raise ValueError('스토어 품번 검색 결과에 상품 링크가 없습니다: '+identifier+' / 상품번호로 직접 입력할 수도 있습니다.')
    return numbers

def verify_channel(channel,*,required=False):
    window=window_store()
    if window:
        number=channel.get('channelNo') or channel.get('id')
        if number is None and not required:return
        if str(number or '')!=window[2]:
            raise ValueError(f'쇼핑윈도 매장번호 불일치 · 요청 {window[2]} · 응답 {number or "미확인"}')
    elif channel.get('url') and channel['url']!=STORE:
        raise ValueError('지정 스토어와 응답 불일치')


def state_from(source):
    for script in BeautifulSoup(source,'html.parser').find_all('script'):
        text=script.get_text();match=re.search(r'window\.__PRELOADED_STATE__\s*=\s*',text)
        if not match: continue
        raw=re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b',lambda m:'null' if m[0]=='undefined' else m[0],text[match.end():])
        state=json.JSONDecoder().raw_decode(raw)[0]
        verify_channel(state.get('channel') or {})
        if window_store() and isinstance(state.get('product'),dict):
            verify_channel(state['product'].get('channel') or {})
        return state
    return {}

def verify_product(product,number):
    if str(product.get('id') or '')!=number: raise ValueError('요청한 상품번호와 상세 응답 불일치')
    if not str(product.get('name') or '').strip(): raise ValueError('상품명 없음: 접근/상품 응답 확인 필요')
    if window_store():verify_channel(product.get('channel') or {},required=True)


def product_record(value,number,depth=0):
    """Only unwrap product containers, never walk recommendations or other items."""
    if not isinstance(value,dict) or depth>4:return {}
    channel=value.get('channel') or {}
    if not window_store() and isinstance(channel,dict) and channel.get('url') and channel['url']!=STORE:return {}
    identifier=value.get('id') or value.get('channelProductNo')
    name=value.get('name') or value.get('productName')
    if identifier and name:
        if str(identifier)!=number:return {}
        if window_store():verify_channel(channel,required=True)
        return dict(value,id=identifier,name=name)
    for key in ('product','simpleProductForDetailPage','productDetail','data','result',number):
        found=product_record(value.get(key),number,depth+1)
        if found:return found
    return {}


def matching_product(state,number,captured):
    for value in (captured.get('product'),state.get('product'),state.get('simpleProductForDetailPage'),
                  state.get('productDetail'),captured.get('verified_listing')):
        found=product_record(value,number)
        if found:return found
    return {}


def public_store_product(number):
    """Look up the exact number in the store's own published product widgets."""
    from urllib.request import Request
    url=SITE+'/'+STORE
    with build_opener().open(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=6) as response:
        if response.geturl().rstrip('/')!=url:return {}
        raw=response.read(6000001)
    if len(raw)>6000000:return {}
    state=state_from(raw.decode('utf-8','replace'))
    if (state.get('channel') or {}).get('url')!=STORE:return {}
    widgets=state.get('widgetContents') or {}
    periods=((widgets.get('bestProductWidget') or {}).get('data') or {}).get('bestProducts') or {}
    for section in periods.values():
        if not isinstance(section,dict):continue
        for row in section.get('simpleProducts') or []:
            product=product_record(row,number)
            if product:return product
    return {}


def listing_for_page(ctx,number,source,state,listing):
    """Require a normal, same-store detail page and a matching product title."""
    doc=BeautifulSoup(source,'html.parser')
    if re.search(r'비정상적인 접근|접속이 제한|접근이 제한|서비스 접속이 불가|보안 확인을 완료',doc.get_text(' ',strip=True)):
        raise ValueError('[상품 상세 접근 제한] 네이버 접속 확인이 필요합니다. / '+number)
    if window_store():
        if re.search(r'존재하지 않는 상품|판매가 종료된 상품|상품을 찾을 수 없',doc.get_text(' ',strip=True)):
            raise ValueError('[쇼핑윈도 상품 페이지 없음] '+number)
        return {}
    title=doc.title.get_text(' ',strip=True) if doc.title else ''
    if not title or (state.get('channel') or {}).get('url') not in (None,STORE):return {}
    product=product_record(listing,number)
    if not product or not product.get('representativeImageUrl') or (product.get('optionUsable') and not (product.get('optionStandards') or product.get('optionCombinations'))):
        try:product=public_store_product(number)
        except (OSError,ValueError,TypeError,AttributeError) as exc:
            ctx.log('스토어 목록 교차 확인 실패: '+str(exc)[:120],'WARNING')
            return {}
    if not product:return {}
    compact=lambda text:re.sub(r'\s+','',html.unescape(str(text))).casefold()
    name=compact(product['name']);title=compact(title)
    if not name or not (title==name or title.startswith(name+':') or title.startswith(name+'|')):return {}
    if product.get('optionUsable') and not (product.get('optionStandards') or product.get('optionCombinations')):return {}
    ctx.log('상품 상세 데이터 누락 · 같은 스토어의 상품번호와 화면 상품명을 대조해 목록 정보를 사용합니다. / '+number,'WARNING')
    return product


def color_value(label):
    label=str(label).strip()
    coded=re.fullmatch(r'(\d{2,3})\s*\(\s*([^()]+?)\s*\)',label)
    if coded:return dict(color_code=coded[1],color_name=coded[2])
    match=re.fullmatch(r'\(([^()]+)\)\s*(.+)',label) or re.fullmatch(r'([0-9]{2,3})\s+(.+)',label)
    return dict(color_code=match[1],color_name=match[2]) if match else dict(color_code='',color_name=label)

def notice_value(product,key):
    value=((product.get('productInfoProvidedNoticeView') or {}).get('basic') or {}).get(key)
    if not isinstance(value,str):return ''
    value=value.strip()
    if not value or value in ('-', '--', '상세정보 확인') or re.search(r'상세.*(?:참조|참고|확인)|이미지.*참조',value):return ''
    return value


def named_color_option(product,source):
    """A seller can use the actual color as both the group name and its only value."""
    groups=product.get('options') or []
    rows=product.get('optionCombinations') or []
    if rows:
        if len(groups)!=1:return None
        group=str(groups[0].get('groupName') or '').strip()
        labels={str(row.get('optionName1') or '').strip() for row in rows}
        if any(row.get('optionName2') or row.get('optionName3') for row in rows):return None
    else:
        standards=product.get('optionStandards') or []
        names={str(o.get('optionGroupName') or '').strip() for o in standards}
        if len(names)!=1:return None
        group=names.pop()
        labels={str(o.get('optionName') or '').strip() for o in standards}
    if len(labels)!=1 or not group:return None
    label=labels.pop()
    if not label:return None
    def norm(value):return re.sub(r'\s+','',str(value)).casefold()
    color=color_value(label)
    key=norm(color['color_name'])
    if norm(group) not in (key,norm(label),'옵션','옵션선택','선택','색상선택','색상(패션)'):return None

    # Check the custom field against this item's own description or attributes.
    # Do not infer a sellable size from search facets such as "88, FREE".
    doc=BeautifulSoup(source or '','html.parser')
    area=doc.select_one('.se-main-container') or doc
    for br in area.select('br'):br.replace_with('\n')
    lines='\n'.join(p.get_text() for p in area.select('p')) or area.get_text()
    lines=re.sub(r'[\u200b\ufeff]','',lines)
    fields={'색상':set(),'사이즈':set()}
    for line in lines.splitlines():
        match=re.fullmatch(r'\s*(색상|사이즈)\s*[:：]\s*(.+?)\s*',line)
        if match:fields[match[1]].add(match[2])
    basic=product.get('productBasicInfo') or {}
    evidence=[basic.get('색상(패션)'),basic.get('색상'),notice_value(product,'색상')]
    details=[color_value(v) for v in fields['색상']]
    if len(details)==1 and norm(details[0]['color_name'])==key:
        color['color_code']=color['color_code'] or details[0]['color_code']
    elif not any(v and norm(color_value(str(v))['color_name'])==key for v in evidence):
        return None
    sizes=fields['사이즈']
    size=next(iter(sizes)) if len(sizes)==1 else ''
    if not sizes:size=notice_value(product,'치수') or str(basic.get('사이즈') or '').strip()
    if not re.fullmatch(r'(?:FREE(?:\s*SIZE)?|프리(?:사이즈)?|ONE\s*SIZE|F|[2-5]?X{0,3}[SML]|\d{2,3})',size,re.I):size=''
    scope='단일 색상 옵션 · '+('본문 사이즈' if sizes and size else '고시 또는 상품정보 사이즈' if size else '사이즈 미확인')
    return [dict(color,size=size,size_scope=scope)],[row.get('price') for row in rows]


def option_key(name):
    return re.sub(r'[\s\u200b\ufeff]+','',str(name or '')).casefold()


def option_kind(name):
    """Match the whole heading so a label such as '포장 색상' stays separate."""
    key=option_key(name)
    if re.fullmatch(r'(?:색상|컬러|칼라|색깔|colou?r)(?:선택)?',key):return 'color'
    if re.fullmatch(r'(?:신발|의류|운동화)?(?:사이즈|치수|size)(?:\(mm\)|mm)?(?:선택)?',key):return 'size'
    return None


def fixed_option_color(product):
    color=notice_value(product,'색상')
    if color and information_quality(color)==2:return color
    basic=product.get('productBasicInfo') or {}
    for field in ('색상','색상(패션)'):
        value=basic.get(field)
        if isinstance(value,str) and information_quality(value)==2 and not re.search(r'[,;，\n]',value):
            return value.strip()
    return ''


def combination_positions(product,groups,rows,fixed):
    positions={}
    model=str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '').strip()
    for pos,group in enumerate(groups,1):
        kind=option_kind(group.get('groupName'))
        if not kind:
            heading=option_key(group.get('groupName'))
            values={str(row.get('optionName'+str(pos)) or '').strip() for row in rows}
            # A repeated model number isn't a choice between products.
            if heading in ('품번','모델명','상품코드') and model and {v.casefold() for v in values}=={model.casefold()}:
                continue
            allowed=('선택','옵션','옵션선택',model,fixed,color_value(fixed)['color_name'])
            if heading and heading in {option_key(v) for v in allowed}:
                if all(re.fullmatch(r'(?:[1-3]\d[05](?:\s*mm)?|0?[6-9][05]|[2-5]?X{0,3}[SML]|FREE|ONE\s*SIZE)',v,re.I) for v in values):
                    kind='size'
                elif len(groups)>1 and fixed and {option_key(v) for v in values}=={option_key(fixed)}:
                    kind='color'
        if not kind or kind in positions:return None
        positions[kind]=pos
    return positions or None


def option_diagnostic(groups,rows):
    samples=[]
    for pos,group in enumerate(groups,1):
        values=dict.fromkeys(str(row.get('optionName'+str(pos)) or '?')[:36] for row in rows)
        samples.append(str(group.get('groupName') or '?')+' ('+', '.join(list(values)[:3])+')')
    return ' / '.join(samples)


def option_palette(product,source=''):
    groups=product.get('options') or []
    rows=product.get('optionCombinations') or [];colors={};deltas=[]
    if rows:
        fixed=fixed_option_color(product)
        if any(row.get('optionName'+str(pos)) for row in rows for pos in range(len(groups)+1,4)):
            raise ValueError('색상/사이즈 외 복합 옵션: 옵션명과 선택값 개수 불일치')
        positions=combination_positions(product,groups,rows,fixed)
        if not positions or (len(groups)==1 and option_key(groups[0].get('groupName'))=='색상선택'):
            single=named_color_option(product,source)
            if single:return single
        if not positions:
            raise ValueError('색상/사이즈 외 복합 옵션: 구조 확인 필요 / '+option_diagnostic(groups,rows))
        colorpos=positions.get('color')
        sizepos=positions.get('size')
        for row in rows:
            label=str(row.get('optionName'+str(colorpos)) or '').strip() if colorpos else fixed
            if not label: raise ValueError('공식 색상 옵션/고시 색상 미확인')
            color=colors.setdefault(label,dict(color_value(label),size=[]))
            size=str(row.get('optionName'+str(sizepos)) or '').strip() if sizepos else ''
            if size and size not in color['size']:color['size'].append(size)
            deltas.append(row.get('price'))
    else:
        standards=product.get('optionStandards') or []
        labels=list(dict.fromkeys(str(o.get('optionName') or '').strip() for o in standards if option_kind(o.get('optionGroupName'))=='color'))
        sizes=list(dict.fromkeys(str(o.get('optionName') or '').strip() for o in standards if option_kind(o.get('optionGroupName'))=='size'))
        labels=[v for v in labels if v];sizes=[v for v in sizes if v]
        scope='색상별 옵션'
        if not sizes and (not labels or all(option_key(o.get('optionGroupName'))=='색상선택' for o in standards)):
            single=named_color_option(product,source)
            if single:return single
        if not labels:
            fixed=fixed_option_color(product) if sizes else notice_value(product,'색상')
            if not fixed:
                if not groups and not standards:
                    return [dict(color_name='',color_code='',size='',size_scope='선택 옵션·고시 색상 없음: 색상과 사이즈 공백 보존')],[]
                raise ValueError('공식 색상 옵션/고시 색상 미확인: 실제 색상 원문이 필요합니다.')
            labels=[fixed];scope='상품정보 단일 색상·사이즈 옵션' if sizes else '상품고시 색상·치수 (선택 옵션 없음)'
            if not sizes:
                declared=notice_value(product,'치수')
                if declared:sizes=[declared]
        elif len(labels)>1 and len(sizes)>1:
            scope='상품 전체 옵션 목록 · 색상별 사이즈 조합 미확인'
        colors={label:dict(color_value(label),size=sizes,size_scope=scope) for label in labels}
    return [dict(v,size=','.join(v['size'])) for v in colors.values()],deltas

def selected_price(ctx,product,deltas):
    base=money(product.get('discountedSalePrice')) or money((product.get('benefitsView') or {}).get('discountedSalePrice')) or money(product.get('salePrice'))
    if deltas and all(isinstance(v,(int,float)) and not isinstance(v,bool) for v in deltas) and len(set(deltas))==1 and base:
        return money(base+deltas[0])
    if base:ctx.log('상품 표시 판매가 사용. 색상별 추가금 조합 미확인 시 추가금은 합산하지 않습니다.','WARNING')
    return base


def selected_regular_price(product):
    # Verified against the product header's <del> labelled '할인 전 가격'.
    # salePrice is the independently supplied before-discount amount; do not
    # reverse-calculate it from the percentage or copy a non-discounted price.
    original=money(product.get('salePrice'))
    selling=money(product.get('discountedSalePrice')) or money((product.get('benefitsView') or {}).get('discountedSalePrice'))
    return original if original and selling and original>selling else None


def detail_markup(ctx,source,product,cache):
    doc=BeautifulSoup(source,'html.parser');area=doc.select_one('.se-main-container') or doc;parts=[];seen=set()
    candidates=[]
    for url in body_image_urls(source):
        if re.search(r'banner|shipping|delivery|coupon|배송|교환|반품',unquote(urlsplit(url).path),re.I):continue
        result=public_image(ctx,url,cache,True)
        if not result:raise ValueError('본문 이미지 공개 접근 확인 실패: '+url)
        candidates.append(url)
    for offset in range(0,len(candidates),OCR_BATCH_SIZE):
        batch=candidates[offset:offset+OCR_BATCH_SIZE]
        ctx.stage('상세 이미지 문자 검사 '+str(offset+1)+'/'+str(len(candidates)))
        for url,words in zip(batch,image_texts(ctx,batch,cache)):
            if re.search(r'배송안내|배송기간|교환반품|반품안내|고객센터|구매전필독|쿠폰|shipping|delivery|refund',re.sub(r'\s+','',words),re.I):
                ctx.log('배송/판매자 안내가 포함된 상세 이미지 제외: '+url,'WARNING');continue
            parts.append('<p><img src="'+html.escape(url,quote=True)+'" style="max-width:100%;height:auto"></p>')
    for node in area.select('p'):
        value=node.get_text(' ',strip=True).replace('\u200b','').strip()
        if value and not re.search(r'배송|택배|교환|반품|환불|고객센터|쿠폰',value):parts.append('<p>'+html.escape(value)+'</p>')
    for table in area.select('table'):
        rows=[]
        for tr in table.select('tr'):
            cells=['<'+n.name+'>'+html.escape(n.get_text(' ',strip=True))+'</'+n.name+'>' for n in tr.find_all(['th','td'],recursive=False)]
            if cells:rows.append('<tr>'+''.join(cells)+'</tr>')
        if rows:parts.append('<table border="1">'+''.join(rows)+'</table>')
    if not parts:ctx.log('상품 상세 본문 없음/미로딩: 상품 정보와 고시는 보존하고 본문 이미지는 공백으로 수집합니다.','WARNING')
    parts.append(notice_table(ctx,product))
    return '<div>'+''.join(parts)+'</div>'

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
def naver_browser_session(ctx):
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
        ctx.log('기존 Chrome 로그인 세션에 연결했습니다. 새 브라우저/프로필을 만들지 않습니다.','SUCCESS')
        try:yield browser.contexts[0]
        finally:ctx.log('수집 연결만 해제했습니다. 기존 Chrome과 로그인 세션은 유지합니다.','INFO')


def wait_access(ctx,page,number,status,captured,timeout=180,listing=None):
    expected=product_url(number)
    host=urlsplit(expected).hostname
    if status in (404,410):raise ValueError('[상품 페이지 없음] HTTP '+str(status)+' / '+number)
    if status==429:raise ValueError('[상품 상세 접근 제한] 네이버 HTTP 429 / '+number+' / 잠시 후 다시 실행해주세요.')
    if status is not None and status>=400 and status not in (401,403,429):raise ValueError('네이버 페이지 응답 오류: '+str(status))
    deadline=time.monotonic()+timeout;announced=False;login_seen=False;login_announced=False;resumed=False
    last_issue='상품 데이터 미수신';listing_checked=False;normal_since=None
    while time.monotonic()<deadline:
        ctx.checkpoint()
        if page.is_closed():raise ValueError('[수집창 닫힘] 로그인 중에는 수집용 크롬 창을 유지해주세요. 다시 실행하면 같은 프로필을 사용합니다.')
        try:
            parsed=urlsplit(page.url)
            if parsed.hostname in ('nid.naver.com','nid.naver.net'):
                last_issue='네이버 로그인 미완료'
                login_seen=True
                if not login_announced:
                    ctx.stage('네이버 로그인 대기 · 수집용 크롬에서 직접 로그인하세요 (최대 3분)')
                    ctx.log('네이버가 로그인을 요구했습니다. 직접 로그인한 뒤 같은 창을 유지하면 원래 상품으로 복귀합니다.','WARNING');login_announced=True;announced=True
            elif login_seen and not resumed and (parsed.hostname in ('naver.com','www.naver.com') or page.url.split('?')[0].rstrip('/')==store_home()):
                ctx.stage('로그인 후 원래 상품으로 복귀: '+number)
                captured.clear();response=page.goto(expected,wait_until='domcontentloaded',timeout=30000)
                status=response.status if response else 200
                if status>=400:raise ValueError('[로그인 후 상품 응답 실패] HTTP '+str(status)+' / '+number)
                resumed=True;continue
            if parsed.scheme=='https' and parsed.netloc==host and parsed.path.rstrip('/')==urlsplit(expected).path:
                if captured.get('error'):raise ValueError(captured['error'])
                source=page.content();state=state_from(source)
                if matching_product(state,number,captured):return state
                if status==200 and '<title' in source and (window_store() or (state.get('channel') or {}).get('url') in (None,STORE)):
                    if normal_since is None:normal_since=time.monotonic()
                    if not listing_checked and time.monotonic()-normal_since>=2:
                        listing_checked=True
                        row=listing_for_page(ctx,number,source,state,listing)
                        if row:
                            captured['verified_listing']=row
                            return state
                last_issue='상세 화면에 상품번호와 상품명이 일치하는 데이터가 없습니다.' if state else '상세 화면의 상품 데이터가 로드되지 않았습니다.'
                if not announced and (normal_since is None or time.monotonic()-normal_since>=6):
                    ids=[str(v.get('id') or '-') for v in (state.get('product'),state.get('simpleProductForDetailPage')) if isinstance(v,dict)]
                    ctx.log('상품 확인 대기: '+parsed.path+' / '+last_issue+' / 응답 번호 '+','.join(ids),'WARNING')
            elif parsed.hostname==host:
                last_issue='요청 상품과 다른 페이지로 이동했습니다.'
                if not announced:ctx.log('상품 이동 경로 확인 필요: '+parsed.path,'WARNING')
        except (ValueError,json.JSONDecodeError):
            raise
        except Exception as exc:
            # Page may be navigating while the user completes verification.
            last_issue='화면 전환 중 '+type(exc).__name__
        if not announced and (normal_since is None or time.monotonic()-normal_since>=6):
            ctx.stage('수집용 크롬에서 접속 확인 대기 · 로그인/인증 또는 상품 새로고침 후 자동 계속 (최대 3분)')
            ctx.log('열린 수집용 크롬에서 상품을 정상으로 열어주세요. 접속 제한을 상품 없음으로 처리하지 않습니다. 같은 창은 다음 상품에도 유지됩니다.','WARNING');announced=True
        page.wait_for_timeout(250)
    raise ValueError('[접속 확인 시간 초과] '+number+' / '+last_issue)


def parse_notice_markup(markup):
    doc=BeautifulSoup(markup,'html.parser');rows=[]
    for tr in doc.select('tr'):
        cells=tr.find_all(['th','td'],recursive=False)
        if len(cells)>=2:rows.append((cells[0].get_text(' ',strip=True),cells[1].get_text(' ',strip=True)))
    for li in doc.select('li'):
        children=li.find_all(recursive=False)
        if len(children)>=2:rows.append((children[0].get_text(' ',strip=True),children[1].get_text(' ',strip=True)))
    for dt in doc.select('dt'):
        dd=dt.find_next_sibling('dd')
        if dd:rows.append((dt.get_text(' ',strip=True),dd.get_text(' ',strip=True)))
    result={}
    for key,value in rows:
        if key=='재화등의 배송방법에 관한 정보':continue
        if key and value and len(key)<80 and key not in result:result[key]=value
    return result


def enrich_notice(ctx,page,product):
    if notice_value(product,'색상') and not ctx.enabled('detail_page'):return
    has_color=any(option_kind(o.get('optionGroupName'))=='color' and str(o.get('optionName') or '').strip() for o in product.get('optionStandards') or [])
    if not ctx.enabled('detail_page') and has_color:return
    ctx.checkpoint()
    product['productBasicInfo']=read_basic_information(page,product,ctx)
    button=page.get_by_role('button',name='상품정보제공고시 보기',exact=True)
    if not button.count():return
    dialog=None
    try:
        button.click(timeout=7000)
        dialog=page.locator('[role="dialog"]').filter(has_text=re.compile(r'상품정보\s*제공고시')).last
        dialog.wait_for(state='visible',timeout=7000)
        basic=parse_notice_markup(dialog.evaluate('(el)=>el.outerHTML'))
        if basic:product['productInfoProvidedNoticeView']={'basic':basic}
    except Exception as exc:
        ctx.log('상품고시 추가 로딩 미완료: '+str(exc).splitlines()[0],'WARNING')
    finally:
        if dialog is not None:
            try:
                close=dialog.get_by_role('button',name='닫기',exact=True)
                if close.count():close.click(timeout=3000)
            except Exception:pass
        ctx.checkpoint()


def existing_product_tab(browser):
    window=window_store()
    home=urlsplit(store_home())
    for page in browser.pages:
        parsed=urlsplit(page.url)
        if parsed.scheme!='https' or parsed.netloc!=home.netloc:continue
        if parsed.path.rstrip('/')==home.path or parsed.path.startswith(home.path+'/'):return page
    if window:
        # A Window product URL does not contain the store number. Leave tabs
        # belonging to other sellers alone, including those on the same host.
        for page in browser.pages:
            parsed=urlsplit(page.url)
            if parsed.scheme!='https' or parsed.netloc!='shopping.naver.com':continue
            if not re.fullmatch('/window-products/'+re.escape(window[1])+r'/[0-9]+/?',parsed.path):continue
            try:
                state=state_from(page.content())
                verify_channel((state.get('product') or {}).get('channel') or {},required=True)
            except (ValueError,AttributeError):continue
            return page
    for page in browser.pages:
        if page.url in ('about:blank','chrome://newtab/','chrome://newtab','chrome://new-tab-page/') or page.url.startswith('chrome://inspect/#remote-debugging'):return page
    if window:raise ValueError('[매장 탭 필요] 로그인한 Chrome에서 쇼핑윈도 매장 또는 빈 탭을 열어두세요. '+store_home())
    raise ValueError('[상품 탭 필요] 기존 Chrome의 현재 탭에서 지정 스토어 상품 페이지를 열어두세요. 다른 사이트의 탭은 바꾸거나 새 창/탭을 만들지 않습니다.')


@contextmanager
def background_store_tab(ctx,browser):
    page=existing_product_tab(browser)
    session=None
    try:
        try:
            # no_defaults leaves Chrome's tab throttling enabled. Keep only the
            # collection tab active for lazy rendering without selecting it.
            session=browser.new_cdp_session(page)
            session.send('Emulation.setFocusEmulationEnabled',{'enabled':True})
            session.send('Page.setWebLifecycleState',{'state':'active'})
        except Exception as exc:
            ctx.log('백그라운드 설정 미지원 · 기존 방식으로 계속합니다. 스토어 탭을 열어 두세요. / '+str(exc)[:120],'WARNING')
        yield page
    finally:
        if session is not None:
            try:session.send('Emulation.setFocusEmulationEnabled',{'enabled':False})
            except Exception:pass
            try:session.detach()
            except Exception:pass


def content_html(value):
    if isinstance(value,str):return value if re.search(r'<(?:div|p|img|table|section|html)\b',value,re.I) else ''
    if not isinstance(value,dict):return ''
    for key in ('renderContent','detailContent','productDetailContent','content'):
        result=content_html(value.get(key))
        if result:return result
    return ''


def read_product_page(ctx,browser,number,listing=None,page=None):
    url=product_url(number)
    window=window_store()
    host=urlsplit(url).hostname
    needs_body=any(ctx.enabled(k) for k in ('detail_page','main_image','additional_images'))
    captured={}
    if page is None:page=existing_product_tab(browser)
    def receive(request):
        parsed=urlsplit(request.url)
        if parsed.scheme!='https' or parsed.netloc!=host:return
        prefix='/product-detail' if window else '/[a-z]+'
        match=re.fullmatch(prefix+r'/v[0-9]+/(?:channels/([^/]+)/)?products/([0-9]+)(/contents(?:/.*)?)?',parsed.path)
        if not match or match[2]!=number:return
        key='contents' if match[3] else 'product'
        if key=='contents' and not needs_body:return
        try:
            response=request.response()
            if response is None:return
            if response.status!=200:
                label='상세 본문' if key=='contents' else '상품 정보'
                captured['error']='[네이버 '+label+' 응답 실패] HTTP '+str(response.status)+' / '+number
                return
            raw=response.body()
            if len(raw)>8000000:raise ValueError('네이버 응답 크기 초과')
            data=json.loads(raw)
            if key=='product':
                data=product_record(data,number)
                if not data:return
                channel=data.get('channel') or {}
                if match[1] and channel.get('channelUid')!=match[1]:raise ValueError('상품 응답 채널 불일치')
                if not match[1] and not window and channel.get('url')!=STORE:return
            elif window:
                captured['content_channel']=match[1]
            captured[key]=data
        except Exception as exc:captured['error']=str(exc)
    page.on('requestfinished',receive)
    try:
        ctx.stage('네이버 스토어 상품번호 직접 조회: '+number)
        ctx.checkpoint();response=None
        if page.url.split('?')[0].rstrip('/')!=url:response=page.goto(url,wait_until='domcontentloaded',timeout=30000)
        ctx.checkpoint();status=response.status if response else 200
        current_source=page.content()
        if status==200 and page.url.split('?')[0].rstrip('/')==url and '현재 판매중지된 상품' in BeautifulSoup(current_source,'html.parser').get_text(' ',strip=True):
            initial=state_from(current_source)
            stopped=matching_product(initial,number,captured)
            verify_product(stopped,number)
            stopped['_sourceUnavailable']='판매중지: 공홈에서 상세 본문 미제공'
            stopped['productBasicInfo']=read_basic_information(page,stopped,ctx)
            ctx.log('판매중지 상품: 공개된 기본 정보만 수집하며 상세 미제공을 표시합니다.','WARNING')
            return stopped,'',url
        if response is None and page.url.split('?')[0].rstrip('/')==url:
            # A tab opened before attaching the listener may already have finished its requests.
            initial=matching_product(state_from(current_source),number,captured)
            if not initial or (initial.get('optionUsable') and not (initial.get('optionCombinations') or initial.get('optionStandards'))):
                response=page.reload(wait_until='domcontentloaded',timeout=30000)
                status=response.status if response else 200
        state=wait_access(ctx,page,number,status,captured,listing=listing)
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            ctx.checkpoint()
            if captured.get('error'):raise ValueError(captured['error'])
            candidate=matching_product(state,number,captured)
            if candidate and (captured.get('product') or candidate.get('optionCombinations') or candidate.get('optionStandards')):break
            page.wait_for_timeout(100)
            state=state_from(page.content())
        product=matching_product(state,number,captured)
        verify_product(product,number)
        source=''
        if needs_body:
            next_expand=0
            for _ in range(25):
                ctx.checkpoint()
                if captured.get('error'):raise ValueError(captured['error'])
                source=content_html(captured.get('contents')) or content_html(product)
                if source:break
                area=page.locator('.se-main-container').first
                if area.count():source=area.evaluate('(el)=>el.outerHTML');break
                expand=page.get_by_role('button',name=re.compile(r'^상세(?:정보|설명).*펼쳐보기$'))
                if time.monotonic()>=next_expand and expand.count():
                    try:
                        if expand.first.is_visible():expand.first.click(timeout=1500)
                    except Exception:pass
                    # Keep looking for content while the previous expand takes effect.
                    next_expand=time.monotonic()+2
                if window:page.evaluate('window.scrollBy(0,800)')
                else:page.mouse.wheel(0,800)
                page.wait_for_timeout(250)
            if not source:ctx.log('상세 본문 로딩 미완료: 상품 정보·사진·고시는 계속 수집합니다.','WARNING')
        if captured.get('error'):raise ValueError(captured['error'])
        if page.url.split('?')[0].rstrip('/')!=url:raise ValueError('상품 확인 중 페이지가 변경되었습니다. / '+number)
        product=matching_product(state,number,captured)
        verify_product(product,number)
        if window and captured.get('content_channel') and captured['content_channel']!=product['channel'].get('channelUid'):
            raise ValueError('쇼핑윈도 본문 응답 채널 불일치 · '+number)
        enrich_notice(ctx,page,product)
        return product,source,url
    finally:page.remove_listener('requestfinished',receive)

def broker_folder():
    home=Path(os.environ.get('CRAWLER_HUB_HOME') or (Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'CrawlerHub'))
    return home/'browser-profiles/naver_smartstore_integrated/existing-connection'


def broker_version():return 'smartstore-integrated-v10'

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
                process=ctypes.c_void_p(handle)
                code=ctypes.c_ulong()
                if not kernel.GetExitCodeProcess(process,ctypes.byref(code)) or code.value!=259:return False
                # Windows can reuse a broker PID for a completely different program.
                times=[ctypes.c_ulonglong() for _ in range(4)]
                if kernel.GetProcessTimes(process,*(ctypes.byref(t) for t in times)):
                    created=times[0].value/10_000_000-11644473600
                    if created>float(info.get('started') or 0)+1:return False
                return True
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
        except Exception as exc:
            # A busy broker still listens. A refused socket has no listener.
            refused=isinstance(getattr(exc,'reason',exc),ConnectionRefusedError)
            if not refused and broker_alive(info):
                raise ValueError('기존 Chrome 수집 연결이 응답 대기 중입니다. 잠시 후 재시도하세요. 중복 연결은 만들지 않습니다.')
            ctx.log('이전 수집 연결이 종료되어 기존 Chrome에 다시 연결합니다.','INFO')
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


def broker_collect(ctx,number):
    from concurrent.futures import ThreadPoolExecutor
    info=ensure_broker(ctx);ctx.stage('연결된 기존 Chrome에서 상품 수집: '+number)
    payload={'store':STORE,'number':number,'fields':[k for k in ('detail_page','main_image','additional_images','size','price') if ctx.enabled(k)]}
    pool=ThreadPoolExecutor(max_workers=1);future=pool.submit(broker_request,info,'/collect',payload,240)
    try:
        last=info.get('stage');next_check=time.monotonic()
        while not future.done():
            ctx.checkpoint()
            if time.monotonic()>=next_check:
                latest=broker_info() or {}
                if latest.get('pid')==info.get('pid') and latest.get('stage') and latest['stage']!=last:
                    last=latest['stage'];ctx.stage(last)
                next_check=time.monotonic()+1
            time.sleep(.15)
        result=future.result()
    finally:pool.shutdown(wait=False,cancel_futures=True)
    for event in result.get('logs',[]):ctx.log(event['message'],event.get('level','INFO'))
    if not result.get('ok'):raise ValueError(result.get('error') or '기존 Chrome 상품 수집 실패')
    return result['items']


def prefetch_images(ctx,product,source,cache):
    from concurrent.futures import ThreadPoolExecutor
    urls=[]
    if any(ctx.enabled(k) for k in ('detail_page','main_image','additional_images')):urls.extend(body_image_urls(source))
    if ctx.enabled('main_image') or ctx.enabled('additional_images'):
        urls.extend(str(row.get('url') or '') for row in product.get('productImages') or [])
        urls.extend([product.get('representativeImageUrl')]+list(product.get('optionalImageUrls') or []))
    urls=list(dict.fromkeys(u for u in urls if u))
    if not urls:return
    ctx.stage('상품 이미지 병렬 확인: '+str(len(urls))+'장 / 최대 4개 동시 요청')
    with ThreadPoolExecutor(max_workers=4) as pool:
        # Exceptions are handled again at their normal gallery/detail call site.
        futures=[pool.submit(public_image,ctx,url,cache,True) for url in urls]
        for future in futures:
            ctx.checkpoint()
            try:future.result()
            except (ValueError,OSError):pass


def collect_one(ctx,number,loaded):
    ctx.allow_automatic_results=True
    try:
        product,source,url=loaded;verify_product(product,number)
        name=str(product['name']).strip()
        # This is an option fallback, not a mandatory studio-photo check.
        wants_media=any(ctx.enabled(k) for k in ('main_image','additional_images','detail_page'))
        option_issue=None
        try:
            palette,deltas=option_palette(product,source)
        except ValueError as exc:
            if not wants_media:raise
            # An unknown option must not assign a color, size or surcharge to the whole gallery.
            option_issue=str(exc)
            palette,deltas=[dict(color_name='',color_code='',size='',size_scope='옵션 해석 불가로 색상·사이즈 미수집')],[]
        blank_options=all(not color['color_name'] and not color['color_code'] for color in palette)
        ctx.allow_empty_color=blank_options
        size_scope=next((c.get('size_scope') for c in palette if c.get('size_scope') and c['size_scope']!='색상별 옵션'),'')
        if option_issue is not None:
            ctx.log(f'{number} / {size_scope} · 사진과 상세페이지는 선택한 항목대로 계속 수집합니다. / {option_issue}','WARNING')
        elif size_scope:ctx.log(size_scope+' / 실제 상품 옵션·고시 원문을 보존합니다.','WARNING')
        original=str((product.get('naverShoppingSearchInfo') or {}).get('modelName') or '')
        model=window_model(product,ctx.product_code,original.strip()) if window_store() else original.strip()
        record=dict(product_code=model or number,product_name=name,product_url=url,
                    **{'입력값':ctx.product_code,'상품번호':number,'스토어 주소':store_home(),'원본 품번':original})
        if product.get('_sourceUnavailable'):record['공식 페이지 상태']=product['_sourceUnavailable']
        if getattr(ctx,'snapshot_collected_at',None):record['원문 수집시각']=ctx.snapshot_collected_at
        if ctx.enabled('size') and size_scope:record['사이즈 확인 범위']=size_scope
        if ctx.enabled('size'):record['size']=','.join(dict.fromkeys(s for c in palette for s in c['size'].split(',') if s))
        if ctx.enabled('price'):record['price']=selected_price(ctx,product,deltas)
        if ctx.enabled('regular_price'):record['regular_price']=selected_regular_price(product)
        if ctx.enabled('category'):record['category']=str((product.get('category') or {}).get('wholeCategoryName') or '')
        cache={};photos=[];body=''
        start=time.perf_counter()
        prefetch_images(ctx,product,source,cache)
        downloaded=time.perf_counter()
        if ctx.enabled('detail_page'):body=detail_markup(ctx,source,product,cache);record['detail_page']=body
        if ctx.enabled('main_image') or ctx.enabled('additional_images'):
            gallery_product=dict(product)
            if not gallery_product.get('productImages'):
                gallery_product['productImages']=[dict(url=u,imageType='REPRESENTATIVE' if i==0 else 'OPTIONAL') for i,u in enumerate([product.get('representativeImageUrl')]+list(product.get('optionalImageUrls') or [])) if u]
            if product.get('_sourceUnavailable'):
                photos=gallery(ctx,gallery_product,cache,require=False)
            else:photos=photo_candidates(ctx,gallery_product,source,cache)
        if cache:
            ctx.log(f'이미지 다운로드 {downloaded-start:.1f}초 · 본문 및 사진 검사 {time.perf_counter()-downloaded:.1f}초','INFO')
        if not photos or blank_options:
            for color in palette:
                row=dict(record,color=color['color_name'],color_name=color['color_name'],color_code=color['color_code'])
                if ctx.enabled('size'):row['size']=color['size']
                if photos:
                    main,extras,_=gallery_slots([dict(url=u,validation=dict(passed=True)) for u in photos])
                    if ctx.enabled('main_image'):row['main_image']=main
                    if ctx.enabled('additional_images'):row['additional_images']=','.join(extras)
                ctx.emit_result(row)
        else:
            choices=palette if ctx.enabled('size') else [{k:v for k,v in c.items() if k!='size'} for c in palette]
            for url in photos:ctx.emit_unmapped(dict(record),choices,url,shared_detail_html=body)
    except Exception:
        raise


def crawl(ctx):
    global STORE
    try:
        STORE=store_slug(ctx.item.get('스토어 주소') or '')
        identifier=input_identifier(ctx.product_code)
        start=time.perf_counter()
        items=broker_collect(ctx,identifier)
        ctx.log(f'네이버 스토어 조회 및 상세 로딩 {time.perf_counter()-start:.1f}초','INFO')
        if not items:raise ValueError('요청 품번과 일치하는 스토어 상품 미확인: '+identifier)
        for item in items:
            product=item['product'];number=product_number(product.get('id') or '')
            if identifier.isdigit() and number!=identifier:raise ValueError('요청한 상품번호와 상세 응답 불일치')
            verify_channel(product.get('channel') or {},required=True)
            if not identifier.isdigit() and not exact_model(product,identifier):raise ValueError('요청 품번과 상품 응답 불일치')
            collect_one(ctx,number,(product,item.get('source',''),product_url(number)))
    except Exception as exc:
        ctx.fail_item(str(exc));raise


def collect_browser_items(ctx,browser,identifier):
    with background_store_tab(ctx,browser) as page:
        catalog={};numbers=resolve_numbers(ctx,browser,identifier,catalog,page=page);items=[]
        for number in numbers:
            product,source,url=read_product_page(ctx,browser,number,catalog.get(number),page=page)
            if not identifier.isdigit() and not exact_model(product,identifier):continue
            keys=('id','name','channel','category','naverShoppingSearchInfo','optionStandards','options','optionCombinations','productImages','representativeImageUrl','optionalImageUrls','salePrice','discountedSalePrice','benefitsView','productInfoProvidedNoticeView','productBasicInfo','optionUsable','_sourceUnavailable')
            product={k:product[k] for k in keys if k in product}
            items.append({'product':product,'source':source})
        if not items:raise ValueError('스토어 검색 결과에서 정확한 품번 미확인: '+identifier)
        return items


def run_existing_chrome_broker():
    global STORE
    import secrets
    from http.server import BaseHTTPRequestHandler,HTTPServer
    folder=broker_folder();folder.mkdir(parents=True,exist_ok=True)
    token=secrets.token_urlsafe(32);version=broker_version();started=time.time()
    class Control:
        fields=set();logs=[];connection_timeout=300000
        def checkpoint(self):pass
        def enabled(self,key):return key in self.fields
        def stage(self,message):
            if not info.get('ready'):return
            info['stage']=message
            try:save()
            except OSError:pass
        def log(self,message,level='INFO'):
            self.logs.append({'message':str(message),'level':level})
            if level=='WARNING':self.stage(message)
    control=Control()
    class Handler(BaseHTTPRequestHandler):
        browser=None;stop=False
        def log_message(self,*args):pass
        def send_json(self,value,status=200):
            data=json.dumps(value,ensure_ascii=False).encode('utf-8');self.send_response(status);self.send_header('Content-Type','application/json;charset=utf-8');self.send_header('Content-Length',str(len(data)));self.end_headers()
            try:self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError):pass
        def authorized(self):return self.headers.get('X-Crawler-Connection')==token and self.headers.get('Host')=='127.0.0.1:'+str(self.server.server_port)
        def do_GET(self):
            if not self.authorized():return self.send_json({'error':'접근 불가'},403)
            if self.path=='/health':return self.send_json({'ok':bool(Handler.browser and Handler.browser.browser and Handler.browser.browser.is_connected()),'version':version})
            self.send_json({'error':'잘못된 요청'},404)
        def do_POST(self):
            global STORE
            if not self.authorized():return self.send_json({'error':'접근 불가'},403)
            if self.path=='/stop':
                length=int(self.headers.get('Content-Length','0'))
                if not 0<=length<10000:return self.send_json({'error':'잘못된 요청 크기'},400)
                self.rfile.read(length);Handler.stop=True;return self.send_json({'ok':True})
            if self.path!='/collect':return self.send_json({'error':'잘못된 요청'},404)
            control.logs=[]
            info.pop('stage',None)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<10000:raise ValueError('잘못된 요청 크기')
                data=json.loads(self.rfile.read(length));STORE=store_slug(data.get('store'));identifier=input_identifier(data.get('number',''));control.fields=set(data.get('fields') or [])
                items=collect_browser_items(control,Handler.browser,identifier)
                return self.send_json({'ok':True,'items':items,'logs':control.logs})
            except Exception as exc:return self.send_json({'ok':False,'error':str(exc),'logs':control.logs})
    server=HTTPServer(('127.0.0.1',0),Handler);server.timeout=30
    info={'port':server.server_port,'token':token,'version':version,'started':started,'pid':os.getpid(),'ready':False}
    def save():
        path=folder/'connection.json';temp=path.with_suffix('.tmp');temp.write_text(json.dumps(info),encoding='utf-8');temp.replace(path)
    save()
    try:
        with naver_browser_session(control) as browser:
            Handler.browser=browser;info['ready']=True;save()
            while not Handler.stop:server.handle_request()
    except Exception as exc:info.update(ready=False,error=str(exc));save()
    finally:server.server_close()


if __name__=='__main__' and sys.argv[1:]==['--existing-chrome-broker']:
    run_existing_chrome_broker()
