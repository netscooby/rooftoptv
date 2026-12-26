// Offline real-page fixtures. No tuner or external requests.
const {chromium} = require('playwright');
const {fixtureBrowserArgs} = require('./browser_fixture_network');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const root = path.join(__dirname, '../../web');
function parseCsv(text) {
  const rows = []; let row = [], cell = '', quoted = false;
  text = text.replace(/^\ufeff/, '');
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (ch === '"') {
      if (quoted && text[i + 1] === '"') {cell += '"'; i++;} else quoted = !quoted;
    } else if (!quoted && ch === ',') {row.push(cell); cell = '';}
    else if (!quoted && ch === '\r' && text[i + 1] === '\n') {row.push(cell); rows.push(row); row = []; cell = ''; i++;}
    else cell += ch;
  }
  assert.equal(quoted, false); return rows;
}
async function exportedCsv(page) {
  const waiting = page.waitForEvent('download');
  await page.getByRole('button', {name:'Export CSV', exact:true}).click();
  const download = await waiting;
  assert.equal(download.suggestedFilename(), 'rooftoptv-signal-scan.csv');
  const stream = await download.createReadStream(), chunks = [];
  for await (const chunk of stream) chunks.push(chunk);
  const text = Buffer.concat(chunks).toString('utf8');
  assert.ok(text.startsWith('\ufeff')); return parseCsv(text);
}
(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined), args:fixtureBrowserArgs()});
  try {
    for (const width of [1440, 390]) {
      const page = await browser.newPage({viewport:{width, height:900}});
      const errors = [], calls = [];
      let scanToken = '', running = false, cancelled = false, stale = false, done = false, selected = [];
      page.on('pageerror', e => errors.push(e.message));
      const result = () => ({token:scanToken, running, cancelled, rows:selected.map(channel => ({channel, name:'Synthetic, "Station"\nCafé',
        phase:done ? 'atsc1' : 'pending', attempts:done ? 1 : 0, status:done ? 'ok' : 'not scanned yet',
        signal_strength_pct:81, signal_quality_pct:92, symbol_quality_pct:100, tuner:0, bytes_received:0, error:'=1+1'}))});
      await page.route('**/*', async route => {
        const req = route.request(), url = new URL(req.url());
        if (url.hostname !== 'rooftoptv.test') return route.abort();
        if (url.pathname.startsWith('/api/hdhr/')) {
          assert.equal(url.search, '', 'Session tokens must not appear in URLs');
          calls.push({path:url.pathname, method:req.method(), body:req.postData()});
          if (url.pathname.endsWith('/lineup')) return route.fulfill({json:[{guide:'1.1', name:'Synthetic One'}, {guide:'2.1', name:'<Synthetic Two>'}]});
          if (url.pathname.endsWith('/monitor')) return route.fulfill({json:{tuners:[{tuner:0, state:stale ? 'STALE 5s: Synthetic error' : 'updated 0s ago', values:{'Signal Strength':'81%', 'Virtual Channel':'1.1 Synthetic'}}]}});
          if (url.pathname.endsWith('/stop')) {assert.equal(req.postDataJSON().token, scanToken); cancelled = true; running = false;}
          if (req.method() === 'POST' && url.pathname.endsWith('/scan')) {scanToken = req.postDataJSON().token; selected = req.postDataJSON().channels; running = true; cancelled = false; done = false;}
          return route.fulfill({json:result()});
        }
        const name = url.pathname.slice(1);
        if (!['hdhr-scan.html','hdhr-monitor.html','hdhr.css','hdhr.js','brand-mark.svg'].includes(name)) return route.abort();
        return route.fulfill({body:fs.readFileSync(path.join(root,name)), contentType:name.endsWith('.js') ? 'application/javascript' : name.endsWith('.css') ? 'text/css' : name.endsWith('.svg') ? 'image/svg+xml' : 'text/html'});
      });
      await page.goto('http://rooftoptv.test/hdhr-scan.html');
      await page.getByText('Choose stations to scan.').waitFor();
      assert.ok(await page.getByRole('button', {name:'Scan selected', exact:true}).isDisabled());
      assert.ok(await page.getByRole('button', {name:'Export CSV', exact:true}).isDisabled());
      await page.getByLabel('2.1 · <Synthetic Two>').check();
      const view = page.getByLabel('View', {exact:true});
      assert.equal(await view.inputValue(), 'table');
      assert.ok(await page.getByRole('table').isVisible());
      assert.equal(await page.getByRole('row').count(), 3);
      assert.equal(await page.locator('#scan-rows tr').nth(1).locator('.station').textContent(), '<Synthetic Two>');
      assert.ok(await page.getByLabel('2.1 · <Synthetic Two>').isChecked());
      await page.getByRole('button', {name:'Scan selected', exact:true}).click();
      await page.getByText('Scanning · 0/1 stations processed').waitFor();
      assert.deepEqual(selected, ['2.1']);
      const partial = await exportedCsv(page);
      assert.equal(partial.length, 2);
      assert.equal(partial[1][partial[0].indexOf('status')], 'not scanned yet');
      assert.ok(await page.getByRole('checkbox').first().isDisabled());
      assert.ok(await view.isEnabled());
      await view.selectOption('cards');
      assert.ok(await page.getByLabel('2.1 · <Synthetic Two>').isChecked());
      assert.ok(await page.getByLabel('2.1 · <Synthetic Two>').isDisabled());
      await view.selectOption('table');
      assert.equal(await page.locator('#scan-rows tr').nth(1).locator('.status').textContent(), 'not scanned yet');
      assert.equal(calls.filter(c => c.method === 'POST' && c.path.endsWith('/scan')).length, 1);
      await page.getByRole('button', {name:'Stop scan', exact:true}).click();
      await page.getByText('Stopped · 0/1 stations processed').waitFor();
      await page.getByRole('button', {name:'Select all', exact:true}).click();
      await page.getByRole('button', {name:'Scan selected', exact:true}).click();
      await page.getByText('Scanning · 0/2 stations processed').waitFor();
      assert.deepEqual(selected, ['1.1','2.1']);
      done = true; running = false;
      await page.getByText('Finished · 2/2 stations processed').waitFor();
      assert.equal(await page.locator('#scan-rows tr').first().locator('.signal_quality_pct').textContent(), '92');
      assert.equal(await page.locator('#scan-rows tr').first().locator('.tuner').textContent(), '0');
      const channelLeft = await page.locator('#scan-rows th').first().evaluate(e => e.getBoundingClientRect().left);
      await page.locator('#table-view').evaluate(e => {e.scrollLeft = 500;});
      assert.ok(await page.locator('#table-view').evaluate(e => e.scrollLeft > 0));
      assert.equal(await page.locator('#scan-rows th').first().evaluate(e => e.getBoundingClientRect().left), channelLeft);
      await page.locator('#table-view').evaluate(e => {e.scrollLeft = 0;});
      const scanRequests = calls.filter(c => c.method === 'POST' && c.path.endsWith('/scan')).length;
      const csv = await exportedCsv(page), header = csv[0];
      assert.equal(csv.length, 3); assert.equal(header.length, 25);
      const schema = fs.readFileSync(path.join(__dirname, '../hdhr/hdhr_signal_scan.py'), 'utf8').match(/CSV_FIELDS = \[([\s\S]*?)\]/)[1];
      assert.deepEqual(header, Array.from(schema.matchAll(/'([^']+)'/g), m => m[1]));
      assert.equal(csv[1][header.indexOf('name')], 'Synthetic, "Station"\nCafé');
      assert.equal(csv[1][header.indexOf('error')], "'=1+1");
      assert.equal(csv[1][header.indexOf('tuner')], '0');
      assert.equal(csv[1][header.indexOf('bytes_received')], '0');
      assert.equal(csv[1][header.indexOf('frequency')], '');
      if (process.env.SHOT_DIR) {
        fs.mkdirSync(process.env.SHOT_DIR, {recursive:true});
        await page.screenshot({path:path.join(process.env.SHOT_DIR, 'scan-table-' + width + '.png'), fullPage:true});
      }
      await view.selectOption('cards');
      assert.deepEqual(await exportedCsv(page), csv);
      assert.equal(await page.locator('dd').filter({hasText:/^92$/}).count(), 2);
      assert.equal(await page.locator('#grid article').first().locator('.state').textContent(), 'ok · atsc1 · attempts 1');
      await view.selectOption('table');
      assert.equal(await page.locator('#scan-rows tr').first().locator('.status').textContent(), 'ok');
      assert.equal(calls.filter(c => c.method === 'POST' && c.path.endsWith('/scan')).length, scanRequests);
      assert.equal(await page.locator('input:checked').count(), 2);
      assert.equal(await page.locator('a[download]').count(), 0);
      await page.getByRole('button', {name:'Clear selection', exact:true}).click();
      assert.deepEqual(await exportedCsv(page), csv);
      assert.equal(calls.filter(c => c.method === 'POST' && c.path.endsWith('/scan')).length, scanRequests);
      assert.ok(await page.getByRole('button', {name:'Scan selected', exact:true}).isDisabled());
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await page.goto('http://rooftoptv.test/hdhr-monitor.html');
      await page.locator('#message').filter({hasText:/^Updated /}).waitFor();
      assert.equal(await page.getByText('updated 0s ago', {exact:true}).count(), 0);
      assert.ok(await page.locator('#grid .state').isHidden());
      const updated = await page.locator('#message').textContent();
      stale = true;
      await page.getByText('STALE 5s: Synthetic error', {exact:true}).waitFor();
      await page.getByText('81%', {exact:true}).waitFor();
      assert.notEqual(await page.locator('#message').textContent(), updated);
      stale = false;
      await page.getByText('STALE 5s: Synthetic error', {exact:true}).waitFor({state:'hidden'});
      assert.ok(await page.locator('#grid .state').isHidden());
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.ok(calls.every(c => !c.path.includes('monitor') || c.method === 'GET'));
      assert.deepEqual(errors, []);
      await page.close();
      console.log('PASS HDHR Table default, CSV snapshots, view switching without rescans and monitor freshness at ' + width);
    }
  } finally {await browser.close();}
})().catch(e => {console.error(e); process.exitCode = 1;});
