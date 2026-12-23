import assert from 'node:assert/strict';
import { test } from 'node:test';

import { certaintyClass, certaintyLabel, escapeHtml, fold, href } from './format.ts';

test('text from the data is escaped for html', () => {
  assert.equal(escapeHtml(`<a href="x">&'</a>`), '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
});

test('folding drops diacritics and case', () => {
  assert.equal(fold('Nováková Žofie'), 'novakova zofie');
});

test('every certainty has a czech label and a class of the stylesheet', () => {
  const all = ['documented', 'probable', 'family', 'foreign_tree', 'disputed', 'disproved'] as const;
  assert.deepEqual(all.map(certaintyLabel),
    ['doloženo', 'pravděpodobné', 'z rodiny', 'z cizího stromu', 'sporné', 'vyvrácené']);
  assert.deepEqual(all.map(certaintyClass), ['doc', 'prob', 'fam', 'mh', 'prob', 'unk']);
});

test('addresses of the pages', () => {
  assert.equal(href.person('os-0001'), '/osoba/os-0001/');
  assert.equal(href.family('vz-0001'), '/rodina/vz-0001/');
  assert.equal(href.line('pr-0001'), '/rod/pr-0001/');
  assert.equal(href.record('ci-0001'), '/zapis/ci-0001/');
  assert.equal(href.article('za-0001'), '/pribehy/#za-0001');
});
