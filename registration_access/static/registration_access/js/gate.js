/* Porte connectée : lit les QR par la caméra et affiche la décision. */
document.addEventListener("DOMContentLoaded", function () {
  const root = document.querySelector("[data-gate]");
  if (!root) return;
  const find = function (selector) { return root.querySelector(selector); };

  const stage = find("[data-gate-stage]");
  const video = find("[data-gate-video]");
  const canvas = find("[data-gate-canvas]");
  const context = canvas.getContext("2d", { willReadFrequently: true });
  const form = find("[data-gate-form]");
  const eventSelect = form.elements.event;
  const pointSelect = form.elements.entry_point;
  const startButton = find("[data-gate-start]");
  const hint = find("[data-gate-hint]");
  const idle = find("[data-gate-idle]");
  const result = find("[data-gate-result]");
  const analysis = find("[data-result-analysis]");
  const analysisText = find("[data-result-analysis-text]");
  const feed = find("[data-gate-feed]");
  const verify = find("[data-result-verify]");
  const next = find("[data-result-next]");
  const counts = { accepted: 0, refused: 0 };
  const plans = JSON.parse(document.getElementById("venue-plans").textContent);
  const plan = window.FannPlan.create(find("[data-gate-plan]"), { onSelect: chooseDoor, base: 50, lift: .07 });
  let shownEvent = "";
  let scanning = false;
  let nextTimer = 0;
  let resultId = 0;
  let last = { code: "", at: 0 };

  function isReady() { return Boolean(eventSelect.value && pointSelect.value); }

  function isExit() { return form.elements.passage.value === "exit"; }

  // Le plan et les listes à droite restent toujours d'accord.
  function chooseDoor(id) {
    pointSelect.value = String(id);
    pointSelect.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function updatePlan() {
    const data = plans.find(function (item) { return String(item.event) === eventSelect.value; });
    plan.setPassage(isExit() ? "exit" : "entry");
    if (eventSelect.value !== shownEvent) {
      shownEvent = eventSelect.value;
      plan.show(data ? structuredClone(data) : { title: "", inside: 0, points: [] });
      setInside(data ? data.inside : "–");
    }
    plan.select(Number(pointSelect.value) || null);
  }
  function setInside(count) { find("[data-count-inside]").textContent = String(count); }

  function updateSetup() {
    // Changer de sens ou de porte : le billet encore visible compte à nouveau.
    last.code = "";
    updatePlan();
    find("[data-entry-only]").hidden = isExit();
    find("[data-manual-submit]").textContent = isExit() ? "Valider la sortie" : "Valider l’entrée";
    startButton.disabled = !isReady();
    const option = pointSelect.options[pointSelect.selectedIndex];
    find("[data-gate-point]").textContent = isReady() ? (isExit() ? "Sortie · " : "Entrée · ") + option.textContent : "";
    if (stage.dataset.mode === "idle") {
      find("[data-gate-title]").textContent = isReady()
        ? option.textContent
        : (eventSelect.value ? "Choisissez votre porte" : "Prêt à accueillir");
      if (isReady()) hint.textContent = isExit() ? "Porte prête pour les sorties. Activez la caméra." : "Porte prête pour les entrées. Activez la caméra.";
      else if (eventSelect.value) hint.textContent = plan.available ? "Cliquez sur une porte du plan, ou utilisez la liste." : "Choisissez une porte dans la liste.";
      else hint.textContent = "Choisissez l’événement pour voir ses portes.";
    }
  }
  form.addEventListener("change", updateSetup);
  updateSetup();

  startButton.addEventListener("click", async function () {
    startButton.disabled = true;
    try {
      if (!navigator.mediaDevices) throw new Error("insecure");
      video.srcObject = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment", width: { ideal: 1280 } },
        audio: false,
      });
      await video.play();
      idle.hidden = true;
      stage.dataset.mode = "scan";
      scanning = true;
      stage.scrollIntoView({ block: "center" });
      scan();
    } catch (error) {
      hint.textContent = cameraProblem(error);
      startButton.disabled = false;
    }
  });

  function cameraProblem(error) {
    if (!navigator.mediaDevices) {
      return "La caméra demande une adresse sécurisée : ouvrez cette page sur http://localhost:8000.";
    }
    const reasons = {
      NotAllowedError: /system/i.test(error.message)
        ? "Windows bloque la caméra. Ouvrez Paramètres, Confidentialité et sécurité, Caméra, puis autorisez les applications de bureau."
        : "Le navigateur bloque la caméra. Autorisez-la à gauche de l’adresse, puis rechargez la page.",
      NotFoundError: "Aucune caméra n’est détectée sur cet ordinateur. Branchez-en une ou lisez une image du billet.",
      NotReadableError: "La caméra est déjà utilisée ou bloquée. Fermez Teams, Zoom ou l’application Caméra, puis réessayez.",
      AbortError: "La caméra n’a pas démarré. Débranchez-la ou redémarrez le navigateur, puis réessayez.",
    };
    return (reasons[error.name] || "La caméra n’a pas pu démarrer.") + " (" + error.name + ")";
  }

  // Secours sans caméra : lire le QR d'une image du billet.
  const imageInput = find("[data-gate-image]");
  imageInput.addEventListener("change", async function () {
    const file = imageInput.files[0];
    imageInput.value = "";
    if (!file) return;
    if (!isReady()) {
      hint.textContent = "Choisissez d’abord l’événement et la porte.";
      return;
    }
    let found = null;
    try {
      const picture = await createImageBitmap(file);
      // Une grande capture se lit mieux à certaines tailles : on en essaie trois.
      for (const size of [1000, 1800, 600]) {
        const scale = Math.min(1, size / Math.max(picture.width, picture.height));
        canvas.width = Math.round(picture.width * scale);
        canvas.height = Math.round(picture.height * scale);
        context.fillStyle = "#fff";
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(picture, 0, 0, canvas.width, canvas.height);
        const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
        found = window.jsQR(pixels.data, canvas.width, canvas.height);
        if (found && found.data) break;
      }
    } catch (error) { /* Le message ci-dessous suffit. */ }
    if (!found || !found.data) {
      hint.textContent = "Aucun code QR lisible sur cette image.";
      return;
    }
    idle.hidden = true;
    send(found.data);
  });

  function scan() {
    if (!scanning) return;
    if (isReady() && video.readyState >= 2) {
      const scale = Math.min(1, 800 / video.videoWidth);
      canvas.width = Math.round(video.videoWidth * scale);
      canvas.height = Math.round(video.videoHeight * scale);
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height);
      const found = window.jsQR(pixels.data, canvas.width, canvas.height);
      const now = Date.now();
      // Le même code encore devant la caméra n'est pas renvoyé tout de suite.
      if (found && found.data && !(found.data === last.code && now - last.at < 4000)) {
        send(found.data);
        return;
      }
      if (found && found.data) last.at = now;
    }
    window.setTimeout(scan, 120);
  }

  async function send(code, decision) {
    scanning = false;
    stage.dataset.mode = "checking";
    const body = new FormData(form);
    body.set("code", code);
    body.set("source", "camera");
    body.delete("identity_checked");
    if (decision) body.set(decision, "on");
    let data;
    try {
      const response = await fetch(window.location.pathname, {
        method: "POST",
        body: body,
        headers: { Accept: "application/json" },
      });
      data = await response.json();
    } catch (error) {
      data = {
        accepted: false,
        reason: "network",
        title: "Vérification impossible",
        message: "Le serveur ne répond pas. Présentez le billet à nouveau.",
      };
    }
    last = { code: code, at: Date.now() };
    show(data);
  }

  function show(data) {
    const id = ++resultId;
    verify.hidden = !data.verify;
    next.textContent = data.verify ? "Annuler" : "Billet suivant";
    if (data.verify) {
      askIdentity(data);
      return;
    }
    stage.dataset.mode = data.accepted ? (data.exit ? "left" : "accepted") : "refused";
    if (data.on_site !== undefined) setInside(data.on_site);
    find("[data-result-kicker]").textContent = data.accepted
      ? data.exit ? "Sortie enregistrée" : (data.vip ? "Accès VIP" : "Accès autorisé")
      : (isExit() ? "Sortie refusée" : "Accès refusé");
    find("[data-result-title]").textContent = data.accepted
      ? (data.exit ? "À bientôt " : "Bienvenue ") + data.name
      : data.title;
    find("[data-result-message]").textContent = data.accepted
      ? (data.group ? data.group + " · " : "") + data.ticket + (data.exit ? " · resté " + data.duration : "")
      : data.message;
    analysis.hidden = true;
    result.hidden = false;
    if (data.reason !== "network" && data.reason !== "form") remember(data);
    window.clearTimeout(nextTimer);
    if (data.accepted) {
      nextTimer = window.setTimeout(resume, 3500);
    } else {
      find("[data-result-next]").focus();
      if (data.analysis_url) explain(data.analysis_url, id);
    }
  }

  // Billet PDF : il peut être copié, l'équipe compare le nom et la pièce.
  function askIdentity(data) {
    window.clearTimeout(nextTimer);
    stage.dataset.mode = "verify";
    find("[data-result-kicker]").textContent = "Billet PDF authentique · vérifiez l’identité";
    find("[data-result-title]").textContent = data.name;
    find("[data-result-message]").textContent = [
      data.vip ? "VIP" : "", data.group, data.ticket,
    ].filter(Boolean).join(" · ");
    analysis.hidden = true;
    result.hidden = false;
    find("[data-verify-yes]").focus();
  }
  find("[data-verify-yes]").addEventListener("click", function () { decide("identity_checked"); });
  find("[data-verify-no]").addEventListener("click", function () { decide("identity_refused"); });
  function decide(decision) {
    result.hidden = true;
    send(last.code, decision);
  }

  async function explain(url, id) {
    analysis.hidden = false;
    analysis.dataset.loading = "true";
    analysisText.textContent = "Lecture du signal en cours…";
    let text = "L’explication n’est pas disponible. Le signal reste dans le Centre de vigilance.";
    try {
      const body = new FormData();
      body.set("csrfmiddlewaretoken", form.elements.csrfmiddlewaretoken.value);
      const response = await fetch(url, {
        method: "POST",
        body: body,
        headers: { Accept: "application/json" },
      });
      const data = await response.json();
      if (data.ok) text = data.message;
    } catch (error) { /* Le message par défaut reste affiché. */ }
    if (id !== resultId) return;
    delete analysis.dataset.loading;
    analysisText.textContent = text;
  }

  function remember(data) {
    const key = data.accepted ? "accepted" : "refused";
    counts[key] += 1;
    find("[data-count-" + key + "]").textContent = String(counts[key]);
    const empty = feed.querySelector(".gate__feed-empty");
    if (empty) empty.remove();
    const item = document.createElement("li");
    item.className = "gate__feed-item gate__feed-item--" + key;
    const name = document.createElement("strong");
    name.textContent = data.accepted ? data.name + (data.exit ? " (sortie)" : "") : data.title;
    const time = document.createElement("time");
    time.textContent = new Date().toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
    item.append(name, time);
    feed.prepend(item);
    while (feed.children.length > 6) feed.lastElementChild.remove();
  }

  function resume() {
    window.clearTimeout(nextTimer);
    resultId += 1;
    result.hidden = true;
    if (!video.srcObject) {
      idle.hidden = false;
      stage.dataset.mode = "idle";
      updateSetup();
      return;
    }
    stage.dataset.mode = "scan";
    last.at = Date.now();
    if (!scanning) {
      scanning = true;
      scan();
    }
  }
  find("[data-result-next]").addEventListener("click", resume);
});
