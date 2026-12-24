/* The safety door (CPS, D-088). It lives on the watcher's own GitHub account, apart from the school's website, so
   whoever changes the website cannot change it. It reads the watcher's last result (state.json, published on the
   «status» branch of this repository every few minutes) and says whether the website passed its last check. Only
   then does it open the family page, with the family's code after «#»: the code never leaves the phone, the door
   sends it nowhere and forgets it. The website's address comes from door.json, never from the link. */
(function () {
  "use strict";
  var ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ", DIGITS = "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹";
  var $ = function (id) { return document.getElementById(id); };
  var code = "", conf = null;

  function canonical(c) {  // as on the family page: Arabic digits, any case, O/I/L read as 0/1, dashes dropped
    return Array.from(c || "").map(function (ch) {
      var i = DIGITS.indexOf(ch);
      ch = i < 0 ? ch.toUpperCase() : String(i % 10);
      return ch === "O" ? "0" : (ch === "I" || ch === "L") ? "1" : ch;
    }).filter(function (ch) { return ALPHABET.indexOf(ch) >= 0; }).join("");
  }
  function statusUrl() {  // https://OWNER.github.io/REPO/ → the «status» branch of OWNER/REPO
    if (conf.status) { return conf.status; }
    var owner = location.hostname.split(".")[0], repo = location.pathname.split("/").filter(Boolean)[0] || "";
    return "https://raw.githubusercontent.com/" + owner + "/" + repo + "/status/state.json";
  }
  function show(kind, title, text, when) {
    $("state").className = "state " + kind;
    $("title").textContent = title;
    $("text").textContent = text || "";
    $("when").textContent = when || "";
    $("go-wrap").hidden = kind !== "ok";
    $("again-wrap").hidden = kind === "ok";
  }
  function minutes(iso) { return Math.round((Date.now() - new Date(iso).getTime()) / 60000); }
  function family() { return conf.family + (code.length === 20 ? "#" + code : ""); }
  function check() {
    show("wait", "جارٍ الفحص…", "", "");
    fetch(statusUrl() + "?t=" + Date.now(), { cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer" })
      .then(function (r) { if (!r.ok) { throw new Error("status"); } return r.json(); })
      .then(function (st) {
        var age = minutes(st.checked_at), when = "آخر فحص قبل " + age + " دقيقة.";
        if (st.state === "ok" && st.gen === conf.gen && age >= -5 && age <= (conf.max_age_minutes || 60)) {
          show("ok", "الموقع سليم", "اجتاز موقع المدرسة آخر فحص: كل صفحاته كما وضعتها المدرسة، وحسابها هو الحساب المعروف.", when);
          $("go").href = family();
          setTimeout(function () { location.replace(family()); }, 1500);
        } else if (st.state === "bad" || st.state === "stopped") {
          show("bad", "توقّف: لا تكتب رمز العائلة",
               "موقع المدرسة متوقف للفحص. لا تكتب رمز العائلة في أي صفحة، ولا تحوّل أي مال بناءً على رسالة أو صفحة، حتى تعطيكم المدرسة أوراقًا جديدة. للاستفسار اتصل بالمدرسة على الرقم المطبوع في ورقتك.", when);
        } else {
          show("warn", "لا يمكن التأكد الآن",
               "لم يُفحص الموقع منذ مدة. لا تكتب رمزك الآن؛ حاول بعد قليل، أو اتصل بالمدرسة على الرقم المطبوع في ورقتك.", when);
        }
      }, function () {
        show("warn", "لا يمكن التأكد الآن", "تعذّر الوصول إلى نتيجة الفحص. لا تكتب رمزك الآن؛ حاول بعد قليل.", "");
      });
  }
  function showPay(pay) {
    if (!pay) { return; }
    $("bank").textContent = pay.bank;
    $("account").textContent = pay.account;
    $("beneficiary").textContent = pay.beneficiary;
    $("pay-wa").textContent = "+" + pay.phone;
    $("pay-wa").href = "https://wa.me/" + pay.phone;
    $("pay").hidden = false;
  }
  document.addEventListener("DOMContentLoaded", function () {
    var raw = "";
    try { raw = decodeURIComponent(location.hash.slice(1)); } catch (e) { raw = ""; }
    code = canonical(raw);
    if (location.hash) { history.replaceState(null, "", location.pathname); }  // the code is not left in the address
    $("again").addEventListener("click", check);
    fetch("door.json", { cache: "no-store", credentials: "omit" }).then(function (r) { return r.json(); }).then(function (c) {
      conf = c;
      $("school").textContent = c.school || "";
      showPay(c.pay);
      check();
    }, function () { show("warn", "لا يمكن التأكد الآن", "تعذّر فتح إعدادات هذه الصفحة؛ حاول بعد قليل.", ""); });
  });
})();
