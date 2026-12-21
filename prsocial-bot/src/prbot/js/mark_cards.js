() => {
  const stripBidi = (s) => (s || '').replace(/[\u200e\u200f\u2066-\u2069]/g, '');
  const squash = (s) => stripBidi(s).replace(/\s+/g, ' ').trim();
  const priceRe = /\$\s?\d+(?:[.,]\d+)?|\b\d+\.\d{2,}\b/;
  const handleRe = /@([A-Za-z0-9._]{2,40})/g;
  const igUrlRe = /instagram\.com\/(?:@)?([A-Za-z0-9._]{2,40})/i;
  const statusWords = {
    done: /(مهمة مكتملة|مكتملة|تم إنجاز|تم الدفع|completed|complete|paid)/i,
    busy: /(قيد التنفيذ|جاري التنفيذ|in progress|running)/i,
    verifying: /(جار التحقق|جارٍ التحقق|verifying|checking)/i
  };
  const igArRe = /(إنستجرام|انستجرام|انستغرام|إنستقرام|انستقرام|إنستا|انستا)/i;
  const netRe = /(instagram|tiktok|twitter|telegram|youtube|facebook|threads|quora|reddit|likee|bluesky|إنستجرام|انستجرام|انستغرام|إنستقرام|انستقرام|إنستا|انستا)/i;
  const normNet = (raw) => {
    const t = String(raw || '').toLowerCase();
    if (!t) return '';
    if (t.indexOf('instagram') > -1 || igArRe.test(t)) return 'instagram';
    const m = t.match(/(tiktok|twitter|telegram|youtube|facebook|threads|quora|reddit|likee|bluesky)/i);
    return m ? m[1].toLowerCase() : '';
  };
  const own = (el) => squash(Array.from(el.childNodes).filter(n => n.nodeType === 3)
      .map(n => n.nodeValue).join(' '));
  const visible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    try {
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') === 0) return false;
    } catch (_) {}
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  };
  const isModalEl = (el) => {
    if (!el || !el.closest) return false;
    if (el.getAttribute && el.getAttribute('role') === 'dialog') return true;
    return !!el.closest('[role="dialog"], .ov-box, .modal, .drawer, .sheet, div.tk');
  };

  // Detect worker handle so cards containing both worker + target aren't dropped
  const bodyText = squash(document.body ? document.body.innerText : '');
  const workerMatch = bodyText.match(/الحساب\s+@([A-Za-z0-9._]{2,40})/);
  const workerHandle = workerMatch ? workerMatch[1].toLowerCase() : '';

  const extractCard = (container, idx) => {
    if (!container || !visible(container) || isModalEl(container)) return null;
    const text = squash(container.innerText || '');
    if (!text || text.length < 6 || text.length > 1600) return null;
    const priceMatch = text.match(priceRe);
    if (!priceMatch) return null;

    // Extract candidate handles from @mentions, <bdi>, data-handle, and Instagram links
    const handles = [];
    const pushHandle = (h) => {
      const clean = squash(h).replace(/^@/, '').replace(/[.,;:!?/]+$/, '');
      if (!clean || clean.length < 2 || /^(p|reel|tv|reels|explore|stories)$/i.test(clean)) return;
      if (workerHandle && clean.toLowerCase() === workerHandle) return;
      if (!handles.some(x => x.toLowerCase() === clean.toLowerCase())) handles.push(clean);
    };
    const dataHandle = container.getAttribute('data-handle') || container.getAttribute('data-target') || '';
    if (dataHandle) pushHandle(dataHandle);
    let m;
    handleRe.lastIndex = 0;
    while ((m = handleRe.exec(text)) !== null) pushHandle(m[1]);
    if (!handles.length) {
      container.querySelectorAll('bdi').forEach((b) => {
        const bt = squash(b.innerText || '').replace(/^@/, '');
        if (/^[A-Za-z0-9._]{2,40}$/.test(bt)) pushHandle(bt);
      });
    }
    if (!handles.length) {
      container.querySelectorAll('a[href*="instagram.com"]').forEach((a) => {
        const lm = (a.getAttribute('href') || '').match(igUrlRe);
        if (lm) pushHandle(lm[1]);
      });
    }
    if (!handles.length) return null;

    // Identify network and title element (supports English, Arabic, and .pl.ig icon classes)
    let titleEl = container.querySelector('h2, h3, .tk-t, .title, [class*="title" i], b');
    let titleText = titleEl ? squash(titleEl.innerText || '') : '';
    let net = normNet(titleText);
    if (!net) {
      const netChild = Array.from(container.querySelectorAll('*')).find((el) => {
        const t = own(el);
        return t && t.length < 120 && netRe.test(t) && !priceRe.test(t);
      });
      if (netChild) {
        if (!titleEl) {
          titleEl = netChild;
          titleText = squash(own(netChild));
        }
        net = normNet(own(netChild));
      }
    }
    if (!net) net = normNet(text);
    if (!net && (container.querySelector('.pl.ig, .ig, [data-platform="instagram"], [data-pl="ig"], a[href*="instagram.com"]'))) {
      net = 'instagram';
    }
    if (!net) {
      const dataNet = container.getAttribute('data-platform') || container.getAttribute('data-network') || '';
      net = normNet(dataNet);
    }
    if (!net) return null;
    if (!titleEl) {
      titleEl = container.querySelector('h2, h3, b, strong, p, div') || container;
    }
    if (!titleText) titleText = text.slice(0, 120);

    let status = 'new';
    if (statusWords.done.test(text)) status = 'done';
    else if (statusWords.verifying.test(text)) status = 'verifying';
    else if (statusWords.busy.test(text)) status = 'busy';

    // Match remaining slots: "المتبقي: 200" / "الأماكن المتبقية: 12" / "متبقي 5"
    const rem = text.match(/(?:الأماكن\s*المتبقية|المتبقي|متبقي)\s*[:：]?\s*([\d,]+)/);
    const remaining = rem ? (parseInt(rem[1].replace(/,/g, ''), 10) || 0) : -1;

    const id = 'c' + idx;
    const rowId = container.getAttribute('data-id') || container.getAttribute('data-task-id') || container.getAttribute('data-row') || '';
    container.setAttribute('data-prbot-card', id);
    container.setAttribute('data-prbot-handle', handles[0].toLowerCase());
    if (titleEl && titleEl.setAttribute) titleEl.setAttribute('data-prbot-card-title', id);

    return {
      id: id,
      row_id: rowId,
      price: priceMatch[0],
      handles: handles,
      title: titleText,
      status: status,
      network: net,
      remaining: remaining,
      snippet: text.slice(0, 180)
    };
  };

  const cards = [];
  const seen = new Set();

  // Pass 1: known PR.SOCIAL task item containers (.tk-item, .tcard, [data-action="open"], [data-task-id])
  const canonicalNodes = document.querySelectorAll(
    '.tk-item, .tcard, [data-action="open"][data-id], [data-task-id], [data-campaign-id]'
  );
  canonicalNodes.forEach((el) => {
    if (seen.has(el)) return;
    const card = extractCard(el, cards.length);
    if (card) {
      seen.add(el);
      cards.push(card);
    }
  });

  // Pass 2: generic price-node ancestor walk for any alternate markup
  const priceNodes = [];
  document.querySelectorAll('*').forEach((el) => {
    if (!visible(el) || isModalEl(el)) return;
    const t = own(el);
    if (t && t.length < 32 && priceRe.test(t)) priceNodes.push(el);
  });
  priceNodes.forEach((pn) => {
    let node = pn;
    let container = null;
    for (let hops = 0; node && hops < 8; hops++) {
      if (isModalEl(node)) break;
      const txt = squash(node.innerText || '');
      const hasHandle = handleRe.test(txt) || !!node.querySelector('bdi, a[href*="instagram.com"]');
      handleRe.lastIndex = 0;
      if (visible(node) && txt && hasHandle && priceRe.test(txt) && txt.length < 1500) {
        container = node;
        break;
      }
      node = node.parentElement;
    }
    if (!container || seen.has(container)) return;
    // Skip wrappers that contain an already-captured card or are nested inside one
    for (const prev of seen) {
      if (prev.contains(container) || container.contains(prev)) return;
    }
    const card = extractCard(container, cards.length);
    if (card) {
      seen.add(container);
      cards.push(card);
    }
  });

  return cards;
}
