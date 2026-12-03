"""2026-12-03 실사이트(vlco.co.kr / esquire.co.kr)에서 읽은 Cafe24 상세 마크업 구조를 그대로 흉내 내는 fixture 생성기.

실제 페이지에서 확인한 요소만 쓴다: 기본 정보 표(.xans-product-detaildesign), 옵션 ul/select[option_title],
option_stock_data(var 한 줄, Cafe24와 같은 이중 이스케이프), og:image, .xans-product-addimage, #prdDetail.
"""
import html
import json


def stock_var(rows):
    """rows: [(옵션명 리스트, 옵션값 리스트, 가격, 진열 T/F, 판매 T/F)] → Cafe24 option_stock_data 한 줄."""
    data = {}
    for index, (names, values, price, display, selling) in enumerate(rows):
        data['P0000TEST%04d' % index] = {
            'stock_price': '0.00', 'use_stock': False, 'is_display': display, 'is_selling': selling,
            'option_price': price, 'option_name': '#$%'.join(names), 'option_value': '-'.join(values),
            'option_value_orginal': values, 'option_name_original': names, 'item_image_file': None}
    text = json.dumps(data)  # \\uXXXX 이스케이프(실사이트와 같음)
    return "var option_stock_data = '" + text.replace('\\', '\\\\').replace('"', '\\"') + "';"


def page(*, number, name, code_label, code, price, custom=None, options=(), stock=(), og='', gallery=(), detail='',
         category=(), brand=None, detail_area=None, description=''):
    rows = [('상품명', html.escape(name))]
    if brand:
        rows.append(('브랜드', html.escape(brand)))
    if custom:
        rows.append(('소비자가', '<span id="span_product_price_custom"><strike>%s원</strike></span>' % format(custom, ',')))
    rows.append(('판매가', '<strong id="span_product_price_text">%s원 </strong>' % format(price, ',')))
    if code_label:
        rows.append((code_label, html.escape(code)))
    rows.append(('배송비', '무료'))
    table = ''.join('<tr><th><span>%s</span></th><td><span>%s</span></td></tr>' % row for row in rows)
    boxes = ''
    for title, values in options:
        items = ''.join('<li option_value="%s" link_image="" title="%s"><a href="#none"><span>%s</span></a></li>' % (v, v, v) for v in values)
        boxes += '<ul option_title="%s" option_style="button" class="ec-product-button">%s</ul>' % (title, items)
    adds = ''.join('<li><img src="%s" class="ThumbImage" alt=""></li>' % u for u in gallery)
    crumbs = ''.join('<li><a href="/category/x/%d/">%s</a></li>' % (i, c) for i, c in enumerate(category, 1))
    return ('<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<link rel="canonical" href="https://example/product/x/%d/">' % number +
            '<meta property="og:image" content="%s">' % og +
            ('<meta name="description" content="%s"><meta property="og:description" content="%s">' % (html.escape(description), html.escape(description)) if description else '') +
            '<meta property="product:price:amount" content="%d"><meta property="product:sale_price:amount" content="%d">' % (price, price) +
            '<title>%s</title><script>\nvar iProductNo = %d;\nvar product_name = \'%s\';\n%s\n</script></head><body>' % (html.escape(name), number, name, stock_var(stock)) +
            '<div class="xans-element- xans-product xans-product-headcategory path"><ol><li><a href="/">홈</a></li>%s</ol></div>' % crumbs +
            '<div class="xans-element- xans-product xans-product-detaildesign"><table><caption>기본 정보</caption><tbody>%s</tbody></table></div>' % table +
            boxes +
            '<div class="xans-element- xans-product xans-product-addimage thumbnail-main"><ul>%s</ul></div>' % adds +
            ('<div id="prdDetail" class="prdAdd select">%s</div>' % detail if detail_area is None else detail_area) +
            '<span id="span_product_price_text">%d</span></body></html>' % price)


def search_page(numbers):
    items = ''.join('<li id="anchorBoxId_%s"><a href="/product/x/%s/category/1/display/1/">x</a></li>' % (n, n) for n in numbers)
    return '<html><body><div class="xans-element- xans-search-result"><ul class="prdList">%s</ul></div></body></html>' % items
