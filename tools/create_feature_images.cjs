// Capture the actual web UI with synthetic data; no server or tuner is contacted.
// Run with Playwright available in Node's module search path.
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
// Keep fixture output separate from the reviewed live screenshots in the tour.
const dest = path.join(root, 'tools/test/.work/feature-images');
const epoch = Date.parse('2030-06-15T19:15:00Z');
const now = epoch / 1000;
const names = ['FIELD', 'WILD', 'TABLE', 'ORBIT', 'LOCAL', 'MAKER', 'TRAVEL', 'ARTS'];
const titles = ['Saturday Match', 'Wild Horizons', 'The Weekend Table', 'Beyond the Blue', 'Community Journal', 'Made by Hand', 'Scenic Routes', 'Studio Sessions'];
const lineup = names.map((name, i) => ({guide: `${i + 1}.1`, name: `DEMO ${name}`, fav: i < 4}));
const programs = Object.fromEntries(lineup.map((c, i) => [c.guide,
  Array.from({length: 8}, (_, j) => ({s: now - 900 + j * 3600, e: now + 2700 + j * 3600,
    t: j === 0 ? titles[i] : ['Evening Edition', 'Around the World', 'Weekend Stories'][j % 3],
    st: j === 0 ? ['Rovers vs. United', 'Along the ridgeline', 'Fresh from the garden', 'A new perspective'][i % 4] : '',
    d: 'Synthetic program for the Rooftop TV feature tour. All channels, listings, and activity in this image are fictional.'}))]));
function item(id, i, status, offset, sub, extra = {}) {
  return {id, title: titles[i], guide: lineup[i].guide, name: lineup[i].name, status,
    start: now + offset, end: now + offset + 3600, started: status === 'scheduled' ? 0 : now + offset,
    ps: now + offset, sub, note: '', dur: 3600, pos: 0, bytes: 2.4e9, ...extra};
}
const items = [item('demo-active-a', 0, 'recording', -900, 'Rovers vs. United'),
  item('demo-active-b', 1, 'recording', -900, 'Along the ridgeline'),
  item('demo-next', 2, 'scheduled', 2700, 'Fresh from the garden'),
  ...['Along the ridgeline', 'River country', 'Under the canopy', 'The open coast'].map((s, i) =>
    item(`demo-library-${i}`, 1, 'done', -86400 * (i + 1), s, {pos: i === 0 ? 1260 : 0,
      ...(i === 0 ? {export: {state: 'ready'}} : {})})),
  item('demo-film', 3, 'done', -172800, 'A new perspective')];
const dvr = {items, series: [], disk: {total: 1e12, free: 642e9}};
const status = {now, tuners: {used: 3, total: 4}, disk: dvr.disk, admin_ssh_only: false,
  sessions: [{guide: '3.1', name: 'DEMO TABLE', multiview: false, alive: true, generation: 'demo-live',
    up_seconds: 1260, viewers: ['TV [hidden]', 'Tablet [hidden]', 'Browser [hidden]'].map(ip => ({ip, idle: 1}))}],
  playbacks: ['TV [hidden]', 'Phone [hidden]'].map(ip => ({title: 'Saturday Match', name: 'DEMO FIELD', ip, pos: null, since: 420})),
  recordings: items.filter(i => i.status === 'recording').map(i => ({...i, ends: i.end})),
  upcoming: [{guide: '3.1', name: 'DEMO TABLE', title: 'The Weekend Table', start: now + 2700}]};

// Original vector program cards stand in for video. They contain no broadcast imagery.
function poster(i) {
  const colors = [['#133f47', '#72dfb2'], ['#243c53', '#8ad5ee'], ['#61413b', '#f1c48e'], ['#292953', '#bfafff']][i % 4];
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">
    <defs><linearGradient id="g" x2="1" y2="1"><stop stop-color="${colors[0]}"/><stop offset="1" stop-color="#101824"/></linearGradient></defs>
    <rect width="1280" height="720" fill="url(#g)"/>
    <circle cx="1030" cy="185" r="120" fill="${colors[1]}" opacity=".18"/>
    <path d="M0 620 L280 270 L500 510 L760 220 L1280 690 V720 H0Z" fill="${colors[1]}" opacity=".12"/>
    <path d="M0 690 L330 470 L650 640 L1000 350 L1280 540 V720 H0Z" fill="${colors[1]}" opacity=".13"/>
    <text x="80" y="260" fill="${colors[1]}" font-family="Segoe UI,Arial" font-size="23" letter-spacing="5">ROOFTOP TV · DEMO ${names[i]}</text>
    <text x="80" y="345" fill="white" font-family="Segoe UI,Arial" font-size="60" font-weight="700">${titles[i]}</text>
    <text x="84" y="395" fill="#cbd7e3" font-family="Segoe UI,Arial" font-size="24">Synthetic program artwork</text>
    </svg>`;
  return 'data:image/svg+xml;base64,' + Buffer.from(svg).toString('base64');
}

(async () => {
  fs.mkdirSync(dest, {recursive: true});
  const options = {headless: true, args: ['--disable-background-networking', '--host-resolver-rules=MAP rooftoptv.test ~NOTFOUND']};
  if (process.env.BROWSER_EXE) options.executablePath = process.env.BROWSER_EXE;
  else if (process.platform === 'win32') options.channel = 'msedge';
  const browser = await chromium.launch(options);
  try {
    const context = await browser.newContext({viewport: {width: 1440, height: 810}, timezoneId: 'UTC', locale: 'en-US', serviceWorkers: 'block'});
    await context.addInitScript(({epoch}) => {
      const NativeDate = Date;
      window.Date = class extends NativeDate {
        constructor(...args) { super(...(args.length ? args : [epoch])); }
        static now() { return epoch; }
      };
    }, {epoch});
    await context.route('**/*', route => {
      const u = new URL(route.request().url());
      if (u.hostname !== 'rooftoptv.test') return route.abort();
      const data = {'/api/lineup': lineup, '/api/guide': {channels: programs}, '/api/dvr': dvr,
        '/api/status': status, '/api/info': {max_windows: 4}};
      if (Object.hasOwn(data, u.pathname)) return route.fulfill({json: data[u.pathname]});
      const file = {'/': 'index.html', '/status.html': 'status.html', '/brand-mark.svg': 'brand-mark.svg', '/hls.min.js': 'hls.min.js'}[u.pathname];
      if (file) return route.fulfill({body: fs.readFileSync(path.join(root, 'web', file)),
        contentType: file.endsWith('.html') ? 'text/html' : file.endsWith('.svg') ? 'image/svg+xml' : 'application/javascript'});
      return route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const frame = await browser.newPage({viewport: {width: 1600, height: 1200}, deviceScaleFactor: 1});
    async function save(file, number, title, copy, tags) {
      const screenshot = await page.screenshot();
      await frame.setContent(`<!doctype html><html lang="en"><style>
        *{box-sizing:border-box}body{margin:0;background:#0b1420;color:#f1f6fd;font-family:Segoe UI,Arial,sans-serif;padding:44px 64px}
        header{display:flex;align-items:center;justify-content:space-between;color:#75dfbc;font-size:17px;letter-spacing:2px;font-weight:600}
        header span{color:#9fadc0;font-size:14px;letter-spacing:1px}h1{font-size:43px;letter-spacing:-1.5px;margin:14px 0 5px}
        p{font-size:19px;color:#bac9dc;margin:0 0 25px}.screen{border:1px solid #38506a;border-radius:14px;overflow:hidden;box-shadow:0 18px 50px #0005}
        img{display:block;width:100%}footer{display:flex;gap:12px;margin-top:23px}footer span{border:1px solid #304357;border-radius:24px;padding:8px 17px;color:#cbdbee;font-size:15px}
      </style><header>ROOFTOP TV <span>FEATURE TOUR / ${number} · SYNTHETIC DEMO</span></header><h1>${title}</h1><p>${copy}</p>
      <div class="screen"><img alt="Synthetic Rooftop TV interface" src="data:image/png;base64,${screenshot.toString('base64')}"></div>
      <footer>${tags.map(t => `<span>${t}</span>`).join('')}</footer></html>`);
      await frame.locator('img').evaluate(img => img.decode());
      assert(await frame.evaluate(() => document.documentElement.scrollHeight <= innerHeight), 'image frame must fit');
      await frame.screenshot({path: path.join(dest, file)});
      console.log('Created ' + file);
    }
    async function home() {
      await page.goto('http://rooftoptv.test/');
      await page.waitForFunction(() => channels.length === 8 && Object.keys(guideData).length === 8 && dvr.items.length > 0);
    }
    await home();
    await page.evaluate(p => {
      G.ch = '2.1'; G.prog = guideData['2.1'][0]; G.ct = G.prog.s; drawGuide();
      v.poster = p; $('#msg').style.display = 'none';
    }, poster(1));
    await save('guide.png', '01', 'Find your next watch.', 'Browse what is on, see what is next, and record straight from the guide.', ['Program details', 'Search & filters', 'Watch or record']);

    await home();
    await page.evaluate(posters => {
      MV.on = true; MV.sel = 0; MV.layout = 'balanced';
      $('#mv').style.display = 'block'; setViewMode('theater');
      for (let i = 0; i < 4; i++) {
        const c = channels[i], w = {id: i, guide: c.guide, name: c.name, cc: 'off'};
        w.el = mvWinEl(w); $('#mvgrid').appendChild(w.el); MV.wins.push(w);
        w.video.poster = posters[i]; w.status.textContent = '';
      }
      mvLayout(); mvShowInfo();
    }, [0, 1, 2, 3].map(poster));
    assert.equal(await page.locator('.mvw').count(), 4);
    await save('multiview.png', '02', 'Four channels. One view.', 'Follow several programs together. Select a tile for audio, or zoom in for a closer look.', ['Up to 4 tiles', 'Audio follows selection', 'Independent tile controls']);
    await page.evaluate(() => { MV.layout = 'focused-right'; mvLayout(); mvShowInfo(); });
    await save('multiview-focused.png', '03', 'Give the main event more room.', 'Focused Right keeps one program large, with the other three alongside it.', ['Balanced', 'Focused Bottom', 'Focused Right']);

    await home();
    await page.evaluate(p => {
      current = '2.1'; v.poster = p;
      Object.defineProperties(v, {seekable: {get: () => ({length: 1, start: () => 0, end: () => 7200})},
        currentTime: {get: () => 6718, set: () => {}}, paused: {get: () => true}});
      setViewMode('theater'); updateNow(); showBar(); clearTimeout(barT);
      $('#msg').style.display = 'none'; $('#pauseicon').classList.add('on');
    }, poster(1));
    await page.waitForTimeout(550);
    assert.equal(await page.locator('#behind').innerText(), '-8:00');
    await save('timeshift.png', '04', 'Live TV, on your time.', 'Pause, rewind, and catch up. Choose Live to return to the action.', ['Rolling live buffer', 'Back 15 seconds', 'Forward 30 seconds']);

    await home();
    await page.evaluate(() => { openRecs(); R.tab = 'rec'; enterRecGroup('wild horizons'); });
    await page.waitForFunction(() => document.querySelectorAll('#rbody .rrow').length === 4);
    await save('dvr.png', '05', 'A library that waits for you.', 'Keep episodes together, resume where you left off, and export completed recordings on the web.', ['Episode groups', 'Resume progress', 'MP4 export']);
    await page.evaluate(() => { popLayer(recsLayer); seriesDialog('2.1', guideData['2.1'][0]); });
    await save('series.png', '06', 'Set it once. Follow the series.', 'Choose matching rules, channels, and extra time for the programs you want to keep.', ['Series rules', 'Episode matching', 'Extra end time']);

    await page.setViewportSize({width: 1600, height: 900});
    await page.goto('http://rooftoptv.test/status.html');
    await page.waitForFunction(() => document.querySelector('#c-tuners').textContent === '3 / 4');
    assert.equal(await page.locator('#t-sess tr').count(), 3);
    assert.equal(await page.locator('#t-play tr').count(), 2);
    assert.equal(await page.locator('#t-rec tr').count(), 2);
    assert(await page.locator('#t-up').evaluate(el => el.getBoundingClientRect().bottom <= innerHeight), 'scheduled row must be visible');
    assert(!/\b\d{1,3}(?:\.\d{1,3}){3}\b/.test(await page.locator('body').innerText()));
    await save('status.png', '07', 'See what is sharing your tuners.', 'Two recordings. Two viewers on one recording. Three devices sharing a separate live stream.', ['3 of 4 tuners used', 'Device addresses hidden', 'Shared resources']);
    assert.deepEqual(errors, [], 'the fixture should render without JavaScript errors');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
