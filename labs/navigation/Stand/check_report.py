from paths_mobile import *
from probe import browse
import tempfile,ast
from playwright.sync_api import sync_playwright
for file in BASE.rglob('*.py'):
 ast.parse(file.read_text(encoding='utf8'))
for file in BASE.rglob('*.json'):read(file)
with tempfile.TemporaryDirectory(dir=TEMP,prefix='verify-',ignore_cleanup_errors=True) as temp,sync_playwright() as pw:
 ctx=browse(pw,temp)
 try:
  page=ctx.pages[0]; errors=[]
  page.on('pageerror',lambda e: errors.append(str(e)))
  page.goto((HOME/'report.html').as_uri())
  for mode in ('day','night','mobile-slot','fog'):
   page.locator('[data-id="'+mode+'"]').click()
   page.wait_for_function('document.querySelector("#after").naturalWidth===1920 && document.querySelector("#before").naturalWidth===1920')
  page.locator('#shade').press('ArrowLeft')
  assert page.locator('#shade').input_value()=='40'
  bar=page.locator('#time');bar.press('Home');assert bar.input_value()=='0';bar.press('End')
  assert int(bar.input_value())>200 and not errors
  page.set_viewport_size(dict(width=390,height=844))
  assert page.evaluate('document.documentElement.scrollWidth<=390')
  links=page.locator('a').evaluate_all('els=>els.map(e=>e.getAttribute("href"))')
  for link in links:
   if not link.startswith('http'):assert (HOME/link).exists(),link
  print('Report OK.',len(links),'links,',bar.input_value(),'time steps')
 finally:ctx.close()
