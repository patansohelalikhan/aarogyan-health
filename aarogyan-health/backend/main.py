import time, re, os, json, sqlite3, base64, urllib.parse, datetime as dt, contextvars, hashlib, hmac, secrets, math
from pathlib import Path
import httpx
from cryptography.fernet import Fernet
from fastapi import FastAPI, UploadFile, File, Header, HTTPException, Form, Request, Response, Depends
from fastapi.responses import PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from typing import Optional, List
from pydantic import BaseModel

BASE = Path(__file__).parent
DB = BASE / "aarogyan.db"
CUR_USER = contextvars.ContextVar("u", default=None); CUR_PROFILE = contextvars.ContextVar("p", default=None)
async def _auth(request: Request): _check(request)
app = FastAPI(title="Aarogyan", dependencies=[Depends(_auth)])
# lets the UI work even if the page is opened from another local server (e.g. Live Server); localhost origins only
app.add_middleware(CORSMiddleware, allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?", allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

# ---- secrets (Fernet; keys never sent to frontend) ----
_kf = BASE / ".secret"
if os.getenv("SECRET_KEY"): _key = os.environ["SECRET_KEY"].encode()
else:
    if not _kf.exists(): _kf.write_bytes(Fernet.generate_key())
    _key = _kf.read_bytes()
fer = Fernet(_key)

# Use persistent PostgreSQL when DATABASE_URL is configured; SQLite remains local-only.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

class _PGRow(dict):
    def __getitem__(self, key):
        if isinstance(key, int): return tuple(self.values())[key]
        return super().__getitem__(key)

class _PGResult:
    def __init__(self, rows=(), rowcount=-1, lastrowid=None):
        self._rows = iter(rows)
        self.rowcount, self.lastrowid = rowcount, lastrowid
    def fetchone(self): return next(self._rows, None)
    def fetchall(self): return list(self._rows)
    def __iter__(self): return self._rows

def _pg_sql(q, params=(), *, many=False):
    q = q.strip().rstrip(";")
    upserts = {
        "REPLACE INTO settings VALUES(?,?)": "INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=EXCLUDED.v",
        "REPLACE INTO profile_ext VALUES(?,?)": "INSERT INTO profile_ext(profile_id,data) VALUES(?,?) ON CONFLICT(profile_id) DO UPDATE SET data=EXCLUDED.data",
        "REPLACE INTO health_connect VALUES(?,?,?)": "INSERT INTO health_connect(profile_id,data,synced_at) VALUES(?,?,?) ON CONFLICT(profile_id) DO UPDATE SET data=EXCLUDED.data,synced_at=EXCLUDED.synced_at",
        "INSERT OR IGNORE INTO health_imports VALUES(?,?,?)": "INSERT INTO health_imports(profile_id,kind,measured_at) VALUES(?,?,?) ON CONFLICT(profile_id,kind,measured_at) DO NOTHING",
    }
    q = upserts.get(q, q)
    returning = not many and bool(re.match(r"INSERT INTO (users|profiles|docs|outbox)\s*\(", q, re.I))
    if returning: q += " RETURNING id"
    if params or many: q = q.replace("%", "%%").replace("?", "%s")
    return q, returning

class _PGConnection:
    def __init__(self):
        import psycopg
        url = DATABASE_URL
        if url.startswith("postgres://"): url = "postgresql://" + url[len("postgres://"):]
        self._conn = psycopg.connect(url, connect_timeout=10)
    def execute(self, q, params=()):
        q, returning = _pg_sql(q, params)
        with self._conn.cursor() as cur:
            cur.execute(q, params) if params else cur.execute(q)
            count = cur.rowcount
            if cur.description:
                names = [col.name for col in cur.description]
                rows = [_PGRow(zip(names, row)) for row in cur.fetchall()]
            else: rows = []
            return _PGResult(rows, count, rows[0][0] if returning and rows else None)
    def executemany(self, q, values):
        q, _ = _pg_sql(q, many=True)
        with self._conn.cursor() as cur:
            cur.executemany(q, values)
            return _PGResult(rowcount=cur.rowcount)
    def executescript(self, script):
        for stmt in script.split(";"):
            if stmt.strip(): self.execute(re.sub(r"\bid INTEGER PRIMARY KEY\b", "id SERIAL PRIMARY KEY", stmt))
    def commit(self): self._conn.commit()
    def close(self): self._conn.close()
    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None: self.commit()
            else: self._conn.rollback()
        finally: self.close()
    def __del__(self):
        conn = getattr(self, "_conn", None)
        if conn is not None:
            try: conn.close()
            except Exception: pass

def db():
    if DATABASE_URL: return _PGConnection()
    c = sqlite3.connect(DB, timeout=15); c.row_factory = sqlite3.Row; return c
def init():
    c = db(); c.executescript("""
    CREATE TABLE IF NOT EXISTS health_connect(profile_id INTEGER PRIMARY KEY, data TEXT NOT NULL, synced_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS health_imports(profile_id INTEGER, kind TEXT, measured_at TEXT, PRIMARY KEY(profile_id,kind,measured_at));
    CREATE TABLE IF NOT EXISTS profile_ext(profile_id INTEGER PRIMARY KEY, data TEXT);
    CREATE TABLE IF NOT EXISTS water_log(id INTEGER PRIMARY KEY, profile_id INT, ml INT, day TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, profile_id INT, kind TEXT, value TEXT, at TEXT, test INT, result TEXT);
    CREATE TABLE IF NOT EXISTS emergency(id INTEGER PRIMARY KEY, profile_id INT, name TEXT, phone TEXT, relation TEXT);
    CREATE TABLE IF NOT EXISTS vitals(id INTEGER PRIMARY KEY, profile_id INT, kind TEXT, value TEXT, num REAL, at TEXT);
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, name TEXT, pw TEXT);
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id INT, expires TEXT);
    CREATE TABLE IF NOT EXISTS replies(id INTEGER PRIMARY KEY, outbox_id INT, text TEXT, at TEXT);
    CREATE TABLE IF NOT EXISTS profiles(id INTEGER PRIMARY KEY, user_id INT, name TEXT, age INT, allergies TEXT DEFAULT '', conditions TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY, profile_id INT, filename TEXT, doc_type TEXT, text TEXT, analysis TEXT, created TEXT);
    CREATE TABLE IF NOT EXISTS meds(id INTEGER PRIMARY KEY, profile_id INT, doc_id INT, name TEXT, strength TEXT, dosage TEXT, frequency TEXT, times TEXT, food TEXT, duration TEXT, notes TEXT, uncertain INT DEFAULT 0, status TEXT DEFAULT 'pending');
    CREATE TABLE IF NOT EXISTS dose_log(id INTEGER PRIMARY KEY, med_id INT, day TEXT, time TEXT, state TEXT);
    CREATE TABLE IF NOT EXISTS chat(id INTEGER PRIMARY KEY, profile_id INT, role TEXT, content TEXT);
    CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, profile_id INT, kind TEXT, target TEXT, phone TEXT, body TEXT, status TEXT, audit TEXT);
    """)
    for q in ("ALTER TABLE profiles ADD COLUMN user_id INT", "ALTER TABLE outbox ADD COLUMN wa_id TEXT", "ALTER TABLE emergency ADD COLUMN alerts INT DEFAULT 1", "ALTER TABLE chat ADD COLUMN thread TEXT DEFAULT 'legacy'"):
        if DATABASE_URL:
            c.execute(q.replace("ADD COLUMN ", "ADD COLUMN IF NOT EXISTS "))
        else:
            try: c.execute(q)
            except sqlite3.OperationalError: pass
    c.commit()
    c.close()
init()

def pid(h):
    p = CUR_PROFILE.get()
    if p is None: raise HTTPException(404, 'No profile')
    return p
def need_profile(p):
    if not db().execute("SELECT 1 FROM profiles WHERE id=?", (p,)).fetchone(): raise HTTPException(404, "No such profile")
def sget(k, d=""):
    r = db().execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone(); return r["v"] if r else d
def sset(k, v):
    c = db(); c.execute("REPLACE INTO settings VALUES(?,?)", (k, v)); c.commit()


# ---- authentication, sessions, integrations, maps, whatsapp webhook ----
def secret(n, env=""):
    v = sget(n)
    try: return fer.decrypt(v.encode()).decode() if v else os.getenv(env, "")
    except Exception: return ""
def _uid(request):
    tok = request.cookies.get("sid")
    if not tok: return None
    r = db().execute("SELECT user_id FROM sessions WHERE token=? AND expires>?", (hashlib.sha256(tok.encode()).hexdigest(), dt.datetime.now().isoformat())).fetchone()
    return r[0] if r else None
def _check(request):
    p = request.url.path
    if not p.startswith("/api/") or p.startswith(("/api/auth/", "/api/config", "/api/webhook")): return
    uid = _uid(request)
    if not uid: raise HTTPException(401, "Please sign in")
    CUR_USER.set(uid); c = db(); ph = request.headers.get("x-profile")
    if ph:
        row = c.execute("SELECT id FROM profiles WHERE id=? AND user_id=?", (ph, uid)).fetchone()
        if not row: raise HTTPException(403, "That profile is not yours")
    else: row = c.execute("SELECT id FROM profiles WHERE user_id=? ORDER BY id LIMIT 1", (uid,)).fetchone()
    CUR_PROFILE.set(row[0] if row else None)
def is_owner(): return os.getenv("DEMO_MODE") != "1" and CUR_USER.get() == db().execute("SELECT MIN(id) FROM users").fetchone()[0]
def need_owner():
    if not is_owner(): raise HTTPException(403, "Only the account owner (first user) can change integrations.")
ADMIN = {}
def need_admin(x_admin: str = Header(None)):
    v = ADMIN.get(x_admin or "")
    if not v or v[0] != CUR_USER.get() or v[1] < time.time(): raise HTTPException(403, "Admin settings are locked. Unlock with your password.")
class AU(BaseModel): password: str
@app.post("/api/admin/unlock")
def unlock(b: AU):
    need_owner(); r = db().execute("SELECT pw FROM users WHERE id=?", (CUR_USER.get(),)).fetchone(); pin = os.getenv("ADMIN_PIN", "")
    ok = hmac.compare_digest(hpw(b.password, r["pw"].split("$")[0]), r["pw"]) if r["pw"] else bool(pin) and hmac.compare_digest(b.password, pin)
    if not ok: raise HTTPException(403, "Wrong password.")
    t = secrets.token_urlsafe(24); ADMIN[t] = (CUR_USER.get(), time.time() + 600); return {"token": t}
def hpw(pw, salt=None):
    salt = salt or secrets.token_hex(16); return salt + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200000).hex()
def start(uid, resp):
    tok = secrets.token_urlsafe(32); c = db()
    c.execute("INSERT INTO sessions VALUES(?,?,?)", (hashlib.sha256(tok.encode()).hexdigest(), uid, (dt.datetime.now() + dt.timedelta(days=30)).isoformat())); c.commit()
    resp.set_cookie("sid", tok, httponly=True, samesite="lax", max_age=2592000, secure=os.getenv("COOKIE_SECURE") == "1")
def new_user(em, name, pw, resp):
    c = db(); uid = c.execute("INSERT INTO users(email,name,pw) VALUES(?,?,?)", (em, name, pw)).lastrowid
    first = c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    adopted = first and c.execute("UPDATE profiles SET user_id=? WHERE user_id IS NULL", (uid,)).rowcount
    if not adopted: c.execute("INSERT INTO profiles(name,user_id) VALUES(?,?)", (name, uid))
    c.commit(); start(uid, resp); return {"ok": True}
class Cred(BaseModel): email: str; password: str; name: str = ""
@app.post("/api/auth/register")
def register(b: Cred, resp: Response):
    em = b.email.strip().lower()
    if "@" not in em or len(b.password) < 8: raise HTTPException(422, "Enter a valid email and a password of 8+ characters.")
    if db().execute("SELECT 1 FROM users WHERE email=?", (em,)).fetchone(): raise HTTPException(409, "Account exists. Sign in instead.")
    return new_user(em, b.name.strip() or em.split("@")[0], hpw(b.password), resp)
@app.post("/api/auth/login")
def login(b: Cred, resp: Response):
    r = db().execute("SELECT * FROM users WHERE email=?", (b.email.strip().lower(),)).fetchone()
    if not r or not r["pw"] or not hmac.compare_digest(hpw(b.password, r["pw"].split("$")[0]), r["pw"]): raise HTTPException(401, "Wrong email or password.")
    start(r["id"], resp); return {"ok": True}
class GC(BaseModel): credential: str
@app.post("/api/auth/google")
async def google(b: GC, resp: Response):
    cid = os.getenv("GOOGLE_CLIENT_ID", "")
    if not cid: raise HTTPException(400, "Google sign-in is not configured (GOOGLE_CLIENT_ID).")
    async with httpx.AsyncClient(timeout=20) as h: j = (await h.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": b.credential})).json()
    if j.get("aud") != cid or j.get("email_verified") not in ("true", True): raise HTTPException(401, "Google sign-in failed.")
    em = j["email"].lower(); r = db().execute("SELECT id FROM users WHERE email=?", (em,)).fetchone()
    if r: start(r["id"], resp); return {"ok": True}
    return new_user(em, j.get("name") or em.split("@")[0], None, resp)
@app.get("/api/auth/me")
def me(request: Request):
    u = _uid(request)
    if not u: raise HTTPException(401, "Please sign in")
    r = db().execute("SELECT name,email FROM users WHERE id=?", (u,)).fetchone(); return {**dict(r), "owner": os.getenv("DEMO_MODE") != "1" and u == db().execute("SELECT MIN(id) FROM users").fetchone()[0]}
@app.post("/api/auth/logout")
def logout(request: Request, resp: Response):
    t = request.cookies.get("sid")
    if t: c = db(); c.execute("DELETE FROM sessions WHERE token=?", (hashlib.sha256(t.encode()).hexdigest(),)); c.commit()
    resp.delete_cookie("sid"); return {"ok": True}
@app.get("/api/config")
def config(): return {"app": "aarogyan", "google_client_id": os.getenv("GOOGLE_CLIENT_ID", "")}
INTEG = {"maps_key": "GOOGLE_MAPS_API_KEY", "wa_token": "WHATSAPP_TOKEN", "wa_phone_id": "WHATSAPP_PHONE_ID", "wa_verify": "WHATSAPP_VERIFY_TOKEN", "wa_secret": "WHATSAPP_APP_SECRET", "wa_alert_template": "WHATSAPP_ALERT_TEMPLATE"}
@app.get("/api/integrations")
def integ(_=Depends(need_admin)): return {k: bool(secret(k, v)) for k, v in INTEG.items()}
class IV(BaseModel): name: str; value: str
@app.post("/api/integrations")
def set_integ(b: IV, _=Depends(need_admin)):
    need_owner()
    if b.name not in INTEG: raise HTTPException(400, "Unknown integration")
    sset(b.name, fer.encrypt(b.value.strip().encode()).decode()); return {"ok": True}
def hav(a, b, c, d):
    p = math.pi / 180; x = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(x))
@app.get("/api/places")
async def places(q: str, lat: Optional[float] = None, lng: Optional[float] = None):
    k = secret("maps_key", "GOOGLE_MAPS_API_KEY")
    if not k: raise HTTPException(400, "Add a Google Maps API key in Profile > Integrations.")
    body = {"textQuery": q, "maxResultCount": 8}
    if lat is not None and lng is not None: body["locationBias"] = {"circle": {"center": {"latitude": lat, "longitude": lng}, "radius": 8000.0}}
    async with httpx.AsyncClient(timeout=30) as h:
        r = await h.post("https://places.googleapis.com/v1/places:searchText", json=body, headers={"X-Goog-Api-Key": k, "X-Goog-FieldMask": "places.displayName,places.formattedAddress,places.location,places.internationalPhoneNumber,places.rating,places.currentOpeningHours.openNow,places.regularOpeningHours.weekdayDescriptions,places.googleMapsUri,places.types"})
    if r.status_code != 200: raise HTTPException(502, "Google Places request failed. Check key, quota and enabled API.")
    out = []
    for p in r.json().get("places", []):
        l = p.get("location") or {}; km = round(hav(lat, lng, l["latitude"], l["longitude"]), 1) if lat is not None and l else None
        out.append({"name": p.get("displayName", {}).get("text", ""), "address": p.get("formattedAddress", ""), "phone": p.get("internationalPhoneNumber", ""), "rating": p.get("rating"),
                    "types": p.get("types", []), "hours": (p.get("regularOpeningHours") or {}).get("weekdayDescriptions", []), "open": (p.get("currentOpeningHours") or {}).get("openNow"), "maps": p.get("googleMapsUri", ""), "km": km})
    return sorted(out, key=lambda x: x["km"] if x["km"] is not None else 1e9)
@app.get("/api/webhook")
def wh_verify(request: Request):
    q = request.query_params; tok = secret("wa_verify", "WHATSAPP_VERIFY_TOKEN")
    if tok and q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", ""), tok): return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403)
@app.post("/api/webhook")
async def wh(request: Request):
    raw = await request.body(); sec = secret("wa_secret", "WHATSAPP_APP_SECRET")
    if not sec or not hmac.compare_digest(request.headers.get("x-hub-signature-256", ""), "sha256=" + hmac.new(sec.encode(), raw, hashlib.sha256).hexdigest()): raise HTTPException(403)
    c = db(); now = dt.datetime.now().isoformat()
    for en in json.loads(raw).get("entry", []):
        for ch in en.get("changes", []):
            v = ch.get("value", {})
            for m in v.get("messages", []):   # replies are stored for the user to read; never auto-confirm
                frm = m.get("from", ""); txt = (m.get("text") or {}).get("body", "[non-text message]")
                context_id = (m.get("context") or {}).get("id")
                o = c.execute("SELECT id FROM outbox WHERE wa_id=? AND phone=?", (context_id, frm)).fetchone() if context_id else None
                if o:
                    c.execute("INSERT INTO replies(outbox_id,text,at) VALUES(?,?,?)", (o[0], txt, now))
                    c.execute("UPDATE outbox SET status='reply_received_needs_your_review' WHERE id=?", (o[0],))
            for st in v.get("statuses", []):
                c.execute("UPDATE outbox SET status='whatsapp_'||? WHERE wa_id=? AND (status LIKE 'sent_to_whatsapp%' OR status LIKE 'whatsapp_%')", (st.get("status"), st.get("id")))
    c.commit(); return {"ok": True}

# ---- AI provider abstraction (OpenAI-compatible endpoints) ----
PROVIDERS = {
 "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
 "groq": "https://api.groq.com/openai/v1/chat/completions",
 "openrouter": "https://openrouter.ai/api/v1/chat/completions"}
def creds(slot="primary"):
    p = sget(f"{slot}_provider", os.getenv("AI_PROVIDER", "gemini") if slot == "primary" else "")
    m = sget(f"{slot}_model", os.getenv("AI_MODEL", "gemini-3.8-flash") if slot == "primary" else "")
    k = sget(f"{slot}_key")
    k = fer.decrypt(k.encode()).decode() if k else (os.getenv("AI_API_KEY", "") if slot == "primary" else "")
    return p, m, k
async def llm(messages, json_mode=False):
    errs = []
    for slot in ("primary", "secondary"):
        p, m, k = creds(slot)
        if not (p in PROVIDERS and k): continue
        body = {"model": m, "messages": messages, "temperature": 0.3}
        if json_mode: body["response_format"] = {"type": "json_object"}
        try:
            async with httpx.AsyncClient(timeout=90) as h:
                r = await h.post(PROVIDERS[p], json=body, headers={"Authorization": f"Bearer {k}"})
            if r.status_code == 429: errs.append(f"{p}: rate limited"); continue
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"], p   # provider named honestly
        except Exception as e: errs.append(f"{p}: {e}")
    raise HTTPException(503, "No AI provider available. " + "; ".join(errs) + " Configure one in Settings.")

# ---- profiles & settings ----
class P(BaseModel): name: str; age: Optional[int] = None; allergies: str = ""; conditions: str = ""
@app.get("/api/profiles")
def profiles(): return [{**dict(r), **{k: v for k, v in ext(r["id"]).items() if not k.startswith("water_")}} for r in db().execute("SELECT * FROM profiles WHERE user_id=?", (CUR_USER.get(),))]
@app.post("/api/profiles")
def add_profile(p: P):
    c = db(); cur = c.execute("INSERT INTO profiles(name,age,allergies,conditions,user_id) VALUES(?,?,?,?,?)", (p.name, p.age, p.allergies, p.conditions, CUR_USER.get())); c.commit(); return {"id": cur.lastrowid}
class S(BaseModel): slot: str = "primary"; provider: str; model: str; key: str = ""
@app.get("/api/settings")
def get_settings(_=Depends(need_admin)):
    out = {}
    for s in ("primary", "secondary"):
        p, m, k = creds(s); out[s] = {"provider": p, "model": m, "key_set": bool(k)}
    out["owner"] = is_owner(); return out
@app.post("/api/settings")
def save_settings(s: S, _=Depends(need_admin)):
    need_owner()
    if s.provider not in PROVIDERS: raise HTTPException(400, "Unknown provider")
    sset(f"{s.slot}_provider", s.provider); sset(f"{s.slot}_model", s.model)
    if s.key: sset(f"{s.slot}_key", fer.encrypt(s.key.encode()).decode())
    return {"ok": True}
@app.post("/api/settings/test")
async def test(_=Depends(need_admin)):
    try: t, p = await llm([{"role": "user", "content": "Reply with: OK"}]); return {"ok": True, "provider": p, "reply": t[:50]}
    except HTTPException as e: return {"ok": False, "error": e.detail}

# ---- chat (general purpose + health context) ----
SYS = ("You are Aarogyan, a warm, general-purpose AI assistant that also helps with health. Answer any topic. "
 "For health: explain clearly, never change prescribed treatment, never invent results, advise emergency care for dangerous symptoms. "
 "Use the profile context only when relevant. Reply in the user's language.")
def context(p):
    c = db(); pr = dict(c.execute("SELECT * FROM profiles WHERE id=?", (p,)).fetchone())
    meds = [f"{m['name']} {m['strength']} {m['dosage']} {m['frequency']} {m['food']} at {m['times']}" for m in c.execute("SELECT * FROM meds WHERE profile_id=? AND status='confirmed'", (p,))]
    docs = [f"[{d['doc_type']} #{d['id']}] {d['analysis'][:600]}" for d in c.execute("SELECT * FROM docs WHERE profile_id=? ORDER BY id DESC LIMIT 3", (p,))]
    return f"Profile: {pr}\nConfirmed medicines today: {meds}\nRecent reports: {docs}"
class Chat(BaseModel):
    message: str
    thread: str = "legacy"
@app.post("/api/chat")
async def chat(m: Chat, x_profile: str = Header(None)):
    p = pid(x_profile); need_profile(p); c = db()
    hist = [{"role": r["role"], "content": r["content"]} for r in c.execute("SELECT role,content FROM chat WHERE profile_id=? AND thread=? ORDER BY id DESC LIMIT 10", (p,m.thread))][::-1]
    reply, prov = await llm([{"role": "system", "content": SYS + "\n" + context(p)}] + hist + [{"role": "user", "content": m.message}])
    c.executemany("INSERT INTO chat(profile_id,role,content,thread) VALUES(?,?,?,?)", [(p, "user", m.message,m.thread), (p, "assistant", reply,m.thread)]); c.commit()
    return {"reply": reply, "provider": prov}

@app.get("/api/chat/history")
def chat_history(x_profile: str = Header(None)):
    p=pid(x_profile); need_profile(p)
    return [dict(r) for r in db().execute("SELECT thread,role,content FROM chat WHERE profile_id=? ORDER BY id DESC LIMIT 200",(p,))][::-1]

# ---- document analysis + prescription extraction ----
EXTRACT = """Analyse this medical document. Return ONLY JSON:
{"doc_type":"prescription|lab_report|discharge|other","summary":"simple-language","findings":[{"test":"","value":"","unit":"","reference_range":"as printed or null","flag":"high|low|normal|null"}],
"terms":[{"term":"","meaning":""}],"questions_for_doctor":[""],
"medicines":[{"name":"","strength":"","dosage":"","frequency":"","times":["HH:MM"],"food":"before|after|with|none|unknown","duration":"","notes":"","uncertain":false}]}
Rules: never invent values, ranges, dosages or schedules. If anything is unclear/illegible set uncertain=true and leave unknown fields empty. Only include medicines actually written in the document."""
@app.post("/api/docs")
async def upload(file: UploadFile = File(...), x_profile: str = Header(None)):
    p = pid(x_profile); need_profile(p); raw = await file.read(10*1024*1024+1); ct = file.content_type or ""
    if len(raw)>10*1024*1024: raise HTTPException(413, "Report exceeds 10 MB")
    if ct not in ("image/png", "image/jpeg", "image/webp", "application/pdf", "text/plain"): raise HTTPException(415, "Unsupported report type")
    if ct.startswith("image/"):
        content = [{"type": "text", "text": EXTRACT}, {"type": "image_url", "image_url": {"url": f"data:{ct};base64,{base64.b64encode(raw).decode()}"}}]
    else:
        if ct == "application/pdf":
            from pypdf import PdfReader; import io
            txt = "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(raw)).pages)
        else: txt = raw.decode("utf8", "ignore")
        if len(txt.strip()) < 20: raise HTTPException(422, "No readable text (scanned PDF? upload as image).")
        content = EXTRACT + "\n\nDOCUMENT:\n" + txt[:12000]
    out, prov = await llm([{"role": "user", "content": content}], json_mode=True)
    try: a = json.loads(out.strip().strip("`").lstrip("json").strip())
    except Exception: raise HTTPException(502, "AI returned unreadable analysis; try again.")
    c = db(); cur = c.execute("INSERT INTO docs(profile_id,filename,doc_type,text,analysis,created) VALUES(?,?,?,?,?,?)",
        (p, file.filename, a.get("doc_type", "other"), "", json.dumps(a), dt.datetime.now().isoformat())); d = cur.lastrowid
    for m in a.get("medicines", []):   # saved PENDING: never active without user confirmation
        unc = int(bool(m.get("uncertain")) or not m.get("times") or not m.get("dosage"))
        c.execute("INSERT INTO meds(profile_id,doc_id,name,strength,dosage,frequency,times,food,duration,notes,uncertain) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (p, d, m.get("name"), m.get("strength"), m.get("dosage"), m.get("frequency"), json.dumps(m.get("times") or []), m.get("food"), m.get("duration"), m.get("notes"), unc))
    c.commit(); return {"doc_id": d, "analysis": a, "provider": prov}
@app.get("/api/docs")
def docs(x_profile: str = Header(None)):
    return [{**dict(r), "analysis": json.loads(r["analysis"])} for r in db().execute("SELECT * FROM docs WHERE profile_id=? ORDER BY id DESC", (pid(x_profile),))]

# ---- medicines & reminders ----
@app.get("/api/meds")
def meds(x_profile: str = Header(None)):
    return [dict(r) for r in db().execute("SELECT * FROM meds WHERE profile_id=?", (pid(x_profile),))]
class MedEdit(BaseModel): dosage: Optional[str] = None; times: Optional[List[str]] = None; frequency: Optional[str] = None
@app.post("/api/meds/{mid}/confirm")
def confirm(mid: int, e: MedEdit, x_profile: str = Header(None)):
    c = db(); m = c.execute("SELECT * FROM meds WHERE id=? AND profile_id=?", (mid, pid(x_profile))).fetchone()
    if not m: raise HTTPException(404)
    dosage = e.dosage or m["dosage"]; times = e.times or json.loads(m["times"])
    if not dosage or not times: raise HTTPException(422, "Dosage and at least one time are required to activate.")
    c.execute("UPDATE meds SET dosage=?,times=?,frequency=COALESCE(?,frequency),status='confirmed',uncertain=0 WHERE id=?", (dosage, json.dumps(times), e.frequency, mid)); c.commit(); return {"ok": True}
@app.delete("/api/meds/{mid}")
def rm(mid: int, x_profile: str = Header(None)):
    c = db(); c.execute("DELETE FROM meds WHERE id=? AND profile_id=?", (mid, pid(x_profile))); c.commit(); return {"ok": True}
@app.get("/api/today")
def today(x_profile: str = Header(None)):
    c = db(); day = dt.date.today().isoformat(); out = []
    for m in c.execute("SELECT * FROM meds WHERE profile_id=? AND status='confirmed'", (pid(x_profile),)):
        for t in json.loads(m["times"]):
            l = c.execute("SELECT state FROM dose_log WHERE med_id=? AND day=? AND time=?", (m["id"], day, t)).fetchone()
            out.append({"med_id": m["id"], "name": m["name"], "strength": m["strength"], "dosage": m["dosage"], "food": m["food"], "time": t, "state": l["state"] if l else "due"})
    return sorted(out, key=lambda x: x["time"])
class Dose(BaseModel): med_id: int; time: str; state: str
@app.post("/api/dose")
def dose(d: Dose, x_profile: str = Header(None)):
    c = db()
    if not c.execute("SELECT 1 FROM meds WHERE id=? AND profile_id=?", (d.med_id, pid(x_profile))).fetchone(): raise HTTPException(404)
    c.execute("INSERT INTO dose_log(med_id,day,time,state) VALUES(?,?,?,?)", (d.med_id, dt.date.today().isoformat(), d.time, d.state)); c.commit(); return {"ok": True}

# ---- WhatsApp: draft -> user approval -> click-to-chat (demo/manual mode). Never claims delivery/confirmation. ----
class Draft(BaseModel): kind: str; target: str; phone: str = ""; body: str
@app.post("/api/outbox")
def draft(d: Draft, x_profile: str = Header(None)):
    c = db(); cur = c.execute("INSERT INTO outbox(profile_id,kind,target,phone,body,status,audit) VALUES(?,?,?,?,?,?,?)",
        (pid(x_profile), d.kind, d.target, d.phone, d.body, "awaiting_approval", json.dumps([["created", dt.datetime.now().isoformat()]]))); c.commit(); return {"id": cur.lastrowid}
@app.get("/api/outbox")
def outbox(x_profile: str = Header(None)):
    c = db(); rows = [dict(r) for r in c.execute("SELECT * FROM outbox WHERE profile_id=? ORDER BY id DESC", (pid(x_profile),))]
    for r in rows: r["replies"] = [x["text"] for x in c.execute("SELECT text FROM replies WHERE outbox_id=? ORDER BY id", (r["id"],))]
    return rows
class Ph(BaseModel): phone: Optional[str] = None
@app.post("/api/outbox/{oid}/approve")
async def approve(oid: int, b: Ph, x_profile: str = Header(None)):
    c = db(); r = c.execute("SELECT * FROM outbox WHERE id=? AND profile_id=?", (oid, pid(x_profile))).fetchone()
    if not r: raise HTTPException(404)
    ph = "".join(ch for ch in (b.phone or r["phone"] or "") if ch.isdigit())
    if len(ph) < 8: raise HTTPException(422, "Enter the verified WhatsApp number with country code; Aarogyan never guesses numbers.")
    a = json.loads(r["audit"]) + [["user_approved", dt.datetime.now().isoformat()]]
    tok, pnid = secret("wa_token", "WHATSAPP_TOKEN"), secret("wa_phone_id", "WHATSAPP_PHONE_ID")
    if tok and pnid and (os.getenv("DEMO_MODE") != "1" or ph in os.getenv("WHATSAPP_TEST_RECIPIENTS", "").split(",")):
        try:
            async with httpx.AsyncClient(timeout=30) as h:
                resp = await h.post(f"https://graph.facebook.com/v21.0/{pnid}/messages", headers={"Authorization": f"Bearer {tok}"},
                    json={"messaging_product": "whatsapp", "to": ph, "type": "text", "text": {"body": r["body"]}})
            resp.raise_for_status(); wid = resp.json()["messages"][0]["id"]
            c.execute("UPDATE outbox SET status='sent_to_whatsapp_unconfirmed',phone=?,wa_id=?,audit=? WHERE id=?", (ph, wid, json.dumps(a + [["sent_via_cloud_api", wid]]), oid)); c.commit()
            return {"sent": True, "note": "Sent through WhatsApp. This is NOT a booking/order until they reply and you confirm."}
        except Exception as ex: a.append(["cloud_api_failed", str(ex)[:200]])   # e.g. no approved template / outside 24h window
    c.execute("UPDATE outbox SET status='opened_in_whatsapp_unconfirmed',phone=?,audit=? WHERE id=?", (ph, json.dumps(a), oid)); c.commit()
    return {"link": f"https://wa.me/{ph}?text={urllib.parse.quote(r['body'])}", "note": "Opened for you to send manually. Not confirmed until they reply."}
class St(BaseModel): status: str
@app.post("/api/outbox/{oid}/status")
def setstatus(oid: int, s: St, x_profile: str = Header(None)):
    if s.status not in ("confirmed_by_user", "declined_or_cancelled", "failed"): raise HTTPException(400, "Invalid status")
    c = db(); c.execute("UPDATE outbox SET status=? WHERE id=? AND profile_id=?", (s.status, oid, pid(x_profile))); c.commit(); return {"ok": True}

# General adult reference zones: 0 normal (green), 1 slightly off (yellow), 2 unusual (red), 3 critical (red + emergency flow). Not a diagnosis.
RANGES = {"hr": [(0,40,3),(40,50,2),(50,60,1),(60,101,0),(101,121,1),(121,151,2),(151,400,3)],
 "spo2": [(0,90,3),(90,92,2),(92,95,1),(95,101,0)],
 "sys": [(0,80,3),(80,90,2),(90,130,0),(130,140,1),(140,180,2),(180,400,3)],
 "dia": [(0,50,2),(50,60,1),(60,85,0),(85,90,1),(90,120,2),(120,300,3)],
 "glucose": [(0,54,3),(54,70,2),(70,141,0),(141,200,1),(200,400,2),(400,2000,3)]}
def _lvl(rk, v):
    for lo, hi, l in RANGES[rk]:
        if lo <= v < hi: return l
    return 0
def level(kind, value):
    try:
        if kind == "bp":
            sy, di = [float(x) for x in str(value).split("/")]; return max(_lvl("sys", sy), _lvl("dia", di))
        if kind in RANGES: return _lvl(kind, float(value))
    except Exception: pass
    return None
@app.get("/api/ranges")
def ranges(): return RANGES
VK = {"bp", "glucose", "hr", "weight", "spo2"}
class V(BaseModel): kind: str; value: str
@app.post("/api/vitals")
def add_vital(v: V, x_profile: str = Header(None)):
    if v.kind not in VK: raise HTTPException(400, "Unknown measurement")
    val = v.value.strip()
    if v.kind == "bp":
        m = re.fullmatch(r"(\d{2,3})\s*/\s*(\d{2,3})", val)
        if not m: raise HTTPException(422, "Enter blood pressure like 120/80")
        num = float(m[1]); val = f"{m[1]}/{m[2]}"
    else:
        try: num = float(val)
        except ValueError: raise HTTPException(422, "Enter a number")
        if not 0 < num < 1000: raise HTTPException(422, "That value looks wrong")
    c = db(); c.execute("INSERT INTO vitals(profile_id,kind,value,num,at) VALUES(?,?,?,?,?)", (pid(x_profile), v.kind, val, num, dt.datetime.now().isoformat())); c.commit(); return {"ok": True}
@app.get("/api/vitals")
def get_vitals(x_profile: str = Header(None)):
    c = db(); p = pid(x_profile)
    return {k: [{**dict(r), "lvl": level(k, r["value"])} for r in c.execute("SELECT value,num,at FROM (SELECT * FROM vitals WHERE profile_id=? AND kind=? ORDER BY id DESC LIMIT 30) ORDER BY id", (p, k))] for k in VK}

class EM(BaseModel): name: str; phone: str; relation: str = ""
@app.get("/api/emergency")
def em_list(x_profile: str = Header(None)): return [dict(r) for r in db().execute("SELECT * FROM emergency WHERE profile_id=?", (pid(x_profile),))]
@app.post("/api/emergency")
def em_add(b: EM, x_profile: str = Header(None)):
    ph = "+" * b.phone.strip().startswith("+") + "".join(ch for ch in b.phone if ch.isdigit())
    if not b.name.strip() or len(ph) < 7: raise HTTPException(422, "Enter a name and a phone number with country code.")
    c = db(); c.execute("INSERT INTO emergency(profile_id,name,phone,relation) VALUES(?,?,?,?)", (pid(x_profile), b.name.strip(), ph, b.relation.strip())); c.commit(); return {"ok": True}
@app.delete("/api/emergency/{eid}")
def em_del(eid: int, x_profile: str = Header(None)):
    c = db(); c.execute("DELETE FROM emergency WHERE id=? AND profile_id=?", (eid, pid(x_profile))); c.commit(); return {"ok": True}
class PP(BaseModel): name: Optional[str] = None; age: Optional[int] = None; allergies: Optional[str] = None; conditions: Optional[str] = None
@app.put("/api/profiles/{prof_id}")
def upd_profile(prof_id: int, b: PP):
    c = db()
    if not c.execute("SELECT 1 FROM profiles WHERE id=? AND user_id=?", (prof_id, CUR_USER.get())).fetchone(): raise HTTPException(404, "No such profile")
    c.execute("UPDATE profiles SET name=COALESCE(?,name),age=?,allergies=COALESCE(?,allergies),conditions=COALESCE(?,conditions) WHERE id=?", (b.name or None, b.age, b.allergies, b.conditions, prof_id)); c.commit(); return {"ok": True}
@app.get("/api/adherence")
def adherence(x_profile: str = Header(None)):
    c = db(); p = pid(x_profile)
    total = sum(len(json.loads(m["times"])) for m in c.execute("SELECT times FROM meds WHERE profile_id=? AND status='confirmed'", (p,)))
    out = []
    for i in range(6, -1, -1):
        d = (dt.date.today() - dt.timedelta(days=i)).isoformat()
        n = c.execute("SELECT COUNT(*) FROM dose_log l JOIN meds m ON m.id=l.med_id WHERE m.profile_id=? AND l.day=? AND l.state='taken'", (p, d)).fetchone()[0]
        out.append({"day": d, "taken": min(n, total) if total else 0, "total": total})
    return out
def ext(p):
    r = db().execute("SELECT data FROM profile_ext WHERE profile_id=?", (p,)).fetchone(); return json.loads(r[0]) if r else {}
def ext_set(p, d):
    c = db(); c.execute("REPLACE INTO profile_ext VALUES(?,?)", (p, json.dumps(d))); c.commit()
GEN = {"", "Female", "Male", "Other", "Prefer not to say"}; BG = {"", "A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"}
class D(BaseModel):
    name: Optional[str] = None; age: Optional[int] = None; allergies: Optional[str] = None; conditions: Optional[str] = None
    gender: Optional[str] = None; weight: Optional[float] = None; height: Optional[float] = None; blood_group: Optional[str] = None
    food_allergies: Optional[str] = None; eyesight: Optional[str] = None; diet: Optional[str] = None; photo: Optional[str] = None
@app.get("/api/details")
def get_details(x_profile: str = Header(None)):
    p = pid(x_profile); r = dict(db().execute("SELECT id,name,age,allergies,conditions FROM profiles WHERE id=?", (p,)).fetchone()); return {**r, **{k: v for k, v in ext(p).items() if not k.startswith("water_")}}
@app.put("/api/details")
def put_details(b: D, x_profile: str = Header(None)):
    p = pid(x_profile); d = b.model_dump(exclude_unset=True) if hasattr(b, "model_dump") else b.dict(exclude_unset=True)
    if d.get("gender") not in (None, *GEN) or d.get("blood_group") not in (None, *BG): raise HTTPException(422, "Invalid choice")
    if d.get("age") is not None and not 0 <= d["age"] <= 130: raise HTTPException(422, "Enter a valid age")
    if d.get("weight") is not None and not 1 <= d["weight"] <= 500: raise HTTPException(422, "Enter a valid weight in kg")
    if d.get("height") is not None and not 30 <= d["height"] <= 260: raise HTTPException(422, "Enter a valid height in cm")
    ph = d.get("photo")
    if ph and (not ph.startswith("data:image/") or len(ph) > 400000): raise HTTPException(422, "Photo must be an image under about 300 KB")
    for k in ("name", "food_allergies", "allergies", "conditions", "eyesight", "diet"):
        if d.get(k) is not None and len(d[k]) > 300: raise HTTPException(422, f"{k} is too long")
    c = db(); cols = {k: d[k] for k in ("name", "age", "allergies", "conditions") if k in d and not (k == "name" and not d[k])}
    if cols: c.execute("UPDATE profiles SET " + ",".join(f"{k}=?" for k in cols) + " WHERE id=?", (*cols.values(), p)); c.commit()
    e2 = ext(p)
    for k in ("gender", "weight", "height", "blood_group", "food_allergies", "eyesight", "diet", "photo"):
        if k in d:
            if d[k] in (None, ""): e2.pop(k, None)
            else: e2[k] = d[k]
    ext_set(p, e2); return {"ok": True}
# ---- water ----
@app.get("/api/water")
def water(x_profile: str = Header(None)):
    p = pid(x_profile); e2 = ext(p); c = db(); today = dt.date.today().isoformat()
    tot = c.execute("SELECT COALESCE(SUM(ml),0) FROM water_log WHERE profile_id=? AND day=?", (p, today)).fetchone()[0]
    last = c.execute("SELECT MAX(at) FROM water_log WHERE profile_id=?", (p,)).fetchone()[0]
    hist = [{"day": (dt.date.today() - dt.timedelta(days=i)).isoformat()} for i in range(6, -1, -1)]
    for h in hist: h["ml"] = c.execute("SELECT COALESCE(SUM(ml),0) FROM water_log WHERE profile_id=? AND day=?", (p, h["day"])).fetchone()[0]
    return {"goal_ml": e2.get("water_goal", 2500), "interval_min": e2.get("water_interval", 60), "start_h": e2.get("water_start", 8), "end_h": e2.get("water_end", 21), "glass_ml": 250, "total_ml": tot, "last_at": last, "history": hist}
class WA(BaseModel): ml: int
@app.post("/api/water")
def add_water(b: WA, x_profile: str = Header(None)):
    if not 50 <= b.ml <= 1500: raise HTTPException(422, "Enter between 50 and 1500 ml")
    c = db(); c.execute("INSERT INTO water_log(profile_id,ml,day,at) VALUES(?,?,?,?)", (pid(x_profile), b.ml, dt.date.today().isoformat(), dt.datetime.now().isoformat())); c.commit(); return {"ok": True}
class WS(BaseModel): goal_ml: int; interval_min: int; start_h: int; end_h: int
@app.put("/api/water/settings")
def water_settings(b: WS, x_profile: str = Header(None)):
    if not (500 <= b.goal_ml <= 8000 and 15 <= b.interval_min <= 480 and 0 <= b.start_h < b.end_h <= 24): raise HTTPException(422, "Please check the values")
    p = pid(x_profile); e2 = ext(p); e2.update(water_goal=b.goal_ml, water_interval=b.interval_min, water_start=b.start_h, water_end=b.end_h); ext_set(p, e2); return {"ok": True}
# ---- critical alerts ----
async def wa_send(ph, body, params):
    tok, pnid, tpl = secret("wa_token", "WHATSAPP_TOKEN"), secret("wa_phone_id", "WHATSAPP_PHONE_ID"), secret("wa_alert_template", "WHATSAPP_ALERT_TEMPLATE")
    if os.getenv("DEMO_MODE") == "1": return False, "Automated emergency messages disabled in demo mode"
    if not (tok and pnid): return False, "WhatsApp API not configured"
    msg = {"type": "template", "template": {"name": tpl, "language": {"code": "en"}, "components": [{"type": "body", "parameters": [{"type": "text", "text": x} for x in params]}]}} if tpl else {"type": "text", "text": {"body": body}}
    try:
        async with httpx.AsyncClient(timeout=30) as h:
            r = await h.post(f"https://graph.facebook.com/v21.0/{pnid}/messages", headers={"Authorization": f"Bearer {tok}"}, json={"messaging_product": "whatsapp", "to": ph, **msg})
        r.raise_for_status(); return True, ""
    except Exception as ex: return False, str(ex)[:150]
class ALR(BaseModel): kind: str; value: str; test: bool = False
@app.post("/api/alerts/critical")
async def critical(b: ALR, x_profile: str = Header(None)):
    p = pid(x_profile)
    if not b.test and level(b.kind, b.value) != 3: raise HTTPException(422, "That reading is not in the critical range.")
    c = db(); name = c.execute("SELECT name FROM profiles WHERE id=?", (p,)).fetchone()[0]; now = dt.datetime.now().strftime("%d %b %H:%M")
    text = f"\U0001F6A8 Aarogyan alert: {name} had a critical health reading ({b.kind.upper()} {b.value}) at {now}. Please check on them now, and call 108 if you cannot reach them."
    out = []
    for ct in c.execute("SELECT * FROM emergency WHERE profile_id=? AND alerts=1", (p,)).fetchall():
        ph = "".join(ch for ch in ct["phone"] if ch.isdigit()); sent, err = (False, "test mode") if b.test else await wa_send(ph, text, [name, f"{b.kind.upper()} {b.value}", now])
        out.append({"name": ct["name"], "phone": ct["phone"], "sent": sent, "error": err, "link": f"https://wa.me/{ph}?text={urllib.parse.quote(text)}"})
    c.execute("INSERT INTO alerts(profile_id,kind,value,at,test,result) VALUES(?,?,?,?,?,?)", (p, b.kind, b.value, dt.datetime.now().isoformat(), int(b.test), json.dumps([[o["name"], o["sent"]] for o in out]))); c.commit()
    return {"results": out, "test": b.test}
@app.get("/api/alerts")
def alerts(x_profile: str = Header(None)): return [dict(r) for r in db().execute("SELECT kind,value,at,test,result FROM alerts WHERE profile_id=? ORDER BY id DESC LIMIT 10", (pid(x_profile),))]
class TG(BaseModel): on: bool
@app.post("/api/emergency/{eid}/alerts")
def em_alerts(eid: int, b: TG, x_profile: str = Header(None)):
    c = db(); c.execute("UPDATE emergency SET alerts=? WHERE id=? AND profile_id=?", (int(b.on), eid, pid(x_profile))); c.commit(); return {"ok": True}
# Explicit, foreground import from the Android companion. No background alerts.
class HC(BaseModel):
    profile_id: int
    hr: Optional[float] = None
    hr_at: Optional[str] = None
    spo2: Optional[float] = None
    spo2_at: Optional[str] = None
    bp: Optional[str] = None
    bp_at: Optional[str] = None
    steps_today: Optional[int] = None
    calories_today: Optional[float] = None
    last_sleep_minutes: Optional[int] = None
    sleep_end: Optional[str] = None

@app.get("/api/health-connect")
def health_connect_read(x_profile: str = Header(None)):
    r = db().execute("SELECT data,synced_at FROM health_connect WHERE profile_id=?", (pid(x_profile),)).fetchone()
    return {**json.loads(r["data"]), "synced_at": r["synced_at"]} if r else {}

@app.post("/api/health-connect")
def health_connect_import(b: HC, x_profile: str = Header(None)):
    p = pid(x_profile)
    if b.profile_id != p: raise HTTPException(409, "Selected profile changed; try again.")
    payload = b.model_dump(exclude_none=True, exclude={"profile_id"})
    values = []
    for kind, lo, hi in (("hr",1,350),("spo2",1,100)):
        v = payload.get(kind)
        if v is not None:
            if not math.isfinite(v) or not lo <= v <= hi: raise HTTPException(422, "Invalid measurement")
            values.append((kind, str(v), v))
    if b.bp is not None:
        m = re.fullmatch(r"(\d{2,3})/(\d{2,3})", b.bp)
        if not m or not (20 <= int(m[2]) <= int(m[1]) <= 350): raise HTTPException(422, "Invalid blood pressure")
        values.append(("bp", b.bp, float(m[1])))
    for name, maxval in (("steps_today",1000000),("calories_today",100000),("last_sleep_minutes",2880)):
        v = payload.get(name)
        if v is not None and (not math.isfinite(v) or not 0 <= v <= maxval): raise HTTPException(422, "Invalid activity measurement")
    for kind, val, num in values:
        try:
            when = dt.datetime.fromisoformat(payload[kind+"_at"].replace("Z", "+00:00"))
            if when.tzinfo is None or when > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5) or when < dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3): raise ValueError()
            payload[kind+"_at"] = when.astimezone(dt.timezone.utc).isoformat()
        except (ValueError,KeyError,AttributeError): raise HTTPException(422,"Missing or invalid source timestamp")
    if not values and not any(k in payload for k in ("steps_today","calories_today","last_sleep_minutes")): raise HTTPException(422,"No measurements")
    with db() as c:
        for kind,val,num in values:
            at = payload[kind+"_at"]
            inserted = c.execute("INSERT OR IGNORE INTO health_imports VALUES(?,?,?)",(p,kind,at)).rowcount
            if inserted: c.execute("INSERT INTO vitals(profile_id,kind,value,num,at) VALUES(?,?,?,?,?)",(p,kind,val,num,at))
        c.execute("REPLACE INTO health_connect VALUES(?,?,?)",(p,json.dumps(payload),dt.datetime.now(dt.timezone.utc).isoformat()))
    return {"ok":True}

@app.get("/healthz", include_in_schema=False)
def healthz(): return {"ok":True}

@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"], include_in_schema=False)
def api_missing(rest: str): raise HTTPException(404, "API route not found. An old copy of Aarogyan may be running; close it and start again.")

app.mount("/", StaticFiles(directory=BASE / "static", html=True), name="static")
