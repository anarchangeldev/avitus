import assert from 'node:assert/strict';
import { test } from 'node:test';

import type { MapPlace } from '../generated/site-data';
import { legend, markerPosition, pinHtml, pinTitle, popupHtml, ROOT_COLOR, storyPins, tooltipText } from './map.ts';

const place: MapPlace = {
  name: '<b>Lhota</b>', lat: 49, lon: 15, years: '1850–1900',
  groups: [{
    line: 'pj-1',
    persons: [
      { id: 'os-1', name: '<img src=x onerror=a> Novák', years: '1850–1900', living: false },
      { id: null, name: 'žijící osoba', years: '', living: true },
    ],
  }],
};
const lines = [{ id: 'pj-1', label: 'Novák "z Lhoty"', color: '#EFB45F' }, { id: 'pj-2', label: 'Kolář', color: '#000000' }];

test('popup escapes everything from the data', () => {
  const html = popupHtml(place, place.groups[0]!, lines);
  assert.doesNotMatch(html, /<img|<b>Lhota/);
  assert.match(html, /&lt;img src=x onerror=a&gt; Novák/);
  assert.match(html, /Novák &quot;z Lhoty&quot;/);
  assert.doesNotMatch(tooltipText(place, place.groups[0]!, lines), /<b>/);
});

test('a person without an id has no link', () => {
  const html = popupHtml(place, place.groups[0]!, lines);
  assert.equal(html.match(/href="\/osoba\//g)!.length, 1);
  assert.match(html, /<br>žijící osoba/);
});

test('group without a line has its own name and colour, and no line link', () => {
  const group = { line: null, persons: [] };
  const html = popupHtml(place, group, lines);
  assert.match(html, /rodiče a prarodiče/);
  assert.doesNotMatch(html, /href="\/rod\//);
  assert.match(html, new RegExp(ROOT_COLOR));
});

const island = { name: 'Dvorec', lat: 50.4, lon: 14.6 };

test('stories of one place share a pin, a story without a place has none', () => {
  const pins = storyPins([
    { id: 'za-0001', title: 'Mlýn', places: [island] },
    { id: 'za-0002', title: 'Koncept', places: [] },
    { id: 'za-0003', title: 'Tvrz', places: [island, { name: 'Lhota', lat: 49, lon: 15 }] },
  ]);
  assert.deepEqual(pins.map((pin) => [pin.name, pinTitle(pin)]), [['Dvorec', '2 příběhy'], ['Lhota', 'Tvrz']]);
  assert.deepEqual(pins[0]!.at, [50.4, 14.6]);
});

test('a pin leads to its story and escapes the title', () => {
  const [pin] = storyPins([{ id: 'za-0001', title: '<i>Tvrz</i>', places: [island] }]);
  assert.match(pinHtml(pin!), /<a href="\/pribehy\/#za-0001">&lt;i&gt;Tvrz&lt;\/i&gt;<\/a>/);
});

test('the legend lists only lines that are on the map', () => {
  const places = [{ ...place, groups: [...place.groups, { line: null, persons: [] }] }];
  assert.deepEqual(legend(places, lines).map((entry) => entry.key), ['pj-1', '']);
});

test('dots of one place do not cover each other', () => {
  assert.deepEqual(markerPosition(place, 0, 1), [49, 15]);
  assert.notDeepEqual(markerPosition(place, 0, 2), markerPosition(place, 1, 2));
});
