!function(r) {
  function isPluginExpandoButton(elem) {
    // temporary fix for RES http://redd.it/392zol
    return elem.tagName === 'A';
  }

  var Expando = Backbone.View.extend({
    buttonSelector: '.expando-button',
    expandoSelector: '.expando',
    expanded: false,

    events: {
      'click .expando-button': 'toggleExpando',
    },

    constructor: function() {
      Backbone.View.prototype.constructor.apply(this, _.toArray(arguments));

      this.afterInitialize();
    },

    initialize: function(options) {
      this.options = options || {};
      this.$button = this.$el.find(this.buttonSelector);
      this.$expando = this.$el.find(this.expandoSelector);
    },

    afterInitialize: function() {
      this.expand();
    },

    toggleExpando: function(e) {
      if (isPluginExpandoButton(e.target)) { return; }

      this.expanded ? this.collapse() : this.expand();
    },

    expand: function() {
      this.$button.addClass('expanded')
                  .removeClass('collapsed')
                  .attr('aria-expanded', 'true');
      this.expanded = true;
      this.show();
    },

    show: function() {
      this.$expando.show();
    },

    collapse: function() {
      this.$button.addClass('collapsed')
                  .removeClass('expanded')
                  .attr('aria-expanded', 'false');
      this.expanded = false;
      this.hide();
    },

    hide: function() {
      this.$expando.hide();
    }
  });

  var LinkExpando = Expando.extend({
    events: _.extend({}, Expando.prototype.events, {
      'click .open-expando': 'expand',
    }),

    initialize: function() {
      Expando.prototype.initialize.apply(this, arguments);

      this.cachedHTML = this.$expando.data('cachedhtml');
      this.loaded = !!this.cachedHTML;
      this.id = this.$el.thing_id();
      // the NSFW media flow (expando/nsfwflow.js) goes by these
      this.isNSFW = this.$el.hasClass('over18');
      this.linkType = this.$el.hasClass('self') ? 'self' : 'link';
      this.autoexpanded = this.options.autoexpanded;

      if (this.autoexpanded) {
        this.loaded = true;
        this.cachedHTML = this.$expando.html();
      }

      var $e = $.Event('expando:create', { expando: this });
      $(document.body).trigger($e);

      if ($e.isDefaultPrevented()) { return; }

      $(document).on('hide_thing_' + this.id, function() {
        this.collapse();
      }.bind(this));
    },

    collapse: function() {
      LinkExpando.__super__.collapse.call(this);
      this.autoexpanded = false;
    },

    show: function() {
      if (!this.loaded) {
        return $.request('expando', { link_id: this.id }, function(res) {
          var expandoHTML = $.unsafe(res);
          this.cachedHTML = expandoHTML;
          this.loaded = true;
          this.show();
        }.bind(this), false, 'html', true);
      }

      var $e = $.Event('expando:show', { expando: this });
      this.$el.trigger($e);

      if ($e.isDefaultPrevented()) { return; }

      if (!this.autoexpanded) {
        this.$expando.html(this.cachedHTML);
      }

      this.showExpandoContent();
      this.autoexpanded = false;
    },

    showExpandoContent: function() {
      this.$expando.removeClass('expando-uninitialized');
      this.$expando.show();
    },

    hide: function() {
      var $e = $.Event('expando:hide', { expando: this });
      this.$el.trigger($e);

      if ($e.isDefaultPrevented()) { return; }

      this.hideExpandoContent();
    },

    hideExpandoContent: function() {
      this.$expando.hide().empty();
    },
  });

  var SearchResultLinkExpando = Expando.extend({
    buttonSelector: '.search-expando-button',
    expandoSelector: '.search-expando',

    events: {
      'click .search-expando-button': 'toggleExpando',
    },

    afterInitialize: function() {
      var expandoHeight = this.$expando.innerHeight();
      var contentHeight = this.$expando.find('.search-result-body').innerHeight();

      if (contentHeight <= expandoHeight) {
        this.$button.remove();
        this.$expando.removeClass('collapsed');
        this.undelegateEvents();
      } else if (this.options.expanded) {
        this.expand();
      }
    },

    show: function() {
      this.$expando.removeClass('collapsed');
    },

    hide: function() {
      this.$expando.addClass('collapsed');
    },
  });

  $(function() {
    r.hooks.get('expando-pre-init').call();

    var listingSelectors = [
      '.linklisting',
      '.organic-listing',
      '.selfserve-vault-links',
    ];

    function initExpando($thing, autoexpanded) {
      if ($thing.data('expando')) {
        return;
      }

      $thing.data('expando', true);

      var view = new LinkExpando({
        el: $thing[0],
        autoexpanded: autoexpanded,
      });
    }

    $(listingSelectors.join(',')).on('click', '.expando-button', function(e) {
      if (isPluginExpandoButton(e.target)) { return; }

      var $thing = $(this).closest('.thing')
      initExpando($thing, false);
    });

    $('.link .expando-button.expanded').each(function() {
      var $thing = $(this).closest('.thing');
      initExpando($thing, true);
    });

    var searchResultLinkThings = $('.search-expando-button').closest('.search-result-link');

    searchResultLinkThings.each(function() {
      new SearchResultLinkExpando({ el: this });
    });
  });
}(r);
