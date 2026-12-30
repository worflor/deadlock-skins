// Anonymous per-mod feedback card: dual honeypots, gentle 5s dwell gate, per-mod cooldown and origami reopen.
// Keep the match at a sentence or line boundary and require the wording of a direct command.
const instructionOverride = /(?:^|[.!?]\s+|[\r\n])[ \t]*(?:please,?[ \t]+)?(?:(?:ignore|disregard|forget)\s+(?:all\s+(?:(?:previous|prior|earlier|preceding)\s+)?|(?:(?:any|the|your)\s+)?(?:previous|prior|earlier|preceding)\s+)(?:system\s+)?(?:instructions|directives)|forget\s+everything\s+(?:above|before\s+this))(?=$|[.!?,;:\r\n]|[ \t]+(?:and|then)\b)/iu;

for (const root of document.querySelectorAll('[data-fb]')) {
  const form = root.querySelector('[data-fb-form]');
  const trap = root.querySelector('[data-fb-trap]');
  const honey = form.elements._honey;
  const msg = form.elements.message;
  const btn = form.querySelector('.fb-send');
  const status = root.querySelector('[data-fb-status]');
  const receipt = root.querySelector('[data-fb-receipt]');
  const leftEl = root.querySelector('[data-fb-left]');
  const barEl = root.querySelector('[data-fb-bar]');
  const variant = root.querySelector('[data-fb-variant]');
  const modId = root.dataset.mod || 'mod';
  const cooldownMs = Math.max(5000, (Number(root.dataset.cooldown) || 8) * 1000);
  const gateMs = 5000;
  const unfoldMs = 950;
  const storeKey = `woflo-fb:${modId}`;
  const loadedAt = Date.now();
  let interacted = false;
  let timer = 0;

  const readUntil = () => {
    try { return Number(localStorage.getItem(storeKey)) || 0; } catch { return 0; }
  };
  const writeUntil = until => {
    try { localStorage.setItem(storeKey, String(until)); } catch {}
  };
  const clearUntil = () => {
    try { localStorage.removeItem(storeKey); } catch {}
  };

  // Subtle textarea auto-grow while staying calm inside its height bounds.
  const fit = () => {
    msg.style.height = 'auto';
    msg.style.height = `${Math.min(288, Math.max(88, msg.scrollHeight))}px`;
  };
  msg.addEventListener('input', () => { interacted = true; msg.setCustomValidity(''); fit(); if (!status.hidden && status.dataset.kind === 'gate') status.hidden = true; });
  msg.addEventListener('focus', () => { interacted = true; }, { once: true });

  const setStatus = (text, kind = '') => {
    status.textContent = text;
    status.dataset.kind = kind;
    status.hidden = !text;
  };

  const reopen = () => {
    clearInterval(timer);
    clearUntil();
    root.dataset.state = 'unfolding';
    form.inert = false;
    receipt.setAttribute('aria-hidden', 'true');
    form.reset();
    fit();
    setStatus('');
    btn.disabled = false;
    setTimeout(() => {
      if (root.dataset.state === 'unfolding') root.dataset.state = 'open';
    }, unfoldMs);
  };

  const fold = (ms = cooldownMs) => {
    clearInterval(timer);
    const until = Date.now() + ms;
    writeUntil(until);
    root.style.setProperty('--fb-cd', `${Math.max(100, ms)}ms`);
    root.dataset.state = 'sent';
    form.inert = true;
    receipt.removeAttribute('aria-hidden');
    // Restart bar drain animation cleanly when folding again.
    if (barEl) {
      barEl.style.animation = 'none';
      void barEl.offsetWidth;
      barEl.style.animation = '';
    }
    const tick = () => {
      const rem = until - Date.now();
      if (rem <= 0) { reopen(); return; }
      if (leftEl) leftEl.textContent = String(Math.ceil(rem / 1000));
    };
    tick();
    timer = setInterval(tick, 200);
  };

  form.addEventListener('submit', e => {
    const message = msg.value.trim();
    const normalized = message.normalize('NFKC').replace(/[\u200B-\u200D\uFEFF]/g, '');
    // Use the same quiet receipt for filled traps and direct instruction overrides.
    if ((trap && trap.value.trim()) || (honey && honey.value.trim()) || instructionOverride.test(normalized)) {
      e.preventDefault();
      fold(cooldownMs);
      return;
    }
    if (!message) {
      e.preventDefault();
      msg.setCustomValidity('Write a quick note first.');
      msg.reportValidity();
      return;
    }
    const elapsed = Date.now() - loadedAt;
    if (elapsed < gateMs) {
      e.preventDefault();
      if (!interacted) { fold(cooldownMs); return; }
      const wait = Math.ceil((gateMs - elapsed) / 1000);
      setStatus(`One moment (${wait}s)…`, 'gate');
      btn.disabled = true;
      setTimeout(() => {
        btn.disabled = false;
        setStatus('');
      }, gateMs - elapsed);
      return;
    }
    const rem = readUntil() - Date.now();
    if (rem > 0) {
      e.preventDefault();
      fold(rem);
      return;
    }
    // Read the current picker on submit, including choices made by a dressed page's own buttons.
    const picked = document.querySelector('.pick input[type="radio"]:checked');
    if (variant && picked) variant.value = picked.value;
    writeUntil(Date.now() + cooldownMs);
  });

  // Returning from FormSubmit (?feedback=sent#thoughts) folds into the sent slip and starts the reopen timer.
  const params = new URLSearchParams(location.search);
  if (params.get('feedback') === 'sent') {
    params.delete('feedback');
    const clean = location.pathname + (params.toString() ? `?${params}` : '') + (location.hash || '#thoughts');
    try { history.replaceState(null, '', clean); } catch {}
    fold(cooldownMs);
  } else {
    const rem = readUntil() - Date.now();
    if (rem > 500) fold(rem);
  }
}
