"""
PlayWithoutLimits - License Server
Supports PostgreSQL (Supabase/Render) via DATABASE_URL env var.
Env vars required:
  BOT_SECRET    - secret shared with Discord bot
  HMAC_SECRET   - secret shared with Java loader (min 32 chars)
  DATABASE_URL  - postgres://... (from Supabase or Render)
  PORT          - set automatically by Render
"""
import os, hashlib, hmac, time, secrets, logging, psycopg2, psycopg2.extras
from dotenv import load_dotenv
load_dotenv()
from flask import Flask, request, jsonify, abort
from functools import wraps
from collections import defaultdict
from threading import Lock

# ─────────────────────────────── Config ───────────────────────────────
BOT_SECRET   = os.environ.get("BOT_SECRET",   "CHANGE_ME_BOT_SECRET")
HMAC_SECRET  = os.environ.get("HMAC_SECRET",  "CHANGE_ME_HMAC_SECRET_MIN_32_CHARS")
DATABASE_URL = os.environ.get("DATABASE_URL", "")

TIMESTAMP_TOLERANCE = 120
RATE_LIMIT_PER_MIN  = 8

# ────────────────────────────── App setup ─────────────────────────────
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("pwl")
app = Flask(__name__)

# ──────────────────────────────── DB ──────────────────────────────────
def get_db():
    url = DATABASE_URL
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    conn = psycopg2.connect(url, cursor_factory=psycopg2.extras.RealDictCursor, sslmode="require")
    return conn

def init_db():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS licenses (
                    id                SERIAL PRIMARY KEY,
                    key_hash          TEXT   UNIQUE NOT NULL,
                    discord_user_id   TEXT   NOT NULL,
                    discord_username  TEXT,
                    hwid_hash         TEXT,
                    created_at        BIGINT NOT NULL,
                    expires_at        BIGINT,
                    is_active         INTEGER DEFAULT 1
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS audit_log (
                    id         SERIAL PRIMARY KEY,
                    ts         BIGINT NOT NULL,
                    action     TEXT   NOT NULL,
                    discord_id TEXT,
                    ip         TEXT,
                    detail     TEXT
                )
            """)
        conn.commit()

def audit(action, discord_id=None, ip=None, detail=None):
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_log (ts,action,discord_id,ip,detail) VALUES (%s,%s,%s,%s,%s)",
                    (int(time.time()), action, discord_id, ip, detail)
                )
            conn.commit()
    except Exception as e:
        log.warning(f"audit failed: {e}")

# ──────────────────────────── Rate limiting ────────────────────────────
_rl_lock  = Lock()
_rl_store = defaultdict(list)

def is_rate_limited(ip: str) -> bool:
    now = time.time()
    with _rl_lock:
        _rl_store[ip] = [t for t in _rl_store[ip] if now - t < 60]
        if len(_rl_store[ip]) >= RATE_LIMIT_PER_MIN:
            return True
        _rl_store[ip].append(now)
        return False

# ──────────────────────────── Crypto helpers ───────────────────────────
def sha256(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()

def verify_hmac(key: str, hwid: str, timestamp: str, sig: str) -> bool:
    try:
        ts = int(timestamp)
        if abs(time.time() - ts) > TIMESTAMP_TOLERANCE:
            return False
    except (ValueError, TypeError):
        return False
    sig_input = f"{timestamp}|{key}|{hwid}"
    expected  = hmac.new(
        HMAC_SECRET.encode(),
        sig_input.encode(),
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, sig)

# ─────────────────────────── Decorators ───────────────────────────────
def require_bot_secret(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        if request.headers.get("X-Bot-Secret") != BOT_SECRET:
            abort(403)
        return f(*args, **kwargs)
    return wrapped

def client_ip():
    return request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()

@app.before_request
def rate_limit():
    ip = client_ip()
    if is_rate_limited(ip):
        log.warning(f"rate limit hit: {ip}")
        return jsonify({"error": "rate_limited"}), 429

# ────────────────────────────── Routes ────────────────────────────────

@app.route("/health")
def health():
    return jsonify({"status": "ok", "ts": int(time.time())})

@app.route("/dbtest")
def dbtest():
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return jsonify({"db": "ok"})
    except Exception as e:
        return jsonify({"db": "error", "msg": str(e)}), 500

@app.route("/api/v1/validate", methods=["POST"])
def validate():
    data = request.get_json(silent=True) or {}
    key       = str(data.get("key",       "")).strip()
    hwid      = str(data.get("hwid",      "")).strip()
    timestamp = str(data.get("timestamp", "")).strip()
    sig       = str(data.get("sig",       "")).strip()
    ip        = client_ip()

    if not all([key, hwid, timestamp, sig]):
        return jsonify({"valid": False, "error": "missing_fields"}), 400

    if not verify_hmac(key, hwid, timestamp, sig):
        log.warning(f"bad sig from {ip}, key={key[:8]}...")
        audit("bad_sig", ip=ip, detail=key[:12])
        return jsonify({"valid": False, "error": "invalid_signature"}), 200

    key_hash  = sha256(key)
    hwid_hash = sha256(hwid)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM licenses WHERE key_hash = %s", (key_hash,))
            row = cur.fetchone()

        if not row:
            audit("invalid_key", ip=ip, detail=key[:12])
            return jsonify({"valid": False, "error": "invalid_key"})

        if not row["is_active"]:
            audit("revoked_attempt", discord_id=row["discord_user_id"], ip=ip)
            return jsonify({"valid": False, "error": "revoked"})

        now = int(time.time())
        if row["expires_at"] and row["expires_at"] < now:
            audit("expired_attempt", discord_id=row["discord_user_id"], ip=ip)
            return jsonify({"valid": False, "error": "expired"})

        if row["hwid_hash"] is None:
            with conn.cursor() as cur2:
                cur2.execute(
                    "UPDATE licenses SET hwid_hash = %s WHERE key_hash = %s",
                    (hwid_hash, key_hash)
                )
            conn.commit()
            audit("hwid_bound", discord_id=row["discord_user_id"], ip=ip)
        elif row["hwid_hash"] != hwid_hash:
            audit("hwid_mismatch", discord_id=row["discord_user_id"], ip=ip)
            return jsonify({"valid": False, "error": "hwid_mismatch"})

    audit("valid_login", discord_id=row["discord_user_id"], ip=ip)
    return jsonify({"valid": True, "expires_at": row["expires_at"], "lifetime": row["expires_at"] is None})


@app.route("/api/v1/generate", methods=["POST"])
@require_bot_secret
def generate():
    data = request.get_json(silent=True) or {}
    discord_user_id  = str(data.get("discord_user_id",  "")).strip()
    discord_username = str(data.get("discord_username", "")).strip()
    duration_days    = data.get("duration_days")

    if not discord_user_id:
        return jsonify({"error": "missing_discord_user_id"}), 400

    raw = secrets.token_hex(12).upper()
    key = f"PWL-{raw[0:8]}-{raw[8:16]}-{raw[16:24]}"
    key_hash = sha256(key)

    now        = int(time.time())
    expires_at = (now + int(duration_days) * 86400) if duration_days else None

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE licenses SET is_active = 0 WHERE discord_user_id = %s",
                (discord_user_id,)
            )
            cur.execute("""
                INSERT INTO licenses (key_hash, discord_user_id, discord_username, created_at, expires_at)
                VALUES (%s, %s, %s, %s, %s)
            """, (key_hash, discord_user_id, discord_username, now, expires_at))
        conn.commit()

    audit("generated", discord_id=discord_user_id, detail=f"duration={duration_days}")
    log.info(f"Key generated for {discord_username} ({discord_user_id})")
    return jsonify({"key": key, "expires_at": expires_at})


@app.route("/api/v1/revoke", methods=["POST"])
@require_bot_secret
def revoke():
    data = request.get_json(silent=True) or {}
    discord_user_id = str(data.get("discord_user_id", "")).strip()
    if not discord_user_id:
        return jsonify({"error": "missing_discord_user_id"}), 400

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE licenses SET is_active = 0 WHERE discord_user_id = %s AND is_active = 1",
                (discord_user_id,)
            )
            affected = cur.rowcount
        conn.commit()

    if affected == 0:
        return jsonify({"error": "not_found"}), 404
    audit("revoked", discord_id=discord_user_id)
    return jsonify({"success": True})


@app.route("/api/v1/check", methods=["POST"])
@require_bot_secret
def check():
    data = request.get_json(silent=True) or {}
    discord_user_id = str(data.get("discord_user_id", "")).strip()
    if not discord_user_id:
        return jsonify({"error": "missing_discord_user_id"}), 400

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM licenses WHERE discord_user_id = %s ORDER BY created_at DESC LIMIT 1",
                (discord_user_id,)
            )
            row = cur.fetchone()

    if not row:
        return jsonify({"found": False})
    return jsonify({
        "found":            True,
        "discord_username": row["discord_username"],
        "hwid_bound":       row["hwid_hash"] is not None,
        "created_at":       row["created_at"],
        "expires_at":       row["expires_at"],
        "is_active":        bool(row["is_active"])
    })


@app.route("/api/v1/reset_hwid", methods=["POST"])
@require_bot_secret
def reset_hwid():
    data = request.get_json(silent=True) or {}
    discord_user_id = str(data.get("discord_user_id", "")).strip()
    if not discord_user_id:
        return jsonify({"error": "missing_discord_user_id"}), 400

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE licenses SET hwid_hash = NULL WHERE discord_user_id = %s AND is_active = 1",
                (discord_user_id,)
            )
            affected = cur.rowcount
        conn.commit()

    if affected == 0:
        return jsonify({"error": "not_found"}), 404
    audit("hwid_reset", discord_id=discord_user_id)
    return jsonify({"success": True})


@app.route("/api/v1/list_active", methods=["POST"])
@require_bot_secret
def list_active():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT discord_username, discord_user_id, expires_at, hwid_hash IS NOT NULL as bound "
                "FROM licenses WHERE is_active = 1 ORDER BY created_at DESC"
            )
            rows = cur.fetchall()
    return jsonify([dict(r) for r in rows])


# ──────────────────────────────── Main ────────────────────────────────
# Init DB au démarrage (gunicorn + direct)
try:
    init_db()
    log.info("DB initialisée OK")
except Exception as _e:
    log.error(f"init_db failed: {_e}")

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    log.info(f"Starting PWL license server on port {port}")
    app.run(host="0.0.0.0", port=port, debug=False)
