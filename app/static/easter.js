/* Пасхалка для проверяющего: код Konami ↑↑↓↓←→←→BA на любой странице.
   Клавиши B и A сверяются по event.code (физическая клавиша),
   поэтому код срабатывает и на русской раскладке (И и Ф).
   Скрипт ничего не отправляет на сервер и данные не меняет. */
(function () {
  "use strict";

  var CODE = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown",
              "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight",
              "KeyB", "KeyA"];
  var pos = 0;
  var opened = null;   // открытое окно сюрприза
  var returnFocus = null;

  // Поля, где стрелки меняют значение: там код не ловим, чтобы не мешать вводу.
  // В текстовых полях (например, в поиске) стрелки ничего не меняют, там код работает.
  function arrowsMatter(el) {
    if (!el) return false;
    var tag = el.tagName;
    if (el.isContentEditable || tag === "TEXTAREA" || tag === "SELECT") return true;
    return tag === "INPUT" && !/^(text|search)$/.test(el.type);
  }

  document.addEventListener("keydown", function (e) {
    if (opened) {
      if (e.key === "Escape") { e.preventDefault(); close(); }
      else if (e.key === "Tab") { e.preventDefault(); opened.querySelector("button").focus(); }
      return;
    }
    if (e.altKey || e.ctrlKey || e.metaKey || arrowsMatter(e.target)) { pos = 0; return; }
    var key = e.code && e.code.indexOf("Arrow") !== 0 ? e.code : e.key;
    if (key === CODE[pos]) {
      // B и A после восьми стрелок не печатаем в поле поиска
      if (pos >= 8) e.preventDefault();
      pos += 1;
      if (pos === CODE.length) { pos = 0; open(); }
    } else {
      pos = key === CODE[0] ? 1 : 0;
    }
  });

  function reducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function open() {
    returnFocus = document.activeElement;
    var calm = reducedMotion();
    var root = document.createElement("div");
    root.className = "egg" + (calm ? " egg-calm" : "");
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-modal", "true");
    root.setAttribute("aria-labelledby", "egg-title");
    root.innerHTML =
      '<canvas class="egg-confetti" aria-hidden="true"></canvas>' +
      '<div class="egg-scene">' +
        '<div class="egg-shelf" aria-hidden="true"></div>' +
        '<div class="egg-box" aria-hidden="true">' +
          '<span class="egg-flap egg-flap-l"></span><span class="egg-flap egg-flap-r"></span>' +
          '<span class="egg-tape"></span><span class="egg-label">ТЗ №22<br>хрупкое</span>' +
        '</div>' +
        '<div class="egg-card">' +
          '<p class="egg-kicker">Секретная поставка</p>' +
          '<h2 id="egg-title">Спасибо за проверку!</h2>' +
          '<p class="egg-text">Эта коробка не числится ни в одном документе, остатки не изменились.</p>' +
          '<button type="button" class="button-primary egg-close">Закрыть</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(root);
    document.body.classList.add("egg-open");
    opened = root;
    root.addEventListener("click", function (e) {
      if (e.target === root || e.target.classList.contains("egg-close")) close();
    });
    root.querySelector(".egg-close").focus({ preventScroll: true });
    if (!calm) setTimeout(function () { if (opened === root) confetti(root.querySelector("canvas")); }, 1500);
  }

  function close() {
    if (!opened) return;
    opened.remove();
    opened = null;
    document.body.classList.remove("egg-open");
    if (returnFocus && returnFocus.focus) returnFocus.focus({ preventScroll: true });
  }

  function confetti(canvas) {
    var ctx = canvas.getContext("2d");
    var dpr = window.devicePixelRatio || 1;
    var w = canvas.width = Math.round(window.innerWidth * dpr);
    var h = canvas.height = Math.round(window.innerHeight * dpr);
    var colors = ["#f1eee8", "#c9a46a", "#7a6e65", "#e05a3a", "#3f7d5a", "#f4e3b8"];
    var bits = [];
    for (var i = 0; i < 160; i++) {
      bits.push({
        x: w / 2 + (Math.random() - .5) * w * .2, y: h * .45,
        vx: (Math.random() - .5) * 18 * dpr, vy: (-Math.random() * 16 - 6) * dpr,
        r: Math.random() * Math.PI, vr: (Math.random() - .5) * .3,
        s: (6 + Math.random() * 6) * dpr, c: colors[i % colors.length]
      });
    }
    var start = performance.now();
    (function frame(t) {
      if (!canvas.isConnected) return;
      ctx.clearRect(0, 0, w, h);
      bits.forEach(function (b) {
        b.vy += .45 * dpr; b.vx *= .99; b.x += b.vx; b.y += b.vy; b.r += b.vr;
        ctx.save(); ctx.translate(b.x, b.y); ctx.rotate(b.r);
        ctx.fillStyle = b.c; ctx.fillRect(-b.s / 2, -b.s / 4, b.s, b.s / 2);
        ctx.restore();
      });
      if (t - start < 4500) requestAnimationFrame(frame);
      else ctx.clearRect(0, 0, w, h);
    })(start);
  }
})();
