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
  /* the admin pages */
  // a row or form shown and hidden by its button's aria-controls
  window.toggle_controlled = function(elem) {
    var row = document.getElementById(elem.getAttribute('aria-controls'));
    row.hidden = !row.hidden;
    elem.setAttribute('aria-expanded', String(!row.hidden));
  };
  // an award's edit form, in its table cell (/admin/awards)
  window.toggle_cell_form = function(elem) {
    $(elem).parents('td').find('form').toggle();
    return false;
  };
  window.show_selector = function(elem, selector) {
    $(selector).show();
  };
  // importing a feed list that deletes the feeds left out asks first
  window.confirm_if_removing = function(elem) {
    return !(elem.form.remove && elem.form.remove.checked) ||
        confirm(elem.getAttribute('data-confirm'));
  };
  // a file box that sends its form once a file's chosen
  window.submit_own_form = function(elem) {
    if (elem.value) {
      elem.form.submit();
    }
  };
  // /admin/cleanup's "tick them all"
  window.tick_all_picks = function(elem) {
    var on = elem.checked;
    $(elem.form).find('input.admin-cleanup-pick').prop('checked', on);
  };
  // /admin/domains: look one up
  $(document).on('submit', 'form.admin-domain-lookup', function(e) {
    e.preventDefault();
    var d = this.domain.value.trim();
    if (d) {
      window.location = '/admin/domain/' + encodeURIComponent(d);
    }
  });
  // /admin/images: filter by name
  $(document).on('input', '.images-filter', function() {
    var q = this.value.toLowerCase();
    $('.admin-images .image-card').each(function() {
      $(this).toggle($(this).data('path').toLowerCase().indexOf(q) >= 0);
    });
  });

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

  /* /buttons: a demo's code shows and hides (buttondemopanel.html) */
  $(document).on('click', '.button-demo .view-code', function() {
    $(this).parent().addClass('show-demo');
  });
  $(document).on('click', '.button-demo .hide-code', function() {
    $(this).parent().removeClass('show-demo');
  });

  /* /widget: the builder writes the widget's code and previews it
     (widgetdemopanel.html; the form's data-base and data-sr-base are the
     site's address and this vault's) */
  function widgetEscapeHTML(text) {
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(text));
    return div.innerHTML;
  }

  function widgetRadio(radios) {
    for (var i = 0; i < radios.length; i++) {
      if (radios[i].checked) {
        return radios[i].value;
      }
    }
  }

  // the preview's /.embed?callback=showPreview calls this
  window.showPreview = function(val) {
    $("#previewbox").html(val);
  };

  function widgetUpdate() {
    var f = document.forms.widget;
    var base = f.getAttribute('data-base');
    var srBase = f.getAttribute('data-sr-base');
    var which = widgetRadio(f.which);
    var url;
    if (which == "all") {
      url = srBase + "/" + f.what.value + "/.embed?limit=" +
          f.num.value + "&t=" + f.when.value;
      if (f.what.value == "new") {
        url += "&sort=new";
      }
    } else if (which == "one") {
      if (!f.who.value) return;
      url = base + "/user/" + f.who.value + "/" +
          f.where2.value + ".embed?limit=" + f.num.value +
          "&sort=" + f.what.value;
    } else if (which == "two") {
      if (!f.domain.value) return;
      url = base + "/domain/" + f.domain.value + "/" +
          f.what.value + "/.embed?limit=" + f.num.value + "&t=" + f.when.value;
      if (f.what.value == "new") {
        url += "&sort=new";
      }
    } else {
      return;
    }
    $("#preview").css("width", "");
    if (f.expanded.checked) {
      url += "&expanded=1";
    }
    if (f.nostyle.checked) {
      url += "&style=off";
      $("#css-options").hide();
    } else {
      $("#css-options").show();
      if (f.border.checked && f.bord_color.value) {
        url += "&bordercolor=" + f.bord_color.value;
      }
      if (f.background.checked && f.bg_color.value) {
        url += "&bgcolor=" + f.bg_color.value;
      }
      if (f.twocol.checked) {
        url += "&twocolumn=true";
        $("#preview").css("width", "550px");
      }
    }

    var script = '<script src="' +
        widgetEscapeHTML(url).replace(/&amp;/g, '&') +
        '" type="text/javascript"><' + '/script>';
    $("#codebox").html(widgetEscapeHTML(script));
    $.getScript(url + '&callback=showPreview');
  }

  $(document).on('submit', '#widget', function(e) {
    e.preventDefault();
    widgetUpdate();
  });
  $(document).on('change', '#widget select, #widget input[type=checkbox]', widgetUpdate);
  $(document).on('focus', '#widget select[name=when]', widgetUpdate);
  $(document).on('click', '#widget input[name=which]', widgetUpdate);
  $(document).on('change blur', '#widget input[name=who], #widget input[name=domain]', widgetUpdate);
  // typing in a choice's box (or picking its listing) chooses it
  $(document).on('focus', '#widget select[name=where2], #widget input[name=who], #widget input[name=domain]', function() {
    this.parentNode.firstChild.checked = 'checked';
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
