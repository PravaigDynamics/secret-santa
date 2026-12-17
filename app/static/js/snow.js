(() => {
  "use strict";
  const layer = document.querySelector("[data-snow]");
  if (!layer || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  const count = window.innerWidth < 640 ? 28 : 55;
  const frag = document.createDocumentFragment();
  for (let i = 0; i < count; i += 1) {
    const flake = document.createElement("span");
    const size = 2 + Math.random() * 4;
    flake.className = "flake";
    flake.style.left = `${Math.random() * 100}%`;
    flake.style.width = flake.style.height = `${size}px`;
    flake.style.opacity = (0.35 + Math.random() * 0.5).toFixed(2);
    flake.style.animationDuration = `${9 + Math.random() * 12}s, ${3 + Math.random() * 4}s`;
    flake.style.animationDelay = `${-Math.random() * 20}s, ${-Math.random() * 4}s`;
    frag.appendChild(flake);
  }
  layer.appendChild(frag);
})();
