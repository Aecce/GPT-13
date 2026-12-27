// Run with node tests/check-ime-diagnostic.js. This exercises the event
// predicate in the offline page with synthetic inputs. It does not run an IME.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const swift = fs.readFileSync(path.join(__dirname,
    'ReynardGPTUITests/ChineseCompositionCaretTests.swift'), 'utf8').split('// MARK: - Offline native')[0];
const script = swift.match(/<script>([\s\S]*?)<\/script>/)[1].replaceAll('__RUN__', 'fixture');
assert.doesNotMatch(swift, /\.typeText\(/, 'A missing key must not inject plain text');
assert.match(swift, /label == %@.*你好/);
assert.match(swift, /alerts\.staticTexts\[committed\]/);

function signals(events) {
    const alerts = [], later = [], listeners = {};
    const composer = {
        textContent: '', style: {}, querySelector: () => null, focus() {},
        addEventListener(type, action) { (listeners[type] ??= []).push(action); },
    };
    vm.runInNewContext(script, {
        document: {getElementById: () => composer, addEventListener() {}},
        window: {addEventListener(type, fn) { if (type === 'load') fn(); }},
        alert: message => alerts.push(message),
        setTimeout: fn => later.push(fn),
    }, {timeout: 500});
    assert.deepEqual(alerts.splice(0), ['Ready fixture']);
    for (const [type, data, text, trusted = true] of events) {
        if (text !== undefined) composer.textContent = text;
        for (const fn of listeners[type] ?? []) fn({type, data, isTrusted: trusted});
    }
    for (const fn of later) fn();
    return alerts;
}

const start = ['compositionstart', ''];
const update = ['compositionupdate', 'nihao', 'nihao'];
const end = ['compositionend', '你好'];
const input = ['input', '你好', '你好'];
const success = ['Committed fixture'];
assert.deepEqual(signals([start, update, end, input]), success);
assert.deepEqual(signals([start, update, input, end]), success);
const negatives = [
    [], [input], [start, end, input], [update, end, input], [start, update, input],
    [start, update, end], [start, ['compositionupdate', ''], end, input],
    [start, update, ['compositionend', ''], input],
    [start, update, ['compositionend', '拟好'], input],
    [start, update, end, ['input', 'nihao', 'nihao']],
    [start, update, end, input, ['input', 'x', '你好x']],
    [start, update, end, input, start],
    ...[0, 1, 2, 3].map(index => [start, update, end, input].map((e, i) =>
        i === index ? [e[0], e[1], e[2], false] : e)),
];
for (const events of negatives) assert.deepEqual(signals(events), [], JSON.stringify(events));
console.log('Offline IME diagnostic predicate: 2 positive and ' + negatives.length +
    ' negative simulations passed. No software keyboard, caret or device test.');
