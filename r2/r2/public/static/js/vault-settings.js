/*
  A vault's settings (createvault.html) and stylesheet (vaultstylesheet.html)
  pages, and their image uploads (utils.html image_upload), which were
  inline scripts (a Content Security Policy without 'unsafe-inline' blocks
  them).
 */
!function(r, $) {
  /*
    An image upload goes to a frame; the frame's page (uploadedimage.html,
    uploaded-image.js) calls this with how it went.
   */
  window.completedUploadImage = function(status, img_src, name, errors, form_id) {
    var form = form_id ? $("#" + form_id) :
        $('form.image-upload.uploading, form.ajax-upload-form').first();

    // an app's icon (utils.html ajax_upload): only a failure comes this way
    if (form.is('.ajax-upload-form')) {
      if (status == "failed") {
        form.find(".status").html("");
        for (var i in errors) {
          form.find(".error." + errors[i][0]).show().text(errors[i][1]);
        }
      }
      return;
    }

    form.removeClass('uploading');

    if (status) {
      form.find(".img-status").show().html(status);
    } else {
      form.find(".img-status").hide().html("");
    }
    $.map(errors, function(e) {
      if (e[1]) {
        form.find("." + e[0]).html(e[1]).show();
      } else {
        form.find("." + e[0]).html('').hide();
      }
    });
    if (img_src) {
      form.get(0).reset();
      var img = (name) ? $("#img-preview-" + name) :
          form.find("img.img-preview:first");
      if (!$.defined(img) || img.length == 0) {
        img = create_new_image(name);
      }
      if (img) {
        img.attr("src", "").attr("src", img_src);
      }
      img.show().parent().show();
      form.find(".delete-img").show();
      on_image_success(img, form);
    }
  };

  // a new image on the stylesheet page joins its list
  function create_new_image(name) {
    var list = $(".image-list:first");
    if (!list.length) {
      return null;
    }
    var new_li = list.children("li:first")
        .clone(true).attr("id", "")
        .find(".img-name").html(name).end()
        .find(".img-url").html("url(%%" + name + "%%)").end()
        .find("form input[name=img_name]").val(name).end()
        .find("img").attr("id", "img-preview-" + name).end();

    list.append(new_li);
    var img = new_li.find("img");

    $("#old-names").append("<option>" + name + "</option>");
    return img;
  }

  function on_image_success(img, form) {
    if ($('#image-preview-list').length) {
      // the stylesheet page
      $(img).parents("li:first").fadeIn();
      $(img).parent("a").attr("href", $(img).attr("src"));
    } else if (form.find('input[name=header][value=1]').length) {
      // the settings page's header image, in the page's own header
      $("#header-img").attr("src", img.attr("src"));
    }
  }

  // a form whose file goes to a frame says it's sending (ajax_upload)
  $(document).on('submit', 'form[data-post-multipart]', function() {
    post_multipart_form(this);
  });

  // choosing a file lets the form be sent; sending it says so
  $(document).on('change', 'form.image-upload input[name=file]', function() {
    $(this).next().prop('disabled', false);
  });
  $(document).on('click', 'form.image-upload .submit-img', function() {
    $(this).parent().addClass('uploading').find('.img-status').show().text(r._('uploading'));
  });

  // a button that sends its form as an API action (data-click)
  window.post_own_form = function(elem, op) {
    return post_form(elem.form, op);
  };

  window.post_pseudo_form_of = function(elem, selector, op) {
    return post_pseudo_form(selector, op);
  };

  /* the stylesheet page */
  window.paste_url = function(source) {
    var txt = $(source).siblings("pre:first").html();
    $("#stylesheet_contents").insertAtCursor(txt);
    return false;
  };

  window.delete_img = function(button) {
    $(button).parents("li:first").fadeOut(function() {
      $(this).remove();
    });
  };

  window.file_changed = function(file_input) {
    $("#submit-header-img").show();
    $(".img-status").html("");
    if (file_input.value) {
      if (!$('#img-name').val()) {
        var f = file_input.value
            .replace(/.*[\/\\]/, "").split('.')[0]
            .replace(/[ _]/g, "-");
        $('#img-name').val(f);
      }

      var ext = file_input.value
          .split('.').pop().toLowerCase()
          .replace("jpeg", "jpg");
      if (ext == 'png' || ext == 'jpg') {
        $('input:radio[name=img_type]').attr('checked', false);
        $('input:radio[name=img_type][value="' + ext + '"]').attr('checked', true);
      }
    }
  };

  // save or preview: which one the form says it's doing
  $(document).on('click', 'button[data-op]', function() {
    this.form.op.value = this.getAttribute('data-op');
  });

  // a CSS error's "[line n]" (csserror.html)
  window.select_stylesheet_line = function(elem, line) {
    $('#stylesheet_contents').select_line(line);
    return false;
  };

  /* the settings page: related vaults */
  $(document).on('submit', '#add-related-vault', function(e) {
    e.preventDefault();
    var form = this;
    $('.VAULT_NOEXIST.field-vault').hide();

    var vault_name = form.vault.value.trim();
    if (vault_name) {
      $.post('/api/search_reddit_names.json', { query: vault_name, exact: true }, 'json')
        .done(function(res) {
          var vault_name = res.names[0];
          var vault_path = '/v/' + vault_name;

          var $vault_list = $('#related-vaults');
          var $vault_item = $vault_list.find('[data-name=' + vault_name.toLowerCase() + ']');
          if (!$vault_item.length) {
            $vault_item = $('#vault-template').clone().removeAttr('id');
            $vault_item.data('name', vault_name.toLowerCase()).show();
            $vault_item.find('a').attr('href', vault_path).text(vault_path);
          }
          $vault_item.appendTo($vault_list);

          var re = new RegExp('(^|\n)' + vault_name + '(\n|$)', 'gim');
          var $input = $('#related_Vaults');
          $input.val($input.val().replace(re, '').trim() + '\n' + vault_name);

          $('#vault-autocomplete').val('');
        })
        .fail(function() {
          $('.VAULT_NOEXIST.field-vault').text(r._("that vault doesn't exist")).show();
        });
    }
  });

  // its remove button (data-click)
  window.remove_related_vault = function(button) {
    var $sr_item = $(button).parent();
    var vault_name = $sr_item.data('name');

    $sr_item.remove();

    var re = new RegExp('(^|\n)' + vault_name + '(\n|$)', 'gim');
    var $input = $('#related_Vaults');
    $input.val($input.val().replace(re, '\n').trim());
  };

  /* the settings page: leaving with changes unsaved asks first */
  var dirty = {};

  $(window).on('beforeunload', function(e) {
    if (!$('#vault-form').length || $('#vault-form .status:visible').length) {
      return;
    }
    for (var field in dirty) {
      if (dirty[field]) {
        return r._('There are unsaved changes. Are you sure you want to leave this page?');
      }
    }
  });

  $(document).on('change', '#vault-form', function(e) {
    var input = e.target;
    if (input.tagName == 'SELECT') {
      var $default = $('option[selected]', input);
      var $current = $('option:selected', input);
      dirty[input.name] = !$default.is($current);
    } else if (input.type == 'checkbox' || input.type == 'radio') {
      dirty[input.name] = input.checked ? !input.defaultChecked : input.defaultChecked;
    } else if (input.type == 'file') {
      /* ignore */
    } else {
      dirty[input.name] = input.value != input.defaultValue;
    }
    if (!dirty[input.name]) {
      delete dirty[input.name];
    }
  });
}(r, jQuery);
