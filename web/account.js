// Accounts, a customer's own bookings, and the admin day board.
import { months } from './words.js';
const money = (value) => value == null ? '' : `₹${value}`;
const dayText = (day) => { const [, m, d] = day.split('-').map(Number); return `${d} ${months.en[m - 1]}`; };
let labels = {};
const service = (name) => labels[name]?.label || name;
const clock = (minute) => `${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`;
const el = (tag, className, text) => { const node = document.createElement(tag); if (className) node.className = className; if (text != null) node.textContent = text; return node; };
const post = async (path, body, method = 'POST') => {
  const response = await fetch(`./api/${path}`, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'That did not work.');
  return data;
};

export function initAccount({ getGuestId, onSchedule }) {
  const strip = document.getElementById('account');
  const mineCard = document.getElementById('mine');
  const adminCard = document.getElementById('admin');
  const dialog = document.getElementById('auth-dialog');
  const form = document.getElementById('auth-form');
  const message = document.getElementById('auth-message');
  const nameField = document.getElementById('auth-name');
  let mode = 'signin';
  let state = { user: null, bookings: [] };

  function setMode(next) {
    mode = next;
    for (const button of dialog.querySelectorAll('[data-mode]')) button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
    nameField.hidden = mode !== 'signup';
    document.getElementById('auth-submit').textContent = mode === 'signup' ? 'Create account' : 'Sign in';
    message.textContent = mode === 'signup' ? 'Use at least 10 characters. Bookings made as a guest on this browser move to your account.' : '';
    message.className = 'note';
  }

  function open(next) {
    setMode(next);
    form.reset();
    if (!dialog.open) dialog.showModal();
    document.getElementById('auth-email').focus();
  }

  async function submit(event) {
    event.preventDefault();
    const button = document.getElementById('auth-submit');
    button.disabled = true;
    message.className = 'note';
    message.textContent = 'Checking…';
    try {
      const payload = { email: document.getElementById('auth-email').value, password: document.getElementById('auth-password').value, guest: getGuestId?.() || '' };
      if (mode === 'signup') payload.name = nameField.value;
      const data = await post(`auth/${mode}`, payload);
      state.user = data.user;
      dialog.close();
      await refresh();
      onSchedule?.();
    } catch (error) {
      message.className = 'caption error';
      message.textContent = error.message;
    } finally { button.disabled = false; }
  }

  function renderStrip() {
    strip.replaceChildren();
    if (state.user) {
      const who = el('span', 'note who', `${state.user.name} · ${state.user.role === 'admin' ? 'admin' : 'customer'}`);
      who.title = `${state.user.name} · ${state.user.email} · ${state.user.role}`;
      strip.append(who);
      const out = el('button', 'link-button', 'Sign out'); out.type = 'button';
      out.addEventListener('click', async () => { await post('auth/signout'); state = { user: null, bookings: [] }; await refresh(); onSchedule?.(); });
      strip.append(out);
      return;
    }
    const signin = el('button', 'link-button', 'Sign in'); signin.type = 'button'; signin.addEventListener('click', () => open('signin'));
    const signup = el('button', 'link-button', 'Create account'); signup.type = 'button'; signup.addEventListener('click', () => open('signup'));
    strip.append(signin, signup);
  }

  function renderMine() {
    mineCard.hidden = !state.user || state.user.role === 'admin';
    if (!state.user) return;
    const list = document.getElementById('mine-list');
    list.replaceChildren();
    if (!state.bookings.length) { list.append(el('p', 'note', 'No bookings on this account yet. Book one above and it appears here.')); return; }
    for (const row of state.bookings) {
      const item = el('div', 'slot');
      const head = el('div', 'slot-main');
      head.append(el('strong', null, service(row.service)), el('span', 'tag confirmed', money(row.price_inr) || 'booked'));
      item.append(head, el('p', 'note', `${dayText(row.day)} · ${clock(row.minute)} IST`));
      const cancel = el('button', 'link-button', 'Cancel'); cancel.type = 'button';
      cancel.addEventListener('click', async () => {
        cancel.disabled = true;
        try { await post(`me/bookings/${row.id}/cancel`); await refresh(); onSchedule?.(); }
        catch (error) { cancel.disabled = false; list.append(el('p', 'caption error', error.message)); }
      });
      item.append(cancel);
      list.append(item);
    }
  }

  async function loadAdmin() {
    if (!state.user || state.user.role !== 'admin') { adminCard.hidden = true; return; }
    adminCard.hidden = false;
    const day = document.getElementById('admin-day').value;
    const board = await post(`admin/day?day=${encodeURIComponent(day)}`, null, 'GET');
    if (!day && board.day) document.getElementById('admin-day').value = board.day;
    labels = board.services;
    const list = document.getElementById('admin-list');
    list.replaceChildren();
    const rows = board.bookings;
    if (!rows.length) list.append(el('p', 'note', 'Nothing booked on this day.'));
    for (const row of rows) {
      const item = el('div', 'slot');
      const head = el('div', 'slot-main');
      head.append(el('strong', null, `${clock(row.minute)} · ${service(row.service)}`), el('span', row.seed ? 'tag seed' : 'tag confirmed', money(row.price_inr) || '—'));
      item.append(head, el('p', 'note', `${row.customer_email || 'Guest booking'}${row.seed ? ' · sample' : ''}`));
      const cancel = el('button', 'link-button', 'Cancel'); cancel.type = 'button';
      cancel.addEventListener('click', async () => {
        cancel.disabled = true;
        try { await post(`admin/appointments/${row.id}/cancel`); await loadAdmin(); onSchedule?.(); }
        catch (error) { cancel.disabled = false; list.append(el('p', 'caption error', error.message)); }
      });
      item.append(cancel);
      list.append(item);
    }
    const blocks = document.getElementById('admin-blocks');
    blocks.replaceChildren();
    for (const block of board.blocks) {
      const item = el('div', 'slot');
      item.append(el('p', 'note', `Blocked ${clock(block.minute)}${block.reason ? ` · ${block.reason}` : ''}`));
      const remove = el('button', 'link-button', 'Unblock'); remove.type = 'button';
      remove.addEventListener('click', async () => { await post(`admin/blocks/${block.id}`, null, 'DELETE'); await loadAdmin(); });
      item.append(remove);
      blocks.append(item);
    }
    const services = document.getElementById('admin-services');
    services.replaceChildren();
    for (const [name, item] of Object.entries(board.services)) {
      const form = el('form', 'service-row');
      const label = el('span', 'service-name', item.label);
      const price = el('input'); price.type = 'number'; price.min = '0'; price.max = '100000'; price.value = String(item.price); price.setAttribute('aria-label', `${item.label} price in rupees`);
      const save = el('button', 'link-button', 'Save'); save.type = 'submit';
      form.append(label, price, save);
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        try { await post(`admin/services/${name}`, { price_inr: Number(price.value) }, 'PATCH'); await loadAdmin(); onSchedule?.(); }
        catch (error) { form.append(el('span', 'caption error', error.message)); }
      });
      services.append(form);
    }
  }

  async function refresh() {
    const data = await post('me', null, 'GET');
    state = { user: data.user, bookings: data.bookings };
    try { const board = await post('schedule', null, 'GET'); labels = board.services; } catch { /* keep previous labels */ }
    renderStrip();
    renderMine();
    await loadAdmin();
  }

  for (const button of dialog.querySelectorAll('[data-mode]')) button.addEventListener('click', () => setMode(button.dataset.mode));
  document.getElementById('auth-close').addEventListener('click', () => dialog.close());
  form.addEventListener('submit', submit);
  document.getElementById('admin-day').addEventListener('change', () => { void loadAdmin(); });
  document.getElementById('admin-block-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const time = document.getElementById('admin-block-time').value;
    const [hour, minute] = time.split(':').map(Number);
    try {
      await post('admin/blocks', { day: document.getElementById('admin-day').value, minute: hour * 60 + minute, reason: document.getElementById('admin-block-reason').value });
      document.getElementById('admin-block-reason').value = '';
      await loadAdmin();
      onSchedule?.();
    } catch (error) { document.getElementById('admin-block-message').textContent = error.message; }
  });

  const googleLink = document.getElementById('auth-google');
  fetch('./api/auth/methods').then((r) => r.json()).then((data) => {
    if (!data.google) return;
    googleLink.hidden = false;
    googleLink.addEventListener('click', () => { googleLink.href = `./auth/google/start?guest=${encodeURIComponent(getGuestId?.() || '')}`; });
  }).catch(() => {});

  const landed = new URLSearchParams(location.search).get('google');
  if (landed) {
    const wording = {
      denied:'Google did not let that account in. Use your email and password instead.',
      unverified:'Google has not verified that address. Use your email and password instead.',
      state:'Google sign-in expired before it finished. Try again.',
      error:'Google sign-in did not complete. Try again, or use your email and password.',
    };
    message.className = landed === 'denied' || landed === 'unverified' ? 'note' : 'caption error';
    message.textContent = wording[landed] || wording.error;
    open('signin');
    history.replaceState({}, '', location.pathname);
  }

  void refresh().catch(() => {});
  return { refresh, get user() { return state.user; } };
}
