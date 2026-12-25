// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
// Minimal single-action write helpers executed inside the CDP Isolated World
// under a single combined SHA-256 digest with dom_runtime.js.
// No cross-callback action fingerprinting, DOM observers, or HTML5 constraint emulation.

(() => {
  "use strict";

  const internal = globalThis.__icodeV3Internal;
  const { resetIfNeeded, resolveScope, isSensitiveInput, isOptionEffectivelyDisabled, isDisabledEl } = internal;
  const {
    pg, pm, isElem, safeTag, safeNs, safeConnected, safeContains,
    safeRect, safeText, classifyEditableTarget, safeDocActiveEl, safeDocElemFromPt,
  } = internal.dom;

  const HTML_NS = "http://www.w3.org/1999/xhtml";
  const NAV_PRESS_KEYS = new Set(["Tab", "Shift+Tab", "Escape"]);

  const ps = (proto, prop) => {
    const d = proto ? Object.getOwnPropertyDescriptor(proto, prop) : null;
    return d && typeof d.set === "function" ? d.set : null;
  };
  const elScrollIntoView = pm(Element.prototype, "scrollIntoView");
  const htmlFocus = pm(HTMLElement.prototype, "focus");
  const svgFocus = typeof SVGElement === "function" ? pm(SVGElement.prototype, "focus") : null;
  const mathmlFocus = typeof MathMLElement === "function" ? pm(MathMLElement.prototype, "focus") : null;
  const evDispatch = pm(EventTarget.prototype, "dispatchEvent");
  const nodeTextSet = ps(Node.prototype, "textContent");
  const inpValueGet = pg(HTMLInputElement.prototype, "value");
  const inpValueSet = ps(HTMLInputElement.prototype, "value");
  const taValueGet = pg(HTMLTextAreaElement.prototype, "value");
  const taValueSet = ps(HTMLTextAreaElement.prototype, "value");
  const selMultipleGet = pg(HTMLSelectElement.prototype, "multiple");
  const selOptionsGet = pg(HTMLSelectElement.prototype, "options");
  const selSelectedOptsGet = pg(HTMLSelectElement.prototype, "selectedOptions");
  const selValueGet = pg(HTMLSelectElement.prototype, "value");
  const optValueGet = pg(HTMLOptionElement.prototype, "value");
  const optSelectedGet = pg(HTMLOptionElement.prototype, "selected");
  const optSelectedSet = ps(HTMLOptionElement.prototype, "selected");
  const lblControlGet = pg(HTMLLabelElement.prototype, "control");

  const isHtmlOption = (el) => isElem(el) && safeNs(el) === HTML_NS && (safeTag(el) === "option" || safeTag(el) === "optgroup");
  const safeLabelCtrl = (el) => (el instanceof HTMLLabelElement && lblControlGet ? lblControlGet.call(el) : null);

  function safeFocus(el) {
    const fn = el instanceof HTMLElement
      ? htmlFocus
      : (typeof SVGElement === "function" && el instanceof SVGElement
          ? svgFocus
          : (typeof MathMLElement === "function" && el instanceof MathMLElement ? mathmlFocus : null));
    if (!fn) return { ok: false, error: "invalid_input", message: "Target element does not support focus()." };
    try {
      fn.call(el, { preventScroll: false });
      return { ok: true };
    } catch (err) {
      return { ok: false, error: "unavailable", message: "Focus failed: " + String(err) };
    }
  }

  function hitsTargetSimple(hit, target) {
    if (!hit || !target) return false;
    if (hit === target || safeContains(target, hit)) return true;
    const ctrl = safeLabelCtrl(target);
    return Boolean(ctrl && (hit === ctrl || safeContains(ctrl, hit)));
  }

  function prepareClick(payload) {
    const scope = resolveScope(payload && payload.handle);
    if (!scope.ok) return scope;
    const el = scope.node;
    if (isDisabledEl(el)) return { ok: false, mutated: false, error: "invalid_input", message: "Target element is disabled." };
    if (isHtmlOption(el)) {
      return { ok: false, mutated: false, error: "unsupported_capability", message: "Direct click on <option>/<optgroup> is unsupported; use select.selectValue(value)." };
    }
    try {
      if (elScrollIntoView) elScrollIntoView.call(el, { block: "center", inline: "center" });
    } catch (_) {}
    if (!safeConnected(el) || isDisabledEl(el)) {
      return { ok: false, mutated: false, error: "unavailable", message: "Target element changed during scroll." };
    }
    const rect = safeRect(el);
    if (!rect || rect.width <= 0 || rect.height <= 0) {
      return { ok: false, mutated: false, error: "unavailable", message: "Target element has zero layout size." };
    }
    const x = rect.left + rect.width / 2;
    const y = rect.top + rect.height / 2;
    if (x < 0 || y < 0 || x >= window.innerWidth || y >= window.innerHeight) {
      return { ok: false, mutated: false, error: "unavailable", message: "Target element center is outside the viewport." };
    }
    const hit = safeDocElemFromPt(x, y);
    if (!hitsTargetSimple(hit, el)) {
      return { ok: false, mutated: false, error: "unavailable", message: "Target element is obscured at its click center." };
    }
    return { ok: true, value: { x, y } };
  }

  async function prepareFocus(payload) {
    const scope = resolveScope(payload && payload.handle);
    if (!scope.ok) return scope;
    const el = scope.node;
    if (!isElem(el) || !safeConnected(el)) return { ok: false, mutated: false, error: "unavailable", message: "Target element is disconnected." };
    if (isDisabledEl(el)) return { ok: false, mutated: false, error: "invalid_input", message: "Target element is disabled." };
    const key = payload && typeof payload.key === "string" ? payload.key : "";
    if (!NAV_PRESS_KEYS.has(key)) {
      return { ok: false, mutated: false, error: "unsupported_capability", message: "v0.3 press() supports only Tab, Shift+Tab, and Escape." };
    }
    const foc = safeFocus(el);
    if (!foc.ok) return { ok: false, mutated: false, error: foc.error, message: foc.message };
    if (!safeConnected(el) || safeDocActiveEl() !== el) {
      return { ok: false, mutated: false, error: "unavailable", message: "Focus did not land on target element." };
    }
    return { ok: true, value: true };
  }

  function readEditableValue(el, editKind) {
    if (editKind === "native") {
      if (el instanceof HTMLInputElement && inpValueGet) return String(inpValueGet.call(el));
      if (el instanceof HTMLTextAreaElement && taValueGet) return String(taValueGet.call(el));
      return "";
    }
    return editKind === "simple_text_host" ? safeText(el) : "";
  }

  async function applyFill(payload) {
    const scope = resolveScope(payload && payload.handle);
    if (!scope.ok) return scope;
    const el = scope.node;
    if (!safeConnected(el) || isDisabledEl(el)) {
      return { ok: false, mutated: false, error: "unavailable", message: "Target element is disabled or disconnected." };
    }
    const editKind = classifyEditableTarget(el);
    if (editKind === "unsupported") {
      return { ok: false, mutated: false, error: "invalid_input", message: "Target element is not a supported editable control." };
    }
    const foc = safeFocus(el);
    if (!foc.ok) return { ok: false, mutated: false, error: foc.error, message: foc.message };
    if (!safeConnected(el) || classifyEditableTarget(el) !== editKind) {
      return { ok: false, mutated: false, error: "unavailable", message: "Target element changed during focus." };
    }
    const text = String(payload && payload.text !== undefined ? payload.text : "");
    const sensitive = isSensitiveInput(el);
    if (editKind === "native") {
      if (el instanceof HTMLTextAreaElement && taValueSet) taValueSet.call(el, text);
      else if (el instanceof HTMLInputElement && inpValueSet) inpValueSet.call(el, text);
      else return { ok: false, mutated: false, error: "invalid_input", message: "Native value setter unavailable." };
    } else if (editKind === "simple_text_host" && nodeTextSet) {
      nodeTextSet.call(el, text);
    } else {
      return { ok: false, mutated: false, error: "invalid_input", message: "Unsupported editable target kind." };
    }
    if (evDispatch) {
      evDispatch.call(el, new Event("input", { bubbles: true, cancelable: false }));
      evDispatch.call(el, new Event("change", { bubbles: true, cancelable: false }));
    }
    const drainMicrotasks = () => new Promise((resolve) => { const mc = new MessageChannel(); mc.port1.onmessage = () => resolve(); mc.port2.postMessage(null); });
    await drainMicrotasks();
    if (!safeConnected(el) || sensitive) return { ok: true, value: { readback: "unavailable" } };
    if (classifyEditableTarget(el) !== editKind) return { ok: true, value: { readback: "mismatched" } };
    return { ok: true, value: { readback: readEditableValue(el, editKind) === text ? "matched" : "mismatched" } };
  }

  async function applySelectValue(payload) {
    const scope = resolveScope(payload && payload.handle);
    if (!scope.ok) return scope;
    const el = scope.node;
    if (safeTag(el) !== "select") return { ok: false, mutated: false, error: "invalid_input", message: "selectValue() requires a <select> element." };
    if (selMultipleGet && selMultipleGet.call(el) === true) return { ok: false, mutated: false, error: "invalid_input", message: "selectValue() does not support <select multiple>." };
    if (isDisabledEl(el)) return { ok: false, mutated: false, error: "invalid_input", message: "Target <select> element is disabled." };
    const targetValue = String(payload && payload.value !== undefined ? payload.value : "");
    const options = selOptionsGet ? selOptionsGet.call(el) : [];
    const matches = [];
    for (let i = 0; i < options.length; i += 1) {
      const opt = options[i];
      if (!isOptionEffectivelyDisabled(opt) && String(optValueGet ? optValueGet.call(opt) : "") === targetValue) matches.push(opt);
    }
    if (matches.length === 0) return { ok: false, mutated: false, error: "not_found", message: "No enabled <option> matches exact value." };
    if (matches.length > 1) return { ok: false, mutated: false, error: "ambiguous", message: "Multiple enabled <option> elements match exact value." };
    const chosen = matches[0];
    if (optSelectedSet) optSelectedSet.call(chosen, true);
    if (evDispatch) {
      evDispatch.call(el, new Event("input", { bubbles: true, cancelable: false }));
      evDispatch.call(el, new Event("change", { bubbles: true, cancelable: false }));
    }
    await new Promise((resolve) => { const mc = new MessageChannel(); mc.port1.onmessage = () => resolve(); mc.port2.postMessage(null); });
    if (!safeConnected(el)) return { ok: true, value: { readback: "unavailable" } };
    const selectedOpts = selSelectedOptsGet ? selSelectedOptsGet.call(el) : null;
    const okSelected = (
      !isDisabledEl(el) &&
      safeConnected(chosen) &&
      safeContains(el, chosen) &&
      !isOptionEffectivelyDisabled(chosen) &&
      Boolean(optSelectedGet && optSelectedGet.call(chosen)) &&
      Boolean(selectedOpts && selectedOpts.length === 1 && selectedOpts[0] === chosen) &&
      String(selValueGet ? selValueGet.call(el) : "") === targetValue
    );
    return { ok: true, value: { readback: okSelected ? "matched" : "mismatched" } };
  }

  function scrollNode(payload) {
    const scope = resolveScope(payload && payload.handle);
    if (!scope.ok) return scope;
    try {
      if (!elScrollIntoView) return { ok: false, mutated: false, error: "unavailable", message: "scrollIntoView unavailable." };
      elScrollIntoView.call(scope.node, { block: "center", inline: "center" });
    } catch (err) {
      return { ok: false, mutated: false, error: "unavailable", message: String(err) };
    }
    return { ok: true, value: true };
  }

  globalThis.__icodeV3CallWrite = function(op, payload) {
    if (op === "prepareClick") return prepareClick(payload);
    if (op === "scrollNode") return scrollNode(payload);
    return { ok: false, mutated: false, error: "invalid_input", message: "Unknown DOM runtime op: " + op };
  };

  globalThis.__icodeV3CallAsync = async function(req) {
    if (!req || typeof req !== "object") {
      return { ok: false, mutated: false, error: "protocol_error", message: "Invalid DOM runtime request." };
    }
    resetIfNeeded(String(req.runId || ""), Number(req.docEpoch || 0));
    const op = String(req.op || "");
    const payload = req.payload || {};
    if (op === "prepareFocus") return await prepareFocus(payload);
    if (op === "applyFill") return await applyFill(payload);
    if (op === "applySelectValue") return await applySelectValue(payload);
    return { ok: false, mutated: false, error: "invalid_input", message: "Unknown async DOM runtime op: " + op };
  };
})();
