() => {
  const re = /\$?\s*\d+(?:[.,]\d+)?/g;
  const text = document.body ? (document.body.innerText || '') : '';
  const labels = /(الرصيد|balance|رصيدك)/i;
  const lines = text.split('\n').map(s => s.trim()).filter(Boolean);
  for (let i = 0; i < lines.length; i++) {
    if (labels.test(lines[i])) {
      for (let j = i; j < Math.min(lines.length, i + 4); j++) {
        const m = lines[j].match(re);
        if (m) return m[0].replace(/\s/g, '');
      }
    }
  }
  const all = text.match(re);
  return all && all.length ? all[0].replace(/\s/g, '') : '';
}
