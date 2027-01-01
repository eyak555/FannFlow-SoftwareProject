// Studio de campagne : fait travailler les agents l'un après l'autre.
(function () {
  "use strict";
  var list = document.querySelector("[data-campaign-run]");
  var form = document.querySelector("[data-campaign-form]");
  if (!list || !form || !window.fetch) return;
  var errorBox = document.querySelector("[data-campaign-error]");
  var token = form.querySelector("[name=csrfmiddlewaretoken]").value;
  form.hidden = true;

  function fail(message) {
    errorBox.textContent = message + " Vous pouvez reprendre à cette étape.";
    errorBox.hidden = false;
    form.hidden = false;
  }

  function next() {
    var agent = list.querySelector(".cm-agent--current");
    if (!agent) return window.location.reload();
    var started = Date.now();
    fetch(list.dataset.campaignRun, {
      method: "POST",
      headers: { "X-CSRFToken": token, Accept: "application/json" },
    })
      .then(function (response) {
        return response.json().then(function (data) {
          if (!response.ok) throw new Error(data.error);
          return data;
        });
      })
      .then(function (data) {
        // Laisse le temps de lire chaque étape quand elle est immédiate.
        setTimeout(function () {
          agent.classList.replace("cm-agent--current", "cm-agent--done");
          agent.querySelector(".cm-agent__message").textContent = data.message;
          var following = agent.nextElementSibling;
          if (following) following.classList.replace("cm-agent--waiting", "cm-agent--current");
          if (data.done) setTimeout(function () { window.location.reload(); }, 1200);
          else next();
        }, Math.max(0, 900 - (Date.now() - started)));
      })
      .catch(function (error) {
        fail(error instanceof SyntaxError || !error.message ? "Le serveur n’a pas répondu." : error.message);
      });
  }
  next();
})();
