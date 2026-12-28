"""Read a Naver brand store's own search results, excluding other cached lists."""
import json
import re
from urllib.parse import parse_qs, urlsplit


_QUERY = re.compile(r'<script\b[^>]*>\s*window\.__QUERY_STATE__\s*=\s*', re.I)


def _queries(source):
    if not isinstance(source, str) or '__QUERY_STATE__' not in source:
        return []
    match = _QUERY.search(source)
    if not match:
        return []
    raw = source[match.end():].split('</script>', 1)[0]
    if 'undefined' in raw:
        raw = re.sub(r'"(?:\\.|[^"\\])*"|\bundefined\b',
                     lambda m: 'null' if m[0] == 'undefined' else m[0], raw)
    try:
        payload, _ = json.JSONDecoder().raw_decode(raw)
    except json.JSONDecodeError:
        return []
    queries = payload.get('queries') if isinstance(payload, dict) else None
    return queries if isinstance(queries, list) else []


def search_results(source, state, code, url):
    """Prefer the matching search page. Keep legacy data and the caller's DOM fallback."""
    return search_list(_queries(source), state, code, url)


def search_list(queries, state, code, url):
    """Validate both inline lists and those exposed by the running store page."""
    previous = state.get('keywordSearch') or {}
    channel = (state.get('channel') or {}).get('channelUid')
    page = parse_qs(urlsplit(url).query).get('page', ['1'])[0]
    keyword = code.strip().casefold()
    has_list = False
    for entry in queries:
        key = entry.get('queryKey') if isinstance(entry, dict) else None
        if not isinstance(key, list) or key[:2] != ['keywordSearch', 'list']:
            continue
        has_list = True
        if len(key) != 4 or not isinstance(key[2], dict) or str(key[3]) != page:
            continue
        params = key[2]
        if not channel or params.get('channelUid') != channel:
            continue
        if str(params.get('keyword') or '').strip().casefold() != keyword:
            continue
        result = entry.get('state') or {}
        data = result.get('data') if isinstance(result, dict) else None
        if not isinstance(data, dict) or result.get('status', 'success') != 'success':
            continue
        if str(data.get('keyword') or '').strip().casefold() != keyword:
            continue
        total, rows = data.get('totalCount'), data.get('simpleProducts')
        if not isinstance(rows, list) or type(total) is not int or total < len(rows) or (total and not rows):
            continue
        for row in rows:
            if not isinstance(row, dict) or not str(row.get('id') or '').isdigit():
                raise ValueError('[검색 응답 확인 실패] 검색 상품번호 누락')
            owner = (row.get('channel') or {}).get('channelUid')
            if owner and owner != channel:
                raise ValueError('[검색 응답 확인 실패] 검색 상품의 공식 스토어 채널 불일치')
        return data
    if has_list:
        raise ValueError('[검색 응답 확인 실패] 요청한 스토어·품번·페이지와 일치하는 검색 목록을 확인할 수 없습니다. / ' + code)
    return previous
