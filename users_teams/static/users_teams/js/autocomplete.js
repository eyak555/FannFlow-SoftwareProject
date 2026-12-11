/* Autocomplétion de la recherche des utilisateurs (Sprint 2).
 *
 * <input data-suggest-url="…"> : à chaque frappe, propose jusqu'à 8 comptes.
 * ↑ / ↓ pour naviguer, Entrée ou clic pour choisir (le champ est complété et la
 * recherche lancée), Tab pour compléter avec la première proposition, Échap pour fermer.
 */
(function () {
  "use strict";

  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // Met en gras chaque mot saisi trouvé dans le texte.
  function highlight(text, words) {
    var html = escapeHtml(text);
    words.forEach(function (word) {
      if (!word) return;
      var safe = escapeHtml(word).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      html = html.replace(new RegExp("(" + safe + ")", "ig"), "<mark>$1</mark>");
    });
    return html;
  }

  function setup(input) {
    var form = input.form;
    var box = input.closest(".search-input") || input.parentNode;
    var list = document.createElement("ul");
    var listId = input.id + "-suggestions";
    var timer = null;
    var controller = null;
    var items = [];
    var active = -1;

    box.classList.add("suggest");
    list.className = "suggest__list";
    list.id = listId;
    list.setAttribute("role", "listbox");
    list.hidden = true;
    box.appendChild(list);

    input.setAttribute("autocomplete", "off");
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-controls", listId);
    input.setAttribute("aria-expanded", "false");

    function close() {
      list.hidden = true;
      active = -1;
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    function choose(index) {
      var item = items[index];
      if (!item) return;
      input.value = item.name;
      close();
      if (form) form.submit();
    }

    function setActive(index) {
      var options = list.querySelectorAll(".suggest__option");
      if (!options.length) return;
      active = (index + options.length) % options.length;
      options.forEach(function (el, i) { el.classList.toggle("is-active", i === active); });
      input.setAttribute("aria-activedescendant", options[active].id);
      options[active].scrollIntoView({ block: "nearest" });
    }

    function render(results, query) {
      items = results;
      active = -1;
      var words = query.trim().split(/\s+/);
      if (!results.length) {
        list.innerHTML = '<li class="suggest__empty">Aucun utilisateur ne correspond à « ' + escapeHtml(query) + " ».</li>";
      } else {
        list.innerHTML = results.map(function (r, i) {
          var initials = r.name.split(" ").map(function (p) { return p.charAt(0); }).join("").slice(0, 2).toUpperCase();
          return '<li class="suggest__option" role="option" id="' + listId + "-" + i + '" data-index="' + i + '">' +
            '<span class="suggest__avatar" aria-hidden="true">' + escapeHtml(initials) + "</span>" +
            '<span class="suggest__text"><strong>' + highlight(r.name, words) + "</strong>" +
            "<small>" + highlight(r.email, words) + "</small></span>" +
            '<span class="suggest__tag' + (r.inactive ? " suggest__tag--off" : "") + '">' +
            escapeHtml(r.inactive ? "Inactif" : r.detail) + "</span>" +
            '<a class="suggest__open" href="' + escapeHtml(r.url) + '" title="Ouvrir la fiche" aria-label="Ouvrir la fiche de ' +
            escapeHtml(r.name) + '">→</a></li>';
        }).join("");
      }
      list.hidden = false;
      input.setAttribute("aria-expanded", "true");
    }

    function fetchSuggestions() {
      var query = input.value.trim();
      if (!query) { close(); return; }
      if (controller) controller.abort();
      controller = new AbortController();
      fetch(input.dataset.suggestUrl + "?q=" + encodeURIComponent(query), {
        headers: { "X-Requested-With": "XMLHttpRequest" },
        signal: controller.signal,
        credentials: "same-origin"
      })
        .then(function (response) { return response.ok ? response.json() : { results: [] }; })
        .then(function (data) { if (input.value.trim() === query) render(data.results || [], query); })
        .catch(function () { /* requête annulée ou hors ligne : on ne propose rien */ });
    }

    input.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(fetchSuggestions, 150);
    });
    input.addEventListener("focus", function () { if (input.value.trim()) fetchSuggestions(); });

    input.addEventListener("keydown", function (event) {
      if (list.hidden) return;
      if (event.key === "ArrowDown") { event.preventDefault(); setActive(active + 1); }
      else if (event.key === "ArrowUp") { event.preventDefault(); setActive(active - 1); }
      else if (event.key === "Enter" && active >= 0) { event.preventDefault(); choose(active); }
      else if (event.key === "Tab" && items.length && !event.shiftKey) {
        // Tab complète le champ avec la proposition sélectionnée (ou la première).
        event.preventDefault();
        input.value = items[active >= 0 ? active : 0].name;
        fetchSuggestions();
      }
      else if (event.key === "Escape") { close(); }
    });

    list.addEventListener("mousedown", function (event) {
      if (event.target.closest(".suggest__open")) return; // lien vers la fiche
      var option = event.target.closest(".suggest__option");
      if (option) { event.preventDefault(); choose(Number(option.dataset.index)); }
    });
    list.addEventListener("mousemove", function (event) {
      var option = event.target.closest(".suggest__option");
      if (option && Number(option.dataset.index) !== active) setActive(Number(option.dataset.index));
    });

    document.addEventListener("click", function (event) {
      if (!box.contains(event.target)) close();
    });
  }

  document.querySelectorAll("input[data-suggest-url]").forEach(setup);
})();
