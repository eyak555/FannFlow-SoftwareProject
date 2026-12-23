(function () {
  "use strict";

  var root = document.querySelector("[data-visitor-assistant]");
  if (!root) return;

  var STORAGE_KEY = "fannflow_visitor_assistant_state_v3";
  var MAX_STORED_MESSAGES = 24;

  var panel = root.querySelector("[data-assistant-panel]");
  var toggle = root.querySelector("[data-assistant-toggle]");
  var closeButton = root.querySelector("[data-assistant-close]");
  var clearButton = root.querySelector("[data-assistant-clear]");
  var form = root.querySelector("[data-assistant-form]");
  var input = root.querySelector("[data-assistant-input]");
  var sendButton = root.querySelector("[data-assistant-send]");
  var micButton = root.querySelector("[data-assistant-mic]");
  var languageSelect = root.querySelector("[data-assistant-language]");
  var voiceToggle = root.querySelector("[data-assistant-voice]");
  var stopSpeechButton = root.querySelector("[data-assistant-stop-speech]");
  var messages = root.querySelector("[data-assistant-messages]");
  var suggestions = root.querySelector("[data-assistant-suggestions]");
  var status = root.querySelector("[data-assistant-status]");
  var apiUrl = root.getAttribute("data-api-url");
  var ttsUrl = root.getAttribute("data-tts-url") || "";

  var isSending = false;
  var recognitionConstructor = window.SpeechRecognition || window.webkitSpeechRecognition;
  var recognition = null;
  var listening = false;
  var stopRequested = false;
  var activeFilters = {};
  var lastEvents = [];
  var messageHistory = [];
  var currentSuggestions = [];
  var pendingNavTimer = null;
  var lastDetectedLanguage = "fr";
  var currentAudio = null;
  var currentAudioUrl = "";
  var ttsAbortController = null;

  var languageData = {
    fr: {
      locale: "fr-FR",
      eyebrow: "FannFlow · Agent vocal",
      title: "Assistant des événements",
      greeting:
        "Bonjour ! Donnez-moi un ordre vocal ou écrit : filtrer de A à Z, ouvrir le détail d’un événement, voir le prix, le calendrier, ou réserver.",
      examples: ["Trie les événements de A à Z", "Événements ce mois-ci", "Ouvre le calendrier"],
      placeholder: "Ex. : trie de A à Z, ouvre un événement…",
      listening: "Je vous écoute…",
      recognizing: "Exécution de votre demande…",
      navigating: "Action en cours…",
      unavailable: "La dictée vocale n’est pas disponible dans ce navigateur. Écrivez votre ordre.",
      microphone: "Vérifiez l’autorisation du micro dans votre navigateur.",
      network: "Impossible de contacter l’assistant. Réessayez dans un instant.",
      noSpeech: "Je n’ai pas entendu votre demande. Réessayez ou écrivez-la.",
      dictate: "Donner un ordre vocal",
      stopMic: "Arrêter l’écoute",
      stopSpeech: "Arrêter la lecture",
      clearChat: "Nouvelle conversation",
      voice: "Lire les réponses",
      send: "Envoyer",
      languageLabel: "Langue",
      privacy:
        "Parlez librement en français, anglais ou derja : l’agent exécute l’action et vous répond à voix haute.",
      resultLimit: "Les {count} premiers résultats sont affichés.",
      eventMeta: "{date} · {location}",
    },
    en: {
      locale: "en-US",
      eyebrow: "FannFlow · Voice agent",
      title: "Events Assistant",
      greeting:
        "Hello! Give me any voice or text order: sort events A to Z, open an event’s details, check prices, open the calendar, or register.",
      examples: ["Sort events A to Z", "Events this month", "Open calendar"],
      placeholder: "e.g. sort A to Z, open an event…",
      listening: "Listening…",
      recognizing: "Running your request…",
      navigating: "Performing action…",
      unavailable: "Voice input is unavailable in this browser. Type your command instead.",
      microphone: "Check microphone permission in your browser.",
      network: "I couldn’t contact the assistant. Please try again.",
      noSpeech: "I didn’t hear your request. Try again or type it.",
      dictate: "Give a voice command",
      stopMic: "Stop listening",
      stopSpeech: "Stop speaking",
      clearChat: "New conversation",
      voice: "Read answers aloud",
      send: "Send",
      languageLabel: "Language",
      privacy:
        "Speak freely in French, English, or Tunisian Derja: the agent performs the action and replies aloud.",
      resultLimit: "Showing the first {count} results.",
      eventMeta: "{date} · {location}",
    },
    tn: {
      locale: "ar-TN",
      eyebrow: "FannFlow · وكيل صوتي",
      title: "مساعد التظاهرات",
      greeting:
        "عسلامة! أعطيني أي أمر بالصوت ولا بالكتابة: رتب التظاهرات من A ل Z، حل تفاصيل تظاهرة، اسأل على السوم، الرزنامة ولا سجلني.",
      examples: ["رتب التظاهرات من A ل Z", "تظاهرات هذا الشهر", "وريني الرزنامة"],
      placeholder: "مثال: رتب من A ل Z، حل تظاهرة…",
      listening: "نسمع فيك…",
      recognizing: "قاعد ننفذ في طلبك…",
      navigating: "تنفيذ العملية…",
      unavailable: "الإملاء الصوتي موش متاح في المتصفح هذا. اكتب أمرك.",
      microphone: "تثبت من ترخيص الميكرو في المتصفح.",
      network: "ما نجمتش نتصل بالمساعد. عاود بعد شوية.",
      noSpeech: "ما سمعتش طلبك. عاود ولا اكتبو.",
      dictate: "أعطيني أمر صوتي",
      stopMic: "وقف السمع",
      stopSpeech: "وقف الصوت",
      clearChat: "محادثة جديدة",
      voice: "اقرأ الإجابات",
      send: "ابعث",
      languageLabel: "اللغة",
      privacy:
        "احكي بحرية بالفرنسي، الإنجليزي ولا الدارجة التونسية: المساعد ينفذ المهمة ويجاوبك بالصوت.",
      resultLimit: "نعرضلك أول {count} نتائج.",
      eventMeta: "{date} · {location}",
    },
  };

  function selectedLanguage() {
    var val = languageSelect.value;
    if (val === "auto") return "auto";
    return languageData[val] ? val : "auto";
  }

  function currentLanguage() {
    var val = languageSelect.value;
    if (val === "auto") {
      return languageData[lastDetectedLanguage] ? lastDetectedLanguage : "fr";
    }
    return languageData[val] ? val : "fr";
  }

  function refreshIcons() {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons({ attrs: { "stroke-width": 1.75 } });
    }
  }

  function currentEventId() {
    var detailNode = document.querySelector("[data-event-detail]");
    if (detailNode) {
      var idVal = parseInt(detailNode.getAttribute("data-event-detail"), 10);
      if (!isNaN(idVal)) return idVal;
    }
    var match = window.location.pathname.match(/\/evenements\/(\d+)\/?$/);
    return match ? parseInt(match[1], 10) : null;
  }

  function setStatus(message) {
    status.textContent = message || "";
  }

  function saveState() {
    try {
      var state = {
        open: !panel.hidden,
        language: selectedLanguage(),
        lastDetectedLanguage: lastDetectedLanguage,
        voiceEnabled: Boolean(voiceToggle.checked),
        activeFilters: activeFilters,
        lastEvents: lastEvents.slice(0, 8),
        suggestions: currentSuggestions.slice(0, 3),
        messages: messageHistory.slice(-MAX_STORED_MESSAGES),
      };
      window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (error) {
      // sessionStorage may be unavailable in private/sandboxed contexts.
    }
  }

  function loadState() {
    try {
      var raw = window.sessionStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      return JSON.parse(raw);
    } catch (error) {
      return null;
    }
  }

  function clearStoredState() {
    try {
      window.sessionStorage.removeItem(STORAGE_KEY);
    } catch (error) {
      // ignore
    }
  }

  function cancelPendingNavigation() {
    if (pendingNavTimer) {
      window.clearTimeout(pendingNavTimer);
      pendingNavTimer = null;
    }
  }

  function appendMessageDom(kind, text, language, result) {
    var item = document.createElement("li");
    var paragraph = document.createElement("p");
    var lang = languageData[language] ? language : currentLanguage();
    item.className = "visitor-assistant__message visitor-assistant__message--" + kind;
    item.lang = languageData[lang].locale;
    item.dir = "auto";
    paragraph.textContent = text;
    item.appendChild(paragraph);

    if (result && result.action_executed_label) {
      var badge = document.createElement("span");
      badge.className = "visitor-assistant__action-badge";
      var icon = document.createElement("i");
      icon.setAttribute("data-lucide", "check-circle-2");
      icon.setAttribute("aria-hidden", "true");
      var badgeText = document.createElement("span");
      badgeText.textContent = result.action_executed_label;
      badge.appendChild(icon);
      badge.appendChild(badgeText);
      item.appendChild(badge);
    }

    if (result && result.events && result.events.length) {
      var list = document.createElement("ul");
      list.className = "visitor-assistant__event-list";
      result.events.forEach(function (event) {
        var row = document.createElement("li");
        row.className = "visitor-assistant__event-item";
        var link = document.createElement("a");
        var meta = document.createElement("span");
        link.href = event.url;
        link.textContent = event.title;
        meta.className = "visitor-assistant__event-meta";
        var metaText = languageData[lang].eventMeta
          .replace("{date}", event.start)
          .replace("{location}", event.location);
        if (event.price_label) {
          metaText += " · " + event.price_label;
        }
        meta.textContent = metaText;
        row.appendChild(link);
        row.appendChild(meta);
        list.appendChild(row);
      });
      item.appendChild(list);

      if (result.total > result.events.length) {
        var limit = document.createElement("p");
        limit.style.marginTop = "6px";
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
      catalogLink.textContent = result.catalogue_label || languageData[lang].title;
      item.appendChild(catalogLink);
    }

    messages.appendChild(item);
    messages.scrollTop = messages.scrollHeight;
    refreshIcons();
    return item;
  }

  function appendMessage(kind, text, language, result) {
    var lang = languageData[language] ? language : currentLanguage();
    var slimResult = result
      ? {
          events: result.events || [],
          total: result.total || 0,
          filter_url: result.filter_url || "",
          catalogue_label: result.catalogue_label || "",
          action_executed_label: result.action_executed_label || "",
        }
      : null;
    messageHistory.push({
      kind: kind,
      text: text,
      language: lang,
      result: slimResult,
    });
    if (messageHistory.length > MAX_STORED_MESSAGES) {
      messageHistory = messageHistory.slice(-MAX_STORED_MESSAGES);
    }
    saveState();
    return appendMessageDom(kind, text, lang, slimResult);
  }

  function pickVoice(locale, lang) {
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
      var prefix = locale.slice(0, 2).toLowerCase();
      voice = voices.find(function (candidate) {
        return candidate.lang.toLowerCase().indexOf(prefix) === 0;
      });
    }
    return voice || null;
  }

  function setSpeakingUi(speaking) {
    if (stopSpeechButton) {
      stopSpeechButton.hidden = !speaking;
    }
  }

  function cleanupAudio() {
    if (ttsAbortController) {
      try { ttsAbortController.abort(); } catch (error) { /* ignore */ }
      ttsAbortController = null;
    }
    if (currentAudio) {
      try {
        currentAudio.onended = null;
        currentAudio.onerror = null;
        currentAudio.pause();
      } catch (error) { /* ignore */ }
      currentAudio = null;
    }
    if (currentAudioUrl) {
      try { URL.revokeObjectURL(currentAudioUrl); } catch (error) { /* ignore */ }
      currentAudioUrl = "";
    }
  }

  function stopSpeaking() {
    cancelPendingNavigation();
    cleanupAudio();
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    setSpeakingUi(false);
  }

  function speakWithBrowser(text, language, onFinish) {
    if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) {
      onFinish();
      return;
    }
    var locale = languageData[language].locale;
    var safetyMs = Math.min(Math.max(text.length * 90, 2500), 8500);

    function start() {
      var voice = pickVoice(locale, language);
      // Never read Tunisian Arabic or English with a mismatched French default voice.
      if (!voice && (language === "tn" || language === "en")) {
        onFinish();
        return;
      }
      var utterance = new window.SpeechSynthesisUtterance(text);
      utterance.lang = locale;
      if (voice) utterance.voice = voice;
      utterance.onstart = function () {
        setSpeakingUi(true);
      };
      utterance.onend = function () {
        cancelPendingNavigation();
        onFinish();
      };
      utterance.onerror = function () {
        cancelPendingNavigation();
        onFinish();
      };
      window.speechSynthesis.cancel();
      setSpeakingUi(true);
      window.speechSynthesis.speak(utterance);
      pendingNavTimer = window.setTimeout(onFinish, safetyMs);
    }

    if (window.speechSynthesis.getVoices().length) {
      start();
      return;
    }
    var started = false;
    function onVoices() {
      if (started) return;
      started = true;
      window.speechSynthesis.removeEventListener("voiceschanged", onVoices);
      start();
    }
    window.speechSynthesis.addEventListener("voiceschanged", onVoices);
    window.setTimeout(onVoices, 280);
  }

  function speak(text, lang, onDone) {
    var finished = false;
    function finish() {
      if (finished) return;
      finished = true;
      cleanupAudio();
      setSpeakingUi(false);
      if (typeof onDone === "function") onDone();
    }

    if (!text || !voiceToggle.checked) {
      if (typeof onDone === "function") {
        pendingNavTimer = window.setTimeout(finish, 650);
      }
      return;
    }

    var language = languageData[lang] ? lang : currentLanguage();

    // Primary path: authentic server-side neural voice (ar-TN-ReemNeural / en-US-AriaNeural / fr-FR-YvetteNeural).
    if (ttsUrl && window.fetch && window.Audio && window.URL && window.URL.createObjectURL) {
      cleanupAudio();
      var controller = window.AbortController ? new window.AbortController() : null;
      ttsAbortController = controller;
      setSpeakingUi(true);

      var fetchOptions = {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": getCsrfToken(),
        },
        body: JSON.stringify({
          text: text,
          language: language,
        }),
      };
      if (controller) fetchOptions.signal = controller.signal;

      window.fetch(ttsUrl, fetchOptions)
        .then(function (response) {
          var contentType = response.headers.get("content-type") || "";
          if (!response.ok || contentType.indexOf("audio/") === -1) {
            throw new Error("tts_unavailable");
          }
          return response.blob();
        })
        .then(function (blob) {
          if (finished || ttsAbortController !== controller) return;
          ttsAbortController = null;
          var audioUrl = URL.createObjectURL(blob);
          currentAudioUrl = audioUrl;
          var audio = new window.Audio(audioUrl);
          currentAudio = audio;
          var maxWait = Math.min(Math.max(text.length * 140, 6000), 22000);
          pendingNavTimer = window.setTimeout(finish, maxWait);
          audio.onended = function () {
            cancelPendingNavigation();
            finish();
          };
          audio.onerror = function () {
            cancelPendingNavigation();
            cleanupAudio();
            speakWithBrowser(text, language, finish);
          };
          var playPromise = audio.play();
          if (playPromise && typeof playPromise.catch === "function") {
            playPromise.catch(function () {
              cancelPendingNavigation();
              cleanupAudio();
              speakWithBrowser(text, language, finish);
            });
          }
        })
        .catch(function (error) {
          if (finished || (error && error.name === "AbortError")) return;
          ttsAbortController = null;
          speakWithBrowser(text, language, finish);
        });
      return;
    }

    speakWithBrowser(text, language, finish);
  }

  function hasUserMessage() {
    return Boolean(messages.querySelector(".visitor-assistant__message--user"));
  }

  function applyLanguageChrome() {
    var language = languageData[currentLanguage()];
    input.placeholder = language.placeholder;
    var eyebrow = root.querySelector("[data-assistant-eyebrow]");
    var title = root.querySelector("[data-assistant-title]");
    var voiceLabel = root.querySelector("[data-assistant-voice-label]");
    var sendLabel = root.querySelector("[data-assistant-send-label]");
    var languageLabel = root.querySelector("[data-assistant-language-label]");
    var privacy = root.querySelector("[data-assistant-privacy]");
    if (eyebrow) eyebrow.textContent = language.eyebrow;
    if (title) title.textContent = language.title;
    if (voiceLabel) voiceLabel.textContent = language.voice;
    if (sendLabel) sendLabel.textContent = language.send;
    if (languageLabel) languageLabel.textContent = language.languageLabel;
    if (privacy) privacy.textContent = language.privacy;
    if (clearButton) {
      clearButton.setAttribute("aria-label", language.clearChat);
      clearButton.setAttribute("title", language.clearChat);
    }
    if (stopSpeechButton) {
      stopSpeechButton.setAttribute("aria-label", language.stopSpeech);
      stopSpeechButton.setAttribute("title", language.stopSpeech);
    }
    if (!listening) micButton.setAttribute("aria-label", language.dictate);
  }

  function renderSuggestions(items) {
    suggestions.innerHTML = "";
    var list = items || (hasUserMessage() ? [] : languageData[currentLanguage()].examples);
    currentSuggestions = list.slice(0, 3);
    if (!list.length) {
      suggestions.hidden = true;
      return;
    }
    list.forEach(function (example) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "visitor-assistant__suggestion";
      button.textContent = example;
      button.addEventListener("click", function () {
        suggestions.hidden = true;
        sendQuestion(example);
      });
      suggestions.appendChild(button);
    });
    suggestions.hidden = false;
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

  function swapCatalogInPlace(targetUrl) {
    var container = document.querySelector("[data-events-catalog]");
    if (!container || !window.fetch || !window.DOMParser) return false;

    window.fetch(targetUrl, {
      credentials: "same-origin",
      headers: { "X-Requested-With": "fetch" },
    })
      .then(function (response) {
        if (!response.ok) throw new Error("catalog");
        return response.text();
      })
      .then(function (html) {
        var parser = new window.DOMParser();
        var doc = parser.parseFromString(html, "text/html");
        var fresh = doc.querySelector("[data-events-catalog]");
        if (!fresh) {
          window.location.assign(targetUrl);
          return;
        }
        container.innerHTML = fresh.innerHTML;
        if (window.history && window.history.pushState) {
          window.history.pushState({}, "", targetUrl);
        }
        refreshIcons();
        var heading = container.querySelector(".event-results-heading") || container;
        heading.scrollIntoView({ behavior: "smooth", block: "start" });
      })
      .catch(function () {
        window.location.assign(targetUrl);
      });
    return true;
  }

  function swapCalendarInPlace(fragmentUrl, fallbackUrl) {
    var box = document.querySelector("[data-calendar]");
    if (!box || !window.fetch) return false;

    box.classList.add("is-loading");
    window.fetch(fragmentUrl, {
      credentials: "same-origin",
      headers: { "X-Requested-With": "fetch" },
    })
      .then(function (response) {
        if (!response.ok) throw new Error("calendar");
        return response.text();
      })
      .then(function (html) {
        box.outerHTML = html;
        refreshIcons();
        var fresh = document.querySelector("[data-calendar]");
        if (fresh) fresh.scrollIntoView({ behavior: "smooth", block: "center" });
      })
      .catch(function () {
        if (fallbackUrl) window.location.assign(fallbackUrl);
      });
    return true;
  }

  function executeActionsAndSpeak(data) {
    var actions = Array.isArray(data.actions) && data.actions.length
      ? data.actions
      : data.action
        ? [data.action]
        : [];
    var spokenText = data.spoken || data.answer;
    var responseLang = data.language || currentLanguage();
    var deferredNav = null;
    var shouldClose = false;

    actions.forEach(function (action) {
      if (!action || !action.auto_execute) return;

      if (action.type === "set_language" && languageData[action.language]) {
        languageSelect.value = action.language;
        lastDetectedLanguage = action.language;
        applyLanguageChrome();
        saveState();
      } else if (action.type === "scroll") {
        if (action.direction === "down") {
          window.scrollBy({ top: Math.round(window.innerHeight * 0.75), behavior: "smooth" });
        } else {
          window.scrollTo({ top: 0, behavior: "smooth" });
        }
      } else if (action.type === "calendar_month") {
        if (!swapCalendarInPlace(action.fragment_url, action.url)) {
          deferredNav = action.url;
        }
      } else if (action.type === "apply_filters" && action.url) {
        if (!swapCatalogInPlace(action.url)) {
          deferredNav = action.url;
        }
      } else if (
        (action.type === "open_event" ||
          action.type === "open_registration" ||
          action.type === "navigate") &&
        action.url
      ) {
        deferredNav = action.url;
      } else if (action.type === "close_assistant") {
        shouldClose = true;
      }
    });

    if (deferredNav) {
      saveState();
      setStatus(languageData[responseLang].navigating);
      speak(spokenText, responseLang, function () {
        setStatus("");
        window.location.assign(deferredNav);
      });
      return;
    }

    if (shouldClose) {
      speak(spokenText, responseLang, function () {
        closePanel();
      });
      return;
    }

    speak(spokenText, responseLang);
  }

  function sendQuestion(question) {
    var message = (question || input.value).trim();
    if (!message || isSending) return;

    cancelPendingNavigation();
    stopSpeaking();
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
        language: selectedLanguage(),
        context: activeFilters,
        current_path: window.location.pathname,
        current_event_id: currentEventId(),
        last_events: lastEvents,
      }),
    })
      .then(function (response) {
        var contentType = response.headers.get("content-type") || "";
        if (contentType.indexOf("application/json") === -1) {
          throw new Error(languageData[currentLanguage()].network);
        }
        return response.json().then(function (data) {
          if (!response.ok) {
            throw new Error(data.error || languageData[currentLanguage()].network);
          }
          return data;
        });
      })
      .then(function (data) {
        if (data.language && languageData[data.language]) {
          lastDetectedLanguage = data.language;
          applyLanguageChrome();
        }
        activeFilters = data.filters || {};
        if (Array.isArray(data.events) && data.events.length) {
          lastEvents = data.events;
        }
        appendMessage("assistant", data.answer, data.language, data);
        renderSuggestions(data.suggestions || []);
        saveState();
        setStatus("");
        executeActionsAndSpeak(data);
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

  function recognitionLocales(language) {
    if (language === "tn") return ["ar-TN", "ar-SA", "ar"];
    if (language === "en") return ["en-US", "en-GB", "en"];
    return ["fr-FR", "fr"];
  }

  function stopListeningUi() {
    listening = false;
    micButton.setAttribute("aria-pressed", "false");
    micButton.classList.remove("is-listening");
    micButton.setAttribute("aria-label", languageData[currentLanguage()].dictate);
  }

  function startRecognition() {
    if (!recognitionConstructor) return;
    if (listening) {
      stopRequested = true;
      if (recognition) recognition.stop();
      return;
    }
    stopRequested = false;
    stopSpeaking();
    var locales = recognitionLocales(currentLanguage());
    var localeIndex = 0;
    var retryLocale = "";
    var submittedTranscript = "";

    recognition = new recognitionConstructor();
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognition.lang = locales[0];
    recognition.onstart = function () {
      listening = true;
      micButton.setAttribute("aria-pressed", "true");
      micButton.setAttribute("aria-label", languageData[currentLanguage()].stopMic);
      micButton.classList.add("is-listening");
      setStatus(languageData[currentLanguage()].listening);
    };
    recognition.onresult = function (event) {
      var interim = "";
      var finalText = "";
      for (var i = event.resultIndex; i < event.results.length; i += 1) {
        var result = event.results[i];
        var chunk = result[0] && result[0].transcript ? result[0].transcript : "";
        if (result.isFinal) {
          finalText += chunk;
        } else {
          interim += chunk;
        }
      }
      if (interim) {
        input.value = interim.trim();
      }
      var cleanFinal = finalText.trim();
      if (cleanFinal && cleanFinal !== submittedTranscript) {
        submittedTranscript = cleanFinal;
        input.value = cleanFinal;
        setStatus("");
        sendQuestion(cleanFinal);
      }
    };
    recognition.onerror = function (event) {
      if (stopRequested || event.error === "aborted") return;
      if (event.error === "language-not-supported" && localeIndex < locales.length - 1) {
        localeIndex += 1;
        retryLocale = locales[localeIndex];
        return;
      }
      retryLocale = "";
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
      if (stopRequested) {
        stopRequested = false;
        stopListeningUi();
        setStatus("");
        return;
      }
      if (retryLocale) {
        var nextLocale = retryLocale;
        retryLocale = "";
        recognition.lang = nextLocale;
        try {
          recognition.start();
        } catch (error) {
          stopListeningUi();
          setStatus(languageData[currentLanguage()].unavailable);
        }
        return;
      }
      stopListeningUi();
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

  function openPanel(speakGreeting) {
    panel.hidden = false;
    toggle.setAttribute("aria-expanded", "true");
    if (!messages.children.length) {
      var greeting = languageData[currentLanguage()].greeting;
      appendMessage("assistant", greeting, currentLanguage());
      renderSuggestions();
      if (speakGreeting) speak(greeting, currentLanguage());
    }
    saveState();
  }

  function closePanel() {
    if (listening && recognition) recognition.stop();
    stopSpeaking();
    panel.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    saveState();
    toggle.focus();
  }

  function resetConversation() {
    stopSpeaking();
    activeFilters = {};
    lastEvents = [];
    messageHistory = [];
    messages.innerHTML = "";
    clearStoredState();
    var greeting = languageData[currentLanguage()].greeting;
    appendMessage("assistant", greeting, currentLanguage());
    renderSuggestions();
    saveState();
    input.focus();
  }

  function restoreState() {
    var saved = loadState();
    if (!saved) {
      applyLanguageChrome();
      return;
    }
    if (saved.lastDetectedLanguage && languageData[saved.lastDetectedLanguage]) {
      lastDetectedLanguage = saved.lastDetectedLanguage;
    }
    if (saved.language === "auto" || (saved.language && languageData[saved.language])) {
      languageSelect.value = saved.language;
    }
    if (typeof saved.voiceEnabled === "boolean" && !voiceToggle.disabled) {
      voiceToggle.checked = saved.voiceEnabled;
    }
    if (saved.activeFilters && typeof saved.activeFilters === "object") {
      activeFilters = saved.activeFilters;
    }
    if (Array.isArray(saved.lastEvents)) {
      lastEvents = saved.lastEvents;
    }
    applyLanguageChrome();

    if (Array.isArray(saved.messages) && saved.messages.length) {
      messageHistory = saved.messages;
      messages.innerHTML = "";
      messageHistory.forEach(function (entry) {
        appendMessageDom(entry.kind, entry.text, entry.language, entry.result);
      });
      renderSuggestions(
        Array.isArray(saved.suggestions) && saved.suggestions.length
          ? saved.suggestions
          : []
      );
    }
    if (saved.open) {
      openPanel(false);
    }
  }

  toggle.addEventListener("click", function () {
    if (panel.hidden) {
      openPanel(true);
      input.focus();
    } else {
      closePanel();
    }
  });

  closeButton.addEventListener("click", closePanel);

  if (clearButton) {
    clearButton.addEventListener("click", resetConversation);
  }

  if (stopSpeechButton) {
    stopSpeechButton.addEventListener("click", stopSpeaking);
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    sendQuestion();
  });

  micButton.addEventListener("click", startRecognition);

  languageSelect.addEventListener("change", function () {
    var language = currentLanguage();
    applyLanguageChrome();
    stopSpeaking();
    if (!recognitionConstructor) setStatus(languageData[language].unavailable);
    if (!hasUserMessage()) {
      resetConversation();
      return;
    }
    saveState();
  });

  voiceToggle.addEventListener("change", function () {
    if (!voiceToggle.checked) stopSpeaking();
    saveState();
  });

  if (!recognitionConstructor) {
    micButton.disabled = true;
    micButton.title = languageData[currentLanguage()].unavailable;
    setStatus(languageData[currentLanguage()].unavailable);
  }
  if (!window.Audio && (!window.speechSynthesis || !window.SpeechSynthesisUtterance)) {
    voiceToggle.checked = false;
    voiceToggle.disabled = true;
  }

  restoreState();
  refreshIcons();
})();
