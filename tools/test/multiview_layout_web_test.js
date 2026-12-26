// Synthetic players exercise layout changes without a tuner or deployment.
const {chromium} = require('playwright');
const {fixtureBrowserArgs} = require('./browser_fixture_network');
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const root = path.resolve(__dirname, '../..');
(async () => {
  const browser = await chromium.launch({headless: true,
    executablePath: process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined),
    args: [...fixtureBrowserArgs(), '--autoplay-policy=no-user-gesture-required']});
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 720}}), errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', route => {
      const url = new URL(route.request().url()), name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
      if (url.pathname.startsWith('/api/')) return route.fulfill({json:
        name === 'api/lineup' ? [] : name === 'api/guide' ? {channels: {}} :
        name === 'api/dvr' ? {items: [], series: []} : {max_windows: 4}});
      if (['index.html', 'brand-mark.svg', 'hls.min.js'].includes(name)) return route.fulfill({
        body: fs.readFileSync(path.join(root, 'web', name)),
        contentType: name.endsWith('.js') ? 'application/javascript' : name.endsWith('.svg') ? 'image/svg+xml' : 'text/html'});
      return route.abort();
    });
    await page.goto('http://rooftoptv.test/');
    await page.waitForFunction(() => typeof mvLayoutMenu === 'function');
    assert.equal(await page.evaluate(() => MV.layout), 'balanced');
    async function setup(count) {
      await page.evaluate(count => {
        if (topLayer() === dlgLayer) dlgLayer.close();
        MV.wins.forEach(w => w.video.srcObject?.getTracks().forEach(t => t.stop()));
        MV.wins = []; MV.paneOrder = []; MV.zoom = null; MV.sel = count - 1; MV.on = true;
        document.querySelector('#mvgrid').replaceChildren();
        document.querySelector('#mv').style.display = 'block'; setViewMode('theater');
        for (let i = 0; i < count; i++) {
          const w = {id: i, guide: String(i + 1), name: 'Synthetic tile', cc: 'off'};
          w.el = mvWinEl(w); document.querySelector('#mvgrid').appendChild(w.el); MV.wins.push(w);
          const canvas = document.createElement('canvas'); canvas.width = 320; canvas.height = 180;
          canvas.getContext('2d').fillRect(0, 0, 320, 180);
          w.video.srcObject = canvas.captureStream(10); w.video.play().catch(() => {});
        }
        window.originalVideos = MV.wins.map(w => w.video);
        mvLayout();
      }, count);
    }
    async function choose(label) {
      await page.evaluate(() => mvMenu());
      await page.getByRole('button', {name: 'Layout', exact: true}).click();
      assert.equal(await page.locator('.layout-icon').count(), 3);
      assert.equal(await page.locator('.layout-choice[aria-pressed=true]').count(), 1);
      await page.getByRole('button', {name: new RegExp('^' + label + '(?: ✓)?$')}).click();
    }
    for (const count of [2, 3, 4]) {
      for (const [layout, label] of [['focused-bottom', 'Focused Bottom'], ['focused-right', 'Focused Right']]) {
        await setup(count); await choose(label);
        const geometry = await page.evaluate(() => {
          const order = mvPaneOrder();
          return {primary: order[0].id, panes: order.map(w => {
            const r = w.el.getBoundingClientRect(); return {x: r.x, y: r.y, width: r.width, height: r.height};
          }), samePlayers: MV.wins.every((w, i) => w.video === originalVideos[i]),
          fit: MV.wins.map(w => getComputedStyle(w.video).objectFit)};
        });
        assert.equal(geometry.primary, count - 1, 'selected tile becomes primary');
        assert(geometry.samePlayers); assert(geometry.fit.every(f => f === 'contain'));
        const [main, ...small] = geometry.panes;
        for (const r of small) {
          assert(Math.abs(r.width - small[0].width) < 1 && Math.abs(r.height - small[0].height) < 1);
          if (layout === 'focused-bottom') assert(r.y >= main.y + main.height);
          else assert(r.x >= main.x + main.width);
        }
        // Focus/audio moves without moving the primary or recreating video elements.
        await page.evaluate(() => { MV.sel = 0; mvLayout(); });
        assert.equal(await page.evaluate(() => mvPaneOrder()[0].id), count - 1);
        await page.evaluate(() => mvMenu());
        await page.getByRole('button', {name: 'Make Primary', exact: true}).click();
        assert.deepEqual(await page.evaluate(() => ({primary: mvPaneOrder()[0].id,
          last: mvPaneOrder().at(-1).id, same: MV.wins.every((w, i) => w.video === originalVideos[i])})),
        {primary: 0, last: count - 1, same: true});
        await page.evaluate(() => mvMenu());
        assert.equal(await page.getByRole('button', {name: 'Make Primary', exact: true}).count(), 0);
        await page.getByRole('button', {name: 'Layout', exact: true}).click();
        // Remote navigation starts on the saved choice; cancel preserves it.
        assert.match(await page.locator('.layout-choice:focus').innerText(), new RegExp(label));
        await page.getByRole('button', {name: 'Cancel', exact: true}).click();
        assert.equal(await page.evaluate(() => MV.layout), layout);
      }
    }
    await choose('Balanced');
    assert.equal(await page.locator('#mvgrid.focused').count(), 0);
    await choose('Focused Right');
    await page.evaluate(() => mvMenu());
    await page.getByRole('button', {name: 'Layout', exact: true}).click();
    await page.keyboard.press('ArrowUp'); await page.keyboard.press('Enter');
    assert.equal(await page.evaluate(() => MV.layout), 'focused-bottom', 'remote selects adjacent layout');
    await page.evaluate(() => { mvZoom(MV.wins[MV.sel]); mvLayoutMenu(); });
    await page.getByRole('button', {name: 'Focused Right', exact: true}).click();
    assert.equal(await page.evaluate(() => MV.zoom), null, 'layout selection returns from zoom');
    await page.evaluate(() => mvRemove(mvPaneOrder()[0]));
    assert.equal(await page.evaluate(() => MV.wins.includes(mvPaneOrder()[0])), true, 'removal promotes an existing pane');
    await page.evaluate(() => { while (MV.wins.length > 1) mvRemove(MV.wins.at(-1)); });
    assert.equal(await page.locator('#mvgrid.focused').count(), 0, 'single tile fills the view');
    await page.evaluate(() => setViewMode('guide'));
    assert.equal(await page.evaluate(() => document.body.classList.contains('mv-preview')), true);
    await page.evaluate(() => setViewMode('theater'));
    await page.reload(); await page.waitForFunction(() => typeof mvLayoutMenu === 'function');
    assert.equal(await page.evaluate(() => MV.layout), 'focused-right', 'saved across reload');
    await page.evaluate(() => localStorage.setItem('multiviewLayout', 'unknown-layout'));
    await page.reload(); await page.waitForFunction(() => typeof mvLayoutMenu === 'function');
    assert.equal(await page.evaluate(() => MV.layout), 'balanced', 'invalid saved value falls back');
    assert.deepEqual(errors, []);
    console.log('PASS Multiview layouts: 2/3/4 panes, diagrams, remote selection, primary swap/removal, single pane, preview, zoom, player identity, fit, cancel, persistence and fallback');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
