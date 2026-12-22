r.multi = {
    init: function() {
        this.multis = new r.multi.GlobalMultiCache()
        this.mine = new r.multi.MyMultiCollection()

        // this collection gets fetched frequently by hover bubbles.
        this.mine.fetch = _.throttle(this.mine.fetch, 60 * 1000)

        var detailsEl = $('.multi-details')
        if (detailsEl.length) {
            var multi = this.multis.touch(detailsEl.data('path'))
            multi.fetch()

            var detailsView = new r.multi.MultiDetails({
                model: multi,
                el: detailsEl
            }).render()
            var VaultList = new r.multi.VaultList({
                model: multi,
                el: detailsEl
            })

            if (location.hash == '#created') {
                detailsView.focusAdd()
            }

            // if page has a recs box, wire it up to refresh with the multi.
            var recsEl = $('#multi-recs')
            if (recsEl.length) {
                detailsView.initRecommendations(recsEl)
            }
        }

        var subscribeBubbleGroup = {}
        $('.subscribe-button').each(function(idx, el) {
            new r.multi.SubscribeButton({
                el: el,
                bubbleGroup: subscribeBubbleGroup
            })
        })

        $('.listing-chooser').each(function(idx, el) {
            new r.multi.ListingChooser({el: el})
        })
    }
}

r.multi.MultiVaultList = Backbone.Collection.extend({
    model: Backbone.Model.extend({idAttribute: 'name'}),

    initialize: function(models, options) {
        this.url = options && options.url
    },

    // vault names match in any case
    modelId: function(attrs) {
        return attrs && attrs.name ? attrs.name.toLowerCase() : undefined
    },

    comparator: function(model) {
        return model.get('name').toLowerCase()
    },

    getByName: function(name) {
        return this.get(name.toLowerCase())
    }
})

r.multi.MultiVault = Backbone.Model.extend({
    idAttribute: 'path',
    url: function() {
        return r.utils.joinURLs('/api/multi', this.id)
    },

    defaults: {
        visibility: 'private'
    },

    initialize: function(attributes, options) {
        this.uncreated = options && !!options.isNew
        this.vaults = new r.multi.MultiVaultList(this.get('vaults'), {
            url: this.url() + '/v/',
            parse: true
        })
        this.on('change:vaults', function(model, value) {
            this.vaults.set(value, {parse: true})
        }, this)
        this.vaults.on('request', function(model, xhr, options) {
            this.trigger('request', model, xhr, options)
        }, this)
    },

    parse: function(response) {
        return response.data
    },

    toJSON: function() {
        data = Backbone.Model.prototype.toJSON.apply(this)
        data.vaults = this.vaults.toJSON()
        return data
    },

    isNew: function() {
        return this.uncreated
    },

    name: function() {
        return this.get('path').split('/').pop()
    },

    sync: function(method, model, options) {
        var res = Backbone.sync.apply(this, arguments)
        if (method == 'create') {
            res.done(_.bind(function() {
                // upon successful creation, unset new flag
                this.uncreated = false
            }, this))
        }
        return res
    },

    addVault: function(names, options) {
        names = r.utils.tup(names)
        if (names.length == 1) {
            this.vaults.create({name: names[0]}, options)
        } else {
            // batch add by syncing the entire multi
            var vaults = this.vaults,
                tmp = vaults.clone()
            tmp.add(_.map(names, function(srName) {
                return {name: srName}
            }))

            // temporarily swap out the vaults collection so we can
            // serialize and send the new data without updating the UI
            // this is similar to how the "wait" option is handled in
            // Backbone.Model.set
            this.vaults = tmp
            this.save(null, options)
            this.vaults = vaults
        }
    },

    removeVault: function(name, options) {
        this.vaults.getByName(name).destroy(options)
    },

    _copyOp: function(op, newCollection, newName) {
        var deferred = new $.Deferred
        Backbone.ajax({
            type: 'POST',
            url: '/api/multi/' + op,
            data: {
                from: this.get('path'),
                to: newCollection.pathByName(newName)
            },
            success: _.bind(function(resp) {
                if (op == 'rename') {
                    this.trigger('destroy', this, this.collection)
                }
                var multi = r.multi.multis.reify(resp)
                newCollection.add(multi)
                deferred.resolve(multi)
            }, this),
            error: _.bind(deferred.reject, deferred)
        })
        return deferred
    },

    copyTo: function(newCollection, name) {
        return this._copyOp('copy', newCollection, name)
    },

    renameTo: function(newCollection, name) {
        return this._copyOp('rename', newCollection, name)
    },

    getVaultNames: function() {
        return this.vaults.pluck('name')
    }
})

r.multi.MyMultiCollection = Backbone.Collection.extend({
    url: '/api/multi/mine',
    model: r.multi.MultiVault,
    comparator: function(model) {
        return model.get('path').toLowerCase()
    },

    parse: function(data) {
        return _.map(data, function(multiData) {
            return r.multi.multis.reify(multiData)
        })
    },

    pathByName: function(name) {
        return '/user/' + r.config.logged + '/m/' + name
    }
})

r.multi.GlobalMultiCache = Backbone.Collection.extend({
    model: r.multi.MultiVault,

    touch: function(path) {
        var multi = this.get(path)
        if (!multi) {
            multi = new this.model({
                path: path
            })
            this.add(multi)
        }
        return multi
    },

    reify: function(response) {
        var data = this.model.prototype.parse(response),
            multi = this.touch(data.path)

        multi.set(data)
        return multi
    }
})

r.multi.MultiVaultItem = Backbone.View.extend({
    tagName: 'li',

    // as the page renders them (multiinfobar.html, filteredinfobar.html),
    // which this list replaces when it starts
    attributes: function() {
        return {'data-name': this.model.get('name')}
    },

    template: r.template('<a href="/v/<%- vault_name %>">/v/<%- vault_name %></a><button class="remove-vault"><%- remove %></button>'),

    events: {
        'click .remove-vault': 'removeVault'
    },

    initialize: function(options) {
        this.options = options
    },

    render: function() {
        this.$el.append(this.template({
            vault_name: this.model.get('name'),
            remove: r._('remove')
        }))

        if (r.config.logged) {
            this.bubble = new r.multi.MultiSubscribeBubble({
                parent: this.$el,
                group: this.options.bubbleGroup,
                srName: this.model.get('name')
            })
        }

        return this
    },

    remove: function() {
        if (this.bubble) {
            this.bubble.remove()
        }
        Backbone.View.prototype.remove.apply(this)
    },

    removeVault: function(ev) {
        this.options.multi.removeVault(this.model.get('name'))
    }
})

r.multi.VaultList = Backbone.View.extend({
    events: {
        'submit .add-vault': 'addVault'
    },

    initialize: function(options) {
        this.options = options || {}
        this.listenTo(this.model.vaults, 'add', this.addOne)
        this.listenTo(this.model.vaults, 'remove', this.removeOne)
        this.listenTo(this.model.vaults, 'sort', this.resort)
        new r.ui.ConfirmButton({el: this.$('button.delete')})

        this.listenTo(this.model.vaults, 'add remove', function() {
            r.ui.showWorkingDeferred(this.$el, r.ui.refreshListing())
        })

        this.model.on('request', function(model, xhr) {
            r.ui.showWorkingDeferred(this.$el, xhr)
        }, this)

        this.itemView = this.options.itemView || r.multi.MultiVaultItem
        this.itemViews = {}
        this.bubbleGroup = {}
        this.$('.vaults').empty()
        this.model.vaults.each(this.addOne, this)
    },
    
    addOne: function(vault) {
        var view = new this.itemView({
            model: vault,
            multi: this.model,
            bubbleGroup: this.bubbleGroup
        })
        this.itemViews[vault.cid] = view
        this.$('.vaults').append(view.render().$el)
    },

    resort: function() {
        this.model.vaults.each(function(vault) {
            this.itemViews[vault.cid].$el.appendTo(this.$('.vaults'))
        }, this)
    },

    removeOne: function(vault) {
        this.itemViews[vault.cid].remove()
        delete this.itemViews[vault.cid]
    },

    addVault: function(ev) {
        ev.preventDefault()

        var nameEl = this.$('.add-vault .vault-name'),
            srNames = nameEl.val()
        srNames = srNames.split(/[+,\-\s]+/)
        // Strip any /v/ or v/ prefixes.
        srNames = srNames.map(function(vault) { return vault.replace(/^\/?r\//, '') })
        srNames = _.compact(srNames)
        if (!srNames.length) {
            return
        }

        nameEl.val('')
        this.$('.add-error').css('visibility', 'hidden')
        this.model.addVault(srNames, {
            wait: true,
            success: _.bind(function() {
                this.$('.add-error').hide()
            }, this),
            error: _.bind(function(model, xhr) {
                var resp = JSON.parse(xhr.responseText)
                this.$('.add-error')
                    .text(resp.explanation)
                    .css('visibility', 'visible')
                    .show()
            }, this)
        })
    }
})

r.multi.MultiDetails = Backbone.View.extend({
    events: {
        'change [name="visibility"]': 'setVisibility',
        'change [name="key_color"]': 'setKeyColor',
        'change [name="icon_name"]': 'setIconName',
        'click .show-copy': 'showCopyMulti',
        'click .show-rename': 'showRenameMulti',
        'click .edit-description': 'editDescription',
        'submit .description': 'saveDescription',
        'confirm .delete': 'deleteMulti'
    },

    initialize: function() {
        this.listenTo(this.model, 'change', this.render)
        this.listenTo(this.model.vaults, 'add remove reset', this.render)

        this.addBubble = new r.multi.MultiAddNoticeBubble({
            parent: this.$('.add-vault .vault-name'),
            trackHover: false
        })
    },

    // create child model and view to manage recommendations
    initRecommendations: function(recsEl) {
        var recs = new r.recommend.RecommendationList()
        this.recsView = new r.recommend.RecommendationsView({
            collection: recs,
            el: recsEl
        })
 
        // fetch initial data
        if (!this.model.vaults.isEmpty()) {
            recs.fetchForSrs(this.model.getVaultNames())
        }
 
        // update recs when multi changes
        this.listenTo(this.model.vaults, 'add remove reset',
            function() {
                var srNames = this.model.getVaultNames()
                recs.fetchForSrs(srNames)
            })
        // update multi when a rec is selected
        this.recsView.bind('recs:select',
            function(data) {
                this.model.addVault(data['srName'])
            }, this)
    },

    render: function() {
        var canEdit = this.model.get('can_edit')
        if (canEdit) {
            if (this.model.vaults.isEmpty()) {
                this.addBubble.show()
            } else {
                this.addBubble.hide()
            }
        }

        this.$el.toggleClass('readonly', !canEdit)
        this.$el.toggleClass('public', this.model.get('visibility') == 'public')

        if (this.model.has('description_html')) {
            this.$('.description .usertext-body').html(
                this.model.get('description_html')
            )
        }

        this.$('.count').text(this.model.vaults.length)

        return this
    },

    setVisibility: function() {
        this.model.save({
            visibility: this.$('[name="visibility"]:checked').val()
        })
    },

    setKeyColor: function() {
        this.model.save({
            key_color: this.$('[name="key_color"]').val()
        })
    },

    setIconName: function() {
        this.model.save({
            icon_name: this.$('[name="icon_name"]').val()
        })
    },

    showCopyMulti: function() {
        this.$('form.rename-multi').hide()

        var $copyForm = this.$('form.copy-multi')

        $copyForm
            .show()
            .find('.multi-name')
                .val(this.model.name())
                .select()
                .focus()

        if (!this.copyForm) {
            this.copyForm = new r.multi.MultiCopyForm({
                el: $copyForm,
                navOnCreate: true,
                sourceMulti: this.model
            })
        }
    },

    showRenameMulti: function() {
        this.$('form.copy-multi').hide()

        var $renameForm = this.$('form.rename-multi')

        $renameForm
            .show()
            .find('.multi-name')
                .val(this.model.name())
                .select()
                .focus()

        if (!this.renameForm) {
            this.renameForm = new r.multi.MultiRenameForm({
                el: $renameForm,
                navOnCreate: true,
                sourceMulti: this.model
            })
        }
    },

    deleteMulti: function() {
        // leave the multi's page once it's gone. The API answers a delete
        // with an empty body, which jQuery fails to parse as JSON, so Backbone
        // calls error rather than success: go on any 2xx status.
        var leave = function() {
            window.location = '/'
        }
        this.model.destroy({
            success: leave,
            error: function(model, xhr) {
                if (xhr && xhr.status >= 200 && xhr.status < 300) {
                    leave()
                }
            }
        })
    },

    editDescription: function() {
        show_edit_usertext(this.$el)
    },

    saveDescription: function(ev) {
        ev.preventDefault()
        this.model.save({
            'description_md': this.$('.description textarea').val()
        }, {
            success: _.bind(function() {
                hide_edit_usertext(this.$el)
            }, this)
        })
    },

    focusAdd: function() {
        this.$('.add-vault .vault-name').focus()
    }
})

r.multi.MultiAddNoticeBubble = r.ui.Bubble.extend({
    className: 'multi-add-notice hover-bubble anchor-right',
    template: r.template('<h3><%- awesomeness_goes_here %></h3><p><%- add_multi_sr %></p>'),

    render: function() {
        this.$el.html(this.template({
            awesomeness_goes_here: r._('awesomeness goes here'),
            add_multi_sr: r._('add a vault to your multi.')
        }))
    }
})

r.multi.SubscribeButton = Backbone.View.extend({
    events: {
        'mouseenter': 'createBubble'
    },

    initialize: function(options) {
        this.options = options || {}
    },

    createBubble: function() {
        if (this.bubble) {
            return
        }

        this.bubble = new r.multi.MultiSubscribeBubble({
            parent: this.$el,
            group: this.options.bubbleGroup,
            srName: String(this.$el.data('vault_name'))
        })

        var bubbleClass = this.$el.data('bubble_class')
        if (bubbleClass) {
            this.bubble.$el.removeClass('anchor-right')
            this.bubble.$el.addClass(bubbleClass)
        }

        this.bubble.queueShow()
    }
})

r.multi.MultiSubscribeBubble = r.ui.Bubble.extend({
    className: 'multi-selector hover-bubble anchor-right',
    template: r.template('<div class="title"><strong><%- title %></strong><a class="vault" href="/v/<%- vault_name %>">/v/<%- vault_name %></a></div><div class="throbber"></div>'),
    itemTemplate: r.template('<label><input class="add-to-multi" type="checkbox" data-path="<%- path %>" <%- checked %>><%- name %><a href="<%- path %>" target="_blank" title="<%- open_multi %>">&rsaquo;</a></label>'),
    itemCreateTemplate: r.template('<label><form class="create-multi"><input type="text" class="multi-name" placeholder="<%- create_msg %>"><div class="error create-multi-error"></div></form></label>'),

    events: {
        'click .add-to-multi': 'toggleSubscribed'
    },

    initialize: function(options) {
        this.listenTo(this, 'show', this.load)
        this.listenTo(r.multi.mine, 'reset add', _.debounce(this.render, 100))
        r.ui.Bubble.prototype.initialize.apply(this, arguments)
    },

    load: function() {
        r.ui.showWorkingDeferred(this.$el, r.multi.mine.fetch())
    },

    render: function() {
        this.$el.html(this.template({
            title: r._('categorize'),
            vault_name: this.options.srName
        }))

        var content = $('<div class="multi-list">')
        r.multi.mine.chain()
            .sortBy(function(multi) {
                // sort multireddits containing this vault to the top.
                return multi.vaults.getByName(this.options.srName)
            }, this)
            .each(function(multi) {
                content.append(this.itemTemplate({
                    name: multi.get('name'),
                    path: multi.get('path'),
                    checked: multi.vaults.getByName(this.options.srName)
                             ? 'checked' : '',
                    open_multi: r._('open this multi')
                }))
            }, this)
        content.append(this.itemCreateTemplate({
            create_msg: r._('create a new multi')
        }))
        this.$el.append(content)

        this.createForm = new r.multi.MultiCreateForm({
            el: this.$('form.create-multi')
        })
    },

    toggleSubscribed: function(ev) {
        var checkbox = $(ev.target),
            multi = r.multi.mine.get(checkbox.data('path'))
        if (checkbox.is(':checked')) {
            multi.addVault(this.options.srName)
        } else {
            multi.removeVault(this.options.srName)
        }
    }
})

r.multi.MultiCreateForm = Backbone.View.extend({
    events: {
        'submit': 'createMulti'
    },

    initialize: function(options) {
        this.options = options || {}
    },

    createMulti: function(ev) {
        ev.preventDefault()

        var name = this.$('input.multi-name').val()
        name = $.trim(name)
        if (!name) {
            return
        }

        var deferred = this._createMulti(name)

        deferred
            .done(_.bind(function(multi) {
                this.trigger('create', multi)
                if (this.options.navOnCreate) {
                    window.location = multi.get('path') + '#created'
                }
            }, this))
            .fail(_.bind(function(xhr) {
                var resp = JSON.parse(xhr.responseText)
                this.showError(resp.explanation)
            }, this))

        r.ui.showWorkingDeferred(this.$el, deferred)
    },

    _createMulti: function(name) {
        var newMulti = new r.multi.MultiVault({
                path: r.multi.mine.pathByName(name)
            }, {isNew: true})

        var deferred = new $.Deferred
        r.multi.mine.create(newMulti, {
            wait: true,
            success: _.bind(deferred.resolve, deferred),
            error: function(multi, xhr) {
                deferred.reject(xhr)
            }
        })

        return deferred
    },

    showError: function(error) {
        this.$('.error').text(_.unescape(error)).show()
    },

    focus: function() {
        this.$('.multi-name').focus()
    }
})

r.multi.MultiCopyForm = r.multi.MultiCreateForm.extend({
    _createMulti: function(name) {
        return this.options.sourceMulti.copyTo(r.multi.mine, name)
    }
})

r.multi.MultiRenameForm = r.multi.MultiCopyForm.extend({
    _createMulti: function(name) {
        return this.options.sourceMulti.renameTo(r.multi.mine, name)
    }
})

r.multi.ListingChooser = Backbone.View.extend({
    events: {
        'click .create button': 'createClick',
        'click .grippy': 'grippyClick'
    },

    initialize: function() {
        this.$el.addClass('initialized')

        // transition collapsed state to server pref
        if (store.safeGet('ui.collapse.listingchooser') == true) {
            this.toggleCollapsed(true)
        }
        store.safeSet('ui.collapse.listingchooser')
        r.multi.ListingChooser.updateExpanded()

        // HACK: fudge page heights for long lists of multis / short pages
        var thisHeight = this.$('.contents').height(),
            bodyHeight = $('body').height()
        if (thisHeight > bodyHeight) {
            $('body').css('padding-bottom', thisHeight - bodyHeight + 100)
        }
    },

    createClick: function(ev) {
        if (!this.$('.create').is('.expanded')) {
            ev.preventDefault()
            this.$('.create').addClass('expanded')
            this.createForm = new r.multi.MultiCreateForm({
                el: this.$('.create form'),
                navOnCreate: true
            })
            this.createForm.focus()
        }
    },

    grippyClick: function() {
        this.toggleCollapsed()
    },

    toggleCollapsed: function(value) {
        $('body').toggleClass('listing-chooser-collapsed', value)
        r.multi.ListingChooser.updateExpanded()
        // on phones it's opened and closed over the page; keep the saved
        // (desktop) preference as it is
        if (r.ui.mobileLayout && r.ui.mobileLayout.active) {
            return
        }
        Backbone.ajax({
            type: 'POST',
            url: '/api/set_left_bar_collapsed.json',
            data: {
                'collapsed': $('body').is('.listing-chooser-collapsed')
            }
        })
    }
}, {
    // the grippy says whether the list is open
    updateExpanded: function() {
        $('.listing-chooser .grippy').attr('aria-expanded',
            String(!$('body').hasClass('listing-chooser-collapsed')))
    }
})
