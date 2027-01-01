/* Points d'accès : plan en direct (liste, fiche) et placement (formulaire). */
document.addEventListener("DOMContentLoaded", function () {
  const stage = document.querySelector("[data-plan]");
  const source = document.getElementById("venue-plans");
  if (!stage || !source || !window.FannPlan) return;
  let plans = JSON.parse(source.textContent);
  const canvas = stage.querySelector("[data-plan-canvas]");
  const mode = stage.dataset.plan;

  if (mode === "form") setUpForm();
  else setUpLive();

  function setUpLive() {
    const picker = stage.querySelector("[data-plan-event]");
    const info = stage.querySelector("[data-plan-info]");
    const total = stage.querySelector("[data-plan-inside]");
    const focus = Number(stage.dataset.planPoint) || null;
    const plan = window.FannPlan.create(canvas, { counts: true, onSelect: open });
    let current = null;
    let chosen = null;

    function find(id) { return plans.find(function (item) { return item.event === id; }); }
    function refresh(data, fresh) {
      current = data;
      if (fresh) plan.show(structuredClone(data));
      else if (plan.available) plan.update(structuredClone(data));
      total.textContent = String(data.inside);
      if (chosen) open(chosen);
    }
    function open(id) {
      const point = current.points.find(function (item) { return item.id === id; });
      if (!point) return;
      chosen = id;
      info.hidden = false;
      info.querySelector("[data-info-name]").textContent = point.name;
      info.querySelector("[data-info-place]").textContent = point.location || "Repère non précisé";
      info.querySelector("[data-info-entered]").textContent = String(point.entered);
      info.querySelector("[data-info-left]").textContent = String(point.left);
      const link = info.querySelector("[data-info-link]");
      if (link) link.href = link.dataset.infoLink.replace("/0/", "/" + id + "/");
    }

    if (!plans.length) return;
    // Par défaut : l'événement où il y a du monde, sinon le dernier à venir.
    const busiest = plans.reduce(function (best, item) { return item.inside >= best.inside ? item : best; });
    if (picker) {
      picker.value = String(busiest.event);
      picker.addEventListener("change", function () {
        chosen = null;
        info.hidden = true;
        refresh(find(Number(picker.value)), true);
      });
    }
    refresh(picker ? busiest : plans[0], true);
    if (focus) { plan.select(focus); open(focus); }

    window.setInterval(async function () {
      if (document.hidden) return;
      try {
        const response = await fetch(stage.dataset.planUrl, { headers: { Accept: "application/json" } });
        plans = (await response.json()).plans;
        const data = find(current.event);
        if (data) refresh(data, false);
      } catch (error) { /* Le plan garde les derniers chiffres. */ }
    }, 3000);
  }

  function setUpForm() {
    const form = stage.closest("form");
    const angle = form.elements.plan_angle;
    const slider = stage.querySelector("[data-plan-slider]");
    const side = stage.querySelector("[data-plan-side]");
    const own = Number(stage.dataset.planPoint) || 0;
    const sides = ["Nord", "Nord-est", "Est", "Sud-est", "Sud", "Sud-ouest", "Ouest", "Nord-ouest"];
    const plan = window.FannPlan.create(canvas, { onPlace: place, rotate: false });

    function others() {
      const data = plans.find(function (item) { return String(item.event) === form.elements.event.value; });
      return (data ? data.points : []).filter(function (point) { return point.id !== own; });
    }
    function freeAngle() {
      const used = others().map(function (point) { return point.angle; }).sort(function (a, b) { return a - b; });
      if (!used.length) return 180;
      let best = { gap: 0, angle: 180 };
      used.forEach(function (value, index) {
        const gap = index + 1 < used.length ? used[index + 1] - value : used[0] + 360 - value;
        if (gap > best.gap) best = { gap: gap, angle: Math.round(value + gap / 2) % 360 };
      });
      return best.angle;
    }
    // « Porte Nord » se place au nord tant qu'on n'a pas choisi soi-même.
    function namedAngle() {
      const text = (form.elements.name.value + " " + form.elements.location.value).toLowerCase();
      const compass = [
        [/nord[\s-]*est/, 45], [/sude?[\s-]*est/, 135], [/sude?[\s-]*ouest/, 225],
        [/nord[\s-]*ouest/, 315], [/\bnord\b/, 0], [/\best\b/, 90], [/\bsude?\b/, 180], [/\bouest\b/, 270],
      ];
      const found = compass.find(function (entry) { return entry[0].test(text); });
      return found ? found[1] : freeAngle();
    }
    function suggest() {
      if (!moved) angle.value = String(namedAngle());
      draw();
    }
    function draw() {
      const option = form.elements.event.selectedOptions[0];
      plan.show({
        title: form.elements.event.value ? option.textContent.split(" — ")[0] : "",
        inside: 0,
        points: others().concat({
          id: -1,
          name: form.elements.name.value.trim(),
          direction: form.elements.direction.value || "both",
          angle: Number(angle.value),
        }),
      });
      plan.select(-1);
      slider.value = angle.value;
      side.textContent = sides[Math.round(Number(angle.value) / 45) % 8];
    }
    function place(value) {
      angle.value = String(value);
      draw();
    }

    // Une porte existante sans réglage garde sa place automatique.
    if (angle.value === "") {
      let known = null;
      plans.forEach(function (item) {
        item.points.forEach(function (point) { if (point.id === own) known = point.angle; });
      });
      angle.value = String(known === null ? freeAngle() : known);
    }
    let moved = Boolean(own) || form.dataset.bound === "true";
    slider.addEventListener("input", function () { moved = true; place(Number(slider.value)); });
    canvas.addEventListener("pointerup", function () { moved = true; });
    form.elements.name.addEventListener("input", suggest);
    form.elements.location.addEventListener("input", suggest);
    form.elements.direction.addEventListener("change", draw);
    form.elements.event.addEventListener("change", suggest);
    draw();
  }
});
