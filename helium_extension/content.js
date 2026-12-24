(() => {
  'use strict';

  /*
   * Диалог «Сохранить пароль?» / «Обновить пароль?» для расширения
   * «Пароли Helium Helper».
   *
   * Собственное автозаполнение не показывается — работает классика Chrome.
   * После отправки формы входа скрипт предлагает сохранить или обновить пароль
   * в локальном хранилище (фон передаёт его в Login Data профиля Helium).
   * Оформление повторяет классическое окно сохранения Chrome в тёмной теме
   * Helium. Логин и пароль в диалоге можно поправить перед сохранением.
   */

  if (window.top !== window) return;
  const HOST_ID = 'bh-pw-save-host';
  if (document.getElementById(HOST_ID)) return;

  const SVG_EYE =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12Z"/><circle cx="12" cy="12" r="2.8"/></svg>';
  const SVG_EYE_OFF =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3l18 18"/><path d="M10.6 5.7A10.8 10.8 0 0 1 12 5.5c6.4 0 10 6.5 10 6.5a17.6 17.6 0 0 1-3.1 4"/><path d="M6.3 7.7A17.8 17.8 0 0 0 2 12s3.6 6.5 10 6.5c1.5 0 2.9-.3 4.1-.9"/><path d="M9.9 9.9a2.9 2.9 0 0 0 4.2 4.2"/></svg>';
  const SVG_X =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  const SVG_CHECK =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  // Иллюстрация в шапке в духе классического окна сохранения пароля Chrome:
  // пузырь с точками пароля, конфетти и велосипедист, в тёмной палитре Helium.
  const SVG_ILLUS =
    '<svg class="illus" viewBox="0 0 352 98" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">' +
    '<path d="M4 78 C 54 94, 128 84, 192 90 S 296 88, 348 70" fill="none" stroke="#2c3b56" stroke-width="1.4" stroke-linecap="round"/>' +
    '<path d="M108 8 l9 0 l-4.5 9 z" fill="#ff7a7a"/>' +
    '<circle cx="192" cy="17" r="4.5" fill="#37b978"/>' +
    '<rect x="137" y="62" width="8" height="8" rx="1.5" transform="rotate(38 141 66)" fill="#f2c94c"/>' +
    '<circle cx="26" cy="46" r="3" fill="#6f8dff"/>' +
    '<circle cx="330" cy="26" r="3" fill="#6f8dff" opacity=".65"/>' +
    '<g>' +
    '<rect x="46" y="28" width="118" height="34" rx="17" fill="#1a2334" stroke="#36445e" stroke-width="1.4"/>' +
    '<circle cx="68" cy="45" r="5" fill="#4f6df0"/>' +
    '<circle cx="86" cy="45" r="5" fill="#6f8dff"/>' +
    '<circle cx="104" cy="45" r="5" fill="#8aa3ff"/>' +
    '<circle cx="122" cy="45" r="5" fill="#6f8dff"/>' +
    '<circle cx="140" cy="45" r="5" fill="#4f6df0"/>' +
    '</g>' +
    '<g>' +
    '<circle cx="254" cy="68" r="15" fill="none" stroke="#b9c8ff" stroke-width="2.2"/>' +
    '<circle cx="298" cy="68" r="15" fill="none" stroke="#b9c8ff" stroke-width="2.2"/>' +
    '<circle cx="254" cy="68" r="3" fill="#b9c8ff"/>' +
    '<circle cx="298" cy="68" r="3" fill="#b9c8ff"/>' +
    '<path d="M254 68 L270 46 L288 46 L276 68 Z M288 46 L298 68 M270 46 L276 68" fill="none" stroke="#6f8dff" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>' +
    '<path d="M284 42 L294 40 L299 43" fill="none" stroke="#b9c8ff" stroke-width="2.2" stroke-linecap="round"/>' +
    '<path d="M263 44 L273 43" stroke="#b9c8ff" stroke-width="2.6" stroke-linecap="round"/>' +
    '<path d="M272 39 L267 52 L276 63" fill="none" stroke="#34405c" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<path d="M276 40 L283 52 L279 65" fill="none" stroke="#3e4c6e" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<path d="M269 34 C 273 27, 281 27, 284 34 L 276 46 Z" fill="#3d5be4"/>' +
    '<path d="M280 33 L291 41" stroke="#f0c7a4" stroke-width="3.2" stroke-linecap="round"/>' +
    '<circle cx="285" cy="22" r="5.4" fill="#f0c7a4"/>' +
    '<path d="M278 21 C 279 14, 290 13, 293 20 L 285 21 Z" fill="#e8eefc"/>' +
    '</g>' +
    '</svg>';

  const CSS = `
    :host { all: initial; }
    .card {
      position: fixed;
      top: 12px;
      right: 12px;
      width: 352px;
      max-width: calc(100vw - 24px);
      box-sizing: border-box;
      background: #121722;
      color: #eef1f6;
      border: 1px solid #2d394e;
      border-radius: 14px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.6), 0 2px 10px rgba(0, 0, 0, 0.4);
      font: 13px/1.4 "Segoe UI", system-ui, sans-serif;
      overflow: hidden;
      z-index: 2147483647;
      text-align: left;
    }
    .card[hidden] { display: none; }
    .card *, .card *::before, .card *::after { box-sizing: border-box; }
    .hero {
      position: relative;
      height: 98px;
      background: linear-gradient(180deg, #1a2436 0%, #141b29 72%, #121722 100%);
      border-bottom: 1px solid #222c3e;
    }
    .illus { position: absolute; inset: 0; width: 100%; height: 100%; display: block; }
    .closex {
      position: absolute;
      top: 8px;
      right: 8px;
      width: 26px;
      height: 26px;
      border: 0;
      border-radius: 6px;
      background: transparent;
      color: #7c8699;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 0;
      z-index: 2;
    }
    .closex:hover:not(:disabled) { background: #1e293c; color: #eef1f6; }
    .closex:disabled { opacity: 0.45; cursor: default; }
    .closex svg { width: 14px; height: 14px; display: block; }
    .body { padding: 14px 18px 14px; }
    .heading { display: flex; align-items: center; gap: 8px; margin-bottom: 12px; }
    .head-icon { width: 18px; height: 18px; display: block; border-radius: 4px; flex: none; }
    .title { font-size: 15px; font-weight: 600; line-height: 1.25; letter-spacing: 0.1px; }
    .row { display: flex; align-items: center; gap: 10px; margin-top: 10px; }
    .row.first { margin-top: 0; }
    .lbl { width: 66px; flex: none; color: #a9b3c5; font-size: 12.5px; line-height: 1.2; }
    .inp {
      flex: 1;
      min-width: 0;
      width: 100%;
      height: 34px;
      background: #1a2232;
      border: 1px solid #34425a;
      border-radius: 7px;
      color: #eef1f6;
      padding: 0 10px;
      font: inherit;
      font-size: 13px;
      outline: none;
    }
    .inp:hover { border-color: #42526e; }
    .inp:focus { border-color: #6f8dff; box-shadow: 0 0 0 2px rgba(111, 141, 255, 0.18); }
    .inp::placeholder { color: #6f7c92; }
    .eye {
      flex: none;
      width: 28px;
      height: 28px;
      border: 0;
      border-radius: 6px;
      background: transparent;
      color: #8e9aaf;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 0;
    }
    .eye:hover:not(:disabled) { background: #1c2638; color: #eef1f6; }
    .eye:disabled { opacity: 0.45; cursor: default; }
    .eye svg { width: 17px; height: 17px; display: block; }
    .err { min-height: 17px; margin: 7px 0 0 76px; font-size: 11.5px; color: #f26d6d; line-height: 1.35; }
    .actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
    .btn {
      height: 32px;
      padding: 0 16px;
      border: 1px solid transparent;
      border-radius: 6px;
      font: inherit;
      font-size: 12.5px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
    }
    .btn:disabled { opacity: 0.55; cursor: default; }
    .btn.primary { background: #3d5be4; color: #ffffff; padding: 0 20px; }
    .btn.primary:hover:not(:disabled) { background: #4c6bf2; }
    .btn.secondary { background: transparent; border-color: #3a4760; color: #e6ebf4; font-weight: 500; }
    .btn.secondary:hover:not(:disabled) { background: #1b2435; border-color: #4a5a78; }
    .foot {
      padding: 10px 18px 12px;
      background: #0d121b;
      border-top: 1px solid #202939;
      color: #8792a6;
      font-size: 11.5px;
      line-height: 1.45;
    }
    .link {
      display: inline;
      margin: 0;
      padding: 0;
      border: 0;
      border-bottom: 1px solid transparent;
      background: none;
      font: inherit;
      color: #8ba4ff;
      cursor: pointer;
    }
    .link:hover, .link:focus-visible { color: #a9bdff; border-bottom-color: rgba(169, 189, 255, 0.55); outline: none; }
    .done { display: flex; flex-direction: column; align-items: center; gap: 7px; padding: 26px 18px; text-align: center; }
    .done-icon {
      width: 38px;
      height: 38px;
      border-radius: 50%;
      background: #163128;
      border: 1px solid #24503f;
      color: #4cc38a;
      display: flex;
      align-items: center;
      justify-content: center;
    }
    .done-icon svg { width: 19px; height: 19px; display: block; }
    .done-title { font-size: 14px; font-weight: 600; }
    .done-sub { font-size: 11.5px; color: #7c8699; word-break: break-word; }
  `;

  let host = null;
  let shadow = null;
  let card = null;
  let dialogState = 'hidden'; // hidden | prompt | done
  let activeOffer = null;
  let shownToken = '';
  let hideTimer = 0;
  let lastSubmitSig = '';
  let lastSubmitAt = 0;

  function ensureHost() {
    if (host && host.isConnected) return;
    host = document.createElement('div');
    host.id = HOST_ID;
    host.style.cssText = 'all: initial; position: fixed; top: 0; left: 0; width: 0; height: 0; z-index: 2147483647;';
    shadow = host.attachShadow({ mode: 'closed' });
    card = null;
    try {
      const sheet = new CSSStyleSheet();
      sheet.replaceSync(CSS);
      shadow.adoptedStyleSheets = [sheet];
    } catch {
      const style = document.createElement('style');
      style.textContent = CSS;
      shadow.appendChild(style);
    }
    shadow.addEventListener(
      'keydown',
      (ev) => {
        if (ev.key === 'Escape' && dialogState === 'prompt') {
          ev.preventDefault();
          ev.stopPropagation();
          dismissPrompt(false);
        }
      },
      true
    );
    (document.documentElement || document.body).appendChild(host);
  }

  function ensureCard() {
    ensureHost();
    if (card && card.isConnected) return card;
    card = document.createElement('div');
    card.className = 'card';
    card.hidden = true;
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-label', 'Сохранение пароля в Helium Helper');
    shadow.appendChild(card);
    return card;
  }

  function hideCard() {
    window.clearTimeout(hideTimer);
    if (card) card.hidden = true;
    dialogState = 'hidden';
    activeOffer = null;
  }

  function send(msg) {
    return chrome.runtime.sendMessage(msg).catch(() => ({ ok: false, error: 'Расширение недоступно' }));
  }

  function makeDiv(className, text) {
    const el = document.createElement('div');
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function makeButton(className, text) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = className;
    btn.textContent = text;
    return btn;
  }

  // ------------------------------------------------------------------ диалог сохранения
  function showSavePrompt(offer) {
    const c = ensureCard();
    window.clearTimeout(hideTimer);
    dialogState = 'prompt';
    activeOffer = {
      token: offer.token,
      action: offer.action === 'update' ? 'update' : 'new',
      host: offer.host || '',
      username: offer.username || '',
    };
    shownToken = offer.token;
    const isUpdate = activeOffer.action === 'update';
    c.textContent = '';
    c.className = 'card';
    c.hidden = false;

    const hero = makeDiv('hero');
    hero.innerHTML = SVG_ILLUS;

    const closeX = makeButton('closex', '');
    closeX.title = 'Закрыть';
    closeX.setAttribute('aria-label', 'Закрыть');
    closeX.innerHTML = SVG_X;
    closeX.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      dismissPrompt(false);
    });
    hero.appendChild(closeX);

    const body = makeDiv('body');

    const heading = makeDiv('heading');
    const headIcon = document.createElement('img');
    headIcon.className = 'head-icon';
    headIcon.alt = '';
    headIcon.src = chrome.runtime.getURL('icons/icon16.png');
    heading.append(headIcon, makeDiv('title', isUpdate ? 'Обновить пароль?' : 'Сохранить пароль?'));

    const firstRow = makeDiv('row first');
    const userLabel = makeDiv('lbl', 'Логин');
    const userInput = document.createElement('input');
    userInput.className = 'inp';
    userInput.type = 'text';
    userInput.value = activeOffer.username;
    userInput.placeholder = 'Логин';
    userInput.autocomplete = 'off';
    userInput.spellcheck = false;
    userInput.maxLength = 512;
    firstRow.append(userLabel, userInput);

    const passRow = makeDiv('row');
    const passLabel = makeDiv('lbl', 'Пароль');
    const passInput = document.createElement('input');
    passInput.className = 'inp';
    passInput.type = 'password';
    passInput.value = offer.password || '';
    passInput.placeholder = 'Пароль';
    passInput.autocomplete = 'off';
    passInput.spellcheck = false;
    passInput.maxLength = 4096;
    const eyeBtn = makeButton('eye', '');
    eyeBtn.title = 'Показать пароль';
    eyeBtn.setAttribute('aria-label', 'Показать пароль');
    eyeBtn.innerHTML = SVG_EYE;
    eyeBtn.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const show = passInput.type === 'password';
      passInput.type = show ? 'text' : 'password';
      eyeBtn.innerHTML = show ? SVG_EYE_OFF : SVG_EYE;
      eyeBtn.title = show ? 'Скрыть пароль' : 'Показать пароль';
      eyeBtn.setAttribute('aria-label', eyeBtn.title);
    });
    passRow.append(passLabel, passInput, eyeBtn);

    const errEl = makeDiv('err', '');

    const actions = makeDiv('actions');
    const saveLabel = isUpdate ? 'Обновить' : 'Сохранить';
    const saveBtn = makeButton('btn primary', saveLabel);
    const neverBtn = makeButton('btn secondary', 'Никогда');
    actions.append(saveBtn, neverBtn);

    const save = async () => {
      const offerNow = activeOffer;
      if (!offerNow || saveBtn.disabled) return;
      const username = userInput.value.trim().slice(0, 512);
      const password = passInput.value;
      if (!password) {
        errEl.textContent = 'Введите пароль.';
        passInput.focus();
        return;
      }
      errEl.textContent = '';
      saveBtn.disabled = true;
      neverBtn.disabled = true;
      closeX.disabled = true;
      eyeBtn.disabled = true;
      saveBtn.textContent = 'Сохраняю…';
      const res = await send({
        type: 'bh:save-from-page',
        token: offerNow.token,
        username,
        password,
      });
      if (res && res.ok) {
        activeOffer = null;
        const sub = res.entry
          ? (res.entry.host || offerNow.host) + (res.entry.username ? ' · ' + res.entry.username : '')
          : offerNow.host;
        showDone(
          res.action === 'updated' ? 'Пароль обновлён' : 'Пароль сохранён',
          res.loginDataQueued
            ? sub + ' · Login Data обновится после закрытия Helium'
            : res.loginDataSynced === false
              ? sub + ' · только в хранилище расширения'
              : sub
        );
      } else {
        saveBtn.disabled = false;
        neverBtn.disabled = false;
        closeX.disabled = false;
        eyeBtn.disabled = false;
        saveBtn.textContent = saveLabel;
        errEl.textContent = (res && res.error) || 'Не удалось сохранить пароль.';
      }
    };

    saveBtn.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      save();
    });
    neverBtn.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      dismissPrompt(true);
    });
    const onInputKey = (ev) => {
      if (ev.key === 'Enter') {
        ev.preventDefault();
        ev.stopPropagation();
        save();
      }
    };
    userInput.addEventListener('keydown', onInputKey);
    passInput.addEventListener('keydown', onInputKey);

    body.append(heading, firstRow, passRow, errEl, actions);
    const foot = makeDiv('foot');
    foot.append('Пароли сохраняются в ');
    const vaultLink = document.createElement('button');
    vaultLink.type = 'button';
    vaultLink.className = 'link';
    vaultLink.textContent = 'Helium Helper';
    vaultLink.title = 'Открыть менеджер паролей Helium Helper';
    vaultLink.addEventListener('click', (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      send({ type: 'bh:open-vault' });
    });
    foot.append(vaultLink, ' на этом устройстве.');
    c.append(hero, body, foot);
  }

  function showDone(title, sub) {
    const c = ensureCard();
    window.clearTimeout(hideTimer);
    dialogState = 'done';
    activeOffer = null;
    c.textContent = '';
    c.className = 'card';
    const done = makeDiv('done');
    const icon = makeDiv('done-icon');
    icon.innerHTML = SVG_CHECK;
    done.append(icon, makeDiv('done-title', title));
    if (sub) done.appendChild(makeDiv('done-sub', sub));
    c.appendChild(done);
    c.hidden = false;
    hideTimer = window.setTimeout(() => {
      if (dialogState === 'done') {
        if (card) card.hidden = true;
        dialogState = 'hidden';
      }
    }, 2800);
  }

  async function dismissPrompt(never) {
    const offer = activeOffer;
    hideCard();
    if (offer) await send({ type: 'bh:dismiss-save', token: offer.token, never: !!never });
  }

  async function checkPendingOffer() {
    const res = await send({ type: 'bh:pending-offer' });
    if (!res || !res.ok || !res.offer || !res.token) return;
    if (res.token === shownToken) return;
    showSavePrompt({
      token: res.token,
      action: res.action,
      host: res.host,
      username: res.username || '',
      password: res.password || '',
    });
  }

  // ------------------------------------------------------------------ заполнение форм
  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  }

  function isTextLike(el) {
    const t = (el.getAttribute('type') || 'text').toLowerCase();
    return t === 'text' || t === 'email' || t === 'tel' || t === '';
  }

  function scopeOf(el) {
    return (el && el.form) || (el && el.closest && el.closest('form')) || document;
  }

  function findPassword(scope) {
    try {
      return Array.from(scope.querySelectorAll('input[type="password"]')).find(isVisible) || null;
    } catch {
      return null;
    }
  }

  function looksLikeUsername(el) {
    if (!(el instanceof HTMLInputElement) || !isTextLike(el)) return false;
    if (el.disabled || el.readOnly) return false;
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (/\b(username|email|login)\b/.test(ac)) return true;
    const hint = ((el.getAttribute('name') || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('placeholder') || '')).toLowerCase();
    if (/user|login|email|e-mail|account|логин|почт/.test(hint)) return true;
    const pw = findPassword(scopeOf(el));
    if (!pw) return false;
    try {
      return !!(el.compareDocumentPosition(pw) & Node.DOCUMENT_POSITION_FOLLOWING);
    } catch {
      return false;
    }
  }

  function isLoginField(el) {
    if (!(el instanceof HTMLInputElement)) return false;
    if (el.disabled || el.readOnly) return false;
    const t = (el.getAttribute('type') || 'text').toLowerCase();
    if (t === 'password') return true;
    return looksLikeUsername(el);
  }

  function findUsernameField(anchor, scope, passwordField) {
    if (anchor instanceof HTMLInputElement && anchor !== passwordField && isTextLike(anchor)) return anchor;
    const candidates = [];
    try {
      for (const el of scope.querySelectorAll('input')) {
        if (el === passwordField || !(el instanceof HTMLInputElement)) continue;
        if (!isTextLike(el) || !isVisible(el) || el.disabled || el.readOnly) continue;
        const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
        const hint = ((el.getAttribute('name') || '') + ' ' + (el.id || '')).toLowerCase();
        let score = 0;
        if (/\b(username|email)\b/.test(ac)) score += 3;
        if (/user|login|email|account/.test(hint)) score += 2;
        try {
          if (el.compareDocumentPosition(passwordField) & Node.DOCUMENT_POSITION_FOLLOWING) score += 2;
        } catch { /* ignore */ }
        candidates.push({ el, score });
      }
    } catch { /* ignore */ }
    candidates.sort((a, b) => b.score - a.score);
    return candidates.length ? candidates[0].el : null;
  }

  // ------------------------------------------------------------------ отправка формы входа
  function collectLogin(scope) {
    let sc = scope && scope.querySelector ? scope : document;
    let pwField = findPassword(sc);
    if (!pwField && sc !== document) {
      sc = document;
      pwField = findPassword(sc);
    }
    if (!pwField || !pwField.value) return null;
    const userField = findUsernameField(pwField, sc, pwField);
    return {
      username: userField && userField.value ? String(userField.value) : '',
      password: String(pwField.value),
    };
  }

  async function submitLogin(scope) {
    const creds = collectLogin(scope);
    if (!creds || !creds.password) return;
    const now = Date.now();
    const sig = [String(location.hostname || '').toLowerCase(), creds.username, creds.password].join('\n');
    if (sig === lastSubmitSig && now - lastSubmitAt < 2200) return;
    lastSubmitSig = sig;
    lastSubmitAt = now;
    const res = await send({
      type: 'bh:login-submitted',
      username: creds.username,
      password: creds.password,
    });
    if (!res || !res.ok || !res.offer || !res.token || res.token === shownToken) return;
    const token = res.token;
    // Если страница осталась на месте (SPA-вход), диалог показываем здесь;
    // после перехода его подхватит content script новой страницы через bh:pending-offer.
    window.setTimeout(() => {
      if (token === shownToken) return;
      if (document.visibilityState === 'hidden') return;
      if (!document.documentElement || !document.documentElement.isConnected) return;
      showSavePrompt({
        token,
        action: res.action,
        host: res.host,
        username: creds.username,
        password: creds.password,
      });
    }, 900);
  }

  document.addEventListener('submit', (ev) => {
    const form = ev.target;
    const scope = form && form.querySelector ? form : document;
    submitLogin(scope);
  }, true);

  document.addEventListener('click', (ev) => {
    const path = ev.composedPath ? ev.composedPath() : [ev.target];
    if (host && path.includes(host)) return;
    const t = path[0];
    if (!(t instanceof Element)) return;
    const btn = t.closest('button, input[type="submit"], input[type="image"], [role="button"]');
    if (!btn) return;
    const tag = btn.tagName;
    let submits = false;
    if (tag === 'INPUT') {
      submits = /^(submit|image)$/i.test(btn.type || '');
    } else if (tag === 'BUTTON') {
      const typeAttr = btn.getAttribute('type');
      submits = !!btn.form && (typeAttr === null || typeAttr.toLowerCase() === 'submit');
    }
    if (!submits) {
      const label = (
        (btn.innerText || btn.value || '') + ' ' +
        (btn.getAttribute('aria-label') || '') + ' ' + (btn.title || '')
      ).toLowerCase();
      submits = /войти|вход|авториз|log\s*in|sign\s*in|продолж|continue/.test(label);
    }
    if (!submits) return;
    const scope = btn.form && btn.form.querySelector ? btn.form : scopeOf(btn);
    submitLogin(scope);
  }, true);

  document.addEventListener('keydown', (ev) => {
    const path = ev.composedPath ? ev.composedPath() : [ev.target];
    if (host && path.includes(host)) return;
    if (ev.key !== 'Enter') return;
    const el = ev.target;
    if (!(el instanceof HTMLInputElement)) return;
    if (!isLoginField(el)) return;
    submitLogin(scopeOf(el));
  }, true);

  // После перехода на страницу после входа подхватываем отложенное предложение
  // «Сохранить пароль?». Несколько попыток нужны, если service worker расширения
  // просыпался не сразу.
  window.setTimeout(checkPendingOffer, 600);
  window.setTimeout(checkPendingOffer, 1600);
  window.setTimeout(checkPendingOffer, 3200);
})();
