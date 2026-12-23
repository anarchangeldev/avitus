async () => {
  const snimky = [1, 50, 120];   // jen snímky, které opravdu čteš
  const ent = document.querySelector('[entityuuid]').getAttribute('entityuuid');
  const ids = Object.fromEntries([...document.querySelectorAll('select.getScanSelect option')].map(o => o.value.split('%20')));
  const out = [];
  for (const n of snimky) {
    if (!ids[n]) { out.push(`${n}: snímek v knize není`); continue; }
    const h = await (await fetch(`/digitalnibadatelna/showZoomify/${ent}/${ids[n]}`)).text();
    if (h.trim().length < 300 && !/images\//.test(h)) { out.push(`${n}: BLOKACE („${h.trim().slice(0, 20)}“) – přestaň na 35 minut`); break; }
    const m = h.match(/https?:\/\/images\.[^"'\s]+?\/images\/[^"'\s]+?\.jpe?g/i);
    out.push(`${n}: ${m ? m[0] : 'adresa v odpovědi nenalezena'}`);
    await new Promise(ok => setTimeout(ok, 3000));
  }
  return out.join('\n');
}
