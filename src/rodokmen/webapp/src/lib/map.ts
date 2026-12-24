// Obsah mapy: co ukáže kulička jedné obce a jednoho rodu. Jména jsou z dat (i z importu), do HTML jen escapovaná.
import type { ArticlePage, MapGroup, MapPlace } from '../generated/site-data';
import { escapeHtml, href } from './format.ts';
import type { Life } from './lives.ts';
import { plural } from './labels.ts';
import type { StoryEvent } from './story.ts';

export interface MapLine {
  id: string;
  label: string;
  color: string;
}

/** Místo, kde se odehrává příběh. Do filmu ani do cest předků nepatří. */
export interface StoryPin {
  name: string;
  at: [lat: number, lon: number];
  stories: { id: string; title: string }[];
}

export interface MapData {
  places: MapPlace[];
  towns: [lat: number, lon: number][]; // kde ve které obci stojí domy, v pořadí places
  events: StoryEvent[];
  lines: MapLine[];
  pins: StoryPin[];
  lives: Record<string, Life>; // kde žil kdo, i mimo předky
}

export const ROOT_COLOR = '#8a6d52';
export const ROOT_LABEL = 'rodiče a prarodiče';

const lineOf = (group: MapGroup, lines: MapLine[]) => lines.find((line) => line.id === group.line);

export function popupHtml(place: MapPlace, group: MapGroup, lines: MapLine[]): string {
  const line = lineOf(group, lines);
  const head = line ? `<a href="${escapeHtml(href.line(line.id))}">${escapeHtml(line.label)}</a>` : ROOT_LABEL;
  const persons = group.persons.map((person) => {
    const name = person.id === null ? escapeHtml(person.name)
      : `<a href="${escapeHtml(href.person(person.id))}">${escapeHtml(person.name)}</a>`;
    return person.years ? `${name} <span class="y">${escapeHtml(person.years)}</span>` : name;
  });
  return `<strong>${escapeHtml(place.name)}</strong>`
    + (place.years ? ` <span class="y">${escapeHtml(place.years)}</span>` : '')
    + `<br><span class="pl" style="--c:${escapeHtml(line?.color ?? ROOT_COLOR)}">${head}</span><br>${persons.join('<br>')}`;
}

/** Jeden špendlík na místo, i když se tam odehrává víc příběhů. */
export function storyPins(articles: Pick<ArticlePage, 'id' | 'title' | 'places'>[]): StoryPin[] {
  const pins = new Map<string, StoryPin>();
  for (const { id, title, places } of articles) {
    for (const { name, lat, lon } of places) {
      const key = `${name}|${lat}|${lon}`;
      const pin = pins.get(key) ?? { name, at: [lat, lon], stories: [] };
      pin.stories.push({ id, title });
      pins.set(key, pin);
    }
  }
  return [...pins.values()];
}

export const pinTitle = ({ stories }: StoryPin) => (stories.length === 1 ? stories[0]!.title : plural(stories.length, ['příběh', 'příběhy', 'příběhů']));

export function pinHtml(pin: StoryPin): string {
  const links = pin.stories.map(({ id, title }) => `<a href="${escapeHtml(href.article(id))}">${escapeHtml(title)}</a>`);
  return `<strong>${escapeHtml(pin.name)}</strong><br>Příběh: ${links.join('<br>')}`;
}

/** Leaflet bere popisek jako HTML. */
export function tooltipText(place: MapPlace, group: MapGroup, lines: MapLine[]): string {
  const label = lineOf(group, lines)?.label ?? ROOT_LABEL;
  return escapeHtml(`${place.name} · ${label}${group.persons.length ? ` (${group.persons.length})` : ''}`);
}

/** Rody na mapě v pořadí dat; prázdný klíč = skupina bez rodu, ta je poslední. */
export function legend(places: MapPlace[], lines: MapLine[]): { key: string; label: string; color: string }[] {
  const used = new Set(places.flatMap((place) => place.groups.map((group) => group.line)));
  return [
    ...lines.filter((line) => used.has(line.id)).map(({ id, label, color }) => ({ key: id, label, color })),
    ...(used.has(null) ? [{ key: '', label: ROOT_LABEL, color: ROOT_COLOR }] : []),
  ];
}

/** Víc rodů v jedné obci se rozestoupí do kroužku. */
export function markerPosition(place: MapPlace, index: number, count: number): [number, number] {
  const angle = (2 * Math.PI * index) / Math.max(count, 1);
  const distance = count > 1 ? 0.006 : 0;
  return [
    place.lat + distance * Math.cos(angle),
    place.lon + (distance * Math.sin(angle)) / Math.cos((place.lat * Math.PI) / 180),
  ];
}
