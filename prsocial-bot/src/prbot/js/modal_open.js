() => {
  const nodes = Array.from(document.querySelectorAll('.ov-box, [class*="ov-"], [role="dialog"], .modal, [class*="modal"], [class*="sheet"], [class*="drawer"]'));
  return nodes.some((m) => {
    const s = getComputedStyle(m);
    return s.display !== 'none' && s.visibility !== 'hidden' && (m.offsetHeight > 0 || m.getClientRects().length > 0);
  });
}
