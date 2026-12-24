// Stránka Databáze v prohlížeči: stav je v adrese, položky se přidávají po dávkách.
import { ABOUT, type BrowseData, browseUrl, Browser, entries, filterOptions, type State, stateFrom, type Tab, TABS } from './browse.ts';
import { contextOf, itemHtml } from './browse-view.ts';
import { escapeHtml as esc } from './format.ts';
import { plural } from './labels.ts';

const BATCH = 40;

export async function startBrowser(root: HTMLElement): Promise<void> {
  const one = <E extends HTMLElement>(selector: string) => root.querySelector<E>(selector)!;
  const list = one('.db-list'), more = one<HTMLButtonElement>('.db-more'), status = one('.db-count');
  const form = one<HTMLFormElement>('form');
  const field = <E extends HTMLInputElement | HTMLSelectElement>(name: string) => form.elements.namedItem(name) as E;
  let data: BrowseData;
  try {
    const response = await fetch(root.dataset.src!);
    if (!response.ok) throw new Error(String(response.status));
    data = await response.json();
  } catch {
    status.textContent = 'Databázi se nepodařilo načíst, zkus stránku obnovit.';
    return;
  }
  const browser = new Browser(entries(data));
  const context = contextOf(data);
  const people = new Map(data.persons.map((person) => [person.id, person.name]));
  const surnames = new Map(data.mentions.map((mention) => [mention.surname, mention.surname_name]));
  let state: State = stateFrom(new URLSearchParams(location.search));
  let shown: ReturnType<typeof Browser.shown> = [];
  let drawn = 0;

  function fill(): void {
    field('q').value = state.query;
    field('od').value = state.from ? String(state.from) : '';
    field('do').value = state.to ? String(state.to) : '';
    field('razeni').value = state.sort;
  }

  function show(): void {
    const found = browser.matching(state);
    const inTab = (tab: Tab) => (tab === 'vse' ? found : found.filter((entry) => entry.tabs.includes(tab)));
    root.querySelectorAll<HTMLAnchorElement>('[data-tab]').forEach((link) => {
      const tab = link.dataset.tab as Tab;
      const count = inTab(tab).length;
      link.href = browseUrl({ ...state, tab, filter: '' });
      link.toggleAttribute('data-empty', count === 0);
      link.querySelector('span')!.textContent = String(count);
      if (tab === state.tab) link.setAttribute('aria-current', 'true');
      else link.removeAttribute('aria-current');
    });
    const options = filterOptions(inTab(state.tab), state.tab);
    if (state.filter && !options.some(([name]) => name === state.filter)) options.push([state.filter, 0]);
    const filter = field<HTMLSelectElement>('druh');
    filter.innerHTML = `<option value="">vše</option>${options.map(([name, count]) => `<option value="${esc(name)}">${esc(name)} (${count})</option>`).join('')}`;
    filter.value = state.filter;
    filter.closest('label')!.hidden = options.length < 2 && !state.filter;
    one('.db-about').textContent = ABOUT[state.tab];

    const only = one('.db-only');
    const name = state.person ? people.get(state.person) : state.surname ? surnames.get(state.surname) : undefined;
    only.hidden = !state.person && !state.surname;
    one('.db-only span').textContent = state.person ? `Jen co se týká: ${name ?? state.person}` : `Jen příjmení ${name ?? ''}`;

    shown = Browser.shown(found, state);
    const filtered = Boolean(state.from || state.to || state.filter || state.person || state.surname);
    one('.db-clear').hidden = !filtered && !state.query;
    status.textContent = shown.length ? `${TABS[state.tab]}: ${plural(shown.length, ['položka', 'položky', 'položek'])}` : 'Nic takového v databázi není. Zkus kratší slovo nebo zruš filtry.';
    list.innerHTML = '';
    drawn = 0;
    draw();
  }

  function draw(): void {
    list.insertAdjacentHTML('beforeend', shown.slice(drawn, drawn + BATCH).map((entry) => itemHtml(entry, context, state.query)).join(''));
    drawn = Math.min(drawn + BATCH, shown.length);
    more.hidden = drawn >= shown.length;
    more.textContent = `Ukázat další (zbývá ${shown.length - drawn})`;
  }

  /** Psaní adresu jen přepisuje, přechod na jinou kartu je krok zpět. */
  function change(next: Partial<State>, step = false): void {
    state = { ...state, ...next };
    history[step ? 'pushState' : 'replaceState'](null, '', browseUrl(state));
    show();
  }

  let timer = 0;
  form.addEventListener('input', () => {
    clearTimeout(timer);
    timer = window.setTimeout(() => {
      const typed = stateFrom(new URLSearchParams([...new FormData(form)].map(([name, value]) => [name, String(value)])));
      change({ query: typed.query, filter: typed.filter, from: typed.from, to: typed.to, sort: typed.sort });
    }, 120);
  });
  form.addEventListener('submit', (event) => { event.preventDefault(); field('q').blur(); }); // telefon schová klávesnici
  more.addEventListener('click', draw);
  one('.db-only button').addEventListener('click', () => change({ person: '', surname: '' }, true));
  one('.db-clear').addEventListener('click', () => {
    change({ query: '', filter: '', from: null, to: null, person: '', surname: '' }, true);
    fill();
  });
  root.addEventListener('click', (event) => {
    const link = (event.target as HTMLElement).closest<HTMLAnchorElement>('a[href^="/vyzkum/databaze/"]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    state = stateFrom(new URL(link.href).searchParams);
    history.pushState(null, '', browseUrl(state));
    fill();
    show();
    link.closest('.db-tabs') ? link.scrollIntoView({ block: 'nearest', inline: 'center' }) : root.scrollIntoView();
  });
  addEventListener('popstate', () => { state = stateFrom(new URLSearchParams(location.search)); fill(); show(); });
  new IntersectionObserver((seen) => { if (seen.some((one) => one.isIntersecting) && drawn > BATCH) draw(); }, { rootMargin: '600px' }).observe(more);
  fill();
  show();
  one('.db-tabs [aria-current]').scrollIntoView({ block: 'nearest', inline: 'center' });
}
