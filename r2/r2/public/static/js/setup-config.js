// the page's config, from its <script type="application/json" id="config">
// (utils.html js_setup): data, not code, so a Content Security Policy allows it
!function() {
  var el = document.getElementById('config');
  if (el) {
    r.setup(JSON.parse(el.textContent));
  }

  // development: less.js (loaded next, less.html) compiles the stylesheets
  if (r.config && r.config.uncompressedJS) {
    window.less = {env: 'development'};
  }

  // a site announcement this visitor closed stays hidden from the start
  // (page-setup.js handles the close button)
  try {
    var closed = window.localStorage.getItem('site-announcement-closed');
    if (closed) {
      var style = document.createElement('style');
      style.textContent = '#site-announcement[data-id="' + CSS.escape(closed) + '"] { display: none; }';
      document.head.appendChild(style);
    }
  } catch (e) {}
}();
