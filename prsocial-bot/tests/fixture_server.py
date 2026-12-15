"""Mock of pr.social + Instagram used to validate the bot without real accounts.

The layout mirrors the real site:

    /tasks      a detail panel on the left (reward + steps + start button)
                and a list of task rows on the right, the rows have no button
    /my-tasks   the same panel for the running task plus the history rows
                with their status chip (قيد التنفيذ / تم الدفع / تم الرفض)

The bot therefore has to click the row, start the task from the panel, act on
Instagram and press "التحقق من متابعتي" exactly like a human does.

Run:  python3 fixture_server.py 8099
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {
    "followed": set(),
    "liked": set(),
    "session": False,
    "ig_session": False,
    "started": set(),
    "paid": set(),
    "rejected": set(),
    "review": set(),
    "review_seconds": 2,
    "review_forever": False,
    "checks": 0,
    "limit_until": 0,
}

LR = "\u2066"  # the site wraps every price in bidi isolates
RI = "\u2069"

TASKS = [
    {"id": "c0", "title": "متابعة على Instagram", "handle": "@adarpoonawalla",
     "price": "$0.0039", "post": "POST0", "steps": ["follow", "like"], "followers": "7,536"},
    {"id": "c1", "title": "متابعة على Instagram", "handle": "@gauravilaak",
     "price": "$0.0026", "post": "", "steps": ["follow"], "followers": "1,671"},
    {"id": "c2", "title": "إعجاب على Instagram", "handle": "@heybernavage",
     "price": "$0.0026", "post": "POST2", "steps": ["like"], "followers": "2,477"},
]

IG_PAGE = """
<!doctype html><html lang="en"><head><meta charset="utf-8"><title>__TITLE__</title></head>
<body style="font-family:sans-serif;background:#111;color:#eee">
<h1>__TITLE__</h1>
__BODY__
<script>
async function act(kind, value){
  await fetch('/ig-api/'+kind, {method:'POST', body:value});
  document.cookie = 'ig_session=1; path=/';
}
</script>
</body></html>
"""

PAGE_JS = """
const TASKS = __TASKS__;
const BASE = '__BASE__';
function byId(id){ return TASKS.find(function(x){ return x.id === id; }); }
function stepsHtml(t, started){
  var out = '';
  if (t.steps.indexOf('follow') > -1){
    out += '<div class="stp done"><div class="stp-h"><i class="stp-n"></i>'
         + '<b>افتح الملف الشخصي وتابع الحساب</b></div>'
         + (started ? '<div class="lrow"><a href="' + BASE + '/' + t.handle.replace('@','') + '/"'
                     + ' target="_blank">www.instagram.com/' + t.handle.replace('@','') + '</a></div>' : '')
         + '</div>';
  }
  if (t.steps.indexOf('like') > -1){
    out += '<div class="stp now" data-coach="step"><div class="stp-h"><i class="stp-n"></i>'
         + '<b>ثم تفاعل</b></div><div class="stp-x">افتح المنشور ... لايك على المنشور</div>'
         + (started ? '<div class="lrow"><a href="' + BASE + '/p/' + t.post + '/"'
                     + ' target="_blank">www.instagram.com/p/' + t.post + '</a></div>' : '')
         + '</div>';
  }
  return out;
}
function panelHtml(t, started, status){
  var chip = '';
  if (status === 'paid') chip = '<span class="chip ok">تم الدفع</span>';
  else if (status === 'rejected') chip = '<span class="chip bad">تم الرفض</span>';
  else if (status === 'review') chip = '<span class="chip warn">قيد المراجعة</span>';
  else if (status === 'in_progress') chip = '<span class="chip warn">قيد التنفيذ</span>';
  var price = '\u2066' + t.price + '\u2069';
  var actions = '';
  if (!started){
    actions = '<button class="btn-p btn-start" data-action="start" data-id="' + t.id + '">بدء ' + price + '</button>';
  } else if (status === 'in_progress'){
    actions = '<button class="btn-p" data-go="apicheck" data-action="confirm" data-id="' + t.id + '">'
            + 'التحقق من متابعتي</button>';
  }
  return '<div class="tk" data-id="' + t.id + '">'
    + '<div class="tk-h"><span class="pl md ig"></span><div><h2>' + t.title + '</h2><p>' + chip
    + '<bdi>' + t.handle + '</bdi></p></div></div>'
    + '<div class="sum nm whn"><div><span>المكافأة</span><b class="rw">' + price + '</b></div>'
    + '<div><span>الحساب</span><b><bdi>@demo_worker</bdi></b></div></div>'
    + '<div class="stps">' + stepsHtml(t, started) + '</div>'
    + '<div class="tk-f">' + actions
    + '<div class="tk-links"><button class="tlink" data-go="cancel">إلغاء المهمة</button>'
    + '<button class="tlink" data-go="report">الرابط لا يعمل</button></div></div></div>';
}
function openTask(id){
  var t = byId(id);
  if (!t) return;
  document.getElementById('panel').innerHTML = panelHtml(t, false, 'new');
}
async function startTask(id){
  await fetch('/api/mock/start/' + id, {method: 'POST'});
  var t = byId(id);
  document.getElementById('panel').innerHTML = panelHtml(t, true, 'in_progress');
}
async function confirmTask(id){
  var r = await fetch('/api/mock/apicheck/' + id, {method: 'POST'});
  var d = await r.json();
  var t = byId(id);
  document.getElementById('panel').innerHTML = panelHtml(t, true, d.status);
  if (typeof STATUSES !== 'undefined') STATUSES[id] = d.status;
  var label = d.status === 'paid' ? 'تم الدفع' : (d.status === 'review' ? 'قيد المراجعة' : 'تم الرفض');
  var cls = 'chip ' + (d.status === 'paid' ? 'ok' : (d.status === 'review' ? 'warn' : 'bad'));
  document.querySelectorAll('.tk-item[data-id="' + id + '"] .chip, [data-row="' + id + '"] .chip').forEach(function(row){
    row.textContent = label;
    row.className = cls;
  });
}
function openHistory(id){
  var t = byId(id);
  if (!t) return;
  var st = (typeof STATUSES !== 'undefined' && STATUSES[id]) ? STATUSES[id] : 'new';
  document.getElementById('panel').innerHTML = panelHtml(t, st !== 'new', st);
}
function openFirst(){ openTask(TASKS[0].id); }
document.addEventListener('click', function(ev){
  const el = ev.target.closest('[data-action], [data-row]');
  if (!el) return;
  const rowId = el.getAttribute('data-row');
  if (rowId) { openHistory(rowId); return; }
  const id = el.getAttribute('data-id');
  const action = el.getAttribute('data-action');
  if (action === 'open') openTask(id);
  else if (action === 'start') startTask(id);
  else if (action === 'confirm') confirmTask(id);
});
"""


def _row(t, status, base, with_chip):
    """One row of the task list (no buttons, like the real site)."""
    chip = ""
    if with_chip:
        text, cls = {"paid": ("تم الدفع", "chip ok"),
                     "rejected": ("تم الرفض", "chip bad"),
                     "review": ("قيد المراجعة", "chip warn"),
                     "in_progress": ("قيد التنفيذ", "chip warn")}.get(status, ("", "chip"))
        chip = ('<span class="%s">%s</span>' % (cls, text)) if text else ""
    price = LR + t["price"] + RI
    return ('<div class="tk-item" data-id="' + t["id"] + '" data-action="open">'
            '<div class="tk-h"><span class="pl md ig"></span><div><h2>' + t["title"] + '</h2>'
            '<p>' + chip + '<bdi>' + t["handle"] + '</bdi></p></div></div>'
            '<div class="pr">' + price + '</div></div>')


def _history_row(t, status, base):
    """One row of the cabinet history.

    The real site lists the tasks as button.trow: the type, the account,
    the reward and the status chip.  The bot reads that list to know which
    task is still running and which one the platform paid.
    """
    text, cls = {"paid": ("تم الدفع", "chip ok"),
                 "rejected": ("تم الرفض", "chip bad"),
                 "review": ("قيد المراجعة", "chip warn"),
                 "in_progress": ("قيد التنفيذ", "chip warn")}.get(status, ("", "chip"))
    chip = ('<span class="%s">%s</span>' % (cls, text)) if text else '<span class="chip"></span>'
    amount = LR + ("+$" if status == "paid" else "") + t["price"] + RI
    return ('<button class="trow" data-row="%s"><span class="rp">'
            '<span class="pl md ig"></span></span>'
            '<span class="tr-m"><b>%s</b><small class="ml"><bdi>%s</bdi>'
            '<span> · قبل شوية</span></small></span>'
            '<span class="tl-r"><span class="amt">%s</span>%s</span></button>'
            % (t["id"], t["title"], t["handle"], amount, chip))


def _history_card(t, status, base):
    """The card the cabinet shows for a finished or running task."""
    chip = ""
    if status == "paid":
        chip = '<span class="chip ok">تم الدفع</span>'
    elif status == "rejected":
        chip = '<span class="chip bad">تم الرفض</span>'
    elif status == "review":
        chip = '<span class="chip warn">قيد المراجعة</span>'
    elif status == "in_progress":
        chip = '<span class="chip warn">قيد التنفيذ</span>'
    price = LR + t["price"] + RI
    started = status != "new"
    actions = ""
    if status == "in_progress":
        actions = ('<button class="btn-p" data-go="apicheck" data-action="confirm" data-id="'
                   + t["id"] + '">التحقق من متابعتي</button>')
    return ('<div class="tk" data-id="' + t["id"] + '">'
            '<div class="tk-h"><span class="pl md ig"></span><div><h2>' + t["title"] + '</h2><p>'
            + chip + '<bdi>' + t["handle"] + '</bdi></p></div></div>'
            '<div class="sum nm whn"><div><span>المكافأة</span><b class="rw">' + price + '</b></div>'
            '<div><span>الحساب</span><b><bdi>@demo_worker</bdi></b></div></div>'
            '<div class="stps">' + (self_steps(t, base) if started else "") + '</div>'
            '<div class="tk-f">' + actions
            + '<div class="tk-links"><button class="tlink" data-go="cancel">إلغاء المهمة</button>'
            + '<button class="tlink" data-go="report">الرابط لا يعمل</button></div></div></div>')


def self_steps(t, base):
    out = ""
    if "follow" in t["steps"]:
        out += ('<div class="stp done"><div class="stp-h"><i class="stp-n"></i>'
                '<b>افتح الملف الشخصي وتابع الحساب</b></div><div class="lrow"><a href="'
                + base + "/" + t["handle"].lstrip("@") + '/" target="_blank">'
                'www.instagram.com/' + t["handle"].lstrip("@") + '</a></div></div>')
    if "like" in t["steps"]:
        out += ('<div class="stp now" data-coach="step"><div class="stp-h"><i class="stp-n"></i>'
                '<b>ثم تفاعل</b></div><div class="stp-x">افتح المنشور ... لايك على المنشور</div>'
                '<div class="lrow"><a href="' + base + "/p/" + t["post"]
                + '/" target="_blank">www.instagram.com/p/' + t["post"] + '</a></div></div>')
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # silence
        pass

    # ---------------------------------------------------------------- utils
    def _send(self, body: str, status: int = 200, ctype: str = "text/html; charset=utf-8"):
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _redirect(self, location: str):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _base(self) -> str:
        return "http://127.0.0.1:%d" % self.server.server_address[1]

    def _status_of(self, tid: str) -> str:
        if tid in STATE["paid"]:
            return "paid"
        if tid in STATE["rejected"]:
            return "rejected"
        if tid in STATE["review"]:
            return "review"
        if tid in STATE["started"]:
            return "in_progress"
        return "new"

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        path = self.path.split("?")[0]
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/") or "/"
        base = self._base()

        if path == "/":
            if not STATE["ig_session"]:
                return self._redirect("/accounts/login/")
            return self._send(IG_PAGE.replace("__TITLE__", "Instagram").replace(
                "__BODY__", "<nav>Home Reels Messages</nav><p>Feed</p>"))

        if path.rstrip("/") == "/accounts/login":
            return self._send(
                "<!doctype html><html><body><form method='post' action='/accounts/login/'>"
                "<input id='username' name='username'>"
                "<input id='password' name='password' type='password'>"
                "<button type='submit' class='btn-p'>Log in</button></form></body></html>")

        if path.startswith("/p/"):
            post = path.strip("/").split("/")[-1]
            body = ("<article><button aria-label='Like' onclick=\"act('like','" + post + "');"
                    " this.setAttribute('aria-label','Unlike');\"><svg aria-label='Like'></svg></button>"
                    "<img src='data:image/gif;base64,R0lGODlhAQABAAAAACw='></article>")
            return self._send(IG_PAGE.replace("__TITLE__", "Post " + post).replace("__BODY__", body))

        if path == "/login":
            return self._send(
                "<!doctype html><html><body><div class='signin'>"
                "<div class='fld'><span>Email or name on the site</span>"
                "<input data-f='email' autocomplete='username'></div>"
                "<div class='fld'><span>Password</span>"
                "<input data-f='pass' type='password' autocomplete='current-password'></div>"
                "<button class='btn-p' data-go='si-in' onclick=doLogin()>Sign in</button>"
                "<script>function doLogin(){fetch('/login',{method:'POST'}).then(function(){location.href='/dashboard';});}</script>"
                "</div></body></html>")

        if path == "/dashboard":
            if not STATE["session"]:
                return self._redirect("/login")
            body = ("<div class='wallet'><div class='row'><span>الرصيد</span>"
                    "<span class='bal'>$0.0203</span></div></div>")
            body += "<script>fetch('/api/auth/me');</script>"
            return self._send("<!doctype html><html><body>" + body + "</body></html>")

        if path == "/api/auth/me":
            return self._send(json.dumps({"ok": True, "user": {
                "id": 1, "username": "demo", "balance": 0.0203, "role": "user"}}),
                ctype="application/json")

        if path == "/tasks":
            if not STATE["session"]:
                return self._redirect("/login")
            rows = ""
            panel = ""
            for t in TASKS:
                status = self._status_of(t["id"])
                rows += _row(t, status, base, False)
                if status == "in_progress" and not panel:
                    panel = _history_card(t, status, base)
            banner = ""
            left = STATE["limit_until"] - time.time()
            if left > 0:
                minutes = int((left + 59) // 60)
                banner = ('<div class="limit-note">الحد الأقصى للمهام في الساعة. '
                          'أعد المحاولة بعد %d دقيقة</div>' % minutes)
            return self._send(self._shell("المهام | PR.SOCIAL", rows, panel, True, banner))

        if path == "/my-tasks":
            if not STATE["session"]:
                return self._redirect("/login")
            rows = ""
            panel = ""
            for t in TASKS:
                status = self._status_of(t["id"])
                rows += _history_row(t, status, base)
                if not panel:
                    # the site shows the card of the selected task
                    panel = _history_card(t, status, base)
            return self._send(self._shell("مهامي | PR.SOCIAL",
                                          '<div class="rows hist">' + rows + '</div>',
                                          panel, False))

        if path.startswith("/api/mock/task/"):
            tid = path.rsplit("/", 1)[-1]
            return self._send(json.dumps(self._task_state(tid)), ctype="application/json")

        if path.count("/") == 1 and not path.startswith("/api"):
            user = path.strip("/")
            if user in ("login", "tasks", "my-tasks", "dashboard", "accounts", "api"):
                return self._not_found()
            body = ("<header><h2>" + user + "</h2><button aria-label='Follow' "
                    "onclick=\"act('follow','" + user + "'); this.setAttribute('aria-label','Following');"
                    " this.innerText='Following'\">Follow</button></header>"
                    "<a href='/p/POST0'>post</a>")
            return self._send(IG_PAGE.replace("__TITLE__", user).replace("__BODY__", body))

        return self._not_found()

    def _not_found(self):
        self._send("<!doctype html><body>not found</body>", status=404)

    def _shell(self, title: str, rows: str, panel: str, open_first: bool, banner: str = "") -> str:
        statuses = {t["id"]: self._status_of(t["id"]) for t in TASKS}
        js = ("const STATUSES = " + json.dumps(statuses) + ";\n"
              + PAGE_JS.replace("__TASKS__", json.dumps(TASKS, ensure_ascii=False))
              .replace("__BASE__", self._base()))
        boot = "openFirst();" if open_first else ""
        return ("<!doctype html><html lang='ar' dir='rtl'><head><meta charset='utf-8'>"
                "<title>" + title + "</title></head>"
                "<body style='font-family:sans-serif;background:#0b0b0f;color:#eee'>"
                "<h1>" + title + "</h1>" + banner +
                "<div class='layout'><div class='panel' id='panel'>" + panel + "</div>"
                "<div class='tasks-list'>" + rows + "</div></div>"
                "<script>" + js + boot + "</script></body></html>")

    def _task_state(self, tid: str) -> dict:
        task = next((t for t in TASKS if t["id"] == tid), None)
        if task is None:
            return {"status": "unknown"}
        handle = task["handle"].lstrip("@")
        post = task["post"]
        if tid in STATE["paid"]:
            return {"status": "paid"}
        if tid in STATE["rejected"]:
            return {"status": "rejected"}
        if tid not in STATE["started"]:
            return {"status": "new"}
        if "follow" in task["steps"] and handle not in STATE["followed"]:
            return {"status": "verifying"}
        if "like" in task["steps"] and post and post not in STATE["liked"]:
            return {"status": "verifying"}
        return {"status": "verifying"}

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        path = self.path.split("?")[0]
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/") or "/"
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", "replace") if length else ""

        if path.rstrip("/") == "/accounts/login":
            STATE["ig_session"] = True
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", "ig_session=1; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/login":
            STATE["session"] = True
            self.send_response(302)
            self.send_header("Location", "/dashboard")
            self.send_header("Set-Cookie", "pr_session=1; Path=/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path.startswith("/ig-api/"):
            kind = path.split("/")[-1]
            if kind == "follow":
                STATE["followed"].add(body.strip())
            elif kind == "like":
                STATE["liked"].add(body.strip())
            self._send("{}", ctype="application/json")
            return
        if path.startswith("/api/mock/limit/"):
            STATE["limit_until"] = time.time() + float(path.rsplit("/", 1)[-1])
            self._send(json.dumps({"limit_until": STATE["limit_until"]}), ctype="application/json")
            return
        if path.startswith("/api/mock/start/"):
            STATE["started"].add(path.rsplit("/", 1)[-1])
            self._send(json.dumps({"status": "started"}), ctype="application/json")
            return
        if path.startswith("/api/mock/apicheck/"):
            tid = path.rsplit("/", 1)[-1]
            task = next((t for t in TASKS if t["id"] == tid), None)
            STATE["checks"] += 1
            status = "rejected"
            if task is not None:
                handle = task["handle"].lstrip("@")
                ok = True
                if "follow" in task["steps"] and handle not in STATE["followed"]:
                    ok = False
                if "like" in task["steps"] and task["post"] and task["post"] not in STATE["liked"]:
                    ok = False
                # the real platform moves the task to the review first and
                # pays it a moment later
                status = "review" if ok else "rejected"
            if status == "review":
                STATE["review"].add(tid)
                if not STATE["review_forever"]:
                    timer = threading.Timer(
                        float(STATE["review_seconds"]),
                        lambda t=tid: (STATE["review"].discard(t), STATE["paid"].add(t)),
                    )
                    timer.daemon = True
                    timer.start()
            else:
                STATE["rejected"].add(tid)
            self._send(json.dumps({"status": status}), ctype="application/json")
            return
        return self._not_found()


def free_port() -> int:
    """A free port on the loopback interface.

    Every test needs a port of its own: two tests that share a port also
    share the state of the mock platform (the hourly limit for example), so
    a test that runs while another one is still alive fails for a reason
    that has nothing to do with the bot.
    """
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def serve(port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd


if __name__ == "__main__":
    import sys

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    srv = serve(port)
    print("fixture server on http://127.0.0.1:%d" % port)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
