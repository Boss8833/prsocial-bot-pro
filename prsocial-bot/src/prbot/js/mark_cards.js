() => {
  const priceRe = /\$\s?\d+(?:[.,]\d+)?|\b\d+\.\d{2,}\b/;
  const handleRe = /@([A-Za-z0-9._]{2,40})/;
  const statusWords = {
    done: /(مهمة مكتملة|مكتملة|تم إنجاز|completed|complete)/i,
    busy: /(قيد التنفيذ|جاري التنفيذ|in progress|running)/i,
    verifying: /(جار التحقق|جارٍ التحقق|verifying|checking)/i
  };
  const netRe = /(instagram|tiktok|twitter|telegram|youtube|facebook|threads|quora|reddit|likee|bluesky)/i;
  const modalRe = /(modal|dialog|sheet|popup|drawer|overlay)/i;
  const own = (el) => Array.from(el.childNodes).filter(n => n.nodeType === 3)
      .map(n => n.nodeValue).join(' ').trim();
  const squash = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const priceNodes = [];
  document.querySelectorAll('*').forEach(el => {
    if (!visible(el)) return;
    const t = own(el);
    if (t && t.length < 24 && priceRe.test(t)) priceNodes.push(el);
  });
  const cards = [];
  const seen = new Set();
  priceNodes.forEach(pn => {
    let node = pn, container = null, hops = 0;
    while (node && hops < 7) {
      const cls = String(node.className || '');
      const txt = node.innerText || '';
      const bad = modalRe.test(cls) || node.getAttribute && node.getAttribute('role') === 'dialog';
      if (!bad && visible(node) && txt && handleRe.test(txt) && priceRe.test(txt) && txt.length < 1400) {
        container = node;
        break;
      }
      node = node.parentElement;
      hops++;
    }
    if (!container || seen.has(container)) return;
    seen.add(container);
    const text = squash(container.innerText || '');
    const handles = [];
    const hre = /@([A-Za-z0-9._]{2,40})/g;
    let m;
    while ((m = hre.exec(text)) !== null) { if (handles.indexOf(m[1]) < 0) handles.push(m[1]); }
    const titleEl = Array.from(container.querySelectorAll('*')).find(el => {
      const t = own(el);
      return t && t.length < 120 && netRe.test(t) && !priceRe.test(t);
    });
    if (!titleEl || handles.length !== 1) return;
    const titleText = titleEl ? squash(own(titleEl)) : '';
    let status = 'new';
    if (statusWords.done.test(text)) status = 'done';
    else if (statusWords.verifying.test(text)) status = 'verifying';
    else if (statusWords.busy.test(text)) status = 'busy';
    const net = (titleText.match(netRe) || [''])[0].toLowerCase();
    // the list row shows how many places are left: "المتبقي: 200"
    const rem = text.match(/المتبقي\s*[:：]?\s*([\d,]+)/);
    const remaining = rem ? (parseInt(rem[1].replace(/,/g, ''), 10) || 0) : -1;
    const id = 'c' + cards.length;
    container.setAttribute('data-prbot-card', id);
    titleEl.setAttribute('data-prbot-card-title', id);
    cards.push({
      id: id, price: (text.match(priceRe) || [''])[0],
      handles: handles, title: titleText, status: status, network: net,
      remaining: remaining,
      snippet: text.slice(0, 180)
    });
  });
  return cards;
}
