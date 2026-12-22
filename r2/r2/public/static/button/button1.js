// A tippr button for other sites: this script adds an iframe with
// button1.html from wherever it was loaded. Its options are data-
// attributes on the script tag (data-url, data-title, data-target (a
// vault), data-bgcolor, data-bordercolor, data-newwindow), or, as before,
// tippr_url, tippr_title, ... set by the page first (an inline script,
// which a Content Security Policy may block).
(function() {
  var script = document.currentScript || (function() {
    var scripts = document.getElementsByTagName('script');
    return scripts[scripts.length - 1];
  })();
  var base = script.src.substring(0, script.src.lastIndexOf('/') + 1);
  var data = script.dataset || {};
  function option(name) {
    return data[name] || window['tippr_' + name];
  }
  var src = base + 'button1.html?url=' +
      encodeURIComponent(option('url') || window.location.href);
  var options = {
    title: option('title'),
    vault: option('target'),
    bgcolor: option('bgcolor'),
    bordercolor: option('bordercolor'),
    newwindow: option('newwindow')
  };
  for (var name in options) {
    if (options[name]) {
      src += '&' + name + '=' + encodeURIComponent(options[name]);
    }
  }
  var frame = document.createElement('iframe');
  frame.src = src;
  frame.title = 'votes for this page';
  frame.height = '22';
  frame.width = '120';
  frame.scrolling = 'no';
  frame.frameBorder = '0';
  script.parentNode.insertBefore(frame, script.nextSibling);
})();
