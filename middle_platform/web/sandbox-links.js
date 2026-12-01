"use strict";

const SandboxProductLinks = (() => {
  const USER_CONFIG = Object.freeze({canonicalOrigin:"http://127.0.0.1:19460", maxProducts:100, maxIdentifierLength:200});
  const encode = (value) => encodeURIComponent(value).replace(/[!'()*]/g, (character) => `%${character.charCodeAt(0).toString(16).toUpperCase()}`);
  function identifier(value) {
    return typeof value === "string" && value.length > 0 && [...value].length <= USER_CONFIG.maxIdentifierLength && ![".", ".."].includes(value) && !/[\s\u0000-\u001f\u007f-\u009f/?#,\\%]/u.test(value);
  }
  function href(reference, scope, viewer = "") {
    if (typeof reference !== "string" || !identifier(scope) || (viewer && !/^M0[1-5]$/.test(viewer))) return null;
    try {
      const prefix = `${USER_CONFIG.canonicalOrigin}/sandbox/goods/${encode(scope)}/`;
      if (!reference.startsWith(prefix)) return null;
      const encoded = reference.slice(prefix.length).split(","), identifiers = encoded.map(decodeURIComponent);
      if (!identifiers.length || identifiers.length > USER_CONFIG.maxProducts || new Set(identifiers).size !== identifiers.length || identifiers.some((value) => !identifier(value)) || identifiers.map(encode).join(",") !== encoded.join(",")) return null;
      const path = `/sandbox/goods/${encode(scope)}/${encoded.join(",")}`;
      return path + (viewer ? `?viewer=${encode(viewer)}` : "");
    } catch { return null; }
  }
  function text(value, scope, viewer = "") {
    const fragment = document.createDocumentFragment(), content = String(value);
    const references = content.matchAll(/https?:\/\/[^\s<>"'\u3002\uff0c\uff1b\uff01\uff1f]+/gu);
    let offset = 0;
    for (const match of references) {
      fragment.append(document.createTextNode(content.slice(offset, match.index)));
      const target = href(match[0], scope, viewer);
      if (target) {
        const anchor = document.createElement("a"); anchor.textContent = match[0]; anchor.href = target; anchor.target = "_blank"; anchor.rel = "noopener"; fragment.append(anchor);
      } else fragment.append(document.createTextNode(match[0]));
      offset = match.index + match[0].length;
    }
    fragment.append(document.createTextNode(content.slice(offset)));
    return fragment;
  }
  return Object.freeze({href, text});
})();
