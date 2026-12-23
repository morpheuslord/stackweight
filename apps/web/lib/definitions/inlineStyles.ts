/**
 * Whether this page's Content-Security-Policy lets scripts add <style> elements.
 *
 * Monaco writes its theme and decoration rules into <style> elements it creates at run time,
 * which carry no nonce. The server allows that only on the definitions page and a scan's
 * files page (see lib/security/headers.ts). A page reached by client-side navigation keeps the policy of the
 * page it was first loaded as, so the editor checks before it loads Monaco.
 *
 * A <style> element that the policy blocks gets no style sheet (HTML "update a style block").
 */
export function inlineStylesAllowed(doc: Document = document): boolean {
  const probe = doc.createElement("style");
  probe.textContent = ".sw-csp-probe{}";
  doc.head.append(probe);
  const allowed = probe.sheet !== null;
  probe.remove();
  return allowed;
}

const RELOADED = "stackweight-editor-reloaded";

/**
 * Reloads the page once so the server sends the editor page's policy. Returns false
 * (and does nothing) when this tab already reloaded for that, so a policy that still blocks
 * styles cannot cause a reload loop.
 */
export function reloadOnceForEditor(win: Window = window): boolean {
  try {
    if (win.sessionStorage.getItem(RELOADED) === win.location.pathname) return false;
    win.sessionStorage.setItem(RELOADED, win.location.pathname);
  } catch {
    return false;
  }
  win.location.reload();
  return true;
}
