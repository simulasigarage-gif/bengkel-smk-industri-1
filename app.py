import csv
import difflib
import email.parser
import gzip
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_STATIC_CACHE: dict[tuple[str, int, bool], tuple[str, bytes]] = {}

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = BASE_DIR / "uploads"
DOCS_UPLOAD_DIR = UPLOAD_DIR / "documents"
TASKS_UPLOAD_DIR = UPLOAD_DIR / "assignments"
SUBMISSIONS_UPLOAD_DIR = UPLOAD_DIR / "submissions"
SIDANG_UPLOAD_DIR = UPLOAD_DIR / "sidang"
ANNOUNCEMENTS_UPLOAD_DIR = UPLOAD_DIR / "announcements"
BRANDING_UPLOAD_DIR = UPLOAD_DIR / "branding"
STATIC_DIR = BASE_DIR / "static"
DB_PATH = DATA_DIR / "bengkel.db"

WIB = timezone(timedelta(hours=7))

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "smkindustri1")
PORT = int(os.environ.get("PORT", "8000"))
HOST = os.environ.get("HOST", "0.0.0.0")


def now_wib() -> datetime:
    return datetime.now(WIB)


def now_iso() -> str:
    return now_wib().strftime("%Y-%m-%dT%H:%M")


def ensure_dirs() -> None:
    for d in [
        DATA_DIR,
        UPLOAD_DIR,
        DOCS_UPLOAD_DIR,
        TASKS_UPLOAD_DIR,
        SUBMISSIONS_UPLOAD_DIR,
        SIDANG_UPLOAD_DIR,
        ANNOUNCEMENTS_UPLOAD_DIR,
        BRANDING_UPLOAD_DIR,
        STATIC_DIR,
    ]:
        d.mkdir(parents=True, exist_ok=True)


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def normalize_class_label(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).upper()


def compact_class_key(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def normalize_nis_key(value: str) -> str:
    s = (value or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    cleaned = re.sub(r"[^a-z0-9]", "", s.lower())
    if not cleaned:
        return ""
    return cleaned.lstrip("0") or "0"


def normalize_name_key(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", (value or "").lower())).strip()


def names_fuzzy_match(student_name: str, sub_name: str) -> float:
    """Return similarity score [0.0..1.0] for matching student roster name against submission name."""
    if not student_name or not sub_name:
        return 0.0
    if student_name == sub_name:
        return 1.0
    ratio = difflib.SequenceMatcher(None, student_name, sub_name).ratio()
    s_tokens = student_name.split()
    sub_tokens = sub_name.split()
    if len(sub_tokens) >= 2 and len(s_tokens) >= 2:
        # Handle initials like "m rizky" vs "muhammad rizky" or middle name omitted
        matched_tokens = 0
        for st_t in sub_tokens:
            if any(t == st_t or (len(st_t) == 1 and t.startswith(st_t)) or difflib.SequenceMatcher(None, t, st_t).ratio() >= 0.85 for t in s_tokens):
                matched_tokens += 1
        token_cov = matched_tokens / max(len(sub_tokens), len(s_tokens))
        min_cov = matched_tokens / min(len(sub_tokens), len(s_tokens))
        if min_cov == 1.0 and matched_tokens >= 2:
            ratio = max(ratio, 0.85 + 0.1 * token_cov)
    return ratio


def hash_password(password: str, salt: str | None = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, hex_hash = stored.split("$", 1)
    except ValueError:
        return False
    expected = hash_password(password, salt).split("$", 1)[1]
    return hmac.compare_digest(expected, hex_hash)


def sanitize_filename(filename: str) -> str:
    name = os.path.basename(filename or "file")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:120] or "file"


def save_uploaded_file(file_info: dict | None, target_dir: Path) -> tuple[str | None, str | None]:
    if not file_info or not file_info.get("content"):
        return None, None
    original_name = sanitize_filename(file_info.get("filename", "lampiran"))
    unique_name = f"{now_wib().strftime('%Y%m%d%H%M%S')}_{secrets.token_hex(4)}_{original_name}"
    dest = target_dir / unique_name
    dest.write_bytes(file_info["content"])
    rel_path = f"/uploads/{target_dir.name}/{unique_name}"
    return rel_path, original_name


def init_db() -> None:
    ensure_dirs()
    with get_db() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                admin_id INTEGER NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (admin_id) REFERENCES admins(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 0,
                unit TEXT NOT NULL DEFAULT 'Unit',
                condition TEXT NOT NULL DEFAULT 'Baik',
                location TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS loans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                inventory_id INTEGER NOT NULL,
                borrower_name TEXT NOT NULL,
                borrower_class TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 1,
                loan_date TEXT NOT NULL,
                return_date TEXT,
                status TEXT NOT NULL DEFAULT 'Dipinjam',
                notes TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (inventory_id) REFERENCES inventory(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                file_path TEXT,
                file_name TEXT,
                gdrive_url TEXT NOT NULL DEFAULT '',
                uploaded_by TEXT NOT NULL DEFAULT 'Admin Bengkel',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                subject TEXT NOT NULL,
                class_name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                gdrive_url TEXT NOT NULL DEFAULT '',
                gform_url TEXT NOT NULL DEFAULT '',
                file_path TEXT,
                file_name TEXT,
                due_date TEXT NOT NULL,
                allow_late INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                assignment_id INTEGER NOT NULL,
                student_name TEXT NOT NULL,
                student_nis TEXT NOT NULL,
                student_class TEXT NOT NULL,
                submission_type TEXT NOT NULL DEFAULT 'file',
                file_path TEXT,
                file_name TEXT,
                gdrive_url TEXT NOT NULL DEFAULT '',
                gform_confirmed INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                submitted_at TEXT NOT NULL,
                is_late INTEGER NOT NULL DEFAULT 0,
                score INTEGER,
                feedback TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (assignment_id) REFERENCES assignments(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS stock_opnames (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                opname_month TEXT NOT NULL,
                opname_date TEXT NOT NULL,
                inspector_name TEXT NOT NULL,
                inventory_id INTEGER NOT NULL,
                system_qty INTEGER NOT NULL,
                actual_qty INTEGER NOT NULL,
                difference INTEGER NOT NULL,
                condition TEXT NOT NULL DEFAULT 'Baik',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (inventory_id) REFERENCES inventory(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'Penting',
                media_path TEXT,
                media_name TEXT,
                media_type TEXT NOT NULL DEFAULT '',
                gdrive_url TEXT NOT NULL DEFAULT '',
                updated_by TEXT NOT NULL DEFAULT 'Admin Bengkel',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                absent_no INTEGER NOT NULL DEFAULT 1,
                nis TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                class_name TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sidang_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_name TEXT NOT NULL,
                student_nis TEXT NOT NULL,
                student_class TEXT NOT NULL,
                title TEXT NOT NULL,
                pdf_path TEXT,
                pdf_name TEXT,
                extracted_text TEXT NOT NULL DEFAULT '',
                ai_score INTEGER NOT NULL DEFAULT 0,
                plagiarism_score INTEGER NOT NULL DEFAULT 0,
                ai_notes TEXT NOT NULL DEFAULT '',
                plagiarism_notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'approved',
                appeal_screenshot_path TEXT,
                appeal_screenshot_name TEXT,
                appeal_notes TEXT NOT NULL DEFAULT '',
                admin_decision_notes TEXT NOT NULL DEFAULT '',
                gdrive_url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                reviewed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS contest_rubrics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                class_name TEXT NOT NULL DEFAULT 'ALL',
                criterion_name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                max_score REAL NOT NULL DEFAULT 100,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS contest_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                participant_no TEXT NOT NULL DEFAULT '',
                participant_name TEXT NOT NULL,
                vehicle_name TEXT NOT NULL DEFAULT '',
                contest_class TEXT NOT NULL,
                scores_json TEXT NOT NULL DEFAULT '{}',
                total_score REAL NOT NULL DEFAULT 0,
                max_total_score REAL NOT NULL DEFAULT 0,
                final_score REAL NOT NULL DEFAULT 0,
                judge_notes TEXT NOT NULL DEFAULT '',
                scored_at TEXT,
                juri1_scores_json TEXT NOT NULL DEFAULT '{}',
                juri1_total_score REAL NOT NULL DEFAULT 0,
                juri1_final_score REAL NOT NULL DEFAULT 0,
                juri1_notes TEXT NOT NULL DEFAULT '',
                juri1_scored_at TEXT,
                juri2_scores_json TEXT NOT NULL DEFAULT '{}',
                juri2_total_score REAL NOT NULL DEFAULT 0,
                juri2_final_score REAL NOT NULL DEFAULT 0,
                juri2_notes TEXT NOT NULL DEFAULT '',
                juri2_scored_at TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_submissions_assignment ON submissions(assignment_id);
            CREATE INDEX IF NOT EXISTS idx_submissions_class ON submissions(student_class);
            CREATE INDEX IF NOT EXISTS idx_submissions_class_assign ON submissions(student_class, assignment_id);
            CREATE INDEX IF NOT EXISTS idx_submissions_nis ON submissions(student_nis);
            CREATE INDEX IF NOT EXISTS idx_students_class ON students(class_name);
            CREATE INDEX IF NOT EXISTS idx_students_class_absent ON students(class_name, absent_no, name);
            CREATE INDEX IF NOT EXISTS idx_sidang_status ON sidang_submissions(status);
            CREATE INDEX IF NOT EXISTS idx_contest_class ON contest_entries(contest_class);
            """
        )

        # Safe migrations for existing databases
        for alter_sql in [
            "ALTER TABLE assignments ADD COLUMN task_type TEXT NOT NULL DEFAULT 'upload'",
            "ALTER TABLE assignments ADD COLUMN grading_mode TEXT NOT NULL DEFAULT 'manual'",
            "ALTER TABLE assignments ADD COLUMN questions_json TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE submissions ADD COLUMN answers_json TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE submissions ADD COLUMN grading_status TEXT NOT NULL DEFAULT 'manual'",
            "ALTER TABLE submissions ADD COLUMN grading_detail_json TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE announcements ADD COLUMN media_path TEXT",
            "ALTER TABLE announcements ADD COLUMN media_name TEXT",
            "ALTER TABLE announcements ADD COLUMN media_type TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE announcements ADD COLUMN gdrive_url TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE sidang_submissions ADD COLUMN gdrive_url TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE contest_rubrics ADD COLUMN description TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE contest_entries ADD COLUMN juri1_scores_json TEXT NOT NULL DEFAULT '{}'",
            "ALTER TABLE contest_entries ADD COLUMN juri1_total_score REAL NOT NULL DEFAULT 0",
            "ALTER TABLE contest_entries ADD COLUMN juri1_final_score REAL NOT NULL DEFAULT 0",
            "ALTER TABLE contest_entries ADD COLUMN juri1_notes TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE contest_entries ADD COLUMN juri1_scored_at TEXT",
            "ALTER TABLE contest_entries ADD COLUMN juri2_scores_json TEXT NOT NULL DEFAULT '{}'",
            "ALTER TABLE contest_entries ADD COLUMN juri2_total_score REAL NOT NULL DEFAULT 0",
            "ALTER TABLE contest_entries ADD COLUMN juri2_final_score REAL NOT NULL DEFAULT 0",
            "ALTER TABLE contest_entries ADD COLUMN juri2_notes TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE contest_entries ADD COLUMN juri2_scored_at TEXT",
        ]:
            try:
                conn.execute(alter_sql)
            except sqlite3.OperationalError:
                pass

        # Backfill legacy single-judge contest scores into juri1
        conn.execute(
            """
            UPDATE contest_entries
            SET juri1_scores_json = scores_json,
                juri1_total_score = total_score,
                juri1_final_score = final_score,
                juri1_notes = judge_notes,
                juri1_scored_at = scored_at
            WHERE scored_at IS NOT NULL AND juri1_scored_at IS NULL AND juri2_scored_at IS NULL
            """
        )

        existing_admin = conn.execute("SELECT id FROM admins WHERE username = ?", (ADMIN_USERNAME,)).fetchone()
        if not existing_admin:
            conn.execute(
                "INSERT INTO admins (username, password_hash, full_name, created_at) VALUES (?, ?, ?, ?)",
                (ADMIN_USERNAME, hash_password(ADMIN_PASSWORD), "Kepala Bengkel / Admin", now_iso()),
            )

        rubric_count = conn.execute("SELECT COUNT(*) FROM contest_rubrics").fetchone()[0]
        if rubric_count == 0:
            default_rubrics = [
                # 1. Standar Proper
                ("Standar Proper", "Kerapian & Presisi Pemasangan Part", "Kualitas cat ulang (repaint), presisi pemasangan part aftermarket (bolt-on, pelek CNC/palang, kaliper, cakram), serta kerapian coakan bodi apabila ada bagian bodi yang disesuaikan khusus untuk pemasangan aksesori estetika.", 30, 1),
                ("Standar Proper", "Kelengkapan & Fungsi Lalu Lintas", "Seluruh fitur wajib jalan raya menyala dan berfungsi normal (lampu utama dekat/jauh, sein depan-belakang, lampu rem, klakson), terpasang sepasang spion (kiri-kanan), serta pelat nomor belakang.", 30, 2),
                ("Standar Proper", "Kebersihan & Detailing", "Kebersihan menyeluruh dari bodi, baut stainless/titanium (Probolt), area CVT/rantai, kolong sepatbor, hingga blok mesin.", 25, 3),
                ("Standar Proper", "Keserasian Konsep & Proporsi Ban", "Harmonisasi kombinasi warna, cover karbon, dan proporsi ukuran ban (up size atau down size yang tetap wajar dan aman harian, bukan ban cacing) serta suara knalpot yang halus.", 15, 4),
                # 2. Racing Spec
                ("Racing Spec", "Kerapian & Presisi Rakitan Mesin/Wiring", "Tata letak sistem bahan bakar dan udara (downdraft, karburator besar/open filter), jalur selang (oil cooler, hawa, bensin), kabel pengapian (total loss/racing), serta area mesin yang kering bebas rembesan oli maupun bahan bakar.", 30, 1),
                ("Racing Spec", "Konstruksi Rangka, Kaki-Kaki, & Pengereman", "Kekuatan dan kerapian sambungan las atau potongan rangka (drag trondol), kelurusan roda dan swing arm aluminium, fungsi suspensi, serta minimal satu sistem pengereman (depan atau belakang) yang terpasang presisi dan berfungsi baik.", 30, 2),
                ("Racing Spec", "Kebersihan & Detailing Komponen Balap", "Kebersihan bagian rangka yang terbuka, sela-sela mesin, kaliper, rantai, dan kaki-kaki dari kerak oli maupun kotoran lintasan.", 20, 3),
                ("Racing Spec", "Mesin", "Suara motor.", 20, 4),
                # 3. Custom Fest
                ("Custom Fest", "Kualitas Konstruksi & Pengelasan", "Kematangan dan kehalusan sambungan las rangka (subframe), kekuatan dudukan mesin dan sokbreker, serta kelurusan roda depan-belakang.", 35, 1),
                ("Custom Fest", "Proporsi & Ergonomi Rancang Bangun", "Keselarasan garis desain tangki handmade (pelat besi/aluminium), bodi fiberglass, model jok (single seater/roti), serta kenyamanan dan keamanan posisi duduk.", 25, 2),
                ("Custom Fest", "Kreativitas & Finishing Bodi", "Tingkat kesulitan pengerjaan tangan (handcrafted), kualitas pengecatan/airbrush/krom, serta pemilihan ban (classic/dual purpose) dan kaki-kaki.", 25, 3),
                ("Custom Fest", "Kerapian Kelistrikan & Kelaikan Jalan", "Keberhasilan menyembunyikan kotak aki dan jalur kabel di dalam bodi/bawah jok agar tidak menjuntai, mesin hidup normal tanpa bocor bahan bakar, serta lampu utama dan lampu rem menyala.", 15, 4),
                # 4. Classic
                ("Classic", "Keaslian Komponen & Kelengkapan Bodi", "Kelengkapan bodi asli tahun produksinya (sepatbor, tutup aki/boks samping, emblem/stiker bawaan, standar tengah/samping) serta penggunaan suku cadang asli atau NOS/reproduksi yang presisi.", 35, 1),
                ("Classic", "Kualitas Restorasi & Finishing", "Kualitas pengecatan ulang (repaint) sesuai karakter klasik, hasil poles/krom ulang bagian logam, dan kerapian nat sambungan bodi motor lawas.", 30, 2),
                ("Classic", "Kondisi & Kebersihan Mesin Lawas", "Tampilan blok mesin bersih (hasil poles/vapour blasting/cat ulang), mesin mudah hidup, serta suara knalpot (baik standar maupun custom klasik) yang tetap sopan di telinga.", 20, 3),
                ("Classic", "Keserasian Aksesori Era Klasik", "Ketepatan pemilihan dan kerapian pemasangan aksesori pendamping zaman dulu (seperti rak bagasi Vespa, keranjang C70, atau spion bulat/tanduk klasik).", 15, 4),
            ]
            ts = now_iso()
            conn.executemany(
                "INSERT INTO contest_rubrics (class_name, criterion_name, description, max_score, sort_order, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [(c, n, d, m, o, ts) for (c, n, d, m, o) in default_rubrics],
            )

        ann_count = conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
        if ann_count == 0:
            conn.execute(
                "INSERT INTO announcements (title, content, priority, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)",
                (
                    "Tata Tertib & Keselamatan Praktik Bengkel TBSM",
                    "Seluruh siswa X, XI, dan XII TBSM wajib mengenakan wearpack, sepatu safety, serta mengembalikan alat praktik ke tempat semula setelah selesai praktik.",
                    "Penting",
                    "Kepala Bengkel / Admin",
                    now_iso(),
                ),
            )

        # Seed sample data only if inventory, documents, and assignments are all empty
        inv_count = conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
        doc_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        task_count = conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0]

        if inv_count == 0 and doc_count == 0 and task_count == 0:
            ts = now_iso()
            conn.executemany(
                """
                INSERT INTO inventory (code, name, category, quantity, unit, condition, location, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("BRG-001", "Kunci Pas Ring Set (8-24mm)", "Alat Tangan", 12, "Set", "Baik", "Lemari Alat A1", "Digunakan untuk praktik servis berkala", ts),
                    ("BRG-002", "Multimeter Digital Fluke", "Alat Ukur", 8, "Unit", "Baik", "Rak Elektronik B2", "Cek baterai sebelum dipakai", ts),
                    ("BRG-003", "Mesin Las Listrik SMAW 160A", "Mesin Bengkel", 4, "Unit", "Baik", "Area Pengelasan", "Wajib pakai helm las & sarung tangan", ts),
                    ("BRG-004", "Kompresor Angin 2 HP", "Peralatan Utama", 2, "Unit", "Perlu Perbaikan", "Sudut Bengkel Timur", "Selang utama perlu diganti", ts),
                ],
            )
            conn.executemany(
                """
                INSERT INTO documents (title, category, description, gdrive_url, uploaded_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    ("SOP Keselamatan & Kesehatan Kerja (K3) Bengkel", "SOP Bengkel", "Panduan wajib K3 sebelum memulai praktik di bengkel SMK Industri Nasional 1.", "", "Admin Bengkel", ts),
                    ("Jadwal Penggunaan Bengkel Semester Genap", "Jadwal Praktik", "Pembagian jadwal praktik kelas X, XI, dan XII.", "", "Admin Bengkel", ts),
                    ("Format Berita Acara Kerusakan Alat", "Administrasi", "Formulir pelaporan apabila terdapat alat bengkel yang rusak saat praktik.", "", "Admin Bengkel", ts),
                ],
            )
            due_soon = (now_wib() + timedelta(days=3)).strftime("%Y-%m-%dT16:00")
            due_next_week = (now_wib() + timedelta(days=7)).strftime("%Y-%m-%dT23:59")
            conn.executemany(
                """
                INSERT INTO assignments (title, subject, class_name, description, gdrive_url, gform_url, due_date, allow_late, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        "Job Sheet 01: Pemeriksaan & Pengukuran Sistem Kelistrikan",
                        "Pemeliharaan Kelistrikan",
                        "XI TKR / XI TSM",
                        "Unduh Job Sheet di Google Drive, kerjakan lembar kerja, lalu isi kuis evaluasi di Google Form sebelum jatuh tempo.",
                        "",
                        "https://docs.google.com/forms",
                        due_soon,
                        1,
                        ts,
                    ),
                    (
                        "Laporan Praktik Perawatan Berkala & K3 Bengkel",
                        "Dasar Kejuruan Industri",
                        "X Teknik Industri",
                        "Kumpulkan laporan praktik dalam format PDF atau tempel link Google Drive hasil laporan Anda.",
                        "",
                        "",
                        due_next_week,
                        0,
                        ts,
                    ),
                ],
            )


class BengkelHandler(BaseHTTPRequestHandler):
    server_version = "SMKIndustriNasional1/1.0"

    def log_message(self, format: str, *args) -> None:
        # Keep console output clean and readable
        print(f"[{now_wib().strftime('%H:%M:%S')}] {self.address_string()} - {format % args}")

    def accepts_gzip(self) -> bool:
        return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    def send_json(self, status: int, data: dict | list, extra_headers: list[tuple[str, str]] | None = None) -> None:
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        use_gzip = len(payload) >= 512 and self.accepts_gzip()
        if use_gzip:
            payload = gzip.compress(payload, compresslevel=5)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Vary", "Accept-Encoding")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > 25 * 1024 * 1024:
            raise ValueError("Ukuran file/request melebihi batas maksimal 25 MB.")
        return self.rfile.read(length) if length > 0 else b""

    def parse_json_body(self) -> dict:
        raw = self.read_body()
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def parse_multipart(self) -> tuple[dict[str, str], dict[str, dict]]:
        content_type = self.headers.get("Content-Type", "")
        raw = self.read_body()
        if "multipart/form-data" not in content_type:
            if "application/json" in content_type:
                data = json.loads(raw.decode("utf-8")) if raw else {}
                return {k: str(v) if v is not None else "" for k, v in data.items()}, {}
            return {}, {}

        header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
        msg = email.parser.BytesParser().parsebytes(header_bytes + raw)
        fields: dict[str, str] = {}
        files: dict[str, dict] = {}
        for part in msg.get_payload():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename:
                files[name] = {"filename": filename, "content": payload}
            else:
                fields[name] = payload.decode("utf-8", errors="replace")
        return fields, files

    def get_session_token(self) -> str | None:
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return None
        c = cookies.SimpleCookie()
        c.load(raw_cookie)
        morsel = c.get("bengkel_session")
        return morsel.value if morsel else None

    def get_current_admin(self) -> dict | None:
        token = self.get_session_token()
        if not token:
            return None
        with get_db() as conn:
            row = conn.execute(
                """
                SELECT a.id, a.username, a.full_name, s.expires_at
                FROM sessions s
                JOIN admins a ON a.id = s.admin_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < now_iso():
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                return None
            return {"id": row["id"], "username": row["username"], "full_name": row["full_name"]}

    def require_admin(self) -> dict | None:
        admin = self.get_current_admin()
        if not admin:
            self.send_json(401, {"error": "Akses ditolak. Silakan login sebagai Admin terlebih dahulu."})
            return None
        return admin

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            return self.serve_file(STATIC_DIR / "index.html")
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            return self.serve_safe_path(STATIC_DIR, rel)
        if path.startswith("/uploads/"):
            rel = path[len("/uploads/"):]
            return self.serve_safe_path(UPLOAD_DIR, rel)

        if path == "/api/me":
            admin = self.get_current_admin()
            return self.send_json(200, {"authenticated": admin is not None, "admin": admin})

        if path == "/api/bootstrap":
            return self.handle_bootstrap()

        if path == "/api/settings/ai":
            if not self.require_admin():
                return
            return self.handle_get_ai_setting()
        if path == "/api/settings/gdrive":
            return self.handle_get_gdrive_setting()

        if path == "/api/dashboard":
            return self.handle_dashboard()
        if path == "/api/branding":
            return self.handle_get_branding()

        if path == "/api/announcements":
            return self.handle_list_announcements()
        if path == "/api/inventory":
            return self.handle_list_inventory(query)
        if path == "/api/loans":
            return self.handle_list_loans()
        if path == "/api/stock-opnames":
            return self.handle_list_stock_opnames(query)
        if path == "/api/documents":
            return self.handle_list_documents(query)
        if path == "/api/assignments":
            return self.handle_list_assignments()
        if path == "/api/assignments/template":
            return self.handle_download_template(query)
        if path == "/api/submissions":
            return self.handle_list_submissions(query)
        if path.startswith("/api/submissions/"):
            try:
                sub_id = int(path.split("/")[-1])
            except ValueError:
                return self.send_json(400, {"error": "ID pengumpulan tidak valid."})
            return self.handle_get_submission_detail(sub_id, query)
        if path == "/api/students":
            return self.handle_list_students(query)
        if path == "/api/students/template":
            return self.handle_download_student_template()
        if path == "/api/inventory/template":
            return self.handle_download_inventory_template()
        if path == "/api/sidang":
            return self.handle_list_sidang(query)
        if path == "/api/contest":
            return self.handle_list_contest(query)
        if path == "/api/contest/export":
            return self.handle_export_contest_xlsx(query)
        if path == "/api/contest/rubrics":
            return self.handle_list_contest_rubrics(query)

        self.send_json(404, {"error": "Endpoint tidak ditemukan."})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/login":
                return self.handle_login()
            if path == "/api/logout":
                return self.handle_logout()
            if path == "/api/settings/ai":
                if not self.require_admin():
                    return
                return self.handle_save_ai_setting()
            if path == "/api/settings/gdrive":
                if not self.require_admin():
                    return
                return self.handle_save_gdrive_setting()
            if path == "/api/branding/logo":
                if not self.require_admin():
                    return
                return self.handle_upload_logo()
            if path == "/api/announcements":
                if not self.require_admin():
                    return
                return self.handle_create_announcement()
            if path == "/api/inventory":
                if not self.require_admin():
                    return
                return self.handle_create_inventory()
            if path == "/api/loans":
                if not self.require_admin():
                    return
                return self.handle_create_loan()
            if path == "/api/stock-opnames":
                if not self.require_admin():
                    return
                return self.handle_create_stock_opname()
            if path == "/api/documents":
                if not self.require_admin():
                    return
                return self.handle_create_document()
            if path == "/api/assignments/import-questions":
                if not self.require_admin():
                    return
                return self.handle_import_questions()
            if path == "/api/assignments":
                if not self.require_admin():
                    return
                return self.handle_create_assignment()
            if path == "/api/submissions/bulk-delete":
                if not self.require_admin():
                    return
                return self.handle_bulk_delete_submissions()
            if path == "/api/submissions":
                return self.handle_create_submission()
            if path == "/api/students":
                if not self.require_admin():
                    return
                return self.handle_create_student()
            if path == "/api/students/import":
                if not self.require_admin():
                    return
                return self.handle_import_students()
            if path == "/api/inventory/import":
                if not self.require_admin():
                    return
                return self.handle_import_inventory()
            if path == "/api/sidang/upload":
                return self.handle_sidang_upload()
            if path == "/api/sidang/appeal":
                return self.handle_sidang_appeal()
            if path.startswith("/api/sidang/") and path.endswith("/gdrive"):
                if not self.require_admin():
                    return
                sid = int(path.split("/")[-2])
                return self.handle_sidang_upload_gdrive(sid)
            if path == "/api/contest/rubrics":
                if not self.require_admin():
                    return
                return self.handle_create_contest_rubric()
            if path == "/api/contest/entries":
                if not self.require_admin():
                    return
                return self.handle_create_contest_entry()

            self.send_json(404, {"error": "Endpoint tidak ditemukan."})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except Exception as exc:
            self.send_json(500, {"error": f"Terjadi kesalahan server: {exc}"})

    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/announcements/"):
                if not self.require_admin():
                    return
                ann_id = int(path.split("/")[-1])
                return self.handle_update_announcement(ann_id)
            if path.startswith("/api/inventory/"):
                if not self.require_admin():
                    return
                item_id = int(path.split("/")[-1])
                return self.handle_update_inventory(item_id)
            if path.startswith("/api/loans/") and path.endswith("/return"):
                if not self.require_admin():
                    return
                loan_id = int(path.split("/")[-2])
                return self.handle_return_loan(loan_id)
            if path.startswith("/api/assignments/"):
                if not self.require_admin():
                    return
                task_id = int(path.split("/")[-1])
                return self.handle_update_assignment(task_id)
            if path.startswith("/api/submissions/") and path.endswith("/grade"):
                if not self.require_admin():
                    return
                sub_id = int(path.split("/")[-2])
                return self.handle_grade_submission(sub_id)
            if path.startswith("/api/sidang/") and path.endswith("/review"):
                if not self.require_admin():
                    return
                sid = int(path.split("/")[-2])
                return self.handle_review_sidang(sid)
            if path.startswith("/api/contest/rubrics/"):
                if not self.require_admin():
                    return
                rubric_id = int(path.split("/")[-1])
                return self.handle_update_contest_rubric(rubric_id)
            if path.startswith("/api/contest/entries/") and path.endswith("/score"):
                if not self.require_admin():
                    return
                entry_id = int(path.split("/")[-2])
                return self.handle_score_contest_entry(entry_id)
            if path.startswith("/api/contest/entries/"):
                if not self.require_admin():
                    return
                entry_id = int(path.split("/")[-1])
                return self.handle_update_contest_entry(entry_id)

            self.send_json(404, {"error": "Endpoint tidak ditemukan."})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except Exception as exc:
            self.send_json(500, {"error": f"Terjadi kesalahan server: {exc}"})

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if not self.require_admin():
            return
        try:
            if path.startswith("/api/announcements/"):
                ann_id = int(path.split("/")[-1])
                with get_db() as conn:
                    conn.execute("DELETE FROM announcements WHERE id = ?", (ann_id,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/stock-opnames/"):
                op_id = int(path.split("/")[-1])
                with get_db() as conn:
                    conn.execute("DELETE FROM stock_opnames WHERE id = ?", (op_id,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/inventory/"):
                item_id = int(path.split("/")[-1])
                with get_db() as conn:
                    conn.execute("DELETE FROM inventory WHERE id = ?", (item_id,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/documents/"):
                doc_id = int(path.split("/")[-1])
                with get_db() as conn:
                    row = conn.execute("SELECT file_path FROM documents WHERE id = ?", (doc_id,)).fetchone()
                    if row and row["file_path"]:
                        self.remove_upload_file(row["file_path"])
                    conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/assignments/"):
                task_id = int(path.split("/")[-1])
                with get_db() as conn:
                    row = conn.execute("SELECT file_path FROM assignments WHERE id = ?", (task_id,)).fetchone()
                    if row and row["file_path"]:
                        self.remove_upload_file(row["file_path"])
                    conn.execute("DELETE FROM assignments WHERE id = ?", (task_id,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/submissions/"):
                sub_id = int(path.split("/")[-1])
                with get_db() as conn:
                    row = conn.execute("SELECT file_path FROM submissions WHERE id = ?", (sub_id,)).fetchone()
                    if row and row["file_path"]:
                        self.remove_upload_file(row["file_path"])
                    conn.execute("DELETE FROM submissions WHERE id = ?", (sub_id,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/students/"):
                stu_id = int(path.split("/")[-1])
                with get_db() as conn:
                    conn.execute("DELETE FROM students WHERE id = ?", (stu_id,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/sidang/"):
                sid = int(path.split("/")[-1])
                with get_db() as conn:
                    row = conn.execute("SELECT pdf_path, appeal_screenshot_path FROM sidang_submissions WHERE id = ?", (sid,)).fetchone()
                    if row:
                        if row["pdf_path"]:
                            self.remove_upload_file(row["pdf_path"])
                        if row["appeal_screenshot_path"]:
                            self.remove_upload_file(row["appeal_screenshot_path"])
                    conn.execute("DELETE FROM sidang_submissions WHERE id = ?", (sid,))
                return self.send_json(200, {"ok": True})
            if path.startswith("/api/contest/rubrics/"):
                rubric_id = int(path.split("/")[-1])
                return self.handle_delete_contest_rubric(rubric_id)
            if path.startswith("/api/contest/entries/"):
                entry_id = int(path.split("/")[-1])
                with get_db() as conn:
                    conn.execute("DELETE FROM contest_entries WHERE id = ?", (entry_id,))
                return self.send_json(200, {"ok": True})

            self.send_json(404, {"error": "Endpoint tidak ditemukan."})
        except ValueError:
            self.send_json(400, {"error": "ID tidak valid."})

    def remove_upload_file(self, rel_path: str) -> None:
        if not rel_path.startswith("/uploads/"):
            return
        target = (UPLOAD_DIR / rel_path[len("/uploads/"):]).resolve()
        if str(target).startswith(str(UPLOAD_DIR.resolve())) and target.is_file():
            target.unlink(missing_ok=True)

    def serve_safe_path(self, base: Path, rel: str) -> None:
        clean_rel = urllib.parse.unquote(rel).lstrip("/")
        target = (base / clean_rel).resolve()
        if not str(target).startswith(str(base.resolve())) or not target.is_file():
            self.send_json(404, {"error": "File tidak ditemukan."})
            return
        self.serve_file(target)

    def serve_file(self, target: Path) -> None:
        if not target.is_file():
            self.send_json(404, {"error": "Halaman tidak ditemukan."})
            return
        st = target.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        mime, _ = mimetypes.guess_type(str(target))
        mime = mime or "application/octet-stream"
        is_text_like = mime.startswith("text/") or mime in (
            "application/javascript",
            "text/javascript",
            "image/svg+xml",
            "application/json",
        )
        if mime.startswith("image/"):
            cache_header = "public, max-age=86400"
        elif mime in ("text/css", "application/javascript", "text/javascript"):
            cache_header = "public, max-age=86400"
        elif target.name == "index.html":
            cache_header = "no-cache"
        else:
            cache_header = "public, max-age=3600"

        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache_header)
            self.end_headers()
            return

        want_gzip = is_text_like and st.st_size >= 512 and self.accepts_gzip()
        cache_key = (str(target), st.st_mtime_ns, want_gzip)
        cached = _STATIC_CACHE.get(cache_key)
        if cached is not None:
            data = cached[1]
        else:
            raw_data = target.read_bytes()
            data = gzip.compress(raw_data, compresslevel=6) if want_gzip else raw_data
            if st.st_size <= 1024 * 1024:
                _STATIC_CACHE.clear() if len(_STATIC_CACHE) > 64 else None
                _STATIC_CACHE[cache_key] = (etag, data)

        self.send_response(200)
        if mime.startswith("text/") or mime == "application/javascript":
            self.send_header("Content-Type", f"{mime}; charset=utf-8")
        else:
            self.send_header("Content-Type", mime)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", cache_header)
        if want_gzip:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # --- Handlers ---
    def handle_login(self) -> None:
        data = self.parse_json_body()
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        with get_db() as conn:
            admin = conn.execute("SELECT * FROM admins WHERE username = ?", (username,)).fetchone()
            if not admin or not verify_password(password, admin["password_hash"]):
                return self.send_json(401, {"error": "Username atau password Admin salah."})
            token = secrets.token_urlsafe(32)
            expires = (now_wib() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M")
            conn.execute("INSERT INTO sessions (token, admin_id, expires_at) VALUES (?, ?, ?)", (token, admin["id"], expires))

        cookie_val = f"bengkel_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={7 * 86400}"
        self.send_json(
            200,
            {
                "ok": True,
                "admin": {"id": admin["id"], "username": admin["username"], "full_name": admin["full_name"]},
            },
            extra_headers=[("Set-Cookie", cookie_val)],
        )

    def handle_logout(self) -> None:
        token = self.get_session_token()
        if token:
            with get_db() as conn:
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        self.send_json(
            200,
            {"ok": True},
            extra_headers=[("Set-Cookie", "bengkel_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")],
        )

    def handle_bootstrap(self) -> None:
        token = self.get_session_token()
        admin = None
        ts = now_iso()
        with get_db() as conn:
            if token:
                row = conn.execute(
                    """
                    SELECT a.id, a.username, a.full_name, s.expires_at
                    FROM sessions s
                    JOIN admins a ON a.id = s.admin_id
                    WHERE s.token = ?
                    """,
                    (token,),
                ).fetchone()
                if row and row["expires_at"] >= ts:
                    admin = {"id": row["id"], "username": row["username"], "full_name": row["full_name"]}
                elif row:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

            logo_row = conn.execute("SELECT value FROM settings WHERE key = 'school_logo_url'").fetchone()
            announcements = conn.execute("SELECT * FROM announcements ORDER BY id DESC").fetchall()
            inv_agg = conn.execute(
                "SELECT COUNT(*) AS total_items, COALESCE(SUM(quantity), 0) AS total_stock, "
                "SUM(CASE WHEN condition != 'Baik' THEN 1 ELSE 0 END) AS damaged_items FROM inventory"
            ).fetchone()
            active_loans = conn.execute("SELECT COUNT(*) FROM loans WHERE status = 'Dipinjam'").fetchone()[0]
            total_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            task_agg = conn.execute(
                "SELECT COUNT(*) AS total_tasks, SUM(CASE WHEN due_date >= ? THEN 1 ELSE 0 END) AS active_tasks FROM assignments",
                (ts,),
            ).fetchone()
            total_submissions = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
            upcoming = conn.execute(
                "SELECT id, title, subject, class_name, due_date FROM assignments ORDER BY due_date ASC LIMIT 4"
            ).fetchall()

        self.send_json(
            200,
            {
                "authenticated": admin is not None,
                "admin": admin,
                "logo_url": logo_row["value"] if logo_row else "",
                "announcements": [dict(r) for r in announcements],
                "stats": {
                    "total_items": inv_agg["total_items"] or 0,
                    "total_stock": inv_agg["total_stock"] or 0,
                    "damaged_items": inv_agg["damaged_items"] or 0,
                    "active_loans": active_loans,
                    "total_docs": total_docs,
                    "total_tasks": task_agg["total_tasks"] or 0,
                    "active_tasks": task_agg["active_tasks"] or 0,
                    "total_submissions": total_submissions,
                },
                "upcoming_assignments": [dict(r) for r in upcoming],
                "server_time": ts,
            },
        )

    def handle_dashboard(self) -> None:
        ts = now_iso()
        with get_db() as conn:
            inv_agg = conn.execute(
                "SELECT COUNT(*) AS total_items, COALESCE(SUM(quantity), 0) AS total_stock, "
                "SUM(CASE WHEN condition != 'Baik' THEN 1 ELSE 0 END) AS damaged_items FROM inventory"
            ).fetchone()
            active_loans = conn.execute("SELECT COUNT(*) FROM loans WHERE status = 'Dipinjam'").fetchone()[0]
            total_docs = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            task_agg = conn.execute(
                "SELECT COUNT(*) AS total_tasks, SUM(CASE WHEN due_date >= ? THEN 1 ELSE 0 END) AS active_tasks FROM assignments",
                (ts,),
            ).fetchone()
            total_submissions = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
            upcoming = conn.execute(
                "SELECT id, title, subject, class_name, due_date FROM assignments ORDER BY due_date ASC LIMIT 4"
            ).fetchall()

        self.send_json(
            200,
            {
                "stats": {
                    "total_items": inv_agg["total_items"] or 0,
                    "total_stock": inv_agg["total_stock"] or 0,
                    "damaged_items": inv_agg["damaged_items"] or 0,
                    "active_loans": active_loans,
                    "total_docs": total_docs,
                    "total_tasks": task_agg["total_tasks"] or 0,
                    "active_tasks": task_agg["active_tasks"] or 0,
                    "total_submissions": total_submissions,
                },
                "upcoming_assignments": [dict(r) for r in upcoming],
                "server_time": ts,
            },
        )

    def handle_list_inventory(self, query: dict) -> None:
        q = (query.get("q", [""])[0] or "").strip()
        cat = (query.get("category", [""])[0] or "").strip()
        sql = "SELECT * FROM inventory WHERE 1=1"
        params: list = []
        if q:
            sql += " AND (name LIKE ? OR code LIKE ? OR location LIKE ?)"
            like = f"%{q}%"
            params.extend([like, like, like])
        if cat:
            sql += " AND category = ?"
            params.append(cat)
        sql += " ORDER BY id DESC"
        with get_db() as conn:
            rows = conn.execute(sql, params).fetchall()
        self.send_json(200, [dict(r) for r in rows])

    def handle_create_inventory(self) -> None:
        data = self.parse_json_body()
        code = (data.get("code") or "").strip() or f"BRG-{secrets.token_hex(3).upper()}"
        name = (data.get("name") or "").strip()
        category = (data.get("category") or "Alat Tangan").strip()
        if not name:
            raise ValueError("Nama barang wajib diisi.")
        qty = int(data.get("quantity") or 0)
        unit = (data.get("unit") or "Unit").strip()
        condition = (data.get("condition") or "Baik").strip()
        location = (data.get("location") or "").strip()
        notes = (data.get("notes") or "").strip()
        with get_db() as conn:
            try:
                cur = conn.execute(
                    """
                    INSERT INTO inventory (code, name, category, quantity, unit, condition, location, notes, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (code, name, category, qty, unit, condition, location, notes, now_iso()),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"Kode barang '{code}' sudah terdaftar.")
            row = conn.execute("SELECT * FROM inventory WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def handle_update_inventory(self, item_id: int) -> None:
        data = self.parse_json_body()
        with get_db() as conn:
            existing = conn.execute("SELECT * FROM inventory WHERE id = ?", (item_id,)).fetchone()
            if not existing:
                return self.send_json(404, {"error": "Barang tidak ditemukan."})
            conn.execute(
                """
                UPDATE inventory
                SET code = ?, name = ?, category = ?, quantity = ?, unit = ?, condition = ?, location = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    (data.get("code") or existing["code"]).strip(),
                    (data.get("name") or existing["name"]).strip(),
                    (data.get("category") or existing["category"]).strip(),
                    int(data.get("quantity", existing["quantity"])),
                    (data.get("unit") or existing["unit"]).strip(),
                    (data.get("condition") or existing["condition"]).strip(),
                    (data.get("location") if data.get("location") is not None else existing["location"]).strip(),
                    (data.get("notes") if data.get("notes") is not None else existing["notes"]).strip(),
                    now_iso(),
                    item_id,
                ),
            )
            row = conn.execute("SELECT * FROM inventory WHERE id = ?", (item_id,)).fetchone()
        self.send_json(200, dict(row))

    def handle_list_loans(self) -> None:
        with get_db() as conn:
            rows = conn.execute(
                """
                SELECT l.*, i.code AS item_code, i.name AS item_name, i.unit AS item_unit
                FROM loans l
                JOIN inventory i ON i.id = l.inventory_id
                ORDER BY l.id DESC
                """
            ).fetchall()
        self.send_json(200, [dict(r) for r in rows])

    def handle_create_loan(self) -> None:
        data = self.parse_json_body()
        inv_id = int(data.get("inventory_id") or 0)
        borrower_name = (data.get("borrower_name") or "").strip()
        borrower_class = (data.get("borrower_class") or "").strip()
        qty = int(data.get("quantity") or 1)
        notes = (data.get("notes") or "").strip()
        if not inv_id or not borrower_name or not borrower_class or qty < 1:
            raise ValueError("Barang, nama peminjam, kelas, dan jumlah wajib diisi.")
        with get_db() as conn:
            item = conn.execute("SELECT * FROM inventory WHERE id = ?", (inv_id,)).fetchone()
            if not item:
                raise ValueError("Barang inventaris tidak ditemukan.")
            if item["quantity"] < qty:
                raise ValueError(f"Stok tidak mencukupi (tersedia: {item['quantity']} {item['unit']}).")
            conn.execute("UPDATE inventory SET quantity = quantity - ?, updated_at = ? WHERE id = ?", (qty, now_iso(), inv_id))
            cur = conn.execute(
                """
                INSERT INTO loans (inventory_id, borrower_name, borrower_class, quantity, loan_date, status, notes)
                VALUES (?, ?, ?, ?, ?, 'Dipinjam', ?)
                """,
                (inv_id, borrower_name, borrower_class, qty, now_iso(), notes),
            )
            row = conn.execute("SELECT * FROM loans WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def handle_return_loan(self, loan_id: int) -> None:
        with get_db() as conn:
            loan = conn.execute("SELECT * FROM loans WHERE id = ?", (loan_id,)).fetchone()
            if not loan:
                return self.send_json(404, {"error": "Data peminjaman tidak ditemukan."})
            if loan["status"] == "Dikembalikan":
                return self.send_json(400, {"error": "Barang sudah dikembalikan sebelumnya."})
            conn.execute(
                "UPDATE loans SET status = 'Dikembalikan', return_date = ? WHERE id = ?",
                (now_iso(), loan_id),
            )
            conn.execute(
                "UPDATE inventory SET quantity = quantity + ?, updated_at = ? WHERE id = ?",
                (loan["quantity"], now_iso(), loan["inventory_id"]),
            )
        self.send_json(200, {"ok": True})

    def handle_list_documents(self, query: dict) -> None:
        q = (query.get("q", [""])[0] or "").strip()
        cat = (query.get("category", [""])[0] or "").strip()
        if not self.get_current_admin() and cat != "Bahan Ajar":
            return self.send_json(401, {"error": "Dokumen administrasi hanya dapat diakses oleh Admin."})
        sql = "SELECT * FROM documents WHERE 1=1"
        params: list = []
        if q:
            sql += " AND (title LIKE ? OR description LIKE ?)"
            like = f"%{q}%"
            params.extend([like, like])
        if cat:
            sql += " AND category = ?"
            params.append(cat)
        sql += " ORDER BY id DESC"
        with get_db() as conn:
            rows = conn.execute(sql, params).fetchall()
        self.send_json(200, [dict(r) for r in rows])

    def handle_create_document(self) -> None:
        fields, files = self.parse_multipart()
        title = (fields.get("title") or "").strip()
        category = (fields.get("category") or "Administrasi").strip()
        description = (fields.get("description") or "").strip()
        gdrive_url = (fields.get("gdrive_url") or "").strip()
        if not title:
            raise ValueError("Judul dokumen wajib diisi.")
        file_path, file_name = save_uploaded_file(files.get("file"), DOCS_UPLOAD_DIR)
        if not file_path and not gdrive_url:
            raise ValueError("Unggah file dokumen atau sertakan link Google Drive.")
        with get_db() as conn:
            cur = conn.execute(
                """
                INSERT INTO documents (title, category, description, file_path, file_name, gdrive_url, uploaded_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (title, category, description, file_path, file_name, gdrive_url, "Admin Bengkel", now_iso()),
            )
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def handle_list_assignments(self) -> None:
        is_admin = self.get_current_admin() is not None
        with get_db() as conn:
            rows = conn.execute(
                """
                SELECT a.*,
                       (SELECT COUNT(*) FROM submissions s WHERE s.assignment_id = a.id) AS submission_count
                FROM assignments a
                ORDER BY a.due_date ASC, a.id DESC
                """
            ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            try:
                qs = json.loads(item.get("questions_json") or "[]")
            except json.JSONDecodeError:
                qs = []
            if not is_admin:
                # Hide answer keys from students before submission
                sanitized = []
                for q in qs:
                    q_copy = {k: v for k, v in q.items() if k not in ("correct", "answer_key")}
                    sanitized.append(q_copy)
                item["questions"] = sanitized
            else:
                item["questions"] = qs
            result.append(item)
        self.send_json(200, result)

    def handle_create_assignment(self) -> None:
        fields, files = self.parse_multipart()
        title = (fields.get("title") or "").strip()
        subject = (fields.get("subject") or "").strip()
        class_name = (fields.get("class_name") or "").strip()
        description = (fields.get("description") or "").strip()
        gdrive_url = (fields.get("gdrive_url") or "").strip()
        gform_url = (fields.get("gform_url") or "").strip()
        due_date = (fields.get("due_date") or "").strip()
        allow_late = 1 if fields.get("allow_late", "1") in ("1", "true", "on", "True") else 0
        task_type = (fields.get("task_type") or "upload").strip()
        if task_type not in ("upload", "mcq", "essay", "notes"):
            task_type = "upload"
        grading_mode = (fields.get("grading_mode") or "manual").strip()
        if grading_mode not in ("auto", "manual"):
            grading_mode = "manual"
        questions_json = fields.get("questions_json") or "[]"
        try:
            parsed_q = json.loads(questions_json)
            if not isinstance(parsed_q, list):
                parsed_q = []
        except json.JSONDecodeError:
            parsed_q = []
        if task_type in ("mcq", "essay") and not parsed_q:
            raise ValueError("Tambahkan minimal 1 pertanyaan untuk tugas Pilihan Ganda atau Essay.")
        if task_type == "mcq" and len(parsed_q) > 40:
            raise ValueError("Maksimal 40 butir soal untuk Pilihan Ganda.")
        if task_type == "essay" and len(parsed_q) > 10:
            raise ValueError("Maksimal 10 butir soal untuk Essay.")

        if not title or not subject or not class_name or not due_date:
            raise ValueError("Judul tugas, mata pelajaran, kelas, dan waktu jatuh tempo wajib diisi.")
        file_path, file_name = save_uploaded_file(files.get("file"), TASKS_UPLOAD_DIR)
        with get_db() as conn:
            cur = conn.execute(
                """
                INSERT INTO assignments (
                    title, subject, class_name, description, gdrive_url, gform_url,
                    file_path, file_name, due_date, allow_late, task_type, grading_mode, questions_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title,
                    subject,
                    class_name,
                    description,
                    gdrive_url,
                    gform_url,
                    file_path,
                    file_name,
                    due_date,
                    allow_late,
                    task_type,
                    grading_mode,
                    json.dumps(parsed_q, ensure_ascii=False),
                    now_iso(),
                ),
            )
            row = conn.execute("SELECT * FROM assignments WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def parse_docx_paragraphs(self, content: bytes) -> list[str]:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            xml_data = zf.read("word/document.xml")
        root = ET.fromstring(xml_data)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        lines = []
        for p in root.findall(".//w:p", ns):
            texts = [t.text or "" for t in p.findall(".//w:t", ns)]
            line = "".join(texts).strip()
            if line:
                lines.append(line)
        return lines

    def parse_xlsx_rows(self, content: bytes) -> list[list[str]]:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    parts = [t.text or "" for t in si.iter() if t.tag.endswith("}t")]
                    shared_strings.append("".join(parts))

            sheet_name = "xl/worksheets/sheet1.xml"
            if sheet_name not in zf.namelist():
                sheets = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
                if not sheets:
                    return []
                sheet_name = sheets[0]

            s_root = ET.fromstring(zf.read(sheet_name))
            rows_out: list[list[str]] = []
            for row_el in s_root.iter():
                if not row_el.tag.endswith("}row"):
                    continue
                row_vals: dict[int, str] = {}
                max_col = -1
                for cell in row_el:
                    if not cell.tag.endswith("}c"):
                        continue
                    ref = cell.attrib.get("r", "")
                    col_letters = re.match(r"^([A-Z]+)", ref)
                    if col_letters:
                        col_idx = 0
                        for ch in col_letters.group(1):
                            col_idx = col_idx * 26 + (ord(ch) - ord("A") + 1)
                        col_idx -= 1
                    else:
                        col_idx = max_col + 1
                    max_col = max(max_col, col_idx)

                    cell_type = cell.attrib.get("t", "")
                    val = ""
                    if cell_type == "inlineStr":
                        val = "".join(t.text or "" for t in cell.iter() if t.tag.endswith("}t"))
                    else:
                        v_el = next((c for c in cell if c.tag.endswith("}v")), None)
                        if v_el is not None and v_el.text is not None:
                            val = v_el.text
                            if cell_type == "s":
                                try:
                                    val = shared_strings[int(val)]
                                except (ValueError, IndexError):
                                    pass
                    row_vals[col_idx] = val.strip()
                if max_col >= 0:
                    rows_out.append([row_vals.get(i, "") for i in range(max_col + 1)])
            return rows_out

    def parse_questions_from_lines(self, lines: list[str], task_type: str) -> list[dict]:
        questions: list[dict] = []
        current: dict | None = None

        def flush():
            if current and current.get("question"):
                questions.append(current)

        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            m_opt = re.match(r"^([A-Da-d])[\.\)\:]\s*(.+)$", line)
            m_key = re.match(r"^(?:kunci|jawaban|kunci jawaban|answer)\s*[:\-]\s*(.+)$", line, re.IGNORECASE)
            m_num = re.match(r"^\d+[\.\)]\s*(.+)$", line)

            if m_opt and task_type == "mcq" and current is not None:
                opt_letter = m_opt.group(1).upper()
                current.setdefault("options", {"A": "", "B": "", "C": "", "D": ""})[opt_letter] = m_opt.group(2).strip()
            elif m_key and current is not None:
                val = m_key.group(1).strip()
                if task_type == "mcq":
                    m_letter = re.match(r"^([A-Da-d])\b", val)
                    if m_letter:
                        current["correct"] = m_letter.group(1).upper()
                else:
                    current["answer_key"] = val
            elif m_num:
                flush()
                if task_type == "mcq":
                    current = {"question": m_num.group(1).strip(), "options": {"A": "", "B": "", "C": "", "D": ""}, "correct": "A"}
                else:
                    current = {"question": m_num.group(1).strip(), "answer_key": ""}
            else:
                if current is None:
                    if task_type == "mcq":
                        current = {"question": line, "options": {"A": "", "B": "", "C": "", "D": ""}, "correct": "A"}
                    else:
                        current = {"question": line, "answer_key": ""}
                else:
                    current["question"] = f"{current['question']} {line}".strip()
        flush()
        return questions

    def parse_questions_from_table(self, rows: list[list[str]], task_type: str) -> list[dict]:
        questions: list[dict] = []
        for idx, r in enumerate(rows):
            cells = [c.strip() for c in r]
            if not any(cells):
                continue
            first_lower = cells[0].lower()
            if idx == 0 and any(h in first_lower for h in ("no", "soal", "pertanyaan", "question")):
                continue
            # Skip leading number column if cell[0] is digits
            if cells[0].isdigit() and len(cells) >= 2:
                cells = cells[1:]
            q_text = cells[0] if len(cells) > 0 else ""
            if not q_text:
                continue
            if task_type == "mcq":
                opt_a = cells[1] if len(cells) > 1 else ""
                opt_b = cells[2] if len(cells) > 2 else ""
                opt_c = cells[3] if len(cells) > 3 else ""
                opt_d = cells[4] if len(cells) > 4 else ""
                corr = (cells[5] if len(cells) > 5 else "A").upper()[:1]
                if corr not in ("A", "B", "C", "D"):
                    corr = "A"
                questions.append({
                    "question": q_text,
                    "options": {"A": opt_a, "B": opt_b, "C": opt_c, "D": opt_d},
                    "correct": corr,
                })
            else:
                ans_key = cells[1] if len(cells) > 1 else ""
                questions.append({"question": q_text, "answer_key": ans_key})
        return questions

    def handle_import_questions(self) -> None:
        fields, files = self.parse_multipart()
        task_type = (fields.get("task_type") or "mcq").strip()
        if task_type not in ("mcq", "essay"):
            task_type = "mcq"
        file_info = files.get("file")
        if not file_info or not file_info.get("content"):
            raise ValueError("Pilih file Word (.docx) atau Excel (.xlsx / .csv) terlebih dahulu.")

        fname = (file_info.get("filename") or "").lower()
        content = file_info["content"]
        if fname.endswith(".docx"):
            lines = self.parse_docx_paragraphs(content)
            questions = self.parse_questions_from_lines(lines, task_type)
        elif fname.endswith(".xlsx"):
            rows = self.parse_xlsx_rows(content)
            questions = self.parse_questions_from_table(rows, task_type)
        elif fname.endswith(".csv"):
            text = content.decode("utf-8-sig", errors="replace")
            rows = list(csv.reader(io.StringIO(text)))
            questions = self.parse_questions_from_table(rows, task_type)
        else:
            raise ValueError("Format file harus .docx (Word), .xlsx (Excel), atau .csv.")

        if not questions:
            raise ValueError("Tidak ada soal yang terbaca dari file. Periksa format soal pada file Anda.")
        self.send_json(200, {"questions": questions, "count": len(questions)})

    def build_docx_bytes(self, lines: list[str]) -> bytes:
        from xml.sax.saxutils import escape as xml_esc
        paras = "".join(
            f"<w:p><w:r><w:t>{xml_esc(line)}</w:t></w:r></w:p>" for line in lines
        )
        doc_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{paras}</w:body></w:document>"
        )
        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        )
        rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/>'
            "</Relationships>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", rels)
            zf.writestr("word/document.xml", doc_xml)
        return buf.getvalue()

    def build_xlsx_bytes(self, rows: list[list[str]]) -> bytes:
        from xml.sax.saxutils import escape as xml_esc
        def col_letter(idx: int) -> str:
            res = ""
            n = idx + 1
            while n > 0:
                n, rem = divmod(n - 1, 26)
                res = chr(65 + rem) + res
            return res

        sheet_rows = []
        for r_idx, row in enumerate(rows, start=1):
            cells = []
            for c_idx, val in enumerate(row):
                ref = f"{col_letter(c_idx)}{r_idx}"
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{xml_esc(str(val))}</t></is></c>')
            sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

        sheet_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>'
        )
        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Soal" sheetId="1" r:id="rId1"/></sheets></workbook>'
        )
        wb_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/></Relationships>'
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'
        )
        content_types = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types)
            zf.writestr("_rels/.rels", root_rels)
            zf.writestr("xl/workbook.xml", workbook_xml)
            zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
            zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        return buf.getvalue()

    def handle_download_template(self, query: dict) -> None:
        task_type = (query.get("type", ["mcq"])[0] or "mcq").strip()
        fmt = (query.get("format", ["xlsx"])[0] or "xlsx").strip().lower()
        if task_type not in ("mcq", "essay"):
            task_type = "mcq"

        if fmt == "docx":
            if task_type == "mcq":
                lines = [
                    "1. Apa fungsi utama busi pada sepeda motor?",
                    "A. Memercikkan bunga api di ruang bakar",
                    "B. Menyaring bahan bakar",
                    "C. Mendinginkan oli mesin",
                    "D. Mengatur putaran roda",
                    "Kunci: A",
                    "",
                    "2. Alat yang digunakan untuk mengukur tegangan aki adalah...",
                    "A. Jangka sorong",
                    "B. Multimeter",
                    "C. Kunci torsi",
                    "D. Feeler gauge",
                    "Kunci: B",
                ]
                fname = "Template_Soal_PG_SMK.docx"
            else:
                lines = [
                    "1. Jelaskan fungsi oli mesin pada sepeda motor!",
                    "Kunci: Melumasi komponen mesin yang bergerak dan membantu mendinginkan mesin",
                    "",
                    "2. Sebutkan 3 alat ukur yang sering digunakan di bengkel TBSM!",
                    "Kunci: Jangka sorong, mikrometer, multimeter",
                ]
                fname = "Template_Soal_Essay_SMK.docx"
            data = self.build_docx_bytes(lines)
            mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        else:
            if task_type == "mcq":
                rows = [
                    ["No", "Pertanyaan", "A", "B", "C", "D", "Kunci"],
                    ["1", "Apa fungsi utama busi pada sepeda motor?", "Memercikkan bunga api", "Menyaring bensin", "Mendinginkan oli", "Mengatur rem", "A"],
                    ["2", "Alat untuk mengukur tegangan aki adalah...", "Jangka sorong", "Multimeter", "Kunci torsi", "Feeler gauge", "B"],
                ]
                fname = "Template_Soal_PG_SMK.xlsx"
            else:
                rows = [
                    ["No", "Pertanyaan", "Kunci Jawaban"],
                    ["1", "Jelaskan fungsi oli mesin pada sepeda motor!", "Melumasi komponen mesin dan membantu mendinginkan mesin"],
                    ["2", "Sebutkan 3 alat ukur di bengkel TBSM!", "Jangka sorong, mikrometer, multimeter"],
                ]
                fname = "Template_Soal_Essay_SMK.xlsx"
            data = self.build_xlsx_bytes(rows)
            mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_bulk_delete_submissions(self) -> None:
        data = self.parse_json_body()
        ids = [int(x) for x in (data.get("ids") or []) if str(x).isdigit()]
        if not ids:
            raise ValueError("Pilih minimal satu tugas siswa untuk dihapus.")
        placeholders = ",".join("?" for _ in ids)
        with get_db() as conn:
            rows = conn.execute(f"SELECT file_path FROM submissions WHERE id IN ({placeholders})", ids).fetchall()
            for r in rows:
                if r["file_path"]:
                    self.remove_upload_file(r["file_path"])
            conn.execute(f"DELETE FROM submissions WHERE id IN ({placeholders})", ids)
        self.send_json(200, {"ok": True, "deleted": len(ids)})

    def task_applies_to_class(self, task_class: str, selected_class: str) -> bool:
        tc = normalize_class_label(task_class)
        sc = normalize_class_label(selected_class)
        if not tc or not sc:
            return True
        if "SEMUA" in tc or "ALL" in tc:
            return True
        sc_compact = compact_class_key(sc)
        tc_compact = compact_class_key(tc)
        if sc_compact and sc_compact in tc_compact:
            return True

        parts = sc.split()
        if len(parts) >= 3:
            grade, major, num = parts[0], parts[1], parts[2]
            has_grade = bool(re.search(rf"\b{re.escape(grade)}\b", tc))
            has_major = (major in tc) or ("TBSM" not in tc and has_grade)
            if has_grade and has_major:
                nums_in_tc = set(re.findall(r"\b(\d+)\b", tc))
                if not nums_in_tc or num in nums_in_tc:
                    return True
        elif all(re.search(rf"\b{re.escape(p)}\b", tc) for p in parts):
            return True
        return False

    def handle_list_students(self, query: dict) -> None:
        class_name = (query.get("class_name", [""])[0] or "").strip()
        if not class_name:
            return self.send_json(200, {"students": [], "assignments": [], "unmatched_submissions": []})

        target_cls_compact = compact_class_key(class_name)
        is_admin = self.get_current_admin() is not None
        with get_db() as conn:
            all_stu_rows = conn.execute(
                "SELECT * FROM students ORDER BY absent_no ASC, name ASC"
            ).fetchall()
            stu_rows = [r for r in all_stu_rows if compact_class_key(r["class_name"]) == target_cls_compact]
            all_tasks = conn.execute(
                "SELECT id, title, subject, class_name, due_date FROM assignments ORDER BY due_date ASC, id DESC"
            ).fetchall()
            # Prefer graded submissions first, then latest submission
            subs = conn.execute(
                """
                SELECT id, assignment_id, student_name, student_nis, student_class, score, is_late, submitted_at
                FROM submissions
                ORDER BY (score IS NOT NULL) DESC, id DESC
                """
            ).fetchall()

        sub_dicts = [dict(s) for s in subs]
        for sd in sub_dicts:
            sd["_cls"] = compact_class_key(sd["student_class"])
            sd["_nis"] = normalize_nis_key(sd["student_nis"])
            sd["_name"] = normalize_name_key(sd["student_name"])

        by_cls_nis: dict[tuple[int, str, str], dict] = {}
        by_global_nis: dict[tuple[int, str], dict] = {}
        by_cls_name: dict[tuple[int, str, str], dict] = {}
        subs_in_class_by_task: dict[int, list[dict]] = {}

        for sd in sub_dicts:
            aid = sd["assignment_id"]
            if sd["_nis"]:
                k_cn = (aid, sd["_cls"], sd["_nis"])
                if k_cn not in by_cls_nis:
                    by_cls_nis[k_cn] = sd
                if len(sd["_nis"]) >= 3 and (aid, sd["_nis"]) not in by_global_nis:
                    by_global_nis[(aid, sd["_nis"])] = sd
            if sd["_name"]:
                k_cname = (aid, sd["_cls"], sd["_name"])
                if k_cname not in by_cls_name:
                    by_cls_name[k_cname] = sd
            if sd["_cls"] == target_cls_compact:
                subs_in_class_by_task.setdefault(aid, []).append(sd)

        task_map = {t["id"]: dict(t) for t in all_tasks}
        relevant_task_ids: set[int] = {
            t["id"] for t in all_tasks if self.task_applies_to_class(t["class_name"], class_name)
        }
        # Always include tasks that already have submissions from this class
        relevant_task_ids.update(aid for aid in subs_in_class_by_task.keys() if aid in task_map)
        # Cocokkan terhadap SEMUA tugas: siswa bisa saja mengumpulkan tugas yang
        # kelasnya tidak persis sama dengan kelasnya di daftar absen.
        match_task_ids: set[int] = set(task_map)

        matched_sub_ids: set[int] = set()
        # First pass: exact normalized NIS or Name matches
        exact_matches: dict[tuple[int, int], dict] = {}
        for st in stu_rows:
            s_nis = normalize_nis_key(st["nis"])
            s_name = normalize_name_key(st["name"])
            for aid in match_task_ids:
                matched = by_cls_nis.get((aid, target_cls_compact, s_nis)) if s_nis else None
                if not matched and s_nis and len(s_nis) >= 3:
                    matched = by_global_nis.get((aid, s_nis))
                if not matched and s_name:
                    matched = by_cls_name.get((aid, target_cls_compact, s_name))
                if matched:
                    exact_matches[(st["id"], aid)] = matched
                    matched_sub_ids.add(matched["id"])

        # Second pass: fuzzy/partial name matching for remaining unmatched submissions in the same class
        for st in stu_rows:
            s_name = normalize_name_key(st["name"])
            if not s_name:
                continue
            for aid in match_task_ids:
                if (st["id"], aid) in exact_matches:
                    continue
                best_sub = None
                best_score = 0.0
                for cand in subs_in_class_by_task.get(aid, []):
                    if cand["id"] in matched_sub_ids:
                        continue
                    sim = names_fuzzy_match(s_name, cand["_name"])
                    if sim >= 0.78 and sim > best_score:
                        best_score = sim
                        best_sub = cand
                if best_sub:
                    exact_matches[(st["id"], aid)] = best_sub
                    matched_sub_ids.add(best_sub["id"])

        # Third pass: selamatkan pengumpulan yang terkirim ke kelas yang salah
        # (misal siswa XI TBSM 1 memilih "X TBSM 1" saat mengumpulkan tugas).
        # Dicocokkan lewat NIS yang unik di seluruh sekolah, lalu nama yang unik.
        roster_nis_count: dict[str, int] = {}
        roster_name_count: dict[str, int] = {}
        for st in all_stu_rows:
            n_key = normalize_nis_key(st["nis"])
            if n_key:
                roster_nis_count[n_key] = roster_nis_count.get(n_key, 0) + 1
            nm_key = normalize_name_key(st["name"])
            if nm_key:
                roster_name_count[nm_key] = roster_name_count.get(nm_key, 0) + 1

        subs_by_task: dict[int, list[dict]] = {}
        for sd in sub_dicts:
            subs_by_task.setdefault(sd["assignment_id"], []).append(sd)

        for st in stu_rows:
            s_nis = normalize_nis_key(st["nis"])
            s_name = normalize_name_key(st["name"])
            for aid in match_task_ids:
                if (st["id"], aid) in exact_matches:
                    continue
                candidates = [c for c in subs_by_task.get(aid, []) if c["id"] not in matched_sub_ids]
                if not candidates:
                    continue
                chosen = None
                if s_nis and roster_nis_count.get(s_nis) == 1:
                    chosen = next((c for c in candidates if c["_nis"] == s_nis), None)
                if not chosen and s_name and roster_name_count.get(s_name) == 1:
                    chosen = next((c for c in candidates if c["_name"] == s_name), None)
                if not chosen and s_name:
                    best_score = 0.0
                    for cand in candidates:
                        # Kelas sama sudah ditangani pass kedua, jadi fokus lintas kelas.
                        if cand["_cls"] == target_cls_compact:
                            continue
                        sim = names_fuzzy_match(s_name, cand["_name"])
                        if sim >= 0.92 and sim > best_score:
                            best_score = sim
                            chosen = cand
                if chosen:
                    exact_matches[(st["id"], aid)] = chosen
                    matched_sub_ids.add(chosen["id"])

        # Tugas yang punya pengumpulan cocok tetap ditampilkan walau kelas tugasnya
        # tidak persis sama dengan kelas siswa.
        relevant_task_ids.update(aid for (_, aid) in exact_matches.keys() if aid in task_map)

        relevant_tasks = [dict(t) for t in all_tasks if t["id"] in relevant_task_ids]
        task_applies = {
            t["id"]: self.task_applies_to_class(t["class_name"], class_name) for t in relevant_tasks
        }

        students_out = []
        for st in stu_rows:
            task_statuses = []
            for t in relevant_tasks:
                matched_sub = exact_matches.get((st["id"], t["id"]))
                task_statuses.append({
                    "assignment_id": t["id"],
                    "submitted": matched_sub is not None,
                    "score": matched_sub["score"] if matched_sub else None,
                    "is_late": bool(matched_sub["is_late"]) if matched_sub else False,
                    "applies": task_applies.get(t["id"], True),
                })
            entry = {
                "absent_no": st["absent_no"],
                "name": st["name"],
                "class_name": st["class_name"],
                "task_statuses": task_statuses,
            }
            if is_admin:
                entry["id"] = st["id"]
                entry["nis"] = st["nis"]
            students_out.append(entry)

        unmatched_out = []
        if is_admin:
            for aid, cands in subs_in_class_by_task.items():
                t_info = task_map.get(aid, {})
                for cand in cands:
                    if cand["id"] not in matched_sub_ids:
                        unmatched_out.append({
                            "submission_id": cand["id"],
                            "assignment_title": t_info.get("title", ""),
                            "student_name": cand["student_name"],
                            "student_nis": cand["student_nis"],
                            "score": cand["score"],
                        })

        self.send_json(
            200,
            {
                "students": students_out,
                "assignments": relevant_tasks,
                "unmatched_submissions": unmatched_out,
            },
        )

    def handle_create_student(self) -> None:
        data = self.parse_json_body()
        absent_no = int(data.get("absent_no") or 1)
        nis = (data.get("nis") or "").strip()
        name = re.sub(r"\s+", " ", (data.get("name") or "").strip())
        class_name = normalize_class_label(data.get("class_name") or "")
        if not name or not class_name:
            raise ValueError("Nama siswa dan kelas wajib diisi.")
        with get_db() as conn:
            cur = conn.execute(
                "INSERT INTO students (absent_no, nis, name, class_name, created_at) VALUES (?, ?, ?, ?, ?)",
                (absent_no, nis, name, class_name, now_iso()),
            )
            row = conn.execute("SELECT * FROM students WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def handle_download_student_template(self) -> None:
        rows = [
            ["No Absen", "NIS", "Nama Siswa", "Kelas"],
            ["1", "1001", "Ahmad Pratama", "X TBSM 1"],
            ["2", "1002", "Budi Santoso", "X TBSM 1"],
            ["3", "1003", "Citra Lestari", "X TBSM 2"],
        ]
        data = self.build_xlsx_bytes(rows)
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Disposition", 'attachment; filename="Template_Data_Siswa_SMK.xlsx"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_download_inventory_template(self) -> None:
        rows = [
            ["Kode Barang", "Nama Barang", "Kategori", "Jumlah", "Satuan", "Kondisi", "Lokasi", "Keterangan"],
            ["BRG-001", "Kunci Ring Pas 8-24mm", "Alat Tangan", "5", "Set", "Baik", "Rak A1", "Set kunci bengkel"],
            ["BRG-002", "Multimeter Digital", "Alat Ukur", "3", "Unit", "Baik", "Lemari Alat Ukur", "Untuk praktik kelistrikan"],
        ]
        data = self.build_xlsx_bytes(rows)
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Disposition", 'attachment; filename="Template_Data_Barang_Bengkel.xlsx"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_import_inventory(self) -> None:
        _, files = self.parse_multipart()
        file_info = files.get("file")
        if not file_info or not file_info.get("content"):
            raise ValueError("Pilih file Excel (.xlsx atau .csv) terlebih dahulu.")
        fname = (file_info.get("filename") or "").lower()
        content = file_info["content"]
        if fname.endswith(".xlsx"):
            rows = self.parse_xlsx_rows(content)
        elif fname.endswith(".csv"):
            text = content.decode("utf-8-sig", errors="replace")
            rows = list(csv.reader(io.StringIO(text)))
        else:
            raise ValueError("Format file harus .xlsx (Excel) atau .csv.")

        imported = 0
        ts = now_iso()
        with get_db() as conn:
            for idx, r in enumerate(rows):
                cells = [c.strip() for c in r]
                if not any(cells):
                    continue
                first_lower = cells[0].lower()
                second_lower = (cells[1] if len(cells) > 1 else "").lower()
                if idx == 0 and any(h in first_lower or h in second_lower for h in ("kode", "nama barang", "kategori")):
                    continue
                code = (cells[0] if len(cells) > 0 else "").strip()
                name = re.sub(r"\s+", " ", (cells[1] if len(cells) > 1 else "").strip())
                if not name:
                    continue
                if not code:
                    code = f"BRG-{secrets.token_hex(3).upper()}"
                category = (cells[2] if len(cells) > 2 and cells[2] else "Alat Tangan").strip()
                try:
                    quantity = max(0, int(float(cells[3]))) if len(cells) > 3 and cells[3] else 1
                except ValueError:
                    quantity = 1
                unit = (cells[4] if len(cells) > 4 and cells[4] else "Unit").strip()
                condition = (cells[5] if len(cells) > 5 and cells[5] else "Baik").strip()
                location = (cells[6] if len(cells) > 6 else "").strip()
                notes = (cells[7] if len(cells) > 7 else "").strip()

                existing = conn.execute("SELECT id FROM inventory WHERE code = ?", (code,)).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE inventory SET name = ?, category = ?, quantity = ?, unit = ?, condition = ?, location = ?, notes = ?, updated_at = ? WHERE id = ?",
                        (name, category, quantity, unit, condition, location, notes, ts, existing["id"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO inventory (code, name, category, quantity, unit, condition, location, notes, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (code, name, category, quantity, unit, condition, location, notes, ts),
                    )
                imported += 1
        self.send_json(200, {"ok": True, "imported": imported})

    def handle_import_students(self) -> None:
        _, files = self.parse_multipart()
        file_info = files.get("file")
        if not file_info or not file_info.get("content"):
            raise ValueError("Pilih file Excel (.xlsx atau .csv) terlebih dahulu.")
        fname = (file_info.get("filename") or "").lower()
        content = file_info["content"]
        if fname.endswith(".xlsx"):
            rows = self.parse_xlsx_rows(content)
        elif fname.endswith(".csv"):
            text = content.decode("utf-8-sig", errors="replace")
            rows = list(csv.reader(io.StringIO(text)))
        else:
            raise ValueError("Format file harus .xlsx (Excel) atau .csv.")

        imported = 0
        with get_db() as conn:
            for idx, r in enumerate(rows):
                cells = [c.strip() for c in r]
                if not any(cells):
                    continue
                first_lower = cells[0].lower()
                if idx == 0 and any(h in first_lower for h in ("absen", "no", "nis", "nama")):
                    continue
                try:
                    absent_no = int(float(cells[0])) if cells[0] else (imported + 1)
                except ValueError:
                    absent_no = imported + 1
                nis = (cells[1] if len(cells) > 1 else "").strip()
                if nis.endswith(".0"):
                    nis = nis[:-2]
                name = re.sub(r"\s+", " ", (cells[2] if len(cells) > 2 else "").strip())
                class_name = normalize_class_label(cells[3] if len(cells) > 3 else "")
                if not name or not class_name:
                    continue
                existing = None
                if nis:
                    existing = conn.execute(
                        "SELECT id FROM students WHERE nis = ? AND class_name = ?", (nis, class_name)
                    ).fetchone()
                if not existing:
                    existing = conn.execute(
                        "SELECT id FROM students WHERE LOWER(name) = LOWER(?) AND class_name = ?", (name, class_name)
                    ).fetchone()
                if existing:
                    conn.execute(
                        "UPDATE students SET absent_no = ?, nis = ?, name = ? WHERE id = ?",
                        (absent_no, nis, name, existing["id"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO students (absent_no, nis, name, class_name, created_at) VALUES (?, ?, ?, ?, ?)",
                        (absent_no, nis, name, class_name, now_iso()),
                    )
                imported += 1
        if imported == 0:
            raise ValueError("Tidak ada data siswa valid yang terbaca. Pastikan kolom: No Absen | NIS | Nama Siswa | Kelas.")
        self.send_json(200, {"ok": True, "imported": imported})

    def handle_update_assignment(self, task_id: int) -> None:
        data = self.parse_json_body()
        with get_db() as conn:
            existing = conn.execute("SELECT * FROM assignments WHERE id = ?", (task_id,)).fetchone()
            if not existing:
                return self.send_json(404, {"error": "Tugas tidak ditemukan."})
            questions_val = existing["questions_json"]
            if "questions" in data and isinstance(data["questions"], list):
                questions_val = json.dumps(data["questions"], ensure_ascii=False)
            conn.execute(
                """
                UPDATE assignments
                SET title = ?, subject = ?, class_name = ?, description = ?, gdrive_url = ?, gform_url = ?,
                    due_date = ?, allow_late = ?, task_type = ?, grading_mode = ?, questions_json = ?
                WHERE id = ?
                """,
                (
                    (data.get("title") or existing["title"]).strip(),
                    (data.get("subject") or existing["subject"]).strip(),
                    (data.get("class_name") or existing["class_name"]).strip(),
                    (data.get("description") if data.get("description") is not None else existing["description"]).strip(),
                    (data.get("gdrive_url") if data.get("gdrive_url") is not None else existing["gdrive_url"]).strip(),
                    (data.get("gform_url") if data.get("gform_url") is not None else existing["gform_url"]).strip(),
                    (data.get("due_date") or existing["due_date"]).strip(),
                    1 if data.get("allow_late", existing["allow_late"]) else 0,
                    (data.get("task_type") or existing["task_type"]).strip(),
                    (data.get("grading_mode") or existing["grading_mode"]).strip(),
                    questions_val,
                    task_id,
                ),
            )
            row = conn.execute("SELECT * FROM assignments WHERE id = ?", (task_id,)).fetchone()
        self.send_json(200, dict(row))

    def handle_list_submissions(self, query: dict) -> None:
        admin = self.get_current_admin()
        assignment_id = query.get("assignment_id", [""])[0]
        class_name = (query.get("class_name", [""])[0] or "").strip()
        lookup = (query.get("nis", [""])[0] or query.get("q", [""])[0] or "").strip()

        # Public/student can check their own submissions by Nama or NIS, or Admin sees all
        if not admin and not lookup:
            return self.send_json(401, {"error": "Login Admin diperlukan untuk melihat seluruh pengumpulan tugas."})

        sql = """
            SELECT s.id, s.assignment_id, s.student_name, s.student_nis, s.student_class,
                   s.submission_type, s.file_path, s.file_name, s.gdrive_url, s.gform_confirmed,
                   s.notes, s.submitted_at, s.is_late, s.score, s.feedback, s.grading_status,
                   a.title AS assignment_title, a.subject AS assignment_subject,
                   a.due_date AS assignment_due_date, a.task_type, a.grading_mode
            FROM submissions s
            JOIN assignments a ON a.id = s.assignment_id
            WHERE 1=1
        """
        params: list = []
        if assignment_id:
            sql += " AND s.assignment_id = ?"
            params.append(int(assignment_id))
        if admin and class_name:
            sql += " AND UPPER(TRIM(s.student_class)) = UPPER(TRIM(?))"
            params.append(class_name)
        if not admin and lookup:
            sql += " AND (s.student_nis = ? OR LOWER(s.student_name) LIKE LOWER(?))"
            params.extend([lookup, f"%{lookup}%"])
        sql += " ORDER BY s.id DESC"
        with get_db() as conn:
            rows = conn.execute(sql, params).fetchall()
        self.send_json(200, [dict(r) for r in rows])

    def handle_get_submission_detail(self, sub_id: int, query: dict) -> None:
        admin = self.get_current_admin()
        lookup = (query.get("nis", [""])[0] or query.get("q", [""])[0] or "").strip()
        with get_db() as conn:
            row = conn.execute(
                """
                SELECT s.*, a.title AS assignment_title, a.subject AS assignment_subject,
                       a.due_date AS assignment_due_date, a.task_type, a.grading_mode, a.questions_json
                FROM submissions s
                JOIN assignments a ON a.id = s.assignment_id
                WHERE s.id = ?
                """,
                (sub_id,),
            ).fetchone()
        if not row:
            return self.send_json(404, {"error": "Data pengumpulan tidak ditemukan."})
        item = dict(row)
        if not admin:
            matches = bool(
                lookup
                and (
                    item["student_nis"].strip().lower() == lookup.lower()
                    or lookup.lower() in item["student_name"].strip().lower()
                )
            )
            if not matches:
                return self.send_json(401, {"error": "Akses detail penilaian memerlukan Login Admin atau pencarian Nama/NIS yang sesuai."})
            # Strip answer keys for non-admin detail view if needed? Wait: feedback/grading_detail already shows explanation after grading
        self.send_json(200, item)

    def get_gemini_api_key(self, conn: sqlite3.Connection) -> str:
        env_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
        if env_key:
            return env_key
        row = conn.execute("SELECT value FROM settings WHERE key = 'gemini_api_key'").fetchone()
        return (row["value"] if row else "").strip()

    def handle_get_ai_setting(self) -> None:
        with get_db() as conn:
            key = self.get_gemini_api_key(conn)
        masked = f"...{key[-6:]}" if len(key) > 6 else ("Tersimpan" if key else "")
        self.send_json(200, {"configured": bool(key), "masked": masked})

    def handle_save_ai_setting(self) -> None:
        data = self.parse_json_body()
        api_key = (data.get("gemini_api_key") or "").strip()
        with get_db() as conn:
            if api_key:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('gemini_api_key', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (api_key,),
                )
            else:
                conn.execute("DELETE FROM settings WHERE key = 'gemini_api_key'")
        self.send_json(200, {"ok": True, "configured": bool(api_key)})

    def handle_get_gdrive_setting(self) -> None:
        with get_db() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'gdrive_webapp_url'").fetchone()
        url = (row["value"] if row else "").strip()
        self.send_json(200, {"enabled": bool(url), "webapp_url": url})

    def handle_save_gdrive_setting(self) -> None:
        data = self.parse_json_body()
        webapp_url = (data.get("webapp_url") or "").strip()
        if webapp_url and not webapp_url.startswith("https://script.google.com/"):
            raise ValueError("URL harus berupa Google Apps Script Web App (https://script.google.com/...).")
        with get_db() as conn:
            if webapp_url:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('gdrive_webapp_url', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (webapp_url,),
                )
            else:
                conn.execute("DELETE FROM settings WHERE key = 'gdrive_webapp_url'")
        self.send_json(200, {"ok": True, "enabled": bool(webapp_url), "webapp_url": webapp_url})

    def handle_sidang_upload_gdrive(self, sid: int) -> None:
        with get_db() as conn:
            row = conn.execute("SELECT pdf_path, pdf_name, gdrive_url FROM sidang_submissions WHERE id = ?", (sid,)).fetchone()
            if not row:
                return self.send_json(404, {"error": "Data sidang tidak ditemukan."})
            if row["gdrive_url"]:
                return self.send_json(200, {"ok": True, "gdrive_url": row["gdrive_url"], "already": True})
            pdf_path = row["pdf_path"]
            if not pdf_path:
                raise ValueError("File PDF tidak ditemukan di server.")
            # Resolve local file
            rel = pdf_path.lstrip("/")
            local_file = BASE_DIR / rel if not Path(pdf_path).is_absolute() else Path(pdf_path)
            if not local_file.exists():
                # try uploads path
                local_file = BASE_DIR / pdf_path.lstrip("/")
            if not local_file.exists():
                raise ValueError("File PDF tidak ditemukan di server.")
            gdrive_url_setting = ""
            with get_db() as c2:
                r = c2.execute("SELECT value FROM settings WHERE key = 'gdrive_webapp_url'").fetchone()
                gdrive_url_setting = (r["value"] if r else "").strip()
            if not gdrive_url_setting:
                raise ValueError("URL Google Drive Web App belum diatur. Set dulu di pengaturan.")
            content = local_file.read_bytes()
            import base64
            b64 = base64.b64encode(content).decode("ascii")
            payload = json.dumps({
                "filename": row["pdf_name"] or local_file.name,
                "mimeType": "application/pdf",
                "data": b64,
                "studentName": "Sidang",
                "studentClass": "",
            }).encode("utf-8")
            req = urllib.request.Request(
                gdrive_url_setting,
                data=payload,
                headers={"Content-Type": "text/plain;charset=utf-8"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except Exception as exc:
                raise ValueError(f"Gagal upload ke Google Drive: {exc}")
            url = data.get("url") or ""
            if not url:
                raise ValueError("Google Drive tidak mengembalikan URL file.")
            with get_db() as conn2:
                conn2.execute("UPDATE sidang_submissions SET gdrive_url = ? WHERE id = ?", (url, sid))
            self.send_json(200, {"ok": True, "gdrive_url": url})

    def grade_essay_with_gemini(self, api_key: str, questions: list, answers: list) -> tuple[int, str, list] | None:
        items_text = []
        for idx, q in enumerate(questions):
            q_text = q.get("question", "")
            key_text = q.get("answer_key", "")
            ans_text = answers[idx] if idx < len(answers) else ""
            items_text.append(
                f"Soal {idx + 1}: {q_text}\nKunci/Indikator Benar: {key_text}\nJawaban Siswa: {ans_text}"
            )
        prompt = (
            "Anda adalah guru bengkel TBSM SMK INDUSTRI NASIONAL 1. "
            "Nilai ketepatan jawaban siswa dibanding soal dan kunci/indikator jawaban benar pada skala 0-100. "
            "Balas HANYA JSON valid dengan format: "
            "{\"score\": <angka 0-100>, \"feedback\": \"<komentar singkat max 2 kalimat>\", "
            "\"details\": [{\"no\": 1, \"score\": <0-100>, \"similarity_pct\": <0-100>, \"reason\": \"<alasan kenapa mendapat nilai tersebut dan poin yang kurang>\"}]}.\n\n"
            + "\n\n".join(items_text)
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={urllib.parse.quote(api_key)}"
        payload = json.dumps(
            {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
            }
        ).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)
            score = max(0, min(100, int(round(float(parsed["score"])))))
            feedback = str(parsed.get("feedback") or "Dinilai otomatis oleh AI Gemini.").strip()
            raw_details = parsed.get("details") if isinstance(parsed.get("details"), list) else []
            details = []
            for idx, q in enumerate(questions):
                d = raw_details[idx] if idx < len(raw_details) and isinstance(raw_details[idx], dict) else {}
                q_sc = int(round(float(d.get("score", score))))
                sim_pct = int(round(float(d.get("similarity_pct", q_sc))))
                details.append({
                    "no": idx + 1,
                    "question": q.get("question", ""),
                    "answer_key": q.get("answer_key", ""),
                    "student_answer": answers[idx] if idx < len(answers) else "",
                    "score": q_sc,
                    "similarity_pct": sim_pct,
                    "formula": f"Evaluasi AI Gemini: Tingkat kemiripan & ketepatan makna {sim_pct}% → Skor {q_sc}/100",
                    "reason": str(d.get("reason") or feedback),
                })
            return score, f"Koreksi Otomatis AI: {feedback}", details
        except Exception:
            return None

    def grade_essay_rubric(self, questions: list, answers: list) -> tuple[int, str, list]:
        if not questions:
            return 0, "Tidak ada soal essay.", []
        scores = []
        details = []
        for idx, q in enumerate(questions):
            raw_key = (q.get("answer_key") or "").strip()
            key_text = raw_key.lower()
            raw_ans = (answers[idx] if idx < len(answers) else "").strip()
            ans_text = raw_ans.lower()
            matched = []
            missing = []
            kw_pct = 0
            sim_pct = 0
            if not ans_text:
                q_score = 0
                formula = "Jawaban kosong → Skor 0/100"
                reason = "Siswa tidak mengisi jawaban (0%)."
            elif not key_text:
                q_score = 80 if len(ans_text.split()) >= 5 else 50
                sim_pct = q_score
                formula = f"Tanpa kunci khusus: dinilai dari kelengkapan ({len(ans_text.split())} kata) → Skor {q_score}/100"
                reason = f"Dinilai dari kelengkapan jawaban ({len(ans_text.split())} kata)."
            else:
                key_words = {w for w in re.findall(r"[a-z0-9]{3,}", key_text)}
                ans_words = {w for w in re.findall(r"[a-z0-9]{3,}", ans_text)}
                matched = sorted(key_words & ans_words)
                missing = sorted(key_words - ans_words)
                keyword_ratio = (len(matched) / len(key_words)) if key_words else 0.0
                seq_ratio = difflib.SequenceMatcher(None, key_text, ans_text).ratio()
                kw_pct = int(round(keyword_ratio * 100))
                sim_pct = int(round(seq_ratio * 100))
                combined = min(1.0, (0.7 * keyword_ratio) + (0.3 * seq_ratio))
                q_score = int(round(combined * 100.0))
                formula = f"Bobot Kata Kunci (70% × {kw_pct}%) + Kemiripan Teks (30% × {sim_pct}%) = {q_score}/100"
                reason = (
                    f"Kata kunci cocok: {len(matched)} dari {len(key_words)} ({kw_pct}%). "
                    f"Kemiripan kalimat (similarity): {sim_pct}%."
                )
            scores.append(float(q_score))
            details.append({
                "no": idx + 1,
                "question": q.get("question", ""),
                "answer_key": raw_key,
                "student_answer": raw_ans,
                "score": q_score,
                "similarity_pct": sim_pct if key_text else q_score,
                "keyword_pct": kw_pct,
                "matched_keywords": matched[:8],
                "missing_keywords": missing[:8],
                "formula": formula,
                "reason": reason,
            })
        final_score = int(round(sum(scores) / len(scores)))
        avg_sim = int(round(sum(d["similarity_pct"] for d in details) / len(details)))
        score_parts = " + ".join(str(int(s)) for s in scores)
        fb = (
            f"Rata-rata skor: ({score_parts}) / {len(scores)} = {final_score}. "
            f"Rata-rata similarity dengan kunci jawaban: {avg_sim}%."
        )
        return final_score, fb, details

    def auto_grade_submission(self, conn: sqlite3.Connection, task: sqlite3.Row, answers: list) -> tuple[int | None, str, str, list]:
        if task["grading_mode"] != "auto":
            return None, "", "pending_manual", []
        try:
            questions = json.loads(task["questions_json"] or "[]")
        except json.JSONDecodeError:
            questions = []

        if task["task_type"] == "mcq" and questions:
            correct_count = 0
            details = []
            max_pts = round(100 / len(questions), 1)
            for idx, q in enumerate(questions):
                ans = str(answers[idx] if idx < len(answers) else "").strip().upper()
                correct = str(q.get("correct") or "").strip().upper()
                is_ok = bool(ans and ans == correct)
                if is_ok:
                    correct_count += 1
                details.append({
                    "no": idx + 1,
                    "question": q.get("question", ""),
                    "student_answer": ans or "-",
                    "correct_answer": correct,
                    "is_correct": is_ok,
                    "score": 100 if is_ok else 0,
                    "similarity_pct": 100 if is_ok else 0,
                    "formula": f"{'Cocok tepat' if is_ok else 'Tidak cocok'} dengan kunci ({correct}) → +{max_pts if is_ok else 0} dari {max_pts} poin",
                    "reason": f"Benar (+{max_pts} poin)." if is_ok else f"Salah (memilih {ans or '-'}, seharusnya {correct}).",
                })
            score = int(round((correct_count / len(questions)) * 100))
            fb = f"Benar {correct_count} dari {len(questions)} soal → ({correct_count}/{len(questions)}) × 100 = {score}."
            return score, fb, "auto_graded", details

        if task["task_type"] == "essay" and questions:
            api_key = self.get_gemini_api_key(conn)
            if api_key:
                ai_res = self.grade_essay_with_gemini(api_key, questions, answers)
                if ai_res is not None:
                    return ai_res[0], ai_res[1], "auto_graded", ai_res[2]
            sc, fb, details = self.grade_essay_rubric(questions, answers)
            return sc, fb, "auto_graded", details

        return None, "", "pending_manual", []

    def handle_create_submission(self) -> None:
        fields, files = self.parse_multipart()
        assignment_id = int(fields.get("assignment_id") or 0)
        student_name = re.sub(r"\s+", " ", (fields.get("student_name") or "").strip())
        student_nis = (fields.get("student_nis") or "").strip()
        student_class = normalize_class_label(fields.get("student_class") or "")
        gdrive_url = (fields.get("gdrive_url") or "").strip()
        gform_confirmed = 1 if fields.get("gform_confirmed") in ("1", "true", "on", "True") else 0
        notes = (fields.get("notes") or "").strip()
        answers_raw = fields.get("answers_json") or "[]"
        try:
            answers = json.loads(answers_raw)
            if not isinstance(answers, list):
                answers = []
        except json.JSONDecodeError:
            answers = []

        if not assignment_id or not student_name or not student_nis or not student_class:
            raise ValueError("Tugas, Nama Siswa, NIS, dan Kelas wajib diisi.")

        with get_db() as conn:
            has_students = conn.execute("SELECT 1 FROM students LIMIT 1").fetchone()
            if has_students:
                nis_key = normalize_nis_key(student_nis)
                matched = None
                for st_row in conn.execute("SELECT name, nis FROM students").fetchall():
                    if normalize_nis_key(st_row["nis"] or "") == nis_key and nis_key:
                        matched = st_row
                        break
                if not matched:
                    raise ValueError("Verifikasi gagal: NIS tidak terdaftar di Data Siswa.")
                if re.sub(r"\s+", " ", (matched["name"] or "").strip()).lower() != student_name.lower():
                    raise ValueError("Verifikasi gagal: Nama Siswa tidak sesuai dengan NIS yang terdaftar.")

            task = conn.execute("SELECT * FROM assignments WHERE id = ?", (assignment_id,)).fetchone()
            if not task:
                raise ValueError("Tugas tidak ditemukan.")

            sub_nis_key = normalize_nis_key(student_nis)
            for ex_sub in conn.execute("SELECT student_nis FROM submissions WHERE assignment_id = ?", (assignment_id,)).fetchall():
                if normalize_nis_key(ex_sub["student_nis"] or "") == sub_nis_key and sub_nis_key:
                    raise ValueError("Anda sudah mengerjakan dan mengirim tugas ini. Jawaban hanya dapat dilihat, tidak dapat dikirim ulang.")

            current_time = now_iso()
            is_late = 1 if current_time > task["due_date"] else 0
            if is_late and not task["allow_late"]:
                raise ValueError("Batas waktu pengumpulan (jatuh tempo) tugas ini sudah berakhir dan pengumpulan telah ditutup.")

            file_path, file_name = save_uploaded_file(files.get("file"), SUBMISSIONS_UPLOAD_DIR)
            if task["task_type"] in ("mcq", "essay"):
                if not any(str(a).strip() for a in answers):
                    raise ValueError("Harap isi jawaban soal terlebih dahulu sebelum mengirim.")
                sub_type = task["task_type"]
            else:
                if not file_path and not gdrive_url and not gform_confirmed:
                    raise ValueError("Lampirkan file tugas, link Google Drive, atau centang konfirmasi pengisian Google Form.")
                if file_path and gdrive_url:
                    sub_type = "file+gdrive"
                elif file_path:
                    sub_type = "file"
                elif gdrive_url:
                    sub_type = "gdrive"
                else:
                    sub_type = "gform"

            score, feedback, grading_status, grading_details = self.auto_grade_submission(conn, task, answers)

            cur = conn.execute(
                """
                INSERT INTO submissions (
                    assignment_id, student_name, student_nis, student_class,
                    submission_type, file_path, file_name, gdrive_url, gform_confirmed,
                    notes, answers_json, submitted_at, is_late, score, feedback, grading_status, grading_detail_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    assignment_id,
                    student_name,
                    student_nis,
                    student_class,
                    sub_type,
                    file_path,
                    file_name,
                    gdrive_url,
                    gform_confirmed,
                    notes,
                    json.dumps(answers, ensure_ascii=False),
                    current_time,
                    is_late,
                    score,
                    feedback,
                    grading_status,
                    json.dumps(grading_details, ensure_ascii=False),
                ),
            )
            row = conn.execute("SELECT * FROM submissions WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def handle_grade_submission(self, sub_id: int) -> None:
        data = self.parse_json_body()
        score = data.get("score")
        score_val = int(score) if score not in (None, "") else None
        if score_val is not None and (score_val < 0 or score_val > 100):
            raise ValueError("Nilai harus antara 0 sampai 100.")
        feedback = (data.get("feedback") or "").strip()
        with get_db() as conn:
            existing = conn.execute("SELECT id FROM submissions WHERE id = ?", (sub_id,)).fetchone()
            if not existing:
                return self.send_json(404, {"error": "Data pengumpulan tidak ditemukan."})
            conn.execute("UPDATE submissions SET score = ?, feedback = ? WHERE id = ?", (score_val, feedback, sub_id))
            row = conn.execute("SELECT * FROM submissions WHERE id = ?", (sub_id,)).fetchone()
        self.send_json(200, dict(row))

    def detect_media_type(self, filename: str) -> str:
        ext = Path(filename or "").suffix.lower()
        if ext in (".mp4", ".webm", ".mov", ".m4v", ".ogg"):
            return "video"
        if ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"):
            return "image"
        return ""

    def handle_get_branding(self) -> None:
        with get_db() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'school_logo_url'").fetchone()
        self.send_json(200, {"logo_url": row["value"] if row else ""})

    def handle_upload_logo(self) -> None:
        fields, files = self.parse_multipart()
        gdrive_url = (fields.get("gdrive_url") or "").strip()
        file_info = files.get("logo") or files.get("file")
        if gdrive_url and not file_info:
            logo_path = gdrive_url
        else:
            if not file_info or not file_info.get("content"):
                raise ValueError("Pilih file gambar logo terlebih dahulu.")
            if self.detect_media_type(file_info.get("filename", "")) != "image":
                raise ValueError("Logo harus berupa file gambar (.png, .jpg, .webp, .svg).")
            logo_path = save_uploaded_file(file_info, BRANDING_UPLOAD_DIR)[0]
        with get_db() as conn:
            old = conn.execute("SELECT value FROM settings WHERE key = 'school_logo_url'").fetchone()
            if old and old["value"] and not str(old["value"]).startswith("http"):
                self.remove_upload_file(old["value"])
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('school_logo_url', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (logo_path,),
            )
        self.send_json(200, {"ok": True, "logo_url": logo_path})

    def handle_list_announcements(self) -> None:
        with get_db() as conn:
            rows = conn.execute("SELECT * FROM announcements ORDER BY id DESC").fetchall()
        self.send_json(200, [dict(r) for r in rows])

    def handle_create_announcement(self) -> None:
        fields, files = self.parse_multipart()
        title = (fields.get("title") or "").strip()
        content = (fields.get("content") or "").strip()
        priority = (fields.get("priority") or "Penting").strip()
        if not title or not content:
            raise ValueError("Judul dan isi info penting wajib diisi.")
        media_info = files.get("media") or files.get("file")
        gdrive_url = (fields.get("gdrive_url") or "").strip()
        if gdrive_url and not media_info:
            media_path = gdrive_url
            media_name = (fields.get("media_name") or "").strip()
            media_type = (fields.get("media_type") or "").strip()
        else:
            media_path, media_name = save_uploaded_file(media_info, ANNOUNCEMENTS_UPLOAD_DIR)
            media_type = self.detect_media_type(media_name or "") if media_path else ""
        admin = self.get_current_admin()
        updated_by = admin["full_name"] if admin else "Admin Bengkel"
        with get_db() as conn:
            cur = conn.execute(
                "INSERT INTO announcements (title, content, priority, media_path, media_name, media_type, gdrive_url, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (title, content, priority, media_path, media_name, media_type, gdrive_url, updated_by, now_iso()),
            )
            row = conn.execute("SELECT * FROM announcements WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def handle_update_announcement(self, ann_id: int) -> None:
        fields, files = self.parse_multipart()
        admin = self.get_current_admin()
        updated_by = admin["full_name"] if admin else "Admin Bengkel"
        with get_db() as conn:
            existing = conn.execute("SELECT * FROM announcements WHERE id = ?", (ann_id,)).fetchone()
            if not existing:
                return self.send_json(404, {"error": "Info penting tidak ditemukan."})
            media_path = existing["media_path"]
            media_name = existing["media_name"]
            media_type = existing["media_type"] or ""
            gdrive_url = existing.get("gdrive_url") or ""
            media_info = files.get("media") or files.get("file")
            new_gdrive = (fields.get("gdrive_url") or "").strip()
            if new_gdrive and not media_info:
                if media_path and not str(media_path).startswith("http"):
                    self.remove_upload_file(media_path)
                media_path = new_gdrive
                media_name = (fields.get("media_name") or media_name or "").strip()
                media_type = (fields.get("media_type") or media_type or "").strip()
                gdrive_url = new_gdrive
            elif media_info and media_info.get("content"):
                if media_path:
                    self.remove_upload_file(media_path)
                media_path, media_name = save_uploaded_file(media_info, ANNOUNCEMENTS_UPLOAD_DIR)
                media_type = self.detect_media_type(media_name or "")
                gdrive_url = ""
            conn.execute(
                "UPDATE announcements SET title = ?, content = ?, priority = ?, media_path = ?, media_name = ?, media_type = ?, gdrive_url = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                (
                    (fields.get("title") or existing["title"]).strip(),
                    (fields.get("content") or existing["content"]).strip(),
                    (fields.get("priority") or existing["priority"]).strip(),
                    media_path,
                    media_name,
                    media_type,
                    gdrive_url,
                    updated_by,
                    now_iso(),
                    ann_id,
                ),
            )
            row = conn.execute("SELECT * FROM announcements WHERE id = ?", (ann_id,)).fetchone()
        self.send_json(200, dict(row))

    def handle_list_stock_opnames(self, query: dict) -> None:
        month = (query.get("month", [""])[0] or "").strip()
        sql = """
            SELECT o.*, i.code AS item_code, i.name AS item_name, i.unit AS item_unit
            FROM stock_opnames o
            JOIN inventory i ON i.id = o.inventory_id
            WHERE 1=1
        """
        params: list = []
        if month:
            sql += " AND o.opname_month = ?"
            params.append(month)
        sql += " ORDER BY o.opname_date DESC, o.id DESC"
        with get_db() as conn:
            rows = conn.execute(sql, params).fetchall()
            records = [dict(r) for r in rows]

            # Monthly summary by inspector
            sum_sql = """
                SELECT opname_month, inspector_name,
                       COUNT(*) AS total_checked,
                       SUM(CASE WHEN difference = 0 THEN 1 ELSE 0 END) AS matched_count,
                       SUM(CASE WHEN difference != 0 THEN 1 ELSE 0 END) AS diff_count,
                       MAX(opname_date) AS last_date
                FROM stock_opnames
                WHERE 1=1
            """
            sum_params: list = []
            if month:
                sum_sql += " AND opname_month = ?"
                sum_params.append(month)
            sum_sql += " GROUP BY opname_month, inspector_name ORDER BY opname_month DESC, last_date DESC"
            summary_rows = conn.execute(sum_sql, sum_params).fetchall()

        self.send_json(200, {"records": records, "monthly_summary": [dict(r) for r in summary_rows]})

    def handle_create_stock_opname(self) -> None:
        data = self.parse_json_body()
        inv_id = int(data.get("inventory_id") or 0)
        inspector_name = (data.get("inspector_name") or "").strip()
        opname_month = (data.get("opname_month") or now_wib().strftime("%Y-%m")).strip()
        opname_date = (data.get("opname_date") or now_wib().strftime("%Y-%m-%d")).strip()
        actual_qty = int(data.get("actual_qty") if data.get("actual_qty") is not None else 0)
        condition = (data.get("condition") or "Baik").strip()
        notes = (data.get("notes") or "").strip()
        sync_inventory = bool(data.get("sync_inventory", False))

        if not inv_id or not inspector_name or not opname_month:
            raise ValueError("Barang, nama petugas stock opname, dan bulan wajib diisi.")

        with get_db() as conn:
            item = conn.execute("SELECT * FROM inventory WHERE id = ?", (inv_id,)).fetchone()
            if not item:
                raise ValueError("Barang inventaris tidak ditemukan.")
            system_qty = int(item["quantity"])
            difference = actual_qty - system_qty
            cur = conn.execute(
                """
                INSERT INTO stock_opnames (
                    opname_month, opname_date, inspector_name, inventory_id,
                    system_qty, actual_qty, difference, condition, notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (opname_month, opname_date, inspector_name, inv_id, system_qty, actual_qty, difference, condition, notes, now_iso()),
            )
            if sync_inventory:
                conn.execute(
                    "UPDATE inventory SET quantity = ?, condition = ?, updated_at = ? WHERE id = ?",
                    (actual_qty, condition, now_iso(), inv_id),
                )
            row = conn.execute("SELECT * FROM stock_opnames WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    # --- SIDANG KOMPREHENSIF (KHUSUS KELAS XII) ---
    def _parse_pdf_cmap(self, raw_stream: bytes, cmap: dict[str, str]) -> None:
        text = raw_stream.decode("latin-1", errors="ignore")
        # Parse beginbfchar ... endbfchar
        for block in re.finditer(r"beginbfchar(.*?)endbfchar", text, re.DOTALL):
            for m in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
                src = m.group(1).upper()
                dst_hex = m.group(2)
                try:
                    cmap[src] = bytes.fromhex(dst_hex).decode("utf-16-be", errors="ignore")
                except Exception:
                    pass
        # Parse beginbfrange ... endbfrange
        for block in re.finditer(r"beginbfrange(.*?)endbfrange", text, re.DOTALL):
            for m in re.finditer(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block.group(1)):
                start_i = int(m.group(1), 16)
                end_i = int(m.group(2), 16)
                dst_i = int(m.group(3), 16)
                width = len(m.group(1))
                for offset in range(min(512, end_i - start_i + 1)):
                    src_hex = f"{start_i + offset:0{width}X}"
                    cmap[src_hex] = chr(dst_i + offset)

    def _decode_pdf_hex(self, hex_str: str, cmap: dict[str, str]) -> str:
        clean = re.sub(r"\s+", "", hex_str).upper()
        if not clean:
            return ""
        if cmap:
            # Try 4-hex-digit (2-byte CID) then 2-hex-digit (1-byte)
            out = []
            step = 4 if len(clean) % 4 == 0 and any(len(k) == 4 for k in cmap) else 2
            for i in range(0, len(clean) - step + 1, step):
                code = clean[i:i + step]
                if code in cmap:
                    out.append(cmap[code])
                elif step == 4 and code[:2] in cmap:
                    out.append(cmap[code[:2]])
                else:
                    try:
                        val = int(code, 16)
                        if 32 <= val <= 126:
                            out.append(chr(val))
                    except ValueError:
                        pass
            joined = "".join(out)
            if joined:
                return joined
        try:
            raw = bytes.fromhex(clean)
            if len(raw) >= 2 and raw[:2] == b"\xfe\xff":
                return raw[2:].decode("utf-16-be", errors="ignore")
            if len(raw) % 2 == 0 and raw[0:1] == b"\x00":
                return raw.decode("utf-16-be", errors="ignore")
            return raw.decode("latin-1", errors="ignore")
        except Exception:
            return ""

    def extract_pdf_text(self, pdf_bytes: bytes) -> str:
        streams: list[bytes] = []
        cmap: dict[str, str] = {}
        for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
            stream_data = m.group(1)
            try:
                decompressed = zlib.decompress(stream_data)
            except Exception:
                decompressed = stream_data
            if b"begincmap" in decompressed or b"/CIDInit" in decompressed:
                self._parse_pdf_cmap(decompressed, cmap)
                continue
            streams.append(decompressed)

        chunks: list[str] = []
        for raw_text in streams:
            # Skip font/metadata streams
            if any(marker in raw_text for marker in (b"/Registry", b"/Ordering", b"Adobe", b"UCS", b"/CMapName")):
                if b"BT" not in raw_text:
                    continue

            # Extract inside BT ... ET text objects
            bt_blocks = re.findall(rb"BT(.*?)ET", raw_text, re.DOTALL)
            targets = bt_blocks if bt_blocks else ([raw_text] if (b"Tj" in raw_text or b"TJ" in raw_text) else [])
            for block in targets:
                # Tokenize literal (...) and hex <...> strings in order
                for tok in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)|<([0-9A-Fa-f\s]+)>", block):
                    if tok.group(1) is not None:
                        s = tok.group(1).replace(rb"\(", b"(").replace(rb"\)", b")").replace(rb"\\", b"\\")
                        decoded = s.decode("latin-1", errors="ignore")
                        if decoded:
                            chunks.append(decoded)
                    elif tok.group(2) is not None:
                        decoded = self._decode_pdf_hex(tok.group(2).decode("ascii", errors="ignore"), cmap)
                        if decoded:
                            chunks.append(decoded)
                chunks.append(" ")

        text = "".join(chunks)
        text = re.sub(r"\s+", " ", text).strip()
        # Strip any accidental PDF header/CMap keywords
        text = re.sub(r"\b(Adobe|UCS|CIDInit|Identity-H|Identity)\b", "", text).strip()
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def analyze_ai_and_plagiarism(self, conn: sqlite3.Connection, text: str, current_nis: str = "") -> dict:
        words = re.findall(r"[a-zA-Z0-9]+", text.lower())
        raw_sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.strip()) >= 5]
        if not raw_sentences and text.strip():
            raw_sentences = [text.strip()]

        tips = [
            "Tulis ulang kalimat yang ditandai warna oranye/merah dengan gaya bahasa Anda sendiri (parafrase natural).",
            "Tambahkan contoh nyata dari pengalaman praktik Anda langsung di bengkel SMK INDUSTRI NASIONAL 1 (misal langkah bongkar-pasang, ukuran alat, atau kendala yang Anda temui).",
            "Variasikan panjang pendek kalimat dan hindari pengulangan kata sambung kaku seperti 'selain itu', 'oleh karena itu', atau 'kesimpulannya' secara berturut-turut.",
            "Jangan menyalin materi milik teman atau langsung dari AI/internet tanpa diolah kembali, serta cantumkan sumber referensi jika mengutip.",
        ]

        if len(words) < 10:
            return {
                "ai_score": 15,
                "plagiarism_score": 10,
                "ai_notes": "Teks PDF singkat / berbasis gambar (skor estimasi awal rendah).",
                "plagiarism_notes": "Tidak ditemukan kemiripan dengan materi lain.",
                "peer_matches": [],
                "sentences_analysis": [{"text": text[:500] or "(Teks PDF sangat singkat)", "flag": "ok", "reason": "Aman"}],
                "tips": tips,
                "peer_conflict": False,
            }

        ai_phrases = [
            "selain itu", "oleh karena itu", "kesimpulannya", "penting untuk dicatat",
            "dalam era", "secara keseluruhan", "tidak dapat dipungkiri", "berperan penting",
            "dapat disimpulkan", "merupakan salah satu", "secara signifikan", "dengan demikian",
            "hal ini menunjukkan bahwa", "berdasarkan hal tersebut", "pada dasarnya",
            "secara efektif", "secara efisien", "secara optimal", "secara berkala",
            "secara umum", "pada umumnya", "dalam konteks", "perlu diperhatikan",
            "memastikan bahwa", "bertujuan untuk", "berfungsi untuk", "dapat membantu",
            "sangat penting", "antara lain", "sebagai berikut", "terdapat beberapa",
            "berbagai macam", "dengan kata lain", "seiring dengan", "di sisi lain",
            "tidak hanya", "melainkan juga", "meningkatkan efisiensi", "menjaga performa",
            "berikut adalah", "komponen utama", "secara menyeluruh", "hal ini dikarenakan",
            "terdiri dari", "digunakan untuk", "berfungsi mengukur", "memadukan", "serbaguna",
            "sangat praktis", "bergantung pada", "prinsip kerjanya", "memanfaatkan",
            "bekerja sebagai", "mendeteksi", "menyediakan", "mencapai", "sekaligus",
            "berbeda dengan", "contoh perhitungan", "fungsi dan bagian utama",
            "tingkat ketelitian", "sumber rujukan", "perbandingan ringkas",
            "umum dipakai", "menjadi pilihan utama", "maka hasil", "memiliki tiga fungsi",
            "in conclusion", "furthermore", "moreover", "it is important to note",
        ]
        ai_starters = (
            "selain itu", "oleh karena itu", "dengan demikian", "kesimpulannya",
            "hal ini", "proses ini", "tahapan ini", "berikut", "pada dasarnya",
            "secara umum", "di sisi lain", "selanjutnya", "pertama", "kedua", "ketiga",
        )
        lower_text = text.lower()
        phrase_hits = sum(lower_text.count(p) for p in ai_phrases)
        phrase_density = (phrase_hits / max(1, len(words))) * 100.0

        # Sentence-level AI pattern ratio (strict)
        ai_flagged_sents = 0
        colon_header_hits = 0
        for s in raw_sentences:
            sl = s.lower().strip()
            if re.match(r"^(?:\d+[\.\)]\s*)?[a-zA-Z0-9\s]{3,35}:\s+\S+", s.strip()):
                colon_header_hits += 1
            if any(p in sl for p in ai_phrases) or sl.startswith(ai_starters):
                ai_flagged_sents += 1
        ai_sent_ratio = (ai_flagged_sents / max(1, len(raw_sentences)))
        structure_bonus = min(20.0, colon_header_hits * 5.0)

        # Sentence length uniformity (low variance / strict burstiness check)
        uniformity_score = 12.0
        avg_len = 0.0
        if len(raw_sentences) >= 2:
            lens = [len(s.split()) for s in raw_sentences]
            avg_len = sum(lens) / len(lens)
            var = sum((l - avg_len) ** 2 for l in lens) / len(lens)
            std = var ** 0.5
            cv = std / max(1.0, avg_len)
            if cv < 0.35:
                uniformity_score = 38.0
            elif cv < 0.55:
                uniformity_score = 26.0
            elif cv < 0.70:
                uniformity_score = 16.0
            else:
                uniformity_score = 8.0

        # Lexical & n-gram repetition
        ngrams = [tuple(words[i:i + 4]) for i in range(max(0, len(words) - 3))]
        unique_ratio = (len(set(ngrams)) / len(ngrams)) if ngrams else 1.0
        rep_penalty = max(0.0, (1.0 - unique_ratio) * 75.0)
        ttr = len(set(words)) / max(1, len(words))
        low_ttr_bonus = 12.0 if (len(words) >= 40 and ttr < 0.58) else 0.0

        phrase_score = min(48.0, (phrase_density * 24.0) + (ai_sent_ratio * 35.0))
        ai_score = int(min(99, max(8, round(uniformity_score + phrase_score + rep_penalty + low_ttr_bonus + structure_bonus))))
        ai_notes = (
            f"Deteksi Ketat: {phrase_hits} frasa pola AI ({ai_flagged_sents}/{len(raw_sentences)} kalimat terindikasi), "
            f"struktur kalimat {'sangat seragam' if uniformity_score >= 30 else 'cukup terstruktur'} (Skor AI: {ai_score}%)."
        )

        # 2. Plagiarism checker against ALL other students' sidang_submissions
        existing_rows = conn.execute(
            "SELECT id, student_name, student_nis, student_class, extracted_text FROM sidang_submissions WHERE extracted_text != '' AND status IN ('approved', 'approved_appeal', 'pending_review')"
        ).fetchall()

        max_plag = 0
        peer_matches = []
        shingles_new = {tuple(words[i:i + 4]) for i in range(max(0, len(words) - 3))}
        peer_shingles_map: list[tuple[str, str, set]] = []

        for row in existing_rows:
            if current_nis and (row["student_nis"] or "").strip().lower() == current_nis.strip().lower():
                continue
            ex_words = re.findall(r"[a-zA-Z0-9]+", (row["extracted_text"] or "").lower())
            if len(ex_words) < 10:
                continue
            shingles_old = {tuple(ex_words[i:i + 4]) for i in range(max(0, len(ex_words) - 3))}
            if shingles_new and shingles_old:
                overlap = len(shingles_new & shingles_old) / len(shingles_new)
                pct = int(round(overlap * 100))
                if pct >= 15:
                    peer_matches.append({
                        "student_name": row["student_name"],
                        "student_class": row["student_class"],
                        "similarity_pct": pct,
                    })
                    peer_shingles_map.append((row["student_name"], row["student_class"], shingles_old))
                if pct > max_plag:
                    max_plag = pct

        peer_matches.sort(key=lambda x: x["similarity_pct"], reverse=True)
        internal_dup = int(round(max(0.0, (1.0 - unique_ratio) * 80.0)))
        plagiarism_score = int(min(99, max(2, max(max_plag, internal_dup))))
        peer_conflict = max_plag >= 50

        if peer_matches:
            top = peer_matches[0]
            plag_notes = f"Terdeteksi kesamaan {top['similarity_pct']}% dengan materi milik {top['student_name']} ({top['student_class']})."
        elif internal_dup > 20:
            plag_notes = f"Terdeteksi pengulangan teks internal sebesar {internal_dup}%."
        else:
            plag_notes = f"Tidak ditemukan kemiripan signifikan dengan materi siswa lain (Plagiarism: {plagiarism_score}%)."

        # 3. Sentence-level SciSpace-style color analysis
        seen_sent_ngrams: set[tuple] = set()
        sentences_analysis = []
        for s in raw_sentences[:80]:
            s_lower = s.lower()
            s_words = re.findall(r"[a-zA-Z0-9]+", s_lower)
            s_ngrams = {tuple(s_words[i:i + 4]) for i in range(max(0, len(s_words) - 3))}

            matched_ai_phrases = [p for p in ai_phrases if p in s_lower]
            is_ai = (
                bool(matched_ai_phrases)
                or s_lower.strip().startswith(ai_starters)
                or (uniformity_score >= 30 and avg_len > 0 and abs(len(s.split()) - avg_len) <= 3 and len(s.split()) >= 8)
            )

            plag_owner = ""
            if s_ngrams:
                for p_name, p_cls, p_shingles in peer_shingles_map:
                    if len(s_ngrams & p_shingles) / len(s_ngrams) >= 0.4:
                        plag_owner = f"{p_name} ({p_cls})"
                        break
            is_dup = bool(s_ngrams and (len(s_ngrams & seen_sent_ngrams) / len(s_ngrams)) >= 0.6)
            seen_sent_ngrams.update(s_ngrams)
            is_plag = bool(plag_owner) or is_dup

            if is_ai and is_plag:
                flag = "both"
                reason = f"Terindikasi pola AI & Plagiarism ({plag_owner or 'duplikasi teks'})."
            elif is_plag:
                flag = "plagiarism"
                reason = f"Sama dengan materi milik {plag_owner}." if plag_owner else "Duplikasi kalimat di dalam dokumen."
            elif is_ai:
                flag = "ai"
                reason = (
                    f"Mengandung frasa pola AI ({', '.join(matched_ai_phrases)})."
                    if matched_ai_phrases
                    else "Panjang & struktur kalimat sangat seragam khas AI."
                )
            else:
                flag = "ok"
                reason = "Kalimat terlihat natural & original."

            sentences_analysis.append({"text": s, "flag": flag, "reason": reason})

        return {
            "ai_score": ai_score,
            "plagiarism_score": plagiarism_score,
            "ai_notes": ai_notes,
            "plagiarism_notes": plag_notes,
            "peer_matches": peer_matches,
            "sentences_analysis": sentences_analysis,
            "tips": tips,
            "peer_conflict": peer_conflict,
        }

    def handle_list_sidang(self, query: dict) -> None:
        is_admin = self.get_current_admin() is not None
        lookup = (query.get("q", [""])[0] or "").strip().lower()
        cols = (
            "id, student_name, student_nis, student_class, title, pdf_path, pdf_name, "
            "ai_score, plagiarism_score, ai_notes, plagiarism_notes, status, "
            "appeal_screenshot_path, appeal_screenshot_name, appeal_notes, "
            "admin_decision_notes, created_at, reviewed_at"
        )
        with get_db() as conn:
            rows = conn.execute(
                f"SELECT {cols} FROM sidang_submissions ORDER BY id DESC"
            ).fetchall()

        items = [dict(r) for r in rows]
        if not is_admin:
            # Public sees approved list + own records if searched by Nama/NIS
            visible = []
            for it in items:
                is_approved = it["status"] in ("approved", "approved_appeal")
                matches_lookup = bool(lookup and (lookup in it["student_name"].lower() or lookup == it["student_nis"].lower()))
                if is_approved or matches_lookup:
                    if not matches_lookup:
                        # Hide NIS in general public table
                        it.pop("student_nis", None)
                    visible.append(it)
            return self.send_json(200, visible)

        self.send_json(200, items)

    def handle_sidang_upload(self) -> None:
        fields, files = self.parse_multipart()
        student_name = re.sub(r"\s+", " ", (fields.get("student_name") or "").strip())
        student_nis = (fields.get("student_nis") or "").strip()
        student_class = normalize_class_label(fields.get("student_class") or "")
        title = (fields.get("title") or "").strip()
        file_info = files.get("file")

        if student_class not in ("XII TBSM 1", "XII TBSM 2"):
            raise ValueError("Sidang Komprehensif hanya khusus untuk siswa kelas XII TBSM 1 atau XII TBSM 2.")
        if not student_name or not student_nis or not title:
            raise ValueError("Nama siswa, NIS, dan judul materi sidang wajib diisi.")
        if not file_info or not file_info.get("content"):
            raise ValueError("Wajib mengunggah file materi dalam format PDF.")
        if not (file_info.get("filename") or "").lower().endswith(".pdf"):
            raise ValueError("Materi Sidang Komprehensif wajib berformat PDF (.pdf).")

        extracted_text = self.extract_pdf_text(file_info["content"])
        with get_db() as conn:
            report = self.analyze_ai_and_plagiarism(conn, extracted_text, current_nis=student_nis)
            ai_score = report["ai_score"]
            plag_score = report["plagiarism_score"]
            ai_notes = report["ai_notes"]
            plag_notes = report["plagiarism_notes"]
            if ai_score > 70 or plag_score > 70 or report["peer_conflict"]:
                reason_msg = (
                    f"Upload ditolak! {plag_notes}"
                    if report["peer_conflict"] and ai_score <= 70 and plag_score <= 70
                    else "Upload ditolak! Nilai AI Detector atau Plagiarism di atas 70%."
                )
                return self.send_json(
                    200,
                    {
                        "allowed": False,
                        "ai_score": ai_score,
                        "plagiarism_score": plag_score,
                        "ai_notes": ai_notes,
                        "plagiarism_notes": plag_notes,
                        "peer_matches": report["peer_matches"],
                        "sentences_analysis": report["sentences_analysis"],
                        "tips": report["tips"],
                        "message": f"{reason_msg} Lihat laporan penandaan warna di bawah atau ajukan Sanggahan (screenshot JPG).",
                    },
                )

            pdf_path, pdf_name = save_uploaded_file(file_info, SIDANG_UPLOAD_DIR)
            cur = conn.execute(
                """
                INSERT INTO sidang_submissions (
                    student_name, student_nis, student_class, title,
                    pdf_path, pdf_name, extracted_text,
                    ai_score, plagiarism_score, ai_notes, plagiarism_notes,
                    status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', ?)
                """,
                (
                    student_name, student_nis, student_class, title,
                    pdf_path, pdf_name, extracted_text,
                    ai_score, plag_score, ai_notes, plag_notes,
                    now_iso(),
                ),
            )
            row = conn.execute("SELECT * FROM sidang_submissions WHERE id = ?", (cur.lastrowid,)).fetchone()
        res = dict(row)
        res.pop("extracted_text", None)
        self.send_json(201, {"allowed": True, "submission": res})

    def handle_sidang_appeal(self) -> None:
        fields, files = self.parse_multipart()
        student_name = re.sub(r"\s+", " ", (fields.get("student_name") or "").strip())
        student_nis = (fields.get("student_nis") or "").strip()
        student_class = normalize_class_label(fields.get("student_class") or "")
        title = (fields.get("title") or "").strip()
        appeal_notes = (fields.get("appeal_notes") or "").strip()
        ai_score = int(fields.get("ai_score") or 0)
        plag_score = int(fields.get("plagiarism_score") or 0)

        pdf_info = files.get("file")
        img_info = files.get("screenshot")

        if student_class not in ("XII TBSM 1", "XII TBSM 2"):
            raise ValueError("Sidang Komprehensif khusus untuk kelas XII TBSM 1 atau XII TBSM 2.")
        if not student_name or not student_nis or not title:
            raise ValueError("Nama siswa, NIS, dan judul materi wajib diisi.")
        if not img_info or not img_info.get("content"):
            raise ValueError("Wajib mengunggah screenshot JPG hasil pengecekan AI Detector / Plagiarism.")
        img_name = (img_info.get("filename") or "").lower()
        if not (img_name.endswith(".jpg") or img_name.endswith(".jpeg") or img_name.endswith(".png")):
            raise ValueError("Screenshot sanggahan harus berupa gambar JPG/JPEG (atau PNG).")

        pdf_path, pdf_name = (None, None)
        extracted_text = ""
        if pdf_info and pdf_info.get("content"):
            pdf_path, pdf_name = save_uploaded_file(pdf_info, SIDANG_UPLOAD_DIR)
            extracted_text = self.extract_pdf_text(pdf_info["content"])
        else:
            raise ValueError("Wajib menyertakan file PDF materi yang disanggah.")

        img_path, img_orig_name = save_uploaded_file(img_info, SIDANG_UPLOAD_DIR)
        with get_db() as conn:
            cur = conn.execute(
                """
                INSERT INTO sidang_submissions (
                    student_name, student_nis, student_class, title,
                    pdf_path, pdf_name, extracted_text,
                    ai_score, plagiarism_score, ai_notes, plagiarism_notes,
                    status, appeal_screenshot_path, appeal_screenshot_name, appeal_notes, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_review', ?, ?, ?, ?)
                """,
                (
                    student_name, student_nis, student_class, title,
                    pdf_path, pdf_name, extracted_text,
                    ai_score, plag_score,
                    f"Sanggahan diajukan (AI sistem: {ai_score}%)",
                    f"Sanggahan diajukan (Plagiarism sistem: {plag_score}%)",
                    img_path, img_orig_name, appeal_notes, now_iso(),
                ),
            )
            row = conn.execute("SELECT * FROM sidang_submissions WHERE id = ?", (cur.lastrowid,)).fetchone()
        res = dict(row)
        res.pop("extracted_text", None)
        self.send_json(201, res)

    def handle_review_sidang(self, sid: int) -> None:
        data = self.parse_json_body()
        decision = (data.get("decision") or "").strip().lower()
        admin_notes = (data.get("admin_notes") or "").strip()
        if decision not in ("acc", "reject"):
            raise ValueError("Keputusan harus 'acc' atau 'reject'.")
        new_status = "approved_appeal" if decision == "acc" else "rejected_appeal"
        with get_db() as conn:
            existing = conn.execute("SELECT id FROM sidang_submissions WHERE id = ?", (sid,)).fetchone()
            if not existing:
                return self.send_json(404, {"error": "Data sanggahan tidak ditemukan."})
            conn.execute(
                "UPDATE sidang_submissions SET status = ?, admin_decision_notes = ?, reviewed_at = ? WHERE id = ?",
                (new_status, admin_notes, now_iso(), sid),
            )
            row = conn.execute("SELECT * FROM sidang_submissions WHERE id = ?", (sid,)).fetchone()
        res = dict(row)
        res.pop("extracted_text", None)
        self.send_json(200, res)

    # --- PENILAIAN KONTES ---
    CONTEST_CLASSES = ("Standar Proper", "Racing Spec", "Custom Fest", "Classic")

    def _normalize_contest_class(self, raw_class: str, allow_all: bool = False) -> str:
        val = re.sub(r"\s+", " ", (raw_class or "").strip())
        if allow_all and (not val or val.upper() == "ALL"):
            return "ALL"
        for cls in self.CONTEST_CLASSES:
            if val.lower() == cls.lower():
                return cls
        raise ValueError(f"Kelas kontes tidak valid. Pilih: {', '.join(self.CONTEST_CLASSES)}.")

    def _get_rubrics_for_class(self, conn, contest_class: str) -> list[dict]:
        rows = conn.execute(
            """
            SELECT * FROM contest_rubrics
            WHERE class_name = 'ALL' OR class_name = ?
            ORDER BY sort_order ASC, id ASC
            """,
            (contest_class,),
        ).fetchall()
        return [dict(r) for r in rows]

    def _compute_judge_totals(self, rubrics: list[dict], scores_json: str, fallback_total: float, fallback_final: float) -> tuple[float, float, float]:
        if not rubrics:
            return round(float(fallback_total or 0), 2), 100.0, round(float(fallback_final or 0), 2)
        try:
            scores_map = json.loads(scores_json or "{}")
        except Exception:
            scores_map = {}
        if not isinstance(scores_map, dict):
            scores_map = {}
        total = 0.0
        max_total = 0.0
        for r in rubrics:
            max_s = float(r["max_score"] or 0)
            max_total += max_s
            raw_v = scores_map.get(str(r["id"]))
            if raw_v is not None and raw_v != "":
                val = max(0.0, min(max_s, float(raw_v)))
                total += val
        final_score = round((total / max_total) * 100, 2) if max_total > 0 else 0.0
        return round(total, 2), round(max_total, 2), final_score

    def _combine_judge_scores(self, j1_at: str | None, j1_total: float, j1_final: float, j2_at: str | None, j2_total: float, j2_final: float) -> tuple[float, float, str | None]:
        if j1_at and j2_at:
            return (
                round((j1_total + j2_total) / 2.0, 2),
                round((j1_final + j2_final) / 2.0, 2),
                max(j1_at, j2_at),
            )
        if j1_at:
            return round(j1_total, 2), round(j1_final, 2), j1_at
        if j2_at:
            return round(j2_total, 2), round(j2_final, 2), j2_at
        return 0.0, 0.0, None

    def _serialize_contest_entry(self, row) -> dict:
        item = dict(row)
        for src_col, dest_key in (
            ("scores_json", "scores"),
            ("juri1_scores_json", "juri1_scores"),
            ("juri2_scores_json", "juri2_scores"),
        ):
            try:
                item[dest_key] = json.loads(item.get(src_col) or "{}")
            except Exception:
                item[dest_key] = {}
        return item

    def _recalculate_contest_entries(self, conn) -> None:
        entries = conn.execute("SELECT * FROM contest_entries").fetchall()
        for entry in entries:
            rubrics = self._get_rubrics_for_class(conn, entry["contest_class"])
            max_total = round(sum(float(r["max_score"] or 0) for r in rubrics), 2) if rubrics else 100.0
            j1_total, _, j1_final = self._compute_judge_totals(
                rubrics, entry["juri1_scores_json"], entry["juri1_total_score"], entry["juri1_final_score"]
            )
            j2_total, _, j2_final = self._compute_judge_totals(
                rubrics, entry["juri2_scores_json"], entry["juri2_total_score"], entry["juri2_final_score"]
            )
            if not entry["juri1_scored_at"]:
                j1_total, j1_final = 0.0, 0.0
            if not entry["juri2_scored_at"]:
                j2_total, j2_final = 0.0, 0.0
            comb_total, comb_final, comb_at = self._combine_judge_scores(
                entry["juri1_scored_at"], j1_total, j1_final,
                entry["juri2_scored_at"], j2_total, j2_final,
            )
            conn.execute(
                """
                UPDATE contest_entries
                SET juri1_total_score = ?, juri1_final_score = ?,
                    juri2_total_score = ?, juri2_final_score = ?,
                    total_score = ?, max_total_score = ?, final_score = ?, scored_at = ?
                WHERE id = ?
                """,
                (j1_total, j1_final, j2_total, j2_final, comb_total, max_total, comb_final, comb_at, entry["id"]),
            )

    def handle_list_contest(self, query: dict) -> None:
        class_filter = (query.get("class", [""])[0] or "").strip()
        search = (query.get("search", [""])[0] or "").strip().lower()
        with get_db() as conn:
            rubrics = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM contest_rubrics ORDER BY sort_order ASC, id ASC"
                ).fetchall()
            ]
            sql = "SELECT * FROM contest_entries WHERE 1=1"
            params: list = []
            if class_filter:
                norm_cls = self._normalize_contest_class(class_filter)
                sql += " AND contest_class = ?"
                params.append(norm_cls)
            if search:
                sql += " AND (LOWER(participant_no) LIKE ? OR LOWER(participant_name) LIKE ? OR LOWER(vehicle_name) LIKE ?)"
                like = f"%{search}%"
                params.extend([like, like, like])
            sql += " ORDER BY CASE WHEN scored_at IS NOT NULL THEN 0 ELSE 1 END ASC, final_score DESC, total_score DESC, id ASC"
            entries = [self._serialize_contest_entry(row) for row in conn.execute(sql, params).fetchall()]
        self.send_json(200, {"classes": list(self.CONTEST_CLASSES), "rubrics": rubrics, "entries": entries})

    def handle_export_contest_xlsx(self, query: dict) -> None:
        class_filter = (query.get("class", [""])[0] or "").strip()
        with get_db() as conn:
            sql = "SELECT * FROM contest_entries WHERE 1=1"
            params: list = []
            norm_cls = ""
            if class_filter:
                norm_cls = self._normalize_contest_class(class_filter)
                sql += " AND contest_class = ?"
                params.append(norm_cls)
            sql += " ORDER BY CASE WHEN scored_at IS NOT NULL THEN 0 ELSE 1 END ASC, final_score DESC, total_score DESC, id ASC"
            entries = conn.execute(sql, params).fetchall()
            rubrics = [
                dict(r)
                for r in conn.execute("SELECT * FROM contest_rubrics ORDER BY sort_order ASC, id ASC").fetchall()
            ]
        rows = [[
            "Peringkat",
            "No. Peserta",
            "Nama Peserta / Tim",
            "Unit / Motor",
            "Kelas Kontes",
            "Skor Juri 1",
            "Rincian Juri 1",
            "Catatan Juri 1",
            "Skor Juri 2",
            "Rincian Juri 2",
            "Catatan Juri 2",
            "Selisih J1 vs J2",
            "Skor Akhir (Rata-rata)",
            "Status",
        ]]
        def _fmt_detail(cls_rubrics, scores_raw):
            try:
                sc = json.loads(scores_raw or "{}")
            except Exception:
                sc = {}
            parts = []
            for r in cls_rubrics:
                rid = str(r["id"])
                if rid in sc:
                    parts.append(f"{r['criterion_name']}: {sc[rid]}/{r['max_score']:g}")
            return " | ".join(parts) if parts else "-"

        for idx, e in enumerate(entries, 1):
            cls_rubrics = [r for r in rubrics if r["class_name"] in ("ALL", e["contest_class"])]
            j1_str = f"{float(e['juri1_final_score']):.2f}" if e["juri1_scored_at"] else "Belum"
            j2_str = f"{float(e['juri2_final_score']):.2f}" if e["juri2_scored_at"] else "Belum"
            if e["juri1_scored_at"] and e["juri2_scored_at"]:
                diff_str = f"{abs(float(e['juri1_final_score']) - float(e['juri2_final_score'])):.2f}"
                status_str = "Lengkap (2 Juri)"
            elif e["juri1_scored_at"] or e["juri2_scored_at"]:
                diff_str = "-"
                status_str = "Baru 1 Juri"
            else:
                diff_str = "-"
                status_str = "Belum Dinilai"
            rows.append([
                str(idx),
                e["participant_no"] or "-",
                e["participant_name"],
                e["vehicle_name"] or "-",
                e["contest_class"],
                j1_str,
                _fmt_detail(cls_rubrics, e["juri1_scores_json"]),
                e["juri1_notes"] or "-",
                j2_str,
                _fmt_detail(cls_rubrics, e["juri2_scores_json"]),
                e["juri2_notes"] or "-",
                diff_str,
                f"{float(e['final_score']):.2f}" if e["scored_at"] else "0.00",
                status_str,
            ])
        data = self.build_xlsx_bytes(rows)
        suffix = norm_cls.replace(" ", "_") if norm_cls else "Semua_Kelas"
        filename = f"Rekap_Penilaian_Kontes_{suffix}.xlsx"
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_list_contest_rubrics(self, query: dict) -> None:
        class_filter = (query.get("class", [""])[0] or "").strip()
        with get_db() as conn:
            if class_filter:
                norm_cls = self._normalize_contest_class(class_filter, allow_all=True)
                rows = conn.execute(
                    "SELECT * FROM contest_rubrics WHERE class_name = 'ALL' OR class_name = ? ORDER BY sort_order ASC, id ASC",
                    (norm_cls,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM contest_rubrics ORDER BY sort_order ASC, id ASC").fetchall()
        self.send_json(200, {"rubrics": [dict(r) for r in rows]})

    def handle_create_contest_rubric(self) -> None:
        data = self.parse_json_body()
        criterion_name = re.sub(r"\s+", " ", (data.get("criterion_name") or "").strip())
        if not criterion_name:
            raise ValueError("Nama kriteria rubrik wajib diisi.")
        description = (data.get("description") or "").strip()
        class_name = self._normalize_contest_class(data.get("class_name") or "ALL", allow_all=True)
        max_score = float(data.get("max_score") or 100)
        if max_score <= 0:
            raise ValueError("Skor maksimal harus lebih dari 0.")
        sort_order = int(data.get("sort_order") or 0)
        with get_db() as conn:
            cur = conn.execute(
                "INSERT INTO contest_rubrics (class_name, criterion_name, description, max_score, sort_order, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (class_name, criterion_name, description, max_score, sort_order, now_iso()),
            )
            self._recalculate_contest_entries(conn)
            row = conn.execute("SELECT * FROM contest_rubrics WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, dict(row))

    def handle_update_contest_rubric(self, rubric_id: int) -> None:
        data = self.parse_json_body()
        criterion_name = re.sub(r"\s+", " ", (data.get("criterion_name") or "").strip())
        if not criterion_name:
            raise ValueError("Nama kriteria rubrik wajib diisi.")
        description = (data.get("description") or "").strip()
        class_name = self._normalize_contest_class(data.get("class_name") or "ALL", allow_all=True)
        max_score = float(data.get("max_score") or 100)
        if max_score <= 0:
            raise ValueError("Skor maksimal harus lebih dari 0.")
        sort_order = int(data.get("sort_order") or 0)
        with get_db() as conn:
            existing = conn.execute("SELECT id FROM contest_rubrics WHERE id = ?", (rubric_id,)).fetchone()
            if not existing:
                return self.send_json(404, {"error": "Kriteria rubrik tidak ditemukan."})
            conn.execute(
                "UPDATE contest_rubrics SET class_name = ?, criterion_name = ?, description = ?, max_score = ?, sort_order = ? WHERE id = ?",
                (class_name, criterion_name, description, max_score, sort_order, rubric_id),
            )
            self._recalculate_contest_entries(conn)
            row = conn.execute("SELECT * FROM contest_rubrics WHERE id = ?", (rubric_id,)).fetchone()
        self.send_json(200, dict(row))

    def handle_delete_contest_rubric(self, rubric_id: int) -> None:
        with get_db() as conn:
            conn.execute("DELETE FROM contest_rubrics WHERE id = ?", (rubric_id,))
            self._recalculate_contest_entries(conn)
        self.send_json(200, {"ok": True})

    def handle_create_contest_entry(self) -> None:
        data = self.parse_json_body()
        participant_no = (data.get("participant_no") or "").strip()
        participant_name = re.sub(r"\s+", " ", (data.get("participant_name") or "").strip())
        vehicle_name = re.sub(r"\s+", " ", (data.get("vehicle_name") or "").strip())
        contest_class = self._normalize_contest_class(data.get("contest_class") or "")
        if not participant_name:
            raise ValueError("Nama peserta / tim wajib diisi.")
        with get_db() as conn:
            rubrics = self._get_rubrics_for_class(conn, contest_class)
            max_total = round(sum(float(r["max_score"] or 0) for r in rubrics), 2)
            cur = conn.execute(
                """
                INSERT INTO contest_entries (
                    participant_no, participant_name, vehicle_name, contest_class,
                    scores_json, total_score, max_total_score, final_score, judge_notes, created_at
                ) VALUES (?, ?, ?, ?, '{}', 0, ?, 0, '', ?)
                """,
                (participant_no, participant_name, vehicle_name, contest_class, max_total, now_iso()),
            )
            row = conn.execute("SELECT * FROM contest_entries WHERE id = ?", (cur.lastrowid,)).fetchone()
        self.send_json(201, self._serialize_contest_entry(row))

    def handle_update_contest_entry(self, entry_id: int) -> None:
        data = self.parse_json_body()
        participant_no = (data.get("participant_no") or "").strip()
        participant_name = re.sub(r"\s+", " ", (data.get("participant_name") or "").strip())
        vehicle_name = re.sub(r"\s+", " ", (data.get("vehicle_name") or "").strip())
        contest_class = self._normalize_contest_class(data.get("contest_class") or "")
        if not participant_name:
            raise ValueError("Nama peserta / tim wajib diisi.")
        with get_db() as conn:
            existing = conn.execute("SELECT id FROM contest_entries WHERE id = ?", (entry_id,)).fetchone()
            if not existing:
                return self.send_json(404, {"error": "Peserta kontes tidak ditemukan."})
            conn.execute(
                "UPDATE contest_entries SET participant_no = ?, participant_name = ?, vehicle_name = ?, contest_class = ? WHERE id = ?",
                (participant_no, participant_name, vehicle_name, contest_class, entry_id),
            )
            self._recalculate_contest_entries(conn)
            row = conn.execute("SELECT * FROM contest_entries WHERE id = ?", (entry_id,)).fetchone()
        self.send_json(200, self._serialize_contest_entry(row))

    def handle_score_contest_entry(self, entry_id: int) -> None:
        data = self.parse_json_body()
        judge = (data.get("judge") or "juri1").strip().lower()
        if judge not in ("juri1", "juri2"):
            raise ValueError("Pilihan juri harus 'juri1' atau 'juri2'.")
        judge_notes = (data.get("judge_notes") or "").strip()
        raw_scores = data.get("scores") or {}
        with get_db() as conn:
            entry = conn.execute("SELECT * FROM contest_entries WHERE id = ?", (entry_id,)).fetchone()
            if not entry:
                return self.send_json(404, {"error": "Peserta kontes tidak ditemukan."})
            rubrics = self._get_rubrics_for_class(conn, entry["contest_class"])
            clean_scores: dict[str, float] = {}
            if rubrics:
                total = 0.0
                max_total = 0.0
                for r in rubrics:
                    rid = str(r["id"])
                    max_s = float(r["max_score"] or 0)
                    max_total += max_s
                    val = float(raw_scores.get(rid) or 0)
                    if val < 0 or val > max_s:
                        raise ValueError(f"Nilai '{r['criterion_name']}' harus antara 0 dan {max_s:g}.")
                    clean_scores[rid] = round(val, 2)
                    total += val
                final_score = round((total / max_total) * 100, 2) if max_total > 0 else 0.0
            else:
                manual = float(data.get("manual_score") or 0)
                if manual < 0 or manual > 100:
                    raise ValueError("Skor manual harus antara 0 dan 100.")
                total = round(manual, 2)
                max_total = 100.0
                final_score = round(manual, 2)

            ts = now_iso()
            scores_str = json.dumps(clean_scores)
            if judge == "juri1":
                j1_at, j1_total, j1_final = ts, round(total, 2), final_score
                j2_at, j2_total, j2_final = entry["juri2_scored_at"], float(entry["juri2_total_score"] or 0), float(entry["juri2_final_score"] or 0)
                j1_notes = judge_notes
                j2_notes = entry["juri2_notes"] or ""
                conn.execute(
                    "UPDATE contest_entries SET juri1_scores_json = ?, juri1_total_score = ?, juri1_final_score = ?, juri1_notes = ?, juri1_scored_at = ? WHERE id = ?",
                    (scores_str, j1_total, j1_final, j1_notes, ts, entry_id),
                )
            else:
                j1_at, j1_total, j1_final = entry["juri1_scored_at"], float(entry["juri1_total_score"] or 0), float(entry["juri1_final_score"] or 0)
                j2_at, j2_total, j2_final = ts, round(total, 2), final_score
                j1_notes = entry["juri1_notes"] or ""
                j2_notes = judge_notes
                conn.execute(
                    "UPDATE contest_entries SET juri2_scores_json = ?, juri2_total_score = ?, juri2_final_score = ?, juri2_notes = ?, juri2_scored_at = ? WHERE id = ?",
                    (scores_str, j2_total, j2_final, j2_notes, ts, entry_id),
                )

            comb_total, comb_final, comb_at = self._combine_judge_scores(
                j1_at, j1_total, j1_final, j2_at, j2_total, j2_final
            )
            notes_parts = []
            if j1_at and j1_notes:
                notes_parts.append(f"Juri 1: {j1_notes}")
            if j2_at and j2_notes:
                notes_parts.append(f"Juri 2: {j2_notes}")
            combined_notes = " | ".join(notes_parts)
            conn.execute(
                """
                UPDATE contest_entries
                SET scores_json = ?, total_score = ?, max_total_score = ?, final_score = ?, judge_notes = ?, scored_at = ?
                WHERE id = ?
                """,
                (scores_str, comb_total, round(max_total, 2), comb_final, combined_notes, comb_at, entry_id),
            )
            row = conn.execute("SELECT * FROM contest_entries WHERE id = ?", (entry_id,)).fetchone()
        self.send_json(200, self._serialize_contest_entry(row))


if __name__ == "__main__":
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), BengkelHandler)
    print(f"=======================================================")
    print(f" Sistem Informasi Bengkel - SMK INDUSTRI NASIONAL 1")
    print(f" Server berjalan di: http://localhost:{PORT}")
    print(f" Login Admin default: {ADMIN_USERNAME} / {ADMIN_PASSWORD}")
    print(f"=======================================================")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer dihentikan.")
        server.server_close()
