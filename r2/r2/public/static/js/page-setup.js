/*
  What the pages' inline scripts did, which a Content Security Policy
  without 'unsafe-inline' blocks: each part looks for its markup. This
  runs at the end of the page (the "tippr" module), so what's above is
  there already.
 */
!function(r, $) {
  // the site announcement's close button (tippr.html); setup-config.js
  // hides one closed before, so it doesn't show while the page loads
  $(document).on('click', '#site-announcement .site-announcement-close', function() {
    var el = document.getElementById('site-announcement');
    el.style.display = 'none';
    try {
      window.localStorage.setItem('site-announcement-closed', el.getAttribute('data-id'));
    } catch (e) {}
  });

  // locationbar.html
  $(document).on('click', '.locationbar .use-global', function() {
    $.request('use_global_defaults');
  });
  $(document).on('click', '.locationbar .dismiss', function() {
    $.request('hide_locationbar');
  });

  // the multis "hide" link saves the preference (listingchooser.html)
  $(document).on('click', '.listing-chooser .hide-multis', function(e) {
    e.preventDefault();
    $.request('hide_multis', {});
  });

  // who sees the page's server time (serversecondsbar.html)
  $(document).on('click', '#seconds_visibility_form [name="seconds_visibility"]', function() {
    post_form($('#seconds_visibility_form'), 'server_seconds_visibility');
  });

  // small things links and boxes do (data-click, data-change)
  window.submit_selector = function(elem, selector) {
    $(selector).submit();
  };
  window.mark_parent_edited = function(elem) {
    $(elem).parent().addClass('edited');
  };
  window.unmark_parent_edited = function(elem) {
    $(elem).parent().removeClass('edited');
  };
  window.redirect_to = function(elem, url) {
    $.redirect(url);
  };
  window.show_hide_fields = function(elem, show, hide) {
    $(hide).hide();
    $(show).show();
  };
  // /admin/config's "use the ini's value"
  window.live_config_reset = function(elem, key) {
    var form = document.getElementById('live-config-reset');
    form.elements.key.value = key;
    return post_form(form, 'live_config');
  };
  window.show_more_karmas = function(elem) {
    $('.more-karmas').show();
    $(elem).hide();
    return false;
  };

  // the message form's notice when it's to an admin (messagecompose.html)
  window.admincheck = function(elem, admins) {
    if ($.inArray(elem.value, admins) >= 0) {
      $('.admin-to').text(elem.value);
      $('.clippy').show();
    } else {
      $('.clippy').hide();
    }
  };

  // /contact's sections open one at a time (contactus.html)
  $(document).on('click', '.contact-options h2', function() {
    var details = $(this).siblings('.details');
    if (details.is(':visible')) {
      details.slideUp();
    } else {
      $('.details').slideUp();
      details.slideDown();
    }
  });

  // collapsible side boxes (sidecontentbox.html)
  $('.sidecontentbox.collapsible[id]').each(function() {
    r.ui.collapsibleSideBox(this.id);
  });

  // lists cut short with a "more" link (sidebarmultilist.html, sidebarmodlist.html)
  $('[data-summarize]').each(function() {
    new r.ui.Summarize($(this), parseInt(this.getAttribute('data-summarize'), 10));
  });

  // the traffic pages' charts, drawn from their tables (timeseries.js)
  if (r.timeseries && $('table.timeseries').length) {
    r.timeseries.init();
  }

  // one AdSense request for each unit on the page (adsense.html)
  $('ins.adsbygoogle').each(function() {
    (window.adsbygoogle = window.adsbygoogle || []).push({});
  });

  // the things the page's cached copies are behind on (thingupdater.html)
  var gildings = [];
  $('script.thing-updates').each(function() {
    (JSON.parse(this.textContent) || []).forEach(function(update) {
      var thing = document.getElementById('thing_' + update.id);
      if (!thing) {
        return;
      }
      $(thing).updateThing(update);
      if (update.gilded) {
        gildings.push(update);
      }
    });
  });

  $(function() {
    gildings.forEach(function(update) {
      var gilded = update.gilded;
      r.gold.gildThing(update.id, gilded[0], gilded[1]);
    });

    // a page with an image upload lines its settings table's headings up
    // (utils.html image_upload)
    if ($('form.image-upload').length) {
      var max_width = 0;
      $(".preftable th *").each(function() {
        max_width = Math.max(max_width, $(this).width());
      }).each(function() {
        $(this).width(max_width);
      });
    }

    // a tabbed pane opens on the tab the address names (tabbedpane.html)
    if ($('.tabpane-content').length && window.location.hash) {
      var target = 'tab-' + window.location.hash.substr(1);
      $('.tabmenu li').each(function() {
        if (this.id == target) {
          $(this).find('a').click();
        }
      });
    }

    // the submit form starts on its default tab (newlink.html)
    var $newlink = $('#newlink[data-default-tab]');
    if ($newlink.length) {
      select_form_tab($newlink.find('.' + $newlink.attr('data-default-tab') + '-button:first'),
                      $newlink.attr('data-default-show'),
                      $newlink.attr('data-default-hide'));
    }

    // a link to a section (/contact#privacy) opens it (contactus.html)
    if (window.location.hash && $('.contact-options').length) {
      var section = $('.contact-options > li' + window.location.hash.replace(/[^#\w-]/g, ''));
      section.children('.details').show();
    }

    // pages that look again in a while (paymentstatus.html, adminbackups.html)
    var $reload = $('[data-reload-after]').first();
    if ($reload.length) {
      setTimeout(function() { window.location.reload(); },
                 parseInt($reload.attr('data-reload-after'), 10) * 1000);
    }
  });
}(r, jQuery);
