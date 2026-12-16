"""Verified FILA CDN photos, with uncropped white square canvases for WING."""
import hashlib
import io
import os
import time
from urllib.parse import parse_qsl,urlencode,urlsplit,urlunsplit
from PIL import Image
from crawler_rules import check_public_image


def square_url(url):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname not in ('www.fila.co.kr','fila.co.kr') or parsed.username or parsed.password or parsed.port not in (None,443) or not parsed.path.startswith('/cdn/shop/files/'):
        raise ValueError('휠라 공식 CDN 사진 URL이 아닙니다.')
    params=[(k,v) for k,v in parse_qsl(parsed.query) if k not in ('width','height','crop','pad_color')]
    params.extend([('width','1000'),('height','1000'),('pad_color','fff')])
    return urlunsplit(('https','www.fila.co.kr',parsed.path,urlencode(params),''))


def enlarged_url(url,source_format):
    params=dict(url=url,q=95,w=1000,h=1000,fit='contain')
    if source_format!='JPEG':params.update(output='jpg',bg='fff')
    return (os.environ.get('CRAWLER_HUB_CROP_ENDPOINT') or 'https://wsrv.nl/').rstrip('?')+'?'+urlencode(params,safe=':/')+'&cbg=fff'


def check_fila_photo(url,*,checkpoint=None,retries=2):
    try:target=square_url(url)
    except ValueError as exc:return dict(status='inaccessible',reasons=[str(exc)])
    if len(target)>200:return dict(status='inaccessible',reasons=['정사각형 변환 URL 200자 초과: '+str(len(target))+'자'])
    attempts=0
    def read(link):
        nonlocal attempts
        for attempt in range(max(0,min(retries,2))+1):
            attempts+=1
            result=check_public_image(link,timeout=6,retries=0,max_bytes=10_000_000,checkpoint=checkpoint,tls_compatibility=True)
            if result['status']!='unknown' or attempt==retries:break
            for _ in range(3 if attempt==0 else 7):
                if checkpoint:checkpoint()
                time.sleep(.1)
        return result
    result=read(target)
    if result['status']=='accessible':
        with Image.open(io.BytesIO(result['data'])) as image:
            if image.format not in ('JPEG','PNG','WEBP') or getattr(image,'is_animated',False):
                return dict(status='inaccessible',reasons=['정지 JPG/PNG/WebP 사진이 아님'],attempts=attempts)
            width,height=image.size
        # Shopify does not upscale small originals. Use a verified padded
        # proxy only for those files, never export an undersized fallback.
        if width!=height or min(width,height)<500:
            target=enlarged_url(url,result.get('format'))
            if len(target)>200:return dict(status='inaccessible',reasons=['정사각형 확대 URL 200자 초과: '+str(len(target))+'자'],attempts=attempts)
            result=read(target)
        if result['status']=='accessible':
            with Image.open(io.BytesIO(result['data'])) as image:
                if image.format not in ('JPEG','PNG','WEBP') or image.width!=image.height or image.width<500 or getattr(image,'is_animated',False):
                    return dict(status='inaccessible',reasons=['변환 결과 정사각형·최소 크기 미충족'],attempts=attempts)
            result.update(image_url=target,digest=hashlib.sha256(result['data']).hexdigest())
    result['attempts']=attempts
    return result
