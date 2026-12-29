// The rating's tiles say more when they are pointed at, tapped or tabbed to. The plate catches the light once when it is first seen.
for (const plate of document.querySelectorAll('.rating')) {
  const tiles = [...plate.querySelectorAll('li')], shut = but => tiles.forEach(t => t !== but && t.classList.remove('open'));
  tiles.forEach((t, i) => { t.style.setProperty('--i', i); t.querySelector('button').addEventListener('click', () => { shut(t); t.classList.toggle('open'); }); });
  document.addEventListener('pointerdown', e => { if (!plate.contains(e.target)) shut(); });
  plate.addEventListener('keydown', e => { if (e.key === 'Escape') { shut(); document.activeElement.blur(); } });
  plate.addEventListener('pointerover', e => { if (e.pointerType === 'mouse' && !e.target.closest('.open')) shut(); });
  new IntersectionObserver((seen, me) => { if (seen.some(x => x.isIntersecting)) { me.disconnect(); setTimeout(() => plate.firstElementChild.classList.add('lit'), 500); } }, { threshold: 0.8 }).observe(plate);
}
