"use strict";

function $(selector) {
  return document.querySelector(selector);
}

function eachEl(selector, fn) {
  var nodes = document.querySelectorAll(selector);
  for (var i = 0; i < nodes.length; i++) {
    fn(nodes[i], i);
  }
}

function entries(obj) {
  var list = [];
  if (!obj) return list;
  var keys = Object.keys(obj);
  for (var i = 0; i < keys.length; i++) {
    list.push([keys[i], obj[keys[i]]]);
  }
  return list;
}

function clearEl(el) {
  while (el.firstChild) {
    el.removeChild(el.firstChild);
  }
  return el;
}

function appendChildItem(parent, item) {
  if (item == null) return;
  if (Array.isArray(item)) {
    for (var i = 0; i < item.length; i++) {
      appendChildItem(parent, item[i]);
    }
    return;
  }
  if (item instanceof Node) {
    parent.appendChild(item);
  } else {
    parent.appendChild(document.createTextNode(String(item)));
  }
}

function setKids(el) {
  clearEl(el);
  for (var i = 1; i < arguments.length; i++) {
    appendChildItem(el, arguments[i]);
  }
  return el;
}

function h(tag, props) {
  var el = document.createElement(tag);
  var pairs = entries(props);
  for (var i = 0; i < pairs.length; i++) {
    var k = pairs[i][0];
    var v = pairs[i][1];
    if (k === "class") {
      el.className = v;
    } else if (k.indexOf("on") === 0) {
      el.addEventListener(k.slice(2), v);
    } else {
      el.setAttribute(k, v);
    }
  }
  for (var j = 2; j < arguments.length; j++) {
    appendChildItem(el, arguments[j]);
  }
  return el;
}

function pref(k, d) {
  try {
    var v = localStorage.getItem("nas-" + k);
    return v === null ? d : v;
  } catch (e) {
    return d;
  }
}

function setPref(k, v) {
  try {
    localStorage.setItem("nas-" + k, v);
  } catch (e) {}
}

function api(url, opts) {
  return fetch(url, opts).then(function (r) {
    return r.json().catch(function () {
      throw new Error("Bad server response (" + r.status + ")");
    }).then(function (d) {
      if (!r.ok || d.success === false) {
        throw new Error(d.error || "Request failed");
      }
      return d;
    });
  });
}

function post(url, body) {
  return api(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
}

function fmtBytes(n) {
  if (!n) return "0 B";
  var u = ["B", "KB", "MB", "GB", "TB"];
  var i = 0;
  while (n >= 1024 && i < u.length - 1) {
    n /= 1024;
    i++;
  }
  return n.toFixed(i ? 1 : 0) + " " + u[i];
}

function fmtDate(t) {
  if (!t) return "";
  var dt = new Date(t * 1000);
  try {
    return dt.toLocaleString([], { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  } catch (e) {
    return dt.toLocaleString();
  }
}
