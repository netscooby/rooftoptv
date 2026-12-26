// Offline alignment page acceptance with synthetic stations and signal readings.
const {chromium} = require('playwright');
const {fixtureBrowserArgs} = require('./browser_fixture_network');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined), args:fixtureBrowserArgs()});
  try {
    for (const viewport of [{width:1440,height:900}, {width:1280,height:720}, {width:390,height:844}]) {
      const {width} = viewport;
      const page = await browser.newPage({viewport}), calls = [], errors = [];
      let running = false, stale = false, quality = '0%', blocked = false, previewUrl = null, beacon = false;
      page.on('pageerror', e => errors.push(e.message));
      page.on('console', message => {if (message.text() === 'fixture-alignment-beacon') beacon = true;});
      await page.route('**/*', async route => {
        const req = route.request(), url = new URL(req.url());
        if (url.hostname !== 'rooftoptv.test') return route.abort();
        if (url.pathname === '/api/hdhr/lineup') return route.fulfill({json:[{guide:'1.1',name:'<Synthetic One>'},{guide:'2.1',name:'Synthetic Two'}]});
        if (url.pathname.startsWith('/api/hdhr/alignment/')) {
          calls.push({action:url.pathname.split('/').pop(), body:req.postDataJSON()});
          if (url.pathname.endsWith('/start')) {
            if (blocked) return route.fulfill({status:502, json:{error:'No idle capable tuner.'}});
            running = true;
          }
          if (url.pathname.endsWith('/stop')) running = false;
          return route.fulfill({json:{running, channel:'1.1', tuner:1, state:quality === '0%' ? 'Signal lost · retrying' : 'Receiving',
            attempts:7, playlist:previewUrl, stale, error:'', values:{'Signal Strength':'81%','Signal Quality':quality,'Symbol Quality':'none',Frequency:'Synthetic frequency'}}});
        }
        if (url.pathname === '/leave') return route.fulfill({body:'Closed alignment'});
        const name = url.pathname.slice(1);
        if (!['antenna.html','antenna.css','antenna.js','hdhr.css','hls.min.js','brand-mark.svg'].includes(name)) return route.abort();
        return route.fulfill({body:fs.readFileSync(path.join(__dirname,'../../web',name)), contentType:name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : 'text/html'});
      });
      await page.goto('http://rooftoptv.test/antenna.html');
      await page.getByText('Choose a station to align.', {exact:true}).waitFor();
      assert.ok(await page.getByRole('button', {name:'Play',exact:true}).isDisabled());
      await page.getByRole('radio', {name:'1.1 · <Synthetic One>',exact:true}).check();
      await page.getByRole('button', {name:'Play',exact:true}).click();
      await page.getByText('Signal lost · retrying · Attempt 7', {exact:true}).waitFor();
      assert.equal(await page.locator('.level strong').nth(1).textContent(),'0%');
      assert.equal(await page.locator('.level strong').nth(2).textContent(),'—');
      assert.ok(await page.getByRole('radio').first().isDisabled());
      assert.ok(await page.getByRole('button', {name:'Stop',exact:true}).isEnabled());
      const owner = calls.find(c => c.action === 'start').body.token;
      assert.match(owner,/^[a-f0-9]{32}$/);
      stale = true;
      await page.locator('#levels.stale').waitFor();
      await page.evaluate(() => {
        window.previewLoads = 0;
        window.Hls = class {
          static Events = {ERROR:'error'};
          static isSupported() {return true;}
          on(_, handler) {window.previewFatal = () => handler(null, {fatal:true});}
          loadSource() {window.previewLoads++;}
          attachMedia() {}
          destroy() {}
        };
      });
      previewUrl = '/hls/.streams/align-fixture/index.m3u8';
      quality = '93%'; stale = false;
      await page.getByText('Receiving · Attempt 7', {exact:true}).waitFor();
      assert.equal(await page.locator('.level strong').nth(1).textContent(),'93%');
      assert.equal(calls.filter(c => c.action === 'start').length,1);
      await page.waitForFunction(() => window.previewLoads === 1);
      await page.evaluate(() => window.previewFatal());
      await page.waitForFunction(() => window.previewLoads >= 2);
      assert.equal(calls.filter(c => c.action === 'start').length,1,'preview recovery does not replace tuner owner');
      assert.ok(calls.filter(c => c.action === 'ping').every(c => c.body.token === owner));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.equal(await page.locator('#preview').evaluate(video => video.controls),false,'alignment preview has no competing playback controls');
      if (width > 700) {
        assert.ok(await page.locator('#readings-state').evaluate(el => el.getBoundingClientRect().bottom <= innerHeight),
          'all signal readings fit the desktop viewport');
        assert.ok(await page.locator('.station-panel .controls').evaluate(el =>
          el.getBoundingClientRect().bottom <= document.querySelector('#stations').getBoundingClientRect().top),
          'alignment actions sit above the station list');
      }
      await page.screenshot({path:path.join(__dirname,'.work','antenna-'+width+'.png'),fullPage:true});
      await page.getByRole('button', {name:'Stop',exact:true}).click();
      await page.getByText('Stopped · tuner released', {exact:true}).waitFor();
      assert.equal(calls.filter(c => c.action === 'stop').at(-1).body.token,owner);
      assert.ok(await page.getByRole('radio').first().isEnabled());
      blocked = true;
      await page.getByRole('button', {name:'Play',exact:true}).click();
      await page.getByText('No idle capable tuner.', {exact:true}).waitFor();
      assert.ok(await page.getByRole('button', {name:'Play',exact:true}).isEnabled());
      blocked = false;
      await page.getByRole('button', {name:'Play',exact:true}).click();
      await page.getByText('Receiving · Attempt 7', {exact:true}).waitFor();
      await page.evaluate(() => {
        const original = navigator.sendBeacon.bind(navigator);
        navigator.sendBeacon = (...args) => {console.debug('fixture-alignment-beacon'); return original(...args);};
        window.dispatchEvent(new PageTransitionEvent('pagehide'));
      });
      await page.waitForTimeout(100);
      assert.ok(beacon,'pagehide invokes release beacon');
      await page.goto('http://rooftoptv.test/leave');
      assert.deepEqual(errors,[]);
      await page.close();
    }
    console.log('Alignment desktop/phone selection, signal-loss polling, recovery, stale levels, Stop, failed start and close beacon passed.');
  } finally {await browser.close();}
})().catch(e => {console.error(e); process.exitCode = 1;});
