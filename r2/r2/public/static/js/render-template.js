/*
  r.template(text, settings): _.template for templates that only print
  values, without the eval (new Function) a Content Security Policy
  blocks. <%- path %> prints a value escaped, <%= path %> as it is, where
  path is a name in the data or a dotted path (name.length); missing ones
  print nothing. With settings.variable ('thing'), paths start with it.
  A template with any other <% ... %> throws: write it as a function.
 */
!function(r, _) {
  var TAG = /<%([=-])\s*([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*%>/g;

  r.template = function(text, settings) {
    var variable = settings && settings.variable;
    var parts = [];
    var last = 0;
    var match;

    function literal(str) {
      if (str.indexOf('<%') !== -1) {
        throw new Error('r.template: only <%- path %> and <%= path %>: ' +
                        str.slice(str.indexOf('<%'), str.indexOf('<%') + 40));
      }
      parts.push(str);
    }

    text = String(text);
    TAG.lastIndex = 0;
    while ((match = TAG.exec(text))) {
      literal(text.slice(last, match.index));
      var path = match[2].split('.');
      if (variable) {
        if (path[0] !== variable) {
          throw new Error('r.template: ' + match[0] + ' does not start with ' + variable);
        }
        path = path.slice(1);
      }
      parts.push({path: path, escape: match[1] === '-'});
      last = TAG.lastIndex;
    }
    literal(text.slice(last));

    return function(data) {
      var out = '';
      for (var i = 0; i < parts.length; i++) {
        var part = parts[i];
        if (typeof part === 'string') {
          out += part;
          continue;
        }
        var value = data;
        for (var j = 0; j < part.path.length && value != null; j++) {
          value = value[part.path[j]];
        }
        if (value == null) {
          continue;
        }
        out += part.escape ? _.escape(value) : value;
      }
      return out;
    };
  };
}(r, _);
