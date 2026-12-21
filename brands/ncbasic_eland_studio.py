PORTAL_API_VERSION = 1

import hashlib
import base64
import subprocess
import tempfile
from pathlib import Path
import html
import http.client
import io
import json
import re
import socket
import time
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, quote, unquote
import urllib.error
import urllib.request

from bs4 import BeautifulSoup
from PIL import Image, ImageStat, ImageChops, ImageFilter, UnidentifiedImageError

SITE = 'https://www.elandmall.co.kr'
REVISION = '2026-11-19-ncbasic-studio-2'
BRAND_NO = '2400112310'
VENDOR_NO = 'LV24013164'
DETAIL_MAX_BYTES = 64 * 1024 * 1024
POLICY = dict(checked_on='2026-11-10', source='https://marketplace.coupang.com/mba/listing', min_side=500, max_bytes=10000000, formats=['JPEG','PNG','WEBP'], max_aspect=1.8)
MAX_BYTES = 10_000_000


class CollectionError(RuntimeError):
    """Expected transport, source-format or collection failure."""


class MissingResource(CollectionError):
    """Permanent HTTP 404; site itself removes these gallery slots on error."""


class AccessDenied(CollectionError):
    """Official public source returned HTTP 403."""


def public_opener(ctx, deadline):
    """Request-local dual-stack fallback; never change global socket settings.

    The observed Windows network publishes a nonresponsive DNS64 IPv6 address.
    Try DNS-provided IPv4 addresses first, retaining IPv6 as a fallback. A shared
    deadline covers address attempts, TLS, body reads and the optional retry.
    """
    def connect(address, timeout, source_address=None, **unused):
        host, port = address
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addresses.sort(key=lambda item: item[0] != socket.AF_INET)
        last_error = None
        for family, socktype, protocol, _, target in addresses:
            ctx.checkpoint()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('공개 요청 전체 시간 제한 초과')
            connection = socket.socket(family, socktype, protocol)
            try:
                connection.settimeout(min(3, remaining))
                if source_address:
                    connection.bind(source_address)
                connection.connect(target)
                connection.settimeout(min(5, max(.01, deadline-time.monotonic())))
                return connection
            except OSError as exc:
                connection.close()
                last_error = exc
        if last_error is not None:
            raise last_error
        raise OSError('공개 호스트 주소 없음: ' + host)

    def factory(tls):
        def create(host, **kwargs):
            cls = http.client.HTTPSConnection if tls else http.client.HTTPConnection
            connection = cls(host, **kwargs)
            connection._create_connection = connect
            return connection
        return create

    class HTTP(urllib.request.HTTPHandler):
        def http_open(self, request):
            return self.do_open(factory(False), request)

    class HTTPS(urllib.request.HTTPSHandler):
        def https_open(self, request):
            return self.do_open(factory(True), request, context=self._context)

    return urllib.request.build_opener(HTTP(), HTTPS())


def fetch(ctx, url, limit=4_000_000):
    url=quote(url,safe=":/?#[]@!$&'()*+,;=%")
    """Anonymous GET. No cookies, credentials or Referer, including images."""
    if urlsplit(url).scheme not in ('http','https'):
        raise CollectionError('공개 HTTP/HTTPS 주소가 아님: '+url)
    deadline = time.monotonic() + 20
    started = time.monotonic()
    ctx.log('공개 요청: ' + url, 'INFO')
    opener = public_opener(ctx, deadline)
    for attempt in range(2):
        ctx.checkpoint()
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('공개 요청 전체 20초 제한 초과')
            request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with opener.open(request, timeout=min(5, remaining)) as response:
                if int(response.headers.get('Content-Length', '0')) > limit:
                    raise CollectionError('응답 크기 초과: ' + url)
                chunks, size = [], 0
                while True:
                    ctx.checkpoint()
                    if time.monotonic() >= deadline:
                        raise TimeoutError('공개 응답 전체 20초 제한 초과')
                    block = response.read1(min(65536, limit + 1 - size))
                    if not block:
                        break
                    chunks.append(block)
                    size += len(block)
                    if size > limit:
                        raise CollectionError('응답 크기 초과: ' + url)
            ctx.checkpoint()
            ctx.log('공개 요청 완료 %.1f초: %s' % (time.monotonic()-started, url), 'INFO')
            return b''.join(chunks)
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                raise AccessDenied('HTTP 403: ' + url) from exc
            if exc.code == 404:
                raise MissingResource('HTTP 404: ' + url) from exc
            if exc.code not in (429, 500, 502, 503, 504) or attempt:
                raise CollectionError('HTTP %s: %s' % (exc.code, url)) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            if attempt:
                raise CollectionError('통신 실패: %s / %s' % (url, exc)) from exc
        for _ in range(5):
            ctx.checkpoint()
            time.sleep(0.1)
    raise CollectionError('요청 실패: ' + url)


def page(ctx, url):
    return BeautifulSoup(fetch(ctx, url, 6_000_000).decode('utf-8-sig'), 'html.parser')


def search(ctx, code):
    links, seen, signatures = {}, set(), set()
    for number in range(1, 101):
        ctx.stage('NC베이직 공개 검색 %s페이지' % number)
        soup = page(ctx, SITE+'/s/srch?'+urlencode(
            {'q':code,'size':100,'page':number,'from':(number-1)*100}))
        counter = soup.select_one('[data-searchresult-total]')
        if not counter or not re.fullmatch(r'[\d,]+',counter.get_text(strip=True)):
            raise CollectionError('검색 건수 없음: 오류/인증/사이트 변경')
        total = int(counter.get_text(strip=True).replace(',',''))
        current = []
        for node in soup.select('a.ui-item__link[href]'):
            ctx.checkpoint()
            parsed = urlsplit(urljoin(SITE,node['href']))
            params = parse_qs(parsed.query)
            if not (parsed.hostname=='elandmall.co.kr' or (parsed.hostname or '').endswith('.elandmall.co.kr')) or parsed.path!='/i/item':
                continue
            if not params.get('itemNo') or not params.get('lowerVendNo'):
                continue
            key = params['itemNo'][0],params['lowerVendNo'][0]
            if key not in current:
                current.append(key)
            # 공식 후보뿐 아니라 전체 판매처 링크를 보존한 뒤 상품 응답으로 우선순위를 확정한다.
            links[key] = SITE+'/i/item?'+urlencode({'itemNo':key[0],'lowerVendNo':key[1]})
        signature = tuple(current)
        if total and (not current or signature in signatures):
            raise CollectionError('검색 페이지 반복/비어 있음: 누락 방지 중단')
        signatures.add(signature)
        seen.update(current)
        if len(seen)>=total:
            official=[u for key,u in links.items() if key[1]==VENDOR_NO]
            others=[u for key,u in links.items() if key[1]!=VENDOR_NO]
            ctx.log('검색 0건: 모든 판매처에서 해당 검색 결과 없음' if not links else '검색 후보: 공식 '+str(len(official))+'개 / 다른 판매처 '+str(len(others))+'개. 실제 품번 확인 후 공식 우선 선택.','INFO')
            return official+others
    raise CollectionError('검색 100페이지 안전 한도 초과: 미완료')


def product(ctx, url, code, diagnostics=None):
    params = parse_qs(urlsplit(url).query)
    soup = page(ctx,url)
    if 'WG_StartWebGate' in str(soup) and 'itemDetailJson' not in str(soup):
        raise CollectionError('이랜드몰 접속 대기실 응답: 상품 없음이 아닙니다. 잠시 후 다시 실행하세요. / '+url)
    for script in soup.find_all('script',src=False):
        text = script.get_text()
        match = re.search(r'const\s+itemDetailJson\s*=\s*',text)
        if not match:
            continue
        try:
            detail = json.JSONDecoder().raw_decode(text[match.end():])[0]['itemDetail']
            main = detail['itemMain']
        except (KeyError,ValueError,TypeError) as exc:
            raise CollectionError('공식 상품 JSON 형식 변경: '+url) from exc
        if str(main.get('lowerVendNo'))!=params.get('lowerVendNo',[''])[0]:
            ctx.log('공식 응답의 판매자번호 불일치 제외: '+url,'WARNING')
            return None
        if str(main.get('brandNo'))!=BRAND_NO or str(main.get('modelNo','')).strip().upper()!=code:
            reason='검색 결과는 있으나 실제 공식 품번/브랜드 불일치: 요청 %s, 실제 %s, 브랜드 %s / %s' % (code, main.get('modelNo'), main.get('brandNo'), url)
            if diagnostics is not None:diagnostics.append(reason)
            ctx.log(reason,'WARNING')
            return None
        params = parse_qs(urlsplit(url).query)
        if str(main.get('itemNo'))!=params['itemNo'][0] or str(main.get('lowerVendNo'))!=params['lowerVendNo'][0]:
            raise CollectionError('조회 상품/판매자와 응답 ID 불일치: '+url)
        if not main.get('itemName'):
            raise CollectionError('필수 상품명 없음: '+url)
        return detail
    raise CollectionError('공식 상품 JSON 없음: '+url)


def options(ctx, main, parent=None):
    params = {'itemNo':main['itemNo'],'lowerVendNo':main['lowerVendNo'],'itemTcode':main['itemTcode']}
    if parent is not None:
        params['itemOptionNoList'] = str(parent)
    try:
        data = json.loads(fetch(ctx,SITE+'/v1/item/option/api?'+urlencode(params)).decode('utf-8-sig'))
        if str(data['resultCode'])!='200':
            raise CollectionError('옵션 API 오류: '+str(data.get('resultMessage')))
        rows = data['data']['itemOption']
        if not isinstance(rows,list):
            raise CollectionError('옵션 목록 형식 변경')
        for row in rows:
            if str(row.get('itemNo'))!=str(main['itemNo']) or str(row.get('lowerVendNo'))!=str(main['lowerVendNo']):
                raise CollectionError('옵션 상품/판매자 ID 불일치')
        return rows
    except (KeyError,ValueError,TypeError) as exc:
        raise CollectionError('공식 옵션 JSON 형식 변경') from exc


def colors(ctx, rows):
    palette, actual = [], []
    for row in rows:
        ctx.checkpoint()
        if str(row.get('itemOptionTcode'))!='10':
            raise CollectionError('확인되지 않은 첫 옵션 유형: 색상 후보 확인 불가')
        label = str(row.get('itemOptionName') or '').strip()
        if not label:
            raise CollectionError('공식 색상 옵션명 누락')
        if re.fullmatch(r'AA\s+대표(?:칼라|컬러|색상)',label,re.I):
            ctx.log('사이트 표시용 대표칼라 옵션 제외: '+label,'INFO')
            continue
        match = re.fullmatch(r'([A-Z0-9]{2})\s+(.+)',label,re.I)
        color = {'color_name':match[2] if match else label,'color_code':match[1] if match else ''}
        if color not in palette:
            palette.append(color)
        actual.append(row)
    if not palette:
        raise CollectionError('실제 색상 후보 없음')
    return palette, actual


def money(value):
    if isinstance(value,bool):
        return None
    text = str(value or '').strip()
    if not re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d+)',text):
        return None
    result = int(text.replace(',',''))
    return result if result>0 else None


def common(values):
    return values[0] if values and all(v is not None and v==values[0] for v in values) else None


def optional_values(ctx, main, actual, record):
    if ctx.enabled('regular_price'):
        ctx.checkpoint()
        record['regular_price'] = money(main.get('orgSellprice'))
        if record['regular_price'] is None:
            ctx.log('정상가 orgSellprice 누락/0/형식 불명확: 빈칸으로 수집 계속','WARNING')
        ctx.checkpoint()
    if ctx.enabled('category'):
        record['category'] = str(main.get('depth4StandardCategoryName') or '').strip() or None
    if not (ctx.enabled('size') or ctx.enabled('price')):
        return
    size_groups, price_values = [], []
    for color in actual:
        ctx.checkpoint()
        children = options(ctx,main,color['itemOptionNo'])
        if any(str(row.get('itemOptionTcode'))!='20' for row in children):
            raise CollectionError('확인되지 않은 색상 하위 사이즈 옵션 유형')
        if ctx.enabled('size'):
            names = list(dict.fromkeys(str(row.get('itemOptionName') or '').strip() for row in children))
            size_groups.append(names if names and all(names) else None)
        if ctx.enabled('price'):
            # The official main sellprice and all actual size/colour sellPrice
            # values must agree before one common manual-mapping price is used.
            price_values.append(money(color.get('sellPrice')))
            price_values.extend(money(row.get('sellPrice')) for row in children)
    if ctx.enabled('size'):
        valid = bool(size_groups) and all(v and set(v)==set(size_groups[0] or []) for v in size_groups)
        record['size'] = ','.join(size_groups[0]) if valid else None
        if not valid:
            ctx.log('색상별 공통 사이즈 미확정: 빈칸','WARNING')
    if ctx.enabled('price'):
        record['price'] = common([money(main.get('sellprice'))]+price_values)
        if record['price'] is None:
            ctx.log('공식 판매가/옵션별 판매가 공통값 미확정: 빈칸','WARNING')


def clean_name(name, code):
    # Remove explicit leading campaign badges, not product qualifiers [키즈].
    while True:
        badge = re.match(r'^\s*(?:\[([^\]]{1,60})\]|【([^】]{1,60})】)\s*',name)
        if not badge or not re.search(r'특가|할인|쿠폰|세일|타임딜|한정딜',next(v for v in badge.groups() if v)):
            break
        name = name[badge.end():]
    # Remove the model first: some sellers put it AFTER the branch suffix.
    for token in ('NC베이직','NCBASIC','NC BASIC',code):
        name = re.sub(r'(?<![A-Za-z0-9])'+re.escape(token)+r'(?![A-Za-z0-9])','',name,flags=re.I)
    name = re.sub(r'\[\s*\]|\(\s*\)','',name)
    # A branch suffix does not have to start with NC/뉴코아: _충장점,
    # _중동점, [평촌점], (뉴코아 부천점), and bare " 충장점" are all retail
    # annotations. Keep product qualifiers such as (주니어) intact.
    branch = r'(?:(?:NC|뉴코아|이천일|이랜드리테일|이랜드몰|모다아울렛)\s*)?[^\s\[\]()_|/\-]{1,35}(?:지점|점)'
    suffixes = (
        r'\s*[_|/\-]\s*'+branch+r'\s*$',
        r'\s*[\[(]\s*[^\[\]()]{1,60}(?:지점|점)\s*[\])]\s*$',
        r'\s+'+branch+r'\s*$',
    )
    while True:
        previous = name
        for pattern in suffixes:
            name = re.sub(pattern,'',name,flags=re.I)
        # A standalone trailing numeric clothing size is not the product name.
        # Keep quantities/length qualifiers such as 2매입, 7부 and (주니어).
        name = re.sub(r'\s+(?:\d{2,3}호?|[\[(]\d{2,3}호?[\])])\s*$','',name)
        if name == previous:
            break
    return re.sub(r'\s+',' ',name).strip(' _-')


def studio_background(image):
    """Uniform perimeter color; no brand logo requirement or color guessing."""
    im=image.convert('RGB').resize((200,268))
    boxes=[(.04,.04,.14,.12),(.86,.04,.96,.12),(.04,.88,.14,.96),(.86,.88,.96,.96)]
    for y in (.20,.46,.72):boxes.extend([(.02,y,.10,y+.08),(.90,y,.98,y+.08)])
    patches=[]
    for x1,y1,x2,y2 in boxes:
        stat=ImageStat.Stat(im.crop((int(x1*im.width),int(y1*im.height),int(x2*im.width),int(y2*im.height))))
        patches.append((stat.mean,max(stat.stddev)))
    best=0
    for center,variance in patches:
        if variance>14:continue
        count=sum(spread<=14 and sum((a-b)**2 for a,b in zip(mean,center))<=35**2 for mean,spread in patches)
        best=max(best,count)
    # Large packshots may overlap the broad inset patches. Confirm the actual
    # outer border independently, requiring matching background on every side.
    border=[]
    for side in range(4):
        for pos in (.20,.46,.72):
            box=((pos,0,pos+.08,.02) if side==0 else
                 (pos,.98,pos+.08,1) if side==1 else
                 (0,pos,.02,pos+.08) if side==2 else (.98,pos,1,pos+.08))
            x1,y1,x2,y2=box
            stat=ImageStat.Stat(im.crop((int(x1*im.width),int(y1*im.height),int(x2*im.width),int(y2*im.height))))
            border.append((side,stat.mean,max(stat.stddev)))
    border_best=0
    border_ok=False
    for _,center,variance in border:
        if variance>14:continue
        matched=[side for side,mean,spread in border
                 if spread<=14 and sum((a-b)**2 for a,b in zip(mean,center))<=35**2]
        border_best=max(border_best,len(matched))
        if len(matched)>=10 and all(matched.count(side)>=2 for side in range(4)):
            border_ok=True
    foreground=ImageStat.Stat(im.crop((30,35,170,233)))
    # Pale brick/tile walls have similar average colors but repeated fine edges.
    # Require genuinely smooth matching background patches, not just matching means.
    fine=image.convert('RGB').resize((400,400));gray=fine.convert('L')
    texture=ImageChops.difference(gray,gray.filter(ImageFilter.GaussianBlur(2)))
    clean=[]
    boxes=[(.02,.05,.10,.15),(.90,.05,.98,.15),(.02,.85,.10,.95),(.90,.85,.98,.95)]
    boxes += [(x,y,x+.08,y+.1) for y in (.20,.45,.70) for x in (.02,.90)]
    for x1,y1,x2,y2 in boxes:
        box=(int(x1*400),int(y1*400),int(x2*400),int(y2*400))
        stat=ImageStat.Stat(fine.crop(box))
        if max(stat.stddev)<=14 and ImageStat.Stat(texture.crop(box)).mean[0]<=1.0:clean.append(stat.mean)
    smooth=max((sum(sum((a-b)**2 for a,b in zip(mean,center))<=35**2 for mean in clean) for center in clean),default=0)
    accepted=(best>=7 or border_ok) and smooth>=5 and max(foreground.stddev)>=6
    return accepted,'배경 패치 %s/10, 외곽 %s/12, 무늬 없는 배경 %s/10(필요5)'%(best,border_best,smooth)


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
    """One PowerShell/OCR engine for a bounded group; retain every image tile."""
    if not pictures:return []
    with tempfile.TemporaryDirectory(prefix='cheek-eland-ocr-') as folder:
        paths=[];owners=[]
        for owner,picture in enumerate(pictures):
            width=min(1600,max(picture.width,1200))
            scaled=picture.convert('RGB').resize((width,round(picture.height*width/picture.width)))
            for y in range(0,scaled.height,2100):
                ctx.checkpoint()
                path=Path(folder)/(str(len(paths))+'.png')
                scaled.crop((0,y,width,min(y+2300,scaled.height))).save(path)
                paths.append(str(path.resolve()));owners.append(owner)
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
                if time.monotonic()>deadline:raise CollectionError('상세 이미지 OCR 검사 시간 초과')
                try:
                    output,error=process.communicate(timeout=.2);break
                except subprocess.TimeoutExpired:pass
            if process.returncode:raise CollectionError('Windows 한국어 OCR 검사 실행 실패')
        finally:
            if process.poll() is None:process.kill();process.communicate()
    try:
        tiles=[json.loads(line) for line in output.splitlines() if line.strip()]
        if len(tiles)!=len(owners):raise ValueError('OCR tile count mismatch')
        results=['' for _ in pictures]
        for owner,tile in zip(owners,tiles):
            if 'error' in tile:results[owner]=CollectionError('OCR 이미지 검사 실패: '+tile['error'])
            elif not isinstance(results[owner],Exception):results[owner]+=tile['text']+'\n'
        return results
    except (ValueError,KeyError,TypeError) as exc:
        raise CollectionError('OCR 결과 형식 확인 실패') from exc


def white_background(image):
    # A corroborating gallery signal only. A seasonal model set or fabric detail
    # may have a complex background; never reject such images for this metric.
    im = image.convert('RGB').resize((120,120))
    count = 0
    for box in ((0,0,15,15),(105,0,120,15),(0,45,12,65),(108,45,120,65),
                (0,90,12,110),(108,90,120,110),(0,105,15,120),(105,105,120,120)):
        stat = ImageStat.Stat(im.crop(box))
        count += min(stat.mean)>=225 and max(stat.stddev)<=18
    return count>=5


class ImageRejected(CollectionError):
    """A decoded asset is not a usable product photograph."""


def image_info(ctx, url, cache, detail=False):
    if urlsplit(url).hostname not in ('item.elandrs.com','img-studio.elandmall.com','item-imghub.eland.co.kr'):
        raise CollectionError('확인되지 않은 이미지 호스트: '+url)
    key=('detail',url) if detail else url
    if key in cache:
        return cache[key]
    raw = fetch(ctx,url,DETAIL_MAX_BYTES if detail else MAX_BYTES)
    try:
        with Image.open(io.BytesIO(raw)) as image:
            fmt,w,h = image.format,image.width,image.height
            if fmt not in ('JPEG','PNG','WEBP') or getattr(image,'is_animated',False):
                raise ImageRejected('정지 JPEG/PNG/WebP가 아닌 이미지: '+url)
            if w*h>(80_000_000 if detail else 40_000_000):
                raise ImageRejected('이미지 해독 픽셀 한도 초과: '+url)
            image.load()
            info = (fmt,w,h,hashlib.sha256(raw).hexdigest(),studio_background(image)[0])
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError) as exc:
        raise ImageRejected('손상 또는 이미지가 아닌 응답: '+url) from exc
    cache[key] = info
    cache[('raw',url)]=raw
    return info


NEGATIVE = re.compile(r'저작권|무단.?사용|배너|배송|교환|반품|쿠폰|copyright|banner|shipping|delivery|refund|care_',re.I)
SELLER_PHOTO = re.compile(r'매장.?촬영|직접.?촬영|셀러.?컷|매장.?컷|seller.?photo|store.?photo',re.I)


def gallery(ctx, main, cache):
    allow_seller = str(main.get('lowerVendNo')) == getattr(ctx, 'eland_vendor_no', None)
    result, white, complex_count = [],0,0
    for item in main.get('itemImage',[]):
        ctx.checkpoint()
        if str(item.get('imageDcode')) not in ('010','030') or not item.get('imagePath'):
            continue
        url = urljoin('https://item.elandrs.com/',item['imagePath'])
        label = ' '.join(str(item.get(k) or '') for k in ('imageName','imageFileName'))+' '+urlsplit(url).path
        if NEGATIVE.search(label) or (not allow_seller and SELLER_PHOTO.search(label)) or re.search(r'사이즈표|실측표|size.?chart|size.?guide|collage|콜라주',label,re.I):
            ctx.log('공통 안내/명시적 셀러 촬영/표 이미지 제외: '+url,'WARNING')
            continue
        try:
            fmt,w,h,digest,plain = image_info(ctx,url,cache)
        except MissingResource as exc:
            ctx.log('갤러리 원본 404 제외: '+str(exc),'WARNING')
            continue
        except ImageRejected as exc:
            ctx.log('사용할 수 없는 갤러리 파일 제외: '+str(exc),'WARNING')
            continue
        if min(w,h)<500 or max(w,h)/min(w,h)>1.8:
            ctx.log('개별 사진 픽셀/비율 기준 제외: %sx%s / %s'%(w,h,url),'WARNING')
            continue
        if str(main['lowerVendNo']) != VENDOR_NO and not allow_seller and not plain:
            ctx.log('비균일 배경 판매처 사진 제외: '+url,'INFO');continue
        white += bool(plain)
        complex_count += not plain
        result.append((url,digest))
    if complex_count:
        ctx.log('갤러리 배경 보조 검사: 흰 배경 %s장, 장면형/복잡 배경 %s장. 첫 사진만으로 탈락시키지 않고 본사 장면형·디테일 컷 유지. 색상 매핑 시 확인하세요.'%(white,complex_count),'INFO' if white else 'WARNING')
    return result


def detail_images(ctx, detail, code, cache, fallback_images=()):
    desc = detail.get('itemDesc') or {}
    markup = desc.get('itemDescdocumentCon') or ''
    if not markup.strip():
        ctx.log('공식 상품 본문 없음: 상세 빈칸으로 계속','WARNING')
        return []
    fragment = BeautifulSoup(html.unescape(markup),'html.parser')
    # 공통 행사/쿠폰 itemAnnounceList는 수집하지 않는다. 본문에 같은 URL이
    # 중복 삽입되어도 제외하며, 안내 이미지 자체를 요청하지 않는다.
    announce_urls=set()
    for notice in desc.get('itemAnnounceList') or []:
        note=BeautifulSoup(html.unescape(notice.get('itemAnnounceCon') or ''),'html.parser')
        announce_urls.update(urljoin(SITE,n.get('src') or n.get('data-src') or '') for n in note.find_all('img'))
    result = []; body_available=False; body_unavailable=False
    for image in fragment.find_all('img'):
        ctx.checkpoint()
        url = quote(urljoin(SITE,image.get('data-src') or image.get('src') or ''),safe=":/?#[]@!$&'()*+,;=%")
        if url in announce_urls:
            ctx.log('공통 행사/쿠폰 영역 이미지 제외 (요청 안 함): '+url,'INFO')
            continue
        if not url or url.startswith('data:'):
            continue
        parsed = urlsplit(url)
        name = parsed.path.rsplit('/',1)[-1]
        context = name+' '+str(image.get('alt') or '')+' '+str(image.get('title') or '')
        if NEGATIVE.search(context) or (str((detail.get('itemMain') or {}).get('lowerVendNo')) != getattr(ctx, 'eland_vendor_no', None) and SELLER_PHOTO.search(context)):
            ctx.log('공통 배너/저작권/셀러 안내 제외 (요청 안 함): '+url,'INFO')
            continue
        studio = parsed.hostname=='img-studio.elandmall.com' and parsed.path.startswith('/Winstudio/')
        cdn = parsed.hostname=='item.elandrs.com' and parsed.path.startswith('/r/image/item/') or parsed.hostname=='item-imghub.eland.co.kr'
        # The verified official body also uses UI-SIZE.jpg and other shared
        # product/size filenames. Filename prefixes do not establish image role.
        if not (studio or cdn):
            raise CollectionError('상품 본문/공통 안내 구분 미확인 이미지: '+url)
        # Observed official HTTPS endpoint serves the original HTTP-authored URL.
        if parsed.scheme=='http':
            url = 'https:'+url[5:]
        is_size=bool(re.search(r'size|사이즈',name,re.I))
        try:
            image_info(ctx,url,cache,detail=True)
        except (MissingResource,AccessDenied) as exc:
            body_unavailable=body_unavailable or not is_size
            ctx.log('공식 상세 원본 접근 불가(403/404) 제외: '+str(exc),'WARNING')
            continue
        if not studio or str((detail.get('itemMain') or {}).get('lowerVendNo',VENDOR_NO))!=VENDOR_NO:
            raw=cache.get(('raw',url))
            if raw:
                with Image.open(io.BytesIO(raw)) as pic:texts=ocr_many(ctx,[pic.copy()])
                message=texts[0]
                if isinstance(message,Exception) or re.search(r'배송안내|배송관련|교환반품|교환및반품|반품안내|매장안내|판매자안내|쿠폰|구매전필독|고객센터',re.sub(r'\s+','',str(message)),re.I):
                    ctx.log('판매자/배송 안내가 포함된 상세 이미지 제외: '+url,'INFO');continue
        body_available=body_available or not is_size
        if url not in result:
            result.append(url)
    if body_unavailable and not body_available:
        if not fallback_images:raise CollectionError('공식 본문 접근 불가 및 대체할 검증 상품컷 없음')
        ctx.log('공식 본문 접근 불가: 검증된 상품컷 전체와 남아 있는 원본 사이즈 이미지로 상세 구성','WARNING')
        result=list(dict.fromkeys(list(fallback_images)+result))
    if not result:
        raise CollectionError('본문이 있지만 허용된 상품 이미지 파싱 결과 없음')
    return result


def crawl(ctx):
    code = str(ctx.product_code).strip().upper()
    ctx.log('NC베이직 스튜디오컷 실행 버전: '+REVISION,'INFO')
    if not re.fullmatch(r'[A-Z0-9]+(?:-[A-Z0-9]+)*',code):
        ctx.fail_item('색상코드 없는 기본 품번 형식을 확인하세요')
        raise CollectionError('잘못된 입력 품번')
    if not(ctx.enabled('main_image') or ctx.enabled('additional_images')):
        ctx.fail_item('수동 매핑은 대표/추가이미지 중 하나 이상 필요')
        raise CollectionError('사진 수집 미선택')
    try:
        links = search(ctx,code)
    except CollectionError as exc:
        ctx.fail_item(str(exc));raise
    products,errors,cache = [],[],{}
    diagnostics=[]
    detail_source=None
    official_matched=False;fallback_logged=False;matched=0;rejected_studio=0
    links=sorted(links,key=lambda u:parse_qs(urlsplit(u).query).get('lowerVendNo')!=[VENDOR_NO])
    for link in links:
        ctx.checkpoint()
        is_official=parse_qs(urlsplit(link).query).get('lowerVendNo')==[VENDOR_NO]
        if official_matched and not is_official:break
        if not is_official and not fallback_logged:
            ctx.log('일치하는 공식판매자 상품 없음: 다른 판매처 전체 스튜디오컷 수집을 진행합니다.','INFO');fallback_logged=True
        try:
            ctx.stage('공식 브랜드·품번 확인: '+link)
            data = product(ctx,link,code,diagnostics=diagnostics)
            if data is None:
                continue
            main = data['itemMain']
            matched+=1
            if str(main['lowerVendNo'])==VENDOR_NO:official_matched=True
            if str(main['lowerVendNo']) not in (VENDOR_NO, getattr(ctx, 'eland_vendor_no', None)):
                primary=next((i for i in main.get('itemImage',[]) if str(i.get('imageDcode'))=='010' and i.get('imagePath')),None)
                if not primary:raise CollectionError('대표 이미지 주소 없음: '+link)
                info=image_info(ctx,urljoin('https://item.elandrs.com/',primary['imagePath']),cache)
                if not info[4]:
                    rejected_studio+=1
                    ctx.log('스튜디오컷 아닌 판매처 상품 제외: '+link,'INFO');continue
            name = clean_name(main['itemName'],code)
            if not name:
                raise CollectionError('정리 후 필수 상품명 없음')
            palette,actual = colors(ctx,options(ctx,main))
            record = {'product_code':code,'product_name':name,'product_url':link,'원본 상품명':main['itemName'],'판매자번호':str(main['lowerVendNo'])}
            optional_values(ctx,main,actual,record)
            photos = gallery(ctx,main,cache)
            if not photos:
                raise CollectionError('유효 개별 상품 사진 0장: '+link)
            body = detail_images(ctx,data,code,cache,fallback_images=[url for url,digest in photos]) if ctx.enabled('detail_page') and detail_source is None else []
            if body:detail_source=link
            products.append((record,palette,photos,body))
            if str(main['lowerVendNo'])==VENDOR_NO:break
        except (CollectionError,KeyError,UnicodeError) as exc:
            message = link+' / '+str(exc)
            ctx.fail_item(message);errors.append(message)
    if not products:
        if diagnostics:message=' / '.join(dict.fromkeys(diagnostics))
        elif errors:message='검색 상품 처리 실패: '+code
        elif matched and rejected_studio:message='스튜디오컷 조건 통과 상품 없음: '+code+' / 정확한 품번 '+str(matched)+'개 중 비스튜디오 '+str(rejected_studio)+'개 제외'
        elif links:message='검색 결과가 있으나 지정 브랜드/품번 검증 불일치: '+code
        else:message='이랜드몰 품번 검색 0건(판매처 전체): '+code
        ctx.fail_item(message)
        raise CollectionError(message+(' / '+'; '.join(errors) if errors else ''))
    palette,photos,bodies,digests = [],[],[],set()
    for record,colors_list,images,body in products:
        for color in colors_list:
            if color not in palette:
                palette.append(color)
        for url,digest in images:
            ctx.checkpoint()
            if digest not in digests:
                digests.add(digest);photos.append((url,record['product_url']))
        for url in body:
            if url not in bodies:
                bodies.append(url)
    record = {'product_code':code,'product_name':products[0][0]['product_name'],'원본 상품명':'\n'.join(dict.fromkeys(p[0]['원본 상품명'] for p in products)),'판매자번호':','.join(dict.fromkeys(p[0]['판매자번호'] for p in products))}
    for field in ('size','price','regular_price','category'):
        if ctx.enabled(field):
            record[field] = common([p[0].get(field) for p in products])
            if record[field] is None:
                ctx.log(field+' 공통값 미확정: 빈칸으로 수집 계속','WARNING')
    if ctx.enabled('detail_page'):
        markup = ''.join('<img src="%s" alt="상품 상세" style="max-width:100%%;height:auto">'%html.escape(u,quote=True) for u in bodies)
        if len(markup)>32767:
            ctx.fail_item('공통 상세 HTML Excel 셀 한도 초과')
            raise CollectionError('공통 상세 HTML Excel 셀 한도 초과')
        record['detail_page'] = markup
    for url,link in photos:
        ctx.checkpoint()
        ctx.emit_unmapped(dict(record,product_url=detail_source or products[0][0]['product_url']),palette,url,shared_detail_html=record.get('detail_page',''))
    if errors:
        raise CollectionError('일부 링크 실패. 성공 후보 보존, 입력 행 미완료: '+'; '.join(errors))
    ctx.log('%s: %s개 링크, %s개 색상, %s장 사진 수집'%(code,len(products),len(palette),len(photos)),'SUCCESS')
