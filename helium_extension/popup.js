'use strict';

const $ = (id) => document.getElementById(id);

const views = {
  setup: $('setupView'),
  lock: $('lockView'),
  main: $('mainView'),
};

function send(msg) {
  return chrome.runtime.sendMessage(msg).catch((e) => ({ ok: false, error: String(e) }));
}

function setMsg(el, text, tone) {
  el.textContent = text || '';
  el.className = 'msg' + (tone ? ' ' + tone : '');
}

function showView(name) {
  for (const key of Object.keys(views)) views[key].hidden = key !== name;
}

function applyStatus(st) {
  if (!st || !st.ok) {
    $('statusText').textContent = 'Нет связи с хранилищем';
    return;
  }
  if (st.configured && st.unlocked) {
    $('statusText').textContent = 'Разблокировано';
    $('countText').textContent = 'Паролей сохранено: ' + (st.count || 0);
    showView('main');
  } else if (st.configured) {
    $('statusText').textContent = 'Заблокировано';
    showView('lock');
    $('unlockMaster').value = '';
    setMsg($('unlockMsg'), '', '');
    setTimeout(() => $('unlockMaster').focus(), 30);
  } else {
    $('statusText').textContent = 'Хранилище не создано';
    showView('setup');
    $('setupMaster').value = '';
    $('setupRepeat').value = '';
    setMsg($('setupMsg'), '', '');
    setTimeout(() => $('setupMaster').focus(), 30);
  }
}

async function refreshStatus() {
  const st = await send({ type: 'bh:status' });
  if (!st || !st.ok) {
    $('statusText').textContent = 'Ошибка расширения';
    return;
  }
  applyStatus(st);
}

$('setupBtn').addEventListener('click', async () => {
  const master = $('setupMaster').value;
  const repeat = $('setupRepeat').value;
  if (master.length < 8) {
    setMsg($('setupMsg'), 'Мастер-пароль должен быть не короче 8 символов.', 'warn');
    $('setupMaster').focus();
    return;
  }
  if (master !== repeat) {
    setMsg($('setupMsg'), 'Пароли не совпадают. Повторите мастер-пароль точно так же.', 'warn');
    $('setupRepeat').focus();
    return;
  }
  $('setupBtn').disabled = true;
  setMsg($('setupMsg'), 'Создаю хранилище…', '');
  try {
    const res = await send({ type: 'bh:setup', master });
    if (res && res.ok) applyStatus(res.status);
    else setMsg($('setupMsg'), (res && res.error) || 'Не удалось создать хранилище.', 'err');
  } finally {
    $('setupBtn').disabled = false;
  }
});

async function doUnlock() {
  const master = $('unlockMaster').value;
  if (!master) {
    setMsg($('unlockMsg'), 'Введите мастер-пароль.', 'warn');
    $('unlockMaster').focus();
    return;
  }
  $('unlockBtn').disabled = true;
  setMsg($('unlockMsg'), 'Проверяю мастер-пароль…', '');
  try {
    const res = await send({ type: 'bh:unlock', master });
    if (res && res.ok) applyStatus(res.status);
    else {
      setMsg($('unlockMsg'), (res && res.error) || 'Не удалось разблокировать.', 'err');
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
$('setupRepeat').addEventListener('keydown', (ev) => {
  if (ev.key === 'Enter') $('setupBtn').click();
});

$('lockBtn').addEventListener('click', async () => {
  const res = await send({ type: 'bh:lock' });
  if (res && res.ok) applyStatus(res.status);
});

$('openVaultBtn').addEventListener('click', async () => {
  await chrome.tabs.create({ url: chrome.runtime.getURL('vault.html') });
  window.close();
});

refreshStatus();
