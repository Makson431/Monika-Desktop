const {test} = require('node:test');
const assert = require('node:assert/strict');
const {generate, formatFragment} = require('../generation');
const input = {language: 'python', original: 'x = 0', task: 'Замени на один'};
const signal = new AbortController().signal;

test('Только локальный адрес, JSON и фиксированная модель', async () => {
  let sent;
  const response = await generate(input, signal, async (url, opts) => {
    sent = {url, ...opts, body: JSON.parse(opts.body)};
    return Response.json({message: {content: '{"code":"x = 1"}'}});
  });
  assert.equal(sent.url, 'http://127.0.0.1:11434/api/chat');
  assert.equal(sent.redirect, 'error');
  assert.equal(sent.signal, signal);
  assert.equal(sent.body.model, 'qwen2.5:7b');
  assert.deepEqual(JSON.parse(sent.body.messages[1].content), input);
  assert.equal(response, 'x = 1');
});

test('Отступы, CRLF и замена фрагмента внутри строки', () => {
  const block = 'if x:\n    print(x)';
  assert.equal(formatFragment(block, '    pass\r\n', '', '\r\n'), '    if x:\r\n        print(x)\r\n');
  assert.equal(formatFragment(block, '', '    ', '\n'), 'if x:\n        print(x)');
  assert.equal(formatFragment('  3 + 5\n', '0', '    x = ', '\n'), '3 + 5');
  assert.equal(formatFragment('    x\n    y', '\ta\n\tb', '', '\n'), '\tx\n\ty');
});

test('Обрезанные, пустые и неоднозначные правки отклоняются', async () => {
  for (const data of [{}, {code: ' '}, {code: 'x', command: 'n/a'}, {code: '~~~js\ncode\n~~~'}]) {
    await assert.rejects(generate(input, signal,
      async () => Response.json({message: {content: JSON.stringify(data)}})), /целый фрагмент/);
  }
  await assert.rejects(generate(input, signal, async () => Response.json({done_reason: 'length'})), /обрезан/);
  await assert.rejects(generate(input, signal, async () => new Response('', {status: 404})), /ollama pull/);
  await assert.rejects(generate({...input, original: 'x'.repeat(20000)}, signal), /20 000/);
});

test('Отдельные инструкции для разбора кода и создания тестов', async () => {
  for (const [mode, pattern] of [['explain', /разбор/], ['tests', /unittest/]]) {
    await generate({...input, mode}, signal, async (_, options) => {
      const body = JSON.parse(options.body);
      assert.match(body.messages[0].content, pattern);
      assert.doesNotMatch(body.messages[0].content, /для замены/);
      return Response.json({message: {content: '{"code":"ok"}'}});
    });
  }
});
test('Диагностика, задание и выделение фильтруются до обращения к Ollama', async () => {
  for (const data of [{task: 'api_key = "private"'}, {original: 'password="private"'},
    {diagnostics: [{message: 'bearer example'}]}]) {
    await assert.rejects(generate({...input, ...data}, signal, () => assert.fail('network')), /секрет/);
  }
});
