// Ovládání mapy krajiny: prst, myš, klávesnice, cedulky obcí, karta a film.
import { AreaArrows } from '../area-arrows.ts';
import { type Area, areasOf, clipLine } from '../areas.ts';
import { certaintyLabel, href } from '../format.ts';
import { freeLabels, tiltFor } from '../flight.ts';
import { GUESS, type Life, lifeFrom } from '../lives.ts';
import { type MapData, pinTitle, ROOT_COLOR, ROOT_LABEL, type StoryPin } from '../map.ts';
import { plane } from '../relief.ts';
import { arrivals, type Move, moves, type Season, seasonOf, sentence, stories, type Story, type StoryEvent, yearsOf } from '../story.ts';
import { Landscape } from './scene.ts';

const CITIES: [string, number, number][] = [
  ['Brno', 16.61, 49.2], ['Plzeň', 13.38, 49.75], ['Ostrava', 18.29, 49.83], ['Vídeň', 16.37, 48.21], ['Bratislava', 17.11, 48.15],
  ['Budapešť', 19.04, 47.5], ['Drážďany', 13.74, 51.05], ['Vratislav', 17.03, 51.11], ['Lublaň', 14.51, 46.05], ['Krakov', 19.94, 50.06],
  ['Štýrský Hradec', 15.44, 47.07], ['Mnichov', 11.58, 48.14], ['České Budějovice', 14.47, 48.97],
];
const PAUSE = 3200; // ms na zastávce a k tomu na každou událost
const PER_EVENT = 1900;
const SEASON_NAMES: Record<Season, string> = { spring: 'jaro', summer: 'léto', autumn: 'podzim', winter: 'zima' };

const $ = <E extends HTMLElement>(root: HTMLElement, name: string) => root.querySelector<E>(`[data-ls="${name}"]`)!;

function node<K extends keyof HTMLElementTagNameMap>(tag: K, className = '', text = ''): HTMLElementTagNameMap[K] {
  const made = document.createElement(tag);
  if (className) made.className = className;
  if (text) made.textContent = text;
  return made;
}

export async function startLandscape(root: HTMLElement): Promise<void> {
  const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const [land, data] = await Promise.all([
    Landscape.open(root.querySelector('canvas')!, still),
    fetch(root.dataset.src!).then((answer) => {
      if (!answer.ok) throw new Error(String(answer.status));
      return answer.json() as Promise<MapData>;
    }),
  ]);
  new Screen(root, land, data, still);
  root.dataset.state = 'ready';
}

class Screen {
  private readonly points: [number, number][];
  private readonly areas: Area[];
  private readonly home: [number, number][]; // kde je předků nejvíc, tam se mapa otevře
  private readonly arrows: AreaArrows;
  private readonly labels: { element: HTMLElement; at: [number, number]; place: number | null; width: number }[] = [];
  private readonly found: Story[];
  private readonly allMoves: Move[];
  private story: Story | null = null;
  private stop = 0;
  private playing = false;
  private timer = 0;
  private chosen: number | null = null;
  private life: { id: string; life: Life; points: [number, number][] } | null = null;

  constructor(private readonly root: HTMLElement, private readonly land: Landscape, private readonly data: MapData, private readonly still: boolean) {
    this.points = data.towns.map(([lat, lon]) => plane(lon, lat));
    this.areas = areasOf(data.places);
    const near = this.areas.find((area) => area.places.some((index) => land.covers(...this.points[index]!)));
    if (!near) throw new Error('předci žili mimo krajinu');
    this.home = near.places.map((index) => this.points[index]!).filter((point) => land.covers(...point));
    this.arrows = new AreaArrows($(root, 'labels'), this.areas, (index) => this.toArea(index));
    this.found = stories(data.events, data.lines);
    this.allMoves = moves(data.events);
    this.makeLabels();
    this.makeFilm();
    this.bindPointer();
    this.bindKeys();
    this.bindButtons();
    land.onDraw = () => {
      this.placeLabels();
      this.placeArrows();
      $(this.root, 'busy').hidden = !land.busy;
      root.dataset.detail = land.complete ? 'full' : '';
    };
    const measure = () => this.measure();
    new ResizeObserver(measure).observe($(root, 'dock'));
    measure();
    const all = land.around(this.home);
    land.look(still ? all : { ...all, dist: all.dist * 1.5 });
    const asked = lifeFrom(data.lives, location.search);
    if (asked) this.showLife(asked.id, asked.life, asked.spot);
    else {
      this.showMoves(this.allMoves);
      if (!still) void land.fly(all);
    }
  }

  // ------------------------------------------------------------ cedulky

  private makeLabels(): void {
    const box = $(this.root, 'labels');
    for (const pin of this.data.pins) {
      const button = node('button', 'ls-pin story', pinTitle(pin));
      const at = plane(pin.at[1], pin.at[0]);
      button.type = 'button';
      button.setAttribute('aria-label', `Příběh ${pinTitle(pin)}, ${pin.name}: přiletět k místu`);
      button.addEventListener('click', () => {
        this.look(at);
        this.storyCard(pin);
      });
      box.append(button);
      this.labels.push({ element: button, at, place: null, width: 0 });
    }
    const weight = (index: number) => this.data.places[index]!.groups.reduce((sum, group) => sum + group.persons.length, 0);
    const order = this.data.places.map((_, index) => index).sort((a, b) => weight(b) - weight(a));
    for (const index of order) {
      const place = this.data.places[index]!;
      const button = node('button', 'ls-pin');
      button.type = 'button';
      button.setAttribute('aria-label', `${place.name}, ${place.years || 'rok neznáme'}: přiletět k obci`);
      const dots = node('span', 'ls-dots');
      for (const group of place.groups) dots.append(this.dot(group.line));
      button.append(dots, node('span', '', place.name));
      button.addEventListener('click', () => this.visit(index));
      box.append(button);
      this.labels.push({ element: button, at: this.points[index]!, place: index, width: 0 });
    }
    for (const [name, lon, lat] of CITIES) {
      const label = node('span', 'ls-city', name);
      label.setAttribute('aria-hidden', 'true');
      const at = plane(lon, lat);
      if (this.land.lively()) {
        label.classList.add('open');
        label.addEventListener('click', () => this.look(at));
      }
      box.append(label);
      this.labels.push({ element: label, at, place: null, width: 0 });
    }
    for (const label of this.labels) label.width = label.element.offsetWidth;
  }

  private dot(line: string | null): HTMLElement {
    const dot = node('span', 'ls-dot');
    dot.style.background = this.color(line);
    return dot;
  }

  private color = (line: string | null) => this.data.lines.find((one) => one.id === line)?.color ?? ROOT_COLOR;

  private placeLabels(): void {
    const chosen = this.chosen;
    const first = (label: { element: HTMLElement; place: number | null }) => Number(label.element.classList.contains('life')) * 2 + Number(chosen !== null && label.place === chosen);
    const sorted = chosen === null && !this.life ? this.labels : [...this.labels].sort((a, b) => first(b) - first(a));
    const spots = sorted.map((label) => this.land.spot(...label.at));
    const far = this.land.view.dist > 60;
    const told = this.story !== null || this.life !== null; // film a cesta jednoho člověka jsou o předcích
    const isStory = ({ element }: { element: HTMLElement }) => element.classList.contains('story');
    const useful = sorted.map((label, i) => spots[i]!.seen && (isStory(label) ? !told : label.element.classList.contains('ls-pin') || far));
    const free = freeLabels(sorted.map((label, i) => useful[i]
      ? { x: spots[i]!.x, y: spots[i]!.y + (isStory(label) ? 34 : label.element.classList.contains('ls-pin') ? -34 : 0), width: label.width + 6, height: 34 }
      : { x: -1e6 * (i + 1), y: 0, width: 0, height: 0 }));
    sorted.forEach((label, i) => {
      const on = useful[i]! && free[i]!;
      label.element.classList.toggle('on', on);
      label.element.classList.toggle('chosen', (label.place !== null && label.place === chosen) || label.element.classList.contains('now'));
      if (on) label.element.style.transform = `translate(${spots[i]!.x.toFixed(1)}px, ${spots[i]!.y.toFixed(1)}px) translate(-50%, ${isStory(label) ? 0 : -100}%)`;
    });
    $(this.root, 'compass').style.setProperty('--turn', `${-this.land.view.turn}rad`);
  }

  /** Šipky k předkům mimo obraz. Ve filmu a v jednom životě by rušily, tam ukážou jen zastávku, kam krajina nesahá. */
  private placeArrows(): void {
    const told = this.story !== null || this.life !== null;
    const { clientWidth, clientHeight } = this.root;
    const { offsetWidth, offsetHeight } = $(this.root, 'dock');
    const top = clientHeight - offsetHeight - 40;
    const under = offsetWidth > clientWidth * 0.7 && top > 160;
    this.arrows.place((index) => {
      const { places } = this.areas[index]!;
      if (told && !(this.chosen !== null && places.includes(this.chosen) && !this.land.covers(...this.points[this.chosen]!))) return null;
      if (places.some((place) => this.land.spot(...this.points[place]!).seen)) return null;
      const [x, y] = this.points[places[0]!]!;
      return this.land.way(x, y);
    }, { left: 14, top: 18, right: clientWidth - 70, bottom: under ? top + 20 : clientHeight - 40 }, under ? undefined : { right: offsetWidth + 24, top });
  }

  private toArea(index: number): void {
    const points = this.areas[index]!.places.map((place) => this.points[place]!);
    const inside = points.filter((point) => this.land.covers(...point));
    if (!inside.length) return this.elsewhere(this.areas[index]!.places.map((place) => this.data.towns[place]!));
    this.endFilm();
    this.endLife();
    this.choose(null);
    this.show('');
    void this.land.fly(this.land.around(inside));
  }

  /** Místo za okrajem krajiny ukáže obyčejná mapa pod ní. */
  private elsewhere(points: [number, number][]): void {
    this.touched();
    document.dispatchEvent(new CustomEvent('landscape-elsewhere', { detail: points }));
  }

  private measure(): void {
    const dock = $(this.root, 'dock');
    const under = dock.offsetWidth > this.root.offsetWidth * 0.7;
    this.land.setInset(under ? dock.offsetHeight : 0, under || ['', 'intro'].includes(this.root.dataset.shows ?? '') ? 0 : dock.offsetWidth + 20);
  }

  // ------------------------------------------------------------ obec

  visit(index: number): void {
    if (!this.land.covers(...this.points[index]!)) return this.elsewhere([this.data.towns[index]!]);
    this.endFilm();
    this.endLife();
    this.showPlace(index);
    void this.arrive(index).then((there) => there && this.land.drift(true));
  }

  /** Místo mimo obce předků: jen se podívat. */
  private look([x, y]: [number, number]): void {
    this.endFilm();
    this.endLife();
    this.choose(null);
    this.show('');
    const dist = 3;
    void this.land.fly({ x, y, dist, tilt: tiltFor(dist), turn: 0.3 });
  }

  private storyCard({ name, stories: told }: StoryPin): void {
    const title = node('h2', '', name);
    title.tabIndex = -1;
    const list = node('ul');
    for (const { id, title: called } of told) {
      const link = node('a', '', called);
      link.href = href.article(id);
      const item = node('li', '', 'Příběh: ');
      item.append(link);
      list.append(item);
    }
    $(this.root, 'card-body').replaceChildren(title, list);
    this.show('card');
    title.focus({ preventScroll: true });
  }

  // ------------------------------------------------------------ jeden život

  /** Místa jednoho člověka: odkaz z jeho karty. Čáry jdou v pořadí faktů, kudy se šlo, nikdo neví. */
  private showLife(id: string, life: Life, at: number | null): void {
    const points = life.spots.map(({ at: [lat, lon] }) => plane(lon, lat));
    this.life = { id, life, points };
    const box = $(this.root, 'labels');
    life.spots.forEach((spot, index) => {
      const pin = node('button', 'ls-pin life');
      pin.type = 'button';
      pin.dataset.spot = String(index);
      pin.setAttribute('aria-label', `${spot.place}: přiletět`);
      pin.append(this.dot(life.line), node('span', '', spot.place));
      pin.addEventListener('click', () => this.toSpot(index));
      box.append(pin);
      this.labels.push({ element: pin, at: points[index]!, place: null, width: pin.offsetWidth });
    });
    const color = this.color(life.line);
    this.setArcs(points.slice(1).map((to, i) => ({ key: `${id}-${i}`, from: points[i]!, to, color })));
    this.lifeCard(id, life);
    if (at !== null || points.length === 1) this.toSpot(at ?? 0);
    else {
      const inside = points.filter((point) => this.land.covers(...point));
      void this.land.fly(this.land.around(inside.length ? inside : this.home));
    }
  }

  private lifeCard(id: string, life: Life): void {
    const body = $(this.root, 'card-body');
    const title = node('h2');
    title.tabIndex = -1;
    title.append(this.person({ id, name: life.name, years: life.years, living: false }));
    const list = node('ul', 'ls-life');
    life.spots.forEach((spot, index) => {
      const item = node('li');
      const go = node('button', '', spot.place);
      go.type = 'button';
      go.dataset.spot = String(index);
      go.addEventListener('click', () => this.toSpot(index));
      item.append(go, node('span', 'ls-soft', (spot.guess ? 'odhad, ' : '') + spot.events.map(({ label, date }) => [label, date].filter(Boolean).join(' ')).join(', ')));
      list.append(item);
    });
    body.replaceChildren(title, node('p', 'ls-years', life.years), list);
    if (life.spots.some((spot) => !spot.exact)) body.append(node('p', 'ls-soft', 'Špendlík je střed obce, přesné místo zatím neznáme.'));
    if (life.spots.some((spot) => spot.guess)) body.append(node('p', 'ls-soft', GUESS));
    this.show('card');
    body.scrollTop = 0;
    title.focus({ preventScroll: true });
  }

  private toSpot(index: number): void {
    const [x, y] = this.life!.points[index]!;
    if (!this.land.covers(x, y)) return this.elsewhere([this.life!.life.spots[index]!.at]);
    const dist = this.land.distanceTo(x, y) * (this.life!.life.spots[index]!.exact ? 0.5 : 1);
    this.chosen = null;
    this.root.querySelectorAll<HTMLElement>('[data-spot]').forEach((one) => one.classList.toggle('now', one.dataset.spot === String(index)));
    const life = this.life;
    void this.land.fly({ x, y, dist, tilt: tiltFor(dist), turn: 0.3 }).then(() => {
      if (this.life === life) this.land.drift(true);
    });
  }

  private endLife(): void {
    if (!this.life) return;
    this.life = null;
    for (let i = this.labels.length - 1; i >= 0; i--) {
      const { element } = this.labels[i]!;
      if (!element.classList.contains('life')) continue;
      element.remove();
      this.labels.splice(i, 1);
    }
    this.showMoves(this.allMoves);
    history.replaceState(null, '', location.pathname);
  }

  private async arrive(index: number): Promise<boolean> {
    const [x, y] = this.points[index]!;
    if (!this.land.covers(x, y)) { // film: krajina tam nesahá, směr ukáže šipka
      this.choose(index);
      await this.land.fly(this.land.around(this.home));
      return this.chosen === index;
    }
    const dist = this.land.distanceTo(x, y);
    const same = this.chosen === index && Math.hypot(this.land.view.x - x, this.land.view.y - y) < 1 && this.land.view.dist < dist * 1.6;
    this.choose(index);
    if (!same) await this.land.fly({ x, y, dist, tilt: tiltFor(dist), turn: ((index * 0.7) % 1.2) - 0.6 });
    return this.chosen === index;
  }

  private choose(index: number | null): void {
    this.chosen = index;
    this.land.draw();
  }

  private showPlace(index: number): void {
    const place = this.data.places[index]!;
    const body = $(this.root, 'card-body');
    const title = node('h2', '', place.name);
    title.tabIndex = -1;
    body.replaceChildren(title, node('p', 'ls-years', place.years || 'rok neznáme'));
    for (const group of place.groups) {
      const line = this.data.lines.find((one) => one.id === group.line);
      const head = node('h3');
      head.append(this.dot(group.line));
      if (line) {
        const link = node('a', '', line.label);
        link.href = href.line(line.id);
        head.append(link);
      } else head.append(ROOT_LABEL);
      const list = node('ul');
      for (const person of group.persons) {
        const item = node('li');
        item.append(this.person(person));
        if (person.years) item.append(' ', node('span', 'ls-soft', person.years));
        list.append(item);
      }
      body.append(head, list);
    }
    this.show('card');
    body.scrollTop = 0;
    title.focus({ preventScroll: true });
  }

  private person({ id, name }: StoryEvent['person']): Node {
    if (id === null) return document.createTextNode(name);
    const link = node('a', '', name);
    link.href = href.person(id);
    return link;
  }

  private show(what: 'intro' | 'card' | 'film' | ''): void {
    for (const name of ['intro', 'card', 'film']) $(this.root, name).hidden = name !== what;
    $(this.root, 'bar').hidden = what === 'intro' || what === 'film';
    this.root.dataset.shows = what;
    this.measure();
  }

  overview(): void {
    this.endFilm();
    this.endLife();
    this.choose(null);
    this.show('');
    this.showMoves(this.allMoves);
    void this.land.fly(this.land.around(this.home));
  }

  /** Čára za okraj krajiny skončí na okraji. */
  private setArcs(arcs: Parameters<Landscape['setArcs']>[0]): void {
    const edge = this.land.edge();
    this.land.setArcs(arcs.flatMap((arc) => {
      const part = clipLine(arc.from, arc.to, edge);
      return part ? [{ ...arc, from: part[0], to: part[1] }] : [];
    }));
  }

  private showMoves(list: Move[]): void {
    this.setArcs(list.map((move) => ({
      key: `${move.person.id}-${move.from}-${move.to}`, from: this.points[move.from]!, to: this.points[move.to]!, color: this.color(move.line),
    })));
  }

  // ------------------------------------------------------------ film

  private makeFilm(): void {
    const box = $(this.root, 'stories');
    if (!this.found.length) this.root.querySelectorAll<HTMLElement>('[data-ls-act="film"]').forEach((button) => { button.hidden = true; });
    for (const story of this.found.length > 1 ? this.found : []) {
      const button = node('button', 'ls-chip');
      button.type = 'button';
      if (story.key !== 'all') button.append(this.dot(story.key));
      button.append(story.label);
      button.dataset.story = story.key;
      button.addEventListener('click', () => this.startFilm(story));
      box.append(button);
    }
    const range = $<HTMLInputElement>(this.root, 'range');
    range.addEventListener('input', () => this.goTo(Number(range.value), false));
  }

  startFilm(story = this.found[0]): void {
    if (!story) return;
    this.endLife();
    this.story = story;
    const range = $<HTMLInputElement>(this.root, 'range');
    range.max = String(story.stops.length - 1);
    $(this.root, 'film-name').textContent = story.label;
    this.root.querySelectorAll<HTMLElement>('[data-story]').forEach((chip) => chip.classList.toggle('on', chip.dataset.story === story.key));
    this.show('film');
    this.goTo(0, !this.still);
    $(this.root, 'play').focus({ preventScroll: true });
  }

  private goTo(index: number, play: boolean): void {
    const story = this.story;
    if (!story) return;
    clearTimeout(this.timer);
    this.stop = Math.min(Math.max(index, 0), story.stops.length - 1);
    this.setPlaying(play);
    const stop = story.stops[this.stop]!;
    const range = $<HTMLInputElement>(this.root, 'range');
    range.value = String(this.stop);
    range.setAttribute('aria-valuetext', `${yearsOf(stop)}, ${stop.place}`);
    $(this.root, 'year').textContent = yearsOf(stop);
    $(this.root, 'where').textContent = stop.place;
    const list = $(this.root, 'events');
    const alone = stop.events.every((event) => event.year === stop.events[0]!.year);
    list.replaceChildren(...stop.events.map((event) => this.eventLine(event, !alone)));
    if (stop.at === null) list.append(node('li', 'ls-soft', 'Kde přesně to je, na mapě zatím nemáme.'));
    list.style.animation = 'none';
    void list.offsetWidth; // rozběhnout animaci řádků znovu
    list.style.animation = '';
    const told = arrivals(story.stops.slice(0, this.stop + 1));
    const season = seasonOf(stop);
    this.land.setSeason(season);
    $(this.root, 'season').textContent = season ? SEASON_NAMES[season] : '';
    this.showMoves(this.allMoves.filter((move) => told.has(`${move.person.id}-${move.to}`) && (story.key === 'all' || move.line === story.key)));
    const shown = this.stop;
    const arrived = stop.at === null
      ? (this.choose(null), this.land.fly(this.land.around(this.home)).then(() => true))
      : this.arrive(stop.at);
    void arrived.then(() => {
      if (this.story !== story || this.stop !== shown) return;
      this.land.drift(true);
      if (this.playing) this.timer = window.setTimeout(() => this.next(), PAUSE + PER_EVENT * stop.events.length);
    });
  }

  private eventLine(event: StoryEvent, withYear: boolean): HTMLElement {
    const line = node('li');
    line.append(this.dot(event.line), ...(withYear ? [node('b', '', event.year === null ? '?' : String(event.year)), ' '] : []), this.person(event.person),
      ...(event.partner ? [' a ', this.person(event.partner.person)] : []), ` ${sentence(event)}`);
    if (event.certainty !== 'documented') line.append(' ', node('span', 'ls-soft', `(${certaintyLabel(event.certainty)})`));
    return line;
  }

  private next(): void {
    if (!this.story) return;
    if (this.stop + 1 < this.story.stops.length) this.goTo(this.stop + 1, true);
    else {
      this.setPlaying(false);
      this.choose(null);
      void this.land.fly(this.land.around(this.home));
    }
  }

  private toggle(): void {
    if (!this.story) return;
    const atEnd = this.stop === this.story.stops.length - 1;
    if (this.playing) {
      clearTimeout(this.timer);
      this.setPlaying(false);
    } else this.goTo(atEnd ? 0 : this.stop, true);
  }

  private setPlaying(on: boolean): void {
    this.playing = on;
    const button = $(this.root, 'play');
    button.setAttribute('aria-label', on ? 'Zastavit' : 'Přehrát');
    button.dataset.on = String(on);
  }

  private endFilm(): void {
    clearTimeout(this.timer);
    this.playing = false;
    this.story = null;
    this.land.setSeason(null);
  }

  /** Kdo na mapu sáhne, ten ji řídí. */
  private touched(): void {
    this.land.stop();
    clearTimeout(this.timer);
    if (this.story) this.setPlaying(false);
    else if (this.root.dataset.shows === 'intro') this.show('');
  }

  // ------------------------------------------------------------ ovládání

  private bindButtons(): void {
    const does: Record<string, () => void> = {
      film: () => this.startFilm(), look: () => this.show(''), all: () => this.overview(), close: () => { this.endFilm(); this.endLife(); this.choose(null); this.show(''); },
      in: () => this.nudge(0.55), out: () => this.nudge(1.8), north: () => void this.land.fly({ ...this.land.view, turn: 0, tilt: tiltFor(this.land.view.dist) }),
      play: () => this.toggle(), back: () => this.goTo(this.stop - 1, false), next: () => this.goTo(this.stop + 1, false),
    };
    this.root.addEventListener('click', (event) => {
      const button = (event.target as Element).closest<HTMLElement>('[data-ls-act]');
      if (button) does[button.dataset.lsAct!]?.();
    });
    document.querySelectorAll<HTMLElement>('[data-ls-visit]').forEach((button) => {
      const index = Number(button.dataset.lsVisit);
      button.hidden = false;
      if (!this.land.covers(...this.points[index]!)) {
        button.textContent = 'Ukázat na mapě';
        button.setAttribute('aria-label', `Ukázat ${this.data.places[index]!.name} na mapě`);
        button.addEventListener('click', () => this.visit(index));
        return;
      }
      button.addEventListener('click', () => {
        this.root.scrollIntoView({ behavior: this.still ? 'auto' : 'smooth', block: 'end' });
        this.visit(index);
      });
    });
  }

  private nudge(factor: number): void {
    const { view } = this.land;
    const dist = view.dist * factor;
    void this.land.fly({ ...view, dist, tilt: tiltFor(dist) });
  }

  private bindPointer(): void {
    const stage = $(this.root, 'stage');
    const fingers = new Map<number, { x: number; y: number }>();
    const place = (event: { clientX: number; clientY: number }) => {
      const box = stage.getBoundingClientRect();
      return { x: event.clientX - box.left, y: event.clientY - box.top };
    };
    stage.addEventListener('pointerdown', (event) => {
      this.touched();
      stage.setPointerCapture(event.pointerId);
      fingers.set(event.pointerId, place(event));
    });
    stage.addEventListener('pointermove', (event) => {
      const before = fingers.get(event.pointerId);
      if (!before) return;
      const now = place(event);
      const other = [...fingers].find(([id]) => id !== event.pointerId)?.[1];
      fingers.set(event.pointerId, now);
      const [dx, dy] = [now.x - before.x, now.y - before.y];
      if (other) {
        // dva prsty: roztažení, otočení a společný posun nahoru a dolů = náklon
        const [was, is] = [Math.hypot(before.x - other.x, before.y - other.y), Math.hypot(now.x - other.x, now.y - other.y)];
        if (was > 10 && is > 10) this.land.zoom(was / is, { x: (now.x + other.x) / 2, y: (now.y + other.y) / 2 });
        const turn = Math.atan2(now.y - other.y, now.x - other.x) - Math.atan2(before.y - other.y, before.x - other.x);
        this.land.spin(-Math.atan2(Math.sin(turn), Math.cos(turn)), -dy * 0.0022);
      } else if (event.buttons & 2 || event.shiftKey || event.ctrlKey) this.land.spin(dx * 0.006, -dy * 0.004);
      else this.land.pan(dx, dy);
    });
    for (const name of ['pointerup', 'pointercancel'] as const) stage.addEventListener(name, (event) => fingers.delete(event.pointerId));
    stage.addEventListener('contextmenu', (event) => event.preventDefault());
    stage.addEventListener('wheel', (event) => {
      event.preventDefault();
      this.touched();
      const lines = event.deltaMode === 1 ? 30 : 1;
      this.land.zoom(Math.exp(Math.min(Math.max(event.deltaY * lines, -120), 120) * (event.ctrlKey ? 0.01 : 0.0022)), place(event));
    }, { passive: false });
    stage.addEventListener('dblclick', () => this.nudge(0.45));
  }

  private bindKeys(): void {
    $(this.root, 'stage').addEventListener('keydown', (event) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const [step, turn] = [70, 0.12];
      const keys: Record<string, () => void> = {
        ArrowLeft: () => (event.shiftKey ? this.land.spin(-turn, 0) : this.land.pan(step, 0)),
        ArrowRight: () => (event.shiftKey ? this.land.spin(turn, 0) : this.land.pan(-step, 0)),
        ArrowUp: () => (event.shiftKey ? this.land.spin(0, turn) : this.land.pan(0, step)),
        ArrowDown: () => (event.shiftKey ? this.land.spin(0, -turn) : this.land.pan(0, -step)),
        '+': () => this.land.zoom(0.75), '=': () => this.land.zoom(0.75), '-': () => this.land.zoom(1.33), Home: () => this.overview(),
      };
      const act = keys[event.key];
      if (!act) return;
      event.preventDefault();
      this.touched();
      act();
    });
    this.root.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || !['card', 'film'].includes(this.root.dataset.shows ?? '')) return;
      this.endFilm();
      this.endLife();
      this.land.stop();
      this.choose(null);
      this.show('');
      $(this.root, 'stage').focus({ preventScroll: true });
    });
  }
}
