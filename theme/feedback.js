// Feedback submission, cooldown and receipt. The detector is loaded in the same module.
const FORMSUBMIT_DOWN_MSG =
  "FormSubmit (our form delivery service) is currently down, so your note couldn't be sent. Please try again later.";
const OFFLINE_MSG = "You appear to be offline, so your note couldn't be sent. Reconnect and try again.";
const SUBMIT_TIMEOUT_MS = 15000;

function toAjaxEndpoint(action) {
  return String(action || '').replace(/^(https:\/\/formsubmit\.co\/)(?!ajax\/)/, '$1ajax/');
}

function isFormSubmitOk(payload) {
  return Boolean(payload && (payload.success === true || payload.success === 'true'));
}

for (const root of document.querySelectorAll('[data-fb]')) {
  const disclosure = root.closest('[data-fb-disclosure]');
  const split = disclosure.querySelector('[data-fb-split]');
  const toggle = disclosure.querySelector('[data-fb-toggle]');
  const panel = disclosure.querySelector('.fb-panel');
  const close = panel.querySelector('[data-fb-close]');
  const title = panel.querySelector('#thoughts-title');
  const setOpen = (open, moveFocus = false) => {
    split.hidden = open;
    panel.hidden = !open;
    disclosure.toggleAttribute('data-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    if (moveFocus) (open ? title : toggle).focus();
  };
  toggle.addEventListener('click', () => setOpen(true, true));
  close.addEventListener('click', () => setOpen(false, true));
  panel.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || e.isComposing) return;
    e.preventDefault();
    setOpen(false, true);
  });

  const form = root.querySelector('[data-fb-form]');
  const trap = root.querySelector('[data-fb-trap]');
  const honey = form.elements._honey;
  const msg = form.elements.message;
  const btn = form.querySelector('.fb-send');
  const defaultBtnText = (btn.textContent || '').trim() || 'Send';
  const status = root.querySelector('[data-fb-status]');
  const receipt = root.querySelector('[data-fb-receipt]');
  const leftEl = root.querySelector('[data-fb-left]');
  const barEl = root.querySelector('[data-fb-bar]');
  const variant = root.querySelector('[data-fb-variant]');
  const modId = root.dataset.mod || 'mod';
  const cooldownMs = Math.max(5000, (Number(root.dataset.cooldown) || 8) * 1000);
  const unfoldMs = 950;
  const storeKey = `woflo-fb:${modId}`;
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
  msg.addEventListener('input', () => {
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

  const setStatus = (text, isError = false) => {
    status.textContent = text;
    status.hidden = !text;
    status.toggleAttribute('data-error', Boolean(text && isError));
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
      btn.textContent = defaultBtnText;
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
    btn.textContent = defaultBtnText;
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

  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (submitting || composing || root.dataset.state === 'sent') return;

    const message = msg.value.trim();
    if (!message) {
      msg.setCustomValidity('Write a quick note first.');
      msg.reportValidity();
      return;
    }

    const remaining = readUntil() - Date.now();
    if (remaining > 0) {
      waitToSend(remaining);
      return;
    }

    if ((trap && trap.value.trim()) || (honey && honey.value.trim()) || detectInstructionOverrideV3(message).matched) {
      fold();
      return;
    }

    const picked = document.querySelector('.pick input[type="radio"]:checked');
    if (variant && picked) variant.value = picked.value;

    const data = new FormData(form);
    data.delete('slot_9k2');
    data.delete('_next');
    data.set('_honey', '');

    submitting = true;
    btn.disabled = true;
    btn.textContent = 'Sending…';
    setStatus('');

    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    const timeoutId = controller ? setTimeout(() => controller.abort(), SUBMIT_TIMEOUT_MS) : 0;

    try {
      const res = await fetch(toAjaxEndpoint(form.action), {
        method: 'POST',
        body: data,
        headers: { Accept: 'application/json' },
        ...(controller ? { signal: controller.signal } : {}),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      let payload = null;
      try { payload = await res.json(); } catch {}
      if (!isFormSubmitOk(payload)) throw new Error('FormSubmit rejected submission');
      fold();
    } catch {
      const offline = typeof navigator !== 'undefined' && navigator.onLine === false;
      setStatus(offline ? OFFLINE_MSG : FORMSUBMIT_DOWN_MSG, true);
      btn.disabled = false;
      btn.textContent = defaultBtnText;
    } finally {
      if (timeoutId) clearTimeout(timeoutId);
      submitting = false;
    }
  });

  // Backwards compatibility if a visitor returns via ?feedback=sent#thoughts.
  const params = new URLSearchParams(location.search);
  if (params.get('feedback') === 'sent') {
    params.delete('feedback');
    const clean = location.pathname + (params.toString() ? `?${params}` : '') + (location.hash || '#thoughts');
    try { history.replaceState(null, '', clean); } catch {}
    setOpen(true);
    fold();
  } else if (location.hash === '#thoughts') {
    setOpen(true);
  }
}
