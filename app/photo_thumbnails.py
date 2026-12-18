"""Small disk-cached previews for immutable collected photos; exports keep originals."""
import hashlib
import io
import threading
import uuid
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener
from PIL import Image, ImageOps
import local_images

_LOCKS=[threading.Lock() for _ in range(64)]
_DOWNLOADS=threading.BoundedSemaphore(4)
_INDEX_LOCK=threading.Lock()
MAX_BYTES=64_000_000
EDGE=320


def preview_url(job,image_id):
    return '/api/jobs/'+str(getattr(job,'id',job.dir.name))+'/photo-thumbnail?image='+quote(image_id,safe='')


def sources(job):
    import color_mapping as mapping
    stamp=(mapping.view_stamp(job),len(job.items))
    with _INDEX_LOCK:
        cached=getattr(job,'_photo_thumbnail_sources',None)
        if cached and cached[0]==stamp:return cached[1]
        import photo_exclusion
        index={g['id']+':'+i['id']:i for g in photo_exclusion.base_view(job)['groups'] for i in g['images']}
        job._photo_thumbnail_sources=(stamp,index)
        return index


def download(url,*,tls_compatibility=False):
    """미리보기 원본 받기. 수집 때 이미지 확인에 성공한 방식(check_public_image)을 먼저 쓰고,
    안 되면 브라우저형 요청으로 한 번 더. 둘 다 실패하면 두 사유를 함께 돌려준다.
    (2026-12-18 뱅뱅 등: 브라우저 User-Agent만 붙인 요청이 회사망·공식몰에서 전부 거부되어 미리보기 110장 실패)"""
    parsed=urlsplit(url)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:raise ValueError('공개 원본 이미지 주소가 아닙니다.')
    from crawler_rules import check_public_image
    result=check_public_image(url,timeout=12,retries=1,max_bytes=MAX_BYTES,tls_compatibility=tls_compatibility)
    if result['status']=='accessible':return result['data']
    reasons=['수집 방식: '+(' / '.join(result.get('reasons',[])) or '알 수 없음')]
    if tls_compatibility or result.get('error_type')=='tls':raise ValueError('미리보기 원본 조회 실패: '+' · '.join(reasons))
    error=None
    for _ in range(2):
        try:
            req=Request(url,headers={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36','Accept':'image/avif,image/webp,image/apng,image/*,*/*;q=0.8','Accept-Language':'ko-KR,ko;q=0.9'})
            with build_opener().open(req,timeout=12) as response:
                if 'text/html' in response.headers.get('Content-Type','').lower():raise ValueError('원본 서버가 이미지 대신 HTML을 반환했습니다.')
                data=response.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:raise ValueError('미리보기 원본이 64MB를 초과합니다.')
            return data
        except (OSError,ValueError) as exc:
            error=exc
            if isinstance(exc,ValueError) or getattr(exc,'code',None) in (401,403,404,410):break
    reasons.append('브라우저 방식: '+str(error))
    raise ValueError('미리보기 원본 조회 실패: '+' · '.join(reasons))


def thumbnail(job,image_id):
    import photo_exclusion
    if not photo_exclusion.enabled(job):raise ValueError('사진 제외 작업이 아닙니다.')
    image=sources(job).get(image_id)
    if not image:raise ValueError('현재 수집 결과에 없는 사진입니다.')
    digest=hashlib.sha256(str(image.get('asset_path') or image['url']).encode()).hexdigest()
    target=job.dir/'photo-thumbnails'/'v1'/(digest+'.jpg')
    file=local_images.fs_path(target)
    with _LOCKS[int(digest[:8],16)%len(_LOCKS)]:
        if file.is_file():return file.read_bytes()
        with _DOWNLOADS:
            if image.get('asset_path'):source=local_images.fs_path(local_images.asset_path(job,image['asset_path'])).read_bytes()
            elif job.brand.get('id')=='fila_official':source=download(image['url'],tls_compatibility=True)
            else:source=download(image['url'])
            with Image.open(io.BytesIO(source)) as opened:
                if opened.width*opened.height>60_000_000:raise ValueError('미리보기 원본이 6천만 픽셀을 초과합니다.')
                opened.thumbnail((EDGE,EDGE),Image.Resampling.LANCZOS)
                oriented=ImageOps.exif_transpose(opened)
                rgba=oriented.convert('RGBA')
                canvas=Image.new('RGB',(EDGE,EDGE),'white')
                canvas.paste(rgba,((EDGE-rgba.width)//2,(EDGE-rgba.height)//2),rgba.getchannel('A'))
                out=io.BytesIO();canvas.save(out,'JPEG',quality=82,optimize=True)
                rgba.close();oriented.close();canvas.close();data=out.getvalue()
            file.parent.mkdir(parents=True,exist_ok=True)
            temp=file.parent/('.thumb-'+uuid.uuid4().hex+'.tmp')
            try:temp.write_bytes(data);temp.replace(file)
            finally:temp.unlink(missing_ok=True)
            return data
