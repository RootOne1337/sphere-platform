"""Browser regression of the local report. No network access, no persistent browsing profile."""
from Field import *
from probe import browse
from Field.board import originals
import tempfile
from playwright.sync_api import sync_playwright
from urllib.parse import urlparse,unquote

def test(preview=False):
    with tempfile.TemporaryDirectory(dir=HOME/'temp',prefix='board-',ignore_cleanup_errors=True)as local,sync_playwright()as pw:
        ctx=browse(pw,local)
        try:
            page=ctx.pages[0];errors=[]
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('requestfailed',lambda r:errors.append(r.url)if r.resource_type!='media'else None)
            ctx.route('http://**/*',lambda route:route.abort())
            ctx.route('https://**/*',lambda route:route.abort())
            page.set_viewport_size(dict(width=1440,height=960))
            page.goto((HOME/'reports/field.html').as_uri())
            page.set_default_timeout(3700)
            if errors:raise ValueError(errors)
            page.wait_for_function('document.querySelector("#film").readyState>=1')
            if preview:page.screenshot(path=str(CACHE/'board-desktop.jpg'),quality=85)
            allowed=originals()
            assert len(allowed)==page.locator('#playlist button').count()
            for i,b in enumerate(page.locator('#playlist button').all()):
                b.click()
                page.wait_for_function('document.querySelector("#film").readyState>=1')
                media=page.locator('#film')
                assert media.evaluate('v=>v.videoWidth===1920 && v.videoHeight===1080 && !v.poster')
                assert media.evaluate('v=>v.currentSrc')==allowed[i]['url']
                assert page.locator('#openMovie').get_attribute('href')==allowed[i]['url']
                if i==0:
                    media.evaluate('v=>v.play()')
                    page.wait_for_function('document.querySelector("#film").currentTime>.08')
                    media.evaluate('v=>v.pause()')
            for kind in ['walk','ride']:
                page.locator('#kind button[value="'+kind+'"]').click()
                for opt in page.locator('#track option').all():
                    page.locator('#track').select_option(value=opt.get_attribute('value'))
                    page.locator('#stops button').last.click()
                    assert page.locator('#slider').evaluate('e=>Number(e.value)/Number(e.max)>.97')
                    assert page.locator('#stops button').last.evaluate('e=>e.classList.contains("here")')
                    page.locator('#slider').press('End')
                    assert page.locator('#slider').evaluate('e=>e.value===e.max')
                page.locator('#slider').press('Home')
                page.locator('#run').click()
                page.wait_for_function('Number(document.querySelector("#slider").value)>0')
                page.locator('#run').click()
            for opt in page.locator('#series option').all():
                page.locator('#series').select_option(value=opt.get_attribute('value'))
                for key in ['fog','night','day','mobile-slot','all']:
                    page.locator('#weather button[value="'+key+'"]').click()
                    assert page.locator('#case option').count()>0
                    page.locator('#case').select_option(index=min(1,page.locator('#case option').count()-1))
                    assert 'NaN'not in page.locator('#scores').inner_text()
                if page.locator('#where').is_visible():
                    for option in page.locator('#where option:not(:disabled)').all():
                        page.locator('#where').select_option(value=option.get_attribute('value'))
                        assert page.locator('#case option').count()>0
                        assert not any(v in page.locator('#search').inner_text()for v in ['NaN','undefined'])
                    page.locator('#where').select_option(value='all')
            for i in [3,0]:
                page.locator('#perspective button[value="'+str(i)+'"]').click()
                page.wait_for_function('document.querySelector("#raw").naturalWidth===640&&document.querySelector("#scene").naturalWidth===640')
            page.locator('#compare').press('ArrowLeft')
            assert page.locator('#compare').input_value()=='53'
            for sz in [1440,1120,920,768,420,390,350]:
                page.set_viewport_size(dict(width=sz,height=900))
                page.evaluate('()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))')
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),('overflow',sz)
                if preview and sz in (1440,390):
                    page.locator('#tracks').scroll_into_view_if_needed()
                    page.evaluate('document.querySelector("#tracks").scrollIntoView()')
                    page.screenshot(path=str(CACHE/f'board-{sz}.jpg'),quality=84)
            for item in page.locator('a').evaluate_all('a=>a.map(x=>x.href)'):
                url=urlparse(item)
                if url.scheme!='file':raise ValueError(item)
                target=Path(unquote(url.path).lstrip('/')).resolve()
                if not target.is_file()or (not target.is_relative_to(HOME) and item not in {v['url']for v in allowed}):raise ValueError(item)
            assert not errors,errors[:5]
            print('PASS',page.locator('#playlist button').count(),'movies',page.locator('#series option').count(),'series',flush=True)
        finally:ctx.close()
if __name__=='__main__':test('--preview'in sys.argv)
