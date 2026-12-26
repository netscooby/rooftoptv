// Exercise Chromium's resolver rule, not just Playwright request interception.
const {chromium} = require('playwright');
const {fixtureBrowserArgs} = require('./browser_fixture_network');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');

(async () => {
  const tempParent = path.resolve(os.tmpdir());
  const temp = fs.mkdtempSync(path.join(tempParent, 'rooftoptv-fixture-dns-'));
  const netlog = path.join(temp, 'netlog.json');
  const server = http.createServer((req, res) => {res.end('loopback fixture');});
  let browser;
  try {
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const args = fixtureBrowserArgs({realDns: false});
    assert.ok(!fixtureBrowserArgs({realDns: true}).some(arg => arg.startsWith('--host-resolver-rules=')));
    const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
    browser = await chromium.launch({headless: true,
      executablePath: process.env.BROWSER_EXE || (process.platform === 'win32' ? edge : undefined),
      args: [...args, '--enable-automation', '--no-proxy-server', '--log-net-log=' + netlog]});
    const session = await browser.newBrowserCDPSession();
    const command = await session.send('Browser.getBrowserCommandLine');
    assert.ok(args.every(arg => command.arguments.includes(arg)));
    const page = await browser.newPage();
    await page.goto('http://127.0.0.1:' + server.address().port);
    assert.equal(await page.locator('body').textContent(), 'loopback fixture');
    await page.route('http://rooftoptv.test/**', route => route.fulfill({body: 'intercepted fixture', contentType: 'text/html'}));
    await page.goto('http://rooftoptv.test/');
    assert.equal(await page.locator('body').textContent(), 'intercepted fixture');
    await page.unroute('http://rooftoptv.test/**');
    for (const host of ['rooftoptv.test', 'probe.rooftoptv.test']) {
      await assert.rejects(page.goto('http://' + host + '/unrouted', {timeout: 10000}), /ERR_NAME_NOT_RESOLVED/);
    }
    await browser.close(); browser = null;
    const log = JSON.parse(fs.readFileSync(netlog, 'utf8'));
    const types = new Map(Object.entries(log.constants.logEventTypes).map(([name, id]) => [id, name]));
    const related = new Set();
    const links = [];
    function dependencies(value, ids = []) {
      if (!value || typeof value !== 'object') return ids;
      for (const [key, child] of Object.entries(value)) {
        if (key === 'source_dependency' && child?.id != null) ids.push(child.id);
        dependencies(child, ids);
      }
      return ids;
    }
    for (const event of log.events) {
      if (JSON.stringify(event.params || {}).includes('rooftoptv.test')) related.add(event.source.id);
      for (const id of dependencies(event.params)) links.push([event.source.id, id]);
    }
    assert.ok(related.size > 0, 'NetLog must contain the exercised fixture requests');
    let changed;
    do {
      changed = false;
      for (const [from, to] of links) if (related.has(from) !== related.has(to)) {
        related.add(from); related.add(to); changed = true;
      }
    } while (changed);
    const resolverWork = log.events.filter(event => related.has(event.source.id) &&
      /^(DNS_TRANSACTION(?:_|$)|HOST_RESOLVER_(?:SYSTEM|DNS|NAT64)_TASK)/.test(types.get(event.type) || ''));
    assert.equal(resolverWork.length, 0, 'Fixture requests must not start DNS transactions or system resolver tasks');
    console.log('PASS fixture interception, local resolver failure, loopback access, explicit opt-out and NetLog with no fixture DNS/system resolver tasks');
  } finally {
    if (browser) await browser.close();
    await new Promise(resolve => server.close(resolve));
    // NetLog may contain machine-specific resolver details; never retain it in source.
    assert.equal(path.dirname(path.resolve(temp)), tempParent);
    assert.ok(path.basename(temp).startsWith('rooftoptv-fixture-dns-'));
    fs.rmSync(temp, {recursive: true, force: true});
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
