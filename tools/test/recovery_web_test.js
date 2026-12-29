// Real DOM and client code, virtual clock/player/backend. No server, tuner or external network.
const {chromium} = require('playwright');
const {fixtureBrowserArgs} = require('./browser_fixture_network');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../../web/index.html'), 'utf8');
const statusHtml = fs.readFileSync(path.join(__dirname, '../../web/status.html'), 'utf8');

function fakePlayback() {
  const channels = ['5.1', '7.1', '9.1', '11.1', '11.2'].map((guide, i) => ({guide, name: 'Test ' + guide, fav: i % 2 === 0, hd: i < 4}));
  const streams = new Map(), requests = [], stalled = new Set(), blocked = new Set();
  const test = window.test = {streams, requests, stalled, blocked, boot: 1, next: 0, online: true, reject: false,
    holdNext: false, release: null, peak: 0, pending: 0, hls: [], broker: false, recording: null, lease: 0,
    pendingUntil: 0, dvr: {items: [], series: [], disk: null}, dvrRequests: []};
  const released = new Set();
  test.restart = () => { streams.clear(); test.boot++; };
  window.fetch = async (input, options) => {
    const u = new URL(input, location.href), parts = u.pathname.split('/'), op = parts[2], guide = parts[3];
    const mv = u.searchParams.has('mv'), sid = u.searchParams.get('sid'), gen = u.searchParams.get('generation');
    const attachment = u.searchParams.get('attachment');
    const request = u.searchParams.get('request');
    let key = guide + (mv ? '~mv' : '');
    if (test.broker && !streams.has(key) && streams.has(guide + (mv ? '' : '~mv')))
      key = guide + (mv ? '' : '~mv');
    const json = (value, status = 200) => new Response(JSON.stringify(value), {status, headers: {'Content-Type': 'application/json'}});
    if (['watch', 'ping', 'stop'].includes(op)) requests.push({op, guide, sid, mv, attachment, request,
      prompt: u.searchParams.get('prompt') === '1', at: performance.now()});
    if (!test.online) throw new Error('offline');
    if (op === 'lineup') return json(test.lineup || channels);
    if (op === 'info') return json({max_windows: 4});
    if (op === 'guide') return json({stations:test.stationIcons || {}, channels: test.guide || Object.fromEntries(channels.map(c => [c.guide, [
      {s: Date.now() / 1000 - 600, e: Date.now() / 1000 + 3600, t: 'Test program'}]]))});
    if (op === 'dvr') {
      if (guide) test.dvrRequests.push({action: guide, id: parts[4], body: options?.body && JSON.parse(options.body)});
      if (guide === 'record') {
        const data = JSON.parse(options.body);
        const item = {...data, id: 'scheduled', status: 'scheduled', start: data.ps, title: data.t};
        test.dvr.items.push(item);
        return json({item});
      }
      if (guide === 'cancel') test.dvr.items = test.dvr.items.filter(i => i.id !== parts[4]);
      if (guide === 'extend') return json({item: {end: Date.now() / 1000 + 1800}});
      return json(guide ? {ok: true} : test.dvr);
    }
    if (op === 'series' && guide === 'add') {
      test.dvrRequests.push({action: 'series/add', body: JSON.parse(options.body)});
      return json({scan: {added: 0}});
    }
    if (op === 'release-tuner') {
      const target = u.searchParams.get('guide') + (u.searchParams.get('mv') === '1' ? '~mv' : '');
      const s = streams.get(target);
      if (!s || s.generation !== u.searchParams.get('generation')) return json({error: 'stale generation'}, 409);
      streams.delete(target);
      if (test.broker) released.add(s.generation);
      return json({ok: true, viewers: s.viewers.size});
    }
    const rec = test.recording;
    if (test.broker && released.has(gen)) {
      if (op === 'watch') return json({reason: 'released', error: 'The tuner was released.'}, 429);
      if (op === 'ping') return json({alive: false, reason: 'released'});
    }
    if (op === 'watch') {
      test.pending++; test.peak = Math.max(test.peak, test.pending);
      try {
        if (test.holdNext) { test.holdNext = false; await new Promise(resolve => { test.release = resolve; }); }
        if (test.pendingUntil > performance.now()) return json({reason: 'source_starting', error: 'Waiting for source'}, 429);
        if (rec?.guide === guide && rec.active) {
          rec.viewers.add(sid);
          rec.leases ??= new Map();
          rec.leases.set(sid, 'l' + (++test.lease));
          return json({source: 'recording', playlist: '/rec/recording/index.m3u8', recording_id: 'recording',
            boot_id: 'b' + test.boot, generation: 'rec1', lease_id: rec.leases.get(sid)});
        }
        if (test.reject || blocked.has(guide)) return json({error: 'No free tuner', ...(test.broker ? {reason: 'no_tuner'} : {})}, 429);
        if (!streams.has(key)) streams.set(key, {generation: 'g' + (++test.next), viewers: new Set()});
        const s = streams.get(key); s.viewers.add(sid);
        s.leases ??= new Map();
        s.leases.set(sid, 'l' + (++test.lease));
        s.requests ??= new Map();
        s.requests.set(sid, request);
        return json({playlist: '/hls/' + guide + '/index.m3u8', boot_id: 'b' + test.boot, generation: s.generation,
          ...(test.quality ? {quality_ready: true, full_playlist: '/hls/' + guide + '/index.m3u8',
            multiview_playlist: '/hls/' + guide + '/medium/index.m3u8',
            full_quality_manifest: '/hls/' + guide + '/master.m3u8',
            multiview_quality_manifest: '/hls/' + guide + '/master-mv.m3u8',
            multivariant: '/hls/' + guide + (mv ? '/master-mv.m3u8' : '/master.m3u8')} : {}),
          ...(test.broker ? {source: 'live', lease_id: s.leases.get(sid)} : {})});
      } finally { test.pending--; }
    }
    const s = streams.get(key);
    if (rec && gen === 'rec1') {
      const current = rec.leases?.get(sid) === attachment;
      if (op === 'ping') return json({alive: current && rec.viewers.has(sid), draining: !rec.active, generation: gen, boot_id: 'b' + test.boot});
      if (op === 'stop') { if (current) rec.viewers.delete(sid); return json({ok: true}); }
    }
    const current = !!s && (!test.broker || (s.generation === gen && s.leases.get(sid) === attachment));
    if (op === 'ping') return json({alive: current && s.viewers.has(sid), boot_id: 'b' + test.boot, generation: s?.generation});
    if (op === 'stop') {
      if (current || (s && request && s.requests.get(sid) === request)) {
        s.viewers.delete(sid);
        if (!s.viewers.size) streams.delete(key);
      }
      return json({ok: true});
    }
    return json({ok: true});
  };
  const media = new WeakMap();
  const data = el => {
    if (!media.has(el)) media.set(el, {guide: '', source: false, playing: false, last: performance.now(), pos: 0});
    return media.get(el);
  };
  const advance = d => {
    const now = performance.now();
    if (d.source && d.playing && !stalled.has(d.guide)) d.pos += (now - d.last) / 1000;
    d.last = now; return d.pos;
  };
  Object.defineProperties(HTMLMediaElement.prototype, {
    currentTime: {get() { return advance(data(this)); }, set(pos) { const d = data(this); d.pos = pos; d.last = performance.now(); }},
    paused: {get() { return !data(this).playing; }}, readyState: {get() { return data(this).source ? 4 : 0; }}
  });
  HTMLMediaElement.prototype.load = function () { const d = data(this); d.source = d.playing = false; d.pos = 0; };
  HTMLMediaElement.prototype.play = function () { const d = data(this); advance(d); d.playing = true; return Promise.resolve(); };
  HTMLMediaElement.prototype.pause = function () { const d = data(this); advance(d); d.playing = false; };
  window.Hls = class {
    static isSupported() { return true; }
    static Events = {MANIFEST_PARSED: 'manifest', ERROR: 'error', LEVEL_LOADED: 'level-loaded'};
    static ErrorTypes = {NETWORK_ERROR: 'network', MEDIA_ERROR: 'media'};
    constructor(config = {}) { this.config = config; this.handlers = {}; test.hls.push(this); }
    on(event, fn) { this.handlers[event] = fn; }
    loadSource(url) {
      this.url = url;
      if (test.quality) {
        this.levels = [{bitrate: 2900000, height: 720}, {bitrate: 1100000, height: 480}];
        if (!url.includes('master-mv')) this.levels.unshift({bitrate: 6200000, height: 1080});
        this.currentLevel = 0;
      }
    }
    startLoad(position) { if (position >= 0 && this.el) this.el.currentTime = position; }
    attachMedia(el) {
      this.el = el;
      const d = data(el); d.guide = this.url.split('/')[2]; d.source = true;
      if (this.config.startPosition >= 0) el.currentTime = this.config.startPosition;
      setTimeout(() => { if (!this.dead) this.handlers.manifest?.(); }, 0);
    }
    destroy() { this.dead = true; }
    fail() { this.handlers.error?.(null, {fatal: true, type: 'network'}); }
  };
  test.state = () => mainRecovery?.policy.state;
  test.watches = g => requests.filter(r => r.op === 'watch' && (!g || r.guide === g));
  test.fail = () => test.hls.findLast(h => !h.dead)?.fail();
  test.tiles = (...gs) => { MV.on = true; setViewMode('fullscreen'); document.querySelector('#mv').style.display = 'block'; gs.forEach(g => mvAdd(g)); };
}

function guideFixture() {
  const origin = Math.floor(Date.now() / 1800000) * 1800;
  const stations = ['WTVR', 'WTVR 2', 'WPTN', 'KLMN', 'KQED', 'WREN', 'WETA', 'WSPT',
    'WHME', 'WCLT', 'WKRN', 'WMTN', 'WRCV', 'WPLY', 'KQTV', 'WCTV', 'WVBH', 'WTWN'];
  const titles = ['Morning Edition', 'City Kitchen', 'Coast to Coast', 'Live from Studio A',
    'Earth in Focus', 'The Newsroom', 'The Makers', 'Classic Matchday', 'Daybreak',
    'Around the World', 'Market Watch', 'The Open Road', 'Studio Sessions'];
  test.lineup = stations.map((name, i) => ({
    guide: i === 1 ? '5.2' : (i === 0 ? 5 : i + 5) + '.1', name, fav: i % 3 === 0, hd: i !== 1
  }));
  test.guide = Object.fromEntries(test.lineup.map(({guide}, i) => {
    const start = origin - (i === 0 ? 1200 : 2700);
    const end = origin + (i === 0 ? 2400 : 1800);
    const first = {s: start, e: end, t: titles[i % titles.length], c: i % 2 ? 'talk' : 'news',
      st: i === 0 ? 'The morning briefing' : '', n: i === 0 ? 1 : 0,
      d: i === 0 ? 'Local headlines, a look at the morning commute, and the stories shaping the day ahead.' : 'Today’s stories and interviews.'};
    const later = Array.from({length: 16}, (_, j) => ({
      s: end + j * 1800, e: end + (j + 1) * 1800, t: titles[(i + j + 1) % titles.length],
      c: j % 2 ? 'docs' : 'talk', d: 'An in-depth look at the people and places behind the story.'
    }));
    return [guide, [first, ...later]];
  }));
}

function observeFullscreen() {
  test.nativeFullscreen = {element: null, requests: 0, exits: 0};
  const native = test.nativeFullscreen;
  Object.defineProperty(document, 'fullscreenElement', {get: () => native.element});
  document.documentElement.requestFullscreen = async () => {
    native.requests++;
    native.element = document.documentElement;
    document.dispatchEvent(new Event('fullscreenchange'));
  };
  document.exitFullscreen = async () => {
    native.exits++;
    native.element = null;
    document.dispatchEvent(new Event('fullscreenchange'));
  };
}

(async () => {
  const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
  const executablePath = process.env.BROWSER_EXE || (process.platform === 'win32' && fs.existsSync(edge) ? edge : undefined);
  const browser = await chromium.launch({executablePath, headless: true, args: fixtureBrowserArgs()});
  let checks = 0;
  try {
    async function scenario(name, run, options = {}) {
      const page = await browser.newPage({viewport: options.viewport, hasTouch: options.hasTouch, timezoneId: 'America/New_York'});
      const errors = [];
      page.on('pageerror', e => errors.push(e.message));
      try {
        await page.clock.install({time: new Date('2026-11-10T12:00:00Z')});
        await page.clock.pauseAt(new Date(options.time || '2026-11-10T12:00:05Z'));
        await page.addInitScript(fakePlayback);
        if (options.fixture) await page.addInitScript(options.fixture);
        await page.route('**/*', route => {
          const url = route.request().url();
          if (url === 'http://rooftoptv.test/') return route.fulfill({body: html, contentType: 'text/html'});
          if (url.endsWith('/brand-mark.svg')) return route.fulfill({body:fs.readFileSync(path.join(__dirname,'../../web/brand-mark.svg')),contentType:'image/svg+xml'});
          if (url.includes('/hls.min.js')) return route.fulfill({body: '', contentType: 'application/javascript'});
          return route.abort();
        });
        await page.goto('http://rooftoptv.test/');
        await page.locator('#grows .grow').first().waitFor({state: options.fullscreen ? 'attached' : 'visible'});
        const evalPage = (fn, arg) => page.evaluate(fn, arg);
        const advance = ms => page.clock.runFor(ms);
        const tuneLive = async (g = '5.1') => {
          await evalPage(ch => { tune(ch); }, g); await advance(1700);
          assert.equal(await evalPage(() => test.state()), 'PLAYING');
        };
        const nav = async name => {
          await page.locator('#menu-toggle').click();
          await page.locator('#side').getByRole('button', {name, exact: true}).click();
        };
        await run({page, evalPage, advance, tuneLive, nav});
        assert.deepEqual(errors, []);
        console.log('PASS ' + name); checks++;
      } finally { await page.close(); }
    }
    for (const width of [1440, 390]) await scenario('unattended guide advances each half hour and catches up after sleep at ' + width, async ({page, evalPage, advance}) => {
      const initial = await evalPage(() => guideStart);
      await evalPage(() => {
        test.guide = Object.fromEntries(channels.map(c => [c.guide, Array.from({length:40}, (_, i) => ({
          s: guideStart + i * HALF, e: guideStart + (i + 1) * HALF, t: 'Synthetic slot ' + i
        }))]));
        loadGuide();
      });
      await page.clock.fastForward(30 * 60 * 1000);
      assert.equal(await evalPage(() => guideStart), initial + 1800);
      assert.equal(await evalPage(() => $('#gbody').scrollLeft), 0);
      assert.equal(await evalPage(() => G.prog.t), 'Synthetic slot 1');
      await page.clock.fastForward(30 * 60 * 1000);
      assert.equal(await evalPage(() => guideStart), initial + 3600);
      assert.equal(await evalPage(() => G.prog.t), 'Synthetic slot 2');
      await page.clock.setSystemTime(new Date((initial + 5 * 3600 + 300) * 1000));
      await evalPage(() => document.dispatchEvent(new Event('visibilitychange')));
      assert.equal(await evalPage(() => guideStart), initial + 5 * 3600);
      assert.equal(await evalPage(() => $('#gbody').scrollLeft), 0);
      assert.equal(await evalPage(() => G.prog.t), 'Synthetic slot 10');
      await evalPage(() => clientSettings());
      await page.getByText('Rooftop TV web 0.2.2-beta', {exact:true}).waitFor();
    }, {viewport:{width, height:900}});
    for (const width of [1440, 390]) await scenario('client settings and live diagnostics at ' + width, async ({page, evalPage, tuneLive, nav, advance}) => {
      await tuneLive();
      await evalPage(() => {
        test.telemetryCalls = 0; test.telemetryMissing = false;
        const previous = window.fetch;
        window.fetch = async (url, options) => {
          if (String(url).includes('/api/diagnostics')) {
            test.telemetryCalls++;
            return new Response(JSON.stringify({channels: test.telemetryMissing ? {} : {'5.1': {
              streaming_rate: 6500000, modulation: '8vsb', signal_strength: 91,
              signal_quality: 78, symbol_quality: 100, frequency: 557000000}}}));
          }
          return previous(url, options);
        };
        Object.defineProperty(v, 'videoWidth', {configurable: true, value: 1280});
        Object.defineProperty(v, 'videoHeight', {configurable: true, value: 720});
      });
      await advance(3100);
      assert.equal(await evalPage(() => test.telemetryCalls), 0);
      await evalPage(() => setViewMode('guide'));
      await nav('Settings');
      assert.equal(await page.getByRole('button', {name: 'Playback quality', exact: true}).count(), 0);
      await page.getByRole('button', {name: 'Diagnostics overlay: Off', exact: true}).click();
      await page.locator('#diagnostics-main').getByText('Signal strength: 91%', {exact: false}).waitFor();
      const text = await page.locator('#diagnostics-main').textContent();
      for (const field of ['1280 × 720', '6.5 Mbps', '8vsb', '91%', '78%', '100%', '557.000 MHz']) assert.ok(text.includes(field), field);
      await page.getByRole('button', {name: 'Close', exact: true}).click();
      assert.equal(await evalPage(() => {
        const overlay = $('#diagnostics-main').getBoundingClientRect(), stage = $('#stage').getBoundingClientRect();
        return overlay.bottom <= stage.bottom && overlay.right <= stage.right;
      }), true);
      fs.mkdirSync(path.join(__dirname, '.work'), {recursive: true});
      await page.screenshot({path: path.join(__dirname, '.work', 'diagnostics-' + width + '.png')});
      await nav('Settings');
      await page.getByRole('button', {name: 'Multiview tiles: 4', exact: true}).click();
      await page.getByRole('button', {name: '2', exact: true}).click();
      assert.equal(await evalPage(() => MV.max), 2);
      await page.getByRole('button', {name: 'Playback: Normal', exact: true}).click();
      await page.getByRole('button', {name: 'Compatibility', exact: true}).click();
      assert.equal(await evalPage(() => lget('playbackMode')), 'compatibility');
      assert.equal(await evalPage(() => {
        const data = clientPlaybackData({full_compatibility_playlist: '/single.m3u8', multiview_compatibility_playlist: '/single-mv.m3u8', compatibility_ready: true}, false, true);
        return layoutQuality(data, true).multivariant;
      }), '/single-mv.m3u8');
      await evalPage(() => {test.telemetryMissing = true;}); await advance(3100);
      assert.ok((await page.locator('#diagnostics-main').textContent()).includes('Signal strength: Unavailable'));
      await page.getByRole('button', {name: 'Diagnostics overlay: On', exact: true}).click();
      await page.locator('#diagnostics-main').waitFor({state: 'hidden'});
      const calls = await evalPage(() => test.telemetryCalls); await advance(6100);
      assert.equal(await evalPage(() => test.telemetryCalls), calls);
      await page.getByRole('button', {name: 'Close', exact: true}).click();
      await page.reload(); await page.locator('#grows .grow').first().waitFor();
      assert.deepEqual(await evalPage(() => [MV.max, lget('playbackMode'), lget('diagnosticsOverlay')]), [2, 'compatibility', 'off']);
    }, {viewport: {width, height: 900}});
    await scenario('diagnostics retain readings during polls, skip unchanged text and clear failures', async ({page, evalPage, tuneLive, advance}) => {
      await tuneLive();
      await evalPage(async () => {
        const previous = window.fetch;
        test.telemetryStrength = 91;
        test.telemetryResponse = () => new Response(JSON.stringify({channels: {'5.1': {signal_strength: test.telemetryStrength}}}));
        window.fetch = (url, options) => {
          if (!String(url).includes('/api/diagnostics')) return previous(url, options);
          return test.holdTelemetry ? new Promise(resolve => {test.releaseTelemetry = resolve;}) : Promise.resolve(test.telemetryResponse());
        };
        lset('diagnosticsOverlay', 'on'); await refreshDiagnostics();
        test.overlayMutations = [];
        new MutationObserver(() => test.overlayMutations.push($('#diagnostics-main').textContent))
          .observe($('#diagnostics-main'), {childList: true, characterData: true, subtree: true});
        test.holdTelemetry = true; refreshDiagnostics();
      });
      await advance(3100);
      assert.ok((await page.locator('#diagnostics-main').textContent()).includes('Signal strength: 91%'));
      assert.deepEqual(await evalPage(() => test.overlayMutations), []);
      await evalPage(async () => {test.releaseTelemetry(test.telemetryResponse()); await Promise.resolve();});
      assert.deepEqual(await evalPage(() => test.overlayMutations), []);
      await evalPage(() => {test.telemetryStrength = 85; refreshDiagnostics();});
      await evalPage(() => test.releaseTelemetry(test.telemetryResponse()));
      await page.waitForFunction(() => $('#diagnostics-main').textContent.includes('Signal strength: 85%'));
      assert.equal(await evalPage(() => test.overlayMutations.length), 1);
      await evalPage(() => {test.overlayMutations = []; refreshDiagnostics();});
      assert.ok((await page.locator('#diagnostics-main').textContent()).includes('Signal strength: 85%'));
      await evalPage(() => test.releaseTelemetry(new Response('', {status: 503})));
      await page.waitForFunction(() => $('#diagnostics-main').textContent.includes('Signal strength: Unavailable'));
      assert.equal(await evalPage(() => test.overlayMutations.length), 1);
      await evalPage(() => {test.holdTelemetry = false; setViewMode('theater');});
      await evalPage(() => refreshDiagnostics());
      assert.ok(await evalPage(() => parseFloat(getComputedStyle($('#diagnostics-main')).fontSize) >= 16));
      await page.screenshot({path: path.join(__dirname, '.work', 'diagnostics-large.png')});
    }, {viewport: {width: 1920, height: 1080}});
    await scenario('diagnostics follow each tile and exclude recording-backed playback', async ({evalPage, advance}) => {
      await evalPage(() => {
        lset('diagnosticsOverlay', 'on'); test.tiles('5.1', '7.1');
        const previous = window.fetch;
        window.fetch = async (url, options) => String(url).includes('/api/diagnostics') ? new Response(JSON.stringify({channels: {
          '5.1': {signal_strength: 91}, '7.1': {signal_strength: 42}}})) : previous(url, options);
      });
      await advance(3500);
      assert.deepEqual(await evalPage(() => MV.wins.map(w => !w.overlay.hidden && w.overlay.textContent.match(/Signal strength: (\d+%)/)?.[1])), ['91%', '42%']);
      await evalPage(() => {MV.wins[0].recovery.session.source = 'recording';});
      await advance(3100);
      assert.deepEqual(await evalPage(() => MV.wins.map(w => w.overlay.textContent.split('\n').find(s => s.startsWith('Signal strength:')))), ['Signal strength: Unavailable', 'Signal strength: 42%']);
      await evalPage(() => {stopTilePlayback(MV.wins[1]);}); await advance(3100);
      assert.equal(await evalPage(() => MV.wins[1].overlay.hidden), true);
    });
    for (const width of [1280, 390]) await scenario('zoom isolates diagnostics and controls expire or hide with Down at ' + width, async ({page, evalPage, advance}) => {
      await evalPage(() => {
        lset('diagnosticsOverlay', 'on'); test.tiles('5.1', '7.1', '9.1', '11.1');
        const previous = window.fetch;
        window.fetch = (url, options) => String(url).includes('/api/diagnostics') ? Promise.resolve(new Response(JSON.stringify({channels: {}}))) : previous(url, options);
      });
      await advance(2500); await evalPage(() => refreshDiagnostics());
      assert.equal(await page.locator('#mvgrid .diagnostics-overlay:visible').count(), 4);
      await evalPage(() => {test.zoomOwners = MV.wins.map(w => w.recovery); test.zoomWatches = test.watches().length;});
      for (const [mode, index] of [['theater', 1], ['fullscreen', 3]]) {
        await evalPage(({mode, index}) => {setViewMode(mode); MV.sel = index; mvLayout(); mvZoom(MV.wins[index]); mvLayout();}, {mode, index});
        assert.equal(await page.locator('#mvgrid .diagnostics-overlay:visible').count(), 1);
        assert.ok(await page.locator('.mvw.zoom .diagnostics-overlay').isVisible());
        assert.ok(await page.locator('#mv-zoom-controls').isVisible());
        await advance(5300);
        assert.equal(await page.locator('#mv-zoom-controls').isVisible(), false);
        assert.equal(await page.locator('#mvgrid .diagnostics-overlay:visible').count(), 1);
        await page.keyboard.press('ArrowUp');
        assert.ok(await page.locator('#mv-zoom-controls').isVisible());
        await page.locator('#mv-zoom-pause').focus(); await page.keyboard.press('ArrowDown');
        await advance(500);
        assert.equal(await page.locator('#mv-zoom-controls').isVisible(), false);
        await page.keyboard.press('ArrowUp');
        await page.locator('#mv-zoom-seek').focus();
        const position = await evalPage(() => MV.zoom.video.currentTime);
        await page.keyboard.press('ArrowDown');
        assert.equal(await page.locator('#mv-zoom-controls').isVisible(), false);
        assert.equal(await evalPage(() => MV.zoom.video.currentTime), position);
        await page.keyboard.press('ArrowUp'); await page.locator('#mv-zoom-pause').click();
        await advance(4100); assert.ok(await page.locator('#mv-zoom-controls').isVisible());
        await page.locator('#mv-zoom-pause').click(); await advance(4100);
        assert.ok(await page.locator('#mv-zoom-controls').isVisible());
        await advance(1000); assert.equal(await page.locator('#mv-zoom-controls').isVisible(), false);
        const paused = await evalPage(() => MV.zoom.video.paused);
        await page.keyboard.press('Enter');
        assert.ok(await page.locator('#mv-zoom-controls').isVisible());
        assert.equal(await evalPage(() => MV.zoom.video.paused), paused);
        await page.locator('#mv-zoom-actions').click();
        const actions = page.getByRole('dialog', {name: 'Tile Actions', exact: true});
        for (const name of ['Remove Screen', 'Change Channel', 'Quality (all screens)', 'Stop Playback', 'Exit Multiview']) {
          assert.ok(await actions.getByRole('button', {name, exact: true}).isVisible(), name);
        }
        assert.ok(await actions.getByRole('button', {name: /^Captions on this screen:/}).isVisible());
        await actions.getByRole('button', {name: 'Close', exact: true}).click();
        assert.equal(await evalPage(() => MV.wins.indexOf(MV.zoom)), index);
        await page.locator('#mv-zoom-actions').focus(); await page.keyboard.press('Enter');
        assert.ok(await actions.isVisible());
        await page.keyboard.press('Escape');
        assert.ok(await page.locator('#mv-zoom-controls').isVisible());
        await page.screenshot({path: path.join(__dirname, '.work', 'diagnostics-zoom-' + width + '.png')});
        await page.keyboard.press('Escape');
        assert.equal(await page.locator('#mvgrid .diagnostics-overlay:visible').count(), 4);
        assert.equal(await page.locator('#mv-zoom-controls').isVisible(), false);
      }
      assert.ok(await evalPage(() => test.watches().length === test.zoomWatches && MV.wins.every((w, i) => w.recovery === test.zoomOwners[i])));
    }, {viewport: {width, height: 900}});
    for (const width of [1440, 390]) await scenario('Left at Now opens the menu without entering history at ' + width, async ({page, evalPage}) => {
      await page.locator('.gcell.selected').waitFor();
      await evalPage(() => {
        const now = Date.now() / 1000;
        guideData[G.ch] = [{s: now - 3600, e: now - 600, t: 'Past'},
          {s: now - 600, e: now + 1800, t: 'Current'},
          {s: now + 1800, e: now + 3600, t: 'Future'}];
        guideNow();
        $('#gbody').focus();
      });
      const selected = await evalPage(() => [G.ch, G.prog.s, guideStart]);
      await page.keyboard.press('ArrowRight');
      assert.equal(await evalPage(() => G.prog.t), 'Future');
      await page.keyboard.press('ArrowLeft');
      assert.ok(await evalPage(() => $('#side').hidden && G.prog.t === 'Current'));
      await page.keyboard.press('ArrowLeft');
      assert.ok(await evalPage(() => !$('#side').hidden && document.activeElement.closest('#side')));
      assert.deepEqual(await evalPage(() => [G.ch, G.prog.s, guideStart]), selected);
      await page.keyboard.press('Escape');
      await evalPage(() => { G.prog = null; G.ct = Date.now() / 1000; $('#gbody').focus(); });
      await page.keyboard.press('ArrowLeft');
      assert.ok(await evalPage(() => !$('#side').hidden));
      await page.keyboard.press('Escape');
      await evalPage(() => { guideNow(); $('#gnow').focus(); });
      await page.keyboard.press('ArrowLeft');
      assert.ok(await evalPage(() => $('#side').hidden && document.activeElement !== $('#gbody')));
    }, {viewport: {width, height: 900}});
    for (const width of [1280,390]) await scenario('quality separates stream bitrate from download throughput at '+width, async ({page,evalPage,tuneLive}) => {
      await evalPage(() => { test.quality=true; });
      await tuneLive();
      await evalPage(() => { hls.bandwidthEstimate=450756000; qualityDialog(); });
      const text=await page.locator('#dbox').innerText();
      assert.ok(text.includes('Stream bitrate (reported): 6.2 Mbps'));
      assert.ok(text.includes('Estimated download throughput: 450.8 Mbps'));
      assert.ok(text.includes('not the stream bitrate'));
      assert.ok(!text.includes('450756 kbps'));
      assert.ok(await evalPage(() => playbackRate(-1)==='unavailable' && playbackRate(NaN)==='unavailable' && playbackRate(192000)==='192 kbps'));
      await page.screenshot({path:path.join(__dirname,'.work/quality-display-'+width+'.png')});
    },{viewport:{width,height:850}});
    await scenario('Guide entry resets Now, reveals the playing row and Resume preserves both modes and leases', async ({page, evalPage, advance, nav}) => {
      for (const selectedMode of ['theater', 'fullscreen']) {
        await evalPage(selectedMode => {
          channels.at(-1).fav = true;
          mode = selectedMode === 'theater' ? 'fav' : 'all';
          guideStart += 86400; G.ct = guideStart;
          watchChannel(channels.at(-1).guide); setViewMode(selectedMode);
        }, selectedMode);
        await advance(2300);
        await evalPage(() => { test.savedOwner = mainRecovery; test.savedHls = hls; test.savedLease = mainRecovery.session.lease_id; test.savedWatches = test.watches().length; openGuide(); });
        assert.ok(await evalPage(selectedMode => guideStart === floorHalf(Date.now() / 1000) &&
          G.ch === current && G.ct === Date.now() / 1000 && $('#gbody').scrollLeft === 0 &&
          mode === (selectedMode === 'theater' ? 'fav' : 'all'), selectedMode));
        const box = await page.locator('.grow[data-g="' + await evalPage(() => current) + '"]').boundingBox();
        const grid = await page.locator('#gbody').boundingBox();
        assert.ok(box.y >= grid.y && box.y + box.height <= grid.y + grid.height);
        await nav('Resume Playback');
        assert.equal(await evalPage(() => viewMode), selectedMode);
        assert.ok(await evalPage(() => mainRecovery === test.savedOwner && hls === test.savedHls &&
          mainRecovery.session.lease_id === test.savedLease && test.watches().length === test.savedWatches));
      }
      await evalPage(() => {
        playbackView = 'theater'; lset('webPlaybackView', 'theater');
        playRecording({id: 'resume-recording', url: '/rec/saved/index.m3u8', title: 'Saved'}, true);
        test.recordOwner = hls; openGuide();
      });
      await nav('Resume Playback');
      assert.ok(await evalPage(() => viewMode === 'theater' && playMode === 'rec' && hls === test.recordOwner &&
        playbackView === 'theater' && lget('webPlaybackView') === 'theater'));
    }, {fixture: guideFixture});

    await scenario('Multiview Back has two steps in both modes and information expires independently of menus and errors', async ({page, evalPage, advance}) => {
      await evalPage(observeFullscreen);
      await evalPage(() => test.tiles('5.1', '7.1'));
      await advance(2300);
      for (const selectedMode of ['theater', 'fullscreen']) {
        await evalPage(selectedMode => {
          setViewMode(selectedMode); MV.sel = 0; mvLayout();
          test.tileOwners = MV.wins.map(w => w.recovery); test.savedWatches = test.watches().length;
          mvZoom(MV.wins[0]);
        }, selectedMode);
        if (selectedMode === 'theater') await evalPage(() => document.dispatchEvent(new KeyboardEvent('keydown', {key: 'BrowserBack', bubbles: true, cancelable: true})));
        else await page.keyboard.press('Escape');
        assert.ok(await evalPage(selectedMode => !MV.zoom && inPlaybackView() && viewMode === selectedMode && MV.sel === 0 &&
          MV.wins.every((w, i) => w.recovery === test.tileOwners[i]) && test.watches().length === test.savedWatches, selectedMode));
        await page.keyboard.press('Escape');
        assert.ok(await evalPage(() => viewMode === 'guide' && MV.sel === 0));
        await evalPage(() => closeGuide());
      }
      await page.locator('.mvw').nth(1).click();
      assert.equal(await evalPage(() => MV.sel), 1);
      assert.ok(await page.locator('.mvw.sel .mvl').isVisible());
      await page.locator('.mvw.sel').click();
      await advance(4900);
      assert.ok(await page.locator('.mvw.sel .mvl').isVisible());
      await advance(200);
      assert.equal(await page.locator('.mvw.sel .mvl').isVisible(), false);
      assert.equal(await page.getByRole('dialog', {name: 'Multiview'}).isVisible(), true);
      await page.keyboard.press('Escape');
      assert.ok(await page.locator('.mvw.sel .mvl').isVisible());
      await evalPage(() => { test.reject = true; test.fail(); });
      await advance(12500);
      assert.equal(await page.locator('.mvw.sel .mvl').isVisible(), false);
      assert.ok(await page.locator('.mvw.sel .recovery').isVisible());
    });

    await scenario('caption picker uses languages and services, keeps selection across reordered tracks and excludes stale entries', async ({evalPage, advance, tuneLive, page}) => {
      await tuneLive();
      await evalPage(() => {
        captionDeclarations.set(v, [{label: 'CC4', language: '', _captionService: '4'}]);
        test.en = v.addTextTrack('captions', 'CC1', 'en'); test.en.textTrack1 = true;
        test.es = v.addTextTrack('captions', 'CC3', 'es'); test.es.textTrack3 = true;
        test.en.addCue(new VTTCue(0, 10000, 'English')); test.es.addCue(new VTTCue(0, 10000, 'Español'));
        ccApply();
      });
      await evalPage(() => ccCycle());
      assert.ok(await page.getByRole('button', {name: 'CC4', exact: true}).isVisible());
      await page.getByRole('button', {name: 'Spanish · CC3', exact: true}).click();
      assert.equal(await evalPage(() => test.es.mode), 'showing');
      assert.equal(await evalPage(() => test.en.mode), 'disabled');
      await evalPage(() => ccCycle());
      await page.getByRole('button', {name: 'Off', exact: true}).click();
      assert.ok(await evalPage(() => test.en.mode !== 'showing' && test.es.mode !== 'showing'));
      await evalPage(() => ccCycle());
      assert.ok(await page.getByRole('button', {name: 'Spanish · CC3', exact: true}).isVisible());
      await page.getByRole('button', {name: 'Spanish · CC3', exact: true}).click();
      await evalPage(() => { test.selectedCaption = ccChoice(); tune('7.1'); }); await advance(2500);
      assert.equal(await evalPage(() => ccTracks().length), 0);
      await evalPage(() => {
        test.newEs = v.addTextTrack('captions', 'CC3', 'es'); test.newEs.textTrack3 = true;
        test.newEs.addCue(new VTTCue(0, 10000, 'Otro canal'));
        test.newEn = v.addTextTrack('captions', 'CC1', 'en'); test.newEn.textTrack1 = true;
        test.newEn.addCue(new VTTCue(0, 10000, 'New English')); ccApply();
      });
      assert.equal(await evalPage(() => test.newEs.mode), 'showing');
      assert.equal(await evalPage(() => test.es.mode), 'disabled');
      assert.equal(await evalPage(() => ccTracks().length), 2);
      await evalPage(() => ccCycle());
      await page.getByRole('button', {name: 'Automatic', exact: true}).click();
      assert.equal(await evalPage(() => test.newEn.mode), 'showing');
      await evalPage(() => { test.tiles('9.1', '11.1'); }); await advance(2300);
      await evalPage(() => {
        test.tileCaption = MV.wins[1].video.addTextTrack('captions', 'CC2', 'es');
        test.tileCaption.addCue(new VTTCue(0, 10000, 'Tile Spanish')); MV.sel = 1; ccCycle();
      });
      await page.getByRole('button', {name: 'Spanish · CC2', exact: true}).click();
      assert.equal(await evalPage(() => test.tileCaption.mode), 'showing');
      assert.equal(await evalPage(() => MV.wins[0].cc), 'auto');
    });

    await scenario('channel selection immediately clears captions during delayed Watch without changing CC preference', async ({evalPage, advance, tuneLive}) => {
      await tuneLive();
      await evalPage(() => {
        lset('captionChoice', 'auto'); test.oldTrack = v.addTextTrack('captions', 'Old', 'en');
        test.oldTrack.addCue(new VTTCue(0, 10000, 'Old rendered caption')); ccApply();
        test.holdNext = true; tune('7.1');
      });
      await advance(500);
      assert.ok(await evalPage(() => !test.oldTrack.cues?.length && test.oldTrack.mode === 'disabled' && ccChoice() === 'auto'));
      await advance(3500);
      assert.ok(await evalPage(() => test.oldTrack.mode === 'disabled'));
      await evalPage(() => test.release()); await advance(2300);
      assert.ok(await evalPage(() => ccChoice() === 'auto' && !test.oldTrack.cues?.length));
      await evalPage(() => { test.oldTrack.addCue(new VTTCue(0, 10000, 'New channel caption')); ccApply(); });
      assert.equal(await evalPage(() => test.oldTrack.mode), 'showing');
      await evalPage(() => { test.tiles('9.1', '11.1'); }); await advance(2300);
      await evalPage(() => {
        const w = MV.wins[0]; w.cc = 'auto'; test.tileTrack = w.video.addTextTrack('captions', 'Old tile', 'en');
        test.tileTrack.addCue(new VTTCue(0, 10000, 'Old tile caption')); ccApply();
        test.holdNext = true; mvChange(w, '11.2');
      });
      assert.ok(await evalPage(() => !test.tileTrack.cues?.length && test.tileTrack.mode === 'disabled' && MV.wins[0].cc === 'auto'));
      await advance(3500);
      assert.ok(await evalPage(() => test.tileTrack.mode === 'disabled'));
      await evalPage(() => test.release()); await advance(2300);
      assert.ok(await evalPage(() => MV.wins[0].cc === 'auto' && !test.tileTrack.cues?.length));
    });

    await scenario('parity menus, saved playback modes, and Guide round trips', async ({page, evalPage, advance, nav}) => {
      await evalPage(observeFullscreen);
      await page.locator('#menu-toggle').click();
      assert.deepEqual(await page.locator('#side button:visible').allTextContents(), [
        'Start Multiview', 'Stop Playback', 'Search', 'All Channels', 'Favorites', 'HD Only', 'Type',
        'Recordings', 'Status', 'Settings', 'Exit Rooftop TV']);
      await page.keyboard.press('Escape');
      assert.equal(await evalPage(() => playbackView), 'theater');
      for (const mode of ['theater', 'fullscreen']) {
        await page.locator('#detail-watch').click();
        await advance(2300);
        if (await evalPage(() => viewMode) !== mode) await page.locator('#view-switch').click();
        assert.equal(await evalPage(() => viewMode), mode);
        const owner = await evalPage(() => {
          test.modeOwner = {owner: mainRecovery, video: v, hls: mainRecovery.hls, lease: mainRecovery.session.lease_id};
          return test.watches().length;
        });
        await page.locator('#bguide').click();
        await advance(12000);
        await page.locator('#detail-watch').click();
        assert.equal(await evalPage(() => viewMode), mode);
        assert.ok(await evalPage(() => mainRecovery === test.modeOwner.owner && v === test.modeOwner.video &&
          mainRecovery.hls === test.modeOwner.hls && mainRecovery.session.lease_id === test.modeOwner.lease));
        assert.equal(await evalPage(() => test.watches().length), owner);
        await page.reload();
        await page.locator('#detail-watch').waitFor();
        await evalPage(observeFullscreen);
        await page.locator('#detail-watch').click();
        await advance(2300);
        assert.equal(await evalPage(() => viewMode), mode);
        assert.equal(await evalPage(() => localStorage.getItem('webPlaybackView')), mode);
        await page.locator('#bguide').click();
      }
      await nav('Recordings');
      assert.deepEqual(await page.locator('#rhead button:visible').allTextContents(),
        ['All', 'Recording', 'Scheduled', 'Completed', 'Issues', 'Series', 'Back to Guide']);
    });

    await scenario('main menu and Status omit the source download link', async ({page}) => {
      await page.locator('#menu-toggle').click();
      assert.equal(await page.locator('#nav-source').count(),0);
      assert.doesNotMatch(statusHtml,/Rooftop TV source code \(AGPLv3\)/);
    });

    for (const mode of ['theater', 'fullscreen']) for (const entry of ['Play', 'Resume', 'Beginning']) {
      await scenario('recording '+entry+' honors saved '+mode+' and Back restores group', async ({page, evalPage, advance, nav}) => {
        await evalPage(({mode,entry}) => {
          localStorage.setItem('webPlaybackView', mode);
          test.dvr.items = [{id:'saved',title:'Saved program',sub:'Episode',status:'done',start:1000,guide:'5.1',name:'Fixture',
            dur:600,pos:entry==='Play'?0:120,bytes:1000,url:'/rec/saved/index.m3u8'}];
        }, {mode,entry});
        // Reload tests preference loading as well as selection of the playback view.
        await page.reload(); await page.locator('#detail-watch').waitFor();
        await evalPage(({entry}) => {
          test.dvr.items = [{id:'saved',title:'Saved program',sub:'Episode',status:'done',start:1000,guide:'5.1',name:'Fixture',
            dur:600,pos:entry==='Play'?0:120,bytes:1000,url:'/rec/saved/index.m3u8'}];
        }, {entry});
        await nav('Recordings'); await page.locator('#rtab-rec').click();
        await page.locator('#rbody .rrow').click(); await page.locator('#rbody .rrow').click();
        await page.getByRole('button',{name:entry==='Resume'?/Resume from/:entry==='Beginning'?'Start from the beginning':'▶ Play',exact:entry!=='Resume'}).click();
        await advance(200);
        assert.equal(await evalPage(()=>viewMode),mode);
        const position = await evalPage(()=>v.currentTime);
        assert.ok(entry==='Resume' ? position>=120 && position<121 : position<1, String(position));
        assert.equal(await evalPage(()=>localStorage.getItem('webPlaybackView')),mode);
        await evalPage(()=>hideBar()); await page.keyboard.press('Escape');
        await page.locator('#rbody').waitFor({state:'visible'});
        assert.equal(await evalPage(()=>R.group),'saved program');
        assert.equal(await evalPage(()=>R.id),'saved');
      });
    }

    for (const width of [1280, 390]) await scenario('logos and successful Recent Channels at width '+width, async ({page, evalPage, advance, tuneLive}) => {
      await page.setViewportSize({width,height:850});
      await page.route('**/logo.svg', route=>route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"><rect width="24" height="24" fill="blue"/></svg>'}));
      await evalPage(async()=>{
        test.stationIcons={'5.1':{icon:'/logo.svg'},'7.1':{icon:'/missing.svg'}};
        test.lineup=[...channels,{guide:'13.1',name:'Sixth',fav:false},{guide:'15.1',name:'Seventh',fav:false}];
        await loadLineup(); await loadGuide();
      });
      await page.waitForFunction(()=>document.querySelector('.grow[data-g="5.1"] .channel-logo')?.naturalWidth>0);
      await page.waitForFunction(()=>!document.querySelector('.grow[data-g="7.1"] .channel-logo'));
      assert.match((await page.locator('.grow[data-g="7.1"] .glabel').innerText()).replace(/\s+/g,' '),/7\.1.*Test 7\.1/);
      await evalPage(()=>setViewMode('theater'));
      await tuneLive('5.1'); await tuneLive('7.1'); await tuneLive('5.1');
      assert.deepEqual(await evalPage(()=>recentChannels().map(c=>c.guide)),['7.1']);
      await evalPage(()=>showBar());
      if(width<700) {
        await page.locator('#recent-button').click();
        assert.equal(await page.locator('#dlg').evaluate(el=>el.classList.contains('bottom-sheet')),true);
        await page.getByRole('dialog').getByRole('button',{name:'7.1 Test 7.1',exact:true}).click();
      } else await page.locator('#recent-row button').click();
      await advance(1700); assert.equal(await evalPage(()=>current),'7.1');
      assert.deepEqual(await evalPage(()=>recentChannels().map(c=>c.guide)),['5.1']);
      const beforeFailure=await evalPage(()=>recentHistory.slice());
      await evalPage(()=>{test.blocked.add('9.1'); tune('9.1');}); await advance(1200);
      assert.deepEqual(await evalPage(()=>recentHistory),beforeFailure);
      await evalPage(()=>test.blocked.delete('9.1'));
      await tuneLive('5.1'); // A fresh selection cancels the denied attempt.
      for (const g of ['9.1','11.1','11.2','13.1','15.1']) await tuneLive(g);
      assert.deepEqual(await evalPage(()=>recentChannels().map(c=>c.guide)),['13.1','11.2','11.1','9.1','5.1']);
      const stored=await evalPage(()=>recentHistory.slice());
      await page.reload(); await page.locator('#detail-watch').waitFor();
      assert.deepEqual(await evalPage(()=>recentHistory),stored);
      assert.equal(await evalPage(()=>recentHistory.length),6); // current + five previous
    });

    for (const width of [1280,390]) for (const view of ['theater','fullscreen']) await scenario('live arrows navigate controls and Recent at '+width+' '+view, async ({page,evalPage,advance,tuneLive})=>{
      await page.setViewportSize({width,height:850});
      await evalPage(mode=>setViewMode(mode),view);
      await tuneLive('5.1'); await tuneLive('7.1'); await tuneLive('9.1'); await tuneLive('5.1');
      const watches=await evalPage(()=>test.watches().length);
      await evalPage(()=>hideBar());
      await page.keyboard.press('ArrowDown');
      assert.equal(await evalPage(()=>mainLayer.barEl().id),'pp');
      assert.equal(await page.locator('#pp').evaluate(el=>el.classList.contains('fx')),true);
      await page.keyboard.press('ArrowDown');
      if(width>700){
        assert.equal(await evalPage(()=>mainLayer.barEl().textContent),'9.1 Test 9.1');
        await page.keyboard.press('ArrowRight');
        assert.equal(await evalPage(()=>mainLayer.barEl().textContent),'7.1 Test 7.1');
        await page.keyboard.press('ArrowLeft');
        assert.equal(await evalPage(()=>mainLayer.barEl().textContent),'9.1 Test 9.1');
      }else assert.equal(await evalPage(()=>mainLayer.barEl().id),'recent-button');
      await page.keyboard.press('ArrowUp');
      assert.equal(await evalPage(()=>mainLayer.barEl().id),'pp');
      assert.equal(await evalPage(()=>document.activeElement.id),'pp');
      await page.keyboard.press('ArrowUp');
      assert.equal(await evalPage(()=>current),'5.1');
      assert.equal(await evalPage(()=>test.watches().length),watches);
      await evalPage(()=>hideBar()); await page.keyboard.press('ArrowUp');
      assert.equal(await evalPage(()=>mainLayer.barEl().id),'pp');
      await page.keyboard.press('ArrowDown'); await page.keyboard.press('Enter');
      if(width<700){
        assert.equal(await page.locator('#dlg').evaluate(el=>el.classList.contains('bottom-sheet')),true);
        await page.keyboard.press('Enter');
      }
      await advance(1700); assert.equal(await evalPage(()=>current),'9.1');
      assert.equal(await evalPage(()=>test.watches().length),watches+1);
      await evalPage(()=>hideBar()); await page.keyboard.press('Enter');
      assert.equal(await evalPage(()=>mainLayer.barEl().id),'pp');
      assert.equal(await evalPage(()=>test.watches().length),watches+1);
    });

    for(const safety of [12,18,24]) await scenario('live clock excludes '+safety+' second safety delay and Live is idempotent',async({page,evalPage,advance,tuneLive})=>{
      await tuneLive('5.1');
      await evalPage(safety=>{
        test.liveAt=performance.now();test.liveSync=600-safety;
        Object.defineProperty(hls,'liveSyncPosition',{get:()=>test.liveSync+(performance.now()-test.liveAt)/1000});
        Object.defineProperty(v,'seekable',{get:()=>({length:1,start:()=>200,end:()=>600+(performance.now()-test.liveAt)/1000})});
        v.currentTime=hls.liveSyncPosition;
        const property=Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype,'currentTime');test.seekWrites=0;
        Object.defineProperty(v,'currentTime',{get:property.get,set(value){test.seekWrites++;property.set.call(this,value);}});
      },safety);
      await advance(4000);assert.equal(await page.locator('#behind').textContent(),'LIVE');
      const watches=await evalPage(()=>test.watches().length);
      for(let i=0;i<4;i++){await evalPage(()=>$('#golive').click());await advance(1000);}
      assert.equal(await evalPage(()=>test.seekWrites),0);
      await evalPage(()=>v.pause());await advance(15000);
      assert.equal(await page.locator('#behind').textContent(),'-0:15');
      await evalPage(()=>$('#golive').click());await advance(1000);
      assert.equal(await page.locator('#behind').textContent(),'LIVE');
      await evalPage(()=>skip(-15));await advance(1000);
      assert.equal(await page.locator('#behind').textContent(),'-0:15');
      await evalPage(()=>$('#golive').click());await advance(1000);
      await evalPage(()=>{v.currentTime=hls.liveSyncPosition+6;test.beforeAheadSeek=test.seekWrites;});
      await evalPage(()=>$('#golive').click());await advance(1000);
      assert.equal(await evalPage(()=>test.seekWrites),await evalPage(()=>test.beforeAheadSeek));
      assert.equal(await page.locator('#behind').textContent(),'LIVE');
      assert.equal(await evalPage(()=>test.watches().length),watches);
    });

    await scenario('seekable fallback uses the same live point for its clock and Live button',async({page,evalPage,advance,tuneLive})=>{
      await tuneLive('5.1');await evalPage(()=>{
        Object.defineProperty(v,'seekable',{get:()=>({length:1,start:()=>100,end:()=>600})});
        hls.liveSyncPosition=null;v.currentTime=598;v.pause();
      });await advance(500);assert.equal(await page.locator('#behind').textContent(),'LIVE');
      await evalPage(()=>skip(-15));await advance(500);assert.equal(await page.locator('#behind').textContent(),'-0:15');
      await evalPage(()=>$('#golive').click());assert.equal(await evalPage(()=>v.currentTime),598);
    });

    await scenario('zoom clock and Go Live share the selected tile live sync point',async({page,evalPage,advance})=>{
      await evalPage(()=>{test.tiles('5.1','7.1');});await advance(1800);
      await evalPage(()=>{
        const w=MV.wins[0];Object.defineProperty(w.video,'seekable',{get:()=>({length:1,start:()=>0,end:()=>600})});
        w.hls.liveSyncPosition=580;w.video.currentTime=580;mvZoom(w);drawZoomTimeshift();
      });
      assert.equal(await page.locator('#mv-zoom-clock').textContent(),'LIVE');
      await evalPage(()=>{mvSeek(-15);drawZoomTimeshift();});
      assert.equal(await page.locator('#mv-zoom-clock').textContent(),'−0:15');
      await evalPage(()=>{mvGoLive();drawZoomTimeshift();});
      assert.equal(await page.locator('#mv-zoom-clock').textContent(),'LIVE');
      assert.equal(await evalPage(()=>MV.zoom.video.currentTime),580);
    });

    for (const width of [1280,390]) await scenario('four tiles repeat zoom timeshift without new leases at width '+width, async ({page,evalPage,advance})=>{
      await page.setViewportSize({width,height:850});
      await evalPage(()=>{test.broker=true;test.tiles('5.1','7.1','9.1','11.1');});await advance(2300);
      await evalPage(()=>{
        test.zoomOwners=MV.wins.map(w=>w.recovery);test.zoomPlayers=MV.wins.map(w=>w.hls);test.zoomWatches=test.watches().length;
        MV.wins.forEach(w=>{Object.defineProperty(w.video,'seekable',{get:()=>({length:1,start:()=>0,end:()=>600})});w.video.currentTime=590;});
      });
      for(let turn=0;turn<3;turn++) {
        await evalPage(index=>{MV.sel=index;mvZoom(MV.wins[index]);},turn);
        await page.locator('#mv-zoom-pause').click();
        const before=await evalPage(()=>MV.wins.map(w=>w.video.currentTime));await advance(3000);
        const paused=await evalPage(()=>MV.wins.map(w=>w.video.currentTime));
        assert.ok(Math.abs(paused[turn]-before[turn])<.01);
        assert.ok(paused.every((p,i)=>i===turn || p>=before[i]+2.9));
        await page.locator('#mv-zoom-back').click();
        assert.ok(await evalPage(p=>MV.zoom.video.currentTime<=p-14.9,paused[turn]));
        await page.locator('#mv-zoom-pause').click();await advance(1500);
        assert.ok(await evalPage(()=>!MV.zoom.video.paused));
        await page.locator('#mv-zoom-live').click();assert.ok(await evalPage(()=>MV.zoom.video.currentTime>=598));
        await page.locator('#mv-zoom-m5').click();
        await page.keyboard.press('Escape');
        assert.ok(await evalPage(index=>!MV.zoom && MV.wins[index].video.currentTime>=598 && !MV.wins[index].video.paused,turn));
        assert.ok(await evalPage(()=>test.watches().length===test.zoomWatches && MV.wins.every((w,i)=>w.recovery===test.zoomOwners[i] && w.hls===test.zoomPlayers[i])));
      }
      assert.ok(await evalPage(()=>MV.wins.every(w=>w.hls.config.backBufferLength===10 && w.recovery.wantsPlay)));
    });

    await scenario('recording playback Back restores its title group, entry and scroll', async ({page, evalPage, advance, nav}) => {
      await evalPage(() => {
        test.dvr.items = Array.from({length:35}, (_,i) => ({id:'episode-'+i, title:i%2 ? ' Show   One ' : 'SHOW ONE',
          sub:'Matchup '+i, status:'done', start:1000-i, started:0, guide:'5.1', name:'Fixture',
          dur:600, pos:60, bytes:1000, url:'/rec/episode-'+i+'/index.m3u8'}));
      });
      await nav('Recordings');
      await page.locator('#rtab-rec').click();
      await page.locator('#rbody .rrow').click();
      const top = await evalPage(() => { R.id='episode-30'; recsFocus(); return $('#rbody').scrollTop; });
      assert.ok(top>0);
      await page.locator('#rbody .rrow[data-id="episode-30"]').click();
      await page.getByRole('button', {name:/Resume from/}).click();
      await advance(500);
      assert.equal(await evalPage(()=>playMode),'rec');
      await evalPage(()=>hideBar());
      await page.keyboard.press('Escape');
      await page.locator('#rbody').waitFor({state:'visible'});
      assert.equal(await evalPage(()=>R.group),'show one');
      assert.equal(await evalPage(()=>R.id),'episode-30');
      assert.equal(await evalPage(()=>$('#rbody').scrollTop),top);
    });

    await scenario('live Record is immediate, active controls and tile Stop preserve recording jobs', async ({page, evalPage, advance}) => {
      await page.locator('#detail-watch').click();
      await advance(2300);
      await page.locator('#rec').click();
      await advance(100);
      assert.ok(await evalPage(() => test.dvrRequests.length === 1 && test.dvrRequests[0].action === 'record' &&
        test.dvrRequests[0].body.now === true));
      await page.locator('#rec').click();
      assert.deepEqual(await page.getByRole('dialog').locator('.btns button').allTextContents(),
        ['Add 15 minutes', 'Add 30 minutes', 'Add 1 hour', 'Stop recording', 'Close']);
      await page.keyboard.press('Escape');
      await page.locator('#stop').click();
      assert.ok(await evalPage(() => test.dvr.items.length === 1 && !test.dvrRequests.some(r => r.action === 'cancel')));
      await evalPage(() => { test.tiles('5.1', '7.1'); });
      await advance(2300);
      await page.locator('.mvw.sel').click();
      const labels = await page.getByRole('dialog').locator('.btns button').allTextContents();
      assert.deepEqual(labels, ['Add Screen', 'Remove Screen', 'Change Channel', 'Layout', 'Zoom',
        'Quality (all screens)', 'Captions on this screen: Off', 'Stop Playback', 'Theater Mode', 'Exit Multiview', 'Close']);
      await page.getByRole('dialog').getByRole('button', {name: 'Stop Playback', exact: true}).click();
      assert.ok(await evalPage(() => MV.wins[0].recovery?.active && !MV.wins[1].recovery &&
        test.dvr.items.length === 1 && !test.dvrRequests.some(r => r.action === 'cancel')));
    });

    await scenario('fixed origin and clipping survive vertical wheel, keyboard, and refresh', async ({page, evalPage, advance}) => {
      await page.locator('.gcell.selected').waitFor();
      const initial = await evalPage(() => {
        const cell = G.cells['5.1|' + test.guide['5.1'][0].s];
        const track = cell.parentElement;
        return {origin: guideStart, half: floorHalf(Date.now() / 1000), left: cell.offsetLeft,
          width: cell.getBoundingClientRect().width / track.getBoundingClientRect().width,
          now: getComputedStyle(track, '::after').display};
      });
      assert.equal(initial.origin, initial.half);
      assert.equal(initial.left, 0);
      assert.ok(Math.abs(initial.width - 2400 / (6 * 3600)) < 0.001);
      assert.equal(initial.now, 'block');
      assert.equal(await page.locator('#detail-title').textContent(), 'Morning Edition');
      assert.match(await page.locator('#detail-meta').textContent(), /6:40 AM/);
      await evalPage(() => { $('#gbody').scrollLeft = 250; $('#gbody').scrollTop = 80; });
      const box = await page.locator('#gbody').boundingBox();
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.wheel(0, 160);
      await page.waitForFunction(() => $('#gbody').scrollTop > 80);
      await page.locator('#gbody').focus();
      await page.keyboard.press('ArrowDown');
      await advance(15000);
      assert.ok(await evalPage(origin => guideStart === origin && $('#gbody').scrollLeft === 250 &&
        G.ch === '5.2' && $('#detail-title').textContent === 'City Kitchen' &&
        Math.abs(G.labs[G.ch].getBoundingClientRect().left - $('#gbody').getBoundingClientRect().left) < 1, initial.origin));
      const visibleStart = await evalPage(() => floorHalf(guideVisibleTimes()[0]));
      await page.locator('.time-controls [data-hours="12"]').click();
      assert.ok(await evalPage(t => guideStart > t, visibleStart));
      await page.getByRole('button', {name: 'Now', exact: true}).click();
      assert.equal(await evalPage(() => guideStart), initial.origin);
      await page.locator('.time-controls [data-hours="-12"]').click();
      assert.ok(await evalPage(origin => guideStart < origin, initial.origin));
    }, {fixture: guideFixture, viewport: {width: 1050, height: 670}});

    for (const width of [1280, 390]) await scenario('guide Page keys move one viewport of channels and arrows one row at ' + width,
      async ({page, evalPage, nav}) => {
        await page.locator('#gbody').focus();
        const initial = await evalPage(() => {
          const body = $('#gbody'), height = $('#grows .grow').getBoundingClientRect().height;
          body.scrollLeft = 250;
          return {origin:guideStart, anchor:G.ct, left:body.scrollLeft,
            page:Math.max(1, Math.floor((body.clientHeight - $('#gruler').offsetHeight) / height)), height};
        });
        await page.keyboard.press('PageDown');
        assert.ok(await evalPage(s => guideRows().findIndex(c => c.guide === G.ch) === s.page &&
          guideStart === s.origin && G.ct === s.anchor && $('#gbody').scrollLeft === s.left &&
          Math.abs($('#gbody').scrollTop - Math.min(s.page * s.height, $('#gbody').scrollHeight - $('#gbody').clientHeight)) < 2, initial));
        await page.keyboard.press('ArrowDown');
        assert.equal(await evalPage(() => guideRows().findIndex(c => c.guide === G.ch)), initial.page + 1);
        await page.keyboard.press('ArrowUp');
        await page.keyboard.press('PageUp');
        assert.equal(await evalPage(() => guideRows().findIndex(c => c.guide === G.ch)), 0);
        assert.equal(await evalPage(() => document.activeElement.id), 'gbody');
        await page.keyboard.press('PageUp');
        assert.equal(await evalPage(() => guideRows().findIndex(c => c.guide === G.ch)), 0);
        for (let i = 0; i < 45; i++) await page.keyboard.press('PageDown');
        assert.equal(await evalPage(() => G.ch), await evalPage(() => guideRows().at(-1).guide));
        assert.equal(await evalPage(() => guideStart), initial.origin);
        await nav('Favorites');
        await page.locator('#gnow').focus();
        const filtered = await evalPage(() => ({row:guideRows().findIndex(c => c.guide === G.ch), origin:guideStart}));
        await page.keyboard.press('PageUp');
        assert.equal(await evalPage(() => guideRows().findIndex(c => c.guide === G.ch)), Math.max(0, filtered.row - initial.page));
        assert.ok(await evalPage(origin => guideRows().every(c => c.fav) && guideStart === origin && document.activeElement.id === 'gbody', filtered.origin));
        await evalPage(() => { channels = []; drawGuide(); });
        await page.keyboard.press('PageDown');
        assert.ok(await evalPage(origin => guideRows().length === 0 && guideStart === origin, filtered.origin));
      }, {fixture:guideFixture, viewport:{width, height:800}});

    await scenario('program selection and fullscreen round trip keep the player and lease', async ({page, evalPage, advance, nav}) => {
      await evalPage(() => { test.broker = true; });
      await page.getByRole('button', {name: 'Watch live', exact: true}).click();
      await advance(2200);
      assert.ok(await evalPage(() => inPlaybackView() && test.state() === 'PLAYING'));
      assert.equal(await page.locator('#ghead').isVisible(), false);
      assert.equal(await page.locator('#detail-actions').isVisible(), false);
      await advance(3500);
      assert.equal(await page.locator('#ctl').isVisible(), false);
      await page.locator('#v').click();
      await evalPage(() => {
        test.original = {video: v, player: test.hls.at(-1), owner: mainRecovery, lease: mainRecovery.session.lease_id, time: v.currentTime};
      });
      await page.locator('#bguide').click();
      await page.locator('.grow[data-g="5.2"] .gcell').first().click();
      assert.equal(await page.locator('#detail-title').textContent(), 'City Kitchen');
      await page.keyboard.press('Enter');
      const actions = page.getByRole('dialog', {name: 'City Kitchen'});
      assert.equal(await actions.locator('button:focus').textContent(), 'Watch live');
      await page.keyboard.press('Escape');
      assert.equal(await evalPage(() => document.activeElement.id), 'gbody');
      await advance(11000);
      assert.ok(await evalPage(() => !inPlaybackView() && v === test.original.video && v.currentTime > test.original.time &&
        mainRecovery === test.original.owner && test.hls.at(-1) === test.original.player &&
        test.requests.some(r => r.op === 'ping' && r.attachment === test.original.lease)));
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => inPlaybackView() && test.watches().length === 1 && !test.requests.some(r => r.op === 'stop')));
      await page.locator('#stop').click();
      assert.ok(await evalPage(() => !inPlaybackView() && v.readyState === 0 && !mainRecovery && !msg.textContent &&
        test.requests.some(r => r.op === 'stop' && r.attachment === test.original.lease && r.prompt)));
    }, {fixture: guideFixture});

    await scenario('Theater keeps the single player and lease through resize, Guide, and native fullscreen', async ({page, evalPage, advance, nav, tuneLive}) => {
      await evalPage(() => { test.broker = true; });
      await tuneLive();
      await evalPage(observeFullscreen);
      await evalPage(() => {
        v.muted = true;
        test.original = {video: v, player: mainRecovery.hls, owner: mainRecovery, lease: mainRecovery.session.lease_id, time: v.currentTime};
      });
      await evalPage(() => closeGuide('theater'));
      assert.ok(await evalPage(() => viewMode === 'theater' && !document.fullscreenElement && test.nativeFullscreen.requests === 0));
      assert.equal(await page.locator('#ghead').isVisible(), false);
      assert.equal(await page.locator('#gbody').isVisible(), false);
      assert.equal(await page.locator('#gdetails').isVisible(), false);
      for (const viewport of [{width: 1150, height: 690}, {width: 340, height: 700}]) {
        await page.setViewportSize(viewport);
        const box = await page.locator('#v').boundingBox();
        assert.deepEqual(box, {x: 0, y: 0, ...viewport});
        assert.ok(await evalPage(() => getComputedStyle(v).objectFit === 'contain' && getComputedStyle($('#stage')).backgroundColor === 'rgb(0, 0, 0)'));
      }
      await advance(11000);
      assert.equal(await page.locator('#ctl').isVisible(), false);
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => viewMode === 'guide' && document.activeElement.id === 'gbody'));
      await page.keyboard.press('Escape');
      await page.locator('#view-switch').click();
      assert.ok(await evalPage(() => viewMode === 'fullscreen' && document.fullscreenElement && test.nativeFullscreen.requests === 1));
      await page.locator('#view-switch').click();
      assert.ok(await evalPage(() => viewMode === 'theater' && !document.fullscreenElement && test.nativeFullscreen.requests === 1 && test.nativeFullscreen.exits === 1));
      await page.locator('#bguide').click();
      assert.ok(await evalPage(() => viewMode === 'guide' && v === test.original.video && v.muted &&
        v.currentTime > test.original.time && mainRecovery === test.original.owner && mainRecovery.hls === test.original.player &&
        mainRecovery.session.lease_id === test.original.lease && test.watches().length === 1 &&
        test.requests.some(r => r.op === 'ping' && r.attachment === test.original.lease) &&
        !test.requests.some(r => r.op === 'stop')));
    });

    await scenario('Multiview Theater keeps tile selection, audio, captions, and attachments', async ({page, evalPage, advance, nav}) => {
      await evalPage(() => { test.broker = true; test.tiles('5.1', '7.1'); });
      await advance(2500);
      await page.keyboard.press('Escape');
      await evalPage(observeFullscreen);
      await evalPage(() => {
        MV.wins[1].cc = 'auto';
        test.originalTiles = MV.wins.map(w => ({video: w.video, owner: w.recovery, player: w.hls, lease: w.recovery.session.lease_id}));
      });
      await evalPage(() => closeGuide('theater'));
      await page.setViewportSize({width: 375, height: 740});
      assert.deepEqual(await page.locator('#mv').boundingBox(), {x: 0, y: 0, width: 375, height: 740});
      await page.locator('.mvw.sel').click();
      await page.getByRole('dialog', {name: 'Multiview'}).waitFor();
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => viewMode === 'theater' && topLayer() === mvLayer));
      await page.locator('.mvw.sel').click();
      await page.getByRole('button', {name: 'Add Screen', exact: true}).click();
      assert.ok(await evalPage(() => viewMode === 'guide' && G.pick && MV.sel === 1 && !MV.wins[1].video.muted));
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => viewMode === 'theater' && test.nativeFullscreen.requests === 0));
      await page.locator('.mvw.sel').click();
      await page.getByRole('button', {name: 'Full Screen', exact: true}).click();
      assert.ok(await evalPage(() => viewMode === 'fullscreen' && test.nativeFullscreen.requests === 1));
      await page.locator('.mvw.sel').click();
      await page.getByRole('button', {name: 'Theater Mode', exact: true}).click();
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => viewMode === 'guide' && !document.fullscreenElement && MV.sel === 1 &&
        MV.wins[1].cc === 'auto' && MV.wins[0].video.muted && !MV.wins[1].video.muted && test.watches().length === 2 &&
        !test.requests.some(r => r.op === 'stop') &&
        MV.wins.every((w, i) => w.video === test.originalTiles[i].video && w.recovery === test.originalTiles[i].owner &&
          w.hls === test.originalTiles[i].player && w.recovery.session.lease_id === test.originalTiles[i].lease)));
    });

    await scenario('Theater and Guide keep recorded playback and its progress reporter', async ({page, evalPage, advance, nav}) => {
      await evalPage(() => {
        const fetchRecording = window.fetch;
        test.recordingCalls = [];
        window.fetch = (url, options) => {
          if (url.startsWith('/api/rping/') || url.startsWith('/api/rstop/')) test.recordingCalls.push(url);
          return fetchRecording(url, options);
        };
        playRecording({id: 'saved', url: '/rec/saved/index.m3u8', title: 'Saved program'}, true);
        test.recordingPlayer = hls;
      });
      if (await evalPage(()=>viewMode) !== 'theater') await page.locator('#view-switch').click();
      await advance(1); // Manifest callback starts the synthetic player.
      await evalPage(() => v.dispatchEvent(new Event('playing')));
      await advance(10999); // Reports require actual playback, not merely opening a recording.
      await evalPage(()=>openGuide());
      assert.ok(await evalPage(() => viewMode === 'guide' && playMode === 'rec' && recItem.id === 'saved'));
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => viewMode === 'theater' && hls === test.recordingPlayer && !hls.dead &&
        v.currentTime >= 10 && test.recordingCalls.length === 2 &&
        test.recordingCalls.every(url => url.startsWith('/api/rping/saved')) && !test.watches().length),
        JSON.stringify(await evalPage(() => ({viewMode, samePlayer:hls===test.recordingPlayer, dead:hls?.dead, position:v.currentTime, calls:test.recordingCalls, watches:test.watches()}))));
    });

    await scenario('timeline jumps are relative, clamp to listings, and fit a narrow viewport', async ({page, evalPage, tuneLive}) => {
      await evalPage(async () => {
        const origin = floorHalf(Date.now() / 1000);
        test.guide = Object.fromEntries(channels.map(c => [c.guide, Array.from({length: 164}, (_, i) => {
          const s = origin + (i - 72) * 1800;
          return {s, e: s + 1800, t: 'Slot ' + i};
        })]));
        await loadGuide();
      });
      await tuneLive();
      await evalPage(() => { v.muted = true; test.jumpOwner = mainRecovery; });
      const controls = page.locator('.time-controls button');
      assert.deepEqual(await controls.allTextContents(), ['−24h', '−12h', 'Now', '+12h', '+24h']);
      assert.ok(await evalPage(() => {
        const buttons = $$('.time-controls button'), now = $('#gnow'), box = now.getBoundingClientRect();
        const group = $('.time-controls').getBoundingClientRect();
        const props = ['padding', 'fontSize', 'border', 'borderRadius'];
        return document.documentElement.scrollWidth === innerWidth && buttons.every((b, i) => {
          const r = b.getBoundingClientRect();
          const previous = i ? buttons[i - 1].getBoundingClientRect() : null;
          // Responsive controls may wrap with wider system fonts; rows must not overlap.
          const ordered = !previous || (r.y === previous.y ? r.x >= previous.right : r.y >= previous.bottom);
          return ordered && r.x >= 0 && r.right <= innerWidth && r.height === box.height &&
            r.y >= group.top && r.bottom <= group.bottom &&
            props.every(p => getComputedStyle(b)[p] === getComputedStyle(now)[p]);
        });
      }));
      const origin = await evalPage(() => guideStart);
      await page.locator('#gbody').focus();
      await page.keyboard.press('ArrowDown');
      await page.keyboard.press('ArrowDown');
      const channel = await evalPage(() => G.ch);
      await evalPage(() => { $('#gbody').scrollLeft = $('#gruler').offsetWidth / 6; });
      const jump = async (name, hours) => {
        await page.getByRole('button', {name, exact: true}).click();
        const result = await evalPage(() => ({start: guideStart, channel: G.ch, selected: G.prog?.s, title: $('#detail-title').textContent, program: G.prog?.t}));
        assert.equal(result.start, origin + hours * 3600);
        assert.equal(result.channel, channel);
        assert.equal(result.selected, result.start);
        assert.equal(result.title, result.program);
      };
      await page.locator('#gnow').focus();
      await page.keyboard.press('ArrowRight');
      assert.equal(await page.locator(':focus').textContent(), '+12h');
      await page.keyboard.press('Enter');
      assert.equal(await evalPage(() => guideStart), origin + 13 * 3600);
      await jump('+24h', 37);
      await jump('−24h', 13);
      await jump('−12h', 1);
      await jump('−24h', -23);
      await jump('−24h', -36);
      await jump('−12h', -36);
      await jump('Now', 0);
      await page.keyboard.press('End');
      const end = await evalPage(() => [guideStart, $('#gbody').scrollLeft, G.prog.e]);
      await page.getByRole('button', {name: '+24h', exact: true}).click();
      assert.deepEqual(await evalPage(() => [guideStart, $('#gbody').scrollLeft, G.prog.e]), end);
      await page.keyboard.press('Home');
      assert.equal(await evalPage(() => guideStart), origin);
      await evalPage(async ({origin, channel}) => {
        test.guide = {[channel]: [
          {s: origin, e: origin + 1800, t: 'Early'},
          {s: origin + 3 * 86400, e: origin + 3 * 86400 + 1800, t: 'Late'}
        ]};
        await loadGuide();
      }, {origin, channel});
      await jump('+12h', 72);
      await jump('−12h', 0);
      assert.ok(await evalPage(() => viewMode === 'guide' && mainRecovery === test.jumpOwner && v.muted &&
        test.watches().length === 1 && !test.requests.some(r => r.op === 'stop')));
    }, {viewport: {width: 320, height: 720}});

    for (const [size, viewport] of [['desktop', {width: 1440, height: 900}], ['phone', {width: 360, height: 720}]]) {
      await scenario(size + ' four-region navigation, clock, and guide Home/End', async ({page, evalPage, advance}) => {
        await page.locator('.gcell.selected').waitFor();
        assert.deepEqual(await page.locator('#ghead button').allTextContents(), ['']);
        assert.equal(await page.locator('#guide-clock').textContent(), '7:00 AM');
        await evalPage(() => {
          const request = window.fetch;
          test.clockRequests = 0;
          window.fetch = (...args) => { test.clockRequests++; return request(...args); };
        });
        await advance(1300);
        assert.equal(await page.locator('#guide-clock').textContent(), '7:01 AM');
        assert.ok(await evalPage(() => !test.clockRequests && $('#guide-clock').tabIndex < 0));
        const focus = () => evalPage(() => document.activeElement.id);
        const step = async (key, id) => { await page.keyboard.press(key); assert.equal(await focus(), id); };
        await page.locator('#gbody').focus();
        await evalPage(() => { $('#gbody').scrollLeft = 30; });
        const selection = await evalPage(() => [G.ch, G.prog.s, $('#gbody').scrollLeft]);
        await step('ArrowUp', 'gnow');
        await step('ArrowUp', 'detail-watch');
        await step('ArrowRight', 'detail-record');
        await step('ArrowLeft', 'detail-watch');
        await step('ArrowUp', 'menu-toggle');
        await step('ArrowRight', 'menu-toggle');
        await step('ArrowDown', 'detail-watch');
        await step('ArrowDown', 'gnow');
        await step('ArrowRight', '');
        assert.equal(await page.locator(':focus').textContent(), '+12h');
        await step('ArrowLeft', 'gnow');
        await step('ArrowDown', 'gbody');
        assert.deepEqual(await evalPage(() => [G.ch, G.prog.s, $('#gbody').scrollLeft]), selection);
        assert.ok(await evalPage(() => $('#gbody').matches(':focus-visible')));
        await step('Shift+Tab', '');
        assert.equal(await page.locator(':focus').textContent(), '+24h');
        await step('Shift+Tab', '');
        assert.equal(await page.locator(':focus').textContent(), '+12h');
        await step('Shift+Tab', 'gnow');
        await step('Shift+Tab', '');
        assert.equal(await page.locator(':focus').textContent(), '−12h');
        await step('Shift+Tab', '');
        assert.equal(await page.locator(':focus').textContent(), '−24h');
        await step('Shift+Tab', 'detail-record');
        await step('Shift+Tab', 'detail-watch');
        await step('Shift+Tab', 'detail-copy');
        await step('Shift+Tab', 'menu-toggle');
        await step('Tab', 'detail-copy');
        await step('Tab', 'detail-watch');
        await page.locator('#menu-toggle').focus();
        await step('Enter', 'nav-multiview');
        await step('Tab', 'nav-stop');
        await step('Shift+Tab', 'nav-multiview');
        await step('Escape', 'menu-toggle');
        const end = await evalPage(async () => {
          const s = guideStart + 14 * 86400;
          test.guide['5.2'].push({s, e: s + 2450, t: 'Final listing'});
          test.guide['5.2'].push({s: s + 1800, e: s + 2100, t: 'Overlapping listing'});
          await loadGuide();
          return s + 2450;
        });
        await page.locator('#gbody').focus();
        await step('End', 'gbody');
        const endState = await evalPage(() => ({selected: G.prog?.e, visibleEnd: guideVisibleTimes()[1],
          ticks: $('#gruler').children.length, cells: $$('#grows .gcell').length, scroll: $('#gbody').scrollLeft}));
        assert.equal(endState.selected, end);
        assert.ok(endState.visibleEnd >= end, JSON.stringify(endState));
        assert.equal(endState.ticks, 12);
        assert.equal(endState.cells, 2);
        await step('Home', 'gbody');
        assert.ok(await evalPage(() => guideStart === floorHalf(Date.now() / 1000) && $('#gbody').scrollLeft === 0));
        await page.keyboard.press('/');
        await page.locator('#sq').fill('abcdef');
        await step('End', 'sq');
        assert.equal(await evalPage(() => $('#sq').selectionStart), 6);
        await step('Home', 'sq');
        assert.ok(await evalPage(() => $('#sq').selectionStart === 0 && !test.watches().length &&
          guideStart === floorHalf(Date.now() / 1000) && document.documentElement.scrollWidth === innerWidth));
      }, {fixture: guideFixture, viewport, time: '2026-11-10T12:00:59Z'});

      await scenario(size + ' context menu uses arrow keys, Enter, and Back', async ({page, evalPage}) => {
        const cell = page.locator('.grow[data-g="5.1"] .gcell').first();
        if (size === 'phone') await cell.tap();
        else await cell.click();
        const selection = await evalPage(() => ({g: G.ch, start: G.prog.s}));
        const menu = page.getByRole('dialog', {name: 'Morning Edition'});
        const focus = () => menu.locator('button:focus').textContent();
        await page.keyboard.down('Enter');
        await page.keyboard.down('Enter');
        await page.keyboard.up('Enter');
        assert.deepEqual(await menu.getByRole('button').allTextContents(), ['Watch live', 'Record', 'Cancel']);
        assert.equal(await focus(), 'Watch live');
        await page.keyboard.press('Shift+Tab');
        assert.equal(await focus(), 'Cancel');
        await page.keyboard.press('Tab');
        assert.equal(await focus(), 'Watch live');
        await page.keyboard.press('Tab');
        assert.equal(await focus(), 'Record');
        await page.keyboard.press('Shift+Tab');
        assert.equal(await focus(), 'Watch live');
        const box = await menu.boundingBox();
        assert.ok(box.x >= 0 && box.x + box.width <= viewport.width && box.y + box.height <= viewport.height);
        await page.keyboard.press('ArrowDown');
        assert.equal(await focus(), 'Record');
        await page.keyboard.press('ArrowDown');
        assert.equal(await focus(), 'Cancel');
        await page.keyboard.press('ArrowUp');
        assert.equal(await focus(), 'Record');
        await page.keyboard.press('Enter');
        await menu.getByRole('button', {name: 'Record This Program', exact: true}).waitFor();
        await page.keyboard.press('Escape');
        assert.ok(await evalPage(({g, start}) => G.ch === g && G.prog.s === start &&
          document.activeElement.id === 'gbody' && !test.dvrRequests.length && !test.watches().length, selection));
        await page.keyboard.press('Enter');
        await evalPage(() => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {
          key: 'GoBack', bubbles: true, cancelable: true
        })));
        assert.ok(await evalPage(({g, start}) => G.ch === g && G.prog.s === start &&
          document.activeElement.id === 'gbody' && topLayer() === guideLayer, selection));
        await page.keyboard.press('ArrowRight');
        await page.keyboard.press('Enter');
        const future = page.getByRole('dialog', {name: 'City Kitchen'});
        assert.deepEqual(await future.getByRole('button').allTextContents(), ['Record', 'Cancel']);
        await page.keyboard.press('ArrowDown');
        await page.keyboard.press('Enter');
        assert.equal(await evalPage(() => document.activeElement.id), 'gbody');
        if (size === 'phone') {
          await page.locator('#detail-record').tap();
          await future.getByRole('button', {name: 'Record This Program', exact: true}).waitFor();
          await page.keyboard.press('Escape');
          await page.locator('#gbody').focus();
        }
        await page.keyboard.press('ArrowLeft');
        await page.keyboard.press('Enter');
        await page.keyboard.press('Enter');
        assert.ok(await evalPage(() => inPlaybackView() && current === '5.1' && test.watches().length === 1));
      }, {fixture: guideFixture, viewport, hasTouch: size === 'phone'});
    }

    await scenario('multiview Add keeps the selected video and audio until a channel is assigned', async ({page, evalPage, advance, nav}) => {
      await nav('Start Multiview');
      await page.getByRole('heading', {name: 'Add screen', exact: true}).waitFor();
      assert.ok(await evalPage(() => !MV.wins.length && !test.hls.length));
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => !MV.on && !inPlaybackView() && test.watches().length === 0));
      await evalPage(() => { test.broker = true; test.tiles('5.1', '7.1'); });
      await advance(2300);
      assert.equal(await page.locator('#mv button:visible').count(), 0);
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => $('#preview').contains(MV.wins[1].video) && MV.wins[1].video.checkVisibility({visibilityProperty: true}) &&
        !MV.wins[0].video.checkVisibility({visibilityProperty: true}) && !MV.wins[1].video.muted));
      await page.keyboard.press('Escape');
      await page.keyboard.press('ArrowLeft');
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => MV.sel === 0 && MV.wins[0].video.checkVisibility({visibilityProperty: true})));
      await nav('Resume Multiview');
      await page.locator('.mvw.sel').click();
      await page.getByRole('button', {name: 'Add Screen', exact: true}).click();
      assert.equal(await evalPage(() => document.activeElement.id), 'gbody');
      const time = await evalPage(() => MV.wins[0].video.currentTime);
      await advance(12000);
      assert.ok(await evalPage(time => MV.sel === 0 && MV.wins[0].video.checkVisibility({visibilityProperty: true}) &&
        !MV.wins[0].video.muted && MV.wins[0].video.currentTime > time && MV.wins[1].video.muted &&
        !MV.wins[1].video.checkVisibility({visibilityProperty: true}) &&
        MV.wins.every(w => w.recovery.session.lease_id) && test.watches().length === 2 &&
        test.hls.length === 2 && !test.requests.some(r => r.op === 'stop'), time));
      await page.keyboard.press('Escape');
      assert.ok(await evalPage(() => inPlaybackView() && MV.sel === 0 && !MV.wins[0].video.muted && test.watches().length === 2));
      await page.locator('.mvw.sel').click();
      await page.getByRole('button', {name: 'Add Screen', exact: true}).click();
      await page.locator('.grow[data-g="9.1"] .glabel').click();
      await advance(2300);
      assert.ok(await evalPage(() => inPlaybackView() && MV.wins.length === 3 && MV.wins[MV.sel].guide === '9.1' &&
        test.watches().length === 3 && MV.wins.every((w, i) => w.video.muted === (i !== MV.sel)) &&
        !test.requests.some(r => r.op === 'stop')));
    });

    await scenario('navigation filters, search, and recording actions work without tuning', async ({page, evalPage, advance}) => {
      const menu = () => page.getByRole('button', {name: 'Navigation menu'}).click();
      await menu();
      await page.getByRole('button', {name: 'Favorites', exact: true}).click();
      assert.equal(await page.locator('#grows .grow').count(), 3);
      await menu();
      await page.getByRole('button', {name: 'HD Only', exact: true}).click();
      assert.equal(await page.locator('#grows .grow').count(), 4);
      await menu();
      await page.getByRole('button', {name: 'All Channels', exact: true}).click();
      assert.equal(await page.locator('#grows .grow').count(), 5);
      await menu();
      await page.getByRole('button', {name: 'Search', exact: true}).click();
      await page.locator('#sq').fill('Test program');
      await advance(180);
      await page.locator('.sr').nth(1).click();
      assert.ok(await evalPage(() => G.ch === '7.1' && !current && test.watches().length === 0));
      await page.locator('#detail-record').click();
      await page.getByRole('button', {name: '+15 min', exact: true}).click();
      await page.getByRole('button', {name: 'Record This Program', exact: true}).click();
      await page.getByRole('button', {name: 'Manage recording'}).waitFor();
      assert.match(await page.locator('#detail-state').textContent(), /Scheduled/);
      assert.ok(await evalPage(() => test.dvrRequests[0].body.guide === '7.1' && test.dvrRequests[0].body.post === 15 &&
        test.dvrRequests[0].body.ps === G.prog.s && test.dvrRequests[0].body.pe === G.prog.e));
      await page.locator('#gbody').focus();
      await page.keyboard.press('Enter');
      await page.keyboard.press('ArrowDown');
      assert.equal(await page.getByRole('dialog').locator('button:focus').textContent(), 'Cancel recording');
      await page.keyboard.press('Enter');
      await page.getByRole('button', {name: 'Record', exact: true}).waitFor();
      assert.equal(await evalPage(() => test.dvrRequests.at(-1).action), 'cancel');
      await page.locator('#detail-record').click();
      await page.getByRole('button', {name: 'Record Series', exact: true}).click();
      assert.ok(await evalPage(() => test.dvrRequests.at(-1).action === 'series/add' &&
        test.dvrRequests.at(-1).body.title === G.prog.t));
      await evalPage(async () => {
        test.dvr.items.push({id: 'active', guide: G.ch, ps: G.prog.s, status: 'recording', start: G.prog.s});
        await loadDvr();
      });
      assert.match(await page.locator('#detail-state').textContent(), /Recording now/);
      await page.locator('#detail-record').click();
      await page.getByRole('button', {name: 'Add 30 minutes', exact: true}).click();
      assert.equal(await evalPage(() => test.dvrRequests.at(-1).action), 'extend');
      await page.locator('#detail-record').click();
      await page.getByRole('button', {name: 'Stop recording', exact: true}).click();
      await page.getByRole('button', {name: 'Record', exact: true}).waitFor();
      await menu();
      await page.getByRole('button', {name: 'Recordings', exact: true}).click();
      await page.getByRole('heading', {name: 'Recordings', exact: true}).waitFor();
      assert.ok(await evalPage(() => test.dvrRequests.at(-1).action === 'cancel' && test.watches().length === 0));
    });

    await scenario('saved startup preference plays the last channel on reload', async ({page, evalPage, advance}) => {
      assert.ok(await evalPage(() => !inPlaybackView() && test.watches().length === 0));
      await evalPage(() => localStorage.setItem('webStartup', 'last'));
      assert.equal(await evalPage(() => localStorage.getItem('webStartup')), 'last');
      await evalPage(() => localStorage.setItem('lastChannel', '7.1'));
      await page.reload();
      await advance(2300);
      assert.ok(await evalPage(() => inPlaybackView() && current === '7.1' && test.state() === 'PLAYING' && test.watches().length === 1));
    });

    for (const [size, width, height] of [['desktop', 1440, 900], ['tablet', 820, 900], ['phone', 390, 844]]) {
      await scenario(size + ' guide keeps scrolling inside the timeline', async ({page, evalPage}) => {
        await page.locator('.gcell.selected').waitFor();
        assert.ok(await evalPage(phone => {
          const preview = $('#preview').getBoundingClientRect(), details = $('#gdetails').getBoundingClientRect();
          return Math.abs(preview.width / preview.height - 16 / 9) < 0.02 &&
            (phone ? details.top >= preview.bottom : details.left > preview.right) &&
            document.documentElement.scrollWidth === innerWidth && $('#gbody').scrollWidth > $('#gbody').clientWidth &&
            $('#gbody').clientHeight >= 300 && test.watches().length === 0;
        }, size === 'phone'));
        if (process.env.GUIDE_SHOT_DIR && size !== 'tablet') {
          fs.mkdirSync(process.env.GUIDE_SHOT_DIR, {recursive: true});
          await page.screenshot({path: path.join(process.env.GUIDE_SHOT_DIR, 'guide-' + size + '.png')});
        }
        await page.getByRole('button', {name: 'Navigation menu'}).click();
        assert.ok(await evalPage(() => !$('#side').hidden && $('#gbody').inert));
        await page.keyboard.press('Escape');
        assert.ok(await evalPage(() => $('#side').hidden && !$('#gbody').inert));
      }, {fixture: guideFixture, viewport: {width, height}, time: '2026-11-10T12:17:05Z'});
    }
    await scenario('actual progress and healthy fullscreen/guide transitions', async ({evalPage, advance}) => {
      await evalPage(() => { tune('5.1'); });
      await advance(100);
      assert.equal(await evalPage(() => test.state()), 'RETRYING');
      await advance(1600);
      await evalPage(() => { setViewMode('fullscreen'); setViewMode('guide'); });
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
      assert.equal(await evalPage(() => test.watches().length), 1);
    });
    await scenario('backend restart reacquires and invalidates the old media', async ({evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => test.restart()); await advance(12500);
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
      assert.equal(await evalPage(() => test.watches().length), 2);
      assert.ok(await evalPage(() => test.hls[0].dead && mainRecovery.url.includes('boot=b2')));
    });
    await scenario('boot mismatch detected even with alive heartbeat', async ({evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => test.boot++); await advance(12500);
      assert.equal(await evalPage(() => test.watches().length), 2);
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
    });
    await scenario('manual release on the same backend reacquires a generation', async ({evalPage, advance, tuneLive}) => {
      await tuneLive();
      assert.equal(await evalPage(async () => {
        const r = await fetch('/api/release-tuner?guide=5.1&generation=' + mainRecovery.session.generation, {method: 'POST'});
        return r.status;
      }), 200);
      await advance(10500);
      assert.ok(await evalPage(() => mainRecovery.policy.interrupted));
      await advance(2000);
      assert.ok(await evalPage(() => test.state() === 'PLAYING' && mainRecovery.url.includes('boot=b1') &&
        mainRecovery.url.includes('generation=g2')));
    });
    await scenario('competing errors use one recovery and wait for progress', async ({evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => { test.stalled.add('5.1'); test.fail(); test.fail(); test.fail(); });
      await advance(2500);
      assert.equal(await evalPage(() => test.state()), 'RETRYING');
      assert.equal(await evalPage(() => test.watches().length), 2);
      await evalPage(() => test.stalled.clear()); await advance(1800);
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
    });
    await scenario('NextGen capacity and device decoder messages identify the actual failure', async ({page, evalPage, advance}) => {
      await evalPage(() => {
        const policy = {state: 'FAILED', interrupted: true};
        const box = document.createElement('div'); box.id = 'message-check'; document.body.append(box);
        window.messageCheck = recoveryOverlay(box, () => {}, () => {}, true);
        messageCheck.render(policy, 'No NextGen-capable tuner is available.', 'no_nextgen_tuner');
      });
      assert.equal(await page.locator('#message-check strong').textContent(), 'No NextGen tuner available');
      await evalPage(() => messageCheck.render({state: 'FAILED', interrupted: true}, 'This device could not decode the video.', 'device_decoder'));
      assert.equal(await page.locator('#message-check strong').textContent(), 'Device cannot decode this stream');
      assert.equal(await page.locator('#message-check small').textContent(), 'This device could not decode the video.');
    });
    await scenario('bounded failure overlay and keyboard Retry', async ({page, evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(async () => {
        setViewMode('fullscreen'); test.reject = true;
        await fetch('/api/release-tuner?guide=5.1&generation=' + mainRecovery.session.generation, {method: 'POST'});
      });
      await advance(22500);
      assert.equal(await evalPage(() => test.state()), 'FAILED');
      assert.equal(await page.locator('.recovery strong').textContent(), 'Unable to resume playback');
      assert.equal(await page.locator('.recovery button:focus').textContent(), 'Retry');
      await advance(30000);
      assert.equal(await evalPage(() => test.watches().length), 4);
      await evalPage(() => { test.reject = false; });
      await page.keyboard.down('Enter'); await page.keyboard.down('Enter'); await page.keyboard.up('Enter');
      await advance(2500);
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
    });
    await scenario('Escape returns to the guide while playback keeps reconnecting', async ({page, evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => { setViewMode('fullscreen'); test.reject = true; test.fail(); }); await advance(12500);
      await page.keyboard.press('Escape'); await advance(20000);
      assert.ok(await evalPage(() => current === '5.1' && mainRecovery.policy.state === 'FAILED' && topLayer() === guideLayer));
      assert.equal(await evalPage(() => test.watches().length), 4);
    });
    await scenario('guide recovery actions remain accessible and Stop ends recovery', async ({page, evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => { test.reject = true; test.fail(); }); await advance(12500);
      await page.getByRole('button', {name: 'Stop playback', exact: true}).last().focus();
      await page.keyboard.press('Enter');
      assert.ok(await evalPage(() => current === null && topLayer() === guideLayer));
    });
    await scenario('channel switch cancels scheduled recovery', async ({evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => { test.fail(); tune('7.1'); }); await advance(5000);
      assert.equal(await evalPage(() => test.watches('5.1').length), 1);
      assert.ok(await evalPage(() => current === '7.1' && test.state() === 'PLAYING'));
    });
    await scenario('late watch cannot detach newer selection of the same channel', async ({evalPage, advance}) => {
      await evalPage(() => { test.holdNext = true; tune('5.1'); }); await advance(100);
      await evalPage(() => { teardown(true); tune('5.1'); test.release(); }); await advance(2500);
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
      assert.ok(await evalPage(() => {
        const viewers = test.streams.get('5.1').viewers;
        return viewers.size === 1 && viewers.has(mainRecovery.sid) && test.peak === 1;
      }));
    });
    await scenario('intentional stop cancels retry', async ({evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => { test.fail(); document.dispatchEvent(new KeyboardEvent('keydown', {key: 'MediaStop'})); });
      await advance(30000);
      assert.equal(await evalPage(() => test.watches().length), 1);
      assert.equal(await evalPage(() => test.streams.size), 0);
    });
    for (const outcome of ['source_starting', 'success', 'failure']) {
      await scenario('Stop cancels pending recovery before late ' + outcome, async ({evalPage, advance, tuneLive}) => {
        await evalPage(() => { test.broker = true; });
        await tuneLive();
        const old = await evalPage(kind => {
          const attached = mainRecovery.session.lease_id;
          const fetchPlayback = window.fetch;
          let held = false;
          window.fetch = async (url, options) => {
            const response = await fetchPlayback(url, options);
            if (url.startsWith('/api/watch/5.1') && !held) {
              held = true;
              await new Promise(resolve => { test.releaseReply = resolve; });
              if (kind !== 'success') return new Response(JSON.stringify({reason: kind, error: kind}),
                {status: kind === 'source_starting' ? 429 : 502});
            }
            return response;
          };
          test.streams.delete('5.1');
          test.fail();
          return attached;
        }, outcome);
        await advance(1400);
        const pending = await evalPage(() => test.watches('5.1').at(-1).request);
        assert.ok(pending && await evalPage(() => test.streams.size === 1 && test.watches('5.1').length === 2));
        await evalPage(() => document.querySelector('#stop').click());
        assert.ok(await evalPage(({pending, old}) => !mainRecovery && test.streams.size === 0 &&
          test.requests.some(r => r.op === 'stop' && r.request === pending && r.attachment === old && r.prompt),
        {pending, old}));
        if (outcome === 'success') await evalPage(() => { tune('5.1'); });
        await evalPage(() => test.releaseReply());
        await advance(20000);
        if (outcome === 'success') {
          assert.ok(await evalPage(id => test.state() === 'PLAYING' && test.watches('5.1').length === 3 &&
            test.watches('5.1').at(-1).request !== id && test.streams.get('5.1').viewers.has(mainRecovery.sid), pending));
        } else {
          assert.ok(await evalPage(() => !mainRecovery && !v.hasAttribute('src') &&
            test.streams.size === 0 && test.watches('5.1').length === 2));
        }
      });
    }
    await scenario('broker carries recording playback into and out of multiview and hands off at EOF', async ({evalPage, advance, tuneLive}) => {
      await evalPage(() => { test.broker = true; test.recording = {guide: '5.1', active: true, viewers: new Set()}; });
      await tuneLive();
      const sid = await evalPage(() => mainRecovery.sid);
      await evalPage(async () => { await mvEnter(); popLayer(dlgLayer); });
      await advance(1600);
      assert.ok(await evalPage(id => MV.wins[0].recovery.sid === id &&
        MV.wins[0].recovery.session.source === 'recording' && test.streams.size === 0, sid));
      await evalPage(async () => { await mvExit(); });
      await advance(1600);
      assert.ok(await evalPage(id => mainRecovery.sid === id && mainRecovery.session.source === 'recording' &&
        test.watches().length === 1 && !test.requests.some(r => r.op === 'stop'), sid));
      await evalPage(() => { test.recording.active = false; v.dispatchEvent(new Event('ended')); });
      await advance(2600);
      assert.ok(await evalPage(() => mainRecovery.session.source === 'live' && test.state() === 'PLAYING' &&
        test.watches().length === 2 && test.streams.size === 1));
    });
    await scenario('broker capacity denial and manual release require explicit retry', async ({page, evalPage, advance, tuneLive}) => {
      await evalPage(() => { test.broker = true; test.reject = true; setViewMode('fullscreen'); tune('5.1'); });
      await advance(12000);
      assert.ok(await evalPage(() => test.state() === 'FAILED' && test.watches().length === 1 && test.streams.size === 0));
      await page.getByText('No free tuner. Select Retry when one is available.', {exact: true}).waitFor();
      await evalPage(() => { test.reject = false; mainRecovery.retry(); });
      await advance(2600);
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
      await evalPage(async () => {
        await fetch('/api/release-tuner?guide=5.1&generation=' + mainRecovery.session.generation, {method: 'POST'});
        test.fail(); // media failure reaches the client before the next heartbeat
      });
      await advance(12000);
      assert.ok(await evalPage(() => test.state() === 'FAILED' && test.watches().length === 3 && test.streams.size === 0));
      await evalPage(() => { mainRecovery.retry(); });
      await advance(2600);
      assert.ok(await evalPage(() => test.state() === 'PLAYING' && test.streams.size === 1));
      // A genuine interruption remains recoverable, but exhaustion ends automatic retries.
      await evalPage(() => { test.reject = true; test.fail(); });
      await advance(12000);
      assert.ok(await evalPage(() => test.state() === 'FAILED' && test.watches().length === 5 &&
        mainRecovery.error.startsWith('No free tuner')));
    });
    await scenario('repeated paused and playing layout transfers preserve the selected capture', async ({evalPage, advance, tuneLive}) => {
      await evalPage(() => { test.broker = true; });
      await tuneLive();
      const lease = await evalPage(() => mainRecovery.session.lease_id);
      for (let i = 0; i < 8; i++) {
        const paused = i % 2 === 0;
        await evalPage(async shouldPause => {
          if (v.paused !== shouldPause) document.querySelector('#pp').click();
          await mvEnter(); popLayer(dlgLayer);
          await mvExit();
        }, paused);
        await advance(1700);
        assert.ok(await evalPage(({lease, paused}) => mainRecovery.session.lease_id === lease &&
          mainRecovery.url.startsWith('/hls/5.1/') && v.paused === paused && test.streams.size === 1 &&
          test.watches().length === 1 && !test.requests.some(r => r.op === 'stop'), {lease, paused}));
      }
    });

    await scenario('adding, zooming, removing and finishing a DVR tile preserves the original tile', async ({evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.tiles('5.1'); });
      await advance(2300);
      await evalPage(() => {
        test.first = MV.wins[0].recovery;
        test.recording = {guide: '7.1', active: true, viewers: new Set()};
        mvAdd('7.1');
      });
      await advance(2300);
      assert.ok(await evalPage(() => MV.wins[1].recovery.session.source === 'recording' &&
        MV.wins[1].playlist.startsWith('/rec/') && test.recording.viewers.size === 1 && test.streams.size === 1));
      await evalPage(() => {
        for (let i = 0; i < 8; i++) {
          MV.sel = i % 2;
          mvLayout(); mvZoom(MV.wins[MV.sel]); mvUnzoom();
        }
      });
      assert.ok(await evalPage(() => MV.wins[0].video.muted && !MV.wins[1].video.muted &&
        test.watches().length === 2));
      await evalPage(() => mvRemove(MV.wins[1]));
      await advance(1000);
      assert.ok(await evalPage(() => !MV.wins[0].video.muted && test.recording.active &&
        test.recording.viewers.size === 0 && test.streams.size === 1));
      await evalPage(() => mvAdd('7.1'));
      await advance(2300);
      await evalPage(() => {
        test.recording.active = false;
        MV.wins[1].video.dispatchEvent(new Event('ended'));
      });
      await advance(3500);
      assert.ok(await evalPage(() => MV.wins[1].recovery.session.source === 'live' &&
        MV.wins[1].playlist.startsWith('/hls/7.1/') && MV.wins[0].recovery === test.first &&
        test.first.policy.state === 'PLAYING' && test.first.url.startsWith('/hls/5.1/') &&
        test.streams.size === 2 && test.watches('5.1').length === 1 && test.watches('7.1').length === 3 &&
        test.requests.some(r => r.op === 'ping' && r.guide === '5.1') &&
        !test.requests.some(r => r.op === 'stop' && r.guide === '5.1')));
    });

    await scenario('a held Watch queues a different tile change while healthy playback still progresses', async ({evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.tiles('5.1', '7.1'); });
      await advance(2500);
      await evalPage(() => {
        test.healthy = MV.wins[0].recovery;
        test.recording = {guide: '9.1', active: true, viewers: new Set()};
        test.holdNext = true;
        mvAdd('9.1');
      });
      await advance(1200);
      const before = await evalPage(() => MV.wins[0].video.currentTime);
      await evalPage(() => { mvChange(MV.wins[1], '11.1'); });
      await advance(11000);
      // Characterize the shared watch queue: this delay is not a tuner or lease failure.
      assert.ok(await evalPage(pos => test.pending === 1 && test.watches('11.1').length === 0 &&
        MV.wins[0].recovery === test.healthy && MV.wins[0].video.currentTime > pos &&
        test.requests.some(r => r.op === 'ping' && r.guide === '5.1'), before));
      await evalPage(() => test.release());
      await advance(3500);
      assert.ok(await evalPage(() => MV.wins[1].playlist.startsWith('/hls/11.1/') &&
        MV.wins[2].recovery.session.source === 'recording' && MV.wins[2].playlist.startsWith('/rec/') &&
        test.watches('11.1').length === 1 && test.watches('5.1').length === 1 &&
        test.streams.size === 2 && test.peak === 1 &&
        !test.requests.some(r => r.op === 'stop' && r.guide === '5.1')));
    });

    await scenario('a media error on the first tile can interrupt it while its capture stays healthy', async ({evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.tiles('5.1'); });
      await advance(2300);
      const original = await evalPage(() => {
        const first = MV.wins[0].recovery;
        test.recording = {guide: '7.1', active: true, viewers: new Set()};
        test.holdNext = true;
        mvAdd('7.1');
        return {sid: first.sid, generation: first.session.generation, lease: first.session.lease_id};
      });
      await advance(1200);
      await evalPage(() => MV.wins[0].hls.fail());
      await advance(6000);
      assert.ok(await evalPage(({sid, generation, lease}) => {
        const capture = test.streams.get('5.1~mv');
        return MV.wins[0].recovery.policy.interrupted && capture.generation === generation &&
          capture.leases.get(sid) === lease && test.watches('5.1').length === 1;
      }, original));
      await evalPage(() => test.release());
      await advance(3500);
      assert.ok(await evalPage(({generation, lease}) => {
        const first = MV.wins[0].recovery;
        return first.policy.state === 'PLAYING' && first.session.generation === generation &&
          first.session.lease_id !== lease && first.url.startsWith('/hls/5.1/') &&
          MV.wins[1].playlist.startsWith('/rec/') && test.streams.size === 1 &&
          test.watches('5.1').length === 2 && !test.requests.some(r => r.op === 'stop' && r.guide === '5.1');
      }, original));
    });

    await scenario('a broker tile denied capacity does not retry or replace a healthy tile', async ({evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.blocked.add('7.1'); test.tiles('5.1', '7.1'); });
      await advance(22000);
      assert.ok(await evalPage(() => MV.wins[0].recovery.policy.state === 'PLAYING' &&
        MV.wins[1].recovery.policy.state === 'FAILED' && MV.wins[1].recovery.error.startsWith('No free tuner') &&
        test.watches('7.1').length === 1 && test.streams.size === 1));
    });
    await scenario('paused rapid layouts carry the same attachment without a new watch', async ({evalPage, advance, tuneLive}) => {
      await evalPage(() => { test.broker = true; });
      await tuneLive();
      const attachment = await evalPage(() => mainRecovery.session.lease_id);
      await evalPage(async () => {
        document.querySelector('#pp').click();
        await mvEnter(); popLayer(dlgLayer);
        await mvExit();
      });
      await advance(2500);
      assert.ok(await evalPage(id => mainRecovery?.session.lease_id === id && !mainRecovery.wantsPlay &&
        test.watches().length === 1 && !test.requests.some(r => r.op === 'stop'), attachment));
    });
    await scenario('pending source gets a separate bounded startup wait', async ({evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.pendingUntil = performance.now() + 14000; tune('5.1'); });
      await advance(16000);
      assert.ok(await evalPage(() => test.state() === 'PLAYING' && mainRecovery.policy.attempts === 0));
      await evalPage(() => { test.pendingUntil = Infinity; tune('7.1'); });
      await advance(65000);
      const count = await evalPage(() => test.watches('7.1').length);
      assert.ok(await evalPage(() => test.state() === 'FAILED' && mainRecovery.error === 'Waiting for source'));
      await advance(12000);
      assert.equal(await evalPage(() => test.watches('7.1').length), count);
    });
    await scenario('context-menu Stop detaches only the selected tile and requires explicit Start', async ({page, evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.tiles('5.1', '7.1'); });
      await advance(2300);
      const old = await evalPage(() => MV.wins[1].recovery.session.lease_id);
      await page.locator('.mvw.sel').click();
      await page.getByRole('dialog').getByRole('button', {name: 'Stop Playback', exact: true}).click();
      await advance(25000);
      assert.ok(await evalPage(id => !MV.wins[1].recovery && MV.wins[1].status.textContent === 'Stopped' &&
        MV.wins[0].recovery.policy.state === 'PLAYING' && test.watches('7.1').length === 1 &&
        test.requests.some(r => r.op === 'stop' && r.attachment === id && r.prompt), old));
      await page.locator('.mvw.sel').click();
      await page.getByRole('dialog').getByRole('button', {name: 'Start Playback', exact: true}).click();
      await advance(2200);
      assert.ok(await evalPage(id => MV.wins[1].recovery.session.lease_id !== id &&
        MV.wins[1].recovery.policy.state === 'PLAYING', old));
    });
    await scenario('channel change and visible main Stop release exact attachments promptly', async ({evalPage, advance, tuneLive}) => {
      await evalPage(() => { test.broker = true; });
      await tuneLive();
      const old = await evalPage(() => mainRecovery.session.lease_id);
      await evalPage(() => { tune('7.1'); });
      await advance(2200);
      assert.ok(await evalPage(id => current === '7.1' && test.state() === 'PLAYING' &&
        test.requests.some(r => r.op === 'stop' && r.attachment === id && r.prompt), old));
      const next = await evalPage(() => mainRecovery.session.lease_id);
      await evalPage(() => document.querySelector('#stop').click());
      await advance(22000);
      assert.ok(await evalPage(id => !mainRecovery && !v.hasAttribute('src') && test.streams.size === 0 &&
        test.watches('7.1').length === 1 && test.requests.some(r => r.op === 'stop' && r.attachment === id && r.prompt), next));
    });
    await scenario('Stop wins over an in-flight tile channel change', async ({evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.tiles('5.1', '7.1'); });
      await advance(2300);
      await evalPage(() => {
        const fetchPlayback = window.fetch;
        window.fetch = async (url, options) => {
          if (url.startsWith('/api/stop/7.1')) await new Promise(resolve => { test.unblockTileStop = resolve; });
          return fetchPlayback(url, options);
        };
        mvChange(MV.wins[1], '9.1');
        document.dispatchEvent(new KeyboardEvent('keydown', {key: 'MediaStop'}));
        test.unblockTileStop();
      });
      await advance(2300);
      assert.ok(await evalPage(() => !MV.wins[1].recovery && !MV.wins[1].changing &&
        MV.wins[1].status.textContent === 'Stopped' && test.watches('9.1').length === 0 &&
        MV.wins[0].recovery.policy.state === 'PLAYING'));
    });
    await scenario('one Medium preference applies to all tiles and a later tile exits with the full ladder', async ({page, evalPage, advance, tuneLive}) => {
      await evalPage(() => { test.broker = true; test.quality = true; });
      await tuneLive();
      await evalPage(async () => { await mvEnter(); dlgLayer.close(); await mvAdd('7.1'); });
      await advance(2500);
      await evalPage(() => mvMenu());
      await page.getByRole('button', {name: 'Quality (all screens)', exact: true}).click();
      await page.getByRole('button', {name: 'Medium', exact: true}).click();
      assert.ok(await evalPage(() => selectedQuality() === 'medium' && MV.wins.length === 2 &&
        MV.wins.every(w => w.hls.levels[w.hls.loadLevel].bitrate === 2900000)));
      await evalPage(async () => { MV.sel = 1; test.keptLease = MV.wins[1].recovery.session.lease_id; await mvExit(); });
      await advance(1000);
      assert.ok(await evalPage(() => mainRecovery.session.lease_id === test.keptLease &&
        hls.levels.length === 3 && mainRecovery.url.includes('/master.m3u8') && test.watches().length === 2));
    });
    await scenario('layout quality manifests retain rewound content across a rolling playlist window', async ({evalPage, tuneLive}) => {
      await evalPage(() => { test.broker = true; test.quality = true; });
      await tuneLive();
      assert.equal(await evalPage(async () => {
        v.currentTime = 150;
        hls.playingDate = new Date(1150000);
        await mvEnter(); dlgLayer.close();
        const tile = MV.wins[0];
        tile.hls.handlers['level-loaded'](null, {details: {fragments: [{programDateTime: 1100000, start: 0}]}});
        return tile.video.currentTime;
      }), 50);
      assert.equal(await evalPage(async () => {
        MV.wins[0].hls.playingDate = new Date(1150000);
        await mvExit();
        hls.handlers['level-loaded'](null, {details: {fragments: [{programDateTime: 1120000, start: 0}]}});
        return v.currentTime;
      }), 30);
    });
    await scenario('manual qualities preserve the rewound timeline and live attachment', async ({evalPage, tuneLive}) => {
      await tuneLive();
      assert.ok(await evalPage(() => {
        const owner = mainRecovery, player = hls, session = owner.session;
        player.levels = [{bitrate: 6200000, height: 720}, {bitrate: 1100000, height: 480}, {bitrate: 2900000, height: 720}];
        v.currentTime = 120;
        const choices = [];
        for (const label of ['Low', 'Medium', 'Highest', 'Automatic']) {
          qualityDialog();
          [...document.querySelectorAll('#dbox button')].find(b => b.textContent.startsWith(label)).click();
          choices.push(player.loadLevel);
        }
        return JSON.stringify(choices) === '[1,2,0,-1]' && v.currentTime === 120 &&
          mainRecovery === owner && owner.session === session && hls === player && selectedQuality() === 'auto';
      }));
    });
    await scenario('early playback discovers a later master on the same timeline and attachment', async ({evalPage, advance, tuneLive}) => {
      await tuneLive();
      await evalPage(() => {
        test.originalSession = mainRecovery.session;
        const previousFetch = fetch;
        test.masterReady = false;
        window.fetch = (url, options) => url === '/hls/5.1/master.m3u8' ?
          Promise.resolve(new Response('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1100000\nlow/index.m3u8', {status: test.masterReady ? 200 : 404})) : previousFetch(url, options);
        mainRecovery.attach({...mainRecovery.session, quality_manifest: '/hls/5.1/master.m3u8'}, null, 120);
        v.currentTime = 120;
      });
      await advance(1000);
      assert.ok(await evalPage(() => mainRecovery.url.includes('/index.m3u8') && v.currentTime >= 120));
      await evalPage(() => { test.masterReady = true; });
      await advance(1500);
      assert.ok(await evalPage(() => mainRecovery.url.includes('/master.m3u8') && v.currentTime >= 120 &&
        mainRecovery.session.generation === test.originalSession.generation &&
        mainRecovery.session.lease_id === test.originalSession.lease_id && test.watches().length === 1));
    });
    await scenario('native HLS exposes only Automatic and reports its effective mode', async ({evalPage}) => {
      assert.ok(await evalPage(() => {
        lset('playbackQuality', 'low');
        Hls.isSupported = () => false;
        attachHls(v, '/hls/native/master.m3u8', {live: true});
        qualityDialog();
        const labels = [...document.querySelectorAll('#dbox button')].map(b => b.textContent);
        const sample = playbackQualityDiagnostics().players[0];
        return JSON.stringify(labels) === '["Automatic ✓","Close"]' && sample.mode === 'auto' &&
          sample.requestedMode === 'low' && sample.native && sample.bandwidth === null;
      }));
    });
    await scenario('native HLS ignores stale metadata seeks', async ({evalPage}) => {
      assert.ok(await evalPage(() => {
        window.Hls.isSupported = () => false;
        attachHls(v, '/rec/old/index.m3u8', {cfg: {startPosition: 140}});
        attachHls(v, '/hls/new/index.m3u8');
        v.dispatchEvent(new Event('loadedmetadata'));
        return v.currentTime < 140;
      }));
    });
    await scenario('restored page clears stopped playback and permits retuning the same channel', async ({evalPage, advance, tuneLive}) => {
      await tuneLive();
      await evalPage(() => {
        navigator.sendBeacon = url => { fetch(url); return true; };
        window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}));
        window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
      });
      assert.ok(await evalPage(() => current === null && mainRecovery === null && test.streams.size === 0));
      await tuneLive();
      await advance(2000);
      assert.equal(await evalPage(() => test.watches('5.1').length), 2);
    });
    await scenario('recording playback cancels live retry', async ({evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => { test.fail(); playRecording({id: 'rec', url: '/rec/test/index.m3u8', title: 'Recording'}, true); });
      await advance(30000);
      assert.equal(await evalPage(() => test.watches().length), 1);
      assert.ok(await evalPage(() => playMode === 'rec' && mainRecovery === null));
    });
    await scenario('stalled tile recovers without replacing healthy tile or audio selection', async ({evalPage, advance}) => {
      await evalPage(() => test.tiles('5.1', '7.1')); await advance(2500);
      await evalPage(() => { test.healthy = MV.wins[1].hls; test.oldGeneration = test.streams.get('5.1~mv').generation; test.stalled.add('5.1'); }); await advance(20500);
      assert.ok(await evalPage(() => MV.wins[0].recovery.policy.interrupted));
      await evalPage(() => test.stalled.clear()); await advance(2800);
      assert.ok(await evalPage(() => MV.wins[0].recovery.policy.state === 'PLAYING' &&
        test.streams.get('5.1~mv').generation !== test.oldGeneration &&
        MV.wins[1].hls === test.healthy && !MV.wins[1].video.muted && test.watches('7.1').length === 1));
    });
    await scenario('manual release recovers only the selected multiview generation', async ({evalPage, advance}) => {
      await evalPage(() => test.tiles('5.1', '7.1')); await advance(2500);
      const released = await evalPage(async () => {
        test.healthy = MV.wins[1].hls;
        const gen = MV.wins[0].recovery.session.generation;
        test.oldGeneration = gen;
        return (await fetch('/api/release-tuner?guide=5.1&mv=1&generation=' + gen, {method: 'POST'})).status;
      });
      assert.equal(released, 200);
      await advance(12500);
      assert.ok(await evalPage(() => MV.wins[0].recovery.policy.state === 'PLAYING' &&
        test.streams.get('5.1~mv').generation !== test.oldGeneration &&
        MV.wins[1].hls === test.healthy && !MV.wins[1].video.muted && test.watches('7.1').length === 1));
    });
    await scenario('multiple interrupted tiles stagger reacquisition', async ({evalPage, advance}) => {
      await evalPage(() => test.tiles('5.1', '7.1', '9.1', '11.1')); await advance(3500);
      await evalPage(() => test.restart()); await advance(17000);
      const result = await evalPage(() => ({states: MV.wins.map(w => w.recovery.policy.state),
        calls: test.watches().slice(4).map(r => r.at), peak: test.peak, streams: test.streams.size}));
      assert.deepEqual(result.states, Array(4).fill('PLAYING'));
      assert.equal(result.calls.length, 4); assert.equal(result.streams, 4); assert.equal(result.peak, 1);
      assert.ok(result.calls.slice(1).every((at, i) => at - result.calls[i] >= 350));
    });
    await scenario('failed carried playback can be retried from the guide on the same channel', async ({page, evalPage, advance}) => {
      await evalPage(() => { test.broker = true; test.tiles('5.1', '7.1'); });
      await advance(2300);
      const lease = await evalPage(async () => {
        const selected = MV.wins[MV.sel].recovery.session.lease_id;
        await mvExit();
        return selected;
      });
      await advance(2000);
      assert.ok(await evalPage(id => current === '7.1' && mainRecovery.session.lease_id === id &&
        test.state() === 'PLAYING' && test.watches('7.1').length === 1, lease));
      await page.locator('.grow[data-g="7.1"] .gcell').first().click();
      assert.equal(await page.locator('#detail-watch').textContent(), 'Resume viewing');
      await evalPage(async () => {
        await fetch('/api/release-tuner?guide=7.1&mv=1&generation=' + mainRecovery.session.generation);
      });
      await advance(12500);
      assert.ok(await evalPage(() => !inPlaybackView() && test.state() === 'FAILED'));
      await page.getByRole('button', {name: 'Retry playback', exact: true}).click();
      await advance(3200);
      const {lease: renewedLease, ...resumed} = await evalPage(() => ({fullscreen: inPlaybackView(), channel: current, lease: mainRecovery.session?.lease_id,
        state: test.state(), streams: [...test.streams.keys()], watches: test.watches('7.1').length}));
      assert.ok(renewedLease && renewedLease !== lease, JSON.stringify(resumed));
      assert.deepEqual(resumed, {fullscreen: true, channel: '7.1', state: 'PLAYING', streams: ['7.1'], watches: 2});
    });
    await scenario('healthy tile is carried over without reacquiring its existing lease', async ({evalPage, advance}) => {
      await evalPage(() => test.tiles('5.1', '7.1')); await advance(2500);
      const sid = await evalPage(() => MV.wins[1].recovery.sid);
      await evalPage(() => { test.holdNext = true; mvExit(); }); await advance(1600);
      assert.ok(await evalPage(expected => curMv && mainRecovery.sid === expected && test.state() === 'PLAYING', sid));
      assert.equal(await evalPage(() => test.watches('7.1').filter(r => r.mv).length), 1);
      await evalPage(() => test.release()); await advance(2200);
      assert.ok(await evalPage(() => !curMv && test.state() === 'PLAYING'));
    });
    await scenario('failed tile remains removable with its mouse action', async ({page, evalPage, advance}) => {
      await evalPage(() => test.tiles('5.1', '7.1')); await advance(2500);
      await evalPage(() => { test.blocked.add('5.1'); MV.wins[0].hls.fail(); }); await advance(13000);
      await page.locator('.mvw .recovery:not([hidden]) button', {hasText: 'Remove'}).click();
      assert.deepEqual(await evalPage(() => MV.wins.map(w => w.guide)), ['7.1']);
      assert.equal(await evalPage(() => test.watches('7.1').length), 1);
    });
    await scenario('temporary network loss and intentional pause', async ({evalPage, advance, tuneLive}) => {
      await tuneLive(); await evalPage(() => { document.querySelector('#pp').click(); }); await advance(22000);
      assert.equal(await evalPage(() => test.watches().length), 1);
      await evalPage(() => { document.querySelector('#pp').click(); test.online = false; }); await advance(18500);
      assert.ok(await evalPage(() => mainRecovery.policy.interrupted));
      await evalPage(() => { test.online = true; }); await advance(5500);
      assert.equal(await evalPage(() => test.state()), 'PLAYING');
    });
    console.log(`${checks} web recovery scenarios passed`);

    const status = await browser.newPage();
    try {
      let release, request;
      let held = new Promise(resolve => { release = resolve; });
      let sshOnly = false;
      let sessions = [{guide: '5.1', name: 'Test', generation: 'g1', alive: true, multiview: true,
        up_seconds: 20, viewers: [{ip: 'a', idle: 0}, {ip: 'b', idle: 0}]}];
      const otherRecording = {guide: '7.1', name: 'Other', title: 'Other recording', ends: 200, bytes: 0};
      let recordings = [otherRecording];
      await status.route('**/*', async route => {
        const url = new URL(route.request().url());
        if (url.pathname === '/status.html') return route.fulfill({body: statusHtml, contentType: 'text/html'});
        if (url.pathname === '/api/status') return route.fulfill({json: {
          now: 100, sessions, recordings,
          playbacks: [{title: 'Earlier recording', name: 'Test', ip: 'c', pos: 10, since: 20}],
          upcoming: [], tuners: {used: 2, total: 4}, disk: {total: 0}, admin_ssh_only: sshOnly
        }});
        if (url.pathname === '/api/release-tuner') {
          request = route.request();
          return route.fulfill(await held);
        }
        return route.abort();
      });
      await status.goto('http://rooftoptv.test/status.html');
      const button = status.getByRole('button', {name: 'Release Tuner'});
      await button.waitFor();
      assert.equal(await button.count(), 1);
      assert.equal(await status.locator('#t-sess tr').count(), 2);
      assert.ok(await button.isEnabled());
      await status.getByRole('columnheader', {name: 'Message', exact: true}).waitFor();
      sessions[0].recording_active = true;
      recordings = [otherRecording, {guide: '5.1', name: 'Test', title: 'Same channel', ends: 200, bytes: 0}];
      await status.evaluate(() => refresh());
      assert.equal(await button.count(), 1);
      assert.ok(await button.isDisabled());
      assert.equal(await status.locator('#t-sess tr').count(), 2);
      assert.equal(await status.locator('#t-sess tr').nth(0).locator('td').last().textContent(), 'Recording active');
      assert.equal(await status.locator('#t-sess tr').nth(1).locator('td').last().textContent(), '');
      assert.equal(await status.locator('#c-view').textContent(), '1');
      assert.equal(await status.locator('#c-rec').textContent(), '2');
      assert.equal(await status.locator('#t-play tr').count(), 1);
      await status.locator('#t-play').getByText('Earlier recording').waitFor();
      assert.equal(await status.locator('#t-rec tr').count(), 2);
      await status.locator('#t-rec').getByText('Same channel').waitFor();
      recordings = [otherRecording];
      await status.evaluate(() => refresh());
      assert.ok(await button.isDisabled(), 'A writer still finalizing must remain protected');
      sessions[0].recording_active = false;
      await status.evaluate(() => refresh());
      assert.ok(await button.isEnabled());
      assert.equal(await status.getByText('Recording active', {exact: true}).count(), 0);
      assert.equal(await status.locator('#c-view').textContent(), '1');
      assert.equal(await status.locator('#c-rec').textContent(), '1');
      assert.equal(await status.locator('#t-rec tr').count(), 1);
      await status.locator('#t-play').getByText('Earlier recording').waitFor();
      let prompt;
      status.on('dialog', async dialog => { prompt = dialog.message(); await dialog.accept(); });
      await button.click();
      await status.getByRole('button', {name: 'Releasing…'}).waitFor();
      assert.ok(await status.getByRole('button', {name: 'Releasing…'}).isDisabled());
      assert.match(prompt, /5\.1 Test .*2 viewer/);
      release({status: 503, json: {error: 'Tuner remains reserved'}});
      await status.getByText('Could not release 5.1: Tuner remains reserved').waitFor();
      assert.equal(request.method(), 'POST');
      assert.equal(request.headers()['x-rooftoptv-action'], 'release');
      assert.equal(new URL(request.url()).searchParams.get('generation'), 'g1');
      assert.equal(new URL(request.url()).searchParams.get('mv'), '1');
      held = new Promise(resolve => { release = resolve; });
      await button.click();
      const originalSessions = sessions;
      sessions = [];
      release({json: {ok: true, viewers: 2}});
      await status.getByText('Released 5.1. 2 viewer(s) were affected', {exact: false}).waitFor();
      await status.getByRole('button', {name: 'Releasing…'}).waitFor({state: 'detached'});
      assert.equal(await status.getByRole('button', {name: 'Release Tuner'}).count(), 0);
      sshOnly = true;
      sessions = originalSessions;
      await status.reload();
      await status.getByText('Release Tuner is available through local access or an SSH tunnel.').waitFor();
      assert.equal(await button.count(), 0);
      await status.goto('http://127.0.0.1:18108/status.html');
      await button.waitFor();
      console.log('PASS Status groups viewers, protects recording channels, and reports manual release results');
    } finally { await status.close(); }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
