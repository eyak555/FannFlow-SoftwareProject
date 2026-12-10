// Bouton « Utiliser le créneau » : recopie le créneau libre proposé par le
// serveur dans le champ « Date de publication ». Le serveur revérifie la
// règle à l'enregistrement : ce script n'est qu'un raccourci.
document.querySelectorAll("[data-slot-target]").forEach(function (button) {
  button.addEventListener("click", function () {
    var field = document.getElementById(button.dataset.slotTarget);
    if (!field) return;
    field.value = button.dataset.slotValue;
    field.dispatchEvent(new Event("change", { bubbles: true }));
    field.focus();
    button.disabled = true;
    button.textContent = "Créneau appliqué : cliquez sur « Enregistrer ».";
  });
});
