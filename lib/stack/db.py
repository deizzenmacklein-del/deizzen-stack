"""Deizzen Stack SQLite database layer."""
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS = []

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _migration(version, description):
    def deco(fn):
        MIGRATIONS.append((version, description, fn))
        return fn
    return deco

def _default_db_path():
    env = os.environ.get("DEIZZEN_DB_PATH")
    if env:
        return env
    canonical = Path("/var/lib/deizzen-stack/deizzen.db")
    try:
        canonical.parent.mkdir(parents=True, exist_ok=True)
        test = canonical.parent / ".write-test"
        test.touch()
        test.unlink()
        return str(canonical)
    except (PermissionError, OSError):
        fallback = Path.home() / ".local" / "share" / "deizzen-stack" / "deizzen.db"
        fallback.parent.mkdir(parents=True, exist_ok=True)
        return str(fallback)

@_migration(1, "initial schema")
def _m001(conn):
    conn.executescript("""
        CREATE TABLE accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            protocol TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            expires_at TEXT,
            quota_bytes INTEGER NOT NULL DEFAULT 0,
            used_bytes INTEGER NOT NULL DEFAULT 0,
            notes TEXT,
            CHECK (status IN ('active','suspended','expired','deleted')),
            CHECK (protocol IN ('ssh','vless','vmess','trojan'))
        );
        CREATE INDEX idx_accounts_protocol ON accounts(protocol);
        CREATE INDEX idx_accounts_status ON accounts(status);
        CREATE INDEX idx_accounts_expires ON accounts(expires_at);

        CREATE TABLE ssh_account_map (
            account_id INTEGER PRIMARY KEY,
            linux_username TEXT NOT NULL,
            uid INTEGER NOT NULL,
            shell TEXT NOT NULL DEFAULT '/bin/bash',
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );

        CREATE TABLE protocol_credentials (
            account_id INTEGER NOT NULL,
            protocol TEXT NOT NULL,
            credential TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(account_id, protocol),
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );

        CREATE TABLE operations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT,
            status TEXT NOT NULL DEFAULT 'ok',
            detail TEXT
        );
        CREATE INDEX idx_operations_ts ON operations(ts);
        CREATE INDEX idx_operations_action ON operations(action);
    """)

class DB:
    def __init__(self, path=None):
        self.path = path or _default_db_path()
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def _migrate(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at TEXT NOT NULL
            )
        """)
        self.conn.commit()
        applied = {r[0] for r in self.conn.execute("SELECT version FROM schema_migrations")}
        seen = set()
        unique_migrations = []
        for m in MIGRATIONS:
            if m[0] in seen:
                continue
            seen.add(m[0])
            unique_migrations.append(m)
        for version, description, fn in sorted(unique_migrations, key=lambda x: x[0]):
            if version in applied:
                continue
            try:
                fn(self.conn)
                self.conn.execute(
                    "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?,?,?)",
                    (version, description, _now()),
                )
                self.conn.commit()
                applied.add(version)
            except Exception as e:
                self.conn.rollback()
                raise RuntimeError(f"migration {version} ({description}) failed: {e}") from e

    def close(self):
        self.conn.close()

    def log_operation(self, actor, action, target=None, status="ok", detail=None):
        self.conn.execute(
            "INSERT INTO operations (ts, actor, action, target, status, detail) VALUES (?,?,?,?,?,?)",
            (_now(), actor, action, target, status, detail),
        )
        self.conn.commit()

@_migration(2, "relax username uniqueness to (username, protocol)")
def _m002(conn):
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.executescript("""
        BEGIN;
        CREATE TABLE accounts_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            protocol TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            expires_at TEXT,
            quota_bytes INTEGER NOT NULL DEFAULT 0,
            used_bytes INTEGER NOT NULL DEFAULT 0,
            notes TEXT,
            UNIQUE(username, protocol),
            CHECK (status IN ('active','suspended','expired','deleted')),
            CHECK (protocol IN ('ssh','vless','vmess','trojan'))
        );
        INSERT INTO accounts_new (id, username, protocol, status, created_at, expires_at, quota_bytes, used_bytes, notes)
            SELECT id, username, protocol, status, created_at, expires_at, quota_bytes, used_bytes, notes
            FROM accounts;
        DROP TABLE accounts;
        ALTER TABLE accounts_new RENAME TO accounts;
        CREATE INDEX idx_accounts_protocol ON accounts(protocol);
        CREATE INDEX idx_accounts_status ON accounts(status);
        CREATE INDEX idx_accounts_expires ON accounts(expires_at);
        COMMIT;
    """)
    conn.execute("PRAGMA foreign_keys = ON")

@_migration(6, "SSH socket counter snapshots")
def _m006(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS ssh_socket_samples (
            socket_key TEXT PRIMARY KEY,
            account_id INTEGER NOT NULL,
            uplink_bytes INTEGER NOT NULL,
            downlink_bytes INTEGER NOT NULL,
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
    """)

@_migration(3, "usage_samples table")
def _m003(conn):
    conn.executescript("""
        CREATE TABLE usage_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            protocol TEXT NOT NULL,
            email TEXT NOT NULL,
            uplink_bytes INTEGER NOT NULL DEFAULT 0,
            downlink_bytes INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
        CREATE INDEX idx_usage_ts ON usage_samples(ts);
        CREATE INDEX idx_usage_account ON usage_samples(account_id);
        CREATE INDEX idx_usage_email ON usage_samples(email);
    """)

@_migration(3, "usage_samples table")
def _m003(conn):
    conn.executescript("""
        CREATE TABLE usage_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            protocol TEXT NOT NULL,
            email TEXT NOT NULL,
            uplink_bytes INTEGER NOT NULL DEFAULT 0,
            downlink_bytes INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
        CREATE INDEX idx_usage_ts ON usage_samples(ts);
        CREATE INDEX idx_usage_account ON usage_samples(account_id);
        CREATE INDEX idx_usage_email ON usage_samples(email);
    """)


@_migration(4, "auto_renew + ssh password vault")
def _m004(conn):
    conn.executescript("""
        ALTER TABLE accounts ADD COLUMN auto_renew INTEGER NOT NULL DEFAULT 0;
        CREATE TABLE ssh_password_vault (
            account_id INTEGER PRIMARY KEY,
            password_b64 TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
    """)

@_migration(5, "rate_limit + speedtest_results")
def _m005(conn):
    conn.executescript("""
        ALTER TABLE accounts ADD COLUMN rate_limit_kbps INTEGER NOT NULL DEFAULT 0;
        CREATE TABLE speedtest_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            download_mbps REAL,
            upload_mbps REAL,
            ping_ms REAL,
            result_url TEXT,
            server_name TEXT
        );
        CREATE INDEX idx_speedtest_ts ON speedtest_results(ts);
    """)

@_migration(7, "local speed-test reports")
def _m007(conn):
    conn.executescript("""
        ALTER TABLE speedtest_results ADD COLUMN report_path TEXT;
        ALTER TABLE speedtest_results ADD COLUMN json_path TEXT;
    """)


@_migration(8, "protocol usage samples for unmanaged Xray clients")
def _m008(conn):
    conn.executescript("""
        CREATE TABLE protocol_usage_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            protocol TEXT NOT NULL,
            email TEXT NOT NULL,
            uplink_bytes INTEGER NOT NULL DEFAULT 0,
            downlink_bytes INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_protocol_usage_ts ON protocol_usage_samples(ts);
        CREATE INDEX idx_protocol_usage_protocol ON protocol_usage_samples(protocol);
        CREATE INDEX idx_protocol_usage_email ON protocol_usage_samples(email);
    """)


@_migration(9, "SSH tunnel ledger for short-lived relay connections")
def _m009(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS ssh_tunnel_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            peer_port INTEGER NOT NULL,
            uplink_bytes INTEGER NOT NULL DEFAULT 0,
            downlink_bytes INTEGER NOT NULL DEFAULT 0,
            seen_passes INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_tunnel_ledger_port
            ON ssh_tunnel_ledger(peer_port);
        CREATE TABLE IF NOT EXISTS ssh_tunnel_seen (
            peer_port INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL,
            passes INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
    """)


@_migration(10, "SSH device limit per account")
def _m010(conn):
    conn.execute(
        "ALTER TABLE accounts ADD COLUMN device_limit INTEGER NOT NULL DEFAULT 0")


@_migration(11, "Telegram bot users/plans/ownership/state")
def _m011(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS bot_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            max_days INTEGER NOT NULL DEFAULT 30,
            quota_gb REAL NOT NULL DEFAULT 0,
            max_devices INTEGER NOT NULL DEFAULT 0,
            speed_mbps REAL NOT NULL DEFAULT 0,
            max_accounts INTEGER NOT NULL DEFAULT 2
        );
        CREATE TABLE IF NOT EXISTS bot_users (
            tg_id INTEGER PRIMARY KEY,
            first_name TEXT NOT NULL DEFAULT '',
            username TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'new',
            plan_id INTEGER,
            joined_at TEXT NOT NULL,
            requested_at TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_bot_users_status ON bot_users(status);
        CREATE TABLE IF NOT EXISTS bot_ownership (
            account_id INTEGER PRIMARY KEY,
            tg_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_bot_ownership_tg ON bot_ownership(tg_id);
        CREATE TABLE IF NOT EXISTS bot_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            created_at TEXT NOT NULL,
            seen INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_bot_notif_tg ON bot_notifications(tg_id);
        CREATE TABLE IF NOT EXISTS bot_conversations (
            chat_id INTEGER PRIMARY KEY,
            state_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bot_admin_sessions (
            tg_id INTEGER PRIMARY KEY,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            authenticated INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS bot_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS bot_selections (
            tg_id INTEGER PRIMARY KEY,
            tg_ids_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        );
    """)


@_migration(14, "Auto backup, alerts, sales, torrents, referrals, notices")
def _m014(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS bot_referrals (
            referred_tg INTEGER PRIMARY KEY,
            referrer_tg INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'invited',
            created_at TEXT NOT NULL,
            rewarded_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON bot_referrals(referrer_tg);
        CREATE TABLE IF NOT EXISTS bot_torrent_attempts (
            account_id INTEGER PRIMARY KEY,
            username TEXT NOT NULL,
            protocol TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_at TEXT,
            warned_at TEXT
        );
        CREATE TABLE IF NOT EXISTS bot_torrent_daily (
            day TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (day, account_id)
        );
        CREATE TABLE IF NOT EXISTS bot_alert_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            label TEXT NOT NULL DEFAULT '',
            event TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS bot_maintenance_notices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            audience TEXT NOT NULL DEFAULT 'all',
            start_at TEXT NOT NULL,
            duration_min INTEGER NOT NULL DEFAULT 30,
            message TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'scheduled',
            created_at TEXT NOT NULL,
            sent INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            sent_at TEXT,
            back_sent INTEGER NOT NULL DEFAULT 0,
            auto_maint INTEGER NOT NULL DEFAULT 0
        );
    """)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(bot_users)")}
    if cols and "referred_by" not in cols:
        conn.execute("ALTER TABLE bot_users ADD COLUMN referred_by INTEGER NOT NULL DEFAULT 0")


@_migration(13, "Telegram bot paid subscription flow")
def _m013(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS bot_paid_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER NOT NULL,
            plan_key TEXT NOT NULL,
            plan_label TEXT NOT NULL,
            days INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            access TEXT NOT NULL,
            xray_proto TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            code_norm TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            decided_at TEXT,
            granted_at TEXT,
            sub_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_paid_orders_tg ON bot_paid_orders(tg_id);
        CREATE INDEX IF NOT EXISTS idx_paid_orders_status ON bot_paid_orders(status);
        CREATE TABLE IF NOT EXISTS bot_paid_subs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER NOT NULL,
            order_id INTEGER,
            status TEXT NOT NULL DEFAULT 'active',
            plan_key TEXT NOT NULL DEFAULT '',
            plan_label TEXT NOT NULL DEFAULT '',
            days INTEGER NOT NULL DEFAULT 0,
            amount INTEGER NOT NULL DEFAULT 0,
            access TEXT NOT NULL DEFAULT 'ssh',
            xray_proto TEXT NOT NULL DEFAULT '',
            terms_accepted INTEGER NOT NULL DEFAULT 0,
            terms_accepted_at TEXT,
            days_pending INTEGER NOT NULL DEFAULT 0,
            started_at TEXT,
            expires_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_paid_subs_tg ON bot_paid_subs(tg_id);
        CREATE TABLE IF NOT EXISTS bot_paid_sub_accounts (
            account_id INTEGER PRIMARY KEY,
            sub_id INTEGER NOT NULL,
            tg_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_paid_sub_accounts_sub
            ON bot_paid_sub_accounts(sub_id);
        CREATE TABLE IF NOT EXISTS bot_paid_reminders (
            tg_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            expires_for TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            PRIMARY KEY (tg_id, kind, expires_for)
        );
    """)


@_migration(12, "Telegram bot renewal requests")
def _m012(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS bot_renewals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER NOT NULL,
            account_id INTEGER NOT NULL,
            days INTEGER NOT NULL DEFAULT 30,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            decided_at TEXT,
            FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_bot_renewals_tg ON bot_renewals(tg_id);
        CREATE INDEX IF NOT EXISTS idx_bot_renewals_status ON bot_renewals(status);
    """)
