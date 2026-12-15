() => {
  const m = document.querySelector('[role="dialog"], .modal, [class*="modal"], [class*="sheet"]');
  if (!m) return false;
  const s = getComputedStyle(m);
  return s.display !== 'none' && s.visibility !== 'hidden' && m.offsetHeight > 0;
}
