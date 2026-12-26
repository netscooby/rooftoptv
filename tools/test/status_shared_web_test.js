// Render the real /api/status snapshots produced by lifecycle_test.py -k status.
const {chromium} = require('playwright');
const {fixtureBrowserArgs} = require('./browser_fixture_network');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../../web/status.html'), 'utf8');
const snapshots = JSON.parse(fs.readFileSync(path.join(__dirname, '.work/shared-status-api.json'), 'utf8'));
snapshots.separate_capture = JSON.parse(fs.readFileSync(path.join(__dirname, '.work/shared-status-separate-api.json'), 'utf8'));
(async () => {
  const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
  const executablePath = process.env.BROWSER_EXE || (process.platform === 'win32' && fs.existsSync(edge) ? edge : undefined);
  const browser = await chromium.launch({executablePath, headless:true, args:fixtureBrowserArgs()});
  try {
    const page = await browser.newPage();
    let current = snapshots.record_first;
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.pathname === '/status.html') return route.fulfill({body:html, contentType:'text/html; charset=utf-8'});
      if (url.pathname === '/api/status') return route.fulfill({json:current});
      return route.abort();
    });
    await page.goto('http://rooftoptv.test/status.html');
    await page.locator('#t-play td').first().waitFor();
    async function check(name, viewing, playbackIPs, recordings, tuners) {
      current = snapshots[name];
      await page.evaluate(() => refresh());
      assert.equal(await page.locator('#c-view').textContent(), String(viewing), name);
      assert.equal(await page.locator('#c-rec').textContent(), String(recordings), name);
      assert.equal(await page.locator('#c-tuners').textContent(), tuners + ' / 4', name);
      assert.equal(await page.locator('#t-play td.none').count(), playbackIPs.length ? 0 : 1, name);
      if (playbackIPs.length) {
        // Owner registry iteration order is not a Status contract. Membership
        // and duplicate counts must match regardless of attachment start order.
        assert.deepEqual((await page.locator('#t-play tr td:nth-child(3)').allTextContents()).sort(), [...playbackIPs].sort(), name);
        assert.deepEqual(await page.locator('#t-play tr td:nth-child(4)').allTextContents(), playbackIPs.map(() => ''), name + ' uses recording-first position');
      }
      assert.equal(await page.locator('#t-sess td.none').count(), viewing ? 0 : 1, name);
      assert.equal(await page.locator('#t-rec td.none').count(), recordings ? 0 : 1, name);
    }
    await check('record_first', 0, ['127.0.0.1'], 1, 1);
    const original = await page.locator('#t-play').innerText();
    await check('watch_first', 0, ['127.0.0.1'], 1, 1);
    assert.equal(await page.locator('#t-play').innerText(), original);
    assert.equal(await page.locator('#t-play tr td').last().textContent(), '50s');
    await check('two_viewers', 0, ['127.0.0.1', '192.0.2.22'], 1, 1);
    await check('retuned', 1, ['192.0.2.22'], 1, 2);
    assert.match(await page.locator('#t-sess').innerText(), /7\.1/);
    await check('expired', 1, [], 1, 2);
    await check('recording_only', 0, [], 1, 1);
    assert.equal(await page.getByRole('button', {name:'Release Tuner'}).count(), 0);
    await check('finished', 0, [], 0, 0);
    await check('separate_capture', 1, ['a'], 1, 2);
    assert.match(await page.locator('#t-sess').innerText(), /Multiview/);
    assert.match(await page.locator('#t-sess').innerText(), /tile/);
    assert.ok(await page.getByRole('button', {name:'Release Tuner'}).isDisabled());
    console.log('PASS 8 rendered Status snapshots from /api/status: both start orders, two viewers, retune, timeout, DVR-only, completion, separate Multiview capture');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
