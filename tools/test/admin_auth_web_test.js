const {chromium, request} = require('playwright');
const assert = require('node:assert/strict');

(async () => {
  const base = process.argv[2];
  assert(base && new URL(base).hostname === '127.0.0.1', 'Requires the disposable loopback fixture');
  const first = 'fixture first password', second = 'fixture replacement password';
  const browser = await chromium.launch({headless: true, executablePath: process.env.BROWSER_EXE || (process.platform === 'win32' ? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe' : undefined)});
  const anonymous = await request.newContext();
  try {
    const context = await browser.newContext({httpCredentials: {username: 'admin', password: first}});
    const page = await context.newPage();
    await page.goto(base + '/config.html');
    await page.getByText('No admin password is set.', {exact: true}).waitFor();
    assert.equal(await page.locator('#new-password').getAttribute('type'), 'password');
    await page.locator('#new-password').fill(first);
    await page.locator('#confirm-password').fill('mismatch');
    await page.locator('#password-save').click();
    await page.getByText('Enter matching new passwords.', {exact: true}).waitFor();
    assert.equal((await anonymous.get(base + '/api/config')).status(), 200);
    await page.locator('#confirm-password').fill(first);
    await page.locator('#password-save').click();
    await page.getByText('Password protection is on.', {exact: true}).waitFor();
    assert.equal((await anonymous.get(base + '/config.html')).status(), 401);
    assert.equal((await anonymous.get(base + '/api/config')).status(), 401);
    assert.equal((await anonymous.get(base + '/api/info')).status(), 200);
    console.log('PASS browser sets first password after installation, reloads through Basic authentication, and leaves viewing API public');

    await page.locator('#new-password').fill(second);
    await page.locator('#confirm-password').fill(second);
    await page.locator('#password-save').click();
    await page.getByText('Password saved. Sign in as admin with the new password.', {exact: true}).waitFor();
    await context.close();
    const old = await request.newContext({httpCredentials: {username: 'admin', password: first}});
    try { assert.equal((await old.get(base + '/api/config')).status(), 401); }
    finally { await old.dispose(); }
    const current = await browser.newContext({httpCredentials: {username: 'admin', password: second}});
    const updated = await current.newPage();
    await updated.goto(base + '/config.html');
    await updated.getByText('Password protection is on.', {exact: true}).waitFor();
    assert.equal(await updated.locator('#password-save').textContent(), 'Change password');
    await updated.locator('#f-client_back_buffer_s').fill('17');
    await updated.locator('#f-client_back_buffer_s').dispatchEvent('input');
    const saved = updated.waitForResponse(r => r.url() === base + '/api/config' && r.request().method() === 'POST');
    await updated.locator('#save').click();
    assert.equal((await saved).status(), 200);
    const state = await (await current.request.get(base + '/api/config')).json();
    assert.equal(state.items.find(i => i.key === 'client_back_buffer_s').value, 17);
    assert.equal(state.admin_password_enabled, true);
    await current.close();
    console.log('PASS browser changes password, old credentials stop working, and authenticated settings saves continue');
  } finally {
    await anonymous.dispose();
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
