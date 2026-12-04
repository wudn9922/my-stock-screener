"""Run the Apps Script forwarder under Node with in-memory synthetic Gmail and HTTP objects."""
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class StatementForwarderTests(unittest.TestCase):
    def test_one_unreadable_attachment_does_not_block_the_other_broker(self):
        script = r"""
const assert = require('node:assert/strict'), vm = require('node:vm'), fs = require('node:fs');
const accepted = [], labels = [], logs = [], secret = 'x'.repeat(32);
const thread = (id, domain, broken) => ({ addLabel() {labels.push(id)}, getMessages: () => [{
  getId: () => id, getFrom: () => 'reports@' + domain, getDate: () => new Date('2026-12-01T00:00:00Z'),
  getAttachments: () => [{getName: () => 'statement.pdf', getContentType: () => 'application/pdf',
    getBytes() { if (broken === 'read') throw new Error('SIMULATED_PRIVATE_ATTACHMENT_EXCEPTION'); return [1,2]; }}],
}]});
for (const [first, second, fault] of [['cathaysec.com.tw','sinopac.com','read'], ['sinopac.com','cathaysec.com.tw','transport']]) {
  const order = [first, second];
  const context = {
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => ({STATEMENT_URL:'https://example.run.app',
      STATEMENT_SECRET:secret})[k] || '' }) },
    GmailApp: {getUserLabelByName: () => 'label', search: () => [thread('bad',order[0],fault),thread('good',order[1],false)]},
    Utilities: {base64Encode: () => 'AAAA'}, console: {log: m => logs.push(m)},
    UrlFetchApp: {fetch(url,opt) {
      if (url.endsWith('/senders')) return { getContentText: () => JSON.stringify({senders:order}) };
      const body = JSON.parse(opt.payload);
      if (body.messageId === 'bad:0' && fault === 'transport') throw new Error('SIMULATED_PRIVATE_ATTACHMENT_EXCEPTION');
      accepted.push(body.messageId);
      return { getResponseCode: () => 200, getContentText: () => JSON.stringify({code:'ok',done:true}) };
    }},
  };
  vm.runInNewContext(fs.readFileSync('statement_sync/apps_script/Code.gs','utf8'), context);
  assert.throws(() => context.syncStatements(), /保留待下次排程重試/);
}
assert.deepEqual(accepted,['good:0','good:0']); assert.deepEqual(labels,['good','good']);
assert(!logs.join().includes('SIMULATED_PRIVATE_ATTACHMENT_EXCEPTION'));
"""
        subprocess.run(["node", "-e", script], cwd=ROOT, check=True, capture_output=True, text=True)
