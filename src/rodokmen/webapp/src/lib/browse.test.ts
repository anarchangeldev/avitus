import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { MentionView, PersonLink } from '../generated/site-data';
import { type BrowseData, Browser, browseUrl, entries, filterOptions, mentionAnchors, snippet, stateFrom, textOf, yearsIn } from './browse.ts';
import { contextOf, itemHtml } from './browse-view.ts';

const link = (id: string, name: string): PersonLink => ({ id, name, years: '1850–1900', living: false });
const mention = (over: Partial<MentionView>): MentionView => ({
  record: 'ci-1', name: 'Jan Novák', role: 'kmotr', date: '3. 5. 1851', place: 'Lhotka', surname: 'pj-1', surname_name: 'Novák', person: null,
  sponsor: true, about: 'sedlák', note: '', certainty: null, reason: '', reasoning: null, considered: [], ...over,
});
const data: BrowseData = {
  persons: [{ id: 'os-1', name: 'Karel Dvořák', years: '1850–1900', line: 'pj-2', certainty: 'documented', living: false },
    { id: 'os-2', name: 'Eva Malá', years: '', line: null, certainty: 'documented', living: true }],
  lines: [{ id: 'pj-2', label: 'Dvořákovi', color: '#123456' }],
  records: [{ id: 'ci-1', kind: 'birth', date: '3. 5. 1851', title: 'Křest: Karel Dvořák', source: 'zd-1', where: 's. 5', url: null, summary: '',
    original: 'Karl <b> Sohn', czech: 'Karel, syn', persons: [link('os-1', 'Karel Dvořák')], media: [], annotates: null, thumb: null }],
  mentions: [mention({}), mention({ name: 'Karl Dworzak', role: 'dítě', sponsor: false, about: '', surname: 'pj-2', surname_name: 'Dvořák',
    person: link('os-1', 'Karel Dvořák'), certainty: 'probable', reason: 'shoda <em>otce</em>',
    considered: [{ person: link('os-3', 'Karel Starý'), state: 'rejected', certainty: 'probable', reason: 'zemřel dřív', reasoning: null }] })],
  searches: [{ id: 'hl-1', goal: 'křest Jana', sources: ['zd-1'], persons: [], result: 'not_found', finding: '', next_step: '' }],
  leads: [], reasonings: [],
  sources: [{ id: 'zd-1', kind: 'parish_register', title: 'Matrika', years: '1800–1860', archive: 'Archiv', url: null, coverage: [], places: ['Lhotka'] }],
};
const all = entries(data);
const browser = new Browser(all);
const find = (address: string) => { const state = stateFrom(new URLSearchParams(address)); return Browser.shown(browser.matching(state), state); };

test('words are found without diacritics, all of them, in any order', () => {
  assert.deepEqual(find('q=DVORAK+karel&co=lide').map((entry) => entry.url), ['/osoba/os-1/']);
  assert.ok(find('q=sedlak').some((entry) => entry.type === 'record')); // z osob v zápise
  assert.equal(find('q=karel+neznamy').length, 0);
});

test('a thing is in the tabs where people look for it', () => {
  assert.deepEqual(find('co=kmotri').map((entry) => entry.name), ['Jan Novák']);
  assert.deepEqual(find('co=ztotozneni').map((entry) => entry.name), ['Karl Dworzak']);
  assert.deepEqual(filterOptions(find('co=ztotozneni'), 'ztotozneni').map(([name]) => name), ['pravděpodobné', 'zvažovaní a vyloučení']);
});

test('years cover the whole period of a source', () => {
  assert.deepEqual(yearsIn('1865–1908 a 12. 5. 1811'), [1811, 1908]);
  assert.equal(yearsIn('čp. 12'), null);
  assert.deepEqual(find('co=prameny&od=1840&do=1845').length, 1);
  assert.deepEqual(find('co=prameny&od=1861').length, 0);
});

test('a person collects everything about them', () => {
  assert.deepEqual(find('osoba=os-1').map((entry) => entry.type).sort(), ['mention', 'person', 'record']);
  assert.deepEqual(find('osoba=os-3').map((entry) => entry.type), ['mention']);
});

test('the state survives the address', () => {
  const state = stateFrom(new URLSearchParams('co=zapisy&q=nov%C3%A1k&druh=svatba&od=1700&do=1800&razeni=nove'));
  assert.deepEqual(stateFrom(new URL(browseUrl(state), 'https://x').searchParams), state);
  assert.equal(browseUrl({ tab: 'vse', query: ' ', sort: 'stare' }), '/vyzkum/databaze/');
  assert.equal(stateFrom(new URLSearchParams('co=constructor&razeni=x&od=17')).from, null);
  assert.equal(stateFrom(new URLSearchParams('co=constructor')).tab, 'vse');
});

test('a hit outside the title is shown with what is around it', () => {
  const record = all.find((entry) => entry.type === 'record')!;
  assert.equal(snippet(record, 'sohn')!.hit, 'Sohn');
  assert.equal(snippet(record, 'karel'), null);
});

test('data are written as text, the living without years', () => {
  const context = contextOf(data);
  const html = (type: string) => itemHtml(all.find((entry) => entry.type === type)!, context, '');
  assert.match(html('record'), /Karl &lt;b&gt; Sohn/);
  const living = itemHtml(all.find((entry) => entry.name === 'Eva Malá')!, context, '');
  assert.match(living, /jen jméno a příbuzenství/);
  assert.doesNotMatch(living, /v zápisech/);
});

test('people of a record have their own anchor and html becomes text', () => {
  assert.deepEqual([...mentionAnchors(data.mentions).values()], ['osoba-1', 'osoba-2']);
  assert.equal(textOf('<p>a &amp; b</p><p>c&lt;d</p>'), 'a & b c<d');
});
