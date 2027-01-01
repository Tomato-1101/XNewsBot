(function () {
  "use strict";
  var base = location.pathname.replace(/\/$/, "");
  var KEY = "xnews:" + base;

  function $(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  // --- 記事を開いたまま元の記事サイトへ行って戻った時に、同じ所から読めるようにする ---
  function remember() {
    try {
      sessionStorage.setItem(KEY, JSON.stringify({
        open: $("details[open]").map(function (d) { return d.id; }).filter(Boolean), y: window.scrollY
      }));
    } catch (e) { /* 保存できない環境では、開き直しになるだけ */ }
  }
  function restore() {
    var nav = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
    if (!nav || (nav.type !== "back_forward" && nav.type !== "reload")) return false;
    try {
      var s = JSON.parse(sessionStorage.getItem(KEY) || "null");
      if (!s) return false;
      s.open.forEach(function (id) { var d = document.getElementById(id); if (d) d.open = true; });
      if ("scrollRestoration" in history) history.scrollRestoration = "manual";
      window.scrollTo(0, s.y);
      return true;
    } catch (e) { return false; }
  }
  window.addEventListener("pagehide", remember);

  // --- LINE の見出しから来た時(?a=記事)は、その記事を開いて見せる ---
  if (!restore()) {
    var a = new URLSearchParams(location.search).get("a");
    var target = a && /^[0-9a-f]{8}$/.test(a) && document.getElementById("a-" + a);
    if (target) { target.open = true; target.scrollIntoView(); }
    else if (a) document.getElementById("missing").hidden = false;
  }

  // --- ジャンルの一覧: 選ぶ・外を押すと閉じる ---
  var menu = document.getElementById("menu");
  if (menu) {
    document.addEventListener("click", function (e) {
      if (menu.open && (!menu.contains(e.target) || e.target.closest("a"))) menu.open = false;
    });
  }

  // --- 記事の終わりの「閉じる」。見出しが画面の外なら、見出しの所まで戻す ---
  $("[data-close]").forEach(function (b) {
    b.addEventListener("click", function () {
      var d = b.closest("details");
      var above = d.getBoundingClientRect().top < 56;
      d.open = false;
      if (above) d.scrollIntoView();
      d.querySelector("summary").focus({ preventScroll: true });
    });
  });

  // --- AI解説: 押した時だけ作る。できあがるまで経過時間を出す ---
  $("[data-explain]").forEach(function (box) {
    var btn = box.querySelector("button");
    var status = box.querySelector("[role=status]");
    var out = box.querySelector(".explain-text");
    var url = base + "/explain?a=" + box.getAttribute("data-explain");
    var timer = null, tick = null, misses = 0;

    function stop() { clearTimeout(timer); clearInterval(tick); timer = tick = null; }
    function fail(msg) { stop(); status.textContent = msg; btn.disabled = false; }
    function wait(elapsed) {
      var from = Date.now() - elapsed * 1000;
      function show() {
        status.textContent = "AI が調べて書いています（1〜3分）… " + Math.floor((Date.now() - from) / 1000) + "秒";
      }
      clearInterval(tick);
      show();
      tick = setInterval(show, 1000);
      timer = setTimeout(function () { call("GET"); }, 5000);
    }
    function call(method) {
      fetch(url, { method: method, cache: "no-store" }).then(function (r) {
        return r.json();
      }).then(function (s) {
        misses = 0;
        if (s.status === "done") {
          stop();
          out.textContent = s.text;
          out.hidden = false;
          btn.hidden = true;
          status.textContent = "";
        } else if (s.status === "running") {
          wait(s.elapsed || 0);
        } else {
          fail(s.message || "いまはAI解説を使えません。");
        }
      }).catch(function () {
        // 作成中の一時的な通信切れでは諦めない(電波の悪い所でも、できあがれば出る)
        if (method === "GET" && ++misses < 5) { timer = setTimeout(function () { call("GET"); }, 5000); return; }
        fail("通信できませんでした。もう一度押してください。");
      });
    }
    btn.addEventListener("click", function () {
      btn.disabled = true;
      misses = 0;
      status.textContent = "確認しています…";
      call("POST");
    });
  });
})();
