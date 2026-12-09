import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {mkdir, mkdtemp, writeFile} from 'node:fs/promises';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import {createInterface} from 'node:readline';
import {parseArgs} from 'node:util';

const USER_CONFIG = {
  python: '.venv/Scripts/python.exe',
  edge: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  output: '.scratch/group-onboarding-global-members/evidence',
};

const {values} = parseArgs({options: Object.fromEntries(Object.entries(USER_CONFIG).map(([key, value]) =>
  [key, {type: 'string', default: value}]))});
const output = path.resolve(values.output);
await mkdir(output, {recursive: true});
const fixture = spawn(values.python, ['.scratch/group-onboarding-global-members/browser_fixture.py'], {windowsHide: true});
fixture.stderr.pipe(process.stderr);
let browser, socket;
const steps = [];

try {
  const [{workbench, fault_file: fault, client_file: clientRevision, identity_file: identityRevision}] = await Promise.race([
    (async () => { for await (const line of createInterface({input: fixture.stdout})) return [JSON.parse(line)]; })(),
    new Promise((_, reject) => fixture.once('exit', (code) => reject(new Error(`Fixture exit ${code}`)))),
  ]);
  const server = net.createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const {port} = server.address();
  await new Promise((resolve) => server.close(resolve));
  const profile = await mkdtemp(path.join(os.tmpdir(), 'synthetic-native-edge-'));
  browser = spawn(values.edge, ['--headless=new', '--no-first-run', '--disable-background-networking', '--disable-sync',
    '--disable-extensions', '--disable-component-update', '--no-default-browser-check', '--window-size=1440,1080',
    `--user-data-dir=${profile}`, `--remote-debugging-port=${port}`, workbench], {windowsHide: true, stdio: 'ignore'});
  let tab;
  for (let attempt = 0; attempt < 80 && !tab; attempt += 1) {
    const tabs = await fetch(`http://127.0.0.1:${port}/json/list`).then((response) => response.json()).catch(() => []);
    tab = tabs.find((entry) => entry.type === 'page' && entry.url.startsWith(workbench));
    if (!tab) await new Promise((resolve) => setTimeout(resolve, 125));
  }
  assert(tab, 'Edge must load the isolated workbench');
  socket = new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
  let serial = 0;
  const pending = new Map();
  socket.onmessage = ({data}) => {
    const receipt = JSON.parse(data);
    const callback = pending.get(receipt.id);
    if (!callback) return;
    pending.delete(receipt.id);
    callback(receipt);
  };
  const command = (method, params) => new Promise((resolve, reject) => {
    const id = ++serial;
    const timer = setTimeout(() => reject(new Error(`CDP timeout: ${method}`)), 10000);
    pending.set(id, (receipt) => {
      clearTimeout(timer);
      if (receipt.error) reject(new Error(receipt.error.message));
      else resolve(receipt.result);
    });
    socket.send(JSON.stringify({id, method, params}));
  });
  const evaluate = async (expression) => {
    const reply = await command('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
    if (reply.exceptionDetails) throw new Error(reply.exceptionDetails.exception?.description || reply.exceptionDetails.text);
    return reply.result.value;
  };
  const wait = async (expression) => {
    for (let attempt = 0; attempt < 100; attempt += 1) {
      if (await evaluate(expression)) return;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    assert.fail(`Browser state not reached: ${expression}`);
  };
  const selector = (value) => `document.querySelector(${JSON.stringify(value)})`;
  const click = async (value) => {
    const button = selector(value);
    await wait(`${button} && !${button}.disabled`);
    await evaluate(`${button}.click(); true`);
  };
  const input = async (value, content) => {
    const element = selector(value);
    await wait(element + ' !== null');
    await evaluate(`${element}.value = ${JSON.stringify(content)}; ${element}.dispatchEvent(new Event('input', {bubbles:true})); true`);
  };
  const text = (value) => `document.body.innerText.includes(${JSON.stringify(value)})`;
  const screenshot = async (filename) => {
    const shot = await command('Page.captureScreenshot', {format: 'png', captureBeyondViewport: false});
    await writeFile(path.join(output, filename), Buffer.from(shot.data, 'base64'));
  };
  const read = (endpoint) => evaluate(`fetch('/api/workbench/${endpoint}').then(response => response.json())`);

  await input('#login-form [name=username]', 'admin');
  await input('#login-form [name=password]', 'synthetic-browser-admin');
  await click('#login-form button[type=submit]');
  await click('[data-action=navigate][data-page=accounts]');
  await click('[data-action=admin-group-whitelist-read]');
  await wait(text('Synthetic Berries'));
  await input('[name=group_query]', 'R:synthetic-berries');
  await wait(`${text('Synthetic Berries')} && !${text('Synthetic Apples')}`);
  await click('[data-draft=group-whitelist][type=checkbox]');
  await input('[name=group_query]', 'apples');
  await wait(`${text('Synthetic Apples')} && !${text('Synthetic Berries')}`);
  await click('[data-draft=group-whitelist][type=checkbox]');
  await input('[name=group_query]', '');
  await click('[data-action=admin-group-whitelist-confirm]');
  await click('[data-modal-submit]');
  await wait(text('已核实群分组保存结果'));
  await click('[data-action=admin-group-whitelist-read]');
  await wait(text('已选择，交接待核'));
  let catalog = await read('wecom-group-whitelist');
  assert.equal(catalog.routes.filter((row) => row.category === 'test').length, 2);
  assert.equal(catalog.routes.filter((row) => row.category === 'off').length, 1);
  assert(catalog.routes.every((row) => row.active === false));
  assert(catalog.routes.some((row) => row.member_count === null));
  assert.equal(catalog.routes.find((row) => row.name === 'Synthetic Apples').business_identity, 'sample');
  assert.equal(catalog.routes.find((row) => row.name === 'Synthetic Berries').business_identity, 'requires_member_approval');
  await wait(`${text('仅原群样本身份，非真实商户后端')} && ${text('业务身份须逐人核准')}`);
  await screenshot('05-business-identity-capability.png');
  steps.push('Refreshed native directory; searched by original ID and name; selected two groups; saved and refreshed; the unselected group remained off and two saved routes explicitly awaited handoff.');
  steps.push('The browser fixture supplied distinct per-route capabilities; the connected API and UI showed sample-only identity versus individual merchant approval without claiming either route was active. Real local-reply backend selection is separately checked by the Python composition test.');

  await click('[data-action=admin-global-employees-read]');
  await wait(text('Synthetic Staff'));
  await input('[name=employee_query]', 'no-match');
  await wait(text('没有匹配的成员'));
  await input('[name=employee_query]', 'synthetic-staff');
  await click('[data-draft=global-employee][type=checkbox]');
  await click('[data-action=admin-global-employees-save]');
  await wait(text('已保存并读回全局员工名单'));
  let roster = await read('wecom-global-employees');
  assert.equal(roster.domains[0].members.length, 1);
  assert.equal(roster.domains[0].members[0].groups.length, 2);
  assert.equal(roster.domains[0].members[0].employee, true);
  await evaluate(`${selector('[data-draft=global-employee]')}.scrollIntoView(); true`);
  await screenshot('02-global-employee.png');
  const stableDomain = roster.domains[0].domain_id;
  const reconfirm = async (proofFile) => {
    await writeFile(proofFile, 'synthetic proof change');
    await click('[data-action=admin-group-whitelist-read]');
    await wait(text('待重新确认'));
    await click('[data-action=admin-group-whitelist-confirm]');
    await click('[data-modal-submit]');
    await wait(text('已核实群分组保存结果'));
    await click('[data-action=admin-global-employees-read]');
    await wait(text('Synthetic Staff'));
    return read('wecom-global-employees');
  };
  roster = await reconfirm(clientRevision);
  assert.equal(roster.domains[0].domain_id, stableDomain);
  assert.equal(roster.domains[0].members[0].employee, true);
  roster = await reconfirm(identityRevision);
  assert.equal(roster.domains[0].domain_id, stableDomain);
  assert.equal(roster.domains[0].members[0].status, 'review');
  assert.equal(roster.domains[0].members[0].review_reason, 'identity_continuity_unproven');
  await wait(text('原角色的身份延续待核'));
  await evaluate(`${selector('[data-draft=global-employee]')}.scrollIntoView(); true`);
  await screenshot('04-identity-continuity-pending.png');
  await click('[data-draft=global-employee][type=checkbox]');
  await click('[data-action=admin-global-employees-save]');
  await wait(text('已保存并读回全局员工名单'));
  assert.equal((await read('wecom-global-employees')).domains[0].members[0].employee, true);
  await click('[data-draft=global-employee][type=checkbox]');
  await click('[data-action=admin-global-employees-save]');
  await wait(text('已保存并读回全局员工名单'));
  roster = await read('wecom-global-employees');
  assert.equal(roster.domains[0].members[0].employee, false);
  steps.push('Searched by stable member ID; one row covered two groups; saved employee and read back true; removed and read back false without a merchant grant.');
  steps.push('Changed the synthetic client proof and reconfirmed the groups: employee remained on the same domain; changed identity evidence and reconfirmed routes: original identity was pending until explicit confirmation.');
  const domain = roster.domains[0];
  const savePayload = {domain_id: domain.domain_id, expected_version: domain.version,
    roster_revision: domain.roster_revision, employee_ids: ['synthetic-staff']};
  const denied = await evaluate(`(async () => {
    const route = '/api/workbench/wecom-global-employees';
    const payload = ${JSON.stringify(savePayload)};
    const write = (body, headers = {}) => fetch(route, {method:'PUT', headers:{'Content-Type':'application/json',...headers}, body:JSON.stringify(body)});
    const csrf = (await (await fetch('/api/session')).json()).csrf;
    const missingToken = (await write(payload)).status;
    const forgedOperator = (await write({...payload,_operator:{id:'forged',role:'admin'}},{'X-CSRF-Token':csrf})).status;
    return [missingToken, forgedOperator];
  })()`);
  assert.deepEqual(denied, [403, 400]);
  steps.push('Connected workbench rejected a missing CSRF token and a client-forged operator; no writes occurred.');

  await writeFile(fault, 'synthetic directory fault');
  await click('[data-action=admin-group-whitelist-read]');
  await wait(text('已保存，目录待核'));
  catalog = await read('wecom-group-whitelist');
  assert.equal(catalog.available, false);
  assert.equal(catalog.pending_routes.length, 2);
  await click('[data-action=admin-global-employees-read]');
  await wait(text('原生目录不可用，当前成员待核'));
  await evaluate(`${selector('.admin-group-whitelist')}.scrollIntoView(); true`);
  await screenshot('03-directory-unavailable.png');
  steps.push('Simulated directory failure; refreshed both panels; both saved groups remained pending with no active grant; employee writes were unavailable.');
  await writeFile(path.join(output, 'operations.md'), '# Synthetic Edge acceptance\n\n' + steps.map((step) => `- ${step}`).join('\n') + '\n');
  console.log('PASS: synthetic Edge connected workbench (4 screenshots)');
} finally {
  socket?.close();
  browser?.kill();
  fixture.kill();
}
