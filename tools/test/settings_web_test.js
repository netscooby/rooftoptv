const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({headless:true, executablePath: process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});
  try {
    const page = await browser.newPage();
    const stored = {key:'series_preferred_channels', group:'Rewind & recording', label:'Preferred channels for series recordings', type:'channels', value:[], default:[], help:'Duplicate airings', restart:false};
    const field = (key, type, value, group='Rewind & recording') =>
      ({key, type, value, default:value, group, label:key, help:'Fixture setting', restart:false, min:0, max:600});
    // Keep the API's interleaved groups to exercise compatibility with existing servers.
    const fields = [field('dvr_minutes','int',120), field('dvr_pad_start','int',0),
      field('dvr_pad_end','int',0), field('dvr_min_free_gb','int',5),
      field('commercial_enabled','bool',false,'Commercial analysis'), stored,
      field('series_days','int',7), field('recordings_dir','path','/var/lib/rooftoptv/recordings'),
      field('recordings_mount','path_or_empty',''), field('recordings_require_mount','bool',false),
      field('xmltv_file','path_or_empty','','Guide')];
    await page.route('http://fixture/**', async route => {
      const req = route.request();
      if (req.url().endsWith('/api/lineup')) return route.fulfill({json:[{guide:'2.1', name:'Station Two'}, {guide:'17.1', name:'Station Seventeen'}]});
      if (req.url().endsWith('/api/config')) {
        if (req.method() === 'POST') stored.value = req.postDataJSON().series_preferred_channels || [];
        const view = {items:fields, path:'/fixture/config.json', writable:true, pending_restart:[], can_restart:false};
        return route.fulfill({json:req.method() === 'POST' ? {view,applied:[stored.key]} : view});
      }
      return route.fulfill({body:fs.readFileSync(path.join(__dirname,'../../web/config.html'),'utf8'),contentType:'text/html'});
    });
    await page.goto('http://fixture/config.html');
    await page.locator('#f-series_preferred_channels').waitFor();
    assert.deepEqual(await page.locator('#form > h2').allTextContents(), ['Rewind & recording','Commercial analysis','Guide']);
    assert.deepEqual(await page.locator('#form > .row[data-key]').evaluateAll(rows => rows.map(r => r.dataset.key)),
      fields.filter(f => f.group === 'Rewind & recording').concat(fields.filter(f => f.group !== 'Rewind & recording')).map(f => f.key));
    assert.equal(await page.locator('#form > .row.last').count(), 3);
    const picker = page.getByLabel('Station to add');
    const list = page.locator('#f-series_preferred_channels');
    await picker.selectOption('17.1'); await page.getByRole('button',{name:'Add',exact:true}).click();
    await page.getByRole('button',{name:'Save changes'}).click(); await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    await page.reload();
    assert.deepEqual(await list.locator('option').allTextContents(), ['17.1 · Station Seventeen']);
    await picker.selectOption('2.1'); await page.getByRole('button',{name:'Add',exact:true}).click();
    await list.selectOption('2.1'); await page.getByRole('button',{name:'Move up',exact:true}).click();
    await page.getByRole('button',{name:'Save changes'}).click(); await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    await page.reload();
    assert.deepEqual(stored.value,['2.1','17.1']);
    await list.selectOption('2.1'); await page.getByRole('button',{name:'Move down',exact:true}).click();
    await page.getByRole('button',{name:'Save changes'}).click(); await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    assert.deepEqual(stored.value,['17.1','2.1']);
    await list.selectOption('17.1'); await page.getByRole('button',{name:'Remove',exact:true}).click();
    await page.getByRole('button',{name:'Save changes'}).click(); await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    assert.deepEqual(stored.value,['2.1']);
    await list.selectOption('2.1'); await page.getByRole('button',{name:'Remove',exact:true}).click();
    await page.getByRole('button',{name:'Save changes'}).click(); await page.waitForFunction(() => document.querySelector('#msg').textContent.startsWith('Saved.'));
    await page.reload(); assert.deepEqual(stored.value,[]);
    assert.equal(await page.getByRole('heading',{name:'Rewind & recording',exact:true}).count(), 1);
    console.log('PASS settings: combined groups, empty, Add one, save/reload, reorder both ways, Remove to empty');
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
