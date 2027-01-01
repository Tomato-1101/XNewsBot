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

  // --- LINE の要点から来た時(?a=記事)は、その記事を開いて見せる ---
  if (!restore()) {
    var a = new URLSearchParams(location.search).get("a");
    var target = a && /^[0-9a-f]{8}$/.test(a) && document.getElementById("a-" + a);
    if (target) { target.open = true; target.scrollIntoView(); }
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

  // --- スマホの通知と、ホーム画面のアイコンから開いた時 ---
  var box = document.getElementById("phone");
  if (box) setupPhone(box, box.getAttribute("data-home"));

  function setupPhone(box, home) {
    var text = box.querySelector("p"), btn = box.querySelector("button");
    var app = navigator.standalone === true || matchMedia("(display-mode: standalone)").matches;
    var ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
    var left = 0;

    // アイコンから開いた画面は閉じずに残るので、時間をおいて戻った時に新しい回があれば移る
    if (app) {
      document.addEventListener("visibilitychange", function () {
        if (document.hidden) { left = Date.now(); return; }
        if (!left || Date.now() - left < 1800000) return;
        fetch(home, { method: "HEAD", cache: "no-store" }).then(function (r) {
          if (r.ok && new URL(r.url).pathname !== base) location.replace(home);
        }).catch(function () { /* 通信できない時は、いまの回のまま */ });
      });
    }

    function button(label, act) {
      btn.hidden = !label;
      btn.disabled = false;
      btn.textContent = label || "";
      btn.onclick = act && function () {
        btn.disabled = true;
        act().catch(function () { text.textContent = "うまくいきませんでした。もう一度押してください。"; btn.disabled = false; });
      };
    }
    function api(method, sub) {
      return fetch(home + "/push", { method: method, body: JSON.stringify({ endpoint: sub.endpoint }) }).then(function (r) {
        if (!r.ok) throw new Error(String(r.status));
      });
    }

    if (!("serviceWorker" in navigator && "PushManager" in window && "Notification" in window)) {
      if (ios && !app) {
        text.textContent = "Safari の共有ボタンから「ホーム画面に追加」すると、アイコンからいつも最新のニュースを開けて、" +
          "朝の更新の通知も受け取れます。LINE の中で開いている時は、先に Safari で開いてください。";
      }
      return;
    }
    // アイコンから開いた人には最初に見せる。後から差し込むと見出しがずれて押し間違えるので、先に場所を取る
    if (app && Notification.permission === "default") document.querySelector(".lead").after(box);
    fetch(home + "/push", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (s) {
      if (!s.key) return;
      return navigator.serviceWorker.register("/n/sw.js?h=" + encodeURIComponent(home), { scope: "/n/" }).then(function (reg) {
        function show() {
          return reg.pushManager.getSubscription().then(function (sub) {
            if (Notification.permission === "denied") {
              text.textContent = "通知は、この端末の設定で止められています。";
              button(null);
            } else if (sub) {
              text.textContent = "朝の更新を、この端末に通知します。";
              button("通知を止める", function () {
                return api("DELETE", sub).then(function () { return sub.unsubscribe(); }).then(show);
              });
              return api("POST", sub);   // サーバー側の登録が消えていても、開くたびに直る
            } else {
              text.textContent = "朝の更新を、この端末に通知できます。";
              button("通知を受け取る", function () {
                return Notification.requestPermission().then(function (p) {
                  if (p !== "granted") return show();
                  return reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: s.key }).then(function (sub) {
                    return api("POST", sub);
                  }).then(show);
                });
              });
            }
          });
        }
        return navigator.serviceWorker.ready.then(show);
      });
    }).catch(function () { /* 通知が使えなくても、読むのには困らない */ });
  }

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
