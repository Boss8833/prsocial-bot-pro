"""Test the Screen Perception & Brain flow against real-site edge cases:
1. /tasks active card recovery (returning from IG to /tasks where modal shows 'قيد التنفيذ' & verify)
2. Asynchronous /my-tasks without button.trow or <bdi>, behind 'قيد التنفيذ' tab
3. Fast 'تم الإرسال للمراجعة' -> 'قيد المراجعة' immediate progression
4. Missing confirm button fails fast cleanly with brain diagnostics (never hanging 300s)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from fixture_server import free_port  # noqa: E402
from prbot.browser import launch  # noqa: E402
from prbot.config import load_config  # noqa: E402
from prbot.ledger import Ledger  # noqa: E402
from prbot.notify import Notifier  # noqa: E402
from prbot.prsocial import PRSocial  # noqa: E402

SCENARIO = {"mode": "tasks_banner", "verified": []}


class BrainHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, body: str, status: int = 200, ctype: str = "text/html; charset=utf-8"):
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length > 0 else b""
        if self.path == "/mock-ai":
            payload = json.loads(raw.decode("utf-8") or "{}")
            prompt = str(payload.get("input") or "")
            m = __import__("re").search(r'"hit":\s*"([^"]+)"', prompt)
            hit_id = m.group(1) if m else "h1"
            self._send(
                json.dumps({"output_text": json.dumps({"action": "click", "hit": hit_id, "reason": "test_pick"})}),
                ctype="application/json",
            )
            return
        if self.path.startswith("/api/verify/"):
            target = self.path.rsplit("/", 1)[-1]
            SCENARIO["verified"].append(target)
            self._send(json.dumps({"ok": True}), ctype="application/json")
            return
        self._send("{}", ctype="application/json")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/login":
            return self._send("<!doctype html><body><script>location.href='/tasks';</script></body>")
        if path == "/tasks":
            if SCENARIO["mode"] == "tasks_continue_next":
                # Screenshots 340 -> 341 -> 342:
                # 1) Refreshed /tasks shows top banner 'مهمة قيد التنفيذ' + truncated handle '...iliatopuria' + 'مواصلة' button
                # 2) Clicking 'مواصلة' opens modal with '@iliatopuria' and 'التحقق من متابعتي'
                # 3) Clicking 'التحقق من متابعتي' opens 'قيد المراجعة' + 'تستغرق المراجعة عادةً حتى 60 دقيقة.' + 'المهمة التالية ←'
                # 4) Clicking 'المهمة التالية ←' opens next task modal (@eterna_dj, بدء $0.0043)
                html = """<!doctype html><html dir="rtl" lang="ar"><body>
                <div class="active-banner" style="background:#2b211a;color:#fff;padding:12px;border-radius:14px;">
                  <div>مهمة قيد التنفيذ</div>
                  <div>...iliatopuria · متابعة على Instagram</div>
                  <button type="button" onclick="openResumeModal()">مواصلة</button>
                </div>
                <div class="tcard" data-id="t_next">متابعة على Instagram @eterna_dj $0.0043</div>
                <div id="modal-root"></div>
                <script>
                function openResumeModal(){
                  document.getElementById('modal-root').innerHTML =
                    '<div class="ov-box" role="dialog">'
                    + '<h2>متابعة على Instagram</h2>'
                    + '<span class="chip warn">قيد التنفيذ</span>'
                    + '<p>@iliatopuria</p>'
                    + '<p>الحساب @lasttime3388</p>'
                    + '<p>المكافأة $0.0024</p>'
                    + '<button id="vbtn" class="btn-p" onclick="doVerify()">التحقق من متابعتي</button>'
                    + '</div>';
                }
                async function doVerify(){
                  await fetch('/api/verify/iliatopuria', {method:'POST'});
                  document.getElementById('modal-root').innerHTML =
                    '<div class="ov-box" role="dialog">'
                    + '<h2>قيد المراجعة</h2>'
                    + '<span class="chip warn">قيد المراجعة</span>'
                    + '<p>@iliatopuria</p>'
                    + '<p>نتحقق بأنفسنا. لا حاجة إلى لقطة شاشة.</p>'
                    + '<p>تستغرق المراجعة عادةً حتى 60 دقيقة.</p>'
                    + '<p>تُضاف المكافأة إلى رصيدك بعد القبول.</p>'
                    + '<button type="button" onclick="openNextTask()">المهمة التالية ←</button>'
                    + '</div>';
                }
                function openNextTask(){
                  document.getElementById('modal-root').innerHTML =
                    '<div class="ov-box" role="dialog">'
                    + '<h2>متابعة على Instagram</h2>'
                    + '<p><bdi>@eterna_dj</bdi></p>'
                    + '<p>المكافأة $0.0043</p>'
                    + '<button type="button" class="btn-p">بدء $0.0043</button>'
                    + '</div>';
                }
                </script></body></html>"""
                return self._send(html)
            if SCENARIO["mode"] == "tasks_banner":
                # Video 339_a3c6662f.mp4 style: active card on /tasks opens modal with 'التحقق من متابعتي'
                # and clicking Verify transitions straight to 'تم الإرسال للمراجعة' + 'قيد المراجعة'.
                html = """<!doctype html><html dir="rtl" lang="ar"><body>
                <div class="banner-card" data-id="t1" onclick="openActive()">
                  <h2>متابعة على Instagram</h2>
                  <span class="chip warn">قيد التنفيذ</span>
                  <span>@suplidora.hernandezurenasrl</span>
                  <span>$0.0024</span>
                </div>
                <div id="modal-root"></div>
                <script>
                function openActive(){
                  document.getElementById('modal-root').innerHTML =
                    '<div class="ov-box" role="dialog">'
                    + '<h2>متابعة على Instagram</h2>'
                    + '<span class="chip warn">قيد التنفيذ</span>'
                    + '<p>@suplidora.hernandezurenasrl</p>'
                    + '<p>المكافأة $0.0024</p>'
                    + '<button id="vbtn" class="btn-p" onclick="doVerify()">التحقق من متابعتي</button>'
                    + '</div>';
                }
                async function doVerify(){
                  await fetch('/api/verify/suplidora.hernandezurenasrl', {method:'POST'});
                  document.getElementById('modal-root').innerHTML =
                    '<div class="ov-box" role="dialog">'
                    + '<h2>متابعة على Instagram</h2>'
                    + '<span class="chip warn">قيد المراجعة</span>'
                    + '<p>@suplidora.hernandezurenasrl</p>'
                    + '<p>تستغرق المراجعة عادةً حتى 60 دقيقة</p>'
                    + '<button class="btn-disabled" disabled>تم الإرسال للمراجعة</button>'
                    + '<button data-go="next">المهمة التالية ←</button>'
                    + '</div>';
                }
                </script></body></html>"""
                return self._send(html)
            return self._send("<!doctype html><html dir='rtl' lang='ar'><body><h1>المهام</h1></body></html>")

        if path == "/my-tasks":
            if SCENARIO["mode"] == "custom_async_mytasks":
                # Async loading + NO .trow + NO <bdi> + hidden behind 'قيد التنفيذ' tab!
                html = """<!doctype html><html dir="rtl" lang="ar"><body>
                <div id="tabs">
                  <button class="filter-tab active" onclick="showTab('all')">الكل 2</button>
                  <button class="filter-tab" onclick="showTab('prog')">قيد التنفيذ 1</button>
                  <button class="filter-tab" onclick="showTab('rev')">قيد المراجعة 1</button>
                </div>
                <div id="list"><p id="ldr">جار التحميل...</p></div>
                <div id="detail"></div>
                <script>
                let cur = 'all';
                function render(){
                  if (cur === 'all') {
                    document.getElementById('list').innerHTML =
                      '<div class="custom-card" onclick="openCard(\\'other\\')">متابعة @other_user <span class="chip ok">تم الدفع</span></div>';
                  } else if (cur === 'prog') {
                    document.getElementById('list').innerHTML =
                      '<div class="custom-card" onclick="openCard(\\'sevincc.official\\')">متابعة @sevincc.official <span class="chip warn">قيد التنفيذ</span></div>';
                  }
                }
                function showTab(t){ cur = t; render(); }
                function openCard(who){
                  if (who !== 'sevincc.official') return;
                  document.getElementById('detail').innerHTML =
                    '<div class="ov-box" role="dialog">'
                    + '<h2>متابعة على Instagram</h2>'
                    + '<span class="chip warn">قيد التنفيذ</span>'
                    + '<p>@sevincc.official</p>'
                    + '<button onclick="doVerify()">التحقق من متابعتي</button>'
                    + '</div>';
                }
                async function doVerify(){
                  await fetch('/api/verify/sevincc.official', {method:'POST'});
                  document.getElementById('detail').innerHTML =
                    '<div class="ov-box" role="dialog">'
                    + '<span class="chip warn">قيد المراجعة</span>'
                    + '<p>@sevincc.official</p>'
                    + '<button disabled>تم الإرسال للمراجعة</button>'
                    + '</div>';
                }
                setTimeout(render, 900);
                </script></body></html>"""
                return self._send(html)
            return self._send("<!doctype html><html dir='rtl' lang='ar'><body><p>لا توجد مهام</p></body></html>")

        if path == "/ig_rate_limited":
            return self._send(
                "<!doctype html><html><body><div>Try Again Later</div><p>We limit how often you can do certain things.</p><button>OK</button></body></html>"
            )

        if path == "/ig_unavailable":
            return self._send(
                "<!doctype html><html><body><h2>Sorry, this page isn't available.</h2><p>The link you followed may be broken.</p></body></html>"
            )

        if path == "/ig_popup_follow":
            return self._send(
                """<!doctype html><html dir="rtl" lang="ar"><body>
                <div id="cookie-box"><button type="button" onclick="this.parentNode.remove()">Not now</button></div>
                <button type="button" id="fbtn" onclick="this.innerText='Following'">Follow</button>
                </body></html>"""
            )

        if path == "/ig_rate_limited":
            return self._send(
                "<!doctype html><html><body><div>Try Again Later</div><p>We limit how often you can do certain things.</p><button>OK</button></body></html>"
            )

        if path == "/ig_unavailable":
            return self._send(
                "<!doctype html><html><body><h2>Sorry, this page isn't available.</h2><p>The link you followed may be broken.</p></body></html>"
            )

        if path == "/ig_popup_follow":
            return self._send(
                """<!doctype html><html dir="rtl" lang="ar"><body>
                <div id="cookie-box"><button type="button" onclick="this.parentNode.remove()">Not now</button></div>
                <button type="button" id="fbtn" onclick="this.innerText='Following'">Follow</button>
                </body></html>"""
            )

        return self._send("<!doctype html><body>ext</body>")


def main() -> int:
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), BrainHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = "http://127.0.0.1:%d" % port

    tmp = tempfile.mkdtemp(prefix="prbot-brain-")
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "state_dir": os.path.join(tmp, "state"),
                "browser": {"headless": True, "low_memory": True, "viewport": {"width": 960, "height": 720}},
                "prsocial": {"base_url": base, "username": "u", "password": "p", "tasks_path": "/tasks"},
                "instagram": {"base_url": base, "username": "u", "password": "p"},
            },
            fh,
        )
    ctx = load_config(cfg_path)
    pw, context = launch(ctx, os.path.join(tmp, "state", "browser"), headless=True)
    page = context.pages[0] if context.pages else context.new_page()
    prs = PRSocial(page, ctx, Notifier(ctx), os.path.join(tmp, "state"))

    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        print(("OK   " if cond else "FAIL ") + name + ("" if cond else " -> " + str(detail)))
        if not cond:
            ok = False

    try:
        # Case 1: Active task on /tasks modal transitions straight to 'submitted_review'
        SCENARIO["mode"] = "tasks_banner"
        page.goto(base + "/ext")
        t0 = time.time()
        res1 = prs.return_and_confirm("suplidora.hernandezurenasrl", check_tasks_first=True)
        elapsed1 = time.time() - t0
        check("Case 1 confirmed on /tasks", res1["status"] == "confirmed", res1)
        check("Case 1 sees submitted_review", res1["verdict"] == "submitted_review", res1)
        check("Case 1 was fast (<10s)", elapsed1 < 10, elapsed1)

        # Case 2: Async /my-tasks without .trow or <bdi>, behind 'قيد التنفيذ' tab
        SCENARIO["mode"] = "custom_async_mytasks"
        page.goto(base + "/ext")
        t1 = time.time()
        res2 = prs.return_and_confirm("sevincc.official", check_tasks_first=True)
        elapsed2 = time.time() - t1
        check("Case 2 found & verified @sevincc.official", res2["status"] == "confirmed", res2)
        check("Case 2 API verify hit for sevincc.official", "sevincc.official" in SCENARIO["verified"], SCENARIO["verified"])
        check("Case 2 was fast (<15s)", elapsed2 < 15, elapsed2)

        # Case 3: Truly absent verify button fails fast (never 300s!)
        SCENARIO["mode"] = "missing"
        page.goto(base + "/ext")
        t2 = time.time()
        res3 = prs.return_and_confirm("missing_handle", check_tasks_first=True)
        elapsed3 = time.time() - t2
        check("Case 3 reports not_found cleanly", res3["status"] == "not_found", res3)
        check("Case 3 failed fast (<25s, not 300s)", elapsed3 < 25, elapsed3)

        # Case 4: Exact screenshots 340 -> 341 -> 342 ('مواصلة' -> 'التحقق من متابعتي' -> 'قيد المراجعة' -> 'المهمة التالية')
        from prbot import brain

        SCENARIO["mode"] = "tasks_continue_next"
        page.goto(base + "/ext")
        t3 = time.time()
        res4 = prs.return_and_confirm("iliatopuria", check_tasks_first=True)
        elapsed4 = time.time() - t3
        check("Case 4 clicked 'مواصلة' & verified @iliatopuria", res4["status"] == "confirmed", res4)
        check("Case 4 verified @iliatopuria API hit", "iliatopuria" in SCENARIO["verified"], SCENARIO["verified"])
        check("Case 4 sees submitted_review modal", res4["verdict"] == "submitted_review", res4)
        nxt = brain.click_next_task(page)
        nxt_modal = (nxt.get("state") or {}).get("modal") or {}
        check("Case 4 clicked 'المهمة التالية'", nxt.get("clicked") is True, nxt)
        check("Case 4 next task @eterna_dj modal opened with start button", nxt_modal.get("handle") == "eterna_dj" and nxt_modal.get("has_start") is True, nxt_modal)
        check("Case 4 completed fast (<10s)", elapsed4 < 10, elapsed4)

        # Case 5: Failure memory suppression (Ledger.target_memory)
        led = Ledger(os.path.join(tmp, "state", "mem.sqlite3"))
        led.remember_failure("bad_user", "rate_limited")
        check("Case 5 failure sets cooldown suppression immediately", "bad_user" in led.suppressed_targets())
        led.remember_success("bad_user")
        check("Case 5 remember_success clears suppression", "bad_user" not in led.suppressed_targets())
        led.remember_failure("broken_user", "unavailable", hard=True)
        check("Case 5 hard failure suppresses target", "broken_user" in led.suppressed_targets())
        led.close()

        # Case 6: Instagram DOM brain (popups, rate_limited, unavailable, follow click)
        from prbot import instagram as ig_mod

        page.goto(base + "/ig_rate_limited")
        s_rl = brain.perceive_instagram(page)
        check("Case 6 perceives rate_limited screen", s_rl.get("screen") == "rate_limited", s_rl)
        check("Case 6 follow returns False & classifies rate_limited", not ig_mod.follow(page, base + "/ig_rate_limited", base) and ig_mod.last_issue() == "rate_limited", ig_mod.last_issue())

        page.goto(base + "/ig_unavailable")
        s_un = brain.perceive_instagram(page)
        check("Case 6 perceives unavailable screen", s_un.get("screen") == "unavailable", s_un)
        check("Case 6 follow classifies unavailable", not ig_mod.follow(page, base + "/ig_unavailable", base) and ig_mod.last_issue() == "unavailable", ig_mod.last_issue())

        ok_follow = ig_mod.follow(page, base + "/ig_popup_follow", base)
        check("Case 6 dismisses popup & completes Follow -> Following", ok_follow is True, ig_mod.last_issue())

        # Case 7: Optional brain_ai Gemini recovery fallback (tested against local mock endpoint)
        from prbot import brain_ai

        SCENARIO["mode"] = "tasks_continue_next"
        page.goto(base + "/tasks")
        st_ai = brain.perceive(page, "iliatopuria")
        os.environ["GEMINI_API_KEY"] = "test-key-local"
        brain_ai._LAST_CALL_AT = 0.0
        dec = brain_ai.decide_recovery(
            st_ai,
            "iliatopuria",
            goal="verify_task",
            endpoint_url=base + "/mock-ai",
            sequence=["opened_card:iliatopuria", "ig_action_ok:True", "return_prsocial"],
        )
        brain_ai._LAST_CALL_AT = 0.0
        page.goto(base + "/ig_popup_follow")
        st_ig_ai = brain.perceive_instagram(page)
        dec_ig = brain_ai.decide_ig_recovery(st_ig_ai, "test_user", endpoint_url=base + "/mock-ai")
        os.environ.pop("GEMINI_API_KEY", None)
        check("Case 7 brain_ai returned valid click candidate", dec.get("action") == "click" and bool(dec.get("hit")), dec)
        check("Case 7 brain_ai IG recovery returned click or valid decision", dec_ig.get("action") in ("click", "reload", "skip"), dec_ig)

        # Case 8: Smart pick_card picks highest reward & single-step follow tiebreak
        picked = prs.pick_card([
            {"id": "1", "network": "instagram", "price": "$0.0020", "handles": ["low_u"], "title": "متابعة على Instagram"},
            {"id": "2", "network": "instagram", "price": "$0.0065", "handles": ["high_like"], "title": "متابعة وإعجاب على Instagram"},
            {"id": "3", "network": "instagram", "price": "$0.0065", "handles": ["high_follow"], "title": "متابعة على Instagram"},
        ])
        check("Case 8 picks highest reward + single-follow tiebreaker", bool(picked and picked.get("id") == "3"), picked)
    finally:
        context.close()
        pw.stop()
        srv.shutdown()

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
