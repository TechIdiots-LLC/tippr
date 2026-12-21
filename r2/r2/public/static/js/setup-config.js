// the page's config, from its <script type="application/json" id="config">
// (utils.html js_setup): data, not code, so a Content Security Policy allows it
!function() {
  var el = document.getElementById('config');
  if (el) {
    r.setup(JSON.parse(el.textContent));
  }
}();
