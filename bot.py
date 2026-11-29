#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Obeida Trading Bot V9.0
نظام تحليل ثلاثي + أكواد تفعيل + تحكم كامل من تيليجرام + إحالة + نقاط
"""
import logging
import base64
import os
import sqlite3
import re
import requests
import threading
import time
import sys
import traceback
import asyncio
import json
import shutil
import hashlib
import secrets
import random
import string
import io
import csv
import zipfile
import tempfile
import markupsafe
from collections import deque
from datetime import datetime, timedelta
from functools import wraps
from contextlib import contextmanager

from telegram import (
    Update, ReplyKeyboardMarkup, InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardRemove
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes, ConversationHandler, ApplicationHandlerStop, TypeHandler
)

from flask import (
    Flask, request, render_template_string, session, redirect, url_for, Response
)
from PIL import Image
import pytz

# ============================================
# الإعدادات
# ============================================
TOKEN = os.environ.get('TOKEN')
if not TOKEN:
    raise ValueError("TOKEN مطلوب")

MISTRAL_KEY = os.environ.get('MISTRAL_KEY')
if not MISTRAL_KEY:
    raise ValueError("MISTRAL_KEY مطلوب")

MISTRAL_URL = "https://codex-relay.codes/v1/chat/completions"
MODELS_FOR_ANALYSIS = ["gpt-6.1-sol", "gpt-6-astra", "gpt-6-luna"]
MODEL_CHAT = "gpt-6-luna"

DB_NAME = "abood-gpt.db"
SUBSCRIPTION_DB_NAME = "subscription_system.db"
IMAGE_CACHE_DIR = "image_cache"
BACKUP_DIR = "backups"
MAX_IMAGE_SIZE = (1024, 1024)
IMAGE_QUALITY = 95

ADMIN_ID = int(os.environ.get('ADMIN_ID', '6207431030'))
SECRET_KEY = os.environ.get('FLASK_SECRET_KEY', secrets.token_hex(32))
ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'Obeida059')
ADMIN_PASSWORD_RAW = os.environ.get('ADMIN_PASSWORD', 'Obeida059')
ADMIN_PASSWORD = hashlib.sha256(ADMIN_PASSWORD_RAW.encode()).hexdigest()

# القنوات الافتراضية (قابلة للتعديل من تيليجرام)
DEFAULT_CHANNELS = {
    'main': '@ObeidaTrading',
    'support': '@Sz2zv',
    'group': '',
    'backup': ''
}

CANDLE_SPEEDS = ["S5", "S10", "S15", "S30", "M1", "M2", "M3", "M5", "M10", "M15", "M30", "H1", "H4", "D1"]
TRADE_TIMES = ["قصير (1m-15m)", "متوسط (4h-Daily)", "طويل (Weekly-Monthly)"]

for d in [IMAGE_CACHE_DIR, BACKUP_DIR]:
    if not os.path.exists(d):
        os.makedirs(d)

# حالات المحادثة
(
    MAIN_MENU, SETTINGS_CANDLE, SETTINGS_TIME, CHAT_MODE, ANALYZE_MODE,
    RECOMMENDATION_MODE, CATEGORY_SELECTION, SUPPORT_MODE,
    ACTIVATE_CODE_MODE, ADMIN_MAIN, ADMIN_SETTINGS, ADMIN_USERS,
    ADMIN_GEN_CODE, ADMIN_CHANNELS, ADMIN_BROADCAST, ADMIN_ADD_SUB,
    ADMIN_USER_ACTION
) = range(17)

# ============================================
# الإعدادات الافتراضية
# ============================================
DEFAULT_SETTINGS = {
    'free_analyses_limit': 2,          # تحليلات تجريبية مجانية لكل مستخدم (0=قفل صارم، -1=مفتوح)
    'analysis_requires_subscription': 1,
    'channel_auto_post': 1,
    'channel_min_confidence': 85,
    'support_enabled': 1,
    'rate_limit_per_minute': 30,
    'referral_points': 10,
    'analysis_points': 1,
    'chat_points': 1,
    'daily_limit_basic': 5,            # 0 = بلا حد
    'daily_limit_pro': 20,
    'daily_limit_vip': 0,
    'plan_price_basic': 5,             # سعر الباقة الشهري (لتقدير القيمة في الإحصائيات)
    'plan_price_pro': 10,
    'plan_price_vip': 20,
    'redeem_day_points': 50,
    'redeem_week_points': 300,
    'redeem_month_points': 1000,
    'maintenance': 0,
    'maintenance_message': '🛠️ البوت تحت الصيانة حالياً، سنعود قريباً.',
    'admin_notifications': 1,
    'daily_report': 1,
    'news_warnings': 1,
    'mtf_enabled': 1,
}

# (المفتاح، الوصف، النوع، الحد الأدنى، الحد الأعلى) - يستخدمها محرر الإعدادات في تيليجرام والويب
SETTING_META = [
    ('free_analyses_limit', '🎁 التحليلات التجريبية لكل مستخدم (-1 مفتوح)', 'int', -1, 1000),
    ('analysis_requires_subscription', '🔒 التحليل يتطلب اشتراكاً', 'bool', 0, 1),
    ('channel_auto_post', '📢 النشر التلقائي بالقناة', 'bool', 0, 1),
    ('channel_min_confidence', '📊 حد ثقة النشر', 'int', 0, 100),
    ('support_enabled', '🆘 الدعم الفني', 'bool', 0, 1),
    ('rate_limit_per_minute', '🚦 حد الطلبات بالدقيقة', 'int', 1, 1000),
    ('referral_points', '👥 نقاط الإحالة', 'int', 0, 10000),
    ('analysis_points', '⭐ نقاط لكل تحليل', 'int', 0, 1000),
    ('chat_points', '💬 نقاط لكل دردشة', 'int', 0, 1000),
    ('daily_limit_basic', '📅 حد التحليلات اليومي - Basic (0=بلا حد)', 'int', 0, 100000),
    ('daily_limit_pro', '📅 حد التحليلات اليومي - Pro', 'int', 0, 100000),
    ('daily_limit_vip', '📅 حد التحليلات اليومي - VIP', 'int', 0, 100000),
    ('plan_price_basic', '💲 سعر Basic الشهري', 'int', 0, 100000),
    ('plan_price_pro', '💲 سعر Pro الشهري', 'int', 0, 100000),
    ('plan_price_vip', '💲 سعر VIP الشهري', 'int', 0, 100000),
    ('redeem_day_points', '🎁 نقاط استبدال يوم', 'int', 0, 1000000),
    ('redeem_week_points', '🎁 نقاط استبدال أسبوع', 'int', 0, 1000000),
    ('redeem_month_points', '🎁 نقاط استبدال شهر', 'int', 0, 1000000),
    ('maintenance', '🛠️ وضع الصيانة', 'bool', 0, 1),
    ('maintenance_message', '📝 رسالة الصيانة', 'text', 0, 0),
    ('admin_notifications', '🔔 إشعارات الأدمن الفورية', 'bool', 0, 1),
    ('daily_report', '📰 التقرير اليومي', 'bool', 0, 1),
    ('news_warnings', '📰 تحذيرات الأخبار الاقتصادية', 'bool', 0, 1),
    ('mtf_enabled', '🖼️ تحليل متعدد الفريمات تلقائياً', 'bool', 0, 1),
]
SETTING_INDEX = {m[0]: m for m in SETTING_META}

# ============================================
# العملات
# ============================================
CATEGORIES = {
    "أزواج العملات 🏛️": [
        "EUR/USD (OTC)", "GBP/USD (OTC)", "USD/JPY (OTC)", "USD/CHF (OTC)",
        "AUD/USD (OTC)", "USD/CAD (OTC)", "NZD/USD (OTC)", "EUR/GBP (OTC)",
        "EUR/JPY (OTC)", "GBP/JPY (OTC)", "EUR/CHF (OTC)", "AUD/JPY (OTC)",
    ],
    "مؤشرات الأسواق 📊": [
        "S&P 500 (OTC)", "Dow Jones (OTC)", "Nasdaq 100 (OTC)",
        "DAX 40 (OTC)", "CAC 40 (OTC)", "FTSE 100 (OTC)",
    ],
    "سلع وطاقة 🕯️": [
        "Gold (OTC)", "Silver (OTC)", "UKOIL (OTC)",
        "USOIL (OTC)", "Natural Gas (OTC)",
    ],
    "أسهم الشركات 🍎": [
        "Apple (OTC)", "Amazon (OTC)", "Google (OTC)", "Facebook (OTC)",
        "Microsoft (OTC)", "Tesla (OTC)", "Netflix (OTC)", "Intel (OTC)",
    ]
}

TRADINGVIEW_SYMBOLS = {
    "EUR/USD (OTC)": "FX:EURUSD", "GBP/USD (OTC)": "FX:GBPUSD",
    "USD/JPY (OTC)": "FX:USDJPY", "USD/CHF (OTC)": "FX:USDCHF",
    "AUD/USD (OTC)": "FX:AUDUSD", "USD/CAD (OTC)": "FX:USDCAD",
    "NZD/USD (OTC)": "FX:NZDUSD", "EUR/GBP (OTC)": "FX:EURGBP",
    "EUR/JPY (OTC)": "FX:EURJPY", "GBP/JPY (OTC)": "FX:GBPJPY",
    "EUR/CHF (OTC)": "FX:EURCHF", "AUD/JPY (OTC)": "FX:AUDJPY",
    "S&P 500 (OTC)": "SP:SPX", "Dow Jones (OTC)": "DJ:DJI",
    "Nasdaq 100 (OTC)": "NASDAQ:NDX", "DAX 40 (OTC)": "GER30",
    "CAC 40 (OTC)": "FRA40", "FTSE 100 (OTC)": "UK100",
    "Gold (OTC)": "TVC:GOLD", "Silver (OTC)": "TVC:SILVER",
    "UKOIL (OTC)": "TVC:UKOIL", "USOIL (OTC)": "TVC:USOIL",
    "Natural Gas (OTC)": "TVC:NATGAS",
    "Apple (OTC)": "NASDAQ:AAPL", "Amazon (OTC)": "NASDAQ:AMZN",
    "Google (OTC)": "NASDAQ:GOOGL", "Facebook (OTC)": "NASDAQ:META",
    "Microsoft (OTC)": "NASDAQ:MSFT", "Tesla (OTC)": "NASDAQ:TSLA",
    "Netflix (OTC)": "NASDAQ:NFLX", "Intel (OTC)": "NASDAQ:INTC",
}

# ============================================
# أدوات قاعدة البيانات
# ============================================
@contextmanager
def db_conn(db_name=DB_NAME):
    conn = None
    try:
        conn = sqlite3.connect(db_name, timeout=30)
        yield conn
    finally:
        if conn:
            conn.close()


def log_change(action, user_id, details=""):
    try:
        with db_conn() as c:
            cur = c.cursor()
            cur.execute(
                "INSERT INTO data_log (action, user_id, details, timestamp) "
                "VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
                (action, user_id, details)
            )
            c.commit()
    except Exception:
        pass


# ============================================
# نظام الإعدادات
# ============================================
class SystemSettings:
    @staticmethod
    def init_db():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                CREATE TABLE IF NOT EXISTS system_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_by INTEGER
                )
            ''')
            for k, v in DEFAULT_SETTINGS.items():
                cur.execute(
                    "INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)",
                    (k, str(v))
                )
            c.commit()

    @staticmethod
    def get(key, default=None):
        try:
            with db_conn() as c:
                cur = c.cursor()
                cur.execute("SELECT value FROM system_settings WHERE key = ?", (key,))
                row = cur.fetchone()
                if row:
                    try:
                        return int(row[0])
                    except ValueError:
                        return row[0]
            return default if default is not None else DEFAULT_SETTINGS.get(key)
        except Exception:
            return DEFAULT_SETTINGS.get(key)

    @staticmethod
    def set(key, value, updated_by=None):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                INSERT OR REPLACE INTO system_settings (key, value, updated_by, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ''', (key, str(value), updated_by))
            c.commit()
        log_change("settings_update", updated_by or 0, f"{key}={value}")


# ============================================
# نظام القنوات (ديناميكي)
# ============================================
class ChannelSettings:
    @staticmethod
    def init_db():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                CREATE TABLE IF NOT EXISTS channel_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            for k, v in DEFAULT_CHANNELS.items():
                cur.execute(
                    "INSERT OR IGNORE INTO channel_settings (key, value) VALUES (?, ?)",
                    (k, v)
                )
            c.commit()

    @staticmethod
    def get(key='main'):
        try:
            with db_conn() as c:
                cur = c.cursor()
                cur.execute("SELECT value FROM channel_settings WHERE key = ?", (key,))
                row = cur.fetchone()
                return row[0] if row and row[0] else DEFAULT_CHANNELS.get(key, '')
        except Exception:
            return DEFAULT_CHANNELS.get(key, '')

    @staticmethod
    def set(key, value):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                INSERT OR REPLACE INTO channel_settings (key, value, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
            ''', (key, value))
            c.commit()


# ============================================
# نظام أكواد التفعيل
# ============================================
# ============================================
# نظام الإحالة والنقاط
# ============================================
# ============================================
# نظام الدعم
# ============================================
class SupportSystem:
    @staticmethod
    def init_db():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                CREATE TABLE IF NOT EXISTS support_tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    subject TEXT,
                    status TEXT DEFAULT 'open',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    admin_reply TEXT,
                    replied_at TIMESTAMP
                )
            ''')
            c.commit()

    @staticmethod
    def create_ticket(user_id, username, subject, message):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                INSERT INTO support_tickets (user_id, username, subject)
                VALUES (?, ?, ?)
            ''', (user_id, username, f"{subject}: {message[:200]}"))
            tid = cur.lastrowid
            c.commit()
            return tid

    @staticmethod
    def add_reply(ticket_id, reply):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                UPDATE support_tickets
                SET admin_reply = ?, replied_at = CURRENT_TIMESTAMP, status = 'answered'
                WHERE id = ?
            ''', (reply, ticket_id))
            c.commit()
            cur.execute("SELECT user_id FROM support_tickets WHERE id = ?", (ticket_id,))
            row = cur.fetchone()
            return row[0] if row else None

    @staticmethod
    def get_open():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                SELECT id, user_id, username, subject, created_at, status
                FROM support_tickets WHERE status IN ('open','answered')
                ORDER BY created_at DESC LIMIT 30
            ''')
            return cur.fetchall()


# ============================================
# نظام الاشتراكات
# ============================================
# ============================================
# Rate Limiting
# ============================================
class RateLimiter:
    def __init__(self):
        self.calls = {}  # {user_id: [timestamps]}
        self.lock = threading.Lock()

    def is_allowed(self, user_id, limit_per_minute=None):
        if is_admin(user_id):
            return True
        limit = limit_per_minute or SystemSettings.get('rate_limit_per_minute', 30)
        now = time.time()
        with self.lock:
            user_calls = self.calls.get(user_id, [])
            user_calls = [t for t in user_calls if now - t < 60]
            if len(user_calls) >= limit:
                self.calls[user_id] = user_calls
                return False
            user_calls.append(now)
            self.calls[user_id] = user_calls
            return True


rate_limiter = RateLimiter()


# ============================================
# Cache للتحليل (يُحفظ فقط بعد نجاح التحليل)
# ============================================
CACHE_TTL = 300  # 5 دقائق
analysis_cache = {}  # {key: {'result': ..., 'timestamp': ...}}
cache_lock = threading.Lock()


def cache_get(key):
    with cache_lock:
        item = analysis_cache.get(key)
        if item and time.time() - item['timestamp'] < CACHE_TTL:
            return item['result']
        if item:
            analysis_cache.pop(key, None)
        return None


def cache_set(key, result):
    now = time.time()
    with cache_lock:
        # تنظيف المدخلات المنتهية لمنع تضخم الذاكرة
        expired = [k for k, v in analysis_cache.items() if now - v['timestamp'] >= CACHE_TTL]
        for k in expired:
            analysis_cache.pop(k, None)
        analysis_cache[key] = {'result': result, 'timestamp': now}


# ============================================
# أدوات صور
# ============================================
def compress_image(path, max_size=MAX_IMAGE_SIZE, quality=IMAGE_QUALITY):
    try:
        with Image.open(path) as img:
            if img.mode in ('RGBA', 'LA', 'P'):
                bg = Image.new('RGB', img.size, (255, 255, 255))
                if img.mode == 'P':
                    img = img.convert('RGB')
                elif img.mode == 'RGBA':
                    bg.paste(img, mask=img.split()[-1])
                    img = bg
                else:
                    img = img.convert('RGB')
            elif img.mode != 'RGB':
                img = img.convert('RGB')
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            base, _ext = os.path.splitext(path)
            out = f"{base}_c.jpg"
            img.save(out, 'JPEG', quality=quality, optimize=True)
            return out
    except Exception as e:
        print(f"compress: {e}")
        return path


def encode_image(path):
    try:
        with open(path, 'rb') as f:
            return base64.b64encode(f.read()).decode()
    except Exception:
        return None


def safe_remove(path):
    """حذف ملف مؤقت بأمان دون رفع أخطاء"""
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


# ============================================
# جلسة السوق التلقائية
# ============================================
def get_user_timezone(user_id):
    try:
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT country_timezone FROM users WHERE user_id = ?", (user_id,))
            row = cur.fetchone()
            return row[0] if row and row[0] else 'Asia/Gaza'
    except Exception:
        return 'Asia/Gaza'


def get_market_session(user_id=None):
    try:
        utc = datetime.now(pytz.UTC)
        h = utc.hour
        if 13 <= h < 17:
            main, vol = "لندن + نيويورك", "عالية جداً 🔥"
        elif 8 <= h < 13:
            main, vol = "لندن", "مرتفعة 📈"
        elif 13 <= h < 22:
            main, vol = "نيويورك", "عالية 📊"
        elif 0 <= h < 9:
            main, vol = "طوكيو/آسيا", "منخفضة 📉"
        else:
            main, vol = "سيدني", "منخفضة 💤"

        tz = pytz.timezone(get_user_timezone(user_id) if user_id else 'Asia/Gaza')
        local = datetime.now(tz)
        return {
            'session': main, 'volatility': vol,
            'utc_time': utc.strftime('%H:%M UTC'),
            'local_time': local.strftime('%H:%M'),
            'utc_hour': h,
        }
    except Exception:
        return {'session': 'عالمية', 'volatility': 'متوسطة',
                'utc_time': '--:--', 'local_time': '--:--', 'utc_hour': 12}


# ============================================
# إعدادات المستخدم
# ============================================
def save_user_setting(user_id, col, val):
    if col not in ("candle", "trade_time", "chat_context", "country_timezone"):
        raise ValueError("عمود غير مسموح")
    with db_conn() as c:
        cur = c.cursor()
        cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        if not cur.fetchone():
            cur.execute("INSERT INTO users (user_id) VALUES (?)", (user_id,))
        cur.execute(f"UPDATE users SET {col} = ? WHERE user_id = ?", (val, user_id))
        c.commit()


def get_user_setting(user_id):
    try:
        with db_conn() as c:
            cur = c.cursor()
            cur.execute(
                "SELECT candle, trade_time, last_analysis_context, last_analysis_time "
                "FROM users WHERE user_id = ?", (user_id,)
            )
            row = cur.fetchone()
            if row:
                return row
    except Exception:
        pass
    return ("M1", "قصير (1m-15m)", "", None)


def save_analysis_context(user_id, text):
    try:
        with db_conn() as c:
            cur = c.cursor()
            cur.execute(
                "UPDATE users SET last_analysis_context = ?, last_analysis_time = CURRENT_TIMESTAMP "
                "WHERE user_id = ?", (text[:500], user_id)
            )
            c.commit()
    except Exception:
        pass


# ============================================
# سحب الشارت من TradingView
# ============================================
def resolve_tradingview_symbol(symbol):
    """يحوّل اسم الأصل إلى رمز TradingView مع اشتقاق ذكي للرموز غير المعروفة"""
    tv = TRADINGVIEW_SYMBOLS.get(symbol)
    if tv:
        return tv
    base = re.sub(r'\(.*?\)', '', symbol).replace('/', '').replace(' ', '').upper()
    return f"FX:{base}" if base else "FX:EURUSD"


def download_chart(symbol, candle="M1"):
    try:
        tv = resolve_tradingview_symbol(symbol)
        interval_map = {"S5":"5S","S10":"10S","S15":"15S","S30":"30S",
                        "M1":"1","M2":"2","M3":"3","M5":"5","M10":"10",
                        "M15":"15","M30":"30","H1":"60","H4":"240","D1":"D"}
        interval = interval_map.get(candle, "1")
        key = os.environ.get('SCREENSHOT_API_KEY', 'c94425')
        chart_url = f"https://www.tradingview.com/chart/?symbol={tv}&interval={interval}&theme=dark"
        api = (f"https://api.screenshotmachine.com/?key={key}"
               f"&url={chart_url}&dimension=1280x800&device=desktop"
               f"&delay=3000&format=png&cacheLimit=0")
        r = requests.get(api, timeout=45)
        if r.status_code == 200 and len(r.content) > 5000:
            ts = int(time.time())
            safe = re.sub(r'[^\w]', '_', symbol)
            p = os.path.join(IMAGE_CACHE_DIR, f"chart_{safe}_{candle}_{ts}.png")
            with open(p, "wb") as f:
                f.write(r.content)
            return p
        return None
    except Exception as e:
        print(f"download: {e}")
        return None


# ============================================
# Backup تلقائي
# ============================================
def backup_databases():
    try:
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        for db in [DB_NAME, SUBSCRIPTION_DB_NAME]:
            if os.path.exists(db):
                dst = os.path.join(BACKUP_DIR, f"{db}_{ts}.bak")
                shutil.copy2(db, dst)
        # احتفظ بآخر 7 نسخ فقط
        for db in [DB_NAME, SUBSCRIPTION_DB_NAME]:
            pattern = f"{db}_"
            files = sorted([f for f in os.listdir(BACKUP_DIR) if f.startswith(pattern)],
                          reverse=True)
            for old in files[7:]:
                try:
                    os.remove(os.path.join(BACKUP_DIR, old))
                except Exception:
                    pass
        print(f"✅ Backup: {ts}")
    except Exception as e:
        print(f"backup: {e}")


# ============================================
# تهيئة كل قواعد البيانات
# ============================================
def init_all_dbs():
    # main DB
    with db_conn() as c:
        cur = c.cursor()
        cur.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                candle TEXT DEFAULT 'M1',
                trade_time TEXT DEFAULT 'قصير (1m-15m)',
                chat_context TEXT DEFAULT '',
                last_analysis_context TEXT DEFAULT '',
                last_analysis_time DATETIME DEFAULT NULL,
                subscription_start DATETIME DEFAULT NULL,
                subscription_end DATETIME DEFAULT NULL,
                is_admin INTEGER DEFAULT 0,
                country_timezone TEXT DEFAULT 'Asia/Gaza'
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS data_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT, user_id INTEGER, details TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        cur.execute("SELECT user_id FROM users WHERE user_id = ?", (ADMIN_ID,))
        if cur.fetchone():
            cur.execute("UPDATE users SET is_admin = 1 WHERE user_id = ?", (ADMIN_ID,))
        else:
            cur.execute('''
                INSERT INTO users (user_id, username, is_admin, country_timezone)
                VALUES (?, 'Admin', 1, 'Asia/Gaza')
            ''', (ADMIN_ID,))
        c.commit()

    SystemSettings.init_db()
    ChannelSettings.init_db()
    ActivationCodes.init_db()
    ReferralSystem.init_db()
    SupportSystem.init_db()
    SubscriptionSystem.init_db()
    UserPrefs.init_db()
    AdminSystem.init_db()
    AuditLog.init_db()
    SignalLog.init_db()
    DailyUsage.init_db()
    Trials.init_db()
    TemplateSystem.init_db()
    PromoCodes.init_db()
    print("✅ All DBs initialized")


# ============================================
# أدوات مساعدة عامة
# ============================================
BOT_START = time.time()
ERROR_LOG = deque(maxlen=500)          # (timestamp, نص الخطأ)
_notify_last = {}


def _ensure_column(conn, table, column, ddl):
    """يضيف عموداً جديداً للجدول إن لم يكن موجوداً (ترقية آمنة لقواعد قديمة)"""
    cur = conn.cursor()
    cur.execute(f"PRAGMA table_info({table})")
    if column not in [r[1] for r in cur.fetchall()]:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def now_iso():
    return datetime.now().isoformat()


def record_error(text):
    ERROR_LOG.append((time.time(), str(text)[:300]))


def tg_send_sync(chat_id, text):
    """إرسال رسالة تيليجرام من خيوط عادية (لوحة الويب) عبر HTTP"""
    try:
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      json={"chat_id": chat_id, "text": text}, timeout=10)
    except Exception:
        pass


# ============================================
# الترجمة (عربي / English) - واجهة القوائم والرسائل الأساسية
# ============================================
BTN = {
    'analyze':   {'ar': '📊 تحليل صورة', 'en': '📊 Analyze Chart'},
    'settings':  {'ar': '⚙️ إعدادات التحليل', 'en': '⚙️ Analysis Settings'},
    'chat':      {'ar': '💬 دردشة', 'en': '💬 Chat'},
    'recommend': {'ar': '📈 توصية', 'en': '📈 Signals'},
    'account':   {'ar': '👤 حسابي', 'en': '👤 My Account'},
    'account2':  {'ar': '👤 تفاصيل حسابي', 'en': '👤 Account Details'},
    'prefs':     {'ar': '🎛️ تفضيلاتي', 'en': '🎛️ Preferences'},
    'support':   {'ar': '🆘 الدعم الفني', 'en': '🆘 Support'},
    'top':       {'ar': '🏆 المتصدرين', 'en': '🏆 Leaderboard'},
    'mystats':   {'ar': '📈 إحصائياتي', 'en': '📈 My Stats'},
    'admin':     {'ar': '👑 لوحة الأدمن', 'en': '👑 Admin Panel'},
    'activate':  {'ar': '🔑 تفعيل اشتراك', 'en': '🔑 Activate'},
    'channel':   {'ar': '📢 القناة', 'en': '📢 Channel'},
    'trial':     {'ar': '🎁 تجربة مجانية', 'en': '🎁 Free Trial'},
    'home':      {'ar': '🏠 القائمة الرئيسية', 'en': '🏠 Main Menu'},
    'cancel':    {'ar': '❌ إلغاء', 'en': '❌ Cancel'},
    'stop_chat': {'ar': '🛑 إيقاف الدردشة', 'en': '🛑 Stop Chat'},
    'skip':      {'ar': '⏭️ تخطي الأصل', 'en': '⏭️ Skip Asset'},
}

STR = {
    'welcome_sub': {
        'ar': "🚀 **Obeida Trading V8.0**\n\n✅ اشتراكك: {plan}\n🕐 الجلسة: {session}\n📊 التقلب: {vol}\n⏰ توقيتك: {local}\n\nاختر من القائمة:",
        'en': "🚀 **Obeida Trading V8.0**\n\n✅ Your plan: {plan}\n🕐 Session: {session}\n📊 Volatility: {vol}\n⏰ Local time: {local}\n\nChoose from the menu:"},
    'welcome_locked': {
        'ar': "🚀 **Obeida Trading V8.0**\n\n⚠️ **ليس لديك اشتراك نشط**\n\n🔑 لتفعيل حسابك:\n• اضغط **تفعيل اشتراك** وأدخل الكود\n• أو تواصل مع الإدارة\n{trial}\n🕐 الجلسة: {session}\n\nاختر من القائمة:",
        'en': "🚀 **Obeida Trading V8.0**\n\n⚠️ **No active subscription**\n\n🔑 To activate:\n• Tap **Activate** and enter your code\n• Or contact support\n{trial}\n🕐 Session: {session}\n\nChoose from the menu:"},
    'trial_line': {
        'ar': "\n🎁 لديك {n} تحليل تجريبي مجاني.\n",
        'en': "\n🎁 You have {n} free trial analyses.\n"},
    'subs_only': {
        'ar': "⚠️ **هذه الميزة للمشتركين فقط**\n\n🔑 فعّل اشتراكك أولاً.",
        'en': "⚠️ **This feature is for subscribers only**\n\n🔑 Activate your subscription first."},
    'plan_locked': {
        'ar': "🔒 هذه الميزة غير متاحة في باقتك الحالية ({plan}). رقّ باقتك للوصول لها.",
        'en': "🔒 This feature isn't included in your plan ({plan}). Upgrade to unlock it."},
    'rate_limit': {'ar': "⚠️ طلبات كثيرة. انتظر دقيقة.", 'en': "⚠️ Too many requests. Wait a minute."},
    'home_msg': {'ar': "🏠 القائمة الرئيسية:", 'en': "🏠 Main menu:"},
    'pick_asset': {
        'ar': "📊 **جاهز للتحليل**\n⚙️ {candle} | 🎯 {trade_time}\n\n🔎 اختر قسم الأصل ليُربط التحليل به، أو اضغط تخطي ثم أرسل صورة الشارت:",
        'en': "📊 **Ready to analyze**\n⚙️ {candle} | 🎯 {trade_time}\n\n🔎 Pick the asset category to tie the analysis to it, or tap Skip and send the chart image:"},
    'send_chart': {
        'ar': "📤 الأصل: {symbol}\nأرسل صورة الشارت الآن:",
        'en': "📤 Asset: {symbol}\nSend the chart image now:"},
    'lang_set': {'ar': "✅ تم تغيير اللغة إلى العربية.", 'en': "✅ Language changed to English."},
}


def get_lang(user_id):
    try:
        return UserPrefs.get(user_id).get('lang') or 'ar'
    except Exception:
        return 'ar'


def tr(user_id, key, **kw):
    lang = get_lang(user_id)
    txt = STR.get(key, {}).get(lang) or STR.get(key, {}).get('ar', key)
    try:
        return txt.format(**kw)
    except Exception:
        return txt


def btn(user_id, key):
    return BTN[key].get(get_lang(user_id)) or BTN[key]['ar']


def btn_is(text, key):
    return text in BTN[key].values()


HOME_TEXTS = set(BTN['home'].values())
CANCEL_TEXTS = set(BTN['cancel'].values())
HOME_OR_CANCEL = HOME_TEXTS | CANCEL_TEXTS

TIMEZONES = [
    ("غزة", "Asia/Gaza"), ("الرياض", "Asia/Riyadh"), ("القاهرة", "Africa/Cairo"),
    ("دبي", "Asia/Dubai"), ("إسطنبول", "Europe/Istanbul"), ("عمّان", "Asia/Amman"),
    ("بغداد", "Asia/Baghdad"), ("لندن", "Europe/London"),
    ("نيويورك", "America/New_York"), ("UTC", "UTC"),
]

# فريم أعلى لكل فريم (للتحليل متعدد الفريمات)
HIGHER_TF = {
    "S5": "M1", "S10": "M1", "S15": "M5", "S30": "M5", "M1": "M5", "M2": "M15",
    "M3": "M15", "M5": "M15", "M10": "H1", "M15": "H1", "M30": "H4",
    "H1": "H4", "H4": "D1", "D1": None,
}


# ============================================
# تفضيلات المستخدم (لغة / وضع حذر / رأس مال / مخاطرة)
# ============================================
class UserPrefs:
    FIELDS = {'lang', 'cautious', 'capital', 'risk_pct'}

    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''
                CREATE TABLE IF NOT EXISTS user_prefs (
                    user_id INTEGER PRIMARY KEY,
                    lang TEXT DEFAULT 'ar',
                    cautious INTEGER DEFAULT 0,
                    capital REAL DEFAULT 0,
                    risk_pct REAL DEFAULT 1
                )
            ''')
            c.commit()

    @staticmethod
    def get(user_id):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("INSERT OR IGNORE INTO user_prefs (user_id) VALUES (?)", (user_id,))
            c.commit()
            cur.execute("SELECT lang, cautious, capital, risk_pct FROM user_prefs WHERE user_id = ?", (user_id,))
            r = cur.fetchone()
        return {'lang': r[0] or 'ar', 'cautious': int(r[1] or 0),
                'capital': float(r[2] or 0), 'risk_pct': float(r[3] or 1)}

    @staticmethod
    def set(user_id, **kw):
        UserPrefs.get(user_id)
        with db_conn() as c:
            for k, v in kw.items():
                if k in UserPrefs.FIELDS:
                    c.execute(f"UPDATE user_prefs SET {k} = ? WHERE user_id = ?", (v, user_id))
            c.commit()


# ============================================
# نظام الأدمن المتعدد + الصلاحيات + سجل العمليات
# ============================================
ROLE_PERMS = {
    'owner': {'*'},
    'admin': {'stats', 'users', 'users_edit', 'codes', 'broadcast', 'tickets',
              'logs', 'export', 'templates', 'health'},
    'support': {'stats', 'users', 'tickets'},
}
ROLE_NAMES = {'owner': 'المالك 👑', 'admin': 'أدمن 🛡️', 'support': 'دعم 🎧'}


class AdminSystem:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''
                CREATE TABLE IF NOT EXISTS admins (
                    user_id INTEGER PRIMARY KEY,
                    role TEXT NOT NULL,
                    added_by INTEGER,
                    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            c.commit()

    @staticmethod
    def get_role(user_id):
        if user_id == ADMIN_ID:
            return 'owner'
        try:
            with db_conn() as c:
                cur = c.cursor()
                cur.execute("SELECT role FROM admins WHERE user_id = ?", (user_id,))
                r = cur.fetchone()
                return r[0] if r else None
        except Exception:
            return None

    @staticmethod
    def add(user_id, role, added_by):
        if role not in ROLE_PERMS or role == 'owner':
            return False
        with db_conn() as c:
            c.execute("INSERT OR REPLACE INTO admins (user_id, role, added_by) VALUES (?, ?, ?)",
                      (user_id, role, added_by))
            c.commit()
        return True

    @staticmethod
    def remove(user_id):
        with db_conn() as c:
            c.execute("DELETE FROM admins WHERE user_id = ?", (user_id,))
            c.commit()

    @staticmethod
    def list_all():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT user_id, role, added_at FROM admins ORDER BY added_at")
            rows = cur.fetchall()
        return [(ADMIN_ID, 'owner', '')] + rows

    @staticmethod
    def ids(roles=('owner', 'admin')):
        return [u for u, r, _ in AdminSystem.list_all() if r in roles]


def is_admin(user_id):
    return AdminSystem.get_role(user_id) is not None


def has_perm(user_id, perm):
    role = AdminSystem.get_role(user_id)
    if not role:
        return False
    perms = ROLE_PERMS.get(role, set())
    return '*' in perms or perm in perms


class AuditLog:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''
                CREATE TABLE IF NOT EXISTS admin_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_id INTEGER, action TEXT, details TEXT,
                    ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            c.commit()

    @staticmethod
    def add(admin_id, action, details=""):
        try:
            with db_conn() as c:
                c.execute("INSERT INTO admin_log (admin_id, action, details) VALUES (?, ?, ?)",
                          (admin_id, action, str(details)[:500]))
                c.commit()
        except Exception:
            pass

    @staticmethod
    def recent(limit=30):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT ts, admin_id, action, details FROM admin_log ORDER BY id DESC LIMIT ?", (limit,))
            return cur.fetchall()

    @staticmethod
    def all_rows():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT id, ts, admin_id, action, details FROM admin_log ORDER BY id")
            return cur.fetchall()


def audit(admin_id, action, details=""):
    AuditLog.add(admin_id, action, details)


async def notify_admins(bot, text, key=None, throttle=600, roles=('owner', 'admin')):
    """إشعار فوري للأدمن مع منع التكرار الزائد عبر throttle"""
    try:
        if not SystemSettings.get('admin_notifications', 1):
            return
        now = time.time()
        if key:
            if now - _notify_last.get(key, 0) < throttle:
                return
            _notify_last[key] = now
        for uid in AdminSystem.ids(roles):
            try:
                await bot.send_message(chat_id=uid, text=text)
            except Exception:
                pass
    except Exception:
        pass


# ============================================
# الباقات (Basic / Pro / VIP)
# ============================================
PLANS = {
    'basic': {'name': 'Basic 🥉', 'features': {'analysis', 'chat'}},
    'pro': {'name': 'Pro 🥈', 'features': {'analysis', 'chat', 'recommend', 'mtf', 'card', 'news'}},
    'vip': {'name': 'VIP 🥇', 'features': {'analysis', 'chat', 'recommend', 'mtf', 'card', 'news'}},
}
DEFAULT_PLAN = 'pro'   # الاشتراكات القديمة قبل الترقية تعتبر Pro


def plan_name(plan):
    return PLANS.get(plan or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])['name']


def plan_allows(plan, feature):
    return feature in PLANS.get(plan or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])['features']


def daily_limit_for(plan):
    try:
        return int(SystemSettings.get(f'daily_limit_{plan}', 0) or 0)
    except (ValueError, TypeError):
        return 0


# ============================================
# الاستخدام اليومي + التجربة المجانية
# ============================================
class DailyUsage:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''
                CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id INTEGER, day TEXT, count INTEGER DEFAULT 0,
                    PRIMARY KEY (user_id, day)
                )
            ''')
            c.commit()

    @staticmethod
    def today():
        return datetime.utcnow().strftime('%Y-%m-%d')

    @staticmethod
    def get(user_id):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT count FROM daily_usage WHERE user_id = ? AND day = ?",
                        (user_id, DailyUsage.today()))
            r = cur.fetchone()
            return r[0] if r else 0

    @staticmethod
    def inc(user_id):
        with db_conn() as c:
            c.execute('''
                INSERT INTO daily_usage (user_id, day, count) VALUES (?, ?, 1)
                ON CONFLICT(user_id, day) DO UPDATE SET count = count + 1
            ''', (user_id, DailyUsage.today()))
            c.commit()


class Trials:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''
                CREATE TABLE IF NOT EXISTS trials (
                    user_id INTEGER PRIMARY KEY, used INTEGER DEFAULT 0
                )
            ''')
            c.commit()

    @staticmethod
    def limit():
        try:
            return int(SystemSettings.get('free_analyses_limit', 0))
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def remaining(user_id):
        lim = Trials.limit()
        if lim < 0:
            return 999
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT used FROM trials WHERE user_id = ?", (user_id,))
            r = cur.fetchone()
        used = r[0] if r else 0
        return max(0, lim - used)

    @staticmethod
    def consume(user_id):
        with db_conn() as c:
            c.execute('''
                INSERT INTO trials (user_id, used) VALUES (?, 1)
                ON CONFLICT(user_id) DO UPDATE SET used = used + 1
            ''', (user_id,))
            c.commit()


# ============================================
# أكواد التفعيل (مع الباقات)
# ============================================
class ActivationCodes:
    SUBSCRIPTION_TYPES = {
        'hourly': {'name': 'ساعة', 'duration': 3600},
        'daily': {'name': 'يوم', 'duration': 86400},
        'weekly': {'name': 'أسبوع', 'duration': 604800},
        'monthly': {'name': 'شهر', 'duration': 2592000},
        'yearly': {'name': 'سنة', 'duration': 31536000},
        'lifetime': {'name': 'مدى الحياة', 'duration': -1},
    }

    @staticmethod
    def init_db():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                CREATE TABLE IF NOT EXISTS activation_codes (
                    code TEXT PRIMARY KEY,
                    subscription_type TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    used_by INTEGER DEFAULT NULL,
                    used_at TIMESTAMP DEFAULT NULL,
                    created_by INTEGER NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP DEFAULT NULL,
                    assigned_to INTEGER DEFAULT NULL,
                    notes TEXT DEFAULT ''
                )
            ''')
            _ensure_column(c, 'activation_codes', 'plan', "TEXT DEFAULT 'pro'")
            c.commit()

    @staticmethod
    def generate_code(sub_type, created_by=ADMIN_ID, expires_days=None, assigned_to=None,
                      notes='', plan=DEFAULT_PLAN):
        if sub_type not in ActivationCodes.SUBSCRIPTION_TYPES or plan not in PLANS:
            return None
        for _ in range(10):
            parts = ['OBEIDA'] + [''.join(random.choices(string.ascii_uppercase + string.digits, k=4))
                                  for _ in range(2)]
            code = '-'.join(parts)
            duration = ActivationCodes.SUBSCRIPTION_TYPES[sub_type]['duration']
            expires_at = None
            if expires_days:
                expires_at = (datetime.now() + timedelta(days=expires_days)).isoformat()
            with db_conn() as c:
                cur = c.cursor()
                try:
                    cur.execute('''
                        INSERT INTO activation_codes
                        (code, subscription_type, duration_seconds, created_by, expires_at,
                         assigned_to, notes, plan)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (code, sub_type, duration, created_by, expires_at, assigned_to, notes, plan))
                    c.commit()
                    return {'code': code, 'sub_type': sub_type, 'duration': duration,
                            'expires_at': expires_at, 'assigned_to': assigned_to, 'plan': plan}
                except sqlite3.IntegrityError:
                    continue
        return None

    @staticmethod
    def validate_and_use(code, user_id):
        """يتحقق من الكود ويستخدمه - يرجع (نجاح، رسالة، بيانات)"""
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                SELECT subscription_type, duration_seconds, used_by, expires_at, assigned_to, plan
                FROM activation_codes WHERE code = ?
            ''', (code,))
            row = cur.fetchone()
            if not row:
                return False, "❌ كود غير موجود", None
            sub_type, duration, used_by, expires_at, assigned_to, plan = row
            if used_by is not None:
                return False, "❌ الكود مستخدم مسبقاً", None
            if expires_at:
                try:
                    if datetime.fromisoformat(expires_at) < datetime.now():
                        return False, "❌ انتهت صلاحية الكود", None
                except Exception:
                    pass
            if assigned_to and assigned_to != user_id:
                return False, "❌ الكود مخصص لمستخدم آخر", None
            cur.execute('''
                UPDATE activation_codes SET used_by = ?, used_at = CURRENT_TIMESTAMP
                WHERE code = ? AND used_by IS NULL
            ''', (user_id, code))
            if cur.rowcount == 0:
                return False, "❌ الكود مستخدم مسبقاً", None
            c.commit()
            return True, "✅ تم التفعيل", {'sub_type': sub_type, 'duration': duration,
                                          'plan': plan or DEFAULT_PLAN}

    @staticmethod
    def delete_code(code):
        """حذف كود غير مستخدم (تعطيل). يرجع True إذا حُذف"""
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("DELETE FROM activation_codes WHERE code = ? AND used_by IS NULL", (code,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def get_stats():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT COUNT(*) FROM activation_codes")
            total = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM activation_codes WHERE used_by IS NOT NULL")
            used = cur.fetchone()[0]
            return {'total': total, 'used': used, 'available': total - used}

    @staticmethod
    def list_codes(limit=20, only_unused=True):
        with db_conn() as c:
            cur = c.cursor()
            q = "SELECT code, subscription_type, used_by, created_at, expires_at, plan FROM activation_codes"
            if only_unused:
                q += " WHERE used_by IS NULL"
            q += " ORDER BY created_at DESC LIMIT ?"
            cur.execute(q, (limit,))
            return cur.fetchall()


# ============================================
# أكواد الهدايا (أيام / نقاط)
# ============================================
class PromoCodes:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''
                CREATE TABLE IF NOT EXISTS promo_codes (
                    code TEXT PRIMARY KEY, kind TEXT NOT NULL, value INTEGER NOT NULL,
                    max_uses INTEGER DEFAULT 1, used_count INTEGER DEFAULT 0,
                    expires_at TIMESTAMP, created_by INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            c.execute('''
                CREATE TABLE IF NOT EXISTS promo_uses (
                    code TEXT, user_id INTEGER, used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (code, user_id)
                )
            ''')
            c.commit()

    @staticmethod
    def create(kind, value, max_uses=1, expires_days=None, created_by=ADMIN_ID):
        if kind not in ('days', 'points') or value <= 0:
            return None
        expires_at = (datetime.now() + timedelta(days=expires_days)).isoformat() if expires_days else None
        for _ in range(10):
            code = 'GIFT-' + ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
            try:
                with db_conn() as c:
                    c.execute('''
                        INSERT INTO promo_codes (code, kind, value, max_uses, expires_at, created_by)
                        VALUES (?, ?, ?, ?, ?, ?)
                    ''', (code, kind, value, max_uses, expires_at, created_by))
                    c.commit()
                return code
            except sqlite3.IntegrityError:
                continue
        return None

    @staticmethod
    def redeem(code, user_id):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT kind, value, max_uses, used_count, expires_at FROM promo_codes WHERE code = ?",
                        (code,))
            r = cur.fetchone()
            if not r:
                return False, "❌ كود هدية غير موجود", None
            kind, value, max_uses, used_count, expires_at = r
            if expires_at:
                try:
                    if datetime.fromisoformat(expires_at) < datetime.now():
                        return False, "❌ انتهت صلاحية كود الهدية", None
                except Exception:
                    pass
            if max_uses and used_count >= max_uses:
                return False, "❌ استُنفدت استخدامات هذا الكود", None
            try:
                cur.execute("INSERT INTO promo_uses (code, user_id) VALUES (?, ?)", (code, user_id))
            except sqlite3.IntegrityError:
                return False, "❌ استخدمت هذا الكود من قبل", None
            cur.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE code = ?", (code,))
            c.commit()
            return True, "✅", {'kind': kind, 'value': value}

    @staticmethod
    def list_all(limit=20):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT code, kind, value, max_uses, used_count, expires_at FROM promo_codes "
                        "ORDER BY created_at DESC LIMIT ?", (limit,))
            return cur.fetchall()


# ============================================
# قوالب الرسائل
# ============================================
class TemplateSystem:
    @staticmethod
    def init_db():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                CREATE TABLE IF NOT EXISTS msg_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL, body TEXT NOT NULL
                )
            ''')
            defaults = [
                ("تجديد", "⏰ اشتراكك على وشك الانتهاء!\nجدّد الآن للاستمرار في الاستفادة من كل الميزات 🔑"),
                ("عرض", "🔥 عرض خاص لفترة محدودة!\nتواصل مع الإدارة للحصول على أفضل سعر لاشتراكك 🎁"),
                ("صيانة", "🛠️ سنقوم بصيانة قصيرة للبوت، نعتذر عن أي إزعاج وسنعود قريباً."),
            ]
            for n, b in defaults:
                cur.execute("INSERT OR IGNORE INTO msg_templates (name, body) VALUES (?, ?)", (n, b))
            c.commit()

    @staticmethod
    def list_all():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT id, name, body FROM msg_templates ORDER BY id")
            return cur.fetchall()

    @staticmethod
    def get(tid):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT id, name, body FROM msg_templates WHERE id = ?", (tid,))
            return cur.fetchone()

    @staticmethod
    def add(name, body):
        try:
            with db_conn() as c:
                c.execute("INSERT INTO msg_templates (name, body) VALUES (?, ?)", (name, body))
                c.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    @staticmethod
    def delete(tid):
        with db_conn() as c:
            c.execute("DELETE FROM msg_templates WHERE id = ?", (tid,))
            c.commit()


# ============================================
# سجل الإشارات + نتائج الصفقات
# ============================================
class SignalLog:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''
                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL, symbol TEXT, candle TEXT, trade_time TEXT,
                    decision TEXT, confidence INTEGER, agreeing INTEGER, total_models INTEGER,
                    entry REAL, sl REAL, tp1 REAL, tp2 REAL, tp3 REAL,
                    models_json TEXT, image_paths TEXT, outcome TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            c.commit()

    @staticmethod
    def add(user_id, symbol, candle, trade_time, cons, models, image_paths):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                INSERT INTO signals (user_id, symbol, candle, trade_time, decision, confidence,
                    agreeing, total_models, entry, sl, tp1, tp2, tp3, models_json, image_paths)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (user_id, symbol, candle, trade_time, cons.get('decision'), cons.get('confidence'),
                  cons.get('agreeing_count'), cons.get('total_models'),
                  cons.get('entry'), cons.get('sl'), cons.get('tp1'), cons.get('tp2'), cons.get('tp3'),
                  json.dumps(models, ensure_ascii=False), json.dumps(image_paths)))
            sid = cur.lastrowid
            c.commit()
            return sid

    COLS = ("id, user_id, symbol, candle, trade_time, decision, confidence, agreeing, total_models, "
            "entry, sl, tp1, tp2, tp3, models_json, image_paths, outcome, created_at")

    @staticmethod
    def get(sid):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute(f"SELECT {SignalLog.COLS} FROM signals WHERE id = ?", (sid,))
            r = cur.fetchone()
        if not r:
            return None
        keys = [k.strip() for k in SignalLog.COLS.split(',')]
        d = dict(zip(keys, r))
        try:
            d['models'] = json.loads(d.get('models_json') or '[]')
        except Exception:
            d['models'] = []
        try:
            d['images'] = json.loads(d.get('image_paths') or '[]')
        except Exception:
            d['images'] = []
        return d

    @staticmethod
    def set_outcome(sid, user_id, outcome):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("UPDATE signals SET outcome = ? WHERE id = ? AND user_id = ?",
                        (outcome, sid, user_id))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def user_stats(user_id):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT COUNT(*) FROM signals WHERE user_id = ?", (user_id,))
            total = cur.fetchone()[0]
            cur.execute("SELECT outcome, COUNT(*) FROM signals WHERE user_id = ? AND outcome IS NOT NULL "
                        "GROUP BY outcome", (user_id,))
            res = dict(cur.fetchall())
        w, l, d = res.get('win', 0), res.get('loss', 0), res.get('draw', 0)
        resolved = w + l
        return {'total': total, 'win': w, 'loss': l, 'draw': d,
                'win_rate': round(100 * w / resolved) if resolved else None}

    @staticmethod
    def global_stats(days=7):
        since = (datetime.utcnow() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT COUNT(*) FROM signals WHERE created_at >= ?", (since,))
            total = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM signals WHERE date(created_at) = date('now')")
            today = cur.fetchone()[0]
            cur.execute("SELECT outcome, COUNT(*) FROM signals WHERE outcome IS NOT NULL AND created_at >= ? "
                        "GROUP BY outcome", (since,))
            res = dict(cur.fetchall())
        w, l = res.get('win', 0), res.get('loss', 0)
        return {'total': total, 'today': today, 'win': w, 'loss': l, 'draw': res.get('draw', 0),
                'win_rate': round(100 * w / (w + l)) if (w + l) else None}

    @staticmethod
    def all_rows():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT id, created_at, user_id, symbol, candle, trade_time, decision, confidence, "
                        "agreeing, total_models, entry, sl, tp1, tp2, tp3, outcome FROM signals ORDER BY id")
            return cur.fetchall()

    @staticmethod
    def cleanup_images(hours=3):
        """حذف صور الإشارات القديمة (تُحتفظ فقط لإعادة التحليل خلال ساعات قليلة)"""
        cutoff = time.time() - hours * 3600
        removed = 0
        try:
            for f in os.listdir(IMAGE_CACHE_DIR):
                if f.startswith('sig_'):
                    p = os.path.join(IMAGE_CACHE_DIR, f)
                    if os.path.getmtime(p) < cutoff:
                        os.remove(p)
                        removed += 1
        except Exception:
            pass
        return removed


# ============================================
# نظام الاشتراكات (مع الباقات والتمديد)
# ============================================
class SubscriptionSystem:
    TYPES = {
        'hourly': {'name': 'ساعة', 'dur': 3600},
        'daily': {'name': 'يوم', 'dur': 86400},
        'weekly': {'name': 'أسبوع', 'dur': 604800},
        'monthly': {'name': 'شهر', 'dur': 2592000},
        'yearly': {'name': 'سنة', 'dur': 31536000},
        'lifetime': {'name': 'مدى الحياة', 'dur': -1},
    }

    @staticmethod
    def init_db():
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute('''
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    last_name TEXT,
                    language_code TEXT,
                    is_bot BOOLEAN DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    is_blocked BOOLEAN DEFAULT 0,
                    blocked_reason TEXT
                )
            ''')
            cur.execute('''
                CREATE TABLE IF NOT EXISTS active_subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    subscription_type TEXT NOT NULL,
                    subscription_name TEXT NOT NULL,
                    start_date TIMESTAMP NOT NULL,
                    end_date TIMESTAMP,
                    is_active BOOLEAN DEFAULT 1,
                    added_by INTEGER,
                    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            _ensure_column(c, 'active_subscriptions', 'plan', "TEXT DEFAULT 'pro'")
            cur.execute('''
                CREATE TABLE IF NOT EXISTS usage_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    feature TEXT NOT NULL,
                    count INTEGER DEFAULT 0,
                    last_used TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, feature)
                )
            ''')
            cur.execute('''
                CREATE TABLE IF NOT EXISTS reminders_sent (
                    sub_id INTEGER, stage TEXT, sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (sub_id, stage)
                )
            ''')
            c.commit()

    @staticmethod
    def register_user(user_id, username=None, first_name=None, last_name=None,
                      language_code=None, is_bot=False):
        """يسجل المستخدم ويرجع True إذا كان جديداً"""
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
            if cur.fetchone():
                cur.execute('''
                    UPDATE users SET last_active = CURRENT_TIMESTAMP,
                        username = COALESCE(?, username),
                        first_name = COALESCE(?, first_name)
                    WHERE user_id = ?
                ''', (username, first_name, user_id))
                is_new = False
            else:
                cur.execute('''
                    INSERT INTO users (user_id, username, first_name, last_name, language_code, is_bot)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (user_id, username, first_name, last_name, language_code, is_bot))
                is_new = True
            c.commit()
            return is_new

    @staticmethod
    def add_subscription(user_id, sub_type, added_by=ADMIN_ID, duration_seconds=None,
                         plan=DEFAULT_PLAN, extend=False, name_override=None):
        """يضيف اشتراكاً. extend=True يضيف المدة فوق المتبقي بدل الاستبدال"""
        types = SubscriptionSystem.TYPES
        if sub_type not in types:
            return False, "نوع غير صالح"
        if plan not in PLANS:
            plan = DEFAULT_PLAN

        dur = duration_seconds if duration_seconds is not None else types[sub_type]['dur']
        now = datetime.now()
        base = now

        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
            if not cur.fetchone():
                cur.execute("INSERT INTO users (user_id) VALUES (?)", (user_id,))

            if extend:
                cur.execute('''
                    SELECT end_date, plan, subscription_name FROM active_subscriptions
                    WHERE user_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1
                ''', (user_id,))
                row = cur.fetchone()
                if row:
                    old_end, old_plan, old_name = row
                    if old_end is None:
                        # اشتراك مدى الحياة: لا حاجة للتمديد
                        return True, {'name': old_name, 'end': None, 'plan': old_plan or plan}
                    try:
                        old_end_dt = datetime.fromisoformat(old_end)
                        if old_end_dt > now:
                            base = old_end_dt
                    except Exception:
                        pass

            end = None if dur < 0 else base + timedelta(seconds=dur)
            name = name_override or types[sub_type]['name']
            cur.execute('''
                UPDATE active_subscriptions SET is_active = 0
                WHERE user_id = ? AND is_active = 1
            ''', (user_id,))
            cur.execute('''
                INSERT INTO active_subscriptions
                (user_id, subscription_type, subscription_name, start_date, end_date,
                 is_active, added_by, plan)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            ''', (user_id, sub_type, name, now.isoformat(),
                  end.isoformat() if end else None, added_by, plan))
            c.commit()

        SubscriptionSystem._sync_main(user_id, end.isoformat() if end else None)
        return True, {'name': name, 'end': end.isoformat() if end else None, 'plan': plan}

    @staticmethod
    def _sync_main(user_id, end_date):
        try:
            with db_conn() as c:
                cur = c.cursor()
                cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
                if cur.fetchone():
                    cur.execute("UPDATE users SET subscription_end = ? WHERE user_id = ?",
                                (end_date, user_id))
                else:
                    cur.execute('''
                        INSERT INTO users (user_id, subscription_end, candle, trade_time, country_timezone)
                        VALUES (?, ?, 'M1', 'قصير (1m-15m)', 'Asia/Gaza')
                    ''', (user_id, end_date))
                c.commit()
        except Exception as e:
            print(f"⚠️ sync: {e}")

    @staticmethod
    def check_subscription(user_id):
        try:
            with db_conn(SUBSCRIPTION_DB_NAME) as c:
                cur = c.cursor()
                cur.execute("SELECT is_blocked FROM users WHERE user_id = ?", (user_id,))
                row = cur.fetchone()
                if row and row[0] == 1:
                    return False, "محظور", None
                cur.execute('''
                    SELECT subscription_type, subscription_name, start_date, end_date, plan
                    FROM active_subscriptions
                    WHERE user_id = ? AND is_active = 1
                    ORDER BY id DESC LIMIT 1
                ''', (user_id,))
                row = cur.fetchone()
                if not row:
                    return False, "لا اشتراك", None
                sub_type, name, start, end, plan = row
                if end:
                    try:
                        if datetime.fromisoformat(end) < datetime.now():
                            cur.execute('''
                                UPDATE active_subscriptions SET is_active = 0
                                WHERE user_id = ? AND is_active = 1
                            ''', (user_id,))
                            c.commit()
                            return False, "انتهى", None
                    except Exception:
                        pass
                return True, name, {'type': sub_type, 'name': name, 'start': start,
                                    'end': end, 'plan': plan or DEFAULT_PLAN}
        except Exception as e:
            return False, str(e), None

    @staticmethod
    def increment_usage(user_id, feature):
        try:
            with db_conn(SUBSCRIPTION_DB_NAME) as c:
                cur = c.cursor()
                cur.execute('''
                    INSERT INTO usage_stats (user_id, feature, count)
                    VALUES (?, ?, 1)
                    ON CONFLICT(user_id, feature) DO UPDATE SET
                        count = count + 1, last_used = CURRENT_TIMESTAMP
                ''', (user_id, feature))
                c.commit()
        except Exception:
            pass

    @staticmethod
    def get_user_stats(user_id):
        try:
            with db_conn(SUBSCRIPTION_DB_NAME) as c:
                cur = c.cursor()
                cur.execute("SELECT feature, count FROM usage_stats WHERE user_id = ?", (user_id,))
                return dict(cur.fetchall())
        except Exception:
            return {}

    @staticmethod
    def get_all_users(limit=100):
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute('''
                SELECT u.user_id, u.username, u.first_name, u.created_at,
                       u.last_active, u.is_blocked, a.subscription_name, a.end_date
                FROM users u
                LEFT JOIN active_subscriptions a
                ON u.user_id = a.user_id AND a.is_active = 1
                ORDER BY u.created_at DESC LIMIT ?
            ''', (limit,))
            return cur.fetchall()

    @staticmethod
    def search_users(q, limit=15):
        """بحث بالـ ID أو اسم المستخدم أو الاسم الأول"""
        q = (q or '').strip().lstrip('@')
        if not q:
            return []
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            if q.isdigit():
                cur.execute('''
                    SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active,
                           u.is_blocked, a.subscription_name, a.end_date
                    FROM users u LEFT JOIN active_subscriptions a
                    ON u.user_id = a.user_id AND a.is_active = 1
                    WHERE u.user_id = ? LIMIT ?
                ''', (int(q), limit))
            else:
                like = f"%{q}%"
                cur.execute('''
                    SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active,
                           u.is_blocked, a.subscription_name, a.end_date
                    FROM users u LEFT JOIN active_subscriptions a
                    ON u.user_id = a.user_id AND a.is_active = 1
                    WHERE u.username LIKE ? OR u.first_name LIKE ? LIMIT ?
                ''', (like, like, limit))
            return cur.fetchall()

    @staticmethod
    def get_stats():
        s = {'total_users': 0, 'active_users': 0, 'blocked_users': 0}
        try:
            with db_conn(SUBSCRIPTION_DB_NAME) as c:
                cur = c.cursor()
                cur.execute("SELECT COUNT(*) FROM users")
                s['total_users'] = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM users WHERE is_blocked = 1")
                s['blocked_users'] = cur.fetchone()[0]
                cur.execute('''
                    SELECT COUNT(DISTINCT user_id) FROM active_subscriptions
                    WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?)
                ''', (now_iso(),))
                s['active_users'] = cur.fetchone()[0]
        except Exception:
            pass
        return s

    @staticmethod
    def new_users_by_day(days=7):
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute('''
                SELECT date(created_at), COUNT(*) FROM users
                WHERE created_at >= date('now', ?) GROUP BY 1 ORDER BY 1
            ''', (f'-{days} days',))
            return cur.fetchall()

    @staticmethod
    def plan_counts():
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute('''
                SELECT COALESCE(plan, 'pro'), COUNT(DISTINCT user_id) FROM active_subscriptions
                WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?) GROUP BY 1
            ''', (now_iso(),))
            return dict(cur.fetchall())

    @staticmethod
    def revenue_estimate(days=30):
        """تقدير قيمة الاشتراكات المضافة خلال الفترة حسب أسعار الباقات الشهرية في الإعدادات"""
        since = (datetime.utcnow() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
        total = 0.0
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute('''
                SELECT COALESCE(plan, 'pro'), subscription_type FROM active_subscriptions
                WHERE added_at >= ?
            ''', (since,))
            rows = cur.fetchall()
        months = {'hourly': 1 / 720, 'daily': 1 / 30, 'weekly': 7 / 30, 'monthly': 1,
                  'yearly': 12, 'lifetime': 12}
        for plan, st in rows:
            try:
                price = float(SystemSettings.get(f'plan_price_{plan}', 0) or 0)
            except (ValueError, TypeError):
                price = 0
            total += price * months.get(st, 0)
        return round(total, 2)

    @staticmethod
    def top_users(limit=5):
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute('''
                SELECT user_id, SUM(count) AS s FROM usage_stats
                GROUP BY user_id ORDER BY s DESC LIMIT ?
            ''', (limit,))
            return cur.fetchall()

    @staticmethod
    def audience_ids(kind='all'):
        """معرّفات الجمهور للإذاعة: all / subs / nosub / expired"""
        now = now_iso()
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute("SELECT user_id FROM users WHERE is_blocked = 0")
            everyone = {r[0] for r in cur.fetchall()}
            cur.execute('''
                SELECT DISTINCT user_id FROM active_subscriptions
                WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?)
            ''', (now,))
            subs = {r[0] for r in cur.fetchall()}
            cur.execute("SELECT DISTINCT user_id FROM active_subscriptions")
            ever = {r[0] for r in cur.fetchall()}
        if kind == 'subs':
            return sorted(everyone & subs)
        if kind == 'nosub':
            return sorted(everyone - subs)
        if kind == 'expired':
            return sorted((everyone & ever) - subs)
        return sorted(everyone)

    @staticmethod
    def block_user(user_id, reason=""):
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute("UPDATE users SET is_blocked = 1, blocked_reason = ? WHERE user_id = ?",
                        (reason, user_id))
            cur.execute('''
                UPDATE active_subscriptions SET is_active = 0
                WHERE user_id = ? AND is_active = 1
            ''', (user_id,))
            c.commit()
        return True

    @staticmethod
    def unblock_user(user_id):
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            c.execute("UPDATE users SET is_blocked = 0, blocked_reason = NULL WHERE user_id = ?",
                      (user_id,))
            c.commit()
        return True

    @staticmethod
    def is_blocked(user_id):
        try:
            with db_conn(SUBSCRIPTION_DB_NAME) as c:
                cur = c.cursor()
                cur.execute("SELECT is_blocked FROM users WHERE user_id = ?", (user_id,))
                r = cur.fetchone()
                return bool(r and r[0])
        except Exception:
            return False

    @staticmethod
    def revoke_subscription(user_id):
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            c.execute('''
                UPDATE active_subscriptions SET is_active = 0
                WHERE user_id = ? AND is_active = 1
            ''', (user_id,))
            c.commit()
        SubscriptionSystem._sync_main(user_id, None)
        return True


# ============================================
# نظام الإحالة والنقاط (مع مكافآت متدرجة)
# ============================================
REFERRAL_MILESTONES = {          # عدد الإحالات: (نوع المكافأة، القيمة)
    5: ('points', 50),
    10: ('days', 1),
    25: ('days', 7),
    50: ('days', 30),
}


class ReferralSystem:
    @staticmethod
    def init_db():
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                CREATE TABLE IF NOT EXISTS referrals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    referrer_id INTEGER NOT NULL,
                    referred_id INTEGER UNIQUE NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            cur.execute('''
                CREATE TABLE IF NOT EXISTS user_points (
                    user_id INTEGER PRIMARY KEY,
                    points INTEGER DEFAULT 0,
                    total_earned INTEGER DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            c.commit()

    @staticmethod
    def get_or_create_user(user_id):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("INSERT OR IGNORE INTO user_points (user_id, points) VALUES (?, 0)", (user_id,))
            c.commit()
            cur.execute("SELECT points, total_earned FROM user_points WHERE user_id = ?", (user_id,))
            return cur.fetchone()

    @staticmethod
    def add_points(user_id, points, reason=''):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                INSERT INTO user_points (user_id, points, total_earned, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    points = points + ?,
                    total_earned = total_earned + ?,
                    updated_at = CURRENT_TIMESTAMP
            ''', (user_id, points, points, points, points))
            c.commit()
        log_change("points_added", user_id, f"{points} ({reason})")

    @staticmethod
    def adjust_points(user_id, delta, reason=''):
        """تعديل يدوي بالزيادة أو النقصان بدون النزول تحت الصفر. يرجع الرصيد الجديد"""
        ReferralSystem.get_or_create_user(user_id)
        with db_conn() as c:
            cur = c.cursor()
            if delta >= 0:
                cur.execute("UPDATE user_points SET points = points + ?, total_earned = total_earned + ?, "
                            "updated_at = CURRENT_TIMESTAMP WHERE user_id = ?", (delta, delta, user_id))
            else:
                cur.execute("UPDATE user_points SET points = MAX(0, points + ?), "
                            "updated_at = CURRENT_TIMESTAMP WHERE user_id = ?", (delta, user_id))
            c.commit()
            cur.execute("SELECT points FROM user_points WHERE user_id = ?", (user_id,))
            bal = cur.fetchone()[0]
        log_change("points_adjusted", user_id, f"{delta} ({reason})")
        return bal

    @staticmethod
    def spend_points(user_id, cost):
        """خصم نقاط بشكل ذري. يرجع True عند النجاح"""
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("UPDATE user_points SET points = points - ? WHERE user_id = ? AND points >= ?",
                        (cost, user_id, cost))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def add_referral(referrer_id, referred_id):
        """يرجع (نجاح، نص المكافأة المتدرجة أو '')"""
        with db_conn() as c:
            cur = c.cursor()
            try:
                cur.execute("INSERT INTO referrals (referrer_id, referred_id) VALUES (?, ?)",
                            (referrer_id, referred_id))
                c.commit()
            except sqlite3.IntegrityError:
                return False, ''
        points = SystemSettings.get('referral_points', 10)
        ReferralSystem.add_points(referrer_id, points, f"إحالة {referred_id}")
        bonus_text = ''
        count = ReferralSystem.get_referral_count(referrer_id)
        if count in REFERRAL_MILESTONES:
            kind, value = REFERRAL_MILESTONES[count]
            bonus_text = f"🏅 وصلت إلى {count} إحالات! " + apply_reward(referrer_id, kind, value)
        return True, bonus_text

    @staticmethod
    def get_referral_count(user_id):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = ?", (user_id,))
            return cur.fetchone()[0]

    @staticmethod
    def get_referral_link(bot_username, user_id):
        return f"https://t.me/{bot_username}?start=ref_{user_id}"

    @staticmethod
    def leaderboard(limit=10):
        with db_conn() as c:
            cur = c.cursor()
            cur.execute('''
                SELECT p.user_id, p.total_earned,
                       (SELECT COUNT(*) FROM referrals r WHERE r.referrer_id = p.user_id)
                FROM user_points p WHERE p.total_earned > 0
                ORDER BY p.total_earned DESC LIMIT ?
            ''', (limit,))
            rows = cur.fetchall()
        out = []
        for uid, pts, refs in rows:
            name = None
            try:
                with db_conn(SUBSCRIPTION_DB_NAME) as c2:
                    cur2 = c2.cursor()
                    cur2.execute("SELECT first_name, username FROM users WHERE user_id = ?", (uid,))
                    r = cur2.fetchone()
                    if r:
                        name = r[0] or r[1]
            except Exception:
                pass
            name = (name or f"User{str(uid)[-4:]}")
            masked = name[:3] + '***' if len(name) > 3 else name + '***'
            out.append((uid, masked, pts, refs))
        return out


def apply_reward(user_id, kind, value):
    """تطبيق مكافأة (أيام اشتراك أو نقاط) وإرجاع نص وصفي"""
    if kind == 'points':
        ReferralSystem.adjust_points(user_id, int(value), 'reward')
        return f"حصلت على {value} نقطة ⭐"
    if kind == 'days':
        ok, name, details = SubscriptionSystem.check_subscription(user_id)
        plan = (details or {}).get('plan', 'basic') if ok else 'basic'
        SubscriptionSystem.add_subscription(
            user_id, 'daily', added_by=ADMIN_ID, duration_seconds=int(value) * 86400,
            plan=plan, extend=True, name_override=f"هدية {value} يوم")
        return f"تمت إضافة {value} يوم لاشتراكك 🎁"
    return ""


def redeem_points(user_id, kind):
    """استبدال النقاط باشتراك. kind: day / week / month"""
    plans = {
        'day': ('redeem_day_points', 1, 'يوم'),
        'week': ('redeem_week_points', 7, 'أسبوع'),
        'month': ('redeem_month_points', 30, 'شهر'),
    }
    if kind not in plans:
        return False, "❌ خيار غير صالح"
    key, days, label = plans[kind]
    try:
        cost = int(SystemSettings.get(key, 0))
    except (ValueError, TypeError):
        cost = 0
    if cost <= 0:
        return False, "⚠️ الاستبدال غير مفعل حالياً."
    if not ReferralSystem.spend_points(user_id, cost):
        return False, f"❌ تحتاج {cost} نقطة لاستبدال {label}."
    return True, "✅ " + apply_reward(user_id, 'days', days)


# ============================================
# تحذيرات السوق (جلسات + عطلة نهاية الأسبوع)
# ============================================
def market_warnings(symbol, now_utc=None):
    now = now_utc or datetime.now(pytz.UTC)
    wd, h, m = now.weekday(), now.hour, now.minute
    warns = []
    if wd == 5 or (wd == 6 and h < 21) or (wd == 4 and h >= 21):
        warns.append("السوق الحقيقي مغلق أو يغلق الآن (عطلة نهاية الأسبوع). أسعار OTC قد لا تطابق السوق الحقيقي")
    if 21 <= h <= 23 and wd < 5:
        warns.append("فترة تبديل اليوم (Rollover): سبريد واسع وسيولة ضعيفة")
    sym = (symbol or '').upper()
    if 0 <= h < 7 and wd < 5 and not any(k in sym for k in ('JPY', 'AUD', 'NZD')) and symbol not in (None, '', 'CHART'):
        warns.append("جلسة آسيا الهادئة: سيولة منخفضة لهذا الأصل وحركة أقل موثوقية")
    if (h == 8 and m < 15) or (h == 13 and m < 15):
        warns.append("أول دقائق افتتاح لندن/نيويورك: تقلب حاد وكسور وهمية محتملة")
    return warns


# ============================================
# الأخبار الاقتصادية (تقويم أسبوعي عام)
# ============================================
_news_cache = {'t': 0, 'data': []}
NEWS_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


def fetch_calendar():
    if time.time() - _news_cache['t'] < 3600 and _news_cache['data']:
        return _news_cache['data']
    try:
        r = requests.get(NEWS_URL, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, list):
                _news_cache['data'] = data
                _news_cache['t'] = time.time()
                return data
    except Exception as e:
        print(f"⚠️ news: {e}")
    return _news_cache['data']


def symbol_currencies(symbol):
    s = (symbol or '').upper()
    m = re.match(r'([A-Z]{3})/([A-Z]{3})', s)
    if m:
        return {m.group(1), m.group(2)}
    if any(k in s for k in ('S&P', 'DOW', 'NASDAQ', 'GOLD', 'SILVER', 'OIL', 'GAS', 'APPLE', 'AMAZON',
                            'GOOGLE', 'FACEBOOK', 'MICROSOFT', 'TESLA', 'NETFLIX', 'INTEL')):
        return {'USD'}
    if 'DAX' in s or 'CAC' in s:
        return {'EUR'}
    if 'FTSE' in s:
        return {'GBP'}
    return set()


def upcoming_news(symbol, window_min=45):
    """أحداث عالية التأثير خلال ±window_min دقيقة مرتبطة بعملات الأصل (USD افتراضياً)"""
    currencies = symbol_currencies(symbol) or {'USD'}
    now = datetime.now(pytz.UTC)
    found = []
    for ev in fetch_calendar():
        try:
            if str(ev.get('impact', '')).lower() != 'high':
                continue
            if ev.get('country') not in currencies:
                continue
            dt = datetime.fromisoformat(str(ev.get('date'))).astimezone(pytz.UTC)
            diff = (dt - now).total_seconds() / 60
            if -window_min <= diff <= window_min:
                found.append((ev.get('country'), ev.get('title', ''), int(diff)))
        except Exception:
            continue
    return found


# ============================================
# النسخ الاحتياطي المشفّر + فك التشفير
# ============================================
def _backup_password():
    return os.environ.get('BACKUP_PASSWORD') or hashlib.sha256(f"obeida:{TOKEN}".encode()).hexdigest()


def _derive_fernet_key(password, salt):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=200000)
    return base64.urlsafe_b64encode(kdf.derive(password.encode()))


def make_encrypted_backup():
    """ينشئ نسخة مضغوطة ومشفّرة (Fernet) من القواعد. يرجع (path, error)"""
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None, "مكتبة cryptography غير مثبتة (pip install cryptography)"
    try:
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        buf = io.BytesIO()
        with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            for db in (DB_NAME, SUBSCRIPTION_DB_NAME):
                if os.path.exists(db):
                    copy_path = os.path.join(tmp, db)
                    src = sqlite3.connect(db)
                    dst = sqlite3.connect(copy_path)
                    src.backup(dst)      # نسخة متسقة حتى أثناء الكتابة
                    dst.close()
                    src.close()
                    z.write(copy_path, arcname=db)
        salt = os.urandom(16)
        token = Fernet(_derive_fernet_key(_backup_password(), salt)).encrypt(buf.getvalue())
        path = os.path.join(BACKUP_DIR, f"enc_backup_{ts}.enc")
        with open(path, 'wb') as f:
            f.write(salt + token)
        # احتفظ بآخر 7 نسخ مشفرة
        files = sorted([f for f in os.listdir(BACKUP_DIR) if f.startswith('enc_backup_')], reverse=True)
        for old in files[7:]:
            safe_remove(os.path.join(BACKUP_DIR, old))
        return path, None
    except Exception as e:
        return None, str(e)


def decrypt_backup(path, out_zip, password=None):
    from cryptography.fernet import Fernet
    with open(path, 'rb') as f:
        blob = f.read()
    salt, token = blob[:16], blob[16:]
    data = Fernet(_derive_fernet_key(password or _backup_password(), salt)).decrypt(token)
    with open(out_zip, 'wb') as f:
        f.write(data)
    return out_zip


# ============================================
# تقرير الصحة
# ============================================
async def ping_models():
    """فحص خفيف لكل نموذج (طلب نصي قصير)"""
    headers = {"Authorization": f"Bearer {MISTRAL_KEY}", "Content-Type": "application/json"}
    loop = asyncio.get_running_loop()

    async def one(model):
        body = {"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5}
        t0 = time.time()
        try:
            r = await loop.run_in_executor(
                None, lambda: requests.post(MISTRAL_URL, json=body, headers=headers, timeout=30))
            return model, r.status_code == 200, int((time.time() - t0) * 1000), r.status_code
        except Exception as e:
            return model, False, int((time.time() - t0) * 1000), str(e)[:40]

    return await asyncio.gather(*[one(m) for m in MODELS_FOR_ANALYSIS])


async def build_health_report(ping=False):
    up = int(time.time() - BOT_START)
    lines = ["🩺 تقرير صحة النظام", "━━━━━━━━━━━━━━━━━━",
             f"⏱️ التشغيل: {up // 86400}ي {(up % 86400) // 3600}س {(up % 3600) // 60}د"]
    try:
        import resource
        mem = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        lines.append(f"🧠 الذاكرة (ذروة): {mem:.0f} MB")
    except Exception:
        pass
    for db in (DB_NAME, SUBSCRIPTION_DB_NAME):
        try:
            lines.append(f"🗄️ {db}: {os.path.getsize(db) / 1024:.0f} KB")
        except Exception:
            lines.append(f"🗄️ {db}: غير موجودة")
    st = SubscriptionSystem.get_stats()
    gs = SignalLog.global_stats(1)
    lines.append(f"👥 مستخدمون: {st['total_users']} | مشتركون نشطون: {st['active_users']}")
    lines.append(f"📊 إشارات اليوم: {gs['today']}")
    lines.append(f"🗂️ عناصر الكاش: {len(analysis_cache)}")
    day_ago = time.time() - 86400
    errs = [e for e in ERROR_LOG if e[0] >= day_ago]
    lines.append(f"⚠️ أخطاء آخر 24 ساعة: {len(errs)}")
    for _, txt in list(errs)[-3:]:
        lines.append(f"   • {txt[:90]}")
    lines.append(f"🛠️ الصيانة: {'مفعلة' if SystemSettings.get('maintenance', 0) else 'متوقفة'}")
    try:
        import cryptography  # noqa: F401
        lines.append("🔐 تشفير النسخ: متاح")
    except ImportError:
        lines.append("🔐 تشفير النسخ: غير متاح (ثبّت cryptography)")
    if ping:
        res = await ping_models()
        lines.append("🤖 النماذج:")
        for model, ok, ms, info in res:
            lines.append(f"   {'✅' if ok else '❌'} {model} — {ms}ms ({info})")
    return "\n".join(lines)


# ============================================
# الوصول والصلاحيات (اشتراك / تجربة / أدمن)
# ============================================
def get_access(user_id):
    if is_admin(user_id):
        return {'ok': True, 'mode': 'admin', 'plan': 'vip'}
    ok, name, details = SubscriptionSystem.check_subscription(user_id)
    if ok:
        return {'ok': True, 'mode': 'sub', 'plan': (details or {}).get('plan', DEFAULT_PLAN),
                'details': details}
    if SubscriptionSystem.is_blocked(user_id):
        return {'ok': False, 'mode': 'blocked', 'plan': None}
    rem = Trials.remaining(user_id)
    if rem > 0:
        return {'ok': True, 'mode': 'trial', 'plan': 'basic', 'remaining': rem}
    return {'ok': False, 'mode': 'none', 'plan': None}


def can_use(user_id, feature):
    """هل يملك المستخدم هذه الميزة؟ (التجربة المجانية للتحليل فقط)"""
    acc = get_access(user_id)
    if not acc['ok']:
        return False
    if acc['mode'] == 'admin':
        return True
    if acc['mode'] == 'trial':
        return feature == 'analysis'
    return plan_allows(acc['plan'], feature)


# ============================================
# برومبتات التحليل الثلاثي (قراءة مباشرة بالذكاء الاصطناعي)
# ============================================
DURATION_LABELS = {
    "قصير (1m-15m)": "سكالبينج سريع (1-15 دقيقة)",
    "متوسط (4h-Daily)": "سوينج متوسط (4 ساعات - يومي)",
    "طويل (Weekly-Monthly)": "استثماري طويل (أسبوعي - شهري)",
}

# قاعدة احترافية مشتركة: الزخم ليس أماناً
PRO_RISK_RULES = """🛡️ **قاعدة احترافية إلزامية (الزخم ليس أماناً):**
1. قوة الزخم وحدها لا تعني الأمان. الشموع القوية عند قمة واضحة أو قاع واضح أو قرب مقاومة/دعم مهم غالباً تعني استنفاداً أو فخاً، وليست إشارة دخول.
2. لا تعتبر الاتجاه آمناً إذا كانت مناطق السيولة لا تدعم الاتجاه (مثال: شراء تحت سيولة بيعية قريبة غير مخترقة، أو بيع فوق سيولة شرائية قريبة غير مخترقة).
3. الذيل العاكس القوي (فتيل طويل يرفض السعر عند مستوى) دليل على رفض سعري ويرجّح الانعكاس أو سحب السيولة، فاحسب له وزناً كبيراً قبل أي دخول بنفس الاتجاه.
4. تأكد أن هناك مساحة سعرية كافية حتى الهدف الأول قبل أقرب مستوى معاكس، وإلا خفّض الثقة أو اختر فخ/سحب/انتظار.
5. القرار مبني على قراءتك المباشرة للصورة (الهيكل، الزخم، السيولة، القمم والقيعان)، وليس على قاعدة جامدة. اختر أي قرار من القائمة بما فيه الاحتفاظ إذا كانت الصورة لا تعطي أفضلية حقيقية.
"""

# تنسيق الرد النصي المطلوب (ثابت لكل النماذج)
OUTPUT_FORMAT = """📤 **أجب بالتنسيق التالي (ثم سطر JSON في النهاية):**

📊 التحليل الفني المتقدم:
• بروتوكول الفشل الذاتي: [الصورة صالحة / الصورة غير صالحة - يرجى إرسال صورة أوضح]
• الوقت على المنصة (المرجع): [الوقت المستخرج من الصورة]
• حالة الهيكل: [صاعد/هابط/متذبذب] + (توافق 4/4 إطارات: نعم / لا)
• خريطة السيولة: [أقرب فخ سيولة Inducement] + [مناطق السيولة المستهدفة]
• أنماط الشموع: [اذكر الأنماط الواضحة مثل ابتلاع/مطرقة/نجمة أو "لا يوجد"]
• الثواني المنقضية: [X] ثانية (نافذة التنفيذ: [داخل/خارج] النافذة الذهبية)

🎯 الإشارة التنفيذية:
• السعر الحالي: [السعر الدقيق من الشارت]
• نقطة الدخول المعدلة: [السعر بعد معامل الانزلاق إن وجد - أو نقطة إعادة الاختبار]
• حالة الشمعة: [مفتوحة / مغلقة] [حمراء 🔴 / خضراء 🟢] - الوقت المتبقي: [الوقت الدقيق من ساعة المنصة]
• القرار الفني: [شراء 🟢 / بيع 🔴 / كسر هيكلي 💥 / سحب سيولة 🔄 / انعكاس فوري 🔄 / فخ سيولة 🚨 / احتفاظ 🟡]
• قوة الإشارة: [عالية جدا 💥 / عالية 🔥 / متوسطة ⚡ / ضعيفة ❄️]
• نقطة الدخول: [السعر الدقيق + شرط الدخول - يفضل إعادة اختبار المستوى]
• نوع الدخول 🚨: [دخول مباشر / إعادة اختبار / انعكاس فوري]
• وقت الدخول: [ فوري (Flash) / بعد إغلاق الشمعة الحالية / بعد إعادة اختبار المستوى]
• الأهداف الربحية:
  🎯 TP1: [السعر] - [سحب أول سيولة داخلية] - [احتمالية الوصول: عالية/متوسطة/منخفضة]
  🎯 TP2: [السعر] - [الهدف الرئيسي - منطقة عرض/طلب قوية] - [احتمالية الوصول: عالية/متوسطة/منخفضة]
  🎯 TP3: [السعر] - [سيولة خارجية أو سد فجوة سعرية] - [احتمالية الوصول: عالية/متوسطة/منخفضة]
• وقف الخسارة: [السعر] - [مع 3 طبقات حماية]
• المدة المتوقعة: [عدد الدقائق/الساعات]
• وقت الذروة المتوقع: [خلال الـ X شموع القادمة / بعد X دقيقة]

⚠️ إدارة المخاطر:
• مستوى الثقة: [0-100]٪ = [💥/🔥/⚡/🔄/❄️/🚫]
• نسبة نجاح الصفقة المتوقعة (V8.0): [XX]% - [التقييم: ممتاز/جيد/متوسط/ضعيف]
• 🚨 تنبيه فخ السيولة: [نشط / غير نشط] - [إذا نشط: تفاصيل التنبيه]

⚠️ **قواعد صارمة:**
1. استخدم الأرقام الظاهرة في الشارت فقط، ولا تخترع أسعاراً.
2. اكتب الأرقام بدون رموز عملات (1.0875 وليس $1.0875).
3. اكتب كل حقل في سطر واحد فقط.
4. إذا لم تجد رقماً، اكتب "—" بدلاً من تخمينه.
5. إن كانت الصورة غير صالحة للتحليل، اكتب سطر بروتوكول الفشل الذاتي فقط (الصورة غير صالحة - يرجى إرسال صورة أوضح) ولا تضف سطر JSON.
"""

# ملحق JSON الإلزامي: يُلحق بنهاية كل prompt عبر _call_model
JSON_SUFFIX = """
━━━━━━━━━━━━━━━━━━
📌 **سطر JSON إلزامي في نهاية الرد:**
بعد انتهاء التحليل النصي اكتب في آخر الرد سطراً واحداً فقط يحتوي JSON صالحاً، بدون كتل markdown وبدون ``` وبدون أي نص بعده، بهذا الشكل:
{"decision":"BUY","confidence":78,"success_rate":70,"entry":1.0875,"sl":1.0860,"tp1":1.0890,"tp2":1.0905,"tp3":1.0925,"liquidity_ok":true,"structure":"صاعد","patterns":["ابتلاع صاعد"],"reason":"سبب مختصر"}

قواعد سطر JSON:
- decision واحدة فقط من: BUY, SELL, HOLD, BREAKOUT, SWEEP, REVERSAL, TRAP
- confidence و success_rate أرقام من 0 إلى 100 تعبّر عن تقييمك الصادق دون مبالغة.
- entry, sl, tp1, tp2, tp3 أرقام عشرية من الشارت فقط، واكتب null لأي رقم غير ظاهر.
- liquidity_ok تكون false إذا كانت مناطق السيولة أو القمم/القيعان أو الذيول لا تدعم الاتجاه.
- structure واحدة من: صاعد, هابط, متذبذب
- patterns قائمة قصيرة بأسماء أنماط الشموع الواضحة (أو قائمة فارغة).
- القرار داخل JSON يجب أن يطابق القرار الفني في التحليل النصي.
"""


def _build_prompt_common(role_title, role_focus, steps, symbol, candle, trade_time,
                         candles_count, session, extra=""):
    duration = DURATION_LABELS.get(trade_time, trade_time)
    extra_block = f"\n{extra}\n" if extra else ""
    return f"""أنت **{role_title}** — {role_focus}

📋 **بيانات الجلسة:**
- الأصل: {symbol} | الفريم: {candle} | الشموع: {candles_count}
- المدة: {duration} | الجلسة: {session['session']} ({session['utc_time']}) - {session['volatility']}
{extra_block}
🔍 **منهج القراءة المباشرة للشارت (اعتمد على نظرك للصورة):**
{steps}

{PRO_RISK_RULES}
{OUTPUT_FORMAT}
الآن حلل الشارت المرفق بقراءتك المباشرة، وأعطني الإجابة بالتنسيق أعلاه.
"""


def _build_prompt_sol(symbol, candle, trade_time, candles_count, session, extra=""):
    steps = (
        "1) تحقق من صلاحية الصورة، ثم استخرج السعر الحالي ووقت المنصة وأعلى قمة وأدنى قاع ظاهرين.\n"
        "2) اقرأ الهيكل: BOS / CHoCH / Order Block / FVG، وحدد آخر قمم وقيعان مهمة.\n"
        "3) قيّم الزخم من أجسام آخر الشموع وأحجامها وهل هو تسارع أم استنفاد.\n"
        "4) اقرأ الفتائل والذيول وهل هناك رفض سعري عند مستوى، وسمِّ أنماط الشموع الواضحة.\n"
        "5) حدد التوقيت داخل الشمعة وجدوى الدخول الآن مقابل الانتظار.\n"
        "6) خذ قرارك النهائي بناءً على اجتماع القراءات لا على عنصر واحد."
    )
    return _build_prompt_common(
        "المحلل البصري V8.0", "خبير استخراج البيانات الدقيقة من صور الشارت وقراءة السلوك السعري.",
        steps, symbol, candle, trade_time, candles_count, session, extra)


def _build_prompt_astra(symbol, candle, trade_time, candles_count, session, extra=""):
    steps = (
        "1) تحقق من صلاحية الصورة.\n"
        "2) قارن HH/HL مع LH/LL في آخر 3 قمم و3 قيعان لتحديد الهيكل الحقيقي.\n"
        "3) ارسم خريطة السيولة: BSL / SSL / Inducement / FVG وما إذا كانت تدعم الاتجاه أم تعاكسه.\n"
        "4) حدّد Order Block النشط ومدى قرب السعر من مستويات مؤسسية (Wyckoff / Volume Profile).\n"
        "5) ميّز الكسر الحقيقي من الكسر الوهمي وسحب السيولة، وسمِّ أنماط الشموع المؤثرة.\n"
        "6) كن مدققاً منطقياً يمنع فخاخ السيولة، لكن لا تُفرط في الحذر عندما تكون الأفضلية واضحة."
    )
    return _build_prompt_common(
        "المحلل الهيكلي المنطقي V8.0", "خبير SMC / Wyckoff / Volume Profile ومدقق فخاخ السيولة.",
        steps, symbol, candle, trade_time, candles_count, session, extra)


def _build_prompt_luna(symbol, candle, trade_time, candles_count, session, extra=""):
    steps = (
        "1) تحقق من صلاحية الصورة.\n"
        "2) قيّم زخم آخر الشموع (حجم الجسم نسبة للمدى) وهل هناك تسارع أم تباطؤ.\n"
        "3) افحص الفتائل: ذيل كبير عند مستوى = رفض سعري محتمل، وسمِّ أنماط الشموع الواضحة.\n"
        "4) قارن حجم الشمعة الأخيرة بالسابقة: شمعة ضخمة بعد حركة طويلة قد تعني إجهاداً.\n"
        "5) انظر لموقع السعر من القمم والقيعان القريبة قبل أن تعتبر الزخم فرصة.\n"
        "6) كن سريعاً وعملياً، لكن الفرصة الحقيقية هي التي يدعمها السياق وليس الزخم وحده."
    )
    return _build_prompt_common(
        "صائد الزخم السريع V8.0", "قناص فرص فوري يقرأ الزخم والفتائل بسرعة ودقة.",
        steps, symbol, candle, trade_time, candles_count, session, extra)


PROMPT_BUILDERS = {
    "gpt-6.1-sol": _build_prompt_sol,
    "gpt-6-astra": _build_prompt_astra,
    "gpt-6-luna": _build_prompt_luna,
}


# ============================================
# محرك التحليل الثلاثي — النسخة V8.2
# ============================================
async def _call_model(model, prompt, images_b64, max_tokens=2500):
    """استدعاء النموذج (صورة أو أكثر) مع JSON_SUFFIX وفحص الرد الفارغ وإعادة محاولة للأخطاء المؤقتة"""
    if isinstance(images_b64, str):
        images_b64 = [images_b64]
    headers = {
        "Authorization": f"Bearer {MISTRAL_KEY}",
        "Content-Type": "application/json"
    }
    full_prompt = f"{prompt}\n{JSON_SUFFIX}"
    content_parts = [{"type": "text", "text": full_prompt}]
    for b64 in images_b64:
        # نوع الصورة image/jpeg ليتطابق مع compress_image
        content_parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content_parts}],
        "max_tokens": max_tokens,
        "temperature": 0.1,
        "top_p": 0.9,
        "frequency_penalty": 0.2,
        "presence_penalty": 0.1
    }

    last_error = 'خطأ غير معروف'
    for attempt in range(2):
        try:
            loop = asyncio.get_running_loop()
            r = await loop.run_in_executor(
                None,
                lambda: requests.post(MISTRAL_URL, json=body, headers=headers, timeout=120)
            )
            if r.status_code == 200:
                data = r.json()
                choices = data.get('choices') or [{}]
                content = ((choices[0].get('message') or {}).get('content') or '').strip()
                if not content:
                    last_error = 'رد فارغ من النموذج'
                else:
                    return {'model': model, 'success': True, 'content': content}
            else:
                last_error = f"HTTP {r.status_code}: {r.text[:200]}"
                if r.status_code not in (429, 500, 502, 503, 504):
                    break
        except Exception as e:
            last_error = str(e)
        if attempt == 0:
            await asyncio.sleep(2)

    return {'model': model, 'success': False, 'error': last_error}


def _extract_number(text, price_hint=False):
    """استخراج رقم بدقة مع دعم الأسعار الصغيرة والفواصل"""
    if not text:
        return None
    s = str(text).strip()
    s = re.sub(r'[🔴🟢🟡💥🔥⚡❄️🚨🔄🎯📍🛑$€£¥]', ' ', s)
    patterns = [
        r'(\d{1,3}(?:,\d{3})+(?:\.\d+)?)',
        r'(\d+\.\d+)',
        r'(\d{5,})',
        r'(\d+)',
    ]
    for pat in patterns:
        m = re.search(pat, s)
        if m:
            try:
                return float(m.group(1).replace(',', ''))
            except ValueError:
                continue
    return None


def _to_float(v):
    """تحويل قيمة JSON إلى رقم موجب أو None"""
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(str(v).replace(',', '').strip())
        return f if f > 0 else None
    except (ValueError, TypeError):
        return None


def _map_decision(raw):
    """تفسير القرار بأمان مع منع النفي"""
    d = (raw or '').strip().lower()
    if any(w in d for w in ['لا شراء', 'لا بيع', 'احتفاظ', 'hold', 'انتظار', 'wait']):
        return 'HOLD'
    if 'فخ' in d or 'trap' in d: return 'TRAP'
    if 'سحب سيولة' in d or 'sweep' in d or 'liquidity sweep' in d: return 'SWEEP'
    if 'كسر هيكلي' in d or 'breakout' in d or 'bos' in d: return 'BREAKOUT'
    if 'انعكاس' in d or 'reversal' in d or 'choch' in d: return 'REVERSAL'
    if 'بيع' in d or 'sell' in d: return 'SELL'
    if 'شراء' in d or 'buy' in d: return 'BUY'
    return 'HOLD'


def _extract_json(text):
    """استخراج آخر كائن JSON يحتوي على decision من نص الرد (يتجاهل كتل markdown)"""
    if not text:
        return None
    cleaned = re.sub(r'```(?:json)?', '', text)
    candidates = []
    depth = 0
    start = None
    for i, ch in enumerate(cleaned):
        if ch == '{':
            if depth == 0:
                start = i
            depth += 1
        elif ch == '}' and depth > 0:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(cleaned[start:i + 1])
                start = None
    for cand in reversed(candidates):
        if '"decision"' in cand:
            try:
                data = json.loads(cand)
                if isinstance(data, dict):
                    return data
            except Exception:
                continue
    return None


def _validate_price_logic(p):
    """
    فحص منطق الأسعار الأساسي: لا يحذف ولا يعدّل أي سعر.
    يضع علامة تحذير فقط عند وجود تناقض واضح مع اتجاه القرار.
    """
    p['price_warning'] = ''
    d = p.get('decision')
    entry, sl = p.get('entry'), p.get('sl')
    tps = [p.get(k) for k in ('tp1', 'tp2', 'tp3') if p.get(k)]
    if not entry:
        return p
    if d == 'BUY':
        if sl and sl >= entry:
            p['price_warning'] = 'وقف الخسارة أعلى من الدخول في صفقة شراء'
        elif tps and all(t <= entry for t in tps):
            p['price_warning'] = 'كل الأهداف أسفل الدخول في صفقة شراء'
    elif d == 'SELL':
        if sl and sl <= entry:
            p['price_warning'] = 'وقف الخسارة أسفل الدخول في صفقة بيع'
        elif tps and all(t >= entry for t in tps):
            p['price_warning'] = 'كل الأهداف أعلى الدخول في صفقة بيع'
    return p


def _parse_response(content):
    """قراءة JSON أولاً، ثم القراءة النصية كخيار احتياطي فقط عند غياب JSON"""
    if not content:
        return {'valid': False, 'decision': 'HOLD', 'confidence': 0}

    text = content.strip()
    p = {
        'valid': True, 'image_valid': True, 'platform_time': None,
        'structure': 'غير محدد', 'timeframe_agreement': False,
        'liquidity_map': '', 'elapsed': '', 'execution_window': 'خارج',
        'current_price': None, 'entry': None, 'sl': None,
        'tp1': None, 'tp2': None, 'tp3': None,
        'tp1_note': '', 'tp2_note': '', 'tp3_note': '', 'sl_note': '',
        'decision': 'HOLD', 'decision_raw': '', 'signal_strength': '',
        'entry_type': '', 'entry_timing': '', 'candle_state': '',
        'duration_text': '', 'peak_text': '', 'patterns': '',
        'confidence': 50, 'success_rate': None,
        'liquidity_trap': '', 'liquidity_ok': None,
        'reasoning': '', 'price_warning': '', 'raw': content
    }

    def grab(pat, default=None):
        m = re.search(pat, text, re.IGNORECASE)
        return m.group(1).strip() if m else default

    data = _extract_json(text)

    # فحص صلاحية الصورة (لا يُطبّق إذا وُجد JSON)
    if data is None:
        fail_line = grab(r'بروتوكول الفشل الذاتي[^:]*:\s*([^\n]+)', '') or ''
        if 'غير صالحة' in fail_line and 'الصورة صالحة' not in fail_line:
            p['valid'] = False
            p['image_valid'] = False
            return p

    # ---- حقول نصية وصفية (للعرض) ----
    p['platform_time'] = grab(r'الوقت على المنصة[^:]*:\s*([^\n]+)')
    p['structure'] = grab(r'حالة الهيكل[^:]*:\s*([^\n+(]+)', 'غير محدد')
    agree = grab(r'توافق 4/4 إطارات[^:]*:\s*([^\n)]+)', '')
    p['timeframe_agreement'] = 'نعم' in (agree or '')
    p['liquidity_map'] = grab(r'خريطة السيولة[^:]*:\s*([^\n]+)', '')
    p['elapsed'] = grab(r'الثواني المنقضية[^:]*:\s*([^\n]+)', '')
    p['candle_state'] = grab(r'حالة الشمعة[^:]*:\s*([^\n]+)', '')
    p['signal_strength'] = (grab(r'قوة الإشارة[^:]*:\s*([^\n]+)', '') or '')
    p['entry_type'] = grab(r'نوع الدخول[^:]*:\s*([^\n]+)', '')
    p['entry_timing'] = grab(r'وقت الدخول[^:]*:\s*([^\n]+)', '')
    p['liquidity_trap'] = grab(r'تنبيه فخ السيولة[^:]*:\s*([^\n]+)', '')
    p['duration_text'] = grab(r'المدة المتوقعة[^:]*:\s*([^\n]+)', '')
    p['peak_text'] = grab(r'وقت الذروة المتوقع[^:]*:\s*([^\n]+)', '')
    p['reasoning'] = p['liquidity_map']
    p['patterns'] = grab(r'أنماط الشموع[^:]*:\s*([^\n]+)', '')

    def note_of(raw):
        """يستخرج الوصف بعد السعر في سطر الهدف/الوقف"""
        if raw and ' - ' in raw:
            return raw.split(' - ', 1)[1].strip()
        return ''

    tp_raw = {k: grab(rf'{k.upper()}[^:]*:\s*([^\n]+)', '') for k in ('tp1', 'tp2', 'tp3')}
    sl_raw = grab(r'وقف الخسارة[^:]*:\s*([^\n]+)', '')
    for k in ('tp1', 'tp2', 'tp3'):
        p[f'{k}_note'] = note_of(tp_raw[k])
    p['sl_note'] = note_of(sl_raw)

    if data is not None:
        # ---- JSON أولاً ----
        p['decision_raw'] = str(data.get('decision', 'HOLD'))
        p['decision'] = _map_decision(p['decision_raw'])
        try:
            p['confidence'] = max(0, min(100, int(float(data.get('confidence', 50)))))
        except (ValueError, TypeError):
            p['confidence'] = 50
        try:
            if data.get('success_rate') is not None:
                p['success_rate'] = max(0, min(100, int(float(data.get('success_rate')))))
        except (ValueError, TypeError):
            pass
        for k in ('entry', 'sl', 'tp1', 'tp2', 'tp3'):
            p[k] = _to_float(data.get(k))
        p['current_price'] = p['entry']
        if isinstance(data.get('liquidity_ok'), bool):
            p['liquidity_ok'] = data['liquidity_ok']
        if data.get('structure'):
            p['structure'] = str(data['structure'])
        if data.get('reason'):
            p['reasoning'] = str(data['reason'])
        pats = data.get('patterns')
        if isinstance(pats, list) and pats:
            p['patterns'] = '، '.join(str(x) for x in pats[:4])
        elif isinstance(pats, str) and pats:
            p['patterns'] = pats
    else:
        # ---- قراءة نصية احتياطية عند غياب JSON ----
        p['current_price'] = _extract_number(grab(r'السعر الحالي[^:]*:\s*([^\n]+)'))
        p['entry'] = _extract_number(grab(r'نقطة الدخول:\s*([^\n]+)')) or p['current_price']
        p['decision_raw'] = grab(r'القرار الفني[^:]*:\s*([^\n]+)', 'احتفاظ')
        p['decision'] = _map_decision(p['decision_raw'])
        for k in ('tp1', 'tp2', 'tp3'):
            p[k] = _extract_number(tp_raw[k])
        p['sl'] = _extract_number(sl_raw)

        c = grab(r'مستوى الثقة[^:]*:\s*(\d+)', '')
        if c and c.isdigit():
            p['confidence'] = max(0, min(100, int(c)))

        sr = grab(r'نسبة نجاح الصفقة[^:]*:\s*(\d+)', '')
        if sr and sr.isdigit():
            p['success_rate'] = max(0, min(100, int(sr)))

    return _validate_price_logic(p)


def _consensus(results):
    """
    تصويت مرجّح بثقة النماذج الفعلية دون إضافة نقاط ثقة وهمية.
    مستويات الدخول والأهداف تؤخذ من أعلى النماذج ثقة ضمن المتفقين على القرار،
    حتى لا تُخلط أرقام من قراءات مختلفة للشارت.
    """
    valid = [r for r in results if r.get('success') and r.get('parsed', {}).get('valid')]

    if not valid:
        return {'decision': 'HOLD', 'confidence': 0,
                'reasoning': 'فشل النماذج', 'votes': {},
                'models_used': [], 'agreeing_count': 0, 'total_models': 0,
                'best': {}, 'success_rate': None}

    weighted = {}
    raw_votes = {}
    for r in valid:
        d = r['parsed']['decision']
        c = r['parsed'].get('confidence', 50) or 0
        weighted[d] = weighted.get(d, 0) + max(c, 1)
        raw_votes[d] = raw_votes.get(d, 0) + 1

    final = max(weighted, key=lambda k: (weighted[k], raw_votes[k]))
    agreeing = [r for r in valid if r['parsed']['decision'] == final] or valid
    avg_conf = round(sum(r['parsed'].get('confidence', 50) or 0 for r in agreeing) / len(agreeing))

    best_r = max(agreeing, key=lambda r: r['parsed'].get('confidence', 0) or 0)
    best = best_r['parsed']

    srs = [r['parsed']['success_rate'] for r in agreeing if r['parsed'].get('success_rate') is not None]
    avg_sr = round(sum(srs) / len(srs)) if srs else None

    return {
        'decision': final, 'confidence': avg_conf, 'success_rate': avg_sr,
        'votes': dict(raw_votes),
        'entry': best.get('entry'), 'sl': best.get('sl'),
        'tp1': best.get('tp1'), 'tp2': best.get('tp2'), 'tp3': best.get('tp3'),
        'best': best, 'best_model': best_r['model'],
        'reasoning': " | ".join(
            f"{r['model'].split('-')[-1]}:{r['parsed']['decision']}({r['parsed']['confidence']}%)"
            for r in valid
        ),
        'models_used': [r['model'] for r in valid],
        'agreeing_count': len(agreeing), 'total_models': len(valid),
    }


def _fmt_price(p):
    if p is None:
        return "—"
    if p >= 1000:
        return f"{p:,.2f}"
    if p >= 1:
        return f"{p:.4f}"
    return f"{p:.5f}"


def _duration_text(t):
    return {"قصير (1m-15m)": "5-15 دقيقة",
            "متوسط (4h-Daily)": "4 ساعات - يومي",
            "طويل (Weekly-Monthly)": "أسبوعي - شهري"}.get(t, "—")


def _md_clean(s, limit=160):
    """تنظيف نص قادم من النموذج حتى لا يكسر تنسيق Markdown في تيليجرام"""
    if not s:
        return "—"
    s = re.sub(r'[*_`\[\]]', '', str(s)).strip()
    return (s[:limit] + '…') if len(s) > limit else (s or "—")


async def _safe_edit(msg, text, parse_mode="Markdown", **kwargs):
    """تعديل رسالة مع رجوع تلقائي لنص عادي إذا فشل Markdown"""
    try:
        await msg.edit_text(text, parse_mode=parse_mode, **kwargs)
        return True
    except Exception:
        try:
            await msg.edit_text(text.replace('*', '').replace('`', ''), **kwargs)
            return True
        except Exception:
            return False


async def _safe_reply(message, text, parse_mode="Markdown", **kwargs):
    try:
        return await message.reply_text(text, parse_mode=parse_mode, **kwargs)
    except Exception:
        try:
            return await message.reply_text(text.replace('*', '').replace('`', ''), **kwargs)
        except Exception:
            return None


def _format_final(symbol, candle, trade_time, candles_count, session, cons, results, ctx=None):
    ctx = ctx or {}
    d = cons['decision']
    dec_ar = {'BUY': 'شراء 🟢', 'SELL': 'بيع 🔴', 'HOLD': 'احتفاظ 🟡',
              'BREAKOUT': 'كسر هيكلي 💥', 'SWEEP': 'سحب سيولة 🔄',
              'REVERSAL': 'انعكاس فوري 🔄', 'TRAP': 'فخ سيولة 🚨'}.get(d, 'احتفاظ 🟡')

    conf = cons['confidence']
    if conf >= 90:
        strength, se = 'عالية جدا', '💥'
    elif conf >= 75:
        strength, se = 'عالية', '🔥'
    elif conf >= 60:
        strength, se = 'متوسطة', '⚡'
    else:
        strength, se = 'ضعيفة', '❄️'

    ok = sum(1 for r in results if r.get('success'))
    votes = cons.get('votes', {})
    vote_str = " | ".join([f"{k}:{v}" for k, v in votes.items() if v > 0])

    best = cons.get('best') or {}
    structure = _md_clean(best.get('structure'), 40)
    agree = 'نعم' if any(r['parsed'].get('timeframe_agreement')
                         for r in results if r.get('parsed', {}).get('valid')) else 'لا'
    platform_time = _md_clean(best.get('platform_time') or session['utc_time'], 40)
    liquidity = _md_clean(best.get('liquidity_map'), 120)
    patterns = _md_clean(best.get('patterns'), 100)
    elapsed = _md_clean(best.get('elapsed'), 60)
    candle_state = _md_clean(best.get('candle_state'), 80)
    entry_type = _md_clean(best.get('entry_type'), 40)
    entry_timing = _md_clean(best.get('entry_timing'), 60)
    duration_txt = _md_clean(best.get('duration_text') or _duration_text(trade_time), 60)
    peak_txt = _md_clean(best.get('peak_text'), 60)

    entry = cons.get('entry')
    sl = cons.get('sl')
    tps = [cons.get('tp1'), cons.get('tp2'), cons.get('tp3')]
    risk = abs(entry - sl) if (entry and sl and abs(entry - sl) > 0) else None

    def rr_of(price):
        if risk and price and entry:
            return f"R:R 1:{abs(price - entry) / risk:.2f}"
        return ""

    def level(label, price, note, rr=""):
        extra_parts = [x for x in (rr, _md_clean(note, 90) if note else "") if x and x != "—"]
        extra = f" ({' | '.join(extra_parts)})" if extra_parts else ""
        return f"{label} {_fmt_price(price)}{extra}"

    trap_text = best.get('liquidity_trap') or ''
    trap_active = d == 'TRAP' or ('نشط' in trap_text and 'غير نشط' not in trap_text)
    liq_ok = best.get('liquidity_ok')
    sr = cons.get('success_rate')
    sr_txt = f"{sr}%" if sr is not None else f"{conf}%"

    lines = [
        f"🤝 اتفاق النماذج: {cons.get('agreeing_count', 0)}/{cons.get('total_models', 0)} على {dec_ar}",
        "",
        "📊 التحليل الفني المتقدم:",
        "• بروتوكول الفشل الذاتي: الصورة صالحة",
        f"• الوقت على المنصة (المرجع): {platform_time}",
        f"• حالة الهيكل: {structure} + (توافق 4/4 إطارات: {agree})",
        f"• خريطة السيولة: {liquidity}",
        f"• أنماط الشموع: {patterns}",
        f"• الثواني المنقضية: {elapsed}",
    ]
    if ctx.get('mtf'):
        lines.append(f"• 🖼️ الفريمات المحللة: {' + '.join(ctx['mtf'])}")
    lines += [
        "",
        "🎯 الإشارة التنفيذية:",
        f"• السعر الحالي: {_fmt_price(best.get('current_price') or entry)}",
        f"• نقطة الدخول المعدلة: {_fmt_price(entry)}",
        f"• حالة الشمعة: {candle_state}",
        f"• القرار الفني: {dec_ar}",
        f"• قوة الإشارة: {strength} {se}",
        f"• نقطة الدخول: {_fmt_price(entry)}",
        f"• نوع الدخول 🚨: {entry_type}",
        f"• وقت الدخول: {entry_timing}",
        "• الأهداف الربحية:",
        "  🎯 " + level("TP1:", tps[0], best.get('tp1_note'), rr_of(tps[0])),
        "  🎯 " + level("TP2:", tps[1], best.get('tp2_note'), rr_of(tps[1])),
        "  🎯 " + level("TP3:", tps[2], best.get('tp3_note'), rr_of(tps[2])),
        "• " + level("وقف الخسارة:", sl, best.get('sl_note')),
        f"• المدة المتوقعة: {duration_txt}",
        f"• وقت الذروة المتوقع: {peak_txt}",
    ]

    capital = ctx.get('capital') or 0
    risk_pct = ctx.get('risk_pct') or 0
    if capital > 0 and risk_pct > 0 and risk and d in ('BUY', 'SELL', 'BREAKOUT', 'REVERSAL', 'SWEEP'):
        risk_amount = capital * risk_pct / 100
        units = risk_amount / risk
        lines += [
            "",
            "💼 حجم الصفقة المقترح (من تفضيلاتك):",
            f"• رأس المال: {_fmt_money(capital)} | المخاطرة: {risk_pct}% = {_fmt_money(risk_amount)}",
            f"• الحجم التقريبي: {_fmt_money(units)} وحدة (مسافة الوقف {_fmt_price(risk)})",
        ]

    lines += [
        "",
        "⚠️ إدارة المخاطر:",
        f"• مستوى الثقة: {conf}٪ = {se}",
        f"• نسبة نجاح الصفقة المتوقعة (V8.0): {sr_txt}",
        f"• 🚨 تنبيه فخ السيولة: {'نشط' if trap_active else 'غير نشط'}",
    ]
    if liq_ok is False:
        lines.append("• ⚠️ السيولة/القمم/الذيول لا تدعم الاتجاه بشكل كامل - خفّض الحجم")
    if best.get('price_warning'):
        lines.append(f"• ⚠️ تنبيه منطق الأسعار: {_md_clean(best['price_warning'], 80)}")
    if best.get('reasoning'):
        lines.append(f"• 🧠 السبب: {_md_clean(best['reasoning'], 160)}")
    for w in ctx.get('warnings', []):
        lines.append(f"• ⚠️ {_md_clean(w, 140)}")

    lines += [
        "",
        "━━━━━━━━━━━━━━━━━━",
        f"🤖 **التصويت:** {ok}/{len(MODELS_FOR_ANALYSIS)} نماذج | {vote_str}",
        f"🧮 **التفصيل:** {_md_clean(cons.get('reasoning'), 200)}",
        f"📊 **الجلسة:** {session['session']} ({session['volatility']})",
        f"⚙️ **الفريم:** {candle} | **الشموع:** {candles_count}",
    ]
    if ctx.get('local_time'):
        lines.append(f"🕐 **توقيتك:** {ctx['local_time']}")
    return "\n".join(lines)


async def analyze_chart_image(update, context, image_path, candle, trade_time, symbol,
                              candles_count=100, send_wait=True):
    """واجهة متوافقة للصورة الواحدة"""
    return await analyze_charts(update, context, [(image_path, candle)], candle, trade_time,
                                symbol, candles_count, send_wait)


async def _post_to_channel(context, symbol, candle, trade_time, cons, session):
    try:
        channel = ChannelSettings.get('main')
        if not channel:
            return
        d = cons['decision']
        emoji = {'BUY': '🟢', 'SELL': '🔴', 'BREAKOUT': '💥',
                 'SWEEP': '🔄', 'REVERSAL': '🔄'}.get(d, '🟡')
        d_ar = {'BUY': 'شراء', 'SELL': 'بيع', 'BREAKOUT': 'كسر هيكلي',
                'SWEEP': 'سحب سيولة', 'REVERSAL': 'انعكاس', 'TRAP': 'فخ سيولة'}.get(d, d)
        text = (
            f"{emoji} **توصية جديدة - {d_ar}** {emoji}\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"💎 **الأصل:** `{symbol}`\n"
            f"⏱️ **الفريم:** {candle}\n"
            f"🎯 **المدة:** {_duration_text(trade_time)}\n"
            f"🌍 **الجلسة:** {session['session']}\n"
            f"💪 **الثقة:** {cons['confidence']}%\n"
            f"🤖 **النماذج:** {cons.get('agreeing_count', 0)}/{cons.get('total_models', 3)}\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📍 **الدخول:** `{_fmt_price(cons.get('entry'))}`\n"
            f"🛑 **وقف الخسارة:** `{_fmt_price(cons.get('sl'))}`\n"
            f"🎯 **الهدف 1:** `{_fmt_price(cons.get('tp1'))}`\n"
            f"🎯 **الهدف 2:** `{_fmt_price(cons.get('tp2'))}`\n"
            f"🎯 **الهدف 3:** `{_fmt_price(cons.get('tp3'))}`\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🕐 **الوقت:** {session['utc_time']}\n"
            f"📢 {channel}\n"
            f"⚠️ إدارة رأس المال واجبة"
        )
        await context.bot.send_message(chat_id=channel, text=text, parse_mode="Markdown")
        print(f"✅ نشرت: {symbol} {d}")
    except Exception as e:
        print(f"⚠️ نشر: {e}")


# ============================================
# الأزرار أونلاين (TradingView)
# ============================================
online_symbols_cache = {'data': None, 'timestamp': 0}


def get_online_symbols():
    """جلب العملات أونلاين من TradingView مع fallback محلي"""
    global online_symbols_cache
    # Cache 24 ساعة
    if online_symbols_cache['data'] and time.time() - online_symbols_cache['timestamp'] < 86400:
        return online_symbols_cache['data']

    try:
        # محاولة جلب من TradingView Scanner (مجاني - لا يحتاج مفتاح)
        url = "https://scanner.tradingview.com/forex/scan"
        payload = {
            "filter": [{"left": "type", "operation": "match", "right": "forex"}],
            "options": {"lang": "en"},
            "markets": ["forex"],
            "symbols": {"query": {"types": []}, "tickers": []},
            "columns": ["name", "close", "change"],
            "sort": {"sortBy": "name", "sortOrder": "asc"},
            "range": [0, 50]
        }
        r = requests.post(url, json=payload, timeout=15)
        if r.status_code == 200:
            data = r.json()
            # بناء القائمة
            online = {}
            forex_list = []
            for item in data.get('data', []):
                name = item['d'][0]
                # فقط الأزواج الرئيسية
                if '/' in name or len(name) == 6:
                    forex_list.append(name)
            if forex_list:
                online['أزواج العملات 🏛️'] = [f"{s} (OTC)" for s in forex_list[:20]]
                # دمج مع الباقي المحلي
                online.update({k: v for k, v in CATEGORIES.items() if 'العملات' not in k})
                online_symbols_cache['data'] = online
                online_symbols_cache['timestamp'] = time.time()
                return online
    except Exception as e:
        print(f"⚠️ أونلاين: {e}")

    # Fallback
    return CATEGORIES


def build_extra_instructions(prefs, mtf_labels=None):
    """تعليمات إضافية للنماذج: وضع الحذر / تعدد الفريمات / اللغة (توجيه نصي فقط)"""
    parts = []
    if prefs.get('cautious'):
        parts.append(
            "🛡️ **وضع الحذر مفعّل:** المستخدم يريد إشارات محافظة. اشترط اجتماع عدة تأكيدات مستقلة قبل أي قرار اتجاهي، "
            "وقيّم الثقة بتحفظ، وفضّل إعادة الاختبار أو الانتظار على الدخول المباشر، وخفّض الثقة عند أي تعارض "
            "في الهيكل أو السيولة أو الفتائل.")
    if mtf_labels and len(mtf_labels) > 1:
        parts.append(
            "🖼️ **تحليل متعدد الفريمات:** الصور المرفقة بالترتيب هي الفريمات: " + " ثم ".join(mtf_labels) +
            ". الصورة الأولى هي فريم الدخول، والباقية للسياق الأعلى (الاتجاه العام والسيولة والمستويات الكبرى). "
            "اجعل قرارك متوافقاً مع الصورة الكبرى أو اذكر بوضوح سبب التعارض وخفّض الثقة.")
    if prefs.get('lang') == 'en':
        parts.append("Write the free-text values (liquidity map, reason, patterns) in English; "
                     "keep the field labels exactly as shown.")
    return "\n".join(parts)


def _fmt_money(v):
    if v is None:
        return "—"
    return f"{v:,.2f}" if abs(v) >= 1 else f"{v:.4f}"


def models_summary(processed):
    """ملخص قابل للتخزين لكل نموذج ناجح"""
    out = []
    for r in processed:
        p = r.get('parsed') if r.get('success') else None
        if not p or not p.get('valid'):
            continue
        out.append({
            'model': r['model'], 'decision': p['decision'], 'confidence': p['confidence'],
            'success_rate': p.get('success_rate'), 'entry': p.get('entry'), 'sl': p.get('sl'),
            'tp1': p.get('tp1'), 'tp2': p.get('tp2'), 'tp3': p.get('tp3'),
            'structure': p.get('structure'), 'patterns': p.get('patterns'),
            'liquidity_ok': p.get('liquidity_ok'), 'reason': p.get('reasoning'),
        })
    return out


def models_detail_text(sig):
    lines = [f"🤖 تفاصيل النماذج (إشارة #{sig['id']})", "━━━━━━━━━━━━━━━━━━"]
    for m in sig.get('models', []):
        name = m['model'].split('-')[-1]
        lines.append(f"🔹 {name}: {m['decision']} ({m['confidence']}%)")
        lines.append(f"   دخول {_fmt_price(m.get('entry'))} | SL {_fmt_price(m.get('sl'))}")
        lines.append(f"   TP: {_fmt_price(m.get('tp1'))} / {_fmt_price(m.get('tp2'))} / {_fmt_price(m.get('tp3'))}")
        lines.append(f"   هيكل: {_md_clean(m.get('structure'), 30)} | أنماط: {_md_clean(m.get('patterns'), 50)}")
        if m.get('reason'):
            lines.append(f"   سبب: {_md_clean(m['reason'], 120)}")
        lines.append("")
    return "\n".join(lines).replace('*', '')


def signal_keyboard(sig_id, decision, with_card=True):
    rows = []
    if decision != 'HOLD':
        rows.append([
            InlineKeyboardButton("✅ ربحت", callback_data=f"sig_win_{sig_id}"),
            InlineKeyboardButton("❌ خسرت", callback_data=f"sig_loss_{sig_id}"),
            InlineKeyboardButton("➖ تعادل", callback_data=f"sig_draw_{sig_id}"),
        ])
    rows.append([
        InlineKeyboardButton("🔄 إعادة التحليل", callback_data=f"reanalyze_{sig_id}"),
        InlineKeyboardButton("🤖 تفاصيل النماذج", callback_data=f"models_{sig_id}"),
    ])
    if with_card:
        rows.append([InlineKeyboardButton("🖼️ بطاقة الإشارة", callback_data=f"card_{sig_id}")])
    return InlineKeyboardMarkup(rows)


def make_signal_card(sig):
    """بطاقة صورة للإشارة: سلّم أسعار يوضح الدخول والوقف والأهداف (نصوص لاتينية فقط)"""
    from PIL import ImageDraw, ImageFont
    W, H = 900, 640
    img = Image.new('RGB', (W, H), (18, 22, 36))
    dr = ImageDraw.Draw(img)

    def font(size):
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    d = sig.get('decision') or 'HOLD'
    color = {'BUY': (60, 200, 120), 'SELL': (235, 80, 90)}.get(d, (240, 190, 60))
    sym = re.sub(r'\(.*?\)', '', str(sig.get('symbol') or 'CHART')).strip()
    dr.rectangle([0, 0, W, 90], fill=(28, 34, 56))
    dr.text((30, 22), f"{d}  {sym}", fill=color, font=font(40))
    dr.text((W - 330, 32), f"{sig.get('candle', '')}  |  Signal #{sig.get('id', '')}", fill=(170, 180, 200), font=font(22))

    levels = [("TP3", sig.get('tp3'), (60, 200, 120)), ("TP2", sig.get('tp2'), (60, 200, 120)),
              ("TP1", sig.get('tp1'), (60, 200, 120)), ("ENTRY", sig.get('entry'), (90, 160, 255)),
              ("SL", sig.get('sl'), (235, 80, 90))]
    levels = [(n, p, c) for n, p, c in levels if p]
    top, bottom = 130, H - 70
    if levels:
        prices = [p for _, p, _ in levels]
        pmin, pmax = min(prices), max(prices)
        span = (pmax - pmin) or 1.0
        dr.line([(560, top), (560, bottom)], fill=(70, 80, 110), width=3)
        for name, price, col in levels:
            y = bottom - int((price - pmin) / span * (bottom - top))
            dr.line([(520, y), (600, y)], fill=col, width=4)
            dr.line([(60, y), (520, y)], fill=(*col[:3],), width=1)
            dr.text((620, y - 14), f"{name}  {_fmt_price(price)}", fill=col, font=font(26))
    else:
        dr.text((60, 300), "No price levels available", fill=(170, 180, 200), font=font(26))

    conf = int(sig.get('confidence') or 0)
    dr.text((40, 120), f"Confidence: {conf}%", fill=(230, 235, 245), font=font(28))
    dr.rectangle([40, 165, 340, 185], outline=(90, 100, 130), width=2)
    dr.rectangle([40, 165, 40 + int(300 * conf / 100), 185], fill=color)
    dr.text((40, 205), f"Models agree: {sig.get('agreeing', 0)}/{sig.get('total_models', 0)}",
            fill=(200, 210, 230), font=font(24))
    entry, sl, tp1 = sig.get('entry'), sig.get('sl'), sig.get('tp1')
    if entry and sl and tp1 and abs(entry - sl) > 0:
        dr.text((40, 245), f"R:R (TP1): 1:{abs(tp1 - entry) / abs(entry - sl):.2f}", fill=(200, 210, 230), font=font(24))
    dr.text((40, H - 50), "Obeida Trading V8.0  -  Manage your risk. Not financial advice.",
            fill=(120, 130, 155), font=font(18))
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    buf.seek(0)
    buf.name = f"signal_{sig.get('id', 'x')}.png"
    return buf


async def analyze_charts(update, context, image_items, candle, trade_time, symbol,
                         candles_count=100, send_wait=True, bypass_cache=False):
    """
    التحليل الثلاثي لصورة أو أكثر (فريمات متعددة).
    image_items: قائمة (مسار الصورة, اسم الفريم)
    """
    user_id = update.effective_user.id
    wait_msg = None
    compressed_files = []
    message = update.effective_message

    async def say(text, **kw):
        if wait_msg:
            await _safe_edit(wait_msg, text, parse_mode=kw.pop('parse_mode', None), **kw)
        else:
            await message.reply_text(text, **kw)

    try:
        if send_wait:
            wait_msg = await message.reply_text(
                "🧠 **التحليل الثلاثي الاحترافي...**\n"
                "🟢 بصري | 🔴 هيكلي | ⚡ زخمي\n"
                "⏳ 20-35 ثانية"
            )

        # ---- الصلاحيات والحدود ----
        access = get_access(user_id)
        if not access['ok']:
            if SystemSettings.get('analysis_requires_subscription', 1) == 1:
                if access['mode'] == 'blocked':
                    await say("🚫 حسابك محظور. تواصل مع الإدارة.")
                else:
                    await say("⚠️ التحليل للمشتركين فقط (انتهت تجربتك المجانية).\n\n🔑 فعّل اشتراكك: /activate")
                return None
            access = {'ok': True, 'mode': 'open', 'plan': 'basic'}

        if access['mode'] == 'sub':
            limit = daily_limit_for(access['plan'])
            if limit > 0 and DailyUsage.get(user_id) >= limit:
                await say(f"⛔ وصلت حد التحليلات اليومي لباقتك ({plan_name(access['plan'])}): {limit} تحليل.\n"
                          f"يتجدد الحد يومياً 00:00 UTC، أو رقّ باقتك.")
                return None

        # الفريمات المتعددة مسموحة لمن تتيح باقته ذلك فقط
        if len(image_items) > 1 and not (access['mode'] == 'admin' or plan_allows(access['plan'], 'mtf')):
            image_items = image_items[:1]

        # ---- تجهيز الصور وبصمتها ----
        b64_list = []
        prepared = []
        for path, _label in image_items:
            comp = compress_image(path)
            prepared.append(comp)
            if comp != path:
                compressed_files.append(comp)
            b64 = encode_image(comp)
            if not b64:
                await say("❌ فشل قراءة الصورة.")
                return None
            b64_list.append(b64)

        img_hash = hashlib.md5("".join(b64_list).encode()).hexdigest()
        cache_key = f"analysis_{user_id}_{symbol}_{candle}_{trade_time}_{img_hash}"
        cached = None if bypass_cache else cache_get(cache_key)
        if cached:
            kb = signal_keyboard(cached['sid'], cached['decision'], cached['card'])
            if wait_msg:
                await _safe_edit(wait_msg, cached['text'], reply_markup=kb)
            else:
                await _safe_reply(message, cached['text'], reply_markup=kb)
            return cached['text']

        # ---- التفضيلات والتعليمات الإضافية ----
        prefs = UserPrefs.get(user_id)
        mtf_labels = [lbl for _, lbl in image_items] if len(image_items) > 1 else None
        extra = build_extra_instructions(prefs, mtf_labels)
        session = get_market_session(user_id)

        tasks = []
        for m in MODELS_FOR_ANALYSIS:
            builder = PROMPT_BUILDERS.get(m)
            if builder:
                prompt = builder(symbol, candle, trade_time, candles_count, session, extra)
                tasks.append(_call_model(m, prompt, b64_list))

        raw = await asyncio.gather(*tasks, return_exceptions=True)
        processed = []
        for r in raw:
            if isinstance(r, Exception):
                processed.append({'success': False, 'error': str(r), 'model': 'unknown'})
            elif r.get('success'):
                r['parsed'] = _parse_response(r['content'])
                processed.append(r)
            else:
                processed.append(r)

        responded = [r for r in processed if r.get('success')]
        valid = [r for r in responded if r.get('parsed', {}).get('valid')]

        if not valid:
            if responded:
                await say("⚠️ الصورة غير صالحة للتحليل.\n"
                          "يرجى إرسال لقطة أوضح للشارت تظهر فيها الشموع والأسعار والوقت.")
            else:
                errs = "; ".join(str(r.get('error', ''))[:60] for r in processed[:2])
                record_error(f"all models failed: {errs}")
                await say(f"❌ تعذر إكمال التحليل حالياً. حاول مرة أخرى بعد قليل.\n{errs}")
                await notify_admins(context.bot, f"🚨 فشلت كل النماذج في التحليل\n{errs}",
                                    key='models_down', throttle=600)
            return None

        cons = _consensus(processed)

        # ---- تحذيرات السوق والأخبار (للباقات التي تتيحها) ----
        warnings = []
        if access['mode'] == 'admin' or plan_allows(access['plan'], 'news'):
            warnings += market_warnings(symbol)
            if SystemSettings.get('news_warnings', 1):
                loop = asyncio.get_running_loop()
                try:
                    news = await loop.run_in_executor(None, upcoming_news, symbol)
                except Exception:
                    news = []
                for cur_, title, diff in news[:3]:
                    when = f"بعد {diff} دقيقة" if diff >= 0 else f"قبل {abs(diff)} دقيقة"
                    warnings.append(f"خبر عالي التأثير ({cur_}): {title} {when}")

        ctx = {
            'warnings': warnings, 'mtf': mtf_labels,
            'capital': prefs.get('capital'), 'risk_pct': prefs.get('risk_pct'),
            'local_time': session.get('local_time'),
        }
        final = _format_final(symbol, candle, trade_time, candles_count, session, cons, processed, ctx)

        # ---- حفظ الإشارة + نسخ الصور لإعادة التحليل ----
        sid = SignalLog.add(user_id, symbol, candle, trade_time, cons, models_summary(processed), [])
        saved_paths = []
        for i, comp in enumerate(prepared):
            try:
                dst = os.path.join(IMAGE_CACHE_DIR, f"sig_{sid}_{i}.jpg")
                shutil.copy2(comp, dst)
                saved_paths.append(dst)
            except Exception:
                pass
        with db_conn() as c:
            c.execute("UPDATE signals SET image_paths = ? WHERE id = ?", (json.dumps(saved_paths), sid))
            c.commit()

        with_card = access['mode'] == 'admin' or plan_allows(access['plan'], 'card')
        kb = signal_keyboard(sid, cons['decision'], with_card)
        if wait_msg:
            await _safe_edit(wait_msg, final, reply_markup=kb)
        else:
            await _safe_reply(message, final, reply_markup=kb)

        # ---- التحليل نجح: الكاش + الاستخدام + النقاط ----
        cache_set(cache_key, {'text': final, 'sid': sid, 'decision': cons['decision'], 'card': with_card})
        SubscriptionSystem.increment_usage(user_id, 'chart_analysis_3models')
        ReferralSystem.add_points(user_id, SystemSettings.get('analysis_points', 1), 'analysis')
        save_analysis_context(user_id, cons.get('reasoning', ''))
        if access['mode'] == 'sub':
            DailyUsage.inc(user_id)
        elif access['mode'] == 'trial':
            Trials.consume(user_id)
            left = Trials.remaining(user_id)
            await message.reply_text(f"🎁 تحليل تجريبي مجاني. المتبقي لك: {left}"
                                     if left < 900 else "🎁 وضع التجربة المفتوحة.")

        if SystemSettings.get('channel_auto_post', 1) == 1:
            min_c = SystemSettings.get('channel_min_confidence', 85)
            if cons['confidence'] >= min_c and cons['decision'] not in ('HOLD', 'INVALID'):
                await _post_to_channel(context, symbol, candle, trade_time, cons, session)

        return final
    except Exception as e:
        print(f"❌ {e}")
        traceback.print_exc()
        record_error(f"analyze: {e}")
        try:
            await say(f"❌ خطأ: {str(e)[:100]}")
        except Exception:
            pass
        return None
    finally:
        for f in compressed_files:
            safe_remove(f)


# ============================================
# لوحات المفاتيح
# ============================================
def main_keyboard(user_id):
    kb = [
        [btn(user_id, 'settings'), btn(user_id, 'analyze')],
        [btn(user_id, 'chat'), btn(user_id, 'recommend')],
        [btn(user_id, 'account'), btn(user_id, 'prefs')],
        [btn(user_id, 'support'), btn(user_id, 'top')],
    ]
    if is_admin(user_id):
        kb.append([btn(user_id, 'admin')])
    return ReplyKeyboardMarkup(kb, resize_keyboard=True)


def locked_keyboard(user_id=None):
    """لوحة المستخدم غير المشترك (مع زر التجربة المجانية إن توفرت)"""
    uid = user_id or 0
    rows = [
        [btn(uid, 'activate'), btn(uid, 'account2')],
        [btn(uid, 'support'), btn(uid, 'channel')],
    ]
    if user_id and Trials.remaining(user_id) > 0 and not SubscriptionSystem.is_blocked(user_id):
        rows.insert(0, [btn(uid, 'trial')])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def back_keyboard(user_id=None):
    return ReplyKeyboardMarkup([[btn(user_id or 0, 'home')]], resize_keyboard=True)


# ============================================
# Helper: فحص صلاحية الوصول
# ============================================
def is_subscribed(user_id):
    if is_admin(user_id):
        return True
    ok, _, _ = SubscriptionSystem.check_subscription(user_id)
    return ok


# ============================================
# Handlers: Start
# ============================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = user.id

    is_new = SubscriptionSystem.register_user(
        user_id=uid, username=user.username, first_name=user.first_name,
        last_name=user.last_name, language_code=user.language_code, is_bot=user.is_bot
    )
    ReferralSystem.get_or_create_user(uid)
    # لغة أولية من لغة تيليجرام للمستخدم الجديد
    if is_new and (user.language_code or '').startswith('en'):
        UserPrefs.set(uid, lang='en')

    if is_new:
        await notify_admins(
            context.bot,
            f"👤 مستخدم جديد\n@{user.username or '—'} | {user.first_name or '—'} | ID: {uid}",
            roles=('owner',))

    # معالجة الإحالة (للمستخدمين الجدد فقط)
    if is_new and context.args and context.args[0].startswith('ref_'):
        try:
            referrer_id = int(context.args[0][4:])
            if referrer_id != uid:
                ok, bonus = ReferralSystem.add_referral(referrer_id, uid)
                if ok:
                    try:
                        txt = (f"🎉 **إحالة ناجحة!**\n\n"
                               f"تمت إضافة {SystemSettings.get('referral_points', 10)} نقاط لحسابك.")
                        if bonus:
                            txt += f"\n\n{bonus}"
                        await context.bot.send_message(chat_id=referrer_id, text=txt, parse_mode="Markdown")
                    except Exception:
                        pass
        except (ValueError, IndexError):
            pass

    session = get_market_session(uid)
    local = session.get('local_time', '--:--')

    if is_admin(uid):
        role = ROLE_NAMES.get(AdminSystem.get_role(uid), '')
        welcome = (
            f"👑 **مرحباً {role}**\n\n"
            f"🕐 الجلسة: {session['session']}\n"
            f"📊 التقلب: {session['volatility']}\n"
            f"⏰ التوقيت: {session['utc_time']} (محلي {local})\n\n"
            f"اختر من القائمة:"
        )
        await update.message.reply_text(
            welcome, reply_markup=admin_main_keyboard(), parse_mode="Markdown"
        )
        return ADMIN_MAIN

    ok, name, details = SubscriptionSystem.check_subscription(uid)
    if ok:
        welcome = tr(uid, 'welcome_sub', plan=f"{plan_name((details or {}).get('plan'))} - {name}",
                     session=session['session'], vol=session['volatility'], local=local)
        await _safe_reply(update.message, welcome, reply_markup=main_keyboard(uid))
        return MAIN_MENU

    rem = Trials.remaining(uid)
    trial_line = tr(uid, 'trial_line', n=rem) if 0 < rem < 900 else ''
    welcome = tr(uid, 'welcome_locked', trial=trial_line, session=session['session'])
    await _safe_reply(update.message, welcome, reply_markup=locked_keyboard(uid))
    return MAIN_MENU


# ============================================
# Handler: القائمة الرئيسية
# ============================================
async def handle_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    uid = update.effective_user.id

    if not rate_limiter.is_allowed(uid):
        await update.message.reply_text(tr(uid, 'rate_limit'))
        return MAIN_MENU

    # ---- أزرار متاحة لغير المشترك ----
    if btn_is(text, 'activate'):
        await update.message.reply_text(
            "🔑 **تفعيل الاشتراك**\n\n"
            "أرسل كود التفعيل أو كود الهدية الآن:\n"
            "مثال: `OBEIDA-XXXX-XXXX` أو `GIFT-XXXXXX`\n\n"
            "أو /cancel للإلغاء",
            parse_mode="Markdown",
            reply_markup=ReplyKeyboardMarkup([[btn(uid, 'cancel')]], resize_keyboard=True)
        )
        return ACTIVATE_CODE_MODE

    if btn_is(text, 'account') or btn_is(text, 'account2'):
        await show_my_account(update, context)
        return MAIN_MENU

    if btn_is(text, 'support'):
        if not SystemSettings.get('support_enabled', 1):
            await update.message.reply_text("⚠️ الدعم معطل حالياً.")
            return MAIN_MENU
        await update.message.reply_text(
            "🆘 **الدعم الفني**\n\nأرسل رسالتك (أو /cancel للإلغاء):",
            reply_markup=ReplyKeyboardMarkup([[btn(uid, 'cancel')]], resize_keyboard=True),
            parse_mode="Markdown"
        )
        return SUPPORT_MODE

    if btn_is(text, 'channel'):
        ch = ChannelSettings.get('main')
        await update.message.reply_text(
            f"📢 القناة الرسمية:\n\n{ch}\n\n"
            f"🔗 https://t.me/{ch.replace('@', '') if ch.startswith('@') else ch}"
        )
        return MAIN_MENU

    if btn_is(text, 'admin') and is_admin(uid):
        return await start_admin(update, context)

    if btn_is(text, 'top'):
        await update.message.reply_text(build_leaderboard_text(uid))
        return MAIN_MENU

    if btn_is(text, 'prefs'):
        await send_prefs_menu(update.message, uid)
        return MAIN_MENU

    # ---- التحليل (مشترك أو تجربة مجانية) ----
    if btn_is(text, 'analyze') or btn_is(text, 'trial'):
        if can_use(uid, 'analysis') or SystemSettings.get('analysis_requires_subscription', 1) == 0:
            return await begin_analyze(update, context)
        await _safe_reply(update.message, tr(uid, 'subs_only'), reply_markup=locked_keyboard(uid))
        return MAIN_MENU

    if btn_is(text, 'home') or btn_is(text, 'cancel'):
        return await return_to_main(update, context)

    # ---- باقي الميزات للمشتركين فقط ----
    if not is_subscribed(uid):
        await _safe_reply(update.message, tr(uid, 'subs_only'), reply_markup=locked_keyboard(uid))
        return MAIN_MENU

    acc = get_access(uid)

    if btn_is(text, 'settings'):
        kb = [CANDLE_SPEEDS[i:i + 3] for i in range(0, len(CANDLE_SPEEDS), 3)]
        kb.append([btn(uid, 'home')])
        await update.message.reply_text(
            "⚙️ اختر سرعة الشموع:",
            reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
        )
        return SETTINGS_CANDLE

    if btn_is(text, 'chat'):
        if not can_use(uid, 'chat'):
            await update.message.reply_text(tr(uid, 'plan_locked', plan=plan_name(acc['plan'])))
            return MAIN_MENU
        await update.message.reply_text(
            "💬 **وضع الدردشة**\n\nأرسل سؤالك أو /stop للإيقاف:",
            reply_markup=ReplyKeyboardMarkup([[btn(uid, 'stop_chat')]], resize_keyboard=True),
            parse_mode="Markdown"
        )
        return CHAT_MODE

    if btn_is(text, 'recommend'):
        if not can_use(uid, 'recommend'):
            await update.message.reply_text(tr(uid, 'plan_locked', plan=plan_name(acc['plan'])))
            return MAIN_MENU
        symbols = get_online_symbols()
        kb = [[k] for k in symbols.keys()]
        kb.append([btn(uid, 'home')])
        await update.message.reply_text(
            "📈 **نظام التوصيات**\n\nاختر القسم:",
            reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True),
            parse_mode="Markdown"
        )
        return RECOMMENDATION_MODE

    return MAIN_MENU


# ============================================
# حسابي + إحصائياتي + المتصدرين + الاستبدال
# ============================================


async def return_to_main(update, context):
    uid = update.effective_user.id
    context.user_data.pop('analysis_symbol', None)
    if is_admin(uid):
        await update.message.reply_text("🏠 لوحة الأدمن:", reply_markup=admin_main_keyboard())
        return ADMIN_MAIN
    if is_subscribed(uid):
        await update.message.reply_text(tr(uid, 'home_msg'), reply_markup=main_keyboard(uid))
    else:
        await update.message.reply_text(tr(uid, 'home_msg'), reply_markup=locked_keyboard(uid))
    return MAIN_MENU


# ============================================
# Handler: تفاصيل الحساب (مع زر نسخ)
# ============================================
async def show_my_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = user.id

    ok, name, details = SubscriptionSystem.check_subscription(uid)
    stats = SubscriptionSystem.get_user_stats(uid)
    points_row = ReferralSystem.get_or_create_user(uid)
    points = points_row[0] if points_row else 0
    referrals = ReferralSystem.get_referral_count(uid)

    plan_line = ""
    usage_line = ""
    if ok and details:
        sub_status = f"✅ نشط - {name}"
        plan = details.get('plan', DEFAULT_PLAN)
        plan_line = f"\n• 🏷️ الباقة: {plan_name(plan)}"
        lim = daily_limit_for(plan)
        usage_line = f"\n• 📊 تحليلات اليوم: {DailyUsage.get(uid)}/{lim if lim > 0 else '∞'}"
        end_info = ""
        if details.get('end'):
            try:
                end = datetime.fromisoformat(details['end'])
                rem = end - datetime.now()
                if rem.days > 0:
                    end_info = f"\n• ⏳ متبقي: {rem.days} يوم {rem.seconds // 3600} ساعة"
                else:
                    end_info = f"\n• ⏳ متبقي: {rem.seconds // 3600} ساعة"
                end_info += f"\n• 📅 ينتهي: {end.strftime('%Y-%m-%d %H:%M')}"
            except Exception:
                pass
        else:
            end_info = "\n• ♾️ مدى الحياة"
    elif is_admin(uid):
        sub_status = f"👑 {ROLE_NAMES.get(AdminSystem.get_role(uid), '')}"
        end_info = ""
    else:
        sub_status = "❌ لا يوجد اشتراك"
        end_info = ""
        rem_trial = Trials.remaining(uid)
        if rem_trial > 0:
            end_info = f"\n• 🎁 تحليلات تجريبية متبقية: {rem_trial if rem_trial < 900 else '∞'}"

    copy_text = (
        f"👤 تفاصيل حسابي - Obeida Trading\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🆔 ID: {uid}\n"
        f"📛 الاسم: {user.first_name or '—'}\n"
        f"🔗 Username: @{user.username or '—'}\n"
        f"🌍 اللغة: {user.language_code or 'ar'}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"💎 الاشتراك: {sub_status}{plan_line}{end_info}{usage_line}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📊 إحصائيات الاستخدام:\n"
        f"• تحليلات: {stats.get('chart_analysis_3models', 0)}\n"
        f"• دردشات: {stats.get('chat', 0)}\n"
        f"• توصيات: {stats.get('recommendation', 0)}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⭐ نقاطك: {points}\n"
        f"👥 إحالات ناجحة: {referrals}\n"
    )

    display_text = (
        f"👤 **تفاصيل حسابك**\n\n"
        f"🆔 ID: `{uid}`\n"
        f"📛 الاسم: {user.first_name or '—'}\n"
        f"🔗 Username: @{user.username or '—'}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"💎 الاشتراك: {sub_status}{plan_line}{end_info}{usage_line}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📊 **إحصائياتك:**\n"
        f"• تحليلات: {stats.get('chart_analysis_3models', 0)}\n"
        f"• دردشات: {stats.get('chat', 0)}\n"
        f"• توصيات: {stats.get('recommendation', 0)}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⭐ نقاطك: **{points}**\n"
        f"👥 إحالات: **{referrals}**\n"
    )

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 نسخ التفاصيل", callback_data=f"copy_{uid}"),
         InlineKeyboardButton("📈 إحصائياتي", callback_data="mystats")],
        [InlineKeyboardButton("🎁 استبدال النقاط", callback_data="redeem_menu"),
         InlineKeyboardButton("🏆 المتصدرين", callback_data="top")],
    ])

    context.user_data[f'copy_text_{uid}'] = copy_text
    await _safe_reply(update.effective_message, display_text, reply_markup=kb)


# ============================================
# Handler: تفعيل الاشتراك بكود
# ============================================
async def handle_activate_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    uid = update.effective_user.id

    if text in HOME_OR_CANCEL:
        return await return_to_main(update, context)

    code = text.upper().strip()

    # ---- كود هدية ----
    if code.startswith("GIFT-"):
        ok, msg, data = PromoCodes.redeem(code, uid)
        if not ok:
            await update.message.reply_text(f"{msg}\n\nأعد المحاولة أو /cancel")
            return ACTIVATE_CODE_MODE
        reward = apply_reward(uid, data['kind'], data['value'])
        await update.message.reply_text(f"🎁 تم استخدام كود الهدية!\n{reward}",
                                        reply_markup=(main_keyboard(uid) if is_subscribed(uid) else locked_keyboard(uid)))
        await notify_admins(context.bot, f"🎁 كود هدية مستخدم: {code} بواسطة {uid}", roles=('owner',))
        return MAIN_MENU

    if not code.startswith("OBEIDA-"):
        await update.message.reply_text(
            "❌ صيغة الكود غير صحيحة.\n"
            "يجب أن يبدأ بـ `OBEIDA-` أو `GIFT-`\n\n"
            "أعد المحاولة أو /cancel",
            parse_mode="Markdown"
        )
        return ACTIVATE_CODE_MODE

    ok, msg, data = ActivationCodes.validate_and_use(code, uid)
    if not ok:
        await update.message.reply_text(f"{msg}\n\nأعد المحاولة أو /cancel")
        return ACTIVATE_CODE_MODE

    # التمديد فوق الاشتراك الحالي بدل استبداله
    sub_ok, sub_data = SubscriptionSystem.add_subscription(
        uid, data['sub_type'], added_by=ADMIN_ID,
        duration_seconds=data['duration'], plan=data['plan'], extend=True
    )

    if sub_ok:
        end_txt = sub_data['end'][:16] if sub_data.get('end') else 'مدى الحياة'
        await update.message.reply_text(
            f"🎉 **تم تفعيل اشتراكك بنجاح!**\n\n"
            f"💎 النوع: {sub_data['name']}\n"
            f"🏷️ الباقة: {plan_name(sub_data.get('plan'))}\n"
            f"📅 ينتهي: {end_txt}\n"
            f"✅ الكود: `{code}`\n\n"
            f"🚀 يمكنك الآن استخدام كل الميزات.",
            parse_mode="Markdown",
            reply_markup=main_keyboard(uid)
        )
        await notify_admins(
            context.bot,
            f"🎫 كود مُستخدم\n👤 @{update.effective_user.username or uid} ({uid})\n"
            f"🔑 {code}\n💎 {sub_data['name']} | {plan_name(sub_data.get('plan'))}",
            roles=('owner', 'admin'))
        return MAIN_MENU

    await update.message.reply_text("❌ خطأ في التفعيل. تواصل مع الأدمن.")
    return ACTIVATE_CODE_MODE


# ============================================
# تحليل الصورة (مع اختيار الأصل)
# ============================================


# ============================================
# Handler: إعدادات الشموع
# ============================================
async def handle_settings_candle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    uid = update.effective_user.id

    if text in HOME_OR_CANCEL:
        return await return_to_main(update, context)

    if text in CANDLE_SPEEDS:
        save_user_setting(uid, "candle", text)
        kb = [TRADE_TIMES[i:i+2] for i in range(0, len(TRADE_TIMES), 2)]
        kb.append(["🏠 القائمة الرئيسية"])
        await update.message.reply_text(
            f"✅ {text}\n\nاختر مدة الصفقة:",
            reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
        )
        return SETTINGS_TIME

    await update.message.reply_text("❌ اختر سرعة صحيحة")
    return SETTINGS_CANDLE


async def handle_settings_time(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    uid = update.effective_user.id

    if text in HOME_OR_CANCEL:
        return await return_to_main(update, context)

    if text in TRADE_TIMES:
        save_user_setting(uid, "trade_time", text)
        await update.message.reply_text(
            "✅ تم حفظ الإعدادات.\n\n📤 ارفع صورة الشارت للتحليل:",
            reply_markup=main_keyboard(uid)
        )
        return MAIN_MENU

    await update.message.reply_text("❌ اختر مدة صحيحة")
    return SETTINGS_TIME


# ============================================
# Handler: تحليل الصورة
# ============================================
async def handle_analyze_mode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    uid = update.effective_user.id

    if text in HOME_OR_CANCEL:
        return await return_to_main(update, context)

    symbols = get_online_symbols()

    if btn_is(text, 'skip'):
        context.user_data['analysis_symbol'] = 'CHART'
        await update.message.reply_text(tr(uid, 'send_chart', symbol='CHART'), reply_markup=back_keyboard(uid))
        return ANALYZE_MODE

    if text == "🔙 العودة للقائمة":
        await update.message.reply_text("🔎 اختر القسم:", reply_markup=_asset_keyboard(uid, symbols))
        return ANALYZE_MODE

    if text in symbols:
        await update.message.reply_text(f"📍 {text}\nاختر الأصل:",
                                        reply_markup=_asset_keyboard(uid, symbols, text))
        return ANALYZE_MODE

    for lst in symbols.values():
        if text in lst:
            context.user_data['analysis_symbol'] = text
            await update.message.reply_text(tr(uid, 'send_chart', symbol=text), reply_markup=back_keyboard(uid))
            return ANALYZE_MODE

    await update.message.reply_text("📤 أرسل صورة الشارت.")
    return ANALYZE_MODE


async def handle_image_analysis(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id

    if not (can_use(uid, 'analysis') or SystemSettings.get('analysis_requires_subscription', 1) == 0):
        await _safe_reply(update.message, tr(uid, 'subs_only'), reply_markup=locked_keyboard(uid))
        return MAIN_MENU

    if not rate_limiter.is_allowed(uid):
        await update.message.reply_text(tr(uid, 'rate_limit'))
        return ANALYZE_MODE

    candle, trade_time, _, _ = get_user_setting(uid)
    symbol = context.user_data.get('analysis_symbol') or 'CHART'

    photo = await update.message.photo[-1].get_file()
    ts = int(time.time())
    path = os.path.join(IMAGE_CACHE_DIR, f"img_{uid}_{ts}.jpg")
    await photo.download_to_drive(path)

    try:
        await analyze_chart_image(
            update, context, path,
            candle=candle, trade_time=trade_time,
            symbol=symbol, candles_count=100
        )
    finally:
        safe_remove(path)

    await update.message.reply_text(
        "🔽 أرسل صورة أخرى لنفس الأصل، أو اختر أصلاً جديداً بإرسال اسمه، أو /stop للخروج",
        reply_markup=ReplyKeyboardMarkup([[btn(uid, 'skip')], [btn(uid, 'home')]], resize_keyboard=True)
    )
    return ANALYZE_MODE


# ============================================
# الدردشة
# ============================================


# ============================================
# Handler: الدردشة
# ============================================
async def handle_chat_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    uid = update.effective_user.id

    if text in HOME_TEXTS or btn_is(text, 'stop_chat'):
        return await return_to_main(update, context)

    if not can_use(uid, 'chat'):
        await update.message.reply_text("⚠️ الدردشة غير متاحة في باقتك الحالية.")
        return MAIN_MENU

    if not rate_limiter.is_allowed(uid):
        await update.message.reply_text(tr(uid, 'rate_limit'))
        return CHAT_MODE

    wait = await update.message.reply_text("🤔 أفكر...")

    try:
        headers = {"Authorization": f"Bearer {MISTRAL_KEY}", "Content-Type": "application/json"}
        sys_prompt = "أنت Obeida Trading مساعد ذكي شامل. أجب بالعربية بوضوح وتنظيم."
        if get_lang(uid) == 'en':
            sys_prompt = "You are Obeida Trading, a smart general assistant. Answer in English, clearly and well-organized."
        payload = {
            "model": MODEL_CHAT,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": text}
            ],
            "max_tokens": 2000, "temperature": 0.15
        }
        loop = asyncio.get_running_loop()
        r = await loop.run_in_executor(
            None,
            lambda: requests.post(MISTRAL_URL, headers=headers, json=payload, timeout=60)
        )
        if r.status_code == 200:
            result = (r.json().get('choices') or [{}])[0].get('message', {}).get('content') or ''
            if not result.strip():
                await wait.edit_text("❌ رد فارغ، أعد المحاولة.")
                return CHAT_MODE
            for i in range(0, len(result), 4000):
                chunk = result[i:i + 4000]
                if i == 0:
                    await wait.edit_text(chunk)
                else:
                    await update.message.reply_text(chunk)
            SubscriptionSystem.increment_usage(uid, 'chat')
            ReferralSystem.add_points(uid, SystemSettings.get('chat_points', 1), 'chat')
        else:
            await wait.edit_text(f"❌ خطأ: {r.status_code}")
    except Exception as e:
        record_error(f"chat: {e}")
        await wait.edit_text(f"❌ {e}")

    return CHAT_MODE


# ============================================
# التوصيات (مع سحب فريمين تلقائياً)
# ============================================


# ============================================
# Handler: التوصية
# ============================================
async def handle_recommendation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    uid = update.effective_user.id

    if text in HOME_OR_CANCEL:
        return await return_to_main(update, context)

    if text == "🔙 العودة للقائمة":
        symbols = get_online_symbols()
        kb = [[k] for k in symbols.keys()]
        kb.append([btn(uid, 'home')])
        await update.message.reply_text(
            "📈 اختر القسم:",
            reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
        )
        return RECOMMENDATION_MODE

    if not can_use(uid, 'recommend'):
        await update.message.reply_text("⚠️ التوصيات غير متاحة في باقتك الحالية.")
        return MAIN_MENU

    symbols = get_online_symbols()

    if text in symbols:
        kb = [[a] for a in symbols[text]]
        kb.append(["🔙 العودة للقائمة", btn(uid, 'home')])
        await update.message.reply_text(
            f"📍 {text}\nاختر الأصل:",
            reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
        )
        return CATEGORY_SELECTION

    symbol = None
    for lst in symbols.values():
        if text in lst:
            symbol = text
            break

    if symbol:
        if not rate_limiter.is_allowed(uid):
            await update.message.reply_text(tr(uid, 'rate_limit'))
            return RECOMMENDATION_MODE

        wait = await update.message.reply_text(f"📸 سحب شارت {symbol}...")
        candle, trade_time, _, _ = get_user_setting(uid)
        loop = asyncio.get_running_loop()
        chart = await loop.run_in_executor(None, download_chart, symbol, candle)

        chart_files = []
        if chart and os.path.exists(chart):
            chart_files.append(chart)
            items = [(chart, candle)]
            # فريم أعلى تلقائياً (للباقات التي تتيح التحليل متعدد الفريمات)
            higher = HIGHER_TF.get(candle)
            if higher and SystemSettings.get('mtf_enabled', 1) and can_use(uid, 'mtf'):
                await wait.edit_text(f"📸 سحب فريم {higher} للسياق الأعلى...")
                chart2 = await loop.run_in_executor(None, download_chart, symbol, higher)
                if chart2 and os.path.exists(chart2):
                    chart_files.append(chart2)
                    items.append((chart2, higher))
            try:
                with open(chart, 'rb') as f:
                    await update.message.reply_photo(
                        photo=f, caption=f"📈 {symbol} ({' + '.join(l for _, l in items)})")
                await wait.edit_text("🧠 التحليل الثلاثي...")
                await analyze_charts(update, context, items, candle, trade_time, symbol,
                                     candles_count=100, send_wait=False)
            finally:
                for f_ in chart_files:
                    safe_remove(f_)
        else:
            await wait.edit_text("❌ فشل سحب الشارت. حاول مرة أخرى.")

        SubscriptionSystem.increment_usage(uid, 'recommendation')

        kb = [[k] for k in symbols.keys()]
        kb.append([btn(uid, 'home')])
        await update.message.reply_text(
            "🔽 اختر قسم آخر:",
            reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
        )
        return RECOMMENDATION_MODE

    await update.message.reply_text("❌ خيار غير معروف.")
    return RECOMMENDATION_MODE


# ============================================
# Handler: الدعم
# ============================================
async def handle_support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    uid = update.effective_user.id
    user = update.effective_user

    if text in HOME_OR_CANCEL:
        return await return_to_main(update, context)

    tid = SupportSystem.create_ticket(
        uid, user.username or str(uid), "دعم", text
    )

    try:
        await context.bot.send_message(
            chat_id=ADMIN_ID,
            text=(f"🆘 دعم #{tid}\n\n"
                  f"👤 @{user.username or uid} | ID: {uid}\n"
                  f"💬 {text}\n\n"
                  f"للرد: /reply {tid} ردك")
        )
    except Exception as e:
        print(f"⚠️ إشعار: {e}")

    await update.message.reply_text(f"✅ تم إرسال رسالتك (#{tid}).")
    return await return_to_main(update, context)


# ============================================
# Callback: نسخ التفاصيل
# ============================================
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    uid = update.effective_user.id

    if data.startswith("copy_"):
        target = data[5:]
        copy_text = context.user_data.get(f'copy_text_{target}', '')
        if copy_text:
            await query.message.reply_text(
                f"📋 **انسخ النص التالي:**\n\n`{copy_text}`",
                parse_mode="Markdown"
            )
        else:
            await query.message.reply_text("⚠️ النص غير متوفر.")

    elif data.startswith("admin_"):
        # تُعالج في main_callback
        pass


# ============================================
# أوامر مساعدة
# ============================================
async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    return await return_to_main(update, context)


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop('awaiting', None)
    return await return_to_main(update, context)


async def activate_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🔑 **تفعيل الاشتراك**\n\n"
        "أرسل كود التفعيل الآن:\n"
        "مثال: `OBEIDA-XXXX-XXXX`\n\n"
        "أو /cancel للإلغاء",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardMarkup([["❌ إلغاء"]], resize_keyboard=True)
    )
    return ACTIVATE_CODE_MODE


async def my_account_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await show_my_account(update, context)
    return MAIN_MENU


async def referral_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    bot_username = context.bot.username
    link = ReferralSystem.get_referral_link(bot_username, uid)
    count = ReferralSystem.get_referral_count(uid)
    points_row = ReferralSystem.get_or_create_user(uid)
    points = points_row[0] if points_row else 0
    rp = SystemSettings.get('referral_points', 10)

    milestones = []
    for n, (kind, val) in sorted(REFERRAL_MILESTONES.items()):
        reward = f"{val} نقطة" if kind == 'points' else f"{val} يوم اشتراك"
        mark = "✅" if count >= n else "🔸"
        milestones.append(f"{mark} {n} إحالات → {reward}")

    await update.message.reply_text(
        f"👥 نظام الإحالة\n\n"
        f"⭐ نقاطك: {points}\n"
        f"👥 إحالاتك: {count}\n"
        f"🎁 مكافأة كل إحالة: {rp} نقطة\n\n"
        f"🏅 المكافآت المتدرجة:\n" + "\n".join(milestones) + "\n\n"
        f"🔗 رابطك:\n{link}\n\n"
        f"شارك الرابط واربح نقاطاً! استبدلها باشتراك عبر /redeem"
    )


def _local_time_for(uid):
    try:
        return datetime.now(pytz.timezone(get_user_timezone(uid))).strftime('%H:%M')
    except Exception:
        return '--:--'


def _asset_keyboard(uid, symbols, category=None):
    if category is None:
        rows = [[k] for k in symbols.keys()]
        rows.append([btn(uid, 'skip')])
    else:
        assets = symbols[category]
        rows = [assets[i:i + 2] for i in range(0, len(assets), 2)]
        rows.append(["🔙 العودة للقائمة", btn(uid, 'skip')])
    rows.append([btn(uid, 'home')])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


async def begin_analyze(update, context):
    uid = update.effective_user.id
    context.user_data.pop('analysis_symbol', None)
    candle, trade_time, _, _ = get_user_setting(uid)
    await _safe_reply(
        update.message,
        tr(uid, 'pick_asset', candle=candle, trade_time=trade_time),
        reply_markup=_asset_keyboard(uid, get_online_symbols())
    )
    return ANALYZE_MODE


def build_my_stats_text(uid):
    s = SignalLog.user_stats(uid)
    wr = f"{s['win_rate']}%" if s['win_rate'] is not None else "—"
    return (
        "📈 إحصائياتك\n━━━━━━━━━━━━━━━━━━\n"
        f"• إجمالي الإشارات: {s['total']}\n"
        f"• ✅ رابحة: {s['win']} | ❌ خاسرة: {s['loss']} | ➖ تعادل: {s['draw']}\n"
        f"• 🎯 نسبة النجاح الفعلية: {wr}\n\n"
        "سجّل نتيجة كل إشارة بالأزرار أسفل التحليل ليكتمل تقييمك الحقيقي."
    )


def build_leaderboard_text(uid):
    rows = ReferralSystem.leaderboard(10)
    if not rows:
        return "🏆 لا توجد بيانات متصدرين بعد."
    medals = ["🥇", "🥈", "🥉"] + ["🔹"] * 7
    lines = ["🏆 لوحة المتصدرين (حسب النقاط)", "━━━━━━━━━━━━━━━━━━"]
    for i, (u, name, pts, refs) in enumerate(rows):
        me = " ← أنت" if u == uid else ""
        lines.append(f"{medals[i]} {name} — ⭐ {pts} | 👥 {refs}{me}")
    return "\n".join(lines)


def redeem_keyboard():
    c_day = SystemSettings.get('redeem_day_points', 50)
    c_week = SystemSettings.get('redeem_week_points', 300)
    c_month = SystemSettings.get('redeem_month_points', 1000)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"يوم = {c_day} نقطة", callback_data="redeem_day")],
        [InlineKeyboardButton(f"أسبوع = {c_week} نقطة", callback_data="redeem_week")],
        [InlineKeyboardButton(f"شهر = {c_month} نقطة", callback_data="redeem_month")],
    ])


# ============================================
# التفضيلات (وضع الحذر / اللغة / المنطقة الزمنية / رأس المال)
# ============================================


def prefs_text(uid):
    p = UserPrefs.get(uid)
    tz = get_user_timezone(uid)
    cap = f"{p['capital']:,.2f}" if p['capital'] > 0 else "غير محدد"
    return (
        "🎛️ **تفضيلاتي**\n━━━━━━━━━━━━━━━━━━\n"
        f"🛡️ وضع الحذر: {'مفعّل ✅' if p['cautious'] else 'متوقف ❌'}\n"
        f"🌐 اللغة: {'العربية' if p['lang'] == 'ar' else 'English'}\n"
        f"🕐 المنطقة الزمنية: {tz}\n"
        f"💼 رأس المال: {cap} | المخاطرة: {p['risk_pct']}%\n\n"
        "لتعديل رأس المال والمخاطرة:\n"
        "`/capital 1000`  و  `/risk 1.5`\n"
        "حاسبة سريعة: `/calc <دخول> <وقف>`"
    )


def prefs_keyboard(uid):
    p = UserPrefs.get(uid)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"🛡️ وضع الحذر: {'ON' if p['cautious'] else 'OFF'}", callback_data="pref_cautious")],
        [InlineKeyboardButton(f"🌐 اللغة: {'AR' if p['lang'] == 'ar' else 'EN'} ← تبديل", callback_data="pref_lang")],
        [InlineKeyboardButton("🕐 المنطقة الزمنية", callback_data="pref_tzmenu")],
    ])


async def send_prefs_menu(message, uid):
    await _safe_reply(message, prefs_text(uid), reply_markup=prefs_keyboard(uid))


async def prefs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await send_prefs_menu(update.message, update.effective_user.id)


async def capital_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    try:
        val = float(context.args[0].replace(',', ''))
        if val < 0 or val > 1e9:
            raise ValueError
        UserPrefs.set(uid, capital=val)
        await update.message.reply_text(f"✅ رأس المال: {val:,.2f}")
    except (IndexError, ValueError):
        await update.message.reply_text("الاستخدام: /capital 1000")


async def risk_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    try:
        val = float(context.args[0])
        if not 0 < val <= 100:
            raise ValueError
        UserPrefs.set(uid, risk_pct=val)
        await update.message.reply_text(f"✅ نسبة المخاطرة لكل صفقة: {val}%")
    except (IndexError, ValueError):
        await update.message.reply_text("الاستخدام: /risk 1.5  (بين 0 و 100)")


async def calc_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/calc <entry> <sl> [capital] [risk%]"""
    uid = update.effective_user.id
    prefs = UserPrefs.get(uid)
    try:
        entry = float(context.args[0])
        sl = float(context.args[1])
        capital = float(context.args[2]) if len(context.args) > 2 else prefs['capital']
        risk_pct = float(context.args[3]) if len(context.args) > 3 else prefs['risk_pct']
        dist = abs(entry - sl)
        if dist <= 0 or capital <= 0 or risk_pct <= 0:
            raise ValueError
    except (IndexError, ValueError):
        await update.message.reply_text(
            "الاستخدام: /calc <دخول> <وقف> [رأس_المال] [مخاطرة%]\n"
            "مثال: /calc 1.0875 1.0860 1000 1\n"
            "(ضبط رأس المال والمخاطرة مسبقاً بـ /capital و /risk)")
        return
    risk_amount = capital * risk_pct / 100
    units = risk_amount / dist
    await update.message.reply_text(
        "🧮 حاسبة حجم الصفقة\n━━━━━━━━━━━━━━━━━━\n"
        f"• رأس المال: {capital:,.2f}\n• المخاطرة: {risk_pct}% = {risk_amount:,.2f}\n"
        f"• مسافة الوقف: {_fmt_price(dist)}\n• الحجم التقريبي: {units:,.2f} وحدة\n\n"
        "⚠️ الحجم تقريبي بوحدات الأصل ويختلف حسب قيمة النقطة عند وسيطك.")


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(build_my_stats_text(update.effective_user.id))


async def top_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(build_leaderboard_text(update.effective_user.id))


async def redeem_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    pts = (ReferralSystem.get_or_create_user(uid) or (0, 0))[0]
    await update.message.reply_text(f"🎁 استبدال النقاط\n⭐ رصيدك: {pts}\n\nاختر المدة:",
                                    reply_markup=redeem_keyboard())


# ============================================
# Callbacks المستخدم (إشارات / تفضيلات / استبدال)
# ============================================


async def user_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    """يعالج أزرار المستخدمين. يرجع True إذا كان الزر من اختصاصه"""
    query = update.callback_query
    uid = update.effective_user.id

    if data.startswith("copy_"):
        await query.answer()
        copy_text = context.user_data.get(f'copy_text_{data[5:]}', '')
        if copy_text:
            await query.message.reply_text(f"📋 النص للنسخ:\n\n{copy_text}")
        else:
            await query.message.reply_text("⚠️ النص غير متوفر.")
        return True

    if data == "mystats":
        await query.answer()
        await query.message.reply_text(build_my_stats_text(uid))
        return True

    if data == "top":
        await query.answer()
        await query.message.reply_text(build_leaderboard_text(uid))
        return True

    if data == "redeem_menu":
        await query.answer()
        pts = (ReferralSystem.get_or_create_user(uid) or (0, 0))[0]
        await query.message.reply_text(f"🎁 استبدال النقاط\n⭐ رصيدك: {pts}\n\nاختر المدة:",
                                       reply_markup=redeem_keyboard())
        return True

    if data.startswith("redeem_"):
        ok, msg = redeem_points(uid, data.split('_', 1)[1])
        await query.answer()
        await query.message.reply_text(msg)
        if ok:
            audit(uid, "points_redeem", data)
        return True

    # ---- التفضيلات ----
    if data.startswith("pref_"):
        await query.answer()
        action = data[5:]
        if action == "cautious":
            p = UserPrefs.get(uid)
            UserPrefs.set(uid, cautious=0 if p['cautious'] else 1)
        elif action == "lang":
            p = UserPrefs.get(uid)
            new = 'en' if p['lang'] == 'ar' else 'ar'
            UserPrefs.set(uid, lang=new)
            await query.message.reply_text(tr(uid, 'lang_set'), reply_markup=(
                main_keyboard(uid) if is_subscribed(uid) else locked_keyboard(uid)))
        elif action == "tzmenu":
            rows, row = [], []
            for i, (label, tz) in enumerate(TIMEZONES):
                row.append(InlineKeyboardButton(label, callback_data=f"pref_tz_{i}"))
                if len(row) == 2:
                    rows.append(row)
                    row = []
            if row:
                rows.append(row)
            rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="pref_back")])
            await query.message.reply_text("🕐 اختر منطقتك الزمنية:", reply_markup=InlineKeyboardMarkup(rows))
            return True
        elif action.startswith("tz_"):
            idx = int(action[3:])
            if 0 <= idx < len(TIMEZONES):
                save_user_setting(uid, "country_timezone", TIMEZONES[idx][1])
                await query.message.reply_text(f"✅ المنطقة الزمنية: {TIMEZONES[idx][0]} ({TIMEZONES[idx][1]})")
            return True
        # تحديث لوحة التفضيلات
        try:
            await query.message.edit_text(prefs_text(uid), parse_mode="Markdown",
                                          reply_markup=prefs_keyboard(uid))
        except Exception:
            await send_prefs_menu(query.message, uid)
        return True

    # ---- الإشارات ----
    if data.startswith("sig_"):
        _, outcome, sid = data.split('_')
        ok = SignalLog.set_outcome(int(sid), uid, outcome)
        await query.answer("✅ تم تسجيل النتيجة" if ok else "⚠️ لا يمكنك تعديل هذه الإشارة", show_alert=not ok)
        if ok:
            labels = {'win': 'ربحت ✅', 'loss': 'خسرت ❌', 'draw': 'تعادل ➖'}
            try:
                await query.message.edit_reply_markup(reply_markup=signal_keyboard(int(sid), 'HOLD', True))
            except Exception:
                pass
            await query.message.reply_text(f"📝 سُجّلت نتيجة الإشارة #{sid}: {labels.get(outcome, outcome)}")
        return True

    if data.startswith("models_"):
        sig = SignalLog.get(int(data.split('_')[1]))
        if not sig or (sig['user_id'] != uid and not is_admin(uid)):
            await query.answer("⚠️ غير متاح", show_alert=True)
            return True
        await query.answer()
        await query.message.reply_text(models_detail_text(sig))
        return True

    if data.startswith("card_"):
        sig = SignalLog.get(int(data.split('_')[1]))
        if not sig or (sig['user_id'] != uid and not is_admin(uid)):
            await query.answer("⚠️ غير متاح", show_alert=True)
            return True
        if not can_use(uid, 'card'):
            await query.answer("🔒 بطاقة الإشارة متاحة في باقة Pro وVIP", show_alert=True)
            return True
        await query.answer()
        try:
            await query.message.reply_photo(photo=make_signal_card(sig),
                                            caption=f"🖼️ إشارة #{sig['id']} - {sig['symbol']}")
        except Exception as e:
            record_error(f"card: {e}")
            await query.message.reply_text("❌ تعذر إنشاء البطاقة.")
        return True

    if data.startswith("reanalyze_"):
        sig = SignalLog.get(int(data.split('_')[1]))
        if not sig or (sig['user_id'] != uid and not is_admin(uid)):
            await query.answer("⚠️ غير متاح", show_alert=True)
            return True
        paths = [p for p in sig['images'] if os.path.exists(p)]
        if not paths:
            await query.answer("⌛ انتهت صلاحية الصورة (تُحفظ لساعات قليلة). أرسل الصورة مجدداً.", show_alert=True)
            return True
        if not rate_limiter.is_allowed(uid):
            await query.answer(tr(uid, 'rate_limit'), show_alert=True)
            return True
        await query.answer("🔄 جاري إعادة التحليل...")
        items = []
        for i, p in enumerate(paths):
            label = sig['candle'] if i == 0 else (HIGHER_TF.get(sig['candle']) or f"TF{i + 1}")
            items.append((p, label))
        await analyze_charts(update, context, items, sig['candle'], sig['trade_time'],
                             sig['symbol'], candles_count=100, send_wait=True, bypass_cache=True)
        return True

    return False


# ============================================
# بوابة الصيانة والحظر + معالج الأخطاء
# ============================================


async def gate_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or is_admin(user.id):
        return
    msg = None
    if SystemSettings.get('maintenance', 0):
        msg = str(SystemSettings.get('maintenance_message') or "🛠️ البوت تحت الصيانة حالياً.")
    elif SubscriptionSystem.is_blocked(user.id):
        msg = "🚫 حسابك محظور. تواصل مع الإدارة."
    if msg:
        try:
            if update.callback_query:
                await update.callback_query.answer(msg[:180], show_alert=True)
            elif update.effective_message:
                await update.effective_message.reply_text(msg)
        except Exception:
            pass
        raise ApplicationHandlerStop


async def error_handler(update, context: ContextTypes.DEFAULT_TYPE):
    err = context.error
    name = type(err).__name__
    record_error(f"{name}: {err}")
    traceback.print_exception(type(err), err, err.__traceback__)
    await notify_admins(context.bot, f"⚠️ خطأ في البوت\n{name}: {str(err)[:200]}",
                        key=f"err_{name}", throttle=900, roles=('owner',))


# ============================================
# تفعيل الاشتراك (أكواد تفعيل + أكواد هدايا)
# ============================================


# ============================================
# لوحة الأدمن من تيليجرام
# ============================================

async def start_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """دخول لوحة الأدمن"""
    if not is_admin(update.effective_user.id):
        await update.effective_message.reply_text("⚠️ ليس لديك صلاحية.")
        return MAIN_MENU

    await update.effective_message.reply_text(
        "👑 **لوحة الأدمن**\n\nاختر القسم:",
        reply_markup=admin_main_keyboard(),
        parse_mode="Markdown"
    )
    return ADMIN_MAIN


# ============================================
# الإحصائيات
# ============================================
# ============================================
# المستخدمين
# ============================================
# ============================================
# أكواد التفعيل
# ============================================
# ============================================
# الإعدادات
# ============================================
async def admin_set_free(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تعديل التحليلات المجانية"""
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        return

    options = [
        (0, "🔒 قفل صارم (0)"),
        (1, "1️⃣ تحليل واحد"),
        (2, "2️⃣ تحليلان"),
        (3, "3️⃣ ثلاثة"),
        (-1, "♾️ غير محدود"),
    ]

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=f"admin_free_set_{val}")]
        for val, label in options
    ] + [[InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_settings")]])

    await query.message.reply_text(
        "🎁 **التحليلات المجانية**\n\nاختر:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


async def admin_free_set(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        return

    val = int(query.data.split('_')[-1])
    SystemSettings.set('free_analyses_limit', val, updated_by=ADMIN_ID)

    await query.message.reply_text(f"✅ تم التعيين: {val}")


async def admin_toggle_autopost(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        return

    current = SystemSettings.get('channel_auto_post', 1)
    SystemSettings.set('channel_auto_post', 0 if current else 1, updated_by=ADMIN_ID)

    await query.message.reply_text(f"✅ النشر التلقائي: {'مفعل' if not current else 'معطل'}")


async def admin_toggle_support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        return

    current = SystemSettings.get('support_enabled', 1)
    SystemSettings.set('support_enabled', 0 if current else 1, updated_by=ADMIN_ID)

    await query.message.reply_text(f"✅ الدعم: {'مفعل' if not current else 'معطل'}")


# ============================================
# القنوات
# ============================================
async def admin_ch_set(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """بدء تعديل قناة معينة"""
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        return

    ch_type = query.data.replace("admin_ch_set_", "")
    context.user_data['editing_channel'] = ch_type
    context.user_data['awaiting'] = 'channel'

    await query.message.reply_text(
        f"📢 **تعديل القناة: {ch_type}**\n\n"
        f"أرسل الرابط أو المعرف الجديد:\n"
        f"مثال: `@NewChannel` أو `-100123456789`\n\n"
        f"أو /cancel للإلغاء",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardMarkup([["❌ إلغاء"]], resize_keyboard=True)
    )
    return ADMIN_CHANNELS


async def admin_ch_receive(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """استقبال القناة الجديدة والتحقق منها"""
    if not is_admin(update.effective_user.id):
        return ADMIN_MAIN

    text = update.message.text.strip()

    if text in ("❌ إلغاء", "/cancel"):
        await update.message.reply_text("تم الإلغاء.", reply_markup=admin_main_keyboard())
        return ADMIN_MAIN

    ch_type = context.user_data.get('editing_channel', 'main')

    # تحقق من الصلاحية
    try:
        chat = await context.bot.get_chat(text)
        # حاول إرسال رسالة اختبار
        test = await context.bot.send_message(
            chat_id=chat.id,
            text="✅ تم ربط القناة بنجاح!"
        )
        await test.delete()

        ChannelSettings.set(ch_type, text)
        await update.message.reply_text(
            f"✅ تم التحديث والتحقق\n\n"
            f"📢 القناة: {chat.title}\n"
            f"🆔 ID: {chat.id}\n"
            f"🔗 النوع: {ch_type}",
            reply_markup=admin_main_keyboard()
        )
    except Exception as e:
        await update.message.reply_text(
            f"❌ فشل التحديث\n\n"
            f"السبب: {str(e)[:200]}\n\n"
            f"تأكد من:\n"
            f"• البوت Admin في القناة\n"
            f"• الرابط صحيح",
            reply_markup=admin_main_keyboard()
        )

    return ADMIN_MAIN


# ============================================
# الإذاعة
# ============================================
# ============================================
# التذاكر
# ============================================
async def admin_ticket_view(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        return

    tid = int(query.data.split('_')[-1])

    with db_conn() as c:
        cur = c.cursor()
        cur.execute('''
            SELECT user_id, username, subject, created_at, status, admin_reply
            FROM support_tickets WHERE id = ?
        ''', (tid,))
        t = cur.fetchone()

    if not t:
        await query.message.reply_text("❌ التذكرة غير موجودة.")
        return

    uid, uname, subj, created, status, reply = t

    text = (
        f"🆘 **تذكرة #{tid}**\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 @{uname or uid} (`{uid}`)\n"
        f"📅 {created}\n"
        f"📌 {status}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"💬 {subj}\n"
    )
    if reply:
        text += f"━━━━━━━━━━━━━━━━━━\n✅ ردك: {reply}\n"

    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 رد", callback_data=f"admin_reply_{tid}")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_tickets")],
    ])

    await _safe_reply(query.message, text, reply_markup=kb)


async def admin_reply_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """`/reply <tid> <message>`"""
    if not is_admin(update.effective_user.id):
        return

    args = context.args
    if len(args) < 2:
        await update.message.reply_text("الاستخدام: `/reply <tid> <الرد>`", parse_mode="Markdown")
        return

    try:
        tid = int(args[0])
        reply = " ".join(args[1:])
    except ValueError:
        await update.message.reply_text("❌ tid غير صالح")
        return

    uid = SupportSystem.add_reply(tid, reply)
    if uid:
        try:
            await context.bot.send_message(
                chat_id=uid,
                text=f"📬 رد الإدارة (#{tid})\n\n{reply}"
            )
            await update.message.reply_text("✅ تم الإرسال")
        except Exception as e:
            await update.message.reply_text(f"⚠️ {e}")
    else:
        await update.message.reply_text("❌ التذكرة غير موجودة")


# ============================================
# Callback موحد لكل الأزرار
# ============================================
# ============================================
# أوامر إضافية للأدمن
# ============================================
async def set_conf_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("الاستخدام: `/set_conf 85`", parse_mode="Markdown")
        return
    try:
        val = int(context.args[0])
        if 0 <= val <= 100:
            SystemSettings.set('channel_min_confidence', val, updated_by=ADMIN_ID)
            await update.message.reply_text(f"✅ حد الثقة: {val}%")
        else:
            await update.message.reply_text("❌ يجب بين 0-100")
    except ValueError:
        await update.message.reply_text("❌ رقم غير صالح")


# ============================================
# المهام الدورية (Background Jobs)
# ============================================


def admin_main_keyboard():
    return ReplyKeyboardMarkup([
        ["📊 الإحصائيات", "👥 المستخدمين"],
        ["🔎 بحث مستخدم", "🎫 أكواد التفعيل"],
        ["⚙️ الإعدادات", "📢 القنوات"],
        ["📨 إذاعة", "🆘 التذاكر"],
        ["📥 تصدير", "📜 السجل"],
        ["🩺 الصحة", "🛠️ الصيانة"],
        ["👮 الأدمن", "📝 القوالب"],
        ["👤 وضع المستخدم", "🏠 القائمة الرئيسية"],
    ], resize_keyboard=True)


async def deny_perm(update: Update, text="⛔ ليس لديك صلاحية لهذا الإجراء."):
    q = update.callback_query
    if q:
        await q.answer(text, show_alert=True)
    else:
        await update.effective_message.reply_text(text)


async def _handle_admin_awaiting(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالجة المدخلات المعلّقة للأدمن. يرجع True إن عولجت الرسالة"""
    awaiting = context.user_data.get('awaiting')
    if not awaiting:
        return False

    admin_id = update.effective_user.id
    text = (update.message.text or '').strip()
    kb = admin_main_keyboard()

    def clear():
        context.user_data.pop('awaiting', None)
        return context.user_data.pop('awaiting_target', None)

    if text in CANCEL_TEXTS or text == "/cancel":
        clear()
        await update.message.reply_text("تم الإلغاء.", reply_markup=kb)
        return True

    if awaiting == 'channel':
        clear()
        await admin_ch_receive(update, context)
        return True

    if awaiting == 'ticket_reply':
        tid = clear()
        uid = SupportSystem.add_reply(tid, text)
        if uid:
            try:
                await context.bot.send_message(chat_id=uid, text=f"📬 رد الإدارة (#{tid})\n\n{text}")
                audit(admin_id, "ticket_reply", f"#{tid}")
                await update.message.reply_text("✅ تم إرسال الرد.", reply_markup=kb)
            except Exception as e:
                await update.message.reply_text(f"⚠️ {e}", reply_markup=kb)
        else:
            await update.message.reply_text("❌ التذكرة غير موجودة.", reply_markup=kb)
        return True

    if awaiting == 'msg_user':
        target = clear()
        try:
            await context.bot.send_message(chat_id=target, text=f"📩 رسالة من الإدارة:\n\n{text}")
            audit(admin_id, "msg_user", str(target))
            await update.message.reply_text("✅ تم الإرسال.", reply_markup=kb)
        except Exception as e:
            await update.message.reply_text(f"⚠️ تعذر الإرسال: {e}", reply_markup=kb)
        return True

    if awaiting == 'search_user':
        clear()
        rows = SubscriptionSystem.search_users(text)
        if not rows:
            await update.message.reply_text("❌ لا نتائج.", reply_markup=kb)
            return True
        lines, buttons = ["🔎 نتائج البحث:"], []
        for u in rows:
            uid, uname, fname, _c, _l, blocked, sub_name, _e = u
            lines.append(f"{'🚫' if blocked else '✅'} {uid} @{uname or '—'} {fname or ''} | {sub_name or 'بدون'}")
            buttons.append([InlineKeyboardButton(f"{uname or fname or uid} ({uid})", callback_data=f"admin_user_{uid}")])
        await update.message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))
        return True

    if awaiting == 'points':
        target = clear()
        try:
            delta = int(text)
        except ValueError:
            await update.message.reply_text("❌ أرسل رقماً صحيحاً (مثال: 50 أو -20).", reply_markup=kb)
            return True
        bal = ReferralSystem.adjust_points(target, delta, f"admin {admin_id}")
        audit(admin_id, "points", f"{target}: {delta:+d} → {bal}")
        await update.message.reply_text(f"✅ الرصيد الجديد للمستخدم {target}: {bal}", reply_markup=kb)
        try:
            await context.bot.send_message(chat_id=target, text=f"⭐ تم تعديل نقاطك ({delta:+d}). رصيدك الآن: {bal}")
        except Exception:
            pass
        return True

    if awaiting == 'setting_value':
        key = clear()
        meta = SETTING_INDEX.get(key)
        if not meta:
            await update.message.reply_text("❌ إعداد غير معروف.", reply_markup=kb)
            return True
        _, label, typ, lo, hi = meta
        if typ == 'int':
            try:
                val = int(text)
                if not lo <= val <= hi:
                    raise ValueError
            except ValueError:
                await update.message.reply_text(f"❌ أرسل رقماً بين {lo} و {hi}.", reply_markup=kb)
                return True
        else:
            val = text[:300]
        SystemSettings.set(key, val, updated_by=admin_id)
        audit(admin_id, "setting", f"{key}={val}")
        await update.message.reply_text(f"✅ تم تحديث «{label}»: {val}", reply_markup=kb)
        return True

    if awaiting == 'custom_code':
        clear()
        tok = text.split()
        try:
            sub_type = tok[0]
            count = max(1, min(200, int(tok[1]))) if len(tok) > 1 else 1
            exp = int(tok[2]) if len(tok) > 2 and int(tok[2]) > 0 else None
            assigned = int(tok[3]) if len(tok) > 3 and int(tok[3]) > 0 else None
            plan = tok[4] if len(tok) > 4 else DEFAULT_PLAN
            if sub_type not in ActivationCodes.SUBSCRIPTION_TYPES or plan not in PLANS:
                raise ValueError
        except (ValueError, IndexError):
            await update.message.reply_text(
                "❌ صيغة غير صحيحة.\nالصيغة: `نوع عدد [أيام_صلاحية_الكود] [ID_مخصص] [باقة]`\n"
                "مثال: `monthly 1 7 123456 vip`", parse_mode="Markdown", reply_markup=kb)
            return True
        codes = [ActivationCodes.generate_code(sub_type, admin_id, exp, assigned, 'custom', plan)
                 for _ in range(count)]
        codes = [c['code'] for c in codes if c]
        audit(admin_id, "gen_custom", f"{sub_type} x{len(codes)} plan={plan} exp={exp} to={assigned}")
        await send_codes(update.message, codes, f"{sub_type}/{plan}")
        return True

    if awaiting == 'del_code':
        clear()
        deleted = [c for c in text.upper().split() if ActivationCodes.delete_code(c)]
        audit(admin_id, "del_codes", ",".join(deleted))
        await update.message.reply_text(f"🗑️ حُذف {len(deleted)} كود غير مستخدم.", reply_markup=kb)
        return True

    if awaiting == 'promo_new':
        clear()
        tok = text.split()
        try:
            kind, value = tok[0], int(tok[1])
            max_uses = int(tok[2]) if len(tok) > 2 else 1
            exp = int(tok[3]) if len(tok) > 3 else None
        except (ValueError, IndexError):
            await update.message.reply_text(
                "❌ الصيغة: `نوع قيمة [أقصى_استخدامات] [أيام_صلاحية]`\nمثال: `days 3 50 30`\n"
                "النوع: days (أيام اشتراك) أو points (نقاط)", parse_mode="Markdown", reply_markup=kb)
            return True
        code = PromoCodes.create(kind, value, max_uses, exp, admin_id)
        if not code:
            await update.message.reply_text("❌ نوع/قيمة غير صالحة.", reply_markup=kb)
            return True
        audit(admin_id, "promo_new", f"{code} {kind}={value} x{max_uses}")
        await update.message.reply_text(f"🎁 كود الهدية:\n`{code}`\nالنوع: {kind} = {value} | استخدامات: {max_uses}",
                                        parse_mode="Markdown", reply_markup=kb)
        return True

    if awaiting == 'tpl_new':
        clear()
        if '|' not in text:
            await update.message.reply_text("❌ الصيغة: `الاسم | نص القالب`", parse_mode="Markdown", reply_markup=kb)
            return True
        name, body = [x.strip() for x in text.split('|', 1)]
        ok = TemplateSystem.add(name, body) if name and body else False
        audit(admin_id, "tpl_new", name)
        await update.message.reply_text("✅ تم حفظ القالب." if ok else "❌ الاسم مكرر أو فارغ.", reply_markup=kb)
        return True

    if awaiting == 'admin_add':
        clear()
        tok = text.split()
        try:
            uid, role = int(tok[0]), (tok[1] if len(tok) > 1 else 'admin')
            ok = AdminSystem.add(uid, role, admin_id)
        except (ValueError, IndexError):
            ok = False
        if ok:
            audit(admin_id, "admin_add", f"{uid} {role}")
            await update.message.reply_text(f"✅ أُضيف {uid} بدور {ROLE_NAMES.get(role, role)}.", reply_markup=kb)
        else:
            await update.message.reply_text("❌ الصيغة: `ID دور` (الأدوار: admin أو support)",
                                            parse_mode="Markdown", reply_markup=kb)
        return True

    clear()
    return False


ADMIN_MENU_ROUTES = {}   # يُملأ بعد تعريف الدوال (انظر build_admin_routes)


async def handle_admin_main(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """معالجة قائمة الأدمن الرئيسية مع فحص الصلاحيات"""
    uid = update.effective_user.id
    if not is_admin(uid):
        return MAIN_MENU

    if await _handle_admin_awaiting(update, context):
        return ADMIN_MAIN

    text = update.message.text

    if text == "👤 وضع المستخدم":
        await update.message.reply_text("👤 وضع المستخدم.", reply_markup=main_keyboard(uid))
        return MAIN_MENU
    if text in HOME_TEXTS:
        return await return_to_main(update, context)

    route = ADMIN_MENU_ROUTES.get(text)
    if not route:
        return ADMIN_MAIN
    perm, handler = route
    if not has_perm(uid, perm):
        await deny_perm(update)
        return ADMIN_MAIN
    result = await handler(update, context)
    return result or ADMIN_MAIN


# ============================================
# الإحصائيات المتقدمة
# ============================================
async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stats = SubscriptionSystem.get_stats()
    code_stats = ActivationCodes.get_stats()
    gs = SignalLog.global_stats(7)
    plans = SubscriptionSystem.plan_counts()
    daily = SubscriptionSystem.new_users_by_day(7)
    revenue = SubscriptionSystem.revenue_estimate(30)

    total_referrals = 0
    total_points = 0
    try:
        with db_conn() as c:
            cur = c.cursor()
            cur.execute("SELECT COUNT(*) FROM referrals")
            total_referrals = cur.fetchone()[0]
            cur.execute("SELECT SUM(points) FROM user_points")
            row = cur.fetchone()
            total_points = row[0] if row and row[0] else 0
    except Exception:
        pass

    wr = f"{gs['win_rate']}%" if gs['win_rate'] is not None else "—"
    daily_txt = "\n".join(f"  • {d}: {n}" for d, n in daily) or "  —"
    top = SubscriptionSystem.top_users(5)
    top_txt = "\n".join(f"  • {u}: {n} استخدام" for u, n in top) or "  —"
    errs = len([e for e in ERROR_LOG if e[0] >= time.time() - 86400])

    text = (
        f"📊 إحصائيات النظام\n━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 المستخدمون:\n• الإجمالي: {stats['total_users']}\n• المشتركون النشطون: {stats['active_users']}\n"
        f"• المحظورون: {stats['blocked_users']}\n\n"
        f"🆕 المسجلون الجدد (7 أيام):\n{daily_txt}\n\n"
        f"🏷️ الباقات النشطة: Basic {plans.get('basic', 0)} | Pro {plans.get('pro', 0)} | VIP {plans.get('vip', 0)}\n"
        f"💰 قيمة الاشتراكات المضافة (30 يوم، تقدير): {revenue}\n\n"
        f"📈 الإشارات (7 أيام): {gs['total']} | اليوم: {gs['today']}\n"
        f"• ✅ {gs['win']} | ❌ {gs['loss']} | ➖ {gs['draw']} | نسبة النجاح: {wr}\n\n"
        f"🎫 الأكواد: {code_stats['total']} (مستخدمة {code_stats['used']} | متاحة {code_stats['available']})\n"
        f"👥 الإحالات: {total_referrals} | ⭐ إجمالي النقاط: {total_points}\n\n"
        f"🔝 الأكثر استخداماً:\n{top_txt}\n\n"
        f"⚠️ أخطاء 24 ساعة: {errs}\n"
        f"🛠️ الصيانة: {'مفعلة' if SystemSettings.get('maintenance') else 'متوقفة'}"
    )
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 تحديث", callback_data="admin_refresh_stats")]])
    await update.effective_message.reply_text(text, reply_markup=kb)
    return ADMIN_MAIN


# ============================================
# المستخدمون + البحث + تفاصيل المستخدم
# ============================================
async def admin_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    users = SubscriptionSystem.get_all_users(limit=20)

    if not users:
        await update.effective_message.reply_text("لا يوجد مستخدمون.")
        return ADMIN_MAIN

    text = "👥 **آخر 20 مستخدم:**\n━━━━━━━━━━━━━━━━━━\n"
    kb_buttons = []
    for u in users:
        uid, uname, fname, created, last_active, blocked, sub_name, sub_end = u
        status = "🚫" if blocked else "✅"
        text += f"{status} `{uid}` @{uname or '—'} | {sub_name or 'بدون'}\n"
        kb_buttons.append([InlineKeyboardButton(f"{status} {uname or uid}", callback_data=f"admin_user_{uid}")])

    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb_buttons[:15]))
    return ADMIN_MAIN


async def admin_search_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['awaiting'] = 'search_user'
    await update.effective_message.reply_text(
        "🔎 أرسل ID المستخدم أو جزءاً من اسمه/يوزره:",
        reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))
    return ADMIN_MAIN


async def admin_user_details(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """عرض تفاصيل مستخدم مع أزرار تحكم"""
    query = update.callback_query
    uid = int(query.data.split('_')[-1])

    user_info = None
    try:
        with db_conn(SUBSCRIPTION_DB_NAME) as c:
            cur = c.cursor()
            cur.execute('''
                SELECT user_id, username, first_name, created_at, last_active, is_blocked
                FROM users WHERE user_id = ?
            ''', (uid,))
            user_info = cur.fetchone()
    except Exception:
        pass

    if not user_info:
        await query.message.reply_text("❌ المستخدم غير موجود.")
        return

    ok, name, details = SubscriptionSystem.check_subscription(uid)
    stats = SubscriptionSystem.get_user_stats(uid)
    points_row = ReferralSystem.get_or_create_user(uid)
    points = points_row[0] if points_row else 0
    referrals = ReferralSystem.get_referral_count(uid)
    sig = SignalLog.user_stats(uid)
    prefs = UserPrefs.get(uid)

    text = (
        f"👤 **تفاصيل المستخدم**\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🆔 ID: `{uid}`\n"
        f"📛 الاسم: {user_info[2] or '—'}\n"
        f"🔗 Username: @{user_info[1] or '—'}\n"
        f"📅 انضم: {user_info[3]}\n"
        f"⏰ آخر نشاط: {user_info[4]}\n"
        f"🚫 محظور: {'نعم' if user_info[5] else 'لا'}\n"
        f"🌐 اللغة: {prefs['lang']}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"💎 الاشتراك: {name if ok else '❌ لا يوجد'}\n"
    )
    if ok and details:
        text += f"🏷️ الباقة: {plan_name(details.get('plan'))}\n"
        text += f"📅 ينتهي: {details['end'][:16] if details.get('end') else 'مدى الحياة'}\n"
    text += (
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📊 استخدامات: {sum(stats.values()) if stats else 0} | إشارات: {sig['total']} "
        f"(✅{sig['win']} ❌{sig['loss']})\n"
        f"⭐ النقاط: {points} | 👥 الإحالات: {referrals}\n"
    )

    can_edit = has_perm(update.effective_user.id, 'users_edit')
    rows = []
    if can_edit:
        rows += [
            [InlineKeyboardButton("➕ إضافة اشتراك", callback_data=f"admin_addsub_{uid}"),
             InlineKeyboardButton("⏳ تمديد", callback_data=f"admin_ext_{uid}")],
            [InlineKeyboardButton("❌ إلغاء الاشتراك", callback_data=f"admin_revokesub_{uid}"),
             InlineKeyboardButton("⭐ نقاط", callback_data=f"admin_pts_{uid}")],
            [InlineKeyboardButton("🔓 فك الحظر" if user_info[5] else "🚫 حظر", callback_data=f"admin_block_{uid}")],
        ]
    rows += [
        [InlineKeyboardButton("💬 إرسال رسالة", callback_data=f"admin_msg_{uid}")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_users")],
    ]
    await _safe_reply(query.message, text, reply_markup=InlineKeyboardMarkup(rows))


SUB_TYPE_BUTTONS = [('hourly', '⏰ ساعة'), ('daily', '📅 يوم'), ('weekly', '📆 أسبوع'),
                    ('monthly', '🗓️ شهر'), ('yearly', '📅 سنة'), ('lifetime', '♾️ مدى الحياة')]


async def admin_add_sub_to_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """اختيار الباقة لإضافة اشتراك (استبدال)"""
    query = update.callback_query
    uid = int(query.data.split('_')[-1])
    rows = [[InlineKeyboardButton(PLANS[p]['name'], callback_data=f"admin_plan_{uid}_{p}")] for p in PLANS]
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data=f"admin_user_{uid}")])
    await query.message.reply_text(f"➕ اشتراك جديد للمستخدم {uid}\nاختر الباقة:",
                                   reply_markup=InlineKeyboardMarkup(rows))


async def admin_pick_type(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """بعد اختيار الباقة: اختيار المدة"""
    query = update.callback_query
    _, _, uid, plan = query.data.split('_')
    rows = [[InlineKeyboardButton(label, callback_data=f"admin_apply_{uid}_{sub}_{plan}")]
            for sub, label in SUB_TYPE_BUTTONS]
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data=f"admin_addsub_{uid}")])
    await query.message.reply_text(f"المدة للباقة {PLANS[plan]['name']}:", reply_markup=InlineKeyboardMarkup(rows))


async def admin_apply_sub(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تطبيق الاشتراك (باستبدال الحالي)"""
    query = update.callback_query
    parts = query.data.split('_')
    uid, sub_type = int(parts[2]), parts[3]
    plan = parts[4] if len(parts) > 4 else DEFAULT_PLAN

    ok, data = SubscriptionSystem.add_subscription(uid, sub_type, added_by=update.effective_user.id, plan=plan)
    if ok:
        audit(update.effective_user.id, "sub_add", f"{uid} {sub_type} {plan}")
        end_txt = data['end'][:16] if data.get('end') else 'مدى الحياة'
        await query.message.reply_text(
            f"✅ تم إضافة الاشتراك\n👤 {uid}\n💎 {data['name']} | {plan_name(plan)}\n📅 ينتهي: {end_txt}")
        try:
            await context.bot.send_message(
                chat_id=uid,
                text=f"🎉 تم تفعيل اشتراكك!\n\n💎 {data['name']} | {plan_name(plan)}\n📅 ينتهي: {end_txt}\n\n🚀 استمتع بكل الميزات!",
                reply_markup=main_keyboard(uid))
        except Exception:
            pass
    else:
        await query.message.reply_text(f"❌ {data}")


async def admin_extend_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    uid = int(query.data.split('_')[-1])
    rows = [[InlineKeyboardButton(label, callback_data=f"admin_extend_{uid}_{sub}")]
            for sub, label in SUB_TYPE_BUTTONS if sub != 'lifetime']
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data=f"admin_user_{uid}")])
    await query.message.reply_text(f"⏳ تمديد اشتراك {uid} (يُضاف فوق المتبقي):", reply_markup=InlineKeyboardMarkup(rows))


async def admin_extend_apply(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, _, uid, sub_type = query.data.split('_')
    uid = int(uid)
    ok_, _n, details = SubscriptionSystem.check_subscription(uid)
    plan = (details or {}).get('plan', DEFAULT_PLAN) if ok_ else DEFAULT_PLAN
    ok, data = SubscriptionSystem.add_subscription(uid, sub_type, added_by=update.effective_user.id,
                                                   plan=plan, extend=True)
    if ok:
        audit(update.effective_user.id, "sub_extend", f"{uid} +{sub_type}")
        end_txt = data['end'][:16] if data.get('end') else 'مدى الحياة'
        await query.message.reply_text(f"✅ تم التمديد للمستخدم {uid}\n📅 ينتهي الآن: {end_txt}")
        try:
            await context.bot.send_message(chat_id=uid, text=f"⏳ تم تمديد اشتراكك!\n📅 ينتهي: {end_txt}")
        except Exception:
            pass
    else:
        await query.message.reply_text(f"❌ {data}")


async def admin_points_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    uid = int(query.data.split('_')[-1])
    context.user_data['awaiting'] = 'points'
    context.user_data['awaiting_target'] = uid
    bal = (ReferralSystem.get_or_create_user(uid) or (0, 0))[0]
    await query.message.reply_text(
        f"⭐ نقاط المستخدم {uid} الحالية: {bal}\nأرسل رقماً: موجب للإضافة (50) أو سالب للخصم (-20):",
        reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))


async def admin_revoke_sub(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """إلغاء اشتراك"""
    query = update.callback_query
    uid = int(query.data.split('_')[-1])
    SubscriptionSystem.revoke_subscription(uid)
    audit(update.effective_user.id, "sub_revoke", str(uid))
    await query.message.reply_text(f"✅ تم إلغاء اشتراك {uid}.")
    try:
        await context.bot.send_message(chat_id=uid, text="⚠️ تم إلغاء اشتراكك. للاستفسار تواصل مع الإدارة.")
    except Exception:
        pass


async def admin_toggle_block(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """حظر/فك حظر مستخدم"""
    query = update.callback_query
    uid = int(query.data.split('_')[-1])
    if is_admin(uid):
        await query.message.reply_text("⛔ لا يمكن حظر أدمن.")
        return
    if SubscriptionSystem.is_blocked(uid):
        SubscriptionSystem.unblock_user(uid)
        audit(update.effective_user.id, "unblock", str(uid))
        await query.message.reply_text(f"✅ تم فك حظر {uid}.")
    else:
        SubscriptionSystem.block_user(uid, "حظر من الأدمن")
        audit(update.effective_user.id, "block", str(uid))
        await query.message.reply_text(f"✅ تم حظر {uid}.")
        try:
            await context.bot.send_message(chat_id=uid, text="🚫 تم حظر حسابك. تواصل مع الإدارة.")
        except Exception:
            pass


# ============================================
# أكواد التفعيل (باقات / دفعات / مخصصة / هدايا)
# ============================================
async def send_codes(message, codes, label):
    """إرسال الأكواد كرسالة أو كملف نصي إذا كثرت"""
    if not codes:
        await message.reply_text("❌ فشل التوليد.")
        return
    if len(codes) > 10:
        buf = io.BytesIO("\n".join(codes).encode('utf-8'))
        buf.name = f"codes_{label.replace('/', '_')}_{len(codes)}.txt"
        await message.reply_document(document=buf, caption=f"🎫 {len(codes)} كود ({label})\n⚠️ احفظها الآن")
    else:
        text = f"🎫 تم توليد {len(codes)} كود ({label})\n━━━━━━━━━━━━━━━━━━\n\n"
        text += "\n".join(f"`{c}`" for c in codes) + "\n\n⚠️ احفظ هذه الأكواد الآن"
        await _safe_reply(message, text)


async def admin_codes_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stats = ActivationCodes.get_stats()
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ كود واحد", callback_data="admin_gen_single"),
         InlineKeyboardButton("📦 10 أكواد", callback_data="admin_gen_batch")],
        [InlineKeyboardButton("📚 دفعة كبيرة (ملف)", callback_data="admin_gen_big"),
         InlineKeyboardButton("🎛️ كود مخصص", callback_data="admin_gen_custom")],
        [InlineKeyboardButton("📋 المتاحة", callback_data="admin_list_codes"),
         InlineKeyboardButton("🗑️ حذف كود", callback_data="admin_delcode")],
        [InlineKeyboardButton("🎁 كود هدية", callback_data="admin_promo_new"),
         InlineKeyboardButton("🎁 قائمة الهدايا", callback_data="admin_promo_list")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_main")],
    ])
    await update.effective_message.reply_text(
        f"🎫 أكواد التفعيل\n━━━━━━━━━━━━━━━━━━\n"
        f"• الإجمالي: {stats['total']}\n• المستخدمة: {stats['used']}\n• المتاحة: {stats['available']}\n\n"
        f"اختر الإجراء:", reply_markup=kb)
    return ADMIN_MAIN


async def admin_gen_choose_plan(update: Update, context: ContextTypes.DEFAULT_TYPE, count):
    query = update.callback_query
    rows = [[InlineKeyboardButton(PLANS[p]['name'], callback_data=f"admin_gen_plan_{p}_{count}")] for p in PLANS]
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_codes")])
    await query.message.reply_text(f"🎫 توليد {count} كود\nاختر الباقة:", reply_markup=InlineKeyboardMarkup(rows))


async def admin_gen_single(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await admin_gen_choose_plan(update, context, 1)


async def admin_gen_batch(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await admin_gen_choose_plan(update, context, 10)


async def admin_gen_big(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = [[InlineKeyboardButton(f"{n} كود", callback_data=f"admin_gen_cnt_{n}") for n in (25, 50, 100)],
            [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_codes")]]
    await update.callback_query.message.reply_text("📚 اختر حجم الدفعة (تُرسل كملف نصي):",
                                                   reply_markup=InlineKeyboardMarkup(rows))


async def admin_gen_type_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    _, _, _, plan, count = query.data.split('_')
    rows = [[InlineKeyboardButton(label, callback_data=f"admin_gen_sub_{sub}_{count}_{plan}")]
            for sub, label in SUB_TYPE_BUTTONS]
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_codes")])
    await query.message.reply_text(f"🎫 {count} كود - {PLANS[plan]['name']}\nاختر المدة:",
                                   reply_markup=InlineKeyboardMarkup(rows))


async def admin_generate_codes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """توليد الأكواد فعلياً: admin_gen_sub_{type}_{count}_{plan}"""
    query = update.callback_query
    parts = query.data.split('_')
    sub_type, count = parts[3], int(parts[4])
    plan = parts[5] if len(parts) > 5 else DEFAULT_PLAN
    results = [ActivationCodes.generate_code(sub_type, update.effective_user.id, plan=plan) for _ in range(count)]
    codes = [r['code'] for r in results if r]
    audit(update.effective_user.id, "gen_codes", f"{sub_type} x{len(codes)} plan={plan}")
    await send_codes(query.message, codes, f"{ActivationCodes.SUBSCRIPTION_TYPES[sub_type]['name']}/{plan}")


async def admin_list_codes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """عرض الأكواد المتاحة"""
    query = update.callback_query
    codes = ActivationCodes.list_codes(limit=20, only_unused=True)
    if not codes:
        await query.message.reply_text("لا توجد أكواد متاحة.")
        return
    text = "🎫 **الأكواد المتاحة (آخر 20):**\n━━━━━━━━━━━━━━━━━━\n"
    for code, sub_type, used_by, created, expires, plan in codes:
        text += f"`{code}` — {ActivationCodes.SUBSCRIPTION_TYPES.get(sub_type, {}).get('name', sub_type)} | {plan}\n"
    await _safe_reply(query.message, text)


async def admin_custom_code_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['awaiting'] = 'custom_code'
    await update.callback_query.message.reply_text(
        "🎛️ كود مخصص\nالصيغة: `نوع عدد [أيام_صلاحية_الكود] [ID_مخصص] [باقة]`\n"
        "مثال: `monthly 1 7 123456 vip`\nالأنواع: hourly daily weekly monthly yearly lifetime\n"
        "الباقات: basic pro vip",
        parse_mode="Markdown",
        reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))


async def admin_delcode_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['awaiting'] = 'del_code'
    await update.callback_query.message.reply_text(
        "🗑️ أرسل الكود (أو عدة أكواد مفصولة بمسافة) لحذف غير المستخدم منها:",
        reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))


async def admin_promo_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['awaiting'] = 'promo_new'
    await update.callback_query.message.reply_text(
        "🎁 كود هدية\nالصيغة: `نوع قيمة [أقصى_استخدامات] [أيام_صلاحية]`\nمثال: `days 3 50 30`\n"
        "النوع: days (أيام اشتراك) أو points (نقاط)", parse_mode="Markdown",
        reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))


async def admin_promo_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = PromoCodes.list_all()
    if not rows:
        await update.callback_query.message.reply_text("لا توجد أكواد هدايا.")
        return
    lines = ["🎁 أكواد الهدايا:"] + [
        f"{c} — {k}={v} | {u}/{m} استخدام" for c, k, v, m, u, _e in rows]
    await update.callback_query.message.reply_text("\n".join(lines))


# ============================================
# الإعدادات (محرر شامل من تيليجرام)
# ============================================
async def admin_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = []
    for i, (key, label, typ, lo, hi) in enumerate(SETTING_META):
        val = SystemSettings.get(key)
        if typ == 'bool':
            shown = '✅' if val else '❌'
        else:
            shown = str(val)[:18]
        rows.append([InlineKeyboardButton(f"{label}: {shown}", callback_data=f"admin_sk_{i}")])
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_main")])
    await update.effective_message.reply_text(
        "⚙️ إعدادات النظام\nاضغط على أي إعداد لتعديله (الخيارات المنطقية تتبدل فوراً):",
        reply_markup=InlineKeyboardMarkup(rows))
    return ADMIN_MAIN


async def admin_setting_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    idx = int(query.data.split('_')[-1])
    if not 0 <= idx < len(SETTING_META):
        return
    key, label, typ, lo, hi = SETTING_META[idx]
    if typ == 'bool':
        new = 0 if SystemSettings.get(key) else 1
        SystemSettings.set(key, new, updated_by=update.effective_user.id)
        audit(update.effective_user.id, "setting", f"{key}={new}")
        await query.message.reply_text(f"✅ {label}: {'مفعل' if new else 'معطل'}")
        return
    context.user_data['awaiting'] = 'setting_value'
    context.user_data['awaiting_target'] = key
    hint = f"رقم بين {lo} و {hi}" if typ == 'int' else "نص"
    await query.message.reply_text(
        f"✏️ {label}\nالقيمة الحالية: {SystemSettings.get(key)}\nأرسل القيمة الجديدة ({hint}):",
        reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))


async def admin_channels(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        f"📢 إدارة القنوات\n━━━━━━━━━━━━━━━━━━\n"
        f"• القناة الرئيسية: {ChannelSettings.get('main')}\n"
        f"• الدعم: {ChannelSettings.get('support')}\n"
        f"• المجموعة: {ChannelSettings.get('group') or 'لم تحدد'}\n"
        f"• قناة النسخ الاحتياطي: {ChannelSettings.get('backup') or 'لم تحدد (يُرسل للمالك فقط)'}\n"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 تعديل القناة الرئيسية", callback_data="admin_ch_set_main")],
        [InlineKeyboardButton("🆘 تعديل الدعم", callback_data="admin_ch_set_support")],
        [InlineKeyboardButton("👥 تعديل المجموعة", callback_data="admin_ch_set_group")],
        [InlineKeyboardButton("💾 قناة النسخ الاحتياطي", callback_data="admin_ch_set_backup")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_main")],
    ])
    await update.effective_message.reply_text(text, reply_markup=kb)
    return ADMIN_MAIN


# ============================================
# الإذاعة (جمهور مخصص + صور + أزرار + قوالب)
# ============================================
AUDIENCES = {'all': '👥 الكل', 'subs': '💎 المشتركون', 'nosub': '🆓 غير المشتركين', 'expired': '⌛ المنتهية'}


def _bc_keyboard(current):
    row1 = [InlineKeyboardButton(("✔️ " if k == current else "") + v, callback_data=f"bc_aud_{k}")
            for k, v in list(AUDIENCES.items())[:2]]
    row2 = [InlineKeyboardButton(("✔️ " if k == current else "") + v, callback_data=f"bc_aud_{k}")
            for k, v in list(AUDIENCES.items())[2:]]
    rows = [row1, row2]
    for tid, name, _b in TemplateSystem.list_all()[:8]:
        rows.append([InlineKeyboardButton(f"📝 قالب: {name}", callback_data=f"bc_tpl_{tid}")])
    return InlineKeyboardMarkup(rows)


async def admin_broadcast_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data['bc_aud'] = 'all'
    context.user_data.pop('bc_pending', None)
    n = len(SubscriptionSystem.audience_ids('all'))
    await update.effective_message.reply_text(
        f"📨 إذاعة رسالة\n\n1) اختر الجمهور (الحالي: الكل = {n} مستخدم)\n"
        "2) أرسل الرسالة (نص أو صورة مع تعليق) أو اختر قالباً\n\n"
        "لإضافة أزرار روابط أضف أسطراً بالشكل:\nbtn: النص | https://example.com\n\n"
        "أو /cancel للإلغاء",
        reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))
    await update.effective_message.reply_text("اختيار الجمهور والقوالب:", reply_markup=_bc_keyboard('all'))
    return ADMIN_BROADCAST


def parse_broadcast_buttons(text):
    """يفصل أسطر الأزرار (btn: نص | رابط) عن نص الرسالة"""
    body, buttons = [], []
    for line in (text or '').split('\n'):
        m = re.match(r'^\s*(?:btn|زر)\s*:\s*(.+?)\s*\|\s*(https?://\S+)\s*$', line, re.I)
        if m:
            buttons.append([InlineKeyboardButton(m.group(1), url=m.group(2))])
        else:
            body.append(line)
    return "\n".join(body).strip(), (InlineKeyboardMarkup(buttons) if buttons else None)


async def do_broadcast(bot, audience, text=None, photo=None, markup=None):
    ids = SubscriptionSystem.audience_ids(audience)
    sent = failed = 0
    for uid in ids:
        try:
            if photo:
                await bot.send_photo(chat_id=uid, photo=photo, caption=(text or '')[:1000] or None,
                                     reply_markup=markup)
            else:
                await bot.send_message(chat_id=uid, text=text, reply_markup=markup)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)   # تجنب حدود تيليجرام
    return sent, failed, len(ids)


async def admin_broadcast_send(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """استقبال رسالة الإذاعة (نص أو صورة)"""
    admin_id = update.effective_user.id
    if not has_perm(admin_id, 'broadcast'):
        return ADMIN_MAIN
    msg = update.message
    text = msg.text or msg.caption or ''

    if text in CANCEL_TEXTS or text == "/cancel":
        await msg.reply_text("تم الإلغاء.", reply_markup=admin_main_keyboard())
        return ADMIN_MAIN

    body, markup = parse_broadcast_buttons(text)
    photo = msg.photo[-1].file_id if msg.photo else None
    aud = context.user_data.get('bc_aud', 'all')

    status = await msg.reply_text(f"📤 جاري الإرسال إلى «{AUDIENCES[aud]}»...")
    sent, failed, total = await do_broadcast(context.bot, aud, body, photo, markup)
    audit(admin_id, "broadcast", f"{aud} sent={sent} failed={failed}")
    await status.edit_text(f"✅ اكتملت الإذاعة\n\n👥 الجمهور: {AUDIENCES[aud]} ({total})\n📤 نجح: {sent}\n❌ فشل: {failed}")
    await msg.reply_text("🏠", reply_markup=admin_main_keyboard())
    return ADMIN_MAIN


async def admin_broadcast_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    admin_id = update.effective_user.id

    if data.startswith("bc_aud_"):
        kind = data[7:]
        if kind in AUDIENCES:
            context.user_data['bc_aud'] = kind
            n = len(SubscriptionSystem.audience_ids(kind))
            try:
                await query.message.edit_reply_markup(reply_markup=_bc_keyboard(kind))
            except Exception:
                pass
            await query.message.reply_text(f"✔️ الجمهور: {AUDIENCES[kind]} ({n} مستخدم)")
        return

    if data.startswith("bc_tpl_"):
        tpl = TemplateSystem.get(int(data[7:]))
        if not tpl:
            await query.message.reply_text("❌ القالب غير موجود.")
            return
        context.user_data['bc_pending'] = tpl[2]
        aud = context.user_data.get('bc_aud', 'all')
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"✅ إرسال إلى {AUDIENCES[aud]}", callback_data="bc_go")]])
        await query.message.reply_text(f"👁️ معاينة القالب «{tpl[1]}»:\n\n{tpl[2]}", reply_markup=kb)
        return

    if data == "bc_go":
        body = context.user_data.pop('bc_pending', None)
        if not body:
            await query.message.reply_text("⚠️ لا يوجد قالب محدد.")
            return
        aud = context.user_data.get('bc_aud', 'all')
        status = await query.message.reply_text("📤 جاري الإرسال...")
        sent, failed, total = await do_broadcast(context.bot, aud, body)
        audit(admin_id, "broadcast_tpl", f"{aud} sent={sent} failed={failed}")
        await status.edit_text(f"✅ اكتملت الإذاعة\n👥 {AUDIENCES[aud]} ({total})\n📤 {sent} | ❌ {failed}")


# ============================================
# القوالب / التصدير / السجل / الأدمن / الصيانة / الصحة
# ============================================
async def admin_templates_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows, lines = [], ["📝 قوالب الرسائل:"]
    for tid, name, body in TemplateSystem.list_all():
        lines.append(f"• {name}: {body[:50]}")
        rows.append([InlineKeyboardButton(f"🗑️ حذف «{name}»", callback_data=f"tpl_del_{tid}")])
    rows.append([InlineKeyboardButton("➕ قالب جديد", callback_data="tpl_add")])
    await update.effective_message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))
    return ADMIN_MAIN


async def admin_template_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.data == "tpl_add":
        context.user_data['awaiting'] = 'tpl_new'
        await query.message.reply_text("📝 أرسل: `الاسم | نص القالب`", parse_mode="Markdown",
                                       reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))
    elif query.data.startswith("tpl_del_"):
        TemplateSystem.delete(int(query.data[8:]))
        audit(update.effective_user.id, "tpl_del", query.data[8:])
        await query.message.reply_text("🗑️ تم حذف القالب.")


async def admin_export_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 سجل الإشارات والنتائج", callback_data="admin_export_signals")],
        [InlineKeyboardButton("📜 سجل عمليات الأدمن", callback_data="admin_export_audit")],
    ])
    await update.effective_message.reply_text("📥 اختر ما تريد تصديره (CSV):", reply_markup=kb)
    return ADMIN_MAIN


def _csv_buffer(header, rows, name):
    sio = io.StringIO()
    w = csv.writer(sio)
    w.writerow(header)
    w.writerows(rows)
    buf = io.BytesIO(sio.getvalue().encode('utf-8-sig'))   # utf-8-sig ليفتح بالعربية في Excel
    buf.name = name
    return buf


async def admin_export_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    ts = datetime.now().strftime('%Y%m%d_%H%M')
    if query.data == "admin_export_signals":
        buf = _csv_buffer(["id", "created_at", "user_id", "symbol", "candle", "trade_time", "decision",
                           "confidence", "agreeing", "total_models", "entry", "sl", "tp1", "tp2", "tp3", "outcome"],
                          SignalLog.all_rows(), f"signals_{ts}.csv")
    else:
        buf = _csv_buffer(["id", "ts", "admin_id", "action", "details"], AuditLog.all_rows(), f"audit_{ts}.csv")
    audit(update.effective_user.id, "export", query.data)
    await query.message.reply_document(document=buf, caption="📥 تم التصدير")


async def admin_logs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = AuditLog.recent(30)
    if not rows:
        await update.effective_message.reply_text("📜 السجل فارغ.")
        return ADMIN_MAIN
    lines = ["📜 آخر 30 عملية أدمن:", "━━━━━━━━━━━━━━━━━━"]
    for ts, aid, action, details in rows:
        lines.append(f"{str(ts)[5:16]} | {aid} | {action} | {str(details)[:60]}")
    await update.effective_message.reply_text("\n".join(lines))
    return ADMIN_MAIN


async def admin_admins_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows, lines = [], ["👮 فريق الإدارة:"]
    for uid, role, _at in AdminSystem.list_all():
        lines.append(f"• {uid} — {ROLE_NAMES.get(role, role)}")
        if role != 'owner':
            rows.append([InlineKeyboardButton(f"🗑️ إزالة {uid}", callback_data=f"admin_adm_del_{uid}")])
    rows.append([InlineKeyboardButton("➕ إضافة أدمن", callback_data="admin_adm_add")])
    lines.append("\nالأدوار: admin (إدارة عامة) | support (تذاكر ومستخدمون للعرض)")
    await update.effective_message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))
    return ADMIN_MAIN


async def admin_admins_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.data == "admin_adm_add":
        context.user_data['awaiting'] = 'admin_add'
        await query.message.reply_text("👮 أرسل: `ID دور` (admin أو support)\nمثال: `123456789 support`",
                                       parse_mode="Markdown",
                                       reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))
    elif query.data.startswith("admin_adm_del_"):
        target = int(query.data.split('_')[-1])
        AdminSystem.remove(target)
        audit(update.effective_user.id, "admin_remove", str(target))
        await query.message.reply_text(f"✅ أُزيل {target} من الإدارة.")


async def admin_maintenance_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    on = SystemSettings.get('maintenance', 0)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🟢 إيقاف الصيانة" if on else "🔴 تفعيل الصيانة", callback_data="admin_maint_toggle")],
        [InlineKeyboardButton("✏️ تعديل رسالة الصيانة", callback_data="admin_maint_msg")],
    ])
    await update.effective_message.reply_text(
        f"🛠️ وضع الصيانة: {'مفعل 🔴' if on else 'متوقف 🟢'}\n\nالرسالة:\n{SystemSettings.get('maintenance_message')}\n\n"
        "عند التفعيل يُمنع المستخدمون العاديون ويبقى الأدمن يعمل.", reply_markup=kb)
    return ADMIN_MAIN


async def admin_maintenance_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.data == "admin_maint_toggle":
        new = 0 if SystemSettings.get('maintenance', 0) else 1
        SystemSettings.set('maintenance', new, updated_by=update.effective_user.id)
        audit(update.effective_user.id, "maintenance", str(new))
        await query.message.reply_text(f"🛠️ الصيانة: {'مفعلة 🔴' if new else 'متوقفة 🟢'}")
    else:
        context.user_data['awaiting'] = 'setting_value'
        context.user_data['awaiting_target'] = 'maintenance_message'
        await query.message.reply_text("✏️ أرسل رسالة الصيانة الجديدة:",
                                       reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))


async def admin_health(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = await build_health_report(ping=False)
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🧪 فحص النماذج (يستهلك طلبات)", callback_data="admin_health_ping")]])
    await update.effective_message.reply_text(text, reply_markup=kb)
    return ADMIN_MAIN


async def admin_health_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not has_perm(update.effective_user.id, 'health'):
        return
    await update.message.reply_text(await build_health_report(ping=False))


# ============================================
# التذاكر / أوامر إضافية
# ============================================
async def admin_tickets(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tickets = SupportSystem.get_open()
    if not tickets:
        await update.effective_message.reply_text("لا توجد تذاكر مفتوحة.", reply_markup=admin_main_keyboard())
        return ADMIN_MAIN

    text = "🆘 **التذاكر المفتوحة:**\n━━━━━━━━━━━━━━━━━━\n"
    kb_buttons = []
    for t in tickets[:10]:
        tid, uid, uname, subj, created, status = t
        text += f"#{tid} — @{uname or uid} — {status}\n"
        kb_buttons.append([InlineKeyboardButton(f"#{tid} @{uname or uid}", callback_data=f"admin_ticket_{tid}")])
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb_buttons))
    return ADMIN_MAIN


async def add_sub_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """`/add_sub <uid> <type> [plan] [extend]`"""
    if not has_perm(update.effective_user.id, 'users_edit'):
        return
    if len(context.args) < 2:
        await update.message.reply_text("الاستخدام: /add_sub <uid> <type> [basic|pro|vip] [extend]")
        return
    try:
        target = int(context.args[0])
        sub_type = context.args[1]
        plan = context.args[2] if len(context.args) > 2 and context.args[2] in PLANS else DEFAULT_PLAN
        extend = 'extend' in context.args[2:]
        ok, data = SubscriptionSystem.add_subscription(target, sub_type, added_by=update.effective_user.id,
                                                       plan=plan, extend=extend)
        if ok:
            audit(update.effective_user.id, "sub_add_cmd", f"{target} {sub_type} {plan} ext={extend}")
            await update.message.reply_text(f"✅ تمت الإضافة: {data['name']} | {plan_name(plan)}")
        else:
            await update.message.reply_text(f"❌ {data}")
    except ValueError:
        await update.message.reply_text("❌ uid غير صالح")


async def gen_code_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """`/gen_code <type> [count] [plan]`"""
    if not has_perm(update.effective_user.id, 'codes'):
        return
    if not context.args:
        await update.message.reply_text(
            "الاستخدام: /gen_code <type> [count] [basic|pro|vip]\n"
            "الأنواع: hourly, daily, weekly, monthly, yearly, lifetime")
        return
    sub_type = context.args[0]
    try:
        count = max(1, min(200, int(context.args[1]))) if len(context.args) > 1 else 1
    except ValueError:
        await update.message.reply_text("❌ العدد غير صالح")
        return
    plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
    if sub_type not in ActivationCodes.SUBSCRIPTION_TYPES or plan not in PLANS:
        await update.message.reply_text("❌ نوع أو باقة غير صالحة")
        return
    results = [ActivationCodes.generate_code(sub_type, update.effective_user.id, plan=plan) for _ in range(count)]
    codes = [r['code'] for r in results if r]
    audit(update.effective_user.id, "gen_code_cmd", f"{sub_type} x{len(codes)} {plan}")
    await send_codes(update.message, codes, f"{sub_type}/{plan}")


async def del_code_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not has_perm(update.effective_user.id, 'codes'):
        return
    deleted = [c for c in (a.upper() for a in context.args) if ActivationCodes.delete_code(c)]
    audit(update.effective_user.id, "del_codes", ",".join(deleted))
    await update.message.reply_text(f"🗑️ حُذف {len(deleted)} كود غير مستخدم.")


async def promo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/promo <days|points> <value> [max_uses] [expires_days]"""
    if not has_perm(update.effective_user.id, 'codes'):
        return
    try:
        kind, value = context.args[0], int(context.args[1])
        max_uses = int(context.args[2]) if len(context.args) > 2 else 1
        exp = int(context.args[3]) if len(context.args) > 3 else None
        code = PromoCodes.create(kind, value, max_uses, exp, update.effective_user.id)
        if not code:
            raise ValueError
    except (IndexError, ValueError):
        await update.message.reply_text("الاستخدام: /promo <days|points> <قيمة> [أقصى_استخدامات] [أيام_صلاحية]")
        return
    audit(update.effective_user.id, "promo_new", f"{code} {kind}={value}")
    await update.message.reply_text(f"🎁 {code}\n{kind} = {value} | استخدامات: {max_uses}")


async def maintenance_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/maintenance on|off [رسالة]"""
    if not has_perm(update.effective_user.id, 'maintenance'):
        return
    if not context.args or context.args[0] not in ('on', 'off'):
        await update.message.reply_text("الاستخدام: /maintenance on|off [رسالة]")
        return
    SystemSettings.set('maintenance', 1 if context.args[0] == 'on' else 0, updated_by=update.effective_user.id)
    if len(context.args) > 1:
        SystemSettings.set('maintenance_message', " ".join(context.args[1:])[:300], updated_by=update.effective_user.id)
    audit(update.effective_user.id, "maintenance", context.args[0])
    await update.message.reply_text(f"🛠️ الصيانة: {'مفعلة' if context.args[0] == 'on' else 'متوقفة'}")


# ============================================
# Callback موحد (صلاحيات + مستخدمون + أدمن)
# ============================================
CALLBACK_PERMS = [          # (بادئة الزر، الصلاحية المطلوبة) - أول تطابق يُعتمد
    ('admin_refresh_stats', 'stats'), ('admin_back_main', None), ('admin_back_users', 'users'),
    ('admin_back_codes', 'codes'), ('admin_back_settings', 'settings'), ('admin_back_tickets', 'tickets'),
    ('admin_user_', 'users'), ('admin_msg_', 'users'),
    ('admin_addsub_', 'users_edit'), ('admin_plan_', 'users_edit'), ('admin_apply_', 'users_edit'),
    ('admin_extend_', 'users_edit'), ('admin_ext_', 'users_edit'), ('admin_revokesub_', 'users_edit'),
    ('admin_block_', 'users_edit'), ('admin_pts_', 'users_edit'),
    ('admin_gen', 'codes'), ('admin_list_codes', 'codes'), ('admin_delcode', 'codes'), ('admin_promo', 'codes'),
    ('admin_sk_', 'settings'), ('admin_set', 'settings'), ('admin_toggle', 'settings'),
    ('admin_free', 'settings'), ('admin_ch_set_', 'settings'),
    ('admin_ticket_', 'tickets'), ('admin_reply_', 'tickets'),
    ('bc_', 'broadcast'), ('tpl_', 'templates'), ('admin_export_', 'export'),
    ('admin_adm_', 'admins'), ('admin_maint', 'maintenance'), ('admin_health', 'health'),
]


def callback_required_perm(data):
    for prefix, perm in CALLBACK_PERMS:
        if data.startswith(prefix):
            return perm
    return 'admins'    # أي زر أدمن غير مصنّف يتطلب صلاحية المالك


async def main_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data
    uid = update.effective_user.id

    # أزرار المستخدمين (إشارات / تفضيلات / استبدال ...)
    if await user_callback(update, context, data):
        return

    if not is_admin(uid):
        await query.answer()
        return

    perm = callback_required_perm(data)
    if perm and not has_perm(uid, perm):
        await deny_perm(update)
        return
    await query.answer()

    if data == "admin_refresh_stats":
        await admin_stats(update, context)
    elif data == "admin_back_main":
        await query.message.reply_text("🏠", reply_markup=admin_main_keyboard())
    elif data == "admin_back_users":
        await admin_users(update, context)
    elif data == "admin_back_codes":
        await admin_codes_menu(update, context)
    elif data == "admin_back_settings":
        await admin_settings(update, context)
    elif data == "admin_back_tickets":
        await admin_tickets(update, context)
    elif data.startswith("admin_user_"):
        await admin_user_details(update, context)
    elif data.startswith("admin_addsub_"):
        await admin_add_sub_to_user(update, context)
    elif data.startswith("admin_plan_"):
        await admin_pick_type(update, context)
    elif data.startswith("admin_apply_"):
        await admin_apply_sub(update, context)
    elif data.startswith("admin_ext_"):
        await admin_extend_menu(update, context)
    elif data.startswith("admin_extend_"):
        await admin_extend_apply(update, context)
    elif data.startswith("admin_pts_"):
        await admin_points_prompt(update, context)
    elif data.startswith("admin_revokesub_"):
        await admin_revoke_sub(update, context)
    elif data.startswith("admin_block_"):
        await admin_toggle_block(update, context)
    elif data == "admin_gen_single":
        await admin_gen_single(update, context)
    elif data == "admin_gen_batch":
        await admin_gen_batch(update, context)
    elif data == "admin_gen_big":
        await admin_gen_big(update, context)
    elif data == "admin_gen_custom":
        await admin_custom_code_prompt(update, context)
    elif data.startswith("admin_gen_cnt_"):
        await admin_gen_choose_plan(update, context, int(data.split('_')[-1]))
    elif data.startswith("admin_gen_plan_"):
        await admin_gen_type_menu(update, context)
    elif data.startswith("admin_gen_sub_"):
        await admin_generate_codes(update, context)
    elif data == "admin_list_codes":
        await admin_list_codes(update, context)
    elif data == "admin_delcode":
        await admin_delcode_prompt(update, context)
    elif data == "admin_promo_new":
        await admin_promo_prompt(update, context)
    elif data == "admin_promo_list":
        await admin_promo_list(update, context)
    elif data.startswith("admin_sk_"):
        await admin_setting_click(update, context)
    elif data == "admin_set_free":
        await admin_set_free(update, context)
    elif data.startswith("admin_free_set_"):
        await admin_free_set(update, context)
    elif data == "admin_toggle_autopost":
        await admin_toggle_autopost(update, context)
    elif data == "admin_toggle_support":
        await admin_toggle_support(update, context)
    elif data == "admin_set_conf":
        await query.message.reply_text("📊 استخدم /set_conf <رقم> لتعديل حد الثقة (0-100).")
    elif data.startswith("admin_ch_set_"):
        await admin_ch_set(update, context)
    elif data.startswith("admin_ticket_"):
        await admin_ticket_view(update, context)
    elif data.startswith("admin_reply_"):
        tid = int(data.split('_')[-1])
        context.user_data['awaiting'] = 'ticket_reply'
        context.user_data['awaiting_target'] = tid
        await query.message.reply_text(
            f"💬 أرسل الرد على التذكرة #{tid}:",
            reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))
    elif data.startswith("admin_msg_"):
        target = int(data.split('_')[-1])
        context.user_data['awaiting'] = 'msg_user'
        context.user_data['awaiting_target'] = target
        await query.message.reply_text(
            f"💬 أرسل الرسالة للمستخدم {target}:",
            reply_markup=ReplyKeyboardMarkup([[BTN['cancel']['ar']]], resize_keyboard=True))
    elif data.startswith("bc_"):
        await admin_broadcast_callback(update, context)
    elif data.startswith("tpl_"):
        await admin_template_callback(update, context)
    elif data.startswith("admin_export_"):
        await admin_export_callback(update, context)
    elif data.startswith("admin_adm_"):
        await admin_admins_callback(update, context)
    elif data.startswith("admin_maint"):
        await admin_maintenance_callback(update, context)
    elif data == "admin_health_ping":
        await query.message.reply_text("🧪 جاري فحص النماذج...")
        await query.message.reply_text(await build_health_report(ping=True))


ADMIN_MENU_ROUTES.update({
    "📊 الإحصائيات": ('stats', admin_stats),
    "👥 المستخدمين": ('users', admin_users),
    "🔎 بحث مستخدم": ('users', admin_search_prompt),
    "🎫 أكواد التفعيل": ('codes', admin_codes_menu),
    "⚙️ الإعدادات": ('settings', admin_settings),
    "📢 القنوات": ('settings', admin_channels),
    "📨 إذاعة": ('broadcast', admin_broadcast_menu),
    "🆘 التذاكر": ('tickets', admin_tickets),
    "📥 تصدير": ('export', admin_export_menu),
    "📜 السجل": ('logs', admin_logs),
    "🩺 الصحة": ('health', admin_health),
    "🛠️ الصيانة": ('maintenance', admin_maintenance_menu),
    "👮 الأدمن": ('admins', admin_admins_menu),
    "📝 القوالب": ('templates', admin_templates_menu),
})


# ============================================
# المهام الدورية (Background Jobs)
# ============================================
async def daily_backup(context: ContextTypes.DEFAULT_TYPE):
    """نسخ احتياطي يومي: محلي + نسخة مشفّرة تُرسل للمالك وقناة النسخ (إن حُددت)"""
    backup_databases()
    path, err = make_encrypted_backup()
    if not path:
        await notify_admins(context.bot, f"⚠️ تعذر إنشاء النسخة المشفرة: {err}", roles=('owner',))
        return
    targets = [ADMIN_ID]
    ch = ChannelSettings.get('backup')
    if ch:
        targets.append(ch)
    for t in targets:
        try:
            with open(path, 'rb') as f:
                await context.bot.send_document(
                    chat_id=t, document=f, filename=os.path.basename(path),
                    caption="💾 نسخة احتياطية مشفّرة (AES/Fernet)\nفك التشفير: python bot.py --decrypt <الملف> <خروج.zip>")
        except Exception as e:
            print(f"⚠️ إرسال النسخة إلى {t}: {e}")


async def check_expiring_subscriptions(context: ContextTypes.DEFAULT_TYPE):
    """تذكير على مرحلتين: قبل 3 أيام وقبل يوم واحد من الانتهاء"""
    now = datetime.now()
    horizon = now + timedelta(days=3)
    with db_conn(SUBSCRIPTION_DB_NAME) as c:
        cur = c.cursor()
        cur.execute('''
            SELECT id, user_id, subscription_name, end_date FROM active_subscriptions
            WHERE is_active = 1 AND end_date IS NOT NULL AND end_date BETWEEN ? AND ?
        ''', (now.isoformat(), horizon.isoformat()))
        expiring = cur.fetchall()

    for sub_id, uid, name, end in expiring:
        try:
            end_dt = datetime.fromisoformat(end)
            remaining = end_dt - now
            stage = '1d' if remaining <= timedelta(days=1) else '3d'
            with db_conn(SUBSCRIPTION_DB_NAME) as c:
                cur = c.cursor()
                cur.execute("SELECT 1 FROM reminders_sent WHERE sub_id = ? AND stage = ?", (sub_id, stage))
                if cur.fetchone():
                    continue
                cur.execute("INSERT OR IGNORE INTO reminders_sent (sub_id, stage) VALUES (?, ?)", (sub_id, stage))
                if stage == '1d':   # التذكير الأخير يغطي المرحلة السابقة أيضاً
                    cur.execute("INSERT OR IGNORE INTO reminders_sent (sub_id, stage) VALUES (?, '3d')", (sub_id,))
                c.commit()
            hours = int(remaining.total_seconds() / 3600)
            when = f"{hours} ساعة" if hours < 48 else f"{remaining.days} أيام"
            await context.bot.send_message(
                chat_id=uid,
                text=(
                    f"{'🔴' if stage == '1d' else '⚠️'} تنبيه: اشتراكك ينتهي قريباً\n\n"
                    f"💎 الاشتراك: {name}\n⏰ متبقي: {when}\n"
                    f"📅 ينتهي: {end_dt.strftime('%Y-%m-%d %H:%M')}\n\n"
                    f"🔑 لتفعيل كود جديد (يُضاف فوق المتبقي): /activate\n"
                    f"🎁 أو استبدل نقاطك: /redeem\n"
                    f"📞 للتواصل: {ChannelSettings.get('support')}"
                ))
        except Exception:
            pass


async def daily_report(context: ContextTypes.DEFAULT_TYPE):
    """تقرير يومي تلقائي للأدمن"""
    if not SystemSettings.get('daily_report', 1):
        return
    st = SubscriptionSystem.get_stats()
    gs = SignalLog.global_stats(1)
    daily = dict(SubscriptionSystem.new_users_by_day(1))
    new_today = sum(daily.values())
    tomorrow = (datetime.now() + timedelta(days=1)).isoformat()
    with db_conn(SUBSCRIPTION_DB_NAME) as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) FROM active_subscriptions WHERE is_active = 1 AND end_date BETWEEN ? AND ?",
                    (now_iso(), tomorrow))
        expiring = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM active_subscriptions WHERE date(added_at) = date('now')")
        new_subs = cur.fetchone()[0]
    errs = len([e for e in ERROR_LOG if e[0] >= time.time() - 86400])
    wr = f"{gs['win_rate']}%" if gs['win_rate'] is not None else "—"
    text = (
        "📰 التقرير اليومي\n━━━━━━━━━━━━━━━━━━\n"
        f"👥 إجمالي المستخدمين: {st['total_users']} (+{new_today} اليوم)\n"
        f"💎 المشتركون النشطون: {st['active_users']} | اشتراكات جديدة: {new_subs}\n"
        f"⏳ تنتهي خلال 24 ساعة: {expiring}\n"
        f"📊 تحليلات اليوم: {gs['today']} | نتائج: ✅{gs['win']} ❌{gs['loss']} ({wr})\n"
        f"⚠️ أخطاء 24 ساعة: {errs}"
    )
    for uid in AdminSystem.ids(('owner', 'admin')):
        try:
            await context.bot.send_message(chat_id=uid, text=text)
        except Exception:
            pass


async def cleanup_job(context: ContextTypes.DEFAULT_TYPE):
    """تنظيف صور الإشارات والملفات المؤقتة القديمة"""
    SignalLog.cleanup_images(3)
    cutoff = time.time() - 6 * 3600
    try:
        for f in os.listdir(IMAGE_CACHE_DIR):
            p = os.path.join(IMAGE_CACHE_DIR, f)
            if f.startswith(('img_', 'chart_')) and os.path.getmtime(p) < cutoff:
                safe_remove(p)
    except Exception:
        pass


# ============================================
# Flask + لوحة الويب الموسعة
# ============================================
app = Flask(__name__)
app.secret_key = SECRET_KEY

_login_attempts = {}
_login_lock = threading.Lock()
MAX_LOGIN_ATTEMPTS = 5
LOGIN_WINDOW = 600


def esc(v):
    return markupsafe.escape("" if v is None else str(v))


def csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_hex(16)
    return session['_csrf']


def csrf_ok():
    return secrets.compare_digest(request.form.get('_csrf', ''), session.get('_csrf', 'x'))


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper


def post_protected(f):
    """يفحص توكن CSRF لكل طلبات POST"""
    @wraps(f)
    def wrapper(*args, **kwargs):
        if request.method == 'POST' and not csrf_ok():
            return redirect(url_for('admin_panel', error="جلسة غير صالحة، أعد المحاولة"))
        return f(*args, **kwargs)
    return wrapper


ADMIN_LOGIN_HTML = """
<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><title>Login</title>
<style>body{font-family:sans-serif;background:#1a1a2e;color:#eee;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;}
form{background:rgba(255,255,255,0.05);padding:40px;border-radius:15px;min-width:320px;}
h2{color:#e94560;margin-bottom:20px;text-align:center;}
input{width:100%;padding:12px;margin:10px 0;border-radius:8px;border:1px solid #444;background:#000;color:#fff;box-sizing:border-box;}
button{width:100%;padding:12px;background:#e94560;color:#fff;border:none;border-radius:8px;cursor:pointer;font-size:1em;font-weight:bold;}
button:hover{background:#ff5c77;}.error{color:#e94560;text-align:center;margin-bottom:10px;}</style></head>
<body><form method="POST"><h2>👑 Admin Login</h2>
{% if error %}<div class="error">{{ error }}</div>{% endif %}
<input type="text" name="username" placeholder="Username" required>
<input type="password" name="password" placeholder="Password" required>
<button type="submit">دخول</button></form></body></html>
"""

WEB_BASE = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0"><title>Obeida Admin</title>
<style>
*{margin:0;padding:0;box-sizing:border-box;}
body{font-family:'Segoe UI',Tahoma,sans-serif;background:linear-gradient(135deg,#1a1a2e 0%,#16213e 100%);color:#eee;min-height:100vh;padding:20px;}
.container{max-width:1200px;margin:0 auto;}
.header{text-align:center;padding:22px;margin-bottom:20px;background:linear-gradient(135deg,#0f3460,#e94560);border-radius:15px;}
.nav{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:20px;}
.nav a{background:rgba(255,255,255,0.08);color:#eee;padding:10px 16px;border-radius:8px;text-decoration:none;}
.nav a:hover{background:#e94560;}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:20px;margin-bottom:24px;}
.card{background:rgba(255,255,255,0.05);border-radius:15px;padding:22px;border:1px solid rgba(255,255,255,0.1);margin-bottom:20px;}
.card h3{color:#e94560;margin-bottom:12px;}
.stat{display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid rgba(255,255,255,0.05);}
.stat-label{color:#aaa;}.stat-value{font-weight:bold;color:#4ecca3;}
.alert{padding:14px;border-radius:8px;margin-bottom:16px;background:rgba(78,204,163,0.15);border:1px solid #4ecca3;color:#4ecca3;}
.alert-error{background:rgba(233,69,96,0.15);border-color:#e94560;color:#e94560;}
table{width:100%;border-collapse:collapse;margin-top:10px;}
th,td{padding:10px;text-align:right;border-bottom:1px solid rgba(255,255,255,0.1);font-size:.92em;}
th{background:rgba(233,69,96,0.2);color:#e94560;}
input,select{padding:9px;border-radius:8px;border:1px solid #444;background:#000;color:#fff;margin:3px;}
button{padding:9px 14px;background:#e94560;color:#fff;border:none;border-radius:8px;cursor:pointer;margin:3px;}
button.alt{background:#0f3460;}
form.inline{display:inline;}
</style></head><body><div class="container">
<div class="header"><h1>👑 Obeida Trading - لوحة التحكم</h1><p>إدارة كاملة V8.0</p></div>
<div class="nav"><a href="/admin">📊 الرئيسية</a><a href="/admin/users">👥 المستخدمون</a><a href="/admin/codes">🎫 الأكواد</a>
<a href="/admin/signals">📈 الإشارات</a><a href="/admin/settings">⚙️ الإعدادات</a><a href="/admin/logout">🚪 خروج</a></div>
%MSG%
%BODY%
</div></body></html>"""


def web_page(body):
    msg = ""
    if request.args.get('message'):
        msg += f'<div class="alert">{esc(request.args.get("message"))}</div>'
    if request.args.get('error'):
        msg += f'<div class="alert alert-error">{esc(request.args.get("error"))}</div>'
    return WEB_BASE.replace("%MSG%", msg).replace("%BODY%", body)


def csrf_field():
    return f'<input type="hidden" name="_csrf" value="{csrf_token()}">'


@app.route('/')
def home():
    return redirect(url_for('admin_panel') if session.get('logged_in') else url_for('login'))


@app.route('/healthz')
def healthz():
    return "OK", 200


@app.route('/admin/login', methods=['GET', 'POST'])
def login():
    ip = request.headers.get('X-Forwarded-For', request.remote_addr or '?').split(',')[0].strip()
    if request.method == 'POST':
        now = time.time()
        with _login_lock:
            attempts = [t for t in _login_attempts.get(ip, []) if now - t < LOGIN_WINDOW]
            _login_attempts[ip] = attempts
            if len(attempts) >= MAX_LOGIN_ATTEMPTS:
                return render_template_string(ADMIN_LOGIN_HTML, error="محاولات كثيرة، حاول بعد 10 دقائق"), 429
        u = request.form.get('username', '')
        p = request.form.get('password', '')
        pw_ok = secrets.compare_digest(hashlib.sha256(p.encode()).hexdigest(), ADMIN_PASSWORD)
        user_ok = secrets.compare_digest(u.encode(), ADMIN_USERNAME.encode())
        if user_ok and pw_ok:
            with _login_lock:
                _login_attempts.pop(ip, None)
            session.clear()
            session['logged_in'] = True
            audit(ADMIN_ID, "web_login", ip)
            return redirect(url_for('admin_panel'))
        with _login_lock:
            _login_attempts.setdefault(ip, []).append(now)
        return render_template_string(ADMIN_LOGIN_HTML, error="بيانات خاطئة")
    return render_template_string(ADMIN_LOGIN_HTML)


@app.route('/admin/logout')
def admin_logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/admin')
@login_required
def admin_panel():
    st = SubscriptionSystem.get_stats()
    cs = ActivationCodes.get_stats()
    gs = SignalLog.global_stats(7)
    plans = SubscriptionSystem.plan_counts()
    wr = f"{gs['win_rate']}%" if gs['win_rate'] is not None else "—"
    body = f"""
<div class="grid">
<div class="card"><h3>👥 المستخدمون</h3>
<div class="stat"><span class="stat-label">إجمالي</span><span class="stat-value">{st['total_users']}</span></div>
<div class="stat"><span class="stat-label">نشطون</span><span class="stat-value">{st['active_users']}</span></div>
<div class="stat"><span class="stat-label">محظورون</span><span class="stat-value">{st['blocked_users']}</span></div></div>
<div class="card"><h3>🏷️ الباقات</h3>
<div class="stat"><span class="stat-label">Basic</span><span class="stat-value">{plans.get('basic', 0)}</span></div>
<div class="stat"><span class="stat-label">Pro</span><span class="stat-value">{plans.get('pro', 0)}</span></div>
<div class="stat"><span class="stat-label">VIP</span><span class="stat-value">{plans.get('vip', 0)}</span></div></div>
<div class="card"><h3>🎫 الأكواد</h3>
<div class="stat"><span class="stat-label">إجمالي</span><span class="stat-value">{cs['total']}</span></div>
<div class="stat"><span class="stat-label">مستخدمة</span><span class="stat-value">{cs['used']}</span></div>
<div class="stat"><span class="stat-label">متاحة</span><span class="stat-value">{cs['available']}</span></div></div>
<div class="card"><h3>📈 الإشارات (7 أيام)</h3>
<div class="stat"><span class="stat-label">الإجمالي</span><span class="stat-value">{gs['total']}</span></div>
<div class="stat"><span class="stat-label">اليوم</span><span class="stat-value">{gs['today']}</span></div>
<div class="stat"><span class="stat-label">نسبة النجاح</span><span class="stat-value">{wr}</span></div></div>
</div>"""
    return web_page(body)


@app.route('/admin/users', methods=['GET', 'POST'])
@login_required
@post_protected
def admin_web_users():
    if request.method == 'POST':
        try:
            uid = int(request.form.get('uid', '0'))
            action = request.form.get('action', '')
            msg = "تم"
            if action == 'addsub':
                ok, data = SubscriptionSystem.add_subscription(
                    uid, request.form.get('type', 'monthly'), added_by=ADMIN_ID,
                    plan=request.form.get('plan', DEFAULT_PLAN), extend=bool(request.form.get('extend')))
                msg = "تمت إضافة الاشتراك" if ok else str(data)
                if ok:
                    tg_send_sync(uid, f"🎉 تم تفعيل اشتراكك: {data['name']} | {plan_name(data.get('plan'))}")
            elif action == 'revoke':
                SubscriptionSystem.revoke_subscription(uid)
                msg = "تم إلغاء الاشتراك"
            elif action == 'block':
                if is_admin(uid):
                    raise ValueError("لا يمكن حظر أدمن")
                SubscriptionSystem.block_user(uid, "web")
                msg = "تم الحظر"
            elif action == 'unblock':
                SubscriptionSystem.unblock_user(uid)
                msg = "تم فك الحظر"
            elif action == 'points':
                bal = ReferralSystem.adjust_points(uid, int(request.form.get('delta', '0')), 'web')
                msg = f"الرصيد الجديد: {bal}"
            audit(ADMIN_ID, f"web_{action}", f"{uid} {request.form.get('type', '')}")
            return redirect(url_for('admin_web_users', message=msg))
        except Exception as e:
            return redirect(url_for('admin_web_users', error=str(e)[:100]))

    q = request.args.get('q', '').strip()
    users = SubscriptionSystem.search_users(q, 50) if q else SubscriptionSystem.get_all_users(limit=50)
    plan_opts = "".join(f'<option value="{p}">{PLANS[p]["name"]}</option>' for p in PLANS)
    type_opts = "".join(f'<option value="{k}">{v["name"]}</option>' for k, v in SubscriptionSystem.TYPES.items())
    rows = ""
    for u in users:
        uid, uname, fname, created, last_active, blocked, sub_name, sub_end = u
        rows += f"""<tr><td>{uid}</td><td>{esc(uname) or '—'}</td><td>{esc(fname) or '—'}</td>
<td>{esc(sub_name) or '—'}</td><td>{'🚫' if blocked else '✅'}</td><td>
<form class="inline" method="POST">{csrf_field()}<input type="hidden" name="uid" value="{uid}"><input type="hidden" name="action" value="addsub">
<select name="plan">{plan_opts}</select><select name="type">{type_opts}</select>
<label><input type="checkbox" name="extend" value="1">تمديد</label><button>➕</button></form>
<form class="inline" method="POST">{csrf_field()}<input type="hidden" name="uid" value="{uid}"><input type="hidden" name="action" value="revoke"><button class="alt">إلغاء</button></form>
<form class="inline" method="POST">{csrf_field()}<input type="hidden" name="uid" value="{uid}"><input type="hidden" name="action" value="{'unblock' if blocked else 'block'}"><button class="alt">{'فك الحظر' if blocked else 'حظر'}</button></form>
<form class="inline" method="POST">{csrf_field()}<input type="hidden" name="uid" value="{uid}"><input type="hidden" name="action" value="points"><input type="number" name="delta" placeholder="نقاط ±" style="width:90px"><button class="alt">⭐</button></form>
</td></tr>"""
    body = f"""<div class="card"><h3>👥 المستخدمون</h3>
<form method="GET"><input name="q" placeholder="بحث بالـ ID أو الاسم" value="{esc(q)}"><button>🔎 بحث</button></form>
<div style="overflow-x:auto"><table><thead><tr><th>ID</th><th>Username</th><th>الاسم</th><th>الاشتراك</th><th>الحالة</th><th>إجراءات</th></tr></thead><tbody>{rows}</tbody></table></div></div>"""
    return web_page(body)


@app.route('/admin/codes', methods=['GET', 'POST'])
@login_required
@post_protected
def admin_web_codes():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'gen':
            sub_type = request.form.get('type', 'monthly')
            plan = request.form.get('plan', DEFAULT_PLAN)
            count = max(1, min(100, int(request.form.get('count', '1') or 1)))
            results = [ActivationCodes.generate_code(sub_type, ADMIN_ID, plan=plan) for _ in range(count)]
            codes = [r['code'] for r in results if r]
            audit(ADMIN_ID, "web_gen_codes", f"{sub_type} x{len(codes)} {plan}")
            session['last_codes'] = codes
            return redirect(url_for('admin_web_codes', message=f"تم توليد {len(codes)} كود"))
        if action == 'delete':
            ok = ActivationCodes.delete_code(request.form.get('code', '').upper())
            audit(ADMIN_ID, "web_del_code", request.form.get('code', ''))
            return redirect(url_for('admin_web_codes', message="تم الحذف" if ok else "الكود غير موجود أو مستخدم"))

    plan_opts = "".join(f'<option value="{p}">{PLANS[p]["name"]}</option>' for p in PLANS)
    type_opts = "".join(f'<option value="{k}">{v["name"]}</option>' for k, v in ActivationCodes.SUBSCRIPTION_TYPES.items())
    last = session.pop('last_codes', [])
    last_html = ("<div class='card'><h3>🆕 آخر دفعة</h3><pre>" + "\n".join(esc(c) for c in last) + "</pre></div>") if last else ""
    rows = "".join(
        f"""<tr><td>{esc(c)}</td><td>{esc(ActivationCodes.SUBSCRIPTION_TYPES.get(t, {}).get('name', t))}</td><td>{esc(p)}</td>
<td><form class="inline" method="POST">{csrf_field()}<input type="hidden" name="action" value="delete"><input type="hidden" name="code" value="{esc(c)}"><button class="alt">🗑️</button></form></td></tr>"""
        for c, t, _u, _cr, _e, p in ActivationCodes.list_codes(100, True))
    body = f"""{last_html}<div class="card"><h3>➕ توليد أكواد</h3>
<form method="POST">{csrf_field()}<input type="hidden" name="action" value="gen">
<select name="plan">{plan_opts}</select><select name="type">{type_opts}</select>
<input type="number" name="count" value="1" min="1" max="100"><button>توليد</button></form></div>
<div class="card"><h3>📋 الأكواد المتاحة</h3><table><thead><tr><th>الكود</th><th>المدة</th><th>الباقة</th><th></th></tr></thead><tbody>{rows}</tbody></table></div>"""
    return web_page(body)


@app.route('/admin/settings', methods=['GET', 'POST'])
@login_required
@post_protected
def admin_web_settings():
    if request.method == 'POST':
        changed = []
        for key, label, typ, lo, hi in SETTING_META:
            if typ == 'bool':
                val = 1 if request.form.get(key) else 0
            elif typ == 'int':
                try:
                    val = int(request.form.get(key, ''))
                    if not lo <= val <= hi:
                        continue
                except ValueError:
                    continue
            else:
                val = (request.form.get(key) or '')[:300]
            if str(SystemSettings.get(key)) != str(val):
                SystemSettings.set(key, val, updated_by=ADMIN_ID)
                changed.append(key)
        audit(ADMIN_ID, "web_settings", ",".join(changed))
        return redirect(url_for('admin_web_settings', message=f"تم حفظ {len(changed)} إعداد"))
    rows = ""
    for key, label, typ, lo, hi in SETTING_META:
        val = SystemSettings.get(key)
        if typ == 'bool':
            field = f'<input type="checkbox" name="{key}" value="1" {"checked" if val else ""}>'
        elif typ == 'int':
            field = f'<input type="number" name="{key}" value="{esc(val)}" min="{lo}" max="{hi}">'
        else:
            field = f'<input type="text" name="{key}" value="{esc(val)}" style="width:80%">'
        rows += f"<tr><td>{esc(label)}</td><td>{field}</td></tr>"
    body = f"""<div class="card"><h3>⚙️ الإعدادات</h3><form method="POST">{csrf_field()}
<table><tbody>{rows}</tbody></table><button>💾 حفظ</button></form></div>"""
    return web_page(body)


@app.route('/admin/signals')
@login_required
def admin_web_signals():
    rows = SignalLog.all_rows()[-100:][::-1]
    html_rows = "".join(
        f"<tr><td>{r[0]}</td><td>{esc(str(r[1])[:16])}</td><td>{r[2]}</td><td>{esc(r[3])}</td><td>{esc(r[4])}</td>"
        f"<td>{esc(r[6])}</td><td>{r[7]}%</td><td>{r[8]}/{r[9]}</td><td>{esc(r[15]) or '—'}</td></tr>" for r in rows)
    body = f"""<div class="card"><h3>📈 آخر 100 إشارة</h3>
<a href="/admin/export/signals.csv"><button>📥 تصدير CSV</button></a>
<div style="overflow-x:auto"><table><thead><tr><th>#</th><th>الوقت</th><th>المستخدم</th><th>الأصل</th><th>الفريم</th><th>القرار</th><th>الثقة</th><th>النماذج</th><th>النتيجة</th></tr></thead>
<tbody>{html_rows}</tbody></table></div></div>"""
    return web_page(body)


@app.route('/admin/export/signals.csv')
@login_required
def admin_web_export_signals():
    buf = _csv_buffer(["id", "created_at", "user_id", "symbol", "candle", "trade_time", "decision",
                       "confidence", "agreeing", "total_models", "entry", "sl", "tp1", "tp2", "tp3", "outcome"],
                      SignalLog.all_rows(), "signals.csv")
    audit(ADMIN_ID, "web_export", "signals")
    return Response(buf.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=signals.csv'})


# ============================================
# Job Queue
# ============================================
async def post_init(application: Application):
    if application.job_queue:
        jq = application.job_queue
        # نسخ احتياطي (محلي + مشفّر) يومياً 3 صباحاً
        jq.run_daily(daily_backup, time=datetime.strptime("03:00", "%H:%M").time())
        # تذكير الاشتراكات المنتهية (3 أيام / يوم) كل 3 ساعات
        jq.run_repeating(check_expiring_subscriptions, interval=10800, first=60)
        # تقرير يومي للأدمن 06:00 UTC
        jq.run_daily(daily_report, time=datetime.strptime("06:00", "%H:%M").time())
        # تنظيف الصور المؤقتة كل ساعة
        jq.run_repeating(cleanup_job, interval=3600, first=300)
        print("✅ Job Queue initialized")


# ============================================
# main()
# ============================================
def main():
    init_all_dbs()

    application = (
        Application.builder()
        .token(TOKEN)
        .post_init(post_init)
        .build()
    )

    # بوابة الصيانة والحظر تعمل قبل كل المعالجات
    application.add_handler(TypeHandler(Update, gate_handler), group=-1)
    application.add_error_handler(error_handler)

    conv = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CommandHandler("activate", activate_command),
        ],
        states={
            MAIN_MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_main_menu)],
            SETTINGS_CANDLE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_settings_candle)],
            SETTINGS_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_settings_time)],
            ANALYZE_MODE: [
                MessageHandler(filters.PHOTO, handle_image_analysis),
                MessageHandler(filters.TEXT & ~filters.COMMAND, handle_analyze_mode),
            ],
            CHAT_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_chat_message)],
            RECOMMENDATION_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_recommendation)],
            CATEGORY_SELECTION: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_recommendation)],
            SUPPORT_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_support)],
            ACTIVATE_CODE_MODE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_activate_code)],

            # Admin states
            ADMIN_MAIN: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_admin_main)],
            ADMIN_BROADCAST: [MessageHandler((filters.TEXT & ~filters.COMMAND) | filters.PHOTO,
                                             admin_broadcast_send)],
            ADMIN_CHANNELS: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_ch_receive)],
        },
        fallbacks=[
            CommandHandler("start", start),
            CommandHandler("cancel", cancel_command),
            CommandHandler("stop", stop_command),
        ],
    )

    application.add_handler(conv)
    application.add_handler(CallbackQueryHandler(main_callback))

    # أوامر
    application.add_handler(CommandHandler("admin", start_admin))
    application.add_handler(CommandHandler("reply", admin_reply_command))
    application.add_handler(CommandHandler("set_conf", set_conf_command))
    application.add_handler(CommandHandler("add_sub", add_sub_command))
    application.add_handler(CommandHandler("gen_code", gen_code_command))
    application.add_handler(CommandHandler("del_code", del_code_command))
    application.add_handler(CommandHandler("promo", promo_command))
    application.add_handler(CommandHandler("maintenance", maintenance_command))
    application.add_handler(CommandHandler("health", admin_health_command))
    application.add_handler(CommandHandler("account", my_account_command))
    application.add_handler(CommandHandler("referral", referral_command))
    application.add_handler(CommandHandler("prefs", prefs_command))
    application.add_handler(CommandHandler("capital", capital_command))
    application.add_handler(CommandHandler("risk", risk_command))
    application.add_handler(CommandHandler("calc", calc_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("top", top_command))
    application.add_handler(CommandHandler("redeem", redeem_command))

    def run_flask():
        app.telegram_app = application
        app.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(app.loop)
        port = int(os.environ.get('PORT', 5000))
        print(f"🌐 Flask على المنفذ {port}")
        app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False, threaded=True)

    threading.Thread(target=run_flask, daemon=True).start()

    print("🚀 Bot + Flask started V9.0")
    application.run_polling(drop_pending_updates=True)


if __name__ == '__main__':
    if len(sys.argv) >= 4 and sys.argv[1] == '--decrypt':
        # python bot.py --decrypt backups/enc_backup_X.enc output.zip   (مع نفس BACKUP_PASSWORD)
        decrypt_backup(sys.argv[2], sys.argv[3])
        print(f"✅ تم فك التشفير إلى {sys.argv[3]}")
    else:
        main()
