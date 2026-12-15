(cardId) => {
  const priceRe = /\$\s?\d+(?:[.,]\d+)?|\b\d+\.\d{2,}\b/;
  const handleRe = /@([A-Za-z0-9._]{2,40})/g;
  const netRe = /(instagram|tiktok|twitter|telegram|youtube|facebook|threads|quora|reddit|likee|bluesky)/i;
  const startRe = /(بدء|ابدأ|إبدأ|start)/i;
  const doneRe = /(مهمة مكتملة|تم إنجاز|تم الدفع|task completed|completed)/i;
  const busyRe = /(قيد التنفيذ|جار التحقق|جاري التحقق|verifying|in progress)/i;
  const typeRe = /(متابعة على|إعجاب على|اشتراك في|رفع|تقييم)\s*[A-Za-z\u0600-\u06FF]+/;
  const squash = (s) => (s || '').replace(/[\u200e\u200f\u2066-\u2069]/g, '').replace(/\s+/g, ' ').trim();
  const out = {found: false, reward: '', handles: [], links: [], text: '', status: 'new', title: '', target: '', steps: []};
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
  const score = (el) => {
    if (!el) return -1;
    const steps = el.querySelectorAll('.stp, .step, [class*="stp"]').length;
    const links = el.querySelectorAll('a[href]').length;
    const title = el.querySelector('h2, .m-title, [class*="title" i]');
    return steps * 10 + links + (title ? 5 : 0);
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
    let best = Infinity;
    for (const el of all) {
      const t = squash(el.innerText || '');
      if (t.length > 40 && t.length < 4000 && t.indexOf('المكافأة') > -1 && priceRe.test(t) && t.length < best) {
        panel = el;
        best = t.length;
      }
    }
  }
  let best = -1;
  [card, panel].concat(stepCards).forEach(el => {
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
    const mm = text.match(new RegExp(label + '\\s*[:\\s]\\s*([\\d.,\\s]+[\\d])'));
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

  // the target account is the one on the row of the status chip; the
  // "الحساب" row holds our own account, never the target
  const chipEl = root.querySelector('.chip');
  if (chipEl && chipEl.parentElement) {
    const bdi = chipEl.parentElement.querySelector('bdi');
    if (bdi) out.target = squash(bdi.innerText).replace(/^@/, '');
  }
  if (!out.target && titleEl && titleEl.parentElement) {
    const bdi = titleEl.parentElement.querySelector('bdi') || titleEl.parentElement.parentElement.querySelector('bdi');
    if (bdi) out.target = squash(bdi.innerText).replace(/^@/, '');
  }
  if (!out.target && handles.length) out.target = handles[0];

  // every link inside the panel (follow link + post link)
  Array.from(root.querySelectorAll('a[href]')).forEach(a => {
    const href = a.getAttribute('href') || '';
    const txt = squash(a.innerText || '').slice(0, 140);
    out.links.push({href: href, text: txt});
  });
  Array.from(root.querySelectorAll('a, button, [role="button"], span, div')).forEach(el => {
    const href = el.getAttribute('href') || el.getAttribute('data-href') || '';
    const text = squash(el.innerText || '');
    const html = el.innerHTML || '';
    const m = html.match(/https?:\/\/[^\s"'<>]+/i) || text.match(/https?:\/\/[^\s"'<>]+/i);
    const targetUrl = m ? m[0] : (href && /^https?:\/\//i.test(href) ? href : '');
    if (targetUrl && /instagram\.com/i.test(targetUrl) && !out.links.some(l => l.href === targetUrl)) {
      out.links.push({href: targetUrl, text: text});
    }
  });

  // the steps of the task (follow / like / confirm)
  out.steps = Array.from(root.querySelectorAll('.stp, .step, [class*="stp"]')).map(s => ({
    text: squash(s.querySelector('b') ? s.querySelector('b').innerText : s.innerText).slice(0, 160),
    state: /done/.test(s.className) ? 'done' : (/now/.test(s.className) ? 'now' : 'todo'),
    links: Array.from(s.querySelectorAll('a[href]')).map(a => ({href: a.getAttribute('href') || '', text: squash(a.innerText || '')}))
  })).filter(s => s.text);

  if (doneRe.test(text)) out.status = 'done';
  else if (busyRe.test(text)) out.status = 'busy';
  return out;
}
