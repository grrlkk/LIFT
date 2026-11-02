// Uses the existing Playwright installation via NODE_PATH; no model calls.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const base = process.env.FIGURE_URL || 'http://127.0.0.1:8766';
const out = path.resolve(__dirname, '../public/figures');

async function checkLayout(page) {
  const bad = await page.evaluate(() => {
    const bad = [];
    for (const e of document.querySelectorAll('.paper-sheet,.paper-draft,.paper-revision-grid,.paper-revision-grid>section,.paper-quote,.paper-next-tasks')) {
      if (e.scrollHeight > e.clientHeight + 2 || e.scrollWidth > e.clientWidth + 2)
        bad.push({element:e.className,client:[e.clientWidth,e.clientHeight],scroll:[e.scrollWidth,e.scrollHeight]});
    }
    const grid=document.querySelector('.paper-revision-grid'),strip=document.querySelector('.paper-state-update');
    if(grid&&strip)for(const card of grid.children)if(card.getBoundingClientRect().bottom>strip.getBoundingClientRect().top)
      bad.push({overlap:card.className});
    for(const card of document.querySelectorAll('.paper-draft')){
      const content=card.querySelector('.paper-excerpt'),plan=card.querySelector('.paper-initial-plan');
      if(content.getBoundingClientRect().bottom>plan.getBoundingClientRect().top)bad.push({overlap:card.className});
    }
    return bad;
  });
  assert.deepEqual(bad, [], JSON.stringify(bad));
}

(async () => {
  fs.mkdirSync(out,{recursive:true});
  const browser=await chromium.launch({headless:true});
  const errors=[],files=[];let posts=0;
  try {
    const page=await browser.newPage({viewport:{width:1600,height:1000},deviceScaleFactor:2});
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',r=>{if(r.method()==='POST')posts++;});
    const response=await page.request.get(base+'/api/paper-scenarios');
    assert.equal(response.status(),200);
    const raw=await response.text(),data=JSON.parse(raw);
    assert.equal(data.mode,'recorded_live_runs');
    for(const lang of ['ko','en'])for(const view of ['compare','scenario'])for(const turn of view==='compare'?[1]:[1,2,3]) {
      const filename=view==='compare'?`initial-planning-${lang}`:`adaptive-replanning-${lang}-turn${turn}`;
      await page.emulateMedia({media:'screen'});
      await page.goto(`${base}/?view=${view}&lang=${lang}&turn=${turn}`);
      await page.locator('.paper-sheet').waitFor();
      await page.evaluate(()=>document.fonts.ready);
      for(const size of [{width:1366,height:768},{width:1600,height:1000}]){
        await page.setViewportSize(size);await checkLayout(page);
      }
      if(view==='compare'){
        assert((await page.locator('.paper-score').allTextContents()).some(t=>t.includes('63.20')));
        assert((await page.locator('.paper-score').allTextContents()).some(t=>t.includes('23.40')));
      }else{
        assert.equal(await page.locator('.paper-rounds button[aria-pressed=true]').count(),1);
        const selected=await page.locator('.paper-rounds button[aria-pressed=true]').innerText();assert(selected.includes(String(turn)));
      }
      await page.locator('.paper-sheet').screenshot({path:path.join(out,filename+'.png')});
      await page.emulateMedia({media:'print'});await checkLayout(page);
      await page.pdf({path:path.join(out,filename+'.pdf'),preferCSSPageSize:true,printBackground:true});
      files.push(filename+'.png',filename+'.pdf');
    }
    await page.emulateMedia({media:'screen'});
    await page.goto(base+'/?view=scenario&lang=ko&turn=2');
    await page.getByRole('button',{name:'원문·전체 근거',exact:true}).click();
    await page.getByRole('dialog').waitFor();
    assert((await page.getByRole('dialog').innerText()).includes('review.json'));
    assert.equal(await page.locator('pre').count(),0);
    await page.keyboard.press('Escape');assert.equal(await page.getByRole('dialog').count(),0);
    await page.getByRole('button',{name:'다음 수정 보기 →'}).click();
    assert((await page.locator('.paper-next h3').innerText()).includes('종료'));
    await page.getByRole('button',{name:'EN',exact:true}).click();
    assert.equal(await page.locator('html').getAttribute('lang'),'en');
    assert((await page.locator('.paper-next h3').innerText()).includes('Stop'));
    await page.getByRole('button',{name:'Figure view',exact:true}).click();
    assert.equal(await page.locator('.paper-topbar').isVisible(),false);
    await page.keyboard.press('Escape');assert.equal(await page.locator('.paper-topbar').isVisible(),true);
    assert.equal(posts,0);assert.deepEqual(errors,[]);
    const manifest={created_at:new Date().toISOString(),source_api_sha256:crypto.createHash('sha256').update(raw).digest('hex'),
      cases:{initial:data.initial.drafts.map(d=>({row:d.row,sha256:d.source_sha256})),
        replanning:data.replanning.turns.map(t=>({row:data.replanning.row,turn:t.number,sha256:t.source_sha256}))},
      files,checks:{desktop_sizes:2,states:8,languages:2,no_overflow:true,no_card_overlap:true,source_dialog:true,replay_navigation:true,figure_mode:true,post_requests:posts,js_errors:errors}};
    fs.writeFileSync(path.join(out,'manifest.json'),JSON.stringify(manifest,null,2)+'\n');
    console.log(JSON.stringify({output:out,...manifest.checks,exported:files.length}));
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
