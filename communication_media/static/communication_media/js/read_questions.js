// Conférence blanche : lit les questions à voix haute avec la voix du navigateur.
(function () {
  "use strict";
  var button = document.querySelector("[data-read-questions]");
  if (!button || !("speechSynthesis" in window)) return;
  button.hidden = false;
  button.addEventListener("click", function () {
    var speaking = window.speechSynthesis.speaking;
    window.speechSynthesis.cancel(); // un second clic arrête la lecture
    if (speaking) return;
    document.querySelectorAll("[data-question]").forEach(function (question) {
      var speech = new SpeechSynthesisUtterance(question.textContent.trim());
      speech.lang = "fr-FR";
      window.speechSynthesis.speak(speech);
    });
  });
  window.addEventListener("pagehide", function () { window.speechSynthesis.cancel(); });
})();
