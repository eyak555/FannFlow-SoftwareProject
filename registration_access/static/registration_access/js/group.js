/* Inscription de groupe : dépôt du fichier et contrôle de l'aperçu. */
document.addEventListener("DOMContentLoaded", function () {
  const importForm = document.querySelector("[data-group-import]");
  if (importForm) setUpImport(importForm);
  const reviewForm = document.querySelector("[data-group-review]");
  if (reviewForm) setUpReview(reviewForm);

  function setUpImport(form) {
    const drop = form.querySelector("[data-drop]");
    const input = form.elements.guest_file;
    const preview = form.querySelector("[data-drop-preview]");
    const loading = form.querySelector("[data-group-loading]");

    function showFile() {
      const file = input.files[0];
      drop.classList.toggle("has-file", Boolean(file));
      if (!file) return;
      form.querySelector("[data-drop-title]").textContent = file.name;
      form.querySelector("[data-drop-hint]").textContent = "Fichier prêt. Cliquez pour en choisir un autre.";
      if (preview.src) URL.revokeObjectURL(preview.src);
      preview.hidden = !file.type.startsWith("image/");
      if (!preview.hidden) preview.src = URL.createObjectURL(file);
    }
    input.addEventListener("change", showFile);
    ["dragenter", "dragover"].forEach(function (name) {
      drop.addEventListener(name, function (event) {
        event.preventDefault();
        drop.classList.add("is-over");
      });
    });
    ["dragleave", "drop"].forEach(function (name) {
      drop.addEventListener(name, function (event) {
        event.preventDefault();
        drop.classList.remove("is-over");
      });
    });
    drop.addEventListener("drop", function (event) {
      if (event.dataTransfer.files.length) {
        input.files = event.dataTransfer.files;
        showFile();
      }
    });
    form.addEventListener("submit", function () { loading.hidden = false; });
    window.addEventListener("pageshow", function () { loading.hidden = true; });
  }

  function setUpReview(form) {
    const rows = Array.from(form.querySelectorAll("[data-guest]"));
    const button = form.querySelector("[data-group-submit]");
    const label = form.querySelector("[data-submit-label]");
    const seats = Number(form.dataset.seats);
    const age = form.querySelector("[name=age_confirmed]");
    const labels = { ready: "Prêt", missing: "À compléter" };

    function update() {
      const totals = { ready: 0, duplicate: 0, missing: 0 };
      let included = 0;
      let blocked = false;
      rows.forEach(function (row) {
        const checked = row.querySelector("[name=included]").checked;
        totals[row.dataset.status] += 1;
        row.classList.toggle("is-excluded", !checked);
        if (checked) {
          included += 1;
          blocked = blocked || row.dataset.status === "missing";
        }
      });
      Object.keys(totals).forEach(function (key) {
        form.querySelector('[data-count="' + key + '"]').textContent = String(totals[key]);
      });
      const ageMissing = age && !age.checked;
      button.disabled = !included || blocked || included > seats || ageMissing;
      if (included > seats) label.textContent = seats + " places seulement";
      else if (blocked) label.textContent = "Complétez les lignes rouges";
      else if (ageMissing && included) label.textContent = "Confirmez l’âge des invités";
      else label.textContent = "Créer " + included + " billet" + (included > 1 ? "s" : "");
    }

    form.addEventListener("input", function (event) {
      const row = event.target.closest("[data-guest]");
      // Une ligne corrigée est revérifiée ici, puis par le serveur.
      if (row && ["name", "email"].includes(event.target.name)) {
        const name = row.querySelector("[name=name]").value.trim();
        const valid = name && row.querySelector("[name=email]").checkValidity();
        row.dataset.status = valid ? "ready" : "missing";
        const pill = row.querySelector("[data-guest-status]");
        pill.className = "guest-pill guest-pill--" + row.dataset.status;
        pill.textContent = labels[row.dataset.status];
      }
      update();
    });
    form.addEventListener("submit", function () { button.disabled = true; });
    window.addEventListener("pageshow", update);
    update();
  }
});
