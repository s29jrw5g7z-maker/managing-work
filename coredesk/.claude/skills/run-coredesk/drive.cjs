// Agent tooling: drives the Core Desk dashboard like a phone user.
// Usage: node drive.cjs <baseUrl> <token> <outDir>
// Logs in, checks the main sections rendered, toggles Pause on and off,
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
  await p.click('#b-pause'); await p.waitForTimeout(1200);
  const paused = await p.innerText('#b-pause');
  if (paused !== 'Hervat') fail('pause did not toggle: ' + paused);
  await p.screenshot({ path: `${out}/3-paused.png` });
  await p.click('#b-pause'); await p.waitForTimeout(1200);
  console.log('pause toggle ok:', paused, '->', await p.innerText('#b-pause'));
  await p.click('#b-conn'); await p.waitForTimeout(300); await p.screenshot({ path: `${out}/4-koppelingen.png` });
  await p.click('#conn [data-close]');
  await p.click('#b-recap'); await p.waitForTimeout(300); await p.screenshot({ path: `${out}/5-nachtrapport.png` });
  await p.click('#recap [data-close]');
  if (process.env.FLATTEN === '1') {
    await p.click('#b-flat'); await p.waitForTimeout(1500);
    console.log('flatten banner:', await p.innerText('#banner'));
  }
  const unexpected = errs.filter(e => !/401/.test(e));
  if (unexpected.length) fail('page errors ' + JSON.stringify(unexpected));
  console.log(process.exitCode ? 'DRIVE FAILED' : 'DRIVE OK', '-> screenshots in', out);
  await b.close();
})();
