import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, test } from 'node:test';

import { fullPages } from './full-pages.ts';

const folder = mkdtempSync(join(tmpdir(), 'pages-vse-'));
mkdirSync(join(folder, 'vyzkum'));
mkdirSync(join(folder, 'zapis'));
for (const file of ['pomozte.astro', 'vyzkum/index.astro', 'vyzkum/denik.astro', 'zapis/[id].astro', '_part.astro',
  'vyzkum/helper.ts']) {
  writeFileSync(join(folder, file), '');
}
after(() => rmSync(folder, { recursive: true }));

test('every page of the folder becomes a route', () => {
  assert.deepEqual(fullPages(folder).map((route) => route.pattern),
    ['/pomozte', '/vyzkum/denik', '/vyzkum', '/zapis/[id]']);
  assert.equal(fullPages(folder)[0]?.entrypoint, join(folder, 'pomozte.astro'));
});

test('a missing folder means no pages', () => {
  assert.deepEqual(fullPages(join(folder, 'nic')), []);
});
