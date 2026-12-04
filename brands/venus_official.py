PORTAL_API_VERSION = 1
"""비너스 공홈: 공개 SSR 상품 데이터와 색상 미연결 공식 갤러리 수동 매핑."""
REVISION = '2026-12-04-venus-official-1'
import hashlib
import html
import io
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit, parse_qsl, unquote
from urllib.request import Request, build_opener
from bs4 import BeautifulSoup
from PIL import Image
from crawler_rules import check_public_image, clean_product_name
from detail_store import excel_detail
from regular_price import amount

SITE = 'https://www.venus-eshop.co.kr'
CDN = 'https://sfccprd.venus-eshop.co.kr'
HOSTS = {'www.venus-eshop.co.kr', 'venus-eshop.co.kr'}
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36'
POLICY = dict(checked_on='2026-12-04', min_side=500, max_bytes=10000000, max_aspect=1.8,
              source='https://marketplace.coupang.com/mba/listing',
              note='WING 웹/엑셀 프로젝트 사전 검사. 비율 1.8은 자체 보수적 기준. 정지 JPEG/PNG/WebP 허용.')
# Official 902.js SizeGuide mapping, observed 2026-12-04; never infer from SKU letters.
SIZE_GUIDES = {'BR': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/01_브라_BR%2CGB%2CSG.jpg', 'GB': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/01_브라_BR%2CGB%2CSG.jpg', 'SG': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/01_브라_BR%2CGB%2CSG.jpg', 'PT': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/02_팬티_PT%2CHN.jpg', 'HN': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/02_팬티_PT%2CHN.jpg', 'GR': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/03_거들_GR.jpg', 'BT': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/04_올인원_BT.jpg', 'MV': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/05_남성런닝_MV.jpg', 'MP': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/06_드로즈%2C트렁크_MP%2CMT.jpg', 'MT': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/06_드로즈%2C트렁크_MP%2CMT.jpg', 'FS': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/07_풀슬립_FS%2CDW%2CHS.jpg', 'DW': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/07_풀슬립_FS%2CDW%2CHS.jpg', 'HS': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/07_풀슬립_FS%2CDW%2CHS.jpg', 'GN': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/08_가운_GN%2CRB.jpg', 'RB': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/08_가운_GN%2CRB.jpg', 'LG': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/09_란쥬_LG%2CMS.jpg', 'MS': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/09_란쥬_LG%2CMS.jpg', 'LL': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/10_레깅스_LL.jpg', 'PA': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/11_이지웨어%2C파자마_PA%2CEP%2CEV.jpg', 'EP': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/11_이지웨어%2C파자마_PA%2CEP%2CEV.jpg', 'EV': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/11_이지웨어%2C파자마_PA%2CEP%2CEV.jpg', 'BO': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/13_일반바지_BO.jpg', 'JC': '/on/demandware.static/-/Sites-Main-Library/default/SizeGuide/14_브라팬티세트_JC_팬티.jpg'}

class CrawlError(Exception):
    """현재 품번의 수집 실패."""

def input_code(raw):
    match = re.fullmatch(r'([A-Z][A-Z0-9]{3,19})(?:[_-]([A-Z0-9]{1,8}))?', str(raw).strip().upper())
    if not match:
        raise CrawlError('비너스 품번 형식 오류: VBR1823 또는 VBR1823_GY')
    return match[1], match[2] or ''

def load_page(ctx, code):
    url = SITE + '/product/' + quote(code, safe='')
    last = ''
    for attempt in range(2):
        ctx.checkpoint()
        try:
            with build_opener().open(Request(url, headers={'User-Agent': UA, 'Accept-Language': 'ko-KR'}), timeout=20) as response:
                if urlsplit(response.geturl()).hostname not in HOSTS:
                    raise CrawlError('공식 사이트 밖으로 이동했습니다.')
                raw = response.read(2000001)
                if len(raw)>2000000:
                    raise CrawlError('공식 상품 HTML 최대 용량 초과')
                return raw.decode('utf-8-sig')
        except HTTPError as exc:
            status=exc.code;exc.close()
            if status in (404,410):raise CrawlError('공식 품번 조회 결과 없음: '+code) from exc
            if status in (401,403,429):raise CrawlError('공식 사이트 접근 제한: HTTP '+str(status)) from exc
            last='HTTP '+str(status)
        except (URLError,TimeoutError,OSError) as exc:
            last=type(exc).__name__+': '+str(exc)
        ctx.checkpoint()
    raise CrawlError('공식 상품 조회 실패: '+last)

def parse_product(source, code):
    doc=BeautifulSoup(source,'html.parser')
    for script in doc.select('script'):
        text=script.string or script.get_text()
        if '__PRELOADED_STATE__' not in text:continue
        try:
            state=json.loads(text)
            queries=state['__PRELOADED_STATE__']['__reactQuery']['queries']
        except (ValueError,KeyError,TypeError):continue
        for query in queries:
            data=query.get('state',{}).get('data')
            if not isinstance(data,dict) or data.get('id')!=code or not data.get('name'):continue
            if data.get('master',{}).get('masterId')!=code or not data.get('type',{}).get('master'):
                continue
            return data,doc
    raise CrawlError('정확히 일치하는 공식 품번 데이터 없음: '+code+' (품절이 아니라 조회·식별 실패)')

def variants_for(product, color):
    return [v for v in product.get('variants',[]) if v.get('variationValues',{}).get('color')==color]

def size_label(variant):
    values=variant.get('variationValues',{})
    size=str(values.get('size') or '').strip();cup=str(values.get('cup_size') or '').strip()
    return size+cup if size else cup

def sizes_for(product, code):
    # Only actual combinations, including out-of-stock variants. No Cartesian product.
    return sorted({size_label(v) for v in variants_for(product,code) if size_label(v)},key=lambda s:[int(t) if t.isdigit() else t for t in re.split(r'(\d+)',s)])

def palette_for(product, requested='', include_size=False):
    attr=next((a for a in product.get('variationAttributes',[]) if a.get('id')=='color'),{})
    colors=[]
    for value in attr.get('values',[]):
        code=str(value.get('value') or '').strip();name=str(value.get('name') or code).strip()
        if not code or (requested and code.upper()!=requested):continue
        color=dict(color_name=name,color_code=code)
        if include_size:color['size']=','.join(sizes_for(product,code))
        colors.append(color)
    if not colors:
        raise CrawlError('공식 색상코드 없음: '+requested if requested else '공식 색상 옵션 없음')
    return colors

def common_price(ctx, product, colors, field):
    entries=[v for c in colors for v in variants_for(product,c['color_code'])]
    values=[]
    for entry in entries:
        if field=='regular_price':
            raw=next((p.get('price') for p in entry.get('tieredPrices',[]) if p.get('pricebook')=='List Price Book' and p.get('quantity')==1),None)
        else:raw=entry.get('price')
        values.append(amount(raw))
    known=set(values)
    if values and None not in known and len(known)==1:return values[0]
    title='정상가' if field=='regular_price' else '판매가'
    ctx.log(title+'가 컵·사이즈별로 다르거나 독립 공식 값이 없어 공통 가격은 빈칸입니다.','WARNING')
    return None

def image_url(raw):
    if not isinstance(raw,str):return ''
    url=raw.strip();parts=urlsplit(url)
    if parts.scheme!='https' or parts.hostname!='sfccprd.venus-eshop.co.kr' or parts.username or parts.password:return ''
    if not parts.path.startswith(('/on/demandware.static/','/dw/image/v2/')):return ''
    return quote(url,safe=':/?&=%+,;@!$()*~-_')

def image_groups(product, kind):
    return [im for group in product.get('imageGroups',[]) if group.get('viewType')==kind for im in group.get('images',[])]

def gallery_urls(product):
    result=[]
    for image in image_groups(product,'large'):
        # Same official source image, resized by the site's own SFCC image service.
        # Never turn static links into invented CDN paths, crop or upscale locally.
        base=image_url(image.get('disBaseLink'))
        if base and urlsplit(base).path.startswith('/dw/image/v2/'):
            p=urlsplit(base);query=[(k,v) for k,v in parse_qsl(p.query) if k not in ('sw','sh','q')]
            url=urlunsplit((p.scheme,p.netloc,p.path,urlencode(query+[('sw','1200'),('q','90')]),''))
        else:url=image_url(image.get('link'))
        if url and url not in result:result.append(url)
    return result

def native_size(ctx, raw):
    """Read only the declared original's header, so CDN resizing cannot upscale it."""
    url=image_url(raw)
    if not url:raise CrawlError('공식 원본 이미지 주소 없음')
    ctx.checkpoint()
    try:
        with build_opener().open(Request(url,headers={'User-Agent':UA,'Range':'bytes=0-131071'}),timeout=15) as response:
            if urlsplit(response.geturl()).hostname!='sfccprd.venus-eshop.co.kr':
                raise CrawlError('공식 이미지 출처 밖으로 이동')
            header=response.read(131072)
        with Image.open(io.BytesIO(header)) as im:return im.size
    except (HTTPError,URLError,OSError,ValueError) as exc:
        raise CrawlError('공식 원본 이미지 크기 확인 실패: '+url) from exc

def pixels(im):
    flat = getattr(im, 'get_flattened_data', None)
    return list(flat() if flat else im.getdata())


def content_signal(im):
    """규칙 기반 보조 검사(완벽한 의미 인식 아님): 글자 위주 라벨/고시, 전폭 흰 구분선 콜라주."""
    im = im.convert('RGB')
    im.thumbnail((480, 480))
    w, h = im.size
    dark = {i for i, rgb in enumerate(pixels(im)) if max(rgb) < 170}
    total_dark = len(dark)
    small_count = small_area = 0
    while dark:
        stack, area = [dark.pop()], 0
        x0 = y0 = 10 ** 9
        x1 = y1 = -1
        while stack:
            i = stack.pop()
            x, y = i % w, i // w
            area += 1
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                j = ny * w + nx
                if 0 <= nx < w and 0 <= ny < h and j in dark:
                    dark.remove(j)
                    stack.append(j)
        if 2 <= area <= 120 and x1 - x0 < 32 and y1 - y0 < 20:
            small_count += 1
            small_area += area
    if small_count >= 150 and 0 < total_dark < w * h * .16 and small_area > total_dark * .35:
        return '작은 글자 성분이 지배적인 라벨/고시/측정 안내 의심'
    gray = im.convert('L')
    gray.thumbnail((120, 120))
    for g in (gray, gray.transpose(Image.Transpose.ROTATE_90)):
        a, b = g.size
        values = pixels(g)
        for y in range(b // 3, b * 2 // 3):
            if sum(v >= 252 for v in values[y * a:(y + 1) * a]) < a * .99:
                continue
            upper, lower = values[max(0, y - b // 4) * a:y * a], values[(y + 1) * a:min(b, y + b // 4) * a]
            if upper and lower and sum(v < 220 for v in upper) / len(upper) > .18 and sum(v < 220 for v in lower) / len(lower) > .18:
                return '전폭 흰 구분선 양쪽에 독립 사진 영역: 콜라주 의심'
    return ''




def gallery_candidates(ctx,product):
    kept=[];seen=set()
    originals={image_url(im.get('disBaseLink')):image_url(im.get('link')) for im in image_groups(product,'large')}
    for url in gallery_urls(product):
        ctx.checkpoint()
        parts=urlsplit(url)
        if parts.path.startswith('/dw/image/v2/'):
            original=originals.get(urlunsplit((parts.scheme,parts.netloc,parts.path,'','')))
            try:w,h=native_size(ctx,original)
            except CrawlError as exc:
                ctx.log(str(exc),'WARNING');continue
            if min(w,h)<POLICY['min_side']:
                ctx.log('사진 후보 제외: 공식 원본이 500px 미만 / '+str(original),'WARNING');continue
            if w<1200:
                params=dict(parse_qsl(parts.query));params['sw']=str(w)
                url=urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(params),''))
        check=check_public_image(url,timeout=15,max_bytes=POLICY['max_bytes'],retries=1,checkpoint=ctx.checkpoint)
        if check['status']!='accessible':
            ctx.log('사진 후보 제외('+check['status']+'): '+url+' / '+', '.join(check['reasons']),'WARNING');continue
        data=check['data'];problem=''
        try:
            with Image.open(io.BytesIO(data)) as im:
                w,h=im.size
                if im.format not in ('JPEG','PNG','WEBP'):problem='정지 JPEG/PNG/WebP 형식 아님'
                elif getattr(im,'is_animated',False):problem='애니메이션'
                elif min(w,h)<POLICY['min_side']:problem='500px 미만'
                elif max(w,h)/min(w,h)>POLICY['max_aspect']:problem='통짜·배너 의심 비율'
                else:problem=content_signal(im)
        except (OSError,ValueError,Image.DecompressionBombError):problem='실제 이미지 해독 실패'
        if problem:
            ctx.log('사진 후보 제외: '+problem+' / '+url,'WARNING');continue
        digest=hashlib.sha256(data).hexdigest()
        if digest not in seen:kept.append(url);seen.add(digest)
    return kept

def notice_pairs(doc,product,colors):
    node=doc.find(string=lambda s:bool(s and s.strip()=='상품 상세 정보'))
    table=node.parent.find_next('table') if node else None
    result={}
    if table:
        for row in table.select('tr'):
            cells=row.find_all(['td','th'],recursive=False)
            if len(cells)!=2:continue
            key,value=[c.get_text(' ',strip=True) for c in cells]
            if key and value and value!='-':result[key]=value
    # The same independent fields used by the official product notice component.
    result['품번']=product['id']
    for label,key in [('제조국','c_countryOfOrigin'),('제조연월','c_mfg_date'),('소재','c_fabricComposition'),('제품 설명','c_feature')]:
        if product.get(key):result[label]=str(product[key])
    result['색상']=', '.join(c['color_name'] for c in colors)
    result['사이즈']=', '.join(dict.fromkeys(s for c in colors for s in sizes_for(product,c['color_code'])))
    return [(k,v) for k,v in result.items() if v]

def notice_table(pairs):
    if not pairs:return ''
    return '<h3>상품정보고시</h3><table><tbody>'+''.join('<tr><th>'+html.escape(k)+'</th><td>'+html.escape(v)+'</td></tr>' for k,v in pairs)+'</tbody></table>'

def detail_html(ctx,doc,product,colors):
    urls=[]
    for image in image_groups(product,'detail'):
        url=image_url(image.get('link'))
        if url and url not in urls:urls.append(url)
    guide=SIZE_GUIDES.get(str(product.get('c_jitem') or ''))
    if guide:urls.append(CDN+quote(guide,safe='/%'))
    else:ctx.log('공식 상품 종류에 연결된 사이즈 가이드 없음: 임의 생성하지 않습니다.','WARNING')
    kept=[]
    for url in urls:
        ctx.checkpoint()
        result=check_public_image(url,timeout=20,max_bytes=30000000,retries=1,checkpoint=ctx.checkpoint)
        if result['status']=='unknown':raise CrawlError('상세 이미지 공개 접근 확인 미완료: '+url)
        if result['status']=='accessible':kept.append(url)
        else:ctx.log('상세 이미지 제외: '+url+' / '+', '.join(result['reasons']),'WARNING')
    if not image_groups(product,'detail'):ctx.log('공식 상세 본문 이미지 없음','WARNING')
    markup='<div>'+''.join('<p><img src="'+html.escape(u,quote=True)+'" alt="상품 상세 또는 공식 사이즈 가이드"></p>' for u in kept)+notice_table(notice_pairs(doc,product,colors))+'</div>'
    compact,overflow=excel_detail(markup)
    if overflow:raise CrawlError('상세 HTML이 Excel 셀 한도를 초과했습니다.')
    return compact

def crawl(ctx):
    try:
        base,requested=input_code(ctx.product_code)
        if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):
            raise CrawlError('비너스 공통 갤러리는 수동 색상 매핑이 필요합니다. 대표 또는 추가이미지를 선택하세요.')
        ctx.stage('공식 품번 조회')
        source=load_page(ctx,base);product,doc=parse_product(source,base)
        colors=palette_for(product,requested,ctx.enabled('size'))
        name=clean_product_name(product['name'],['비너스','VENUS'],[base])
        if not name:raise CrawlError('공식 상품명 확인 실패')
        record=dict(product_code=base,product_name=name,product_url=SITE+'/product/'+base,**{'원본 상품명':product['name']})
        if ctx.enabled('size'):
            record['size']=','.join(dict.fromkeys(s for c in colors for s in sizes_for(product,c['color_code'])))
        for field in ('price','regular_price'):
            if ctx.enabled(field):record[field]=common_price(ctx,product,colors,field)
        if ctx.enabled('category'):
            record['category']=str(product.get('primaryCategoryId') or '')
            if not record['category']:ctx.log('공식 주 카테고리 코드 없음','WARNING')
        if ctx.enabled('detail_page'):
            ctx.stage('상세 본문·상품고시·사이즈 가이드 수집')
            record['detail_page']=detail_html(ctx,doc,product,colors)
        ctx.stage('공식 갤러리 사진 검사')
        photos=gallery_candidates(ctx,product)
        if not photos:raise CrawlError('공식 상품은 있으나 공개 접근·이미지 검사에 통과한 매핑 후보 사진이 없습니다.')
        for url in photos:
            ctx.checkpoint();ctx.emit_unmapped(dict(record),[dict(c) for c in colors],url,shared_detail_html=record.get('detail_page',''))
        ctx.log(base+': 공식 색상 '+str(len(colors))+'개 / 매핑 후보 '+str(len(photos))+'장 (사진 색상 자동 추측 안 함)','SUCCESS')
    except Exception as exc:
        ctx.fail_item(str(exc));raise
