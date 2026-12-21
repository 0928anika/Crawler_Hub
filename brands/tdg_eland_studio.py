PORTAL_API_VERSION = 1

import hashlib
from email.utils import parsedate_to_datetime
import html
import http.client
import io
import json
import re
import socket
import time
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit
import urllib.error
import urllib.request

from bs4 import BeautifulSoup
from PIL import Image, ImageStat, UnidentifiedImageError

SITE = 'https://www.elandmall.co.kr'
BRAND_NO = '1690000198'
VENDOR_NO = 'LV17008491'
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
                connection.settimeout(min(15, max(.01, deadline-time.monotonic())))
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
    """Anonymous GET. No cookies, credentials or Referer, including images."""
    if urlsplit(url).scheme not in ('http','https'):
        raise CollectionError('공개 HTTP/HTTPS 주소가 아님: '+url)
    url = image_url(url)
    deadline = time.monotonic() + 60
    started = time.monotonic()
    ctx.log('공개 요청: ' + url, 'INFO')
    opener = public_opener(ctx, deadline)
    for attempt in range(3):
        retry_delay=.5
        ctx.checkpoint()
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('공개 요청 전체 60초 제한 초과')
            request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with opener.open(request, timeout=min(15, remaining)) as response:
                if int(response.headers.get('Content-Length', '0')) > limit:
                    raise CollectionError('응답 크기 초과: ' + url)
                chunks, size = [], 0
                while True:
                    ctx.checkpoint()
                    if time.monotonic() >= deadline:
                        raise TimeoutError('공개 응답 전체 60초 제한 초과')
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
            if exc.code==429:
                retry_after=exc.headers.get('Retry-After','') if exc.headers else ''
                try:retry_delay=max(0,float(retry_after))
                except ValueError:
                    try:retry_delay=max(0,parsedate_to_datetime(retry_after).timestamp()-time.time())
                    except (ValueError,TypeError,OverflowError):retry_delay=3*(attempt+1)
                if retry_delay>=deadline-time.monotonic():raise CollectionError('HTTP 429 일시적 요청 제한: 재시도 대기시간이 제한을 초과함 / '+url) from exc
                ctx.log('HTTP 429 일시적 요청 제한: %.1f초 대기 후 재시도'%retry_delay,'WARNING')
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise CollectionError('HTTP %s: %s' % (exc.code, url)) from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            if attempt == 2:
                raise CollectionError('통신 실패: %s / %s' % (url, exc)) from exc
        for _ in range(max(1,int(retry_delay*10+.999999))):
            ctx.checkpoint()
            time.sleep(0.1)
    raise CollectionError('요청 실패: ' + url)


def image_url(url):
    # Preserve existing percent escapes and URL delimiters, encode Unicode paths.
    return quote(url, safe=":/?#[]@!$&'()*+,;=%")


def page(ctx, url):
    return BeautifulSoup(fetch(ctx, url, 6_000_000).decode('utf-8-sig'), 'html.parser')


class SearchResults(list):
    def __init__(self, links, total, vendors):
        super().__init__(links)
        self.total = total
        self.vendors = vendors


def search_site(ctx, code, site):
    links, seen, signatures = {}, set(), set()
    for number in range(1, 101):
        ctx.stage('더데이걸 공개 검색 %s페이지' % number)
        soup = page(ctx, site+'/s/srch?'+urlencode(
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
            if parsed.hostname not in ('www.elandmall.co.kr',) or parsed.path!='/i/item':
                continue
            if not params.get('itemNo') or not params.get('lowerVendNo'):
                continue
            key = params['itemNo'][0],params['lowerVendNo'][0]
            if key not in current:
                current.append(key)
            links[key] = SITE+'/i/item?'+urlencode({'itemNo':key[0],'lowerVendNo':key[1]})
        signature = tuple(current)
        if total and (not current or signature in signatures):
            raise CollectionError('검색 페이지 반복/비어 있음: 누락 방지 중단')
        signatures.add(signature)
        seen.update(current)
        if len(seen)>=total:
            return SearchResults(links.values(), total, sorted({vendor for _, vendor in seen}))
    raise CollectionError('검색 100페이지 안전 한도 초과: 미완료')


def search(ctx, code):
    result = search_site(ctx, code, SITE)
    if not result:
        raise CollectionError('이랜드몰 검색 결과 0건: '+code)
    official = [url for url in result if parse_qs(urlsplit(url).query).get('lowerVendNo') == [VENDOR_NO]]
    if official:
        ctx.log('공식 판매자 상품 존재: %s 링크만 수집(다른 판매자 제외)' % VENDOR_NO, 'INFO')
        return official[:1]
    ctx.log('공식 판매자 상품 없음: 전체 판매자 %s개 링크를 스튜디오컷 검사' % len(result), 'INFO')
    return result


def product_once(ctx, url, code, diagnostics=None):
    params = parse_qs(urlsplit(url).query)
    soup = page(ctx,url)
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
        if str(main.get('brandNo'))!=BRAND_NO or (code is not None and not re.fullmatch(re.escape(code)+r'(?:[_-][A-Z0-9]+)?',str(main.get('modelNo','')).strip().upper())):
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


def product(ctx, url, code, diagnostics=None):
    for attempt in range(2):
        try:
            return product_once(ctx, url, code, diagnostics)
        except CollectionError as exc:
            if attempt or '공식 상품 JSON 없음' not in str(exc):
                raise
            ctx.log('일시적 상세 응답 누락: 공식 상품 재요청', 'WARNING')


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
        selected=[]
        for row in rows:
            if str(row.get('itemNo'))!=str(main['itemNo']):raise CollectionError('옵션 상품 ID 불일치')
            if str(row.get('lowerVendNo'))!=str(main['lowerVendNo']):
                ctx.log('지정 판매자 외 옵션 행 제외: '+str(row.get('lowerVendNo'))+' / '+str(row.get('itemOptionName')),'WARNING')
                continue
            selected.append(row)
        if rows and not selected:raise CollectionError('조회 상품 판매자와 일치하는 옵션 행 없음')
        return selected
    except (KeyError,ValueError,TypeError) as exc:
        raise CollectionError('공식 옵션 JSON 형식 변경') from exc


def colors(ctx, rows):
    palette, actual = [], []
    for row in rows:
        ctx.checkpoint()
        if str(row.get('itemOptionTcode')) not in ('10','99'):
            raise CollectionError('확인되지 않은 첫 옵션 유형: 색상 후보 확인 불가')
        label = str(row.get('itemOptionName') or '').strip()
        if not label:
            raise CollectionError('공식 색상 옵션명 누락')
        if re.fullmatch(r'AA\s+대표(?:칼라|컬러|색상)',label,re.I):
            ctx.log('사이트 표시용 대표칼라 옵션 제외: '+label,'INFO')
            continue
        match = re.fullmatch(r'\((\d{2})\)\s*(.+)',label) or re.fullmatch(r'(\d{2})\s+(.+)',label)
        color = {'color_name':match[2].strip() if match else label,'color_code':match[1] if match else ''}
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
        try:record['regular_price'] = money(main.get('orgSellprice'))
        except Exception as exc:
            record['regular_price']=None
            ctx.log('정상가 파싱 실패: '+str(exc),'WARNING')
        if record['regular_price'] is None:
            ctx.log('정상가 orgSellprice 누락/0/형식 불명확: 빈칸으로 수집 계속','WARNING')
        ctx.checkpoint()
    if ctx.enabled('category'):
        record['category'] = str(main.get('depth4StandardCategoryName') or '').strip() or None
    if not (ctx.enabled('size') or ctx.enabled('price')):
        return
    size_groups, price_values = [], []
    raw_labels = list(dict.fromkeys(str(row.get('itemOptionName') or '').strip() for row in actual))
    for color in actual:
        ctx.checkpoint()
        children = options(ctx,main,color['itemOptionNo'])
        if any(str(row.get('itemOptionTcode')) not in ('20','99') for row in children):
            raise CollectionError('확인되지 않은 색상 하위 사이즈 옵션 유형')
        for row in children:
            raw = str(color.get('itemOptionName') or '')+' / '+str(row.get('itemOptionName') or '')
            if raw not in raw_labels:raw_labels.append(raw)
        if ctx.enabled('size'):
            names = list(dict.fromkeys(str(row.get('itemOptionName') or '').strip() for row in children))
            size_groups.append(names if names and all(names) else None)
        if ctx.enabled('price'):
            # The official main sellprice and all actual size/colour sellPrice
            # values must agree before one common manual-mapping price is used.
            price_values.append(money(color.get('sellPrice')))
            price_values.extend(money(row.get('sellPrice')) for row in children)
    record['원본 옵션'] = '\n'.join(raw_labels)
    if ctx.enabled('size'):
        valid = bool(size_groups) and all(v and set(v)==set(size_groups[0] or []) for v in size_groups)
        record['size'] = ','.join(dict.fromkeys(v for group in size_groups if group for v in group)) or None
        if not valid:
            ctx.log('색상별 사이즈가 달라 전체 옵션 사이즈를 합집합으로 수집','WARNING')
    if ctx.enabled('price'):
        record['price'] = common([money(main.get('sellprice'))]+price_values)
        if record['price'] is None:
            ctx.log('공식 판매가/옵션별 판매가 공통값 미확정: 빈칸','WARNING')


def clean_name(name, code):
    # Remove explicit leading campaign badges, not product qualifiers [키즈].
    while True:
        badge = re.match(r'^\s*(?:\[([^\]]{1,60})\]|【([^】]{1,60})】)\s*',name)
        if not badge or not re.search(r'특가|할인|쿠폰|세일|타임딜|한정딜|신상|신상품',next(v for v in badge.groups() if v)):
            break
        name = name[badge.end():]
    # Remove the model first: some sellers put it AFTER the branch suffix.
    for token in ('더데이걸','THE DAY GIRL',code):
        name = re.sub(r'(?<![A-Za-z0-9])'+re.escape(token)+(r'(?:[_-](?:[0-9]{2}|[A-Z]{2})(?![가-힣A-Za-z0-9]))?' if token==code else '')+r'(?![A-Za-z0-9])','',name,flags=re.I)
    name = re.sub(r'\[\s*\]|\(\s*\)','',name)
    # A branch suffix does not have to start with NC/뉴코아: _충장점,
    # _중동점, [평촌점], (뉴코아 부천점), and bare " 충장점" are all retail
    # annotations. Keep product qualifiers such as (주니어) intact.
    branch = r'(?:(?:NC|뉴코아|이천일|이랜드리테일|이랜드몰|모다아울렛)\s*)?[^\s\[\]()_|/\-]{1,35}(?:지점|점)'
    locations=r'(?:대전\s*유성|일산|유성|창원|부천|중앙로역|충장|고잔|산본|괴정|야탑|수원\s*터미널|인천|평촌|강남|신구로|순천|평택|송파|청주)'
    retail=r'(?:(?:NC|뉴코아|이천일|이랜드리테일|이랜드몰|모다아울렛)\s*[가-힣0-9]+(?:\s+[가-힣0-9]+)?(?:지점|점)?|'+locations+r'(?:지점|점)?)'
    suffixes = (
        r'\s*[_|/\-]\s*'+retail+r'\s*$',
        r'\s*[\[(]\s*'+retail+r'\s*[\])]\s*$',
        r'\s+'+retail+r'\s*$',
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
    # Pale knitwear has low contrast even though its perimeter is a clean studio backdrop.
    contrast=max(sum((a-b)**2 for a,b in zip(foreground.mean,mean)) for _,mean,spread in border if spread<=14) if any(spread<=14 for _,_,spread in border) else 0
    visible=max(foreground.stddev)>=6 or (max(foreground.stddev)>=1.5 and contrast>=25)
    accepted=(best>=7 or border_ok) and visible
    return accepted,'배경 패치 %s/10, 외곽 테두리 %s/12(4방향 확인)'%(best,border_best)


class ImageRejected(CollectionError):
    """A decoded asset is not a usable product photograph."""


def image_info(ctx, url, cache, detail=False):
    if urlsplit(url).hostname not in ('item.elandrs.com','img-studio.elandmall.com','item-imghub.eland.co.kr') and not (detail and urlsplit(url).hostname in ('file1.partnerbk.com','cmcrftp.godohosting.com')):
        raise CollectionError('확인되지 않은 이미지 호스트: '+url)
    key=('detail',url) if detail else url
    if key in cache:
        return cache[key]
    raw = fetch(ctx,url,DETAIL_MAX_BYTES if detail else MAX_BYTES)
    try:
        with Image.open(io.BytesIO(raw)) as image:
            fmt,w,h = image.format,image.width,image.height
            if fmt not in (('JPEG','PNG','WEBP','GIF') if detail else ('JPEG','PNG','WEBP')) or (not detail and getattr(image,'is_animated',False)):
                raise ImageRejected('정지 JPEG/PNG/WebP가 아닌 이미지: '+url)
            if w*h>(80_000_000 if detail else 40_000_000):
                raise ImageRejected('이미지 해독 픽셀 한도 초과: '+url)
            image.load()
            info = (fmt,w,h,hashlib.sha256(raw).hexdigest(),studio_background(image)[0])
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError) as exc:
        raise ImageRejected('손상 또는 이미지가 아닌 응답: '+url) from exc
    cache[key] = info
    return info


NEGATIVE = re.compile(r'저작권|무단.?사용|배너|배송|교환|반품|쿠폰|copyright|banner|shipping|delivery|refund|care_',re.I)
SELLER_PHOTO = re.compile(r'매장.?촬영|직접.?촬영|셀러.?컷|매장.?컷|seller.?photo|store.?photo',re.I)


def studio_product(ctx, main, cache):
    primary = next((row for row in main.get('itemImage', [])
                    if str(row.get('imageDcode')) == '010' and row.get('imagePath')), None)
    if primary is None:
        raise CollectionError('대표사진 주소 없음: 스튜디오컷 판별 불가')
    url = image_url(urljoin('https://item.elandrs.com/', primary['imagePath']))
    result = image_info(ctx, url, cache)
    if not result[4]:
        ctx.log('대표사진 배경이 균일하지 않아 상품 제외: '+url, 'INFO')
    return result[4]


class GalleryPhotos(list):
    def __init__(self):
        super().__init__()
        self.detail_safe = True
        self.rejected_urls = set()


def gallery(ctx, main, cache):
    allow_seller = str(main.get('lowerVendNo')) == getattr(ctx, 'eland_vendor_no', None)
    result, white, complex_count = GalleryPhotos(),0,0
    trusted_official=False
    if str(main.get('lowerVendNo'))==VENDOR_NO:
        # Official campaigns may lead with a styled model shot. A later packshot
        # establishes the same official gallery; do not reject it by cover alone.
        for item in main.get('itemImage',[]):
            if str(item.get('imageDcode')) not in ('010','030') or not item.get('imagePath'):continue
            url=image_url(urljoin('https://item.elandrs.com/',item['imagePath']))
            label=' '.join(str(item.get(k) or '') for k in ('imageName','imageFileName'))+' '+unquote(urlsplit(url).path)
            if NEGATIVE.search(label) or SELLER_PHOTO.search(label):continue
            try:info=image_info(ctx,url,cache)
            except (MissingResource,ImageRejected):continue
            if info[4] and min(info[1:3])>=500:
                trusted_official=True;break
    for item in main.get('itemImage',[]):
        ctx.checkpoint()
        if str(item.get('imageDcode')) not in ('010','030') or not item.get('imagePath'):
            continue
        url = image_url(urljoin('https://item.elandrs.com/',item['imagePath']))
        label = ' '.join(str(item.get(k) or '') for k in ('imageName','imageFileName'))+' '+unquote(urlsplit(url).path)
        if not allow_seller and SELLER_PHOTO.search(label):
            result.detail_safe = False
            result.rejected_urls.add(url)
            ctx.log('명시적 셀러컷 제외 및 해당 링크 상세 사용 금지: '+url,'WARNING')
            continue
        if NEGATIVE.search(label) or re.search(r'사이즈표|실측표|size.?chart|size.?guide|collage|콜라주',label,re.I):
            ctx.log('공통 안내/명시적 셀러 촬영/표 이미지 제외: '+url,'WARNING')
            continue
        try:
            fmt,w,h,digest,plain = image_info(ctx,url,cache)
        except MissingResource as exc:
            ctx.log('갤러리 원본 404 제외: '+str(exc),'WARNING')
            continue
        except ImageRejected as exc:
            result.detail_safe = False
            result.rejected_urls.add(url)
            ctx.log('사용할 수 없는 갤러리 파일 제외: '+str(exc),'WARNING')
            continue
        if not plain and trusted_official:
            ctx.log('공식 판매자 갤러리 원본 착용/확대컷 보존: '+url,'INFO')
        if not plain and not trusted_official and not allow_seller:
            complex_count += 1
            result.detail_safe = False
            result.rejected_urls.add(url)
            ctx.log('상품사진 스튜디오컷 미통과: 사진 제외 및 해당 링크 상세 사용 금지 / '+url,'WARNING')
            continue
        if min(w,h)<500 or max(w,h)/min(w,h)>1.8:
            ctx.log('개별 사진 픽셀/비율 기준 제외: %sx%s / %s'%(w,h,url),'WARNING')
            continue
        white += 1
        result.append((url,digest))
    if complex_count:
        ctx.log('스튜디오컷 %s장 채택, 미통과 %s장 제외. 이 링크의 상세 본문은 사용하지 않음.'%(white,complex_count),'WARNING')
    return result


def detail_images(ctx, detail, code, cache, mixed_gallery=None, original_only=False):
    desc=detail.get('itemDesc') or {}
    markup=desc.get('itemDescdocumentCon') or ''
    if not markup.strip():raise CollectionError('공식 상품 상세 본문 없음: '+code)
    fragment=BeautifulSoup(html.unescape(markup),'html.parser')
    announce_urls=set()
    for notice in desc.get('itemAnnounceList') or []:
        note=BeautifulSoup(html.unescape(notice.get('itemAnnounceCon') or ''),'html.parser')
        for node in note.select('img'):
            source=node.get('data-src') or node.get('src')
            if source:announce_urls.add(image_url(urljoin(SITE,source)))
    result=[]
    for node in fragment.select('img'):
        ctx.checkpoint()
        source=node.get('ec-data-src') or node.get('data-original') or node.get('data-src') or node.get('src')
        if not source or source.startswith('data:'):continue
        url=image_url(urljoin(SITE,source))
        if original_only and not original_detail_url(url,code,include_shared=True):
            ctx.log('혼합 링크 상세에서 본사 원본 외 이미지 제외: '+url,'INFO');continue
        if re.search(r'/CO/(?:notice|top\d*|brand|bottom)\.(?:jpe?g|png|gif|webp)$|/[^/]+_title\.(?:jpe?g|png|webp)$|/TG[-_]\d{2}[-_]\d*BANNER\.(?:jpe?g|png|webp)$',urlsplit(url).path,re.I):
            ctx.log('공통 보증/매장/시즌 안내 배너 제외(요청 안 함): '+url,'INFO');continue
        if url in announce_urls:
            ctx.log('공통 행사/쿠폰 안내 제외(요청 안 함): '+url,'INFO');continue
        name=unquote(urlsplit(url).path.rsplit('/',1)[-1])
        context=name+' '+str(node.get('alt') or '')+' '+str(node.get('title') or '')
        shared_info=original_detail_url(url,code,include_shared=True) and bool(re.search(r'size|gosi',name,re.I))
        if not shared_info and re.search(r'banner|shipping|delivery|refund|coupon|copyright|배송|교환|반품|쿠폰|저작권',context,re.I):
            ctx.log('공통 배송/행사 안내 제외(요청 안 함): '+url,'INFO');continue
        if urlsplit(url).scheme not in ('http','https'):raise CollectionError('공식 본문 이미지 주소 확인 실패: '+url)
        if urlsplit(url).scheme=='http':url='https:'+url[5:]
        if url in result:continue
        # Filename/code filtering must never remove BASE/GOSI/shared size images.
        try:info=image_info(ctx,url,cache,detail=True)
        except (AccessDenied,MissingResource) as exc:
            ctx.log('공식 상세 원본 게시 중단(403/404): 해당 파일만 제외 / '+str(exc),'WARNING');continue
        if min(info[1:3])<=1:ctx.log('1픽셀 빈 이미지 제외: '+url,'WARNING');continue
        if mixed_gallery is not None:
            known_table=bool(re.search(r'(?:size|gosi|spec|사이즈|고시|실측)',context,re.I))
            rejected=bool(url in mixed_gallery.rejected_urls or any(cache.get(other,('',0,0,''))[3]==info[3] for other in mixed_gallery.rejected_urls))
            if rejected or (not known_table and (not info[4] or max(info[1:3])/min(info[1:3])>1.8)):
                ctx.log('단독 혼합 상품 본문에서 셀러컷/판별 불가 통짜 이미지 제외: '+url,'WARNING');continue
        result.append(url)
    if not result and mixed_gallery is not None:
        ctx.log('단독 혼합 상품: 안전한 상세 본문 이미지 없음, 상세 빈칸으로 사진/옵션 수집','WARNING');return []
    if not result:raise CollectionError('공식 본문 이미지 파싱 결과 없음: '+code)
    return result


# Uploaded product bodies visually verified against the exact model.
# Keep the strict original-only rule for all other mixed seller content.
VERIFIED_UPLOADED_BODIES = {
    'TGAK25A05': (
        'https://item.elandrs.com/r/image/item/2025-02-07/a02fee98-6ce4-467a-b53f-2f6d5a32571e.jpg',
        'https://item.elandrs.com/r/image/item/2025-02-07/0d50aab5-5f9d-4dd8-a9d0-d0d9f92c14b3.jpg',
        'https://item.elandrs.com/r/image/item/2025-02-07/f3ed3882-1a9b-481e-8a8f-ef3a26ad4ed4.jpg',
    ),
    'TGBR25A01': (
        'https://item.elandrs.com/r/image/item/2025-03-21/c3b66d8e-5208-47df-b930-9ba4d8300549.jpg',
        'https://item.elandrs.com/r/image/item/2025-03-21/7b43d524-7cf1-4935-a892-87ee44f03e9c.jpg',
    ),
    'TGTJ25F02': (
        'https://item.elandrs.com/r/image/item/2025-04-08/ccac7329-ca4e-425d-9aa3-43f985648a77.jpg',
        'https://item.elandrs.com/r/image/item/2025-04-08/53182b51-0f00-4278-886e-dc488e16c05c.jpg',
        'https://item.elandrs.com/r/image/item/2025-04-04/472f7a8c-a491-4454-8181-7af7dd5cd005.jpg',
    ),
    'TGWR25A01': (
        'https://item.elandrs.com/r/image/item/2025-03-21/65f9a239-8200-41a5-849a-b7bd205dd67c.jpg',
        'https://item.elandrs.com/r/image/item/2025-03-21/7b43d524-7cf1-4935-a892-87ee44f03e9c.jpg',
    ),
}


def original_detail_url(url, code, include_shared=False):
    if url in VERIFIED_UPLOADED_BODIES.get(code.upper(), ()):return True
    parsed=urlsplit(url)
    if parsed.hostname!='img-studio.elandmall.com' or not parsed.path.startswith('/Winstudio/'):return False
    name=unquote(parsed.path.rsplit('/',1)[-1])
    if re.fullmatch(re.escape(code)+r'(?:[_-](?:page|detail|gosi|size|base))?\.(?:jpe?g|png|webp)',name,re.I):return True
    return include_shared and bool(re.fullmatch(r'TG\d{2}[-_]?(?:SIZE|GOSI)(?:[-_]\d+)?(?:BANNER)?\.(?:jpe?g|png|webp)',name,re.I))


def has_original_body(detail,code):
    doc=BeautifulSoup(html.unescape((detail.get('itemDesc') or {}).get('itemDescdocumentCon') or ''),'html.parser')
    return any(original_detail_url(urljoin(SITE,node.get('src') or node.get('data-src') or ''),code) for node in doc.select('img'))


def choose_products(products):
    # Keep studio pictures even if an unclassifiable close-up was excluded.
    return [product for product in products if product[2]]


def input_link(value):
    value=html.unescape(value.strip());parsed=urlsplit(value)
    if parsed.scheme not in ('http','https') or parsed.hostname!='www.elandmall.co.kr' or parsed.username or parsed.password or parsed.path!='/i/item':
        raise CollectionError('이랜드몰 상품 링크(/i/item)만 입력할 수 있습니다.')
    params=parse_qs(parsed.query)
    items=params.get('itemNo',[]);vendors=params.get('lowerVendNo',[])
    if len(items)!=1 or not items[0].isdigit() or len(vendors)!=1 or not re.fullmatch(r'[A-Za-z0-9]+',vendors[0]):
        raise CollectionError('상품 링크에 itemNo와 lowerVendNo가 하나씩 필요합니다.')
    return SITE+'/i/item?'+urlencode({'itemNo':items[0],'lowerVendNo':vendors[0]})


def crawl_impl(ctx):
    raw=str(ctx.product_code).strip()
    if not raw:raise CollectionError('품번 또는 상품 링크가 비어 있습니다')
    direct=raw.lower().startswith(('http://','https://'))
    code=raw.upper();prefetched={}
    if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):
        raise CollectionError('수동 매핑에는 대표/추가이미지 선택이 필요합니다')
    if direct:
        link=input_link(raw);data=product(ctx,link,None)
        if data is None:raise CollectionError('입력 링크는 더데이걸 상품이 아닙니다.')
        code=str(data['itemMain'].get('modelNo') or '').strip().upper()
        if not code:raise CollectionError('입력 링크에서 실제 품번을 확인하지 못했습니다.')
        links=[link];prefetched[link]=data
        ctx.log('직접 링크 수집: 검색·공식판매자 우선 선택 없이 해당 링크만 사용 / '+code+' / '+link,'INFO')
    else:links=search(ctx,code)
    candidates=[];errors=[];cache={};diagnostics=[]
    for link in links:
        ctx.checkpoint()
        try:
            data=prefetched[link] if link in prefetched else product(ctx,link,code,diagnostics)
            if data is None:continue
            photos=gallery(ctx,data['itemMain'],cache)
            candidates.append((link,data,photos))
        except (CollectionError,KeyError,UnicodeError) as exc:
            errors.append(link+' / '+str(exc));ctx.log(errors[-1],'WARNING')
    selected=choose_products(candidates)
    if not selected:
        reason=('조회된 상품 없음: '+code if not candidates else
                '스튜디오컷 조건을 만족하는 상품 링크 없음: '+code)
        if errors:reason+=' / '+'; '.join(errors)
        if diagnostics:reason+=' / '+'; '.join(diagnostics)
        raise CollectionError(reason)
    selected.sort(key=lambda p:not (p[2].detail_safe or has_original_body(p[1],code)))
    mixed=not selected[0][2].detail_safe and not has_original_body(selected[0][1],code)
    if mixed:ctx.log('미통과 사진 제외 후 스튜디오컷과 실제 옵션 수집, 상세는 검증 가능한 컷만 사용','WARNING')
    else:
        for link,data,photos in candidates:
            if not photos.detail_safe:ctx.log('해당 링크는 미통과 사진만 제외하고 통과 스튜디오컷 수집: '+link,'INFO')
    products=[];palette=[];photos=[];digests=set()
    for link,data,images in selected:
        main=data['itemMain'];name=clean_name(main['itemName'],code)
        colors_list,actual=colors(ctx,options(ctx,main))
        record=dict(product_code=code,product_name=name,product_url=link)
        record['판매자번호']=str(main['lowerVendNo']);record['원본 상품명']=main['itemName']
        record['원본 옵션']='\n'.join(str(row.get('itemOptionName') or '') for row in actual)
        optional_values(ctx,main,actual,record);products.append(record)
        for color in colors_list:
            if color not in palette:palette.append(color)
        for image,digest in images:
            if digest not in digests:digests.add(digest);photos.append(image)
    record=dict(product_code=code,product_name=products[0]['product_name'],product_url=selected[0][0])
    for field in ['원본 상품명','원본 옵션','판매자번호']:
        record[field]='\n'.join(dict.fromkeys(line for p in products for line in str(p.get(field) or '').splitlines() if line))
    for field in ['size','price','regular_price','category']:
        if ctx.enabled(field):
            record[field]=(','.join(dict.fromkeys(v for p in products for v in str(p.get(field) or '').split(',') if v)) or None) if field=='size' else common([p.get(field) for p in products])
    if ctx.enabled('detail_page'):
        link,data,images=selected[0]
        body=detail_images(ctx,data,code,cache,original_only=str(data['itemMain'].get('lowerVendNo')) not in (VENDOR_NO, getattr(ctx, 'eland_vendor_no', None)) or (not images.detail_safe and has_original_body(data,code)))
        record['detail_page']=''.join('<img src="'+html.escape(u,quote=True)+'" alt="상품 상세">' for u in body)
        if len(record['detail_page'].encode('utf-16-le'))//2>32767:raise CollectionError('상세 HTML 셀 한도 초과')
        ctx.log('상세 공통 기준: 한 상품 링크만 사용 / '+link,'INFO')
    for image in photos:ctx.emit_unmapped(dict(record),palette,image,shared_detail_html=record.get('detail_page',''))
    if errors:
        raise CollectionError('일부 링크 수집 확인 실패: '+'; '.join(errors))
    ctx.log('%s: %s개 상품 링크 / %s색상 / %s장 스튜디오컷 수집'%(code,len(selected),len(palette),len(photos)),'SUCCESS')


def crawl(ctx):
    try:return crawl_impl(ctx)
    except CollectionError as exc:
        ctx.fail_item(str(exc))
        raise
