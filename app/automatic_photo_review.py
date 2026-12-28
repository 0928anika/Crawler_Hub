"""Read-only photo-review adapters for existing automatic brand results.

Do not change a job's brand metadata, frozen engine, journal or original rows.
The same adapter reads rows arriving from a worker that was already running.
"""
import hashlib
import html
import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup
from PIL import Image
from color_palette import normalize_palette
from schema import field_for
from storage import atomic_json
from crawler_rules import check_public_image
from fila_images import check_fila_photo

DETAIL_CACHE='brentwood-detail-photos.json'
DETAIL_CACHE_VERSION=1
_DETAIL_LOCKS=[threading.Lock() for _ in range(16)]
_NON_PHOTO=re.compile(r'size.?chart|size.?guide|diagram|measure|notice|banner|coupon|shipping|delivery|color.?chip|swatch|logo|icon|사이즈|실측|고시|배송|반품|쿠폰',re.I)


def cache_file(job):
    return 'fila-detail-photos.json' if job.brand.get('id')=='fila_official' else DETAIL_CACHE


def cache_stamp(job):
    try:
        stat=(job.dir/cache_file(job)).stat()
        return stat.st_mtime_ns,stat.st_ctime_ns,stat.st_size
    except FileNotFoundError:return None


def refresh_view_cache(job):
    if not enabled(job):return
    stamp=cache_stamp(job)
    if getattr(job,'_brentwood_detail_photo_stamp',None)==stamp:return
    job._brentwood_detail_photo_stamp=stamp
    for name in ('_mapping_view_cache','_mapping_result_cache','_photo_thumbnail_sources'):
        if hasattr(job,name):delattr(job,name)


def detail_cache(job):
    stamp=cache_stamp(job);cached=getattr(job,'_brentwood_detail_photo_cache',None)
    if cached and cached[0]==stamp:return cached[1]
    try:
        path=job.dir/cache_file(job)
        if path.stat().st_size>4_000_000:raise ValueError('cache too large')
        data=json.loads(path.read_text('utf-8'))
        if data.get('version')!=DETAIL_CACHE_VERSION or not isinstance(data.get('images'),dict):raise ValueError('cache version')
    except (OSError,ValueError,AttributeError):data={'version':DETAIL_CACHE_VERSION,'images':{}}
    job._brentwood_detail_photo_cache=(stamp,data)
    return data


def info_heading(node):
    return node.name in ('h2','h3','h4') and re.sub(r'\s+','',node.get_text()) in ('상품정보고시','상품정보제공고시','사이즈정보','사이즈표','실측사이즈','핏&스펙')


@lru_cache(maxsize=512)
def body_image_urls(markup,base_url):
    urls=[]
    for node in BeautifulSoup(markup,'html.parser').find_all(['img','h2','h3','h4']):
        if info_heading(node):break
        if node.name!='img' or node.get('data-photo-review')=='ignore':continue
        raw=node.get('data-src') or node.get('src') or ''
        url=urljoin(base_url,raw);parsed=urlsplit(url)
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:continue
        if _NON_PHOTO.search(parsed.path+' '+node.get('alt','')):continue
        if url not in urls:urls.append(url)
    return tuple(urls)


def detail_urls(item):
    base=value(item,'상품링크') or item.get('source_url') or ''
    return body_image_urls(original_detail(item),base)


def checked_detail_photo(url):
    try:
        result=check_public_image(url,timeout=8,retries=0,max_bytes=10_000_000)
        status=result.get('status')
        if status!='accessible':return dict(status='unknown' if status=='unknown' else 'rejected',checked=time.time())
        data=result['data'];width,height=result['width'],result['height']
        passed=result.get('format') in ('JPEG','PNG','WEBP') and min(width,height)>=500 and max(width,height)/min(width,height)<=1.8 and len(data)<=10_000_000
        with Image.open(io.BytesIO(data)) as opened:passed=passed and not getattr(opened,'is_animated',False)
        if any('서명' in warning for warning in result.get('warnings',[])):passed=False
        return dict(status='eligible' if passed else 'rejected',width=width,height=height,checked=time.time())
    except Exception:return dict(status='unknown',checked=time.time())


def checked_fila_photo(url):
    try:
        result=check_fila_photo(url,retries=1)
        status=result['status']
        return dict(status='eligible' if status=='accessible' else 'unknown' if status=='unknown' else 'rejected',
                    url=result.get('image_url',url),width=result.get('width'),height=result.get('height'),checked=time.time())
    except Exception:return dict(status='unknown',checked=time.time())


def detail_candidates(job,items):
    """Keep the original order and deduplicate across colors and products."""
    fila=job.brand.get('id')=='fila_official'
    urls={}
    for item in items:
        originals=image_urls(item)
        if fila:urls.update(dict.fromkeys(originals))
        for url in detail_urls(item):
            if fila or url not in originals:urls[url]=None
    return list(urls)


def needs_check(entry):
    if not isinstance(entry,dict):return True
    checked=entry.get('checked',0)
    status=entry.get('status');age=time.time()-(checked if isinstance(checked,(int,float)) else 0)
    return status not in ('eligible','rejected','unknown') or age>12*3600 or (status=='unknown' and age>30)


def details_pending(job,items):
    # Read the last atomic cache without waiting behind a network check in another tab.
    entries=detail_cache(job)['images']
    return any(needs_check(entries.get(url)) for url in detail_candidates(job,items))


def prepare_detail_photos(job,items):
    """Check only saved image URLs; never search or fetch a product page again."""
    if not enabled(job):return
    fila=job.brand.get('id')=='fila_official'
    with _DETAIL_LOCKS[hash(str(job.dir))%len(_DETAIL_LOCKS)]:
        entries=dict(detail_cache(job)['images'])
        urls=detail_candidates(job,items)
        pending=[url for url in urls if needs_check(entries.get(url))]
        if not pending:return
        with ThreadPoolExecutor(max_workers=4) as pool:
            for url,result in zip(pending,pool.map(checked_fila_photo if fila else checked_detail_photo,pending)):entries[url]=result
        atomic_json(job.dir/cache_file(job),dict(version=DETAIL_CACHE_VERSION,images=entries))
        count=sum(entries[url].get('status')=='eligible' for url in urls)
        rejected=sum(entries[url].get('status')=='rejected' for url in urls)
        unknown=sum(entries[url].get('status')=='unknown' for url in urls)
        if callable(getattr(job,'log',None)):job.log('기존 상세 이미지 확인: 대표·추가 후보 '+str(count)+'장 / 규격·접근 제외 '+str(rejected)+'장 / 응답 확인 대기 '+str(unknown)+'장 · 상품 페이지 재수집 없음','INFO')


def review_urls(job,item):
    originals=image_urls(item)
    if job is None:return originals
    entries=detail_cache(job)['images']
    if job.brand.get('id')=='fila_official':
        urls=[]
        for url in originals+list(detail_urls(item)):
            entry=entries.get(url)
            target=entry.get('url',url) if isinstance(entry,dict) and entry.get('status')=='eligible' else url if entry is None and url in originals else None
            if target and target not in urls:urls.append(target)
        return urls
    return originals+[url for url in detail_urls(item) if url not in originals and isinstance(entries.get(url),dict) and entries[url].get('status')=='eligible']


def enabled(job):
    selected=getattr(job,'selected',())
    if not isinstance(selected,(list,tuple,set,frozenset)):return False
    if job.brand.get('id')=='fashionplus_item' and any(f in selected for f in ('main_image','additional_images')):return False
    return any(f in selected for f in ('main_image','additional_images','detail_page')) and (job.brand.get('mapping_mode','automatic')=='automatic' or not any(f in selected for f in ('main_image','additional_images')))


def key(value):return hashlib.sha256(str(value).encode('utf-8')).hexdigest()[:24]


def value(item,label):
    return next((str(v or '') for h,v in item.get('raw',{}).items() if re.sub(r'\s+','',h)==label),'')


def palette(item):
    name=value(item,'색상명') or str(item.get('color') or '')
    code=value(item,'색상코드')
    if not name and not code:
        return dict(id=key('uncoded'),color_name='',color_code='',label='색상 구분 없음',uncoded=True)
    color=normalize_palette([dict(color_name=name,color_code=code)])[0]
    size=next((str(v or '') for h,v in item.get('raw',{}).items() if field_for(h)=='size'),'')
    if size:color['size']=size
    return color


def same_color(left,right):
    if left.get('uncoded') and right.get('uncoded'):return True
    lc,rc=left.get('color_code','').casefold(),right.get('color_code','').casefold()
    ln,rn=left.get('color_name','').casefold(),right.get('color_name','').casefold()
    return bool(lc and rc and lc==rc) or bool(ln and rn and ln==rn and (not lc or not rc or lc==rc))


def image_urls(item):
    urls=[]
    for role in ('main_image','additional_images'):
        for header,text in item.get('raw',{}).items():
            if field_for(header)!=role or not text:continue
            for url in re.split(r'[,\r\n]+',str(text)):
                url=url.strip();parsed=urlsplit(url)
                if parsed.scheme in ('http','https') and parsed.hostname and not parsed.username and not parsed.password and url not in urls:urls.append(url)
    return urls


def groups(items,job=None):
    result={}
    for item in items:
        if item.get('unmapped'):continue
        originals=image_urls(item);urls=review_urls(job,item);color=palette(item)
        if job is not None and job.brand.get('id')=='fila_official':
            entries=detail_cache(job)['images']
            originals=[entries.get(url,{}).get('url',url) for url in originals]
        if not urls:continue
        code=str(item['code']).strip().upper();gid=key(code)
        group=result.setdefault(gid,dict(id=gid,code=code,name=item['name'],colors=[],images=[],review_required=False))
        match=next((entry for entry in group['colors'] if same_color(entry,color)),None)
        if match is None:group['colors'].append(color);match=color
        for url in urls:
            iid=key(url);image=next((entry for entry in group['images'] if entry['id']==iid),None)
            if image is None:
                image=dict(id=iid,url=url,item_id=item['id'],preassigned_color_id=match['id'],preassigned_color_ids=[],mapping_evidence='기존 수집 결과의 대표·추가 이미지')
                if url not in originals:image.update(source_detail=True,mapping_evidence='기존 색상별 상세에 저장된 이미지 · 사용자 검수 후 사용')
                group['images'].append(image)
            elif url in originals:image.pop('source_detail',None)
            if match['id'] not in image['preassigned_color_ids']:image['preassigned_color_ids'].append(match['id'])
    return list(result.values())


def source_item(items,color):
    return next((item for item in items if (entry:=palette(item)) is not None and same_color(entry,color)),None)


def original_detail(item):
    return next((str(v or '') for h,v in (item or {}).get('raw',{}).items() if field_for(h)=='detail_page'),'')


def notice_and_sizes(markup):
    """The old crawler writes product images, then explicit notice/size headings.

    Read those original sections only. Never infer a size diagram from body
    photographs, and never fetch products again to reconstruct old jobs.
    """
    doc=BeautifulSoup(markup,'html.parser')
    heading=next((node for node in doc.find_all(['h2','h3','h4']) if info_heading(node)),None)
    if heading is None:return ''
    return str(heading)+''.join(str(node) for node in heading.next_siblings)


def detail(group,color,images,items,*,job=None):
    original=original_detail(source_item(items,color))
    # Use the validated proposed view: a trash save builds output before its
    # state is committed to disk, and restoration must work in that same step.
    affected=any(color['id'] in image.get('preassigned_color_ids',[image.get('preassigned_color_id')]) and color['id'] not in image.get('assigned_colors',[]) for image in group['images'])
    fila=job is not None and job.brand.get('id')=='fila_official'
    if not affected and not fila:return original
    urls=list(dict.fromkeys(image['url'] for image in images))
    shots=''.join('<p><img src="'+html.escape(url,quote=True)+'" alt="상품 사진" style="display:block;width:100%;height:auto;margin:0 auto"></p>' for url in urls)
    tail=notice_and_sizes(original)
    if fila:
        # FILA's notice and measurements are text/tables. Product photos may
        # enter only through the kept gallery, including legacy saved jobs.
        doc=BeautifulSoup(tail,'html.parser')
        for image in doc.select('img'):image.decompose()
        tail=str(doc)
    return '<div>'+shots+tail+'</div>'



def project_rows(job,media,headers):
    """Keep barcode/size/price row granularity while replacing only media fields."""
    from schema import preview
    import color_mapping as mapping
    result=[];by_code={}
    for row in media:
        target=palette(row)
        by_code.setdefault(str(row.get('code','')).strip().upper(),[]).append((target,row))
    for original in mapping.successful_items(job):
        color=palette(original)
        code=str(original.get('code','')).strip().upper()
        updated=next((row for target,row in by_code.get(code,[]) if same_color(target,color)),None)
        if updated is None:continue
        fields={field_for(header):value for header,value in updated['raw'].items() if field_for(header) in ('main_image','additional_images','detail_page')}
        raw={header:fields.get(field_for(header),original.get('raw',{}).get(header)) for header in headers}
        row=preview(headers,[raw[h] for h in headers],job.selected,allow_empty_product_name=bool(job.brand.get('allow_empty_product_name',False)))
        row.update(id=str(len(result)),index=len(result),task_id=original.get('task_id'),raw=raw)
        result.append(row)
    return result
