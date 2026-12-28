"""Offline photo-review smoke test using the deployed UI and intercepted requests."""
import os
import unittest
from pathlib import Path
from urllib.parse import urlsplit

STATIC = Path(__file__).resolve().parents[1] / 'app' / 'static'


class GalleryBrowserTest(unittest.TestCase):
    def test_save_timeout_keeps_selection_for_retry_and_mapping(self):
        from playwright.sync_api import sync_playwright
        job_id = 'b' * 32
        job_path = '/api/jobs/' + job_id
        job = dict(id=job_id, brand_id='phantom_official_no_model', selected=['main_image'],
                   color_mapping_required=True, mapping_finalized=False, state='completed')
        photo = dict(id='picture', code='CODE', name='Item', colors='Red', url='https://images.example.test/one.jpg')
        posts, stalled = [], []

        def serve(route):
            path = urlsplit(route.request.url).path
            if path == job_path + '/photo-review':
                if route.request.method == 'POST':
                    posts.append(route.request.post_data_json)
                    if len(posts) == 1:
                        stalled.append(route)
                        return  # 응답이 오지 않는 저장 요청
                    return route.fulfill(json=dict(revision=3, finalized=False))
                return route.fulfill(json=dict(photos=[photo], products=1, revision=2))
            if path == job_path + '/photo-review/save-progress':
                return route.fulfill(json=dict(message='사진 제외 목록 저장 중'))
            if path == job_path + '/mapping':
                return route.fulfill(json=dict(groups=[], revision=3, saved_colors=0, total_colors=0))
            if path == job_path:
                return route.fulfill(json=job)
            if path == '/api/brands':
                return route.fulfill(json=dict(brands=[], fields={}, required=[], optional=[]))
            if path.startswith('/api/'):
                return route.fulfill(json={})
            if path == '/one.jpg':
                return route.fulfill(content_type='image/svg+xml',body='<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>')
            file = STATIC / (Path(path).name or 'index.html')
            return route.fulfill(path=file) if file.is_file() else route.abort()

        with sync_playwright() as pw:
            chrome = Path(os.environ.get('PROGRAMFILES', '')) / 'Google/Chrome/Application/chrome.exe'
            executable = chrome if chrome.is_file() else Path(pw.chromium.executable_path)
            if not executable.is_file():
                self.skipTest('Local Chromium or Chrome required')
            browser = pw.chromium.launch(executable_path=str(executable), headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(5000)
                page.route('**/*', serve)
                page.on('dialog', lambda dialog: dialog.accept())
                page.clock.install()
                page.goto('http://127.0.0.1:8765/')
                page.evaluate("id=>openPhotos(id)", job_id)
                page.locator('#photoKeepGallery .photo-review-card').first.click()
                page.locator('#photoTrashMove').click()
                page.locator('#photoReviewMap').click()
                page.wait_for_function("()=>document.getElementById('photoReviewStatus').textContent.includes('사진 제외 목록 저장 중')")
                page.clock.fast_forward(61000)
                page.wait_for_function("()=>!document.getElementById('photoReviewMap').disabled")
                self.assertIn('60초', page.locator('#photoReviewStatus').inner_text())
                stalled.pop().abort()
                page.reload()
                page.wait_for_function("()=>document.getElementById('photoTrashCount').textContent==='1'")
                page.locator('#photoReviewMap').click()
                page.wait_for_function("()=>S.page==='mapping'&&S.mapping?.revision===3")
                self.assertEqual(posts, [dict(expected_revision=2, excluded_ids=['picture'], draft=False, map_next=True)] * 2)
                self.assertIsNone(page.evaluate("id=>localStorage.getItem('crawlerPhotoSave:'+id)", job_id))
            finally:
                browser.close()

    def test_zishen_review_while_detail_and_one_image_are_slow(self):
        from playwright.sync_api import sync_playwright
        job_id = 'c' * 32
        base = '/api/jobs/' + job_id
        photos = [dict(id=str(i), code='LOKTQA01', name='Item', colors='MG',
                       url=f'https://zishen.com/web/product/big/{i}.jpg',
                       thumbnail_url=f'{base}/photo-thumbnail?image={i}')
                  for i in range(100)]
        cdn = 'https://image.wivismall.com/speedy_image-wivismall/goods/LOKTQA01_MG_M2.jpg'
        photos[0]['url'] = cdn + '?width=920'
        photos[3]['url'] = cdn + '?token=keep'
        details, slow, visited, errors, posts = [], [], [], [], []
        extra = dict(photos[0], id='extra', url='https://zishen.com/detail.jpg')
        # Some providers (FILA) replace the source URL and ID during validation.
        final = [extra, dict(photos[0], id='verified', source_id='0', url=cdn)] + photos[1:]
        image = '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120"/>'

        def serve(route):
            url = route.request.url
            path = urlsplit(url).path
            visited.append(url)
            if path == base + '/photo-review':
                if route.request.method == 'POST':
                    posts.append(route.request.post_data_json)
                    return route.fulfill(json=dict(revision=1, finalized=True))
                if urlsplit(url).query == 'preview=1':
                    return route.fulfill(json=dict(photos=photos, revision=0, progressive=True, details_pending=True))
                if details:
                    return route.fulfill(json=dict(photos=final, revision=0))
                details.append(route)
                return
            if path == base:
                return route.fulfill(json=dict(id=job_id, brand_id='zishen_official', state='completed',
                                              selected=['main_image', 'detail_page']))
            if path == '/api/brands':
                return route.fulfill(json=dict(brands=[], fields={}, required=[], optional=[]))
            if url == photos[1]['url']:
                slow.append(route)
                return
            if url == photos[2]['url']:
                return route.fulfill(status=403)
            if url.endswith(photos[2]['thumbnail_url']) or url.startswith('https://'):
                return route.fulfill(content_type='image/svg+xml', body=image)
            if path.startswith('/api/'):
                return route.fulfill(json={})
            file = STATIC / (Path(path).name or 'index.html')
            return route.fulfill(path=file) if file.is_file() else route.abort()

        with sync_playwright() as pw:
            chrome = Path(os.environ.get('PROGRAMFILES', '')) / 'Google/Chrome/Application/chrome.exe'
            executable = chrome if chrome.is_file() else Path(pw.chromium.executable_path)
            if not executable.is_file():
                self.skipTest('Local Chromium or Chrome required')
            browser = pw.chromium.launch(executable_path=str(executable), headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(6000)
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.route('**/*', serve)
                page.clock.install()
                page.goto('http://127.0.0.1:8765/')
                page.evaluate("id=>openPhotos(id)", job_id)
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"0\"] img')?.naturalWidth>0")
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"2\"] img')?.naturalWidth>0")
                self.assertIn(cdn + '?width=320', visited)
                self.assertIn(photos[3]['url'], visited)
                self.assertNotIn(photos[-1]['url'], visited)
                self.assertNotIn(photos[0]['url'], visited)
                self.assertEqual(len(slow), 1)
                self.assertTrue(page.locator('#photoReviewSave').is_disabled())
                card = page.locator('[data-photo-id="0"]')
                card.click(button='right')
                self.assertEqual(page.locator('#largeOriginal').get_attribute('href'), photos[0]['url'])
                page.keyboard.press('Escape')
                card.click()
                page.locator('#photoTrashMove').click()
                page.locator('[data-photo-id="3"]').click()
                for route in slow:
                    route.fulfill(content_type='image/svg+xml', body=image)
                page.clock.fast_forward(31000)
                self.assertTrue(page.locator('#photoPreviewLoading').is_hidden())
                details[0].fulfill(status=503, json={'error': 'temporary'})
                page.locator('#photoPreviewRetry').click()
                page.wait_for_function("()=>!document.getElementById('photoReviewSave').disabled")
                self.assertEqual(page.locator('#photoKeepCount').inner_text(), '100')
                self.assertEqual(page.locator('#photoTrashCount').inner_text(), '1')
                self.assertEqual(page.locator('[data-photo-id="3"]').get_attribute('aria-pressed'), 'true')
                self.assertEqual(page.locator('#photoTrashGallery [data-photo-id="verified"]').count(), 1)
                page.locator('#photoReviewSave').click()
                page.wait_for_function("()=>document.getElementById('photoReviewStatus').textContent.includes('저장 완료')")
                self.assertEqual(posts[0]['excluded_ids'], ['verified'])
                self.assertEqual(errors, [])
            finally:
                browser.close()

    def test_saved_urls_without_a_thumbnail_barrier(self):
        from playwright.sync_api import sync_playwright

        job_id = 'a' * 32
        review = f'/api/jobs/{job_id}/photo-review'
        photos = [dict(id=str(i), code=f'CODE{i}', name='Item', colors='Red',
                       url=f'https://images.example.test/photos/{i}.jpg?keep=1',
                       thumbnail_url=f'/api/jobs/{job_id}/photo-thumbnail?image={i}')
                  for i in range(500)]
        # Non-adjacent rows belong to the same product, even across colors.
        photos[4].update(code='CODE0', colors='Blue')
        photos[5].update(code='CODE2', colors='Blue')
        visited, delayed, errors = [], [], []
        image = '<svg xmlns="http://www.w3.org/2000/svg" width="140" height="140"><circle r="80"/></svg>'

        def serve(route):
            url = route.request.url
            path = urlsplit(url).path
            visited.append(url)
            if path == review:
                return route.fulfill(json=dict(photos=photos, products=498, revision=0))
            if path == '/api/brands':
                return route.fulfill(json=dict(brands=[], fields={}, required=[], optional=[]))
            if url.endswith(photos[1]['thumbnail_url']):
                return route.fulfill(status=403, json={'error': '수집 방식: HTTP 403 · 브라우저 방식: connection reset'})
            if url.endswith(photos[3]['thumbnail_url']):
                return route.fulfill(content_type='image/svg+xml', body=image)
            if path.startswith('/api/'):
                return route.fulfill(json={})
            if path.startswith('/photos/'):
                if url == photos[0]['url']:
                    delayed.append(route)
                    return
                if url == photos[3]['url']:
                    return route.fulfill(status=403)
                if url == photos[1]['url'] and visited.count(url) == 1:
                    return route.fulfill(status=404)
                return route.fulfill(content_type='image/svg+xml', body=image)
            file = STATIC / (Path(path).name or 'index.html')
            if file.is_file():
                return route.fulfill(path=file)
            route.abort()

        with sync_playwright() as pw:
            chrome = Path(os.environ.get('PROGRAMFILES', '')) / 'Google/Chrome/Application/chrome.exe'
            executable = chrome if chrome.is_file() else Path(pw.chromium.executable_path)
            if not executable.is_file():
                self.skipTest('Local Chromium or Chrome required')
            browser = pw.chromium.launch(executable_path=str(executable), headless=True)
            try:
                page = browser.new_page()
                page.set_default_timeout(5000)
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.route('**/*', serve)
                page.goto('http://127.0.0.1:8765/')
                page.evaluate("""id => {
                    S.jobId=id; S.job={id,brand_id:'test',selected:['main_image']};
                    return navigate('photos');
                }""", job_id)
                page.wait_for_selector('.photo-thumbnail-error')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"3\"] img')?.naturalWidth>0")
                failed = page.locator('[data-photo-id="1"] .photo-thumbnail-error')
                self.assertIn('HTTP 403', failed.get_attribute('title'))
                self.assertIn('connection reset', page.locator('#photoPreviewLabel').inner_text())
                self.assertTrue(page.locator('[data-photo-id="3"] img').get_attribute('src').startswith('blob:'))
                self.assertEqual(visited.count(photos[3]['url']), 1)
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"2\"] img')?.naturalWidth>0")
                self.assertEqual(page.locator('#photoKeepCount').inner_text(), '500')
                self.assertEqual(len(delayed), 1)
                self.assertNotIn(photos[-1]['url'], visited)
                self.assertIn(photos[4]['url'], visited)
                # A stalled image no longer holds back the other colors of that product.
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"4\"] img')?.naturalWidth>0")
                self.assertEqual(page.locator('[data-photo-id="0"] img').count(), 0)
                cards = page.locator('#photoKeepGallery .photo-review-card')
                ids = cards.evaluate_all('(cards)=>cards.map(c=>c.dataset.photoId)')
                self.assertEqual(ids[:2], ['0','4'])
                self.assertEqual(ids[ids.index('2') + 1], '5')
                self.assertIn('498개 품번', page.locator('#photoReviewName').inner_text())
                self.assertTrue(page.locator('#photoReviewSave').is_enabled())
                page.locator('[data-photo-id="2"]').click()
                page.locator('#photoTrashMove').click()
                self.assertEqual(page.locator('#photoTrashCount').inner_text(), '1')
                page.locator('#photoPreviewRetry').click()
                page.locator('#photoReviewSearch').fill('CODE1 Item')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"1\"] img')?.naturalWidth>0")
                self.assertEqual(visited.count(photos[1]['url']), 2)
                page.locator('#photoReviewSearch').fill('')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"5\"] img')?.naturalWidth>0")
                self.assertNotIn(photos[-1]['url'], visited)
                self.assertEqual(visited.count(photos[0]['url']), 1)
                first = cards.first.element_handle()
                before = cards.evaluate_all('(cards)=>cards.map(c=>c.dataset.photoId)')
                for route in delayed:
                    route.fulfill(content_type='image/svg+xml', body=image)
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"0\"] img')?.naturalWidth>0")
                self.assertTrue(first.evaluate('(card)=>card.isConnected'))
                self.assertEqual(before, cards.evaluate_all('(cards)=>cards.map(c=>c.dataset.photoId)'))
                page.locator('#photoKeepGallery').evaluate('(host)=>host.scrollTop=host.scrollHeight')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"499\"] img')?.naturalWidth>0")
                self.assertIn(photos[-1]['url'], visited)
                self.assertLess(len(set(visited).intersection(p['url'] for p in photos)), 100)
                self.assertEqual(page.locator('#photoTrashCount').inner_text(), '1')
                fallback = [urlsplit(url).query for url in visited if '/photo-thumbnail?' in url]
                self.assertCountEqual(fallback, ['image=1', 'image=3'])
                self.assertTrue(page.locator('#photoPreviewLoading').is_hidden())
                page.locator('#photoReviewSearch').fill('CODE3')
                page.wait_for_function("()=>document.querySelector('[data-photo-id=\"3\"] img')?.naturalWidth>0")
                self.assertEqual(visited.count(photos[3]['url']), 1)
                self.assertEqual(sum(url.endswith(photos[3]['thumbnail_url']) for url in visited), 1)
                self.assertEqual(errors, [])
            finally:
                browser.close()
