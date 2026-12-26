// Synthetic restart identities and failures; no installed service is restarted.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});
  try {
    for (const scenario of ['new-instance', 'old-instance', 'unavailable', 'rejected', 'lost-response', 'missing-identity']) {
      const page = await browser.newPage();
      let infos = 0, posts = 0, warning = '';
      await page.addInitScript(() => {
        let elapsed = 0;
        const now = Date.now.bind(Date), timer = window.setTimeout.bind(window);
        Date.now = () => now() + elapsed;
        window.setTimeout = (fn, ms, ...args) => timer(() => {elapsed += ms; fn(...args);}, 0);
      });
      page.on('dialog', async dialog => {warning = dialog.message(); await dialog.accept();});
      await page.route('http://fixture/**', async route => {
        const req = route.request(), url = req.url();
        if (url.endsWith('/api/lineup')) return route.fulfill({json:[]});
        if (url.endsWith('/api/config')) return route.fulfill({json:{items:[], path:'/fixture/config.json', writable:true, pending_restart:['fixture'], can_restart:true}});
        if (url.endsWith('/api/info')) {
          infos++;
          if (infos > 1 && scenario === 'unavailable') return route.fulfill({status:503, json:{error:'Synthetic unavailable'}});
          const boot = scenario === 'missing-identity' ? undefined : infos > 2 && ['new-instance', 'lost-response'].includes(scenario) ? 'new-fixture' : 'old-fixture';
          return route.fulfill({json:{boot_id:boot}});
        }
        if (url.endsWith('/api/restart')) {
          posts++;
          if (scenario === 'lost-response') return route.abort();
          return route.fulfill({status:scenario === 'rejected' ? 403 : 200, json:scenario === 'rejected' ? {error:'Synthetic denied'} : {ok:true, boot_id:'old-fixture'}});
        }
        return route.fulfill({body:fs.readFileSync(path.join(__dirname,'../../web/config.html')), contentType:'text/html'});
      });
      await page.goto('http://fixture/config.html');
      await page.getByRole('button', {name:'Restart now', exact:true}).click();
      await page.waitForFunction(() => /\b(ok|bad)\b/.test(document.querySelector('#msg').className));
      const success = await page.locator('#msg').evaluate(e => e.classList.contains('ok'));
      assert.equal(success, ['new-instance', 'lost-response'].includes(scenario), scenario);
      assert.ok(warning.includes('Viewers attempt to reconnect automatically'));
      assert.ok(warning.includes('may be incomplete and may not resume'));
      assert.equal(posts, scenario === 'missing-identity' ? 0 : 1);
      assert.ok(await page.getByRole('button', {name:'Restart now', exact:true}).isEnabled());
      await page.close();
      console.log('PASS restart confirmation: ' + scenario);
    }
  } finally {await browser.close();}
})().catch(error => {console.error(error); process.exitCode = 1;});
