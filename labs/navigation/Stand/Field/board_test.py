"""Browser regression of the local report. No network access, no persistent browsing profile."""
from Field import *
from probe import browse
from Field.board import originals,movies
import tempfile
from playwright.sync_api import sync_playwright
from urllib.parse import urlparse,unquote
from decimal import Decimal,ROUND_HALF_UP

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
            if preview:
                page.wait_for_function('document.querySelector("#film").readyState>=2')
                page.screenshot(path=str(CACHE/'board-desktop.jpg'),quality=85)
            allowed=movies()+originals()
            assert len(allowed)==page.locator('#playlist button').count()
            for i,b in enumerate(page.locator('#playlist button').all()):
                b.click()
                page.wait_for_function('document.querySelector("#film").readyState>=1')
                media=page.locator('#film')
                assert media.evaluate('v=>v.videoWidth===1920 && v.videoHeight===1080 && !v.poster')
                assert media.evaluate('v=>v.currentSrc')==allowed[i]['url']
                assert page.locator('#openMovie').get_attribute('href')==allowed[i]['url']
                assert page.locator('#replay').is_visible()==bool(allowed[i].get('trip'))
                if 'chapters'in allowed[i]:
                    clip=allowed[i]
                    assert page.locator('#visitRow button').count()==len(clip['checkpoints'])
                    for j,chapter in enumerate(clip['chapters']):
                        page.locator('#chapterRow button').nth(j).click()
                        page.wait_for_function('t=>{const v=document.querySelector("#film");return !v.seeking&&v.readyState>=2&&Math.abs(v.currentTime-t)<.1}',arg=chapter['at'])
                        if preview and clip['label']=='O13'and chapter['label']=='Перекрёсток':
                            page.locator('#clips').screenshot(path=str(CACHE/'board-steppe.jpg'),quality=92)
                        if preview and clip['label']in ('O09','O10')and ((clip['label']=='O09'and j==1)or chapter['label']=='Спуск с разметкой'):
                            page.wait_for_function('document.querySelector("#film").readyState>=3')
                            # Allow the native progress indicator to fade after a long seek.
                            page.wait_for_timeout(650)
                            page.locator('#clips').screenshot(path=str(CACHE/('board-ridge.jpg'if clip['label']=='O10'else'board-bridge.jpg')),quality=88)
                    page.locator('#visitRow button').last.click()
                    page.wait_for_function('t=>{const v=document.querySelector("#film");return !v.seeking&&v.readyState>=2&&Math.abs(v.currentTime-t)<.1}',arg=clip['checkpoints'][-1]['at'])
                    page.locator('#traceNow').click()
                    assert page.locator('#track').input_value()==clip['trip']
                    assert 'Скутер' in page.locator('#sceneType').inner_text()
                    assert page.locator('#slider').evaluate('e=>Number(e.value)/Number(e.max)>.65')
                    assert media.evaluate('v=>v.paused')
                    media.evaluate('v=>v.currentTime=0')
                if i==0:
                    media.evaluate('v=>v.play()')
                    page.wait_for_function('document.querySelector("#film").currentTime>.08')
                    media.evaluate('v=>v.pause()')
                    if allowed[i]['label']=='O06':
                        assert 237.<media.evaluate('v=>v.duration')<238.
                        for moment in (232.,4.,124.,196.):
                            media.evaluate('(v,t)=>v.currentTime=t',moment)
                            page.wait_for_function('t=>{const v=document.querySelector("#film");return !v.seeking&&v.readyState>=2&&Math.abs(v.currentTime-t)<.1}',arg=moment)
            assert page.locator('#pairedPlace button').count()==24
            from Field.sa_itinerary import summaries
            actual=summaries()['rows']
            routes=page.locator('#routePicks button')
            assert routes.count()==len(actual)>=7
            for b,row in zip(routes.all(),actual,strict=True):
                b.click()
                assert b.get_attribute('aria-pressed')=='true'
                assert page.locator('#routeSource').get_attribute('href').endswith('summary-sa-'+row['name']+'.json')
                assert page.locator('#routeTrace polyline').count()==2
                assert page.locator('#routeTrace circle[fill="none"]').count()==int(not row['arrived'])
                assert ('Достигнута цель' in page.locator('#routeResult').inner_text())==row['arrived']
                assert not any(word in page.locator('#itinerary').inner_text()for word in ('undefined','NaN','null'))
            routes.first.click()
            if preview:page.locator('#itinerary').screenshot(path=str(CACHE/'board-itinerary.jpg'),quality=92)
            commands=read(RESULTS/'summary-sa-series-coverage-first.json')['rows']
            buttons=page.locator('#cmdList button')
            assert len(commands)==buttons.count()==16
            for b,entry in zip(buttons.all(),commands,strict=True):
                b.click()
                assert b.get_attribute('aria-pressed')=='true'
                assert page.locator('#cmdLight').inner_text().lower().startswith('старт '+str(entry['site'])+' ')
                assert page.locator('#cmdClock').is_visible()==entry['planned']
                if entry['planned']:
                    assert page.locator('#cmdClock i').count()==3
                    rounded=Decimal(str(entry['ready'])).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                    assert str(rounded).replace('.',',') in page.locator('#cmdOutcome').inner_text()
                else:assert 'не подтверждён' in page.locator('#cmdOutcome').inner_text()
                assert not any(word in page.locator('#commands').inner_text()for word in ('undefined','NaN'))
            buttons.first.click()
            if preview:page.locator('#commands').screenshot(path=str(CACHE/'board-commands.jpg'),quality=92)
            groups=[read(RESULTS/f'summary-sa-paired-{tag}.json')for tag in
                    ('mt-pair-1','fast-dev-c','real96-a','adapt-old-a','adapt-new-a','lean-new-a','single-range-a','visible-range-a',
                     'single-factor-a','visible-factor-a','single-season-a','visible-season-a')
                    if (RESULTS/f'summary-sa-paired-{tag}.json').exists()]
            series=groups[-1]
            note=page.locator('#pairedAll').inner_text()
            if len(groups)==12:
                assert '72 места' in note and str(sum(q['first']['onTime'] for q in groups[7:12:2])) in note
            assert str(series['first']['onTime'])+' / 96' in page.locator('#pairMain').inner_text()
            def photos():
                page.wait_for_function('()=>document.querySelectorAll("#pairViews img").length===4&&[...document.querySelectorAll("#pairViews img")].every(i=>i.complete&&i.naturalWidth>700)')
            photos()
            assert 'undefined' not in page.locator('#paired').inner_text()
            if preview:page.locator('#paired').screenshot(path=str(CACHE/'board-paired.jpg'),quality=92)
            for btn in page.locator('#pairSelect button').all():
                if not btn.is_enabled():continue
                btn.click()
                ctl=page.locator('#pairedPlace button')
                assert ctl.count()==int(btn.inner_text().split(' · ')[-1])
                ctl.last.click();photos()
                if ctl.count()>1:
                    page.locator('#pairNext').click();photos()
                    assert ctl.first.get_attribute('aria-pressed')=='true'
            page.locator('#pairSelect button[value="all"]').click()
            assert page.locator('#pairedMethod button').count()==len(groups)
            for num,trial in enumerate(groups):
                expected=trial['first']['onTime']
                page.locator(f'#pairedMethod button[value="{num}"]').click()
                assert str(expected)+' / 96'in page.locator('#pairMain').inner_text()
                assert page.locator('#lightStrip i').count()==96
                assert 'undefined' not in page.locator('#paired').inner_text()
                assert page.locator('#repeatNote').is_visible()==(num in (1,3,5)or trial['version'].startswith('visible-'))
                assert page.locator('#lightStrip b').all_inner_texts()==[
                    str(slot['first']['onTime'])+' / 24'for slot in trial['exposures']]
                assert page.locator('#pairedPlace button').count()==24
                photos()
            choices=page.locator('#followClips button')
            assert choices.count()==8
            for i in [*range(1,8),0]:
                choices.nth(i).click()
                player=page.locator('#followPlayer')
                page.wait_for_function('document.querySelector("#followPlayer").readyState>=1')
                assert player.evaluate('v=>v.currentSrc')==page.locator('#followOpen').get_attribute('href')
                assert page.locator('#followBars canvas').count()==3
                if i==1:assert '200' in page.locator('#followStory').inner_text()
                assert 'undefined' not in page.locator('#follow').inner_text()
                bar=page.locator('#followBars canvas').last
                assert bar.evaluate("v=>getComputedStyle(v).position==='static' && v.offsetHeight>=30 && v.offsetWidth>150")
                bar.click()
                page.wait_for_function('t=>{const p=document.querySelector("#followPlayer");return !p.seeking&&p.readyState>=2&&Math.abs(p.currentTime-t)<.25}',arg=player.evaluate('v=>v.currentTime'),timeout=8000)
                assert abs(float(bar.get_attribute('aria-valuenow'))-27)<.2
                bar.press('ArrowLeft')
                assert abs(float(bar.get_attribute('aria-valuenow'))-26)<.25
                if preview and i==1:
                    page.wait_for_function('!document.querySelector("#followPlayer").seeking&&document.querySelector("#followPlayer").readyState>=3')
                    page.wait_for_timeout(830)
                    page.locator('#follow').screenshot(path=str(CACHE/'board-tilt.jpg'),quality=92)
            if preview:
                page.wait_for_function('document.querySelector("#followPlayer").readyState>=3')
                page.wait_for_timeout(370)
                page.locator('#follow').screenshot(path=str(CACHE/'board-follow.jpg'),quality=92)
            assert page.locator('#streetGrid button').count()==48
            for i,n in [(0,8),(1,8),(2,11),(3,13),(4,15),(5,16)]:
                page.locator(f'#streetStage button[value="{i}"]').click()
                assert page.locator('#streetGrid .streetReady').count()==n
                assert page.locator('#streetGrid button[aria-pressed=true]').get_attribute('value')=='17'
            assert 'моста' in page.locator('#streetContext').inner_text()
            if preview:page.locator('#streets').screenshot(path=str(CACHE/'board-streets.jpg'),quality=92)
            for css in ['.streetNone','.streetGap','.streetReady']:
                page.locator('#streetGrid '+css).first.click()
                text=page.locator('#streets').inner_text()
                assert 'undefined' not in text and 'NaN'not in text
            assert page.locator('#districtCells button').count()==24
            assert page.locator('#districtCells button[value^="hold-"]').count()==24
            assert 'новых обзорах' in page.locator('#districtLimits').inner_text()
            page.locator('#districtRun button[value="sites-first"]').click()
            assert '8 / 24' in page.locator('#districtStats').inner_text()
            page.locator('#districtRun button[value="native-c"]').click()
            assert '23 / 24' in page.locator('#districtStats').inner_text()
            page.locator('#districtCells button[value="district-09"]').click()
            assert '11,21' in page.locator('#siteDetail').inner_text()
            for group in ('sparse','dense','medium','all'):
                page.locator('#density').select_option(value=group)
                assert page.locator('#districtCells button').count()==(24 if group=='all' else 8)
                page.wait_for_function('()=>[...document.querySelectorAll("#districtFrames img")].every(i=>i.complete&&i.naturalWidth>700)')
            assert 'undefined' not in page.locator('#districts').inner_text()
            if preview:
                page.locator('#districtRun button[value="native-hold1"]').click()
                page.locator('#districtCells button[value="hold-05"]').click()
                page.evaluate('document.querySelector("#districts").scrollIntoView()')
                page.screenshot(path=str(CACHE/'board-districts.jpg'),quality=85)
            for name in ['leaf','ground','lens','sky']:
                page.locator('#material button[value="'+name+'"]').click()
                page.wait_for_function('m=>["before","corrected"].every(k=>{const f=document.getElementById(k);return f.complete && f.naturalWidth===(["lens","sky"].includes(m)?896:1920) && f.src.includes(m)})',arg=name)
                page.locator('#wipe').press('Home')
                assert page.locator('#edge').evaluate('e=>e.style.left')=='0%'
                page.locator('#wipe').press('End')
                assert page.locator('#edge').evaluate('e=>e.style.left')=='100%'
            for group,count in (('offset',14),('base',7),('dual',14)):
                page.locator('#setGroup button[value="'+group+'"]').click()
                assert page.locator('#results tr').count()==count
                assert page.locator('#proof > div').count()==4
                assert page.locator('#integrity > div').count()==3
            assert 'undefined' not in page.locator('#measure').inner_text()
            if preview:
                page.locator('#material button[value="leaf"]').click()
                page.evaluate('document.querySelector("#measure").scrollIntoView()')
                page.screenshot(path=str(CACHE/'board-measures.jpg'),quality=85)
            assert page.locator('#openingGrid button').count()==21
            for key in ('first','second','third','settle-b'):
                page.locator(f'#openingMode button[value="{key}"]').click()
                assert key in page.locator('#openReceipt').get_attribute('href')
                for idx in (0,1,6):
                    page.locator(f'#openingGrid button[value="{idx}"]').click()
                    assert f'R{idx:02d}'in page.locator('#openingTag').inner_text()
                    assert 'NaN'not in page.locator('#androidstart').inner_text()
                assert 'XYZ'in page.locator('#openingText').inner_text()
            page.locator('#openingGrid button[value="18"]').click()
            assert '86' in page.locator('#openingText').inner_text()
            if preview:
                page.locator('#androidstart').screenshot(path=str(CACHE/'board-opening.jpg'),quality=87)
            for name,count,first in [('delivery-northexit',11,'5,70'),('delivery-steppe',11,'7,93'),('delivery-am',9,'6,71'),('delivery-al',9,'8,28'),('delivery-aj',11,'6,75'),('delivery-af',11,'7,07'),('delivery-ad',8,'6,26'),('delivery-ab',7,'6,21'),('delivery-aa',11,'8,79'),('delivery-x',8,'7,20'),('delivery-w',8,'7,35'),('delivery-o',8,'7,48'),('delivery-p',6,'8,56')]:
                page.locator('#track').select_option(value=name)
                assert page.locator('#stops button').count()==count
                assert 'Поиск по всей карте' in page.locator('#limitations').inner_text()
                assert first in page.locator('#routeFacts').inner_text()
                page.locator('#stops button').nth(3).click()
                assert 'Скутер' in page.locator('#sceneType').inner_text()
                if preview and name=='delivery-aa':
                    page.evaluate('document.querySelector("#tracks").scrollIntoView()')
                    page.screenshot(path=str(CACHE/'board-global.jpg'),quality=88)
                page.locator('#stops button').last.click()
                assert 'К цели' in page.locator('#sceneType').inner_text()
            for name,count in [('delivery-northday',10),('delivery-z',9),('delivery-y',10)]:
                page.locator('#track').select_option(value=name)
                assert page.locator('#stops button').count()==count
                assert 'Остановка' in page.locator('#finish').inner_text()
            for name in ('delivery-u','delivery-v'):
                page.locator('#track').select_option(value=name)
                assert page.locator('#stops button').count()==6
                assert 'Остановка' in page.locator('#finish').inner_text()
                if name=='delivery-v':
                    assert '7,41 м' in page.locator('#routeFacts').inner_text()
                    assert 'Заезд провален' in page.locator('#limitations').inner_text()
            page.locator('#track').select_option(value='delivery-c')
            assert page.locator('#stops button').count()==6
            page.locator('#stops button').nth(3).click()
            assert 'Скутер' in page.locator('#sceneType').inner_text()
            if preview:
                page.evaluate('document.querySelector("#tracks").scrollIntoView()')
                page.screenshot(path=str(CACHE/'board-transfer.jpg'),quality=85)
            page.locator('#stops button').last.click()
            assert 'К цели' in page.locator('#sceneType').inner_text()
            assert '74 см' in page.locator('#routeFacts').inner_text()
            for kind in ['engine','walk','ride']:
                page.locator('#kind button[value="'+kind+'"]').click()
                for opt in page.locator('#track option').all():
                    page.locator('#track').select_option(value=opt.get_attribute('value'))
                    if kind=='engine':
                        assert 'NaN'not in page.locator('#tracks').inner_text()
                        page.locator('#slider').press('End')
                        if page.locator('#finish').inner_text()=='Остановка':continue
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
            for site in ('waterfront','station','garage'):
                page.locator('#pairSite button[value="'+site+'"]').click()
                for effect in ('cross1','cross2'):
                    page.locator('#pairMode button[value="'+effect+'"]').click()
                    page.wait_for_function('arr=>arr.every(([id,name,width])=>{const f=document.getElementById(id);return f.complete && f.naturalWidth===width && f.src.endsWith(name)})',arg=[
                        ['androidStill','android-'+site+'.jpg',1920],['standStill',effect+'-'+site+'.png',896]])
                    assert 'NaN' not in page.locator('#crossStats').inner_text()
            if preview:
                page.set_viewport_size(dict(width=1440,height=950))
                page.evaluate('document.querySelector("#client").scrollIntoView()')
                page.screenshot(path=str(CACHE/'board-client.jpg'),quality=85)
            for item in page.locator('a').evaluate_all('a=>a.map(x=>x.href)'):
                url=urlparse(item)
                if url.scheme!='file':raise ValueError(item)
                target=Path(unquote(url.path).lstrip('/')).resolve()
                if not target.is_file()or (not target.is_relative_to(HOME) and item not in {v['url']for v in allowed}):raise ValueError(item)
            assert not errors,errors[:5]
            print('PASS',page.locator('#playlist button').count(),'movies',page.locator('#series option').count(),'series',flush=True)
        finally:ctx.close()
if __name__=='__main__':test('--preview'in sys.argv)
