// Html Cesty časem. Kreslí ho sestavení (výchozí cesta) i prohlížeč (jiná větev, vlastní předci), pokaždé stejně.
import type { Milestone, Slot } from '../generated/site-data';
import { escapeHtml, fold, href } from './format.ts';
import { generationOf } from './card.ts';
import {
  ancestorWord, branches, continueFrom, aliveIn, epochsBetween, isUncertain, oldestOf, pathTo, timeline,
  type Branch, type Mark, type Quote, type Stop, type Stops,
} from './journey.ts';
import { journeyMapHtml, type MapBase, type Place } from './journey-map.ts';
import { plural } from './labels.ts';

export interface Line {
  id: string;
  label: string;
  color: string;
}

/** Soubor pro prohlížeč; `known` jsou osoby, které mají v tomhle vydání kartu. */
export interface JourneyFile {
  stops: Stop[];
  slots: Slot[];
  known: string[];
}

export interface Teller {
  lines: Line[];
  /** Divák propojený s osobou: „tvůj pradědeček“. Vztahy spočítala aplikace. */
  relations: Record<string, string> | null;
  /** Jména žijících smí ukázat jen „vše“. */
  full: boolean;
  /** Kam napsat, co kdo ví; „přehled“ takovou stránku nemá a adresu nesmí obsahovat ani v kódu. */
  help: string | null;
  /** Výřez malé mapy; obrys k němu je ve stránce. */
  map: MapBase;
  /** Milníky z kalendáře dějin mezi zastaveními. */
  history: Milestone[];
}

const e = escapeHtml;
const generations = (count: number) => plural(count, ['generaci', 'generace', 'generací']);
const COLOR = '#b2bbcc'; // bez rodu

/** Kam cesta vede: k vybrané osobě a dál za ni, jinak k nejstaršímu známému. */
export function targetOf(slots: Slot[], stops: Stops, chosen: string | null): number | null {
  const slot = chosen ? slots.find((candidate) => candidate.person.id === chosen && stops.has(chosen)) : undefined;
  return slot ? continueFrom(slots, stops, slot.number) : oldestOf(slots, stops);
}

function kin(slot: Slot, stop: Stop, teller: Teller): string {
  if (teller.relations) return teller.relations[stop.id] ?? `${stop.sex === 'M' ? 'tvůj' : 'tvoje'} ${ancestorWord(slot.number, stop.sex)}`;
  return ancestorWord(slot.number, stop.sex);
}

/** „asi do roku 1751“, „před rok 1750“; bez roku nic. */
export const reachText = (mark: Mark): string => (mark.value === null ? ''
  : `${mark.prefix === 'před' ? 'před rok' : `${mark.prefix && `${mark.prefix} `}do roku`} ${mark.value}`);

const markText = (mark: Mark): string => (mark.value === null ? '' : `${mark.prefix ? `${mark.prefix} ` : ''}${mark.value}`);

const yearHtml = (mark: Mark): string => (mark.value === null
  ? '<p class="j-year is-unknown">rok neznáme</p>'
  : `<p class="j-year">${mark.prefix ? `<small>${mark.prefix}</small> ` : ''}${mark.value}</p>`);

function lifeHtml(stop: Stop): string {
  const female = stop.sex === 'F' ? 'a' : '';
  const rows = [
    stop.born && [`Narozen${female}`, stop.born.date, stop.born.place],
    stop.died && [`Zemřel${female}`, stop.died.date, stop.died.place],
    ...stop.signs.map((sign) => [sign.label, sign.text, '']),
  ].filter((row) => row !== null);
  if (!rows.length) return '<p class="j-silent">Zatím známe jen jméno. Zbytek možná čeká v některé matrice.</p>';
  return `<dl class="j-life">${rows.map(([label, first, second]) =>
    `<div><dt>${e(label!)}</dt><dd>${[first, second].filter(Boolean).map((text) => e(text!)).join('<br>')}</dd></div>`).join('')}</dl>`;
}

/** Jméno v přepisu, jak ho písař napsal; hledá se bez diakritiky, ta při porovnání nemění délku. */
function marked(cell: string, written: string): string {
  const at = written ? fold(cell).indexOf(fold(written)) : -1;
  if (at < 0 || fold(cell).length !== cell.length) return e(cell);
  const end = at + written.length;
  return `${e(cell.slice(0, at))}<mark>${e(cell.slice(at, end))}</mark>${e(cell.slice(end))}`;
}

function quoteHtml(quote: Quote): string {
  const cells = quote.cells.map((cell) => `<span>${marked(cell, quote.written)}</span>`);
  if (quote.before) cells.unshift('<span aria-hidden="true">…</span>');
  if (quote.after) cells.push('<span aria-hidden="true">…</span>');
  return `<figure class="j-quote"><blockquote>${cells.join(' ')}</blockquote>
    ${quote.czech ? `<p class="j-czech">${e(quote.czech)}</p>` : ''}
    <figcaption>Přepis ze zápisu: <a href="${href.record(quote.record)}">${e(quote.title)}</a></figcaption></figure>`;
}

function pictureHtml(stop: Stop): string {
  const picture = stop.picture;
  if (!picture) return '';
  const kind = picture.kind === 'photo' || picture.kind === 'document' ? picture.kind : 'register';
  return `<figure class="j-picture is-${kind}"><a href="${e(picture.url)}" target="_blank" rel="noopener"><img src="${e(picture.thumb ?? picture.url)}"
    alt="${e(picture.caption)}" width="${picture.width}" height="${picture.height}" loading="lazy" decoding="async"></a>
    <figcaption>${e(picture.caption)}</figcaption></figure>`;
}

function otherParentHtml(slot: Slot, slots: Slot[], stops: Stops): string {
  const other = slots.find((candidate) => candidate.number === (slot.number ^ 1));
  const stop = other?.person.id ? stops.get(other.person.id) : undefined;
  if (!other || !stop) return '';
  return `<p class="j-other"><span>${slot.number % 2 ? 'Její protějšek' : 'Jeho protějšek'}: <strong data-os="${e(stop.id)}">${e(stop.name)}</strong>${stop.years ? ` <span class="j-years">${e(stop.years)}</span>` : ''}</span>
    <a class="btn quiet" href="${href.journey(stop.id)}" data-branch="${e(stop.id)}">Jít po této větvi</a></p>`;
}

function sceneHtml(slot: Slot, stop: Stop, mark: Mark, slots: Slot[], stops: Stops, teller: Teller, before: Place[]): string {
  const color = teller.lines.find((line) => line.id === slot.line)?.color ?? COLOR;
  const uncertain = isUncertain(slot.certainty);
  return `<li class="j-scene${uncertain ? ' is-uncertain' : ''}" id="g${generationOf(slot.number)}" style="--c:${e(color)}"
      data-year="${mark.value ?? ''}" data-prefix="${mark.prefix}" data-person="${e(stop.id)}">
    ${yearHtml(mark)}
    <div class="j-body">
      <p class="j-kin">${e(kin(slot, stop, teller))}</p>
      <h2 tabindex="-1" data-os="${e(stop.id)}">${e(stop.name)}</h2>
      ${stop.trade ? `<p class="j-trade">${e(stop.trade)}</p>` : ''}
      ${uncertain ? '<p class="j-doubt">Tady si ještě nejsme jistí, že patří do naší větve. Doklad hledáme.</p>' : ''}
      ${lifeHtml(stop)}
      ${journeyMapHtml(stop.id, stop.sex === 'F', stop.places, before, teller.map)}
      ${pictureHtml(stop)}
      ${stop.quote ? quoteHtml(stop.quote) : ''}
      <p class="j-more"><a href="${href.person(stop.id)}">Všechno, co o ${stop.sex === 'F' ? 'ní' : 'něm'} víme</a></p>
      ${otherParentHtml(slot, slots, stops)}
    </div></li>`;
}

const SHOWN = 6;

/** Rozkliknutí události: kdo z předků tehdy žil. */
function aliveHtml(year: number, slots: Slot[], stops: Stops): string {
  const alive = aliveIn(year, slots, stops);
  if (!alive.length) return '';
  const more = alive.length - SHOWN;
  return `<details><summary>Kdo z předků tehdy žil</summary><ul>${alive.slice(0, SHOWN).map(({ stop, age, approx }) =>
    `<li><a href="${href.person(stop.id)}" data-os="${e(stop.id)}">${e(stop.name)}</a>, ${approx ? 'asi ' : ''}${years(age)}</li>`).join('')}${
    more > 0 ? `<li>a další, známe jich ${alive.length}</li>` : ''}</ul></details>`;
}

const years = (age: number): string => `${age} ${age === 1 ? 'rok' : age > 1 && age < 5 ? 'roky' : 'let'}`;

function gapHtml(from: Mark, to: Mark, history: Milestone[], slots: Slot[], stops: Stops): string {
  const epochs = epochsBetween(history, from.value, to.value);
  return `<li class="j-gap">${epochs.length ? `<ul>${epochs.map((epoch) =>
    `<li><b>${epoch.year}</b> ${e(epoch.text)}${aliveHtml(epoch.year, slots, stops)}</li>`).join('')}</ul>` : ''}</li>`;
}

/** Žijící generace na začátku: ve „vše“ jména, v „přehledu“ je data nemají. */
function todayHtml(living: Slot[], teller: Teller, first: string): string {
  const names = teller.full ? living.map((slot) => `<li>${e(slot.person.name)}</li>`).join('') : '';
  return `<li class="j-scene j-today" id="g0" style="--c:${COLOR}" data-year="${first}" data-prefix="">
    <p class="j-year">${first}</p>
    <div class="j-body"><h2 tabindex="-1">Dnes</h2>
      <p class="j-trade">${teller.relations ? 'Tady začínáš ty.' : 'Tady cesta začíná.'}</p>
      ${names ? `<ol class="j-living">${names}</ol>` : '<p class="j-silent">Nejbližší generace jsou mezi námi, proto je tu nejmenujeme.</p>'}
    </div></li>`;
}

export interface Told {
  html: string;
  title: string;
  target: number;
}

/** `today` je rok vydání: cesta začíná v něm. */
export function journeyHtml(slots: Slot[], stops: Stops, chosen: string | null, teller: Teller, today: number): Told | null {
  const target = targetOf(slots, stops, chosen);
  if (target === null) return null;
  const path = pathTo(slots, target);
  const met = path.flatMap((slot) => {
    const stop = slot.person.id ? stops.get(slot.person.id) : undefined;
    return stop ? [{ slot, stop }] : [];
  });
  if (!met.length) return null;
  const marks = timeline(met.map(({ stop }) => stop));
  const start: Mark = { value: today, prefix: '' };
  const scenes = met.map(({ slot, stop }, i) => gapHtml(marks[i - 1] ?? start, marks[i]!, teller.history, slots, stops) + sceneHtml(slot, stop, marks[i]!, slots, stops, teller,
    met.slice(0, i).flatMap(({ stop: { places } }) => (places.born ? [places.born] : []))));
  const last = met.at(-1)!;
  const depth = generations(generationOf(target));
  const end = marks.at(-1)!;
  const reach = reachText(end);
  const others = branches(slots, stops).filter((branch) => !path.some((slot) => slot.number === branch.number));
  const html = `<ol class="j-path">${todayHtml(path.filter((slot) => slot.person.living), teller, String(today))}${scenes.join('')}</ol>
    <section class="j-end">
      <h2 tabindex="-1">Dál zatím nevidíme</h2>
      <p><span data-os="${e(last.stop.id)}">${e(last.stop.name)}</span> je na téhle větvi poslední, koho známe. Prošli jsme ${depth}${reach && ` a došli ${reach}`}.</p>
      ${others.length ? `<h3>Zkus jinou větev</h3>${branchesHtml(others, slots, stops, teller.lines, null)}` : ''}
      <p class="j-ends"><a class="btn" href="#g0">Zpátky do dneška</a>${teller.help ? ` <a class="btn quiet" href="${e(teller.help)}">Vím něco dalšího</a>` : ''}</p>
    </section>`;
  return { html, title: `${depth} zpátky${reach && `, ${reach}`}`, target };
}

export function branchesHtml(found: Branch[], slots: Slot[], stops: Stops, lines: Line[], current: number | null): string {
  return `<ul class="j-branches">${found.map((branch) => {
    const line = lines.find((candidate) => candidate.id === branch.line);
    const stop = stops.get(slots.find((slot) => slot.number === branch.number)!.person.id!)!;
    const here = current !== null && continueFrom(slots, stops, branch.number) === current;
    return line ? `<li><a href="${href.journey(stop.id)}" data-branch="${e(stop.id)}"${here ? ' aria-current="true"' : ''} style="--c:${e(line.color)}">
      <span class="dot"></span><strong>${e(line.label)}</strong><span>${branch.year ?? stop.years}</span></a></li>` : '';
  }).join('')}</ul>`;
}

export interface Ladder {
  html: string;
  oldest: Stop;
  mark: Mark;
}

/** „Zatím nejdál jsme došli do roku 1751, ke jménu …“ Bez roku se žádný nedomýšlí. */
export function ladderText({ oldest, mark }: Ladder): string {
  const reach = reachText(mark);
  return `Zatím nejdál jsme došli ${reach && `${reach}, `}ke jménu ${oldest.name}.`;
}

/** Žebřík jmen na Úvodu: nahoře nejstarší, dole dnešek; čím blíž, tím větší písmo. */
export function ladderHtml(slots: Slot[], stops: Stops, viewer: boolean): Ladder | null {
  const target = oldestOf(slots, stops);
  if (target === null) return null;
  const met = pathTo(slots, target).flatMap((slot) => (slot.person.id && stops.get(slot.person.id)) || []);
  if (!met.length) return null;
  const marks = timeline(met);
  const rows = met.map((stop, i) => `<li style="--i:${i + 1}"><a href="${href.journey(stop.id)}"><span class="l-year">${markText(marks[i]!)}</span> <span class="l-name" data-os="${e(stop.id)}">${e(stop.name)}</span></a></li>`);
  return {
    html: `<ol class="ladder" style="--n:${met.length}" reversed>${rows.reverse().join('')}<li style="--i:0"><span class="l-year">dnes</span> <span class="l-name">${viewer ? 'ty' : 'my'}</span></li></ol>`,
    oldest: met.at(-1)!,
    mark: marks.at(-1)!,
  };
}
