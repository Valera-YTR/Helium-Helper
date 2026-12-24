'use strict';

/*
 * Фоновый service worker расширения «Пароли Helium Helper».
 *
 * Хранилище лежит в chrome.storage.local (LevelDB профиля Helium) в виде
 * AES-256-GCM шифртекста. Ключ выводится из мастер-пароля через PBKDF2-SHA256
 * (250 000 итераций) и хранится только в chrome.storage.session — памяти
 * процесса браузера, которая очищается при выходе из Helium.
 */

const VAULT_KEY = 'bhVaultV1';
const SESSION_KEY = 'bhSessionKey';
const PENDING_PREFIX = 'bhPending:';
const PENDING_TTL_MS = 10 * 60 * 1000;
const ITERATIONS = 250000;
// Native messaging host, который обновляет Login Data профиля Helium —
// то же хранилище, из которого работает классическое автозаполнение Chrome.
const NATIVE_HOST = 'com.heliumhelper.passwords';
const NATIVE_TIMEOUT_MS = 30000;
const enc = new TextEncoder();
const dec = new TextDecoder();

class AppError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

// ------------------------------------------------------------------ crypto helpers
function toB64(bytes) {
  let s = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(s);
}

function fromB64(str) {
  const bin = atob(String(str || ''));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function randomBytes(n) {
  const b = new Uint8Array(n);
  crypto.getRandomValues(b);
  return b;
}

async function deriveKey(master, salt, iterations) {
  const base = await crypto.subtle.importKey('raw', enc.encode(master), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', salt, iterations, hash: 'SHA-256' },
    base,
    { name: 'AES-GCM', length: 256 },
    true,
    ['encrypt', 'decrypt']
  );
}

async function exportKey(key) {
  return toB64(new Uint8Array(await crypto.subtle.exportKey('raw', key)));
}

async function importKey(b64) {
  return crypto.subtle.importKey('raw', fromB64(b64), { name: 'AES-GCM' }, true, ['encrypt', 'decrypt']);
}

async function encryptJson(key, obj) {
  const iv = randomBytes(12);
  const data = enc.encode(JSON.stringify(obj));
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, data);
  return { iv: toB64(iv), ct: toB64(new Uint8Array(ct)) };
}

async function decryptJson(key, env) {
  const pt = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: fromB64(env.iv) },
    key,
    fromB64(env.ct)
  );
  return JSON.parse(dec.decode(pt));
}

// ------------------------------------------------------------------ storage helpers
async function getEnvelope() {
  const o = await chrome.storage.local.get(VAULT_KEY);
  return o[VAULT_KEY] || null;
}

async function saveEnvelope(env) {
  await chrome.storage.local.set({ [VAULT_KEY]: env });
}

async function getSessionKey() {
  const o = await chrome.storage.session.get(SESSION_KEY);
  if (!o[SESSION_KEY]) return null;
  try {
    return await importKey(o[SESSION_KEY]);
  } catch {
    return null;
  }
}

async function setSessionKey(key) {
  await chrome.storage.session.set({ [SESSION_KEY]: await exportKey(key) });
}

async function clearSessionKey() {
  await chrome.storage.session.remove(SESSION_KEY);
}

// Кандидат «Сохранить пароль?» для вкладки: живёт в памяти браузера до
// подтверждения, отказа, перехода на другой ресурс или истечения TTL.
async function getPending(tabId) {
  const k = PENDING_PREFIX + String(tabId);
  const o = await chrome.storage.session.get(k);
  const p = o[k];
  if (!p) return null;
  if (!p.ts || Date.now() - p.ts > PENDING_TTL_MS) {
    await chrome.storage.session.remove(k);
    return null;
  }
  return p;
}

async function setPending(tabId, pending) {
  await chrome.storage.session.set({ [PENDING_PREFIX + String(tabId)]: pending });
}

async function clearPending(tabId) {
  await chrome.storage.session.remove(PENDING_PREFIX + String(tabId));
}

// ------------------------------------------------------------------ native messaging (Login Data)
function callNative(message) {
  return new Promise((resolve) => {
    let done = false;
    let timer = 0;
    const finish = (value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve(value);
    };
    try {
      if (!chrome.runtime.sendNativeMessage) return finish(null);
      timer = setTimeout(() => finish(null), NATIVE_TIMEOUT_MS);
      chrome.runtime.sendNativeMessage(NATIVE_HOST, message, (response) => {
        const err = chrome.runtime.lastError;
        if (err || !response || response.ok === false) return finish(null);
        finish(response);
      });
    } catch {
      finish(null);
    }
  });
}

async function requireKey() {
  const key = await getSessionKey();
  if (!key) throw new AppError('LOCKED', 'Хранилище заблокировано. Введите мастер-пароль.');
  return key;
}

async function readVault() {
  const key = await requireKey();
  const env = await getEnvelope();
  if (!env) throw new AppError('NOT_CONFIGURED', 'Хранилище ещё не создано.');
  try {
    const data = await decryptJson(key, env);
    if (!data || !Array.isArray(data.entries)) data.entries = [];
    return { data, key, env };
  } catch {
    await clearSessionKey();
    throw new AppError('LOCKED', 'Не удалось открыть хранилище. Введите мастер-пароль заново.');
  }
}

async function writeVault(key, env, data) {
  const blob = await encryptJson(key, data);
  await saveEnvelope({ ...env, ...blob });
}

// ------------------------------------------------------------------ validation helpers
function normalizeUrl(raw) {
  let s = String(raw || '').trim();
  if (!s) throw new AppError('BAD_URL', 'Укажите адрес сайта, например https://example.com');
  if (/\s/.test(s)) throw new AppError('BAD_URL', 'Адрес сайта не должен содержать пробелы.');
  if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(s)) s = 'https://' + s;
  let u;
  try {
    u = new URL(s);
  } catch {
    throw new AppError('BAD_URL', 'Некорректный адрес сайта.');
  }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') {
    throw new AppError('BAD_URL', 'Адрес должен начинаться с http:// или https://');
  }
  if (!u.hostname) throw new AppError('BAD_URL', 'Некорректный адрес сайта.');
  return u.href;
}

function hostOf(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    return u.hostname.toLowerCase();
  } catch {
    return '';
  }
}

function originOf(url) {
  try {
    const u = new URL(url);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return '';
    return u.origin.toLowerCase();
  } catch {
    return '';
  }
}

/** Запись для example.com заполняется на example.com и его поддоменах. */
function hostMatches(entryUrl, pageHost) {
  const h = hostOf(entryUrl);
  const p = String(pageHost || '').toLowerCase();
  if (!h || !p) return false;
  if (h === p) return true;
  if (/^[0-9.]+$/.test(h) || h.includes(':')) return false;
  return p.endsWith('.' + h);
}

function normForCompare(url) {
  try {
    const u = new URL(url);
    const path = u.pathname.replace(/\/+$/, '');
    return (u.protocol + '//' + u.host.toLowerCase() + path + u.search).toLowerCase();
  } catch {
    return String(url || '').toLowerCase();
  }
}

function cleanEntryInput(input) {
  if (!input || typeof input !== 'object') throw new AppError('BAD_ENTRY', 'Некорректная запись.');
  const url = normalizeUrl(input.url);
  const username = String(input.username || '').trim().slice(0, 512);
  const password = String(input.password || '');
  const note = String(input.note || '').slice(0, 4000);
  if (!password) throw new AppError('BAD_PASSWORD', 'Введите пароль.');
  return { url, username, password, note };
}

function publicEntry(e) {
  return {
    id: e.id,
    url: e.url,
    host: hostOf(e.url),
    username: e.username || '',
    password: e.password || '',
    note: e.note || '',
    createdAt: e.createdAt || 0,
    updatedAt: e.updatedAt || 0,
  };
}

function isExtensionPage(sender) {
  return !!(
    sender &&
    sender.id === chrome.runtime.id &&
    typeof sender.url === 'string' &&
    sender.url.startsWith(chrome.runtime.getURL(''))
  );
}

function requireExtensionPage(sender) {
  if (!isExtensionPage(sender)) throw new AppError('FORBIDDEN', 'Действие доступно только из окон расширения.');
}

function sortEntries(entries) {
  return entries.sort((a, b) => {
    const h = (hostOf(a.url) || '').localeCompare(hostOf(b.url) || '', 'ru');
    if (h !== 0) return h;
    return (a.username || '').localeCompare(b.username || '', 'ru');
  });
}

// ------------------------------------------------------------------ operations
async function computeStatus() {
  const env = await getEnvelope();
  if (!env) return { configured: false, unlocked: false, count: 0 };
  const key = await getSessionKey();
  if (!key) return { configured: true, unlocked: false, count: 0 };
  try {
    const data = await decryptJson(key, env);
    return { configured: true, unlocked: true, count: (data.entries || []).length };
  } catch {
    await clearSessionKey();
    return { configured: true, unlocked: false, count: 0 };
  }
}

async function handleSetup(msg) {
  const env = await getEnvelope();
  if (env) throw new AppError('ALREADY_CONFIGURED', 'Хранилище уже создано. Разблокируйте его мастер-паролем.');
  const master = String(msg.master || '');
  if (master.length < 8) throw new AppError('WEAK_MASTER', 'Мастер-пароль должен быть не короче 8 символов.');
  if (master.length > 256) throw new AppError('BAD_MASTER', 'Слишком длинный мастер-пароль.');
  const salt = randomBytes(16);
  const key = await deriveKey(master, salt, ITERATIONS);
  const now = Date.now();
  const blob = await encryptJson(key, { entries: [], createdAt: now, updatedAt: now });
  await saveEnvelope({ v: 1, kdf: { salt: toB64(salt), iterations: ITERATIONS }, ...blob });
  await setSessionKey(key);
  return { status: await computeStatus() };
}

async function handleUnlock(msg) {
  const env = await getEnvelope();
  if (!env) throw new AppError('NOT_CONFIGURED', 'Хранилище ещё не создано.');
  const master = String(msg.master || '');
  if (!master) throw new AppError('BAD_MASTER', 'Введите мастер-пароль.');
  const salt = fromB64(env.kdf && env.kdf.salt);
  const iterations = (env.kdf && env.kdf.iterations) || ITERATIONS;
  const key = await deriveKey(master, salt, iterations);
  try {
    await decryptJson(key, env);
  } catch {
    await new Promise((r) => setTimeout(r, 300));
    throw new AppError('BAD_MASTER', 'Неверный мастер-пароль.');
  }
  await setSessionKey(key);
  return { status: await computeStatus() };
}

async function handleList(msg, sender) {
  requireExtensionPage(sender);
  const { data } = await readVault();
  const q = String(msg.query || '').trim().toLowerCase();
  const entries = data.entries
    .filter((e) => {
      if (!q) return true;
      return (
        (hostOf(e.url) || '').includes(q) ||
        String(e.url || '').toLowerCase().includes(q) ||
        String(e.username || '').toLowerCase().includes(q) ||
        String(e.note || '').toLowerCase().includes(q)
      );
    })
    .map(publicEntry);
  sortEntries(entries);
  return { entries, count: data.entries.length };
}

async function handleSave(msg, sender) {
  requireExtensionPage(sender);
  const input = msg.entry || {};
  const clean = cleanEntryInput(input);
  const { data, key, env } = await readVault();
  const id = input.id ? String(input.id) : null;
  const existing = id ? data.entries.find((e) => e.id === id) : null;
  const oldRef = existing
    ? { url: existing.url, username: String(existing.username || '') }
    : null;
  const duplicate = data.entries.find(
    (e) =>
      (!existing || e.id !== existing.id) &&
      normForCompare(e.url) === normForCompare(clean.url) &&
      String(e.username || '') === clean.username
  );
  if (duplicate) throw new AppError('DUPLICATE', 'Пароль для этого сайта и логина уже сохранён.');
  const now = Date.now();
  let entry;
  if (existing) {
    entry = { ...existing, ...clean, updatedAt: now };
    Object.assign(existing, entry);
  } else {
    entry = { id: crypto.randomUUID(), ...clean, createdAt: now, updatedAt: now };
    data.entries.push(entry);
  }
  await writeVault(key, env, data);
  // Дублируем изменение в Login Data, чтобы пароль был доступен классическому
  // автозаполнению Helium. Если native host недоступен, запись остаётся в
  // хранилище расширения.
  if (
    oldRef &&
    (hostOf(oldRef.url) !== hostOf(entry.url) || oldRef.username !== String(entry.username || ''))
  ) {
    await callNative({ action: 'remove', url: oldRef.url, username: oldRef.username });
  }
  await callNative({
    action: 'save',
    url: entry.url,
    username: String(entry.username || ''),
    password: String(entry.password || ''),
  });
  return { entry: publicEntry(entry) };
}

async function handleDelete(msg, sender) {
  requireExtensionPage(sender);
  const id = String(msg.id || '');
  const { data, key, env } = await readVault();
  const before = data.entries.length;
  const target = data.entries.find((e) => e.id === id) || null;
  data.entries = data.entries.filter((e) => e.id !== id);
  if (data.entries.length === before) throw new AppError('NOT_FOUND', 'Запись не найдена — возможно, она уже удалена.');
  await writeVault(key, env, data);
  if (target) {
    await callNative({
      action: 'remove',
      url: target.url,
      username: String(target.username || ''),
    });
  }
  return { deleted: true, status: await computeStatus() };
}

// ---- предложение сохранить пароль после отправки формы входа
async function handleLoginSubmitted(msg, sender) {
  const tab = sender && sender.tab;
  if (!tab || !Number.isInteger(tab.id) || tab.id < 0) return { offer: false };
  const tabUrl = String((sender && sender.url) || tab.url || '');
  const pageHost = hostOf(tabUrl);
  const pageOrigin = originOf(tabUrl);
  if (!pageHost || !pageOrigin) return { offer: false };
  const password = String(msg.password || '');
  if (!password || password.length > 4096) return { offer: false };
  const username = String(msg.username || '').trim().slice(0, 512);
  const env = await getEnvelope();
  if (!env) return { offer: false, reason: 'not-configured' };
  const key = await getSessionKey();
  if (!key) return { offer: false, reason: 'locked' };
  let data;
  try {
    data = await decryptJson(key, env);
    if (!data || !Array.isArray(data.entries)) data.entries = [];
  } catch {
    await clearSessionKey();
    return { offer: false, reason: 'locked' };
  }
  let cleanUrl;
  try {
    const u = new URL(tabUrl);
    u.hash = '';
    cleanUrl = normalizeUrl(u.href);
  } catch {
    cleanUrl = normalizeUrl(tabUrl);
  }
  const entries = data.entries;
  const sameHost = entries.filter((e) => hostMatches(e.url, pageHost));
  const exact = sameHost.find(
    (e) => String(e.username || '') === username && String(e.password || '') === password
  );
  if (exact) {
    await clearPending(tab.id);
    return { offer: false, reason: 'exists' };
  }
  let existing = sameHost.find((e) => String(e.username || '') === username) || null;
  let action = existing ? 'update' : 'new';
  // Сверяемся с Login Data: если пароль уже сохранён в профиле Helium (например,
  // через окно «Пароли Helium» или классический менеджер), не предлагаем его
  // сохранять повторно, а подтягиваем запись в хранилище расширения.
  const nat = await callNative({ action: 'check', url: cleanUrl, username, password });
  if (nat && nat.exists) {
    try {
      const now = Date.now();
      if (existing) {
        if (existing.password !== password) {
          existing.password = password;
          existing.updatedAt = now;
          await writeVault(key, env, data);
        }
      } else {
        entries.push({
          id: crypto.randomUUID(),
          url: cleanUrl,
          username,
          password,
          note: '',
          createdAt: now,
          updatedAt: now,
        });
        await writeVault(key, env, data);
      }
    } catch {
      /* хранилище расширения — вспомогательное */
    }
    await clearPending(tab.id);
    return { offer: false, reason: 'exists' };
  }
  if (nat && nat.action === 'update') action = 'update';
  const pending = {
    token: crypto.randomUUID(),
    host: pageHost,
    origin: pageOrigin,
    url: cleanUrl,
    username,
    password,
    action,
    targetId: existing ? existing.id : null,
    ts: Date.now(),
  };
  await setPending(tab.id, pending);
  return {
    offer: true,
    token: pending.token,
    action: pending.action,
    host: pending.host,
    username: pending.username,
  };
}

async function handlePendingOffer(msg, sender) {
  const tab = sender && sender.tab;
  if (!tab || !Number.isInteger(tab.id) || tab.id < 0) return { offer: false };
  const curOrigin = originOf((sender && sender.url) || tab.url || '');
  if (!curOrigin) return { offer: false };
  const pending = await getPending(tab.id);
  if (!pending) return { offer: false };
  // Пароль из формы отдаём только той же странице (схема + хост + порт):
  // после перехода на другой сайт или порт отложенное предложение сбрасывается.
  if (!pending.origin || pending.origin !== curOrigin) {
    await clearPending(tab.id);
    return { offer: false };
  }
  return {
    offer: true,
    token: pending.token,
    action: pending.action,
    host: pending.host,
    username: pending.username,
    password: pending.password,
  };
}

async function handleSaveFromPage(msg, sender) {
  const tab = sender && sender.tab;
  if (!tab || !Number.isInteger(tab.id) || tab.id < 0) {
    throw new AppError('NO_TAB', 'Нет активной вкладки.');
  }
  const pageUrl = String((sender && sender.url) || tab.url || '');
  if (!hostOf(pageUrl)) {
    throw new AppError('BAD_TAB', 'Сохранять пароли можно только на сайтах http:// и https://.');
  }
  const pending = await getPending(tab.id);
  if (!pending || !msg.token || String(msg.token) !== pending.token) {
    throw new AppError('STALE', 'Предложение сохранить пароль устарело. Войдите на сайт ещё раз.');
  }
  if (!pending.origin || pending.origin !== originOf(pageUrl)) {
    await clearPending(tab.id);
    throw new AppError('STALE', 'Предложение сохранить пароль устарело. Войдите на сайт ещё раз.');
  }
  const username =
    msg.username === undefined
      ? pending.username
      : String(msg.username || '').trim().slice(0, 512);
  const password = msg.password === undefined ? pending.password : String(msg.password || '');
  if (!password) throw new AppError('BAD_PASSWORD', 'Введите пароль.');
  if (password.length > 4096) throw new AppError('BAD_PASSWORD', 'Слишком длинный пароль.');
  const { data, key, env } = await readVault();
  const now = Date.now();
  const entries = data.entries;
  let entry =
    entries.find(
      (e) => hostMatches(e.url, pending.host) && String(e.username || '') === username
    ) || null;
  let action;
  if (entry) {
    entry.password = password;
    entry.updatedAt = now;
    action = 'updated';
  } else {
    entry = {
      id: crypto.randomUUID(),
      url: normalizeUrl(pending.url),
      username,
      password,
      note: '',
      createdAt: now,
      updatedAt: now,
    };
    entries.push(entry);
    action = 'saved';
  }
  await writeVault(key, env, data);
  await clearPending(tab.id);
  // Обновляем и Login Data профиля Helium, чтобы пароль подхватило
  // классическое автозаполнение Chrome.
  const nat = await callNative({
    action: 'save',
    url: entry.url,
    username: String(entry.username || ''),
    password,
  });
  return {
    saved: true,
    action,
    entry: publicEntry(entry),
    loginDataSynced: !!nat && !nat.queued,
    loginDataQueued: !!(nat && nat.queued),
  };
}

async function handleDismissSave(msg, sender) {
  const tab = sender && sender.tab;
  if (!tab || !Number.isInteger(tab.id) || tab.id < 0) return { dismissed: false };
  const pending = await getPending(tab.id);
  if (pending && msg.token && String(msg.token) === pending.token) {
    await clearPending(tab.id);
    return { dismissed: true };
  }
  return { dismissed: false };
}

async function handleOpenVault() {
  await chrome.tabs.create({ url: chrome.runtime.getURL('vault.html') });
  return { opened: true };
}

// ------------------------------------------------------------------ dispatch
const handlers = {
  'bh:status': async () => computeStatus(),
  'bh:setup': (msg) => handleSetup(msg),
  'bh:unlock': (msg) => handleUnlock(msg),
  'bh:lock': async () => {
    await clearSessionKey();
    return { status: await computeStatus() };
  },
  'bh:list': (msg, sender) => handleList(msg, sender),
  'bh:save': (msg, sender) => handleSave(msg, sender),
  'bh:delete': (msg, sender) => handleDelete(msg, sender),
  'bh:login-submitted': (msg, sender) => handleLoginSubmitted(msg, sender),
  'bh:pending-offer': (msg, sender) => handlePendingOffer(msg, sender),
  'bh:save-from-page': (msg, sender) => handleSaveFromPage(msg, sender),
  'bh:dismiss-save': (msg, sender) => handleDismissSave(msg, sender),
  'bh:open-vault': () => handleOpenVault(),
};

if (chrome.tabs && chrome.tabs.onRemoved) {
  chrome.tabs.onRemoved.addListener((tabId) => {
    clearPending(tabId).catch(() => {});
  });
}

// Если после прошлого запуска осталась очередь записи в Login Data,
// ping запустит фоновый синхронизатор, который допишет её после закрытия Helium.
if (chrome.runtime.onStartup) {
  chrome.runtime.onStartup.addListener(() => {
    callNative({ action: 'ping' });
  });
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg.type !== 'string' || !Object.prototype.hasOwnProperty.call(handlers, msg.type)) {
    return undefined;
  }
  Promise.resolve()
    .then(() => handlers[msg.type](msg, sender))
    .then(
      (result) => sendResponse({ ok: true, ...(result || {}) }),
      (err) =>
        sendResponse({
          ok: false,
          code: (err && err.code) || 'ERROR',
          error: (err && err.message) || String(err),
        })
    );
  return true;
});
