'use strict';

const $ = (id) => document.getElementById(id);

const setupView = $('setupView');
const lockView = $('lockView');
const mainView = $('mainView');
const statusText = $('statusText');
const lockBtn = $('lockBtn');

const searchInput = $('search');
const listEl = $('list');
const countLabel = $('countLabel');
const listMsg = $('listMsg');
const newBtn = $('newBtn');

const editorTitle = $('editorTitle');
const editorHint = $('editorHint');
const siteInput = $('siteInput');
const loginInput = $('loginInput');
const passInput = $('passInput');
const noteInput = $('noteInput');
const showCheck = $('showCheck');
const genBtn = $('genBtn');
const copyLoginBtn = $('copyLoginBtn');
const copyPassBtn = $('copyPassBtn');
const saveBtn = $('saveBtn');
const delBtn = $('delBtn');
const editorMsg = $('editorMsg');

let entries = [];
let selectedId = null;
let mode = 'empty'; // empty | new | edit
let busy = false;

function send(msg) {
  return chrome.runtime.sendMessage(msg).catch((e) => ({ ok: false, code: 'ERROR', error: String(e) }));
}

function setListMsg(text, tone) {
  listMsg.textContent = text || '';
  listMsg.className = 'msg' + (tone ? ' ' + tone : '');
}

function setEditorMsg(text, tone) {
  editorMsg.textContent = text || '';
  editorMsg.className = 'msg' + (tone ? ' ' + tone : '');
}

function plural(n, one, few, many) {
  const n10 = n % 10;
  const n100 = n % 100;
  if (n10 === 1 && n100 !== 11) return one;
  if (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14)) return few;
  return many;
}

function formatDate(ts) {
  if (!ts) return '';
  try {
    return new Date(ts).toLocaleString('ru-RU', {
      day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
    });
  } catch {
    return '';
  }
}

// ------------------------------------------------------------------ views
function hideAllViews() {
  setupView.hidden = true;
  lockView.hidden = true;
  mainView.hidden = true;
}

function clearEditorFields() {
  siteInput.value = '';
  loginInput.value = '';
  passInput.value = '';
  noteInput.value = '';
  showCheck.checked = false;
  passInput.type = 'password';
}

function showSetup() {
  hideAllViews();
  setupView.hidden = false;
  lockBtn.hidden = true;
  statusText.textContent = 'Хранилище не создано';
  entries = [];
  selectedId = null;
  mode = 'empty';
  clearEditorFields();
  setEditorMsg('', '');
  $('setupMaster').value = '';
  $('setupRepeat').value = '';
  $('setupMsg').textContent = '';
  $('setupMsg').className = 'msg';
  setTimeout(() => $('setupMaster').focus(), 30);
}

function showLock() {
  hideAllViews();
  lockView.hidden = false;
  lockBtn.hidden = true;
  statusText.textContent = 'Заблокировано';
  entries = [];
  selectedId = null;
  mode = 'empty';
  clearEditorFields();
  updateEditorState();
  renderList();
  setListMsg('', '');
  setEditorMsg('', '');
  $('unlockMaster').value = '';
  setMsgEl($('unlockMsg'), '', '');
  setTimeout(() => $('unlockMaster').focus(), 30);
}

function setMsgEl(el, text, tone) {
  el.textContent = text || '';
  el.className = 'msg' + (tone ? ' ' + tone : '');
}

function showMain() {
  hideAllViews();
  mainView.hidden = false;
  lockBtn.hidden = false;
  if (mode === 'empty') showEmptyEditor();
  updateEditorState();
}

function applyStatus(st) {
  if (!st) {
    statusText.textContent = 'Нет связи с расширением';
    return;
  }
  if (st.configured && st.unlocked) {
    statusText.textContent = 'Разблокировано · записей: ' + (st.count || 0);
    const wasHidden = mainView.hidden;
    showMain();
    if (wasHidden) {
      // После разблокировки показываем список и пустой редактор.
      if (!entries.length) {
        selectedId = null;
        mode = 'empty';
        showEmptyEditor();
      }
      reloadList(undefined);
    }
  } else if (st.configured) {
    showLock();
  } else {
    showSetup();
  }
}

async function refreshStatus() {
  const st = await send({ type: 'bh:status' });
  if (!st || !st.ok) {
    statusText.textContent = 'Ошибка расширения';
    return;
  }
  applyStatus(st);
}

// ------------------------------------------------------------------ list
function updateCount() {
  const n = entries.length;
  countLabel.textContent = n + ' ' + plural(n, 'запись', 'записи', 'записей');
}

function renderList() {
  const q = searchInput.value.trim().toLowerCase();
  const visible = entries.filter((e) => {
    if (!q) return true;
    return (
      (e.host || '').toLowerCase().includes(q) ||
      (e.url || '').toLowerCase().includes(q) ||
      (e.username || '').toLowerCase().includes(q) ||
      (e.note || '').toLowerCase().includes(q)
    );
  });
  listEl.textContent = '';
  for (const entry of visible) {
    const row = document.createElement('div');
    row.className = 'row' + (entry.id === selectedId ? ' selected' : '');
    row.tabIndex = 0;
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', entry.id === selectedId ? 'true' : 'false');
    row.dataset.id = entry.id;

    const host = document.createElement('span');
    host.className = 'row-host';
    host.textContent = entry.host || entry.url || '—';
    const user = document.createElement('span');
    user.className = 'row-user';
    user.textContent = entry.username || '(без логина)';
    row.append(host, user);

    row.addEventListener('click', () => selectEntry(entry.id));
    row.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        selectEntry(entry.id);
      }
    });
    listEl.appendChild(row);
  }
  if (entries.length && !visible.length) {
    setListMsg('Ничего не найдено по запросу «' + searchInput.value.trim() + '».', 'warn');
  }
}

async function reloadList(preferSelectId) {
  const res = await send({ type: 'bh:list' });
  if (!res || !res.ok) {
    if (res && (res.code === 'LOCKED' || res.code === 'NOT_CONFIGURED')) {
      await refreshStatus();
      return false;
    }
    setListMsg((res && res.error) || 'Не удалось загрузить список.', 'err');
    entries = [];
    updateCount();
    renderList();
    return false;
  }
  entries = res.entries || [];
  if (preferSelectId !== undefined) selectedId = preferSelectId;
  if (selectedId && !entries.some((e) => e.id === selectedId)) selectedId = null;
  if (entries.length) setListMsg('', '');
  statusText.textContent = 'Разблокировано · записей: ' + (res.count || 0);
  updateCount();
  renderList();
  return true;
}

// ------------------------------------------------------------------ editor
function updateEditorState() {
  const editable = !busy && (mode === 'new' || mode === 'edit');
  siteInput.disabled = !editable;
  loginInput.disabled = !editable;
  passInput.disabled = !editable;
  noteInput.disabled = !editable;
  showCheck.disabled = !editable;
  genBtn.disabled = !editable;
  copyLoginBtn.disabled = !editable;
  copyPassBtn.disabled = !editable;
  saveBtn.disabled = !editable;
  delBtn.disabled = busy || mode !== 'edit' || !selectedId;
  newBtn.disabled = busy;
}

function showEmptyEditor(title, hint) {
  mode = 'empty';
  selectedId = null;
  clearEditorFields();
  editorTitle.textContent = title || 'Выберите запись';
  editorHint.textContent = hint || 'Выберите пароль слева или нажмите «Новый пароль».';
  setEditorMsg('', '');
  updateEditorState();
}

function selectEntry(id) {
  if (busy) return;
  const entry = entries.find((e) => e.id === id);
  if (!entry) return;
  selectedId = id;
  mode = 'edit';
  clearEditorFields();
  siteInput.value = entry.url || '';
  loginInput.value = entry.username || '';
  passInput.value = entry.password || '';
  noteInput.value = entry.note || '';
  editorTitle.textContent = entry.host || 'Запись';
  editorHint.textContent =
    'Сохранённый пароль для ' + (entry.host || entry.url || '') +
    (entry.updatedAt ? ' · изменён ' + formatDate(entry.updatedAt) : '');
  setEditorMsg('', '');
  updateEditorState();
  renderList();
}

function newEntry() {
  if (busy) return;
  selectedId = null;
  mode = 'new';
  clearEditorFields();
  editorTitle.textContent = 'Новый пароль';
  editorHint.textContent = 'Укажите адрес сайта, логин и пароль, затем нажмите «Сохранить».';
  setEditorMsg('', '');
  updateEditorState();
  renderList();
  siteInput.focus();
}

async function saveEntry() {
  if (busy || !(mode === 'new' || mode === 'edit')) return;
  const entry = {
    url: siteInput.value,
    username: loginInput.value,
    password: passInput.value,
    note: noteInput.value,
  };
  if (mode === 'edit' && selectedId) entry.id = selectedId;
  if (!entry.url.trim()) {
    setEditorMsg('Укажите адрес сайта, например https://example.com', 'warn');
    siteInput.focus();
    return;
  }
  if (!entry.password) {
    setEditorMsg('Введите пароль.', 'warn');
    passInput.focus();
    return;
  }
  busy = true;
  updateEditorState();
  setEditorMsg('Сохраняю…', '');
  let res;
  try {
    res = await send({ type: 'bh:save', entry });
  } finally {
    busy = false;
  }
  if (!res || !res.ok) {
    if (res && (res.code === 'LOCKED' || res.code === 'NOT_CONFIGURED')) {
      await refreshStatus();
      return;
    }
    setEditorMsg((res && res.error) || 'Не удалось сохранить пароль.', 'err');
    updateEditorState();
    return;
  }
  const saved = res.entry;
  await reloadList(saved.id);
  const fresh = entries.find((e) => e.id === saved.id) || saved;
  selectedId = fresh.id;
  mode = 'edit';
  clearEditorFields();
  siteInput.value = fresh.url || '';
  loginInput.value = fresh.username || '';
  passInput.value = fresh.password || '';
  noteInput.value = fresh.note || '';
  editorTitle.textContent = fresh.host || 'Запись';
  editorHint.textContent = 'Сохранённый пароль для ' + (fresh.host || fresh.url || '');
  setEditorMsg('Пароль сохранён.', 'ok');
  updateEditorState();
  renderList();
}

async function deleteEntry() {
  if (busy || mode !== 'edit' || !selectedId) return;
  const entry = entries.find((e) => e.id === selectedId);
  const label = entry ? (entry.username ? entry.username + ' на ' + entry.host : entry.host) : '';
  if (!confirm('Удалить пароль' + (label ? ' для ' + label : '') + '? Это действие нельзя отменить.')) return;
  busy = true;
  updateEditorState();
  let res;
  try {
    res = await send({ type: 'bh:delete', id: selectedId });
  } finally {
    busy = false;
  }
  if (!res || !res.ok) {
    if (res && (res.code === 'LOCKED' || res.code === 'NOT_CONFIGURED')) {
      await refreshStatus();
      return;
    }
    setEditorMsg((res && res.error) || 'Не удалось удалить пароль.', 'err');
    updateEditorState();
    return;
  }
  selectedId = null;
  await reloadList(null);
  showEmptyEditor();
  setListMsg('Пароль удалён.', 'ok');
}

function generatePassword(length = 20) {
  const upper = 'ABCDEFGHJKLMNPQRSTUVWXYZ';
  const lower = 'abcdefghijkmnopqrstuvwxyz';
  const digits = '23456789';
  const symbols = '!@#$%^&*-_=+?';
  const all = upper + lower + digits + symbols;
  const sets = [upper, lower, digits, symbols];
  const out = [];
  for (const set of sets) {
    const r = new Uint32Array(1);
    crypto.getRandomValues(r);
    out.push(set[r[0] % set.length]);
  }
  const rest = new Uint32Array(length - out.length);
  crypto.getRandomValues(rest);
  for (let i = 0; i < rest.length; i++) out.push(all[rest[i] % all.length]);
  // Перемешиваем Фишером — Йетсом.
  for (let i = out.length - 1; i > 0; i--) {
    const r = new Uint32Array(1);
    crypto.getRandomValues(r);
    const j = r[0] % (i + 1);
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out.join('').slice(0, length);
}

async function copyValue(value, what) {
  if (!value) {
    setEditorMsg('Нечего копировать: поле «' + what + '» пустое.', 'warn');
    return;
  }
  try {
    await navigator.clipboard.writeText(value);
    setEditorMsg(what + ' скопирован в буфер обмена.', 'ok');
  } catch (e) {
    setEditorMsg('Не удалось скопировать: ' + e, 'err');
  }
}

// ------------------------------------------------------------------ events
$('setupBtn').addEventListener('click', async () => {
  const master = $('setupMaster').value;
  const repeat = $('setupRepeat').value;
  const msgEl = $('setupMsg');
  if (master.length < 8) {
    setMsgEl(msgEl, 'Мастер-пароль должен быть не короче 8 символов.', 'warn');
    $('setupMaster').focus();
    return;
  }
  if (master !== repeat) {
    setMsgEl(msgEl, 'Пароли не совпадают. Повторите мастер-пароль точно так же.', 'warn');
    $('setupRepeat').focus();
    return;
  }
  $('setupBtn').disabled = true;
  setMsgEl(msgEl, 'Создаю хранилище…', '');
  try {
    const res = await send({ type: 'bh:setup', master });
    if (res && res.ok) applyStatus(res.status);
    else setMsgEl(msgEl, (res && res.error) || 'Не удалось создать хранилище.', 'err');
  } finally {
    $('setupBtn').disabled = false;
  }
});
$('setupRepeat').addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter') $('setupBtn').click();
});

async function doUnlock() {
  const master = $('unlockMaster').value;
  const msgEl = $('unlockMsg');
  if (!master) {
    setMsgEl(msgEl, 'Введите мастер-пароль.', 'warn');
    $('unlockMaster').focus();
    return;
  }
  $('unlockBtn').disabled = true;
  setMsgEl(msgEl, 'Проверяю мастер-пароль…', '');
  try {
    const res = await send({ type: 'bh:unlock', master });
    if (res && res.ok) applyStatus(res.status);
    else {
      setMsgEl(msgEl, (res && res.error) || 'Не удалось разблокировать хранилище.', 'err');
      $('unlockMaster').select();
    }
  } finally {
    $('unlockBtn').disabled = false;
  }
}
$('unlockBtn').addEventListener('click', doUnlock);
$('unlockMaster').addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter') doUnlock();
});

lockBtn.addEventListener('click', async () => {
  const res = await send({ type: 'bh:lock' });
  if (res && res.ok) applyStatus(res.status);
  else showLock();
});

searchInput.addEventListener('input', renderList);

newBtn.addEventListener('click', newEntry);
saveBtn.addEventListener('click', saveEntry);
delBtn.addEventListener('click', deleteEntry);

showCheck.addEventListener('change', () => {
  passInput.type = showCheck.checked ? 'text' : 'password';
});

genBtn.addEventListener('click', () => {
  if (busy || !(mode === 'new' || mode === 'edit')) return;
  passInput.value = generatePassword(20);
  showCheck.checked = true;
  passInput.type = 'text';
  setEditorMsg('Сгенерирован пароль из 20 символов — сохраните запись.', 'ok');
});

copyLoginBtn.addEventListener('click', () => copyValue(loginInput.value, 'Логин'));
copyPassBtn.addEventListener('click', () => copyValue(passInput.value, 'Пароль'));

passInput.addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter' && !busy) {
    ev.preventDefault();
    saveEntry();
  }
});

document.addEventListener('keydown', (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && !ev.altKey) {
    const k = ev.key.toLowerCase();
    if (k === 'f' && !mainView.hidden) {
      ev.preventDefault();
      searchInput.focus();
      searchInput.select();
    } else if (k === 'n' && !mainView.hidden) {
      ev.preventDefault();
      newEntry();
    } else if (k === 's' && !mainView.hidden) {
      ev.preventDefault();
      saveEntry();
    }
  }
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'session' || !changes.bhSessionKey) return;
  if (!changes.bhSessionKey.newValue) {
    if (!mainView.hidden || !setupView.hidden) {
      if (!lockView.hidden) return;
      showLock();
    }
  } else if (!lockView.hidden) {
    refreshStatus();
  }
});

refreshStatus();
