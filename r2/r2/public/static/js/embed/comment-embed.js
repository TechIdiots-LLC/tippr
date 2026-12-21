;(function(App, window, undefined) {

  // a post (/v/name/comments/id/slug/) or a comment in it (.../slug/id/)
  var RE_ABS = /^https?:\/\//i;
  var RE_THREAD = /^\/?v\/[\w-]+\/comments\/[a-z0-9]+(\/|$)/i;
  var PROTOCOL = location.protocol === 'file:' ? 'https:' : '';

  function getThreadPathname(links) {
    for (var i = 0, l = links.length; i < l; i++) {
      if (RE_ABS.test(links[i].href) && RE_THREAD.test(links[i].pathname)) {
        return links[i].pathname.replace(/^\//, '');
      }
    }
    return null;
  }

  function getEmbedUrl(threadUrl, el) {
    var query = 'embed=true&created=' + el.getAttribute('data-embed-created');

    if (el.getAttribute('data-embed-type') !== 'post') {
      var context = 0;
      var showedits = el.getAttribute('data-embed-live');

      if (el.getAttribute('data-embed-parent') === 'true') {
        context++;
      }

      query += '&context=' + context +
               '&depth=' + (++context) +
               '&showedits=' + (showedits === 'true') +
               '&showmore=false';
    }

    return PROTOCOL + (threadUrl.replace(/\/$/,'')) + '?' + query;
  }

  App.init = function(options, callback) {
    options = options || {};
    callback = callback || function() {};

    var embeds = document.querySelectorAll('.tippr-embed');

    [].forEach.call(embeds, function(embed) {
      if (embed.getAttribute('data-initialized')) {
        return;
      }

      embed.setAttribute('data-initialized', true);

      var iframe = document.createElement('iframe');
      var pathname = getThreadPathname(embed.getElementsByTagName('a'));

      if (!pathname) {
        return;
      }

      var threadUrl = '//' + embed.getAttribute('data-embed-media') + '/' + pathname;

      r.frames.addPostMessageOrigin(embed.getAttribute('data-embed-media'));
      r.frames.listen('embed');

      iframe.height = iframe.style.height = 0;
      iframe.width = iframe.style.width = '100%';
      iframe.scrolling = 'no';
      iframe.frameBorder = 0;
      iframe.allowTransparency = true;
      iframe.style.display = 'none';
      iframe.style.maxWidth = '800px';
      iframe.style.minWidth = '220px';
      iframe.style.margin = '10px 0';
      iframe.style.borderRadius = '5px';
      iframe.style.boxShadow = '0 0 5px 0.5px rgba(0, 0, 0, 0.05)';
      iframe.style.borderColor = 'rgba(199,199,199, 0.55)';
      iframe.style.borderWidth = '1px';
      iframe.style.borderStyle = 'solid';
      iframe.style.boxSizing = 'border-box';
      iframe.src = getEmbedUrl(threadUrl, embed);

      r.frames.receiveMessageOnce(iframe, 'ping.embed', function(e) {
        embed.parentNode.removeChild(embed);
        iframe.style.display = 'block';

        callback(e);
        r.frames.postMessage(iframe.contentWindow, 'pong.embed', {
          type: embed.getAttribute('data-embed-type') === 'post' ? 'post' :
            embed.getAttribute('data-embed-parent') === 'true' ?
            'comment_and_parent' : 'comment',
          location: location,
          options: options,
        });
      });

      var resizer = r.frames.receiveMessage(iframe, 'resize.embed', function(e) {
        if (!iframe.parentNode) {
          resizer.off();

          return;
        }

        iframe.height = iframe.style.height = (e.detail + 'px');
      });

      embed.parentNode.insertBefore(iframe, embed);
    });
  };

  if (App.preview) {
    return;
  }

  App.init();

})((window.rembeddit = window.rembeddit || {}), window.r, this);
