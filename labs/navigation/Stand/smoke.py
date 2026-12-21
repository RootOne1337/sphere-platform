"""Exercise the local report at desktop and mobile widths without remote requests."""
from paths_mobile import *
from probe import browse,sync_playwright
import tempfile
def run():
 errors=[];offsite=[]
 with tempfile.TemporaryDirectory(dir=TEMP,prefix='report-',ignore_cleanup_errors=True) as temp,sync_playwright() as pw:
  ctx=browse(pw,temp)
  try:
   page=ctx.new_page()
   page.on('pageerror',lambda e: errors.append(str(e)))
   page.on('request',lambda r:offsite.append(r.url) if r.url.startswith(('http:','https:')) else None)
   page.goto((HOME/'reports/overview.html').as_uri())
   if errors:raise RuntimeError(errors)
   for size in (dict(width=1440,height=1000),dict(width=390,height=844)):
    page.set_viewport_size(size)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.locator('#matrix button').count()==40
    page.locator('#main').click()
    for method in ('sectors','consensus','global','cold'):
     page.locator('#method').select_option(method)
     print(size['width'],method,page.locator('#headline').inner_text())
    page.locator('#ctrl').click()
    assert page.locator('#method').input_value()=='sectors'
    assert page.locator('#matrix .hit').count()==13
    page.locator('#matrix .hit').first.click()
    for tab in page.locator('#tabs button').all():
     tab.click()
     assert page.locator('#run h3').is_visible()
     assert page.locator('#path circle').count()>=5
    page.locator('#main').click()
   page.evaluate('document.querySelector("video").play()')
   page.wait_for_function('document.querySelector("video").currentTime>.08',timeout=12000)
   print(page.evaluate('[document.querySelector("video").videoWidth,document.querySelector("video").videoHeight,document.querySelector("video").duration]'))
   print('Missing',page.evaluate('Array.from(document.links).filter(x=>!x.href).length'))
   print('Errors',errors,'External requests',len(offsite))
   assert not errors and not offsite
  finally:ctx.close()
if __name__=='__main__':run()
