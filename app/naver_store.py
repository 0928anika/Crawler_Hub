"""Store addresses shared by the input form and the Naver collection worker."""
import re
from urllib.parse import urlsplit


SMART = 'https://smartstore.naver.com'
SHOPPING = 'https://shopping.naver.com'
WINDOW = re.compile(r'/window/([a-z][a-z0-9_-]{0,39})/store/([1-9][0-9]{0,19})/?')
INVALID = '스토어 주소는 https://smartstore.naver.com/스토어ID 또는 https://shopping.naver.com/window/outlet/store/매장번호 형식으로 입력하세요.'


def store_url(value):
    raw = str(value or '').strip()
    if raw.lower().startswith('shopping.naver.com/'):
        raw = 'https://' + raw
    parsed = urlsplit(raw)
    if parsed.scheme == 'https':
        if parsed.netloc.lower() == 'smartstore.naver.com' and re.fullmatch(r'/[A-Za-z0-9_-]{2,60}/?', parsed.path):
            return SMART + parsed.path.rstrip('/').lower()
        if parsed.netloc.lower() == 'shopping.naver.com' and WINDOW.fullmatch(parsed.path):
            return SHOPPING + parsed.path.rstrip('/')
    raise ValueError(INVALID)
