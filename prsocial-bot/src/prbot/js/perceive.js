(target) => {
  const squash = (s) => (s || '').replace(/[\u200e\u200f\u2066-\u2069]/g, '').replace(/\s+/g, ' ').trim();
  const vis = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') === 0) return false;
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  };
  const wanted = squash(String(target || '')).toLowerCase().replace(/^@/, '');

  // Clear previous transient perception markers
  document.querySelectorAll('[data-prbot-hit]').forEach((el) => el.removeAttribute('data-prbot-hit'));

  let hitSeq = 0;
  const tagHit = (el, prefix) => {
    if (!el) return '';
    const existing = el.getAttribute('data-prbot-hit');
    if (existing) return existing;
    const id = prefix + '_' + (hitSeq++);
    el.setAttribute('data-prbot-hit', id);
    return id;
  };

  const url = String(location.href || '');
  const path = String(location.pathname || '');
  const title = squash(document.title || '');
  const bodyText = squash(document.body ? document.body.innerText : '');

  const loadingText = /(جار[\sٍ]?تحميل المهام|جاري تحميل المهام|جار[\sٍ]?التحميل|جاري التحميل|loading tasks)/i.test(bodyText);
  const spinners = Array.from(document.querySelectorAll('.spinner, [class*="spinner"], [class*="skeleton"], [aria-busy="true"]')).filter(vis);
  const loading = loadingText || (spinners.length > 0 && bodyText.length < 300);

  // Extract worker's own handle so we never confuse "الحساب @worker" with the target
  let workerHandle = '';
  const ownMatch = bodyText.match(/الحساب\s+@([A-Za-z0-9._]{2,40})/);
  if (ownMatch) workerHandle = ownMatch[1].toLowerCase();

  // Detect modal / panel containers
  const overlaySel = '.ov-box, [class*="ov-"], [role="dialog"], .modal, [class*="modal"], [class*="sheet"], [class*="drawer"]';
  const panelSel = overlaySel + ', div.tk';
  const panelCandidates = Array.from(document.querySelectorAll(panelSel)).filter((el) => {
    if (!vis(el)) return false;
    const t = squash(el.innerText || '');
    return t.length > 10 && t.length < 5000;
  });

  const scorePanel = (el) => {
    let sc = 0;
    const t = squash(el.innerText || '');
    const isOverlay = !!(el.closest && el.closest(overlaySel));
    if (isOverlay) sc += 50;
    if (el.classList && el.classList.contains('tk')) sc += 25;
    if (el.querySelector('[data-go="apicheck"]')) sc += 30;
    if (el.querySelector('.stp, .step, [data-go="cancel"], [data-go="next"]')) sc += 20;
    if (/التحقق من متابعتي|تم الإرسال للمراجعة|كل الأماكن محجوزة|المكافأة/.test(t)) sc += 25;
    if (wanted && t.toLowerCase().indexOf(wanted) > -1) sc += 20;
    // Slightly prefer tighter panel over outer wrapper
    sc -= Math.min(20, Math.floor(t.length / 400));
    return sc;
  };

  let bestPanel = null;
  let bestScore = -999;
  panelCandidates.forEach((el) => {
    const sc = scorePanel(el);
    if (sc > bestScore) {
      bestScore = sc;
      bestPanel = el;
    }
  });

  const classifyVerdict = (txt) => {
    if (!txt) return '';
    if (/تم الدفع|مهمة مكتملة|مدفوعة|task completed/i.test(txt)) return 'paid';
    if (/تم الرفض|مرفوض|rejected/i.test(txt)) return 'rejected';
    if (/تم الإرسال للمراجعة|تم ارسال للمراجعة|تستغرق المراجعة عادة|تُضاف المكافأة إلى رصيدك بعد القبول|تضاف المكافاة الي رصيدك/i.test(txt)) return 'submitted_review';
    if (/قيد المراجعة|under review/i.test(txt)) return 'review';
    if (/كل الأماكن محجوزة|حُجز آخر مكان|لا توجد أماكن|مهمة أخرى قيد التنفيذ/i.test(txt)) return 'refused';
    if (/جار[يٍ]?\s*التحقق\s*من\s*متابعاتك|نتحقق\s*من\s*المتابعات/i.test(txt)) return 'hold';
    if (/قيد التنفيذ|جاري التنفيذ|بدأت المهمة|in progress/i.test(txt)) return 'in_progress';
    return '';
  };

  const classifyButton = (el) => {
    const txt = squash(el.innerText || el.getAttribute('aria-label') || '');
    const dgo = (el.getAttribute('data-go') || '').toLowerCase();
    const act = (el.getAttribute('data-action') || '').toLowerCase();
    const href = (el.getAttribute('href') || '').toLowerCase();
    if (dgo === 'apicheck' || act === 'confirm' || /^(التحقق(?:\s+من\s+\S+)*|تحقق(?:\s+من\s+\S+)*|verify(?:\s+my)?(?:\s+\w+)*)$/i.test(txt)) return 'verify';
    if (dgo === 'next' || /المهمة التالية|المهمة التالي|next task/i.test(txt)) return 'next';
    if (dgo === 'continue' || dgo === 'resume' || /^(مواصلة|استكمال|متابعة المهمة|استمرار|continue|resume)(\s|$)/i.test(txt)) return 'continue';
    if (act === 'start' || /^(بدء|ابدأ|إبدأ|start)(\s|$)/i.test(txt)) return 'start';
    if (dgo === 'cancel' || /إلغاء المهمة|الغاء المهمة/i.test(txt)) return 'cancel';
    if (dgo === 'report' || /الرابط لا يعمل|رابط لا يعمل/i.test(txt)) return 'report';
    if (/فتح\s*[«"]?مهامي|my-tasks/i.test(txt) || href.indexOf('/my-tasks') > -1) return 'my_tasks';
    if (/^(إلغاء|إغلاق|close|×|x)$/i.test(txt)) return 'close';
    return 'other';
  };

  const isDisabled = (el) => !!(el.disabled || el.getAttribute('aria-disabled') === 'true' || /\bdisabled\b/i.test(el.className || ''));

  const modal = {
    open: false,
    is_overlay: false,
    handle: '',
    verdict: '',
    status_text: '',
    text: '',
    buttons: [],
    has_verify: false,
    has_start: false,
    has_next: false
  };

  if (bestPanel) {
    modal.open = true;
    modal.is_overlay = !!(bestPanel.closest && bestPanel.closest(overlaySel));
    const mtxt = squash(bestPanel.innerText || '');
    modal.text = mtxt.slice(0, 1200);
    const chip = bestPanel.querySelector('.chip');
    modal.status_text = squash(chip ? chip.innerText : '');
    const fullVerdict = classifyVerdict(mtxt);
    const chipVerdict = classifyVerdict(modal.status_text);
    modal.verdict = (fullVerdict === 'submitted_review' || fullVerdict === 'paid' || fullVerdict === 'rejected')
      ? fullVerdict
      : (chipVerdict || fullVerdict);

    // Find target handle in modal, excluding workerHandle
    const ownInModal = mtxt.match(/الحساب\s+@([A-Za-z0-9._]{2,40})/);
    const localWorker = ownInModal ? ownInModal[1].toLowerCase() : workerHandle;
    const handles = [];
    const hre = /@([A-Za-z0-9._]{2,40})/g;
    let hm;
    while ((hm = hre.exec(mtxt)) !== null) {
      if (hm[1].toLowerCase() !== localWorker && handles.indexOf(hm[1]) < 0) handles.push(hm[1]);
    }
    if (handles.length) modal.handle = handles[0];
    if (!modal.handle) {
      const links = Array.from(bestPanel.querySelectorAll('a[href*="instagram.com/"]'));
      for (const a of links) {
        const lm = (a.getAttribute('href') || '').match(/instagram\.com\/([A-Za-z0-9._]+)/i);
        if (lm && !/^(p|reel|tv|reels)$/i.test(lm[1]) && lm[1].toLowerCase() !== localWorker) {
          modal.handle = lm[1];
          break;
        }
      }
    }

    Array.from(bestPanel.querySelectorAll('button, [role="button"], a')).filter(vis).forEach((b) => {
      const txt = squash(b.innerText || b.getAttribute('aria-label') || '');
      if (!txt && !b.getAttribute('data-go')) return;
      const kind = classifyButton(b);
      const dis = isDisabled(b);
      const hit = tagHit(b, 'mbtn');
      modal.buttons.push({ hit, text: txt.slice(0, 80), kind, disabled: dis, data_go: b.getAttribute('data-go') || '' });
      if (!dis && kind === 'verify') modal.has_verify = true;
      if (!dis && kind === 'start') modal.has_start = true;
      if (!dis && kind === 'next') modal.has_next = true;
    });
  }

  // Global verify, next, and continue ('مواصلة') buttons across screen
  const verify_buttons = [];
  const next_buttons = [];
  const continue_buttons = [];
  Array.from(document.querySelectorAll('[data-go="apicheck"], [data-go="next"], [data-go="continue"], [data-go="resume"], button, [role="button"], a')).filter(vis).forEach((b) => {
    if (isDisabled(b)) return;
    const kind = classifyButton(b);
    const txt = squash(b.innerText || b.getAttribute('aria-label') || '');
    if (kind === 'verify') {
      verify_buttons.push({ hit: tagHit(b, 'vfy'), text: txt.slice(0, 80), in_modal: !!(bestPanel && bestPanel.contains(b)) });
    } else if (kind === 'next') {
      next_buttons.push({ hit: tagHit(b, 'nxt'), text: txt.slice(0, 80), in_modal: !!(bestPanel && bestPanel.contains(b)) });
    } else if (kind === 'continue') {
      const box = b.closest('div, section, header, aside') || b.parentElement;
      const ctxTxt = squash(box ? box.innerText : '').slice(0, 180);
      continue_buttons.push({ hit: tagHit(b, 'cnt'), text: txt.slice(0, 60), context: ctxTxt });
    }
  });
  if (modal.open && modal.verdict === 'review' && modal.has_next) {
    modal.verdict = 'submitted_review';
  }

  // Visible filter tabs (such as on /my-tasks: الكل / قيد التنفيذ / قيد المراجعة / تم الرفض / تم الدفع)
  const tabs = [];
  const tabSeen = new Set();
  const tabCandidates = Array.from(document.querySelectorAll('button.nrow.st, button[data-st], [role="tab"], button, a')).filter(vis);
  tabCandidates.forEach((b) => {
    const txt = squash(b.innerText || '');
    const st = (b.getAttribute('data-st') || '').trim();
    const isTabLabel = st || /^(الكل|قيد التنفيذ|قيد المراجعة|تم الرفض|تم الدفع|مكتملة|all|in progress|review|pending|paid|rejected)(\s*[\d,]+)?$/i.test(txt);
    if (!isTabLabel || txt.length > 45 || tabSeen.has(b)) return;
    // Ignore nav links or chips inside rows
    if (b.closest('.trow, .tk-item, nav')) return;
    tabSeen.add(b);
    const numM = txt.match(/([\d,]+)/);
    tabs.push({
      hit: tagHit(b, 'tab'),
      text: txt,
      data_st: st,
      count: numM ? (parseInt(numM[1].replace(/,/g, ''), 10) || 0) : null,
      active: /\b(active|on|sel|selected|cur)\b/i.test(b.className || '') || b.getAttribute('aria-selected') === 'true'
    });
  });

  // Find ANY visible compact card/row matching target handle (NOT limited to .trow or <bdi>)
  const target_hits = [];
  if (wanted) {
    const seenT = new Set();
    const clickableOrCard = Array.from(document.querySelectorAll('button.trow, .trow, .tk-item, [data-row], [data-id], tr, li, a, button, [role="button"], div'));
    const candList = [];
    for (const el of clickableOrCard) {
      if (!vis(el)) continue;
      if (bestPanel && (el === bestPanel || bestPanel.contains(el) || el.contains(bestPanel))) continue;
      const t = squash(el.innerText || '');
      if (!t || t.length < 3 || t.length > 650) continue;
      const low = t.toLowerCase();
      // Ignore worker account summary boxes like "الحساب @worker"
      if (wanted === workerHandle && /الحساب\s+@/i.test(t)) continue;
      const hrefs = el.tagName === 'A' ? (el.getAttribute('href') || '') : Array.from(el.querySelectorAll('a[href]')).map((a) => a.getAttribute('href') || '').join(' ');
      const matched = low.indexOf('@' + wanted) > -1 || low.indexOf(wanted) > -1 || hrefs.toLowerCase().indexOf(wanted) > -1;
      if (!matched) continue;
      // Only take elements that have no descendant already representing a tighter matching container, OR are canonical row/card tags
      const isRowTag = el.matches('button.trow, .trow, .tk-item, [data-row], [data-id], tr, li, button, a, [role="button"]');
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0 || rect.height > 260) continue;
      // Avoid tiny bare text spans when a clickable parent row/card exists
      if (!isRowTag && t.length < 15) continue;
      let sc = 0;
      if (el.matches('button.trow, .trow, [data-row]')) sc += 50;
      if (el.matches('.tk-item, [data-id]')) sc += 45;
      if (el.matches('button, a, [role="button"]')) sc += 30;
      if (/قيد التنفيذ|جاري التنفيذ|in progress/i.test(t)) sc += 35;
      if (/قيد المراجعة|تم الإرسال للمراجعة/i.test(t)) sc += 15;
      if (/instagram\.com|متابعة|إعجاب/i.test(t)) sc += 10;
      // Prefer tighter blocks over outer list containers
      sc -= Math.floor(t.length / 40);
      candList.push({ el, sc, t, isRowTag });
    }
    candList.sort((a, b) => b.sc - a.sc);
    for (const c of candList) {
      // Skip if an already-selected better candidate is nested inside or wraps this element redundantly
      if (seenT.has(c.el)) continue;
      let dup = false;
      for (const prev of seenT) {
        if (prev.contains(c.el) || c.el.contains(prev)) { dup = true; break; }
      }
      if (dup) continue;
      seenT.add(c.el);
      target_hits.push({
        hit: tagHit(c.el, 'tgt'),
        tag: c.el.tagName.toLowerCase(),
        text: c.t.slice(0, 180),
        verdict: classifyVerdict(c.t),
        score: c.sc
      });
      if (target_hits.length >= 5) break;
    }
  }

  // Find ANY visible in-progress row/banner even if handle is hidden/abbreviated
  const active_hits = [];
  const seenA = new Set();
  const activeEls = Array.from(document.querySelectorAll('button.trow, .trow, .tk-item, [data-row], [data-id], tr, li, button, a, [role="button"], div'));
  const activeCands = [];
  for (const el of activeEls) {
    if (!vis(el)) continue;
    if (bestPanel && (el === bestPanel || bestPanel.contains(el) || el.contains(bestPanel))) continue;
    if (el.matches('button.nrow.st, button[data-st], [role="tab"]')) continue;
    const t = squash(el.innerText || '');
    if (!t || t.length < 8 || t.length > 400) continue;
    if (!/قيد التنفيذ|مهمة جارية|مهمة حالية|in progress/i.test(t)) continue;
    if (/مهمة أخرى قيد التنفيذ/.test(t)) continue;
    if (/^قيد التنفيذ\s*[\d,]*$/i.test(t)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.height <= 0 || rect.height > 220) continue;
    let sc = el.matches('button.trow, .trow, .tk-item, [data-row], button, a, [role="button"]') ? 30 : 10;
    sc -= Math.floor(t.length / 40);
    activeCands.push({ el, sc, t });
  }
  activeCands.sort((a, b) => b.sc - a.sc);
  for (const c of activeCands) {
    let dup = false;
    for (const prev of seenA) {
      if (prev.contains(c.el) || c.el.contains(prev)) { dup = true; break; }
    }
    if (dup) continue;
    seenA.add(c.el);
    active_hits.push({
      hit: tagHit(c.el, 'act'),
      tag: c.el.tagName.toLowerCase(),
      text: c.t.slice(0, 180)
    });
    if (active_hits.length >= 5) break;
  }

  // Visible page-wide alerts
  const alerts = [];
  if (/كل الأماكن محجوزة|حُجز آخر مكان/i.test(bodyText)) alerts.push('booked_out');
  if (/مهمة أخرى قيد التنفيذ|مهمة اخري قيد التنفيذ/i.test(bodyText)) alerts.push('other_in_progress');
  if (/جار[يٍ]?\s*التحقق\s*من\s*متابعاتك|نتحقق\s*من\s*المتابعات/i.test(bodyText)) alerts.push('follow_hold');
  if (/حسابك مقيّد/.test(bodyText)) alerts.push('restricted');
  if (/(الحد الأقصى|وصلت إلى الحد|تجاوزت الحد|reach the limit)/i.test(bodyText)) alerts.push('hourly_limit');

  const visible_actions = [];
  Array.from(document.querySelectorAll('button, [role="button"], a[href]')).filter(vis).slice(0, 30).forEach((el) => {
    const txt = squash(el.innerText || el.getAttribute('aria-label') || '');
    if (!txt) return;
    visible_actions.push(txt.slice(0, 50));
  });

  return {
    url,
    path,
    title,
    loading,
    modal,
    verify_buttons,
    next_buttons,
    continue_buttons,
    tabs,
    target_hits,
    active_hits,
    alerts,
    visible_actions: visible_actions.slice(0, 20)
  };
}
