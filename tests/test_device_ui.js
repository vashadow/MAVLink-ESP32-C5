// Run the shipped page script against an in-memory DOM/HTTP fixture. No network,
// aircraft, browser automation or external packages are involved.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const elements = new Map();
function element(selector) {
  if (!elements.has(selector)) {
    let value = '';
    elements.set(selector, {
      get value() { return value; },
      set value(next) { value = selector === '#notes-text' ? String(next).replace(/\r\n?/g, '\n') : next; },
      textContent: '', disabled: false, hidden: false, elements: {}, files: [],
    });
  }
  return elements.get(selector);
}
const calls = [], listeners = {};
let confirm = false, reply;
const context = vm.createContext({
  document: {querySelector: element, querySelectorAll: () => []},
  window: {confirm: () => confirm, addEventListener: (name, handler) => {listeners[name] = handler;}},
  fetch: async (path, options) => {
    if (path === '/api/identity') return {ok: true, json: async () => ({})};
    calls.push({path, options});
    return reply;
  },
  TextEncoder, TextDecoder, Blob, URL, Date, FormData: class {},
  setTimeout: () => 1, setInterval: () => 1, clearInterval: () => {},
});
const page = fs.readFileSync('main/index.html', 'utf8');
vm.runInContext(page.split('<script>')[1].split('</script>')[0], context);
new vm.Script(fs.readFileSync('gateway/index.html', 'utf8').split('<script>')[1].split('</script>')[0]);
const run = expression => vm.runInContext(expression, context);
const response = (text, etag = '"3"', ok = true) => ({
  ok, text: async () => text, json: async () => JSON.parse(text),
  headers: {get: name => name === 'ETag' ? etag : null},
});

(async () => {
  reply = response('first\r\nline');
  const loading = run('loadNotes()');
  assert.equal(element('#notes-text').disabled, true);
  await loading;
  assert.equal(element('#notes-text').disabled, false);
  assert.equal(element('#notes-text').value, 'first\nline');
  assert.equal(run('notesDirty'), false, 'browser newline normalization must not create unsaved edits');

  element('#notes-text').value = 'edited notes';
  element('#notes-text').oninput();
  assert.equal(run('notesDirty'), true);
  let prevented = false;
  const event = {preventDefault: () => {prevented = true;}};
  listeners.beforeunload(event);
  assert.equal(prevented, true);
  assert.equal(event.returnValue, '');
  const count = calls.length;
  await run('loadNotes()');
  assert.equal(calls.length, count, 'cancelling reload must preserve unsaved edits');
  assert.equal(element('#notes-text').value, 'edited notes');

  reply = response('saved', '"4"');
  await element('#notes-save').onclick();
  assert.equal(calls.at(-1).options.headers['If-Match'], '"3"');
  assert.equal(calls.at(-1).options.body, 'edited notes');
  assert.equal(run('notesEtag'), '"4"');
  assert.equal(run('notesDirty'), false);
  assert.match(element('#notes-state').textContent, /Saved revision/);

  element('#notes-text').value = 'keep these edits';
  element('#notes-text').oninput();
  reply = response('Notes changed in another session.', '', false);
  await element('#notes-save').onclick();
  assert.equal(element('#notes-text').value, 'keep these edits');
  assert.equal(run('notesDirty'), true);
  assert.equal(run('notesEtag'), '"4"');
  assert.match(element('#notes-state').textContent, /another session/);

  element('#notes-text').value = '\u{1f681}'.repeat(4097);
  element('#notes-text').oninput();
  const beforeOversize = calls.length;
  await element('#notes-save').onclick();
  assert.equal(calls.length, beforeOversize, 'limit is UTF-8 bytes, not JavaScript characters');

  element('#restore-file').files = [{size: 100, text: async () => '{"format":"MAVBridge-config"}'}];
  reply = response('{"valid":true,"device_name":"Example","ssid":"test","backup_ssid":"","roaming":false}');
  await element('#restore-preview').onclick();
  assert.equal(JSON.parse(calls.at(-1).options.body).apply, false);
  assert.equal(element('#restore-apply').disabled, false);
  element('#restore-file').onchange();
  assert.equal(element('#restore-apply').disabled, true, 'changing files invalidates the preview');
  assert.equal(run('restoreBackup'), null);
  const previewing = element('#restore-preview').onclick();
  element('#restore-file').files = [{size: 50, text: async () => '{}'}];
  element('#restore-file').onchange();
  await previewing;
  assert.equal(run('restoreBackup'), null, 'a file change during validation must not reuse the old preview');
  assert.equal(element('#restore-apply').disabled, true);
  run('fcState({fc_system_id:2,fc_heartbeat_age_ms:100,fc_armed:true,fc_reboot_allowed:false})');
  assert.equal(element('#fc-reboot').disabled,true);
  const rebootCalls=calls.length;
  confirm=true;
  await element('#fc-reboot').onclick();
  assert.equal(calls.length,rebootCalls,'armed guard must prevent a request');
  run('fcState({fc_system_id:2,fc_heartbeat_age_ms:100,fc_armed:false,fc_reboot_allowed:true})');
  confirm=false;
  await element('#fc-reboot').onclick();
  assert.equal(calls.length,rebootCalls,'cancel must send nothing');
  run('lock(true)');
  assert.equal(element('#fc-reboot').disabled,true);
  await element('#fc-reboot').onclick();
  assert.equal(calls.length,rebootCalls);
  run('lock(false)');
  confirm=true;
  reply=response('request sent');
  await element('#fc-reboot').onclick();
  const rebootRequest=calls.find(c=>c.path==='/api/fc/reboot');
  assert.ok(rebootRequest);
  assert.equal(rebootRequest.options.method,'POST');
  assert.equal(JSON.parse(rebootRequest.options.body).system_id,2);
  assert.equal(element('#fc-reboot').disabled,true,'failed refresh must disable the button');
  assert.equal(run('fcAllowed'),false);
  console.log('Device UI: notes concurrency, unsaved edits, UTF-8 limits and restore preview passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
