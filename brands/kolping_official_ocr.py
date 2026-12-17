PORTAL_API_VERSION = 1

from regular_price import collect_regular_price, merge_regular_prices
from detail_store import excel_detail

"""콜핑 OCR 추천 버전(kolping_official_ocr) — 기존 '콜핑'(kolping_official, URL 방식)은 그대로 두고 별도 브랜드로 추가.

레드페이스 OCR 추천 버전(redface_official_ocr)과 같은 엔진(로컬 JPEG 크롭 + Windows OCR 색상명 + 스와치 색감 추천)을
콜핑몰(ekolping.co.kr / Cafe24)에 맞춘 것.

2026-12-08 실사이트 확인(KVP9610M 틸로(남), 상품 18982):
- 상품명(틸로(남))에 품번이 없고 상품 정보 표의 '모델명'이 품번 → 검색 결과 카드는 품번으로 거르지 않고 상세 모델명으로 확인.
- 색상 옵션은 BEIGE/BLACK/NAVY, link_image 없음.
- 상세 통이미지(ktcdn …/prodDetail/KVP9610M_spec.jpg, 758x24384)에 색상별 상품 라인업(각 약 220px, 저장 규격 미달)과
  바로 아래 '블랙_BLK · 베이지_BEI · 네이비_NVY' 글자 → OCR로 라인업 컷 색상 확정(한글 색상명 → 영문 옵션 고정 음역표),
  그 색감으로 모델컷·갤러리 컷을 추천(사용자가 매핑 화면에서 수정 가능). 글자 없는 컷이 1위이거나 차이가 작으면 미매핑.
- 공통 배너(apparel_top_sp 등) 제외, 상품정보제공고시는 #desctable.
"""
import ast
import difflib
import html
import io
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit
from urllib.request import Request, build_opener

from bs4 import BeautifulSoup
from PIL import Image, ImageChops, ImageOps

REVISION = '2026-12-08-kolping-ocr-2'
ORIGIN = 'https://ekolping.co.kr'
HOSTS = ('ekolping.co.kr', 'www.ekolping.co.kr', 'm.ekolping.co.kr')
ALIASES = ('콜핑', 'KOLPING')
MAX_DOCUMENT = 3_000_000
MAX_IMAGE = 30_000_000  # 콜핑 상세 통이미지(758x24384)
MAX_OCR_TILES = 40
# 색상명 글자 위치: 상세는 상품에 따라 사진 위(REWFJKWBF560 COLOR 영역)·아래(REEGMKX24101 '네이비(NA)')가 섞여 있어
# 사진마다 위·아래 중 가장 가까운 글자 띠를 먼저 대조한다(2026-11-19 사용자 확인).
LABEL_POSITION = 'nearest'
# ③ 스와치 추천: 상품 색 판정 거리(CIELAB ΔE), 컷에서 그 색이 차지해야 하는 최소 비율, 2위 대비 배수
SWATCH_DELTA = 12.0
SWATCH_MIN_SHARE = .2
SWATCH_MARGIN = 2.0
COLOR_TITLE = re.compile(r'색상|컬러|color|colour', re.I)
SIZE_TITLE = re.compile(r'사이즈|size|치수|호수', re.I)
SKIP_IMAGE = re.compile(r'shop_top|shop_footer|_top_sp|top_sp\.|/common/|/_d1/img/|/web/upload/icon|icon_|ico_|btn_|logo|banner|bn_|cashreceipt|escrow|allat|noimg|no_img|blank|'
                        r'/_wg/|/skin/|echosting|notice|care_|delivery|shipping|cs_info|배송|교환|반품|event|coupon|gift|사은품', re.I)
NOTICE_KEYS = re.compile(r'모델명|구성|문의|소재|제품소재|혼용|색상|치수|제조자|수입자|제조국|원산지|세탁|취급|제조연월|품질보증|A/S|책임자|종류|중량|사양')

POWERSHELL_OCR = r'''
param([string]$Manifest)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$method=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0]
function Await($operation,$type){$task=$method.MakeGenericMethod($type).Invoke($null,@($operation));$task.Wait();return $task.Result}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if($null -eq $engine){throw 'Windows OCR language unavailable. Install Korean or English OCR language in Windows Settings.'}
$items=Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8|ConvertFrom-Json
$results=@(foreach($item in $items){
    $stream=$null;$bitmap=$null
    try {
        $file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync([string]$item.path)) ([Windows.Storage.StorageFile])
        $stream=Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        @{index=$item.index;text=$result.Text;error=''}
    } catch { @{index=$item.index;text='';error=$_.Exception.Message} }
    finally {if($null -ne $stream){$stream.Dispose()};if($null -ne $bitmap){$bitmap.Dispose()}}
})
ConvertTo-Json -InputObject $results -Depth 5 -Compress
'''

# 옵션 이름이 한글이고 라벨이 영문일 때만 쓰는 고정 음역표(같은 단어의 표기 차이). 이 표 밖의 색은 매핑하지 않는다.
TRANSLIT = {'블랙': 'BLACK', '화이트': 'WHITE', '아이보리': 'IVORY', '카키': 'KHAKI', '네이비': 'NAVY', '베이지': 'BEIGE', '그레이': 'GRAY',
            '차콜': 'CHARCOAL', '브라운': 'BROWN', '레드': 'RED', '블루': 'BLUE', '그린': 'GREEN', '핑크': 'PINK', '퍼플': 'PURPLE',
            '옐로우': 'YELLOW', '오렌지': 'ORANGE', '민트': 'MINT', '카멜': 'CAMEL', '와인': 'WINE', '올리브': 'OLIVE', '크림': 'CREAM'}


# 콜핑 상세 라벨의 색상 약어(블랙_BLK · 베이지_BEI · 네이비_NVY). 옵션 영문명과 정확히 같을 때만 쓴다.
ABBR = {'BLK': 'BLACK', 'BEI': 'BEIGE', 'BGE': 'BEIGE', 'NVY': 'NAVY', 'WHT': 'WHITE', 'WHI': 'WHITE', 'GRY': 'GRAY',
        'IVO': 'IVORY', 'IVR': 'IVORY', 'KHK': 'KHAKI', 'KHA': 'KHAKI', 'CHA': 'CHARCOAL', 'CHC': 'CHARCOAL', 'BRN': 'BROWN',
        'BLU': 'BLUE', 'GRN': 'GREEN', 'PNK': 'PINK', 'PUR': 'PURPLE', 'YEL': 'YELLOW', 'ORG': 'ORANGE', 'MNT': 'MINT',
        'CAM': 'CAMEL', 'WIN': 'WINE', 'OLV': 'OLIVE', 'CRM': 'CREAM'}


def english(name):
    """옵션 영문명 정규화(GREY=GRAY)."""
    return re.sub(r'\s+', ' ', name.strip().upper()).replace('GREY', 'GRAY')


class CrawlError(RuntimeError):
    pass


def unique(items):
    return list(dict.fromkeys(x for x in items if x))


def text(node):
    return re.sub(r'\s+', ' ', node.get_text(' ', strip=True)) if node else ''


def public_url(value, base=ORIGIN):
    value = str(value or '').strip()
    if value.startswith('//'):
        value = 'https:' + value
    parsed = urlsplit(urljoin(base, value))
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise CrawlError('공개 URL이 아닙니다: ' + value[:120])
    url = parsed._replace(scheme='https').geturl()
    return quote(url, safe=":/?=&%+;,@!~*'()-._#")


def request(ctx, url, limit=MAX_DOCUMENT, optional=False, site_only=True, timeout=25):
    url = public_url(url)
    if site_only and urlsplit(url).hostname not in HOSTS:
        raise CrawlError('콜핑몰 밖 주소는 문서로 요청하지 않습니다: ' + url)
    for attempt in range(2):
        ctx.checkpoint()
        ctx.log('GET ' + url, 'INFO')
        failure, retry = None, False
        try:
            req = Request(url, headers={'User-Agent': 'Mozilla/5.0 CrawlerHub', 'Accept': '*/*', 'Accept-Language': 'ko-KR,ko;q=0.9',
                                        'Accept-Encoding': 'identity', 'Referer': ORIGIN + '/'})
            with build_opener().open(req, timeout=timeout) as response:
                data = bytearray()
                while True:
                    ctx.checkpoint()
                    chunk = response.read(min(65536, limit + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > limit:
                        raise CrawlError('응답이 크기 제한을 넘었습니다: ' + url)
            result = bytes(data)
        except HTTPError as exc:
            failure = 'HTTP ' + str(exc.code) + ': ' + url
            if optional and 400 <= exc.code < 500 and exc.code not in (408, 429):
                ctx.log(failure + ' → 이 자료만 제외', 'WARNING')
                return None
            retry = exc.code in (408, 429, 500, 502, 503, 504)
        except (URLError, TimeoutError, OSError) as exc:
            failure = '네트워크 오류 ' + str(exc) + ': ' + url
            retry = True
        ctx.checkpoint()
        if failure is None:
            return result
        if not retry or attempt:
            raise CrawlError(failure)
        ctx.log(failure + ' → 1회 재시도', 'WARNING')
        for _ in range(15):
            ctx.checkpoint()
            time.sleep(.1)
    raise CrawlError('요청 미완료: ' + url)


def decode(raw):
    if isinstance(raw, str):
        return raw
    for enc in ('utf-8', 'cp949'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace')


def code_token(code, value):
    return re.search(r'(?<![A-Z0-9])' + re.escape(code) + r'(?![A-Z0-9])', str(value or '').upper().replace('-', '')) is not None


# ───────────────────────── 검색 ─────────────────────────
def find_products(ctx, code):
    queue, seen, links = [ORIGIN + '/product/search.html?' + urlencode({'keyword': code})], set(), []
    while queue:
        ctx.checkpoint()
        url = queue.pop(0)
        if url in seen:
            continue
        if len(seen) >= 20:
            raise CrawlError('검색 결과 페이지가 20쪽을 넘습니다')
        seen.add(url)
        soup = BeautifulSoup(decode(request(ctx, url)), 'html.parser')
        for bad in soup.select('[class*="recent"], [class*="recommend"], [class*="related"], header, #header, footer, #footer'):
            bad.decompose()
        scope = soup.select_one('.xans-search-result') or soup.select_one('.prdList') or soup
        for a in scope.select('a[href*="/product/"]'):
            href = a.get('href', '')
            box = a.find_parent('li') or a
            label = text(box) + ' ' + ' '.join(i.get('alt', '') for i in box.select('img')) + ' ' + href
            # 콜핑: 상품명(틸로(남))에 품번이 없어 카드로 거르지 않음 — 사이트 검색이 모델명으로 찾고, 상세 '모델명'으로 다시 확인
            target = public_url(href, url)
            parsed = urlsplit(target)
            if parsed.hostname not in HOSTS:
                continue
            match = re.search(r'/product/[^/]+/(\d+)/', parsed.path)
            gid = match[1] if match else (parse_qs(parsed.query).get('product_no') or [''])[0]
            if gid.isdigit() and gid not in [g for g, _ in links]:
                links.append((gid, target))
        for a in soup.select('.ec-base-paginate a[href], .xans-search-paging a[href]'):
            href = a.get('href', '')
            if href.startswith(('#', 'javascript:')):
                continue
            page = (parse_qs(urlsplit(public_url(href, url)).query).get('page') or [''])[0]
            if page.isdigit():
                target = ORIGIN + '/product/search.html?' + urlencode({'keyword': code, 'page': page})
                if target not in seen:
                    queue.append(target)
    return links


# ───────────────────────── 상품 상세 ─────────────────────────
def js_string(raw, name):
    match = re.search(r'\b' + name + r"""\s*=\s*(['"])(.*?)\1\s*;""", raw)
    return match[2].strip() if match else ''


def split_color(label):
    label = re.sub(r'\s+', ' ', str(label or '')).strip()
    label = re.sub(r'\s*\[?(품절|일시품절|sold\s*out)\]?\s*$', '', label, flags=re.I).strip()
    for pattern, name_i, code_i in ((r'(.*?)\s*\(\s*([A-Za-z0-9]{1,6})\s*\)', 1, 2), (r'\(\s*([A-Za-z0-9]{1,6})\s*\)\s*(.+)', 2, 1),
                                    (r'([0-9]{2,3})\s+([A-Za-z가-힣].*)', 2, 1)):
        match = re.fullmatch(pattern, label)
        if match:
            return {'color_name': match[name_i].strip(), 'color_code': match[code_i].strip().upper()}
    return {'color_name': label, 'color_code': ''} if label else None


def option_rows(raw):
    match = re.search(r"\bvar\s+option_stock_data\s*=\s*('(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")", raw)
    if not match:
        return []
    try:
        data = json.loads(ast.literal_eval(match[1]))
    except (ValueError, SyntaxError):
        return []
    return [v for v in data.values() if isinstance(v, dict)] if isinstance(data, dict) else []


def option_axes(row):
    names = row.get('option_name_original') or []
    values = row.get('option_value_orginal') or row.get('option_value_original') or []
    if not isinstance(names, list) or not isinstance(values, list):
        return None, None
    ci = next((i for i, n in enumerate(names) if COLOR_TITLE.search(str(n))), None)
    si = next((i for i, n in enumerate(names) if SIZE_TITLE.search(str(n))), None)
    color = str(values[ci]).strip() if ci is not None and ci < len(values) else None
    size = str(values[si]).strip() if si is not None and si < len(values) else None
    if ci is not None and ci == si and color and '/' in color:
        color, size = [p.strip() for p in color.split('/', 1)]
    return color, size


def info_rows(soup):
    out = {}
    for tr in soup.select('.infoArea tr, .xans-product-detaildesign tr'):
        th, td = tr.select_one('th'), tr.select_one('td')
        key = re.sub(r'\s+', '', text(th)) if th else ''
        if th and td and key and key not in out:
            out[key] = text(td)  # 콜핑 표 제목은 '모 델 명'처럼 공백이 섞일 수 있음
    return out


def big_variant(url):
    return re.sub(r'/web/product/(extra/)?(medium|small|tiny|list)/', lambda m: '/web/product/' + (m[1] or '') + 'big/', url)


def parse_product(ctx, raw, code, url):
    soup = BeautifulSoup(raw, 'html.parser')
    info = info_rows(soup)
    original = (js_string(raw, 'product_name') or info.get('상품명', '') or text(soup.select_one('.headingArea h2'))
                or text(soup.select_one('.infoArea h2')))
    if not original:
        meta = soup.find('meta', attrs={'property': 'og:title'})
        original = meta.get('content', '') if meta else ''
    custom = info.get('모델명', '') or info.get('자체상품코드', '') or info.get('상품코드', '') or js_string(raw, 'product_code')
    if not (code_token(code, original) or code_token(code, custom)):
        return None  # 상품명·자체상품코드 어디에도 정확한 품번이 없음
    name = re.sub(r'^\s*(\[[^\]]*\]\s*)+', '', original)
    name = re.sub(r'[\s_/(\[-]*(?<![A-Z0-9])' + re.escape(code) + r'(?:[_-][A-Z0-9]{1,4})?(?![A-Z0-9])[)\]]?', ' ', name, flags=re.I)
    for alias in ALIASES:
        name = re.sub(r'^\s*' + re.escape(alias) + r'(?=\s|$)', '', name, flags=re.I)
    name = re.sub(r'\s+', ' ', name).strip(' _-/')
    if not name:
        raise CrawlError('상품명이 비어 있습니다')
    page = url
    for tag in soup.select('link[rel="canonical"], meta[property="og:url"]'):
        value = (tag.get('href') or tag.get('content') or '').strip()
        gid = re.search(r'/product/[^/]+/(\d+)/|product_no=(\d+)', url)
        if value and gid and (gid[1] or gid[2]) in value:
            page = public_url(value)
            break
    colors, links = [], {}
    for row in option_rows(raw):
        color, _ = option_axes(row)
        entry = split_color(color) if color else None
        if entry and entry not in colors:
            colors.append(entry)
    for area in soup.select('[option_title]'):
        if not COLOR_TITLE.search(area.get('option_title', '')):
            continue
        for option in area.select('option, li[option_value], a[option_value]'):
            value = option.get('option_value') or option.get('value') or ''
            if value in ('*', '**', '') and not option.get('option_value'):
                continue
            entry = split_color(option.get('option_value') or text(option))
            if not entry:
                continue
            if entry not in colors:
                colors.append(entry)
            image = option.get('link_image') or ''
            if image and '/web/product/' in image:
                links.setdefault(public_url(image, page), []).append(entry)
    if not colors:
        raise CrawlError('공식 색상 옵션이 없어 색상 후보를 만들 수 없습니다(임의 색상 생성 안 함)')
    gallery = []
    for og in soup.select('meta[property="og:image"]'):
        value = og.get('content', '')
        if '/web/product/' in value:
            gallery.append(public_url(value, page))
    for img in soup.select('img.BigImage, .keyImg img, .xans-product-image img, .xans-product-addimage img, .listImg img'):
        value = img.get('ec-data-src') or img.get('data-src') or img.get('src') or ''
        if '/web/product/' in value and not value.lower().endswith('.gif'):
            gallery.append(big_variant(public_url(value, page)))
    detail = []
    area = soup.select_one('#prdDetail') or soup.select_one('.xans-product-additional') or soup.select_one('.cont_detail')
    if area is not None:
        for img in area.select('img'):
            value = img.get('ec-data-src') or img.get('data-src') or img.get('src') or ''
            if value and not value.startswith('data:') and not SKIP_IMAGE.search(value):
                detail.append(public_url(value, page))
    return dict(product_url=page, product_name=name, original_name=original, colors=colors, links=links,
                gallery=unique(gallery), detail=unique(detail), raw=raw, soup=soup, area=area)


# ───────────────────────── 선택 항목 ─────────────────────────
def color_key(entry):
    return (entry['color_code'] or '', entry['color_name'] if not entry['color_code'] else '')


def collect_optional(ctx, product):
    result, raw = {}, product['raw']
    if ctx.enabled('size') or ctx.enabled('price'):
        by_color = {color_key(c): [] for c in product['colors']}
        for row in option_rows(raw):
            color, size = option_axes(row)
            entry = split_color(color) if color else None
            if entry and color_key(entry) in by_color:
                by_color[color_key(entry)].append((row, size))
        if ctx.enabled('size'):
            sizes = [unique(s for _, s in rows if s) for rows in by_color.values()]
            if sizes and sizes[0] and all(s == sizes[0] for s in sizes):
                result['size'] = ','.join(sizes[0])  # 품절·비노출 포함, 앞자리 0 유지
            else:
                ctx.log('색상별 사이즈가 다르거나 옵션이 없어 공통 사이즈를 확정하지 않습니다(합집합 출력 안 함).', 'WARNING')
        if ctx.enabled('price'):
            node = product['soup'].select_one('#span_product_price_sale') or product['soup'].select_one('#span_product_price_text')
            digits = re.sub(r'[^\d]', '', node.get_text()) if node else ''
            if not digits:  # 이 스킨은 판매가 칸 대신 공식 메타(product:sale_price / price:amount)에 판매가를 둔다
                meta = product['soup'].select_one('meta[property="product:sale_price:amount"]') or product['soup'].select_one('meta[property="product:price:amount"]')
                digits = re.sub(r'\.0+$', '', (meta.get('content') or '').strip()) if meta else ''
                digits = digits if digits.isdigit() else ''
            extras = {str(row.get('option_price')) for rows in by_color.values() for row, _ in rows if row.get('option_price') not in (None, '')}
            if digits and int(digits) > 0 and len(extras) <= 1:
                result['price'] = int(digits)
            else:
                ctx.log('공식 판매가가 없거나 옵션별 가격이 달라 판매가를 빈칸으로 둡니다.', 'WARNING')
    collect_regular_price(ctx, result, raw, 'cafe24')
    if ctx.enabled('category'):
        values = unique(text(li) for li in product['soup'].select('.xans-product-headcategory li')
                        if text(li) not in ('', '홈', 'HOME', 'Home', '현재 위치', '>'))
        if values:
            result['category'] = ' > '.join(values)
        else:
            ctx.log('공식 상품 페이지의 카테고리 경로가 없습니다.', 'WARNING')
    return result


def table_html(table):
    """원본 표의 머리글·rowspan/colspan·단위 텍스트를 보존해 속성을 정리한 표로 재구성."""
    rows = []
    for tr in table.select('tr'):
        cells = []
        for cell in tr.find_all(['th', 'td'], recursive=False):
            span = ''.join(' %s="%s"' % (k, cell.get(k)) for k in ('rowspan', 'colspan') if str(cell.get(k) or '').isdigit() and int(cell.get(k)) > 1)
            cells.append('<%s%s>%s</%s>' % (cell.name, span, html.escape(text(cell)), cell.name))
        if cells and any(re.sub(r'<[^>]+>', '', c).strip() for c in cells):
            rows.append('<tr>' + ''.join(cells) + '</tr>')
    return '<table><tbody>' + ''.join(rows) + '</tbody></table>' if len(rows) >= 2 else ''


def detail_tables(area):
    notice, sizes = [], []
    if area is None:
        return '', ''
    tables = ([area] if area.name == 'table' else []) + area.select('table')  # #desctable 자체를 넘겨도 읽음
    for table in tables:
        pairs = []
        for tr in table.select('tr'):
            # 콜핑 고시표는 th 없이 <td class="td2">모델명</td><td class="td3">값</td> (2026-12-08 BFA3273U 확인)
            cells = tr.find_all(['th', 'td'], recursive=False)
            if len(cells) == 2 and text(cells[0]) and text(cells[1]):
                pairs.append((text(cells[0]), text(cells[1])))
        head = text(table.select_one('tr'))
        if len(pairs) >= 2 and sum(bool(NOTICE_KEYS.search(k)) for k, _ in pairs) >= 2:
            notice = pairs
        elif SIZE_TITLE.search(head):
            grid = table_html(table)
            if grid and grid not in sizes:
                sizes.append(grid)
    notice_html = ('<h3>상품정보고시</h3><table><tbody>' + ''.join('<tr><th>%s</th><td>%s</td></tr>' % (html.escape(k), html.escape(v)) for k, v in notice)
                   + '</tbody></table>') if notice else ''
    size_html = ('<h3>사이즈 정보</h3>' + ''.join(sizes)) if sizes else ''
    return notice_html, size_html


def build_detail(ctx, products):
    images, notice, sizes = [], '', []
    for product in products:
        images += [u for u in product['detail'] if u not in images]
        n, s = detail_tables(product['area'])
        if not n:
            n, _ = detail_tables(product['soup'].select_one('#desctable'))  # 콜핑 상품정보제공고시
        notice = notice or n
        if s and s not in sizes:
            sizes.append(s)
    markup = '<div>' + ''.join('<img src="%s" style="max-width:100%%;display:block;">' % html.escape(u, quote=True) for u in images) + notice + ''.join(sizes) + '</div>'
    compact, overflow = excel_detail(markup)
    if overflow:
        raise CrawlError('상세 HTML이 엑셀 한 셀 한도를 넘습니다(임의로 자르지 않음)')
    if not notice:
        ctx.log('공식 상세에서 상품정보고시 표를 찾지 못했습니다. 상세는 고시 없이 완성합니다.', 'WARNING')
    if not images:
        ctx.log('공식 상세 본문 이미지가 모두 열리지 않음(공식몰 이미지 서버에 파일 없음 등) — 상세는 고시·사이즈 표만', 'WARNING')
    return compact


# ───────────────────────── 이미지: 다운로드·분할·크롭 ─────────────────────────
def load_image(ctx, url, cache):
    if url in cache:
        return None if cache[url] is True else cache[url]  # True = 이미 잘라서 닫은 원본
    try:
        payload = request(ctx, url, MAX_IMAGE, optional=True, site_only=False, timeout=15)
    except CrawlError as exc:
        ctx.log('이미지 다운로드 실패로 이 사진만 제외: ' + str(exc), 'WARNING')
        payload = None
    image = None
    if payload:
        try:
            with Image.open(io.BytesIO(payload)) as opened:
                if opened.format not in ('JPEG', 'PNG', 'WEBP') or getattr(opened, 'is_animated', False) or getattr(opened, 'n_frames', 1) > 1:
                    ctx.log('정지 JPEG/PNG/WebP가 아니어서 제외: ' + url, 'INFO')
                elif opened.width * opened.height > 60_000_000:
                    ctx.log('픽셀 수 초과로 제외: ' + url, 'INFO')
                else:
                    opened.load()
                    image = ImageOps.exif_transpose(opened).convert('RGB')
        except (OSError, ValueError) as exc:
            ctx.log('이미지 해독 실패로 제외(' + str(exc)[:60] + '): ' + url, 'INFO')
    cache[url] = image
    return image


def background(image):
    """원본 맨 위 줄이 한 가지 색이면 그 색을 배경으로 본다. 아니면 흰색."""
    row = image.crop((0, 0, image.width, 1)).resize((32, 1))
    raw = row.tobytes()
    pixels = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 3)]
    if max(max(p[i] for p in pixels) - min(p[i] for p in pixels) for i in range(3)) <= 8 and min(sum(p) for p in pixels) >= 600:
        return tuple(sum(p[i] for p in pixels) // len(pixels) for i in range(3))
    return (255, 255, 255)


def runs_of(counts, threshold, gap):
    out, start, last = [], None, None
    for i, count in enumerate(counts):
        if count > threshold:
            if start is None:
                start = i
            last = i
        elif start is not None and i - last > gap:
            out.append((start, last + 1))
            start = None
    if start is not None:
        out.append((start, last + 1))
    return out


def photo_like(mask, box):
    """내용 밀도: 사진은 배경 아닌 화소가 촘촘하고, 글자·표·실측선 도식은 듬성하다(근사 판정)."""
    counts = row_counts(mask, box)
    return sum(counts) / max(1, (box[2] - box[0]) * (box[3] - box[1]))


def row_counts(mask, box):
    """box 영역의 행별 내용(배경 아닌) 화소 수. C 수준 bytes.count로 계산."""
    piece = mask.crop(box)
    w, h = piece.size
    raw = piece.tobytes()
    piece.close()
    return [raw[y * w:(y + 1) * w].count(255) for y in range(h)]


def col_counts(mask, box):
    piece = mask.crop(box).transpose(Image.Transpose.TRANSPOSE)
    w, h = piece.size
    raw = piece.tobytes()
    piece.close()
    return [raw[y * w:(y + 1) * w].count(255) for y in range(h)]


def split_seams(mask, box, s, depth=0):
    """사진끼리 여백 없이 붙어 있어도 사이의 '거의 흰 가는 선'(행/열 전체가 배경)에서 나눈다. 원본 해상도 기준."""
    l, t, r, b = box
    if depth > 4:
        return [box]
    rows = row_counts(mask, box)
    parts = [(t + a, t + z) for a, z in runs_of(rows, max(1, (r - l) * .03), 0) if z - a >= 60 * s]
    if len(parts) > 1:
        return [x for a, z in parts for x in split_seams(mask, (l, a, r, z), s, depth + 1)]
    cols = col_counts(mask, box)
    parts = [(l + a, l + z) for a, z in runs_of(cols, max(1, (b - t) * .03), 0) if z - a >= 60 * s]
    if len(parts) > 1:
        return [x for a, z in parts for x in split_seams(mask, (a, t, z, b), s, depth + 1)]
    return [box]


def white_extension(mask, inner, outer):
    """outer로 넓힌 부분이 실제 배경(내용 2% 미만)인지. 이웃 사진을 끌어오지 않기 위한 검사."""
    total = sum(row_counts(mask, outer))
    own = sum(row_counts(mask, inner))
    area = (outer[2] - outer[0]) * (outer[3] - outer[1]) - (inner[2] - inner[0]) * (inner[3] - inner[1])
    return area <= 0 or (total - own) <= area * .02


def clean_extension(mask, inner, outer):
    """fit_min 전용 엄격 검사: 넓힌 부분이 실제 배경(내용 0.2% 이하, 가장자리 줄에 글자 없음)인지. 이웃 사진을 끌어오지 않기 위한 검사."""
    total = sum(row_counts(mask, outer))
    own = sum(row_counts(mask, inner))
    area = (outer[2] - outer[0]) * (outer[3] - outer[1]) - (inner[2] - inner[0]) * (inner[3] - inner[1])
    if area <= 0:
        return True
    extra = total - own
    if extra > area * .002:
        return False  # 넓힌 부분에 글자·이웃 사진 등 내용이 있으면 불가
    # 넓힌 가장자리 줄에 글자가 걸치는지(전체 비율은 작아도 한 줄에 몰린 내용)도 확인
    for edge in ((outer[0], outer[1], outer[2], inner[1]), (outer[0], inner[3], outer[2], outer[3]),
                 (outer[0], inner[1], inner[0], inner[3]), (inner[2], inner[1], outer[2], inner[3])):
        if edge[2] > edge[0] and edge[3] > edge[1] and max(row_counts(mask, edge) or [0]) > max(3, (edge[2] - edge[0]) * .02):
            return False
    return True


def fit_min(mask, box, size):
    """500px 미만 변을 주변 '실제 배경'으로만 넓힌다(확대·가짜 여백 없음). 이웃 내용이 들어오면 None."""
    width, height = size
    l, t, r, b = box
    if r - l < 500:
        if width < 500:
            return None
        nl = max(0, min(l - (500 - (r - l)) // 2, width - 500))
        l, r = nl, nl + 500
    if b - t < 500:
        if height < 500:
            return None
        nt = max(0, min(t - (500 - (b - t)) // 2, height - 500))
        t, b = nt, nt + 500
    out = (l, t, r, b)
    if out == tuple(box):
        return out
    return out if clean_extension(mask, tuple(box), out) else None


def fit_ratio(mask, box, size):
    """비율 1.8 초과 컷은 실제 배경 화소로만 짧은 변을 넓힌다(가짜 여백·확대 없음). 불가능하면 None."""
    width, height = size
    l, t, r, b = box
    bw, bh = r - l, b - t
    if bh / bw > 1.8:
        need = int(bh / 1.8) + 1
        if need > width:
            return None
        nl = max(0, min(l - (need - bw) // 2, width - need))
        out = (nl, t, nl + need, b)
    elif bw / bh > 1.8:
        need = int(bw / 1.8) + 1
        if need > height:
            return None
        nt = max(0, min(t - (need - bh) // 2, height - need))
        out = (l, nt, r, nt + need)
    else:
        return box
    return out if white_extension(mask, box, out) else None


_LAB = {}


def lab(rgb):
    """sRGB(0~255) → CIELAB(D65). 4단계 양자화 캐시."""
    key = (rgb[0] >> 2, rgb[1] >> 2, rgb[2] >> 2)
    hit = _LAB.get(key)
    if hit is None:
        lin = []
        for v in key:
            c = (v * 4 + 2) / 255
            lin.append(c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4)
        r, g, b = lin
        x = (r * .4124 + g * .3576 + b * .1805) / .95047
        y = r * .2126 + g * .7152 + b * .0722
        z = (r * .0193 + g * .1192 + b * .9505) / 1.08883
        f = [t ** (1 / 3) if t > .008856 else 7.787 * t + 16 / 116 for t in (x, y, z)]
        hit = (116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2]))
        _LAB[key] = hit
    return hit


def delta(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** .5


def color_profile(image, box, bg):
    """box 안 '배경이 아닌' 화소의 CIELAB 분포 {양자화 Lab: 개수}. 작은 사본(긴 변 160px)으로 계산."""
    piece = image.crop(tuple(box)) if box else image.copy()
    piece.thumbnail((160, 160))
    raw = piece.tobytes()
    piece.close()
    base, white = lab(bg), lab((255, 255, 255))
    counts = {}
    for i in range(0, len(raw), 3):
        value = lab(raw[i:i + 3])
        if delta(value, base) <= 6 or delta(value, white) <= 6:  # 배경색(맨 위 줄)과 흰 여백은 상품 색에서 제외
            continue
        key = (round(value[0] / 2) * 2, round(value[1] / 2) * 2, round(value[2] / 2) * 2)
        counts[key] = counts.get(key, 0) + 1
    return counts


def profile_center(counts):
    """스와치 대표 색: 전경 화소 L·a·b 각각의 중앙값."""
    total = sum(counts.values())
    if total < 50:
        return None
    center = []
    for axis in range(3):
        acc = 0
        for key, n in sorted(counts.items(), key=lambda kv: kv[0][axis]):
            acc += n
            if acc * 2 >= total:
                center.append(key[axis])
                break
    return tuple(center)


def share_near(counts, center):
    total = sum(counts.values())
    if not total:
        return 0.0
    return sum(n for key, n in counts.items() if delta(key, center) < SWATCH_DELTA) / total


def label_key(labels, label, box):
    if label is None:
        return None
    words = labels[label][1]
    if len(words) == 1:
        return (label, 0)
    overlaps = [max(0, min(box[2], w[2]) - max(box[0], w[0])) for w in words]
    best = max(range(len(words)), key=lambda k: overlaps[k])
    if overlaps[best] > 0 and sorted(overlaps)[-2:][0] < overlaps[best]:
        return (label, best)
    return None


def nearest_labels(events, labels, i):
    """i번째 사진 기준 위·아래로 가장 가까운 글자 띠(사진 아닌 큰 영역은 넘지 않음)를 세로 거리순으로. 같으면 위 먼저."""
    box, found = events[i][1], []
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(events) and events[j][0] != 'reset':
            if events[j][0] == 'label':
                band = labels[events[j][1]][0]
                gap = box[1] - band[3] if step < 0 else band[1] - box[3]
                found.append((max(0, gap), step, events[j][1]))
                break
            j += step
    return [label for _, _, label in sorted(found)]


def label_gaps(events, labels, i):
    """nearest_labels와 같은 후보의 {글자 띠: 세로 거리}."""
    box, gaps = events[i][1], {}
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(events) and events[j][0] != 'reset':
            if events[j][0] == 'label':
                band = labels[events[j][1]][0]
                gaps[events[j][1]] = max(0, box[1] - band[3] if step < 0 else band[1] - box[3])
                break
            j += step
    return gaps


def unclaimed(items, claimed=None):
    """두 번째 후보(더 먼 글자)는 다른 사진의 1순위 글자가 아닐 때만 남긴다. 자기 색상명을 못 읽은 사진이 이웃 사진의 색상명을 빌려오지 않게."""
    if claimed is None:
        claimed = {near[0] for _, near in items if near}
    return [(box, near[:1] + [k for k in near[1:] if k not in claimed]) for box, near in items]


def segment(image):
    """원본 해상도에서
    ① 전체 폭 배경 여백(가로 띠)으로 블록을 나누고 ② 블록 안 세로 여백으로 나란한 사진을 나누고
    ③ 여백 없이 붙은 사진은 사이의 가는 흰 선에서 다시 나눈다.
    낮은 글자 띠는 색상명 후보로 모으고, 띠 안의 단어 덩어리(열)별로 위치를 기록한다.
    반환: (photos=[(box, (띠번호, 단어번호)|None)], labels=[(띠 box, [단어 box...])])"""
    width, height = image.size
    s = width / 1000
    bg = Image.new('RGB', image.size, background(image))
    mask = ImageChops.difference(image, bg).convert('L').point(lambda p: 255 if p > 24 else 0)
    bg.close()
    events, labels = [], []
    try:
        rows = row_counts(mask, (0, 0, width, height))
        for top, bottom in runs_of(rows, max(4, width * .01), int(10 * s)):
            whole = mask.crop((0, top, width, bottom)).getbbox()
            if not whole:
                continue
            if bottom - top < 120 * s:
                if 8 * s <= bottom - top and width * .03 <= whole[2] - whole[0] <= width * .85:
                    pad = int(12 * s)
                    band = (0, max(0, top - pad), width, min(height, bottom + pad))
                    words = [(max(0, a - pad), band[1], min(width, z + pad), band[3])
                             for a, z in runs_of(col_counts(mask, (0, top, width, bottom)), 0, int(15 * s))]
                    labels.append((band, words))
                    events.append(('label', len(labels) - 1))
                continue
            found = False
            for left, right in runs_of(col_counts(mask, (0, top, width, bottom)), 1, int(10 * s)):
                # 폭 20% 미만 좁은 열도 사진 후보로 둔다: 500px 미만이라 저장은 안 되고, 색상명 아래면 ③ 스와치 기준색으로만 쓰인다.
                for piece in split_seams(mask, (left, top, right, bottom), s):
                    inner = mask.crop(piece).getbbox()
                    if not inner:
                        continue
                    box = (piece[0] + inner[0], piece[1] + inner[1], piece[0] + inner[2], piece[1] + inner[3])
                    if box[3] - box[1] < 120 * s or photo_like(mask, box) < .22:
                        continue  # 글자·표·실측선 도식처럼 듬성한 영역
                    pad = int(8 * s)
                    padded = (max(piece[0], box[0] - pad), max(piece[1], box[1] - pad), min(piece[2], box[2] + pad), min(piece[3], box[3] + pad))
                    events.append(('photo', padded))
                    found = True
            if not found:
                events.append(('reset', None))  # 사진이 아닌 큰 영역(실측표 등)에서 색상명의 범위를 끊는다
        # 색상명 → 사진 연결: 사진마다 위·아래 중 가장 가까운 글자 띠부터 후보(콜핑은 라인업 아래 '블랙_BLK' 식)
        photos = [(value, nearest_labels(events, labels, i), label_gaps(events, labels, i)) for i, (kind, value) in enumerate(events) if kind == 'photo']
        # 콜핑: 라인업 아래 글자 띠('블랙_BLK …')는 바로 위 라인업 몫. 그 띠에서 더 멀리 떨어진 다음 컷(디테일 등)은 빌려오지 않는다.
        closest = {}
        for _, near, gaps in photos:
            for label in near:
                closest[label] = min(closest.get(label, gaps[label]), gaps[label])
        photos = [(box, [label for label in near if gaps[label] <= closest[label] + 30 * s]) for box, near, gaps in photos]
        out, refs = [], []
        for box, near in photos:
            fitted = fit_ratio(mask, box, image.size)
            if fitted is not None and min(fitted[2] - fitted[0], fitted[3] - fitted[1]) < 500:
                fitted = fit_min(mask, fitted, image.size)  # 500px 미만 변은 주변 실제 배경으로만 넓힘(확대 없음)
            if fitted is None or min(fitted[2] - fitted[0], fitted[3] - fitted[1]) < 500:
                # 500px 미만은 저장하지 않음. 색상명 가까이 있는 작은 사진(스와치)은 ③ 추천 기준색으로만 쓴다.
                keys = [k for k in (label_key(labels, label, box) for label in near) if k is not None]
                if keys:
                    refs.append((tuple(int(v) for v in box), keys))
                continue
            out.append((tuple(int(v) for v in fitted), [k for k in (label_key(labels, label, fitted) for label in near) if k is not None]))
        claimed = {near[0] for _, near in out + refs if near}
        return unclaimed(out, claimed), labels, unclaimed(refs, claimed)
    finally:
        mask.close()


def ocr_tiles(ctx, tiles, work):
    """Windows 기본 OCR로 글자 띠들을 한 번에 읽는다(상품당 PowerShell 1회). 윈도우가 아니거나 실패하면 빈 결과(→ 미매핑)."""
    if not tiles:
        return {}
    if os.name != 'nt':
        ctx.log('Windows가 아니어서 색상명 OCR을 건너뜁니다 → 사진은 수동 매핑', 'INFO')
        return {}
    if len(tiles) > MAX_OCR_TILES:
        ctx.log('색상명 후보 띠가 ' + str(len(tiles)) + '개로 많아 앞 ' + str(MAX_OCR_TILES) + '개만 OCR합니다(나머지 컷은 수동 매핑)', 'WARNING')
        tiles = tiles[:MAX_OCR_TILES]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    items = []
    for i, tile in enumerate(tiles):
        ctx.checkpoint()
        factor = min(2.0, 2400 / tile.width, 3500 / max(1, tile.height))
        big = tile.resize((max(1, round(tile.width * factor)), max(1, round(tile.height * factor))), Image.Resampling.LANCZOS)
        path = work / ('label_' + str(i) + '.png')
        big.save(path)
        big.close()
        items.append({'index': i, 'path': str(path.resolve())})
    script = work / 'recognize.ps1'
    script.write_text(POWERSHELL_OCR, encoding='utf-8-sig')
    manifest = work / 'ocr_input.json'
    manifest.write_text(json.dumps(items, ensure_ascii=False), encoding='utf-8')
    command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script.resolve()), '-Manifest', str(manifest.resolve())]
    texts = {}
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(command, stdout=stdout, stderr=stderr, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        deadline = time.monotonic() + min(120, 40 + len(items) * 2)
        try:
            while process.poll() is None:
                ctx.checkpoint()
                if time.monotonic() > deadline:
                    raise CrawlError('Windows OCR 시간 초과')
                time.sleep(.1)
            stdout.seek(0)
            stderr.seek(0)
            output = stdout.read().decode('utf-8-sig', errors='replace')
            if process.returncode:
                raise CrawlError('Windows OCR 실패: ' + stderr.read().decode('utf-8', errors='replace')[:300])
            result = json.loads(output)
            for item in result if isinstance(result, list) else [result]:
                texts[int(item['index'])] = str(item.get('text') or '')
                if item.get('error'):
                    ctx.log('OCR 오류(해당 띠 미매핑): ' + str(item['error'])[:200], 'WARNING')
        except (CrawlError, ValueError, OSError, KeyError) as exc:
            ctx.log(str(exc) + ' → 사진은 수동 매핑', 'WARNING')
            return {}
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
    return texts


def match_color(recognized, colors):
    """OCR 글자를 공식 색상 옵션(정답지)과 대조. 정확 일치 우선, 없으면 오인식 1~2글자 수준의 유사 일치(0.8 이상).
    정확히 한 색상만 남을 때만 그 색상, 아니면 (None, 사유)."""
    upper = recognized.upper()
    tokens = set(re.findall(r'[A-Z0-9]+', upper))
    words = set(re.findall(r'[가-힣]+', recognized))
    words |= {re.sub(r'(컬러|색상|색)$', '', w) for w in words}
    exact, near = [], []
    for color in colors:
        name, code = color['color_name'].strip(), color['color_code'].strip().upper()
        reasons = []
        if code and code in tokens:
            reasons.append('코드 ' + code)
        if name and (name in words or name.upper() in tokens):
            reasons.append('이름 ' + name)
        elif name in TRANSLIT and TRANSLIT[name] in tokens:
            reasons.append('영문 표기 ' + TRANSLIT[name] + '=' + name)
        elif any(TRANSLIT.get(w) == english(name) for w in words):
            # 콜핑: 옵션은 영문(BLACK), 상세 글자는 '블랙_BLK' → 고정 음역표로만 대조
            reasons.append('한글 표기 ' + next(w for w in words if TRANSLIT.get(w) == english(name)) + '=' + name)
        elif any(ABBR.get(t) == english(name) for t in tokens):
            reasons.append('약어 ' + next(t for t in tokens if ABBR.get(t) == english(name)) + '=' + name)
        if reasons:
            exact.append((color, ', '.join(reasons)))
            continue
        targets = [t for t in ([name.upper()] if re.fullmatch(r'[A-Z0-9 ]+', name.upper()) else []) + ([TRANSLIT[name]] if name in TRANSLIT else []) if len(t) >= 4]
        best = (0.0, '')
        for target in targets:
            for token in tokens:
                if len(token) >= 3:
                    score = difflib.SequenceMatcher(None, token, target).ratio()
                    best = max(best, (score, token + '≈' + target))
        for word in words:
            if len(name) >= 2 and re.fullmatch(r'[가-힣]+', name) and len(word) >= 2:
                score = difflib.SequenceMatcher(None, word, name).ratio()
                best = max(best, (score, word + '≈' + name))
        if best[0] >= .8:
            near.append((color, best))
    if len(exact) == 1:
        return exact[0][0], exact[0][1]
    if exact:
        return None, '여러 색상 동시 일치'
    near.sort(key=lambda x: -x[1][0])
    if len(near) == 1 or (len(near) > 1 and near[0][1][0] - near[1][1][0] >= .1):
        color, (score, how) = near[0]
        return color, '유사 일치 ' + how + ' (' + format(score, '.2f') + ')'
    return None, ('유사 색상 여러 개' if near else '')


def save_cut(ctx, image, box, seen):
    try:
        path = ctx.save_image(image, crop=box)
    except ValueError as exc:
        ctx.log('저장 규격 미달로 제외: ' + str(exc), 'INFO')
        return None
    if path.name in seen:
        return None
    seen.add(path.name)
    return path


def cuts_from(ctx, url, image, seen, tiles=None, split=False, swatches=None):
    """한 원본에서 개별 컷 목록 [(path, box, 글자 타일 번호|None)].
    갤러리 사진(split=False)은 통째로. 공식 상세 이미지(split=True)는 여백·가는 흰 선 경계로 나눠 2컷 이상이면 그 컷들,
    아니면 원본이 개별 컷 규격일 때만 통째. 색상명 후보 글자는 tiles에 모아 나중에 한 번에 OCR."""
    w, h = image.size
    whole_ok = min(w, h) >= 500 and max(w, h) / min(w, h) <= 1.8
    photos, labels, refs = (segment(image) if split else ([], [], []))
    bg = background(image)
    keys = {}
    if tiles is not None and swatches is not None:
        for box, near in refs:  # ③ 스와치: 색상명 글자는 OCR 대기열에, 상품 색은 기준색으로
            center = profile_center(color_profile(image, box, bg))
            if center is None:
                continue
            for key in near:
                if key not in keys:
                    keys[key] = len(tiles)
                    label, word = key
                    tiles.append((image.crop(tuple(labels[label][1][word])), url, labels[label][1][word]))
            swatches.append({'tiles': [keys[k] for k in near], 'tile': None, 'center': center, 'box': list(box), 'source': url})
    if len(photos) < 2:
        if whole_ok:
            path = save_cut(ctx, image, None, seen)
            return [(path, None, [], color_profile(image, None, bg))] if path else []
        if split and not photos:
            ctx.log('여백 경계로 안전하게 나눌 수 있는 개별 컷이 없어 제외: ' + url, 'INFO')
        if not photos:
            return []
    if tiles is not None:
        for key in sorted({key for _, near in photos for key in near} - set(keys)):
            keys[key] = len(tiles)
            label, word = key
            tiles.append((image.crop(tuple(labels[label][1][word])), url, labels[label][1][word]))
    out = []
    for box, near in photos:
        ctx.checkpoint()
        path = save_cut(ctx, image, list(box), seen)
        if path:
            profile = color_profile(image, box, bg)
            tiles_near = [keys[k] for k in near if k in keys]
            out.append((path, list(box), tiles_near, profile))
            center = profile_center(profile) if tiles_near and swatches is not None else None
            if center is not None:  # 색상명이 붙은 저장 컷도 OCR로 색상이 확정되면 추천 기준색으로 쓴다
                swatches.append({'tiles': tiles_near, 'tile': None, 'center': center, 'box': list(box), 'source': url, 'cut': True})
    return out


def release(cache, image):
    for key, value in cache.items():
        if value is image:
            cache[key] = True
    image.close()


def recommend(ctx, pending, swatches, decided):
    """③ 스와치 추천. OCR로 색상이 확정된 스와치(또는 색상명이 붙은 저장 컷)의 상품 색을 기준으로, 아직 미매핑인 컷의 상품 색 화소 비율을 비교.
    1위 비율 ≥ SWATCH_MIN_SHARE 이고 2위의 SWATCH_MARGIN배 이상일 때만 1위 색상으로 미리 선택(사용자가 수정 가능).
    색상명을 못 읽은 스와치도 경쟁 후보로 남겨, 그 스와치가 1위면 미매핑."""
    if not swatches:
        return
    named = [s for s in swatches if s['tile'] in decided]
    if not named:
        ctx.log('색상명을 읽은 스와치가 없어 스와치 추천을 건너뜁니다 → 수동 매핑', 'INFO')
        return
    candidates = {}  # 같은 색상의 스와치가 여러 개면(여러 상품 링크) 가장 높은 비율 사용
    for s in swatches:
        if s['tile'] in decided:
            color = decided[s['tile']][0]
            group = 'color:' + color['color_name'] + '/' + color['color_code']
        else:
            color, group = None, 'unknown:' + str(id(s))
        candidates.setdefault(group, []).append((s, color))
    picked = 0
    for entry in pending:
        if entry[1] is not None or not entry[6]:
            continue
        scores = []
        for group, items in candidates.items():
            best = max(((share_near(entry[6], s['center']), s, color) for s, color in items), key=lambda x: x[0])
            scores.append(best)
        scores.sort(key=lambda x: -x[0])
        top, swatch, color = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0.0
        if color is None or top < SWATCH_MIN_SHARE or top < second * SWATCH_MARGIN:
            continue
        rival = ''
        if len(scores) > 1:
            rival = ', 2위 ' + (scores[1][2]['color_name'] if scores[1][2] else '글자 없는 스와치') + ' ' + format(second, '.2f')
        entry[1] = color
        entry[2] = ('OCR 스와치 추천(색감 비교·수정 가능): ' + decided[swatch['tile']][1].split(' / ')[0] +
                    ' → 기준 사진(' + ('색상명 붙은 컷 ' if swatch.get('cut') else '스와치 ') + str(swatch['box']) + ')의 상품 색과 같은 화소 비율 ' + format(top, '.2f') + rival)
        picked += 1
    ctx.log('스와치 추천으로 미리 선택한 컷: ' + str(picked) + '장 (색상 매핑 화면에서 수정 가능)', 'INFO')


def nearest_decided(candidates, decided, conflict):
    """가까운 글자 띠부터: 공식 색상 하나와 맞으면 그 띠, 여러 색과 겹치면 중단(None), 색상과 무관한 글자면 다음 후보."""
    for key in candidates:
        if key in decided:
            return key
        if key in conflict:
            return None
    return None


# ───────────────────────── 진입점 ─────────────────────────
def crawl(ctx):
    code = re.sub(r'[\s-]+', '', str(ctx.product_code)).upper()
    if not re.fullmatch(r'[A-Z0-9]{5,20}', code):
        ctx.fail_item('품번 형식 오류: 모델명(예: KVP9610M)')
        raise CrawlError('품번 형식 오류')
    if not (ctx.enabled('main_image') or ctx.enabled('additional_images')):
        ctx.fail_item('이미지 저장 유형은 대표이미지 또는 추가이미지 선택이 필요합니다.')
        raise CrawlError('이미지 항목 미선택')
    ctx.log('콜핑 OCR 추천 버전: ' + REVISION, 'INFO')
    ctx.stage('콜핑몰 모델명 검색: ' + code)
    try:
        links = find_products(ctx, code)
    except (CrawlError, OSError, ValueError) as exc:
        ctx.fail_item('공식 검색 실패: ' + str(exc))
        raise
    if not links:
        ctx.fail_item('공식 검색에 정확히 일치하는 품번이 없습니다: ' + code)
        raise CrawlError('검색 결과 없음')
    products, failures = [], []
    for gid, href in links:
        ctx.checkpoint()
        try:
            raw = request(ctx, href, optional=True) or request(ctx, ORIGIN + '/product/detail.html?product_no=' + gid)
            raw = decode(raw)
            product = parse_product(ctx, raw, code, href)
            if product is None:
                ctx.log('상세의 모델명·상품명에 품번이 없어 제외: ' + href, 'INFO')
                continue
            product['optional'] = collect_optional(ctx, product)
            products.append(product)
        except (CrawlError, OSError, ValueError) as exc:
            failures.append(href + ' / ' + str(exc))
            ctx.log(href + ' 실패: ' + str(exc), 'ERROR')
    if not products:
        ctx.fail_item('정확한 공식 상품 정보를 확인할 수 없습니다' + (': ' + ' / '.join(failures[-2:]) if failures else ''))
        raise CrawlError('정확한 상품 없음')
    colors = []
    for product in products:
        colors += [c for c in product['colors'] if c not in colors]
    common = {}
    for field in ('size', 'price', 'category'):
        if ctx.enabled(field):
            values = [p['optional'].get(field) for p in products]
            if values and values[0] not in (None, '') and all(v == values[0] for v in values):
                common[field] = values[0]
            else:
                ctx.log('상품 링크 간 공통 ' + field + ' 값이 없거나 달라 빈칸으로 둡니다.', 'WARNING')
    merge_regular_prices(ctx, common, [p['optional'] for p in products])
    cache, seen, pending = {}, set(), []
    work = Path(ctx.output_dir) / '_kolping_ocr' / str(ctx.task_id)
    ctx.stage('갤러리·상세 이미지 다운로드 및 개별 컷 저장')
    # 1) 색상 옵션 link_image: 공식 옵션 ↔ 이미지 DOM 연결이 있는 사진만 사전 매핑
    linked = set()
    for product in products:
        for url, entries in product['links'].items():
            ctx.checkpoint()
            linked.add(url)
            image = load_image(ctx, big_variant(url), cache) or load_image(ctx, url, cache)
            if image is None:
                continue
            mapped = entries[0] if len({color_key(e) for e in entries}) == 1 else None
            evidence = ('Cafe24 색상 옵션 "' + mapped['color_name'] + (' (' + mapped['color_code'] + ')' if mapped['color_code'] else '') +
                        '"의 공식 link_image: ' + url) if mapped else ''
            for path, box, _, profile in cuts_from(ctx, url, image, seen):
                pending.append([path, mapped, evidence, url, box, [], profile])
            release(cache, image)
    # 2) 갤러리(미매핑) + 상세 통이미지(색상명 띠 OCR 일치 시에만 사전 매핑). 색감·파일명으로 추측 안 함
    sources = unique(u for product in products for u in product['gallery'] + product['detail'] if u not in linked)
    detail_urls = {u for product in products for u in product['detail']}
    tiles, swatches = [], []
    for n, url in enumerate(sources, 1):
        ctx.stage('이미지 ' + str(n) + '/' + str(len(sources)) + ' 다운로드·컷 저장')
        image = load_image(ctx, url, cache)
        if image is not None:
            for path, box, key, profile in cuts_from(ctx, url, image, seen, tiles, split=url in detail_urls, swatches=swatches):
                pending.append([path, None, '', url, box, key, profile])
            release(cache, image)
    if tiles:
        ctx.stage('색상명 글자 띠 OCR (' + str(len(tiles)) + '개, 1회 실행)')
        texts = ocr_tiles(ctx, [t for t, _, _ in tiles], work)
        decided, conflict = {}, set()
        for key, (tile, source, ybox) in enumerate(tiles):
            tile.close()
            if key not in texts:
                continue
            color, why = match_color(texts[key], colors)
            if color:
                decided[key] = (color, 'Windows OCR "' + re.sub(r'\s+', ' ', texts[key]).strip()[:60] + '" → ' + why +
                                ' / 사진과 가장 가까운 글자 띠 y=' + str(ybox[1]) + '~' + str(ybox[3]) + ' / ' + source)
            else:
                if why:  # 여러 색이 동시에 맞은 글자: 더 먼 글자로 넘어가지 않고 미매핑
                    conflict.add(key)
                ctx.log('색상명 띠 OCR "' + texts[key].strip()[:40] + '" ' + (why or '공식 색상과 불일치') + ' → 아래 컷은 수동 매핑', 'INFO')
        for entry in pending:
            hit = nearest_decided(entry[5], decided, conflict)
            if hit is not None:
                entry[1], entry[2] = decided[hit]
        for s in swatches:
            s['tile'] = nearest_decided(s['tiles'], decided, conflict)
        swatches[:] = [s for s in swatches if not s.get('cut') or s['tile'] is not None]  # 색상 미확정 컷은 기준에서 제외
        recommend(ctx, pending, swatches, decided)
    if not pending:
        ctx.fail_item('규격(양변 500px·비율 1.8 이하)을 통과한 개별 상품 컷이 없습니다.')
        raise CrawlError('개별 컷 없음')
    base = dict(product_code=code, product_name=products[0]['product_name'], product_url=products[0]['product_url'], **common)
    base['원본 상품명'] = '\n'.join(unique(p['original_name'] for p in products))
    if ctx.enabled('detail_page'):
        for product in products:  # 실제로 열리지 않은 상세 이미지는 HTML에서 제외
            product['detail'] = [u for u in product['detail'] if u not in cache or cache[u] is not None]
        try:
            base['detail_page'] = build_detail(ctx, products)
        except CrawlError as exc:
            ctx.fail_item(str(exc))
            raise
    for path, mapped, evidence, source, box, _, _ in pending:
        ctx.checkpoint()
        record = dict(base)
        record['크롭 원본 이미지'] = source
        record['크롭 좌표'] = json.dumps(box) if box else ''
        record['OCR 근거'] = evidence if evidence.startswith(('Windows OCR', 'OCR 스와치 추천')) else ''
        ctx.emit_local_image(record, colors, path, mapped_color=mapped, mapping_evidence=evidence,
                             shared_detail_html=base.get('detail_page', ''))
    if failures:
        ctx.fail_item('일부 공식 상품 링크 수집 실패: ' + ' / '.join(failures))
    ctx.log(code + ': 개별 컷 ' + str(len(pending)) + '장 전달. 색상 매핑하기에서 사진을 분류하세요.', 'SUCCESS')
