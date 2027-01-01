/* Billet vivant : renouvelle le QR et masque tout code périmé. */
document.addEventListener("DOMContentLoaded", function () {
  const root = document.querySelector("[data-live-ticket]");
  if (!root || !["ready", "inside"].includes(root.dataset.state)) return;

  const step = Number(root.dataset.step) || 15;
  const image = root.querySelector("[data-live-image]");
  const progress = root.querySelector("[data-live-progress]");
  const seconds = root.querySelector("[data-live-seconds]");
  const veil = root.querySelector("[data-live-veil]");
  let expiresAt = Date.now() + (Number(root.dataset.expiresIn) || 0) * 1000;
  let loading = false;
  let nextTry = 0;
  // Codes reçus d'avance : le billet ouvert continue sans réseau.
  let reserve = [];
  let reserveStart = 0;
  let reserveAt = 0;

  function useReserve() {
    const index = Math.floor((Date.now() - reserveStart) / (step * 1000));
    if (!reserve[index]) return false;
    image.src = reserve[index];
    expiresAt = reserveStart + (index + 1) * step * 1000;
    veil.hidden = true;
    return true;
  }

  async function refresh() {
    if (loading || Date.now() < nextTry) return;
    loading = true;
    // En cas d'échec, nouvel essai deux secondes plus tard.
    nextTry = Date.now() + 2000;
    try {
      const refill = Date.now() - reserveAt > 60000;
      const response = await fetch(root.dataset.liveUrl + (refill ? "&reserve=1" : ""), {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      if (data.state !== root.dataset.state) {
        window.location.reload();
        return;
      }
      if (data.qr) {
        image.src = data.qr;
        expiresAt = Date.now() + data.expires_in * 1000;
        if (data.reserve) {
          reserve = data.reserve;
          reserveStart = expiresAt - step * 1000;
          reserveAt = Date.now();
        }
        root.classList.remove("is-offline");
        veil.hidden = true;
        nextTry = 0;
      }
    } catch (error) {
      root.classList.add("is-offline");
      if (veil && Date.now() >= expiresAt) veil.hidden = false;
    } finally {
      loading = false;
    }
  }

  {
    const tick = function () {
      if (Date.now() >= expiresAt) useReserve();
      const left = Math.max(0, (expiresAt - Date.now()) / 1000);
      progress.style.strokeDashoffset = String(100 - (left / step) * 100);
      progress.classList.toggle("is-ending", left < 4);
      seconds.textContent = String(Math.ceil(left));
      if (left <= 0) refresh();
      // Une page restée en veille ne doit jamais montrer un ancien code.
      if (Date.now() - expiresAt > 3000) veil.hidden = false;
    };
    tick();
    window.setInterval(tick, 200);
  }
  refresh();
  // Détecte l'entrée ou la sortie enregistrée à la porte.
  window.setInterval(refresh, 4000);
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) refresh();
  });
});
