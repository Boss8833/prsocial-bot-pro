() => {
  const squash = (s) => (s || '').replace(/[\u200e\u200f\u2066-\u2069]/g, '').replace(/\s+/g, ' ').trim();
  const vis = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') === 0) return false;
    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  };

  document.querySelectorAll('[data-prbot-ighit]').forEach((el) => el.removeAttribute('data-prbot-ighit'));
  let seq = 0;
  const tag = (el, pfx) => {
    if (!el) return '';
    const prev = el.getAttribute('data-prbot-ighit');
    if (prev) return prev;
    const id = pfx + '_' + (seq++);
    el.setAttribute('data-prbot-ighit', id);
    return id;
  };

  const url = String(location.href || '');
  const lowUrl = url.toLowerCase();
  const body = squash(document.body ? document.body.innerText : '');
  const lowBody = body.toLowerCase();

  let screen = 'unknown';
  if (/\/accounts\/login/i.test(lowUrl)) screen = 'login';
  else if (/\/challenge|\/accounts\/suspended/i.test(lowUrl) || /confirm you.?re human|we suspended your account|تأكيد أنك إنسان|تم تعليق حسابك/i.test(body)) screen = 'challenge';
  else if (/try again later|we restrict certain activity|action blocked|حاول مرة أخرى لاحق|تم تقييد|نفرض قيود|فشل الإجراء|temporarily blocked/i.test(body)) screen = 'rate_limited';
  else if (/page isn't available|sorry, this page isn't available|هذه الصفحة غير متوفرة|الصفحة غير متوفرة|عذراً، هذه الصفحة|عذرًا، هذه الصفحة/i.test(body)) screen = 'unavailable';

  // Detect dismissible Instagram popups ("Save your login info", "Turn on notifications", cookie banners)
  const dismiss_buttons = [];
  const follow_buttons = [];
  const following_buttons = [];
  const like_buttons = [];
  const liked_buttons = [];

  const followExactRe = /^(متابعة|متابَعة|follow|تابع|follow back|متابعة أيضًا|متابعة أيضاً|رد المتابعة)$/i;
  const followingExactRe = /^(أتابعه|تتابعه|أتابع|تتابع|متابِع|متابَع|جاري المتابعة|تمت المتابعة|تم إرسال الطلب|إلغاء المتابعة|إلغاء المتابعه|following|requested|unfollow)$/i;
  const dismissRe = /^(not now|ليس الآن|later|لاحقاً|لاحقا|skip|تخطي|close|إغلاق|السماح بكل ملفات|allow all cookies|accept all|decline optional cookies|رفض ملفات تعريف الارتباط)$/i;

  Array.from(document.querySelectorAll('button, [role="button"], a[role="button"]')).filter(vis).forEach((el) => {
    const txt = squash(el.innerText || '');
    const aria = squash(el.getAttribute('aria-label') || '');
    const probe = txt || aria;
    if (!probe) return;
    if (dismissRe.test(txt) || dismissRe.test(aria) || /allow all cookies|السماح بكل ملفات|decline optional cookies/i.test(probe)) {
      dismiss_buttons.push({ hit: tag(el, 'igdis'), text: probe.slice(0, 60) });
      return;
    }
    if (followingExactRe.test(txt) || followingExactRe.test(aria)) {
      following_buttons.push({ hit: tag(el, 'iging'), text: probe.slice(0, 60) });
      return;
    }
    if (followExactRe.test(txt) || followExactRe.test(aria)) {
      follow_buttons.push({ hit: tag(el, 'igfol'), text: probe.slice(0, 60) });
    }
  });

  Array.from(document.querySelectorAll('svg[aria-label], button[aria-label], div[role="button"][aria-label]')).filter(vis).forEach((el) => {
    const aria = squash(el.getAttribute('aria-label') || '');
    if (!aria) return;
    if (/unlike|إلغاء الإعجاب|إلغاء الاعجاب/i.test(aria)) {
      liked_buttons.push({ hit: tag(el, 'iglkd'), text: aria.slice(0, 50) });
    } else if (/^(like|إعجاب|أعجبني|اعجبني)$/i.test(aria)) {
      like_buttons.push({ hit: tag(el, 'iglik'), text: aria.slice(0, 50) });
    }
  });

  if (screen === 'unknown') {
    if (/log in|sign up|تسجيل الدخول|إنشاء حساب/i.test(lowBody) && /password|كلمة السر/i.test(lowBody) && !following_buttons.length && !follow_buttons.length) {
      screen = 'login';
    } else if (following_buttons.length) {
      screen = 'already_following';
    } else if (follow_buttons.length) {
      screen = 'follow_ready';
    } else if (liked_buttons.length) {
      screen = 'already_liked';
    } else if (like_buttons.length) {
      screen = 'like_ready';
    }
  }

  return {
    url,
    screen,
    dismiss_buttons: dismiss_buttons.slice(0, 4),
    follow_buttons: follow_buttons.slice(0, 4),
    following_buttons: following_buttons.slice(0, 4),
    like_buttons: like_buttons.slice(0, 4),
    liked_buttons: liked_buttons.slice(0, 4),
    snippet: body.slice(0, 300),
  };
}
