# ================================================================
#  Obeida Trading Bot V10.0 — Part 1/5: Foundation
#  Supabase (PostgreSQL) + طبقة توافق SQLite + إعدادات + Cache
# ================================================================
import asyncio
import base64
import csv
import hashlib
import hmac
import html
import io
import json
import logging
import os
import re
import secrets
import string
import sys
import threading
import time
import traceback
import zipfile
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

import psycopg2
import psycopg2.extras
import pytz
import requests
from PIL import Image, ImageDraw, ImageFont
from flask import Flask, abort, redirect, render_template_string, request, session, url_for
from telegram import (
    InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
    ReplyKeyboardMarkup, Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut
from telegram.ext import (
    Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler,
    ContextTypes, ConversationHandler, MessageHandler, TypeHandler, filters,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("obeida")
logging.getLogger("httpx").setLevel(logging.WARNING)

VERSION = "10.0"
PROMPT_VERSION = "v" + VERSION
START_TIME = time.time()
BOT_BUILD = "2026-12-04"


# ================================================================
# الإعدادات من البيئة
# ================================================================
def _req_env(*names):
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    raise ValueError(f"{' / '.join(names)} مطلوب")


TOKEN = _req_env('TOKEN')
API_KEY = _req_env('MISTRAL_KEY', 'API_KEY')
API_URL = os.environ.get('MISTRAL_URL', "https://codex-relay.codes/v1/chat/completions")
ANALYSIS_MODELS = [m.strip() for m in os.environ.get('ANALYSIS_MODELS', 'gpt-6-astra').split(',') if m.strip()]
MODEL_CHAT = os.environ.get('MODEL_CHAT', 'gpt-6-luna')

DATABASE_URL = _req_env('DATABASE_URL')

IMAGE_CACHE_DIR = os.environ.get('IMAGE_CACHE_DIR', "image_cache")
BACKUP_DIR = os.environ.get('BACKUP_DIR', "backups")
MAX_IMAGE_SIZE = (1600, 1600)
IMAGE_QUALITY = 90
MAX_IMAGE_BYTES = 20 * 1024 * 1024

ADMIN_ID = int(os.environ.get('ADMIN_ID', '6207431030'))
ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'admin')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD')
if not ADMIN_PASSWORD:
    ADMIN_PASSWORD = secrets.token_urlsafe(12)
    print(f"⚠️ ADMIN_PASSWORD غير مضبوط. كلمة مرور مؤقتة للوحة الويب: {ADMIN_PASSWORD}")
SECRET_KEY = os.environ.get('FLASK_SECRET_KEY') or hashlib.sha256(("flask|" + TOKEN).encode()).hexdigest()

# مزود الشارت
CHART_PROVIDER = os.environ.get('CHART_PROVIDER', 'chartimg')  # chartimg | quickchart | screenshotmachine
CHART_API_KEY = os.environ.get('CHART_API_KEY', '')
SCREENSHOT_API_KEY = os.environ.get('SCREENSHOT_API_KEY', '')

RENDER_EXTERNAL_URL = os.environ.get('RENDER_EXTERNAL_URL', '')
COOKIE_SECURE = os.environ.get('COOKIE_SECURE') == '1'

DEFAULT_CHANNELS = {
    'main': '@ObeidaTrading',
    'support': '@Sz2zv',
    'group': '@engtopwin1',
    'news_group': '@engtopwin1',
    'backup': '',
}

for _d in (IMAGE_CACHE_DIR, BACKUP_DIR):
    os.makedirs(_d, exist_ok=True)


# ================================================================
# الثوابت المشتركة
# ================================================================
CANDLE_SPEEDS = ["S5", "S10", "S15", "S30", "M1", "M2", "M3", "M5", "M10", "M15", "M30", "H1", "H4", "D1", "W1"]
TRADE_TIMES = ["قصير (1m-15m)", "متوسط (4h-Daily)", "طويل (Weekly-Monthly)"]
DURATION_LABELS = {
    TRADE_TIMES[0]: ("صفقة قصيرة المدى (1-15 دقيقة)", "Short-term (1-15 min)"),
    TRADE_TIMES[1]: ("صفقة متوسطة المدى (4 ساعات - يومي)", "Mid-term (4h - Daily)"),
    TRADE_TIMES[2]: ("صفقة طويلة المدى (أسبوعي - شهري)", "Long-term (Weekly - Monthly)"),
}
FRAME_RANK = {f: i for i, f in enumerate(CANDLE_SPEEDS)}
TV_INTERVALS = {"S5": "5S", "S10": "10S", "S15": "15S", "S30": "30S", "M1": "1", "M2": "2", "M3": "3",
                "M5": "5", "M10": "10", "M15": "15", "M30": "30", "H1": "60", "H4": "240", "D1": "D", "W1": "W"}

# حالات ConversationHandler — 24 حالة
(
    MAIN_MENU, SETTINGS_HUB, SETTINGS_CANDLE, SETTINGS_TIME, SETTINGS_MODE, SETTINGS_TZ, SETTINGS_LANG, SETTINGS_CALC,
    CHAT_MODE, ANALYZE_CAT, ANALYZE_ASSET, ANALYZE_MODE, RECOMMENDATION_MODE, CATEGORY_SELECTION,
    SUPPORT_MODE, ACTIVATE_CODE_MODE, CALC_CAPITAL, CALC_RISK, CALC_ENTRY, CALC_SL,
    STORE_MENU, STORE_BUY, AUTO_MENU, HELP_MENU, ADMIN_MAIN,
) = range(25)

# الباقات
DEFAULT_PLAN = 'pro'
PLANS = {
    'basic': {'ar': 'Basic 🥉', 'en': 'Basic 🥉', 'mtf': 1, 'draw': False, 'priority': 1},
    'pro': {'ar': 'Pro 🥈', 'en': 'Pro 🥈', 'mtf': 2, 'draw': True, 'priority': 2},
    'vip': {'ar': 'VIP 🥇', 'en': 'VIP 🥇', 'mtf': 3, 'draw': True, 'priority': 3},
    'trial': {'ar': 'تجريبي 🎁', 'en': 'Trial 🎁', 'mtf': 1, 'draw': False, 'priority': 0},
}


def plan_name(plan, lang='ar'):
    return PLANS.get(plan or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])['en' if lang == 'en' else 'ar']


# أنواع الاشتراكات — 3 ساعات، يوم، أسبوع، أسبوعان، شهر، سنة، مدى الحياة
SUBSCRIPTION_TYPES = {
    'trial3h': {'name': 'تجريبي 3 ساعات', 'duration': 3 * 3600},
    'daily': {'name': 'يوم', 'duration': 86400},
    'weekly': {'name': 'أسبوع', 'duration': 604800},
    'biweekly': {'name': 'أسبوعان', 'duration': 14 * 86400},
    'monthly': {'name': 'شهر', 'duration': 2592000},
    'yearly': {'name': 'سنة', 'duration': 31536000},
    'lifetime': {'name': 'مدى الحياة', 'duration': -1},
}
SUB_BUTTONS = [('trial3h', '⏱ 3 ساعات'), ('daily', '📅 يوم'), ('weekly', '📆 أسبوع'),
               ('biweekly', '📆 أسبوعان'), ('monthly', '🗓️ شهر'), ('lifetime', '♾️ مدى الحياة')]

# مكافآت الإحالة
REFERRAL_TIERS = [(5, 'points', 10), (10, 'points', 25), (25, 'points', 75), (50, 'days', 7)]


# ================================================================
# إعدادات النظام — default لكل مفتاح
# ================================================================
SETTINGS_META = {
    'analysis_requires_subscription': ('bool', '🔒 التحليل يتطلب اشتراكاً', 0, 1, 1),
    'channel_auto_post': ('bool', '📢 النشر التلقائي بالقناة', 0, 1, 0),
    'channel_min_confidence': ('int', '📊 حد الثقة للنشر %', 0, 100, 85),
    'support_enabled': ('bool', '🆘 الدعم الفني', 0, 1, 1),
    'maintenance': ('bool', '🛠 وضع الصيانة', 0, 1, 0),
    'maintenance_message': ('text', '📝 رسالة الصيانة', 0, 0, '🛠 البوت تحت الصيانة حالياً، نعود قريباً.'),
    'rate_limit_per_minute': ('int', '⏱ حد الطلبات/دقيقة', 1, 300, 30),
    'referral_points': ('int', '👥 نقاط الإحالة', 0, 1000, 1),
    'analysis_points': ('int', '⭐ نقاط لكل تحليل', 0, 100, 0),
    'chat_points': ('int', '⭐ نقاط لكل دردشة', 0, 100, 0),
    'redeem_hour_cost': ('int', '🎁 نقاط الساعة (استبدال)', 1, 100000, 20),
    'trial_points_cost': ('int', '🎁 نقاط كود 3 ساعات', 1, 10000, 5),
    'news_warning_minutes': ('int', '📰 نافذة تحذير الأخبار (دقيقة)', 5, 240, 45),
    'daily_report_hour_utc': ('int', '🕘 ساعة التقرير اليومي (UTC)', 0, 23, 18),
    'limit_basic_analyses': ('int', '🥉 تحليلات Basic/يوم (-1 بلا حد)', -1, 10000, 5),
    'limit_pro_analyses': ('int', '🥈 تحليلات Pro/يوم', -1, 10000, 20),
    'limit_vip_analyses': ('int', '🥇 تحليلات VIP/يوم', -1, 10000, 100),
    'limit_basic_chat': ('int', '🥉 دردشات Basic/يوم', -1, 10000, 10),
    'limit_pro_chat': ('int', '🥈 دردشات Pro/يوم', -1, 10000, 50),
    'limit_vip_chat': ('int', '🥇 دردشات VIP/يوم', -1, 10000, -1),
    'limit_basic_recs': ('int', '🥉 توصيات Basic/يوم', -1, 10000, 10),
    'limit_pro_recs': ('int', '🥈 توصيات Pro/يوم', -1, 10000, 40),
    'limit_vip_recs': ('int', '🥇 توصيات VIP/يوم', -1, 10000, 200),
    'free_analyses_allowed': ('int', '🎁 تحليلات مجانية (سماح إداري)', 0, 100, 0),
    'free_chats_allowed': ('int', '🎁 دردشات مجانية (سماح إداري)', 0, 100, 0),
    'channel_approval': ('bool', '📝 اعتماد الأدمن قبل النشر بالقناة', 0, 1, 1),
    'approval_ttl_min': ('int', '⏳ مهلة الاعتماد (دقيقة)', 1, 240, 15),
    'channel_daily_report': ('bool', '📊 تقرير النتائج اليومي بالقناة', 0, 1, 1),
    'channel_report_hour_utc': ('int', '🕗 ساعة تقرير القناة (UTC)', 0, 23, 20),
    'no_trade_filter': ('int', '🚫 فلتر عدم التداول (0=إيقاف 1=تحذير 2=منع)', 0, 2, 2),
    'dead_market_ratio_pct': ('int', '😴 حد «السوق الميت» % من التقلب المعتاد', 10, 100, 50),
    'news_group_only': ('bool', '📰 الأخبار في المجموعة فقط', 0, 1, 1),
    'session_alerts_channel': ('bool', '🌐 تنبيهات الجلسات بالقناة', 0, 1, 1),
    'autosignal_enabled': ('bool', '🤖 التوصيات الآلية', 0, 1, 1),
    'autosignal_min_interval': ('int', '⏱ أقل مدة بين إشارتين (دقيقة)', 1, 240, 5),
    'autosignal_max_interval': ('int', '⏱ أكبر مدة بين إشارتين (دقيقة)', 5, 1440, 240),
    'contest_default_hours': ('int', '🏆 مدة المسابقة الافتراضية (ساعة)', 1, 168, 10),
    'price_trial3h': ('int', '💵 سعر 3 ساعات (USDT)', 0, 1000, 0),
    'price_daily': ('int', '💵 سعر يوم (USDT)', 0, 1000, 3),
    'price_weekly': ('int', '💵 سعر أسبوع (USDT)', 0, 1000, 10),
    'price_biweekly': ('int', '💵 سعر أسبوعان (USDT)', 0, 1000, 18),
    'price_monthly': ('int', '💵 سعر شهر (USDT)', 0, 1000, 30),
    'price_yearly': ('int', '💵 سعر سنة (USDT)', 0, 1000, 300),
    'price_lifetime': ('int', '💵 سعر مدى الحياة (USDT)', 0, 10000, 500),
    'store_usdt_address': ('text', '💳 عنوان USDT (TRC20)', 0, 0, ''),
    'store_network': ('text', '🌐 شبكة الدفع', 0, 0, 'TRC20'),
}
DEFAULT_SETTINGS = {k: v[4] for k, v in SETTINGS_META.items()}


# ================================================================
# العملات — العربي + TradingView + Yahoo
# ================================================================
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
    "سلع وطاقة 🕯️": ["Gold (OTC)", "Silver (OTC)", "UKOIL (OTC)", "USOIL (OTC)", "Natural Gas (OTC)"],
    "أسهم الشركات 🍎": [
        "Apple (OTC)", "Amazon (OTC)", "Google (OTC)", "Facebook (OTC)",
        "Microsoft (OTC)", "Tesla (OTC)", "Netflix (OTC)", "Intel (OTC)",
    ],
}
CATEGORIES_EN = {
    "أزواج العملات 🏛️": "Forex Pairs 🏛️",
    "مؤشرات الأسواق 📊": "Market Indices 📊",
    "سلع وطاقة 🕯️": "Commodities & Energy 🕯️",
    "أسهم الشركات 🍎": "Stocks 🍎",
}
ASSET_AR = {
    "Gold (OTC)": "ذهب", "Silver (OTC)": "فضة", "UKOIL (OTC)": "نفط برنت", "USOIL (OTC)": "نفط خفيف",
    "Natural Gas (OTC)": "غاز طبيعي",
    "EUR/USD (OTC)": "يورو/دولار", "GBP/USD (OTC)": "جنيه/دولار", "USD/JPY (OTC)": "دولار/ين",
    "USD/CHF (OTC)": "دولار/فرنك", "AUD/USD (OTC)": "أسترالي/دولار", "USD/CAD (OTC)": "دولار/كندي",
    "NZD/USD (OTC)": "نيوزلندي/دولار", "EUR/GBP (OTC)": "يورو/جنيه", "EUR/JPY (OTC)": "يورو/ين",
    "GBP/JPY (OTC)": "جنيه/ين", "EUR/CHF (OTC)": "يورو/فرنك", "AUD/JPY (OTC)": "أسترالي/ين",
    "S&P 500 (OTC)": "S&P 500", "Dow Jones (OTC)": "داو جونز", "Nasdaq 100 (OTC)": "ناسداك 100",
    "DAX 40 (OTC)": "داكس 40", "CAC 40 (OTC)": "كاك 40", "FTSE 100 (OTC)": "فوتسي 100",
    "Apple (OTC)": "أبل", "Amazon (OTC)": "أمازون", "Google (OTC)": "جوجل", "Facebook (OTC)": "فيسبوك",
    "Microsoft (OTC)": "مايكروسوفت", "Tesla (OTC)": "تسلا", "Netflix (OTC)": "نتفليكس", "Intel (OTC)": "إنتل",
}
TRADINGVIEW_SYMBOLS = {
    "EUR/USD (OTC)": "FX:EURUSD", "GBP/USD (OTC)": "FX:GBPUSD", "USD/JPY (OTC)": "FX:USDJPY",
    "USD/CHF (OTC)": "FX:USDCHF", "AUD/USD (OTC)": "FX:AUDUSD", "USD/CAD (OTC)": "FX:USDCAD",
    "NZD/USD (OTC)": "FX:NZDUSD", "EUR/GBP (OTC)": "FX:EURGBP", "EUR/JPY (OTC)": "FX:EURJPY",
    "GBP/JPY (OTC)": "FX:GBPJPY", "EUR/CHF (OTC)": "FX:EURCHF", "AUD/JPY (OTC)": "FX:AUDJPY",
    "S&P 500 (OTC)": "SP:SPX", "Dow Jones (OTC)": "DJ:DJI", "Nasdaq 100 (OTC)": "NASDAQ:NDX",
    "DAX 40 (OTC)": "GER30", "CAC 40 (OTC)": "FRA40", "FTSE 100 (OTC)": "UK100",
    "Gold (OTC)": "TVC:GOLD", "Silver (OTC)": "TVC:SILVER", "UKOIL (OTC)": "TVC:UKOIL",
    "USOIL (OTC)": "TVC:USOIL", "Natural Gas (OTC)": "TVC:NATGAS",
    "Apple (OTC)": "NASDAQ:AAPL", "Amazon (OTC)": "NASDAQ:AMZN", "Google (OTC)": "NASDAQ:GOOGL",
    "Facebook (OTC)": "NASDAQ:META", "Microsoft (OTC)": "NASDAQ:MSFT", "Tesla (OTC)": "NASDAQ:TSLA",
    "Netflix (OTC)": "NASDAQ:NFLX", "Intel (OTC)": "NASDAQ:INTC",
}

# Yahoo — بيانات حقيقية مجانية
ASSET_MAP = {
    "S&P 500 (OTC)": ("^GSPC", "SPX"), "Dow Jones (OTC)": ("^DJI", "DJI"), "Nasdaq 100 (OTC)": ("^NDX", "NDX"),
    "DAX 40 (OTC)": ("^GDAXI", "DAX"), "CAC 40 (OTC)": ("^FCHI", "CAC"), "FTSE 100 (OTC)": ("^FTSE", "FTSE"),
    "Gold (OTC)": ("GC=F", "XAU/USD"), "Silver (OTC)": ("SI=F", "XAG/USD"), "UKOIL (OTC)": ("BZ=F", "XBR/USD"),
    "USOIL (OTC)": ("CL=F", "WTI/USD"), "Natural Gas (OTC)": ("NG=F", "NG/USD"),
    "Apple (OTC)": ("AAPL", "AAPL"), "Amazon (OTC)": ("AMZN", "AMZN"), "Google (OTC)": ("GOOGL", "GOOGL"),
    "Facebook (OTC)": ("META", "META"), "Microsoft (OTC)": ("MSFT", "MSFT"), "Tesla (OTC)": ("TSLA", "TSLA"),
    "Netflix (OTC)": ("NFLX", "NFLX"), "Intel (OTC)": ("INTC", "INTC"),
}
try:
    for _k, _v in json.loads(os.environ.get('MARKET_SYMBOL_OVERRIDES', '{}')).items():
        ASSET_MAP[_k] = (_v.get('yahoo'), _v.get('twelve'))
except Exception:
    log.warning("MARKET_SYMBOL_OVERRIDES غير صالح")

FX_CCY = {'USD', 'EUR', 'GBP', 'JPY', 'CHF', 'AUD', 'CAD', 'NZD', 'CNY',
          'TRY', 'MXN', 'ZAR', 'SGD', 'HKD', 'NOK', 'SEK', 'PLN'}
CRYPTO_CCY = {'BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'ADA', 'DOGE', 'LTC'}

YAHOO_INTERVAL = {'S5': ('1m', '1d', 1), 'S10': ('1m', '1d', 1), 'S15': ('1m', '1d', 1), 'S30': ('1m', '1d', 1),
                  'M1': ('1m', '1d', 1), 'M2': ('2m', '1d', 1), 'M3': ('1m', '1d', 3), 'M5': ('5m', '5d', 1),
                  'M10': ('5m', '5d', 2), 'M15': ('15m', '5d', 1), 'M30': ('30m', '5d', 1), 'H1': ('60m', '1mo', 1),
                  'H4': ('60m', '1mo', 4), 'D1': ('1d', '6mo', 1), 'W1': ('1wk', '2y', 1)}
TWELVE_INTERVAL = {'S5': ('1min', 1), 'S10': ('1min', 1), 'S15': ('1min', 1), 'S30': ('1min', 1), 'M1': ('1min', 1),
                   'M2': ('1min', 2), 'M3': ('1min', 3), 'M5': ('5min', 1), 'M10': ('5min', 2), 'M15': ('15min', 1),
                   'M30': ('30min', 1), 'H1': ('1h', 1), 'H4': ('4h', 1), 'D1': ('1day', 1), 'W1': ('1week', 1)}

TIMEZONES = ["Asia/Gaza", "Asia/Riyadh", "Africa/Cairo", "Asia/Dubai", "Asia/Amman", "Asia/Baghdad",
             "Asia/Kuwait", "Asia/Qatar", "Africa/Algiers", "Africa/Casablanca", "Africa/Tunis",
             "Europe/Istanbul", "Europe/London", "Europe/Paris", "America/New_York", "UTC"]


def asset_name(sym, lang='ar'):
    if lang == 'ar':
        return ASSET_AR.get(sym, sym)
    return sym


def category_name(cat, lang='ar'):
    return CATEGORIES_EN.get(cat, cat) if lang == 'en' else cat


# ================================================================
# الأزرار والرسائل (ثنائي اللغة)
# ================================================================
K = {
    'analyze': ("📊 تحليل صورة", "📊 Analyze Chart"),
    'recommend': ("📈 توصية", "📈 Signal"),
    'chat': ("💬 دردشة", "💬 Chat"),
    'settings': ("⚙️ الإعدادات", "⚙️ Settings"),
    'account': ("👤 حسابي", "👤 My Account"),
    'support': ("🆘 الدعم الفني", "🆘 Support"),
    'admin': ("👑 لوحة الأدمن", "👑 Admin Panel"),
    'activate': ("🔑 تفعيل اشتراك", "🔑 Activate"),
    'channel': ("📢 القناة", "📢 Channel"),
    'store': ("🛒 المتجر", "🛒 Store"),
    'autosignal': ("🤖 توصية آلية", "🤖 Auto Signal"),
    'contest': ("🏆 مسابقة", "🏆 Contest"),
    'help': ("📖 المساعدة", "📖 Help"),
    'home': ("🏠 القائمة الرئيسية", "🏠 Main Menu"),
    'back': ("🔙 رجوع", "🔙 Back"),
    'cancel': ("❌ إلغاء", "❌ Cancel"),
    'stopchat': ("🛑 إيقاف الدردشة", "🛑 Stop Chat"),
    'calc': ("🧮 حاسبة الحجم", "🧮 Position Calc"),
    'redeem': ("🎁 استبدال النقاط", "🎁 Redeem Points"),
    'top': ("🏆 المتصدرون", "🏆 Leaderboard"),
    'history': ("📜 سجل إشاراتي", "📜 My Signals"),
    'referral': ("👥 الإحالة", "👥 Referral"),
    'skip': ("⏭ تحليل عام", "⏭ Generic analysis"),
    'set_candle': ("⏱ الشموع والمدة", "⏱ Candles & Duration"),
    'set_mode': ("🛡️ وضع التحليل", "🛡️ Analysis Mode"),
    'set_tz': ("🌍 المنطقة الزمنية", "🌍 Timezone"),
    'set_lang': ("🌐 اللغة", "🌐 Language"),
    'set_calc': ("🧮 إعدادات الحاسبة", "🧮 Calculator Defaults"),
    'mode_normal': ("⚖️ عادي", "⚖️ Normal"),
    'mode_caution': ("🛡️ حذر", "🛡️ Cautious"),
}

ADMIN_BUTTONS = [
    "📊 الإحصائيات", "👥 المستخدمين", "🎫 أكواد التفعيل", "⚙️ إعدادات النظام", "📢 القنوات",
    "📨 إذاعة", "🆘 التذاكر", "📜 سجل العمليات", "🛠 النظام", "🏆 المسابقات", "🤖 التوصيات الآلية",
]


def kl(key, lang='ar'):
    return K[key][1 if lang == 'en' else 0]


def is_btn(text, key):
    return text in K[key]


M = {
    'welcome_sub': ("🚀 **Obeida Trading V{v}**\n\n✅ اشتراكك: {plan} — {name}\n🕐 الجلسة: {session}\n📊 التقلب: {vol}\n\nاختر من القائمة:",
                    "🚀 **Obeida Trading V{v}**\n\n✅ Subscription: {plan} — {name}\n🕐 Session: {session}\n📊 Volatility: {vol}\n\nChoose from the menu:"),
    'welcome_locked': ("🚀 **Obeida Trading V{v}**\n\n⚠️ **ليس لديك اشتراك نشط**\n\n🛒 اشترِ من المتجر أو فعّل كوداً أو تواصل مع الإدارة.\n🕐 الجلسة: {session}\n\nاختر:",
                       "🚀 **Obeida Trading V{v}**\n\n⚠️ **No active subscription**\n\n🛒 Buy from the Store, activate a code, or contact support.\n🕐 Session: {session}\n\nChoose:"),
    'welcome_updated': ("🚀 **تحديث جديد V{v}**\n\nأضفنا ميزات جديدة: المتجر، المسابقات، التوصيات الآلية.\n\nأرسل /help للاستكشاف.",
                        "🚀 **New update V{v}**\n\nNew: Store, Contests, Auto-Signals.\n\nSend /help to explore."),
    'need_sub': ("⚠️ **هذه الميزة للمشتركين فقط**\n\n🛒 اشترِ من المتجر أو فعّل كوداً.", "⚠️ **Subscribers only**\n\n🛒 Buy from the Store or activate a code."),
    'rate_limited': ("⚠️ طلبات كثيرة. انتظر دقيقة.", "⚠️ Too many requests. Wait a minute."),
    'main_menu': ("🏠 القائمة الرئيسية:", "🏠 Main menu:"),
    'pick_cat': ("📊 **اختر قسم الأصل** (أو تحليل عام):", "📊 **Choose the asset category** (or generic analysis):"),
    'pick_asset': ("📍 {cat}\nاختر الأصل (أو اكتب الرمز يدوياً):", "📍 {cat}\nChoose the asset (or type the symbol):"),
    'send_chart': ("📊 **جاهز للتحليل**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 أرسل صورة الشارت:",
                   "📊 **Ready**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 Send the chart image:"),
    'another_chart': ("🔽 أرسل صورة أخرى أو ارجع.", "🔽 Send another image or go back."),
    'send_image': ("📤 أرسل صورة الشارت.", "📤 Send the chart image."),
    'analyzing': ("🧠 **جاري تحليل الشارت...**\n⏳ 10-30 ثانية", "🧠 **Analyzing the chart...**\n⏳ 10-30 seconds"),
    'sub_required': ("⚠️ التحليل للمشتركين فقط.\n\n🛒 اشترِ من المتجر: /store", "⚠️ Analysis is for subscribers only.\n\n🛒 Buy: /store"),
    'daily_limit': ("⛔ بلغت حدك اليومي ({limit} {what}) لباقة {plan}.\nيتجدد غداً (UTC).", "⛔ Daily limit reached ({limit} {what}) for {plan}.\nResets tomorrow (UTC)."),
    'feature_off': ("🚧 هذه الميزة غير متاحة لك حالياً.", "🚧 This feature is not available to you right now."),
    'analyzing_rec': ("📈 **جاري إعداد التوصية...**\n⏳ 10-30 ثانية", "📈 **Preparing the signal...**\n⏳ 10-30 seconds"),
    'blocked': ("🚫 حسابك محظور. تواصل مع الإدارة.", "🚫 Your account is blocked. Contact support."),
    'img_fail': ("❌ فشل قراءة الصورة. حاول مرة أخرى.", "❌ Could not read the image. Try again."),
    'img_invalid': ("⚠️ الصورة غير صالحة للتحليل.\nأرسل لقطة أوضح تظهر فيها الشموع والأسعار والوقت.", "⚠️ The image is not valid.\nSend a clearer screenshot with candles, prices and time."),
    'img_too_big': ("⚠️ الصورة كبيرة جداً (الحد 20 ميجا).", "⚠️ Image too large (20MB max)."),
    'err_auth': ("❌ خطأ في مفتاح مزوّد الذكاء الاصطناعي. تم إبلاغ الإدارة.", "❌ AI provider key error. Admin notified."),
    'err_quota': ("❌ رصيد مزوّد الذكاء الاصطناعي منتهٍ. تم إبلاغ الإدارة.", "❌ AI provider quota exhausted. Admin notified."),
    'err_rate': ("⏳ المزوّد مشغول. أعد المحاولة بعد قليل.", "⏳ Provider busy. Try again shortly."),
    'err_server': ("⚠️ خطأ مؤقت من المزوّد. أعد المحاولة.", "⚠️ Temporary provider error. Try again."),
    'err_network': ("⚠️ مشكلة اتصال. أعد المحاولة.", "⚠️ Network problem. Try again."),
    'err_empty': ("⚠️ رد فارغ. أعد المحاولة.", "⚠️ Empty model response. Try again."),
    'err_bad': ("⚠️ الطلب غير مقبول. جرّب صورة أخرى.", "⚠️ Request rejected. Try another."),
    'err_unknown': ("❌ تعذر إكمال العملية حالياً.", "❌ Could not complete the operation."),
    'act_prompt': ("🔑 **تفعيل الاشتراك**\n\nأرسل كود التفعيل:\nمثال: `OBEIDA-XXXX-XXXX`", "🔑 **Activate**\n\nSend your code:\nExample: `OBEIDA-XXXX-XXXX`"),
    'act_ok': ("🎉 **تم التفعيل!**\n\n💎 {plan}\n⏳ {name}\n📅 ينتهي: {end}\n✅ `{code}`", "🎉 **Activated!**\n\n💎 {plan}\n⏳ {name}\n📅 Ends: {end}\n✅ `{code}`"),
    'act_locked': ("⛔ محاولات خاطئة كثيرة. انتظر {m} دقيقة.", "⛔ Too many wrong attempts. Wait {m} min."),
    'act_retry': ("{msg}\n\nأعد المحاولة.", "{msg}\n\nTry again."),
    'promo_days': ("🎁 +{n} يوم. ينتهي: {end}", "🎁 +{n} day(s). Ends: {end}"),
    'promo_points': ("🎁 +{n} نقطة.", "🎁 +{n} points."),
    'promo_percent': ("🎟 خصم {n}% محفوظ.", "🎟 {n}% discount saved."),
    'promo_bad': ("❌ كود غير صالح أو مستخدم.", "❌ Invalid or used code."),
    'settings_hub': ("⚙️ **الإعدادات**\n\n⏱ {candle} | 🎯 {tt}\n{mode}\n🌍 {tz}\n🌐 {lng}\n🧮 {calc}", "⚙️ **Settings**\n\n⏱ {candle} | 🎯 {tt}\n{mode}\n🌍 {tz}\n🌐 {lng}\n🧮 {calc}"),
    'candle_prompt': ("⏱ اختر سرعة الشموع:", "⏱ Choose candle speed:"),
    'time_prompt': ("✅ {c}\n\n🎯 اختر مدة الصفقة:", "✅ {c}\n\n🎯 Choose trade duration:"),
    'saved': ("✅ تم الحفظ.", "✅ Saved."),
    'bad_choice': ("❌ خيار غير صحيح.", "❌ Invalid choice."),
    'mode_prompt': ("🛡️ اختر وضع التحليل:", "🛡️ Choose analysis mode:"),
    'tz_prompt': ("🌍 اختر منطقتك الزمنية.\nالحالية: {cur}", "🌍 Pick your timezone.\nCurrent: {cur}"),
    'tz_bad': ("❌ منطقة غير معروفة.", "❌ Unknown timezone."),
    'lang_prompt': ("🌐 اختر اللغة / Choose language:", "🌐 Choose language / اختر اللغة:"),
    'calc_prompt': ("🧮 **إعدادات الحاسبة**\n\n💰 رأس المال: {cap}\n⚠️ نسبة المخاطرة: {risk}%\n\nسنحسب حجم الصفقة تلقائياً في كل تحليل.", "🧮 **Calculator**\n\n💰 Capital: {cap}\n⚠️ Risk: {risk}%\n\nSize will be auto-computed per signal."),
    'calc_cap_set': ("💰 أرسل رأس المال (مثال: 1000):", "💰 Enter capital (e.g., 1000):"),
    'calc_risk_set': ("⚠️ أرسل نسبة المخاطرة % (مثال: 1):", "⚠️ Enter risk % (e.g., 1):"),
    'chat_prompt': ("💬 **وضع الدردشة**\n\nأرسل سؤالك:", "💬 **Chat mode**\n\nSend your question:"),
    'chat_only_sub': ("⚠️ الدردشة للمشتركين فقط.", "⚠️ Chat is for subscribers only."),
    'chat_limit': ("⛔ بلغت حد الدردشة اليومي ({limit}).", "⛔ Daily chat limit reached ({limit})."),
    'thinking': ("🤔 أفكر...", "🤔 Thinking..."),
    'chat_err': ("❌ تعذر الرد. أعد المحاولة.", "❌ Could not reply. Try again."),
    'rec_menu': ("📈 **التوصيات**\n\nاختر القسم:", "📈 **Signals**\n\nChoose a category:"),
    'rec_pick': ("📍 {cat}\nاختر الأصل:", "📍 {cat}\nChoose the asset:"),
    'rec_fetch': ("📸 سحب شارت {symbol} ({frame})...", "📸 Fetching {symbol} chart ({frame})..."),
    'rec_fail': ("❌ فشل سحب الشارت. حاول لاحقاً.", "❌ Could not fetch the chart. Try later."),
    'rec_next': ("🔽 اختر قسماً آخر:", "🔽 Choose another category:"),
    'unknown': ("❌ خيار غير معروف.", "❌ Unknown option."),
    'support_prompt': ("🆘 **الدعم**\n\nأرسل رسالتك:", "🆘 **Support**\n\nSend your message:"),
    'support_off': ("⚠️ الدعم معطل.", "⚠️ Support disabled."),
    'support_sent': ("✅ تم إرسال رسالتك (#{tid}).", "✅ Sent (#{tid})."),
    'channel_txt': ("📢 **قناتنا:**\n\n{ch}\n🔗 {url}", "📢 **Channel:**\n\n{ch}\n🔗 {url}"),
    'account': ("👤 **حسابك**\n\n🆔 `{uid}`\n📛 {name}\n🔗 @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 {sub}{end}\n📈 اليوم: {au}/{al} | 📉 {ru}/{rl} | 💬 {cu}/{cl}\n━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {an} | 💬 دردشات: {ch}\n🎯 إشارات: ✅{w} ❌{l} ➖{d} | {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ نقاط: **{pts}** | 👥 إحالات: **{refs}**\n{disc}",
                "👤 **Account**\n\n🆔 `{uid}`\n📛 {name}\n🔗 @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 {sub}{end}\n📈 Today: {au}/{al} | 📉 {ru}/{rl} | 💬 {cu}/{cl}\n━━━━━━━━━━━━━━━━━━\n📊 Analyses: {an} | 💬 Chats: {ch}\n🎯 Signals: ✅{w} ❌{l} ➖{d} | {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ Points: **{pts}** | 👥 Referrals: **{refs}**\n{disc}"),
    'referral': ("👥 **الإحالة**\n\n⭐ نقاطك: {pts}\n👥 إحالاتك: {refs}\n🎁 مكافأة الإحالة: {rp} نقطة\n🎁 كود 3 ساعات = {tc} نقطة\n\n🏅 **المكافآت:**\n{tiers}\n\n🔗 رابطك:\n`{link}`",
                 "👥 **Referral**\n\n⭐ Points: {pts}\n👥 Referrals: {refs}\n🎁 Per-referral: {rp} pt\n🎁 3h code = {tc} pt\n\n🏅 **Tiers:**\n{tiers}\n\n🔗 Your link:\n`{link}`"),
    'redeem': ("🎁 **استبدال النقاط**\n\n⭐ رصيدك: {pts}\n⏱ كود 3 ساعات = {tc} نقطة\n💱 ساعة اشتراك = {cost} نقطة",
               "🎁 **Redeem**\n\n⭐ Balance: {pts}\n⏱ 3h code = {tc} pts\n💱 1h subscription = {cost} pts"),
    'redeem_ok': ("✅ استبدلت {cost} نقطة بـ {hours} ساعة. ينتهي: {end}", "✅ Redeemed {cost} pts for {hours}h. Ends: {end}"),
    'redeem_fail': ("❌ رصيدك غير كافٍ.", "❌ Not enough points."),
    'redeem_code_ok': ("✅ تم توليد كود 3 ساعات: `{code}`", "✅ 3h code generated: `{code}`"),
    'top_title': ("🏆 **المتصدرون — {kind}**\n━━━━━━━━━━━━━━━━━━\n", "🏆 **Leaderboard — {kind}**\n━━━━━━━━━━━━━━━━━━\n"),
    'top_empty': ("لا توجد بيانات.", "No data."),
    'calc_result': ("🧮 **نتيجة الحاسبة**\n━━━━━━━━━━━━━━━━━━\n💰 رأس المال: {cap}\n⚠️ المخاطرة: {risk}% = {amt}\n📍 الدخول: {entry} | 🛑 {sl}\n📏 المسافة: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 {units} وحدة ≈ {lots} لوت\n{tps}\n⚠️ تقريبي حسب الزوج.",
                   "🧮 **Result**\n━━━━━━━━━━━━━━━━━━\n💰 Capital: {cap}\n⚠️ Risk: {risk}% = {amt}\n📍 Entry: {entry} | 🛑 {sl}\n📏 Distance: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 {units} units ≈ {lots} lots\n{tps}\n⚠️ Approximate."),
    'history_empty': ("لا توجد إشارات.", "No signals."),
    'history_title': ("📜 **آخر إشاراتك**\n━━━━━━━━━━━━━━━━━━\n", "📜 **Recent signals**\n━━━━━━━━━━━━━━━━━━\n"),
    'copy_hdr': ("📋 **انسخ:**\n\n{t}", "📋 **Copy:**\n\n{t}"),
    'expiry_3d': ("⏳ اشتراكك ({name}) ينتهي خلال {h} ساعة ({end}).\n🔑 /activate", "⏳ Subscription ({name}) ends in {h}h ({end}).\n🔑 /activate"),
    'expiry_1d': ("⚠️ اشتراكك ({name}) ينتهي خلال {h} ساعة!\n📅 {end}\n🔑 /activate", "⚠️ Subscription ({name}) ends in {h}h!\n📅 {end}\n🔑 /activate"),
    'expired': ("⌛ انتهى اشتراكك. /activate", "⌛ Expired. /activate"),
    'news_warn': ("📰 **خبر:** {cur} «{title}» بعد {m} دقيقة.", "📰 **News:** {cur} «{title}» in {m} min."),
    'news_past': ("📰 **خبر:** {cur} «{title}» قبل {m} دقيقة.", "📰 **News:** {cur} «{title}» {m} min ago."),
    'store_title': ("🛒 **المتجر**\n\n💳 الدفع: USDT ({net})\n📍 `{addr}`\n\nاختر الباقة:",
                    "🛒 **Store**\n\n💳 Payment: USDT ({net})\n📍 `{addr}`\n\nChoose a plan:"),
    'store_pick_type': ("💎 {plan}\n\nاختر المدة:", "💎 {plan}\n\nChoose duration:"),
    'store_order': ("🧾 **الطلب #{oid}**\n\n💎 {plan} — {name}\n💵 {amount} USDT ({net})\n\n📍 أرسل المبلغ إلى:\n`{addr}`\n\nثم أرسل TX Hash للتحقق.",
                    "🧾 **Order #{oid}**\n\n💎 {plan} — {name}\n💵 {amount} USDT ({net})\n\n📍 Send to:\n`{addr}`\n\nThen send TX Hash."),
    'store_sent': ("✅ استلمنا طلبك. سيتم التحقق خلال دقائق وإرسال الكود.", "✅ Order received. We'll verify and send your code shortly."),
    'store_no_addr': ("⚠️ المتجر غير مهيأ. تواصل مع الإدارة.", "⚠️ Store not configured. Contact support."),
    'auto_menu': ("🤖 **التوصيات الآلية**\n\nالبوت يبحث دورياً عن صفقات ويرسلها لك.\n\n⏱ المدة بين البحث: {int} دقيقة\n⏱ الفريم: {candle}\n🎯 المدة: {tt}\n💎 الأصول: {syms}\n📊 أدنى ثقة: {conf}%\n\n{status}",
                  "🤖 **Auto Signals**\n\nBot scans periodically for trades.\n\n⏱ Interval: {int} min\n⏱ Timeframe: {candle}\n🎯 Duration: {tt}\n💎 Assets: {syms}\n📊 Min confidence: {conf}%\n\n{status}"),
    'auto_on': ("✅ مفعّلة", "✅ ON"),
    'auto_off': ("❌ متوقفة", "❌ OFF"),
    'contest_title': ("🏆 **المسابقات النشطة**\n\n{p}", "🏆 **Active Contests**\n\n{p}"),
    'help_title': ("📖 **دليل الاستخدام**\n\nاختر قسماً:", "📖 **Help Guide**\n\nChoose a section:"),
    'clear_done': ("🗑 تم حذف {n} رسالة.", "🗑 Deleted {n} messages."),
}

SESSION_NAMES = {'ln_ny': ("لندن + نيويورك", "London + New York"), 'london': ("لندن", "London"),
                 'ny': ("نيويورك", "New York"), 'tokyo': ("طوكيو/آسيا", "Tokyo/Asia"), 'sydney': ("سيدني", "Sydney"),
                 'global': ("عالمية", "Global")}
VOL_NAMES = {'very_high': ("عالية جداً 🔥", "Very high 🔥"), 'high': ("مرتفعة 📈", "High 📈"),
             'low': ("منخفضة 📉", "Low 📉"), 'mid': ("متوسطة", "Medium")}


def tr(key, lang='ar', **kw):
    s = M[key][1 if lang == 'en' else 0]
    return s.format(**kw) if kw else s


# ================================================================
# طبقة قاعدة البيانات — Supabase (PostgreSQL)
# ================================================================
class _Row:
    """صف يدعم [0] و ['col'] و iteration."""
    __slots__ = ('_d', '_k')

    def __init__(self, d):
        self._d = d
        self._k = list(d.keys())

    def __getitem__(self, i):
        return self._d[self._k[i]] if isinstance(i, int) else self._d[i]

    def __iter__(self):
        for k in self._k:
            yield self._d[k]

    def __len__(self):
        return len(self._k)

    def keys(self):
        return self._k

    def get(self, k, default=None):
        return self._d.get(k, default)


class _PgCursor:
    """يحاكي cursor SQLite مع ترجمة SQL وإرجاع صفوف مزدوجة الواجهة."""
    __slots__ = ('conn', 'schema', 'cur', '_last_result')

    def __init__(self, schema, conn):
        self.schema = schema
        self.conn = conn
        self.cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        self._last_result = None

    def execute(self, sql, params=None):
        sql = self._adapt(sql)
        try:
            self.cur.execute(sql, params or ())
        except psycopg2.ProgrammingError:
            # psycopg2 يرفض execute على cursor بعد fetch — نعيد إنشاء cursor
            self.cur.close()
            self.cur = self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            self.cur.execute(sql, params or ())
        self._last_result = None
        return self

    def executemany(self, sql, params):
        sql = self._adapt(sql)
        self.cur.executemany(sql, params)
        return self

    def fetchone(self):
        try:
            row = self.cur.fetchone()
        except psycopg2.ProgrammingError:
            return None
        return _Row(row) if row else None

    def fetchall(self):
        try:
            return [_Row(r) for r in self.cur.fetchall()]
        except psycopg2.ProgrammingError:
            return []

    def __iter__(self):
        for r in self.fetchall():
            yield r

    @property
    def rowcount(self):
        return self.cur.rowcount

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    @staticmethod
    def _adapt(sql):
        s = sql
        # datetime/date functions
        s = re.sub(r"datetime\('now',\s*'(-?\d+)\s*days?'\)", r"(now() at time zone 'utc' - interval '\1 days')", s, flags=re.I)
        s = re.sub(r"datetime\('now'\)", "(now() at time zone 'utc')", s, flags=re.I)
        s = re.sub(r"date\('now',\s*'(-?\d+)\s*days?'\)", r"((now() at time zone 'utc' - interval '\1 days')::date)", s, flags=re.I)
        s = re.sub(r"date\('now'\)", "((now() at time zone 'utc')::date)", s, flags=re.I)
        s = re.sub(r"\bdate\((\w+)\)", r"(\1::date)", s, flags=re.I)
        # CURRENT_TIMESTAMP
        s = re.sub(r"\bCURRENT_TIMESTAMP\b", "(now() at time zone 'utc')", s, flags=re.I)
        # MAX(x,0) → GREATEST(x,0) — فقط داخل VALUES/UPDATE
        s = re.sub(r"\bMAX\((\?|%s|[\w\.]+)\s*,\s*(\?|%s|\d+)\)", r"GREATEST(\1, \2)", s, flags=re.I)
        # booleans في SUM(result='win') → SUM(CASE WHEN ...)
        s = re.sub(r"SUM\(\s*COALESCE\(([^)]+)\)\s*=\s*'(\w+)'\s*\)", r"SUM(CASE WHEN COALESCE(\1) = '\2' THEN 1 ELSE 0 END)", s, flags=re.I)
        s = re.sub(r"SUM\(\s*(\w+)\s*=\s*'(\w+)'\s*\)", r"SUM(CASE WHEN \1 = '\2' THEN 1 ELSE 0 END)", s, flags=re.I)
        # placeholders
        s = s.replace('?', '%s')
        return s


# ============================================================
# Connection Pool — مهم للأداء (1000 مستخدم)
# ============================================================
from psycopg2 import pool as pg_pool

_pg_pool = None
_pg_lock = threading.Lock()


def _get_pg_pool():
    """ينشئ Connection Pool مرة واحدة ويعيد استخدامه."""
    global _pg_pool
    if _pg_pool is None:
        with _pg_lock:
            if _pg_pool is None:
                _pg_pool = pg_pool.ThreadedConnectionPool(
                    minconn=5,
                    maxconn=50,
                    dsn=DATABASE_URL,
                    connect_timeout=10,
                    application_name='obeida_bot',
                )
                log.info("✅ DB Connection Pool ready (5-50)")
    return _pg_pool


@contextmanager
def db_conn(db_name=None):
    """db_name=None → obeida | أي شيء فيه 'subscription' → obeida_sub"""
    schema = 'obeida_sub' if (db_name and 'subscription' in str(db_name).lower()) else 'obeida'
    pool = _get_pg_pool()
    conn = pool.getconn()
    try:
        conn.autocommit = False
        setup = conn.cursor()
        setup.execute(f"SET search_path TO {schema}, public")
        setup.close()
        wrapper = _PgCursor(schema, conn)
        try:
            yield wrapper
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        pool.putconn(conn)


def ensure_column(db, table, column, ddl):
    schema = 'obeida_sub' if (db and 'subscription' in str(db).lower()) else 'obeida'
    try:
        with db_conn(db) as c:
            c.execute("""SELECT 1 FROM information_schema.columns
                         WHERE table_schema=%s AND table_name=%s AND column_name=%s""",
                      (schema, table, column))
            if not c.fetchone():
                c.execute(f"ALTER TABLE {schema}.{table} ADD COLUMN IF NOT EXISTS {column} {ddl}")
    except Exception as e:
        log.warning("ensure_column %s.%s: %s", table, column, e)


def now_iso():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def utc_day():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')


def log_change(action, user_id, details=""):
    try:
        with db_conn() as c:
            c.execute("INSERT INTO data_log (action, user_id, details) VALUES (%s, %s, %s)",
                      (action, user_id, str(details)[:500]))
    except Exception:
        pass


# ================================================================
# Cache (Redis إن وُجد وإلا ذاكرة)
# ================================================================
_MISS = object()


class Cache:
    _mem = {}
    _lock = threading.Lock()
    _redis = None
    _tried = False

    @classmethod
    def _client(cls):
        if cls._tried:
            return cls._redis
        cls._tried = True
        url = os.environ.get('REDIS_URL')
        if url:
            try:
                import redis
                r = redis.Redis.from_url(url, socket_timeout=1.5, socket_connect_timeout=1.5, decode_responses=True)
                r.ping()
                cls._redis = r
                log.info("✅ Redis connected")
            except Exception as e:
                log.warning("Redis غير متاح (%s)", e)
        return cls._redis

    @classmethod
    def backend(cls):
        return 'redis' if cls._client() else 'memory'

    @classmethod
    def get(cls, key):
        r = cls._client()
        if r:
            try:
                v = r.get('ob:' + key)
                return _MISS if v is None else json.loads(v)['v']
            except Exception:
                pass
        with cls._lock:
            item = cls._mem.get(key)
            if item and item[1] > time.time():
                return item[0]
            cls._mem.pop(key, None)
        return _MISS

    @classmethod
    def get_value(cls, key, default=None):
        v = cls.get(key)
        return default if v is _MISS else v

    @classmethod
    def set(cls, key, value, ttl=30):
        r = cls._client()
        if r:
            try:
                r.setex('ob:' + key, int(ttl), json.dumps({'v': value}))
                return
            except Exception:
                pass
        with cls._lock:
            cls._mem[key] = (value, time.time() + ttl)

    @classmethod
    def delete(cls, key):
        r = cls._client()
        if r:
            try:
                r.delete('ob:' + key)
            except Exception:
                pass
        with cls._lock:
            cls._mem.pop(key, None)

    @classmethod
    def incr_window(cls, key, ttl=60):
        r = cls._client()
        if r:
            try:
                p = r.pipeline()
                p.incr('ob:' + key)
                p.expire('ob:' + key, int(ttl))
                return int(p.execute()[0])
            except Exception:
                pass
        with cls._lock:
            val, exp = cls._mem.get(key, (0, 0))
            if exp < time.time():
                val, exp = 0, time.time() + ttl
            cls._mem[key] = (val + 1, exp)
            return val + 1

    @classmethod
    def cleanup(cls):
        now = time.time()
        with cls._lock:
            for k in [k for k, (_v, e) in list(cls._mem.items()) if e < now]:
                cls._mem.pop(k, None)


# ================================================================
# Rate Limiter + Activation Guard
# ================================================================
class RateLimiter:
    def is_allowed(self, uid, limit=None):
        if uid == ADMIN_ID:
            return True
        limit = limit or SystemSettings.get('rate_limit_per_minute', 30)
        return Cache.incr_window(f"rl:{uid}:{int(time.time() // 60)}", 70) <= limit

    def cleanup(self):
        Cache.cleanup()


class ActivationGuard:
    @staticmethod
    def _recent(uid):
        now = time.time()
        return [t for t in Cache.get_value(f"actfail:{uid}", []) if now - t < 600]

    @classmethod
    def locked_minutes(cls, uid):
        recent = cls._recent(uid)
        if len(recent) >= 5:
            return max(1, int((600 - (time.time() - recent[0])) / 60) + 1)
        return 0

    @classmethod
    def record_fail(cls, uid):
        Cache.set(f"actfail:{uid}", cls._recent(uid) + [time.time()], 600)

    @classmethod
    def reset(cls, uid):
        Cache.delete(f"actfail:{uid}")


rate_limiter = RateLimiter()


# ================================================================
# Feature Flags
# ================================================================
ALL_PLAN_KEYS = ['basic', 'pro', 'vip', 'trial']
FLAG_DEFS = {
    'chat': ('💬 الدردشة', 'all'),
    'calc': ('🧮 حاسبة الحجم', 'all'),
    'redeem': ('🎁 استبدال النقاط', 'all'),
    'leaderboard': ('🏆 المتصدرون', 'all'),
    'draw_levels': ('🖼 رسم المستويات', 'pro,vip'),
    'multi_timeframe': ('📚 تعدد الفريمات', 'all'),
    'news_alerts': ('📰 تحذيرات الأخبار', 'all'),
    'market_data': ('📡 بيانات السوق', 'all'),
    'no_trade_filter': ('🚫 فلتر عدم التداول', 'all'),
    'autosignal': ('🤖 التوصيات الآلية', 'all'),
    'store': ('🛒 المتجر', 'all'),
    'contest': ('🏆 المسابقات', 'all'),
}


# ================================================================
# التحقق من الاتصال بقاعدة البيانات عند البدء
# ================================================================
def db_healthcheck():
    try:
        with db_conn() as c:
            c.execute("SELECT 1")
            c.fetchone()
        with db_conn(SUB_DB_NAME) as c:
            c.execute("SELECT 1")
            c.fetchone()
        log.info("✅ Supabase connection OK")
        return True
    except Exception as e:
        log.error("❌ Supabase connection failed: %s", e)
        raise


# اسم DB في الواجهات القديمة (db_conn يتجاهله ويستخدم schema)
DB_NAME = "obeida"
SUB_DB = "obeida_sub"
SUB_DB_NAME = "subscription"

# ================================================================
#  Obeida Trading Bot V10.0 — Part 2/5: Models & Data Layer
#  كل Classes إدارة البيانات + الميزات الجديدة
# ================================================================


# ================================================================
# SystemSettings + ChannelSettings
# ================================================================
class SystemSettings:
    @staticmethod
    def get(key, default=None):
        hit = Cache.get(f"set:{key}")
        if hit is not _MISS:
            return hit
        meta = SETTINGS_META.get(key)
        try:
            with db_conn() as c:
                row = c.execute("SELECT value FROM system_settings WHERE key = %s", (key,)).fetchone()
            if row is not None:
                val = row[0]
                if meta and meta[0] != 'text':
                    try:
                        val = int(val)
                    except (ValueError, TypeError):
                        val = SETTINGS_META[key][4]
                Cache.set(f"set:{key}", val, 60)
                return val
        except Exception as e:
            log.warning("SystemSettings.get(%s): %s", key, e)
        return default if default is not None else DEFAULT_SETTINGS.get(key)

    @staticmethod
    def set(key, value, updated_by=None):
        with db_conn() as c:
            c.execute("""INSERT INTO system_settings (key, value, updated_by, updated_at)
                         VALUES (%s, %s, %s, %s)
                         ON CONFLICT (key) DO UPDATE SET
                         value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at""",
                      (key, str(value), updated_by, now_iso()))
        Cache.delete(f"set:{key}")
        log_change("settings_update", updated_by or 0, f"{key}={value}")

    @staticmethod
    def all():
        with db_conn() as c:
            return {r[0]: r[1] for r in c.execute("SELECT key, value FROM system_settings").fetchall()}


class ChannelSettings:
    @staticmethod
    def get(key='main'):
        try:
            with db_conn() as c:
                row = c.execute("SELECT value FROM channel_settings WHERE key = %s", (key,)).fetchone()
            return row[0] if row and row[0] else DEFAULT_CHANNELS.get(key, '')
        except Exception:
            return DEFAULT_CHANNELS.get(key, '')

    @staticmethod
    def set(key, value):
        with db_conn() as c:
            c.execute("""INSERT INTO channel_settings (key, value, updated_at)
                         VALUES (%s, %s, %s)
                         ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at""",
                      (key, value, now_iso()))


# ================================================================
# الأدمن + سجل العمليات
# ================================================================
ALL_PERMS = {
    'approve': 'اعتماد النشر', 'stats': 'الإحصائيات', 'users': 'المستخدمين',
    'codes': 'الأكواد', 'broadcast': 'الإذاعة', 'settings': 'الإعدادات والقنوات',
    'tickets': 'التذاكر', 'system': 'النظام', 'contest': 'المسابقات',
}


class Admins:
    @staticmethod
    def is_owner(uid):
        return uid == ADMIN_ID

    @staticmethod
    def is_admin(uid):
        if uid == ADMIN_ID:
            return True
        hit = Cache.get(f"adm:{uid}")
        if hit is not _MISS:
            return hit
        try:
            with db_conn() as c:
                ok = c.execute("SELECT 1 FROM admins WHERE user_id = %s", (uid,)).fetchone() is not None
            Cache.set(f"adm:{uid}", ok, 30)
            return ok
        except Exception:
            return False

    @staticmethod
    def has_perm(uid, perm):
        if uid == ADMIN_ID:
            return True
        try:
            with db_conn() as c:
                row = c.execute("SELECT perms FROM admins WHERE user_id = %s", (uid,)).fetchone()
            if not row:
                return False
            perms = (row[0] or '').split(',')
            return 'all' in perms or perm in perms
        except Exception:
            return False

    @staticmethod
    def add(uid, perms, by):
        perms = 'all' if perms in (None, '', 'all') else ','.join(p for p in perms.split(',') if p in ALL_PERMS)
        if not perms:
            return False
        with db_conn() as c:
            c.execute("""INSERT INTO admins (user_id, perms, added_by) VALUES (%s, %s, %s)
                         ON CONFLICT (user_id) DO UPDATE SET perms = EXCLUDED.perms, added_by = EXCLUDED.added_by""",
                      (uid, perms, by))
        Cache.delete(f"adm:{uid}")
        return True

    @staticmethod
    def remove(uid):
        with db_conn() as c:
            cur = c.execute("DELETE FROM admins WHERE user_id = %s", (uid,))
            n = cur.rowcount
        Cache.delete(f"adm:{uid}")
        return n > 0

    @staticmethod
    def list():
        with db_conn() as c:
            return c.execute("SELECT user_id, perms, added_by, added_at FROM admins ORDER BY added_at DESC").fetchall()

    @staticmethod
    def all_ids():
        ids = {ADMIN_ID}
        for r in Admins.list():
            ids.add(int(r[0]))
        return list(ids)


def audit(admin_id, action, target='', details=''):
    try:
        with db_conn() as c:
            c.execute("INSERT INTO admin_audit (admin_id, action, target, details, ts) VALUES (%s, %s, %s, %s, %s)",
                      (admin_id, action, str(target)[:100], str(details)[:500], now_iso()))
    except Exception:
        pass


# ================================================================
# الاستخدام اليومي + حدود الباقات
# ================================================================
class Usage:
    @staticmethod
    def today(uid, feature):
        try:
            with db_conn() as c:
                row = c.execute("SELECT count FROM daily_usage WHERE user_id=%s AND day=%s AND feature=%s",
                                (uid, utc_day(), feature)).fetchone()
            return int(row[0]) if row else 0
        except Exception:
            return 0

    @staticmethod
    def inc(uid, feature, n=1):
        try:
            with db_conn() as c:
                c.execute("""INSERT INTO daily_usage (user_id, day, feature, count)
                             VALUES (%s, %s, %s, %s)
                             ON CONFLICT (user_id, day, feature) DO UPDATE
                             SET count = daily_usage.count + EXCLUDED.count""",
                          (uid, utc_day(), feature, n))
        except Exception as e:
            log.warning("Usage.inc: %s", e)


def plan_limit(plan, feature):
    if plan in (None, 'trial', 'free'):
        return -1
    return int(SystemSettings.get(f'limit_{plan}_{feature}', -1) or -1)


# ================================================================
# أكواد التفعيل
# ================================================================
class ActivationCodes:
    @staticmethod
    def generate_code(sub_type, created_by=ADMIN_ID, expires_days=None, assigned_to=None,
                      notes='', plan=DEFAULT_PLAN, source='admin', order_id=None):
        if sub_type not in SUBSCRIPTION_TYPES or plan not in ('basic', 'pro', 'vip'):
            return None
        duration = SUBSCRIPTION_TYPES[sub_type]['duration']
        expires_at = None
        if expires_days:
            expires_at = (datetime.now() + timedelta(days=expires_days)).strftime('%Y-%m-%d %H:%M:%S')
        alphabet = string.ascii_uppercase + string.digits
        for _ in range(20):
            code = 'OBEIDA-' + ''.join(secrets.choice(alphabet) for _ in range(4)) + '-' + \
                   ''.join(secrets.choice(alphabet) for _ in range(4))
            try:
                with db_conn() as c:
                    c.execute("""INSERT INTO activation_codes
                        (code, subscription_type, duration_seconds, created_by, expires_at,
                         assigned_to, notes, plan, source, order_id)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                              (code, sub_type, duration, created_by, expires_at,
                               assigned_to, notes, plan, source, order_id))
                return {'code': code, 'sub_type': sub_type, 'duration': duration, 'plan': plan,
                        'expires_at': expires_at, 'assigned_to': assigned_to}
            except psycopg2.IntegrityError:
                continue
        return None

    @staticmethod
    def validate_and_use(code, user_id):
        try:
            with db_conn() as c:
                row = c.execute("""SELECT subscription_type, duration_seconds, used_by, expires_at,
                                          assigned_to, plan, disabled
                                   FROM activation_codes WHERE code = %s""", (code,)).fetchone()
                if not row:
                    return False, "❌ كود غير موجود", None
                sub_type, duration, used_by, expires_at, assigned_to, plan, disabled = list(row)
                if disabled:
                    return False, "❌ الكود معطّل", None
                if used_by is not None:
                    return False, "❌ الكود مستخدم مسبقاً", None
                if expires_at:
                    try:
                        if datetime.strptime(expires_at[:19], '%Y-%m-%d %H:%M:%S') < datetime.now():
                            return False, "❌ انتهت صلاحية الكود", None
                    except (ValueError, TypeError):
                        pass
                if assigned_to and int(assigned_to) != int(user_id):
                    return False, "❌ الكود مخصص لمستخدم آخر", None
                cur = c.execute("""UPDATE activation_codes SET used_by = %s, used_at = %s
                                   WHERE code = %s AND used_by IS NULL AND COALESCE(disabled,0) = 0""",
                                (user_id, now_iso(), code))
                if cur.rowcount == 0:
                    return False, "❌ الكود مستخدم مسبقاً", None
                return True, "✅ تم التفعيل", {
                    'sub_type': sub_type, 'duration': duration,
                    'plan': plan or DEFAULT_PLAN
                }
        except Exception as e:
            log.warning("validate_and_use: %s", e)
            return False, "❌ خطأ", None

    @staticmethod
    def disable_code(code):
        with db_conn() as c:
            cur = c.execute("UPDATE activation_codes SET disabled = 1 WHERE code = %s AND used_by IS NULL", (code,))
            return cur.rowcount > 0

    @staticmethod
    def delete_code(code):
        with db_conn() as c:
            cur = c.execute("DELETE FROM activation_codes WHERE code = %s AND used_by IS NULL", (code,))
            return cur.rowcount > 0

    @staticmethod
    def get_stats():
        try:
            with db_conn() as c:
                total = c.execute("SELECT COUNT(*) FROM activation_codes").fetchone()[0]
                used = c.execute("SELECT COUNT(*) FROM activation_codes WHERE used_by IS NOT NULL").fetchone()[0]
                disabled = c.execute("SELECT COUNT(*) FROM activation_codes WHERE used_by IS NULL AND COALESCE(disabled,0)=1").fetchone()[0]
            return {'total': int(total), 'used': int(used), 'disabled': int(disabled), 'available': int(total) - int(used) - int(disabled)}
        except Exception:
            return {'total': 0, 'used': 0, 'disabled': 0, 'available': 0}

    @staticmethod
    def list_codes(limit=20, only_unused=True):
        with db_conn() as c:
            q = "SELECT code, subscription_type, used_by, created_at, expires_at, plan FROM activation_codes"
            if only_unused:
                q += " WHERE used_by IS NULL AND COALESCE(disabled,0)=0"
            q += " ORDER BY created_at DESC LIMIT %s"
            return c.execute(q, (limit,)).fetchall()

    @staticmethod
    def revenue_since(days):
        since = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d 00:00:00')
        try:
            with db_conn() as c:
                rows = c.execute("""SELECT subscription_type, COUNT(*) FROM activation_codes
                                    WHERE used_by IS NOT NULL AND used_at >= %s
                                    GROUP BY subscription_type""", (since,)).fetchall()
            total = 0
            for t, n in rows:
                price = Store.price(t, 'pro')['usdt'] or 0
                total += int(n) * price
            return total
        except Exception:
            return 0


# ================================================================
# أكواد الهدايا / الخصم
# ================================================================
class Promo:
    KINDS = {'days': 'أيام اشتراك', 'points': 'نقاط', 'percent': 'خصم %'}

    @staticmethod
    def create(kind, value, max_uses=1, days=None, code=None, by=ADMIN_ID):
        if kind not in Promo.KINDS or value <= 0:
            return None
        code = (code or 'GIFT-' + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))).upper()
        exp = (datetime.now() + timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S') if days else None
        try:
            with db_conn() as c:
                c.execute("""INSERT INTO promo_codes (code, kind, value, max_uses, expires_at, created_by)
                             VALUES (%s, %s, %s, %s, %s, %s)""",
                          (code, kind, value, max_uses, exp, by))
            return code
        except psycopg2.IntegrityError:
            return None

    @staticmethod
    def redeem(code, uid):
        code = code.strip().upper()
        try:
            with db_conn() as c:
                row = c.execute("SELECT kind, value, active, max_uses, used_count, expires_at FROM promo_codes WHERE code = %s", (code,)).fetchone()
                if not row:
                    return False, 'invalid', None
                kind, value, active, max_uses, used_count, expires_at = list(row)
                if not active:
                    return False, 'invalid', None
                if max_uses > 0 and used_count >= max_uses:
                    return False, 'invalid', None
                if expires_at:
                    try:
                        if datetime.strptime(expires_at[:19], '%Y-%m-%d %H:%M:%S') < datetime.now():
                            return False, 'invalid', None
                    except (ValueError, TypeError):
                        pass
                try:
                    c.execute("INSERT INTO promo_redemptions (code, user_id) VALUES (%s, %s)", (code, uid))
                except psycopg2.IntegrityError:
                    return False, 'used', None
                c.execute("UPDATE promo_codes SET used_count = used_count + 1 WHERE code = %s", (code,))
        except Exception as e:
            log.warning("Promo.redeem: %s", e)
            return False, 'invalid', None

        if kind == 'days':
            SubscriptionSystem.add_subscription(uid, 'daily', duration_seconds=value * 86400, plan=None)
        elif kind == 'points':
            ReferralSystem.add_points(uid, value, f'promo {code}')
        elif kind == 'percent':
            with db_conn() as c:
                c.execute("""INSERT INTO user_discounts (user_id, percent, code) VALUES (%s, %s, %s)
                             ON CONFLICT (user_id) DO UPDATE SET percent = EXCLUDED.percent, code = EXCLUDED.code""",
                          (uid, value, code))
        return True, kind, value

    @staticmethod
    def get_discount(uid):
        with db_conn() as c:
            row = c.execute("SELECT percent FROM user_discounts WHERE user_id = %s", (uid,)).fetchone()
        return int(row[0]) if row else 0

    @staticmethod
    def list(limit=30):
        with db_conn() as c:
            return c.execute("""SELECT code, kind, value, max_uses, used_count, expires_at, active
                                FROM promo_codes ORDER BY created_at DESC LIMIT %s""", (limit,)).fetchall()

    @staticmethod
    def deactivate(code):
        with db_conn() as c:
            cur = c.execute("UPDATE promo_codes SET active = 0 WHERE code = %s", (code.upper(),))
            return cur.rowcount > 0


# ================================================================
# الإحالة + النقاط
# ================================================================
class ReferralSystem:
    @staticmethod
    def get_or_create_user(uid):
        with db_conn() as c:
            c.execute("""INSERT INTO user_points (user_id, points) VALUES (%s, 0)
                         ON CONFLICT (user_id) DO NOTHING""", (uid,))
            return c.execute("SELECT points, total_earned FROM user_points WHERE user_id = %s", (uid,)).fetchone()

    @staticmethod
    def add_points(uid, points, reason=''):
        if not points:
            return
        earned = max(points, 0)
        try:
            with db_conn() as c:
                c.execute("""INSERT INTO user_points (user_id, points, total_earned)
                             VALUES (%s, GREATEST(%s,0), %s)
                             ON CONFLICT (user_id) DO UPDATE SET
                             points = GREATEST(user_points.points + EXCLUDED.points, 0),
                             total_earned = user_points.total_earned + EXCLUDED.total_earned,
                             updated_at = %s""",
                          (uid, points, earned, now_iso()))
            log_change("points", uid, f"{points} ({reason})")
        except Exception as e:
            log.warning("add_points: %s", e)

    @staticmethod
    def get_points(uid):
        row = ReferralSystem.get_or_create_user(uid)
        return int(row[0]) if row else 0

    @staticmethod
    def spend_points(uid, cost):
        with db_conn() as c:
            cur = c.execute("""UPDATE user_points SET points = points - %s, updated_at = %s
                               WHERE user_id = %s AND points >= %s""",
                            (cost, now_iso(), uid, cost))
            return cur.rowcount > 0

    @staticmethod
    def add_referral(referrer_id, referred_id):
        try:
            with db_conn() as c:
                c.execute("INSERT INTO referrals (referrer_id, referred_id) VALUES (%s, %s)",
                          (referrer_id, referred_id))
        except psycopg2.IntegrityError:
            return False, []
        ReferralSystem.add_points(referrer_id, SystemSettings.get('referral_points', 1), f"إحالة {referred_id}")
        return True, ReferralSystem.grant_tiers(referrer_id)

    @staticmethod
    def get_referral_count(uid):
        try:
            with db_conn() as c:
                return int(c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = %s", (uid,)).fetchone()[0])
        except Exception:
            return 0

    @staticmethod
    def grant_tiers(uid):
        count = ReferralSystem.get_referral_count(uid)
        granted = []
        for threshold, kind, value in REFERRAL_TIERS:
            if count < threshold:
                continue
            try:
                with db_conn() as c:
                    c.execute("INSERT INTO referral_rewards (user_id, tier) VALUES (%s, %s)",
                              (uid, threshold))
            except psycopg2.IntegrityError:
                continue
            if kind == 'points':
                ReferralSystem.add_points(uid, value, f'tier {threshold}')
            else:
                SubscriptionSystem.add_subscription(uid, 'daily', duration_seconds=value * 86400, plan=None)
            granted.append((threshold, kind, value))
        return granted

    @staticmethod
    def tiers_text(lang='ar', count=0):
        lines = []
        for th, kind, val in REFERRAL_TIERS:
            reward = f"{val} {'نقطة' if lang == 'ar' else 'pt'}" if kind == 'points' else \
                     f"{val} {'يوم اشتراك' if lang == 'ar' else 'day(s)'}"
            lines.append(f"{'✅' if count >= th else '▫️'} {th} → {reward}")
        return "\n".join(lines)

    @staticmethod
    def get_referral_link(bot_username, uid):
        return f"https://t.me/{bot_username}?start=ref_{uid}"

    @staticmethod
    def leaderboard(kind='points', limit=10):
        with db_conn() as c:
            if kind == 'refs':
                return c.execute("""SELECT referrer_id, COUNT(*) n FROM referrals
                                    GROUP BY referrer_id ORDER BY n DESC LIMIT %s""", (limit,)).fetchall()
            return c.execute("""SELECT user_id, total_earned FROM user_points
                                WHERE total_earned > 0 ORDER BY total_earned DESC LIMIT %s""", (limit,)).fetchall()


# ================================================================
# الدعم
# ================================================================
class SupportSystem:
    @staticmethod
    def create_ticket(uid, username, subject, message):
        with db_conn() as c:
            cur = c.execute("""INSERT INTO support_tickets (user_id, username, subject, created_at)
                               VALUES (%s, %s, %s, %s) RETURNING id""",
                            (uid, username, f"{subject}: {message[:500]}", now_iso()))
            row = cur.fetchone()
            return int(row[0])

    @staticmethod
    def add_reply(tid, reply):
        with db_conn() as c:
            c.execute("""UPDATE support_tickets SET admin_reply=%s, replied_at=%s, status='answered'
                         WHERE id=%s""", (reply, now_iso(), tid))
            row = c.execute("SELECT user_id FROM support_tickets WHERE id = %s", (tid,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def get_open():
        with db_conn() as c:
            return c.execute("""SELECT id, user_id, username, subject, created_at, status
                                FROM support_tickets WHERE status IN ('open','answered')
                                ORDER BY created_at DESC LIMIT 30""").fetchall()


# ================================================================
# الإشارات (سجل + نتائج + hidden_code)
# ================================================================
class SignalStore:
    @staticmethod
    def _gen_hidden_code():
        return 'SIG-' + secrets.token_hex(8).upper()

    @staticmethod
    def add(uid, symbol, frames, trade_time, p, agreement, models, text, plan, lang, kind='analysis', source='manual'):
        hidden = SignalStore._gen_hidden_code()
        try:
            with db_conn() as c:
                cur = c.execute("""INSERT INTO signals
                    (user_id, symbol, candle, trade_time, decision, confidence, entry, sl,
                     tp1, tp2, tp3, agreement, models_json, text, plan, lang, kind, source,
                     created_at, hidden_code)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id""",
                    (uid, symbol, ','.join(frames) if isinstance(frames, list) else frames, trade_time,
                     p.get('decision'), p.get('confidence'), p.get('entry'), p.get('sl'),
                     p.get('tp1'), p.get('tp2'), p.get('tp3'), agreement,
                     json.dumps(models, ensure_ascii=False), text, plan, lang, kind, source,
                     now_iso(), hidden))
                row = cur.fetchone()
                return int(row[0])
        except Exception as e:
            log.error("SignalStore.add: %s", e)
            return None

    @staticmethod
    def get(sid):
        with db_conn() as c:
            row = c.execute("""SELECT id, user_id, symbol, candle, trade_time, decision, confidence,
                                      entry, sl, tp1, tp2, tp3, agreement, models_json, text, plan,
                                      lang, result, created_at, kind
                               FROM signals WHERE id = %s""", (sid,)).fetchone()
        if not row:
            return None
        keys = ('id', 'user_id', 'symbol', 'candle', 'trade_time', 'decision', 'confidence',
                'entry', 'sl', 'tp1', 'tp2', 'tp3', 'agreement', 'models_json', 'text', 'plan',
                'lang', 'result', 'created_at', 'kind')
        return dict(zip(keys, list(row)))

    @staticmethod
    def last(uid):
        with db_conn() as c:
            row = c.execute("""SELECT id, user_id, symbol, candle, trade_time, decision, confidence,
                                      entry, sl, tp1, tp2, tp3, agreement, models_json, text, plan,
                                      lang, result, created_at, kind
                               FROM signals WHERE user_id = %s ORDER BY id DESC LIMIT 1""", (uid,)).fetchone()
        if not row:
            return None
        keys = ('id', 'user_id', 'symbol', 'candle', 'trade_time', 'decision', 'confidence',
                'entry', 'sl', 'tp1', 'tp2', 'tp3', 'agreement', 'models_json', 'text', 'plan',
                'lang', 'result', 'created_at', 'kind')
        return dict(zip(keys, list(row)))

    @staticmethod
    def recent(uid, n=10):
        with db_conn() as c:
            return c.execute("""SELECT id, symbol, decision, confidence, result, created_at, kind
                                FROM signals WHERE user_id = %s ORDER BY id DESC LIMIT %s""",
                             (uid, n)).fetchall()

    @staticmethod
    def set_result(sid, uid, result):
        if result not in ('win', 'loss', 'draw'):
            return False
        with db_conn() as c:
            cur = c.execute("""UPDATE signals SET result = %s, result_at = %s
                               WHERE id = %s AND user_id = %s""", (result, now_iso(), sid, uid))
            return cur.rowcount > 0

    @staticmethod
    def stats(uid=None, since_days=None):
        q = """SELECT COUNT(*),
                      SUM(CASE WHEN result='win' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN result='loss' THEN 1 ELSE 0 END),
                      SUM(CASE WHEN result='draw' THEN 1 ELSE 0 END)
               FROM signals WHERE 1=1"""
        args = []
        if uid is not None:
            q += " AND user_id = %s"
            args.append(uid)
        if since_days is not None:
            since = (datetime.now() - timedelta(days=since_days)).strftime('%Y-%m-%d 00:00:00')
            q += " AND created_at >= %s"
            args.append(since)
        with db_conn() as c:
            row = c.execute(q, args).fetchone()
        t, w, l, d = [int(x or 0) for x in list(row)]
        wr = f"{w / (w + l) * 100:.0f}%" if (w + l) else "—"
        return {'total': t, 'win': w, 'loss': l, 'draw': d, 'winrate': wr}

    @staticmethod
    def export_rows():
        with db_conn() as c:
            cur = c.execute("""SELECT id, user_id, symbol, candle, trade_time, decision, confidence,
                                      entry, sl, tp1, tp2, tp3, agreement, plan, result, created_at
                               FROM signals ORDER BY id""")
            return [d[0] for d in cur.cur.description], cur.fetchall()

    @staticmethod
    def tag(sid, **cols):
        allowed = {k: v for k, v in cols.items() if k in ('prompt_ver', 'session_key', 'mode')}
        if not allowed:
            return
        q = f"UPDATE signals SET {', '.join(k + ' = %s' for k in allowed)} WHERE id = %s"
        with db_conn() as c:
            c.execute(q, (*allowed.values(), sid))

    @staticmethod
    def mark_posted(sid):
        with db_conn() as c:
            c.execute("UPDATE signals SET posted = 1, posted_at = %s WHERE id = %s", (now_iso(), sid))

    @staticmethod
    def pending_eval():
        with db_conn() as c:
            return c.execute("""SELECT id, symbol, decision, entry, sl, tp1, tp2, tp3, created_at
                                FROM signals WHERE posted = 1 AND auto_result IS NULL
                                AND created_at >= %s""",
                             ((datetime.now() - timedelta(days=3)).strftime('%Y-%m-%d %H:%M:%S'),)).fetchall()

    @staticmethod
    def set_auto_result(sid, res):
        if res not in ('win', 'loss', 'expired'):
            return False
        with db_conn() as c:
            c.execute("UPDATE signals SET auto_result = %s WHERE id = %s", (res, sid))
        return True

    @staticmethod
    def by_hidden_code(code):
        with db_conn() as c:
            row = c.execute("SELECT id, user_id, symbol, decision FROM signals WHERE hidden_code = %s", (code,)).fetchone()
        return dict(zip(('id', 'user_id', 'symbol', 'decision'), list(row))) if row else None


# ================================================================
# الاشتراكات
# ================================================================
class SubscriptionSystem:
    @staticmethod
    def register_user(uid, username=None, first_name=None, last_name=None, language_code=None, is_bot=False):
        try:
            with db_conn(SUB_DB) as c:
                exists = c.execute("SELECT 1 FROM users WHERE user_id = %s", (uid,)).fetchone()
                if exists:
                    c.execute("""UPDATE users SET last_active = %s,
                                 username = COALESCE(%s, username),
                                 first_name = COALESCE(%s, first_name)
                                 WHERE user_id = %s""",
                              (now_iso(), username, first_name, uid))
                else:
                    c.execute("""INSERT INTO users
                                 (user_id, username, first_name, last_name, language_code, is_bot, created_at, last_active)
                                 VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                              (uid, username, first_name, last_name, language_code, 1 if is_bot else 0,
                               now_iso(), now_iso()))
            return not exists
        except Exception as e:
            log.warning("register_user: %s", e)
            return False

    @staticmethod
    def add_subscription(uid, sub_type, added_by=ADMIN_ID, duration_seconds=None, plan=DEFAULT_PLAN, extend=True):
        if sub_type not in SUBSCRIPTION_TYPES:
            return False, "نوع غير صالح"
        dur = duration_seconds if duration_seconds is not None else SUBSCRIPTION_TYPES[sub_type]['duration']
        now = datetime.now()
        try:
            with db_conn(SUB_DB) as c:
                if not c.execute("SELECT 1 FROM users WHERE user_id = %s", (uid,)).fetchone():
                    c.execute("INSERT INTO users (user_id) VALUES (%s)", (uid,))
                cur_row = c.execute("""SELECT id, end_date, plan FROM active_subscriptions
                                       WHERE user_id = %s AND is_active = 1
                                       ORDER BY id DESC LIMIT 1""", (uid,)).fetchone()
                cur_valid = False
                cur_end = None
                if cur_row:
                    sid_old, end_old, plan_old = list(cur_row)
                    if plan is None:
                        plan = plan_old or DEFAULT_PLAN
                    if end_old is None:
                        cur_valid = True
                    else:
                        try:
                            cur_end = datetime.strptime(end_old[:19], '%Y-%m-%d %H:%M:%S')
                            cur_valid = cur_end > now
                        except (ValueError, TypeError):
                            pass
                if plan is None:
                    plan = DEFAULT_PLAN
                base = now
                lifetime_kept = False
                if extend and cur_valid:
                    if cur_row and cur_row[1] is None:
                        lifetime_kept = True
                    elif cur_end:
                        base = cur_end
                end = None if (dur < 0 or lifetime_kept) else base + timedelta(seconds=dur)
                c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = %s AND is_active = 1", (uid,))
                name = 'مدى الحياة' if end is None else SUBSCRIPTION_TYPES[sub_type]['name']
                c.execute("""INSERT INTO active_subscriptions
                             (user_id, subscription_type, subscription_name, start_date, end_date,
                              is_active, added_by, plan, added_at)
                             VALUES (%s, %s, %s, %s, %s, 1, %s, %s, %s)""",
                          (uid, sub_type if end else 'lifetime', name, now.strftime('%Y-%m-%d %H:%M:%S'),
                           end.strftime('%Y-%m-%d %H:%M:%S') if end else None, added_by, plan, now_iso()))
            Cache.delete(f"sub:{uid}")
            return True, {'name': name, 'end': end.strftime('%Y-%m-%d %H:%M:%S') if end else None, 'plan': plan}
        except Exception as e:
            log.error("add_subscription: %s", e)
            return False, str(e)

    @staticmethod
    def extend_days(uid, days, added_by=ADMIN_ID):
        return SubscriptionSystem.add_subscription(uid, 'daily', added_by, duration_seconds=int(days * 86400), plan=None)

    @staticmethod
    def check_subscription(uid):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = %s", (uid,)).fetchone()
                if row and int(row[0]) == 1:
                    return False, "محظور", None
                row = c.execute("""SELECT subscription_type, subscription_name, start_date, end_date, plan
                                   FROM active_subscriptions WHERE user_id = %s AND is_active = 1
                                   ORDER BY id DESC LIMIT 1""", (uid,)).fetchone()
                if not row:
                    return False, "لا اشتراك", None
                sub_type, name, start, end, plan = list(row)
                if end:
                    try:
                        if datetime.strptime(end[:19], '%Y-%m-%d %H:%M:%S') < datetime.now():
                            return False, "انتهى", None
                    except (ValueError, TypeError):
                        pass
                return True, name, {'type': sub_type, 'name': name, 'start': start, 'end': end,
                                    'plan': plan or DEFAULT_PLAN}
        except Exception as e:
            log.warning("check_subscription: %s", e)
            return False, str(e), None

    @staticmethod
    def is_blocked(uid):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = %s", (uid,)).fetchone()
            return bool(row and int(row[0]) == 1)
        except Exception:
            return False

    @staticmethod
    def increment_usage(uid, feature):
        try:
            with db_conn(SUB_DB) as c:
                c.execute("""INSERT INTO usage_stats (user_id, feature, count, last_used)
                             VALUES (%s, %s, 1, %s)
                             ON CONFLICT (user_id, feature) DO UPDATE
                             SET count = usage_stats.count + 1, last_used = EXCLUDED.last_used""",
                          (uid, feature, now_iso()))
        except Exception:
            pass

    @staticmethod
    def get_user_stats(uid):
        try:
            with db_conn(SUB_DB) as c:
                return {r[0]: int(r[1]) for r in c.execute("SELECT feature, count FROM usage_stats WHERE user_id = %s", (uid,)).fetchall()}
        except Exception:
            return {}

    @staticmethod
    def get_user_row(uid):
        with db_conn(SUB_DB) as c:
            return c.execute("""SELECT user_id, username, first_name, created_at, last_active, is_blocked
                                FROM users WHERE user_id = %s""", (uid,)).fetchone()

    @staticmethod
    def get_all_users(limit=100):
        with db_conn(SUB_DB) as c:
            return c.execute("""SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active, u.is_blocked,
                                       a.subscription_name, a.end_date, a.plan
                                FROM users u LEFT JOIN active_subscriptions a
                                ON u.user_id = a.user_id AND a.is_active = 1
                                ORDER BY u.created_at DESC LIMIT %s""", (limit,)).fetchall()

    @staticmethod
    def find_users(q, limit=15):
        q = q.strip().lstrip('@')
        with db_conn(SUB_DB) as c:
            base = """SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active, u.is_blocked,
                             a.subscription_name, a.end_date, a.plan
                      FROM users u LEFT JOIN active_subscriptions a
                      ON u.user_id = a.user_id AND a.is_active = 1 """
            if q.isdigit():
                return c.execute(base + "WHERE u.user_id = %s LIMIT %s", (int(q), limit)).fetchall()
            like = f"%{q}%"
            return c.execute(base + "WHERE u.username ILIKE %s OR u.first_name ILIKE %s LIMIT %s",
                             (like, like, limit)).fetchall()

    @staticmethod
    def display_name(uid, mask=True):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT username, first_name FROM users WHERE user_id = %s", (uid,)).fetchone()
        except Exception:
            row = None
        name = (row[1] or row[0]) if row else None
        if not name:
            return f"user{str(uid)[-3:]}"
        return name[:2] + "***" if mask else name

    @staticmethod
    def get_stats():
        s = {'total_users': 0, 'active_users': 0, 'blocked_users': 0}
        try:
            with db_conn(SUB_DB) as c:
                s['total_users'] = int(c.execute("SELECT COUNT(*) FROM users").fetchone()[0])
                s['blocked_users'] = int(c.execute("SELECT COUNT(*) FROM users WHERE is_blocked = 1").fetchone()[0])
                s['active_users'] = int(c.execute("""SELECT COUNT(DISTINCT user_id) FROM active_subscriptions
                                                     WHERE is_active = 1 AND (end_date IS NULL OR end_date > %s)""",
                                                  (now_iso(),)).fetchone()[0])
        except Exception:
            pass
        return s

    @staticmethod
    def plan_counts():
        with db_conn(SUB_DB) as c:
            rows = c.execute("""SELECT COALESCE(plan,'pro'), COUNT(DISTINCT user_id)
                                FROM active_subscriptions
                                WHERE is_active = 1 AND (end_date IS NULL OR end_date > %s)
                                GROUP BY 1""", (now_iso(),)).fetchall()
        return dict((str(r[0]), int(r[1])) for r in rows)

    @staticmethod
    def new_users_by_day(days=7):
        with db_conn(SUB_DB) as c:
            rows = c.execute("""SELECT (created_at::date)::text, COUNT(*) FROM users
                                WHERE created_at >= %s GROUP BY 1""",
                             ((datetime.now() - timedelta(days=days - 1)).strftime('%Y-%m-%d'),)).fetchall()
        d = dict((r[0], int(r[1])) for r in rows)
        out = []
        for i in range(days - 1, -1, -1):
            day = (datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d')
            out.append((day, d.get(day, 0)))
        return out

    @staticmethod
    def block_user(uid, reason=""):
        with db_conn(SUB_DB) as c:
            if not c.execute("SELECT 1 FROM users WHERE user_id = %s", (uid,)).fetchone():
                c.execute("INSERT INTO users (user_id) VALUES (%s)", (uid,))
            c.execute("UPDATE users SET is_blocked = 1, blocked_reason = %s WHERE user_id = %s", (reason, uid))
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = %s AND is_active = 1", (uid,))
        Cache.delete(f"sub:{uid}")
        return True

    @staticmethod
    def unblock_user(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE users SET is_blocked = 0, blocked_reason = NULL WHERE user_id = %s", (uid,))
        return True

    @staticmethod
    def revoke_subscription(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = %s AND is_active = 1", (uid,))
        Cache.delete(f"sub:{uid}")
        return True

    @staticmethod
    def audience_ids(aud):
        with db_conn(SUB_DB) as c:
            now = now_iso()
            active_q = """SELECT DISTINCT user_id FROM active_subscriptions
                          WHERE is_active = 1 AND (end_date IS NULL OR end_date > %s)"""
            if aud == 'subscribed':
                rows = c.execute(f"SELECT user_id FROM users WHERE is_blocked = 0 AND user_id IN ({active_q})", (now,)).fetchall()
            elif aud == 'expired':
                rows = c.execute(f"""SELECT user_id FROM users WHERE is_blocked = 0
                                     AND user_id IN (SELECT user_id FROM active_subscriptions)
                                     AND user_id NOT IN ({active_q})""", (now,)).fetchall()
            elif aud == 'none':
                rows = c.execute("""SELECT user_id FROM users WHERE is_blocked = 0
                                    AND user_id NOT IN (SELECT user_id FROM active_subscriptions)""").fetchall()
            else:
                rows = c.execute("SELECT user_id FROM users WHERE is_blocked = 0").fetchall()
        return [int(r[0]) for r in rows]


# ================================================================
# إعدادات المستخدم
# ================================================================
USER_COLS = ('candle', 'trade_time', 'chat_context', 'country_timezone', 'lang', 'analysis_mode', 'capital', 'risk_pct')


def ensure_main_user(uid):
    with db_conn() as c:
        c.execute("INSERT INTO users (user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING", (uid,))


def save_user_setting(uid, col, val):
    if col not in USER_COLS:
        raise ValueError("عمود غير مسموح")
    ensure_main_user(uid)
    with db_conn() as c:
        c.execute(f"UPDATE users SET {col} = %s WHERE user_id = %s", (val, uid))
    # امسح كاش المستخدم حتى يظهر التحديث فوراً
    Cache.delete(f"uset:{uid}")
    if col == 'lang':
        Cache.delete(f"lang:{uid}")


def get_user_setting(uid):
    # كاش 30 ثانية — يجعل كل استدعاء أسرع 100x
    hit = Cache.get(f"uset:{uid}")
    if hit is not _MISS:
        return hit
    d = {'candle': 'M1', 'trade_time': TRADE_TIMES[0], 'country_timezone': 'Asia/Gaza',
         'lang': 'ar', 'analysis_mode': 'normal', 'trial_used': 0, 'capital': None, 'risk_pct': 1}
    try:
        with db_conn() as c:
            row = c.execute("""SELECT candle, trade_time, country_timezone, lang, analysis_mode,
                                      trial_used, capital, risk_pct
                               FROM users WHERE user_id = %s""", (uid,)).fetchone()
        if row:
            keys = ('candle', 'trade_time', 'country_timezone', 'lang', 'analysis_mode', 'trial_used', 'capital', 'risk_pct')
            for k, v in zip(keys, list(row)):
                if v is not None:
                    d[k] = v
    except Exception:
        pass
    Cache.set(f"uset:{uid}", d, 30)
    return d


def get_lang(uid):
    hit = Cache.get(f"lang:{uid}")
    if hit is not _MISS:
        return hit
    lang = 'en' if get_user_setting(uid)['lang'] == 'en' else 'ar'
    Cache.set(f"lang:{uid}", lang, 60)
    return lang


def get_user_timezone(uid):
    return get_user_setting(uid)['country_timezone'] or 'Asia/Gaza'


def save_calc_defaults(uid, capital=None, risk_pct=None):
    ensure_main_user(uid)
    with db_conn() as c:
        if capital is not None:
            c.execute("UPDATE users SET capital = %s WHERE user_id = %s", (capital, uid))
        if risk_pct is not None:
            c.execute("UPDATE users SET risk_pct = %s WHERE user_id = %s", (risk_pct, uid))


def get_calc_defaults(uid):
    st = get_user_setting(uid)
    return {'capital': st.get('capital'), 'risk_pct': st.get('risk_pct') or 1}


# ================================================================
# الصلاحيات والوصول (بدون تجربة/دردشة مجانية تلقائية)
# ================================================================
def is_subscribed(uid):
    if Admins.is_admin(uid):
        return True
    ok, _, _ = SubscriptionSystem.check_subscription(uid)
    return ok


def get_plan(uid):
    if Admins.is_admin(uid):
        return 'vip'
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        return (det or {}).get('plan') or DEFAULT_PLAN
    return None


def analysis_access(uid, kind='analysis'):
    """(ok, reason, info)  — لا يوجد تجربة تلقائية. السماح فقط من الأدمن."""
    if Admins.is_admin(uid):
        return True, None, {'plan': 'vip', 'trial': False}
    if SubscriptionSystem.is_blocked(uid):
        return False, 'blocked', {}
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        plan = (det or {}).get('plan') or DEFAULT_PLAN
        feat = 'analyses' if kind == 'analysis' else 'recs'
        use = 'analysis' if kind == 'analysis' else 'rec'
        limit = plan_limit(plan, feat)
        if limit >= 0 and Usage.today(uid, use) >= limit:
            return False, 'daily_limit', {'plan': plan, 'limit': limit}
        return True, None, {'plan': plan, 'trial': False}
    # سماح إداري
    free_key = 'free_analyses_allowed' if kind == 'analysis' else 'free_analyses_allowed'
    free_n = int(SystemSettings.get(free_key, 0) or 0)
    if free_n > 0 and Usage.today(uid, f'free_{kind}') < free_n:
        return True, None, {'plan': 'free', 'trial': True}
    return False, 'sub_required', {}


def chat_access(uid):
    if Admins.is_admin(uid):
        return True, None, {'plan': 'vip', 'limit': -1, 'free': False}
    if SubscriptionSystem.is_blocked(uid):
        return False, 'blocked', {}
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        plan = (det or {}).get('plan') or DEFAULT_PLAN
        limit = plan_limit(plan, 'chat')
        if limit >= 0 and Usage.today(uid, 'chat') >= limit:
            return False, 'chat_limit', {'limit': limit}
        return True, None, {'plan': plan, 'limit': limit, 'free': False}
    free_n = int(SystemSettings.get('free_chats_allowed', 0) or 0)
    if free_n > 0 and Usage.today(uid, 'free_chat') < free_n:
        return True, None, {'plan': 'free', 'limit': free_n, 'free': True}
    return False, 'chat_only_sub', {}


# ================================================================
# Feature Flags
# ================================================================
class Flags:
    @staticmethod
    def get(key):
        hit = Cache.get(f"flag:{key}")
        if hit is not _MISS:
            return hit
        with db_conn() as c:
            row = c.execute("SELECT enabled, plans, rollout FROM feature_flags WHERE key = %s", (key,)).fetchone()
        val = {'enabled': bool(int(row[0])), 'plans': row[1] or '', 'rollout': int(row[2])} if row else None
        Cache.set(f"flag:{key}", val, 15)
        return val

    @staticmethod
    def override(key, uid):
        hit = Cache.get(f"flagu:{key}:{uid}")
        if hit is not _MISS:
            return hit
        with db_conn() as c:
            row = c.execute("SELECT state FROM feature_flag_users WHERE key = %s AND user_id = %s", (key, uid)).fetchone()
        val = row[0] if row else None
        Cache.set(f"flagu:{key}:{uid}", val, 15)
        return val

    @staticmethod
    def is_on(key, uid, plan=None):
        if Admins.is_admin(uid):
            return True
        ov = Flags.override(key, uid)
        if ov == 'allow':
            return True
        if ov == 'deny':
            return False
        f = Flags.get(key)
        if f is None:
            return True
        if not f['enabled']:
            return False
        if f['plans'] != 'all':
            plan = plan or get_plan(uid) or 'none'
            if plan not in f['plans'].split(','):
                return False
        if f['rollout'] < 100:
            if int(hashlib.sha256(f"{key}:{uid}".encode()).hexdigest(), 16) % 100 >= f['rollout']:
                return False
        return True

    @staticmethod
    def set(key, enabled=None, plans=None, rollout=None):
        if key not in FLAG_DEFS:
            return False
        with db_conn() as c:
            if enabled is not None:
                c.execute("UPDATE feature_flags SET enabled = %s WHERE key = %s", (1 if enabled else 0, key))
            if plans is not None:
                c.execute("UPDATE feature_flags SET plans = %s WHERE key = %s", (plans, key))
            if rollout is not None:
                c.execute("UPDATE feature_flags SET rollout = %s WHERE key = %s", (max(0, min(100, int(rollout))), key))
        Cache.delete(f"flag:{key}")
        return True

    @staticmethod
    def set_user(key, uid, state):
        if key not in FLAG_DEFS or state not in ('allow', 'deny', 'clear'):
            return False
        with db_conn() as c:
            if state == 'clear':
                c.execute("DELETE FROM feature_flag_users WHERE key = %s AND user_id = %s", (key, uid))
            else:
                c.execute("""INSERT INTO feature_flag_users (key, user_id, state) VALUES (%s, %s, %s)
                             ON CONFLICT (key, user_id) DO UPDATE SET state = EXCLUDED.state""",
                          (key, uid, state))
        Cache.delete(f"flagu:{key}:{uid}")
        return True

    @staticmethod
    def list():
        with db_conn() as c:
            rows = c.execute("SELECT key, enabled, plans, rollout FROM feature_flags").fetchall()
            ov = dict((r[0], int(r[1])) for r in c.execute("SELECT key, COUNT(*) FROM feature_flag_users GROUP BY key").fetchall())
        out = []
        for k, e, p, r in rows:
            if k not in FLAG_DEFS:
                continue
            out.append({'key': k, 'label': FLAG_DEFS[k][0], 'enabled': bool(int(e)),
                        'plans': p, 'rollout': int(r), 'overrides': ov.get(k, 0)})
        return out

    @staticmethod
    def plans_set(plans):
        return set(ALL_PLAN_KEYS) if plans == 'all' else set(p for p in plans.split(',') if p)

    @staticmethod
    def toggle_plan(key, plan):
        f = Flags.get(key)
        if not f or plan not in ALL_PLAN_KEYS:
            return False
        cur = Flags.plans_set(f['plans'])
        if plan in cur:
            cur.discard(plan)
        else:
            cur.add(plan)
        Flags.set(key, plans='all' if cur == set(ALL_PLAN_KEYS) else ','.join(p for p in ALL_PLAN_KEYS if p in cur))
        return True


# ================================================================
# Pending Posts
# ================================================================
class PendingPosts:
    @staticmethod
    def create(signal_id, text):
        with db_conn() as c:
            cur = c.execute("""INSERT INTO pending_posts (signal_id, text, created_at)
                               VALUES (%s, %s, %s) RETURNING id""", (signal_id, text, now_iso()))
            return int(cur.fetchone()[0])

    @staticmethod
    def get(pid):
        with db_conn() as c:
            row = c.execute("SELECT id, signal_id, text, status, created_at FROM pending_posts WHERE id = %s", (pid,)).fetchone()
        return dict(zip(('id', 'signal_id', 'text', 'status', 'created_at'), list(row))) if row else None

    @staticmethod
    def decide(pid, admin_id, status):
        cutoff = (datetime.now() - timedelta(minutes=SystemSettings.get('approval_ttl_min', 15))).strftime('%Y-%m-%d %H:%M:%S')
        q = "UPDATE pending_posts SET status = %s, decided_by = %s, decided_at = %s WHERE id = %s AND status = 'pending'"
        args = [status, admin_id, now_iso(), pid]
        if status == 'approved':
            q += " AND created_at >= %s"
            args.append(cutoff)
        with db_conn() as c:
            cur = c.execute(q, args)
            return cur.rowcount > 0

    @staticmethod
    def expire_old():
        cutoff = (datetime.now() - timedelta(minutes=SystemSettings.get('approval_ttl_min', 15))).strftime('%Y-%m-%d %H:%M:%S')
        with db_conn() as c:
            cur = c.execute("""UPDATE pending_posts SET status = 'expired', decided_at = %s
                               WHERE status = 'pending' AND created_at < %s""", (now_iso(), cutoff))
            return cur.rowcount

    @staticmethod
    def list_pending():
        with db_conn() as c:
            return c.execute("""SELECT id, signal_id, text, created_at FROM pending_posts
                                WHERE status = 'pending' ORDER BY id DESC LIMIT 20""").fetchall()


# ================================================================
# Broadcasts + parse_when
# ================================================================
DEFAULT_BC_TEMPLATES = {
    'renew': ("🔁 تجديد", "⏰ **تذكير بالتجديد**\n\nاشتراكك قد ينتهي قريباً. جدّد الآن عبر /store."),
    'offer': ("🔥 عرض", "🔥 **عرض خاص!**\n\nخصم لفترة محدودة على الاشتراكات. تواصل مع الدعم."),
    'maint': ("🛠 صيانة", "🛠 **إشعار صيانة**\n\nسيتم إجراء صيانة قصيرة للبوت. نعتذر عن الإزعاج."),
}


def parse_when(text, tzname='UTC', now_utc=None):
    text = (text or '').strip()
    now_utc = now_utc or datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        tz = pytz.timezone(tzname)
    except Exception:
        tz = pytz.UTC

    def localize(naive):
        return tz.localize(naive) if hasattr(tz, 'localize') else naive.replace(tzinfo=tz)

    m = re.fullmatch(r'\+\s*(\d+)\s*([mhd])', text.lower())
    if m:
        n, u = int(m.group(1)), m.group(2)
        delta = timedelta(minutes=n) if u == 'm' else timedelta(hours=n) if u == 'h' else timedelta(days=n)
        return now_utc + delta
    try:
        m = re.fullmatch(r'(\d{1,2}):(\d{2})', text)
        if m:
            local_now = now_utc.replace(tzinfo=timezone.utc).astimezone(tz)
            naive = local_now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0, tzinfo=None)
            cand = localize(naive)
            if cand <= local_now:
                cand = localize(naive + timedelta(days=1))
        else:
            cand = localize(datetime.strptime(text, '%Y-%m-%d %H:%M'))
        return cand.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, TypeError):
        return None


class Broadcasts:
    @staticmethod
    def templates():
        with db_conn() as c:
            return c.execute("SELECT key, title, body FROM bc_templates ORDER BY key").fetchall()

    @staticmethod
    def get_template(key):
        with db_conn() as c:
            return c.execute("SELECT key, title, body FROM bc_templates WHERE key = %s", (key,)).fetchone()

    @staticmethod
    def save_template(key, title, body):
        if not re.fullmatch(r'[a-z0-9_]{1,20}', key or '') or not body:
            return False
        with db_conn() as c:
            c.execute("""INSERT INTO bc_templates (key, title, body, updated_at)
                         VALUES (%s, %s, %s, %s)
                         ON CONFLICT (key) DO UPDATE SET
                         title = COALESCE(NULLIF(EXCLUDED.title, ''), bc_templates.title),
                         body = EXCLUDED.body, updated_at = EXCLUDED.updated_at""",
                      (key, title or '', body, now_iso()))
        return True

    @staticmethod
    def delete_template(key):
        with db_conn() as c:
            cur = c.execute("DELETE FROM bc_templates WHERE key = %s", (key,))
            return cur.rowcount > 0

    @staticmethod
    def schedule(run_at_utc, audience, text, photo, buttons, by):
        with db_conn() as c:
            cur = c.execute("""INSERT INTO scheduled_broadcasts
                               (run_at, audience, text, photo, buttons, created_by, created_at)
                               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                            (run_at_utc.strftime('%Y-%m-%d %H:%M:%S'), audience, text, photo,
                             json.dumps(buttons or []), by, now_iso()))
            return int(cur.fetchone()[0])

    @staticmethod
    def list_pending():
        with db_conn() as c:
            return c.execute("""SELECT id, run_at, audience, text, photo, buttons, created_by
                                FROM scheduled_broadcasts WHERE status = 'pending'
                                ORDER BY run_at""").fetchall()

    @staticmethod
    def cancel(bid):
        with db_conn() as c:
            cur = c.execute("UPDATE scheduled_broadcasts SET status = 'cancelled' WHERE id = %s AND status = 'pending'", (bid,))
            return cur.rowcount > 0

    @staticmethod
    def claim_due(now_utc=None):
        now = (now_utc or datetime.now(timezone.utc).replace(tzinfo=None)).strftime('%Y-%m-%d %H:%M:%S')
        out = []
        with db_conn() as c:
            rows = c.execute("""SELECT id, audience, text, photo, buttons, created_by
                                FROM scheduled_broadcasts WHERE status = 'pending' AND run_at <= %s""", (now,)).fetchall()
            for row in rows:
                cur = c.execute("UPDATE scheduled_broadcasts SET status = 'running' WHERE id = %s AND status = 'pending'", (row[0],))
                if cur.rowcount:
                    out.append(tuple(row))
        return out

    @staticmethod
    def finish(bid, result):
        with db_conn() as c:
            c.execute("UPDATE scheduled_broadcasts SET status = 'sent', result = %s WHERE id = %s", (result, bid))


# ================================================================
# 🆕 المتجر — USDT + نقاط
# ================================================================
class Store:
    """إدارة أسعار المتجر والطلبات."""

    @staticmethod
    def prices():
        with db_conn() as c:
            return c.execute("""SELECT sub_type, plan, price_usdt, points_cost
                                FROM store_prices WHERE active = 1
                                ORDER BY sub_type, plan""").fetchall()

    @staticmethod
    def price(sub_type, plan):
        try:
            with db_conn() as c:
                row = c.execute("""SELECT price_usdt, points_cost FROM store_prices
                                   WHERE sub_type = %s AND plan = %s AND active = 1""",
                                (sub_type, plan)).fetchone()
            if not row:
                return {'usdt': None, 'points': None}
            return {'usdt': float(row[0]) if row[0] is not None else None,
                    'points': int(row[1]) if row[1] is not None else None}
        except Exception:
            return {'usdt': None, 'points': None}

    @staticmethod
    def set_price(sub_type, plan, price_usdt=None, points_cost=None):
        with db_conn() as c:
            c.execute("""INSERT INTO store_prices (sub_type, plan, price_usdt, points_cost, active)
                         VALUES (%s, %s, %s, %s, 1)
                         ON CONFLICT (sub_type, plan) DO UPDATE
                         SET price_usdt = EXCLUDED.price_usdt, points_cost = EXCLUDED.points_cost, active = 1""",
                      (sub_type, plan, price_usdt, points_cost))

    @staticmethod
    def create_order(uid, plan, sub_type, amount, network='TRC20', provider='manual'):
        with db_conn() as c:
            cur = c.execute("""INSERT INTO store_orders
                               (user_id, plan, sub_type, amount_usdt, network, status, provider, created_at)
                               VALUES (%s, %s, %s, %s, %s, 'pending', %s, %s) RETURNING id""",
                            (uid, plan, sub_type, amount, network, provider, now_iso()))
            return int(cur.fetchone()[0])

    @staticmethod
    def mark_paid(order_id, tx_hash=None, code=None):
        with db_conn() as c:
            c.execute("""UPDATE store_orders SET status = 'paid', paid_at = %s,
                         tx_hash = %s, code = %s WHERE id = %s""",
                      (now_iso(), tx_hash, code, order_id))

    @staticmethod
    def get_order(order_id):
        with db_conn() as c:
            row = c.execute("""SELECT id, user_id, plan, sub_type, amount_usdt, network, status,
                                      provider, tx_hash, code, created_at, paid_at
                               FROM store_orders WHERE id = %s""", (order_id,)).fetchone()
        if not row:
            return None
        keys = ('id', 'user_id', 'plan', 'sub_type', 'amount_usdt', 'network', 'status',
                'provider', 'tx_hash', 'code', 'created_at', 'paid_at')
        return dict(zip(keys, list(row)))

    @staticmethod
    def user_orders(uid, limit=10):
        with db_conn() as c:
            return c.execute("""SELECT id, plan, sub_type, amount_usdt, status, code, created_at
                                FROM store_orders WHERE user_id = %s ORDER BY id DESC LIMIT %s""",
                             (uid, limit)).fetchall()

    @staticmethod
    def pending_orders():
        with db_conn() as c:
            return c.execute("""SELECT id, user_id, plan, sub_type, amount_usdt, tx_hash, created_at
                                FROM store_orders WHERE status = 'pending' ORDER BY id DESC LIMIT 50""").fetchall()

    @staticmethod
    def revenue_since(days=30):
        since = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d 00:00:00')
        try:
            with db_conn() as c:
                row = c.execute("""SELECT COALESCE(SUM(amount_usdt), 0) FROM store_orders
                                   WHERE status = 'paid' AND paid_at >= %s""", (since,)).fetchone()
            return float(row[0] or 0)
        except Exception:
            return 0.0


# ================================================================
# 🆕 المسابقات
# ================================================================
class Contests:
    @staticmethod
    def create(title, prize_kind, prize_value, prize_text, details, duration_hours,
               chat_id, created_by, reg_label='📝 تسجيل', vote_emoji='❤️'):
        starts = datetime.now(timezone.utc).replace(tzinfo=None)
        ends = starts + timedelta(hours=duration_hours)
        with db_conn() as c:
            cur = c.execute("""INSERT INTO contests
                               (title, kind, prize_kind, prize_value, prize_text, details,
                                duration_hours, starts_at, ends_at, status, chat_id,
                                reg_label, vote_emoji, created_by, created_at)
                               VALUES (%s, 'subscription', %s, %s, %s, %s, %s, %s, %s,
                                       'active', %s, %s, %s, %s, %s) RETURNING id""",
                            (title, prize_kind, prize_value, prize_text, details,
                             duration_hours, starts.strftime('%Y-%m-%d %H:%M:%S'),
                             ends.strftime('%Y-%m-%d %H:%M:%S'), str(chat_id),
                             reg_label, vote_emoji, created_by, now_iso()))
            return int(cur.fetchone()[0])

    @staticmethod
    def get(cid):
        with db_conn() as c:
            row = c.execute("""SELECT id, title, prize_kind, prize_value, prize_text, details,
                                      duration_hours, starts_at, ends_at, status, chat_id,
                                      message_id, reg_label, vote_emoji, winner_user_id, created_at
                               FROM contests WHERE id = %s""", (cid,)).fetchone()
        if not row:
            return None
        keys = ('id', 'title', 'prize_kind', 'prize_value', 'prize_text', 'details',
                'duration_hours', 'starts_at', 'ends_at', 'status', 'chat_id',
                'message_id', 'reg_label', 'vote_emoji', 'winner_user_id', 'created_at')
        return dict(zip(keys, list(row)))

    @staticmethod
    def list_active(limit=5):
        with db_conn() as c:
            return c.execute("""SELECT id, title, ends_at, status FROM contests
                                WHERE status IN ('active','draft') ORDER BY id DESC LIMIT %s""", (limit,)).fetchall()

    @staticmethod
    def list_all(limit=20):
        with db_conn() as c:
            return c.execute("""SELECT id, title, status, ends_at, winner_user_id
                                FROM contests ORDER BY id DESC LIMIT %s""", (limit,)).fetchall()

    @staticmethod
    def set_message_id(cid, message_id):
        with db_conn() as c:
            c.execute("UPDATE contests SET message_id = %s WHERE id = %s", (message_id, cid))

    @staticmethod
    def join(cid, uid, name):
        """مستخدم سجّل باسم — مرة واحدة فقط."""
        try:
            with db_conn() as c:
                cur = c.execute("""INSERT INTO contest_entries (contest_id, user_id, name, created_at)
                                   VALUES (%s, %s, %s, %s) RETURNING id""",
                                (cid, uid, name[:80], now_iso()))
                return True, int(cur.fetchone()[0])
        except psycopg2.IntegrityError:
            return False, None

    @staticmethod
    def vote(cid, voter_id, entry_id):
        """تصويت واحد لكل شخص في المسابقة."""
        try:
            with db_conn() as c:
                c.execute("""INSERT INTO contest_votes (contest_id, voter_id, entry_id, voted_at)
                             VALUES (%s, %s, %s, %s)""",
                          (cid, voter_id, entry_id, now_iso()))
                c.execute("UPDATE contest_entries SET votes = votes + 1 WHERE id = %s", (entry_id,))
            return True
        except psycopg2.IntegrityError:
            return False

    @staticmethod
    def entries(cid, limit=50):
        with db_conn() as c:
            return c.execute("""SELECT id, user_id, name, votes FROM contest_entries
                                WHERE contest_id = %s ORDER BY votes DESC, id ASC LIMIT %s""",
                             (cid, limit)).fetchall()

    @staticmethod
    def has_voted(cid, voter_id):
        with db_conn() as c:
            return c.execute("""SELECT 1 FROM contest_votes WHERE contest_id = %s AND voter_id = %s""",
                             (cid, voter_id)).fetchone() is not None

    @staticmethod
    def has_joined(cid, uid):
        with db_conn() as c:
            return c.execute("""SELECT 1 FROM contest_entries WHERE contest_id = %s AND user_id = %s""",
                             (cid, uid)).fetchone() is not None

    @staticmethod
    def finish(cid, winner_uid=None):
        with db_conn() as c:
            c.execute("""UPDATE contests SET status = 'finished', winner_user_id = %s
                         WHERE id = %s AND status = 'active'""", (winner_uid, cid))

    @staticmethod
    def due_to_finish():
        with db_conn() as c:
            return c.execute("""SELECT id, chat_id, message_id, title, prize_text
                                FROM contests WHERE status = 'active' AND ends_at <= %s""",
                             (now_iso(),)).fetchall()


# ================================================================
# 🆕 التوصيات الآلية
# ================================================================
class AutoSignals:
    @staticmethod
    def get_prefs(uid):
        with db_conn() as c:
            row = c.execute("""SELECT enabled, interval_min, candle, trade_time, symbols,
                                      min_confidence, publish_channel, publish_group, last_run, last_symbol_idx
                               FROM auto_signal_prefs WHERE user_id = %s""", (uid,)).fetchone()
        if not row:
            return {'enabled': False, 'interval_min': 15, 'candle': 'M5',
                    'trade_time': TRADE_TIMES[0], 'symbols': '',
                    'min_confidence': 75, 'publish_channel': False, 'publish_group': False,
                    'last_run': None, 'last_symbol_idx': 0}
        keys = ('enabled', 'interval_min', 'candle', 'trade_time', 'symbols',
                'min_confidence', 'publish_channel', 'publish_group', 'last_run', 'last_symbol_idx')
        d = dict(zip(keys, list(row)))
        d['enabled'] = bool(int(d['enabled']))
        d['publish_channel'] = bool(int(d['publish_channel'] or 0))
        d['publish_group'] = bool(int(d['publish_group'] or 0))
        return d

    @staticmethod
    def save_prefs(uid, **kw):
        allowed = {'enabled', 'interval_min', 'candle', 'trade_time', 'symbols',
                   'min_confidence', 'publish_channel', 'publish_group', 'last_run', 'last_symbol_idx'}
        with db_conn() as c:
            c.execute("""INSERT INTO auto_signal_prefs (user_id) VALUES (%s)
                         ON CONFLICT (user_id) DO NOTHING""", (uid,))
            sets = []
            args = []
            for k, v in kw.items():
                if k in allowed:
                    if k in ('enabled', 'publish_channel', 'publish_group'):
                        v = 1 if v else 0
                    sets.append(f"{k} = %s")
                    args.append(v)
            if sets:
                args.append(now_iso())
                args.append(uid)
                c.execute(f"UPDATE auto_signal_prefs SET {', '.join(sets)}, updated_at = %s WHERE user_id = %s", args)

    @staticmethod
    def enabled_users():
        with db_conn() as c:
            return c.execute("""SELECT user_id, interval_min, candle, trade_time, symbols,
                                       min_confidence, publish_channel, publish_group, last_run, last_symbol_idx
                                FROM auto_signal_prefs WHERE enabled = 1""").fetchall()

    @staticmethod
    def update_last(uid, symbol_idx=None):
        with db_conn() as c:
            if symbol_idx is not None:
                c.execute("""UPDATE auto_signal_prefs SET last_run = %s, last_symbol_idx = %s
                             WHERE user_id = %s""", (now_iso(), symbol_idx, uid))
            else:
                c.execute("UPDATE auto_signal_prefs SET last_run = %s WHERE user_id = %s", (now_iso(), uid))

    @staticmethod
    def should_run(pref, now=None):
        if not pref.get('last_run'):
            return True
        try:
            last = datetime.strptime(pref['last_run'][:19], '%Y-%m-%d %H:%M:%S')
        except (ValueError, TypeError):
            return True
        interval = int(pref.get('interval_min') or 15)
        return (datetime.now() - last).total_seconds() >= interval * 60


# ================================================================
# 🆕 الأخبار + تنبيهات الجلسات
# ================================================================
class NewsFeed:
    @staticmethod
    def already_posted(event_key):
        with db_conn() as c:
            return c.execute("SELECT 1 FROM news_posts WHERE event_key = %s", (event_key,)).fetchone() is not None

    @staticmethod
    def mark_posted(event_key, chat_id, message_id, title, currency, event_time):
        try:
            with db_conn() as c:
                c.execute("""INSERT INTO news_posts
                             (event_key, chat_id, message_id, title, currency, event_time, posted_at)
                             VALUES (%s, %s, %s, %s, %s, %s, %s)
                             ON CONFLICT (event_key) DO NOTHING""",
                          (event_key, str(chat_id), message_id, title, currency, event_time, now_iso()))
        except Exception:
            pass

    @staticmethod
    def cleanup_old(days=1):
        cutoff = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d 00:00:00')
        with db_conn() as c:
            cur = c.execute("DELETE FROM news_posts WHERE posted_at < %s", (cutoff,))
            return cur.rowcount


class SessionAlerts:
    @staticmethod
    def already_posted(session_key, day, chat_id):
        with db_conn() as c:
            return c.execute("""SELECT 1 FROM session_alerts
                                WHERE session_key = %s AND day = %s AND chat_id = %s""",
                             (session_key, day, str(chat_id))).fetchone() is not None

    @staticmethod
    def mark_posted(session_key, day, chat_id, message_id):
        try:
            with db_conn() as c:
                c.execute("""INSERT INTO session_alerts
                             (session_key, day, chat_id, message_id, posted_at)
                             VALUES (%s, %s, %s, %s, %s)
                             ON CONFLICT (session_key, day, chat_id) DO NOTHING""",
                          (session_key, day, str(chat_id), message_id, now_iso()))
        except Exception:
            pass


# ================================================================
# 🆕 KV + تتبع الرسائل (لـ /clear)
# ================================================================
class BotKV:
    @staticmethod
    def get(key, default=None):
        with db_conn() as c:
            row = c.execute("SELECT value FROM bot_kv WHERE key = %s", (key,)).fetchone()
        return row[0] if row else default

    @staticmethod
    def set(key, value):
        with db_conn() as c:
            c.execute("""INSERT INTO bot_kv (key, value, updated_at) VALUES (%s, %s, %s)
                         ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at""",
                      (key, str(value), now_iso()))


class BotMessages:
    """تتبع رسائل البوت لحذفها عند /clear — أقصى 200 رسالة/محادثة."""
    @staticmethod
    def track(chat_id, message_id, kind='misc', ref_id=None):
        try:
            with db_conn() as c:
                c.execute("""INSERT INTO bot_messages (chat_id, message_id, kind, ref_id, created_at)
                             VALUES (%s, %s, %s, %s, %s)
                             ON CONFLICT (chat_id, message_id) DO NOTHING""",
                          (str(chat_id), message_id, kind, ref_id, now_iso()))
        except Exception:
            pass

    @staticmethod
    def fetch(chat_id, kind=None, limit=100):
        with db_conn() as c:
            if kind:
                return c.execute("""SELECT message_id FROM bot_messages
                                    WHERE chat_id = %s AND kind = %s
                                    ORDER BY id DESC LIMIT %s""",
                                 (str(chat_id), kind, limit)).fetchall()
            return c.execute("""SELECT message_id FROM bot_messages
                                WHERE chat_id = %s ORDER BY id DESC LIMIT %s""",
                             (str(chat_id), limit)).fetchall()

    @staticmethod
    def clear(chat_id):
        with db_conn() as c:
            c.execute("DELETE FROM bot_messages WHERE chat_id = %s", (str(chat_id),))


# ================================================================
# 🆕 حاسبة الحجم
# ================================================================
def position_size(capital, risk_pct, entry, sl):
    if not capital or not risk_pct or entry is None or sl is None:
        return None
    dist = abs(entry - sl)
    if capital <= 0 or risk_pct <= 0 or dist == 0:
        return None
    amt = capital * risk_pct / 100
    units = amt / dist
    return {'amount': amt, 'distance': dist, 'units': units, 'lots': units / 100000}


def calc_suggested_block(uid, p, lang):
    """يبني بلوك الحاسبة التلقائية من بيانات الإشارة."""
    if p.get('decision') not in ('buy', 'sell'):
        return ''
    calc = get_calc_defaults(uid)
    if not calc.get('capital') or p.get('entry') is None or p.get('sl') is None:
        return ''
    r = position_size(calc['capital'], calc['risk_pct'], p['entry'], p['sl'])
    if not r:
        return ''
    if lang == 'ar':
        return (f"\n🧮 **الحجم المقترح** (رأس مال {calc['capital']:.0f}، مخاطرة {calc['risk_pct']}%):\n"
                f"📦 {r['units']:,.2f} وحدة ≈ {r['lots']:.3f} لوت | 💵 مخاطرة {r['amount']:,.2f}")
    return (f"\n🧮 **Suggested size** (capital {calc['capital']:.0f}, risk {calc['risk_pct']}%):\n"
            f"📦 {r['units']:,.2f} units ≈ {r['lots']:.3f} lots | 💵 risk {r['amount']:,.2f}")


log.info("✅ Part 2 loaded: all models & data layer ready")

# ================================================================
#  Obeida Trading Bot V10.0 — Part 3/5: Helpers, Prompt, Market
# ================================================================


# ================================================================
# النصوص داخل البروميت والعناوين
# ================================================================
L = {
    'ar': dict(
        tech='📊 **التحليل الفني:**', protocol='بروتوكول الفشل الذاتي', valid='الصورة صالحة',
        invalid='الصورة غير صالحة - يرجى إرسال صورة أوضح', asset_seen='الأصل في الصورة',
        platform_time='الوقت على المنصة', structure='حالة الهيكل', liquidity='خريطة السيولة', pattern='نمط الشموع',
        execs='🎯 **الإشارة التنفيذية:**', recs='🎯 **التوصية:**', price='السعر الحالي', candle_state='حالة الشمعة',
        decision='القرار الفني', strength='قوة الإشارة', entry_type='نوع الدخول', entry_time='وقت الدخول',
        targets='💰 **الأهداف والوقف:**', entry='نقطة الدخول', tp1='TP1', tp2='TP2', tp3='TP3', sl='وقف الخسارة',
        risk='⚠️ **المخاطر:**', conf='مستوى الثقة', trap='تنبيه فخ السيولة', timing='⏳ **التوقيت:**',
        duration='المدة المتوقعة', reason='السبب'),
    'en': dict(
        tech='📊 **Technical analysis:**', protocol='Self-check protocol', valid='Image valid',
        invalid='Image invalid - send a clearer image', asset_seen='Asset in image',
        platform_time='Platform time', structure='Structure', liquidity='Liquidity map', pattern='Candle pattern',
        execs='🎯 **Execution signal:**', recs='🎯 **Recommendation:**', price='Current price', candle_state='Candle state',
        decision='Technical decision', strength='Signal strength', entry_type='Entry type', entry_time='Entry timing',
        targets='💰 **Targets & stop:**', entry='Entry point', tp1='TP1', tp2='TP2', tp3='TP3', sl='Stop loss',
        risk='⚠️ **Risk:**', conf='Confidence level', trap='Liquidity trap alert', timing='⏳ **Timing:**',
        duration='Expected duration', reason='Reason'),
}
H = {
    'ar': dict(title_a='تحليل شارت Obeida V' + VERSION, title_r='توصية Obeida V' + VERSION, asset='الأصل', frame='الفريم',
               type='نوع الصفقة', session='الجلسة', models='النماذج', channel='القناة',
               disclaimer='⚠️ إدارة رأس المال واجبة — ليست نصيحة مالية.', caution='🛡️ وضع الحذر', rr='نسبة R:R',
               bad_levels='⚠️ المستويات غير منطقية — تحقق يدوياً.',
               tie='⚠️ تضارب — القرار: انتظار.', generic='من الصورة',
               counted_no='ℹ️ لم يُحتسب: لا توجد إشارة واضحة.',
               no_trade='🚫 **فلتر عدم التداول:**',
               drawn='🖼 **رسم المستويات:**'),
    'en': dict(title_a='Obeida Chart V' + VERSION, title_r='Obeida Signal V' + VERSION, asset='Asset', frame='Timeframe',
               type='Trade type', session='Session', models='Models', channel='Channel',
               disclaimer='⚠️ Manage your capital — not financial advice.', caution='🛡️ Cautious mode', rr='R:R',
               bad_levels='⚠️ Illogical levels — verify manually.',
               tie='⚠️ Disagreement — decision: wait.', generic='from image',
               counted_no='ℹ️ Not counted: no clear signal.',
               no_trade='🚫 **No-trade filter:**',
               drawn='🖼 **Levels drawn:**'),
}
DEC_LABEL = {'buy': ('شراء 🟢', 'Buy 🟢'), 'sell': ('بيع 🔴', 'Sell 🔴'), 'wait': ('انتظار 🟡', 'Wait 🟡')}
WHAT_LABEL = {'analysis': ('تحليل', 'analyses'), 'rec': ('توصية', 'signals')}


def lab_re(key):
    return '|'.join(re.escape(x) for x in {L['ar'][key], L['en'][key]})


# ================================================================
# مثال التنسيق داخل البروميت
# ================================================================
def _example(kind, lang):
    l = L[lang]
    ar = lang == 'ar'
    rec = (f"• **{l['protocol']}:** {l['valid']}\n{l['recs']}\n"
           f"• **{l['decision']}:** {'شراء 🟢' if ar else 'Buy 🟢'}\n"
           f"• **{l['strength']}:** {'عالية 🔥' if ar else 'High 🔥'}\n"
           f"• **{l['price']}:** 1.1992\n• **{l['entry']}:** 1.1990\n"
           f"• 🎯 **TP1:** 1.2020\n• 🎯 **TP2:** 1.2060\n• 🎯 **TP3:** 1.2100\n• 🛑 **{l['sl']}:** 1.1955\n"
           f"• **{l['conf']}:** 74\n• **{l['duration']}:** {'10-15 دقيقة' if ar else '10-15 min'}\n"
           f"• **{l['reason']}:** {'كسر هيكلي صاعد وإعادة اختبار دعم' if ar else 'Bullish BOS, support retest'}")
    if kind == 'rec':
        return rec
    return (f"{l['tech']}\n• **{l['protocol']}:** {l['valid']}\n• **{l['platform_time']}:** 13:54\n"
            f"• **{l['structure']}:** {'صاعد؛ قمم وقيعان أعلى' if ar else 'Bullish; HH/HL'}\n"
            f"• **{l['liquidity']}:** {'BSL فوق 1.2020 / SSL تحت 1.1950' if ar else 'BSL above 1.2020 / SSL below 1.1950'}\n"
            f"• **{l['pattern']}:** {'ابتلاع شرائي' if ar else 'Bullish engulfing'}\n\n"
            f"{l['execs']}\n• **{l['price']}:** 1.1992\n• **{l['candle_state']}:** {'مفتوحة خضراء' if ar else 'Open, green'}\n"
            f"• **{l['decision']}:** {'شراء 🟢' if ar else 'Buy 🟢'}\n"
            f"• **{l['strength']}:** {'عالية 🔥' if ar else 'High 🔥'}\n"
            f"• **{l['entry_type']}:** {'إعادة اختبار' if ar else 'Retest'}\n"
            f"• **{l['entry_time']}:** {'بعد إغلاق الشمعة' if ar else 'After candle close'}\n\n"
            f"{l['targets']}\n• **{l['entry']}:** 1.1990\n• 🎯 **TP1:** 1.2020\n• 🎯 **TP2:** 1.2060\n"
            f"• 🎯 **TP3:** 1.2100\n• 🛑 **{l['sl']}:** 1.1955\n\n"
            f"{l['risk']}\n• **{l['conf']}:** 74\n• **{l['trap']}:** {'غير نشط' if ar else 'inactive'}\n\n"
            f"{l['timing']}\n• **{l['duration']}:** {'10-15 دقيقة' if ar else '10-15 min'}")


def build_prompt(symbol, frames, trade_time, session, lang, mode, n_images, tz='UTC',
                 kind='analysis', market=None, symbol_display=None):
    l = L[lang]
    dur = DURATION_LABELS.get(trade_time, (trade_time, trade_time))[1 if lang == 'en' else 0]
    multi = ''
    if n_images > 1:
        multi = (f"\n📚 الصور ({n_images}) نفس الأصل بفريمات: {', '.join(frames)}.")
    caution = ''
    if mode == 'caution':
        caution = ("\n🛡️ **وضع الحذر:** لا تعطِ شراء/بيع إلا بثقة ≥ 75 ومساحة ≥ 1.5× المخاطرة.")
    lang_rule = '' if lang == 'ar' else "\n🌐 Write ENTIRE answer in English with English labels."
    seen = ''
    if kind == 'analysis' and symbol == 'CHART':
        seen = f"\n- أضف **{l['asset_seen']}:** باسم الأصل والفريم من الصورة."
    what = ("توصية تنفيذية مختصرة" if kind == 'rec' else "تحليل فني منظم للشارت")
    market_line = market_prompt_line(market)
    shown = symbol_display or symbol
    return f"""أنت محلل أسواق محترف (SMC / Wyckoff / Price Action). المطلوب: {what}.

📋 **بيانات الجلسة:** الأصل: {shown} | الفريم: {', '.join(frames)} | نوع الصفقة: {dur}
الجلسة: {session['session']} ({session['utc_time']}) — التقلب: {session['volatility']} | منطقتك: {tz}{market_line}{multi}{caution}{lang_rule}

🧭 **قواعد القرار (إلزامية):**
1) إن كانت الصورة صالحة فأعطِ **اتجاهاً (شراء/بيع) مع أرقام كاملة**: دخول، وقف، TP1, TP2, TP3، وثقة رقمية.
2) «انتظار» مسموح فقط في نطاق عرضي ضيق جداً — وحتى حينها اكتب خطة مشروطة بأرقام.
3) عدم اليقين **يخفّض الثقة** ولا يلغي الإشارة. الثقة رقم (0-100).
4) الأرقام من محور السعر: الوقف خلف آخر قمة/قاع، والأهداف عند سيولة ظاهرة.
5) لا «—» إلا لرقم غير مقروء. لا تخترع أسعاراً.
6) الزخم وحده ليس أماناً: ذيول طويلة = رفض، سحب سيولة = كسر وهمي محتمل.
7) إن كانت الصورة غير صالحة اكتب «{l['protocol']}: {l['invalid']}» فقط.

✍️ **الأسلوب:** سطر قصير (≤ 15 كلمة)، بلا أقواس مربعة، بلا فقرات، بنفس العناوين.{seen}
📌 مثال (أرقام وهمية):
━━━━━━━━━━━━━━━━━━
{_example(kind, lang)}
━━━━━━━━━━━━━━━━━━
اكتب الآن بنفس التنسيق بأرقام الصورة.
"""


# ================================================================
# تنظيف رد النموذج
# ================================================================
def tidy_model_text(raw):
    out = []
    for line in (raw or '').split('\n'):
        line = line.rstrip()
        line = re.sub(r'(:\*\*|:|：)\s*\[([^\[\]]+)\]\s*$', r'\1 \2', line)
        if len(line) > 260:
            cut = max(line.rfind('؛', 0, 255), line.rfind('.', 0, 255), line.rfind(';', 0, 255))
            line = (line[:cut] if cut > 120 else line[:255]).rstrip() + '…'
        out.append(line)
    return "\n".join(out).strip()


def clean_model_text(raw):
    t = raw.strip()
    t = re.sub(r'^```[a-zA-Z]*\n?|\n?```$', '', t).strip()
    return t


# ================================================================
# استدعاء النموذج + تصنيف الأخطاء
# ================================================================
def _classify_provider_error(status, text):
    t = (text or '')[:300]
    low = t.lower()
    detail = re.sub(r'\s+', ' ', t)[:120]
    if status in (401, 403):
        return 'auth', detail
    if status == 402 or 'quota' in low or 'insufficient' in low or 'billing' in low:
        return 'quota', detail
    if status == 429:
        return 'rate', detail
    if status in (400, 413, 422):
        return 'bad', detail
    if status >= 500:
        return 'server', detail
    return 'unknown', detail


def _post_chat(body, timeout):
    return requests.post(API_URL, json=body, timeout=timeout,
                         headers={"Authorization": f"Bearer {API_KEY}",
                                  "Content-Type": "application/json"})


async def _chat_call(body, timeout=60, retries=2):
    kind, detail, status = 'unknown', '', 0
    loop = asyncio.get_running_loop()
    for attempt in range(retries):
        try:
            r = await loop.run_in_executor(None, lambda: _post_chat(body, timeout))
            if r.status_code == 200:
                data = r.json()
                content = (((data.get('choices') or [{}])[0].get('message') or {}).get('content') or '').strip()
                if not content:
                    return {'ok': False, 'error_kind': 'empty', 'error': 'empty', 'status': 200}
                return {'ok': True, 'content': content}
            status = r.status_code
            kind, detail = _classify_provider_error(status, r.text)
            log.warning("MODEL FAIL status=%s kind=%s %s", status, kind, detail[:80])
            if status in (400, 401, 402, 403, 413, 422):
                break
        except Exception as e:
            kind, detail, status = 'network', str(e)[:120], 0
            log.warning("MODEL NETWORK: %s", detail)
        if attempt < retries - 1:
            await asyncio.sleep(2)
    return {'ok': False, 'error_kind': kind, 'error': detail, 'status': status}


async def _call_model(model, prompt, images_b64, max_tokens=4000):
    content = [{"type": "text", "text": prompt}] + [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images_b64]
    body = {"model": model, "messages": [{"role": "user", "content": content}],
            "max_tokens": max_tokens, "temperature": 0.1, "top_p": 0.9}
    t0 = time.time()
    res = await _chat_call(body, timeout=120)
    res['model'] = model
    res['latency_ms'] = int((time.time() - t0) * 1000)
    return res


_provider_alerts = {}
_error_times = []


async def _alert_admin_provider(context, kind, detail):
    if kind in ('rate', 'network', 'empty', 'server', 'bad', 'unknown'):
        return
    if time.time() - _provider_alerts.get(kind, 0) < 900:
        return
    _provider_alerts[kind] = time.time()
    await notify_admins(context.bot, f"🚨 **خطأ مزود AI**\nالنوع: `{kind}`\n{detail}", perm='system')


# ================================================================
# تحليل الإشارة
# ================================================================
def classify_decision(txt):
    t = (txt or '').lower()
    has_buy = 'شراء' in t or 'buy' in t
    has_sell = 'بيع' in t or 'sell' in t
    if has_buy and not has_sell:
        return 'buy'
    if has_sell and not has_buy:
        return 'sell'
    return 'wait'


def _field(clean, key):
    m = re.search(rf'^[^\w\n]*(?:{lab_re(key)})[ \t]*[:：][ \t]*(.+)$', clean, re.M)
    return m.group(1).strip() if m else None


def levels_valid(decision, entry, sl, tps):
    tps = [t for t in tps if t is not None]
    if decision not in ('buy', 'sell') or entry is None or sl is None or not tps:
        return False
    if decision == 'buy':
        return sl < entry and all(t > entry for t in tps)
    return sl > entry and all(t < entry for t in tps)


_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬', '01234567890123456789.,')


def to_float(s):
    if s is None:
        return None
    s = str(s).translate(_DIGITS)
    m = re.search(r'\d[\d,\.]*', s)
    if not m:
        return None
    tok = m.group(0).rstrip('.,')
    if ',' in tok and '.' in tok:
        tok = tok.replace(',', '')
    elif ',' in tok:
        tok = tok.replace(',', '') if re.fullmatch(r'\d{1,3}(,\d{3})+', tok) else tok.replace(',', '.')
    try:
        return float(tok)
    except ValueError:
        return None


def parse_signal(text):
    clean = strip_md(text)
    dec_raw = _field(clean, 'decision') or ''
    decision = classify_decision(dec_raw)
    conf = None
    cf = _field(clean, 'conf')
    if cf:
        m = re.search(r'\d{1,3}', cf.translate(_DIGITS))
        if m:
            conf = max(0, min(100, int(m.group(0))))
    p = {'decision': decision, 'decision_raw': dec_raw, 'confidence': conf,
         'price': to_float(_field(clean, 'price')), 'entry': to_float(_field(clean, 'entry')),
         'sl': to_float(_field(clean, 'sl')), 'tp1': to_float(_field(clean, 'tp1')),
         'tp2': to_float(_field(clean, 'tp2')), 'tp3': to_float(_field(clean, 'tp3'))}
    p['levels_valid'] = levels_valid(decision, p['entry'], p['sl'], [p['tp1'], p['tp2'], p['tp3']])
    return p


def is_invalid_image(raw):
    bad = any(L[x]['invalid'] in raw for x in ('ar', 'en'))
    good = any(L[x]['valid'] in raw and L[x]['invalid'] not in raw for x in ('ar', 'en'))
    return bad and not good


def compute_rr(entry, sl, tps):
    if entry is None or sl is None or entry == sl:
        return []
    risk = abs(entry - sl)
    return [(i, abs(tp - entry) / risk) for i, tp in enumerate(tps, 1) if tp is not None]


def compute_consensus(results):
    oks = [i for i, r in enumerate(results) if r.get('ok')]
    if not oks:
        return None
    groups = Counter(results[i]['decision'] for i in oks).most_common()
    best_n = groups[0][1]
    leaders = [g for g, n in groups if n == best_n]
    tie = len(leaders) > 1
    if tie:
        cands = [i for i in oks if results[i]['decision'] == 'wait'] or oks
        primary = min(cands, key=lambda i: results[i].get('confidence') or 0)
        group = 'wait'
    else:
        group = leaders[0]
        cands = [i for i in oks if results[i]['decision'] == group]
        primary = max(cands, key=lambda i: results[i].get('confidence') or 0)
    return {'primary': primary, 'group': group, 'agree': 0 if tie else best_n,
            'total': len(oks), 'tie': tie}


def build_header(lang, decision, symbol, frames, trade_time, session, tz, mode,
                 kind='analysis', seen=None):
    h = H[lang]
    emoji = {'buy': '🟢', 'sell': '🔴'}.get(decision, '🟡')
    dur = DURATION_LABELS.get(trade_time, (trade_time, trade_time))[1 if lang == 'en' else 0]
    shown = (seen or h['generic']) if symbol == 'CHART' else asset_name(symbol, lang)
    icon = '📊' if kind == 'analysis' else '📈'
    lines = [f"{emoji} {icon} **{h['title_a'] if kind == 'analysis' else h['title_r']}** {emoji}",
             "━━━━━━━━━━━━━━━━━━",
             f"💎 **{h['asset']}:** {shown}",
             f"⏱️ **{h['frame']}:** {', '.join(frames)}",
             f"🎯 **{h['type']}:** {dur}",
             f"🌍 **{h['session']}:** {session['session']} — {session['volatility']}",
             f"🕐 **UTC:** {session['utc_time']} | **{tz}:** {session['local_time']}"]
    if mode == 'caution':
        lines.append(h['caution'])
    lines.append("━━━━━━━━━━━━━━━━━━")
    return "\n".join(lines)


def rr_block(p, lang):
    h = H[lang]
    if p['decision'] not in ('buy', 'sell'):
        return ''
    if not p['levels_valid']:
        return h['bad_levels'] if (p['entry'] is not None or p['sl'] is not None) else ''
    parts = [f"TP{i} 1:{rr:.2f}" for i, rr in compute_rr(p['entry'], p['sl'], [p['tp1'], p['tp2'], p['tp3']])]
    return f"📐 **{h['rr']}** — " + " | ".join(parts) if parts else ''


# ================================================================
# أدوات النص/تيليجرام
# ================================================================
def md_to_html(text):
    s = html.escape(text or '', quote=False)
    s = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', s, flags=re.S)
    s = re.sub(r'`([^`\n]+)`', r'<code>\1</code>', s)
    return s


def strip_md(text):
    return (text or '').replace('**', '').replace('`', '')


def split_text(text, limit=3800):
    text = text or ''
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ''
    for line in text.split('\n'):
        while len(line) > limit:
            if cur:
                chunks.append(cur)
                cur = ''
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    return chunks


def _track_msg(chat_id, message_id, kind='misc', ref_id=None):
    if message_id and chat_id:
        BotMessages.track(chat_id, message_id, kind, ref_id)


async def _safe_reply(message, text, **kw):
    kw.pop('parse_mode', None)
    kind = kw.pop('_kind', 'misc')
    ref = kw.pop('_ref', None)
    chunks = split_text(text)
    last = None
    for i, ch in enumerate(chunks):
        k = dict(kw) if i == len(chunks) - 1 else {a: b for a, b in kw.items() if a != 'reply_markup'}
        try:
            last = await message.reply_text(md_to_html(ch), parse_mode=ParseMode.HTML, **k)
        except BadRequest:
            last = await message.reply_text(strip_md(ch), **k)
        if last:
            _track_msg(message.chat_id, last.message_id, kind, ref)
    return last


async def _safe_edit(msg, text, **kw):
    kw.pop('parse_mode', None)
    try:
        await msg.edit_text(md_to_html(text), parse_mode=ParseMode.HTML, **kw)
        return True
    except BadRequest as e:
        if 'not modified' in str(e).lower():
            return True
    except Exception:
        return False
    try:
        await msg.edit_text(strip_md(text), **kw)
        return True
    except Exception:
        return False


async def _deliver(message, wait_msg, text, markup=None, kind='misc', ref=None):
    chunks = split_text(text)
    for i, ch in enumerate(chunks):
        mk = markup if i == len(chunks) - 1 else None
        if i == 0 and wait_msg is not None:
            if await _safe_edit(wait_msg, ch, reply_markup=mk):
                continue
        await _safe_reply(message, ch, reply_markup=mk, _kind=kind, _ref=ref)


async def _send(bot, chat_id, text, kind='misc', ref=None, **kw):
    kw.pop('parse_mode', None)
    try:
        msg = await bot.send_message(chat_id=chat_id, text=md_to_html(text), parse_mode=ParseMode.HTML, **kw)
    except BadRequest:
        msg = await bot.send_message(chat_id=chat_id, text=strip_md(text), **kw)
    if msg:
        _track_msg(chat_id, msg.message_id, kind, ref)
    return msg


async def notify_admins(bot, text, perm=None, **kw):
    for aid in Admins.all_ids():
        if perm and not Admins.has_perm(aid, perm):
            continue
        try:
            await _send(bot, aid, text, **kw)
        except Exception:
            pass


# ================================================================
# الصور
# ================================================================
def compress_image(path, max_size=MAX_IMAGE_SIZE, quality=IMAGE_QUALITY):
    try:
        with Image.open(path) as img:
            if img.mode in ('RGBA', 'LA', 'P'):
                img = img.convert('RGBA')
                bg = Image.new('RGB', img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1])
                img = bg
            elif img.mode != 'RGB':
                img = img.convert('RGB')
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            out = f"{os.path.splitext(path)[0]}_c.jpg"
            img.save(out, 'JPEG', quality=quality, optimize=True)
            return out
    except Exception as e:
        log.warning("compress: %s", e)
        return path


def encode_image(path):
    try:
        with open(path, 'rb') as f:
            return base64.b64encode(f.read()).decode()
    except Exception:
        return None


def safe_remove(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def keep_path(sid, i):
    return os.path.join(IMAGE_CACHE_DIR, f"keep_{sid}_{i}.jpg")


def cleanup_old_images(max_age_hours=3):
    now = time.time()
    try:
        for f in os.listdir(IMAGE_CACHE_DIR):
            p = os.path.join(IMAGE_CACHE_DIR, f)
            if os.path.isfile(p) and now - os.path.getmtime(p) > max_age_hours * 3600:
                safe_remove(p)
    except Exception:
        pass


def fmt_price(x):
    if x is None:
        return '—'
    return f"{x:.5f}".rstrip('0').rstrip('.') if abs(x) < 100 else f"{x:.2f}"


# ================================================================
# رسم المستويات
# ================================================================
def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_levels(src_path, levels, calib, out_path):
    colors = {'ENTRY': (30, 144, 255), 'SL': (220, 20, 60),
              'TP1': (34, 139, 34), 'TP2': (34, 139, 34), 'TP3': (34, 139, 34)}
    img = Image.open(src_path).convert('RGB')
    W, Hh = img.size
    items = {k: v for k, v in levels.items() if v is not None}
    ys = None
    if calib:
        try:
            p1, y1, p2, y2 = (float(calib[k]) for k in ('p1', 'y1', 'p2', 'y2'))
            if p1 != p2 and y1 != y2 and 0 <= y1 <= 1 and 0 <= y2 <= 1:
                ys = {k: (y1 + (v - p1) * (y2 - y1) / (p2 - p1)) * Hh for k, v in items.items()}
                if not all(-0.02 * Hh <= y <= 1.02 * Hh for y in ys.values()):
                    ys = None
        except (KeyError, TypeError, ValueError):
            ys = None
    f = _font(max(14, Hh // 45))
    if ys:
        d = ImageDraw.Draw(img)
        for k, y in ys.items():
            col = colors.get(k, (255, 165, 0))
            d.line([(0, y), (W, y)], fill=col, width=2)
            d.text((8, max(0, y - Hh // 40)), f"{k} {fmt_price(items[k])}", fill=col, font=f)
        mode = 'precise'
    else:
        panel = 300
        canvas = Image.new('RGB', (W + panel, Hh), (18, 18, 30))
        canvas.paste(img, (0, 0))
        d = ImageDraw.Draw(canvas)
        y = 20
        for k, v in sorted(items.items(), key=lambda kv: -kv[1]):
            col = colors.get(k, (255, 165, 0))
            d.rectangle([W + 12, y, W + 22, y + 22], fill=col)
            d.text((W + 32, y), f"{k}  {fmt_price(v)}", fill=(235, 235, 235), font=f)
            y += 38
        img, mode = canvas, 'panel'
    img.save(out_path, 'PNG')
    return mode


async def request_calibration(b64):
    prompt = ('انظر إلى محور الأسعار في صورة الشارت. اختر سعرين ظاهرين فعلاً. '
              'أعد JSON فقط: {"p1": السعر العلوي, "y1": 0.0, "p2": السعر السفلي, "y2": 1.0} '
              'حيث y1, y2 كنسبة من ارتفاع الصورة. إن لم يظهر المحور أعد {}.')
    res = await _call_model(ANALYSIS_MODELS[0], prompt, [b64], max_tokens=200)
    if not res.get('ok'):
        return None
    m = re.search(r'\{.*\}', res['content'], re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return {k: to_float(data[k]) if k.startswith('p') else float(data[k]) for k in ('p1', 'y1', 'p2', 'y2')}
    except Exception:
        return None


# ================================================================
# الجلسة السوقية
# ================================================================
def get_market_session(uid=None, lang='ar'):
    try:
        utc = datetime.now(pytz.UTC)
        h = utc.hour
        if 13 <= h < 17:
            s, v = 'ln_ny', 'very_high'
        elif 8 <= h < 13:
            s, v = 'london', 'high'
        elif 17 <= h < 22:
            s, v = 'ny', 'high'
        elif 0 <= h < 8:
            s, v = 'tokyo', 'low'
        else:
            s, v = 'sydney', 'low'
        i = 1 if lang == 'en' else 0
        tz = pytz.timezone(get_user_timezone(uid) if uid else 'Asia/Gaza')
        return {'session': SESSION_NAMES[s][i], 'volatility': VOL_NAMES[v][i],
                'utc_time': utc.strftime('%H:%M UTC'),
                'local_time': datetime.now(tz).strftime('%H:%M'),
                'utc_hour': h, 'key': s}
    except Exception:
        return {'session': 'عالمية', 'volatility': 'متوسطة', 'utc_time': '--:--',
                'local_time': '--:--', 'utc_hour': 12, 'key': 'global'}


def market_state(symbol, now=None):
    s = (symbol or '').upper()
    if 'OTC' in s or s in ('CHART', ''):
        return 'open'
    now = now or datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour + now.minute / 60
    if wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 22):
        return 'closed'
    jpy_like = any(x in s for x in ('JPY', 'AUD', 'NZD'))
    return 'quiet' if (h >= 22 or h < 6) and not jpy_like else 'open'


def session_warnings(lang='ar', now=None, symbol=''):
    s_up = (symbol or '').upper()
    if 'OTC' in s_up or s_up == 'CHART':
        return []
    now = now or datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour + now.minute / 60
    ar = lang != 'en'
    out = []
    if wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 22):
        out.append("🕳 السوق مغلق (عطلة الأسبوع)." if ar else "🕳 Market closed (weekend).")
        return out
    jpy_like = any(x in s_up for x in ('JPY', 'AUD', 'NZD'))
    if (h >= 22 or h < 6) and not jpy_like:
        out.append("😴 جلسة هادئة — خفّض الثقة أو انتظر." if ar else "😴 Quiet session — lower confidence.")
    if 7 <= h < 7.5:
        out.append("🔔 افتتاح لندن: تذبذب." if ar else "🔔 London open: whipsaws.")
    if 13 <= h < 13.75:
        out.append("🔔 افتتاح نيويورك: تقلب حاد." if ar else "🔔 NY open: sharp volatility.")
    if 16 <= h < 17:
        out.append("🔔 إغلاق لندن: انعكاسات." if ar else "🔔 London close: reversals.")
    return out


# ================================================================
# الأخبار (ForexFactory)
# ================================================================
_news = {'ts': 0, 'data': []}
NEWS_URL = os.environ.get('NEWS_URL', 'https://nfs.faireconomy.media/ff_calendar_thisweek.json')
KNOWN_CCY = {'USD', 'EUR', 'GBP', 'JPY', 'CHF', 'AUD', 'CAD', 'NZD', 'CNY'}


def fetch_news():
    if time.time() - _news['ts'] < 1800 and _news['data']:
        return _news['data']
    try:
        r = requests.get(NEWS_URL, timeout=10)
        if r.status_code == 200:
            _news['data'] = r.json()
    except Exception as e:
        log.info("news fetch: %s", e)
    _news['ts'] = time.time()
    return _news['data']


def symbol_currencies(symbol):
    s = (symbol or '').upper()
    cur = {c for c in re.findall(r'[A-Z]{3}', s.replace('/', ' ')) if c in KNOWN_CCY}
    if any(k in s for k in ('GOLD', 'SILVER', 'OIL', 'NATURAL', 'S&P', 'DOW', 'NASDAQ',
                            'APPLE', 'AMAZON', 'GOOGLE', 'FACEBOOK', 'MICROSOFT', 'TESLA', 'NETFLIX', 'INTEL')):
        cur.add('USD')
    return cur or {'USD'}


def upcoming_high_impact(symbol, window_min=45, events=None, now=None):
    events = events if events is not None else fetch_news()
    now = now or datetime.now(timezone.utc)
    cur = symbol_currencies(symbol)
    found = []
    for ev in events or []:
        try:
            if str(ev.get('impact', '')).lower() != 'high' or ev.get('country') not in cur:
                continue
            dt = datetime.fromisoformat(str(ev['date']).replace('Z', '+00:00')).astimezone(timezone.utc)
            delta = (dt - now).total_seconds() / 60
            if -15 <= delta <= window_min:
                found.append({'title': ev.get('title', ''), 'cur': ev.get('country'), 'minutes': int(delta)})
        except Exception:
            continue
    return sorted(found, key=lambda e: e['minutes'])[:3]


def news_lines(events, lang):
    out = []
    for e in events:
        if e['minutes'] >= 0:
            out.append(tr('news_warn', lang, cur=e['cur'], title=e['title'], m=e['minutes']))
        else:
            out.append(tr('news_past', lang, cur=e['cur'], title=e['title'], m=-e['minutes']))
    return out


# ================================================================
# سحب الشارت — Chart-IMG + QuickChart + ScreenshotMachine
# ================================================================
def resolve_tradingview_symbol(symbol):
    tv = TRADINGVIEW_SYMBOLS.get(symbol)
    if tv:
        return tv
    base = re.sub(r'\(.*?\)', '', symbol).replace('/', '').replace(' ', '').upper()
    return f"FX:{base}" if base else "FX:EURUSD"


def _save_chart(content, symbol, candle, ext='png'):
    safe = re.sub(r'[^\w]', '_', symbol)
    p = os.path.join(IMAGE_CACHE_DIR, f"chart_{safe}_{candle}_{int(time.time() * 1000)}.{ext}")
    with open(p, 'wb') as f:
        f.write(content)
    return p


def download_chart(symbol, candle="M1"):
    """مزود قابل للتبديل. Chart-IMG → QuickChart → ScreenshotMachine."""
    # 1) Chart-IMG (50/month free)
    if CHART_PROVIDER == 'chartimg' and CHART_API_KEY:
        try:
            tv = resolve_tradingview_symbol(symbol)
            exchange, tick = (tv.split(':', 1) if ':' in tv else ('FX', tv))
            interval = TV_INTERVALS.get(candle, '1')
            r = requests.get("https://api.chart-img.com/v1/tradingview/advanced-chart",
                             params={'symbol': tick, 'exchange': exchange, 'interval': interval,
                                     'theme': 'dark', 'width': 1280, 'height': 800},
                             headers={'x-api-key': CHART_API_KEY}, timeout=30)
            if r.status_code == 200 and len(r.content) > 5000:
                return _save_chart(r.content, symbol, candle)
            log.warning("chartimg status=%s len=%s", r.status_code, len(r.content))
        except Exception as e:
            log.warning("chartimg: %s", e)
    # 2) QuickChart (مجاني بلا حد — جودة أقل)
    if CHART_PROVIDER in ('quickchart', 'chartimg') and not (CHART_PROVIDER == 'chartimg' and CHART_API_KEY and False):
        try:
            tv = resolve_tradingview_symbol(symbol)
            interval = TV_INTERVALS.get(candle, '1')
            url = f"https://quickchart.io/chart/render/zm-candlestick/{tv}/{interval}/"
            r = requests.get(url, timeout=30)
            if r.status_code == 200 and len(r.content) > 5000:
                return _save_chart(r.content, symbol, candle)
        except Exception as e:
            log.warning("quickchart: %s", e)
    # 3) ScreenshotMachine (legacy)
    if SCREENSHOT_API_KEY:
        try:
            tv = resolve_tradingview_symbol(symbol)
            chart_url = f"https://www.tradingview.com/chart/?symbol={tv}&interval={TV_INTERVALS.get(candle, '1')}&theme=dark"
            r = requests.get("https://api.screenshotmachine.com/", timeout=45, params={
                'key': SCREENSHOT_API_KEY, 'url': chart_url, 'dimension': '1280x800',
                'device': 'desktop', 'delay': '3000', 'format': 'png', 'cacheLimit': '0'})
            if r.status_code == 200 and len(r.content) > 5000:
                return _save_chart(r.content, symbol, candle)
        except Exception as e:
            log.warning("screenshotmachine: %s", e)
    return None


# ================================================================
# بيانات السوق (Yahoo)
# ================================================================
def resolve_market_symbol(symbol):
    s = (symbol or '').strip()
    if s in ASSET_MAP:
        y, t = ASSET_MAP[s]
        return {'yahoo': y, 'twelve': t}
    base = re.sub(r'\s*\(.*?\)', '', s).upper().replace(' ', '')
    m = re.fullmatch(r'([A-Z]{3})/?(USDT|USD|[A-Z]{3})', base)
    if m:
        a, b = m.group(1), m.group(2)
        if a in CRYPTO_CCY:
            return {'yahoo': f"{a}-USD", 'twelve': f"{a}/USD"}
        if a in FX_CCY and b in FX_CCY:
            return {'yahoo': f"{a}{b}=X", 'twelve': f"{a}/{b}"}
    return None


def aggregate_candles(candles, n):
    if n <= 1 or not candles:
        return candles
    cut = len(candles) % n
    cs = candles[cut:]
    out = []
    for i in range(0, len(cs), n):
        g = cs[i:i + n]
        out.append({'t': g[0]['t'], 'o': g[0]['o'], 'h': max(x['h'] for x in g),
                    'l': min(x['l'] for x in g), 'c': g[-1]['c']})
    return out


def parse_yahoo(data):
    try:
        res = data['chart']['result'][0]
        ts, q = res['timestamp'], res['indicators']['quote'][0]
    except (KeyError, TypeError, IndexError):
        return []
    out = []
    for i, t in enumerate(ts):
        try:
            o, h, l, c = q['open'][i], q['high'][i], q['low'][i], q['close'][i]
        except (IndexError, KeyError):
            continue
        if None in (o, h, l, c):
            continue
        out.append({'t': int(t), 'o': float(o), 'h': float(h), 'l': float(l), 'c': float(c)})
    return out


def parse_twelve(data):
    out = []
    for v in reversed((data or {}).get('values') or []):
        try:
            t = datetime.fromisoformat(v['datetime']).replace(tzinfo=timezone.utc).timestamp()
            out.append({'t': int(t), 'o': float(v['open']), 'h': float(v['high']),
                        'l': float(v['low']), 'c': float(v['close'])})
        except (KeyError, ValueError, TypeError):
            continue
    return out


def _fetch_yahoo(ysym, frame):
    from urllib.parse import quote
    itv, rng, agg = YAHOO_INTERVAL.get(frame, ('1m', '1d', 1))
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(ysym, safe='')}",
                     params={'interval': itv, 'range': rng},
                     headers={'User-Agent': 'Mozilla/5.0'}, timeout=8)
    return aggregate_candles(parse_yahoo(r.json()), agg) if r.status_code == 200 else None


def _fetch_twelve(tsym, frame, key):
    itv, agg = TWELVE_INTERVAL.get(frame, ('1min', 1))
    r = requests.get("https://api.twelvedata.com/time_series",
                     params={'symbol': tsym, 'interval': itv, 'outputsize': 500, 'apikey': key}, timeout=8)
    return aggregate_candles(parse_twelve(r.json()), agg) if r.status_code == 200 else None


def fetch_candles(symbol, frame='M1', limit=150):
    ms = resolve_market_symbol(symbol)
    if not ms:
        return None
    ck = f"cnd:{symbol}:{frame}"
    hit = Cache.get(ck)
    if hit is not _MISS:
        return hit[-limit:] if hit else None
    provider, key = os.environ.get('MARKET_PROVIDER', 'yahoo'), os.environ.get('TWELVEDATA_KEY')
    order = ['twelve', 'yahoo'] if (provider == 'twelve' or (provider == 'auto' and key)) else ['yahoo']
    candles = None
    for p in order:
        try:
            if p == 'twelve' and key and ms.get('twelve'):
                candles = _fetch_twelve(ms['twelve'], frame, key)
            elif p == 'yahoo' and ms.get('yahoo'):
                candles = _fetch_yahoo(ms['yahoo'], frame)
        except Exception as e:
            log.info("market data %s: %s", p, e)
        if candles:
            break
    Cache.set(ck, candles or [], 20)
    return candles[-limit:] if candles else None


def _tr_list(c):
    out = []
    for i in range(1, len(c)):
        pc = c[i - 1]['c']
        out.append(max(c[i]['h'] - c[i]['l'], abs(c[i]['h'] - pc), abs(c[i]['l'] - pc)))
    return out


def atr(candles, n=14):
    tr_ = _tr_list(candles)
    return sum(tr_[-n:]) / len(tr_[-n:]) if tr_ else None


def market_context(candles):
    if not candles or len(candles) < 20:
        return None
    last = candles[-1]['c']
    a = atr(candles, 14)
    tr_ = _tr_list(candles)
    long_atr = sum(tr_[-60:]) / len(tr_[-60:]) if tr_ else None
    return {'last': last, 'atr': a,
            'atr_pct': (a / last * 100) if a and last else None,
            'atr_ratio': (a / long_atr) if a and long_atr else None,
            'hi': max(x['h'] for x in candles[-50:]),
            'lo': min(x['l'] for x in candles[-50:]),
            'asof': candles[-1]['t']}


def price_check(read_price, ctx):
    if read_price is None or not ctx:
        return None
    dev = abs(read_price - ctx['last'])
    tol = max(ctx['last'] * 0.0035, 3 * (ctx['atr'] or 0))
    return {'ok': dev <= tol, 'dev': dev, 'dev_pct': dev / ctx['last'] * 100, 'last': ctx['last']}


def entry_far(entry, ctx):
    return bool(entry is not None and ctx and
                abs(entry - ctx['last']) > max(4 * (ctx['atr'] or 0), ctx['last'] * 0.005))


def market_prompt_line(ctx):
    if not ctx:
        return ''
    return (f"\n📡 **بيانات السوق الفعلية:** آخر سعر {fmt_price(ctx['last'])} | ATR(14)={fmt_price(ctx['atr'])} "
            f"({ctx['atr_pct']:.3f}%) | Hi/Lo آخر 50: {fmt_price(ctx['hi'])}/{fmt_price(ctx['lo'])}. "
            f"استخدمها لمعايرة الوقف والأهداف.")


# ================================================================
# فلتر «لا تتداول»
# ================================================================
NT_TEXT = {'news': ('خبر عالي التأثير قريب', 'High-impact news nearby'),
           'dead': ('سوق ميت: تقلب ضعيف', 'Dead market: low volatility'),
           'mismatch': ('السعر لا يطابق السوق', 'Chart price mismatch'),
           'tie': ('تضارب النماذج', 'Models disagree'),
           'closed': ('السوق مغلق', 'Market closed'),
           'quiet': ('سيولة ضعيفة', 'Thin liquidity')}
NT_HARD = {'news', 'dead', 'mismatch', 'tie', 'closed'}


def no_trade_reasons(symbol, news_events, ctx, mismatch=False, tie=False, now=None, dead_pct=50):
    out = []
    if news_events:
        out.append('news')
    if ctx and ctx.get('atr_ratio') is not None and ctx['atr_ratio'] * 100 < dead_pct:
        out.append('dead')
    if mismatch:
        out.append('mismatch')
    if tie:
        out.append('tie')
    st = market_state(symbol, now)
    if st == 'closed':
        out.append('closed')
    elif st == 'quiet':
        out.append('quiet')
    return out


def nt_lines(reasons, lang):
    i = 1 if lang == 'en' else 0
    return [("⛔ " if r in NT_HARD else "⚠️ ") + NT_TEXT[r][i] for r in reasons]


# ================================================================
# التقييم الآلي
# ================================================================
def evaluate_trade(decision, entry, sl, tps, candles, since_ts, now_ts=None, max_hours=24):
    tp = next((t for t in tps if t is not None), None)
    if decision not in ('buy', 'sell') or sl is None or tp is None:
        return 'expired'
    now_ts = now_ts or time.time()
    entered = entry is None
    for c in candles or []:
        if c['t'] < since_ts:
            continue
        if not entered:
            if c['l'] <= entry <= c['h']:
                entered = True
            continue
        hit_sl = c['l'] <= sl if decision == 'buy' else c['h'] >= sl
        hit_tp = c['h'] >= tp if decision == 'buy' else c['l'] <= tp
        if hit_sl:
            return 'loss'
        if hit_tp:
            return 'win'
    return 'expired' if now_ts - since_ts > max_hours * 3600 else None


def _sql_utc_to_ts(s):
    try:
        return datetime.strptime(str(s)[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return time.time()


# ================================================================
# أداء النماذج (بدون عرض في الواجهة)
# ================================================================
def _bucket(d, key, win):
    b = d.setdefault(key, [0, 0])
    b[0] += 1
    b[1] += 1 if win else 0


def model_performance(limit=3000):
    """للأدمن فقط — لا يُعرض للمستخدم. Cache 5 دقائق."""
    cached = Cache.get("perf:cache")
    if cached is not _MISS:
        return cached
    with db_conn() as c:
        rows = c.execute("""SELECT symbol, candle, kind, decision, models_json,
                                   COALESCE(auto_result, result), prompt_ver, session_key, mode
                            FROM signals WHERE COALESCE(auto_result, result) IN ('win','loss')
                            ORDER BY id DESC LIMIT %s""", (limit,)).fetchall()
    dims = {k: {} for k in ('model', 'asset', 'frame', 'session', 'mode', 'kind', 'prompt')}
    for symbol, candle, kind, decision, mj, res, pv, sk, mode in rows:
        win = res == 'win'
        try:
            models = json.loads(mj or '[]')
        except ValueError:
            models = []
        frame = (candle or '').split(',')[0]
        for m in models:
            if m.get('ok') and m.get('decision') == decision:
                _bucket(dims['model'], m['model'], win)
        for dim, key in (('asset', symbol), ('frame', frame), ('session', sk or '—'),
                         ('mode', mode or '—'), ('kind', kind or '—'), ('prompt', pv or '—')):
            _bucket(dims[dim], key, win)
    out = {dim: sorted([(k, n, w, n - w, f"{w / n * 100:.0f}%") for k, (n, w) in d.items()],
                       key=lambda x: -x[1]) for dim, d in dims.items()}
    out['total'] = len(rows)
    Cache.set("perf:cache", out, 300)
    return out


def perf_text(top=5):
    p = model_performance()
    if not p['total']:
        return "🧠 لا توجد إشارات محسومة النتيجة."
    names = {'model': '🤖 النماذج', 'asset': '💎 الأصول', 'frame': '⏱ الفريمات',
             'session': '🌍 الجلسات', 'mode': '🛡 الوضع', 'kind': '📊 النوع', 'prompt': '🧪 البروميت'}
    text = f"🧠 **الأداء** ({p['total']} إشارة محسومة)\n━━━━━━━━━━━━━━━━━━\n"
    for dim, title in names.items():
        rows = p[dim][:top]
        if rows:
            text += f"\n**{title}**\n" + "\n".join(f"• {k}: {w}✅/{l}❌ ({wr}) n={n}" for k, n, w, l, wr in rows) + "\n"
    return text + "\nℹ️ n<30 لا يُعتمد إحصائياً."


# ================================================================
# السلاسل الزمنية + SVG
# ================================================================
def stats_timeseries(days=30):
    cached = Cache.get(f"ts:{days}")
    if cached is not _MISS:
        return cached
    dates = [(datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days - 1, -1, -1)]
    z = lambda: {d: 0 for d in dates}
    ts = {'dates': dates, 'new_users': z(), 'analyses': z(), 'recs': z(),
          'wins': z(), 'losses': z(), 'revenue': z(), 'active': z()}
    since = (datetime.now() - timedelta(days=days - 1)).strftime('%Y-%m-%d')
    with db_conn(SUB_DB) as c:
        for r in c.execute("""SELECT (created_at::date)::text, COUNT(*) FROM users
                              WHERE created_at >= %s GROUP BY 1""", (since,)).fetchall():
            if r[0] in ts['new_users']:
                ts['new_users'][r[0]] = int(r[1])
    with db_conn() as c:
        for r in c.execute("""SELECT (created_at::date)::text, COALESCE(kind,'analysis'), COUNT(*)
                              FROM signals WHERE created_at >= %s GROUP BY 1, 2""", (since,)).fetchall():
            d, k, n = r[0], r[1], int(r[2])
            if d in ts['analyses']:
                ts['recs' if k == 'rec' else 'analyses'][d] += n
        for r in c.execute("""SELECT (created_at::date)::text,
                                     SUM(CASE WHEN COALESCE(auto_result,result)='win' THEN 1 ELSE 0 END),
                                     SUM(CASE WHEN COALESCE(auto_result,result)='loss' THEN 1 ELSE 0 END)
                              FROM signals WHERE created_at >= %s GROUP BY 1""", (since,)).fetchall():
            if r[0] in ts['wins']:
                ts['wins'][r[0]] = int(r[1] or 0)
                ts['losses'][r[0]] = int(r[2] or 0)
        for r in c.execute("""SELECT (created_at::date)::text, COUNT(DISTINCT user_id)
                              FROM signals WHERE created_at >= %s GROUP BY 1""", (since,)).fetchall():
            if r[0] in ts['active']:
                ts['active'][r[0]] = int(r[1])
    rev = Store.revenue_since(days)
    if rev and dates:
        per_day = rev / max(1, len(dates))
        for d in dates:
            ts['revenue'][d] = per_day
    out = {k: (v if k == 'dates' else [v[d] for d in dates]) for k, v in ts.items()}
    Cache.set(f"ts:{days}", out, 60)
    return out


def _svg_wrap(w, h, body):
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" style="max-width:{w}px" '
            f'xmlns="http://www.w3.org/2000/svg" font-family="sans-serif" font-size="10">{body}</svg>')


def svg_bars(labels, values, color='#4ecca3', w=560, h=150):
    n = max(len(values), 1)
    mx = max(list(values) + [1])
    bw = (w - 40) / n
    parts = [f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" stroke="#444"/>']
    for i, v in enumerate(values):
        bh = v / mx * (h - 40)
        parts.append(f'<rect x="{30 + i * bw + 1:.1f}" y="{h - 20 - bh:.1f}" '
                     f'width="{max(bw - 2, 1):.1f}" height="{bh:.1f}" fill="{color}">'
                     f'<title>{html.escape(str(labels[i]))}: {v}</title></rect>')
    parts.append(f'<text x="30" y="{h - 6}" fill="#aaa">{html.escape(str(labels[0]))[5:]}</text>'
                 f'<text x="{w - 10}" y="{h - 6}" fill="#aaa" text-anchor="end">{html.escape(str(labels[-1]))[5:]}</text>')
    parts.append(f'<text x="4" y="14" fill="#aaa">{mx:g}</text>')
    return _svg_wrap(w, h, "".join(parts))


def svg_line(labels, series, w=560, h=150):
    n = max(len(labels), 2)
    mx = max([v for _, vals, _c in series for v in vals] + [1])
    parts = [f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" stroke="#444"/>']
    for k, (name, vals, color) in enumerate(series):
        pts = " ".join(f"{30 + i * (w - 40) / (n - 1):.1f},{h - 20 - v / mx * (h - 40):.1f}"
                       for i, v in enumerate(vals))
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{pts}"/>')
        parts.append(f'<text x="{40 + k * 110}" y="12" fill="{color}">● {html.escape(name)}</text>')
    parts.append(f'<text x="30" y="{h - 6}" fill="#aaa">{html.escape(str(labels[0]))[5:]}</text>'
                 f'<text x="{w - 10}" y="{h - 6}" fill="#aaa" text-anchor="end">{html.escape(str(labels[-1]))[5:]}</text>')
    return _svg_wrap(w, h, "".join(parts))


# ================================================================
# النشر بالقناة
# ================================================================
def channel_eligible(p, agree, total):
    return bool(int(SystemSettings.get('channel_auto_post', 0)) == 1
                and p.get('decision') in ('buy', 'sell') and p.get('levels_valid')
                and (p.get('confidence') or 0) >= SystemSettings.get('channel_min_confidence', 85)
                and total > 0 and agree == total)


async def post_to_channel(bot, sid, text, kind='signal'):
    channel = ChannelSettings.get('main')
    if not channel:
        return False
    for ch in split_text(text):
        await _send(bot, channel, ch, kind=kind, ref=sid)
    SignalStore.mark_posted(sid)
    return True


async def post_to_group(bot, sid, text, kind='signal'):
    group = ChannelSettings.get('group')
    if not group:
        return False
    for ch in split_text(text):
        await _send(bot, group, ch, kind=kind, ref=sid)
    return True


async def publish_or_queue(context, sid, text, p, agree, total, symbol):
    if not channel_eligible(p, agree, total):
        return 'skipped'
    if int(SystemSettings.get('channel_approval', 1)) == 1:
        pid = PendingPosts.create(sid, text)
        dl = DEC_LABEL[p['decision']][0]
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"),
            InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}")]])
        prev = (f"📝 **توصية بانتظار الاعتماد** #{pid}\n"
                f"💎 {asset_name(symbol)} — {dl} | ثقة {p['confidence']}%\n"
                f"📍 {fmt_price(p['entry'])} | 🛑 {fmt_price(p['sl'])} | "
                f"🎯 {fmt_price(p['tp1'])}/{fmt_price(p['tp2'])}/{fmt_price(p['tp3'])}\n"
                f"⏳ تنتهي بعد {SystemSettings.get('approval_ttl_min', 15)} دقيقة.")
        await notify_admins(context.bot, prev, perm='approve', reply_markup=kb)
        return 'queued'
    try:
        await post_to_channel(context.bot, sid, text)
        return 'posted'
    except Exception as e:
        log.warning("channel post: %s", e)
        return 'failed'


def build_channel_report(hours=24):
    since = (datetime.now() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
    with db_conn() as c:
        rows = c.execute("""SELECT symbol, decision, COALESCE(auto_result, result)
                            FROM signals WHERE posted = 1 AND posted_at >= %s ORDER BY id""", (since,)).fetchall()
    if not rows:
        return None
    w = sum(1 for r in rows if r[2] == 'win')
    l = sum(1 for r in rows if r[2] == 'loss')
    o = sum(1 for r in rows if r[2] not in ('win', 'loss', 'expired'))
    ex = sum(1 for r in rows if r[2] == 'expired')
    wr = f"{w / (w + l) * 100:.0f}%" if (w + l) else "—"
    icon = {'win': '✅', 'loss': '❌', 'expired': '⌛', None: '⏳', 'draw': '➖'}
    lines = "\n".join(f"{icon.get(r[2], '⏳')} {asset_name(r[0])} — {DEC_LABEL.get(r[1], DEC_LABEL['wait'])[0]}"
                      for r in rows[:15])
    return (f"📊 **تقرير نتائج آخر {hours} ساعة**\n━━━━━━━━━━━━━━━━━━\n"
            f"✅ {w} | ❌ {l} | ⏳ {o} | ⌛ {ex}\n🎯 نجاح: **{wr}**\n━━━━━━━━━━━━━━━━━━\n{lines}\n\n"
            f"ℹ️ التقييم آلي — قد يختلف عن أسعار OTC.\n⚠️ ليست نصيحة مالية.")


# ================================================================
# المهام الخلفية
# ================================================================
async def run_scheduled_broadcasts(bot):
    for bid, aud, text, photo, buttons, by in Broadcasts.claim_due():
        bc = {'aud': aud, 'text': text, 'photo': photo,
              'buttons': [tuple(b) for b in json.loads(buttons or '[]')]}
        try:
            await _bc_run(bot, by, bc)
            Broadcasts.finish(bid, 'sent')
        except Exception as e:
            Broadcasts.finish(bid, f"error: {e}")


async def _bc_send_one(bot, uid, text, photo, markup):
    for _ in range(3):
        try:
            if photo and len(text) <= 1000:
                await bot.send_photo(chat_id=uid, photo=photo, caption=md_to_html(text),
                                     parse_mode=ParseMode.HTML, reply_markup=markup)
            elif photo:
                await bot.send_photo(chat_id=uid, photo=photo)
                await _send(bot, uid, text, reply_markup=markup)
            else:
                await _send(bot, uid, text, reply_markup=markup)
            return True
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except Exception:
            return False
    return False


async def _bc_run(bot, admin_id, bc):
    ids = SubscriptionSystem.audience_ids(bc['aud'])
    markup = InlineKeyboardMarkup([[InlineKeyboardButton(t, url=u)] for t, u in bc['buttons']]) if bc['buttons'] else None
    sent = failed = 0
    for uid in ids:
        if await _bc_send_one(bot, uid, bc['text'] or '', bc['photo'], markup):
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)
    audit(admin_id, 'broadcast', bc['aud'], f"sent={sent} failed={failed}")
    try:
        await _send(bot, admin_id, f"✅ **اكتملت**\n📤 {sent} | ❌ {failed}")
    except Exception:
        pass


async def evaluate_pending_signals():
    loop = asyncio.get_running_loop()
    done = 0
    for row in SignalStore.pending_eval():
        sid, symbol, decision, entry, sl, tp1, tp2, tp3, created = list(row)
        candles = await loop.run_in_executor(None, fetch_candles, symbol, 'M1', 2000)
        if not candles:
            continue
        res = evaluate_trade(decision, entry, sl, [tp1, tp2, tp3], candles, _sql_utc_to_ts(created))
        if res:
            SignalStore.set_auto_result(sid, res)
            done += 1
    return done


# ================================================================
# الصحة / النسخ الاحتياطي
# ================================================================
def backup_databases():
    return True  # Supabase يدير نسخه تلقائياً


def make_backup_zip():
    """ملف JSON تصدير للبيانات الحرجة."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        with db_conn(SUB_DB) as c:
            users = c.execute("SELECT * FROM users").fetchall()
            subs = c.execute("SELECT * FROM active_subscriptions").fetchall()
        with db_conn() as c:
            codes = c.execute("SELECT * FROM activation_codes").fetchall()
            sigs = c.execute("SELECT id, user_id, symbol, decision, result FROM signals ORDER BY id DESC LIMIT 5000").fetchall()
        z.writestr('users.json', json.dumps([dict(list(u._d.items())) for u in users], ensure_ascii=False))
        z.writestr('subs.json', json.dumps([dict(list(s._d.items())) for s in subs], ensure_ascii=False))
        z.writestr('codes.json', json.dumps([dict(list(c._d.items())) for c in codes], ensure_ascii=False))
        z.writestr('signals.json', json.dumps([dict(list(s._d.items())) for s in sigs], ensure_ascii=False))
    return buf.getvalue()


def _derive_key(passphrase, salt):
    return base64.urlsafe_b64encode(hashlib.pbkdf2_hmac('sha256', passphrase.encode(), salt, 200_000))


def encrypt_bytes(data, passphrase=None):
    passphrase = passphrase or os.environ.get('BACKUP_PASSPHRASE')
    if not passphrase:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    salt = os.urandom(16)
    return b'OBE1' + salt + Fernet(_derive_key(passphrase, salt)).encrypt(data)


def decrypt_bytes(blob, passphrase):
    from cryptography.fernet import Fernet
    if blob[:4] != b'OBE1':
        raise ValueError("ملف غير صالح")
    return Fernet(_derive_key(passphrase, blob[4:20])).decrypt(blob[20:])


def system_health_sync():
    lines = [f"🤖 V{VERSION}", f"⏱ {str(timedelta(seconds=int(time.time() - START_TIME)))}",
             f"🐍 Python {sys.version.split()[0]}",
             f"🗄 DB: {'✅' if db_healthcheck() else '❌'}",
             f"📸 Chart: {'✅' if (CHART_API_KEY or SCREENSHOT_API_KEY) else '❌'}",
             f"🔐 Backup: {'✅' if os.environ.get('BACKUP_PASSPHRASE') else '❌'}",
             f"⚡ Cache: {Cache.backend()}"]
    now = time.time()
    lines.append(f"⚠️ أخطاء آخر ساعة: {len([t for t in _error_times if now - t < 3600])}")
    return lines


async def system_health():
    lines = system_health_sync()
    for model in dict.fromkeys(ANALYSIS_MODELS + [MODEL_CHAT]):
        t0 = time.time()
        res = await _chat_call({"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5},
                               timeout=25, retries=1)
        ms = int((time.time() - t0) * 1000)
        lines.append(f"🧪 {model}: {'✅ ' + str(ms) + 'ms' if res['ok'] else '❌ ' + res.get('error_kind', '?')}")
    return "\n".join(lines)


# ================================================================
# تهيئة البيانات الافتراضية (بدون إنشاء جداول — Supabase يديرها)
# ================================================================
def init_all_dbs():
    """تُنشئ الصفوف الافتراضية فقط (الجداول موجودة من SQL)."""
    db_healthcheck()
    with db_conn() as c:
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("""INSERT INTO system_settings (key, value) VALUES (%s, %s)
                         ON CONFLICT (key) DO NOTHING""", (k, str(v)))
        for k, v in DEFAULT_CHANNELS.items():
            c.execute("""INSERT INTO channel_settings (key, value) VALUES (%s, %s)
                         ON CONFLICT (key) DO NOTHING""", (k, v))
        for k, (title, body) in DEFAULT_BC_TEMPLATES.items():
            c.execute("""INSERT INTO bc_templates (key, title, body) VALUES (%s, %s, %s)
                         ON CONFLICT (key) DO NOTHING""", (k, title, body))
        for k, (label, plans) in FLAG_DEFS.items():
            c.execute("""INSERT INTO feature_flags (key, enabled, plans, rollout)
                         VALUES (%s, 1, %s, 100) ON CONFLICT (key) DO NOTHING""", (k, plans))
        # أسعار المتجر
        for st, price in (('trial3h', 5), ('daily', 3), ('weekly', 10),
                          ('biweekly', 18), ('monthly', 30), ('yearly', 300), ('lifetime', 500)):
            for plan in ('basic', 'pro', 'vip'):
                if st == 'trial3h':
                    c.execute("""INSERT INTO store_prices (sub_type, plan, price_usdt, points_cost)
                                 VALUES (%s, %s, NULL, 5)
                                 ON CONFLICT (sub_type, plan) DO NOTHING""", (st, plan))
                else:
                    c.execute("""INSERT INTO store_prices (sub_type, plan, price_usdt, points_cost)
                                 VALUES (%s, %s, %s, NULL)
                                 ON CONFLICT (sub_type, plan) DO NOTHING""", (st, plan, price))
    ensure_main_user(ADMIN_ID)
    log.info("✅ init_all_dbs completed (defaults seeded)")


log.info("✅ Part 3 loaded: helpers, prompt, market, chart ready")
# ================================================================
#  Obeida Trading Bot V10.0 — Part 4/5: Handlers & Jobs
# ================================================================


# ================================================================
# لوحات المفاتيح
# ================================================================
def _kbm(rows, **kw):
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, **kw)


def kb_main(uid, lang):
    k = lambda x: kl(x, lang)
    rows = [[k('analyze'), k('recommend')], [k('chat'), k('calc')],
            [k('store'), k('activate')], [k('account'), k('redeem')],
            [k('referral'), k('settings')], [k('help'), k('support')]]
    if Admins.is_admin(uid):
        rows.append([k('admin')])
    return _kbm(rows)


def kb_locked(uid, lang):
    k = lambda x: kl(x, lang)
    rows = []
    free_a = int(SystemSettings.get('free_analyses_allowed', 0) or 0)
    free_c = int(SystemSettings.get('free_chats_allowed', 0) or 0)
    if free_a > 0:
        rows.append([k('analyze'), k('store')])
    if free_c > 0:
        rows.append([k('chat'), k('calc')])
    rows += [[k('store'), k('activate')], [k('account'), k('redeem')],
             [k('referral'), k('settings')], [k('help'), k('support')]]
    if Admins.is_admin(uid):
        rows.append([k('admin')])
    return _kbm(rows)


def kb_for(uid, lang):
    return kb_main(uid, lang) if is_subscribed(uid) else kb_locked(uid, lang)


def kb_simple(lang, *keys):
    return _kbm([[kl(k, lang)] for k in keys])


def admin_main_keyboard():
    return _kbm([
        ["📊 الإحصائيات", "👥 المستخدمين"],
        ["🎫 أكواد التفعيل", "⚙️ إعدادات النظام"],
        ["📢 القنوات", "📨 إذاعة"],
        ["🆘 التذاكر", "🏆 المسابقات"],
        ["🤖 التوصيات الآلية", "🛒 طلبات المتجر"],
        ["📜 سجل العمليات", "🛠 النظام"],
        [K['home'][0]],
    ])


def grid(items, n):
    return [items[i:i + n] for i in range(0, len(items), n)]


# ================================================================
# /start + بوابة الصيانة/الحظر
# ================================================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = user.id
    is_new = SubscriptionSystem.register_user(uid, user.username, user.first_name,
                                              user.last_name, user.language_code, user.is_bot)
    ReferralSystem.get_or_create_user(uid)
    ensure_main_user(uid)
    if is_new and user.language_code and user.language_code.startswith('en'):
        save_user_setting(uid, 'lang', 'en')
    lang = get_lang(uid)

    if is_new and context.args and context.args[0].startswith('ref_'):
        try:
            referrer = int(context.args[0][4:])
            if referrer != uid and SubscriptionSystem.get_user_row(referrer):
                ok, tiers = ReferralSystem.add_referral(referrer, uid)
                if ok:
                    msg = f"🎉 **إحالة!** +{SystemSettings.get('referral_points', 1)} نقطة."
                    for th, kind, val in tiers:
                        msg += f"\n🏅 {th} إحالات: +{val} {'نقطة' if kind == 'points' else 'يوم'}!"
                    try:
                        await _send(context.bot, referrer, msg)
                    except Exception:
                        pass
        except (ValueError, IndexError):
            pass

    session = get_market_session(uid, lang)
    if is_subscribed(uid):
        ok, name, det = SubscriptionSystem.check_subscription(uid)
        plan = (det or {}).get('plan') if ok else 'vip'
        text = tr('welcome_sub', lang, v=VERSION, plan=plan_name(plan, lang),
                  name=name if ok else '👑', session=session['session'], vol=session['volatility'])
    else:
        text = tr('welcome_locked', lang, v=VERSION, session=session['session'])
    await _safe_reply(update.effective_message, text, reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def return_to_main(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    context.user_data.pop('calc', None)
    await _safe_reply(update.effective_message, tr('main_menu', lang), reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or Admins.is_admin(user.id):
        return
    text = None
    if int(SystemSettings.get('maintenance', 0)) == 1:
        text = SystemSettings.get('maintenance_message')
    elif SubscriptionSystem.is_blocked(user.id):
        text = tr('blocked', get_lang(user.id))
    if text:
        try:
            if update.callback_query:
                await update.callback_query.answer(strip_md(text)[:190], show_alert=True)
            elif update.effective_message:
                await _safe_reply(update.effective_message, text)
        except Exception:
            pass
        raise ApplicationHandlerStop


# ================================================================
# القائمة الرئيسية
# ================================================================
async def handle_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    text = (msg.text or '').strip()
    user = update.effective_user
    uid = user.id
    SubscriptionSystem.register_user(uid, user.username, user.first_name)
    lang = get_lang(uid)
    B = lambda key: is_btn(text, key)

    if Admins.is_admin(uid) and (text in ADMIN_BUTTONS or B('admin')):
        return await handle_admin_main(update, context)
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return MAIN_MENU
    if B('home') or B('cancel'):
        return await return_to_main(update, context)

    if B('help'):
        await help_command(update, context)
        return HELP_MENU
    if B('activate'):
        await _safe_reply(msg, tr('act_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
        return ACTIVATE_CODE_MODE
    if B('account'):
        await show_my_account(update, context)
        return MAIN_MENU
    if B('support'):
        if not int(SystemSettings.get('support_enabled', 1)):
            await _safe_reply(msg, tr('support_off', lang))
            return MAIN_MENU
        await _safe_reply(msg, tr('support_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
        return SUPPORT_MODE
    if B('referral'):
        await referral_command(update, context)
        return MAIN_MENU
    if B('top'):
        if Flags.is_on('leaderboard', uid):
            await show_leaderboard(msg, lang, 'points')
        return MAIN_MENU
    if B('redeem'):
        if Flags.is_on('redeem', uid):
            await show_redeem(msg, uid, lang)
        return MAIN_MENU
    if B('history'):
        await show_history(msg, uid, lang)
        return MAIN_MENU
    if B('settings'):
        return await show_settings_hub(update, context)
    if B('calc'):
        if not Flags.is_on('calc', uid):
            await _safe_reply(msg, tr('feature_off', lang))
            return MAIN_MENU
        return await calc_start_text(update, context)
    if B('store'):
        if not Flags.is_on('store', uid):
            await _safe_reply(msg, tr('feature_off', lang))
            return MAIN_MENU
        return await store_menu(update, context)
    if B('autosignal'):
        if not Flags.is_on('autosignal', uid):
            await _safe_reply(msg, tr('feature_off', lang))
            return MAIN_MENU
        return await auto_menu(update, context)

    if B('analyze') or B('recommend'):
        kind = 'analysis' if B('analyze') else 'rec'
        ok, reason, info = analysis_access(uid, kind)
        if not ok:
            await _safe_reply(msg, tr(reason, lang,
                                      limit=info.get('limit'),
                                      plan=plan_name(info.get('plan'), lang),
                                      what=WHAT_LABEL[kind][1 if lang == 'en' else 0]))
            return MAIN_MENU
        if B('analyze'):
            kb = [[category_name(c, lang)] for c in CATEGORIES] + [[kl('skip', lang)], [kl('back', lang)]]
            await _safe_reply(msg, tr('pick_cat', lang), reply_markup=_kbm(kb))
            return ANALYZE_CAT
        kb = [[category_name(c, lang)] for c in CATEGORIES] + [[kl('back', lang)]]
        await _safe_reply(msg, tr('rec_menu', lang), reply_markup=_kbm(kb))
        return RECOMMENDATION_MODE

    if B('chat'):
        if not Flags.is_on('chat', uid):
            await _safe_reply(msg, tr('feature_off', lang))
            return MAIN_MENU
        ok, reason, info = chat_access(uid)
        if not ok:
            await _safe_reply(msg, tr(reason, lang, limit=info.get('limit')),
                              reply_markup=kb_for(uid, lang))
            return MAIN_MENU
        await _safe_reply(msg, tr('chat_prompt', lang), reply_markup=kb_simple(lang, 'stopchat'))
        return CHAT_MODE
    return MAIN_MENU


# ================================================================
# الحساب / الإحالة / الاستبدال / المتصدرون / السجل
# ================================================================
async def show_my_account(update, context):
    user = update.effective_user
    uid = user.id
    lang = get_lang(uid)
    ok, name, det = SubscriptionSystem.check_subscription(uid)
    admin = Admins.is_admin(uid)
    plan = 'vip' if admin else ((det or {}).get('plan') if ok else None)
    end_info = ''
    if admin and not ok:
        sub = "👑 Admin"
    elif ok:
        sub = f"✅ {plan_name(plan, lang)} — {name}"
        if det.get('end'):
            try:
                end = datetime.strptime(det['end'][:19], '%Y-%m-%d %H:%M:%S')
                rem = end - datetime.now()
                end_info = f"\n⏳ {rem.days}d {rem.seconds // 3600}h | 📅 {end.strftime('%Y-%m-%d %H:%M')}"
            except (ValueError, TypeError):
                pass
        else:
            end_info = "\n♾️"
    else:
        sub = "❌ —"
    lim = lambda f: ('∞' if plan_limit(plan, f) < 0 else plan_limit(plan, f))
    stats = SubscriptionSystem.get_user_stats(uid)
    sg = SignalStore.stats(uid)
    disc = Promo.get_discount(uid)
    text = tr('account', lang, uid=uid, name=user.first_name or '—', uname=user.username or '—',
              sub=sub, end=end_info,
              au=Usage.today(uid, 'analysis'), al=lim('analyses'),
              ru=Usage.today(uid, 'rec'), rl=lim('recs'),
              cu=Usage.today(uid, 'chat'), cl=lim('chat'),
              an=stats.get('chart_analysis', 0), ch=stats.get('chat', 0),
              w=sg['win'], l=sg['loss'], d=sg['draw'], wr=sg['winrate'],
              pts=ReferralSystem.get_points(uid), refs=ReferralSystem.get_referral_count(uid),
              disc=(f"🎟 {disc}%" if disc else ''))
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("📋 نسخ" if lang == 'ar' else "📋 Copy",
                                                     callback_data="copy_acc")]])
    context.user_data['copy_acc'] = strip_md(text)
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def referral_command(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    refs = ReferralSystem.get_referral_count(uid)
    link = ReferralSystem.get_referral_link(context.bot.username, uid)
    await _safe_reply(update.effective_message,
                      tr('referral', lang,
                         pts=ReferralSystem.get_points(uid), refs=refs,
                         rp=SystemSettings.get('referral_points', 1),
                         tc=SystemSettings.get('trial_points_cost', 5),
                         tiers=ReferralSystem.tiers_text(lang, refs), link=link))


async def show_redeem(msg, uid, lang):
    cost = SystemSettings.get('redeem_hour_cost', 20)
    tcost = SystemSettings.get('trial_points_cost', 5)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"⏱ كود 3 ساعات — {tcost}⭐", callback_data="redeem_trial3h")],
        [InlineKeyboardButton(f"💱 1 ساعة — {cost}⭐", callback_data="redeem_1"),
         InlineKeyboardButton(f"💱 6 ساعات — {6 * cost}⭐", callback_data="redeem_6")],
    ])
    await _safe_reply(msg, tr('redeem', lang, pts=ReferralSystem.get_points(uid),
                              tc=tcost, cost=cost), reply_markup=kb)


async def show_leaderboard(msg, lang, kind, edit=False):
    rows = ReferralSystem.leaderboard(kind, 10)
    kname = ("النقاط" if kind == 'points' else "الإحالات") if lang == 'ar' else \
            ("Points" if kind == 'points' else "Referrals")
    text = tr('top_title', lang, kind=kname)
    if not rows:
        text += tr('top_empty', lang)
    medals = ['🥇', '🥈', '🥉']
    for i, r in enumerate(rows):
        u, v = int(r[0]), int(r[1])
        text += f"{medals[i] if i < 3 else str(i + 1) + '.'} {SubscriptionSystem.display_name(u)} — {v}\n"
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("⭐ " + ("النقاط" if lang == 'ar' else "Points"), callback_data="top_points"),
        InlineKeyboardButton("👥 " + ("الإحالات" if lang == 'ar' else "Referrals"), callback_data="top_refs")]])
    if edit:
        await _safe_edit(msg, text, reply_markup=kb)
    else:
        await _safe_reply(msg, text, reply_markup=kb)


async def show_history(msg, uid, lang):
    rows = SignalStore.recent(uid, 10)
    if not rows:
        await _safe_reply(msg, tr('history_empty', lang))
        return
    icon = {'win': '✅', 'loss': '❌', 'draw': '➖', None: '⏳'}
    text = tr('history_title', lang)
    for r in rows:
        sid, sym, dec, conf, res, created, knd = list(r)
        text += f"#{sid} {'📈' if knd == 'rec' else '📊'} {asset_name(sym, lang)} " \
                f"{DEC_LABEL.get(dec, DEC_LABEL['wait'])[1 if lang == 'en' else 0]} | " \
                f"{conf if conf is not None else '—'}% | {icon.get(res, '⏳')} | {str(created)[:16]}\n"
    sg = SignalStore.stats(uid)
    text += f"\n🎯 ✅{sg['win']} | ❌{sg['loss']} | ➖{sg['draw']} | {sg['winrate']}"
    await _safe_reply(msg, text)


# ================================================================
# الإعدادات
# ================================================================
async def show_settings_hub(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    st = get_user_setting(uid)
    calc = get_calc_defaults(uid)
    mode = kl('mode_caution' if st['analysis_mode'] == 'caution' else 'mode_normal', lang)
    calc_txt = f"{calc['capital'] or '—'} / {calc['risk_pct']}%" if calc['capital'] else "—"
    kb = _kbm([[kl('set_candle', lang), kl('set_mode', lang)],
               [kl('set_tz', lang), kl('set_lang', lang)],
               [kl('set_calc', lang)],
               [kl('back', lang)]])
    await _safe_reply(update.effective_message,
                      tr('settings_hub', lang, candle=st['candle'], tt=st['trade_time'],
                         mode=mode, tz=st['country_timezone'],
                         lng='العربية' if lang == 'ar' else 'English', calc=calc_txt),
                      reply_markup=kb)
    return SETTINGS_HUB


async def handle_settings_hub(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'set_candle'):
        kb = grid(CANDLE_SPEEDS, 3) + [[kl('back', lang)]]
        await _safe_reply(msg, tr('candle_prompt', lang), reply_markup=_kbm(kb))
        return SETTINGS_CANDLE
    if is_btn(text, 'set_mode'):
        await _safe_reply(msg, tr('mode_prompt', lang), reply_markup=_kbm(
            [[kl('mode_normal', lang), kl('mode_caution', lang)], [kl('back', lang)]]))
        return SETTINGS_MODE
    if is_btn(text, 'set_tz'):
        kb = grid(TIMEZONES, 2) + [[kl('back', lang)]]
        await _safe_reply(msg, tr('tz_prompt', lang, cur=get_user_timezone(uid)), reply_markup=_kbm(kb))
        return SETTINGS_TZ
    if is_btn(text, 'set_lang'):
        await _safe_reply(msg, tr('lang_prompt', lang), reply_markup=_kbm(
            [["🇸🇦 العربية", "🇬🇧 English"], [kl('back', lang)]]))
        return SETTINGS_LANG
    if is_btn(text, 'set_calc'):
        calc = get_calc_defaults(uid)
        await _safe_reply(msg, tr('calc_prompt', lang, cap=calc['capital'] or '—', risk=calc['risk_pct']),
                          reply_markup=_kbm([["💰 رأس المال", "⚠️ المخاطرة"], [kl('back', lang)]]))
        return SETTINGS_CALC
    return SETTINGS_HUB


async def handle_settings_candle(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await show_settings_hub(update, context)
    if text in CANDLE_SPEEDS:
        save_user_setting(uid, 'candle', text)
        kb = grid(TRADE_TIMES, 2) + [[kl('back', lang)]]
        await _safe_reply(msg, tr('time_prompt', lang, c=text), reply_markup=_kbm(kb))
        return SETTINGS_TIME
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_CANDLE


async def handle_settings_time(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await show_settings_hub(update, context)
    if text in TRADE_TIMES:
        save_user_setting(uid, 'trade_time', text)
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_TIME


async def handle_settings_mode(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await show_settings_hub(update, context)
    if is_btn(text, 'mode_normal') or is_btn(text, 'mode_caution'):
        save_user_setting(uid, 'analysis_mode', 'caution' if is_btn(text, 'mode_caution') else 'normal')
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_MODE


async def handle_settings_tz(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await show_settings_hub(update, context)
    try:
        tzname = next((t for t in pytz.all_timezones if t.lower() == text.lower()), None)
    except Exception:
        tzname = None
    if tzname:
        save_user_setting(uid, 'country_timezone', tzname)
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('tz_bad', lang))
    return SETTINGS_TZ


async def handle_settings_lang(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await show_settings_hub(update, context)
    if 'English' in text or 'العربية' in text:
        save_user_setting(uid, 'lang', 'en' if 'English' in text else 'ar')
        await _safe_reply(msg, tr('saved', get_lang(uid)))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', get_lang(uid)))
    return SETTINGS_LANG


async def handle_settings_calc(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await show_settings_hub(update, context)
    if 'رأس' in text or 'apital' in text:
        await _safe_reply(msg, tr('calc_cap_set', lang), reply_markup=kb_simple(lang, 'back'))
        context.user_data['setting_calc'] = 'capital'
        return SETTINGS_CALC
    if 'المخاطرة' in text or 'isk' in text:
        await _safe_reply(msg, tr('calc_risk_set', lang), reply_markup=kb_simple(lang, 'back'))
        context.user_data['setting_calc'] = 'risk'
        return SETTINGS_CALC
    # إدخال قيمة
    which = context.user_data.pop('setting_calc', None)
    if which:
        v = to_float(text)
        if v and v > 0 and (which != 'risk' or v <= 100):
            if which == 'capital':
                save_calc_defaults(uid, capital=v)
            else:
                save_calc_defaults(uid, risk_pct=v)
            await _safe_reply(msg, tr('saved', lang))
            return await show_settings_hub(update, context)
        await _safe_reply(msg, tr('bad_choice', lang))
        context.user_data['setting_calc'] = which
        return SETTINGS_CALC
    return SETTINGS_CALC


# ================================================================
# التفعيل
# ================================================================
async def activate_command(update, context):
    lang = get_lang(update.effective_user.id)
    await _safe_reply(update.effective_message, tr('act_prompt', lang),
                      reply_markup=kb_simple(lang, 'cancel'))
    return ACTIVATE_CODE_MODE


def _end_text(end_iso, lang):
    if not end_iso:
        return 'مدى الحياة' if lang == 'ar' else 'Lifetime'
    return str(end_iso)[:16].replace('T', ' ')


async def handle_activate_code(update, context):
    msg, text, user = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user
    uid = user.id
    lang = get_lang(uid)
    if is_btn(text, 'cancel') or is_btn(text, 'back'):
        return await return_to_main(update, context)
    mins = ActivationGuard.locked_minutes(uid)
    if mins:
        await _safe_reply(msg, tr('act_locked', lang, m=mins))
        return ACTIVATE_CODE_MODE
    code = text.upper().replace(' ', '')
    if code.startswith('OBEIDA-'):
        ok, m, data = ActivationCodes.validate_and_use(code, uid)
        if not ok:
            ActivationGuard.record_fail(uid)
            await _safe_reply(msg, tr('act_retry', lang, msg=m))
            return ACTIVATE_CODE_MODE
        sub_ok, sub = SubscriptionSystem.add_subscription(uid, data['sub_type'], added_by=ADMIN_ID,
                                                          duration_seconds=data['duration'], plan=data['plan'])
        if not sub_ok:
            await _safe_reply(msg, tr('err_unknown', lang))
            return ACTIVATE_CODE_MODE
        ActivationGuard.reset(uid)
        await _safe_reply(msg, tr('act_ok', lang, plan=plan_name(sub['plan'], lang),
                                  name=sub['name'], end=_end_text(sub['end'], lang), code=code),
                          reply_markup=kb_main(uid, lang))
        await notify_admins(context.bot,
                            f"🎫 **تفعيل**\n👤 @{user.username or uid} (`{uid}`)\n"
                            f"🔑 `{code}`\n💎 {plan_name(sub['plan'])} — {sub['name']}", perm='stats')
        return MAIN_MENU
    # promo code
    ok, kind, val = Promo.redeem(code, uid)
    if not ok:
        ActivationGuard.record_fail(uid)
        await _safe_reply(msg, tr('promo_bad', lang))
        return ACTIVATE_CODE_MODE
    ActivationGuard.reset(uid)
    if kind == 'days':
        _, _, det = SubscriptionSystem.check_subscription(uid)
        await _safe_reply(msg, tr('promo_days', lang, n=val, end=_end_text((det or {}).get('end'), lang)),
                          reply_markup=kb_for(uid, lang))
    elif kind == 'points':
        await _safe_reply(msg, tr('promo_points', lang, n=val), reply_markup=kb_for(uid, lang))
    else:
        await _safe_reply(msg, tr('promo_percent', lang, n=val), reply_markup=kb_for(uid, lang))
    return MAIN_MENU


# ================================================================
# تحليل الشارت
# ================================================================
SYMBOL_RE = re.compile(r'^[A-Za-z0-9/&\.\-_ ()]{3,24}$')


def _asset_prompt_text(uid, lang, asset):
    st = get_user_setting(uid)
    mode = kl('mode_caution' if st['analysis_mode'] == 'caution' else 'mode_normal', lang)
    return tr('send_chart', lang, asset=asset_name(asset, lang) if asset != 'CHART' else asset,
              candle=st['candle'], tt=st['trade_time'], mode=mode)


def _resolve_category(text, lang):
    if text in CATEGORIES:
        return text
    if lang == 'en':
        for c, en in CATEGORIES_EN.items():
            if en == text:
                return c
    return None


async def handle_analyze_cat(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'skip'):
        context.user_data['asset'] = 'CHART'
    else:
        cat = _resolve_category(text, lang)
        if cat:
            kb = grid(CATEGORIES[cat], 2) + [[kl('back', lang)]]
            await _safe_reply(msg, tr('pick_asset', lang, cat=category_name(cat, lang)),
                              reply_markup=_kbm(kb))
            return ANALYZE_ASSET
        elif SYMBOL_RE.match(text):
            context.user_data['asset'] = text.upper()
        else:
            await _safe_reply(msg, tr('bad_choice', lang))
            return ANALYZE_CAT
    await _safe_reply(msg, _asset_prompt_text(uid, lang, context.user_data['asset']),
                      reply_markup=kb_simple(lang, 'back'))
    return ANALYZE_MODE


async def handle_analyze_asset(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        kb = [[category_name(c, lang)] for c in CATEGORIES] + [[kl('skip', lang)], [kl('back', lang)]]
        await _safe_reply(msg, tr('pick_cat', lang), reply_markup=_kbm(kb))
        return ANALYZE_CAT
    if any(text in lst for lst in CATEGORIES.values()) or SYMBOL_RE.match(text):
        context.user_data['asset'] = text
        await _safe_reply(msg, _asset_prompt_text(uid, lang, text), reply_markup=kb_simple(lang, 'back'))
        return ANALYZE_MODE
    await _safe_reply(msg, tr('bad_choice', lang))
    return ANALYZE_ASSET


async def handle_analyze_mode(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        kb = [[category_name(c, lang)] for c in CATEGORIES] + [[kl('skip', lang)], [kl('back', lang)]]
        await _safe_reply(msg, tr('pick_cat', lang), reply_markup=_kbm(kb))
        return ANALYZE_CAT
    await _safe_reply(msg, tr('send_image', lang))
    return ANALYZE_MODE


async def _download_image(update, uid):
    m = update.effective_message
    f = None
    if m.photo:
        f = await m.photo[-1].get_file()
    elif m.document and (m.document.mime_type or '').startswith('image/'):
        f = await m.document.get_file()
    if not f:
        return None
    if f.file_size and f.file_size > MAX_IMAGE_BYTES:
        return '__TOO_BIG__'
    path = os.path.join(IMAGE_CACHE_DIR, f"img_{uid}_{int(time.time() * 1000)}.jpg")
    await f.download_to_drive(path)
    return path


async def handle_image_analysis(update, context):
    uid = update.effective_user.id
    msg = update.effective_message
    lang = get_lang(uid)
    ok, reason, info = analysis_access(uid)
    if not ok:
        await _safe_reply(msg, tr(reason, lang, limit=info.get('limit'),
                                  plan=plan_name(info.get('plan'), lang),
                                  what=WHAT_LABEL['analysis'][1 if lang == 'en' else 0]))
        return MAIN_MENU
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return ANALYZE_MODE
    path = await _download_image(update, uid)
    if path == '__TOO_BIG__':
        await _safe_reply(msg, tr('img_too_big', lang))
        return ANALYZE_MODE
    if not path:
        await _safe_reply(msg, tr('img_fail', lang))
        return ANALYZE_MODE
    st = get_user_setting(uid)
    symbol = context.user_data.get('asset', 'CHART')
    try:
        await run_analysis(update, context, [path], symbol, [st['candle']], st['trade_time'])
    finally:
        safe_remove(path)
    await _safe_reply(msg, tr('another_chart', lang), reply_markup=kb_simple(lang, 'back'))
    return ANALYZE_MODE


# ================================================================
# التوصية (فريم واحد)
# ================================================================
async def handle_recommendation(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    cat = _resolve_category(text, lang)
    if cat:
        kb = [[asset_name(a, lang)] + [a] if lang == 'en' else [a] for a in CATEGORIES[cat]] + [[kl('back', lang)]]
        # عرض الأسماء العربية مع callback يحمل الاسم الأصلي
        kb = [[InlineKeyboardButton(asset_name(a, lang), callback_data=f"rec_{a}")] for a in CATEGORIES[cat]]
        kb.append([InlineKeyboardButton(kl('back', lang), callback_data="rec_back")])
        await _safe_reply(msg, tr('rec_pick', lang, cat=category_name(cat, lang)),
                          reply_markup=InlineKeyboardMarkup(kb))
        return CATEGORY_SELECTION
    await _safe_reply(msg, tr('unknown', lang), reply_markup=_kbm(
        [[category_name(c, lang)] for c in CATEGORIES] + [[kl('back', lang)]]))
    return RECOMMENDATION_MODE


async def _do_recommendation(update, context, symbol):
    """تنفيذ توصية على رمز معين — فريم واحد فقط."""
    q_msg = update.effective_message
    uid = update.effective_user.id
    lang = get_lang(uid)
    ok, reason, info = analysis_access(uid, 'rec')
    if not ok:
        await _safe_reply(q_msg, tr(reason, lang, limit=info.get('limit'),
                                  plan=plan_name(info.get('plan'), lang),
                                  what=WHAT_LABEL['rec'][1 if lang == 'en' else 0]))
        return
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(q_msg, tr('rate_limited', lang))
        return
    st = get_user_setting(uid)
    frame = st['candle']  # فريم واحد فقط
    wait = await _safe_reply(q_msg, tr('rec_fetch', lang, symbol=asset_name(symbol, lang), frame=frame))
    loop = asyncio.get_running_loop()
    path = await loop.run_in_executor(None, download_chart, symbol, frame)
    try:
        if not path or not os.path.exists(path):
            await _safe_edit(wait, tr('rec_fail', lang))
            return
        try:
            with open(path, 'rb') as fh:
                await q_msg.reply_photo(fh, caption=f"📈 {asset_name(symbol, lang)} ({frame})")
        except Exception as e:
            log.warning("rec photo: %s", e)
        await run_analysis(update, context, [path], symbol, [frame], st['trade_time'],
                           wait_msg=wait, kind='rec')
    finally:
        safe_remove(path)


# ================================================================
# الدردشة
# ================================================================
async def handle_chat_message(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'stopchat') or is_btn(text, 'back'):
        return await return_to_main(update, context)
    ok, reason, info = chat_access(uid)
    if not ok:
        await _safe_reply(msg, tr(reason, lang, limit=info.get('limit')))
        return await return_to_main(update, context)
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return CHAT_MODE
    wait = await _safe_reply(msg, tr('thinking', lang))
    hist = context.user_data.setdefault('chat_hist', [])
    system = ("أنت Obeida Trading مساعد ذكي شامل. أجب بالعربية بوضوح." if lang == 'ar'
              else "You are Obeida Trading. Answer clearly in English.")
    res = None
    for model in dict.fromkeys([MODEL_CHAT] + ANALYSIS_MODELS):
        body = {"model": model, "max_tokens": 2000, "temperature": 0.3,
                "messages": [{"role": "system", "content": system}] + hist[-6:] + [{"role": "user", "content": text}]}
        res = await _chat_call(body, timeout=60)
        if res['ok']:
            break
    if res and res['ok']:
        hist += [{"role": "user", "content": text}, {"role": "assistant", "content": res['content'][:2000]}]
        del hist[:-8]
        await _deliver(msg, wait, res['content'])
        Usage.inc(uid, 'free_chat' if info.get('free') else 'chat')
        SubscriptionSystem.increment_usage(uid, 'chat')
    else:
        ek = (res or {}).get('error_kind', 'unknown')
        _error_times.append(time.time())
        del _error_times[:-200]
        txt = tr('err_' + ek if ('err_' + ek) in M else 'chat_err', lang)
        if Admins.is_admin(uid):
            txt += f"\n🔍 {ek}: {(res or {}).get('error', '')}"
        await _deliver(msg, wait, txt)
        await _alert_admin_provider(context, ek, (res or {}).get('error', ''))
    return CHAT_MODE


# ================================================================
# حاسبة الحجم
# ================================================================
def _parse_num(text):
    v = to_float(text)
    return v if v is not None and v > 0 else None


async def calc_start_text(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    sig = SignalStore.last(uid)
    data = {}
    if sig and sig['entry'] and sig['sl'] and sig['created_at']:
        try:
            age = datetime.utcnow() - datetime.strptime(str(sig['created_at'])[:19], '%Y-%m-%d %H:%M:%S')
            if age < timedelta(hours=6):
                data = {'entry': sig['entry'], 'sl': sig['sl'],
                        'tps': [sig['tp1'], sig['tp2'], sig['tp3']]}
        except ValueError:
            pass
    context.user_data['calc'] = data
    await _safe_reply(update.effective_message, tr('calc_cap_set', lang),
                      reply_markup=kb_simple(lang, 'cancel'))
    return CALC_CAPITAL


async def calc_capital(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('bad_choice', lang))
        return CALC_CAPITAL
    context.user_data.setdefault('calc', {})['capital'] = v
    await _safe_reply(msg, tr('calc_risk_set', lang), reply_markup=_kbm(
        [["0.5", "1", "2"], ["3", "5"], [kl('cancel', lang)]]))
    return CALC_RISK


async def calc_risk(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None or v > 100:
        await _safe_reply(msg, tr('bad_choice', lang))
        return CALC_RISK
    d = context.user_data['calc']
    d['risk'] = v
    if d.get('entry') and d.get('sl'):
        return await _calc_finish(update, context)
    await _safe_reply(msg, tr('calc_cap_set', lang), reply_markup=kb_simple(lang, 'cancel'))
    return CALC_ENTRY


async def calc_entry(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('bad_choice', lang))
        return CALC_ENTRY
    context.user_data['calc']['entry'] = v
    await _safe_reply(msg, tr('calc_risk_set', lang))
    return CALC_SL


async def calc_sl(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('bad_choice', lang))
        return CALC_SL
    context.user_data['calc']['sl'] = v
    return await _calc_finish(update, context)


async def _calc_finish(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    d = context.user_data.get('calc', {})
    r = position_size(d['capital'], d['risk'], d['entry'], d['sl'])
    if not r:
        await _safe_reply(update.effective_message, tr('bad_choice', lang))
        return CALC_ENTRY
    tps = ''
    for i, tp in enumerate(d.get('tps') or [], 1):
        if tp:
            tps += f"🎯 TP{i}: {fmt_price(tp)} → +{r['units'] * abs(tp - d['entry']):,.2f}\n"
    await _safe_reply(update.effective_message,
                      tr('calc_result', lang, cap=f"{d['capital']:,.2f}", risk=d['risk'],
                         amt=f"{r['amount']:,.2f}", entry=fmt_price(d['entry']),
                         sl=fmt_price(d['sl']), dist=fmt_price(r['distance']),
                         units=f"{r['units']:,.2f}", lots=f"{r['lots']:.3f}", tps=tps),
                      reply_markup=kb_for(uid, lang))
    context.user_data.pop('calc', None)
    return MAIN_MENU


# ================================================================
# المتجر
# ================================================================
async def store_menu(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    addr = SystemSettings.get('store_usdt_address', '') or ''
    net = SystemSettings.get('store_network', 'TRC20')
    if not addr and not Admins.is_admin(uid):
        await _safe_reply(update.effective_message, tr('store_no_addr', lang))
        return MAIN_MENU
    rows = []
    for plan in ('basic', 'pro', 'vip'):
        rows.append([InlineKeyboardButton(plan_name(plan, lang), callback_data=f"store_plan_{plan}")])
    rows.append([InlineKeyboardButton(kl('back', lang), callback_data="store_back")])
    await _safe_reply(update.effective_message,
                      tr('store_title', lang, net=net, addr=addr or '—'),
                      reply_markup=InlineKeyboardMarkup(rows))
    return STORE_MENU


async def store_pick_plan(update, context, plan):
    q = update.callback_query
    lang = get_lang(update.effective_user.id)
    rows = []
    for st, label in SUB_BUTTONS:
        if st == 'lifetime':
            price = Store.price(st, plan)['usdt']
            if price:
                rows.append([InlineKeyboardButton(f"{label} — {price}$", callback_data=f"store_buy_{plan}_{st}")])
            continue
        price = Store.price(st, plan)
        if st == 'trial3h':
            if price['points']:
                rows.append([InlineKeyboardButton(f"{label} — {price['points']}⭐", callback_data=f"store_buy_{plan}_{st}")])
            continue
        if price['usdt']:
            rows.append([InlineKeyboardButton(f"{label} — {price['usdt']}$", callback_data=f"store_buy_{plan}_{st}")])
    rows.append([InlineKeyboardButton(kl('back', lang), callback_data="store_back")])
    await _safe_edit(q.message, tr('store_pick_type', lang, plan=plan_name(plan, lang)),
                     reply_markup=InlineKeyboardMarkup(rows))


async def store_buy(update, context, plan, sub_type):
    q = update.callback_query
    uid = update.effective_user.id
    lang = get_lang(uid)
    price = Store.price(sub_type, plan)
    if sub_type == 'trial3h':
        if not price['points']:
            await q.answer("غير متاح", show_alert=True)
            return
        cost = int(price['points'])
        if not ReferralSystem.spend_points(uid, cost):
            await q.answer(tr('redeem_fail', lang), show_alert=True)
            return
        code_data = ActivationCodes.generate_code('trial3h', ADMIN_ID, plan=plan, source='points')
        if not code_data:
            ReferralSystem.add_points(uid, cost, 'refund')
            await q.answer("خطأ", show_alert=True)
            return
        await _safe_reply(q.message, tr('redeem_code_ok', lang, code=code_data['code']))
        await notify_admins(context.bot,
                            f"⭐ **شراء نقاط**\n👤 `{uid}`\n💎 {plan_name(plan)} — 3 ساعات\n🔑 `{code_data['code']}`",
                            perm='stats')
        return
    amount = price['usdt']
    if not amount:
        await q.answer("غير متاح", show_alert=True)
        return
    addr = SystemSettings.get('store_usdt_address', '')
    net = SystemSettings.get('store_network', 'TRC20')
    if not addr:
        await q.answer(tr('store_no_addr', lang), show_alert=True)
        return
    oid = Store.create_order(uid, plan, sub_type, amount, network=net)
    if not oid:
        await q.answer("خطأ", show_alert=True)
        return
    await _safe_reply(q.message, tr('store_order', lang, oid=oid, plan=plan_name(plan, lang),
                                    name=SUBSCRIPTION_TYPES[sub_type]['name'],
                                    amount=amount, net=net, addr=addr))
    await notify_admins(context.bot,
                        f"🛒 **طلب جديد #{oid}**\n👤 `{uid}`\n💎 {plan_name(plan)} — {SUBSCRIPTION_TYPES[sub_type]['name']}\n"
                        f"💵 {amount} USDT ({net})\n📍 {addr}", perm='stats')


# ================================================================
# التوصيات الآلية
# ================================================================
async def auto_menu(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    p = AutoSignals.get_prefs(uid)
    syms = p['symbols'] or ('كل الأصول' if lang == 'ar' else 'All')
    status = tr('auto_on' if p['enabled'] else 'auto_off', lang)
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(("⏹ إيقاف" if p['enabled'] else "▶️ تفعيل") if lang == 'ar' else
                              ("⏹ Stop" if p['enabled'] else "▶️ Start"),
                              callback_data="auto_toggle")],
        [InlineKeyboardButton("⏱ المدة" if lang == 'ar' else "⏱ Interval",
                              callback_data="auto_interval"),
         InlineKeyboardButton("📊 الفريم" if lang == 'ar' else "📊 Timeframe",
                              callback_data="auto_candle")],
        [InlineKeyboardButton("💎 الأصول" if lang == 'ar' else "💎 Assets",
                              callback_data="auto_symbols"),
         InlineKeyboardButton("🎯 الثقة" if lang == 'ar' else "🎯 Min conf",
                              callback_data="auto_conf")],
        [InlineKeyboardButton(kl('back', lang), callback_data="auto_back")],
    ])
    await _safe_reply(update.effective_message,
                      tr('auto_menu', lang, int=p['interval_min'], candle=p['candle'],
                         tt=p['trade_time'], syms=syms, conf=p['min_confidence'], status=status),
                      reply_markup=kb)
    return AUTO_MENU


# ================================================================
# /help
# ================================================================
HELP_SECTIONS = {
    'chart': {
        'ar': ("📊 **كيف تستخدم تحليل الشارت**\n\n"
               "1️⃣ اضغط زر **تحليل صورة**\n"
               "2️⃣ اختر القسم (أو تجاوز بـ **تحليل عام**)\n"
               "3️⃣ اختر الأصل المحدد\n"
               "4️⃣ أرسل صورة الشارت\n\n"
               "⏱ البوت يحلل خلال 10-30 ثانية ويعطيك:\n"
               "• الاتجاه (شراء/بيع/انتظار)\n• نقاط الدخول والوقف\n• 3 أهداف TP1/TP2/TP3\n"
               "• مستوى الثقة\n• الحجم المقترح تلقائياً\n\n"
               "💡 **نصائح:**\n• استخدم صور واضحة\n• تجنب الصور المقطوعة\n"
               "• تأكد من ظهور الشموع والأسعار"),
        'en': ("📊 **Chart Analysis Guide**\n\n"
               "1️⃣ Tap **Analyze Chart**\n2️⃣ Pick a category (or **Generic**)\n"
               "3️⃣ Pick the asset\n4️⃣ Send the chart image\n\n"
               "⏱ Analysis: 10-30s. You get:\n• Direction (Buy/Sell/Wait)\n"
               "• Entry & Stop\n• 3 Targets TP1/TP2/TP3\n• Confidence\n• Auto position size\n\n"
               "💡 **Tips:** use clear screenshots."),
    },
    'signal': {
        'ar': ("📈 **كيف تستخدم التوصية**\n\n"
               "1️⃣ اضغط **توصية**\n2️⃣ اختر القسم\n3️⃣ اختر الأصل\n\n"
               "⏱ البوت يجلب الشارت تلقائياً بفريم الإعدادات (فريم واحد)\n"
               "📊 يحلل ويرسل التوصية كاملة\n\n"
               "**الأزرار بعد التوصية:**\n"
               "• ✅ ربحت — لتأكيد نجاح الصفقة\n• ❌ خسرت — لتأكيد الخسارة\n"
               "• 🖼 رسم المستويات — عرض المستويات على الشارت\n"
               "• 🔄 إعادة — إعادة التحليل\n• 🧮 الحاسبة — حساب الحجم"),
        'en': ("📈 **Signal Guide**\n\n"
               "1️⃣ Tap **Signal**\n2️⃣ Pick a category\n3️⃣ Pick the asset\n\n"
               "⏱ Bot fetches the chart automatically on your settings timeframe.\n"
               "📊 Full signal with entry/SL/TPs."),
    },
    'buttons': {
        'ar': ("🎛 **دليل الأزرار**\n\n"
               "• 📊 تحليل صورة — تحليل شارت (صورة)\n"
               "• 📈 توصية — جلب شارت تلقائي\n"
               "• 💬 دردشة — أسئلة عامة\n"
               "• 🧮 حاسبة — حجم الصفقة\n"
               "• 🛒 المتجر — شراء اشتراك\n"
               "• 🔑 تفعيل — كود اشتراك\n"
               "• 👤 حسابي — تفاصيلك\n"
               "• 🎁 استبدال نقاط\n"
               "• 👥 الإحالة — رابطك\n"
               "• ⚙️ الإعدادات\n"
               "• 🆘 الدعم\n"
               "• 📖 المساعدة (هنا)\n"
               "• 🏠 رجوع للقائمة"),
        'en': ("🎛 **Buttons Guide**\n\n"
               "• 📊 Analyze — chart image\n• 📈 Signal — auto chart\n"
               "• 💬 Chat — general Q&A\n• 🧮 Calc — position size\n"
               "• 🛒 Store — buy subscription\n• 🔑 Activate — code\n"
               "• 👤 Account — details\n• 🎁 Redeem points\n"
               "• 👥 Referral link\n• ⚙️ Settings\n• 🆘 Support\n"
               "• 📖 Help (here)\n• 🏠 Back to main"),
    },
    'admin': {
        'ar': ("👑 **لوحة الأدمن**\n\n"
               "• 📊 الإحصائيات — نظرة شاملة\n"
               "• 👥 المستخدمين — بحث/تعديل/اشتراك/نقاط\n"
               "• 🎫 الأكواد — توليد/تعطيل/قائمة\n"
               "• ⚙️ الإعدادات — كل إعدادات النظام\n"
               "• 📢 القنوات — ربط القنوات\n"
               "• 📨 إذاعة — إرسال جماعي/مجدول\n"
               "• 🆘 التذاكر — رد على المستخدمين\n"
               "• 🏆 المسابقات — إنشاء/إدارة\n"
               "• 🤖 التوصيات الآلية — تشغيل\n"
               "• 🛒 طلبات المتجر — إدارة USDT\n"
               "• 🛠 النظام — صيانة/نسخ/فحص\n\n"
               "📝 **الأوامر:**\n"
               "/admin /gen_code /add_sub /extend /find /report /flag /health /backup /maintenance"),
        'en': ("👑 **Admin Panel**\n\n"
               "• 📊 Stats — overview\n• 👥 Users — search/edit\n"
               "• 🎫 Codes — generate/disable\n• ⚙️ Settings\n"
               "• 📢 Channels\n• 📨 Broadcast\n• 🆘 Tickets\n"
               "• 🏆 Contests\n• 🤖 Auto Signals\n• 🛒 Store Orders\n"
               "• 🛠 System\n\n📝 **Commands:**\n"
               "/admin /gen_code /add_sub /extend /find /report /flag /health /backup /maintenance"),
    },
}


async def help_command(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    rows = [
        [InlineKeyboardButton("📊 تحليل الشارت" if lang == 'ar' else "📊 Chart Analysis",
                              callback_data="help_chart")],
        [InlineKeyboardButton("📈 التوصية" if lang == 'ar' else "📈 Signal",
                              callback_data="help_signal")],
        [InlineKeyboardButton("🎛 الأزرار" if lang == 'ar' else "🎛 Buttons",
                              callback_data="help_buttons")],
    ]
    if Admins.is_admin(uid):
        rows.append([InlineKeyboardButton("👑 لوحة الأدمن" if lang == 'ar' else "👑 Admin",
                                          callback_data="help_admin")])
    await _safe_reply(update.effective_message, tr('help_title', lang),
                      reply_markup=InlineKeyboardMarkup(rows))


# ================================================================
# /clear
# ================================================================
async def clear_command(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    chat_id = update.effective_chat.id
    deleted = 0
    rows = BotMessages.fetch(chat_id, limit=100)
    for r in rows:
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=int(r[0]))
            deleted += 1
        except Exception:
            pass
    BotMessages.clear(chat_id)
    if Admins.is_admin(uid):
        main_ch = ChannelSettings.get('main')
        group_ch = ChannelSettings.get('group')
        for target in (main_ch, group_ch):
            if not target:
                continue
            try:
                kind = 'signal' if target == main_ch else 'news'
                posts = BotMessages.fetch(target, kind=kind, limit=50)
                for r in posts:
                    try:
                        await context.bot.delete_message(chat_id=target, message_id=int(r[0]))
                        deleted += 1
                    except Exception:
                        pass
            except Exception:
                pass
    await _safe_reply(update.effective_message, tr('clear_done', lang, n=deleted))


# ================================================================
# الدعم
# ================================================================
async def handle_support(update, context):
    msg, text, user = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user
    uid = user.id
    lang = get_lang(uid)
    if is_btn(text, 'cancel') or is_btn(text, 'back'):
        return await return_to_main(update, context)
    tid = SupportSystem.create_ticket(uid, user.username or str(uid), "دعم", text)
    await notify_admins(context.bot,
                        f"🆘 **دعم #{tid}**\n\n👤 @{user.username or uid} | `{uid}`\n"
                        f"💬 {text[:800]}\n\nللرد: /reply {tid} ردك", perm='tickets')
    await _safe_reply(msg, tr('support_sent', lang, tid=tid))
    return await return_to_main(update, context)


# ================================================================
# run_analysis — قلب البوت
# ================================================================
SIGBTN = {'ar': {'win': '✅ ربحت', 'loss': '❌ خسرت', 'draw': '➖ تعادل',
                 'draw_lv': '🖼 رسم المستويات', 'redo': '🔄 إعادة', 'calc': '🧮 حاسبة'},
          'en': {'win': '✅ Win', 'loss': '❌ Loss', 'draw': '➖ Draw',
                 'draw_lv': '🖼 Draw levels', 'redo': '🔄 Re-analyze', 'calc': '🧮 Calc'}}


def signal_kb(sid, lang, plan, p, uid=None):
    b = SIGBTN[lang]
    rows = [[InlineKeyboardButton(b['win'], callback_data=f"res_{sid}_win"),
             InlineKeyboardButton(b['loss'], callback_data=f"res_{sid}_loss"),
             InlineKeyboardButton(b['draw'], callback_data=f"res_{sid}_draw")]]
    second = []
    on = (lambda key: Flags.is_on(key, uid, plan)) if uid is not None else (lambda key: True)
    if on('draw_levels') and p.get('levels_valid') and p.get('decision') in ('buy', 'sell'):
        second.append(InlineKeyboardButton(b['draw_lv'], callback_data=f"draw_{sid}"))
    if second:
        rows.append(second)
    last = [InlineKeyboardButton(b['redo'], callback_data=f"redo_{sid}")]
    if on('calc'):
        last.append(InlineKeyboardButton(b['calc'], callback_data=f"calc_{sid}"))
    rows.append(last)
    return InlineKeyboardMarkup(rows)

# حد أقصى 15 تحليل في نفس اللحظة — يمنع انهيار البوت
_analysis_sem = asyncio.Semaphore(15)


async def run_analysis(update, context, image_paths, symbol, frames, trade_time,
                       wait_msg=None, kind='analysis', auto_publish_channel=False):
                       
async def run_analysis(update, context, image_paths, symbol, frames, trade_time,
                       wait_msg=None, kind='analysis', auto_publish_channel=False):
    # انتظر دورك — حتى لا ينهار البوت مع 1000 مستخدم
    async with _analysis_sem:
        return await _run_analysis_inner(update, context, image_paths, symbol, frames,
                                          trade_time, wait_msg, kind, auto_publish_channel)


async def _run_analysis_inner(update, context, image_paths, symbol, frames, trade_time,
                               wait_msg=None, kind='analysis', auto_publish_channel=False):
    uid = update.effective_user.id
    message = update.effective_message
    lang = get_lang(uid)
    i = 1 if lang == 'en' else 0
    ok, reason, info = analysis_access(uid, kind)
    if wait_msg is None:
        wait_msg = await _safe_reply(message, tr('analyzing' if kind == 'analysis' else 'analyzing_rec', lang))
    if not ok:
        await _deliver(message, wait_msg,
                       tr(reason, lang, limit=info.get('limit'),
                          plan=plan_name(info.get('plan'), lang),
                          what=WHAT_LABEL[kind][i]))
        return None
    plan = info['plan']
    compressed = []
    try:
        loop = asyncio.get_running_loop()
        for pth in image_paths:
            compressed.append(await loop.run_in_executor(None, compress_image, pth))
        b64s = [encode_image(c) for c in compressed]
        if not b64s or not all(b64s):
            await _deliver(message, wait_msg, tr('img_fail', lang))
            return None

        st = get_user_setting(uid)
        mode, tz = st['analysis_mode'], st['country_timezone']
        session = get_market_session(uid, lang)
        f_news = Flags.is_on('news_alerts', uid, plan)
        f_mkt = Flags.is_on('market_data', uid, plan)
        f_nt = Flags.is_on('no_trade_filter', uid, plan)

        news = []
        if f_news or f_nt:
            news = await loop.run_in_executor(None, upcoming_high_impact, symbol,
                                              SystemSettings.get('news_warning_minutes', 45))
        ctx = None
        if f_mkt and symbol != 'CHART':
            ctx = market_context(await loop.run_in_executor(None, fetch_candles, symbol, frames[0]))

        prompt = build_prompt(symbol, frames, trade_time, session, lang, mode, len(b64s),
                              tz, kind, market=ctx, symbol_display=asset_name(symbol, lang))
        results = await asyncio.gather(*[_call_model(m, prompt, b64s) for m in ANALYSIS_MODELS])

        recs = []
        for r in results:
            rec = {'model': r['model'], 'ok': bool(r.get('ok')), 'kind': r.get('error_kind'),
                   'error': r.get('error'), 'latency_ms': r.get('latency_ms')}
            if r.get('ok'):
                raw = tidy_model_text(clean_model_text(r['content']))
                if is_invalid_image(raw):
                    rec.update(ok=False, invalid=True)
                else:
                    rec.update(parse_signal(raw))
                    rec['raw'] = raw
            recs.append(rec)

        cons = compute_consensus(recs)
        if cons is None:
            if any(r.get('invalid') for r in recs):
                await _deliver(message, wait_msg, tr('img_invalid', lang))
                return None
            ekind = next((r['kind'] for r in recs if r.get('kind')), 'unknown')
            detail = next((r['error'] for r in recs if r.get('error')), '')
            _error_times.append(time.time())
            del _error_times[:-200]
            log.error("analysis failed kind=%s %s", ekind, detail)
            await _deliver(message, wait_msg,
                           tr('err_' + ekind if ('err_' + ekind) in M else 'err_unknown', lang))
            await _alert_admin_provider(context, ekind, detail)
            return None

        primary = recs[cons['primary']]
        p = {k: primary.get(k) for k in ('decision', 'decision_raw', 'confidence',
                                          'entry', 'sl', 'tp1', 'tp2', 'tp3', 'levels_valid')}
        decision = 'wait' if cons['tie'] else p['decision']
        if mode == 'caution' and decision in ('buy', 'sell') and (p['confidence'] or 0) < 75:
            decision = 'wait'

        market_lines, mismatch = [], False
        chk = price_check(primary.get('price'), ctx)
        if chk:
            if chk['ok']:
                market_lines.append(f"📡 {'السعر الفعلي' if lang == 'ar' else 'Live price'}: {fmt_price(chk['last'])} ✓")
            else:
                mismatch = True
                market_lines.append(
                    ("📡 ⚠️ السعر في الصورة %s يبعد %.2f%% عن السعر الفعلي %s."
                     % (fmt_price(primary.get('price')), chk['dev_pct'], fmt_price(chk['last']))
                     if lang == 'ar' else
                     "📡 ⚠️ Chart price %s is %.2f%% away from live price %s."
                     % (fmt_price(primary.get('price')), chk['dev_pct'], fmt_price(chk['last']))))
        if decision in ('buy', 'sell') and entry_far(p['entry'], ctx):
            market_lines.append("⚠️ " + ("الدخول بعيد عن السعر الحالي — ربما قديمة." if lang == 'ar'
                                        else "Entry is far from live — likely stale."))

        nt, blocked = [], False
        nt_mode = int(SystemSettings.get('no_trade_filter', 2))
        if f_nt and nt_mode > 0 and decision in ('buy', 'sell'):
            nt = no_trade_reasons(symbol, news, ctx, mismatch, False,
                                  dead_pct=int(SystemSettings.get('dead_market_ratio_pct', 50)))
            if nt_mode == 2 and any(r in NT_HARD for r in nt):
                blocked, decision = True, 'wait'
        p['decision'] = decision
        if decision == 'wait':
            p['levels_valid'] = False

        seen = None
        if symbol == 'CHART':
            seen = _field(strip_md(primary['raw']), 'asset_seen')
            if seen:
                seen = seen.strip(' []*')[:40]
                if seen in ('—', '-', ''):
                    seen = None

        h = H[lang]
        dl = DEC_LABEL[decision][i]
        parts = [build_header(lang, decision, symbol, frames, trade_time, session, tz, mode, kind, seen),
                 f"🎯 **{h['title_r'] if kind == 'rec' else h['title_a']}:** {dl}"]
        if cons['tie']:
            parts.append(h['tie'])
        if blocked:
            parts.append(h['no_trade'] + "\n" + "\n".join(nt_lines(nt, lang)))
        parts += ["", primary['raw']]
        extras = [rr_block(p, lang)] if decision in ('buy', 'sell') else []
        extras += market_lines
        if f_news:
            extras += news_lines(news, lang)
        extras += session_warnings(lang, symbol=symbol)
        if nt and not blocked:
            extras += nt_lines(nt, lang)
        # بلوك الحاسبة التلقائية
        calc_blk = calc_suggested_block(uid, p, lang)
        if calc_blk:
            extras.append(calc_blk)
        extras = [e for e in extras if e]
        if extras:
            parts += ["", "━━━━━━━━━━━━━━━━━━"] + extras
        footer = ["━━━━━━━━━━━━━━━━━━",
                  f"📢 **{h['channel']}:** `{ChannelSettings.get('main')}`", h['disclaimer']]
        text_core = "\n".join(parts)

        counted = decision in ('buy', 'sell')
        notes = [h['counted_no']] if not counted else []
        final = text_core + "\n" + "\n".join(footer) + ("\n" + "\n".join(notes) if notes else '')

        slim = [{k: v for k, v in r.items() if k != 'raw'} for r in recs]
        sid = SignalStore.add(uid,
                              symbol if symbol != 'CHART' else (seen or 'CHART'),
                              frames, trade_time, p, f"{cons['agree']}/{cons['total']}",
                              slim, text_core, plan, lang, kind)
        if sid:
            SignalStore.tag(sid, prompt_ver=f"{PROMPT_VERSION}-{kind}",
                            session_key=session.get('key'), mode=mode)
            for idx, cpath in enumerate(compressed):
                try:
                    shutil.copy2(cpath, keep_path(sid, idx))
                except Exception:
                    pass
        await _deliver(message, wait_msg, final, signal_kb(sid, lang, plan, p, uid) if sid else None,
                       kind='signal', ref=sid)

        if counted:
            Usage.inc(uid, 'analysis' if kind == 'analysis' else ('free_analysis' if info.get('trial') else 'rec'))
            SubscriptionSystem.increment_usage(uid, 'chart_analysis' if kind == 'analysis' else 'recommendation')

        # النشر: توصية فقط
        if kind == 'rec' and decision in ('buy', 'sell') and sid:
            if auto_publish_channel and Admins.is_admin(uid):
                try:
                    await post_to_channel(context.bot, sid, text_core + "\n" + "\n".join(footer), kind='signal')
                except Exception as e:
                    log.warning("auto channel post: %s", e)
            else:
                await publish_or_queue(context, sid, text_core + "\n" + "\n".join(footer),
                                       p, cons['agree'], cons['total'], symbol)
        return final
    except Exception as e:
        log.error("analysis exception: %s", e)
        traceback.print_exc()
        _error_times.append(time.time())
        del _error_times[:-200]
        await _deliver(message, wait_msg, tr('err_unknown', lang))
        return None
    finally:
        for c in compressed:
            if c not in image_paths:
                safe_remove(c)


# ================================================================
# Callbacks المستخدم
# ================================================================
async def user_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    lang = get_lang(uid)

    if data == "copy_acc":
        t = context.user_data.get('copy_acc')
        await _safe_reply(q.message, tr('copy_hdr', lang, t=t) if t else tr('unknown', lang))
        return True

    if data.startswith("help_"):
        sec = data[5:]
        if sec in HELP_SECTIONS:
            txt = HELP_SECTIONS[sec]['en' if lang == 'en' else 'ar']
            kb = InlineKeyboardMarkup([[InlineKeyboardButton(kl('back', lang), callback_data="help_menu")]])
            await _safe_edit(q.message, txt, reply_markup=kb)
        elif sec == 'menu':
            await help_command(update, context)
        return True

    if data.startswith("top_"):
        if Flags.is_on('leaderboard', uid):
            await show_leaderboard(q.message, lang, data[4:], edit=True)
        return True

    if data.startswith("redeem_"):
        if not Flags.is_on('redeem', uid):
            await q.answer(tr('feature_off', lang), show_alert=True)
            return True
        arg = data[7:]
        if arg == 'trial3h':
            cost = int(SystemSettings.get('trial_points_cost', 5))
            if not ReferralSystem.spend_points(uid, cost):
                await q.answer(tr('redeem_fail', lang), show_alert=True)
                return True
            code_data = ActivationCodes.generate_code('trial3h', ADMIN_ID, plan=DEFAULT_PLAN, source='points')
            if not code_data:
                ReferralSystem.add_points(uid, cost, 'refund')
                await q.answer("خطأ", show_alert=True)
                return True
            await _safe_reply(q.message, tr('redeem_code_ok', lang, code=code_data['code']))
            return True
        try:
            hours = int(arg)
        except ValueError:
            return True
        cost = hours * int(SystemSettings.get('redeem_hour_cost', 20))
        if not ReferralSystem.spend_points(uid, cost):
            await q.answer(tr('redeem_fail', lang), show_alert=True)
            return True
        ok, sub = SubscriptionSystem.add_subscription(uid, 'hourly' if 'hourly' in SUBSCRIPTION_TYPES else 'daily',
                                                       duration_seconds=hours * 3600, plan=None)
        if not ok:
            ReferralSystem.add_points(uid, cost, 'refund')
            await q.answer("خطأ", show_alert=True)
            return True
        await _safe_reply(q.message, tr('redeem_ok', lang, cost=cost, hours=hours,
                                        end=_end_text(sub['end'], lang)),
                          reply_markup=kb_main(uid, lang))
        await notify_admins(context.bot, f"⭐ **استبدال**\n👤 `{uid}` — {hours}h / {cost}⭐", perm='stats')
        return True

    if data.startswith("res_"):
        try:
            _, sid, res = data.split('_')
            sid = int(sid)
        except (ValueError, IndexError):
            return True
        done = SignalStore.set_result(sid, uid, res)
        sg = SignalStore.stats(uid)
        icon = {'win': '✅', 'loss': '❌', 'draw': '➖'}.get(res, '•')
        await q.answer((f"{icon} " if done else "⛔ ") +
                       f"✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} | {sg['winrate']}",
                       show_alert=False)
        return True

    if data.startswith("draw_"):
        try:
            sid = int(data.split('_')[1])
        except (ValueError, IndexError):
            return True
        sig = SignalStore.get(sid)
        if not sig or sig['user_id'] != uid:
            return True
        if not Flags.is_on('draw_levels', uid):
            await q.answer("🔒 Pro/VIP only", show_alert=True)
            return True
        src = keep_path(sid, 0)
        if not os.path.exists(src):
            await q.answer("⌛ انتهت الصلاحية", show_alert=True)
            return True
        wait = await _safe_reply(q.message, "🖼 ...")
        b64 = encode_image(src)
        calib = await request_calibration(b64) if b64 else None
        out = os.path.join(IMAGE_CACHE_DIR, f"lv_{sid}_{int(time.time())}.png")
        levels = {'ENTRY': sig['entry'], 'SL': sig['sl'], 'TP1': sig['tp1'], 'TP2': sig['tp2'], 'TP3': sig['tp3']}
        mode = await asyncio.get_running_loop().run_in_executor(None, draw_levels, src, levels, calib, out)
        cap = ("📍 مواضع تقريبية — تحقق بصرياً." if lang == 'ar'
               else "📍 Approximate — verify visually.") if mode == 'precise' else \
              ("📋 لوحة المستويات (فشل معايرة المحور)." if lang == 'ar'
               else "📋 Levels panel (calibration failed).")
        try:
            with open(out, 'rb') as fh:
                await q.message.reply_photo(fh, caption=cap)
            await wait.delete()
        finally:
            safe_remove(out)
        return True

    if data.startswith("redo_"):
        try:
            sid = int(data.split('_')[1])
        except (ValueError, IndexError):
            return True
        sig = SignalStore.get(sid)
        if not sig or sig['user_id'] != uid:
            return True
        frames = sig['candle'].split(',')
        paths = [keep_path(sig['id'], i) for i in range(len(frames))]
        if not all(os.path.exists(p) for p in paths):
            await q.answer("⌛ انتهت صلاحية الصور", show_alert=True)
            return True
        if not rate_limiter.is_allowed(uid):
            await q.answer(tr('rate_limited', lang), show_alert=True)
            return True
        await run_analysis(update, context, paths, sig['symbol'], frames,
                           sig['trade_time'], kind=sig.get('kind') or 'analysis')
        return True

    if data.startswith("calc_"):
        try:
            sid = int(data.split('_')[1])
        except (ValueError, IndexError):
            return True
        sig = SignalStore.get(sid)
        if not sig or sig['user_id'] != uid:
            return True
        if not Flags.is_on('calc', uid):
            await q.answer(tr('feature_off', lang), show_alert=True)
            return True
        context.user_data['calc'] = {'entry': sig['entry'], 'sl': sig['sl'],
                                     'tps': [sig['tp1'], sig['tp2'], sig['tp3']]}
        await _safe_reply(q.message, tr('calc_cap_set', lang), reply_markup=kb_simple(lang, 'cancel'))
        return True

    # التوصية من inline
    if data.startswith("rec_"):
        arg = data[4:]
        if arg == 'back':
            await _safe_reply(q.message, tr('rec_menu', lang), reply_markup=_kbm(
                [[category_name(c, lang)] for c in CATEGORIES] + [[kl('back', lang)]]))
            return True
        await q.answer()
        await _do_recommendation(update, context, arg)
        return True

    # المتجر
    if data.startswith("store_"):
        if not Flags.is_on('store', uid):
            await q.answer(tr('feature_off', lang), show_alert=True)
            return True
        parts = data[6:].split('_')
        if parts[0] == 'back':
            await store_menu(update, context)
            return True
        if parts[0] == 'plan' and len(parts) > 1:
            await store_pick_plan(update, context, parts[1])
            return True
        if parts[0] == 'buy' and len(parts) > 2:
            await store_buy(update, context, parts[1], parts[2])
            return True
        return True

    # التوصيات الآلية
    if data.startswith("auto_"):
        if not Flags.is_on('autosignal', uid):
            await q.answer(tr('feature_off', lang), show_alert=True)
            return True
        action = data[5:]
        if action == 'toggle':
            p = AutoSignals.get_prefs(uid)
            AutoSignals.save_prefs(uid, enabled=not p['enabled'])
        elif action == 'back':
            await return_to_main(update, context)
            return True
        await auto_menu(update, context)
        return True

    # المسابقات
    if data.startswith("contest_vote_"):
        parts = data.split('_')
        try:
            cid, entry_id = int(parts[2]), int(parts[3])
        except (ValueError, IndexError):
            return True
        ok = Contests.vote(cid, uid, entry_id)
        await q.answer("✅" if ok else "❌ صوّت مسبقاً", show_alert=not ok)
        return True

    return False


# ================================================================
# Admin كامل
# ================================================================
async def _guard(update, perm):
    uid = update.effective_user.id
    if Admins.has_perm(uid, perm):
        return True
    try:
        await _safe_reply(update.effective_message, "⛔ لا تملك صلاحية: " + ALL_PERMS.get(perm, perm))
    except Exception:
        pass
    return False


def admin_cmd(perm):
    def deco(fn):
        @wraps(fn)
        async def w(update, context):
            if Admins.has_perm(update.effective_user.id, perm):
                return await fn(update, context)
        return w
    return deco


def sparkline(vals):
    bars = "▁▂▃▄▅▆▇█"
    mx = max(vals) if vals and max(vals) > 0 else 1
    return "".join(bars[min(7, int(v / mx * 7))] for v in vals)


def parse_buttons(text):
    btns, lines = [], []
    for line in (text or '').split('\n'):
        m = re.fullmatch(r'\s*\[(.+?)\|(https?://\S+)\]\s*', line)
        if m:
            btns.append((m.group(1), m.group(2)))
        else:
            lines.append(line)
    return "\n".join(lines).strip(), btns


def build_report(days=1):
    s = SubscriptionSystem.get_stats()
    cs = ActivationCodes.get_stats()
    nu = SubscriptionSystem.new_users_by_day(7)
    sg_d, sg_w, sg_all = (SignalStore.stats(since_days=days), SignalStore.stats(since_days=7),
                          SignalStore.stats())
    plans = SubscriptionSystem.plan_counts()
    store_rev = Store.revenue_since(30)
    with db_conn() as c:
        refs = int(c.execute("SELECT COUNT(*) FROM referrals").fetchone()[0])
        pts = int(c.execute("SELECT COALESCE(SUM(points),0) FROM user_points").fetchone()[0])
        tickets = int(c.execute("SELECT COUNT(*) FROM support_tickets WHERE status='open'").fetchone()[0])
        errs = int(c.execute("SELECT COUNT(*) FROM data_log WHERE action='error' AND timestamp >= %s",
                             ((datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S'),)).fetchone()[0])
        contests = int(c.execute("SELECT COUNT(*) FROM contests WHERE status='active'").fetchone()[0])
    with db_conn(SUB_DB) as c:
        expiring = int(c.execute("""SELECT COUNT(*) FROM active_subscriptions
                                    WHERE is_active=1 AND end_date IS NOT NULL
                                    AND end_date BETWEEN %s AND %s""",
                                 (now_iso(),
                                  (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'))).fetchone()[0])
    plans_txt = " | ".join(f"{plan_name(p)}: {n}" for p, n in plans.items()) if plans else "—"
    return (f"📊 **إحصائيات V{VERSION}**\n━━━━━━━━━━━━━━━━━━\n"
            f"👥 مستخدمون: {s['total_users']} | نشطون: {s['active_users']} | محظورون: {s['blocked_users']}\n"
            f"🆕 جدد (7أيام): {sum(v for _, v in nu)} {sparkline([v for _, v in nu])}\n"
            f"💎 {plans_txt}\n\n"
            f"📈 تحليلات: {days}يوم: {sg_d['total']} | 7أيام: {sg_w['total']} | الكل: {sg_all['total']}\n"
            f"🎯 نتائج: ✅{sg_all['win']} ❌{sg_all['loss']} ➖{sg_all['draw']} — {sg_all['winrate']}\n\n"
            f"💰 إيراد USDT (30يوم): {store_rev:.2f}$\n"
            f"🎫 أكواد: {cs['total']} (متاح {cs['available']} / مستخدم {cs['used']} / معطل {cs['disabled']})\n"
            f"⏳ اشتراكات تنتهي خلال 24س: {expiring}\n"
            f"👥 إحالات: {refs} | ⭐ نقاط: {pts} | 🏆 مسابقات نشطة: {contests}\n"
            f"🆘 تذاكر: {tickets} | ⚠️ أخطاء: {errs}")


async def start_admin(update, context):
    await _safe_reply(update.effective_message, "👑 **لوحة الأدمن**\n\nاختر القسم:",
                      reply_markup=admin_main_keyboard())
    return ADMIN_MAIN


async def handle_admin_main(update, context):
    uid = update.effective_user.id
    if not Admins.is_admin(uid):
        return await return_to_main(update, context)
    text = (update.effective_message.text or '').strip()
    if is_btn(text, 'home') or is_btn(text, 'back'):
        return await return_to_main(update, context)
    routes = {"📊 الإحصائيات": admin_stats, "👥 المستخدمين": admin_users,
              "🎫 أكواد التفعيل": admin_codes_menu, "⚙️ إعدادات النظام": admin_settings,
              "📢 القنوات": admin_channels, "📨 إذاعة": bc_start,
              "🆘 التذاكر": admin_tickets, "🏆 المسابقات": admin_contests,
              "🤖 التوصيات الآلية": admin_autosignals, "🛒 طلبات المتجر": admin_pay_orders,
              "📜 سجل العمليات": admin_audit_view, "🛠 النظام": admin_system}
    if text in routes:
        await routes[text](update, context)
    else:
        await start_admin(update, context)
    return ADMIN_MAIN


async def admin_stats(update, context):
    if not await _guard(update, 'stats'):
        return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 تحديث", callback_data="admin_refresh_stats")]])
    await _safe_reply(update.effective_message, build_report(), reply_markup=kb)


# --- المستخدمون ---
def _users_list(users, title):
    text = f"{title}\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for u in users:
        uid, uname, fname, _c, _l, blocked, sub, _e, plan = list(u)
        st = "🚫" if blocked else "✅"
        text += f"{st} `{uid}` @{uname or '—'} | {plan_name(plan) + ' ' if plan else ''}{sub or 'بدون'}\n"
        kb.append([InlineKeyboardButton(f"{st} {uname or fname or uid}", callback_data=f"admin_user_{uid}")])
    kb.append([InlineKeyboardButton("🔍 بحث", callback_data="admin_search")])
    return text, InlineKeyboardMarkup(kb[:16] + kb[-1:] if len(kb) > 16 else kb)


async def admin_users(update, context):
    if not await _guard(update, 'users'):
        return
    users = SubscriptionSystem.get_all_users(limit=15)
    if users:
        text, kb = _users_list(users, "👥 **آخر المستخدمين:**")
    else:
        text, kb = "لا يوجد.", InlineKeyboardMarkup([[InlineKeyboardButton("🔍 بحث", callback_data="admin_search")]])
    await _safe_reply(update.effective_message, text, reply_markup=kb)


def render_user_card(uid):
    info = SubscriptionSystem.get_user_row(uid)
    if not info:
        return None
    ok, name, det = SubscriptionSystem.check_subscription(uid)
    stats = SubscriptionSystem.get_user_stats(uid)
    sg = SignalStore.stats(uid)
    text = (f"👤 **مستخدم**\n━━━━━━━━━━━━━━━━━━\n🆔 `{uid}`\n📛 {info[2] or '—'} | @{info[1] or '—'}\n"
            f"📅 انضم: {info[3]}\n⏰ آخر: {info[4]}\n🚫 {'نعم' if int(info[5]) else 'لا'}\n━━━━━━━━━━━━━━━━━━\n"
            f"💎 {(plan_name(det.get('plan')) + ' — ' + name) if ok else '❌ لا يوجد'}\n")
    if ok and det.get('end'):
        text += f"📅 ينتهي: {det['end'][:16]}\n"
    disc = Promo.get_discount(uid)
    text += (f"━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {stats.get('chart_analysis', 0)} | 💬 {stats.get('chat', 0)}\n"
             f"🎯 ✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} ({sg['winrate']})\n"
             f"⭐ {ReferralSystem.get_points(uid)} | 👥 {ReferralSystem.get_referral_count(uid)}\n"
             + (f"🎟 خصم: {disc}%\n" if disc else ''))
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ اشتراك", callback_data=f"admin_addsub_{uid}"),
         InlineKeyboardButton("❌ إلغاء الاشتراك", callback_data=f"admin_revokesub_{uid}")],
        [InlineKeyboardButton("🔓 فك الحظر" if int(info[5]) else "🚫 حظر", callback_data=f"admin_block_{uid}"),
         InlineKeyboardButton("💬 رسالة", callback_data=f"admin_msg_{uid}")],
        [InlineKeyboardButton("⭐ نقاط", callback_data=f"admin_points_{uid}")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_users")]])
    return text, kb


# --- الأكواد ---
async def admin_codes_menu(update, context):
    if not await _guard(update, 'codes'):
        return
    st = ActivationCodes.get_stats()
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ كود", callback_data="admin_gcount_1"),
         InlineKeyboardButton("📦 10", callback_data="admin_gcount_10")],
        [InlineKeyboardButton("📦 50", callback_data="admin_gcount_50"),
         InlineKeyboardButton("📦 100", callback_data="admin_gcount_100")],
        [InlineKeyboardButton("🎛 مخصص", callback_data="admin_gcustom")],
        [InlineKeyboardButton("📋 المتاحة", callback_data="admin_list_codes"),
         InlineKeyboardButton("🗑 تعطيل", callback_data="admin_disable_code")]])
    await _safe_reply(update.effective_message,
                      f"🎫 **الأكواد**\n\n• إجمالي: {st['total']}\n• مستخدمة: {st['used']}\n"
                      f"• متاحة: {st['available']}\n• معطلة: {st['disabled']}\n\nاختر:",
                      reply_markup=kb)


def _plan_buttons(prefix):
    return InlineKeyboardMarkup([[InlineKeyboardButton(plan_name(p), callback_data=f"{prefix}{p}")
                                  for p in ('basic', 'pro', 'vip')]])


def _type_buttons(prefix):
    return InlineKeyboardMarkup(grid(
        [InlineKeyboardButton(lbl, callback_data=f"{prefix}{t}") for t, lbl in SUB_BUTTONS], 2))


async def generate_codes(update, context, count, plan, sub_type, **opts):
    uid = update.effective_user.id
    codes = [r['code'] for r in (ActivationCodes.generate_code(sub_type, uid, plan=plan, **opts)
                                 for _ in range(count)) if r]
    if not codes:
        await _safe_reply(update.effective_message, "❌ فشل التوليد.")
        return
    audit(uid, 'gen_codes', f"{count}x{plan}/{sub_type}", str(opts))
    head = f"🎫 {len(codes)} كود\n💎 {plan_name(plan)} — {SUBSCRIPTION_TYPES[sub_type]['name']}\n"
    if len(codes) > 10:
        buf = io.BytesIO(("\n".join(codes)).encode())
        await update.effective_message.reply_document(
            document=buf, filename=f"codes_{plan}_{sub_type}_{len(codes)}.txt", caption=head)
    else:
        await _safe_reply(update.effective_message,
                          f"{head}━━━━━━━━━━━━━━━━━━\n" + "\n".join(f"`{c}`" for c in codes) +
                          "\n\n⚠️ احفظها الآن")


# --- الإعدادات ---
def settings_page(page):
    keys = list(SETTINGS_META)
    per = 8
    pages = (len(keys) + per - 1) // per
    page = max(0, min(page, pages - 1))
    rows = []
    for k in keys[page * per:(page + 1) * per]:
        typ, label = SETTINGS_META[k][:2]
        val = SystemSettings.get(k)
        disp = ('✅' if val == 1 else '❌') if typ == 'bool' else str(val)[:18]
        rows.append([InlineKeyboardButton(f"{label}: {disp}", callback_data=f"admin_cfg_{k}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"admin_cfgpage_{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"admin_cfgpage_{page + 1}"))
    if nav:
        rows.append(nav)
    return f"⚙️ **الإعدادات** ({page + 1}/{pages})", InlineKeyboardMarkup(rows)


async def admin_settings(update, context):
    if not await _guard(update, 'settings'):
        return
    t, kb = settings_page(0)
    await _safe_reply(update.effective_message, t, reply_markup=kb)


# --- القنوات ---
async def admin_channels(update, context):
    if not await _guard(update, 'settings'):
        return
    names = {'main': 'الرئيسية (النشر)', 'support': 'الدعم', 'group': 'المجموعة',
             'news_group': 'مجموعة الأخبار', 'backup': 'النسخ الاحتياطي'}
    text = "📢 **القنوات**\n━━━━━━━━━━━━━━━━━━\n" + "\n".join(
        f"• {n}: `{ChannelSettings.get(k) or '—'}`" for k, n in names.items())
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"✏️ {n}", callback_data=f"admin_ch_set_{k}")]
                               for k, n in names.items()])
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def admin_ch_receive(update, context, text):
    ch_type = context.user_data.pop('editing_channel', 'main')
    try:
        chat = await context.bot.get_chat(text)
        test = await context.bot.send_message(chat_id=chat.id, text="✅ تم ربط القناة!")
        await test.delete()
        ChannelSettings.set(ch_type, text)
        audit(update.effective_user.id, 'set_channel', ch_type, text)
        await _safe_reply(update.effective_message,
                          f"✅ {chat.title}\n🆔 `{chat.id}`\n📢 {ch_type}",
                          reply_markup=admin_main_keyboard())
    except Exception as e:
        await _safe_reply(update.effective_message, f"❌ {str(e)[:200]}", reply_markup=admin_main_keyboard())


# --- الإذاعة ---
BC_AUD = [('all', '👥 الكل'), ('subscribed', '✅ المشتركون'),
          ('expired', '⌛ المنتهية'), ('none', '🆕 غير المشتركين')]


def _bc(context):
    return context.user_data.setdefault('bc', {'aud': 'all', 'text': None, 'photo': None, 'buttons': []})


async def bc_show(update, context, edit=False):
    bc = _bc(context)
    n = len(SubscriptionSystem.audience_ids(bc['aud']))
    prev = (bc['text'] or '—')[:500]
    text = (f"📨 **إذاعة**\n━━━━━━━━━━━━━━━━━━\n🎯 {dict(BC_AUD)[bc['aud']]} ({n})\n"
            f"🖼 {'نعم' if bc['photo'] else 'لا'} | 🔘 {len(bc['buttons'])}\n\n📝 {prev}\n\n"
            f"💡 أزرار: [النص|https://رابط]")
    rows = [[InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}")
             for a, lbl in BC_AUD[:2]],
            [InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}")
             for a, lbl in BC_AUD[2:]]]
    rows += grid([InlineKeyboardButton(t, callback_data=f"bc_tpl_{k}")
                  for k, t, _b in Broadcasts.templates()[:6]], 3)
    rows.append([InlineKeyboardButton("✍️ كتابة", callback_data="bc_write"),
                 InlineKeyboardButton("🧩 قوالب", callback_data="bc_tpls"),
                 InlineKeyboardButton("📋 مجدولة", callback_data="bc_list")])
    if bc['text'] or bc['photo']:
        rows.append([InlineKeyboardButton("📤 إرسال", callback_data="bc_send"),
                     InlineKeyboardButton("⏰ جدولة", callback_data="bc_sched"),
                     InlineKeyboardButton("🗑 مسح", callback_data="bc_clear")])
    kb = InlineKeyboardMarkup(rows)
    if edit and update.callback_query:
        if await _safe_edit(update.callback_query.message, text, reply_markup=kb):
            return
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def bc_start(update, context):
    if await _guard(update, 'broadcast'):
        await bc_show(update, context)


_bg_tasks = set()


async def show_bc_list(msg):
    rows = Broadcasts.list_pending()
    if not rows:
        await _safe_reply(msg, "لا توجد إذاعات مجدولة.")
        return
    for r in rows[:10]:
        bid, run_at, aud, text, _photo, _btns, _by = list(r)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🗑 إلغاء", callback_data=f"bc_cancel_{bid}")]])
        await _safe_reply(msg, f"⏰ #{bid} — {run_at[:16]} UTC — {dict(BC_AUD).get(aud, aud)}\n{(text or '(صورة)')[:300]}",
                          reply_markup=kb)


async def show_bc_templates(msg):
    tpls = Broadcasts.templates()
    text = "🧩 **القوالب**\n" + "\n".join(f"• `{r[0]}` — {r[1]}" for r in tpls)
    rows = [[InlineKeyboardButton(f"✏️ {r[1]}", callback_data=f"bc_tedit_{r[0]}"),
             InlineKeyboardButton("🗑", callback_data=f"bc_tdel_{r[0]}")] for r in tpls]
    rows.append([InlineKeyboardButton("➕ قالب جديد", callback_data="bc_tnew")])
    await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup(rows))


# --- التذاكر ---
async def admin_tickets(update, context):
    if not await _guard(update, 'tickets'):
        return
    tickets = SupportSystem.get_open()
    if not tickets:
        await _safe_reply(update.effective_message, "لا توجد تذاكر مفتوحة.")
        return
    text = "🆘 **التذاكر**\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for r in tickets[:10]:
        tid, uid, uname, _s, _c, status = list(r)
        text += f"#{tid} — @{uname or uid} — {status}\n"
        kb.append([InlineKeyboardButton(f"#{tid} @{uname or uid}", callback_data=f"admin_ticket_{tid}")])
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb))


async def admin_audit_view(update, context):
    if not await _guard(update, 'system'):
        return
    with db_conn() as c:
        rows = c.execute("""SELECT ts, admin_id, action, target, details
                            FROM admin_audit ORDER BY id DESC LIMIT 30""").fetchall()
    text = "📜 **السجل (آخر 30)**\n━━━━━━━━━━━━━━━━━━\n" + (
        "\n".join(f"{str(r[0])[5:16]} | `{r[1]}` | {r[2]} {r[3]} {str(r[4])[:40]}" for r in rows) or "فارغ")
    await _safe_reply(update.effective_message, text)


# --- النظام ---
async def admin_system(update, context):
    if not await _guard(update, 'system'):
        return
    m = SystemSettings.get('maintenance', 0)
    rows = [
        [InlineKeyboardButton(f"🛠 الصيانة: {'✅' if m else '❌'}", callback_data="admin_sys_maint")],
        [InlineKeyboardButton("💾 نسخة احتياطية", callback_data="admin_sys_backup"),
         InlineKeyboardButton("🩺 فحص", callback_data="admin_sys_health")],
        [InlineKeyboardButton("📤 تصدير CSV", callback_data="admin_sys_export"),
         InlineKeyboardButton("📈 تقرير", callback_data="admin_sys_report")],
        [InlineKeyboardButton("🚩 الأعلام", callback_data="admin_sys_flags"),
         InlineKeyboardButton("🧠 الأداء", callback_data="admin_sys_perf")],
        [InlineKeyboardButton("📝 بانتظار الاعتماد", callback_data="admin_sys_pending"),
         InlineKeyboardButton("📊 تقرير القناة", callback_data="admin_sys_chreport")],
        [InlineKeyboardButton("👮 الأدمن", callback_data="admin_sys_admins")]]
    await _safe_reply(update.effective_message, "🛠 **النظام**", reply_markup=InlineKeyboardMarkup(rows))


async def send_backup(bot):
    data = make_backup_zip()
    enc = encrypt_bytes(data)
    if enc is None:
        return False, "لم تُرسل: اضبط BACKUP_PASSPHRASE وثبّت cryptography."
    target = ChannelSettings.get('backup') or ADMIN_ID
    name = f"backup_{datetime.now().strftime('%Y%m%d_%H%M')}.zip.enc"
    try:
        await bot.send_document(chat_id=target, document=io.BytesIO(enc), filename=name,
                                caption="🔐 نسخة مشفّرة\nفك: python bot.py --decrypt FILE out.zip")
        return True, f"أُرسلت إلى {target}"
    except Exception as e:
        return False, f"فشل: {e}"


async def admin_export_signals(message):
    cols, rows = SignalStore.export_rows()
    sio = io.StringIO()
    w = csv.writer(sio)
    w.writerow(cols)
    w.writerows(rows)
    await message.reply_document(document=io.BytesIO(sio.getvalue().encode('utf-8-sig')),
                                 filename="signals.csv", caption=f"📤 {len(rows)} إشارة")


# --- المسابقات (أدمن) ---
async def admin_contests(update, context):
    if not await _guard(update, 'contest'):
        return
    rows = Contests.list_all(20)
    text = "🏆 **المسابقات**\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for r in rows:
        cid, title, status, ends, winner = list(r)
        text += f"#{cid} {title[:40]} — {status}\n"
        kb.append([InlineKeyboardButton(f"#{cid} {title[:30]}", callback_data=f"contest_view_{cid}")])
    kb.append([InlineKeyboardButton("➕ مسابقة جديدة", callback_data="contest_new")])
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb))


# --- التوصيات الآلية (أدمن) ---
async def admin_autosignals(update, context):
    if not await _guard(update, 'system'):
        return
    with db_conn() as c:
        rows = c.execute("""SELECT user_id, enabled, interval_min, candle, min_confidence, last_run
                            FROM auto_signal_prefs WHERE enabled = 1 LIMIT 20""").fetchall()
    text = "🤖 **التوصيات الآلية المفعّلة**\n━━━━━━━━━━━━━━━━━━\n"
    if not rows:
        text += "لا يوجد مستخدمون مفعّلون."
    else:
        for r in rows:
            text += f"`{r[0]}` — كل {r[2]}د | {r[3]} | ثقة {r[4]}% | آخر: {str(r[5])[:16]}\n"
    text += f"\n⚙️ الحالة العامة: {'✅' if int(SystemSettings.get('autosignal_enabled', 1)) else '❌'}"
    await _safe_reply(update.effective_message, text)


# --- طلبات المتجر ---
async def admin_pay_orders(update, context):
    if not await _guard(update, 'stats'):
        return
    orders = Store.pending_orders()
    if not orders:
        await _safe_reply(update.effective_message, "لا توجد طلبات معلّقة.")
        return
    text = "🛒 **طلبات معلّقة**\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for r in orders[:10]:
        oid, uid, plan, st, amount, tx, created = list(r)
        text += f"#{oid} `{uid}` — {plan_name(plan)} {SUBSCRIPTION_TYPES.get(st, {}).get('name', st)} — {amount}$\n"
        kb.append([InlineKeyboardButton(f"#{oid} {amount}$", callback_data=f"order_view_{oid}")])
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb))


# ================================================================
# Callbacks الأدمن
# ================================================================
def _perm_for(d):
    if d.startswith('pub_'):
        return 'approve'
    if d.startswith(('admin_ch_', 'admin_cfg', 'admin_flag')) or d == 'admin_back_settings':
        return 'settings'
    if d.startswith(('admin_user_', 'admin_addsub_', 'admin_plan_', 'admin_apply_',
                     'admin_revokesub_', 'admin_block_', 'admin_msg_', 'admin_points_',
                     'admin_search', 'admin_back_users', 'admin_block_')):
        return 'users'
    if d.startswith(('admin_codes', 'admin_gcount_', 'admin_gplan_', 'admin_gtype_',
                     'admin_gcustom', 'admin_cplan_', 'admin_ctype_', 'admin_list_codes',
                     'admin_disable_code', 'admin_back_codes', 'admin_code_')):
        return 'codes'
    if d.startswith(('admin_ticket_', 'admin_reply_', 'admin_back_tickets')):
        return 'tickets'
    if d.startswith('bc_'):
        return 'broadcast'
    if d.startswith('contest_') or d == 'admin_contest_new':
        return 'contest'
    if d == 'admin_refresh_stats':
        return 'stats'
    if d.startswith('order_'):
        return 'stats'
    return 'system'


async def admin_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    msg = q.message
    if not Admins.is_admin(uid):
        return
    if data == 'admin_back_main':
        await _safe_reply(msg, "🏠", reply_markup=admin_main_keyboard())
        return
    perm = _perm_for(data)
    if not Admins.has_perm(uid, perm):
        await q.answer("⛔ لا صلاحية", show_alert=True)
        return
    ud = context.user_data
    last = lambda: data.split('_')[-1]

    if data == 'admin_refresh_stats':
        await _safe_edit(msg, build_report(), reply_markup=msg.reply_markup)
    elif data == 'admin_back_users':
        await admin_users(update, context)
    elif data == 'admin_back_codes' or data == 'admin_codes':
        await admin_codes_menu(update, context)
    elif data == 'admin_back_settings':
        t, kb = settings_page(0)
        await _safe_reply(msg, t, reply_markup=kb)
    elif data == 'admin_back_tickets':
        await admin_tickets(update, context)
    elif data == 'admin_search':
        ud['awaiting'] = 'search_user'
        await _safe_reply(msg, "🔍 أرسل ID أو يوزرنيم:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_user_'):
        card = render_user_card(int(last()))
        if card:
            await _safe_reply(msg, card[0], reply_markup=card[1])
        else:
            await _safe_reply(msg, "❌ غير موجود.")
    elif data.startswith('admin_addsub_'):
        await _safe_reply(msg, f"➕ اشتراك `{last()}`\nاختر الباقة:",
                          reply_markup=_plan_buttons(f"admin_plan_{last()}_"))
    elif data.startswith('admin_plan_'):
        parts = data.split('_')
        if len(parts) >= 4:
            tuid, plan = parts[2], parts[3]
            await _safe_reply(msg, f"المدة ({plan_name(plan)}):",
                              reply_markup=_type_buttons(f"admin_apply_{tuid}_{plan}_"))
    elif data.startswith('admin_apply_'):
        parts = data.split('_')
        if len(parts) >= 5:
            tuid, plan, stype = int(parts[2]), parts[3], parts[4]
            ok, res = SubscriptionSystem.add_subscription(tuid, stype, added_by=uid, plan=plan)
            if ok:
                end_txt = res['end'][:16] if res['end'] else 'مدى الحياة'
                audit(uid, 'add_sub', tuid, f"{plan}/{stype}")
                await _safe_reply(msg, f"✅ `{tuid}`\n💎 {plan_name(plan)} — {res['name']}\n📅 {end_txt}")
                try:
                    await _send(context.bot, tuid,
                                f"🎉 **اشتراك مفعّل!**\n💎 {plan_name(res['plan'])} — {res['name']}\n📅 {end_txt}",
                                reply_markup=kb_main(tuid, get_lang(tuid)))
                except Exception:
                    pass
            else:
                await _safe_reply(msg, f"❌ {res}")
    elif data.startswith('admin_revokesub_'):
        tuid = int(last())
        SubscriptionSystem.revoke_subscription(tuid)
        audit(uid, 'revoke_sub', tuid)
        await _safe_reply(msg, f"✅ إلغاء `{tuid}`.")
    elif data.startswith('admin_block_'):
        tuid = int(last())
        if tuid == ADMIN_ID:
            await _safe_reply(msg, "⛔ لا يمكن حظر المالك.")
            return
        if SubscriptionSystem.is_blocked(tuid):
            SubscriptionSystem.unblock_user(tuid)
            audit(uid, 'unblock', tuid)
            await _safe_reply(msg, f"✅ فك حظر `{tuid}`.")
        else:
            SubscriptionSystem.block_user(tuid, f"admin {uid}")
            audit(uid, 'block', tuid)
            await _safe_reply(msg, f"✅ حظر `{tuid}`.")
    elif data.startswith('admin_msg_'):
        ud['awaiting'], ud['awaiting_target'] = 'msg_user', int(last())
        await _safe_reply(msg, f"💬 رسالة إلى {last()}:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_points_'):
        ud['awaiting'], ud['awaiting_target'] = 'points', int(last())
        await _safe_reply(msg, "⭐ المقدار (مثال: 50 أو -20):", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_gcount_'):
        await _safe_reply(msg, f"📦 {last()} كود — الباقة:",
                          reply_markup=_plan_buttons(f"admin_gplan_{last()}_"))
    elif data.startswith('admin_gplan_'):
        parts = data.split('_')
        if len(parts) >= 4:
            n, plan = parts[2], parts[3]
            await _safe_reply(msg, "النوع:", reply_markup=_type_buttons(f"admin_gtype_{n}_{plan}_"))
    elif data.startswith('admin_gtype_'):
        parts = data.split('_')
        if len(parts) >= 5:
            await generate_codes(update, context, int(parts[2]), parts[3], parts[4])
    elif data == 'admin_gcustom':
        await _safe_reply(msg, "🎛 كود مخصص — الباقة:", reply_markup=_plan_buttons("admin_cplan_"))
    elif data.startswith('admin_cplan_'):
        await _safe_reply(msg, "النوع:", reply_markup=_type_buttons(f"admin_ctype_{last()}_"))
    elif data.startswith('admin_ctype_'):
        parts = data.split('_')
        if len(parts) >= 4:
            plan, stype = parts[2], parts[3]
            ud['awaiting'], ud['awaiting_target'] = 'gen_custom', f"{plan}:{stype}"
            await _safe_reply(msg, "🎛 أرسل: `count days user_id notes`\nاستخدم `-` للتخطي.",
                              reply_markup=kb_simple('ar', 'cancel'))
    elif data == 'admin_list_codes':
        codes = ActivationCodes.list_codes(limit=20)
        text = "🎫 **متاحة:**\n" + ("\n".join(
            f"`{c[0]}` — {plan_name(c[5])} {SUBSCRIPTION_TYPES.get(c[1], {}).get('name', c[1])}"
            for c in codes) or "لا توجد")
        await _safe_reply(msg, text)
    elif data == 'admin_disable_code':
        ud['awaiting'] = 'disable_code'
        await _safe_reply(msg, "🗑 أرسل الكود:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_cfgpage_'):
        t, kb = settings_page(int(last()))
        if not await _safe_edit(msg, t, reply_markup=kb):
            await _safe_reply(msg, t, reply_markup=kb)
    elif data.startswith('admin_cfg_'):
        key = data[len('admin_cfg_'):]
        if key not in SETTINGS_META:
            return
        typ, label = SETTINGS_META[key][:2]
        if typ == 'bool':
            new = 0 if SystemSettings.get(key) == 1 else 1
            SystemSettings.set(key, new, uid)
            audit(uid, 'setting', key, new)
            t, kb = settings_page(list(SETTINGS_META).index(key) // 8)
            if not await _safe_edit(msg, t, reply_markup=kb):
                await _safe_reply(msg, t, reply_markup=kb)
        else:
            ud['awaiting'], ud['awaiting_target'] = 'setting', key
            rng = f"({SETTINGS_META[key][2]}-{SETTINGS_META[key][3]})" if typ == 'int' else ''
            await _safe_reply(msg, f"✏️ **{label}**\nالحالي: `{SystemSettings.get(key)}` {rng}\nأرسل:",
                              reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_ch_set_'):
        ud['editing_channel'] = data[len('admin_ch_set_'):]
        ud['awaiting'] = 'channel'
        await _safe_reply(msg, f"📢 المعرف الجديد ({ud['editing_channel']}):",
                          reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_ticket_'):
        tid = int(last())
        with db_conn() as c:
            t = c.execute("""SELECT user_id, username, subject, created_at, status, admin_reply
                             FROM support_tickets WHERE id = %s""", (tid,)).fetchone()
        if not t:
            await _safe_reply(msg, "❌ غير موجودة.")
            return
        text = (f"🆘 **تذكرة #{tid}**\n👤 @{t[1] or t[0]} (`{t[0]}`)\n📅 {t[3]} | {t[4]}\n"
                f"━━━━━━━━━━━━━━━━━━\n💬 {t[2]}" + (f"\n✅ ردك: {t[5]}" if t[5] else ''))
        await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("💬 رد", callback_data=f"admin_reply_{tid}")],
            [InlineKeyboardButton("🔙", callback_data="admin_back_tickets")]]))
    elif data.startswith('admin_reply_'):
        ud['awaiting'], ud['awaiting_target'] = 'ticket_reply', int(last())
        await _safe_reply(msg, f"💬 رد على #{last()}:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('bc_aud_'):
        _bc(context)['aud'] = data[len('bc_aud_'):]
        await bc_show(update, context, edit=True)
    elif data.startswith('bc_tpl_'):
        bc = _bc(context)
        tpl = Broadcasts.get_template(data[len('bc_tpl_'):])
        bc['text'], bc['buttons'] = (tpl[2] if tpl else bc['text']), []
        await bc_show(update, context, edit=True)
    elif data == 'bc_write':
        ud['awaiting'] = 'broadcast'
        await _safe_reply(msg, "✍️ أرسل النص (أو صورة). أزرار: [النص|https://رابط]",
                          reply_markup=kb_simple('ar', 'cancel'))
    elif data == 'bc_clear':
        ud.pop('bc', None)
        await bc_show(update, context, edit=True)
    elif data == 'bc_send':
        bc = dict(_bc(context))
        if not (bc['text'] or bc['photo']):
            return
        ud.pop('bc', None)
        t = asyncio.create_task(_bc_run(context.bot, uid, bc))
        _bg_tasks.add(t)
        t.add_done_callback(_bg_tasks.discard)
        await _safe_reply(msg, "🚀 بدأت الإذاعة.")
    elif data == 'bc_sched':
        bc = _bc(context)
        if not (bc['text'] or bc['photo']):
            await _safe_reply(msg, "✍️ اكتب النص أولاً.")
            return
        ud['awaiting'] = 'bc_schedule'
        await _safe_reply(msg, f"⏰ متى؟ ({get_user_timezone(uid)})\n`+30m` / `21:30` / `2026-12-01 18:00`",
                          reply_markup=kb_simple('ar', 'cancel'))
    elif data == 'bc_list':
        await show_bc_list(msg)
    elif data.startswith('bc_cancel_'):
        ok = Broadcasts.cancel(int(last()))
        audit(uid, 'bc_cancel', last())
        await _safe_reply(msg, "✅ أُلغيت." if ok else "❌ غير موجودة.")
    elif data == 'bc_tpls':
        await show_bc_templates(msg)
    elif data.startswith('bc_tedit_'):
        ud['awaiting'], ud['awaiting_target'] = 'tpl_edit', data[len('bc_tedit_'):]
        await _safe_reply(msg, "✏️ النص الجديد:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('bc_tdel_'):
        ok = Broadcasts.delete_template(data[len('bc_tdel_'):])
        await _safe_reply(msg, "✅ حُذف." if ok else "❌ غير موجود.")
    elif data == 'bc_tnew':
        ud['awaiting'] = 'tpl_new'
        await _safe_reply(msg, "➕ `مفتاح | العنوان | النص`", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('pub_'):
        await pub_callback(update, context, data)
    elif data == 'admin_sys_maint':
        new = 0 if SystemSettings.get('maintenance', 0) == 1 else 1
        SystemSettings.set('maintenance', new, uid)
        audit(uid, 'maintenance', new)
        await _safe_reply(msg, f"🛠 {'✅ مفعّلة' if new else '❌ متوقفة'}")
    elif data == 'admin_sys_backup':
        ok, m = await send_backup(context.bot)
        audit(uid, 'backup', '', m)
        await _safe_reply(msg, ("✅ " if ok else "⚠️ ") + m)
    elif data == 'admin_sys_health':
        await _safe_reply(msg, "🩺 فحص...")
        await _safe_reply(msg, "🩺 **الحالة**\n━━━━━━━━━━━━━━━━━━\n" + await system_health())
    elif data == 'admin_sys_export':
        await admin_export_signals(msg)
    elif data == 'admin_sys_report':
        await _safe_reply(msg, build_report())
    elif data == 'admin_sys_perf':
        await _safe_reply(msg, perf_text())
    elif data == 'admin_sys_pending':
        rows = PendingPosts.list_pending()
        if not rows:
            await _safe_reply(msg, "لا يوجد.")
            return
        for r in rows[:5]:
            pid, sid, text, created = list(r)
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"),
                                        InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}")]])
            await _safe_reply(msg, f"📝 #{pid} ({sid}) — {str(created)[:16]}\n\n{text[:900]}",
                              reply_markup=kb)
    elif data == 'admin_sys_chreport':
        rep_txt = build_channel_report(24)
        if not rep_txt:
            await _safe_reply(msg, "لا توجد إشارات منشورة.")
        else:
            await _safe_reply(msg, rep_txt, reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("📢 انشر الآن", callback_data="admin_sys_chpost")]]))
    elif data == 'admin_sys_chpost':
        rep_txt = build_channel_report(24)
        channel = ChannelSettings.get('main')
        if rep_txt and channel:
            for ch in split_text(rep_txt):
                await _send(context.bot, channel, ch)
            audit(uid, 'channel_report', channel)
            await _safe_reply(msg, "✅ نُشر.")
    elif data == 'admin_sys_admins':
        rows = Admins.list()
        text = "👮 **الأدمن**\n" + ("\n".join(f"`{r[0]}` — {r[1]}" for r in rows) or "لا يوجد") + \
               f"\n\nالصلاحيات: {', '.join(ALL_PERMS)}"
        await _safe_reply(msg, text)
    elif data == 'admin_sys_flags':
        await _safe_reply(msg, *_flags_menu())
    elif data.startswith('admin_flag_'):
        await _show_flag_card(msg, data[len('admin_flag_'):])
    elif data.startswith('admin_flagt_'):
        key = data[len('admin_flagt_'):]
        f = Flags.get(key)
        if f:
            Flags.set(key, enabled=not f['enabled'])
            audit(uid, 'flag_toggle', key)
        await _show_flag_card(msg, key)
    elif data.startswith('admin_flagp_'):
        key, plan = data[len('admin_flagp_'):].rsplit('_', 1)
        Flags.toggle_plan(key, plan)
        await _show_flag_card(msg, key)
    elif data.startswith('admin_flagr_'):
        key, n = data[len('admin_flagr_'):].rsplit('_', 1)
        Flags.set(key, rollout=int(n))
        await _show_flag_card(msg, key)
    elif data.startswith('admin_flagu_'):
        ud['awaiting'], ud['awaiting_target'] = 'flag_user', data[len('admin_flagu_'):]
        await _safe_reply(msg, "👤 `user_id allow|deny|clear`", reply_markup=kb_simple('ar', 'cancel'))
    elif data == 'contest_new':
        ud['awaiting'] = 'contest_new'
        await _safe_reply(msg, "🏆 أرسل: `العنوان | الجائزة | المدة_ساعات`\nمثال: `أفضل تحليل | pro:weekly | 10`",
                          reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('contest_view_'):
        cid = int(last())
        c = Contests.get(cid)
        if not c:
            await _safe_reply(msg, "❌ غير موجودة.")
            return
        entries = Contests.entries(cid)
        text = f"🏆 **{c['title']}**\nالحالة: {c['status']}\n💎 {c['prize_value'] or c['prize_text']}\n"
        text += f"⏰ ينتهي: {c['ends_at'][:16]}\n\n**المشاركون:**\n"
        for r in entries[:10]:
            text += f"• {r[2]} — {r[3]}❤️\n"
        await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("🏁 إعلان الفائز", callback_data=f"contest_finish_{cid}")]]))
    elif data.startswith('contest_finish_'):
        cid = int(last())
        entries = Contests.entries(cid)
        if not entries:
            await _safe_reply(msg, "لا يوجد مشاركون.")
            return
        winner = entries[0]
        Contests.finish(cid, winner[1])
        audit(uid, 'contest_finish', cid, f"winner={winner[1]}")
        await _safe_reply(msg, f"🏆 الفائز: {winner[2]} ({winner[3]}❤️)")
        c = Contests.get(cid)
        channel = c['chat_id'] if c else ChannelSettings.get('group')
        if channel:
            try:
                await _send(context.bot, channel,
                            f"🏆 **انتهت المسابقة!**\n\n🎖 الفائز: **{winner[2]}** ({winner[3]}❤️)\n"
                            f"🎁 الجائزة: {c['prize_text'] or c['prize_value']}")
            except Exception as e:
                log.warning("contest announce: %s", e)
    elif data.startswith('order_view_'):
        oid = int(last())
        order = Store.get_order(oid)
        if not order:
            return
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ تم الدفع", callback_data=f"order_paid_{oid}"),
            InlineKeyboardButton("❌ إلغاء", callback_data=f"order_cancel_{oid}")]])
        await _safe_reply(msg,
                          f"🛒 **#{oid}**\n👤 `{order['user_id']}`\n💎 {plan_name(order['plan'])} — "
                          f"{SUBSCRIPTION_TYPES.get(order['sub_type'], {}).get('name', order['sub_type'])}\n"
                          f"💵 {order['amount_usdt']}$\n📍 {order['network']}\n⏰ {order['created_at'][:16]}",
                          reply_markup=kb)
    elif data.startswith('order_paid_'):
        oid = int(last())
        order = Store.get_order(oid)
        if not order:
            return
        res = ActivationCodes.generate_code(order['sub_type'], ADMIN_ID,
                                             plan=order['plan'], source='store', order_id=oid)
        if res:
            Store.mark_paid(oid, code=res['code'])
            await _safe_reply(msg, f"✅ تم. الكود: `{res['code']}`")
            try:
                await _send(context.bot, order['user_id'],
                            f"🎉 **طلبك #{oid} تم!**\n\n🔑 كودك: `{res['code']}`\n"
                            f"💎 {plan_name(order['plan'])} — {SUBSCRIPTION_TYPES.get(order['sub_type'], {}).get('name', '')}\n\n"
                            f"أرسل /activate ثم الكود.")
            except Exception:
                pass
    elif data.startswith('order_cancel_'):
        oid = int(last())
        with db_conn() as c:
            c.execute("UPDATE store_orders SET status = 'cancelled' WHERE id = %s", (oid,))
        await _safe_reply(msg, "❌ أُلغي.")


async def _flags_menu():
    rows = Flags.list()
    text = "🚩 **الأعلام**\n━━━━━━━━━━━━━━━━━━\n" + "\n".join(
        f"{'✅' if f['enabled'] else '❌'} {f['label']} — {f['plans']} — {f['rollout']}%"
        for f in rows) + "\n\nالأدمن يرى كل الميزات. اضغط ميزة."
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"{'✅' if f['enabled'] else '❌'} {f['label']}",
                                                     callback_data=f"admin_flag_{f['key']}")]
                               for f in rows])
    return text, kb


async def _show_flag_card(msg, key):
    f = Flags.get(key)
    if not f:
        await _safe_reply(msg, "❌ غير معروفة.")
        return
    cur = Flags.plans_set(f['plans'])
    text = (f"🚩 **{FLAG_DEFS[key][0]}** (`{key}`)\nالحالة: {'✅' if f['enabled'] else '❌'}\n"
            f"الباقات: `{f['plans'] or '—'}`\nRollout: {f['rollout']}%")
    rows = [[InlineKeyboardButton("❌ إيقاف" if f['enabled'] else "✅ تفعيل",
                                   callback_data=f"admin_flagt_{key}")],
            [InlineKeyboardButton(("✅ " if p in cur else "▫️ ") + p,
                                   callback_data=f"admin_flagp_{key}_{p}") for p in ALL_PLAN_KEYS],
            [InlineKeyboardButton(f"{'●' if f['rollout'] == n else ''}{n}%",
                                   callback_data=f"admin_flagr_{key}_{n}") for n in (0, 25, 50, 100)],
            [InlineKeyboardButton("👤 استثناء", callback_data=f"admin_flagu_{key}")],
            [InlineKeyboardButton("🔙", callback_data="admin_sys_flags")]]
    if not await _safe_edit(msg, text, reply_markup=InlineKeyboardMarkup(rows)):
        await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup(rows))


async def pub_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    try:
        _, act_, pid = data.split('_')
        pid = int(pid)
    except (ValueError, IndexError):
        return
    post = PendingPosts.get(pid)
    if not post:
        await q.answer("غير موجود", show_alert=True)
        return
    if act_ == 'ok':
        if not PendingPosts.decide(pid, uid, 'approved'):
            await q.answer("سبق البتّ أو انتهت المهلة", show_alert=True)
            return
        ok = False
        try:
            ok = await post_to_channel(context.bot, post['signal_id'], post['text'], kind='signal')
        except Exception as e:
            log.warning("approve post failed: %s", e)
        audit(uid, 'approve_post', pid, f"signal {post['signal_id']} ok={ok}")
        await _safe_edit(q.message,
                         f"{'✅ نُشرت' if ok else '⚠️ فشل النشر'} — #{pid} بواسطة {uid}")
    else:
        if PendingPosts.decide(pid, uid, 'rejected'):
            audit(uid, 'reject_post', pid)
            await _safe_edit(q.message, f"❌ رُفضت #{pid}")


# ================================================================
# admin_awaiting_router — نصوص الأدمن المعلّقة
# ================================================================
async def admin_awaiting_router(update, context):
    aw = context.user_data.get('awaiting')
    uid = update.effective_user.id if update.effective_user else 0
    if not aw or not Admins.is_admin(uid):
        return
    msg = update.effective_message
    text = (msg.text or msg.caption or '').strip()
    if is_btn(text, 'cancel'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        await _safe_reply(msg, "تم الإلغاء.", reply_markup=admin_main_keyboard())
        raise ApplicationHandlerStop
    target = context.user_data.get('awaiting_target')

    async def reply(t, **k):
        await _safe_reply(msg, t, reply_markup=admin_main_keyboard(), **k)

    if aw == 'broadcast' and Admins.has_perm(uid, 'broadcast'):
        bc = _bc(context)
        body, btns = parse_buttons(text)
        bc['text'], bc['buttons'] = body or None, btns
        bc['photo'] = msg.photo[-1].file_id if msg.photo else bc['photo']
        context.user_data.pop('awaiting', None)
        await bc_show(update, context)
    elif not msg.text:
        return
    elif aw == 'channel' and Admins.has_perm(uid, 'settings'):
        context.user_data.pop('awaiting', None)
        await admin_ch_receive(update, context, text)
    elif aw == 'ticket_reply' and Admins.has_perm(uid, 'tickets'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        tuid = SupportSystem.add_reply(target, text)
        if tuid:
            try:
                await _send(context.bot, tuid, f"📬 **رد الإدارة** (#{target})\n\n{text}")
                audit(uid, 'ticket_reply', target)
                await reply("✅ تم.")
            except Exception as e:
                await reply(f"⚠️ {e}")
        else:
            await reply("❌ التذكرة غير موجودة.")
    elif aw == 'msg_user' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        try:
            await _send(context.bot, target, f"📩 **رسالة من الإدارة:**\n\n{text}")
            audit(uid, 'msg_user', target)
            await reply("✅ تم.")
        except Exception as e:
            await reply(f"⚠️ {e}")
    elif aw == 'search_user' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        users = SubscriptionSystem.find_users(text)
        if not users:
            await reply("❌ لا نتائج.")
        else:
            t, kb = _users_list(users, f"🔍 «{text}»")
            await _safe_reply(msg, t, reply_markup=kb)
    elif aw == 'points' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        try:
            delta = int(text.replace('+', '').strip())
        except ValueError:
            await reply("❌ رقم صحيح مثل 50 أو -20.")
            return
        ReferralSystem.add_points(target, delta, f"admin {uid}")
        audit(uid, 'points', target, delta)
        await reply(f"✅ الرصيد: {ReferralSystem.get_points(target)}")
        try:
            await _send(context.bot, target,
                        f"⭐ تم تعديل نقاطك {delta:+d}. رصيدك: {ReferralSystem.get_points(target)}")
        except Exception:
            pass
    elif aw == 'setting' and Admins.has_perm(uid, 'settings'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        typ, label, mn, mx, _d = SETTINGS_META[target]
        if typ == 'int':
            try:
                v = int(text)
            except ValueError:
                await reply("❌ رقم صحيح.")
                return
            if not mn <= v <= mx:
                await reply(f"❌ بين {mn} و {mx}.")
                return
        else:
            v = text
        SystemSettings.set(target, v, uid)
        audit(uid, 'setting', target, v)
        await reply(f"✅ {label} = {v}")
    elif aw == 'gen_custom' and Admins.has_perm(uid, 'codes'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        plan, sub_type = target.split(':')
        parts = text.split(None, 3)
        try:
            count = max(1, min(200, int(parts[0])))
            days = int(parts[1]) if len(parts) > 1 and parts[1] not in ('-', '0') else None
            assigned = int(parts[2]) if len(parts) > 2 and parts[2] not in ('-', '0') else None
        except ValueError:
            await reply("❌ `count days user_id notes`")
            return
        notes = parts[3] if len(parts) > 3 else ''
        await generate_codes(update, context, count, plan, sub_type,
                             expires_days=days, assigned_to=assigned, notes=notes)
    elif aw == 'disable_code' and Admins.has_perm(uid, 'codes'):
        context.user_data.pop('awaiting', None)
        ok = ActivationCodes.disable_code(text.upper().strip())
        audit(uid, 'disable_code', text.upper())
        await reply("✅" if ok else "❌ غير موجود.")
    elif aw == 'bc_schedule' and Admins.has_perm(uid, 'broadcast'):
        when = parse_when(text, get_user_timezone(uid))
        if when is None or when <= datetime.now(timezone.utc).replace(tzinfo=None):
            await reply("❌ وقت غير صالح. `+30m` / `21:30` / `2026-12-01 18:00`")
        else:
            bc = _bc(context)
            bid = Broadcasts.schedule(when, bc['aud'], bc['text'], bc['photo'], bc['buttons'], uid)
            audit(uid, 'bc_schedule', bid, when.isoformat())
            context.user_data.pop('awaiting', None)
            context.user_data.pop('bc', None)
            await reply(f"✅ #{bid} على {when.strftime('%Y-%m-%d %H:%M')} UTC")
    elif aw == 'tpl_edit' and Admins.has_perm(uid, 'broadcast'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        ok = Broadcasts.save_template(target, '', text)
        audit(uid, 'tpl_edit', target)
        await reply("✅" if ok else "❌")
    elif aw == 'tpl_new' and Admins.has_perm(uid, 'broadcast'):
        context.user_data.pop('awaiting', None)
        bits = [x.strip() for x in text.split('|', 2)]
        ok = len(bits) == 3 and Broadcasts.save_template(bits[0].lower(), bits[1], bits[2])
        audit(uid, 'tpl_new', bits[0] if bits else '')
        await reply("✅" if ok else "❌ `key | title | text`")
    elif aw == 'flag_user' and Admins.has_perm(uid, 'settings'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        try:
            a_uid, a_state = text.split()
            ok = Flags.set_user(target, int(a_uid), a_state.lower())
        except ValueError:
            ok = False
        audit(uid, 'flag_user', target, text)
        await reply("✅" if ok else "❌ `user_id allow|deny|clear`")
    elif aw == 'contest_new' and Admins.has_perm(uid, 'contest'):
        context.user_data.pop('awaiting', None)
        parts = [x.strip() for x in text.split('|')]
        if len(parts) != 3:
            await reply("❌ `العنوان | الجائزة | الساعات`")
            return
        title, prize, hours = parts[0], parts[1], parts[2]
        try:
            hours = int(hours)
        except ValueError:
            await reply("❌ عدد ساعات صحيح.")
            return
        chat = ChannelSettings.get('group') or ChannelSettings.get('main')
        cid = Contests.create(title, 'subscription', prize, prize, '', hours, chat, uid)
        audit(uid, 'contest_new', cid)
        c = Contests.get(cid)
        await reply(f"✅ مسابقة #{cid} — تنتهي {c['ends_at'][:16]}")
        # نشر للقناة
        if chat:
            try:
                msg_obj = await _send(context.bot, chat,
                                      f"🏆 **مسابقة جديدة!**\n\n"
                                      f"📌 {title}\n🎁 الجائزة: {prize}\n"
                                      f"⏰ المدة: {hours} ساعة\n\n"
                                      f"اضغط الزر للاشتراك!",
                                      reply_markup=InlineKeyboardMarkup([[
                                          InlineKeyboardButton("📝 اشترك الآن", callback_data=f"contest_join_{cid}")]]))
                if msg_obj:
                    Contests.set_message_id(cid, msg_obj.message_id)
            except Exception as e:
                log.warning("contest announce: %s", e)
    else:
        context.user_data.pop('awaiting', None)
        return
    raise ApplicationHandlerStop


# ================================================================
# Jobs
# ================================================================
async def job_expiry(context):
    now = datetime.now()
    msgs = []
    with db_conn(SUB_DB) as c:
        for r in c.execute("""SELECT id, user_id FROM active_subscriptions
                              WHERE is_active=1 AND end_date IS NOT NULL
                              AND end_date < %s AND COALESCE(notified_end,0)=0""",
                           (now.strftime('%Y-%m-%d %H:%M:%S'),)).fetchall():
            c.execute("UPDATE active_subscriptions SET is_active=0, notified_end=1 WHERE id=%s", (r[0],))
            msgs.append((int(r[1]), 'expired', None, None, None))
        for stage, hrs, flags in (('expiry_1d', 24, "notified_1d=1, notified_3d=1"),
                                   ('expiry_3d', 72, "notified_3d=1")):
            col = 'notified_1d' if stage == 'expiry_1d' else 'notified_3d'
            rows = c.execute(f"""SELECT id, user_id, subscription_name, end_date
                                 FROM active_subscriptions WHERE is_active=1
                                 AND end_date IS NOT NULL AND end_date > %s AND end_date <= %s
                                 AND COALESCE({col},0)=0""",
                             (now.strftime('%Y-%m-%d %H:%M:%S'),
                              (now + timedelta(hours=hrs)).strftime('%Y-%m-%d %H:%M:%S'))).fetchall()
            for r in rows:
                sid, uid, name, end = int(r[0]), int(r[1]), r[2], r[3]
                c.execute(f"UPDATE active_subscriptions SET {flags} WHERE id=%s", (sid,))
                try:
                    left = max(1, int((datetime.strptime(end[:19], '%Y-%m-%d %H:%M:%S') - now).total_seconds() / 3600))
                except (ValueError, TypeError):
                    left = hrs
                msgs.append((uid, stage, name, left, end[:16].replace('T', ' ')))
    for uid, key, name, left, end in msgs:
        lang = get_lang(uid)
        try:
            text = tr(key, lang) if key == 'expired' else tr(key, lang, name=name, h=left, end=end)
            await _send(context.bot, uid, text)
        except Exception:
            pass


async def hourly_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        await job_expiry(context)
    except Exception as e:
        log.error("expiry job: %s", e)
    cleanup_old_images()
    rate_limiter.cleanup()
    now = datetime.now(timezone.utc)
    if (now.hour == int(SystemSettings.get('daily_report_hour_utc', 18))
            and BotKV.get('last_report_day') != utc_day()):
        BotKV.set('last_report_day', utc_day())
        await notify_admins(context.bot, "🗓 **التقرير اليومي**\n\n" + build_report(), perm='stats')


async def housekeeping_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        PendingPosts.expire_old()
        await evaluate_pending_signals()
        NewsFeed.cleanup_old(days=1)
    except Exception as e:
        log.error("housekeeping: %s", e)
    now = datetime.now(timezone.utc)
    if (int(SystemSettings.get('channel_daily_report', 1)) == 1
            and now.hour == int(SystemSettings.get('channel_report_hour_utc', 20))
            and BotKV.get('last_ch_report_day') != utc_day()):
        BotKV.set('last_ch_report_day', utc_day())
        rep = build_channel_report(24)
        channel = ChannelSettings.get('main')
        if rep and channel:
            try:
                for ch in split_text(rep):
                    await _send(context.bot, channel, ch)
            except Exception as e:
                log.warning("channel report: %s", e)


async def scheduled_bc_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        await run_scheduled_broadcasts(context.bot)
    except Exception as e:
        log.error("scheduled broadcast: %s", e)


async def daily_backup_job(context: ContextTypes.DEFAULT_TYPE):
    ok, m = await send_backup(context.bot)
    if not ok:
        await notify_admins(context.bot, f"⚠️ **النسخ:** {m}", perm='system')


async def notify_update(application):
    last = BotKV.get('last_version')
    if last == VERSION:
        return
    ids = SubscriptionSystem.audience_ids('all')
    for uid in ids:
        try:
            await _send(application.bot, uid, tr('welcome_updated', get_lang(uid), v=VERSION))
            await asyncio.sleep(0.03)
        except Exception:
            pass
    BotKV.set('last_version', VERSION)
    log.info("✅ version notify sent to %d users", len(ids))


async def session_alert_job(context):
    if not int(SystemSettings.get('session_alerts_channel', 1)):
        return
    channel = ChannelSettings.get('main')
    if not channel:
        return
    now = datetime.now(timezone.utc)
    h = now.hour
    day = utc_day()
    session_key = None
    if h == 7:
        session_key = 'london_open'
        msg = ("🌐 **بدء جلسة لندن**\n\n✅ مناسبة للتداول: سيولة عالية، تقلب مرتفع\n"
               "⚠️ تجنّب أول 15 دقيقة (تذبذب)\n🕐 08:00 UTC\n\nt.me/ObeidaTrading")
    elif h == 13:
        session_key = 'ny_open'
        msg = ("🌐 **بدء جلسة نيويورك**\n\n✅ أفضل جلسة للتداول: سيولة عالية جداً\n"
               "⚠️ انتبه للسحب السريع\n🕐 13:00 UTC\n\nt.me/ObeidaTrading")
    if session_key and not SessionAlerts.already_posted(session_key, day, channel):
        try:
            m = await _send(context.bot, channel, msg, kind='news')
            if m:
                SessionAlerts.mark_posted(session_key, day, channel, m.message_id)
        except Exception as e:
            log.warning("session alert: %s", e)


async def news_job(context):
    group = ChannelSettings.get('news_group') or ChannelSettings.get('group')
    if not group:
        return
    loop = asyncio.get_running_loop()
    events = await loop.run_in_executor(None, fetch_news)
    now = datetime.now(timezone.utc)
    for ev in events or []:
        try:
            if str(ev.get('impact', '')).lower() != 'high':
                continue
            dt = datetime.fromisoformat(str(ev['date']).replace('Z', '+00:00')).astimezone(timezone.utc)
            delta_min = (dt - now).total_seconds() / 60
            if not (-30 <= delta_min <= 60):
                continue
            key = f"{ev.get('country')}:{ev.get('title')}:{ev.get('date')}"
            if NewsFeed.already_posted(key):
                continue
            title = ev.get('title', '')
            cur = ev.get('country', '')
            when = f"بعد {int(delta_min)} دقيقة" if delta_min > 0 else f"قبل {int(-delta_min)} دقيقة"
            text = (f"📰 **خبر مهم للتداول**\n\n"
                    f"🌍 العملة: {cur}\n"
                    f"📌 {title}\n"
                    f"⏰ التوقيت: {when}\n\n"
                    f"⚡ توقع تقلب عالٍ\n"
                    f"📢 t.me/ObeidaTrading")
            try:
                m = await _send(context.bot, group, text, kind='news')
                if m:
                    NewsFeed.mark_posted(key, group, m.message_id, title, cur, ev.get('date'))
            except Exception:
                pass
        except Exception:
            continue


async def autosignal_job(context):
    if not int(SystemSettings.get('autosignal_enabled', 1)):
        return
    if not Flags.get('autosignal'):
        return
    loop = asyncio.get_running_loop()
    for pref_row in AutoSignals.enabled_users():
        uid = int(pref_row[0])
        if not Admins.is_admin(uid):
            continue  # autosignal متاح للأدمن فقط
        pref = {'interval_min': int(pref_row[1] or 15), 'candle': pref_row[2],
                'trade_time': pref_row[3], 'symbols': pref_row[4],
                'min_confidence': int(pref_row[5] or 75),
                'publish_channel': bool(int(pref_row[6] or 0)),
                'publish_group': bool(int(pref_row[7] or 0)),
                'last_run': pref_row[8], 'last_symbol_idx': int(pref_row[9] or 0)}
        if not AutoSignals.should_run(pref):
            continue
        symbols = [s.strip() for s in (pref['symbols'] or '').split(',') if s.strip()]
        if not symbols:
            symbols = [s for lst in CATEGORIES.values() for s in lst]
        idx = pref['last_symbol_idx'] % len(symbols)
        symbol = symbols[idx]
        AutoSignals.update_last(uid, (idx + 1) % len(symbols))
        path = await loop.run_in_executor(None, download_chart, symbol, pref['candle'])
        if not path:
            continue
        try:
            ctx = market_context(await loop.run_in_executor(None, fetch_candles, symbol, pref['candle']))
            if not ctx:
                continue
            # تحليل مبسط بدون تفاعل
            b64 = encode_image(compress_image(path))
            if not b64:
                continue
            session = get_market_session(uid, get_lang(uid))
            prompt = build_prompt(symbol, [pref['candle']], pref['trade_time'], session,
                                  get_lang(uid), 'normal', 1, get_user_timezone(uid),
                                  'rec', market=ctx, symbol_display=asset_name(symbol, get_lang(uid)))
            results = await asyncio.gather(*[_call_model(m, prompt, [b64]) for m in ANALYSIS_MODELS])
            recs = []
            for r in results:
                if r.get('ok'):
                    raw = tidy_model_text(clean_model_text(r['content']))
                    rec = parse_signal(raw)
                    rec.update(model=r['model'], ok=True, raw=raw)
                    recs.append(rec)
            cons = compute_consensus(recs)
            if not cons or cons['tie']:
                continue
            primary = recs[cons['primary']]
            if primary['decision'] not in ('buy', 'sell'):
                continue
            if (primary.get('confidence') or 0) < pref['min_confidence']:
                continue
            if not primary.get('levels_valid'):
                continue
            # إرسال للمستخدم
            header = build_header(get_lang(uid), primary['decision'], symbol, [pref['candle']],
                                  pref['trade_time'], session, get_user_timezone(uid), 'normal', 'rec')
            full = f"{header}\n\n{primary['raw']}\n\n━━━━━━━━━━━━━━━━━━\n⚠️ توصية آلية — ليست نصيحة مالية."
            await _send(context.bot, uid, full, kind='signal')
            # نشر
            sid = SignalStore.add(uid, symbol, [pref['candle']], pref['trade_time'], primary,
                                  f"{cons['agree']}/{cons['total']}", recs, full,
                                  'vip', get_lang(uid), 'rec', source='auto')
            if sid and pref['publish_channel']:
                try:
                    await post_to_channel(context.bot, sid, full, kind='signal')
                except Exception as e:
                    log.warning("auto publish channel: %s", e)
            if sid and pref['publish_group']:
                try:
                    await post_to_group(context.bot, sid, full, kind='signal')
                except Exception as e:
                    log.warning("auto publish group: %s", e)
        except Exception as e:
            log.warning("autosignal %s: %s", symbol, e)
        finally:
            safe_remove(path)


async def contest_finish_job(context):
    loop = asyncio.get_running_loop()
    for row in Contests.due_to_finish():
        cid, chat_id, msg_id, title, prize = list(row)
        entries = Contests.entries(cid)
        if not entries:
            Contests.finish(cid)
            continue
        winner = entries[0]
        Contests.finish(cid, winner[1])
        if chat_id:
            try:
                await _send(context.bot, chat_id,
                            f"🏆 **انتهت المسابقة!**\n\n📌 {title}\n"
                            f"🎖 الفائز: **{winner[2]}** ({winner[3]}❤️)\n"
                            f"🎁 الجائزة: {prize or winner[2]}",
                            kind='contest', ref=cid)
            except Exception as e:
                log.warning("contest finish post: %s", e)


# ================================================================
# المعالجات: /start, /help, /clear, /account, /top, /referral, /promo
# ================================================================
async def cancel_command(update, context):
    context.user_data.pop('awaiting', None)
    context.user_data.pop('awaiting_target', None)
    return await return_to_main(update, context)


async def stop_command(update, context):
    return await return_to_main(update, context)


async def account_command(update, context):
    await show_my_account(update, context)
    return MAIN_MENU


async def top_command(update, context):
    await show_leaderboard(update.effective_message, get_lang(update.effective_user.id), 'points')


async def promo_command(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    if not context.args:
        await _safe_reply(update.effective_message, tr('act_prompt', lang))
        return
    ok, kind, val = Promo.redeem(context.args[0], uid)
    if not ok:
        await _safe_reply(update.effective_message, tr('promo_bad', lang))
        return
    _, _, det = SubscriptionSystem.check_subscription(uid)
    await _safe_reply(update.effective_message, tr(f'promo_{kind}', lang, n=val,
                                                    end=_end_text((det or {}).get('end'), lang)))


# ================================================================
# أوامر الأدمن
# ================================================================
async def reply_command(update, context):
    if not await _guard(update, 'tickets'):
        return
    if len(context.args) < 2 or not context.args[0].isdigit():
        await _safe_reply(update.effective_message, "`/reply <tid> <رد>`")
        return
    tid = int(context.args[0])
    text = " ".join(context.args[1:])
    tuid = SupportSystem.add_reply(tid, text)
    if not tuid:
        await _safe_reply(update.effective_message, "❌ غير موجودة")
        return
    try:
        await _send(context.bot, tuid, f"📬 **رد الإدارة** (#{tid})\n\n{text}")
        audit(update.effective_user.id, 'ticket_reply', tid)
        await _safe_reply(update.effective_message, "✅")
    except Exception as e:
        await _safe_reply(update.effective_message, f"⚠️ {e}")


@admin_cmd('settings')
async def set_conf_command(update, context):
    try:
        v = int(context.args[0])
        assert 0 <= v <= 100
    except Exception:
        await _safe_reply(update.effective_message, "`/set_conf 85`")
        return
    SystemSettings.set('channel_min_confidence', v, update.effective_user.id)
    await _safe_reply(update.effective_message, f"✅ {v}%")


@admin_cmd('users')
async def add_sub_command(update, context):
    try:
        target, stype = int(context.args[0]), context.args[1]
        plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
        assert plan in ('basic', 'pro', 'vip') and stype in SUBSCRIPTION_TYPES
    except Exception:
        await _safe_reply(update.effective_message, "`/add_sub <uid> <type> [plan]`")
        return
    ok, data = SubscriptionSystem.add_subscription(target, stype, update.effective_user.id, plan=plan)
    if ok:
        audit(update.effective_user.id, 'add_sub', target, f"{plan}/{stype}")
        await _safe_reply(update.effective_message,
                          f"✅ {plan_name(plan)} — {data['name']} — {data['end'] or '∞'}")
    else:
        await _safe_reply(update.effective_message, f"❌ {data}")


@admin_cmd('users')
async def extend_command(update, context):
    try:
        target, days = int(context.args[0]), float(context.args[1])
    except Exception:
        await _safe_reply(update.effective_message, "`/extend <uid> <days>`")
        return
    ok, data = SubscriptionSystem.extend_days(target, days, update.effective_user.id)
    audit(update.effective_user.id, 'extend', target, days)
    await _safe_reply(update.effective_message, f"✅ {data['end'] or '∞'}" if ok else f"❌ {data}")


@admin_cmd('codes')
async def gen_code_command(update, context):
    try:
        stype = context.args[0]
        count = max(1, min(200, int(context.args[1]))) if len(context.args) > 1 else 1
        plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
        assert stype in SUBSCRIPTION_TYPES and plan in ('basic', 'pro', 'vip')
    except Exception:
        await _safe_reply(update.effective_message, "`/gen_code <type> [count] [plan]`")
        return
    await generate_codes(update, context, count, plan, stype)


@admin_cmd('codes')
async def del_code_command(update, context):
    if context.args and ActivationCodes.delete_code(context.args[0].upper()):
        audit(update.effective_user.id, 'del_code', context.args[0])
        await _safe_reply(update.effective_message, "✅")
    else:
        await _safe_reply(update.effective_message, "❌")


async def add_admin_command(update, context):
    if update.effective_user.id != ADMIN_ID:
        return
    try:
        target = int(context.args[0])
        perms = context.args[1] if len(context.args) > 1 else 'all'
    except Exception:
        await _safe_reply(update.effective_message, f"`/add_admin <id> <all|perm>`\n{', '.join(ALL_PERMS)}")
        return
    ok = Admins.add(target, perms, update.effective_user.id)
    audit(update.effective_user.id, 'add_admin', target, perms)
    await _safe_reply(update.effective_message, "✅" if ok else "❌")


async def del_admin_command(update, context):
    if update.effective_user.id != ADMIN_ID:
        return
    try:
        ok = Admins.remove(int(context.args[0]))
    except Exception:
        ok = False
    audit(update.effective_user.id, 'del_admin', context.args[0] if context.args else '')
    await _safe_reply(update.effective_message, "✅" if ok else "❌")


@admin_cmd('codes')
async def promo_new_command(update, context):
    try:
        kind, value = context.args[0], int(context.args[1])
        max_uses = int(context.args[2]) if len(context.args) > 2 else 1
        days = int(context.args[3]) if len(context.args) > 3 else None
        code = context.args[4] if len(context.args) > 4 else None
        assert kind in Promo.KINDS
    except Exception:
        await _safe_reply(update.effective_message, "`/promo_new <days|points|percent> <val> [max] [days] [code]`")
        return
    code = Promo.create(kind, value, max_uses, days, code, update.effective_user.id)
    audit(update.effective_user.id, 'promo_new', code, f"{kind}={value}")
    await _safe_reply(update.effective_message, f"🎁 `{code}`" if code else "❌")


@admin_cmd('system')
async def health_command(update, context):
    await _safe_reply(update.effective_message, "🩺 **الحالة**\n━━━━━━━━━━━━━━━━━━\n" + await system_health())


@admin_cmd('system')
async def backup_command(update, context):
    ok, m = await send_backup(context.bot)
    await _safe_reply(update.effective_message, ("✅ " if ok else "⚠️ ") + m)


@admin_cmd('settings')
async def maintenance_command(update, context):
    on = bool(context.args) and context.args[0].lower() in ('on', '1', 'تفعيل')
    SystemSettings.set('maintenance', 1 if on else 0, update.effective_user.id)
    audit(update.effective_user.id, 'maintenance', on)
    await _safe_reply(update.effective_message, f"🛠 {'مفعّلة' if on else 'متوقفة'}")


@admin_cmd('users')
async def find_command(update, context):
    users = SubscriptionSystem.find_users(" ".join(context.args)) if context.args else []
    if not users:
        await _safe_reply(update.effective_message, "❌ `/find <q>`")
        return
    t, kb = _users_list(users, "🔍 النتائج")
    await _safe_reply(update.effective_message, t, reply_markup=kb)


@admin_cmd('stats')
async def report_command(update, context):
    await _safe_reply(update.effective_message, build_report())


@admin_cmd('stats')
async def models_perf_command(update, context):
    await _safe_reply(update.effective_message, perf_text())


@admin_cmd('approve')
async def pending_command(update, context):
    rows = PendingPosts.list_pending()
    if not rows:
        await _safe_reply(update.effective_message, "لا يوجد.")
        return
    for r in rows[:5]:
        pid, sid, text, created = list(r)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"),
                                    InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}")]])
        await _safe_reply(update.effective_message,
                          f"📝 #{pid} ({sid}) — {str(created)[:16]}\n\n{text[:900]}", reply_markup=kb)


# ================================================================
# /help command
# ================================================================
async def help_cmd(update, context):
    await help_command(update, context)
    return HELP_MENU


async def handle_help_menu(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    await help_command(update, context)
    return HELP_MENU


# ================================================================
# معالجات الحالات (STORE_MENU, AUTO_MENU, CATEGORY_SELECTION, ...)
# ================================================================
async def store_menu_msg(update, context):
    msg, text = update.effective_message, (update.effective_message.text or '').strip()
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    return await store_menu(update, context)


async def auto_menu_msg(update, context):
    msg, text = update.effective_message, (update.effective_message.text or '').strip()
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    return await auto_menu(update, context)


async def category_selection_msg(update, context):
    msg, text = update.effective_message, (update.effective_message.text or '').strip()
    if is_btn(text, 'back') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    cat = _resolve_category(text, get_lang(update.effective_user.id))
    if cat:
        kb = [[InlineKeyboardButton(asset_name(a, 'ar'), callback_data=f"rec_{a}")] for a in CATEGORIES[cat]]
        kb.append([InlineKeyboardButton(kl('back', 'ar'), callback_data="rec_back")])
        await _safe_reply(msg, tr('rec_pick', get_lang(update.effective_user.id), cat=category_name(cat)),
                          reply_markup=InlineKeyboardMarkup(kb))
        return CATEGORY_SELECTION
    return await handle_recommendation(update, context)


log.info("✅ Part 4 loaded: all handlers & jobs ready")

# ================================================================
#  Obeida Trading Bot V10.0 — Part 5/5: Build, Flask, Run
# ================================================================


# ================================================================
# Flask — لوحة الويب
# ================================================================
app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=COOKIE_SECURE)


def login_required(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if not session.get('logged_in'):
            return redirect(url_for('login'))
        return f(*a, **kw)
    return wrapper


def _ip():
    return (request.headers.get('X-Forwarded-For', request.remote_addr or '') or '').split(',')[0].strip()


def _csrf_ok():
    tok = session.get('csrf', '')
    return bool(tok) and hmac.compare_digest(tok, request.form.get('csrf', ''))


def tg_send(chat_id, text, html_mode=False, reply_markup=None):
    """يرجع True عند النجاح."""
    try:
        payload = {'chat_id': chat_id, 'text': md_to_html(text) if html_mode else text}
        if html_mode:
            payload['parse_mode'] = 'HTML'
        if reply_markup:
            payload['reply_markup'] = reply_markup
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                          json=payload, timeout=10)
        return r.status_code == 200 and r.json().get('ok')
    except Exception:
        return False


LOGIN_HTML = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Login</title>
<style>body{font-family:sans-serif;background:#1a1a2e;color:#eee;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}
form{background:rgba(255,255,255,.05);padding:40px;border-radius:15px;min-width:320px}h2{color:#e94560;text-align:center}
input{width:100%;padding:12px;margin:10px 0;border-radius:8px;border:1px solid #444;background:#000;color:#fff;box-sizing:border-box}
button{width:100%;padding:12px;background:#e94560;color:#fff;border:0;border-radius:8px;cursor:pointer;font-weight:bold}.error{color:#e94560;text-align:center}</style></head>
<body><form method="POST"><h2>👑 Admin Login</h2>{% if error %}<div class="error">{{ error }}</div>{% endif %}
<input name="username" placeholder="Username" required autocomplete="username"><input type="password" name="password" placeholder="Password" required autocomplete="current-password">
<button>دخول</button></form></body></html>"""

PANEL_HTML = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Obeida Admin</title>
<style>*{box-sizing:border-box}body{font-family:'Segoe UI',Tahoma,sans-serif;background:#16213e;color:#eee;margin:0;padding:16px}
.c{max-width:1150px;margin:auto}.hd{background:linear-gradient(135deg,#0f3460,#e94560);padding:18px;border-radius:14px;text-align:center;margin-bottom:14px}
.nav a{display:inline-block;padding:9px 16px;background:#0f3460;color:#fff;border-radius:8px;text-decoration:none;margin:0 0 8px 6px}.nav a.on{background:#e94560}
.card{background:rgba(255,255,255,.06);border-radius:12px;padding:16px;margin-bottom:14px;border:1px solid rgba(255,255,255,.08)}
.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}.st b{color:#4ecca3;font-size:1.4em;display:block}
table{width:100%;border-collapse:collapse}th,td{padding:8px;text-align:right;border-bottom:1px solid rgba(255,255,255,.08);font-size:.9em}th{color:#e94560}
input,select{padding:8px;border-radius:6px;border:1px solid #444;background:#0b1020;color:#fff}button{padding:8px 14px;border:0;border-radius:6px;background:#e94560;color:#fff;cursor:pointer}
button.g2{background:#0f3460}.msg{background:rgba(78,204,163,.15);border:1px solid #4ecca3;color:#4ecca3;padding:10px;border-radius:8px;margin-bottom:12px}
.err{background:rgba(233,69,96,.15);border-color:#e94560;color:#e94560}form.i{display:inline}code{background:#000;padding:2px 6px;border-radius:4px}.tw{overflow-x:auto}.g2c{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px}textarea{padding:8px;border-radius:6px;border:1px solid #444;background:#0b1020;color:#fff}.fl{padding:10px 0;border-bottom:1px solid rgba(255,255,255,.08)}</style></head><body><div class="c">
<div class="hd"><h1 style="margin:0">👑 Obeida Trading — V{{ v }}</h1></div>
<div class="nav">{% for t,l in tabs %}<a class="{{ 'on' if t==tab else '' }}" href="?tab={{ t }}">{{ l }}</a>{% endfor %}<a href="{{ url_for('logout') }}">خروج</a></div>
{% if message %}<div class="msg">{{ message }}</div>{% endif %}{% if error %}<div class="msg err">{{ error }}</div>{% endif %}
{% if codes_new %}<div class="card"><h3>🎫 الأكواد المولّدة</h3>{% for c in codes_new %}<code>{{ c }}</code><br>{% endfor %}</div>{% endif %}

{% if tab=='dashboard' %}
<div class="g"><div class="card st">المستخدمون<b>{{ stats.total_users }}</b>نشطون {{ stats.active_users }}</div>
<div class="card st">إشارات (كل الوقت)<b>{{ sig.total }}</b>نجاح {{ sig.winrate }}</div>
<div class="card st">إيراد USDT (30يوم)<b>{{ rev30 }}</b></div>
<div class="card st">بانتظار الاعتماد<b>{{ pending|length }}</b></div></div>
<div class="g2c">
<div class="card"><h3>👥 مستخدمون جدد/يوم</h3>{{ ch_users|safe }}</div>
<div class="card"><h3>📈 التحليلات والتوصيات</h3>{{ ch_sig|safe }}</div>
<div class="card"><h3>🎯 رابحة/خاسرة</h3>{{ ch_wl|safe }}</div>
<div class="card"><h3>🟢 نشطون/يوم</h3>{{ ch_act|safe }}</div></div>
{% if pending %}<div class="card"><h3>📝 بانتظار الاعتماد</h3><div class="tw"><table><tr><th>#</th><th>النص</th><th>وقت</th><th></th></tr>
{% for p in pending %}<tr><td>{{ p[0] }}</td><td style="white-space:pre-wrap">{{ p[2][:300] }}</td><td>{{ p[3][:16] }}</td><td>
<form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="pid" value="{{ p[0] }}">
<button name="action" value="pub_ok">✅</button><button class="g2" name="action" value="pub_no">❌</button></form></td></tr>{% endfor %}</table></div></div>{% endif %}
{% elif tab=='users' %}
<div class="g"><div class="card st">المستخدمون<b>{{ stats.total_users }}</b></div><div class="card st">نشطون<b>{{ stats.active_users }}</b></div>
<div class="card st">محظورون<b>{{ stats.blocked_users }}</b></div></div>
<div class="card"><form method="GET"><input type="hidden" name="tab" value="users"><input name="q" value="{{ q }}" placeholder="بحث"><button>🔍</button></form>
<div class="tw"><table><tr><th>ID</th><th>User</th><th>الباقة</th><th>ينتهي</th><th>حالة</th><th>إجراءات</th></tr>
{% for u in users %}<tr><td>{{ u[0] }}</td><td>{{ u[1] or u[2] or '—' }}</td><td>{{ (u[8] or '') ~ ' ' ~ (u[6] or '—') }}</td><td>{{ (u[7] or '')[:16] or ('∞' if u[6] else '—') }}</td><td>{{ '🚫' if u[5] else '✅' }}</td>
<td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="uid" value="{{ u[0] }}">
<select name="plan"><option>basic</option><option selected>pro</option><option>vip</option></select>
<select name="stype">{% for t in types %}<option value="{{ t }}">{{ t }}</option>{% endfor %}</select>
<button name="action" value="add_sub">➕</button><button class="g2" name="action" value="revoke">إلغاء</button>
<button class="g2" name="action" value="{{ 'unblock' if u[5] else 'block' }}">{{ 'فك' if u[5] else 'حظر' }}</button></form></td></tr>{% endfor %}</table></div></div>
<div class="card"><h3>⭐ تعديل نقاط</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input name="uid" placeholder="ID" required><input name="delta" placeholder="+50" required><button name="action" value="points">تطبيق</button></form></div>
{% elif tab=='codes' %}
<div class="card"><h3>➕ توليد أكواد</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<select name="plan"><option>basic</option><option selected>pro</option><option>vip</option></select>
<select name="stype">{% for t in types %}<option value="{{ t }}">{{ t }}</option>{% endfor %}</select>
<input type="number" name="count" value="1" min="1" max="200" style="width:80px"><button name="action" value="gen">توليد</button></form></div>
<div class="card"><h3>📋 المتاحة ({{ codes.available }} / {{ codes.total }})</h3><div class="tw"><table><tr><th>الكود</th><th>الباقة</th><th>النوع</th><th></th></tr>
{% for c in unused %}<tr><td><code>{{ c[0] }}</code></td><td>{{ c[5] }}</td><td>{{ c[1] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="code" value="{{ c[0] }}"><button class="g2" name="action" value="disable_code">تعطيل</button></form></td></tr>{% endfor %}</table></div></div>
{% elif tab=='models' %}
<div class="card"><h3>🧠 أداء النماذج — {{ perf.total }} إشارة</h3></div>
{% for dim,title in [('model','🤖 النماذج'),('asset','💎 الأصول'),('frame','⏱ الفريمات'),('session','🌍 الجلسات'),('mode','🛡 الوضع'),('kind','📊 النوع'),('prompt','🧪 البروميت')] %}
<div class="card"><h3>{{ title }}</h3><div class="tw"><table><tr><th>المفتاح</th><th>n</th><th>✅</th><th>❌</th><th>النسبة</th></tr>
{% for r in perf[dim][:15] %}<tr><td>{{ r[0] }}</td><td>{{ r[1] }}</td><td>{{ r[2] }}</td><td>{{ r[3] }}</td><td>{{ r[4] }}</td></tr>{% endfor %}</table></div></div>{% endfor %}
{% elif tab=='flags' %}
<div class="card"><h3>🚩 الأعلام</h3>
{% for f in flags %}<div class="fl"><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="key" value="{{ f.key }}">
<b>{{ f.label }}</b> <code>{{ f.key }}</code> &nbsp;
<select name="enabled"><option value="1" {{ 'selected' if f.enabled }}>✅</option><option value="0" {{ 'selected' if not f.enabled }}>❌</option></select>
<input name="plans" value="{{ f.plans }}" style="width:170px"><input name="rollout" type="number" min="0" max="100" value="{{ f.rollout }}" style="width:70px">%
<button name="action" value="set_flag">حفظ</button></form></div>{% endfor %}</div>
{% elif tab=='broadcast' %}
<div class="card"><h3>⏰ جدولة إذاعة</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<select name="aud">{% for a,l in auds %}<option value="{{ a }}">{{ l }}</option>{% endfor %}</select>
<input name="when" placeholder="+30m أو 21:30" required style="width:260px"><input name="tz" value="UTC" style="width:140px">
<br><textarea name="text" rows="5" style="width:100%;margin:8px 0" required></textarea>
<button name="action" value="sched_add">جدولة</button></form></div>
<div class="card"><h3>📋 المجدولة</h3><div class="tw"><table><tr><th>#</th><th>UTC</th><th>الفئة</th><th>النص</th><th></th></tr>
{% for b in sched %}<tr><td>{{ b[0] }}</td><td>{{ b[1][:16] }}</td><td>{{ b[2] }}</td><td>{{ (b[3] or '(صورة)')[:120] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="bid" value="{{ b[0] }}"><button class="g2" name="action" value="sched_cancel">إلغاء</button></form></td></tr>{% endfor %}</table></div></div>
{% elif tab=='settings' %}
<div class="card"><h3>⚙️ الإعدادات</h3><div class="tw"><table>{% for k,m in meta %}<tr><td>{{ m[1] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="key" value="{{ k }}">
{% if m[0]=='bool' %}<select name="value"><option value="1" {{ 'selected' if vals[k]==1 }}>✅</option><option value="0" {{ 'selected' if vals[k]==0 }}>❌</option></select>{% else %}<input name="value" value="{{ vals[k] }}" style="width:260px">{% endif %}
<button name="action" value="set_setting">حفظ</button></form></td></tr>{% endfor %}</table></div></div>
{% else %}
<div class="card"><h3>📈 آخر الإشارات</h3><div class="tw"><table><tr><th>#</th><th>User</th><th>الأصل</th><th>قرار</th><th>ثقة</th><th>نتيجة</th><th>وقت</th></tr>
{% for s in signals %}<tr><td>{{ s[0] }}</td><td>{{ s[1] }}</td><td>{{ s[2] }}</td><td>{{ s[3] }}</td><td>{{ s[4] }}</td><td>{{ s[6] or '⏳' }}</td><td>{{ s[7] }}</td></tr>{% endfor %}</table></div></div>
{% endif %}</div></body></html>"""


@app.route('/')
def home():
    return redirect(url_for('panel') if session.get('logged_in') else url_for('login'))


@app.route('/healthz')
def healthz():
    return "OK", 200


@app.route('/admin/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        ip, now = _ip(), time.time()
        fails = [t for t in Cache.get_value(f"loginfail:{ip}", []) if now - t < 600]
        if len(fails) >= 5:
            return render_template_string(LOGIN_HTML, error="محاولات كثيرة. انتظر 10 دقائق."), 429
        u = request.form.get('username', '')
        p = request.form.get('password', '')
        if (hmac.compare_digest(u.encode(), ADMIN_USERNAME.encode())
                and hmac.compare_digest(p.encode(), ADMIN_PASSWORD.encode())):
            session.clear()
            session['logged_in'] = True
            session['csrf'] = secrets.token_hex(16)
            Cache.delete(f"loginfail:{ip}")
            return redirect(url_for('panel'))
        Cache.set(f"loginfail:{ip}", fails + [now], 600)
        return render_template_string(LOGIN_HTML, error="بيانات خاطئة")
    return render_template_string(LOGIN_HTML)


@app.route('/admin/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/admin')
@login_required
def panel():
    tab = request.args.get('tab', 'dashboard')
    q = request.args.get('q', '').strip()
    try:
        users = SubscriptionSystem.find_users(q, 50) if q else SubscriptionSystem.get_all_users(limit=50)
        with db_conn() as c:
            signals = c.execute("""SELECT id, user_id, symbol, decision, confidence, agreement,
                                          COALESCE(auto_result, result), created_at
                                   FROM signals ORDER BY id DESC LIMIT 50""").fetchall()
    except Exception as e:
        log.warning("panel query: %s", e)
        users, signals = [], []
    extra = {'pending': [], 'perf': {'total': 0}, 'flags': [],
             'sched': [], 'codes_new': None,
             'ch_users': '', 'ch_sig': '', 'ch_wl': '', 'ch_act': '', 'rev30': 0}
    try:
        if tab == 'dashboard':
            ts = stats_timeseries(30)
            extra.update(
                ch_users=svg_bars(ts['dates'], ts['new_users']),
                ch_sig=svg_line(ts['dates'], [('تحليلات', ts['analyses'], '#4ecca3'),
                                               ('توصيات', ts['recs'], '#e94560')]),
                ch_wl=svg_line(ts['dates'], [('رابحة', ts['wins'], '#4ecca3'),
                                              ('خاسرة', ts['losses'], '#e94560')]),
                ch_act=svg_bars(ts['dates'], ts['active'], '#3b82f6'),
                pending=PendingPosts.list_pending(),
                rev30=f"{Store.revenue_since(30):.2f}$")
        elif tab == 'models':
            extra['perf'] = model_performance()
        elif tab == 'flags':
            extra['flags'] = Flags.list()
        elif tab == 'broadcast':
            extra.update(sched=Broadcasts.list_pending(), tpls=Broadcasts.templates())
        codes_new = session.pop('codes_new', None)
        extra['codes_new'] = codes_new
    except Exception as e:
        log.warning("panel extra: %s", e)
    try:
        meta_vals = {k: SystemSettings.get(k) for k in SETTINGS_META}
    except Exception:
        meta_vals = {}
    try:
        stats = SubscriptionSystem.get_stats()
    except Exception:
        stats = {'total_users': 0, 'active_users': 0, 'blocked_users': 0}
    try:
        sig_stats = SignalStore.stats()
    except Exception:
        sig_stats = {'total': 0, 'win': 0, 'loss': 0, 'draw': 0, 'winrate': '—'}
    try:
        codes_stats = ActivationCodes.get_stats()
    except Exception:
        codes_stats = {'total': 0, 'used': 0, 'disabled': 0, 'available': 0}
    try:
        unused = ActivationCodes.list_codes(100)
    except Exception:
        unused = []
    return render_template_string(
        PANEL_HTML, v=VERSION, tab=tab, q=q, users=users, signals=signals,
        stats=stats, codes=codes_stats, unused=unused, sig=sig_stats, auds=BC_AUD,
        meta=list(SETTINGS_META.items()), vals=meta_vals, types=list(SUBSCRIPTION_TYPES),
        tabs=[('dashboard', '📊 اللوحة'), ('users', '👥 المستخدمون'),
              ('codes', '🎫 الأكواد'), ('broadcast', '📨 الإذاعة'),
              ('flags', '🚩 الأعلام'), ('models', '🧠 الأداء'),
              ('settings', '⚙️ الإعدادات'), ('signals', '📈 الإشارات')],
        message=request.args.get('message'), error=request.args.get('error'),
        csrf=session.get('csrf', ''), **extra)


@app.route('/admin/api/stats')
@login_required
def api_stats():
    from flask import jsonify
    days = min(90, max(7, int(request.args.get('days', 30))))
    return jsonify(stats_timeseries(days))


@app.route('/admin/action', methods=['POST'])
@login_required
def act():
    if not _csrf_ok():
        abort(403)
    f, a = request.form, request.form.get('action', '')
    tab, msg, err = 'users', None, None
    try:
        if a == 'add_sub':
            ok, res = SubscriptionSystem.add_subscription(int(f['uid']), f['stype'], 0, plan=f['plan'])
            msg = f"تمت إضافة {res['name']}" if ok else None
            err = None if ok else str(res)
            if ok:
                audit(0, 'web_add_sub', f['uid'], f"{f['plan']}/{f['stype']}")
                tg_send(int(f['uid']), f"🎉 تم تفعيل اشتراكك: {plan_name(res['plan'])} — {res['name']}")
        elif a == 'revoke':
            SubscriptionSystem.revoke_subscription(int(f['uid']))
            audit(0, 'web_revoke', f['uid'])
            msg = "تم الإلغاء"
        elif a in ('block', 'unblock'):
            if int(f['uid']) == ADMIN_ID:
                err = "لا يمكن حظر المالك"
            else:
                (SubscriptionSystem.block_user if a == 'block' else SubscriptionSystem.unblock_user)(int(f['uid']))
                audit(0, 'web_' + a, f['uid'])
                msg = "تم"
        elif a == 'points':
            ReferralSystem.add_points(int(f['uid']), int(f['delta'].replace('+', '')), 'web')
            audit(0, 'web_points', f['uid'], f['delta'])
            msg = "تم"
        elif a == 'gen':
            tab = 'codes'
            n = max(1, min(200, int(f.get('count') or 1)))
            res = [ActivationCodes.generate_code(f['stype'], ADMIN_ID, plan=f['plan'])
                   for _ in range(n)]
            session['codes_new'] = [r['code'] for r in res if r][:200]
            audit(0, 'web_gen', f"{n}x{f['plan']}/{f['stype']}")
            msg = f"تم توليد {len(session['codes_new'])} كود"
        elif a == 'disable_code':
            tab = 'codes'
            ActivationCodes.disable_code(f['code'])
            audit(0, 'web_disable_code', f['code'])
            msg = "تم التعطيل"
        elif a == 'set_setting':
            tab = 'settings'
            key = f['key']
            typ, label, mn, mx, _d = SETTINGS_META[key]
            val = f['value'].strip()
            if typ != 'text':
                val = int(val)
                if not mn <= val <= mx:
                    raise ValueError(f"بين {mn}-{mx}")
            SystemSettings.set(key, val, 0)
            audit(0, 'web_setting', key, val)
            msg = "تم"
        elif a == 'set_flag':
            tab = 'flags'
            plans = f.get('plans', 'all').strip().lower() or 'all'
            if plans != 'all':
                plans = ','.join(p for p in plans.split(',') if p in ALL_PLAN_KEYS)
            Flags.set(f['key'], enabled=f.get('enabled') == '1', plans=plans,
                      rollout=int(f.get('rollout') or 100))
            audit(0, 'web_flag', f['key'])
            msg = "تم"
        elif a == 'flag_user':
            tab = 'flags'
            ok = Flags.set_user(f['key'], int(f['uid']), f['state'])
            msg, err = ("تم", None) if ok else (None, "فشل")
        elif a == 'sched_add':
            tab = 'broadcast'
            when = parse_when(f['when'], f.get('tz') or 'UTC')
            body, btns = parse_buttons(f['text'])
            if when is None or when <= datetime.now(timezone.utc).replace(tzinfo=None) or not body:
                err = "وقت غير صالح أو في الماضي"
            else:
                bid = Broadcasts.schedule(when, f['aud'], body, None, btns, ADMIN_ID)
                audit(0, 'web_bc_schedule', bid, when.isoformat())
                msg = f"#{bid} على {when.strftime('%Y-%m-%d %H:%M')} UTC"
        elif a == 'sched_cancel':
            tab = 'broadcast'
            msg = "أُلغيت" if Broadcasts.cancel(int(f['bid'])) else None
            err = None if msg else "غير موجودة"
        elif a in ('pub_ok', 'pub_no'):
            tab = 'dashboard'
            pid = int(f['pid'])
            if a == 'pub_ok':
                post = PendingPosts.get(pid)
                channel = ChannelSettings.get('main')
                if post and channel and PendingPosts.decide(pid, 0, 'approved'):
                    ok = all(tg_send(channel, part, html_mode=True)
                             for part in split_text(post['text']))
                    if ok:
                        SignalStore.mark_posted(post['signal_id'])
                        audit(0, 'web_approve_post', pid)
                        msg = "تم النشر"
                    else:
                        err = "فشل الإرسال (تحقق من القناة)"
                else:
                    err = "سبق البتّ أو انتهت المهلة"
            else:
                PendingPosts.decide(pid, 0, 'rejected')
                msg = "رُفضت"
    except (KeyError, ValueError, TypeError) as e:
        err = f"خطأ في المدخلات: {e}"
    except Exception as e:
        err = f"خطأ: {str(e)[:200]}"
    return redirect(url_for('panel', tab=tab, message=msg, error=err))


# ================================================================
# Job Queue setup
# ================================================================
async def post_init(application: Application):
    try:
        await notify_update(application)
    except Exception as e:
        log.warning("notify_update: %s", e)
    jq = application.job_queue
    if jq:
        jq.run_daily(daily_backup_job,
                     time=datetime.strptime("03:00", "%H:%M").time().replace(tzinfo=timezone.utc))
        jq.run_repeating(hourly_job, interval=3600, first=90)
        jq.run_repeating(housekeeping_job, interval=600, first=120)
        jq.run_repeating(scheduled_bc_job, interval=60, first=30)
        jq.run_repeating(session_alert_job, interval=1800, first=60)
        jq.run_repeating(news_job, interval=600, first=180)
        jq.run_repeating(autosignal_job, interval=120, first=240)
        jq.run_repeating(contest_finish_job, interval=300, first=300)
        log.info("✅ JobQueue ready")
    else:
        log.warning("JobQueue غير متاح — ثبّت python-telegram-bot[job-queue]")


# ================================================================
# main_callback — موجّه callbacks موحّد
# ================================================================
async def main_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ''
    if not data.startswith('res_'):
        try:
            await q.answer()
        except Exception:
            pass
    try:
        if await user_callback(update, context, data):
            return
    except Exception as e:
        log.error("user_callback: %s", e)
        return
    if data.startswith(('admin_', 'bc_', 'pub_', 'contest_', 'order_')):
        try:
            await admin_callback(update, context, data)
        except Exception as e:
            log.error("admin_callback: %s", e)


# ================================================================
# on_error
# ================================================================
async def on_error(update, context):
    err = context.error
    if isinstance(err, (NetworkError, TimedOut)):
        log.warning("network: %s", err)
        return
    log.error("Unhandled: %s", err, exc_info=err)
    now = time.time()
    _error_times.append(now)
    del _error_times[:-200]
    uid = update.effective_user.id if isinstance(update, Update) and update.effective_user else 0
    log_change('error', uid, repr(err)[:300])
    if (len([t for t in _error_times if now - t < 600]) >= 5
            and now - _provider_alerts.get('errors', 0) > 1800):
        _provider_alerts['errors'] = now
        await notify_admins(context.bot, f"🚨 **أخطاء متكررة**\n`{repr(err)[:200]}`", perm='system')


# ================================================================
# build_application
# ================================================================
def build_application():
    # قيم قابلة للتعديل من Environment
    concurrent = int(os.environ.get('CONCURRENT_UPDATES', '512'))
    pool_size = int(os.environ.get('PTB_POOL_SIZE', '256'))

    application = (
        Application.builder()
        .token(TOKEN)
        .concurrent_updates(concurrent)
        .connection_pool_size(pool_size)
        .pool_timeout(60)
        .read_timeout(60)
        .write_timeout(60)
        .post_init(post_init)
        .build()
    )
    log.info("🚀 PTB: concurrent=%d pool=%d", concurrent, pool_size)
    text = filters.TEXT & ~filters.COMMAND
    imgs = filters.PHOTO | filters.Document.IMAGE

    conv = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CommandHandler("activate", activate_command),
            CommandHandler("help", help_cmd),
            CommandHandler("account", account_command),
            CommandHandler("top", top_command),
            CommandHandler("referral", referral_command),
            CommandHandler("clear", clear_command),
            CommandHandler("admin", start_admin),
            MessageHandler(imgs, handle_image_analysis),
            MessageHandler(text, handle_main_menu),
        ],
        states={
            MAIN_MENU: [MessageHandler(imgs, handle_image_analysis),
                        MessageHandler(text, handle_main_menu)],
            SETTINGS_HUB: [MessageHandler(text, handle_settings_hub)],
            SETTINGS_CANDLE: [MessageHandler(text, handle_settings_candle)],
            SETTINGS_TIME: [MessageHandler(text, handle_settings_time)],
            SETTINGS_MODE: [MessageHandler(text, handle_settings_mode)],
            SETTINGS_TZ: [MessageHandler(text, handle_settings_tz)],
            SETTINGS_LANG: [MessageHandler(text, handle_settings_lang)],
            SETTINGS_CALC: [MessageHandler(text, handle_settings_calc)],
            ANALYZE_CAT: [MessageHandler(text, handle_analyze_cat)],
            ANALYZE_ASSET: [MessageHandler(text, handle_analyze_asset)],
            ANALYZE_MODE: [MessageHandler(imgs, handle_image_analysis),
                           MessageHandler(text, handle_analyze_mode)],
            CHAT_MODE: [MessageHandler(text, handle_chat_message)],
            RECOMMENDATION_MODE: [MessageHandler(text, handle_recommendation)],
            CATEGORY_SELECTION: [MessageHandler(text, category_selection_msg)],
            SUPPORT_MODE: [MessageHandler(text, handle_support)],
            ACTIVATE_CODE_MODE: [MessageHandler(text, handle_activate_code)],
            CALC_CAPITAL: [MessageHandler(text, calc_capital)],
            CALC_RISK: [MessageHandler(text, calc_risk)],
            CALC_ENTRY: [MessageHandler(text, calc_entry)],
            CALC_SL: [MessageHandler(text, calc_sl)],
            STORE_MENU: [MessageHandler(text, store_menu_msg)],
            AUTO_MENU: [MessageHandler(text, auto_menu_msg)],
            HELP_MENU: [MessageHandler(text, handle_help_menu)],
            ADMIN_MAIN: [MessageHandler(text, handle_admin_main)],
        },
        fallbacks=[
            CommandHandler("start", start),
            CommandHandler("cancel", cancel_command),
            CommandHandler("stop", stop_command),
            CommandHandler("activate", activate_command),
        ],
    )

    application.add_handler(TypeHandler(Update, gate), group=-2)
    application.add_handler(MessageHandler((filters.TEXT | filters.PHOTO) & ~filters.COMMAND,
                                           admin_awaiting_router), group=-1)
    application.add_handler(conv)
    application.add_handler(CallbackQueryHandler(main_callback))

    cmds = [
        ("admin", start_admin), ("reply", reply_command),
        ("set_conf", set_conf_command), ("add_sub", add_sub_command),
        ("extend", extend_command), ("gen_code", gen_code_command),
        ("del_code", del_code_command), ("add_admin", add_admin_command),
        ("del_admin", del_admin_command), ("promo_new", promo_new_command),
        ("flag", None), ("models_perf", models_perf_command),
        ("pending", pending_command), ("health", health_command),
        ("backup", backup_command), ("maintenance", maintenance_command),
        ("find", find_command), ("report", report_command),
        ("account", account_command), ("referral", referral_command),
        ("promo", promo_command), ("top", top_command),
        ("help", help_cmd), ("clear", clear_command),
    ]
    for name, fn in cmds:
        if fn is None:
            continue
        application.add_handler(CommandHandler(name, fn))

    application.add_error_handler(on_error)
    return application


# ================================================================
# Flask runner + keep-alive
# ================================================================
def run_flask():
    port = int(os.environ.get('PORT', 5000))
    log.info("🌐 Flask على المنفذ %s", port)
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False, threaded=True)


def keep_alive():
    """ينبض على /healthz ليبقى Render مستيقظاً."""
    if not RENDER_EXTERNAL_URL:
        return
    url = RENDER_EXTERNAL_URL.rstrip('/') + '/healthz'
    log.info("💓 keep-alive → %s", url)
    while True:
        try:
            requests.get(url, timeout=10)
        except Exception:
            pass
        time.sleep(600)


# ================================================================
# CLI: --decrypt
# ================================================================
def _cli_decrypt(argv):
    if len(argv) >= 4 and argv[1] == '--decrypt':
        pw = os.environ.get('BACKUP_PASSPHRASE') or input("Passphrase: ")
        with open(argv[2], 'rb') as f:
            data = decrypt_bytes(f.read(), pw)
        with open(argv[3], 'wb') as f:
            f.write(data)
        print("✅ تم فك التشفير →", argv[3])
        return True
    return False


# ================================================================
# main
# ================================================================
def main():
    if _cli_decrypt(sys.argv):
        return
    init_all_dbs()
    application = build_application()
    threading.Thread(target=run_flask, daemon=True).start()
    threading.Thread(target=keep_alive, daemon=True).start()
    log.info("🚀 Bot V%s starting", VERSION)
    application.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()
