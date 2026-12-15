(cardId) => {
  const priceRe = /\$\s?\d+(?:[.,]\d+)?|\b\d+\.\d{2,}\b/;
  const handleRe = /@([A-Za-z0-9._]{2,40})/g;
  const netRe = /(instagram|tiktok|twitter|telegram|youtube|facebook|threads|quora|reddit|likee|bluesky)/i;
  const startRe = /(بدء|ابدأ|إبدأ|start)/i;
  const doneRe = /(مهمة مكتملة|تم إنجاز|تم الدفع|task completed|completed)/i;
  const busyRe = /(قيد التنفيذ|جار التحقق|جاري التحقق|verifying|in progress)/i;
  const typeRe = /(متابعة على|إعجاب على|اشتراك في|رفع|تقييم)\s*[A-Za-z\u0600-\u06FF]+/;
  const squash = (s) => (s || '').replace(/[\u200e\u200f\u2066-\u2069]/g, '').replace(/\s+/g, ' ').trim();
  const out = {found: false, reward: '', handles: [], links: [], text: '', status: 'new', title: '', target: '', steps: [], has_ig_link: false};
  const all = Array.from(document.querySelectorAll('*')).filter(el => {
    const tag = el.tagName;
    return tag !== 'SCRIPT' && tag !== 'STYLE' && tag !== 'NOSCRIPT';
  });

  // 1) candidates: the card we picked, the panel on the side and every
  //    block that holds the steps of a task.  On the real site the row of the
  //    list is a small element and the task opens as a separate card that
  //    keeps the steps, the link and the confirm button, so the block that
  //    really holds the task wins.
  const card = cardId ? document.querySelector("[data-prbot-card='" + cardId + "']") : null;
  let root = null;
  let panel = null;
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const isModalContainer = (el) => !!(el && el.closest && el.closest('.ov-box, [class*="ov-"], [role="dialog"], .modal, [class*="modal"], [class*="sheet"], [class*="drawer"]'));
  const score = (el) => {
    if (!el || !vis(el)) return -1;
    const steps = el.querySelectorAll('.stp, .step, [class*="stp"]').length;
    const links = el.querySelectorAll('a[href]').length;
    const hasCheck = !!el.querySelector('[data-go="apicheck"], [data-go="cancel"]');
    const hasTk = el.classList && el.classList.contains('tk') ? 1 : 0;
    const title = el.querySelector('h2, .m-title, [class*="title" i]');
    const modalBonus = isModalContainer(el) ? 50 : 0;
    const listPenalty = (el.hasAttribute && el.hasAttribute('data-prbot-card') && !isModalContainer(el)) ? -30 : 0;
    return modalBonus + listPenalty + (hasCheck ? 25 : 0) + (hasTk ? 15 : 0) + steps * 10 + links + (title ? 5 : 0);
  };
  const stepCards = [];
  document.querySelectorAll('.stp, .step, [class*="stp"]').forEach(step => {
    let n = step;
    for (let h = 0; h < 8 && n; h++) {
      const t = squash(n.innerText || '');
      if (t.indexOf('المكافأة') > -1 && t.length < 2500) { stepCards.push(n); break; }
      n = n.parentElement;
    }
  });
  const modalRoots = Array.from(document.querySelectorAll('.ov-box, [class*="ov-"], [role="dialog"], .modal, [class*="modal"], [class*="sheet"], [class*="drawer"], div.tk')).filter(el => {
    if (!vis(el)) return false;
    const t = squash(el.innerText || '');
    return t.length > 20 && t.length < 4000 && (t.indexOf('المكافأة') > -1 || !!el.querySelector('.stp, [data-go="apicheck"], [data-go="cancel"]'));
  });

  // 2) the start button (the site calls it بدء)
  let btn = null;
  for (const el of all) {
    const t = squash(el.innerText || '');
    if (t && t.length <= 40 && startRe.test(t) && priceRe.test(t)) { btn = el; break; }
  }
  if (!btn) {
    for (const el of all) {
      const t = squash(el.innerText || '');
      if (t && t.length <= 40 && startRe.test(t)) { btn = el; break; }
    }
  }

  // 3) the panel = the tightest element that carries the reward row
  if (!root) {
    let node = btn;
    for (let h = 0; h < 12 && node; h++) {
      const t = squash(node.innerText || '');
      if (t.length > 40 && t.indexOf('المكافأة') > -1) { root = node; break; }
      node = node.parentElement;
    }
  }
  if (!panel) {
    let bestLen = Infinity;
    for (const el of all) {
      if (!vis(el)) continue;
      const t = squash(el.innerText || '');
      if (t.length > 40 && t.length < 4000 && t.indexOf('المكافأة') > -1 && priceRe.test(t) && t.length < bestLen) {
        panel = el;
        bestLen = t.length;
      }
    }
  }
  let best = -100;
  modalRoots.concat([panel, card]).concat(stepCards).forEach(el => {
    if (!el) return;
    const sc = score(el);
    if (sc > best) { best = sc; root = el; }
  });
  if (!root) return out;
  out.found = true;

  const text = squash(root.innerText || '');
  out.text = text.slice(0, 3000);
  const titleEl = root.querySelector('h2, .m-title, [class*="title" i]');
  out.title = squash(titleEl ? titleEl.innerText : '');
  if (!out.title) {
    const tm = text.match(typeRe);
    out.title = tm ? squash(tm[0]) : '';
  }
  out.reward = (text.match(priceRe) || [''])[0];
  const numOf = (label) => {
    const mm = text.match(new RegExp(label + '\\s*[:\\s]\\s*([\\d.,\\s]+)'));
    if (!mm) return '';
    const digits = mm[1].replace(/[^\d.]/g, '');
    return digits ? digits : '';
  };
  out.followers = numOf('المتابعون');          // how many followers the target has
  out.remaining = numOf('الأماكن المتبقية');   // how many slots are left for this task
  const handles = [];
  let m;
  while ((m = handleRe.exec(text)) !== null) { if (handles.indexOf(m[1]) < 0) handles.push(m[1]); }
  out.handles = handles;

  // Exclude the worker's own account shown inside the "الحساب" stat box
  let workerHandle = '';
  const ownMatch = text.match(/الحساب\s+@([A-Za-z0-9._]{2,40})/);
  if (ownMatch) workerHandle = ownMatch[1].toLowerCase();

  // the target account is the one on the row of the status chip or title header
  const chipEl = root.querySelector('.chip');
  if (chipEl && chipEl.parentElement) {
    const bdi = chipEl.parentElement.querySelector('bdi');
    const cand = bdi ? squash(bdi.innerText).replace(/^@/, '') : '';
    if (cand && cand.toLowerCase() !== workerHandle) out.target = cand;
    if (!out.target) {
      const hm = squash(chipEl.parentElement.innerText || '').match(/@([A-Za-z0-9._]{2,40})/);
      if (hm && hm[1].toLowerCase() !== workerHandle) out.target = hm[1];
    }
  }
  if (!out.target && titleEl && titleEl.parentElement) {
    const bdi = titleEl.parentElement.querySelector('bdi') || (titleEl.parentElement.parentElement && titleEl.parentElement.parentElement.querySelector('bdi'));
    const cand = bdi ? squash(bdi.innerText).replace(/^@/, '') : '';
    if (cand && cand.toLowerCase() !== workerHandle) out.target = cand;
  }

  // every link inside the panel (follow link + post link)
  const addLink = (href, txt) => {
    const h = (href || '').trim();
    if (!h || h === '#' || /\.\.\.|…/.test(h)) return;
    if (!out.links.some(l => l.href === h)) out.links.push({href: h, text: squash(txt || '').slice(0, 140)});
  };
  Array.from(root.querySelectorAll('a[href]')).forEach(a => {
    addLink(a.getAttribute('href') || '', a.innerText || '');
  });
  Array.from(root.querySelectorAll('a, button, [role="button"], span, div')).forEach(el => {
    const href = el.getAttribute('href') || el.getAttribute('data-href') || el.getAttribute('data-url') || el.getAttribute('data-link') || el.getAttribute('data-copy') || '';
    const txt = squash(el.innerText || '');
    const html = el.innerHTML || '';
    const mh = html.match(/https?:\/\/[^\s"'<>]+/i) || txt.match(/https?:\/\/[^\s"'<>]+/i);
    const mw = !mh ? (html.match(/www\.instagram\.com\/[^\s"'<>]+/i) || txt.match(/www\.instagram\.com\/[^\s"'<>]+/i)) : null;
    let targetUrl = mh ? mh[0] : (mw ? 'https://' + mw[0] : (href && /^https?:\/\//i.test(href) ? href : ''));
    if (targetUrl && /instagram\.com/i.test(targetUrl)) {
      addLink(targetUrl, txt);
    }
  });

  if (!out.target) {
    for (const l of out.links) {
      const lm = l.href.match(/instagram\.com\/([A-Za-z0-9._]+)/i);
      if (lm && !/^(p|reel|tv|reels)$/i.test(lm[1]) && lm[1].toLowerCase() !== workerHandle) {
        out.target = lm[1];
        break;
      }
    }
  }
  if (!out.target && handles.length) {
    const nonWorker = handles.find(h => h.toLowerCase() !== workerHandle);
    if (nonWorker) out.target = nonWorker;
  }

  // the steps of the task (follow / like / confirm)
  out.steps = Array.from(root.querySelectorAll('.stp, .step, [class*="stp"]')).map(s => ({
    text: squash(s.querySelector('b') ? s.querySelector('b').innerText : s.innerText).slice(0, 160),
    state: /done/.test(s.className) ? 'done' : (/now/.test(s.className) ? 'now' : 'todo'),
    links: Array.from(s.querySelectorAll('a[href]')).map(a => ({href: a.getAttribute('href') || '', text: squash(a.innerText || '')}))
  })).filter(s => s.text);

  if (/www\.instagram\.c/i.test(text) || /instagram\.com\//i.test(root.innerHTML || '')) out.has_ig_link = true;
  if (doneRe.test(text)) out.status = 'done';
  else if (busyRe.test(text)) out.status = 'busy';
  return out;
}
