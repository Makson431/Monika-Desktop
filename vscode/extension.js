'use strict';

const vscode = require('vscode');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const {generate, formatFragment, MODEL} = require('./generation');

const SCHEME = 'monika-preview';
const drafts = new Map();
const running = new Set();

function fresh(draft) {
  return !draft.doc.isClosed && draft.doc.version === draft.version;
}

async function closePreview(uri) {
  const key = uri.toString();
  drafts.delete(key);
  const tabs = vscode.window.tabGroups.all.flatMap(group => group.tabs).filter(tab =>
    tab.input instanceof vscode.TabInputTextDiff && tab.input.modified.toString() === key);
  if (tabs.length) await vscode.window.tabGroups.close(tabs, true);
}

function activePreview(uri) {
  if (uri?.scheme === SCHEME) return uri;
  const tab = vscode.window.tabGroups.activeTabGroup.activeTab;
  if (tab?.input instanceof vscode.TabInputTextDiff && tab.input.modified.scheme === SCHEME)
    return tab.input.modified;
}

async function finish(apply, target) {
  const uri = activePreview(target);
  const draft = uri && drafts.get(uri.toString());
  if (!draft || draft.applying) return;
  if (!apply) return closePreview(uri);
  draft.applying = true;
  try {
    if (fresh(draft)) {
      const editor = await vscode.window.showTextDocument(draft.doc, {viewColumn: draft.column, preview: false});
      if (fresh(draft) && editor.document === draft.doc &&
          await editor.edit(builder => builder.replace(draft.range, draft.fragment))) {
        await closePreview(uri);
        return;
      }
    }
    await closePreview(uri);
    vscode.window.showWarningMessage('Исходный документ изменился. Правка отклонена. Повтори запрос для актуальной версии.');
  } finally {
    draft.applying = false;
  }
}

async function write(rewrite, mode) {
  const editor = vscode.window.activeTextEditor;
  if (!editor || editor.selections.length !== 1 || editor.selection.isEmpty === rewrite ||
      !['file', 'untitled'].includes(editor.document.uri.scheme)) {
    vscode.window.showWarningMessage(rewrite
      ? 'Выдели один фрагмент кода в обычном файле.' : 'Поставь курсор в место вставки без выделения.');
    return;
  }
  if (running.size) {
    vscode.window.showInformationMessage('Запрос уже выполняется. Дождись ответа или отмени его в уведомлении.');
    return;
  }
  const doc = editor.document;
  if (mode === 'tests' && doc.languageId !== 'python')
    return vscode.window.showWarningMessage('Выдели фрагмент Python для создания unittest.');
  const range = editor.selection;
  const draft = {doc, version: doc.version, range, column: editor.viewColumn};
  const original = doc.getText(range);
  const prefix = doc.lineAt(range.start).text.slice(0, range.start.character);
  const diagnostics = mode === 'explain' ? vscode.languages.getDiagnostics(doc.uri)
    .filter(d => d.range.intersection(range)?.isEmpty === false)
    .slice(0, 6).map(d => ({line: d.range.start.line + 1, message: d.message.slice(0, 300)})) : [];
  const task = mode ? await vscode.window.showInputBox({
    title: mode === 'tests' ? 'Моника  ·  Составить unittest' : 'Моника  ·  Объяснить выделение',
    prompt: 'Локальная Ollama получит выделение' + (diagnostics.length ? ' и диагностику этих строк.' : '.') +
      ' Результат откроется без сохранения.',
    value: mode === 'tests' ? 'Проверь обычные и граничные случаи.' : 'Объясни код, возможную ошибку и её исправление.',
    validateInput: value => (value.trim() && value.length <= 5000) ? undefined : 'Задание до 5 000 символов.'
  }) : await vscode.window.showInputBox({
    title: rewrite ? 'Моника  ·  Изменить выделение' : 'Моника  ·  Написать код',
    prompt: rewrite ? 'Локальная Ollama получит задачу и выделенный фрагмент.' :
      'Локальная Ollama получит задачу и название языка.',
    placeHolder: rewrite ? 'Добавь обработку пустого ввода' : 'Функция, которая подсчитывает слова в тексте',
    validateInput: value => (value.trim() && value.length <= 5000) ? undefined : 'Опиши задачу в пределах 5 000 символов.'
  });
  if (!task?.trim() || running.size) return;
  if (!fresh(draft)) return vscode.window.showWarningMessage('Документ изменился. Повтори запрос.');
  const controller = new AbortController();
  running.add(controller);
  try {
    const code = await vscode.window.withProgress({
      location: vscode.ProgressLocation.Notification, title: 'Моника  ·  ' + MODEL,
      cancellable: true
    }, async (_, token) => {
      const stop = token.onCancellationRequested(() => controller.abort());
      const timer = setTimeout(() => controller.abort('timeout'), 180000);
      try {
        const input = {language: doc.languageId, original, task: task.trim()};
        if (mode) input.mode = mode;
        if (diagnostics.length) input.diagnostics = diagnostics;
        return await generate(input, controller.signal);
      } finally {
        clearTimeout(timer);
        stop.dispose();
      }
    });
    if (controller.signal.aborted) return;
    if (!fresh(draft)) return vscode.window.showWarningMessage('Документ изменился во время генерации. Повтори запрос.');
    if (mode) {
      const result = await vscode.workspace.openTextDocument({
        language: mode === 'tests' ? 'python' : 'plaintext', content: code
      });
      await vscode.window.showTextDocument(result, {viewColumn: vscode.ViewColumn.Beside, preview: false});
      return result.uri;
    }
    draft.fragment = formatFragment(code, original, prefix, doc.eol === vscode.EndOfLine.CRLF ? '\r\n' : '\n');
    if (draft.fragment === original) return vscode.window.showInformationMessage('Этот фрагмент уже совпадает с ответом.');
    const text = doc.getText();
    draft.text = text.slice(0, doc.offsetAt(range.start)) + draft.fragment + text.slice(doc.offsetAt(range.end));
    const uri = vscode.Uri.from({scheme: SCHEME, path: '/' + randomUUID() + '/' + path.basename(doc.fileName)});
    drafts.set(uri.toString(), draft);
    try {
      await vscode.commands.executeCommand('vscode.diff', doc.uri, uri, 'Моника  ·  ' + path.basename(doc.fileName),
        {preview: false, viewColumn: vscode.ViewColumn.Beside});
    } catch (error) {
      drafts.delete(uri.toString());
      throw error;
    }
    // Кнопки в заголовке сравнения остаются доступны после закрытия уведомления.
    void vscode.window.showInformationMessage('Применить предложенный фрагмент?', 'Применить', 'Отклонить')
      .then(choice => choice && finish(choice === 'Применить', uri)).catch(report);
    return uri;
  } catch (error) {
    if (!controller.signal.aborted) throw error;
    if (controller.signal.reason === 'timeout') throw new Error('Ollama не успела ответить за три минуты.');
  } finally {
    running.delete(controller);
  }
}

function report(error) {
  vscode.window.showErrorMessage('Моника · ' + (error.message || 'Не удалось подготовить правку.'));
}

function activate(context) {
  const command = (name, action) => vscode.commands.registerCommand('monika.' + name,
    (...args) => action(...args).catch(report));
  context.subscriptions.push(
    vscode.workspace.registerTextDocumentContentProvider(SCHEME, {
      provideTextDocumentContent: uri => drafts.get(uri.toString())?.text
    }),
    vscode.workspace.onDidCloseTextDocument(doc => {
      if (doc.uri.scheme === SCHEME) drafts.delete(doc.uri.toString());
    }),
    command('write', () => write(false)),
    command('rewrite', () => write(true)),
    command('explain', () => write(true, 'explain')),
    command('tests', () => write(true, 'tests')),
    command('apply', uri => finish(true, uri)),
    command('discard', uri => finish(false, uri))
  );
}

function deactivate() {
  for (const controller of running) controller.abort();
  drafts.clear();
}
module.exports = {activate, deactivate};
