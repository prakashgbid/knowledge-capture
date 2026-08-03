#!/usr/bin/env python3
"""Raw page-level Chrome DevTools Protocol driver.

WHY THIS EXISTS: Playwright's connect_over_cdp does a browser-wide attach
(Target.setAutoAttach to every target) which HANGS on a busy multi-tab Chrome
(the EM browser with Confluence/Jira/Bitbucket/Teams). This driver talks to ONE
page target's websocket at a time and never does a browser-wide attach, so it is
reliable on busy browsers. Real clicks are dispatched via Input.dispatchMouseEvent
(synthetic JS .click() does not navigate Teams).

No Playwright dependency — just websocket-client + the DevTools HTTP endpoints.
"""
import json
import time
import urllib.request
import websocket  # websocket-client


def _http_json(url, timeout=5):
    return json.load(urllib.request.urlopen(url, timeout=timeout))


def browser_ws_url(port):
    return _http_json(f"http://127.0.0.1:{port}/json/version")["webSocketDebuggerUrl"]


class PageCDP:
    """A thin CDP client bound to a single page target's websocket."""

    def __init__(self, ws_url, timeout=25):
        self.ws = websocket.create_connection(
            ws_url, suppress_origin=True, timeout=timeout, max_size=None)
        self._id = 0

    def _call(self, method, params=None, recv_timeout=25):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + recv_timeout
        while time.time() < deadline:
            try:
                msg = json.loads(self.ws.recv())
            except Exception as e:
                raise RuntimeError(f"{method}: recv failed: {e}")
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            # else: it's an event — ignore and keep reading
        raise RuntimeError(f"{method}: timed out waiting for response")

    def enable(self):
        self._call("Runtime.enable")
        try:
            self._call("Page.enable")
        except Exception:
            pass
        return self

    def evaluate(self, expression, await_promise=False, timeout=25):
        """Evaluate a JS expression. Wrap arrow funcs as (expr)() yourself, or pass
        a plain expression. Returns the JS value (returnByValue)."""
        r = self._call("Runtime.evaluate",
                       {"expression": expression, "returnByValue": True,
                        "awaitPromise": await_promise}, recv_timeout=timeout)
        res = r.get("result", {})
        if res.get("subtype") == "error":
            raise RuntimeError(f"JS error: {res.get('description','')[:200]}")
        return res.get("value")

    def call_fn(self, fn_source, *args, await_promise=False, timeout=25):
        """Evaluate an arrow/function source with JSON args: (fn)(arg1, arg2...)."""
        argstr = ",".join(json.dumps(a) for a in args)
        return self.evaluate(f"({fn_source})({argstr})", await_promise=await_promise, timeout=timeout)

    def center_of(self, selector):
        """Return {x,y} viewport center of the first matching element (after
        scrolling it into view), or None."""
        return self.call_fn(
            """(sel) => {
                const el = document.querySelector(sel);
                if (!el) return null;
                el.scrollIntoView({block:'center', inline:'center'});
                const r = el.getBoundingClientRect();
                if (r.width === 0 && r.height === 0) return null;
                return {x: r.left + r.width/2, y: r.top + Math.min(r.height/2, 18)};
            }""", selector)

    def real_click(self, selector, settle=0.4):
        """REAL click via Input.dispatchMouseEvent (works on background/minimized
        pages, and actually navigates Teams unlike synthetic .click())."""
        c = self.center_of(selector)
        if not c:
            return False
        return self._click_xy(c["x"], c["y"], settle)

    def real_click_handle(self, get_center_fn_source, *args, settle=0.4):
        """Click using a custom JS that returns {x,y} (e.g. nth element / by text)."""
        c = self.call_fn(get_center_fn_source, *args)
        if not c:
            return False
        return self._click_xy(c["x"], c["y"], settle)

    def click_tree_value(self, value, settle=2.0):
        """ROBUST click of a Teams tree-item (chat/channel) by its
        data-fui-tree-item-value. Two-phase: scroll it into view (instant), let
        the (virtualized) layout settle, THEN re-read coords and click — avoids the
        mid-scroll race that makes a click land on the wrong row."""
        find = ("(v)=>{const el=[...document.querySelectorAll('[role=\"treeitem\"]')]"
                ".find(e=>e.getAttribute('data-fui-tree-item-value')===v); return el;}")
        # phase 1: instant scroll into center
        self.call_fn(
            "(v)=>{const el=[...document.querySelectorAll('[role=\"treeitem\"]')]"
            ".find(e=>e.getAttribute('data-fui-tree-item-value')===v);"
            "if(el) el.scrollIntoView({block:'center',behavior:'instant'});return !!el;}",
            value)
        time.sleep(0.7)  # let virtualization render + layout settle
        # phase 2: re-read the (now stable) rect and click its center
        c = self.call_fn(
            "(v)=>{const el=[...document.querySelectorAll('[role=\"treeitem\"]')]"
            ".find(e=>e.getAttribute('data-fui-tree-item-value')===v);"
            "if(!el) return null; const r=el.getBoundingClientRect();"
            "if(r.width===0&&r.height===0) return null;"
            "return {x:r.left+r.width/2, y:r.top+r.height/2};}", value)
        if not c:
            return False
        return self._click_xy(c["x"], c["y"], settle)

    # Coordinate-free click: dispatch the full pointer+mouse event chain directly
    # on the tree-item (React listens to these). Complements the Input-coords click.
    _JS_EVENT_CLICK = (
        "(v)=>{const el=[...document.querySelectorAll('[role=\"treeitem\"]')]"
        ".find(e=>e.getAttribute('data-fui-tree-item-value')===v); if(!el) return false;"
        "el.scrollIntoView({block:'center',behavior:'instant'});"
        "const t=el.querySelector('span')||el; const r=t.getBoundingClientRect();"
        "const cx=r.left+r.width/2, cy=r.top+r.height/2;"
        "const f=(ty,C)=>t.dispatchEvent(new C(ty,{bubbles:true,cancelable:true,view:window,"
        "clientX:cx,clientY:cy,button:0,buttons:1,pointerId:1,isPrimary:true}));"
        "f('pointerover',PointerEvent);f('pointerdown',PointerEvent);f('mousedown',MouseEvent);"
        "f('pointerup',PointerEvent);f('mouseup',MouseEvent);f('click',MouseEvent);return true;}")

    def open_tree_value(self, value, verify_expr, tries=6):
        """ROCK-SOLID navigation to a tree-item (chat or channel) by value. Tries
        BOTH click techniques (coords Input click + JS event dispatch) and VERIFIES
        the target actually opened via `verify_expr` (a JS boolean expression),
        retrying up to `tries`. Returns True only on confirmed open."""
        for i in range(tries):
            # technique A: real coords click (buttons bitmask)
            try:
                self.click_tree_value(value, settle=1.2)
            except Exception:
                pass
            time.sleep(1.3)
            try:
                if self.evaluate(verify_expr):
                    return True
            except Exception:
                pass
            # technique B: coordinate-free JS event dispatch
            try:
                self.call_fn(self._JS_EVENT_CLICK, value)
            except Exception:
                pass
            time.sleep(1.6)
            try:
                if self.evaluate(verify_expr):
                    return True
            except Exception:
                pass
            time.sleep(0.8)
        return False

    def _click_xy(self, x, y, settle=0.4):
        # The `buttons` bitmask (1 = left) on the press is REQUIRED for Chrome's
        # renderer to treat this as a real click — without it Teams ignores it.
        self._call("Input.dispatchMouseEvent",
                   {"type": "mouseMoved", "x": x, "y": y, "buttons": 0})
        self._call("Input.dispatchMouseEvent",
                   {"type": "mousePressed", "x": x, "y": y, "button": "left",
                    "buttons": 1, "clickCount": 1})
        time.sleep(0.05)
        self._call("Input.dispatchMouseEvent",
                   {"type": "mouseReleased", "x": x, "y": y, "button": "left",
                    "buttons": 0, "clickCount": 1})
        time.sleep(settle)
        return True

    def scroll(self, selector, delta_y):
        """Wheel-scroll over an element by delta_y (negative = up)."""
        c = self.center_of(selector)
        if not c:
            return False
        self._call("Input.dispatchMouseEvent",
                   {"type": "mouseWheel", "x": c["x"], "y": c["y"], "deltaX": 0, "deltaY": delta_y})
        return True

    def url(self):
        try:
            return self.evaluate("location.href")
        except Exception:
            return ""

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def create_page(port, url="https://teams.microsoft.com/v2/", new_window=True, wait=20):
    """Create a NEW page target (its own window) on the given Chrome and return
    (target_id, page_ws_url). Uses a minimal browser-ws connection that does NOT
    setAutoAttach, so it won't hang on a busy browser."""
    bws = browser_ws_url(port)
    bc = PageCDP(bws)
    try:
        r = bc._call("Target.createTarget", {"url": url, "newWindow": new_window})
        tid = r.get("targetId")
        # minimize the new window (macOS may ignore; the sweeper-minimizer agent
        # also catches single-tab Teams windows). Best-effort.
        try:
            w = bc._call("Browser.getWindowForTarget", {"targetId": tid})
            bc._call("Browser.setWindowBounds",
                     {"windowId": w["windowId"], "bounds": {"windowState": "minimized"}})
        except Exception:
            pass
    finally:
        bc.close()
    # resolve the new page's websocket url
    for _ in range(int(wait / 0.4)):
        for t in _http_json(f"http://127.0.0.1:{port}/json/list"):
            if t.get("id") == tid and t.get("webSocketDebuggerUrl"):
                return tid, t["webSocketDebuggerUrl"]
        time.sleep(0.4)
    return tid, None


def close_page(port, target_id):
    try:
        bc = PageCDP(browser_ws_url(port))
        try:
            bc._call("Target.closeTarget", {"targetId": target_id})
        finally:
            bc.close()
    except Exception:
        pass
