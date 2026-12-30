// Feedback submission, cooldown and receipt. The detector is loaded in the same module.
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
  let composing = false;
  let submitting = false;
  let memoryUntil = 0;
  let waitTimer = 0;
  let receiptTimer = 0;

  const readUntil = () => {
    try {
      const stored = Number(localStorage.getItem(storeKey));
      return Number.isFinite(stored) ? Math.max(memoryUntil, stored) : memoryUntil;
    } catch { return memoryUntil; }
  };
  const writeUntil = until => {
    memoryUntil = until;
    try { localStorage.setItem(storeKey, String(until)); } catch {}
  };

  const fit = () => {
    msg.style.height = 'auto';
    msg.style.height = `${Math.min(288, Math.max(88, msg.scrollHeight))}px`;
  };
  const markInteraction = () => { interacted = true; };
  for (const event of ['focusin', 'pointerdown', 'keydown', 'paste']) {
    form.addEventListener(event, markInteraction);
  }
  msg.addEventListener('input', () => {
    markInteraction();
    msg.setCustomValidity('');
    fit();
  });
  msg.addEventListener('compositionstart', () => { composing = true; });
  msg.addEventListener('compositionend', () => { composing = false; });
  msg.addEventListener('keydown', e => {
    if (composing || e.isComposing || e.keyCode === 229) return;
    if (e.key !== 'Enter' || (!e.ctrlKey && !e.metaKey)) return;
    e.preventDefault();
    if (e.repeat) return;
    if (form.requestSubmit) form.requestSubmit();
    else btn.click();
  });

  const setStatus = text => {
    status.textContent = text;
    status.hidden = !text;
  };

  const waitToSend = ms => {
    clearTimeout(waitTimer);
    setStatus(`One moment (${Math.ceil(ms / 1000)}s)…`);
    btn.disabled = true;
    waitTimer = setTimeout(() => {
      btn.disabled = false;
      setStatus('');
    }, ms);
  };

  window.addEventListener('pageshow', e => {
    if (!e.persisted) return;
    submitting = false;
    composing = false;
    if (root.dataset.state === 'open') {
      clearTimeout(waitTimer);
      setStatus('');
      btn.disabled = false;
    }
  });

  const reopen = () => {
    clearInterval(receiptTimer);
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

  const fold = () => {
    clearInterval(receiptTimer);
    clearTimeout(waitTimer);
    setStatus('');
    const until = Date.now() + cooldownMs;
    writeUntil(until);
    root.style.setProperty('--fb-cd', `${cooldownMs}ms`);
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
    receiptTimer = setInterval(tick, 200);
  };

  form.addEventListener('submit', e => {
    if (submitting || composing || root.dataset.state === 'sent') {
      e.preventDefault();
      return;
    }

    const message = msg.value.trim();
    if (!message) {
      e.preventDefault();
      msg.setCustomValidity('Write a quick note first.');
      msg.reportValidity();
      return;
    }

    const remaining = readUntil() - Date.now();
    if (remaining > 0) {
      e.preventDefault();
      waitToSend(remaining);
      return;
    }

    const dwellRemaining = gateMs - (Date.now() - loadedAt);
    if (dwellRemaining > 0 && interacted) {
      e.preventDefault();
      waitToSend(dwellRemaining);
      return;
    }

    if ((trap && trap.value.trim()) || (honey && honey.value.trim()) || dwellRemaining > 0 || detectInstructionOverrideV3(message).matched) {
      e.preventDefault();
      fold();
      return;
    }

    // Leave named fields enabled so they are included in the native POST.
    const picked = document.querySelector('.pick input[type="radio"]:checked');
    if (variant && picked) variant.value = picked.value;
    submitting = true;
    btn.disabled = true;
    writeUntil(Date.now() + cooldownMs);
  });

  // Returning from FormSubmit (?feedback=sent#thoughts) folds into the sent slip and starts the reopen timer.
  const params = new URLSearchParams(location.search);
  if (params.get('feedback') === 'sent') {
    params.delete('feedback');
    const clean = location.pathname + (params.toString() ? `?${params}` : '') + (location.hash || '#thoughts');
    try { history.replaceState(null, '', clean); } catch {}
    fold();
  }
}
