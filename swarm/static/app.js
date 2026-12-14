// Live pages: refetch while agents are working and swap the live region.
const live = document.querySelector("[data-live]");
if (live?.dataset.active === "1") {
  const tick = async () => {
    try {
      const html = await (await fetch(location.href)).text();
      const doc = new DOMParser().parseFromString(html, "text/html");
      const fresh = doc.querySelector("[data-live]");
      if (!fresh) return location.reload();
      if (fresh.dataset.active !== "1") return location.reload();
      if (fresh.innerHTML !== live.innerHTML && !live.contains(document.activeElement)) {
        live.innerHTML = fresh.innerHTML;
      }
    } catch { /* server restarting: try again */ }
    setTimeout(tick, 900);
  };
  setTimeout(tick, 600);
}

document.addEventListener("submit", (e) => {
  const question = e.target.dataset.confirm;
  if (question && !confirm(question)) e.preventDefault();
});

// Landing: topic switcher.
const samples = document.getElementById("samples");
if (samples) {
  const lines = JSON.parse(samples.textContent);
  const buttons = document.querySelectorAll("[data-topic]");
  buttons.forEach((b) => b.addEventListener("click", () => {
    buttons.forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    document.querySelectorAll("[data-voice]").forEach((q) => {
      q.textContent = lines[b.dataset.topic][q.dataset.voice];
    });
  }));
}

// Landing: the cast watches the pointer.
const stage = document.querySelector(".stage");
if (stage && matchMedia("(hover: hover) and (prefers-reduced-motion: no-preference)").matches) {
  const masks = [...stage.querySelectorAll(".mask")];
  let queued = false;
  addEventListener("pointermove", (e) => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      for (const m of masks) {
        const r = m.getBoundingClientRect();
        const dx = e.clientX - (r.left + r.width / 2), dy = e.clientY - (r.top + r.height * 0.46);
        const far = Math.hypot(dx, dy) || 1, reach = Math.min(far / 40, 5.5);
        m.style.setProperty("--x", `${(dx / far) * reach}px`);
        m.style.setProperty("--y", `${(dy / far) * reach}px`);
      }
    });
  }, { passive: true });
}
