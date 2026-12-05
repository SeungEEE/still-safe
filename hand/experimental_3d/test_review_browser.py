"""Optional real-browser checks. Requires Playwright and its Chromium in /tmp."""
import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright,expect


def run(html,out):
    out.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(headless=True,args=['--no-sandbox'])
        context=browser.new_context(viewport={'width':1500,'height':1050},accept_downloads=True)
        page=context.new_page();errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(html.resolve().as_uri())
        expect(page.locator('#frameTitle')).to_contain_text('#0')
        page.wait_for_timeout(200)
        initial=page.evaluate('reviewEditor.exportProject()')
        assert initial['videos']['fixed']['frames'][0]['user_annotation']['status']=='draft'
        assert len(initial['videos']['fixed']['frames'])<20
        def geometry():return page.evaluate("reviewEditor.exportProject().videos.fixed.frames[0].user_annotation.geometry")
        original=geometry()
        page.locator('#field').select_option('pinch_line_px')
        box=page.locator('#canvas').bounding_box()
        def pixel(x,y):return (box['x']+x*box['width']/640,box['y']+y*box['height']/480)
        start=pixel(*original['pinch_line_px'][0]);end=pixel(185,90)
        page.mouse.move(*start);page.mouse.down();page.mouse.move(*end,steps=8);page.mouse.up()
        assert geometry()['pinch_line_px'][0]==[185,90]
        page.keyboard.press('Control+z')
        assert geometry()==original
        # Both polygon arrays remain separate and editable.
        page.locator('#field').select_option('static_regions_px')
        page.locator('#addPolygon').click()
        for p in [(30,230),(100,230),(100,300)]:page.mouse.click(*pixel(*p))
        assert len(geometry()['static_regions_px'])==3
        assert len(geometry()['static_regions_px'][2])==3
        page.locator('#reset').click()
        assert geometry()['static_regions_px'][2]==[]
        page.locator('#undo').click()
        assert len(geometry()['static_regions_px'][2])==3
        page.locator('#removePolygon').click()
        assert geometry()==original
        page.locator('#confirm').click()
        assert page.locator('#status').inner_text()=='작성 완료'
        page.locator('#canvas').focus();page.keyboard.press('ArrowRight')
        assert '#36' in page.locator('#frameTitle').inner_text()
        before_auto=page.evaluate('reviewEditor.exportProject().videos.fixed.frames[1].automatic')
        page.locator('#copyPrevious').click()
        assert '확인 필요' in page.locator('#status').inner_text()
        assert page.evaluate('reviewEditor.exportProject().videos.fixed.frames[1].user_annotation.status')=='copied_unconfirmed'
        assert page.evaluate('reviewEditor.exportProject().videos.fixed.frames[1].automatic')==before_auto
        page.locator('#canvas').focus();page.keyboard.press('ArrowLeft')
        assert geometry()==original
        assert page.locator('#status').inner_text()=='작성 완료'
        page.locator('#videoSelect').select_option('moving')
        page.locator('#frames button[data-frame="961"]').click()
        assert '38.44' in page.locator('#frameTitle').inner_text()
        selected=page.locator('#frames button.active').bounding_box()
        listing=page.locator('#frames').bounding_box()
        assert selected['y']>=listing['y']-2 and selected['y']+selected['height']<=listing['y']+listing['height']+2
        assert page.evaluate('reviewEditor.exportProject().videos.moving.frames.find(f=>f.frame_index===961).user_annotation.geometry.pinch_line_px.length')==0
        page.screenshot(path=str(out/'editor_moving_reconfirm.png'),full_page=True)
        # One complete JSON, load round trip, source mismatch is atomic/rejected.
        with page.expect_download() as download:
            page.locator('#saveProject').click()
        project_file=out/'TEST_ONLY_project.json';download.value.save_as(project_file)
        saved=json.loads(project_file.read_text())
        assert saved['videos']['fixed']['frames'][1]['user_annotation']['status']=='copied_unconfirmed'
        page.locator('#loadProject').set_input_files(str(project_file))
        expect(page.locator('#error')).to_contain_text('불러왔습니다')
        reloaded=page.evaluate('reviewEditor.exportProject()')
        assert reloaded['videos']==saved['videos']
        malformed=json.loads(project_file.read_text());malformed['videos']['fixed']['source_sha256']='wrong'
        invalid=out/'TEST_ONLY_invalid.json';invalid.write_text(json.dumps(malformed))
        page.locator('#loadProject').set_input_files(str(invalid))
        expect(page.locator('#error')).to_contain_text('불러오기 실패')
        assert page.evaluate('reviewEditor.exportProject().videos')==saved['videos']
        page.wait_for_timeout(250);page.reload()
        assert page.evaluate('reviewEditor.exportProject().videos.fixed.frames[1].user_annotation.status')=='copied_unconfirmed'
        assert page.evaluate('reviewEditor.exportProject().videos.fixed.frames[0].user_annotation.status')=='confirmed'
        page.screenshot(path=str(out/'editor_fixed.png'),full_page=True)
        page.set_viewport_size({'width':430,'height':900})
        page.screenshot(path=str(out/'editor_mobile.png'),full_page=True)
        assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth+2')
        assert not errors,errors
        browser.close()
    print('PASS: file:// load, point drag, undo, multi-polygons, reset, frame keys, retained state, copy-unconfirmed, auto/user separation, JSON round trip, invalid import rejection, local restore, responsive layout')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--html',type=Path,required=True);p.add_argument('--out-dir',type=Path,required=True)
    a=p.parse_args();run(a.html,a.out_dir)
