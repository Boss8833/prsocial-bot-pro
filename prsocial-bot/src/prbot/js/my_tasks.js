() => {
  const squash = (s) => (s || '').replace(/[\u200e\u200f\u2066-\u2069]/g, '').replace(/\s+/g, ' ').trim();
  const num = (s) => {
    const m = squash(s).match(/(\d+(?:[.,]\d+)?)/);
    return m ? (parseFloat(m[1].replace(',', '.')) || 0) : 0;
  };
  const keyOf = (text) => {
    const t = squash(text);
    if (/تم الدفع|مدفوع|paid|approved/i.test(t)) return 'paid';
    if (/قيد التنفيذ|قيد التحقق|جاري|جار|started|in progress/i.test(t)) return 'in_progress';
    if (/قيد المراجعة|مراجعة|review/i.test(t)) return 'review';
    if (/تم الرفض|مرفوض|rejected/i.test(t)) return 'rejected';
    if (/انتظار|بانتظار|pending/i.test(t)) return 'pending';
    return 'unknown';
  };
  const isPost = (h) => /\/(p|reel|tv|reels)\/[A-Za-z0-9_-]+/i.test(h || '');
  const isProfile = (h) => {
    const m = (h || '').replace(/[?#].*$/, '').match(/\/([A-Za-z0-9._]+)\/?$/);
    return !!m && !/^(p|reel|tv|reels)$/i.test(m[1]);
  };

  const rows = [];
  // 1) the history of the cabinet: prefer button.trow, falling back to generic cards/rows if markup varies
  let rowNodes = Array.from(document.querySelectorAll('button.trow, .trow'));
  if (!rowNodes.length) {
    rowNodes = Array.from(document.querySelectorAll('.hist > *, [data-row], [data-id]')).filter((el) => {
      const txt = squash(el.innerText || '');
      return txt.length > 6 && txt.length < 500 && !el.closest('div.tk, .ov-box, [role="dialog"]');
    });
  }
  rowNodes.forEach((r) => {
    const typeEl = r.querySelector('.tr-m b') || r.querySelector('b');
    const handleEl = r.querySelector('bdi');
    const chipEl = r.querySelector('.chip');
    const amountEl = r.querySelector('.amt');
    const linkEl = r.querySelector('a[href]');
    const status = squash(chipEl ? chipEl.innerText : '');
    let handle = squash(handleEl ? handleEl.innerText : '').replace(/^@/, '');
    let follow_url = '';
    let post_url = '';
    if (!handle) {
      const hm = squash(r.innerText || '').match(/@([A-Za-z0-9._]{2,40})/);
      if (hm) handle = hm[1];
    }
    if (!handle && linkEl) {
      const href = linkEl.getAttribute('href') || '';
      if (isPost(href)) {
        post_url = href;
        const m = href.match(/\/(p|reel|tv|reels)\/([A-Za-z0-9_-]+)/i);
        handle = m ? m[2] : '';
      } else if (isProfile(href)) {
        follow_url = href;
        const m = href.match(/instagram\.com\/([A-Za-z0-9._]+)/i);
        handle = m ? m[1] : '';
      }
    }
    if (handle) r.setAttribute('data-prbot-mytask', handle.toLowerCase());
    rows.push({
      type: squash(typeEl ? typeEl.innerText : ''),
      handle: handle,
      status: status,
      status_key: keyOf(status || r.innerText || ''),
      reward: num(amountEl ? amountEl.innerText : (r.innerText || '')),
      row_id: r.getAttribute('data-row') || r.getAttribute('data-id') || '',
      source: 'row',
      text: squash(r.innerText).slice(0, 300),
      follow_url: follow_url,
      post_url: post_url,
      links: [],
      steps: [],
      can_confirm: false,
      can_cancel: false,
      can_report: false
    });
  });

  // 2) the card of the selected task: it holds the links and the buttons
  const panels = [];
  Array.from(document.querySelectorAll('div.tk, .ov-box, [role="dialog"]')).forEach((c) => {
    const titleEl = c.querySelector('h2');
    const chip = c.querySelector('.chip');
    const handleEl = c.querySelector('bdi');
    const rewardEl = c.querySelector('.rw');
    const links = Array.from(c.querySelectorAll('a[href]')).map((a) => ({
      href: a.getAttribute('href') || '', text: squash(a.innerText || '')
    }));
    const followLink = links.find((l) => isProfile(l.href) && !isPost(l.href));
    const postLink = links.find((l) => isPost(l.href));
    const status = squash(chip ? chip.innerText : '');
    let pHandle = squash(handleEl ? handleEl.innerText : '').replace(/^@/, '');
    if (!pHandle) {
      const ownMatch = squash(c.innerText || '').match(/الحساب\s+@([A-Za-z0-9._]{2,40})/);
      const worker = ownMatch ? ownMatch[1].toLowerCase() : '';
      const hre = /@([A-Za-z0-9._]{2,40})/g;
      let m;
      while ((m = hre.exec(squash(c.innerText || ''))) !== null) {
        if (m[1].toLowerCase() !== worker) { pHandle = m[1]; break; }
      }
    }
    panels.push({
      type: squash(titleEl ? titleEl.innerText : ''),
      handle: pHandle,
      status: status,
      status_key: keyOf(status),
      reward: num(rewardEl ? rewardEl.innerText : ''),
      source: 'panel',
      text: squash(c.innerText).slice(0, 400),
      links: links,
      follow_url: followLink ? followLink.href : '',
      post_url: postLink ? postLink.href : '',
      can_confirm: !!c.querySelector('[data-go="apicheck"]'),
      can_cancel: !!c.querySelector('[data-go="cancel"]'),
      can_report: !!c.querySelector('[data-go="report"]'),
      steps: Array.from(c.querySelectorAll('.stp')).map((s) => ({
        text: squash(s.querySelector('b') ? s.querySelector('b').innerText : s.innerText),
        state: /done/.test(s.className) ? 'done' : (/now/.test(s.className) ? 'now' : 'todo'),
        links: Array.from(s.querySelectorAll('a[href]')).map((a) => ({
          href: a.getAttribute('href') || '', text: squash(a.innerText || '')
        }))
      }))
    });
  });

  // the panel belongs to the row of the same account: it carries the links
  panels.forEach((p) => {
    const match = rows.find((r) => r.handle && p.handle && r.handle.toLowerCase() === p.handle.toLowerCase());
    if (!match) {
      rows.push(p);
      return;
    }
    match.follow_url = p.follow_url || match.follow_url;
    match.post_url = p.post_url || match.post_url;
    match.links = p.links;
    match.steps = p.steps;
    match.can_confirm = p.can_confirm;
    match.can_cancel = p.can_cancel;
    match.can_report = p.can_report;
    match.panel_text = p.text;
    if (p.status_key && p.status_key !== 'unknown' && match.status_key === 'unknown') {
      match.status = p.status;
      match.status_key = p.status_key;
    }
  });

  const body = squash(document.body.innerText || '');
  const counters = {};
  // the filter of the cabinet knows the numbers of every status
  Array.from(document.querySelectorAll('button.nrow.st')).forEach((b) => {
    const st = b.getAttribute('data-st') || '';
    const small = b.querySelector('small');
    const c = parseInt(squash(small ? small.innerText : '0').replace(/[^\d]/g, ''), 10) || 0;
    if (st === '') counters.total = c;
    else if (st === 'in_progress') counters.in_progress = c;
    else if (st === 'pending_review') counters.review = c;
    else if (st === 'rejected') counters.rejected = c;
    else if (st === 'approved') counters.paid = c;
  });
  if (!counters.total) {
    const cm = body.match(/الكل\s*([\d,]+)\s*قيد التنفيذ\s*([\d,]+)\s*قيد المراجعة\s*([\d,]+)\s*تم الرفض\s*([\d,]+)\s*تم الدفع\s*([\d,]+)/);
    if (cm) {
      counters.total = cm[1]; counters.in_progress = cm[2]; counters.review = cm[3];
      counters.rejected = cm[4]; counters.paid = cm[5];
    }
  }
  return {
    url: location.href,
    restricted: body.indexOf('مقيّد') > -1,
    restriction: (body.match(/حسابك مقيّد[^]{0,120}/) || [''])[0],
    counters: counters,
    cards: rows
  };
}
