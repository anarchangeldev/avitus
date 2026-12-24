// Data mapy jako soubor v /_astro/ (při sestavení): píše ho pages/[assets]/mapa-[hash].json.ts, čtou ho FamilyMap
// a Landscape.
// Otisk v názvu dovoluje prohlížeči soubor uložit natrvalo.
import { createHash } from 'node:crypto';

import { site } from './data.ts';
import { livesOf } from './lives.ts';
import { type MapData, storyPins } from './map.ts';
import type { StoryEvent } from './story.ts';

const sexes = new Map(site.persons.map((person) => [person.id, person.sex]));
const events: StoryEvent[] = site.events.map((event) => ({ ...event, sex: sexes.get(event.person.id ?? '') ?? 'U' }));

// Souřadnice obce jsou střed jejího území; krajina má ukázat domy. Soubor dodá složka `krajina/` projektu, smí chybět.
const files = import.meta.glob<Record<string, number[]>>('../relief/towns.json', { import: 'default', eager: true });
const known = Object.values(files)[0] ?? {};
const middle = ({ lat, lon }: { lat: number; lon: number }) => (known[`${lat.toFixed(4)},${lon.toFixed(4)}`] ?? [lat, lon]) as [number, number];

const lives = livesOf(site.persons, (lat, lon) => middle({ lat, lon }));
const pins = storyPins(site.articles).map((pin) => ({ ...pin, at: middle({ lat: pin.at[0], lon: pin.at[1] }) }));
const data: MapData = { lives, pins, places: site.places, towns: site.places.map(middle), events, lines: site.lines.map(({ id, label, color }) => ({ id, label, color })) };

export const mapJson = JSON.stringify(data);
export const mapHash = createHash('sha256').update(mapJson).digest('hex').slice(0, 12);
export const mapUrl = `/_astro/mapa-${mapHash}.json`;
