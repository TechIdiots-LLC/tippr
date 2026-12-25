;(function(App, r, window, undefined) {
  App.VERSION = '0.1';

  var RE_HOST = /^https?:\/\/([^\/|?]+).*/;
  // the frame's <script type="application/json" id="embed-config">
  var configEl = document.getElementById('embed-config');
  var config = configEl ? JSON.parse(configEl.textContent) : {};

  if (document.referrer && document.referrer.match(RE_HOST)) {
    r.frames.addPostMessageOrigin(RegExp.$1);
  }

  r.frames.listen('embed');

  function checkHeight() {
    var height = document.body.clientHeight;

    if (height && App.height !== height) {
      App.height = height;

      r.frames.postMessage(window.parent, 'resize.embed', height, { targetOrigin: '*' });
    }
  }

  function clipComments() {
    var height = config.comment_max_height;
    var flex = 30;

    if (!height) {
      return;
    }

    function expandComment(e) {
      var el = this;

      el.previousSibling.style.maxHeight = '';
      el.parentNode.className =
        el.parentNode.className.replace(' tippr-embed-comment-fade', '');
    }

    var blockquotes = document.getElementsByTagName('blockquote');

    for (var i = 0, l = blockquotes.length; i < l; i++) {
      if (blockquotes[i].clientHeight > height + flex) {
        blockquotes[i].style.maxHeight = height + 'px';
        blockquotes[i].parentNode.className += ' tippr-embed-comment-fade';
        blockquotes[i].nextSibling.addEventListener('click', expandComment, false);
      }
    }
  }

  setInterval(checkHeight, 100);

  r.frames.receiveMessage(window.parent, 'pong.embed', function(e) {
    clipComments();
  });

  r.frames.postMessage(window.parent, 'ping.embed', {
    config: config,
  });

})((window.rembeddit = window.rembeddit || {}), window.r, this);
