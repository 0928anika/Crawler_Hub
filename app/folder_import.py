"""Local folder import. Only browser-selected bytes cross the loopback interface."""
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from PIL import Image, ImageOps

import local_images
from color_palette import normalize_palette
from storage import atomic_json

ID = 'local_image_folder'
HEADERS = ['품번','색상코드','색상명','대표이미지','추가이미지','상세이미지']
RESOURCES = dict(sites=['local-image-folder'], browser=False, known=True)
MAX_FILE = 64 * 1024 * 1024


def brand():
    return dict(id=ID, name='로컬 이미지', crawl_source='폴더', script='', image_mode='local',
                mapping_mode='manual', additional_image_count=5, allow_empty_product_name=True,
                interface='portal_v1', output_headers=HEADERS, execution_resources=RESOURCES)


def value(raw, optional=False):
    if not isinstance(raw,str):
        raise ValueError('파일명의 품번과 색상코드를 확인하세요.')
    text=raw.strip().upper()
    if not text and optional:return ''
    if (not text or len(text)>80 or text!=local_images.token(text)
            or text.startswith(('=','+','@','-')) or re.fullmatch(r'CON|AUX|PRN|NUL|(?:COM|LPT)\d',text.split('.')[0])):
        raise ValueError('파일명에 사용할 수 없는 품번 또는 색상코드입니다. '+text[:90])
    return text


def natural(name):
    return tuple(int(p) if p.isascii() and p.isdigit() else p.casefold() for p in re.split(r'([0-9]+)', name))


def manifest(line, remaining):
    # The first line describes the following bounded, length-delimited binary files.
    if not line.endswith(b'\n'):raise ValueError('파일 목록을 읽을 수 없습니다.')
    data=json.loads(line)
    rows=data['rows']
    if not isinstance(rows,list) or not rows:raise ValueError('불러올 사진이 없습니다.')
    groups={}
    for index,row in enumerate(rows):
        code=value(row['code'])
        color=value(row.get('color',''),optional=True)
        name=row['name']
        size=row['size']
        if (not isinstance(name,str) or not re.fullmatch(r'[^/\\\x00-\x1f]{1,255}',name)
                or Path(name).suffix.lower() not in ('.jpg','.jpeg','.png','.webp','.bmp','.tif','.tiff','.jfif')):
            raise ValueError('지원하지 않는 이미지 파일명입니다.')
        if type(size) is not int or not 0<size<=MAX_FILE:raise ValueError(name+' · 사진 한 장은 64MB 이하만 가능합니다.')
        remaining-=size
        groups.setdefault(code,[]).append(dict(name=name,index=index,color=color))
    if remaining:raise ValueError('선택한 파일의 크기가 변경됐습니다. 폴더를 다시 선택하세요.')
    if len(groups)>3000:raise ValueError('한 작업에 품번을 최대 3,000개까지 불러올 수 있습니다.')
    return data,groups


def receive(home,stream,length):
    """Stage under generated names. A supplied filename is never an input path."""
    line=stream.readline(min(length,16*1024*1024))
    data,groups=manifest(line,length-len(line))
    if length>shutil.disk_usage(home).free:raise ValueError('이미지를 저장할 디스크 여유 공간이 부족합니다.')
    with tempfile.TemporaryDirectory(dir=home,prefix='.photo-import-') as temp:
        root=Path(temp)/'sources'
        root.mkdir()
        for index,row in enumerate(data['rows']):
            remaining=row['size']
            with (root/str(index)).open('xb') as out:
                while remaining:
                    chunk=stream.read(min(remaining,1024*1024))
                    if not chunk:raise ValueError('폴더를 읽는 중 전송이 중단됐습니다.')
                    out.write(chunk)
                    remaining-=len(chunk)
        for i,photos in enumerate(groups.values()):
            photos.sort(key=lambda row:natural(row['name']))
            atomic_json(root/f'group-{i}.json',photos)
        from tasks import Job
        job=Job(dict(brand(),split_details=data.get('split') is True),['품번'],[[code] for code in groups],False,
                ['main_image','additional_images','detail_page'],str(data.get('name') or '로컬 이미지'))
        os.replace(root,job.dir/'sources')
        atomic_json(job.dir/'color_mapping.json',dict(groups={},revision=0,finalized=False,photo_review_confirmed=True))
        job.log(f'폴더 불러오기 완료 · {len(groups)}개 품번 · {len(data["rows"])}장')
        return job


def read_image(path,*,fit=None):
    with Image.open(local_images.fs_path(path),formats=['JPEG','PNG','WEBP','BMP','TIFF']) as source:
        if getattr(source,'n_frames',1)!=1 or source.width*source.height>60_000_000:
            raise ValueError('정지 사진 1장, 6천만 픽셀 이하만 지원합니다.')
        # Decode large JPEGs close to their output resolution when possible.
        if fit and source.format=='JPEG':
            if source.getexif().get(274,1) in (5,6,7,8):fit=fit[::-1]
            source.draft('RGB',fit)
        photo=ImageOps.exif_transpose(source)
        if photo.mode in ('RGBA','LA') or 'transparency' in photo.info:
            layer=photo.convert('RGBA')
            photo=Image.new('RGB',layer.size,'white')
            photo.paste(layer,mask=layer.getchannel('A'))
        return photo if photo.mode=='RGB' else photo.convert('RGB')


def run_group(job,index,code):
    photos=json.loads((job.dir/'sources'/f'group-{index}.json').read_bytes())
    headers={'결과':HEADERS}
    job.accept(dict(kind='row',sheet='결과',header=True,row=HEADERS),headers)
    for n,photo in enumerate(photos,1):
        if not job.gate():return
        job.stage=f'{code} · 사진 정리 중 {n}/{len(photos)}'
        number=photo['index']
        color=photo['color']
        option=normalize_palette([dict(color_code=color,color_name='' if color else '색상 미지정')])[0]
        if not color:option['uncoded']=True
        try:
            with read_image(job.dir/'sources'/str(number),fit=(1000,1000)) as image:
                square=ImageOps.pad(image,(1000,1000),method=Image.Resampling.LANCZOS,color='white')
            target=local_images.save_candidate(job.dir/'images'/'original',square,number)
        except (OSError,ValueError,Image.DecompressionBombError) as exc:
            job.item_error=True
            message='이미지 형식 또는 파일 손상 확인 필요' if isinstance(exc,OSError) else str(exc)
            job.accept(dict(kind='log',message=f'{photo["name"]} · 사진 제외 · {message}',level='WARNING'),headers)
            continue
        relative=target.relative_to(job.dir.resolve()).as_posix()
        meta=dict(colors=[option],image_url='local:'+relative,asset_path=relative,source_index=number,
                  preassigned_color_id=option['id'],mapping_evidence=photo['name'])
        job.accept(dict(kind='row',sheet='결과',header=False,row=[code,color,'',target.name,'',''],unmapped=meta),headers)


class EditingStarted(Exception):
    """The interactive editor owns the next export."""


def before_edit(job, data):
    # Reading a gallery does not cancel anything. Yield only on the first write,
    # before the caller takes either job lock, so no stale auto-export can win.
    if not getattr(job,'folder_ready',False) or job.state!='saving':return
    import color_mapping
    if data.get('expected_revision')!=color_mapping.read_state(job).get('revision',0):
        raise ValueError('다른 창에서 매핑이 변경되었습니다. 다시 열어주세요.')
    job.folder_yield.set()
    job.thread.join(timeout=15)
    if job.state=='saving':
        raise ValueError('자동 저장을 정리하고 있습니다. 선택을 유지한 채 잠시 후 다시 저장하세요.')


def detail_images(group):
    """Use each selected source once, in palette order then click order."""
    photos={}
    for color in group['colors']:
        for image in local_images.ordered_images(group,color['id']):
            photos.setdefault(image['asset_path'],image)
    return list(photos.values())


def export(job):
    """Build one detail per product in a small, bounded pool."""
    from concurrent.futures import ThreadPoolExecutor
    import color_mapping
    import threading
    job.stage='사진 분류 완료 · 품번별 상세이미지 준비 중'
    view=color_mapping.snapshot(job)
    if not view['groups'] or not all(g['complete'] for g in view['groups']):return
    state=color_mapping.read_state(job)
    # Publishing files does not change the assignments an open editor has read.
    state.update(finalized=True,fingerprint=view['fingerprint'])
    work=[]
    for group in view['groups']:
        images=detail_images(group)
        if images:work.append((group,images))
    total=sum(len(images) for _,images in work)
    done=0
    lock=threading.Lock()

    def check():
        if job.folder_yield.is_set() or job.stop.is_set():raise EditingStarted()

    def advance(code):
        nonlocal done
        check()
        with lock:
            done+=1
            job.folder_progress=dict(index=done,total=total)
            job.stage=f'상세이미지 병합 · {done}/{total}장 · {code}'
    def build(args):
        check()
        group,images=args
        return composite(job,group,images,advance=advance)

    def copying(index,total):
        check()
        job.folder_progress=dict(index=index,total=total)
        job.stage=f'등록용 파일 저장 · {index}/{total}개'

    job.folder_progress=dict(index=0,total=total)
    job.stage=f'상세이미지 병합 · 0/{total}장'
    # One very tall panel can already use hundreds of MB.
    workers=1 if any(len(images)>16 for _,images in work) else 2
    with ThreadPoolExecutor(max_workers=workers) as pool:
        details=list(pool.map(build,work))
    check()
    state['file_export']=local_images.prepare_export(job,view,state['revision'],details=details,copying=copying)
    atomic_json(job.dir/'color_mapping.json',state)


DETAIL_WIDTH = 780
DETAIL_BYTES = 3_000_000


def panels(sizes,limit):
    """Group whole photos before splitting an unusually tall individual source."""
    batch=[]
    total=0
    for pos,height in enumerate(sizes):
        if total and total+height>limit:
            yield batch
            batch=[]
            total=0
        count=(height+limit-1)//limit
        for n in range(count):
            start=n*height//count
            end=(n+1)*height//count
            batch.append((pos,start,end))
            total+=end-start
            if n<count-1:
                yield batch
                batch=[]
                total=0
    if batch:yield batch


def encode_panel(canvas,edges):
    for quality in (87,80,72):
        out=io.BytesIO()
        canvas.save(out,'JPEG',quality=quality,optimize=True)
        if out.tell()<=DETAIL_BYTES:
            yield out.getvalue()
            return
    # Preserve readable width and text instead of reducing quality indefinitely.
    w,h=canvas.size
    cut=min((y for y in edges if 0<y<h),key=lambda y:abs(y-h/2),default=h//2)
    for lo,hi in [(0,cut),(cut,h)]:
        with canvas.crop((0,lo,w,hi)) as part:
            yield from encode_panel(part,[y-lo for y in edges if lo<y<hi])


def merge(paths,split,advance=None):
    sizes=[]
    for path in paths:
        with Image.open(local_images.fs_path(path)) as src:
            w,h=src.size
            if src.getexif().get(274,1) in (5,6,7,8):w,h=h,w
            height=max(1,round(DETAIL_WIDTH*h/w))
            if height>650000:raise ValueError('세로가 비정상적으로 긴 사진을 확인하세요.')
            sizes.append(height)
    for batch in panels(sizes,5000 if split else 65000):
        height=sum(end-start for _,start,end in batch)
        with Image.new('RGB',(DETAIL_WIDTH,max(500,height)),'white') as canvas:
            y=0
            edges=[]
            for pos,start,end in batch:
                with read_image(paths[pos],fit=(DETAIL_WIDTH,sizes[pos])) as photo:
                    scale=photo.height/sizes[pos]
                    box=(0,start*scale,photo.width,min(photo.height,end*scale))
                    with photo.resize((DETAIL_WIDTH,end-start),Image.Resampling.LANCZOS,box=box) as section:
                        canvas.paste(section,(0,y))
                y+=end-start
                edges.append(y)
                if advance and end==sizes[pos]:advance()
            yield from encode_panel(canvas,edges)


def composite(job,group,images=None,*,advance=None,cached_only=False):
    """Use unpadded originals and reuse compressed files on workbook saves."""
    if images is None:images=detail_images(group)
    if not images:return None
    split=bool(job.brand.get('split_details'))
    sources=[(i['asset_path'],i.get('source_index')) for i in images]
    key=hashlib.sha256(json.dumps([DETAIL_WIDTH,DETAIL_BYTES,split,sources]).encode()).hexdigest()
    folder=job.dir/'images'/'review-details'
    folder.mkdir(parents=True,exist_ok=True)
    cache=local_images.fs_path(folder/(key[:32]+'.json'))
    saved=json.loads(cache.read_bytes()) if cache.is_file() else []
    if not saved or not all(local_images.fs_path(local_images.asset_path(job,p)).is_file() for p in saved):
        if cached_only:return None
        paths=[job.dir/'sources'/str(int(idx)) if idx is not None else local_images.asset_path(job,path)
               for path,idx in sources]
        saved=[]
        step=(lambda:advance(group['code'])) if advance else None
        for data in merge(paths,split,step):
            target=folder/(hashlib.sha256(data).hexdigest()+'.jpg')
            if not local_images.fs_path(target).exists():local_images.fs_path(target).write_bytes(data)
            saved.append(target.relative_to(job.dir).as_posix())
        atomic_json(cache,saved)
    elif advance:
        for _ in sources:advance(group['code'])
    base=local_images.token(group['code'])+'_detail'
    entries=[dict(filename=base+(f'_{i:02}' if len(saved)>1 else '')+'.jpg',asset_path=path)
             for i,path in enumerate(saved,1)]
    return dict(filename=','.join(item['filename'] for item in entries),parts=entries)


def exported_details(exported):
    """Read the published parts in ZIP order, including legacy per-color exports."""
    by_base={}
    for path in exported['files']:
        if path.startswith('상세이미지/'):
            name=path.split('/',1)[1]
            by_base.setdefault(name.rsplit('_detail',1)[0],[]).append(dict(filename=name))
    return {base:dict(filename=','.join(p['filename'] for p in parts),parts=parts)
            for base,parts in by_base.items()}


def review_detail(job,item):
    """Provide native local-image previews even if a row has no HTML."""
    from color_mapping import read_state,snapshot
    def preview(path,name):
        return dict(url=local_images.preview_url(job,path),filename=name)

    # The workbook contains file names. Use the same ordered export, including
    # split details from jobs created before the browser knew about local files.
    name=item.get('detail_image_file') or item.get('raw',{}).get('상세이미지')
    if name:
        exported=read_state(job).get('file_export') or {}
        folder=exported.get('folder')
        valid=set(exported.get('files',[]))
        names=[part.strip() for part in name.split(',') if part.strip()]
        if folder and names and all('상세이미지/'+part in valid for part in names):
            return [preview(folder+'/상세이미지/'+part,part) for part in names],''
    # Pending rows belong to individual photos, but share the current SKU selection.
    group=next((g for g in snapshot(job)['groups'] if g['code']==item['code']),None)
    photos=detail_images(group) if group else []
    if photos:
        entry=composite(job,group,photos,cached_only=True)
        if entry:
            return [preview(p['asset_path'],p['filename']) for p in entry['parts']],'이 품번의 모든 색상에 같은 상세이미지를 사용합니다.'
        note='상세이미지 생성 전입니다. 이 품번에서 선택한 사진을 색상 순서대로 표시합니다.'
        return [preview(p['asset_path'],'') for p in photos],note
    return [],'이 품번에 선택된 상세이미지가 없습니다.'
