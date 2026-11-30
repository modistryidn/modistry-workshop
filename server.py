#!/usr/bin/env python3
"""
ModistryIDN Workshop Management System — Backend
================================================

Runs in two modes, chosen automatically:

LOCAL (default — your own computer)
    python3 server.py        ->  http://localhost:8000
    Data: modistry.db (SQLite) + uploads/ folder, next to this file.
    No installs needed (Python standard library only).

CLOUD (Vercel + Supabase) — used when DATABASE_URL is set
    DATABASE_URL          Supabase Postgres connection string (pooler, port 6543)
    SUPABASE_URL          https://<project>.supabase.co
    SUPABASE_SERVICE_KEY  Supabase "service_role" secret key
    ADMIN_PASSWORD        password for the first "admin" account
    VIEWER_PASSWORD       (optional) creates a read-only "viewer" account
    Photos/PDFs go to a private Supabase Storage bucket; the browser uploads
    them straight to Supabase through short-lived signed URLs.
"""

import os
import re
import json
import uuid
import hashlib
import sqlite3
import secrets
import mimetypes
import datetime as dt
import urllib.request
import urllib.error
from urllib.parse import urlparse, parse_qs, quote
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8000"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "public")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
DB_PATH = os.path.join(BASE_DIR, "modistry.db")

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
BUCKET = os.environ.get("SUPABASE_BUCKET", "modistry-files")
CLOUD = bool(DATABASE_URL)

MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_BODY_BYTES = 1 * 1024 * 1024           # JSON bodies only; files go via /api/blob or Supabase
ALLOWED_MIME = {"image/jpeg": ".jpg", "image/png": ".png", "application/pdf": ".pdf"}
FILE_TYPES = {"intake_exterior", "intake_interior", "before_service",
              "inspection_report", "progress_photo", "invoice"}
STATUSES = ("pending_sign", "in_progress", "completed")
STORED_NAME_RE = re.compile(r"^[0-9a-f]{32}\.(jpg|png|pdf)$")

if not CLOUD:
    os.makedirs(UPLOAD_DIR, exist_ok=True)


def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")


def hash_password(password, salt=None):
    if salt is None:
        salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000)
    return h.hex(), salt


# --------------------------------------------------------------------------- #
# Database layer — one small wrapper over SQLite (local) or Postgres (cloud).
# Queries are written once with "?" placeholders.
# --------------------------------------------------------------------------- #
class Row(dict):
    """Dict row that also supports row[0] like sqlite3.Row."""
    def __getitem__(self, k):
        if isinstance(k, int):
            return list(self.values())[k]
        return dict.__getitem__(self, k)


class Cursor:
    def __init__(self, rows=None, lastrowid=None):
        self._rows = rows or []
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


if CLOUD:
    import psycopg  # installed on Vercel via requirements.txt
    IntegrityError = psycopg.errors.IntegrityError
else:
    IntegrityError = sqlite3.IntegrityError

_INSERT_RE = re.compile(r"^\s*INSERT\s+INTO\s+(\w+)", re.I)
TABLES_WITHOUT_ID = {"sessions"}


class DB:
    def __init__(self):
        if CLOUD:
            # prepare_threshold=None keeps it compatible with Supabase's pooler
            self.conn = psycopg.connect(DATABASE_URL, prepare_threshold=None)
        else:
            self.conn = sqlite3.connect(DB_PATH)
            self.conn.execute("PRAGMA foreign_keys = ON")

    def execute(self, sql, params=()):
        params = tuple(params)
        if CLOUD:
            m = _INSERT_RE.match(sql)
            returning = bool(m) and m.group(1).lower() not in TABLES_WITHOUT_ID
            pg_sql = sql.replace("?", "%s") + (" RETURNING id" if returning else "")
            cur = self.conn.execute(pg_sql, params or None)
            rows = []
            if cur.description:
                cols = [c.name for c in cur.description]
                rows = [Row(zip(cols, r)) for r in cur.fetchall()]
            lastrowid = rows[0]["id"] if returning and rows else None
            return Cursor(rows, lastrowid)
        cur = self.conn.execute(sql, params)
        rows = []
        if cur.description:
            cols = [c[0] for c in cur.description]
            rows = [Row(zip(cols, r)) for r in cur.fetchall()]
        return Cursor(rows, cur.lastrowid)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS users (
        id {pk}, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
        salt TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'admin', created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS technicians (
        id {pk}, nama TEXT NOT NULL, kontak TEXT, active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS customers (
        id {pk}, nama TEXT NOT NULL, telepon TEXT NOT NULL, alamat TEXT, email TEXT,
        created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS vehicles (
        id {pk}, customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
        nomor_plat TEXT NOT NULL, merk TEXT, tipe TEXT, km_masuk INTEGER, tahun TEXT,
        warna TEXT, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS intakes (
        id {pk}, code TEXT UNIQUE NOT NULL,
        vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
        customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
        tanggal_masuk TEXT NOT NULL, jam_masuk TEXT,
        ext_cat TEXT, ext_kaca TEXT, ext_lampu TEXT, ext_ban TEXT, ext_notes TEXT,
        int_dashboard TEXT, int_kursi TEXT, int_karpet TEXT, int_ac TEXT, int_sound TEXT,
        int_notes TEXT, work_scope TEXT,
        assigned_technician_id INTEGER REFERENCES technicians(id),
        est_time TEXT, est_cost BIGINT, status TEXT NOT NULL DEFAULT 'pending_sign',
        completion_date TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS uploads (
        id {pk}, intake_id INTEGER NOT NULL REFERENCES intakes(id) ON DELETE CASCADE,
        file_type TEXT NOT NULL, file_name TEXT NOT NULL, stored_name TEXT NOT NULL,
        mime TEXT, size INTEGER, caption TEXT, progress_date TEXT,
        technician_id INTEGER REFERENCES technicians(id), uploaded_by TEXT,
        uploaded_at TEXT NOT NULL)""",
]


def init_db():
    pk = "SERIAL PRIMARY KEY" if CLOUD else "INTEGER PRIMARY KEY AUTOINCREMENT"
    conn = DB()
    try:
        for stmt in SCHEMA:
            conn.execute(stmt.format(pk=pk))
        conn.commit()

        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            admin_pw = os.environ.get("ADMIN_PASSWORD") or (None if CLOUD else "modistry")
            viewer_pw = os.environ.get("VIEWER_PASSWORD") or (None if CLOUD else "viewer")
            for username, pw, role in (("admin", admin_pw, "admin"), ("viewer", viewer_pw, "viewer")):
                if pw:
                    ph, salt = hash_password(pw)
                    conn.execute(
                        "INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
                        (username, ph, salt, role, now_iso()))

        if conn.execute("SELECT COUNT(*) FROM technicians").fetchone()[0] == 0:
            for nama in ("Andi", "Bagas", "Dimas"):
                conn.execute(
                    "INSERT INTO technicians(nama,kontak,active,created_at) VALUES(?,?,1,?)",
                    (nama, "", now_iso()))
        conn.commit()
    finally:
        conn.close()


def user_for_token(conn, token):
    if not token:
        return None
    row = conn.execute(
        """SELECT u.id, u.username, u.role FROM sessions s
           JOIN users u ON u.id = s.user_id WHERE s.token = ?""", (token,)).fetchone()
    return dict(row) if row else None


def generate_code(conn, tanggal_masuk):
    """MDY-YYMMDD-NNN, the next number for that intake date (gaps from deletes are skipped)."""
    try:
        d = dt.date.fromisoformat(tanggal_masuk)
    except Exception:
        d = dt.date.today()
    prefix = "MDY-" + d.strftime("%y%m%d") + "-"
    row = conn.execute(
        "SELECT MAX(CAST(SUBSTR(code, 12) AS INTEGER)) FROM intakes WHERE code LIKE ?",
        (prefix + "%",)).fetchone()
    return "%s%03d" % (prefix, (row[0] or 0) + 1)


# --------------------------------------------------------------------------- #
# File storage — local folder, or a private Supabase Storage bucket
# --------------------------------------------------------------------------- #
def _sb_request(method, path, body=None, content_type="application/json"):
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    req = urllib.request.Request(SUPABASE_URL + "/storage/v1" + path, data=data, method=method)
    req.add_header("apikey", SUPABASE_KEY)
    if SUPABASE_KEY.startswith("eyJ"):  # legacy service_role JWT; new sb_secret_ keys use apikey only
        req.add_header("Authorization", "Bearer " + SUPABASE_KEY)
    if data is not None:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"message": raw[:200].decode("utf-8", "replace")}


def ensure_bucket():
    status, body = _sb_request("POST", "/bucket", {
        "id": BUCKET, "name": BUCKET, "public": False,
        "file_size_limit": MAX_FILE_BYTES, "allowed_mime_types": list(ALLOWED_MIME)})
    if status >= 400 and "exist" not in json.dumps(body).lower():
        print("Supabase bucket setup failed:", status, body)


def blob_upload_target(stored_name):
    """Where the browser should PUT the file bytes."""
    if not CLOUD:
        return "/api/blob/" + stored_name
    status, body = _sb_request("POST", "/object/upload/sign/%s/%s" % (BUCKET, stored_name), {})
    if status >= 400 or "url" not in body:
        raise ApiError(502, "Gagal menyiapkan upload ke penyimpanan: %s" % body.get("message", status))
    return SUPABASE_URL + "/storage/v1" + body["url"]


def blob_exists(stored_name):
    if not CLOUD:
        return os.path.isfile(os.path.join(UPLOAD_DIR, stored_name))
    # Signing only succeeds for an object that exists.
    status, _ = _sb_request("POST", "/object/sign/%s/%s" % (BUCKET, stored_name), {"expiresIn": 60})
    return status < 400


def blob_read_url(stored_name, download_name=None):
    status, body = _sb_request("POST", "/object/sign/%s/%s" % (BUCKET, stored_name), {"expiresIn": 3600})
    if status >= 400 or "signedURL" not in body:
        raise ApiError(404, "File tidak ditemukan di penyimpanan")
    url = SUPABASE_URL + "/storage/v1" + body["signedURL"]
    if download_name:
        url += "&download=" + quote(download_name)
    return url


def blob_delete(stored_name):
    if CLOUD:
        _sb_request("DELETE", "/object/%s/%s" % (BUCKET, stored_name))
    else:
        try:
            os.remove(os.path.join(UPLOAD_DIR, stored_name))
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
class ApiError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = "ModistryWorkshop/2.0"

    def log_message(self, fmt, *args):
        pass

    # -- low-level helpers ------------------------------------------------- #
    def _cookies(self):
        out = {}
        for part in self.headers.get("Cookie", "").split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                out[k] = v
        return out

    def _is_https(self):
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def _read_raw(self, limit):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length > limit:
            raise ApiError(413, "Request terlalu besar")
        return self.rfile.read(length) if length else b""

    def _read_json(self):
        raw = self._read_raw(MAX_BODY_BYTES)
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "Invalid JSON body")

    def _send_json(self, obj, status=200, extra_headers=None):
        body = json.dumps(obj, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data, content_type, status=200, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, url):
        self.send_response(302)
        self.send_header("Location", url)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    # -- dispatch ---------------------------------------------------------- #
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        try:
            if parsed.path.startswith("/api/"):
                self._handle_api(method, parsed.path, parse_qs(parsed.query))
            elif method == "GET":
                self._serve_static(parsed.path)
            else:
                raise ApiError(404, "Not found")
        except ApiError as e:
            self._send_json({"error": e.message}, status=e.status)
        except BrokenPipeError:
            pass
        except Exception as e:
            self._send_json({"error": "Server error: %s" % e}, status=500)

    def _serve_static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        full = os.path.normpath(os.path.join(STATIC_DIR, path.lstrip("/")))
        if not full.startswith(STATIC_DIR) or not os.path.isfile(full):
            full = os.path.join(STATIC_DIR, "index.html")
        with open(full, "rb") as f:
            data = f.read()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        self._send_bytes(data, ctype, headers={"Cache-Control": "no-cache"})

    # -- api router -------------------------------------------------------- #
    def _handle_api(self, method, path, query):
        conn = DB()
        try:
            user = user_for_token(conn, self._cookies().get("mdy_session"))

            if path == "/api/config" and method == "GET":
                has_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0
                return self._send_json({"mode": "cloud" if CLOUD else "local",
                                        "setup_needed": not has_users})
            if path == "/api/login" and method == "POST":
                return self._login(conn)
            if path == "/api/logout" and method == "POST":
                return self._logout(conn)
            if path == "/api/me" and method == "GET":
                return self._send_json({"user": user})

            if not user:
                raise ApiError(401, "Not authenticated")

            if path == "/api/password" and method == "POST":
                return self._change_password(conn, user)

            if path == "/api/technicians" and method == "GET":
                rows = conn.execute("SELECT * FROM technicians ORDER BY active DESC, nama").fetchall()
                return self._send_json({"technicians": [dict(r) for r in rows]})
            if path == "/api/technicians" and method == "POST":
                self._require_admin(user)
                return self._create_technician(conn)
            m = re.match(r"^/api/technicians/(\d+)$", path)
            if m and method == "DELETE":
                self._require_admin(user)
                return self._delete_technician(conn, int(m.group(1)))

            if path == "/api/intakes" and method == "GET":
                return self._list_intakes(conn, query)
            if path == "/api/intakes" and method == "POST":
                self._require_admin(user)
                return self._create_intake(conn)
            m = re.match(r"^/api/intakes/(\d+)$", path)
            if m and method == "GET":
                return self._get_intake(conn, int(m.group(1)))
            if m and method == "PATCH":
                self._require_admin(user)
                return self._update_intake(conn, int(m.group(1)))
            if m and method == "DELETE":
                self._require_admin(user)
                return self._delete_intake(conn, int(m.group(1)))

            if path == "/api/uploads/sign" and method == "POST":
                self._require_admin(user)
                return self._sign_upload()
            m = re.match(r"^/api/blob/([0-9a-f]{32}\.(?:jpg|png|pdf))$", path)
            if m and method == "PUT" and not CLOUD:
                self._require_admin(user)
                return self._put_local_blob(m.group(1))
            if path == "/api/uploads" and method == "POST":
                self._require_admin(user)
                return self._create_upload(conn, user)
            m = re.match(r"^/api/uploads/(\d+)$", path)
            if m and method == "DELETE":
                self._require_admin(user)
                return self._delete_upload(conn, int(m.group(1)))

            m = re.match(r"^/api/files/(\d+)$", path)
            if m and method == "GET":
                return self._serve_file(conn, int(m.group(1)), query)

            if path == "/api/stats" and method == "GET":
                return self._stats(conn)
            if path == "/api/export" and method == "GET":
                return self._export(conn)

            raise ApiError(404, "Unknown endpoint")
        finally:
            conn.close()

    def _require_admin(self, user):
        if user.get("role") != "admin":
            raise ApiError(403, "Admin access required for this action")

    # -- auth -------------------------------------------------------------- #
    def _login(self, conn):
        data = self._read_json()
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                raise ApiError(503, "Belum ada akun. Set ADMIN_PASSWORD di Vercel lalu redeploy.")
            raise ApiError(401, "Username atau password salah")
        calc, _ = hash_password(password, row["salt"])
        if not secrets.compare_digest(calc, row["password_hash"]):
            raise ApiError(401, "Username atau password salah")
        token = secrets.token_hex(24)
        conn.execute("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)",
                     (token, row["id"], now_iso()))
        conn.commit()
        cookie = "mdy_session=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000" % token
        if self._is_https():
            cookie += "; Secure"
        self._send_json({"user": {"id": row["id"], "username": row["username"], "role": row["role"]}},
                        extra_headers={"Set-Cookie": cookie})

    def _logout(self, conn):
        token = self._cookies().get("mdy_session")
        if token:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
        self._send_json({"ok": True}, extra_headers={"Set-Cookie": "mdy_session=; Path=/; Max-Age=0"})

    def _change_password(self, conn, user):
        d = self._read_json()
        old, new = d.get("old") or "", d.get("new") or ""
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        calc, _ = hash_password(old, row["salt"])
        if not secrets.compare_digest(calc, row["password_hash"]):
            raise ApiError(400, "Password lama salah")
        if len(new) < 6:
            raise ApiError(400, "Password baru minimal 6 karakter")
        ph, salt = hash_password(new)
        conn.execute("UPDATE users SET password_hash=?, salt=? WHERE id=?", (ph, salt, user["id"]))
        # sign out other devices, keep this one
        conn.execute("DELETE FROM sessions WHERE user_id=? AND token<>?",
                     (user["id"], self._cookies().get("mdy_session", "")))
        conn.commit()
        self._send_json({"ok": True})

    # -- technicians ------------------------------------------------------- #
    def _create_technician(self, conn):
        d = self._read_json()
        nama = (d.get("nama") or "").strip()
        if not nama:
            raise ApiError(400, "Nama teknisi wajib diisi")
        cur = conn.execute("INSERT INTO technicians(nama,kontak,active,created_at) VALUES(?,?,1,?)",
                           (nama, (d.get("kontak") or "").strip(), now_iso()))
        conn.commit()
        row = conn.execute("SELECT * FROM technicians WHERE id=?", (cur.lastrowid,)).fetchone()
        self._send_json({"technician": dict(row)}, status=201)

    def _delete_technician(self, conn, tid):
        used = conn.execute(
            """SELECT (SELECT COUNT(*) FROM intakes WHERE assigned_technician_id=?)
                    + (SELECT COUNT(*) FROM uploads WHERE technician_id=?)""", (tid, tid)).fetchone()[0]
        if used:
            conn.execute("UPDATE technicians SET active=0 WHERE id=?", (tid,))
        else:
            conn.execute("DELETE FROM technicians WHERE id=?", (tid,))
        conn.commit()
        self._send_json({"ok": True})

    # -- intakes ----------------------------------------------------------- #
    def _summary(self, conn, r):
        tech = None
        if r["assigned_technician_id"]:
            t = conn.execute("SELECT nama FROM technicians WHERE id=?",
                             (r["assigned_technician_id"],)).fetchone()
            tech = t["nama"] if t else None
        return {k: r[k] for k in ("id", "code", "tanggal_masuk", "nama", "telepon", "nomor_plat",
                                  "merk", "tipe", "status", "assigned_technician_id", "est_cost")} \
            | {"technician": tech}

    INTAKE_SELECT = """SELECT i.*, c.nama, c.telepon, v.nomor_plat, v.merk, v.tipe
        FROM intakes i JOIN customers c ON c.id = i.customer_id
        JOIN vehicles v ON v.id = i.vehicle_id"""

    def _list_intakes(self, conn, query):
        q = (query.get("q", [""])[0] or "").strip().lower()
        status = query.get("status", [""])[0]
        tech = query.get("technician", [""])[0]
        date_from = query.get("from", [""])[0]
        date_to = query.get("to", [""])[0]
        sql, params = self.INTAKE_SELECT + " WHERE 1=1", []
        if q:
            cols = ("c.nama", "v.nomor_plat", "v.merk", "v.tipe", "i.code")
            sql += " AND (" + " OR ".join("LOWER(%s) LIKE ?" % c for c in cols) + ")"
            params += ["%" + q + "%"] * len(cols)
        if status in STATUSES:
            sql += " AND i.status = ?"
            params.append(status)
        if tech.isdigit():
            sql += " AND i.assigned_technician_id = ?"
            params.append(int(tech))
        if date_from:
            sql += " AND i.tanggal_masuk >= ?"
            params.append(date_from)
        if date_to:
            sql += " AND i.tanggal_masuk <= ?"
            params.append(date_to)
        sql += " ORDER BY i.tanggal_masuk DESC, i.id DESC"
        rows = conn.execute(sql, params).fetchall()
        self._send_json({"intakes": [self._summary(conn, r) for r in rows]})

    def _create_intake(self, conn):
        d = self._read_json()

        def req(field, label):
            val = str(d.get(field) or "").strip()
            if not val:
                raise ApiError(400, "%s wajib diisi" % label)
            return val

        nama = req("nama", "Nama customer")
        telepon = req("telepon", "Nomor telepon")
        nomor_plat = req("nomor_plat", "Nomor plat")
        merk = req("merk", "Merk & tipe mobil")
        km = d.get("km_masuk")
        if km is None or str(km).strip() == "":
            raise ApiError(400, "Kilometer masuk wajib diisi")
        try:
            km = int(float(km))
        except Exception:
            raise ApiError(400, "Kilometer masuk harus angka")
        tanggal = str(d.get("tanggal_masuk") or dt.date.today().isoformat()).strip()
        try:
            est_cost = int(float(d["est_cost"])) if str(d.get("est_cost") or "").strip() else None
        except Exception:
            est_cost = None
        tech_id = d.get("assigned_technician_id")
        tech_id = int(tech_id) if str(tech_id or "").strip().isdigit() else None
        clean = lambda k: str(d.get(k) or "").strip()

        # The whole intake is one transaction; on a rare ID clash, roll back and retry.
        for attempt in range(3):
            try:
                ts = now_iso()
                customer_id = conn.execute(
                    "INSERT INTO customers(nama,telepon,alamat,email,created_at) VALUES(?,?,?,?,?)",
                    (nama, telepon, clean("alamat"), clean("email"), ts)).lastrowid
                vehicle_id = conn.execute(
                    """INSERT INTO vehicles(customer_id,nomor_plat,merk,tipe,km_masuk,tahun,warna,created_at)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (customer_id, nomor_plat.upper(), merk, clean("tipe"), km,
                     clean("tahun"), clean("warna"), ts)).lastrowid
                code = generate_code(conn, tanggal)
                iid = conn.execute(
                    """INSERT INTO intakes(
                        code,vehicle_id,customer_id,tanggal_masuk,jam_masuk,
                        ext_cat,ext_kaca,ext_lampu,ext_ban,ext_notes,
                        int_dashboard,int_kursi,int_karpet,int_ac,int_sound,int_notes,
                        work_scope,assigned_technician_id,est_time,est_cost,status,created_at,updated_at)
                       VALUES(?,?,?,?,?, ?,?,?,?,?, ?,?,?,?,?,?, ?,?,?,?,?,?,?)""",
                    (code, vehicle_id, customer_id, tanggal, clean("jam_masuk"),
                     d.get("ext_cat"), d.get("ext_kaca"), d.get("ext_lampu"), d.get("ext_ban"), d.get("ext_notes"),
                     d.get("int_dashboard"), d.get("int_kursi"), d.get("int_karpet"), d.get("int_ac"),
                     d.get("int_sound"), d.get("int_notes"),
                     clean("work_scope"), tech_id, clean("est_time"), est_cost, "pending_sign", ts, ts)
                ).lastrowid
                conn.commit()
                return self._send_json({"id": iid, "code": code}, status=201)
            except IntegrityError:
                conn.rollback()
                if attempt == 2:
                    raise ApiError(409, "Gagal membuat ID intake (banyak input bersamaan). Coba simpan lagi.")

    def _get_intake(self, conn, iid):
        r = conn.execute(
            """SELECT i.*, c.nama, c.telepon, c.alamat, c.email,
                      v.nomor_plat, v.merk, v.tipe, v.km_masuk, v.tahun, v.warna
               FROM intakes i JOIN customers c ON c.id=i.customer_id
               JOIN vehicles v ON v.id=i.vehicle_id WHERE i.id=?""", (iid,)).fetchone()
        if not r:
            raise ApiError(404, "Data tidak ditemukan")
        intake = dict(r)
        intake["technician"] = None
        if r["assigned_technician_id"]:
            t = conn.execute("SELECT nama FROM technicians WHERE id=?",
                             (r["assigned_technician_id"],)).fetchone()
            intake["technician"] = t["nama"] if t else None
        ups = conn.execute(
            """SELECT u.*, t.nama AS technician_nama FROM uploads u
               LEFT JOIN technicians t ON t.id=u.technician_id
               WHERE u.intake_id=? ORDER BY u.uploaded_at ASC, u.id ASC""", (iid,)).fetchall()
        intake["uploads"] = [dict(u) for u in ups]
        intake["signed"] = any(u["file_type"] == "inspection_report" for u in ups)
        self._send_json({"intake": intake})

    def _update_intake(self, conn, iid):
        d = self._read_json()
        row = conn.execute("SELECT * FROM intakes WHERE id=?", (iid,)).fetchone()
        if not row:
            raise ApiError(404, "Data tidak ditemukan")

        def to_int(v):
            s = str(v if v is not None else "").strip()
            if not s or s == "None":
                return None
            try:
                return int(float(s))
            except ValueError:
                raise ApiError(400, "Nilai angka tidak valid: %s" % s)

        intake_fields = {"tanggal_masuk", "jam_masuk", "ext_cat", "ext_kaca", "ext_lampu", "ext_ban",
                         "ext_notes", "int_dashboard", "int_kursi", "int_karpet", "int_ac", "int_sound",
                         "int_notes", "work_scope", "est_time", "est_cost", "status", "completion_date",
                         "assigned_technician_id"}
        cust_fields = {"nama", "telepon", "alamat", "email"}
        veh_fields = {"nomor_plat", "merk", "tipe", "km_masuk", "tahun", "warna"}
        sets, cset, vset = {}, {}, {}
        for k, v in d.items():
            if k in intake_fields:
                if k == "status" and v not in STATUSES:
                    raise ApiError(400, "Status tidak valid")
                if k in ("est_cost", "assigned_technician_id"):
                    v = to_int(v)
                if k == "completion_date" and not v:
                    v = None
                sets[k] = v
            elif k in cust_fields:
                cset[k] = v
            elif k in veh_fields:
                vset[k] = to_int(v) if k == "km_masuk" else (str(v).upper() if k == "nomor_plat" else v)

        def apply(table, fields, key):
            if fields:
                conn.execute("UPDATE %s SET %s WHERE id=?" % (table, ",".join("%s=?" % k for k in fields)),
                             list(fields.values()) + [key])

        if sets:
            sets["updated_at"] = now_iso()
        apply("intakes", sets, iid)
        apply("customers", cset, row["customer_id"])
        apply("vehicles", vset, row["vehicle_id"])
        conn.commit()
        self._send_json({"ok": True})

    def _delete_intake(self, conn, iid):
        ups = conn.execute("SELECT stored_name FROM uploads WHERE intake_id=?", (iid,)).fetchall()
        conn.execute("DELETE FROM intakes WHERE id=?", (iid,))
        conn.commit()
        for u in ups:
            blob_delete(u["stored_name"])
        self._send_json({"ok": True})

    # -- uploads: 1) sign  2) browser PUTs bytes  3) register ------------- #
    def _sign_upload(self):
        d = self._read_json()
        mime = d.get("mime")
        if mime not in ALLOWED_MIME:
            raise ApiError(400, "Format tidak didukung. Gunakan JPG, PNG, atau PDF.")
        try:
            size = int(d.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if size > MAX_FILE_BYTES:
            raise ApiError(413, "File melebihi 10MB")
        stored = uuid.uuid4().hex + ALLOWED_MIME[mime]
        self._send_json({"path": stored, "upload_url": blob_upload_target(stored)})

    def _put_local_blob(self, stored):
        raw = self._read_raw(MAX_FILE_BYTES)
        if not raw:
            raise ApiError(400, "File kosong")
        with open(os.path.join(UPLOAD_DIR, stored), "wb") as f:
            f.write(raw)
        self._send_json({"ok": True})

    def _create_upload(self, conn, user):
        d = self._read_json()
        intake_id = d.get("intake_id")
        intake = conn.execute("SELECT status FROM intakes WHERE id=?", (intake_id,)).fetchone()
        if not intake:
            raise ApiError(404, "Intake tidak ditemukan")
        file_type = d.get("file_type")
        if file_type not in FILE_TYPES:
            raise ApiError(400, "Tipe file tidak valid")
        mime = d.get("mime")
        stored = str(d.get("path") or "")
        if mime not in ALLOWED_MIME or not STORED_NAME_RE.match(stored) or not stored.endswith(ALLOWED_MIME[mime]):
            raise ApiError(400, "Data file tidak valid")
        if not blob_exists(stored):
            raise ApiError(400, "File belum terupload, coba lagi")
        tech_id = d.get("technician_id")
        tech_id = int(tech_id) if str(tech_id or "").strip().isdigit() else None
        try:
            size = int(d.get("size") or 0)
        except (TypeError, ValueError):
            size = 0

        cur = conn.execute(
            """INSERT INTO uploads(intake_id,file_type,file_name,stored_name,mime,size,
                                   caption,progress_date,technician_id,uploaded_by,uploaded_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (intake_id, file_type, str(d.get("file_name") or "file")[:200], stored, mime, size,
             d.get("caption"), d.get("progress_date") or None, tech_id, user["username"], now_iso()))

        new_status = None
        if file_type == "inspection_report" and intake["status"] == "pending_sign":
            new_status = "in_progress"
        elif file_type == "invoice":
            new_status = "completed"
        if new_status == "completed":
            conn.execute("UPDATE intakes SET status=?, updated_at=?, completion_date=? WHERE id=?",
                         (new_status, now_iso(), dt.date.today().isoformat(), intake_id))
        elif new_status:
            conn.execute("UPDATE intakes SET status=?, updated_at=? WHERE id=?",
                         (new_status, now_iso(), intake_id))
        conn.commit()
        row = conn.execute(
            """SELECT u.*, t.nama AS technician_nama FROM uploads u
               LEFT JOIN technicians t ON t.id=u.technician_id WHERE u.id=?""", (cur.lastrowid,)).fetchone()
        self._send_json({"upload": dict(row), "status": new_status}, status=201)

    def _delete_upload(self, conn, uid):
        row = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
        if not row:
            raise ApiError(404, "File tidak ditemukan")
        conn.execute("DELETE FROM uploads WHERE id=?", (uid,))
        conn.commit()
        blob_delete(row["stored_name"])
        self._send_json({"ok": True})

    def _serve_file(self, conn, uid, query):
        row = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
        if not row:
            raise ApiError(404, "File tidak ditemukan")
        download = bool(query.get("download", [""])[0])
        if CLOUD:
            return self._redirect(blob_read_url(row["stored_name"], row["file_name"] if download else None))
        full = os.path.join(UPLOAD_DIR, row["stored_name"])
        if not os.path.isfile(full):
            raise ApiError(404, "File hilang dari penyimpanan")
        with open(full, "rb") as f:
            data = f.read()
        headers = {"Cache-Control": "private, max-age=3600"}
        if download:
            headers["Content-Disposition"] = 'attachment; filename="%s"' % row["file_name"].replace('"', "")
        self._send_bytes(data, row["mime"] or "application/octet-stream", headers=headers)

    # -- stats / export ---------------------------------------------------- #
    def _stats(self, conn):
        today = dt.date.today().isoformat()
        by_status = {s: 0 for s in STATUSES}
        for r in conn.execute("SELECT status, COUNT(*) AS c FROM intakes GROUP BY status"):
            by_status[r["status"]] = r["c"]
        recent = conn.execute(self.INTAKE_SELECT + " ORDER BY i.created_at DESC, i.id DESC LIMIT 8").fetchall()
        todays = conn.execute(self.INTAKE_SELECT + " WHERE i.tanggal_masuk=? ORDER BY i.id DESC",
                              (today,)).fetchall()
        self._send_json({
            "total": sum(by_status.values()),
            "today": len(todays),
            "by_status": by_status,
            "pending_sign": by_status["pending_sign"],
            "recent": [self._summary(conn, r) for r in recent],
            "today_intakes": [self._summary(conn, r) for r in todays],
        })

    def _export(self, conn):
        out = {t: [dict(r) for r in conn.execute("SELECT * FROM %s" % t).fetchall()]
               for t in ("customers", "vehicles", "intakes", "uploads", "technicians")}
        out["exported_at"] = now_iso()
        body = json.dumps(out, indent=2, default=str).encode("utf-8")
        fname = "modistry-backup-%s.json" % dt.date.today().isoformat()
        self._send_bytes(body, "application/json",
                         headers={"Content-Disposition": 'attachment; filename="%s"' % fname})


# --------------------------------------------------------------------------- #
# Boot (local mode)
# --------------------------------------------------------------------------- #
def local_ip():
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def main():
    init_db()
    if CLOUD:
        ensure_bucket()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print("=" * 60)
    print("  ModistryIDN Workshop Management System  (%s mode)" % ("cloud" if CLOUD else "local"))
    print("=" * 60)
    print("  On this computer : http://localhost:%d" % PORT)
    print("  On staff phones  : http://%s:%d   (same Wi-Fi)" % (local_ip(), PORT))
    print("  Stop the server  : press Ctrl+C")
    print("=" * 60, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
        httpd.shutdown()


if __name__ == "__main__":
    main()
