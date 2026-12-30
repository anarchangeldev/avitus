// Strom v prohlížeči: vykreslení knihovnou topola a ovládání. Pravidla jsou v lib/tree.ts.
import * as d3 from 'd3';
import { createChart } from 'topola/core';
import { createModelGraph } from 'topola/model';
import { createSimpleNodePlugin } from 'topola/presets';

import { alignGenerations } from './align.ts';
import { certaintyLabel, escapeHtml as esc, fold, href } from './format.ts';
import { urlFor } from './people.ts';
import {
  candidates, chosenParents, defaultState, isAlternative, optionCount, optionText, personMap, startPosition,
  stateFromParams, stateToParams, switchCandidate, topolaGraph, treeData, type TreeData, type TreeNode, type TreeState,
  uncertainPersons,
} from './tree.ts';
import { fillRelations, getPersonal } from './viewer.ts';

const STORAGE = 'rodokmen-strom';
/** Nastavení vzhledu, která si prohlížeč pamatuje; osoba a režim ne, strom začíná u diváka. */
const REMEMBERED = ['up', 'down', 'partners', 'card', 'colors', 'orient', 'layout'] as const;
const MAX = 13;

const RELATIONS: Record<TreeNode['relation'], string> = {
  root: 'výchozí osoba', ancestor: 'přímý předek', blood: 'pokrevní příbuzný', partner: 'partner příbuzného',
  partner_family: 'rodina partnera', candidate: 'možný předek (alternativa)',
};

const THEME = {
  fontFamily: 'system-ui, -apple-system, "Segoe UI", sans-serif', siblingSpacing: 16, generationSpacing: 48, margin: 40,
  linkColor: '#a8957a', linkStrokeWidth: 1.4, boxStroke: '#b8a68c', boxStrokeWidth: 1.2, cornerRadius: 7,
  textColor: '#2b2620', minWidth: 130, padding: { top: 7, right: 10, bottom: 17, left: 10 }, badgeGap: 14,
  roles: {
    name: { fontSize: 13, fontWeight: 'bold', lineHeight: 16, align: 'center' },
    details: { fontSize: 11.5, lineHeight: 14, align: 'center' },
    badge: { fontSize: 10, lineHeight: 11 },
    plus: { fontSize: 10, lineHeight: 11 },
  },
};

const CSS = `
  {scope} .person-region { cursor: pointer; }
  {scope} .v-root .background, {scope} .v-ancestor .background { fill: #e8c48f; }
  {scope} .v-blood .background { fill: #f3e2c5; }
  {scope} .v-partner .background { fill: #e3e9ef; }
  {scope} .v-partner_family .background { fill: #eeeeee; }
  {scope} .v-candidate .background { fill: #f1e3f0; }
  {scope} .o-documented .background { fill: #9fc59a; } {scope} .o-probable .background { fill: #d9e3a4; }
  {scope} .o-family .background { fill: #f3e2c5; } {scope} .o-foreign_tree .background { fill: #e9d5cf; }
  {scope} .o-disputed .background, {scope} .o-disproved .background { fill: #eeeeee; }
  {scope} .alt .background { filter: drop-shadow(3px 3px 0 #d8bd8a) drop-shadow(3px 3px 0 #c9a96e); }
  {scope} .alt .frame { stroke: #a5742c; stroke-width: 2; }
  {scope} .badge { fill: #8a4f12; font-weight: bold; cursor: pointer; }
  {scope} .plus { fill: #4f6b8a; cursor: pointer; }
  {scope} .uncertain .frame { stroke: #a0703a; stroke-width: 2; stroke-dasharray: 5 3; }
  {scope} .uncertain .background { fill-opacity: 0.55; }
  {scope} .uncertain text { font-style: italic; }
  {scope} .link.uncertain-link { stroke-dasharray: 5 4; }
  {scope} .start .frame { stroke: #3b2e22; stroke-width: 3; }
`;

/** Políčko „žijící osoba“ v „přehledu“ nemá kartu ani stránku. */
const hasPage = (id: string) => id.startsWith('os-');

function stored(): Partial<TreeState> {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE) || '{}') as Partial<Record<keyof TreeState, unknown>>;
    for (const key of ['up', 'down'] as const) if (value[key] === null) value[key] = Infinity;
    return value as Partial<TreeState>;
  } catch {
    return {};
  }
}

/** Vykreslí strom do kořene `.tree-view`; `self` je karta diváka, `onPerson` hlásí osobu, kterou strom ukazuje. */
export async function showTree(
  root: HTMLElement, self: string | null, onPerson: (id: string | null) => void,
): Promise<void> {
  const response = await fetch(root.dataset.url!);
  const file = response.ok ? await response.json() : null;
  if (!file) {
    root.querySelector('.tree-stage')!.textContent = 'Strom se nepodařilo načíst. Zkus stránku načíst znovu.';
    return;
  }
  const data: TreeData = treeData(file.tree, file.lines, self);
  const persons = personMap(data);
  const options = candidates(data);
  const personal = await getPersonal();
  const address = new URLSearchParams(location.search);
  address.delete('zobrazeni');
  let state = stateFromParams(address, data, stored());
  let chosen = chosenParents(data, state.choice);
  let uncertain = uncertainPersons(data, chosen);
  let chart: any = null;

  const find = <T extends Element = HTMLElement>(selector: string) => root.querySelector<T & HTMLElement>(selector)!;
  const form = find('.tree-settings');
  const field = (name: string) => form.querySelector<HTMLInputElement & HTMLSelectElement>(`[name="${name}"]`)!;
  const card = find('.tree-card');
  const svgElement = find('#tree-svg') as unknown as SVGSVGElement;

  field('line').innerHTML = data.lines.map((l) => `<option value="${esc(l.root)}">${esc(l.label)}</option>`).join('');
  if (!data.lines.length) field('mode').querySelector('[value="potomci"]')!.remove();
  find('#tree-names').innerHTML = data.persons.filter((p) => hasPage(p.id))
    .map((p) => `<option value="${esc(`${p.name} ${p.years}`.trim())}"></option>`).join('');

  // --- vzhled karet ---------------------------------------------------------------
  const hiddenFamily = (id: string) => persons.get(id)?.relation === 'partner'
    && data.parents.some((l) => l.child === id && persons.get(l.parent)?.relation === 'partner_family');

  function content({ personId }: any): any {
    const person = persons.get(personId);
    if (!person) return { lines: [] };
    const lines = [{ role: 'name', text: person.name }];
    if (state.card !== 'jmeno' && person.years) lines.push({ role: 'details', text: person.years });
    if (state.card === 'mista') {
      const places = [person.bornPlace && `* ${person.bornPlace}`, person.diedPlace && `† ${person.diedPlace}`]
        .filter(Boolean).join(' · ');
      if (places) lines.push({ role: 'details', text: places });
    }
    const badges = [];
    if (options.has(person.id)) {
      badges.push({ role: 'badge', position: 'right', text: `${optionText(optionCount(options.get(person.id)))} ▾` });
    }
    if (!state.partners && hiddenFamily(person.id)) badges.push({ role: 'plus', position: 'left', text: '+ rodina' });
    return { lines, badges };
  }

  function schemes() {
    const disputed = new Set([...chosen].filter(([child, parents]) => data.parents.some((l) => l.child === child
      && l.certainty === 'disputed' && (l.parent === parents.M || l.parent === parents.F))).map(([child]) => child));
    return [
      { id: 'colors', classifyPerson: ({ personId }: any) => {
        const person = persons.get(personId);
        if (!person) return undefined;
        if (state.colors === 'vztah') return `v-${person.relation}`;
        return `o-${uncertain.has(personId) ? 'disputed' : person.certainty}`;
      } },
      { id: 'alt', classifyPerson: ({ personId }: any) => (options.has(personId) ? 'alt' : undefined) },
      { id: 'uncertain', classifyPerson: ({ personId }: any) => (uncertain.has(personId) ? 'uncertain' : undefined),
        classifyLink: ({ link }: any) => {
          const child = link.childIndiId;
          return child && (disputed.has(child) || uncertain.has(child)) ? 'uncertain-link' : undefined;
        } },
      { id: 'start', classifyPerson: ({ personId, viewState }: any) =>
        (personId === viewState.startIndi ? 'start' : undefined) },
    ];
  }

  const startPerson = () => (state.mode === 'potomci' ? state.line ?? data.start.person
    : state.mode === 'pribuzni' ? data.start.person : state.id);

  function config(): any {
    const graph = createModelGraph(topolaGraph(data, state));
    const depth = (n: number) => (n === Infinity ? undefined : n);
    const base = {
      graph, nodePlugin: createSimpleNodePlugin({ model: graph, content }), schemes: schemes(), theme: THEME,
      overrideCss: CSS, animate: true, updateSvgSize: false,
      direction: state.orient === 'doprava' ? 'right' : 'down',
      onPersonClick: ({ id }: any) => openCard(id),
    };
    const down = depth(state.down);
    if (state.mode === 'potomci') {
      return { ...base, chart: 'hourglass', maxAncestorGenerations: 0, maxDescendantGenerations: down };
    }
    const both = { maxAncestorGenerations: depth(state.up), maxDescendantGenerations: down };
    if (state.mode === 'hodiny') return { ...base, chart: 'hourglass', ...both };
    const align = state.layout === 'radky' ? { adjustRelativesPositions: alignGenerations } : {};
    return { ...base, chart: 'relatives', ...align, ...both };
  }

  // --- přiblížení ---------------------------------------------------------------
  const svg = d3.select<SVGSVGElement, unknown>(svgElement);
  const zoom = d3.zoom<SVGSVGElement, unknown>().scaleExtent([0.03, 4])
    .on('zoom', (event) => d3.select('#tree-zoom').attr('transform', event.transform));
  svg.call(zoom).on('dblclick.zoom', null);

  function centerOf(id: string) {
    const element = root.querySelector<SVGGraphicsElement>(`#tree-chart [data-topola-region="person:${CSS_escape(id)}"]`);
    if (!element) return null;
    const box = element.getBBox();
    const own = element.getCTM()!, whole = (find('#tree-zoom') as unknown as SVGGraphicsElement).getCTM()!;
    return new DOMPoint(box.x + box.width / 2, box.y + box.height / 2).matrixTransform(whole.inverse().multiply(own));
  }
  const CSS_escape = (text: string) => window.CSS.escape(text);

  /** Čitelné přiblížení se středem na osobě. */
  function focusOn(id: string) {
    const point = centerOf(id);
    const { width, height } = svgElement.getBoundingClientRect();
    if (!point || !width) return fit();
    const k = width < 700 ? 1.1 : 1; // na mobilu větší, ať je jméno čitelné bez přibližování
    const bounds = (find('#tree-chart') as unknown as SVGGraphicsElement).getBBox();
    const share = state.mode === 'potomci' ? 0.15 : 0.5;
    const right = state.orient === 'doprava';
    const x = right ? startPosition(width * share, k * (point.x - bounds.x), width) : width / 2;
    const y = right ? height / 2 : startPosition(height * share, k * (point.y - bounds.y), height);
    svg.call(zoom.transform, d3.zoomIdentity.translate(x - k * point.x, y - k * point.y).scale(k));
  }

  function fit() {
    const bounds = (find('#tree-chart') as unknown as SVGGraphicsElement).getBBox();
    const { width, height } = svgElement.getBoundingClientRect();
    if (!bounds.width || !width) return;
    const k = Math.min(1.2, 0.95 * Math.min(width / bounds.width, height / bounds.height));
    svg.transition().duration(450).call(zoom.transform, d3.zoomIdentity
      .translate(width / 2 - k * (bounds.x + bounds.width / 2), height / 2 - k * (bounds.y + bounds.height / 2))
      .scale(k));
  }

  // --- vykreslení a stav ----------------------------------------------------------
  function render(center = true) {
    chosen = chosenParents(data, state.choice);
    uncertain = uncertainPersons(data, chosen);
    const settings = config();
    const start = startPerson();
    let result;
    if (!chart) {
      chart = createChart({ svg: '#tree-chart', config: settings });
      result = chart.update({ startIndi: start });
    } else {
      result = chart.setConfig(settings, { startIndi: start }, { animate: false });
    }
    result?.finished?.then(() => center && focusOn(start));
    save();
    showControls();
  }

  function save() {
    const params = stateToParams(state, data);
    params.set('zobrazeni', 'strom');
    history.replaceState(null, '', `?${params}`);
    onPerson(state.mode === 'hodiny' && state.id !== data.start.person && hasPage(state.id) ? state.id : null);
    try {
      localStorage.setItem(STORAGE, JSON.stringify(Object.fromEntries(REMEMBERED.map((key) => [key, state[key]]))));
    } catch { /* soukromý režim prohlížeče */ }
  }

  function showControls() {
    for (const name of ['mode', 'line', 'card', 'colors', 'orient', 'layout'] as const) field(name).value = state[name] ?? '';
    for (const name of ['up', 'down'] as const) {
      const value = state[name];
      field(name).value = String(value === Infinity ? MAX : value);
      form.querySelector(`output[data-for="${name}"]`)!.textContent = value === Infinity ? 'všechny' : String(value);
    }
    field('up').closest('label')!.hidden = state.mode === 'potomci';
    field('line').closest('label')!.hidden = state.mode !== 'potomci';
    field('layout').closest('label')!.hidden = state.mode !== 'pribuzni';
    field('partners').checked = state.partners;
    find('.tree-alternative').hidden = !isAlternative(data, state.choice);
    root.querySelectorAll<HTMLElement>('.tree-legend [data-colors]')
      .forEach((item) => { item.hidden = item.dataset.colors !== state.colors; });
    find('.tree-candidates').innerHTML = options.size ? '<b>Víc kandidátů na rodiče</b>' + [...options.keys()].map((id) =>
      `<div><button type="button" data-candidates="${esc(id)}">${esc(persons.get(id)?.name ?? id)} – `
      + `${optionText(optionCount(options.get(id)))}</button></div>`).join('') : '';
  }

  function change(patch: Partial<TreeState>, center = true) {
    state = { ...state, ...patch };
    render(center);
  }

  // --- karta osoby a kandidáti -----------------------------------------------------
  const close = '<button type="button" class="close" aria-label="Zavřít">✕</button>';

  /** Strom sám klávesnici neslouží, čtečka se o kartě dozví až přesunem fokusu na ni. */
  function showCard(label: string) {
    card.setAttribute('aria-label', label);
    card.hidden = false;
    card.focus({ preventScroll: true });
  }

  function openCard(id: string) {
    const person = persons.get(id);
    if (!person || !hasPage(id)) return;
    const places = [person.bornPlace && `narození: ${person.bornPlace}`, person.diedPlace && `úmrtí: ${person.diedPlace}`]
      .filter(Boolean).join(' · ');
    const facts = [RELATIONS[person.relation], certaintyLabel(person.certainty),
      uncertain.has(id) ? 'nejisté spojení' : ''].filter(Boolean).join(' · ');
    card.innerHTML = `${close}<h3>${esc(person.name)}</h3><div>${esc(person.years)}</div>
      <div><span class="chip" data-relation="${esc(id)}" hidden></span></div>
      ${places ? `<div class="note-line">${esc(places)}</div>` : ''}
      <div class="note-line">${esc(facts)}</div>
      ${options.has(id) ? `<p><button type="button" data-candidates="${esc(id)}">${optionText(optionCount(options.get(id)))} rodičů ▾</button></p>` : ''}
      <div class="actions">
        <a class="btn" href="${esc(href.person(id))}">Karta osoby</a>
        <a href="${esc(urlFor('vejir', id))}">Vějíř předků</a>
        <button type="button" data-down="${esc(id)}">Strom od ní dolů</button>
        <button type="button" data-around="${esc(id)}">Hodiny kolem ní</button>
      </div>`;
    fillRelations(card.querySelectorAll<HTMLElement>('[data-relation]'), personal, self);
    showCard(person.name);
  }

  function openCandidates(child: string) {
    const person = persons.get(child)!;
    const group = options.get(child) ?? {};
    const picked = chosen.get(child) ?? {};
    const sections = (['M', 'F'] as const).filter((sex) => group[sex]?.length).map((sex) =>
      `<h4>${sex === 'M' ? 'Otec' : 'Matka'}</h4>` + group[sex]!.map((link) => {
        const parent = persons.get(link.parent)!;
        const is = picked[sex] === link.parent;
        return `<label class="candidate${is ? ' chosen' : ''}"><input type="radio" name="k-${sex}" value="${esc(link.parent)}"
          ${is ? 'checked' : ''} data-child="${esc(child)}"> <b>${esc(parent.name)}</b> ${esc(parent.years)}
          <em>(${link.preferred ? 'hlavní' : 'alternativa'})</em>
          <div class="note-line">${esc(certaintyLabel(link.certainty))}</div></label>`;
      }).join('')).join('');
    card.innerHTML = `${close}<h3>${esc(person.name)}: kdo byli rodiče?</h3>
      <p class="note-line">Prameny se rozcházejí. Vyber, kterou možnost strom ukáže.</p>${sections}`;
    showCard(`${person.name}: kdo byli rodiče?`);
  }

  card.addEventListener('click', (event) => {
    const target = event.target as HTMLElement;
    if (target.closest('.close')) card.hidden = true;
    const down = target.closest<HTMLElement>('[data-down]')?.dataset.down;
    if (down) {
      card.hidden = true;
      // Strom dolů od kohokoli: osoba se přidá do nabídky rodů.
      if (!data.lines.some((l) => l.root === down)) {
        data.lines.push({ root: down, label: persons.get(down)!.name });
        field('line').add(new Option(persons.get(down)!.name, down));
        if (!field('mode').querySelector('[value="potomci"]')) {
          field('mode').prepend(new Option('potomky vybraného předka', 'potomci'));
        }
      }
      change({ mode: 'potomci', line: down });
    }
    const around = target.closest<HTMLElement>('[data-around]')?.dataset.around;
    if (around) { card.hidden = true; change({ mode: 'hodiny', id: around }); }
    const child = target.closest<HTMLElement>('[data-candidates]')?.dataset.candidates;
    if (child) openCandidates(child);
  });
  card.addEventListener('change', (event) => {
    const input = event.target as HTMLInputElement;
    const child = input.dataset.child;
    if (!child) return;
    // Ve stromu potomků by alternativní větev dítě (a strom pod ním) z obrazu odstranila → hodiny kolem dítěte.
    const move = state.mode === 'potomci';
    state = {
      ...state,
      choice: switchCandidate(data, state.choice, child, input.value),
      ...(move && { mode: 'hodiny' as const, id: child }),
    };
    render(move);
    openCandidates(child);
    card.querySelector<HTMLInputElement>(`[name="${input.name}"]:checked`)?.focus({ preventScroll: true });
  });

  // klepnutí na odznak „2 možnosti“ / „+ rodina“ na kartě ve stromu (před obsluhou topoly)
  svgElement.addEventListener('click', (event) => {
    const target = event.target as Element;
    const region = target.closest('[data-topola-region]')?.getAttribute('data-topola-region') ?? '';
    const id = region.startsWith('person:') ? region.slice('person:'.length) : '';
    if (!id) return;
    if (target.closest('.badge')) { event.stopPropagation(); openCandidates(id); }
    else if (target.closest('.plus')) { event.stopPropagation(); change({ partners: true, mode: 'hodiny', id }); }
  }, true);

  // --- ovládání --------------------------------------------------------------------
  const toggle = find('[data-act="settings"]');
  const phone = window.matchMedia('(max-width: 700px)');
  const showSettings = (open: boolean) => {
    form.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    document.documentElement.classList.toggle('tree-panel-open', open && phone.matches); // stránka pod panelem stojí
  };
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !form.hidden && phone.matches) showSettings(false);
  });
  if (!phone.matches) showSettings(true);

  const actions: Record<string, () => void> = {
    fit,
    home: () => change({ mode: 'hodiny', id: data.start.person }),
    in: () => void svg.transition().duration(250).call(zoom.scaleBy, 1.4),
    out: () => void svg.transition().duration(250).call(zoom.scaleBy, 1 / 1.4),
    settings: () => showSettings(Boolean(form.hidden)),
    close: () => showSettings(false),
    main: () => change({ choice: {} }, false),
    reset: () => change(defaultState(data)),
  };
  root.addEventListener('click', (event) => {
    const act = (event.target as HTMLElement).closest<HTMLElement>('[data-act]')?.dataset.act;
    if (act) actions[act]?.();
  });
  form.addEventListener('click', (event) => {
    const child = (event.target as HTMLElement).closest<HTMLElement>('[data-candidates]')?.dataset.candidates;
    if (!child) return;
    if (phone.matches) showSettings(false);
    change({ mode: 'hodiny', id: child });
    openCandidates(child);
  });
  form.addEventListener('input', (event) => {
    const input = event.target as HTMLInputElement;
    if (input.name === 'up' || input.name === 'down') {
      const value = Number(input.value);
      change({ [input.name]: value >= MAX ? Infinity : value });
    } else if (input.name === 'partners') change({ partners: input.checked });
    else if (input.name) change({ [input.name]: input.value });
  });

  find('.tree-search').addEventListener('submit', (event) => {
    event.preventDefault();
    const query = fold(find<HTMLInputElement>('.tree-search input').value.trim());
    if (!query) return;
    const text = (p: TreeNode) => fold(`${p.name} ${p.years}`.trim());
    const all = data.persons.filter((p) => hasPage(p.id));
    const hit = all.find((p) => text(p) === query) ?? all.find((p) => text(p).includes(query));
    if (!hit) return;
    change({ mode: 'hodiny', id: hit.id, partners: state.partners || hit.relation === 'partner_family' });
    openCard(hit.id);
  });

  // Jen při změně šířky (telefon mění výšku při posunu stránky a s klávesnicí – to strom nesmí vracet na začátek).
  let width = window.innerWidth;
  window.addEventListener('resize', () => {
    if (window.innerWidth === width) return;
    width = window.innerWidth;
    focusOn(startPerson());
  });
  render();
}
