"""Read-only photo-review adapter for existing Brentwood automatic results.

Do not change a job's brand metadata, frozen engine, journal or original rows.
The same adapter reads rows arriving from a worker that was already running.
"""
import hashlib
import html
import re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from color_palette import normalize_palette
from schema import field_for


def enabled(job):
    return job.brand.get('id')=='brentwood_official' and job.brand.get('mapping_mode','automatic')=='automatic'


def key(value):return hashlib.sha256(str(value).encode('utf-8')).hexdigest()[:24]


def value(item,label):
    return next((str(v or '') for h,v in item.get('raw',{}).items() if re.sub(r'\s+','',h)==label),'')


def palette(item):
    name=value(item,'색상명') or str(item.get('color') or '')
    code=value(item,'색상코드')
    if not name and not code:return None
    color=normalize_palette([dict(color_name=name,color_code=code)])[0]
    size=next((str(v or '') for h,v in item.get('raw',{}).items() if field_for(h)=='size'),'')
    if size:color['size']=size
    return color


def same_color(left,right):
    lc,rc=left.get('color_code','').casefold(),right.get('color_code','').casefold()
    ln,rn=left.get('color_name','').casefold(),right.get('color_name','').casefold()
    return bool(lc and rc and lc==rc) or bool(ln and rn and ln==rn and (not lc or not rc or lc==rc))


def image_urls(item):
    urls=[]
    for role in ('main_image','additional_images'):
        for header,text in item.get('raw',{}).items():
            if field_for(header)!=role or not text:continue
            for url in str(text).split(','):
                url=url.strip();parsed=urlsplit(url)
                if parsed.scheme in ('http','https') and parsed.hostname and not parsed.username and not parsed.password and url not in urls:urls.append(url)
    return urls


def groups(items):
    result={}
    for item in items:
        if item.get('unmapped'):continue
        urls=image_urls(item);color=palette(item)
        if not urls or color is None:continue
        code=str(item['code']).strip().upper();gid=key(code)
        group=result.setdefault(gid,dict(id=gid,code=code,name=item['name'],colors=[],images=[],review_required=True))
        match=next((entry for entry in group['colors'] if same_color(entry,color)),None)
        if match is None:group['colors'].append(color);match=color
        for url in urls:
            iid=key(url);image=next((entry for entry in group['images'] if entry['id']==iid),None)
            if image is None:
                image=dict(id=iid,url=url,item_id=item['id'],preassigned_color_id=match['id'],preassigned_color_ids=[],mapping_evidence='기존 브렌우드 공식 자동 매핑 결과의 대표·추가 이미지')
                group['images'].append(image)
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
    heading=next((node for node in doc.find_all(['h2','h3','h4']) if re.sub(r'\s+','',node.get_text()) in ('상품정보고시','상품정보제공고시','사이즈정보','사이즈표')) ,None)
    if heading is None:return ''
    return str(heading)+''.join(str(node) for node in heading.next_siblings)


def detail(group,color,images,items):
    original=original_detail(source_item(items,color))
    # Use the validated proposed view: a trash save builds output before its
    # state is committed to disk, and restoration must work in that same step.
    affected=any(color['id'] in image.get('preassigned_color_ids',[image.get('preassigned_color_id')]) and color['id'] not in image.get('assigned_colors',[]) for image in group['images'])
    if not affected:return original
    urls=list(dict.fromkeys(image['url'] for image in images))
    shots=''.join('<p><img src="'+html.escape(url,quote=True)+'" alt="상품 사진" style="display:block;width:100%;height:auto;margin:0 auto"></p>' for url in urls)
    return '<div>'+shots+notice_and_sizes(original)+'</div>'
