const form = document.getElementById('intake');
let samples = [];
fetch('/api/samples').then(r => r.json()).then(s => samples = s);

function showFile(input) {
  const box = input.closest('.drop');
  const f = input.files[0];
  box.classList.toggle('has', !!f);
  box.querySelector('.fn').textContent = f ? `📎 ${f.name} (${Math.round(f.size / 1024)} KB)` : '';
}
form.querySelectorAll('input[type=file]').forEach(i => i.addEventListener('change', () => showFile(i)));

async function attach(input, url, name) {
  const blob = await (await fetch(url)).blob();
  const dt = new DataTransfer();
  dt.items.add(new File([blob], name, { type: blob.type || 'application/pdf' }));
  input.files = dt.files;
  showFile(input);
}

document.querySelectorAll('.sample').forEach(el => el.addEventListener('click', async () => {
  const s = samples.find(x => x.key === el.dataset.key);
  if (!s) return;
  document.querySelectorAll('.sample').forEach(x => x.classList.toggle('on', x === el));
  document.getElementById('scenario').value = s.key;
  for (const [k, v] of Object.entries(s.form)) {
    const inp = form.elements[k];
    if (inp) inp.value = v;
  }
  const msg = document.getElementById('msg');
  msg.textContent = 'Attaching sample documents…';
  for (const inp of form.querySelectorAll('input[type=file]')) {
    inp.value = '';
    showFile(inp);
    const fn = s.files[inp.name];
    if (fn) await attach(inp, `/samples/${s.key}/${fn}`, `${s.key}__${fn}`);
  }
  msg.textContent = `Loaded "${s.title}" with ${Object.keys(s.files).length} documents attached. Review, then run.`;
}));

form.addEventListener('submit', async e => {
  e.preventDefault();
  const btn = document.getElementById('go');
  btn.disabled = true; btn.textContent = 'Starting…';
  try {
    const r = await fetch('/api/submit', { method: 'POST', body: new FormData(form) });
    if (!r.ok) throw new Error(await r.text());
    location.href = (await r.json()).url;
  } catch (err) {
    document.getElementById('msg').textContent = 'Could not start the run: ' + err.message;
    btn.disabled = false; btn.textContent = 'Run onboarding check →';
  }
});
