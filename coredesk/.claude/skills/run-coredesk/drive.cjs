// Agent tooling: drives the Grok Bot (coredesk) dashboard like a phone user.
// Usage: node drive.cjs <baseUrl> <token> <outDir>
// Logs in, checks the main sections rendered, toggles the Live switch off and on,
// opens Koppelingen and Nachtrapport, and (with FLATTEN=1) presses
// "Alles verkopen". Screenshots land in <outDir>. Exit code 1 on any failure.
const { chromium, devices } = require('playwright');
const [base, token, out] = process.argv.slice(2);
(async () => {
  const fail = (m) => { console.error('FAIL', m); process.exitCode = 1; };
  const b = await chromium.launch();
  const ctx = await b.newContext({ ...devices['iPhone 15 Pro'] });
  const p = await ctx.newPage();
  const errs = [];
  p.on('pageerror', e => errs.push(String(e)));
  p.on('dialog', d => d.accept());
  await p.goto(base + '/');
  if (!(await p.locator('input[name=key]').count())) fail('no login form');
  await p.screenshot({ path: `${out}/1-login.png` });
  await p.fill('input[name=key]', token);
  await p.click('button[type=submit]');
  await p.waitForSelector('#agents .ag', { timeout: 15000 }).catch(() => fail('dashboard did not render'));
  await p.waitForTimeout(1500);
  const body = (await p.innerText('body')).toLowerCase();  // headings are CSS-uppercased
  for (const s of ['8 agents', 'Bediening', 'Nu bezig', 'Trades', 'Feed'])
    if (!body.includes(s.toLowerCase())) fail('missing section ' + s);
  console.log('agents rendered:', await p.locator('#agents .ag').count());
  console.log('balance:', (await p.innerText('#bal')).replace(/\s+/g, ' '), '| mult', await p.innerText('#mult'));
  await p.screenshot({ path: `${out}/2-dashboard.png`, fullPage: true });
  await p.screenshot({ path: `${out}/2a-top.png` });
  // Live switch at the top (same endpoint as the Bediening button; dialog auto-accepted)
  await p.click('#lsw-b'); await p.waitForTimeout(1200);
  const off = await p.getAttribute('#lsw-b', 'aria-checked');
  if (off !== 'false') fail('live switch did not turn off: ' + off);
  if ((await p.innerText('#b-pause')) !== 'Live aan') fail('bottom button not in sync');
  await p.screenshot({ path: `${out}/3-paused.png` });
  await p.click('#mode'); await p.waitForTimeout(1200);
  const on = await p.getAttribute('#lsw-b', 'aria-checked');
  if (on !== 'true') fail('header pill did not turn live back on: ' + on);
  console.log('live switch ok: off -> on via header,', await p.innerText('#mode'));
  await p.click('#b-conn'); await p.waitForTimeout(300); await p.screenshot({ path: `${out}/4-koppelingen.png` });
  await p.click('#conn [data-close]');
  await p.click('#b-recap'); await p.waitForTimeout(300); await p.screenshot({ path: `${out}/5-nachtrapport.png` });
  await p.click('#recap [data-close]');
  // Copy wallets: add one through the form, see it listed, remove it again.
  const w = 'GThUX1Atko4tqhN2NaiTazWSeFWMuiUvfFnyJyUghFMJ';
  await p.fill('#cw-addr', w); await p.fill('#cw-label', 'Test wallet'); await p.click('#cw-add');
  await p.waitForTimeout(800);
  if (!(await p.innerText('#cw-list')).includes('Test wallet')) fail('copy wallet not added');
  await p.locator('#cw-list').scrollIntoViewIfNeeded();
  await p.screenshot({ path: `${out}/6-copy-wallets.png` });
  await p.fill('#cw-addr', 'geen-adres'); await p.click('#cw-add'); await p.waitForTimeout(500);
  console.log('bad address toast:', await p.innerText('#toast'));
  await p.locator('#cw-list .cw-x').last().click(); await p.waitForTimeout(800);
  if ((await p.innerText('#cw-list')).includes('Test wallet')) fail('copy wallet not removed');
  console.log('copy wallets ok:', await p.innerText('#cw-sub'));
  if (process.env.FLATTEN === '1') {
    await p.click('#b-flat'); await p.waitForTimeout(1500);
    console.log('flatten banner:', await p.innerText('#banner'));
  }
  const unexpected = errs.filter(e => !/401/.test(e));
  if (unexpected.length) fail('page errors ' + JSON.stringify(unexpected));
  console.log(process.exitCode ? 'DRIVE FAILED' : 'DRIVE OK', '-> screenshots in', out);
  await b.close();
})();
