const { chromium } = require('playwright');
const SP = process.env.SHOT_DIR || (__dirname + '/.work');
const STUB = `(() => {
 const media = new WeakMap();
 const data = el => { if(!media.has(el)) media.set(el,{playing:false,ready:false,pos:0,at:Date.now()}); return media.get(el); };
 const clock = d => d.pos + (d.playing ? (Date.now()-d.at)/1000 : 0);
 Object.defineProperties(HTMLMediaElement.prototype,{
   currentTime:{get(){return clock(data(this))},set(p){const d=data(this);d.pos=p;d.at=Date.now()}},
   paused:{get(){return !data(this).playing}},readyState:{get(){return data(this).ready?4:0}}
 });
 HTMLMediaElement.prototype.load=function(){media.delete(this)};
 HTMLMediaElement.prototype.play=function(){const d=data(this);d.pos=clock(d);d.at=Date.now();d.playing=true;return Promise.resolve()};
 HTMLMediaElement.prototype.pause=function(){const d=data(this);d.pos=clock(d);d.playing=false};
 window.Hls = class { static isSupported(){return true} static get Events(){return {MANIFEST_PARSED:'mp',ERROR:'err'}} static get ErrorTypes(){return {NETWORK_ERROR:'n',MEDIA_ERROR:'m'}}
 constructor(c){this.cfg=c;this.h={};(window.__hls=window.__hls||[]).push(this)} loadSource(u){this.url=u} attachMedia(v){this.v=v;data(v).ready=true}
 on(e,f){this.h[e]=f;if(e==='mp')queueMicrotask(()=>{if(!this.dead)f()})} destroy(){this.dead=true} startLoad(){} recoverMediaError(){} };
})();`;
let fails = 0;
let browser = null;
const ok = (c, m) => { console.log((c ? 'PASS ' : 'FAIL ') + m); if (!c) fails++; };
(async () => {
  const b = browser = await chromium.launch();
  const pg = await (await b.newContext({ viewport: { width: 960, height: 540 } })).newPage();
  const errs = [];
  pg.on('response', async r => { if (r.status() >= 400) console.log('  HTTP', r.status(), r.url().replace('http://127.0.0.1:8108',''), (await r.text().catch(()=>'')).slice(0,120)); });
  pg.on('pageerror', e => { if (!/play\(\) request was interrupted/.test(e.message)) errs.push('pageerror: ' + e.message); });
  pg.on('console', m => { if (m.type() === 'error' && !/status of 409/.test(m.text())) errs.push('console: ' + m.text()); });
  const calls = [];
  pg.on('request', r => { if (r.method() === 'POST') calls.push(r.url().replace('http://127.0.0.1:8108/api/', '')); });
  await pg.route('**/hls.min.js', r => r.fulfill({ contentType: 'application/javascript', body: STUB }));
  await pg.goto('http://127.0.0.1:8108/');
  await pg.waitForSelector('#grows .gcell');
  const press = async (k, ms = 150) => { await pg.keyboard.press(k); await pg.waitForTimeout(ms); };
  const fx = () => pg.evaluate(() => [...document.querySelectorAll('.fx')].filter(e => e.offsetParent !== null).map(e => e.id || e.dataset.g || e.dataset.id || e.className.split(' ')[0]));
  const vis = s => pg.evaluate(s => getComputedStyle(document.querySelector(s)).display !== 'none', s);
  const body = c => pg.evaluate(c => document.body.classList.contains(c), c);
  const shot = n => pg.screenshot({ path: SP + '/shot-' + n + '.png' });

  const nav = async label => {
    await pg.click('#menu-toggle');
    await pg.getByRole('button', {name: label, exact: true}).click();
  };

  console.log('--- unified guide and playback');
  ok((await pg.$$('#grows .grow')).length === 5, '5 channels listed');
  ok(await pg.evaluate(() => !channels.some(c => c.guide === '105.1')), 'the NextGen channel (105.1) is hidden');
  await shot('01-guide');
  await pg.locator('#gbody').focus();
  await press('ArrowDown'); await press('ArrowDown');
  ok(await pg.evaluate(() => G.ch === '7.1' && !current), 'down x2 selects 7.1 without tuning');
  await press('Enter');
  ok((await pg.locator('#dbox button:focus').textContent()) === 'Watch live' && await pg.evaluate(() => !current),
    'Enter opens the live program menu without tuning');
  await press('Enter');
  await pg.waitForFunction(() => mainRecovery?.session && current === '7.1');
  const live = await pg.evaluate(() => ({sid: mainRecovery.sid, lease: mainRecovery.session.lease_id}));
  ok(await body('fs') && calls.some(c => c.startsWith('watch/7.1?sid=')), 'Watch live opens fullscreen');
  await press('ArrowRight');
  ok((await fx()).includes('stop'), 'right moves to Stop in the playback controls');
  await shot('02-fullscreen');
  await pg.click('#bguide');
  ok(await vis('#gbody') && await pg.evaluate(({sid, lease}) => mainRecovery.sid === sid &&
    mainRecovery.session.lease_id === lease && document.querySelector('#grows .grow.cur').dataset.g === '7.1', live),
  'Guide preserves the viewer and highlights the playing channel');
  await shot('03-guide');
  await press('ArrowRight');   // next program (future)
  await press('Enter', 300);
  ok((await pg.locator('#dbox button:focus').textContent()) === 'Record', 'a future program opens its menu on Record');
  await press('Enter', 300);
  const dtxt = await pg.textContent('#dbox'); ok(/Record this program/.test(dtxt) && /Extra time at end/.test(dtxt), 'dialog offers Record + extra time');
  await shot('04-record-dialog');
  await press('ArrowUp'); await press('ArrowRight'); await press('ArrowRight'); // chips row: None -> +5 -> +15
  await press('ArrowDown'); await press('Enter', 600);
  ok(calls.some(c => c === 'dvr/record'), 'Record posts dvr/record');
  await pg.waitForTimeout(800);
  ok(await pg.evaluate(() => document.querySelectorAll('#guide .gcell.rec').length) === 1, 'guide cell shows recording mark');
  const rec = await (await pg.request.get('http://127.0.0.1:8108/api/dvr')).json();
  const sched = rec.items.find(i => i.status === 'scheduled');
  ok(sched && Math.round((sched.end - sched.pe - 60) / 60) === 15, 'extra time +15 min applied (' + (sched && (sched.end - sched.pe)) + 's after program end)');
  await shot('05-guide-marked');
  await press('Enter', 300);
  ok(/Cancel recording/.test(await pg.textContent('#dbox')), 'scheduled cell offers Cancel recording');
  await press('Enter', 600);
  await pg.waitForTimeout(600);
  ok(await pg.evaluate(() => document.querySelectorAll('#guide .gcell.rec').length) === 0, 'cancel removes mark');
  for (let i = 0; i < 8 && !(await pg.evaluate(() => document.activeElement.id === 'gnow')); i++) await press('ArrowUp', 40);
  ok(await pg.evaluate(() => document.activeElement.id === 'gnow'), 'Up from the first row reaches the timeline controls');
  const origin = await pg.evaluate(() => guideStart);
  await pg.click('.time-controls [data-hours="12"]');
  ok(await pg.evaluate(t => guideStart > t, origin), 'Later moves the timeline forward');
  await pg.click('#gnow');
  ok(await pg.evaluate(t => guideStart === t, origin), 'Now restores the timeline origin');
  await pg.click('.time-controls [data-hours="-12"]');
  ok(await pg.evaluate(t => guideStart < t, origin), 'Earlier shows available past guide data');
  await pg.click('#gnow');
  await nav('Favorites');
  ok((await pg.$$('#grows .grow')).length === 2, 'Favorites shows the two favorite channels');
  await nav('HD Only');
  ok((await pg.$$('#grows .grow')).length === 4, 'HD shows the four main channels');
  await nav('All Channels');
  ok((await pg.$$('#grows .grow')).length === 5, 'All Channels restores five rows');
  ok((await pg.$$('#grows .t-sports')).length > 0 && (await pg.$$('#grows .t-talk')).length > 0, 'guide cells carry type classes');
  await nav('Type');
  ok(/Sports\s+\(2 ch\)/.test(await pg.textContent('#dbox')), 'Type menu lists types with channel counts');
  ok(await pg.evaluate(() => getComputedStyle(document.querySelector('#dbox button.ty-sports'), '::before').backgroundColor === 'rgb(46, 125, 50)'), 'Type menu shows a color swatch');
  await pg.click('#dbox button:has-text("Sports")');
  ok((await pg.$$('#grows .grow')).length === 2 && (await pg.$$('#grows .gcell.dim')).length > 0, 'Sports limits channels and dims other programs');
  await pg.click('.time-controls [data-hours="12"]');
  ok((await pg.$$('#grows .grow')).length === 2, 'changing time keeps the Type channel set');
  await pg.click('#gnow');
  await nav('Type: Sports');
  ok((await pg.$$('#grows .grow')).length === 5, 'clearing Type restores the channel filter');
  ok(await pg.evaluate(async () => { const g = await (await fetch('/api/guide')).json(); const r = await (await fetch('/api/guide?since=' + g.updated)).json(); return r.unchanged === true && !r.channels; }), '/api/guide?since= answers unchanged without the data');
  // program search
  await press('/', 300);
  ok(await vis('#search'), "'/' opens the program search");
  ok(await pg.evaluate(() => document.activeElement.id === 'sq'), 'search box is focused');
  await pg.keyboard.type('zzzz'); await pg.waitForTimeout(400);
  ok((await pg.textContent('#sinfo')).includes('No upcoming'), 'no-match message: ' + await pg.textContent('#sinfo'));
  await pg.fill('#sq', ''); await pg.keyboard.type('show 9.1 #3'); await pg.waitForTimeout(400);
  ok((await pg.$$('#sres .sr')).length === 1, 'search finds exactly one program for "show 9.1 #3"');
  await press('Enter', 200);
  ok(await pg.evaluate(() => document.activeElement.id !== 'sq') && (await fx()).length > 0, 'Enter moves from the box to the results: ' + await fx());
  await press('Enter', 400);
  ok(!(await vis('#search')) && !(await vis('#dlg')), 'Enter on a result selects the program in the guide');
  ok((await pg.textContent('#detail-title')) === 'Show 9.1 #3', 'details show the found program');
  ok(await pg.evaluate(() => G.ch === '9.1' && G.prog.t === 'Show 9.1 #3'), 'guide cursor jumped to the found program');
  await press('/', 300); await press('Escape', 200);
  ok(!(await vis('#search')) && await vis('#gbody'), 'Back from the search box returns to the guide');
  // series recording
  await press('/', 300); await pg.keyboard.type('show 9.1 #5'); await pg.waitForTimeout(400);
  await press('Enter', 200); await press('Enter', 500);
  await pg.click('#detail-record');
  ok(await vis('#dlg') && (await pg.$$eval('#dbox button', bs => bs.map(b => b.textContent))).includes('Record series…'), 'program dialog offers "Record series…"');
  await press('ArrowDown', 100); await press('Enter', 400);
  ok((await pg.textContent('#dbox h2')) === 'Record series: Show 9.1 #5', 'series dialog opens: ' + await pg.textContent('#dbox h2'));
  ok((await pg.$$('#dbox .chips')).length === 5, 'series dialog has 4 option rows + a text box');
  await press('ArrowUp', 100);
  ok(await pg.evaluate(() => document.activeElement.tagName === 'INPUT'), 'Up from the buttons reaches the text box');
  await pg.keyboard.type('zz'); await press('Enter', 150);
  ok(await pg.evaluate(() => document.activeElement.tagName !== 'INPUT') && await vis('#dlg'), 'Enter leaves the text box, dialog stays open');
  await pg.evaluate(() => { document.querySelector('#dbox input').value = ''; });
  await press('Enter', 600);       // focus is on "Record series"
  ok(calls.some(c => c.startsWith('series/add')), 'Record series posts series/add');
  ok(await pg.evaluate(() => (dvr.series || []).length === 1 && dvr.items.filter(i => i.rule).length === 1), 'rule stored, one matching program booked');
  await press('Escape', 200);
  // Recordings > Series tab
  await pg.evaluate(() => { openRecs(); R.tab = 'series'; recsDraw(); }); await pg.waitForTimeout(500);
  ok((await pg.$$('#rbody .rrow')).length === 1 && (await pg.textContent('#rbody .rrow')).includes('Show 9.1 #5'), 'Series tab lists the rule');
  await press('Enter', 300);
  ok(await vis('#dlg') && (await pg.$$eval('#dbox button', bs => bs.map(b => b.textContent))).includes('Pause series'), 'rule dialog offers Pause / Delete');
  await press('Enter', 600);       // Pause series
  ok(await pg.evaluate(() => dvr.series[0].enabled === false && dvr.items.filter(i => i.rule).length === 0), 'pausing removes its scheduled bookings');
  await pg.evaluate(() => { popLayer(recsLayer); }); await pg.waitForTimeout(100);
  const sid = await pg.evaluate(() => dvr.series[0].id);
  await pg.request.post('http://127.0.0.1:8108/api/series/delete/' + sid);
  await pg.evaluate(() => loadDvr()); await pg.waitForTimeout(300);
  ok(await pg.evaluate(() => dvr.series.length === 0), 'series deleted');

  console.log('--- settings page');
  {
    const cp = await pg.context().newPage();
    await cp.goto('http://127.0.0.1:8108/config.html');
    await cp.waitForSelector('#f-video_bitrate');
    ok((await cp.$$('.row')).length >= 20, 'settings page lists the editable settings');
    ok(await cp.evaluate(() => document.querySelector('#save').disabled), 'Save is disabled until something changes');
    await cp.fill('#f-series_days', '99'); await cp.click('#save'); await cp.waitForTimeout(400);
    ok(await cp.evaluate(() => document.querySelector('.row[data-key="series_days"]').classList.contains('bad')), 'an out-of-range value is rejected next to its field');
    await cp.fill('#f-series_days', '9'); await cp.fill('#f-video_bitrate', '3M'); await cp.click('#save'); await cp.waitForTimeout(500);
    ok(/Saved/.test(await cp.textContent('#msg')) && await cp.evaluate(() => document.querySelector('#f-series_days').value === '9'), 'valid changes are saved: ' + await cp.textContent('#msg'));
    await cp.fill('#f-tuner_host', '127.0.0.1:5555'); await cp.fill('#f-tuner_host', '10.0.0.5'); await cp.click('#save'); await cp.waitForTimeout(500);
    ok(await cp.evaluate(() => document.querySelector('#restart').style.display !== 'none'), 'a restart-only setting offers Restart now');
    await cp.evaluate(() => fetch('/api/config', {method: 'POST', body: JSON.stringify({series_days: null, video_bitrate: '2M', tuner_host: '127.0.0.1:5555'})}));   // put the test stack's config back
    await cp.close();
  }

  console.log('--- fullscreen');
  await nav('Resume viewing');
  ok(await body('fs'), 'Fullscreen returns to playback');
  ok(await body('bar'), 'bar shown on entering fullscreen');
  await shot('06-fs-bar');
  await pg.waitForTimeout(5400);
  ok(!(await body('bar')), 'bar auto-hides after 5s');
  await press('ArrowRight');
  ok((await body('bar')) && (await fx()).includes('pp'), 'Right shows bar on Play: ' + await fx());
  await press('ArrowRight'); ok((await fx()).includes('stop'), 'Right moves along bar');
  await press('ArrowUp', 1500);
  const cur = await pg.evaluate(() => current);
  ok(cur === '5.2', 'Up in fullscreen zaps to previous channel (' + cur + ')');
  await press('Escape'); ok(!(await body('fs')) && await vis('#gbody'), 'Back returns to the guide');

  console.log('--- recordings');
  const seedId = (await (await pg.request.get('http://127.0.0.1:8108/api/dvr')).json()).items.filter(i => i.status === 'done').pop().id;   // needs one finished recording: run export_test.py first
  await pg.request.post('http://127.0.0.1:8108/api/rping/' + seedId + '?sid=seed&pos=15');
  await nav('Recordings');
  ok(await vis('#recs'), 'Recordings page opens');
  await pg.evaluate(() => document.querySelector('#rtab-rec').click()); await pg.waitForTimeout(150);   // an earlier section may have left another tab selected
  const rows = await pg.$$('#rbody .rrow'); ok(rows.length >= 1, 'recordings listed (' + rows.length + ')');
  console.log('  rows:', await pg.$$eval('#rbody .rrow', els => els.map(e => e.textContent.slice(0, 90))));
  await shot('07-recordings');
  await press('Enter', 300);
  ok(await vis('#dlg'), 'Enter on a row opens its menu');
  await shot('08-rec-menu');
  await press('Enter', 600);   // first button = Watch from the start (in progress) or Play
  const rm = await body('recmode');
  ok(rm, 'playing a recording -> recmode');
  ok(await pg.evaluate(() => window.__hls.some(h => /\/rec\//.test(h.url))), 'player loads /rec/ playlist');
  ok(calls.some(c => c.startsWith('rping/')), 'playback reports to rping');
  await press('Enter'); await shot('09-rec-play');
  await press('Escape'); await press('Escape', 600);
  ok(!(await body('recmode')) && await vis('#recs'), 'Back leaves playback and returns to Recordings');
  await press('Escape'); ok(!(await vis('#recs')), 'Back closes Recordings');

  console.log('--- export');
  await nav('Recordings');
  await pg.waitForTimeout(400);
  await pg.evaluate(() => { R.zone = 'list'; R.sub = 'row'; recsFocus(); });
  await press('ArrowRight'); ok(await pg.evaluate(() => document.querySelector('#rbody .exp').classList.contains('fx')), 'Right moves to the export button');
  await press('ArrowRight'); ok(await pg.evaluate(() => document.querySelector('#rbody .del').classList.contains('fx')), 'Right again moves to the trash button');
  await press('ArrowLeft'); await press('Enter', 300);
  ok(/Export to MP4/.test(await pg.textContent('#dbox')), 'OK on the export button opens the export dialog');
  await press('Enter', 500);
  ok(calls.some(c => c.startsWith('dvr/export/')), 'Export calls the server');
  await pg.waitForFunction(() => { const b = [...document.querySelectorAll('#rbody .badge')].map(e => e.textContent).join(); return /MP4 ready/.test(b); }, null, {timeout: 25000}).catch(() => {});
  ok(/MP4 ready/.test(await pg.textContent('#rbody')), 'the row shows MP4 ready');
  await press('Enter', 300);
  const dl = await pg.evaluate(() => { const it = dvr.items.find(i => i.export); return it && it.export; });
  ok(/Download/.test(await pg.textContent('#dbox')) && dl && dl.url.endsWith('/export.mp4'), 'ready dialog offers Download (' + (dl && dl.name) + ')');
  await pg.evaluate(() => dlgLayer.close()); await pg.waitForTimeout(100);
  await pg.request.post('http://127.0.0.1:8108/api/dvr/export-remove/' + (await pg.evaluate(() => dvr.items.find(i => i.export).id)));
  await press('Escape', 300);
  ok(!(await vis('#recs')), 'Back closes Recordings after export');

  console.log('--- multiview');
  await pg.click('#gnow');
  await pg.locator('#grows .glabel').first().click();
  await pg.waitForFunction(() => mainRecovery?.session);
  await pg.evaluate(() => { const tr = v.addTextTrack('captions', 'CC1', 'en'); tr.mode = 'showing'; tr.addCue(new VTTCue(0, 1e6, 'STUCK CAPTION')); });
  await press('m', 1500);
  ok(await vis('#mv'), 'Multiview opens (m)');
  ok(/Add Screen/.test(await pg.textContent('#dbox')) && !/Remove Screen/.test(await pg.textContent('#dbox')), 'single window: menu offers Add Screen / Change Channel, no Remove');
  await shot('10-mv-menu');
  await press('Enter', 300);   // Add Screen
  ok(await vis('#gbody'), 'Add Screen opens the full guide, not the popup');
  await press('Enter');
  await press('Enter', 400);
  await pg.waitForTimeout(1200);
  ok((await pg.$$('#mvgrid .mvw')).length === 2, '2 windows');
  ok(calls.some(c => /watch\/.*mv=1/.test(c)), 'adding a tile requests multiview playback');
  ok(await pg.evaluate(() => document.querySelectorAll('#mvgrid .mvw video').length === 2 && [...document.querySelectorAll('#mvgrid .mvw video')].filter(v => !v.muted).length === 1), 'exactly one window has audio');
  const a0 = await pg.evaluate(() => [...document.querySelectorAll('#mvgrid .mvw')].findIndex(e => e.classList.contains('sel')));
  await press('ArrowLeft'); const a1 = await pg.evaluate(() => [...document.querySelectorAll('#mvgrid .mvw')].findIndex(e => e.classList.contains('sel')));
  ok(a0 === 1 && a1 === 0, 'left selects the other window (' + a0 + '->' + a1 + ') and audio follows');
  ok(await pg.evaluate(() => !document.querySelectorAll('#mvgrid .mvw video')[0].muted), 'audio moved to selected window');
  await press('c');
  const cc = await pg.evaluate(() => ({all: MV.wins.map(w => w.cc), sel: MV.sel}));
  ok(cc.all[cc.sel] === 0 && cc.all.filter(x => x === 0).length === 1, 'c turns captions on for the selected window only: ' + JSON.stringify(cc));
  ok(/Captions on/.test(await pg.textContent('#toast')), 'toast names the window');
  await shot('11-mv-two');
  console.log('--- multiview: full guide for Change Channel, full-screen tile');
  const mvMenuPick = async t => { await press("Enter", 350); const i = await pg.evaluate(t => dlgLayer.items.findIndex(x => x.b && x.b.t === t), t); ok(i >= 0, "menu has " + t); while (await pg.evaluate(() => dlgLayer.idx) < i) await press("ArrowDown", 60); await press("Enter", 400); };
  await mvMenuPick('Change Channel');
  ok(await vis('#gbody'), 'Change Channel opens the full guide, not the popup');
  ok(await pg.evaluate(() => { const r = document.querySelector('#guide').getBoundingClientRect(); const e = document.elementFromPoint(r.width / 2, r.height / 2); return !!e.closest('#guide'); }), 'the guide is on top of the tiles');
  const tileBefore = await pg.evaluate(() => ({own: MV.wins[MV.sel].guide}));
  ok(await pg.evaluate(g => document.querySelector('#guide .grow.cur .glabel b').textContent === g, tileBefore.own), 'guide marks the tile\'s channel as playing (' + tileBefore.own + ')');
  const target = await pg.evaluate(() => { const taken = MV.wins.map(w => w.guide); return guideRows().map(c => c.guide).find(g => !taken.includes(g)); });
  for (let n = 0; n < 8 && (await pg.evaluate(() => G.ch)) !== target; n++) await press(await pg.evaluate(([a, b]) => guideRows().findIndex(c => c.guide === a) < guideRows().findIndex(c => c.guide === b) ? 'ArrowDown' : 'ArrowUp', [await pg.evaluate(() => G.ch), target]), 80);
  await press('Enter');
  await press('Enter', 500);
  ok(!(await vis('#gbody')) && await vis('#mv'), 'Choose channel closes the guide and returns to Multiview');
  await pg.waitForFunction(g => MV.wins[MV.sel].guide === g, target, {timeout: 8000}).catch(() => {});
  ok(await pg.evaluate(g => MV.wins[MV.sel].guide === g, target), 'the tile changed to ' + target);
  await mvMenuPick('Change Channel');
  await press('Escape', 300);
  ok(!(await vis('#gbody')) && await vis('#mv') && (await pg.$$('#mvgrid .mvw')).length === 2, 'Back from the guide returns to Multiview unchanged');
  await mvMenuPick('Zoom tile');
  ok(await pg.evaluate(() => { const e = document.querySelector('.mvw.zoom'); if (!e) return false; const r = e.getBoundingClientRect(); return r.width === innerWidth && r.height === innerHeight && document.elementFromPoint(5, innerHeight - 5).closest('.mvw') === e && e.classList.contains('sel'); }), 'Zoom tile covers the window with the selected tile');
  await shot('11b-mv-zoom');
  ok((await pg.$$('#mvgrid .mvw')).length === 2 && await pg.evaluate(() => MV.wins.every(w => !w.dead)), 'the other tile keeps playing behind it');
  await press('ArrowLeft'); await press('Enter', 900);
  ok(!(await vis('#dlg')) && (await pg.$$('#mvgrid .mvw')).length === 2, 'd-pad / OK do nothing while a tile is full screen');
  await press('Escape', 300);
  ok(await pg.evaluate(() => !document.querySelector('.mvw.zoom') && !MV.zoom) && await vis('#mv'), 'Back / Esc returns to the tiles');
  await press('Enter', 300);   // short press -> menu
  ok(await vis('#dlg') && /Remove Screen/.test(await pg.textContent('#dbox')), 'select opens menu with Remove Screen');
  await pg.waitForTimeout(5600);
  ok(!(await vis('#dlg')), 'multiview menu closes itself after 5 s with no choice');
  await press('Enter', 300);
  const labels = await pg.$$eval('#dbox .btns button', b => b.map(x => x.textContent));
  ok(labels.some(l => /^Captions/.test(l)), 'multiview menu has a Captions item (' + labels.join(' | ') + ')');
  await pg.keyboard.press('Escape');
  await pg.keyboard.down('Enter'); await pg.waitForTimeout(900); await pg.keyboard.up('Enter'); await pg.waitForTimeout(400);
  ok((await pg.$$('#mvgrid .mvw')).length === 1, 'press-and-hold removes the window');
  ok(!(await vis('#dlg')), 'after removing a screen no menu is left open');
  const carried = await pg.evaluate(() => {
    const tile = MV.wins[MV.sel];
    return {sid: tile.recovery.sid, lease: tile.recovery.session.lease_id};
  });
  await press('Escape');
  ok(await vis('#gbody') && await pg.evaluate(() => document.body.classList.contains('mv-preview')), 'Guide previews the selected tile');
  await nav('Resume viewing');
  await mvMenuPick('Exit Multiview');
  await pg.waitForFunction(() => !MV.on && mainRecovery?.session);
  ok(await pg.evaluate(({sid, lease}) => mainRecovery.sid === sid && mainRecovery.session.lease_id === lease, carried),
    'Exit Multiview carries the active broker lease');
  ok(await pg.evaluate(() => [...v.textTracks].every(t => !t.cues || t.cues.length === 0)), 'stale captions on the main video are cleared');
  await pg.waitForTimeout(500);
  console.log('JS errors:', errs.length ? errs : 'none');
  ok(errs.length === 0, 'no JS errors');
  console.log(fails ? fails + ' FAILED' : 'ALL PASSED');
  process.exitCode = fails ? 1 : 0;
})().catch(err => { console.error(err); process.exitCode = 1; })
  .finally(async () => { if (browser) await browser.close(); });
