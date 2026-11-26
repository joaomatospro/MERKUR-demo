"""Login, first-time setup and the Account page (devices, Face ID / Touch ID, password)."""
import json
from datetime import datetime
from urllib.parse import quote, urlparse

from . import auth as A
from . import passkey as K
from .server import ASSET_V, TOUCH_ICON, e, page

PUBLIC = ("/login", "/setup", "/recover", "/passkey/login/options", "/passkey/login")


def safe_next(nxt):
    """Only ever send people on to a page of MERKUR itself after logging in."""
    nxt = nxt or "/"
    return nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else "/"


def bare(title, body):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="MERKUR">
<meta name="theme-color" content="#141416">
<link rel="icon" href="/static/favicon.svg?v={ASSET_V}" type="image/svg+xml">
<link rel="apple-touch-icon" sizes="180x180" href="{TOUCH_ICON}">
<link rel="stylesheet" href="/static/style.css?v={ASSET_V}">
<link rel="stylesheet" href="/static/glass.css?v={ASSET_V}">
<link rel="stylesheet" href="/static/hud.css?v={ASSET_V}">
<title>{e(title)} · MERKUR</title></head>
<body class="auth-body"><main class="auth">
<div class="auth-brand"><img src="/static/icon-blink.svg?v={ASSET_V}" alt=""><b>MERKUR</b></div>
{body}</main>{PASSKEY_JS}</body></html>"""


def flash(msg):
    return f'<p class="flash">{e(msg)}</p>' if msg else ""


def login_page(host, nxt, msg="", username=""):
    hostname = urlparse("//" + host).hostname or ""
    port = urlparse("//" + host).port
    if hostname == "127.0.0.1":
        alt = f'<p class="sub small center">For Touch ID, open <a href="http://localhost:{port or 8765}/login">localhost:{port or 8765}</a> instead.</p>'
    else:
        alt = ""
    return bare("Log in", f"""<section class="card">
<h1>Log in</h1>{flash(msg)}
<div class="pk-only" hidden><button type="button" class="pk-btn" data-next="{e(nxt)}" onclick="merkurPasskeyLogin(this)">Log in with Face ID / Touch ID</button>
<p class="or"><span>or</span></p></div>
<form class="add" method="post" action="/login">
<input type="hidden" name="next" value="{e(nxt)}">
<input class="wide" name="username" autocomplete="username" autocapitalize="none" placeholder="Username" value="{e(username)}" required autofocus>
<input class="wide" name="password" type="password" autocomplete="current-password" placeholder="Password" required>
<label class="check wide"><input type="checkbox" name="remember" value="1" checked> Remember this device for {A.REMEMBER_DAYS} days</label>
<button>Log in</button></form>
<p class="sub small center"><a href="/recover">Forgot your password?</a></p>{alt}{demo_hint()}</section>""")


def demo_hint():
    """On the demo (MERKUR_DEMO set), the login page says which fake logins to use."""
    import os
    if not os.environ.get("MERKUR_DEMO"):
        return ""
    return ('<p class="sub small center">Demo with fake data. Log in as <b>alex</b> or <b>sam</b>, '
            'password <b>merkur-demo</b>.</p>')


def recover_page(msg=""):
    return bare("Recover", f"""<section class="card">
<h1>Forgot password</h1><p class="sub">Use one of the recovery codes you saved from the Account page.
Each code works once. No codes? On the Mac run <code>python3 -m merkur.auth reset</code>.</p>{flash(msg)}
<form class="add" method="post" action="/recover">
<input class="wide" name="username" autocomplete="username" autocapitalize="none" placeholder="Username" required autofocus>
<input class="wide" name="code" autocomplete="one-time-code" autocapitalize="none" placeholder="Recovery code, like abcd-efgh-jkmn" required>
<input class="wide" name="password" type="password" autocomplete="new-password" placeholder="New password (10+ characters)" required minlength="10">
<input class="wide" name="password2" type="password" autocomplete="new-password" placeholder="New password again" required minlength="10">
<button>Set new password</button></form>
<p class="sub small center"><a href="/login">Back to log in</a></p></section>""")


def setup_page(local, msg=""):
    if not local:
        return bare("Set up", '<section class="card"><h1>Almost there</h1><p class="sub">Create your login on the Mac first: '
                              'open MERKUR there. Then log in here.</p></section>')
    return bare("Set up", f"""<section class="card">
<h1>Create your login</h1><p class="sub">Every device will need this to open MERKUR, the Mac included.</p>{flash(msg)}
<form class="add" method="post" action="/setup">
<input class="wide" name="username" autocomplete="username" autocapitalize="none" placeholder="Username" required autofocus>
<input class="wide" name="password" type="password" autocomplete="new-password" placeholder="Password (10+ characters)" required minlength="10">
<input class="wide" name="password2" type="password" autocomplete="new-password" placeholder="Password again" required minlength="10">
<button>Create login</button></form>
<p class="sub small">Forgot it later? On the Mac run <code>python3 -m merkur.auth reset</code> in the MERKUR folder.</p></section>""")


def when(s):
    if not s:
        return "never"
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return s
    delta = datetime.now() - d
    if delta.total_seconds() < 120:
        return "just now"
    if delta.days == 0:
        return d.strftime("today %H:%M")
    if delta.days == 1:
        return d.strftime("yesterday %H:%M")
    return d.strftime("%d %b %Y")


def account_page(conn, sess, host, msg="", codes=None):
    user = conn.execute("SELECT username FROM users WHERE id=?", (sess["user_id"],)).fetchone()
    rows = A.sessions_of(conn, sess["user_id"])
    dev_items = []
    for r in rows:
        me = r["token_hash"] == sess["token_hash"]
        kept = f"until {datetime.fromisoformat(r['expires_at']).strftime('%d %b')}" if r["remember"] else "until browser closes"
        dev_items.append(f"""<li><div><b>{e(r['device'])}</b>{' <span class="tag">This device</span>' if me else ''}
<small>Last seen {when(r['last_seen'])} · {e(r['ip'])} · logged in {when(r['created_at'])} · {kept}</small></div>
<form method="post" action="/account/logout-one"><input type="hidden" name="id" value="{r['rowid']}">
<button class="x" onclick="return confirm('Log out this device?')">Log out</button></form></li>""")
    devices = f"""<section class="card"><h2>Logged-in devices · {len(rows)}</h2>
<ul class="entries">{''.join(dev_items)}</ul>
<form method="post" action="/account/logout-others"><button class="ghost" onclick="return confirm('Log out every other device?')">Log out all other devices</button></form>
</section>"""

    keys = conn.execute("SELECT rowid, * FROM passkeys WHERE user_id=? ORDER BY created_at", (sess["user_id"],)).fetchall()
    rp_id, why = K.rp_for_host(host)
    key_items = "".join(f"""<li><div><b>{e(k['name'])}</b> <span class="tag">{e(k['rp_id'])}</span>
<small>Added {when(k['created_at'])} · last used {when(k['last_used'])}</small></div>
<form method="post" action="/passkey/delete"><input type="hidden" name="id" value="{e(k['cred_id'])}">
<button class="x" onclick="return confirm('Remove this Face ID / Touch ID login?')">Remove</button></form></li>""" for k in keys)
    here_known = any(k["rp_id"] == rp_id for k in keys)
    hostname = urlparse("//" + host).hostname or ""
    if hostname == "127.0.0.1":
        hint = f'Touch ID works at <a href="http://localhost:{urlparse("//" + host).port or 8765}/account">localhost</a> on this Mac.'
    else:
        hint = "This address isn't secure enough for Face ID / Touch ID. It needs https with a name."
    passkeys = f"""<section class="card"><h2>Face ID / Touch ID</h2>
<p class="sub small">Log in with your face or finger instead of typing the password. Each address needs its own.</p>
{f'<ul class="entries">{key_items}</ul>' if keys else ''}
<div class="pk-only" hidden><button type="button" class="pk-btn" onclick="merkurPasskeyAdd(this)">{'Add another on this device' if here_known else 'Set up Face ID / Touch ID here'}</button></div>
<p class="pk-none sub small">{hint}</p></section>"""

    pw = """<section class="card"><form class="add" method="post" action="/account/password">
<h2>Change password</h2>
<input class="wide" name="current" type="password" autocomplete="current-password" placeholder="Current password" required>
<input class="wide" name="password" type="password" autocomplete="new-password" placeholder="New password (10+ characters)" required minlength="10">
<input class="wide" name="password2" type="password" autocomplete="new-password" placeholder="New password again" required minlength="10">
<button>Change password</button><p class="sub small wide">Every other device is logged out.</p></form></section>"""

    prof = A.get_profile(conn, sess["user_id"])
    fields = "".join(f'<label class="{"wide" if k in ("full_name", "email", "address", "emergency") else ""}">{label}'
                     f'<input name="{k}" type="{typ}" autocomplete="{ac}" value="{e(prof[k])}"></label>'
                     for k, label, typ, ac in A.PROFILE_FIELDS)
    details = f"""<section class="card"><form class="add" method="post" action="/account/profile">
<h2>Your details</h2>{fields}<button>Save details</button>
<p class="sub small wide">Kept only in MERKUR on your Mac.</p></form></section>"""

    left = A.recovery_left(conn, sess["user_id"])
    if codes:
        shown = "".join(f"<li><code>{c}</code></li>" for c in codes)
        rec_body = (f'<p class="flash">Save these now (print them or keep them in your password app). '
                    f'They won\'t be shown again.</p><ul class="codes">{shown}</ul>')
    else:
        rec_body = (f'<p class="sub small">{left} of {A.RECOVERY_COUNT} codes left.' if left else
                    '<p class="sub small">No recovery codes yet.') + " If you lose your password, a code lets you set a new one from the login page.</p>"
    recovery = f"""<section class="card"><h2>Password recovery</h2>{rec_body}
<form method="post" action="/account/recovery"><button class="{"ghost" if left and not codes else ""}"
onclick="return {"confirm('Make new codes? The old ones stop working.')" if left else "true"}">{'Make new codes' if left else 'Make recovery codes'}</button></form></section>"""

    people = ""
    if A.is_owner(conn, sess["user_id"]):
        items = []
        for u in A.users(conn):
            n = len(A.sessions_of(conn, u["id"]))
            remove = ("" if u["role"] == "owner" else
                      f"""<form method="post" action="/account/people/remove"><input type="hidden" name="id" value="{u['id']}">
<button class="x" onclick="return confirm('Remove this login? Their devices are logged out. The shared data stays.')">Remove</button></form>""")
            items.append(f"""<li><div><b>{e(u['username'])}</b> <span class="tag">{'Owner' if u['role'] == 'owner' else 'Full access'}</span>
<small>Added {when(u['created_at'])} · {n} device{'s' if n != 1 else ''} logged in</small></div>{remove}</li>""")
        members = [u for u in A.users(conn) if u["role"] != "owner"]
        reset_opts = "".join(f'<option value="{u["id"]}">{e(u["username"])}</option>' for u in members)
        reset = (f"""<details><summary>Set a new password for someone</summary><form class="add" method="post" action="/account/people/password">
<select class="wide" name="id">{reset_opts}</select>
<input class="wide" name="password" type="password" autocomplete="new-password" placeholder="New password (10+ characters)" required minlength="10">
<button>Set password</button><p class="sub small wide">Logs them out everywhere.</p></form></details>""" if members else "")
        people = f"""<section class="card"><h2>People</h2>
<p class="sub small">Everyone here sees and edits the same MERKUR data. Each person has their own login, devices, Face ID and recovery codes.</p>
<ul class="entries">{''.join(items)}</ul>
<form class="add" method="post" action="/account/people/add" style="margin-top:12px">
<h2>Add a person</h2>
<input class="wide" name="username" autocomplete="off" autocapitalize="none" placeholder="Their username" required>
<input class="wide" name="password" type="password" autocomplete="new-password" placeholder="First password (10+ characters)" required minlength="10">
<button>Add person</button><p class="sub small wide">Give them the password; they can change it on their own Account page.</p></form>
{reset}</section>"""

    me = f"""<section class="card"><h2>Logged in as</h2><div class="big quiet">{e(user['username'] if user else '')}</div>
<form method="post" action="/logout" style="margin-top:12px"><button>Log out</button></form>
<form method="post" action="/account/logout-all" style="margin-top:8px"><button class="ghost" onclick="return confirm('Log out every device, this one too?')">Log out everywhere</button></form></section>"""
    display = ('<section class="card"><h2>Display size</h2><p class="sub">How big MERKUR is drawn on this device (each device remembers its own).</p>'
               '<div class="seg ui-size" style="grid-template-columns:repeat(3,1fr)"><button type="button" data-v="s">Smaller</button>'
               '<button type="button" data-v="">Normal</button><button type="button" data-v="l">Larger</button></div></section>'
               '<script>(function(){var r=document.documentElement,bs=document.querySelectorAll(".ui-size button");'
               'function mark(){var v=r.dataset.size||"";bs.forEach(function(b){b.classList.toggle("on",b.dataset.v===v)})}'
               'bs.forEach(function(b){b.onclick=function(){var v=b.dataset.v;if(v)r.dataset.size=v;else delete r.dataset.size;'
               'try{v?localStorage.setItem("uiSize",v):localStorage.removeItem("uiSize")}catch(e){}mark()}});mark()})()</script>')
    head = '<header class="top"><h1>Account</h1></header>'
    body = (head + flash(msg) + f'<div class="cols"><div class="col-in">{me}{display}{details}{passkeys}</div>'
            f'<div class="col-list">{people}{recovery}{devices}{pw}</div></div>{PASSKEY_JS}')
    return page("account", "Account", body)


PASSKEY_JS = """<script>
(function(){
  function b64u(buf){ var s='', a=new Uint8Array(buf); for (var i=0;i<a.length;i++) s+=String.fromCharCode(a[i]);
    return btoa(s).replace(/\\+/g,'-').replace(/\\//g,'_').replace(/=+$/,''); }
  function unb64u(s){ s=s.replace(/-/g,'+').replace(/_/g,'/'); while (s.length%4) s+='=';
    var b=atob(s), a=new Uint8Array(b.length); for (var i=0;i<b.length;i++) a[i]=b.charCodeAt(i); return a.buffer; }
  function post(url, body){
    return fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body||{})})
      .then(function(r){ return r.json().then(function(j){ if (!r.ok) throw new Error(j.error||'Something went wrong.'); return j; }); });
  }
  function fail(btn, err){
    if (err && err.name === 'NotAllowedError') err = new Error('Cancelled.');
    var p = btn.parentNode.querySelector('.pk-err') || btn.parentNode.appendChild(document.createElement('p'));
    p.className = 'pk-err flash'; p.textContent = err.message || String(err); btn.disabled = false;
  }
  window.merkurPasskeyLogin = function(btn){
    btn.disabled = true;
    post('/passkey/login/options').then(function(o){
      return navigator.credentials.get({publicKey:{challenge:unb64u(o.challenge), rpId:o.rpId, userVerification:'required', timeout:60000, allowCredentials:[]}})
        .then(function(c){ return post('/passkey/login', {id:o.id, credId:c.id, clientData:b64u(c.response.clientDataJSON),
          authData:b64u(c.response.authenticatorData), sig:b64u(c.response.signature), next:btn.dataset.next}); });
    }).then(function(r){ location.href = r.next; }).catch(function(err){ fail(btn, err); });
  };
  window.merkurPasskeyAdd = function(btn){
    btn.disabled = true;
    post('/passkey/register/options').then(function(o){
      return navigator.credentials.create({publicKey:{challenge:unb64u(o.challenge), rp:o.rp,
        user:{id:unb64u(o.user.id), name:o.user.name, displayName:o.user.displayName},
        pubKeyCredParams:[{type:'public-key', alg:-7}],
        authenticatorSelection:{authenticatorAttachment:'platform', residentKey:'required', requireResidentKey:true, userVerification:'required'},
        excludeCredentials:o.exclude.map(function(id){ return {type:'public-key', id:unb64u(id)}; }),
        attestation:'none', timeout:60000}})
        .then(function(c){ return post('/passkey/register', {clientData:b64u(c.response.clientDataJSON), attestation:b64u(c.response.attestationObject)}); });
    }).then(function(){ location.reload(); }).catch(function(err){ fail(btn, err); });
  };
  var ok = window.isSecureContext && window.PublicKeyCredential && PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable;
  (ok ? PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable() : Promise.resolve(false)).then(function(yes){
    if (!yes) return;
    document.querySelectorAll('.pk-only').forEach(function(el){ el.hidden = false; });
    document.querySelectorAll('.pk-none').forEach(function(el){ el.hidden = true; });
  });
})();
</script>"""


# ---------- routes ----------

def get(h, conn, path, q, sess):
    host = h.headers.get("Host", "")
    if path == "/setup":
        if A.has_user(conn):
            return h.redirect("/login")
        return h.send(setup_page(h.is_local()))
    if path == "/login":
        if not A.has_user(conn):
            return h.redirect("/setup")
        if sess:
            return h.redirect(safe_next(q.get("next", ["/"])[0]))
        return h.send(login_page(host, safe_next(q.get("next", ["/"])[0]), q.get("msg", [""])[0]))
    if path == "/recover":
        return h.redirect("/") if sess else h.send(recover_page())
    if path == "/account":
        return h.send(account_page(conn, sess, host, q.get("msg", [""])[0]))
    return None


def json_out(h, obj, status=200):
    return h.send(json.dumps(obj), status, "application/json")


def post(h, conn, path, form, sess):
    """POST routes of this module. Returns True when handled."""
    ip = h.client_address[0]
    if path == "/setup":
        if A.has_user(conn) or not h.is_local():
            h.redirect("/login")
            return True
        name, pw = form.get("username", "").strip(), form.get("password", "")
        problem = ("Choose a username." if not name else A.password_problem(pw)
                   or ("The passwords don't match." if pw != form.get("password2") else ""))
        if problem:
            h.send(setup_page(True, problem))
            return True
        A.create_user(conn, name, pw)
        uid = conn.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()["id"]
        token, age = A.start_session(conn, uid, h.headers.get("User-Agent"), ip, True)
        h.redirect("/account?msg=" + quote("Login created. You can add Touch ID below."), cookie=A.cookie_header(token, age))
        return True
    if path == "/login":
        nxt = safe_next(form.get("next"))
        uid, msg = A.login(conn, form.get("username", ""), form.get("password", ""), ip)
        if not uid:
            h.send(login_page(h.headers.get("Host", ""), nxt, msg, form.get("username", "")), 401)
            return True
        token, age = A.start_session(conn, uid, h.headers.get("User-Agent"), ip, form.get("remember") == "1")
        h.redirect(nxt, cookie=A.cookie_header(token, age))
        return True
    if path == "/recover":
        pw = form.get("password", "")
        problem = A.password_problem(pw) or ("The passwords don't match." if pw != form.get("password2") else "")
        if problem:
            h.send(recover_page(problem), 400)
            return True
        uid, msg = A.recover(conn, form.get("username", ""), form.get("code", ""), ip)
        if not uid:
            h.send(recover_page(msg), 401)
            return True
        A.set_password(conn, uid, pw)
        A.end_all(conn, uid)
        token, age = A.start_session(conn, uid, h.headers.get("User-Agent"), ip, True)
        h.redirect("/account?msg=" + quote(f"New password set and every other device logged out. {A.recovery_left(conn, uid)} recovery codes left."),
                   cookie=A.cookie_header(token, age))
        return True
    if path == "/logout":
        A.end_session(conn, h.token())
        h.redirect("/login", cookie=A.clear_cookie_header())
        return True

    # --- Face ID / Touch ID
    if path in ("/passkey/login/options", "/passkey/register/options"):
        rp_id, why = K.rp_for_host(h.headers.get("Host", ""))
        if not rp_id:
            json_out(h, {"error": why}, 400)
            return True
        if path == "/passkey/login/options":
            cid = K.b64u(A.secrets.token_bytes(16))
            ch = K.new_challenge("login:" + cid, rp_id)
            json_out(h, {"id": cid, "challenge": K.b64u(ch), "rpId": rp_id})
            return True
        user = conn.execute("SELECT id, username FROM users WHERE id=?", (sess["user_id"],)).fetchone()
        ch = K.new_challenge("reg:" + sess["token_hash"], rp_id)
        exclude = [r["cred_id"] for r in conn.execute("SELECT cred_id FROM passkeys WHERE user_id=? AND rp_id=?", (user["id"], rp_id))]
        json_out(h, {"challenge": K.b64u(ch), "rp": {"id": rp_id, "name": "MERKUR"},
                     "user": {"id": K.b64u(A.hashlib.sha256(f"merkur-user-{user['id']}".encode()).digest()[:16]),
                              "name": user["username"], "displayName": user["username"]},
                     "exclude": exclude})
        return True
    if path == "/passkey/register":
        try:
            c = K.take_challenge("reg:" + sess["token_hash"])
            K.finish_register(conn, sess["user_id"], c["challenge"], c["rp_id"], K.unb64u(form.get("clientData", "")),
                              K.unb64u(form.get("attestation", "")), A.device_name(h.headers.get("User-Agent")))
        except (K.Invalid, ValueError, TypeError, KeyError, IndexError) as err:
            json_out(h, {"error": str(err) if isinstance(err, K.Invalid) else "Could not read the response."}, 400)
            return True
        json_out(h, {"ok": True})
        return True
    if path == "/passkey/login":
        wait = A.locked_minutes(conn, ip)
        if wait:
            json_out(h, {"error": f"Too many wrong tries. Try again in {wait} min."}, 429)
            return True
        try:
            c = K.take_challenge("login:" + str(form.get("id", "")))
            uid = K.finish_login(conn, c["challenge"], c["rp_id"], str(form.get("credId", "")),
                                 K.unb64u(form.get("clientData", "")), K.unb64u(form.get("authData", "")), K.unb64u(form.get("sig", "")))
        except (K.Invalid, ValueError, TypeError, KeyError, IndexError) as err:
            json_out(h, {"error": str(err) if isinstance(err, K.Invalid) else "Could not read the response."}, 400)
            return True
        token, age = A.start_session(conn, uid, h.headers.get("User-Agent"), ip, True)
        h.send(json.dumps({"next": safe_next(form.get("next"))}), 200, "application/json", cookie=A.cookie_header(token, age))
        return True
    if path == "/passkey/delete":
        conn.execute("DELETE FROM passkeys WHERE cred_id=? AND user_id=?", (form.get("id", ""), sess["user_id"]))
        conn.commit()
        h.redirect("/account?msg=Removed.")
        return True

    # --- devices and password
    if path == "/account/logout-one" and form.get("id", "").isdigit():
        row = conn.execute("SELECT token_hash FROM sessions WHERE rowid=? AND user_id=?", (int(form["id"]), sess["user_id"])).fetchone()
        if row:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (row["token_hash"],))
            conn.commit()
        if row and row["token_hash"] == sess["token_hash"]:
            h.redirect("/login", cookie=A.clear_cookie_header())
        else:
            h.redirect("/account?msg=Device+logged+out.")
        return True
    if path == "/account/profile":
        A.save_profile(conn, sess["user_id"], form)
        h.redirect("/account?msg=Details+saved.")
        return True
    if path == "/account/recovery":
        codes = A.new_recovery_codes(conn, sess["user_id"])
        h.send(account_page(conn, sess, h.headers.get("Host", ""), codes=codes))
        return True
    if path.startswith("/account/people/"):
        if not A.is_owner(conn, sess["user_id"]):
            h.send("Only the owner can do that.", 403, "text/plain")
            return True
        if path == "/account/people/add":
            name, pw = form.get("username", "").strip(), form.get("password", "")
            if not name:
                msg = "Choose a username."
            elif conn.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                msg = "That username is taken."
            else:
                msg = A.password_problem(pw)
            if not msg:
                A.create_user(conn, name[:40], pw, "member")
                msg = f"{name} can now log in with that password."
            h.redirect("/account?msg=" + quote(msg))
            return True
        if path == "/account/people/remove" and form.get("id", "").isdigit():
            A.remove_user(conn, int(form["id"]))
            h.redirect("/account?msg=Login+removed.")
            return True
        if path == "/account/people/password" and form.get("id", "").isdigit():
            uid = int(form["id"])
            msg = A.password_problem(form.get("password", ""))
            if not msg and not A.is_owner(conn, uid) and conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
                A.set_password(conn, uid, form["password"])
                conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
                conn.commit()
                msg = "New password set. They were logged out everywhere."
            h.redirect("/account?msg=" + quote(msg or "Couldn't do that."))
            return True
    if path == "/account/logout-others":
        A.end_all(conn, sess["user_id"], h.token())
        h.redirect("/account?msg=All+other+devices+logged+out.")
        return True
    if path == "/account/logout-all":
        A.end_all(conn, sess["user_id"])
        h.redirect("/login", cookie=A.clear_cookie_header())
        return True
    if path == "/account/password":
        row = conn.execute("SELECT pw_hash FROM users WHERE id=?", (sess["user_id"],)).fetchone()
        pw = form.get("password", "")
        if not A.check_password(form.get("current", ""), row["pw_hash"]):
            msg = "Current password is wrong."
        else:
            msg = A.password_problem(pw) or ("The new passwords don't match." if pw != form.get("password2") else "")
        if msg:
            h.redirect("/account?msg=" + quote(msg))
            return True
        A.set_password(conn, sess["user_id"], pw)
        A.end_all(conn, sess["user_id"], h.token())
        h.redirect("/account?msg=" + quote("Password changed. Other devices were logged out."))
        return True
    return False
