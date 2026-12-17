(() => {
  "use strict";
  const root = document.querySelector("[data-draw-root]");
  const form = root && root.querySelector("[data-draw-form]");
  if (!form) return;

  const gift = root.querySelector("[data-gift]");
  const button = root.querySelector("[data-draw-button]");
  const ready = root.querySelector(".draw-ready");
  const result = root.querySelector(".draw-result");
  const receiverEl = root.querySelector("[data-receiver]");
  const errorEl = root.querySelector("[data-draw-error]");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wait = (ms) => new Promise((r) => setTimeout(r, reduceMotion ? 0 : ms));

  const showError = (message) => {
    errorEl.textContent = message;
    errorEl.hidden = false;
    gift.classList.remove("is-shaking");
    button.disabled = false;
    button.textContent = "Draw my person";
  };

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorEl.hidden = true;
    button.disabled = true;
    button.textContent = "Opening...";
    gift.classList.add("is-shaking");

    try {
      const [response] = await Promise.all([
        fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "fetch" },
          credentials: "same-origin",
        }),
        wait(1400),
      ]);
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.receiver) {
        showError(data.error || "Something went wrong. Please reload the page and try again.");
        return;
      }
      gift.classList.remove("is-shaking");
      gift.classList.add("is-open");
      ready.hidden = true;
      await wait(550);
      receiverEl.textContent = data.receiver;
      result.hidden = false;
      result.classList.add("is-revealing");
      root.dataset.state = "revealed";
    } catch (_err) {
      showError("We could not reach the server. Check your connection and try again.");
    }
  });
})();
