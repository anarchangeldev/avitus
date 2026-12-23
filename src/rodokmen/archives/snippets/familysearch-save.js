async () => {
  const ark = '3:1:XXXX-XXXX-XXX';
  const adresa = `https://www.familysearch.org/service/records/storage/deepzoomcloud/dz/v1/${ark}/$dist`;
  const r = await fetch(adresa, {credentials: 'include'});
  if (!r.ok) return `HTTP ${r.status} – snímek nejde stáhnout (přihlášení? omezený snímek?)`;
  const b = await r.blob(), bm = await createImageBitmap(b);
  const data = await new Promise(ok => { const f = new FileReader(); f.onload = () => ok(f.result); f.readAsDataURL(b); });
  return JSON.stringify({w: bm.width, h: bm.height, adresa, data});
}
