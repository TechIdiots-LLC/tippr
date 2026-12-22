/*
  What screen readers and keyboards need that the markup doesn't say by
  itself. Runs at the end of the page (the "tippr" module).
 */
!function($) {
  var lastId = 0;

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

  $(function() {
    nameFields(document);
  });
}(jQuery);
