"""Optional real-browser smoke: python tests/browser_smoke.py [--chromium /path]."""
import argparse
import tempfile
import sys
from pathlib import Path
from threading import Thread
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cloudshift.engine import Engine
from cloudshift.server import make_server

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--chromium');parser.add_argument('--screenshot');args=parser.parse_args()
    from playwright.sync_api import sync_playwright, expect
    with tempfile.TemporaryDirectory() as t:
        e=Engine(Path(t)/'test.db');e.seed(12);server=make_server(e,port=0)
        thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with sync_playwright() as p:
                kwargs={'headless':True}
                if args.chromium:kwargs['executable_path']=args.chromium
                browser=p.chromium.launch(**kwargs)
                page=browser.new_page(viewport={'width':1440,'height':900})
                errors=[];page.on('pageerror',lambda err: errors.append(str(err)))
                page.goto(f'http://127.0.0.1:{server.server_port}')
                expect(page.locator('.job')).to_have_count(12)
                page.get_by_role('button',name='Stage eligible jobs').click()
                expect(page.locator('#message')).to_contain_text('9 jobs processed')
                expect(page.locator('.job').filter(has=page.get_by_text('Demo tenant 002 · site-002',exact=True))).to_contain_text('FAILED')
                page.get_by_role('button',name='Stage eligible jobs').click()
                expect(page.locator('#message')).to_contain_text('4 jobs processed')
                root=page.locator('.job').filter(has_text='Demo tenant 001')
                page.locator('#actor').select_option('release-manager')
                root.get_by_role('button',name='Approve').click()
                expect(root).to_contain_text('APPROVED')
                page.locator('#actor').select_option('ops-lead')
                root.get_by_role('button',name='Cutover').click()
                expect(root).to_contain_text('CUTOVER')
                root.get_by_role('button',name='Rollback').click()
                expect(root).to_contain_text('ROLLED_BACK')
                expect(page.locator('#chain')).to_contain_text('Hash chain valid')
                if args.screenshot:page.screenshot(path=args.screenshot,full_page=True)
                page.set_viewport_size({'width':375,'height':812})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),'mobile overflow'
                assert not errors,errors
                print('Browser smoke PASS: first-attempt failure, retry, approve, cutover, rollback, audit, viewport 375px, no page errors')
                browser.close()
        finally:
            server.shutdown();server.server_close();thread.join()
if __name__=='__main__':main()
