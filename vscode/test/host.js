// Запускать через --extensionTestsPath в отдельном профиле VS Code без работающей Ollama.
const assert = require('node:assert/strict');
const http = require('node:http');
const {once} = require('node:events');
const vs = require('vscode');

function propose(command) {
  return vs.commands.executeCommand('monika.' + command);
}

async function run() {
  const input = vs.window.showInputBox;
  const ask = async () => 'Сделай вывод';
  vs.window.showInputBox = ask;
  assert.equal(vs.window.showInputBox, ask);
  const queries = [];
  const server = http.createServer(async (req, res) => {
    let body = '';
    req.setEncoding('utf8');
    for await (const chunk of req) body += chunk;
    queries.push(JSON.parse(body));
    res.setHeader('content-type', 'application/json');
    const mode = JSON.parse(queries.at(-1).messages[1].content).mode;
    const code = mode === 'explain' ? 'Разбор ошибки' : mode === 'tests' ? 'import unittest' : 'print(42)';
    res.end(JSON.stringify({done: true, message: {content: JSON.stringify({code})}}));
  });
  server.listen(11434, '127.0.0.1');
  await once(server, 'listening');
  try {
    const ext = vs.extensions.getExtension('makson431.monika-local-code');
    assert(ext);
    await ext.activate();
    const doc = await vs.workspace.openTextDocument({language: 'python', content: '# local only\nx = 0\n'});
    const editor = await vs.window.showTextDocument(doc);
    editor.selection = new vs.Selection(1, 0, 1, 5);
    const uri = await propose('rewrite');
    assert.equal(uri?.scheme, 'monika-preview', 'нет сравнения');
    const proposed = await vs.workspace.openTextDocument(uri);
    assert.equal(proposed.getText(), '# local only\nprint(42)\n');
    assert.equal(doc.getText(), '# local only\nx = 0\n');
    assert.equal(queries.length, 1);
    assert(!JSON.stringify(queries[0]).includes('local only'));
    await vs.commands.executeCommand('monika.apply', uri);
    assert.equal(doc.getText(), '# local only\nprint(42)\n');
    await vs.commands.executeCommand('undo');
    assert.equal(doc.getText(), '# local only\nx = 0\n');
    const active = await vs.window.showTextDocument(doc);
    active.selection = new vs.Selection(2, 0, 2, 0);
    const insert = await propose('write');
    assert.equal((await vs.workspace.openTextDocument(insert)).getText(), doc.getText() + 'print(42)');
    await vs.commands.executeCommand('monika.discard', insert);
    assert.equal(doc.getText(), '# local only\nx = 0\n');
    const next = await vs.window.showTextDocument(doc);
    next.selection = new vs.Selection(1, 0, 1, 5);
    const outdated = await propose('rewrite');
    const edit = new vs.WorkspaceEdit();
    edit.insert(doc.uri, new vs.Position(2, 0), '# my edit');
    await vs.workspace.applyEdit(edit);
    await vs.commands.executeCommand('monika.apply', outdated);
    assert.equal(doc.getText(), '# local only\nx = 0\n# my edit');
    const diagnostics = vs.languages.createDiagnosticCollection('monika-test');
    diagnostics.set(doc.uri, [
      new vs.Diagnostic(new vs.Range(1, 0, 1, 1), 'inside'),
      new vs.Diagnostic(new vs.Range(0, 0, 0, 5), 'outside')
    ]);
    for (const [command, lang, content] of [['explain', 'plaintext', 'Разбор ошибки'], ['tests', 'python', 'import unittest']]) {
      const source = await vs.window.showTextDocument(doc);
      source.selection = new vs.Selection(1, 0, 1, 5);
      const result = await propose(command);
      assert.equal(result?.scheme, 'untitled');
      const opened = await vs.workspace.openTextDocument(result);
      assert.equal(opened.getText(), content);
      assert.equal(opened.languageId, lang);
      assert.equal(doc.getText(), '# local only\nx = 0\n# my edit');
      const sent = JSON.parse(queries.at(-1).messages[1].content);
      assert.equal(sent.original, 'x = 0');
      if (command === 'explain') assert.deepEqual(sent.diagnostics, [{line: 2, message: 'inside'}]);
      else assert.equal(sent.diagnostics, undefined);
    }
    diagnostics.dispose();
    console.log('MONIKA_HOST_OK · compare, scope, apply, undo, discard, stale version, explain, tests');
  } finally {
    vs.window.showInputBox = input;
    server.close();
  }
}

module.exports = {run};
