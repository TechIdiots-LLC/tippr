/*
  Google Analytics and Tag Manager, once the visitor allows them (utils.html
  googleanalytics, which writes the settings in #privacy-choice-config just
  before this script): never with Do Not Track or Global Privacy Control,
  and with /admin/site's "ask first" only after the visitor says yes. Was
  an inline script, which a Content Security Policy without 'unsafe-inline'
  blocks.
 */
(function() {
  var cfgEl = document.getElementById('privacy-choice-config');
  if (!cfgEl) {
    return;
  }
  var cfg = JSON.parse(cfgEl.textContent);
  var nav = window.navigator || {};
  if (nav.doNotTrack == '1' || window.doNotTrack == '1' ||
      nav.globalPrivacyControl === true) {
    return;
  }
  var id = cfg.id;
  var gtmJail = cfg.gtmJail;
  var mode = cfg.mode;
  var member = cfg.member;
  var saved = cfg.saved;
  var COOKIE = 'tippr_analytics_consent';

  function fromCookie() {
    var m = document.cookie.match(/(?:^|; )tippr_analytics_consent=(granted|denied)/);
    return m ? m[1] : null;
  }

  function remember(choice) {
    document.cookie = COOKIE + '=' + choice + '; path=/; max-age=31536000; SameSite=Lax' +
        (location.protocol == 'https:' ? '; Secure' : '');
  }

  function keepWithAccount(choice) {
    if (!member) {
      return;
    }
    var xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/analytics_consent.json');
    xhr.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
    xhr.send('consent=' + choice + '&uh=' + encodeURIComponent(cfg.modhash));
  }

  function loadTagManager() {
    var frame = document.createElement('iframe');
    frame.style.display = 'none';
    frame.referrerPolicy = 'no-referrer';
    frame.id = 'gtm-jail';
    frame.name = JSON.stringify({ vault: (window.r && r.config) ? r.config.post_site : null });
    frame.src = gtmJail;
    document.body.appendChild(frame);
  }

  function load() {
    if (gtmJail) {
      if (document.body) {
        loadTagManager();
      } else {
        document.addEventListener('DOMContentLoaded', loadTagManager);
      }
    }
    if (!id) {
      return;
    }
    var s = document.createElement('script');
    s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(id);
    document.head.appendChild(s);
    window.dataLayer = window.dataLayer || [];
    window.gtag = function() { window.dataLayer.push(arguments); };
    window.gtag('js', new Date());
    window.gtag('config', id, {
      anonymize_ip: true,
      user_type: member ? 'member' : 'guest',
      ui_type: cfg.uitype
    });
  }

  function decide(choice) {
    remember(choice);
    keepWithAccount(choice);
    var banner = document.getElementById('analytics-consent');
    if (banner) {
      banner.parentNode.removeChild(banner);
    }
    if (choice == 'granted') {
      load();
    }
  }

  function showBanner() {
    var banner = document.createElement('div');
    banner.id = 'analytics-consent';
    banner.className = 'analytics-consent';
    banner.setAttribute('role', 'dialog');
    banner.setAttribute('aria-label', cfg.text.label);
    var text = document.createElement('p');
    text.textContent = cfg.text.ask + ' ';
    var more = document.createElement('a');
    more.href = '/help/privacypolicy';
    more.textContent = cfg.text.privacy;
    text.appendChild(more);
    banner.appendChild(text);
    [['granted', cfg.text.allow],
     ['denied', cfg.text.deny]].forEach(function(b) {
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn';
      button.textContent = b[1];
      button.onclick = function() { decide(b[0]); };
      banner.appendChild(button);
    });
    document.body.appendChild(banner);
  }

  var choice = saved || fromCookie();
  if (saved && saved != fromCookie()) {
    remember(saved);           /* this browser follows the account */
  } else if (member && !saved && choice) {
    keepWithAccount(choice);   /* the account learns this browser's answer */
  }
  function ask() {
    if (document.body) {
      showBanner();
    } else {
      document.addEventListener('DOMContentLoaded', showBanner);
    }
  }

  /* "region": whether this visitor's country needs asking, from
     /api/analytics_consent_region (the page itself may be cached for
     everyone), kept a day; when it can't be told, ask */
  function whereAsked(then) {
    var REGION = 'tippr_consent_region';
    var m = document.cookie.match(/(?:^|; )tippr_consent_region=(ask|no)/);
    if (m) {
      return then(m[1] == 'ask');
    }
    var xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/analytics_consent_region.json');
    xhr.onload = function() {
      var asked = true;
      try {
        asked = JSON.parse(xhr.responseText).ask !== false;
      } catch (e) {}
      document.cookie = REGION + '=' + (asked ? 'ask' : 'no') +
          '; path=/; max-age=86400; SameSite=Lax' +
          (location.protocol == 'https:' ? '; Secure' : '');
      then(asked);
    };
    xhr.onerror = function() { then(true); };
    xhr.send('');
  }

  if (mode == 'off' || choice == 'granted') {
    load();
  } else if (choice != 'denied') {
    if (mode == 'region') {
      whereAsked(function(asked) {
        if (asked) {
          ask();
        } else {
          load();
        }
      });
    } else {
      ask();
    }
  }
})();
