/*
  What screen readers and keyboards need that the markup doesn't say by
  itself. Runs at the end of the page (the "tippr" module).
 */
!function($) {
  var lastId = 0;

  // jQuery's slides and fades too, for those who ask for less movement
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    $.fx.off = true;
  }

  function idFor(el) {
    if (!el.id) {
      el.id = 'a11y-' + (++lastId);
    }
    return el.id;
  }

  // a form field's title (utils.html block_field) names its one control,
  // and its description describes it
  function nameFields(root) {
    $(root).find('.roundfield, .linefield').each(function() {
      var title = $(this).children('.title')[0];
      if (!title || !$.trim($(title).text())) {
        return;
      }
      var controls = $(this).children('.roundfield-content, .linefield-content')
        .find('input, textarea, select')
        .not('[type=hidden], [type=checkbox], [type=radio], [type=submit], [type=button], [type=file]')
        .filter(':visible')
        .filter(function() {
          return !this.getAttribute('aria-label') && !this.getAttribute('aria-labelledby') &&
            !(this.id && document.querySelector('label[for="' + this.id + '"]')) &&
            !$(this).closest('label').length;
        });
      if (controls.length !== 1) {
        return;
      }
      controls[0].setAttribute('aria-labelledby', idFor(title));
      var description = $(this).children('.roundfield-description, .linefield-description')[0];
      if (description && !controls[0].getAttribute('aria-describedby')) {
        controls[0].setAttribute('aria-describedby', idFor(description));
      }
    });
  }

  // the page's main heading: a post's title on its own page (the sidebar's
  // h1s are the vault's), else the vault's name in the header if the page
  // has none
  function markMainHeading() {
    var el = $('body.comments-page .linklisting .thing.link p.title')[0];
    if (!el && !$('h1, [role=heading][aria-level="1"]').filter(':visible').length) {
      el = $('#header .pagename')[0];
    }
    if (el) {
      el.setAttribute('role', 'heading');
      el.setAttribute('aria-level', '1');
    }
  }

  // Enter and Space press a role="button" that isn't a <button> (the vote
  // arrows, the listing chooser's grippy)
  $(document).on('keydown', '[role=button]', function(e) {
    if (this.tagName === 'BUTTON' || e.target !== this ||
        (e.key !== 'Enter' && e.key !== ' ') ||
        e.ctrlKey || e.altKey || e.metaKey) {
      return;
    }
    e.preventDefault();
    this.click();
  });

  $(function() {
    nameFields(document);
    markMainHeading();
  });
}(jQuery);
