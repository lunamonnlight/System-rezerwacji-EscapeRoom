/* Widżet rezerwacji – wklej na stronę:
   <div id="profesor-escape-widget"></div>
   <script src="{{ origin }}/widget/embed.js" data-pokoj="3" data-motyw="ciemny" data-kolor="#f5b301" async></script> */
(function () {
  var ORIGIN = "{{ origin|escapejs }}", PATH = "{{ path|escapejs }}";
  var script = document.currentScript;
  var data = (script && script.dataset) || {};
  var params = new URLSearchParams();
  ["pokoj", "motyw", "kolor"].forEach(function (k) { if (data[k]) params.set(k, data[k]); });

  var holder = document.getElementById(data.target || "profesor-escape-widget");
  if (!holder) { holder = document.createElement("div"); script.parentNode.insertBefore(holder, script); }

  var frame = document.createElement("iframe");
  frame.src = ORIGIN + PATH + "?" + params.toString();
  frame.title = "Rezerwacja escape room";
  frame.loading = "lazy";
  frame.style.cssText = "width:100%;min-height:480px;border:0;border-radius:12px;display:block;";
  holder.appendChild(frame);

  window.addEventListener("message", function (e) {
    if (e.origin !== ORIGIN || e.source !== frame.contentWindow) return;
    if (e.data && e.data.type === "pe-widget-height") frame.style.height = (e.data.height + 4) + "px";
  });
})();
