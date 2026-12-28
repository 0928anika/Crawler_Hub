"""SG Mall product lookup and ab.f.z color/size collection."""
import json
import re
from io import BytesIO
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

import bassohomme_official as sg
from crawler_rules import clean_product_name
from regular_price import amount, collect_regular_price

PORTAL_API_VERSION = 1
STYLE = r'(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{3,30}[A-Z0-9]'
INPUT = re.compile(r'(' + STYLE + r')(?:_([A-Z0-9]{1,8}))?', re.I)
LINK = r'https://official-sg\.co\.kr/product/(?:[^/?#]+/\d+/?(?:[/?#][^\s]*)?|detail\.html\?[^\s]+)'
COLOR = {'색상', '컬러', '색상명', 'COLOR', 'COLOUR'}
SIZE = {'사이즈', 'SIZE', '크기'}
LABEL = re.compile(r'^\s*\[\s*(?:ab[. ]*f[. ]*z|에이비에프지)(?:\s*[/_-][^]]*)?\s*\]\s*', re.I)


def resolve(ctx):
    value = ctx.product_code.strip()
    if re.fullmatch(LINK, value, re.I):
        # Only use the numeric ID. A pasted URL never determines the request host.
        parts = urlsplit(value.lower())
        path = re.fullmatch(r'/product/[^/]+/(\d+)(?:/.*)?', parts.path)
        number = path[1] if path else parse_qs(parts.query).get('product_no', [''])[0]
        if not number.isascii() or not number.isdigit():
            raise sg.ProductError('SG Mall 상품번호가 포함된 상세 링크를 입력하세요.')
        return number, None, None
    match = INPUT.fullmatch(value.upper())
    if not match:
        raise sg.ProductError('품번 또는 SG Mall 상품 링크를 입력하세요. 예) AFA1HJ10A, AFA1HJ10A_BK')
    code, requested = match.groups()
    ctx.stage(code + ' · SG Mall 전체 품번 검색')
    numbers = sg.search_hits(ctx, code)
    if not numbers:
        raise sg.ProductError(code + ' · SG Mall 전체 검색에 정확히 일치하는 품번이 없습니다.')
    if len(numbers) != 1:
        raise sg.ProductError(code + ' · 동일 품번 상품이 여러 개입니다. 원하는 상품 링크를 입력하세요. 상품번호 ' +
                              ', '.join(sorted(numbers)))
    return numbers.pop(), code, requested


def identity(doc, number, code):
    title = sg.text(doc.select_one('.headingArea h1, .headingArea h2'))
    if not code:
        match = re.search(r'(?:^|[\s(\[])(' + STYLE + r')[)\]]?\s*$', title, re.I)
        code = match[1].upper() if match else ''
    if sg.meta(doc, 'product:productId') != number or not code or not sg.has_code(title, code):
        raise sg.ProductError('SG Mall 상품번호 또는 상세 품번 불일치 · ' + (code or number))
    name = re.sub(r'(?<![A-Z0-9])' + re.escape(code) + r'(?![A-Z0-9])', '', LABEL.sub('', title), flags=re.I)
    name = clean_product_name(name, ['ab.f.z', 'abf.z', 'abfz', '에이비에프지'], [])
    if not name:
        raise sg.ProductError(code + ' · 공식 상품명 누락')
    return code, name, title


def split_color(label):
    label = label.strip()
    pair = re.fullmatch(r'(.+?)\s*[\[(]([A-Za-z0-9]{1,8})[\])]', label)
    if pair:
        return pair[1].strip(), pair[2].upper()
    if re.fullmatch('[A-Z0-9]{1,2}', label):
        return '', label
    return label, ''


def stock_rows(doc):
    # JSON-LD omits sold-out variants. Use the primary option matrix, including
    # options currently marked is_selling=F. Cafe24 spells "orginal" both ways.
    for script in doc.select('script:not([src])'):
        match = re.search(r"""\bvar\s+option_stock_data\s*=\s*'((?:\\.|[^'\\])*)'""", script.get_text())
        if not match:
            continue
        try:
            data = json.loads(json.loads('"' + match[1] + '"'))
        except ValueError as exc:
            raise sg.ProductError('공식 색상·사이즈 조합을 읽지 못했습니다.') from exc
        if isinstance(data, dict) and all(isinstance(row, dict) for row in data.values()):
            return list(data.values())
        raise sg.ProductError('공식 옵션 데이터 형식이 변경됐습니다.')
    return []


def palette(doc, include_size=True):
    labels = sg.options(doc, COLOR)
    sizes = sg.options(doc, SIZE) if include_size else []
    by_label = {label: [] for label in labels}
    stock = stock_rows(doc) if include_size or not labels else []
    for entry in stock:
        names = entry.get('option_name_original', [])
        values = entry.get('option_value_orginal') or entry.get('option_value_original') or []
        if not isinstance(names, list) or not isinstance(values, list) or len(names) != len(values):
            raise sg.ProductError('공식 옵션 이름과 값이 일치하지 않습니다.')
        fields = {str(k).strip().upper(): str(v).strip() for k, v in zip(names, values)}
        label = next((v for k, v in fields.items() if k in COLOR), '')
        size = next((v for k, v in fields.items() if k in SIZE), '')
        if not label or (labels and label not in by_label):
            continue
        group = by_label.setdefault(label, [])
        if size and size not in group:
            group.append(size)
    if not by_label:
        raise sg.ProductError('공식 색상 옵션을 확인할 수 없습니다.')
    result = []
    for label, group in by_label.items():
        if not group and not stock and (len(by_label) == 1 or len(sizes) == 1):
            group = sizes
        name, code = split_color(label)
        ordered = [s for s in sizes if s in group] + [s for s in group if s not in sizes]
        option = dict(color_name=name, color_code=code)
        if include_size:
            option['size'] = ','.join(ordered)
        result.append(option)
    return result


def product_fields(ctx, doc, code, url, name, title):
    row = dict(product_code=code, product_name=name, product_url=url, **{'원본 상품명': title})
    if ctx.enabled('category'):
        ignore = {'홈', '신상품', 'WOMENS', 'MENS', '베스트', '기획전', 'ALL', 'ABF.Z', 'AB.F.Z', 'ABFZ'}
        path = [sg.text(a) for a in doc.select('.path a')]
        row['category'] = ' > '.join(p for p in path if p and p.upper() not in ignore)
    if ctx.enabled('price'):
        row['price'] = (amount(sg.meta(doc, 'product:sale_price:amount'))
                        or amount(sg.text(doc.select_one('#span_product_price_text')))
                        or amount(sg.meta(doc, 'product:price:amount')))
        if row['price'] is None:
            ctx.log('공식 판매가 미확인 · 빈칸으로 유지', 'WARNING')
    collect_regular_price(ctx, row, doc, 'cafe24')
    return row


def body_url(doc, code):
    for node in doc.select('#prdDetail img'):
        src = node.get('ec-data-src') or node.get('data-src') or node.get('src') or ''
        p = urlsplit(urljoin(sg.SITE, src))
        if (p.scheme in ('http', 'https') and p.netloc in
                ('sgsegye.cafe24.com', 'www.sgsegye.com', 'ecimg.cafe24img.com', 'official-sg.co.kr')
                and re.fullmatch(re.escape(code) + r'\.(?:jpe?g|png|webp)', unquote(p.path.split('/')[-1]), re.I)):
            return p._replace(scheme='https', fragment='').geturl()
    return ''


def blocks(image):
    """Return ink bands surrounded by white space, at source resolution."""
    mask = image.convert('L').point([255 if x < 233 else 0 for x in range(256)])
    rows = mask.resize((1, mask.height), Image.Resampling.BOX).tobytes()
    return [(m.start(), m.end()) for m in re.finditer(rb'[\x04-\xff]{8,}', rows)]


def caption_mask(image):
    # SG prints "한글 / ENGLISH" above a pair. Split on the isolated slash,
    # never on a space inside a multi-word color such as LIGHT BLUE.
    mask = image.convert('L').point([255 if x < 128 else 0 for x in range(256)])
    if not mask.getbbox():
        return None
    mask = mask.crop(mask.getbbox())
    columns = mask.resize((mask.width, 1), Image.Resampling.BOX).tobytes()
    for part in re.finditer(rb'\x00{6,}([^\x00]{6,13})\x00{6,}', columns):
        l, r = part.span(1)
        slash = mask.crop((l, 0, r, mask.height)).resize((2, 2), Image.Resampling.BOX)
        if slash.getpixel((0, 1)) > slash.getpixel((0, 0)) + 40 and \
                slash.getpixel((1, 0)) > slash.getpixel((1, 1)) + 40:
            word = mask.crop((part.end(), 0, mask.width, mask.height))
            if word.getbbox():
                return word.crop(word.getbbox())
    return None


def label_match(mask, colors):
    """Compare the complete printed word with the official options using Pillow.
    Only suggest a unique, close match. Never infer color from garment pixels.
    """
    if mask is None:
        return None
    try:
        font = ImageFont.load_default(size=38)
    except (TypeError, OSError):
        return None
    scores = []
    for index, color in enumerate(colors):
        word = color['color_name'].upper()
        if not re.fullmatch(r'[A-Z][A-Z .-]{1,29}', word):
            continue
        _, _, w, h = font.getbbox(word)
        sample = Image.new('L', (w + 10, h + 10))
        ImageDraw.Draw(sample).text((5, 5), word, font=font, fill=255)
        sample = sample.crop(sample.getbbox())
        ratio = mask.width * sample.height / (mask.height * sample.width)
        if not .80 <= ratio <= 1.16:
            continue
        size = (sample.width // 2, 15)
        a, b = (im.resize(size, Image.Resampling.LANCZOS) for im in (mask, sample))
        scores.append((ImageStat.Stat(ImageChops.difference(a, b)).mean[0] / 255, index))
    scores.sort()
    if scores and scores[0][0] <= .21 and (len(scores) == 1 or scores[1][0] > scores[0][0] + .07):
        return scores[0][1]
    return None


def layout(image, colors, bands):
    """Recognize complete caption + front + back groups in both SG templates."""
    w, h = image.size
    if w not in (700, 860) or not 3200 <= h <= 40000:
        return [], None
    pairs = []
    for i, (top, end) in enumerate(bands[:-3]):
        if not 18 <= end - top <= 33:
            continue
        front, back, after = bands[i+1:i+4]
        if not all(.68*w < b-a < .97*w for a, b in (front, back)):
            continue
        if not (35 < front[0]-end < 145 and 35 < after[0]-back[1] < 175):
            continue
        centers = [(a+b)//2 for a,b in (front, back)]
        if not .96*w <= centers[1]-centers[0] <= 1.14*w:
            continue
        gap = (front[1]+back[0])//2
        boxes = [(0, max(end+4, centers[0]-w//2), w, min(gap, centers[0]+w//2)),
                 (0, max(gap, centers[1]-w//2), w, min(after[0]-4, centers[1]+w//2))]
        if any(box[1] >= a or box[3] <= b for box, (a, b) in zip(boxes, (front, back))):
            continue
        mask = caption_mask(image.crop((0, top-3, w, end+3)))
        if mask is None:
            continue
        pairs.append((label_match(mask, colors), boxes))
    if not pairs:
        return [], None
    # Repeated captions cannot establish a unique option mapping.
    matched = [index for index, _ in pairs if index is not None]
    pairs = [(index if matched.count(index) == 1 else None, boxes) for index, boxes in pairs]
    # The information heading follows the square DETAIL close-ups. Keep the
    # complete drawing, measurements and notice together, outside the gallery.
    tail = None
    for i, (a, b) in enumerate(bands):
        if a < pairs[-1][1][-1][3] or not 17 <= b-a <= 25 or not 1600 <= h-a <= 3700:
            continue
        if i == 0 or not (.5*w < bands[i-1][1]-bands[i-1][0] < .76*w and a-bands[i-1][1] >= 110):
            continue
        mask = image.crop((0, a, w, b)).convert('L').point([255 if x < 128 else 0 for x in range(256)])
        box = mask.getbbox()
        if box and .19*w <= box[2]-box[0] <= .24*w and abs(box[0]+box[2]-w) < 18:
            tail = (0, a-40, w, h)
            break
    return pairs, tail


def extra_photos(image, bands, pairs, info):
    """Additional independent shots for review, without guessed color links."""
    if not pairs:
        return
    w = image.width
    first, last = pairs[0][1][0][1], pairs[-1][1][-1][3]
    if w == 860:
        for a, b in bands:
            if a == 0 or b >= first:
                continue
            # Lookbook frames, omitting the logo overlaid on the title photo.
            if b-a in (500, 1290):
                yield (0, a, w, b)
            elif b-a == 1050:
                yield (80, a, 780, b)
    if not info:
        return
    # One column of close-ups between DETAIL and INFORMATION. Only accept
    # a verified square grid, never the small side-by-side color overview.
    scale = w / 700
    side = round(500 * scale)
    left = round(109 * scale)
    step = 520 * scale
    for top, bottom in bands:
        if top < last or not 17 <= bottom-top <= 26 or top-last > 125:
            continue
        start = top + round(78 * scale)
        count = round((info[1]+40-start-114*scale)/step)
        if not 1 <= count <= 12 or abs(start + count*step + 114*scale - (info[1]+40)) > 7:
            continue
        for index in range(count):
            y = start + round(index * step)
            yield (left, y, left+side, y+side)
        return


def read_image(ctx, url, limit=10_000_000):
    # JPEG verify() only checks the header. A partial CDN transfer can pass
    # that check and fail when the first crop actually decodes the scan data.
    for attempt in range(3):
        raw = sg.read_image(ctx, url, limit)
        if not raw:
            return None
        image = None
        try:
            image = Image.open(BytesIO(raw))
            if (image.width * image.height > 60_000_000 or getattr(image, 'is_animated', False)
                    or image.format not in ('JPEG', 'PNG', 'WEBP')):
                image.close()
                raise sg.ProductError('지원하지 않는 이미지 형식 또는 크기 · ' + url)
            image.load()
            return image
        except OSError as exc:
            if image is not None:
                image.close()
            if attempt == 2:
                raise sg.ProductError('이미지 전송 또는 해독 실패 · ' + url) from exc
            ctx.log('이미지 전송 미완료 · 원본 다시 요청 ' + str(attempt+2) + '/3', 'WARNING')
            ctx.checkpoint()


def photo_candidates(ctx, doc, row, colors, selected):
    code = row['product_code']
    gallery = not getattr(ctx, 'metadata_only', False)
    detail = ctx.enabled('detail_page')
    source = body_url(doc, code)
    ctx.stage(code + ' · 공식 상세 원본 확인')
    original = read_image(ctx, source, 32_000_000) if source else None
    if detail and original is None:
        raise sg.ProductError(code + ' · 품번이 일치하는 공식 상세 원본을 확인할 수 없습니다.')
    if not gallery:
        original.close()
        row['detail_page'] = sg.image_tag('original', source)
        return [], None

    shots, seen = [], set()
    detail_path = None

    def save(image, color=None):
        ctx.checkpoint()
        path = ctx.save_image(image)
        if path not in seen:
            seen.add(path)
            shots.append((path, color))

    if original is not None:
        ctx.stage(code + ' · 상세 사진과 인쇄된 색상명 대조')
        with original as image:
            bands = blocks(image)
            pairs, info = layout(image, colors, bands)
            if detail:
                # Retain the original, plus the start of the size/notice section
                # so that exclusions never bring the discarded pictures back.
                hint = 'hub:information-top=' + str(info[1]) if info else ''
                detail_path = ctx.save_detail_image(image, source_metadata=hint)
                if not info:
                    ctx.log('사이즈표 경계 미확인 · 사진 제외 후 상세를 확인하세요.', 'WARNING')
            for index, boxes in pairs:
                color = colors[index] if index is not None else None
                if color and color not in selected:
                    continue
                for box in boxes:
                    save(image.crop(box), color)
            if ctx.enabled('additional_images') or detail:
                for box in extra_photos(image, bands, pairs, info):
                    save(image.crop(box))
    missing = [c for c in selected if not any(color == c for _, color in shots)]
    if missing:
        # A shared cover for all variants does not identify a specific color.
        covers, _ = sg.source_images(doc, code)
        for url in covers:
            cover = read_image(ctx, url)
            if cover is None:
                continue
            with cover:
                if min(cover.size) >= 500 and max(cover.size) <= 1.8*min(cover.size):
                    save(cover, colors[0] if len(colors) == 1 else None)
        if len(colors) > 1:
            ctx.log('색상 매핑에서 사진 확인 필요 · ' + ', '.join(c['color_name'] or c['color_code'] for c in missing), 'WARNING')
    if not shots:
        raise sg.ProductError(code + ' · 사용할 수 있는 공식 상품 사진이 없습니다.')
    return shots, detail_path


def crawl(ctx):
    try:
        number, code, requested = resolve(ctx)
        url = sg.SITE + '/product/detail.html?product_no=' + number
        ctx.stage('SG Mall 상품번호 및 옵션 대조 · ' + number)
        doc = sg.page(ctx, url)
        code, name, title = identity(doc, number, code)
        colors = palette(doc, ctx.enabled('size'))
        selected = [c for c in colors if not requested or c['color_code'] == requested]
        if not selected or (requested and len(selected) != 1):
            raise sg.ProductError(code + ' · 요청한 색상코드를 공식 옵션에서 확정할 수 없습니다.')
        for color in selected:
            if color.get('size') == '':
                ctx.log((color['color_name'] or color['color_code']) + ' · 색상별 사이즈 미확인, 빈칸으로 유지', 'WARNING')
        row = product_fields(ctx, doc, code, url, name, title)
        shots = []
        if any(ctx.enabled(field) for field in ('main_image', 'additional_images', 'detail_page')):
            shots, detail_path = photo_candidates(ctx, doc, row, colors, selected)
    except sg.ProductError as exc:
        ctx.fail_item(str(exc))
        return

    if not shots:
        for color in selected:
            ctx.emit_result(dict(row, color=color['color_name'] or color['color_code'], **color))
        return
    for path, color in shots:
        evidence = '공식 단일 색상 옵션' if len(colors) == 1 else '공식 상세 사진 위의 영문 색상명과 옵션 대조'
        ctx.emit_local_image(row, selected, path, mapped_color=color, mapping_evidence=evidence if color else '',
                             detail_image_path=detail_path)
