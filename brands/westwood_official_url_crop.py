PORTAL_API_VERSION = 1

"""Westwood product-only images emitted as server-side crop URLs."""
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit

import westwood_official_nomodel as westwood

CROP_ENDPOINT = 'https://wsrv.nl/'


def crop_url(source, box):
    parsed = urlsplit(source)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise westwood.CrawlError('크롭에는 공개 HTTPS 원본 이미지가 필요합니다.')
    left, top, right, bottom = box
    if min(left, top) < 0 or right <= left or bottom <= top:
        raise westwood.CrawlError('크롭 좌표가 유효하지 않습니다.')
    return CROP_ENDPOINT + '?' + urlencode({
        'url': source, 'cx': left, 'cy': top, 'cw': right-left, 'ch': bottom-top, 'output': 'jpg',
    })


def crawl(ctx):
    with TemporaryDirectory(prefix='westwood-ocr-') as work:
        westwood.crawl(ctx, url_for_crop=crop_url, ocr_work=work)
