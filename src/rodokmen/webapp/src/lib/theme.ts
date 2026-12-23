// Vzhled webu: volí se v hlavičce a pamatuje se v zařízení. Skript musí běžet dřív, než se stránka nakreslí, proto je
// to samostatný soubor v <head> (pages/vzhled.js.ts); skript přímo ve stránce server nepovoluje.
export const THEMES = [
  ['auto', 'Podle zařízení'], ['svetly', 'Světlý'], ['tmavy', 'Tmavý'], ['knizni', 'Knižní'],
] as const;
export type Choice = (typeof THEMES)[number][0];
export type Theme = Exclude<Choice, 'auto'>;

export const themeOf = (choice: string | null, dark: boolean): Theme =>
  (choice === 'svetly' || choice === 'tmavy' || choice === 'knizni' ? choice : dark ? 'tmavy' : 'svetly');

/** `window.vzhled()` vrátí volbu, `window.vzhled(volba)` ji uloží; změnu ohlásí událost `vzhled`. */
export const themeScript = `(() => {
  const themeOf = ${themeOf.toString()};
  const dark = matchMedia('(prefers-color-scheme: dark)');
  let choice = null;
  try { choice = localStorage.getItem('vzhled'); } catch {}
  const apply = () => {
    document.documentElement.dataset.theme = themeOf(choice, dark.matches);
    document.dispatchEvent(new Event('vzhled'));
  };
  dark.addEventListener('change', apply);
  addEventListener('storage', (event) => { if (event.key === 'vzhled') { choice = event.newValue; apply(); } });
  window.vzhled = (next) => {
    if (next) {
      choice = next;
      try { localStorage.setItem('vzhled', next); } catch {}
      apply();
    }
    return choice || 'auto';
  };
  apply();
})();
`;
