"""Opt-in regression using an isolated Chrome and fixture responses, without user tabs.

PALMSPRINGS_BROWSER_TEST=1 python -m unittest discover -s tests -p test_palmsprings_background_browser.py -v
"""
import importlib.util
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
spec=importlib.util.spec_from_file_location('palmsprings_background_tests',ROOT/'brands/palmsprings_naver_official.py')
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
FIXTURE=ROOT/'tests/fixtures/palmsprings_naver'


class Control:
    def __init__(self):self.logs=[]
    def checkpoint(self):pass
    def stage(self,message):pass
    def enabled(self,key):return key=='detail_page'
    def log(self,message,level='INFO'):self.logs.append((message,level))


@unittest.skipUnless(os.environ.get('PALMSPRINGS_BROWSER_TEST')=='1','isolated Chrome test is opt-in')
class BackgroundBrowserTests(unittest.TestCase):
    def test_background_search_detail_and_cleanup_without_switching_tabs(self):
        from playwright.sync_api import sync_playwright
        chrome=os.environ.get('PALMSPRINGS_TEST_CHROME') or shutil.which('google-chrome') or shutil.which('chromium')
        if not chrome:
            candidate=Path(os.environ.get('PROGRAMFILES',''))/'Google/Chrome/Application/chrome.exe'
            if candidate.is_file():chrome=str(candidate)
        if not chrome:self.skipTest('Chrome executable not found')
        product=json.loads((FIXTURE/'product.json').read_text('utf-8'))
        source=(FIXTURE/'body.html').read_text('utf-8')
        visited=[]
        def markup(state,script=''):
            return '<html><head><meta charset="utf-8"></head><body><script>window.__PRELOADED_STATE__='+json.dumps(state,ensure_ascii=False)+';</script>'+script+'</body></html>'
        def route(request_route):
            url=urlsplit(request_route.request.url);visited.append(url.path)
            if url.hostname!='brand.naver.com':return request_route.abort()
            state={'channel':{'channelUid':c.CHANNEL_UID}}
            if '/products/' in url.path:
                state['product']=product
                script='''<button id="expand">상세정보 펼쳐보기</button><script>
                    expand.onclick=()=>requestAnimationFrame(()=>{
                        const detail=document.createElement('div');detail.className='se-main-container';
                        detail.innerHTML=BODY;document.body.append(detail);expand.remove();
                    });</script>'''.replace('BODY',json.dumps(source))
            elif url.path.endswith('/search'):
                query=parse_qs(url.query).get('q',[''])[0]
                if query=='MISSING123':script="'MISSING123'에 대한 검색 결과가 없습니다."
                else:
                    script='''<script>requestAnimationFrame(()=>requestAnimationFrame(()=>{
                        const card=document.createElement('a');card.href='/palmsprings_/products/13881889941';
                        card.textContent='니트_SKZM264353';document.body.append(card);
                    }));</script>'''
            else:
                script='<script>window.framesRun=0;function tick(){framesRun++;requestAnimationFrame(tick)}requestAnimationFrame(tick)</script>'
            request_route.fulfill(status=200,content_type='text/html;charset=utf-8',body=markup(state,script))
        with tempfile.TemporaryDirectory(prefix='palmsprings-background-') as folder:
            args=[chrome,'--headless=new','--remote-debugging-address=127.0.0.1','--remote-debugging-port=0',
                  '--user-data-dir='+folder,'--no-first-run','--no-default-browser-check','about:blank']
            process=subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                port_file=Path(folder)/'DevToolsActivePort';deadline=time.monotonic()+15
                while not port_file.exists() and time.monotonic()<deadline:
                    if process.poll() is not None:self.fail('Isolated Chrome exited before CDP startup')
                    time.sleep(.05)
                port,path=port_file.read_text('utf-8').splitlines()[:2]
                with sync_playwright() as runtime:
                    if 'no_defaults' not in inspect.signature(runtime.chromium.connect_over_cdp).parameters:
                        self.skipTest('no_defaults CDP support is required to reproduce the issue')
                    browser=runtime.chromium.connect_over_cdp('ws://127.0.0.1:'+port+path,no_defaults=True)
                    try:
                        context=browser.contexts[0];context.route('**/*',route)
                        store=context.pages[0];store.goto(c.SITE+'/'+c.STORE)
                        other=context.new_page();other.goto('about:blank');other.bring_to_front()
                        store.wait_for_timeout(100)
                        self.assertEqual(store.evaluate('document.visibilityState'),'hidden')
                        before=store.evaluate('framesRun');store.wait_for_timeout(300)
                        self.assertEqual(store.evaluate('framesRun'),before,'Original background tab must reproduce paused rAF')
                        context.new_cdp_session(store).send('Page.setWebLifecycleState',{'state':'frozen'})
                        for identifier in ('SKZM264353','13881889941'):
                            started=time.monotonic();items=c.collect_browser_items(Control(),context,identifier)
                            self.assertLess(time.monotonic()-started,10)
                            self.assertEqual(len(items),1);self.assertEqual(items[0]['product']['id'],product['id'])
                            self.assertIn('SKZM264353_INFO.jpg',items[0]['source'])
                            self.assertEqual(len(c.body_assets(items[0]['source'],'SKZM264353')),10)
                            self.assertEqual(store.evaluate('document.visibilityState'),'hidden')
                            self.assertEqual(other.url,'about:blank')
                            self.assertTrue(other.evaluate('document.hasFocus()'),'User tab must retain actual focus')
                            self.assertEqual(other.evaluate('document.visibilityState'),'visible')
                        visited.clear()
                        with self.assertRaisesRegex(ValueError,'검색 결과 0건'):
                            c.collect_browser_items(Control(),context,'MISSING123')
                        self.assertFalse(any('/products/' in path for path in visited))
                        self.assertEqual(store.evaluate('document.visibilityState'),'hidden')
                        self.assertTrue(other.evaluate('document.hasFocus()'))
                        self.assertEqual(len(context.pages),2)
                    finally:
                        browser.new_browser_cdp_session().send('Browser.close')
            finally:
                if process.poll() is None:
                    try:process.wait(timeout=5)
                    except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)


if __name__=='__main__':unittest.main()
