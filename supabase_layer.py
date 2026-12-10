"""
supabase_layer.py — طبقة اتصال Supabase (PostgreSQL) تحاكي واجهة sqlite3 التي يستخدمها البوت.
الكود الحالي (c.execute / commit / fetchone / lastrowid / INSERT OR IGNORE ...) يعمل بلا تغيير.

المتغيرات:
  DATABASE_URL   رابط Session/Transaction Pooler من Supabase (Settings ▸ Database ▸ Connection string ▸ Pooler)
  PG_POOL_MAX    أقصى اتصالات متزامنة (افتراضي 20)
بدون DATABASE_URL يعمل البوت على SQLite كما كان (USE_PG=False).
"""
import logging
import os
import re
import sqlite3
import threading

log = logging.getLogger("obeida.pg")

DATABASE_URL = (os.environ.get('DATABASE_URL') or os.environ.get('SUPABASE_DB_URL') or '').strip()
USE_PG = DATABASE_URL.startswith(('postgres://', 'postgresql://'))
SCHEMA_MAIN = os.environ.get('PG_SCHEMA_MAIN', 'obeida')
SCHEMA_SUB = os.environ.get('PG_SCHEMA_SUB', 'obeida_sub')
POOL_MAX = int(os.environ.get('PG_POOL_MAX', '20'))

CORE_TABLES = ('users', 'system_settings', 'signals', 'activation_codes', 'admins')

if USE_PG:
    import psycopg2
    import psycopg2.extensions
    import psycopg2.pool

    # NUMERIC (مثل SUM/AVG) ⇒ int/float بدل Decimal حتى تعمل العمليات الحسابية بالكود كما في SQLite
    def _num(v, _cur):
        if v is None:
            return None
        return int(v) if re.fullmatch(r'-?\d+', v) else float(v)

    psycopg2.extensions.register_type(psycopg2.extensions.new_type(psycopg2.extensions.DECIMAL.values, 'NUM2', _num))

_pool = None
_pool_lock = threading.Lock()
_sem = threading.BoundedSemaphore(POOL_MAX)
_meta_cache = {}


def _get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = psycopg2.pool.ThreadedConnectionPool(
                1, POOL_MAX, DATABASE_URL, connect_timeout=10, sslmode=os.environ.get('PGSSLMODE', 'require'),
                keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3,
                application_name='obeida-bot')
    return _pool


# ---------------------------------------------------------------- Row / Cursor
class Row(tuple):
    """tuple يدعم row['col'] و dict(row) مثل sqlite3.Row"""
    def __new__(cls, vals, cols):
        o = super().__new__(cls, vals)
        o._cols = list(cols)
        return o

    def keys(self):
        return list(self._cols)

    def __getitem__(self, k):
        if isinstance(k, str):
            return tuple.__getitem__(self, self._cols.index(k))
        return tuple.__getitem__(self, k)


class _Cur:
    def __init__(self):
        self.rowcount = -1
        self.lastrowid = None
        self.description = None
        self._rows = []
        self._i = 0

    def fetchone(self):
        if self._i < len(self._rows):
            r = self._rows[self._i]
            self._i += 1
            return r
        return None

    def fetchall(self):
        r = self._rows[self._i:]
        self._i = len(self._rows)
        return r

    def __iter__(self):
        return iter(self.fetchall())


# ---------------------------------------------------------------- SQL translation (sqlite ⇒ postgres)
_TS = "to_char(now() at time zone 'utc','YYYY-MM-DD HH24:MI:SS')"
_DAY = "to_char(now() at time zone 'utc','YYYY-MM-DD')"
_RE_DT_Q = re.compile(r"datetime\(\s*'now'\s*,\s*\?\s*\)", re.I)
_RE_DT_L = re.compile(r"datetime\(\s*'now'\s*,\s*'([^']*)'\s*\)", re.I)
_RE_DT_0 = re.compile(r"datetime\(\s*'now'\s*\)", re.I)
_RE_D_Q = re.compile(r"(?<![\w])date\(\s*'now'\s*,\s*\?\s*\)", re.I)
_RE_D_COL = re.compile(r"(?<![\w])date\(\s*([A-Za-z_][\w\.]*)\s*\)", re.I)
_RE_SUMB = re.compile(r"SUM\(\s*(COALESCE\([^()]*\)|[A-Za-z_][\w\.]*)\s*=\s*'(\w+)'\s*\)", re.I)
_RE_MAX = re.compile(r"\bMAX\(([^()]*,[^()]*)\)", re.I)
_RE_CT = re.compile(r"\bCURRENT_TIMESTAMP\b", re.I)
_RE_INS_OR = re.compile(r"\s*INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+(\w+)\s*(?:\(([^)]*)\))?", re.I)
_RE_INS = re.compile(r"\s*INSERT\s+INTO\s+(\w+)", re.I)


class PGConn:
    row_factory = None   # يُضبط من الكود (sqlite3.Row) — نعيد Row دائماً

    def __init__(self, schema):
        if not _sem.acquire(timeout=30):
            raise RuntimeError("DB pool exhausted")
        self.schema = schema
        self._raw = None
        self._need_path = True

    # ---- اتصال
    def _ensure(self):
        if self._raw is None or self._raw.closed:
            self._raw = _get_pool().getconn()
            self._raw.autocommit = False
            self._need_path = True
        return self._raw

    def _drop(self):
        raw, self._raw = self._raw, None
        if raw is not None:
            try:
                _get_pool().putconn(raw, close=True)
            except Exception:
                pass

    def _meta(self, table):
        key = (self.schema, table.lower())
        if key in _meta_cache:
            return _meta_cache[key]
        cu = self._ensure().cursor()
        cu.execute("""SELECT a.attname, COALESCE(i.indisprimary, false)
                      FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                      LEFT JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary AND a.attnum = ANY(i.indkey)
                      WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum""",
                   (self.schema, table.lower()))
        rows = cu.fetchall()
        cu.close()
        meta = ([r[0] for r in rows if r[1]], [r[0] for r in rows])
        if rows:
            _meta_cache[key] = meta
        return meta

    # ---- ترجمة
    def _prep(self, sql, has_params):
        s = sql.strip().rstrip(';')
        u = s.upper()
        if u.startswith('PRAGMA'):
            return 'PRAGMA', s, False
        if u.startswith(('CREATE TABLE', 'CREATE INDEX', 'CREATE UNIQUE INDEX')):
            return 'NOOP', s, False      # الجداول تُنشأ من supabase_schema.sql
        if u.startswith('ALTER TABLE'):
            s = re.sub(r'ADD COLUMN\s+(?!IF NOT EXISTS)', 'ADD COLUMN IF NOT EXISTS ', s, flags=re.I)
        if has_params:
            s = s.replace('%', '%%')
        s = _RE_DT_Q.sub(f"to_char((now() at time zone 'utc') + (?)::interval,'YYYY-MM-DD HH24:MI:SS')", s)
        s = _RE_DT_L.sub(lambda m: f"to_char((now() at time zone 'utc') + interval '{m.group(1)}','YYYY-MM-DD HH24:MI:SS')", s)
        s = _RE_DT_0.sub(_TS, s)
        s = _RE_D_Q.sub("to_char((now() at time zone 'utc') + (?)::interval,'YYYY-MM-DD')", s)
        s = _RE_D_COL.sub(lambda m: f"substr({m.group(1)},1,10)", s)
        s = _RE_SUMB.sub(lambda m: f"SUM(CASE WHEN {m.group(1)} = '{m.group(2)}' THEN 1 ELSE 0 END)", s)
        s = _RE_MAX.sub(lambda m: f"GREATEST({m.group(1)})", s)
        s = _RE_CT.sub(f"({_TS})", s)
        returning = False
        m = _RE_INS_OR.match(s)
        if m:
            mode, table = m.group(1).upper(), m.group(2)
            s = re.sub(r'INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO', 'INSERT INTO', s, count=1, flags=re.I)
            if mode == 'IGNORE':
                s += ' ON CONFLICT DO NOTHING'
            else:
                cols = [c.strip() for c in (m.group(3) or '').split(',') if c.strip()]
                pks, _ = self._meta(table)
                upd = [c for c in cols if c not in pks]
                if upd and pks:
                    s += f" ON CONFLICT ({', '.join(pks)}) DO UPDATE SET " + ', '.join(f"{c} = EXCLUDED.{c}" for c in upd)
                else:
                    s += ' ON CONFLICT DO NOTHING'
        else:
            m = _RE_INS.match(s)
            if m and 'ON CONFLICT' not in s.upper() and 'RETURNING' not in s.upper():
                if 'id' in self._meta(m.group(1))[1]:
                    s += ' RETURNING id'
                    returning = True
        return 'SQL', s.replace('?', '%s'), returning

    def _pragma(self, s, cur):
        m = re.match(r"PRAGMA\s+table_info\((\w+)\)", s, re.I)
        if m:
            _, cols = self._meta(m.group(1))
            cur._rows = [Row((i, c, 'TEXT', 0, None, 0), ('cid', 'name', 'type', 'notnull', 'dflt_value', 'pk')) for i, c in enumerate(cols)]
        elif re.match(r"PRAGMA\s+quick_check", s, re.I):
            cur._rows = [Row(('ok',), ('quick_check',))]
        return cur

    # ---- تنفيذ
    def execute(self, sql, params=()):
        params = tuple(int(p) if isinstance(p, bool) else p for p in (params or ()))
        cur = _Cur()
        for attempt in (0, 1):
            try:
                kind, s, returning = self._prep(sql, bool(params))
                if kind == 'NOOP':
                    return cur
                if kind == 'PRAGMA':
                    return self._pragma(s, cur)
                raw = self._ensure()
                cu = raw.cursor()
                if self._need_path:
                    cu.execute(f'SET LOCAL search_path TO "{self.schema}", public')
                    self._need_path = False
                cu.execute(s, params if params else None)
                cur.rowcount = cu.rowcount
                cur.description = cu.description
                if cu.description:
                    cols = [d[0] for d in cu.description]
                    rows = [Row(r, cols) for r in cu.fetchall()]
                    if returning:
                        cur.lastrowid = rows[0][0] if rows else None
                    else:
                        cur._rows = rows
                cu.close()
                return cur
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
                log.warning("pg reconnect (%s)", str(e)[:80])
                self._drop()
                if attempt == 1:
                    raise
            except psycopg2.IntegrityError as e:
                self.rollback()
                raise sqlite3.IntegrityError(str(e))
            except psycopg2.Error:
                self.rollback()
                raise
        return cur

    def commit(self):
        if self._raw is not None and not self._raw.closed:
            self._raw.commit()
        self._need_path = True

    def rollback(self):
        if self._raw is not None and not self._raw.closed:
            try:
                self._raw.rollback()
            except Exception:
                self._drop()
        self._need_path = True

    def close(self):
        try:
            if self._raw is not None:
                if self._raw.closed:
                    self._drop()
                else:
                    try:
                        self._raw.rollback()
                        _get_pool().putconn(self._raw)
                    except Exception:
                        self._drop()
                    self._raw = None
        finally:
            _sem.release()


from contextlib import contextmanager


@contextmanager
def pg_conn(sub=False):
    c = PGConn(SCHEMA_SUB if sub else SCHEMA_MAIN)
    try:
        yield c
    finally:
        c.close()


def check_schema():
    """يرجع قائمة الجداول الناقصة (فارغة = السكيما جاهزة)"""
    missing = []
    try:
        with pg_conn() as c:
            for t in CORE_TABLES:
                if not c._meta(t)[1]:
                    missing.append(f"{SCHEMA_MAIN}.{t}")
        with pg_conn(sub=True) as c:
            for t in ('users', 'active_subscriptions', 'usage_stats'):
                if not c._meta(t)[1]:
                    missing.append(f"{SCHEMA_SUB}.{t}")
    except Exception as e:
        return [f"connection: {e}"]
    return missing


def pg_ping():
    try:
        with pg_conn() as c:
            return c.execute("SELECT 1").fetchone()[0] == 1
    except Exception:
        return False
