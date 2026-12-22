(function () {
  "use strict";

  var root = document.querySelector("[data-visitor-assistant]");
  if (!root) return;

  var panel = root.querySelector("[data-assistant-panel]");
  var toggle = root.querySelector("[data-assistant-toggle]");
  var closeButton = root.querySelector("[data-assistant-close]");
  var form = root.querySelector("[data-assistant-form]");
  var input = root.querySelector("[data-assistant-input]");
  var sendButton = root.querySelector("[data-assistant-send]");
  var micButton = root.querySelector("[data-assistant-mic]");
  var languageSelect = root.querySelector("[data-assistant-language]");
  var voiceToggle = root.querySelector("[data-assistant-voice]");
  var messages = root.querySelector("[data-assistant-messages]");
  var status = root.querySelector("[data-assistant-status]");
  var apiUrl = root.getAttribute("data-api-url");
  var isSending = false;
  var recognitionConstructor = window.SpeechRecognition || window.webkitSpeechRecognition;
  var recognition = null;
  var listening = false;

  var languageData = {
    fr: {
      locale: "fr-FR",
      greeting: "Bonjour ! Demandez-moi les événements publiés par date, catégorie ou lieu.",
      example: "Quels événements sont prévus ce mois-ci ?",
      placeholder: "Ex. : quels événements ce mois-ci ?",
      listening: "Je vous écoute…",
      recognizing: "Recherche des événements…",
      unavailable: "La dictée vocale n’est pas disponible dans ce navigateur. Écrivez votre question.",
      microphone: "Vérifiez l’autorisation du micro dans votre navigateur.",
      network: "Impossible de contacter l’assistant. Réessayez dans un instant.",
      noSpeech: "Je n’ai pas entendu de question. Réessayez ou écrivez-la.",
      resultLimit: "Les {count} premiers résultats sont affichés.",
      eventMeta: "{date} · {location}",
    },
    en: {
      locale: "en-US",
      greeting: "Hello! Ask me about published events by date, category, or location.",
      example: "What events are happening this month?",
      placeholder: "For example: events this month",
      listening: "Listening…",
      recognizing: "Searching for events…",
      unavailable: "Voice input is unavailable in this browser. Type your question instead.",
      microphone: "Check microphone permission in your browser.",
      network: "I couldn’t contact the assistant. Please try again.",
      noSpeech: "I didn’t hear a question. Try again or type it.",
      resultLimit: "Showing the first {count} results.",
      eventMeta: "{date} · {location}",
    },
    tn: {
      locale: "ar-TN",
      greeting: "عسلامة! اسألني على التظاهرات المنشورة حسب الوقت، الصنف ولا البلاصة.",
      example: "شنية التظاهرات هذا الشهر؟",
      placeholder: "مثال: شنية التظاهرات هذا الشهر؟",
      listening: "نسمع فيك…",
      recognizing: "نلوّج على التظاهرات…",
      unavailable: "الإملاء الصوتي موش متاح في المتصفح هذا. اكتب سؤالك.",
      microphone: "تثبت من ترخيص الميكرو في المتصفح.",
      network: "ما نجمتش نتصل بالمساعد. عاود بعد شوية.",
      noSpeech: "ما سمعتش سؤالك. عاود ولا اكتب السؤال.",
      resultLimit: "نعرضلك أول {count} نتائج.",
      eventMeta: "{date} · {location}",
    },
  };

  function currentLanguage() {
    return languageData[languageSelect.value] ? languageSelect.value : "fr";
  }

  function setStatus(message) {
    status.textContent = message || "";
  }

  function appendMessage(kind, text, language, result) {
    var item = document.createElement("li");
    var paragraph = document.createElement("p");
    var lang = language || currentLanguage();
    item.className = "visitor-assistant__message visitor-assistant__message--" + kind;
    item.lang = languageData[lang].locale;
    item.dir = "auto";
    paragraph.textContent = text;
    item.appendChild(paragraph);

    if (result && result.events && result.events.length) {
      var list = document.createElement("ul");
      list.className = "visitor-assistant__event-list";
      result.events.forEach(function (event) {
        var row = document.createElement("li");
        var link = document.createElement("a");
        var meta = document.createElement("span");
        link.href = event.url;
        link.textContent = event.title;
        meta.className = "visitor-assistant__event-meta";
        meta.textContent = languageData[lang].eventMeta
          .replace("{date}", event.start)
          .replace("{location}", event.location);
        row.appendChild(link);
        row.appendChild(meta);
        list.appendChild(row);
      });
      item.appendChild(list);

      if (result.total > result.events.length) {
        var limit = document.createElement("p");
        limit.textContent = languageData[lang].resultLimit.replace(
          "{count}",
          result.events.length
        );
        item.appendChild(limit);
      }
    }

    if (result && result.filter_url) {
      var catalogLink = document.createElement("a");
      catalogLink.className = "visitor-assistant__catalog-link";
      catalogLink.href = result.filter_url;
      catalogLink.textContent = result.catalogue_label;
      item.appendChild(catalogLink);
    }

    messages.appendChild(item);
    messages.scrollTop = messages.scrollHeight;
    return item;
  }

  function speak(text) {
    if (!voiceToggle.checked || !window.speechSynthesis || !window.SpeechSynthesisUtterance) {
      return;
    }
    var lang = currentLanguage();
    var locale = languageData[lang].locale;
    var utterance = new window.SpeechSynthesisUtterance(text);
    utterance.lang = locale;
    var voices = window.speechSynthesis.getVoices();
    var voice = voices.find(function (candidate) {
      return candidate.lang.toLowerCase() === locale.toLowerCase();
    });
    if (!voice && lang === "tn") {
      voice = voices.find(function (candidate) {
        return candidate.lang.toLowerCase().indexOf("ar") === 0;
      });
    }
    if (!voice) {
      voice = voices.find(function (candidate) {
        return candidate.lang.toLowerCase().indexOf(locale.slice(0, 2).toLowerCase()) === 0;
      });
    }
    if (voice) utterance.voice = voice;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  }

  function getCsrfToken() {
    var hiddenToken = form.querySelector('input[name="csrfmiddlewaretoken"]');
    if (hiddenToken && hiddenToken.value) return hiddenToken.value;
    var cookies = document.cookie ? document.cookie.split(";") : [];
    for (var i = 0; i < cookies.length; i += 1) {
      var cookie = cookies[i].trim();
      if (cookie.indexOf("csrftoken=") === 0) {
        return decodeURIComponent(cookie.slice("csrftoken=".length));
      }
    }
    return "";
  }

  function sendQuestion(question) {
    var message = (question || input.value).trim();
    if (!message || isSending) return;

    appendMessage("user", message, currentLanguage());
    input.value = "";
    isSending = true;
    sendButton.disabled = true;
    setStatus(languageData[currentLanguage()].recognizing);

    window.fetch(apiUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": getCsrfToken(),
      },
      body: JSON.stringify({
        message: message,
        language: currentLanguage(),
      }),
    })
      .then(function (response) {
        return response.json().then(function (data) {
          if (!response.ok) {
            throw new Error(data.error || languageData[currentLanguage()].network);
          }
          return data;
        });
      })
      .then(function (data) {
        appendMessage("assistant", data.answer, data.language, data);
        speak(data.answer);
        setStatus("");
      })
      .catch(function (error) {
        appendMessage("assistant", error.message, currentLanguage());
        setStatus("");
      })
      .finally(function () {
        isSending = false;
        sendButton.disabled = false;
        input.focus();
      });
  }

  function startRecognition() {
    if (!recognitionConstructor || listening) return;
    recognition = new recognitionConstructor();
    recognition.lang = languageData[currentLanguage()].locale;
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    recognition.onstart = function () {
      listening = true;
      micButton.setAttribute("aria-pressed", "true");
      setStatus(languageData[currentLanguage()].listening);
    };
    recognition.onresult = function (event) {
      var transcript = event.results[0][0].transcript;
      input.value = transcript;
      setStatus("");
      sendQuestion(transcript);
    };
    recognition.onerror = function (event) {
      var language = languageData[currentLanguage()];
      var errorMessage = {
        "not-allowed": language.microphone,
        "service-not-allowed": language.microphone,
        "language-not-supported": language.unavailable,
        "no-speech": language.noSpeech,
        network: language.network,
      };
      setStatus(errorMessage[event.error] || language.network);
    };
    recognition.onend = function () {
      listening = false;
      micButton.setAttribute("aria-pressed", "false");
      if (!isSending && status.textContent === languageData[currentLanguage()].listening) {
        setStatus("");
      }
    };
    try {
      recognition.start();
    } catch (error) {
      setStatus(languageData[currentLanguage()].microphone);
    }
  }

  toggle.addEventListener("click", function () {
    panel.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    if (!messages.children.length) {
      appendMessage("assistant", languageData[currentLanguage()].greeting);
    }
    input.focus();
  });

  closeButton.addEventListener("click", function () {
    if (listening && recognition) recognition.stop();
    panel.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    toggle.focus();
  });

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    sendQuestion();
  });

  micButton.addEventListener("click", startRecognition);

  languageSelect.addEventListener("change", function () {
    var language = currentLanguage();
    input.placeholder = languageData[language].placeholder;
    if (!recognitionConstructor) setStatus(languageData[language].unavailable);
  });

  if (!recognitionConstructor) {
    micButton.disabled = true;
    micButton.title = languageData[currentLanguage()].unavailable;
    setStatus(languageData[currentLanguage()].unavailable);
  }
  if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
    voiceToggle.checked = false;
    voiceToggle.disabled = true;
  }
  if (window.lucide && typeof window.lucide.createIcons === "function") {
    window.lucide.createIcons({ attrs: { "stroke-width": 1.75 } });
  }
})();
