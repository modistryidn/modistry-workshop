#!/usr/bin/env python3
"""
ModistryIDN Workshop Management System — Backend
================================================
Pure Python standard library (no pip install needed).

Run:        python3 server.py
Then open:  http://localhost:8000
On phones:  http://<this-computer-LAN-IP>:8000   (same Wi-Fi)

Data lives in:
  - modistry.db         (SQLite database, shared by all devices)
  - uploads/            (photos & PDFs on disk)

Back up the workshop by copying those two next to this file.
"""

import os
import re
import io
import json
import time
import uuid
import base64
import hashlib
import sqlite3
import secrets
import mimetypes
import datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
HOST = "0.0.0.0"           # bind all interfaces so phones on the LAN can reach it
PORT = int(os.environ.get("PORT", "8000"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
DB_PATH = os.path.join(BASE_DIR, "modistry.db")

MAX_FILE_BYTES = 10 * 1024 * 1024            # 10 MB per file
MAX_BODY_BYTES = 16 * 1024 * 1024            # request body guard (base64 inflates ~33%)
ALLOWED_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "application/pdf": ".pdf",
}
STATUSES = ("pending_sign", "in_progress", "completed")

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)


# --------------------------------------------------------------------------- #
# Database
# --------------------------------------------------------------------------- #
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")


def hash_password(password, salt=None):
    if salt is None:
        salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000)
    return h.hex(), salt


def init_db():
    conn = db()
    c = conn.cursor()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'admin',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS technicians (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nama TEXT NOT NULL,
            kontak TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nama TEXT NOT NULL,
            telepon TEXT NOT NULL,
            alamat TEXT,
            email TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS vehicles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            nomor_plat TEXT NOT NULL,
            merk TEXT,
            tipe TEXT,
            km_masuk INTEGER,
            tahun TEXT,
            warna TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS intakes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            vehicle_id INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
            customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            tanggal_masuk TEXT NOT NULL,
            jam_masuk TEXT,
            ext_cat TEXT, ext_kaca TEXT, ext_lampu TEXT, ext_ban TEXT, ext_notes TEXT,
            int_dashboard TEXT, int_kursi TEXT, int_karpet TEXT, int_ac TEXT, int_sound TEXT, int_notes TEXT,
            work_scope TEXT,
            assigned_technician_id INTEGER REFERENCES technicians(id),
            est_time TEXT,
            est_cost INTEGER,
            status TEXT NOT NULL DEFAULT 'pending_sign',
            completion_date TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            intake_id INTEGER NOT NULL REFERENCES intakes(id) ON DELETE CASCADE,
            file_type TEXT NOT NULL,
            file_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            mime TEXT,
            size INTEGER,
            caption TEXT,
            progress_date TEXT,
            technician_id INTEGER REFERENCES technicians(id),
            uploaded_by TEXT,
            uploaded_at TEXT NOT NULL
        );
        """
    )
    conn.commit()

    # Seed default users
    if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        ph, salt = hash_password("modistry")
        c.execute(
            "INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
            ("admin", ph, salt, "admin", now_iso()),
        )
        ph2, salt2 = hash_password("viewer")
        c.execute(
            "INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
            ("viewer", ph2, salt2, "viewer", now_iso()),
        )

    # Seed a few technicians so the dropdown isn't empty
    if c.execute("SELECT COUNT(*) FROM technicians").fetchone()[0] == 0:
        for nama in ("Andi", "Bagas", "Dimas"):
            c.execute(
                "INSERT INTO technicians(nama,kontak,active,created_at) VALUES(?,?,1,?)",
                (nama, "", now_iso()),
            )

    conn.commit()
    conn.close()


# --------------------------------------------------------------------------- #
# Auth helpers
# --------------------------------------------------------------------------- #
def user_for_token(conn, token):
    if not token:
        return None
    row = conn.execute(
        """SELECT u.id, u.username, u.role FROM sessions s
           JOIN users u ON u.id = s.user_id WHERE s.token = ?""",
        (token,),
    ).fetchone()
    return dict(row) if row else None


def generate_code(conn, tanggal_masuk):
    """Generate MDY-YYMMDD-NNN, sequential per intake date. Atomically find next number."""
    try:
        d = dt.date.fromisoformat(tanggal_masuk)
    except Exception:
        d = dt.date.today()
    prefix = "MDY-" + d.strftime("%y%m%d") + "-"
    # Find next sequence number. Use max(code) to handle gaps from deletes.
    row = conn.execute(
        """SELECT MAX(CAST(SUBSTR(code, -3) AS INTEGER)) FROM intakes
           WHERE code LIKE ?""",
        (prefix + "%",),
    ).fetchone()
    next_num = (row[0] or 0) + 1
    return f"{prefix}{next_num:03d}"


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
class ApiError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    server_version = "ModistryWorkshop/1.0"

    # -- low-level helpers ------------------------------------------------- #
    def log_message(self, fmt, *args):  # quieter logs
        pass

    def _cookies(self):
        raw = self.headers.get("Cookie", "")
        out = {}
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                out[k] = v
        return out

    def _current_user(self, conn):
        return user_for_token(conn, self._cookies().get("mdy_session"))

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "Request too large")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "Invalid JSON body")

    def _send_json(self, obj, status=200, extra_headers=None):
        body = json.dumps(obj, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data, content_type, status=200, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    # -- dispatch ---------------------------------------------------------- #
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path.startswith("/api/"):
                self._handle_api(method, path, query)
            elif method == "GET":
                self._serve_static(path)
            else:
                raise ApiError(404, "Not found")
        except ApiError as e:
            self._send_json({"error": e.message}, status=e.status)
        except BrokenPipeError:
            pass
        except Exception as e:  # never crash the server on one bad request
            self._send_json({"error": "Server error: %s" % e}, status=500)

    # -- static ------------------------------------------------------------ #
    def _serve_static(self, path):
        if path == "/" or path == "":
            path = "/index.html"
        # prevent path traversal
        safe = os.path.normpath(path).lstrip("/")
        full = os.path.join(STATIC_DIR, safe)
        if not full.startswith(STATIC_DIR) or not os.path.isfile(full):
            # SPA fallback
            full = os.path.join(STATIC_DIR, "index.html")
            if not os.path.isfile(full):
                raise ApiError(404, "Not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            data = f.read()
        self._send_bytes(data, ctype, headers={"Cache-Control": "no-cache"})

    # -- api router -------------------------------------------------------- #
    def _handle_api(self, method, path, query):
        conn = db()
        try:
            user = self._current_user(conn)

            # ---- auth endpoints (no login required) ---- #
            if path == "/api/login" and method == "POST":
                return self._login(conn)
            if path == "/api/logout" and method == "POST":
                return self._logout(conn)
            if path == "/api/me" and method == "GET":
                return self._send_json({"user": user})

            # Everything below requires a logged-in user
            if not user:
                raise ApiError(401, "Not authenticated")

            # ---- technicians ---- #
            if path == "/api/technicians" and method == "GET":
                rows = conn.execute(
                    "SELECT * FROM technicians ORDER BY active DESC, nama"
                ).fetchall()
                return self._send_json({"technicians": [dict(r) for r in rows]})
            if path == "/api/technicians" and method == "POST":
                self._require_admin(user)
                return self._create_technician(conn)
            m = re.match(r"^/api/technicians/(\d+)$", path)
            if m and method == "DELETE":
                self._require_admin(user)
                return self._delete_technician(conn, int(m.group(1)))

            # ---- intakes ---- #
            if path == "/api/intakes" and method == "GET":
                return self._list_intakes(conn, query)
            if path == "/api/intakes" and method == "POST":
                self._require_admin(user)
                return self._create_intake(conn, user)
            m = re.match(r"^/api/intakes/(\d+)$", path)
            if m and method == "GET":
                return self._get_intake(conn, int(m.group(1)))
            if m and method == "PATCH":
                self._require_admin(user)
                return self._update_intake(conn, int(m.group(1)))
            if m and method == "DELETE":
                self._require_admin(user)
                return self._delete_intake(conn, int(m.group(1)))

            # ---- uploads ---- #
            if path == "/api/uploads" and method == "POST":
                self._require_admin(user)
                return self._create_upload(conn, user)
            m = re.match(r"^/api/uploads/(\d+)$", path)
            if m and method == "DELETE":
                self._require_admin(user)
                return self._delete_upload(conn, int(m.group(1)))

            # ---- file serving ---- #
            m = re.match(r"^/api/files/(\d+)$", path)
            if m and method == "GET":
                return self._serve_file(conn, int(m.group(1)), query)

            # ---- stats / export ---- #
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
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        if not row:
            raise ApiError(401, "Username atau password salah")
        calc, _ = hash_password(password, row["salt"])
        if not secrets.compare_digest(calc, row["password_hash"]):
            raise ApiError(401, "Username atau password salah")
        token = secrets.token_hex(24)
        conn.execute(
            "INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)",
            (token, row["id"], now_iso()),
        )
        conn.commit()
        cookie = "mdy_session=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000" % token
        self._send_json(
            {"user": {"id": row["id"], "username": row["username"], "role": row["role"]}},
            extra_headers={"Set-Cookie": cookie},
        )

    def _logout(self, conn):
        token = self._cookies().get("mdy_session")
        if token:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
        self._send_json(
            {"ok": True},
            extra_headers={"Set-Cookie": "mdy_session=; Path=/; Max-Age=0"},
        )

    # -- technicians ------------------------------------------------------- #
    def _create_technician(self, conn):
        d = self._read_json()
        nama = (d.get("nama") or "").strip()
        if not nama:
            raise ApiError(400, "Nama teknisi wajib diisi")
        cur = conn.execute(
            "INSERT INTO technicians(nama,kontak,active,created_at) VALUES(?,?,1,?)",
            (nama, (d.get("kontak") or "").strip(), now_iso()),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM technicians WHERE id=?", (cur.lastrowid,)
        ).fetchone()
        self._send_json({"technician": dict(row)}, status=201)

    def _delete_technician(self, conn, tid):
        # Soft-deactivate if referenced, else hard delete
        used = conn.execute(
            "SELECT COUNT(*) FROM intakes WHERE assigned_technician_id=?", (tid,)
        ).fetchone()[0]
        if used:
            conn.execute("UPDATE technicians SET active=0 WHERE id=?", (tid,))
        else:
            conn.execute("DELETE FROM technicians WHERE id=?", (tid,))
        conn.commit()
        self._send_json({"ok": True})

    # -- intakes ----------------------------------------------------------- #
    def _intake_row_to_summary(self, conn, r):
        tech = None
        if r["assigned_technician_id"]:
            t = conn.execute(
                "SELECT nama FROM technicians WHERE id=?", (r["assigned_technician_id"],)
            ).fetchone()
            tech = t["nama"] if t else None
        return {
            "id": r["id"],
            "code": r["code"],
            "tanggal_masuk": r["tanggal_masuk"],
            "nama": r["nama"],
            "telepon": r["telepon"],
            "nomor_plat": r["nomor_plat"],
            "merk": r["merk"],
            "tipe": r["tipe"],
            "status": r["status"],
            "technician": tech,
            "assigned_technician_id": r["assigned_technician_id"],
            "est_cost": r["est_cost"],
        }

    def _list_intakes(self, conn, query):
        q = (query.get("q", [""])[0] or "").strip()
        status = query.get("status", [""])[0]
        tech = query.get("technician", [""])[0]
        date_from = query.get("from", [""])[0]
        date_to = query.get("to", [""])[0]

        sql = """
            SELECT i.*, c.nama, c.telepon, v.nomor_plat, v.merk, v.tipe
            FROM intakes i
            JOIN customers c ON c.id = i.customer_id
            JOIN vehicles v ON v.id = i.vehicle_id
            WHERE 1=1
        """
        params = []
        if q:
            sql += " AND (c.nama LIKE ? OR v.nomor_plat LIKE ? OR v.merk LIKE ? OR v.tipe LIKE ? OR i.code LIKE ?)"
            like = "%" + q + "%"
            params += [like, like, like, like, like]
        if status in STATUSES:
            sql += " AND i.status = ?"
            params.append(status)
        if tech:
            sql += " AND i.assigned_technician_id = ?"
            params.append(tech)
        if date_from:
            sql += " AND i.tanggal_masuk >= ?"
            params.append(date_from)
        if date_to:
            sql += " AND i.tanggal_masuk <= ?"
            params.append(date_to)
        sql += " ORDER BY i.tanggal_masuk DESC, i.id DESC"

        rows = conn.execute(sql, params).fetchall()
        items = [self._intake_row_to_summary(conn, r) for r in rows]
        self._send_json({"intakes": items})

    def _create_intake(self, conn, user):
        d = self._read_json()

        # Required validation
        def req(field, label):
            val = (str(d.get(field) or "")).strip()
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

        tanggal = (d.get("tanggal_masuk") or dt.date.today().isoformat()).strip()

        est_cost = d.get("est_cost")
        try:
            est_cost = int(float(est_cost)) if str(est_cost or "").strip() != "" else None
        except Exception:
            est_cost = None

        cust = conn.execute(
            "INSERT INTO customers(nama,telepon,alamat,email,created_at) VALUES(?,?,?,?,?)",
            (nama, telepon, (d.get("alamat") or "").strip(),
             (d.get("email") or "").strip(), now_iso()),
        )
        customer_id = cust.lastrowid

        veh = conn.execute(
            """INSERT INTO vehicles(customer_id,nomor_plat,merk,tipe,km_masuk,tahun,warna,created_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (customer_id, nomor_plat.upper(), merk, (d.get("tipe") or "").strip(),
             km, (d.get("tahun") or "").strip(), (d.get("warna") or "").strip(), now_iso()),
        )
        vehicle_id = veh.lastrowid

        tech_id = d.get("assigned_technician_id")
        tech_id = int(tech_id) if str(tech_id or "").strip() not in ("", "None") else None

        ts = now_iso()
        # Retry up to 3 times in case of rare code collision under concurrent requests.
        for attempt in range(3):
            code = generate_code(conn, tanggal)
            try:
                cur = conn.execute(
                    """INSERT INTO intakes(
                        code,vehicle_id,customer_id,tanggal_masuk,jam_masuk,
                        ext_cat,ext_kaca,ext_lampu,ext_ban,ext_notes,
                        int_dashboard,int_kursi,int_karpet,int_ac,int_sound,int_notes,
                        work_scope,assigned_technician_id,est_time,est_cost,status,created_at,updated_at)
                       VALUES(?,?,?,?,?, ?,?,?,?,?, ?,?,?,?,?,?, ?,?,?,?,?,?,?)""",
                    (code, vehicle_id, customer_id, tanggal, (d.get("jam_masuk") or "").strip(),
                     d.get("ext_cat"), d.get("ext_kaca"), d.get("ext_lampu"), d.get("ext_ban"), d.get("ext_notes"),
                     d.get("int_dashboard"), d.get("int_kursi"), d.get("int_karpet"), d.get("int_ac"), d.get("int_sound"), d.get("int_notes"),
                     (d.get("work_scope") or "").strip(), tech_id, (d.get("est_time") or "").strip(),
                     est_cost, "pending_sign", ts, ts),
                )
                conn.commit()
                self._send_json({"id": cur.lastrowid, "code": code}, status=201)
                return
            except sqlite3.IntegrityError:
                if attempt == 2:
                    raise ApiError(500, "Gagal membuat intake (terlalu banyak request simultan, coba lagi)")
                # Silently retry with new code number

    def _get_intake(self, conn, iid):
        r = conn.execute(
            """SELECT i.*, c.nama, c.telepon, c.alamat, c.email,
                      v.nomor_plat, v.merk, v.tipe, v.km_masuk, v.tahun, v.warna
               FROM intakes i
               JOIN customers c ON c.id=i.customer_id
               JOIN vehicles v ON v.id=i.vehicle_id
               WHERE i.id=?""",
            (iid,),
        ).fetchone()
        if not r:
            raise ApiError(404, "Data tidak ditemukan")
        intake = dict(r)
        if r["assigned_technician_id"]:
            t = conn.execute(
                "SELECT nama FROM technicians WHERE id=?", (r["assigned_technician_id"],)
            ).fetchone()
            intake["technician"] = t["nama"] if t else None
        else:
            intake["technician"] = None

        ups = conn.execute(
            """SELECT u.*, t.nama AS technician_nama
               FROM uploads u LEFT JOIN technicians t ON t.id=u.technician_id
               WHERE u.intake_id=? ORDER BY u.uploaded_at ASC, u.id ASC""",
            (iid,),
        ).fetchall()
        intake["uploads"] = [dict(u) for u in ups]
        intake["signed"] = any(u["file_type"] == "inspection_report" for u in ups)
        self._send_json({"intake": intake})

    def _update_intake(self, conn, iid):
        d = self._read_json()
        row = conn.execute("SELECT * FROM intakes WHERE id=?", (iid,)).fetchone()
        if not row:
            raise ApiError(404, "Data tidak ditemukan")

        intake_fields = {
            "tanggal_masuk", "jam_masuk", "ext_cat", "ext_kaca", "ext_lampu", "ext_ban",
            "ext_notes", "int_dashboard", "int_kursi", "int_karpet", "int_ac", "int_sound",
            "int_notes", "work_scope", "est_time", "est_cost", "status", "completion_date",
            "assigned_technician_id",
        }
        sets, params = [], []
        for k, v in d.items():
            if k in intake_fields:
                if k == "status" and v not in STATUSES:
                    raise ApiError(400, "Status tidak valid")
                if k in ("est_cost", "assigned_technician_id"):
                    v = int(v) if str(v or "").strip() not in ("", "None") else None
                sets.append("%s=?" % k)
                params.append(v)
        # Customer / vehicle edit
        cust_fields = {"nama", "telepon", "alamat", "email"}
        veh_fields = {"nomor_plat", "merk", "tipe", "km_masuk", "tahun", "warna"}
        csets, cparams, vsets, vparams = [], [], [], []
        for k, v in d.items():
            if k in cust_fields:
                csets.append("%s=?" % k)
                cparams.append(v)
            if k in veh_fields:
                vsets.append("%s=?" % k)
                vparams.append(int(v) if k == "km_masuk" and str(v or "").strip() != "" else v)

        if sets:
            sets.append("updated_at=?")
            params.append(now_iso())
            params.append(iid)
            conn.execute("UPDATE intakes SET %s WHERE id=?" % ",".join(sets), params)
        if csets:
            cparams.append(row["customer_id"])
            conn.execute("UPDATE customers SET %s WHERE id=?" % ",".join(csets), cparams)
        if vsets:
            vparams.append(row["vehicle_id"])
            conn.execute("UPDATE vehicles SET %s WHERE id=?" % ",".join(vsets), vparams)
        conn.commit()
        self._send_json({"ok": True})

    def _delete_intake(self, conn, iid):
        ups = conn.execute(
            "SELECT stored_name FROM uploads WHERE intake_id=?", (iid,)
        ).fetchall()
        conn.execute("DELETE FROM intakes WHERE id=?", (iid,))
        conn.commit()
        for u in ups:
            self._safe_unlink(u["stored_name"])
        self._send_json({"ok": True})

    # -- uploads ----------------------------------------------------------- #
    def _create_upload(self, conn, user):
        d = self._read_json()
        intake_id = d.get("intake_id")
        if not conn.execute("SELECT 1 FROM intakes WHERE id=?", (intake_id,)).fetchone():
            raise ApiError(404, "Intake tidak ditemukan")
        file_type = d.get("file_type")
        valid_types = {
            "intake_exterior", "intake_interior", "before_service",
            "inspection_report", "progress_photo", "invoice",
        }
        if file_type not in valid_types:
            raise ApiError(400, "Tipe file tidak valid")
        mime = d.get("mime")
        if mime not in ALLOWED_MIME:
            raise ApiError(400, "Format tidak didukung. Gunakan JPG, PNG, atau PDF.")
        b64 = d.get("data") or ""
        if "," in b64 and b64.strip().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            raw = base64.b64decode(b64)
        except Exception:
            raise ApiError(400, "Data file rusak")
        if len(raw) == 0:
            raise ApiError(400, "File kosong")
        if len(raw) > MAX_FILE_BYTES:
            raise ApiError(413, "File melebihi 10MB")

        ext = ALLOWED_MIME[mime]
        stored = uuid.uuid4().hex + ext
        with open(os.path.join(UPLOAD_DIR, stored), "wb") as f:
            f.write(raw)

        tech_id = d.get("technician_id")
        tech_id = int(tech_id) if str(tech_id or "").strip() not in ("", "None") else None

        cur = conn.execute(
            """INSERT INTO uploads(intake_id,file_type,file_name,stored_name,mime,size,
                                   caption,progress_date,technician_id,uploaded_by,uploaded_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (intake_id, file_type, (d.get("file_name") or "file")[:200], stored, mime,
             len(raw), d.get("caption"), d.get("progress_date"), tech_id,
             user["username"], now_iso()),
        )

        # Auto-advance status on key uploads
        intake = conn.execute("SELECT status FROM intakes WHERE id=?", (intake_id,)).fetchone()
        new_status = None
        if file_type == "inspection_report" and intake["status"] == "pending_sign":
            new_status = "in_progress"
        elif file_type == "invoice":
            new_status = "completed"
        if new_status:
            extra = ""
            params = [new_status, now_iso()]
            if new_status == "completed":
                extra = ", completion_date=?"
                params.append(dt.date.today().isoformat())
            params.append(intake_id)
            conn.execute(
                "UPDATE intakes SET status=?, updated_at=?%s WHERE id=?" % extra, params
            )
        conn.commit()
        row = conn.execute(
            """SELECT u.*, t.nama AS technician_nama FROM uploads u
               LEFT JOIN technicians t ON t.id=u.technician_id WHERE u.id=?""",
            (cur.lastrowid,),
        ).fetchone()
        self._send_json({"upload": dict(row), "status": new_status}, status=201)

    def _delete_upload(self, conn, uid):
        row = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
        if not row:
            raise ApiError(404, "File tidak ditemukan")
        conn.execute("DELETE FROM uploads WHERE id=?", (uid,))
        conn.commit()
        self._safe_unlink(row["stored_name"])
        self._send_json({"ok": True})

    def _serve_file(self, conn, uid, query):
        row = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
        if not row:
            raise ApiError(404, "File tidak ditemukan")
        full = os.path.join(UPLOAD_DIR, row["stored_name"])
        if not os.path.isfile(full):
            raise ApiError(404, "File hilang dari penyimpanan")
        with open(full, "rb") as f:
            data = f.read()
        headers = {"Cache-Control": "private, max-age=3600"}
        if query.get("download", [""])[0]:
            headers["Content-Disposition"] = 'attachment; filename="%s"' % row["file_name"]
        self._send_bytes(data, row["mime"] or "application/octet-stream", headers=headers)

    def _safe_unlink(self, stored_name):
        try:
            os.remove(os.path.join(UPLOAD_DIR, stored_name))
        except OSError:
            pass

    # -- stats / export ---------------------------------------------------- #
    def _stats(self, conn):
        today = dt.date.today().isoformat()
        total = conn.execute("SELECT COUNT(*) FROM intakes").fetchone()[0]
        today_count = conn.execute(
            "SELECT COUNT(*) FROM intakes WHERE tanggal_masuk=?", (today,)
        ).fetchone()[0]
        by_status = {s: 0 for s in STATUSES}
        for r in conn.execute("SELECT status, COUNT(*) c FROM intakes GROUP BY status"):
            by_status[r["status"]] = r["c"]

        # pending signature = pending_sign with no inspection_report uploaded
        pending_sign = conn.execute(
            """SELECT COUNT(*) FROM intakes i WHERE i.status='pending_sign'"""
        ).fetchone()[0]

        recent = conn.execute(
            """SELECT i.*, c.nama, c.telepon, v.nomor_plat, v.merk, v.tipe
               FROM intakes i JOIN customers c ON c.id=i.customer_id
               JOIN vehicles v ON v.id=i.vehicle_id
               ORDER BY i.created_at DESC LIMIT 8"""
        ).fetchall()
        today_intakes = conn.execute(
            """SELECT i.*, c.nama, c.telepon, v.nomor_plat, v.merk, v.tipe
               FROM intakes i JOIN customers c ON c.id=i.customer_id
               JOIN vehicles v ON v.id=i.vehicle_id
               WHERE i.tanggal_masuk=? ORDER BY i.id DESC""",
            (today,),
        ).fetchall()

        self._send_json({
            "total": total,
            "today": today_count,
            "by_status": by_status,
            "pending_sign": pending_sign,
            "recent": [self._intake_row_to_summary(conn, r) for r in recent],
            "today_intakes": [self._intake_row_to_summary(conn, r) for r in today_intakes],
        })

    def _export(self, conn):
        out = {}
        for table in ("customers", "vehicles", "intakes", "uploads", "technicians"):
            rows = conn.execute("SELECT * FROM %s" % table).fetchall()
            out[table] = [dict(r) for r in rows]
        out["exported_at"] = now_iso()
        body = json.dumps(out, indent=2, default=str).encode("utf-8")
        fname = "modistry-backup-%s.json" % dt.date.today().isoformat()
        self._send_bytes(
            body, "application/json",
            headers={"Content-Disposition": 'attachment; filename="%s"' % fname},
        )


# --------------------------------------------------------------------------- #
# Boot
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
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    ip = local_ip()
    print("=" * 60)
    print("  ModistryIDN Workshop Management System")
    print("=" * 60)
    print("  On this computer : http://localhost:%d" % PORT)
    print("  On staff phones  : http://%s:%d   (same Wi-Fi)" % (ip, PORT))
    print("-" * 60)
    print("  Default logins   : admin / modistry   (full access)")
    print("                     viewer / viewer    (view only)")
    print("  Stop the server  : press Ctrl+C")
    print("=" * 60)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
        httpd.shutdown()


if __name__ == "__main__":
    main()
