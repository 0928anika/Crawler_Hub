PORTAL_API_VERSION = 1

from crawler_rules import check_public_image
from regular_price import collect_regular_price, merge_regular_prices

import hashlib
import base64
import subprocess
import tempfile
import time
from pathlib import Path
import html
import io
import json
import re
import http.client
import socket
from urllib.error import HTTPError, URLError
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, parse_qs, urlencode, urljoin, urlsplit, unquote
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image, ImageStat, ImageChops, ImageFilter, UnidentifiedImageError

SITE = 'https://www.elandmall.co.kr'
VENDOR = 'CN003556'
BRAND_NO = '1690000196'
POLICY = {'checked': '2026-11-05', 'source': 'https://marketplace.coupang.com/mba/listing',
          'route': 'WING 웹/엑셀', 'min_side': 500, 'max_bytes': 10000000,
          'formats': ('JPEG', 'PNG', 'WEBP'), 'max_aspect': 1.8,
          'note': '정지 WebP와 비율 1.8은 프로젝트 정책. 등록 승인 보장은 아님.'}
REVISION = '2026-12-21-datum-eland-studio-1'
# 실제 조사: 데이텀 DATJ25WE2 / DAJW24TY3 / DATJ24TG1 공개 검색·상품·옵션.
# 공식 판매자 우선. 공식이 없을 때만 전체 판매자의 스튜디오컷을 검사한다.
# 실제 Hub 화면, 최종 Excel, WING 업로드는 별도 검증 대상이다.


class CrawlError(Exception):
    """현재 입력 행의 수집 오류."""


def public_connection(ctx,deadline,address,timeout=None,source_address=None,**unused):
    # Request-local dual-stack fallback, as used by the other Eland adapters.
    # Do not replace socket.create_connection or change Windows DNS settings.
    host,port=address
    addresses=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    addresses.sort(key=lambda entry:entry[0]!=socket.AF_INET)
    last_error=None
    for family,socktype,protocol,_,target in addresses:
        ctx.checkpoint();remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('공개 요청 전체 시간 제한 초과')
        connection=socket.socket(family,socktype,protocol)
        try:
            connection.settimeout(min(3,remaining))
            if source_address:connection.bind(source_address)
            connection.connect(target)
            connection.settimeout(min(15,max(.01,deadline-time.monotonic())))
            return connection
        except OSError as exc:
            connection.close();last_error=exc
    if last_error is not None:raise last_error
    raise OSError('공개 호스트 주소 없음: '+host)


def public_opener(ctx,deadline):
    def factory(tls):
        def create(host,**kwargs):
            cls=http.client.HTTPSConnection if tls else http.client.HTTPConnection
            connection=cls(host,**kwargs)
            connection._create_connection=lambda *args,**kw:public_connection(ctx,deadline,*args,**kw)
            return connection
        return create
    from urllib.request import HTTPHandler,HTTPSHandler
    class HTTP(HTTPHandler):
        def http_open(self,request):return self.do_open(factory(False),request)
    class HTTPS(HTTPSHandler):
        def https_open(self,request):return self.do_open(factory(True),request,context=self._context)
    return build_opener(HTTP(),HTTPS())


def fetch(ctx, url, limit=6000000):
    if urlsplit(url).scheme not in ('http', 'https'):
        raise CrawlError('HTTP 이미지/페이지 주소가 아님: ' + url)
    deadline=time.monotonic()+60
    opener=public_opener(ctx,deadline)
    for attempt in range(3):
        ctx.checkpoint()
        failure = None
        try:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('공개 요청 전체 60초 제한 초과')
            with opener.open(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=min(20,remaining)) as r:
                final = r.geturl()
                content_type = r.headers.get('Content-Type', '')
                chunks=[];size=0
                while True:
                    ctx.checkpoint()
                    if time.monotonic()>=deadline:raise TimeoutError('공개 응답 전체 60초 제한 초과')
                    block=r.read1(min(65536,limit+1-size))
                    if not block:break
                    chunks.append(block);size+=len(block)
                    if size>limit:raise CrawlError('응답 용량 초과: '+url)
                return b''.join(chunks), final, content_type
        except HTTPError as e:
            failure = f'HTTP {e.code}: {url}'
            if e.code in (400, 401, 403, 404, 410, 429):
                raise CrawlError(failure) from e
        except (URLError, OSError, TimeoutError) as e:
            failure = f'통신 오류: {url}: {e}'
        finally:
            ctx.checkpoint()
        if attempt == 2:
            raise CrawlError(failure)
        ctx.log(f'{attempt + 1}/2 재시도: ' + failure, 'WARNING')
    raise CrawlError('요청 실패: ' + url)


def page(ctx, url):
    data, final, _ = fetch(ctx, url)
    if urlsplit(final).hostname != 'www.elandmall.co.kr':
        raise CrawlError('지정 쇼핑몰 밖으로 이동: ' + final)
    return BeautifulSoup(data.decode('utf-8-sig'), 'html.parser'), final


def search(ctx, code):
    links, seen, signatures = [], set(), set()
    page_no = 1
    while page_no <= 30:
        ctx.stage(f'이랜드몰 품번 검색 {page_no}페이지')
        soup, _ = page(ctx, SITE + '/s/srch?' + urlencode(
            {'q': code, 'size': 100, 'page': page_no, 'from': (page_no - 1) * 100}))
        total_tag = soup.select_one('[data-searchresult-total]')
        if total_tag is None or not re.fullmatch(r'[\d,]+', total_tag.get_text(strip=True)):
            raise CrawlError('검색 결과 건수 없음: 오류/인증 화면 또는 사이트 변경')
        total = int(total_tag.get_text(strip=True).replace(',', ''))
        current = []
        for a in soup.select('a.ui-item__link[href]'):
            u = urljoin(SITE, a['href'])
            p = urlsplit(u)
            q = parse_qs(p.query)
            if p.hostname != 'www.elandmall.co.kr' or p.path != '/i/item' or not q.get('itemNo'):
                continue
            key = (q['itemNo'][0], q.get('lowerVendNo', [''])[0])
            if key not in current:
                current.append(key)
                links.append(u)
        signature = tuple(current)
        if total and (not current or signature in signatures):
            raise CrawlError('검색 페이지가 반복되거나 비어 있음: 누락 방지를 위해 중단')
        signatures.add(signature)
        seen.update(current)
        if len(seen) >= total:
            return links
        page_no += 1
    raise CrawlError('검색 30페이지 초과')


class ProductDataMissing(CrawlError):
    """Successful HTML response temporarily omitted itemDetailJson."""


def product_once(ctx, url, code):
    soup, final = page(ctx, url)
    for script in soup.find_all('script', src=False):
        value = script.string or script.get_text()
        m = re.search(r'const\s+itemDetailJson\s*=\s*', value)
        if not m:
            continue
        try:
            d = json.JSONDecoder().raw_decode(value[m.end():])[0]['itemDetail']
            main = d['itemMain']
        except (ValueError, KeyError, TypeError) as e:
            raise CrawlError('상품 JSON 파싱 실패: ' + url) from e
        expected_vendor=parse_qs(urlsplit(url).query).get('lowerVendNo',[''])[0]
        if str(main.get('lowerVendNo')) != expected_vendor:
            ctx.log('다른 판매자 제외: ' + final, 'INFO')
            return None
        if str(main.get('brandNo')) != BRAND_NO:
            ctx.log('다른 브랜드 제외: '+str(main.get('brandNo')), 'INFO')
            return None
        model = str(main.get('modelNo') or '').strip().upper()
        if not model or (code and model != code):
            ctx.log('다른 공식 품번 제외: ' + str(main.get('modelNo')) + ': ' + final, 'INFO')
            return None
        if str(main.get('itemNo')) != parse_qs(urlsplit(url).query).get('itemNo', [''])[0]:
            raise CrawlError('조회 상품 ID와 응답 상품 ID 불일치')
        if not main.get('itemName'):
            raise CrawlError('상품명 누락: ' + final)
        clean_name(main['itemName'], model)
        ctx.log('품번/판매자 확인: ' + final, 'SUCCESS')
        return d, final
    raise ProductDataMissing('공식 상품 JSON 없음: ' + url)


def product(ctx, url, code):
    # The official page intermittently omits its JSON even while the item exists.
    # Retry this precise failure; malformed data and identity errors stay strict.
    for attempt in range(3):
        ctx.checkpoint()
        try:
            return product_once(ctx, url, code)
        except ProductDataMissing:
            if attempt == 2:
                raise
            ctx.log('상품 JSON 일시 누락: 공식 상세 재조회 '+str(attempt+1)+'/2 / '+url, 'WARNING')
        finally:
            ctx.checkpoint()


def select_products(ctx, links, code):
    """Verify full identity before applying the seller tier, including fuzzy search hits."""
    official = [u for u in links if parse_qs(urlsplit(u).query).get('lowerVendNo') == [VENDOR]]
    for url in official:
        # A failed request must not silently authorize fallback to a different seller.
        found = product(ctx, url, code)
        if found:
            ctx.log('공식 판매자 상품 확인 · 타 판매자 제외', 'INFO')
            return [found]
    selected, errors = [], []
    for url in links:
        if url in official:
            continue
        try:
            found = product(ctx, url, code)
            if found:
                selected.append(found)
        except CrawlError as exc:
            errors.append(str(exc))
    if errors and not selected:
        raise CrawlError(' / '.join(errors))
    for error in errors:
        ctx.log('일부 판매자 상품 조회 실패 · ' + error, 'WARNING')
    return selected


def resolve(ctx):
    query = ctx.product_code.strip()
    direct = None
    if query.lower().startswith(('https://', 'http://')):
        p = urlsplit(html.unescape(query))
        fields = parse_qs(p.query)
        number = fields.get('itemNo', [''])[0]
        vendor = fields.get('lowerVendNo', [''])[0].upper()
        if (p.hostname not in ('www.elandmall.co.kr', 'elandmall.co.kr', 'm.elandmall.co.kr')
                or p.path != '/i/item' or not number.isdigit() or not re.fullmatch('[A-Z0-9]+', vendor)):
            raise CrawlError('상품번호와 판매자번호가 포함된 이랜드몰 상품 링크를 입력해주세요.')
        direct = SITE + '/i/item?' + urlencode(dict(itemNo=number, lowerVendNo=vendor))
        result = product(ctx, direct, '')
        if not result:
            raise CrawlError('데이텀 상품 또는 판매자번호를 확인해주세요.')
        query = result[0]['itemMain']['modelNo']
        if vendor == VENDOR:
            return query.strip().upper(), [result]
    code = query.strip().upper()
    links = search(ctx, code)
    if direct and direct not in links:
        links.append(direct)
    if not links:
        raise CrawlError('이랜드몰 검색 결과 0건 · ' + code)
    selected = select_products(ctx, links, code)
    if not selected:
        raise CrawlError('검색 결과 중 데이텀 브랜드와 품번이 일치하는 상품 없음 · ' + code)
    return code, selected


def background_exempt(ctx, main):
    vendor = str(main.get('lowerVendNo') or '')
    return bool(vendor and vendor in (VENDOR, getattr(ctx, 'eland_vendor_no', None)))


def options(ctx, main, selected=None):
    params = {'itemNo': main['itemNo'], 'lowerVendNo': main['lowerVendNo'], 'itemTcode': main['itemTcode']}
    if selected is not None:
        params['itemOptionNoList'] = str(selected)
    raw, final, _ = fetch(ctx, SITE + '/v1/item/option/api?' + urlencode(params))
    if urlsplit(final).hostname != 'www.elandmall.co.kr':
        raise CrawlError('옵션 API가 다른 호스트로 이동')
    try:
        data = json.loads(raw)
        if str(data['resultCode']) != '200':
            raise CrawlError('옵션 API 오류: ' + str(data.get('resultMessage')))
        rows = data['data']['itemOption']
        if not isinstance(rows, list) or not rows:
            raise CrawlError('공식 옵션 후보 없음')
        if any(str(o.get('lowerVendNo')) != str(main['lowerVendNo']) or str(o.get('itemNo')) != str(main['itemNo']) for o in rows):
            raise CrawlError('옵션 판매자/상품 ID 불일치')
        return rows
    except (ValueError, KeyError, TypeError) as e:
        raise CrawlError('옵션 JSON 구조 변경') from e



def display_color(row):
    return bool(re.fullmatch(r'AA\s+대표(?:칼라|컬러|색상)',str(row.get('itemOptionName') or '').strip(),re.I))

def color_rows(rows):
    result = []
    for o in rows:
        if display_color(o):continue
        if str(o.get('itemOptionTcode')) not in ('10','99'):
            raise CrawlError('첫 옵션이 색상인 상품만 지원: 사이트 옵션 구조 확인 필요')
        label = str(o.get('itemOptionName') or '').strip()
        if not label:
            raise CrawlError('공식 색상명 누락')
        # 공식 옵션의 00 WHITE 형식. DB의 itemOptionNo는 색상코드로 쓰지 않는다.
        m = re.fullmatch(r'(?:\(([A-Z0-9]{2})\)\s*|([A-Z0-9]{2})\s+)(.+)', label)
        result.append({'color_name': m[3] if m else label, 'color_code': (m[1] or m[2]) if m else ''})
    if not result:raise CrawlError('실제 색상 옵션 없음: 표시용 대표색상 제외')
    return result


def clean_name(name, code):
    name=re.sub(r'\[(?:이랜드위크|아우터위크|특가|한정특가|세일|쿠폰)[^\]]*\]','',name,flags=re.I)
    for token in ('데이텀', 'DATUM', code):
        name = re.sub(r'(?<![A-Za-z0-9])' + re.escape(token) + r'(?![A-Za-z0-9])', '', name, flags=re.I)
    name=re.sub(r'(?:NC|뉴코아|이랜드리테일)\s*[가-힣0-9]{1,15}(?:지점|점)','',name,flags=re.I)
    name=re.sub(r'[_|/]\s*[^\s\[\]()_|/]{1,20}(?:지점|점)\s*$','',name)
    name = re.sub(r'\[\s*\]|\(\s*\)', '', name)
    name = re.sub(r'\s+', ' ', name).strip(' _-')
    if not name:
        raise CrawlError('정리 후 실제 상품명이 없음')
    return name


def image_key(url):
    p = urlsplit(html.unescape(url))
    return (p.hostname or '').lower(), p.path.lower()


def content_signal(im):
    # OCR/의미 인식이 아닌 보수적 보조 검사. 작은 글자 성분이 지배적인
    # 라벨/고시와 전폭 흰 구분선으로 분리된 합성 사진을 제외한다.
    im = im.convert('RGB')
    im.thumbnail((480, 480))
    w, h = im.size
    px = list(im.getdata())
    dark = {i for i, rgb in enumerate(px) if max(rgb) < 170}
    total_dark = len(dark)
    small_count = small_area = 0
    while dark:
        start = dark.pop()
        stack, area = [start], 0
        x0 = x1 = start % w
        y0 = y1 = start // w
        while stack:
            i = stack.pop()
            x, y = i % w, i // w
            area += 1
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for nx, ny in ((x-1, y), (x+1, y), (x, y-1), (x, y+1)):
                j = ny * w + nx
                if 0 <= nx < w and 0 <= ny < h and j in dark:
                    dark.remove(j)
                    stack.append(j)
        if 2 <= area <= 120 and x1-x0 < 32 and y1-y0 < 20:
            small_count += 1
            small_area += area
    if small_count >= 150 and 0 < total_dark < w*h*.16 and small_area > total_dark*.35:
        return '작은 글자 성분이 지배적인 라벨/고시/측정 안내 의심'
    # 밝은 배경 전체가 아닌 내부 구분선 양쪽에 독립 사진 영역이 있는지 확인.
    gray = im.convert('L')
    gray.thumbnail((120, 120))
    for g in (gray, gray.transpose(Image.Transpose.ROTATE_90)):
        a, b = g.size
        values = list(g.getdata())
        for y in range(b//3, b*2//3):
            if sum(v >= 252 for v in values[y*a:(y+1)*a]) < a*.99:
                continue
            upper, lower = values[max(0,y-b//4)*a:y*a], values[(y+1)*a:min(b,y+b//4)*a]
            if upper and lower and sum(v < 220 for v in upper)/len(upper) > .18 and sum(v < 220 for v in lower)/len(lower) > .18:
                return '전폭 흰 구분선 양쪽에 독립 사진 영역: 콜라주 의심'
    return ''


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


def image_info(ctx, url, cache):
    if url in cache:
        return cache[url]
    try:
        data, final, content_type = fetch(ctx, url, POLICY['max_bytes'])
        with Image.open(io.BytesIO(data)) as im:
            fmt, w, h = im.format, im.width, im.height
            animated = getattr(im, 'is_animated', False)
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            signal = content_signal(im)
            plain = studio_background(im)[0]
        ctx.log(f'이미지 {fmt} {w}x{h}, {len(data)}bytes, animated={animated}, HTTP={content_type}: {url}', 'INFO')
        info = (fmt, w, h, animated, hashlib.sha256(data).hexdigest(), signal, plain)
    except (CrawlError, UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as e:
        ctx.log(f'이미지 제외: {url}: {e}', 'WARNING')
        info = None
    cache[url] = info
    return info



BANNER = re.compile(r'banner|shipping|delivery|refund|coupon|copyright|notice|매장안내|배송|교환|반품|쿠폰|저작권|고객센터|문의사항|상담시간|구매전|구매안내|매장전경', re.I)


def gallery(ctx, main, cache, *, first_only=False):
    # Both photo code pairs are present on Datum. A model background on the
    # front image does not disqualify the plain product shots further down.
    exempt = background_exempt(ctx, main)
    urls = []
    for item in main.get('itemImage', []):
        if item.get('imageDcode') not in ('010', '030', '150', '170') or not item.get('imagePath'):
            continue
        url = urljoin('https://item.elandrs.com/', item['imagePath'])
        label = ' '.join(str(item.get(k) or '') for k in ('imageName', 'imageFileName'))
        label += ' ' + unquote(urlsplit(url).path)
        if BANNER.search(label) or re.search(
                r'배너|콜라주|사이즈|측정|고시|스와치|로고|collage|measurement|size.?chart|size.?guide|care_', label, re.I):
            continue
        if url not in urls:
            urls.append(url)

    def accepted(url):
        info = image_info(ctx, url, cache)
        if not info:
            return None
        fmt, w, h, animated, digest, signal, plain = info
        if signal or (not exempt and not plain):
            return None
        if (fmt not in POLICY['formats'] or animated or min(w, h) < POLICY['min_side']
                or max(w, h) / min(w, h) > POLICY['max_aspect']):
            return None
        return url, digest

    if first_only:
        for url in urls:
            photo = accepted(url)
            if photo:
                return [photo]
        return []
    with ThreadPoolExecutor(max_workers=3) as pool:
        return [photo for photo in pool.map(accepted, urls) if photo]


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
    with tempfile.TemporaryDirectory(prefix='datum-eland-ocr-') as folder:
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
                if time.monotonic()>deadline:raise CrawlError('상세 이미지 OCR 검사 시간 초과')
                try:
                    output,error=process.communicate(timeout=.2);break
                except subprocess.TimeoutExpired:pass
            if process.returncode:raise CrawlError('Windows 한국어 OCR 검사 실행 실패')
        finally:
            if process.poll() is None:process.kill();process.communicate()
    try:
        tiles=[json.loads(line) for line in output.splitlines() if line.strip()]
        if len(tiles)!=len(owners):raise ValueError('OCR tile count mismatch')
        results=['' for _ in pictures]
        for owner,tile in zip(owners,tiles):
            if 'error' in tile:results[owner]=CrawlError('OCR 이미지 검사 실패: '+tile['error'])
            elif not isinstance(results[owner],Exception):results[owner]+=tile['text']+'\n'
        return results
    except (ValueError,KeyError,TypeError) as exc:
        raise CrawlError('OCR 결과 형식 확인 실패') from exc


def detail_image(ctx,url):
    raw,_,_=fetch(ctx,url,64*1024*1024)
    with Image.open(io.BytesIO(raw)) as image:
        if image.format not in POLICY['formats'] or getattr(image,'is_animated',False):raise CrawlError('정지 상세 이미지 아님')
        if image.width*image.height>80_000_000:raise CrawlError('상세 이미지 픽셀 한도 초과')
        image.load()
        return image.copy()


def original_detail(url, code):
    p = urlsplit(url)
    filename = unquote(p.path.rsplit('/', 1)[-1])
    return (p.hostname == 'img-studio.elandmall.com' and p.path.startswith('/Winstudio/')
            and re.fullmatch('(?:' + re.escape(code) + r'(?:[_-][\w-]+)?|WO-SIZE|DA[\w-]*SIZE[\w-]*)\.(?:jpe?g|png|webp)', filename, re.I))


def detail_sources(ctx, data, code):
    desc = data.get('itemDesc') or {}
    announced = set()
    for notice in desc.get('itemAnnounceList') or []:
        doc = BeautifulSoup(html.unescape(notice.get('itemAnnounceCon') or ''), 'html.parser')
        announced.update(image_key(urljoin(SITE, n['src'])) for n in doc.select('img[src]'))
    doc = BeautifulSoup(html.unescape(desc.get('itemDescdocumentCon') or ''), 'html.parser')
    sources = {}
    for node in doc.select('img'):
        raw = node.get('ec-data-src') or node.get('data-src') or node.get('src') or ''
        if not raw or raw.startswith('data:'):
            continue
        url = urljoin(SITE, raw.strip())
        p = urlsplit(url)
        label = ' '.join((unquote(p.path), node.get('alt', ''), node.get('title', '')))
        if (p.scheme not in ('https', 'http') or image_key(url) in announced
                or BANNER.search(label) or re.search('리뷰|후기요약|review|배너', label, re.I)):
            continue
        url = quote('https:' + url[len(p.scheme) + 1:], safe=":/?&=%+_.~,-")
        if original_detail(url, code):
            sources[url] = 'size' if 'SIZE' in p.path.upper() else 'original'
        elif p.hostname == 'image.queenit.kr' and p.path.startswith('/resized/product/asset/'):
            # Official pages embed their actual product photos, measurement and
            # disclosure sheets here. Preserve the source URL, including its query.
            sources[url] = 'asset' if data['itemMain']['lowerVendNo'] == VENDOR else 'inspect'
        elif p.hostname in ('item.elandrs.com', 'item-imghub.eland.co.kr', 'shop-phinf.pstatic.net',
                            'storage010.daousync.com', 'img-studio.elandmall.com'):
            sources[url] = 'inspect'
    return sources


def detail(ctx, data, code):
    sources = detail_sources(ctx, data, code)
    exempt = background_exempt(ctx, data['itemMain'])
    accepted = set()
    pending = []
    for url, role in sources.items():
        if role == 'asset':
            accepted.add(url)
        elif role == 'inspect':
            pending.append(url)
        else:
            try:
                detail_image(ctx, url)
                accepted.add(url)
            except (CrawlError, OSError, Image.DecompressionBombError) as exc:
                ctx.log('상세 원본 조회 실패 · ' + str(exc), 'WARNING')

    def load(url):
        try:
            return detail_image(ctx, url)
        except (CrawlError, OSError, Image.DecompressionBombError) as exc:
            ctx.log('상세 이미지 제외 · ' + str(exc), 'WARNING')
            return None

    # Keep mixed product sheets with fit guides and reviews, but exclude standalone notices.
    for offset in range(0, len(pending), 4):
        urls = pending[offset:offset + 4]
        with ThreadPoolExecutor(max_workers=2) as pool:
            batch = [(u, im) for u, im in zip(urls, pool.map(load, urls)) if im is not None]
        if not batch:
            continue
        try:
            texts = ocr_many(ctx, [image for _, image in batch])
        except (CrawlError, OSError, subprocess.SubprocessError) as exc:
            ctx.log('상세 안내문 검사 실패 · ' + str(exc), 'WARNING')
            continue
        for (url, image), text in zip(batch, texts):
            if isinstance(text, Exception):
                continue
            words = re.sub(r'\s+', '', text)
            sheet = bool(re.search('실측|사이즈|체형|혼용률|FITGUIDE|PRODUCTINFO|FABRICGUIDE|SIZEGUIDE', words, re.I))
            if BANNER.search(words) or (not sheet and re.search('리뷰|후기요약|review', words, re.I)):
                ctx.log('안내 배너 제외 · ' + url, 'INFO')
                continue
            if not exempt and not sheet and image.height <= 1.8 * image.width and not studio_background(image)[0]:
                continue
            accepted.add(url)
    if not any(sources[url] != 'size' for url in accepted):
        return ''
    return detail_html([url for url in sources if url in accepted])


def detail_html(urls):
    tags = ''.join('<img src="' + html.escape(url, quote=True) + '" alt="상품 상세" '
                   'style="display:block;width:100%;height:auto;margin:0 auto" loading="lazy">' for url in urls)
    return '<div style="width:100%;max-width:860px;margin:0 auto;text-align:center">' + tags + '</div>' if tags else ''


def spans(projection, threshold, gap, minimum):
    start = last = None
    for index, value in enumerate(projection):
        if value < threshold:
            continue
        if last is not None and index - last > gap:
            if last + 1 - start >= minimum:
                yield start, last + 1
            start = None
        if start is None:
            start = index
        last = index
    if start is not None and last + 1 - start >= minimum:
        yield start, last + 1


def lineup_boxes(image, count):
    """Only use a complete grid of separated, similarly sized items on white."""
    w, h = image.size
    if not (2 <= count <= 8 and w >= 600 and w * h < 24_000_000):
        return []
    mask = image.convert('L').point(lambda value: 255 if value < 232 else 0)
    rows = mask.resize((1, h), Image.Resampling.BOX).tobytes()
    boxes = []
    for top, bottom in spans(rows, 3, 5, w * .2):
        height = bottom - top
        if height > w * .75 or top < 12 or bottom > h - 12:
            continue
        strip = mask.crop((0, top, w, bottom))
        columns = strip.resize((w, 1), Image.Resampling.BOX).tobytes()
        parts = list(spans(columns, 4, 6, w * .025))
        if not 2 <= len(parts) <= 4 or abs(parts[0][0] + parts[-1][1] - w) > w * .1:
            continue
        widths = [r - l for l, r in parts]
        if min(widths) < max(w * .12, .8 * max(widths)):
            continue
        if not all(.35 < strip.crop((l, 0, r, height)).histogram()[255] / (height * (r - l)) < .94
                   for l, r in parts):
            continue
        pad = min(round(height * .045), top, h - bottom, parts[0][0], w - parts[-1][1])
        for (_, r), (l, _) in zip(parts, parts[1:]):
            pad = min(pad, (l - r) // 2)
        if pad < 8:
            continue
        boxes.extend((l - pad, top - pad, r - l + 2 * pad, height + 2 * pad) for l, r in parts)
    if len(boxes) != count or min(b[3] for b in boxes) < .8 * max(b[3] for b in boxes):
        return []
    return boxes


def lineup_photos(ctx, data, code, count):
    # Compact official galleries sometimes show just one color. Do not assume
    # that the grid order corresponds to the option list.
    def check(url):
        result = check_public_image(url, timeout=8, retries=0, checkpoint=ctx.checkpoint)
        if (result['status'] == 'accessible' and result['width'] == result['height'] == 600
                and result['format'] in POLICY['formats']):
            return url, hashlib.sha256(result['data']).hexdigest()
        return None

    assets = [url for url, role in detail_sources(ctx, data, code).items()
              if role == 'asset' and urlsplit(url).path.lower().endswith(('.jpg', '.jpeg'))]
    for src in assets[:3]:
        try:
            boxes = lineup_boxes(detail_image(ctx, src), count)
        except (CrawlError, OSError, ValueError, Image.DecompressionBombError):
            continue
        if not boxes:
            continue
        urls = []
        for x, y, w, h in boxes:
            query = urlencode(dict(url=src.removeprefix('https://'), cx=x, cy=y, cw=w, ch=h,
                                   w=600, h=600, fit='contain', cbg='fff'), safe=':/')
            url = 'https://wsrv.nl/?' + query + '&precrop'
            if len(url) <= 200:
                urls.append(url)
        with ThreadPoolExecutor(max_workers=3) as pool:
            return [shot for shot in pool.map(check, urls) if shot]
    return []


def read_options(ctx, main):
    rows = [row for row in options(ctx, main) if not display_color(row)]
    colors, prices = color_rows(rows), []
    for row, color in zip(rows, colors):
        price = row.get('sellPrice')
        if ctx.enabled('size') or (ctx.enabled('price') and not isinstance(price, (int, float))):
            child = options(ctx, main, row['itemOptionNo'])
            if any(str(o.get('itemOptionTcode')) not in ('20', '99') for o in child):
                raise CrawlError('색상·사이즈 외 추가 옵션 구조 확인 필요')
            if ctx.enabled('size'):
                sizes = [str(o.get('itemOptionName') or '').strip() for o in child]
                color['size'] = ','.join(dict.fromkeys(v for v in sizes if v and not v.startswith('AAA 대표')))
            if child and child[0].get('sellPrice') is not None:
                price = child[0]['sellPrice']
        if ctx.enabled('price'):
            if not isinstance(price, (int, float)) or price < 0:
                raise CrawlError('판매가 미확인')
            prices.append(price)
    return colors, prices


def collect(ctx):
    code, selected = resolve(ctx)
    want_photos = not ctx.metadata_only and (ctx.enabled('main_image') or ctx.enabled('additional_images'))
    products, prices, errors = [], [], []
    palette, photos, cache = {}, {}, {}
    for data, url in selected:
        main = data['itemMain']
        ctx.stage(code + ' · ' + main['lowerVendNo'] + ' 상품 사진 및 옵션 확인')
        try:
            shots = []
            if want_photos or not background_exempt(ctx, main):
                shots = gallery(ctx, main, cache, first_only=not want_photos)
                if not shots:
                    paths = [urljoin('https://item.elandrs.com/', row['imagePath'])
                             for row in main.get('itemImage', []) if row.get('imagePath')]
                    if not paths or any(cache.get(path, True) is None for path in paths):
                        raise CrawlError('상품 사진 접근 또는 해독 실패')
                    if background_exempt(ctx, main):
                        raise CrawlError('크기·형식·배너 검사 통과 사진 없음')
                    ctx.log('스튜디오컷 미확인 판매자 제외 · ' + main['lowerVendNo'], 'INFO')
                    continue
            colors, values = read_options(ctx, main)
        except CrawlError as exc:
            errors.append(f'{url} · {exc}')
            continue
        products.append((data, url))
        prices.extend(values)
        for color in colors:
            key = (color['color_code'], color['color_name'].casefold())
            previous = palette.setdefault(key, color)
            if ctx.enabled('size'):
                merged = (previous['size'] + ',' + color['size']).split(',')
                previous['size'] = ','.join(dict.fromkeys(filter(None, merged)))
        for src, digest in shots:
            photos.setdefault(digest, src)
    if not products:
        raise CrawlError(' / '.join(errors) or '일치 상품은 있으나 스튜디오컷 조건 통과 사진 없음 · ' + code)
    for error in errors:
        ctx.log('일부 판매자 상품 제외 · ' + error, 'WARNING')
    first, url = products[0]
    main = first['itemMain']
    record = dict(product_code=code, product_name=clean_name(main['itemName'], code), product_url=url)
    colors = list(palette.values())
    if want_photos and main['lowerVendNo'] == VENDOR and len(photos) < len(colors):
        ctx.stage(code + ' 상세 이미지의 색상별 전체컷 확인')
        for src, digest in lineup_photos(ctx, first, code, len(colors)):
            photos.setdefault(digest, src)
    if ctx.enabled('price'):
        record['price'] = prices[0]
        if len(set(prices)) > 1:
            ctx.log('판매가 차이로 첫 상품의 첫 옵션 판매가 적용 · ' + str(prices[0]), 'WARNING')
    if ctx.enabled('regular_price'):
        records = []
        for data, _ in products:
            row = {}
            collect_regular_price(ctx, row, data['itemMain'], 'eland')
            records.append(row)
        merge_regular_prices(ctx, record, records)
    if ctx.enabled('size'):
        record['size'] = ','.join(dict.fromkeys(v for c in colors for v in c['size'].split(',') if v))
    if ctx.enabled('category'):
        record['category'] = main.get('depth4StandardCategoryName') or ''
    if ctx.enabled('detail_page'):
        ctx.stage(code + ' 상세 본문 및 공통 안내 확인')
        for data, link in products:
            body = detail(ctx, data, code)
            if body:
                record.update(product_url=link, detail_page=body)
                break
        else:
            raise CrawlError('상품 조회 성공 · 배너 제외 후 상세 본문 미확인 · ' + code)
    if not want_photos:
        ctx.emit_metadata(record, colors)
        return
    ctx.stage(f'수동 매핑 후보 {len(photos)}장 전달')
    for src in photos.values():
        ctx.emit_unmapped(dict(record), colors, src, shared_detail_html=record.get('detail_page', ''))


def crawl(ctx):
    ctx.log('데이텀 이랜드몰 스튜디오컷 ' + REVISION, 'INFO')
    try:
        collect(ctx)
    except CrawlError as exc:
        ctx.fail_item(str(exc))
