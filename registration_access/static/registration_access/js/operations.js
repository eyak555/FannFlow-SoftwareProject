document.addEventListener("DOMContentLoaded", function () {
  const eventSelect = document.querySelector("[data-site-location-select]");
  const eventLocation = document.getElementById("id_event_site_location");

  if (eventSelect && eventLocation) {
    const updateEventLocation = function () {
      const option = eventSelect.options[eventSelect.selectedIndex];
      eventLocation.value = option ? option.dataset.siteLocation || "" : "";
    };

    eventSelect.addEventListener("change", updateEventLocation);
    updateEventLocation();
  }

  const checkInEvent = document.querySelector("[data-access-event-select]");
  const entryPointSelect = document.getElementById("id_entry_point");

  if (checkInEvent && entryPointSelect) {
    // Entrée ou sortie : seules les portes ouvertes dans ce sens restent.
    const passages = Array.from(document.querySelectorAll("[name=passage]"));
    const updateEntryPoints = function (resetSelection) {
      const eventId = checkInEvent.value;
      const chosen = passages.find(function (input) { return input.checked; });
      const passage = chosen ? chosen.value : "entry";

      Array.from(entryPointSelect.options).forEach(function (option) {
        const available = !option.value || (
          option.dataset.eventId === eventId
          && ["both", passage].includes(option.dataset.direction)
        );
        option.hidden = !available;
        option.disabled = !available;
      });

      const selectedOption = entryPointSelect.options[entryPointSelect.selectedIndex];
      if (resetSelection || (selectedOption && selectedOption.disabled)) {
        entryPointSelect.value = "";
      }
      entryPointSelect.disabled = !eventId;
    };

    checkInEvent.addEventListener("change", function () {
      updateEntryPoints(true);
    });
    passages.forEach(function (input) {
      input.addEventListener("change", function () { updateEntryPoints(false); });
    });
    updateEntryPoints(false);
  }
});
