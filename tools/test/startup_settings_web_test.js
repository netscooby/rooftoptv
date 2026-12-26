const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE ||
    (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});
  try {
    const page = await browser.newPage(), errors = [], posts = [], stored = {};
    page.on('pageerror', e => errors.push(e.message));
    const fields = process.argv[2] ? JSON.parse(fs.readFileSync(process.argv[2], 'utf8')).items : [
      {key:'fast_start', group:'Tuner & streams', label:'Fast start', type:'bool', default:false}
    ];
    const view = () => ({items:fields.map(f => ({...f, value:stored[f.key] ?? f.default,
      custom:Object.hasOwn(stored,f.key), help:'Optional two-second analysis for new captures', restart:false})),
      path:'/fixture/config.json', writable:true, pending_restart:[], can_restart:false});
    await page.route('http://fixture/**', async route => {
      const request = route.request();
      if (request.url().endsWith('/api/lineup')) return route.fulfill({json:[]});
      if (request.url().endsWith('/api/config')) {
        if (request.method() === 'POST') {
          const body = request.postDataJSON(); posts.push(body);
          for (const [key,value] of Object.entries(body)) {
            if (value === null) delete stored[key]; else stored[key] = value;
          }
          return route.fulfill({json:{view:view(), applied:Object.keys(body)}});
        }
        return route.fulfill({json:view()});
      }
      return route.fulfill({body:fs.readFileSync(path.join(__dirname,'../../web/config.html'),'utf8'),contentType:'text/html'});
    });
    await page.goto('http://fixture/config.html');
    const toggle = page.getByLabel('Fast start', {exact:true});
    await toggle.waitFor();
    if (process.argv[2]) assert.equal(await page.locator('.row').count(), 28);
    assert.equal(await toggle.isChecked(),false);
    assert.equal(await page.locator('#f-startup_mode, #f-startup_analysis_seconds').count(),0);
    assert.equal(posts.length,0,'opening Settings must not enable Fast start or save defaults');
    await toggle.check();
    await page.getByRole('button',{name:'Save changes',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    assert.deepEqual(stored,{fast_start:true});
    assert.equal(await page.locator('#restart').isVisible(),false);
    await page.reload(); assert.equal(await toggle.isChecked(),true);
    await toggle.uncheck();
    await page.getByRole('button',{name:'Save changes',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    assert.deepEqual(stored,{fast_start:false});
    await page.reload(); assert.equal(await toggle.isChecked(),false);
    await toggle.check(); await page.getByRole('button',{name:'Save changes',exact:true}).click();
    await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    await page.locator('.row[data-key=fast_start]').getByRole('button',{name:'reset',exact:true}).click();
    await page.waitForFunction(() => !document.querySelector('#f-fast_start').checked);
    assert.deepEqual(stored,{}); assert.deepEqual(errors,[]);
    console.log('PASS Fast start toggle: off by default, boolean save/reload, disable/reset, no duration control or restart');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
