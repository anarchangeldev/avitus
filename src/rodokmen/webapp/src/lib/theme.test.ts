import assert from 'node:assert/strict';
import { test } from 'node:test';

import { themeOf, themeScript } from './theme.ts';

test('the choice wins, otherwise the device decides', () => {
  assert.equal(themeOf('knizni', true), 'knizni');
  assert.equal(themeOf('svetly', true), 'svetly');
  assert.equal(themeOf('auto', true), 'tmavy');
  assert.equal(themeOf(null, false), 'svetly');
  assert.equal(themeOf('nesmysl', false), 'svetly');
});

test('the script sets the theme at once, keeps the choice and works without storage', () => {
  for (const broken of [false, true]) {
    const root = { dataset: {} as Record<string, string> }, kept = new Map([['vzhled', 'knizni']]);
    let heard = 0;
    const storage = {
      getItem: (key: string) => { if (broken) throw new Error('zakázáno'); return kept.get(key) ?? null; },
      setItem: (key: string, value: string) => { if (broken) throw new Error('zakázáno'); kept.set(key, value); },
    };
    const page: { vzhled?: (next?: string) => string } = {};
    new Function('window', 'document', 'localStorage', 'matchMedia', 'addEventListener', themeScript)(
      page, { documentElement: root, dispatchEvent: () => heard++ }, storage, () => ({ matches: true, addEventListener() {} }), () => {});
    assert.equal(root.dataset.theme, broken ? 'tmavy' : 'knizni');
    assert.equal(page.vzhled!('svetly'), 'svetly');
    assert.equal(root.dataset.theme, 'svetly');
    assert.equal(heard, 2);
    if (!broken) assert.equal(kept.get('vzhled'), 'svetly');
  }
});
