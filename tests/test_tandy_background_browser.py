"""Opt-in: real helper subprocess and isolated CDP Chrome, controlled network data.

TANDY_BROWSER_TEST=1 python -m unittest discover -s tests -p test_tandy_background_browser.py -v
"""
import inspect
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'brands')]
import tandy_naver_official as c
FIXTURE=ROOT/'tests/fixtures/tandy_naver'
CODE='HA18001'
NUMBER='4856118807'


class Control:
    def checkpoint(self):pass
    def stage(self,message):pass
    def log(self,message,level='INFO'):pass
    def enabled(self,key):return key in ('main_image','detail_page')


@unittest.skipUnless(os.environ.get('TANDY_BROWSER_TEST')=='1' and sys.platform=='win32','isolated Chrome/helper test is opt-in on Windows')
class BackgroundBrowserTests(unittest.TestCase):
    def test_helper_starts_once_and_collects_in_hidden_and_minimized_tab(self):
        from playwright.sync_api import sync_playwright
        chrome=Path(os.environ.get('TANDY_TEST_CHROME') or str(Path(os.environ.get('PROGRAMFILES',''))/'Google/Chrome/Application/chrome.exe'))
        if not chrome.is_file():self.skipTest('Chrome executable not found')
        product=json.loads((FIXTURE/'4856118807-product.json').read_text('utf-8'))
        source=(FIXTURE/'4856118807-body.html').read_text('utf-8')
        api='/n/v2/channels/'+c.CHANNEL_UID+'/products/'+NUMBER
        visited=[]
        def route(request_route):
            url=urlsplit(request_route.request.url);visited.append(url.path)
            if url.hostname!='brand.naver.com':return request_route.abort()
            if url.path==api:return request_route.fulfill(status=200,json=product)
            if url.path==api+'/contents/v2':return request_route.fulfill(status=200,json=dict(renderContent=source))
            state=dict(channel=dict(channelUid=c.CHANNEL_UID,brandUrl=c.STORE,url='tandymall'),keywordSearch={})
            if '/products/' in url.path:
                script='''<div class="se-main-container"><img src="https://shop-phinf.pstatic.net/live-banner.jpg"></div><button id="expand">상세정보 펼쳐보기</button><script>
                    requestAnimationFrame(()=>fetch(API));
                    expand.onclick=()=>requestAnimationFrame(async()=>{
                        const data=await fetch(API+'/contents/v2').then(r=>r.json());
                        const body=document.createElement('div');body.className='se-main-container';
                        body.innerHTML=data.renderContent;document.body.append(body);expand.remove();
                    });</script>'''.replace('API',json.dumps(api))
            elif url.path.endswith('/search'):
                query=parse_qs(url.query).get('q',[''])[0]
                if query=='MISSING123':script="'MISSING123'에 대한 검색 결과가 없습니다."
                else:
                    script='''<script>requestAnimationFrame(()=>requestAnimationFrame(()=>{
                        const card=document.createElement('a');card.href='/tandy/products/4856118807';
                        card.textContent='로퍼 HA18001';document.body.append(card);
                    }));</script>'''
            else:script='<script>window.framesRun=0;function tick(){framesRun++;requestAnimationFrame(tick)}requestAnimationFrame(tick)</script>'
            body='<html><head><meta charset="utf-8"></head><body><script>window.__PRELOADED_STATE__='+json.dumps(state)+'</script>'+script+'</body></html>'
            request_route.fulfill(status=200,content_type='text/html;charset=utf-8',body=body)
        with tempfile.TemporaryDirectory(prefix='tandy-background-',ignore_cleanup_errors=True) as folder:
            root=Path(folder);profile=root/'Google/Chrome/User Data';profile.mkdir(parents=True)
            process=subprocess.Popen([str(chrome),'--headless=new','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0',
                                      '--user-data-dir='+str(profile),'--no-first-run','--no-default-browser-check','about:blank'],
                                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            helper_processes=[];pool=ThreadPoolExecutor(max_workers=1)
            try:
                deadline=time.monotonic()+15;port_file=profile/'DevToolsActivePort'
                endpoint=None
                while not endpoint and time.monotonic()<deadline:
                    if process.poll() is not None:self.fail('Isolated Chrome exited before CDP startup')
                    try:
                        lines=port_file.read_text('utf-8').splitlines()
                        if len(lines)>=2 and lines[0].isdigit():endpoint=lines[:2]
                    except OSError:pass  # Chrome briefly holds an exclusive startup-file lock.
                    time.sleep(.05)
                self.assertIsNotNone(endpoint,'Chrome CDP startup timed out')
                port,path=endpoint
                with sync_playwright() as runtime:
                    if 'no_defaults' not in inspect.signature(runtime.chromium.connect_over_cdp).parameters:self.skipTest('CDP no_defaults support is required')
                    browser=runtime.chromium.connect_over_cdp('ws://127.0.0.1:'+port+path,no_defaults=True)
                    try:
                        context=browser.contexts[0];context.route('**/*',route)
                        store=context.pages[0];store.goto(c.SITE+'/'+c.STORE)
                        other=context.new_page();other.goto('about:blank');other.bring_to_front();store.wait_for_timeout(100)
                        self.assertEqual(store.evaluate('document.visibilityState'),'hidden')
                        before=store.evaluate('framesRun');store.wait_for_timeout(250);self.assertEqual(store.evaluate('framesRun'),before)
                        real_spawn=subprocess.Popen
                        def spawn(*args,**kwargs):
                            child=real_spawn(*args,**kwargs);helper_processes.append(child);return child
                        with patch.dict(os.environ,dict(LOCALAPPDATA=str(root),CRAWLER_HUB_HOME=str(root/'hub'))),patch.object(c.subprocess,'Popen',side_effect=spawn):
                            def collect(identifier):
                                future=pool.submit(c.broker_collect,Control(),identifier);deadline=time.monotonic()+35
                                while not future.done() and time.monotonic()<deadline:other.wait_for_timeout(50)
                                self.assertTrue(future.done(),'Helper collection stalled in the background')
                                return future.result()
                            try:
                                items=collect(CODE);self.assertEqual(str(items[0]['product']['id']),NUMBER)
                                self.assertIn('tandy3500.speedgabia.com/product/tandy/HA18001/',items[0]['source']);self.assertNotIn('live-banner.jpg',items[0]['source'])
                                self.assertTrue(other.evaluate('document.hasFocus()'));self.assertEqual(store.evaluate('document.visibilityState'),'hidden')
                                first_pid=c.broker_info()['pid'];root_session=browser.new_browser_cdp_session()
                                tab_session=context.new_cdp_session(other)
                                target=tab_session.send('Target.getTargetInfo')['targetInfo']['targetId'];tab_session.detach()
                                window=root_session.send('Browser.getWindowForTarget',dict(targetId=target))
                                root_session.send('Browser.setWindowBounds',dict(windowId=window['windowId'],bounds=dict(windowState='minimized')))
                                items=collect(CODE);self.assertEqual(items[0]['source'],source)
                                self.assertEqual(root_session.send('Browser.getWindowBounds',dict(windowId=window['windowId']))['bounds']['windowState'],'minimized')
                                self.assertEqual(c.broker_info()['pid'],first_pid);self.assertEqual(len(helper_processes),1)
                                visited.clear()
                                with self.assertRaisesRegex(ValueError,'검색 결과 0건'):collect('MISSING123')
                                self.assertFalse(any('/tandy/products/' in path for path in visited))
                                self.assertEqual(store.evaluate('document.visibilityState'),'hidden');self.assertEqual(other.url,'about:blank')
                                self.assertEqual(len(context.pages),2)
                            finally:
                                info=c.broker_info()
                                if info and info.get('ready'):
                                    try:c.broker_request(info,'/stop',{},timeout=3)
                                    except Exception:pass
                                for helper in helper_processes:
                                    try:helper.wait(timeout=5)
                                    except subprocess.TimeoutExpired:helper.terminate();helper.wait(timeout=5)
                                self.assertTrue(browser.is_connected(),'Stopping the helper must leave Chrome open')
                    finally:browser.new_browser_cdp_session().send('Browser.close')
            finally:
                for helper in helper_processes:
                    if helper.poll() is None:helper.terminate();helper.wait(timeout=5)
                pool.shutdown(wait=False,cancel_futures=True)
                if process.poll() is None:
                    try:process.wait(timeout=5)
                    except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)


if __name__=='__main__':unittest.main()
