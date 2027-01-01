/* Demande d'inscription : le billet se remplit pendant le choix. */
document.addEventListener("DOMContentLoaded", function () {
  "use strict";
  const root = document.querySelector("[data-live-registration]");
  if (!root) return;
  const select = root.querySelector("[name=event_id]");
  const types = Array.from(root.querySelectorAll("[name=ticket_type]"));
  const preview = root.querySelector("[data-preview]");
  const put = function (name, text) {
    root.querySelector("[data-preview-" + name + "]").textContent = text;
  };

  function update() {
    const event = select.value ? select.selectedOptions[0].dataset : null;
    const chosen = types.find(function (input) { return input.checked; });
    const type = chosen ? chosen.value : "standard";
    put("title", event ? event.title : "Choisissez un événement");
    put("date", event ? event.date : "À choisir");
    put("place", event ? event.place : "À choisir");
    put("access", event ? event.access : "À choisir");
    put("price", event && chosen ? event[type] : "À choisir");
    put("category", type === "vip" ? "VIP" : "Standard");
    preview.classList.toggle("ra-preview--vip", type === "vip");
    preview.classList.toggle("is-empty", !event);
    root.querySelectorAll("[data-price]").forEach(function (price) {
      price.textContent = event ? event[price.dataset.price] : "";
    });
  }

  select.addEventListener("change", update);
  types.forEach(function (input) { input.addEventListener("change", update); });
  update();
});
