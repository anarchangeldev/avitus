// Cesta časem v prohlížeči: větev z adresy, vlastní předci diváka, počítadlo let a tlačítka. Bez něj je stránka
// obyčejný text s výchozí cestou.
import type { Milestone, Slot } from '../generated/site-data';
import { branches, yearAt, type Stops } from './journey.ts';
import { branchesHtml, journeyHtml, type JourneyFile, type Line } from './journey-view.ts';
import type { MapBase } from './journey-map.ts';
import { ownAncestors } from './personal.ts';
import { getPersonal, getViewer } from './viewer.ts';

interface Loaded {
  stops: Stops;
  slots: Slot[];
  known: ReadonlySet<string>;
}

export async function startJourney(root: HTMLElement): Promise<void> {
  const one = <T extends HTMLElement = HTMLElement>(selector: string) => root.querySelector<T>(selector)!;
  const lines = JSON.parse(root.dataset.lines!) as Line[];
  const map = JSON.parse(root.dataset.map!) as MapBase;
  const milestones = JSON.parse(root.dataset.history!) as Milestone[];
  const today = Number(root.dataset.today);
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  const stage = one('.j-stage');
  let relations: Record<string, string> | null = null;
  let own: Slot[] | null = null;
  let loading: Promise<Loaded | null> | null = null;

  const load = () => (loading ??= fetch(root.dataset.src!)
    .then((response) => (response.ok ? response.json() as Promise<JourneyFile> : null))
    .then((file) => file && { stops: new Map(file.stops.map((stop) => [stop.id, stop])), slots: file.slots, known: new Set(file.known) })
    .catch(() => null));

  async function show(chosen: string | null): Promise<boolean> {
    const loaded = await load();
    if (!loaded) return false;
    // Kdo není mezi divákovými předky, může být mezi předky hlavní osoby (odkaz z karty).
    const isMine = own && (!chosen || own.some((slot) => slot.person.id === chosen));
    const slots = isMine ? own! : loaded.slots;
    const told = journeyHtml(slots, loaded.stops, chosen, { lines, relations: isMine ? relations : null, full: root.dataset.full === 'true', help: root.dataset.help ?? null, map, history: milestones }, today);
    if (!told) return false;
    stage.innerHTML = told.html;
    one('.j-reach').textContent = told.title;
    one('.j-choice').innerHTML = branchesHtml(branches(slots, loaded.stops), slots, loaded.stops, lines, told.target);
    measure();
    return true;
  }

  // ---------------------------------------------------------------- počítadlo

  const clock = one('.j-clock');
  const where = one('.j-where');
  let scenes: { element: HTMLElement; top: number; bottom: number; year: number | null; prefix: string }[] = [];
  let ticking = false;

  function measure(): void {
    scenes = [...stage.querySelectorAll<HTMLElement>('.j-scene')].map((element) => {
      const { top, bottom } = element.getBoundingClientRect();
      return {
        element, top: top + scrollY, bottom: bottom + scrollY, prefix: element.dataset.prefix ?? '',
        year: element.dataset.year ? Number(element.dataset.year) : null,
      };
    });
    tick();
  }

  /** Která scéna je právě uprostřed obrazovky; -1 = ještě jsme nevyrazili. */
  const current = () => scenes.findLastIndex((scene) => scene.top <= scrollY + innerHeight * 0.5);

  function tick(): void {
    ticking = false;
    const at = Math.max(current(), 0);
    const scene = scenes[at];
    if (!scene) return;
    const inScene = scrollY + innerHeight * 0.5 <= scene.bottom || at === scenes.length - 1;
    const year = inScene || calm.matches ? scene.year : yearAt(scenes, scrollY + innerHeight * 0.5);
    const prefix = inScene || calm.matches ? scene.prefix : '';
    clock.innerHTML = year === null ? '<small>rok neznáme</small>' : `${prefix ? `<small>${prefix}</small>` : ''}${year}`;
    clock.style.setProperty('--c', scene.element.style.getPropertyValue('--c'));
    where.textContent = at === 0 ? 'dnešek' : `${scene.element.id.slice(1)}. generace`;
    one<HTMLButtonElement>('[data-step="-1"]').disabled = at === 0;
    one<HTMLButtonElement>('[data-step="1"]').disabled = one('.j-end').getBoundingClientRect().top <= innerHeight * 0.5;
  }
  const later = () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(tick);
  };

  function go(element: HTMLElement): void {
    element.scrollIntoView({ behavior: calm.matches ? 'auto' : 'smooth', block: 'start' });
    element.querySelector<HTMLElement>('[tabindex="-1"]')?.focus({ preventScroll: true });
  }

  root.classList.add('is-live');
  measure();
  addEventListener('scroll', later, { passive: true });
  new ResizeObserver(measure).observe(stage);

  root.querySelectorAll<HTMLButtonElement>('[data-step]').forEach((button) => button.addEventListener('click', () => {
    const next = current() + Number(button.dataset.step);
    go(scenes[Math.max(next, 0)]?.element ?? one('.j-end'));
  }));
  root.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    const link = (event.target as HTMLElement).closest<HTMLAnchorElement>('[data-branch], a[href="#g0"]');
    if (!link) return;
    event.preventDefault();
    const id = link.dataset.branch;
    if (!id) { go(scenes[0]!.element); return; }
    void show(id).then((shown) => {
      if (!shown) { location.assign(link.href); return; }
      history.pushState(null, '', link.href);
      // Větev z rozcestí pokračuje u toho, na koho se klepnulo; vybraná nahoře začíná od dneška.
      const from = link.closest('.j-other') ? stage.querySelector(`[data-person="${id}"]`) : null;
      go((from as HTMLElement | null) ?? scenes[0]!.element);
    });
  });
  const chosen = () => new URLSearchParams(location.search).get('k');
  addEventListener('popstate', () => void show(chosen()));

  // ---------------------------------------------------------------- kdo se dívá

  if (chosen()) await show(chosen());
  const [viewer, personal] = await Promise.all([getViewer(), getPersonal()]);
  if (!viewer?.has_person || !personal) return;
  const loaded = await load();
  own = loaded && ownAncestors(personal, loaded.known);
  if (!own) return;
  relations = personal.relations;
  await show(chosen());
}
