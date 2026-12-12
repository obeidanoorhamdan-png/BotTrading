# -*- coding: utf-8 -*-
"""
Obeida Trading Bot V10 — Supabase edition
تشغيل:  python obeida_bot.py
المتغيرات (Render ▸ Environment):
  TOKEN, API_KEY (أو MISTRAL_KEY), DATABASE_URL (Supabase Pooler), ADMIN_ID, ADMIN_PASSWORD,
  TWELVEDATA_KEY (اختياري), FLASK_SECRET_KEY (اختياري), BACKUP_PASSPHRASE (اختياري)
ملاحظة أمان: لا تضع مفاتيح/كلمات سر داخل الكود أبداً؛ فقط في Environment.
"""
import asyncio
import base64
import csv
import hashlib
import hmac
import html
import io
import json
import logging
import functools
import os
import queue
import re
import secrets
import shutil
import sqlite3
import string
import sys
import threading
import time
import traceback
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

import pytz
import requests
from PIL import Image, ImageDraw, ImageFont
from flask import Flask, abort, jsonify, redirect, render_template_string, request, session, url_for
from telegram import (
    InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
    ReplyKeyboardMarkup, Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut
from telegram.ext import (
    Application, ApplicationHandlerStop, BaseUpdateProcessor, CallbackQueryHandler, CommandHandler,
    ContextTypes, ConversationHandler, MessageHandler, TypeHandler, filters,
)

from supabase_layer import USE_PG, pg_conn, check_schema, pg_ping

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
log = logging.getLogger("obeida")
logging.getLogger("httpx").setLevel(logging.WARNING)

VERSION = "10.0"
PROMPT_VERSION = "v" + VERSION
START_TIME = time.time()


# ============================================
# الإعدادات
# ============================================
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

DB_NAME = os.environ.get('DB_NAME', "abood-gpt.db")
SUB_DB = os.environ.get('SUBSCRIPTION_DB_NAME', "subscription_system.db")
IMAGE_CACHE_DIR = os.environ.get('IMAGE_CACHE_DIR', "image_cache")
BACKUP_DIR = os.environ.get('BACKUP_DIR', "backups")
MAX_IMAGE_SIZE = (1600, 1600)
IMAGE_QUALITY = 90

ADMIN_ID = int(os.environ.get('ADMIN_ID', '6207431030'))
ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'admin')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD')
if not ADMIN_PASSWORD:
    ADMIN_PASSWORD = secrets.token_urlsafe(12)
    print(f"⚠️ ADMIN_PASSWORD غير مضبوط. كلمة مرور مؤقتة للوحة الويب: {ADMIN_PASSWORD}")
SECRET_KEY = os.environ.get('FLASK_SECRET_KEY') or hashlib.sha256(("flask|" + TOKEN).encode()).hexdigest()

# قناتك ومجموعة الأخبار
DEFAULT_CHANNELS = {'main': '@ObeidaTrading', 'support': '@Sz2zv', 'group': '@engtopwin1', 'backup': ''}
BRAND_CHANNEL = 't.me/ObeidaTrading'

CANDLE_SPEEDS = ["S5", "S10", "S15", "S30", "M1", "M2", "M3", "M5", "M10", "M15", "M30", "H1", "H4", "D1", "W1"]
TRADE_TIMES = ["قصير (1m-15m)", "متوسط (4h-Daily)", "طويل (Weekly-Monthly)"]
DURATION_LABELS = {
    TRADE_TIMES[0]: ("صفقة قصيرة المدى (1-15 دقيقة)", "Short-term (1-15 min)"),
    TRADE_TIMES[1]: ("صفقة متوسطة المدى (4 ساعات - يومي)", "Mid-term (4h - Daily)"),
    TRADE_TIMES[2]: ("صفقة طويلة المدى (أسبوعي - شهري)", "Long-term (Weekly - Monthly)"),
}
FRAME_RANK = {f: i for i, f in enumerate(CANDLE_SPEEDS)}
MTF_SETS = {0: ['M5', 'M15', 'H1'], 1: ['H1', 'H4', 'D1'], 2: ['D1', 'W1']}

for _d in (IMAGE_CACHE_DIR, BACKUP_DIR):
    os.makedirs(_d, exist_ok=True)

(
    MAIN_MENU, SETTINGS_HUB, SETTINGS_CANDLE, SETTINGS_TIME, SETTINGS_MODE, SETTINGS_TZ, SETTINGS_LANG,
    CHAT_MODE, ANALYZE_CAT, ANALYZE_ASSET, ANALYZE_MODE, RECOMMENDATION_MODE, CATEGORY_SELECTION,
    SUPPORT_MODE, ACTIVATE_CODE_MODE, CALC_CAPITAL, CALC_RISK, CALC_ENTRY, CALC_SL, ADMIN_MAIN,
) = range(20)

# ============================================
# الباقات وأنواع الاشتراك
# ============================================
DEFAULT_PLAN = 'pro'
PLANS = {
    'basic': {'ar': 'Basic 🥉', 'en': 'Basic 🥉', 'draw': False},
    'pro': {'ar': 'Pro 🥈', 'en': 'Pro 🥈', 'draw': True},
    'vip': {'ar': 'VIP 🥇', 'en': 'VIP 🥇', 'draw': True},
    'trial': {'ar': 'تجريبي 🎁', 'en': 'Trial 🎁', 'draw': False},
}
PURCHASABLE_PLANS = ('basic', 'pro', 'vip')
CODE_PLANS = ('basic', 'pro', 'vip', 'trial')


def plan_name(plan, lang='ar'):
    return PLANS.get(plan or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])['en' if lang == 'en' else 'ar']


SUBSCRIPTION_TYPES = {
    'trial3h': {'name': 'تجريبي 3 ساعات', 'duration': 3 * 3600},
    'hourly': {'name': 'ساعة', 'duration': 3600},
    'daily': {'name': 'يوم', 'duration': 86400},
    'weekly': {'name': 'أسبوع', 'duration': 604800},
    'biweekly': {'name': 'أسبوعان', 'duration': 1209600},
    'monthly': {'name': 'شهر', 'duration': 2592000},
    'yearly': {'name': 'سنة', 'duration': 31536000},
    'lifetime': {'name': 'مدى الحياة', 'duration': -1},
}
SUB_BUTTONS = [('trial3h', '🎁 تجريبي 3 ساعات'), ('daily', '📅 يوم'), ('weekly', '📆 أسبوع'),
               ('biweekly', '🗓 أسبوعان'), ('monthly', '🗓️ شهر')]
TYPE_LABEL = {'trial3h': ('تجريبي 3 ساعات', 'Trial 3h'), 'daily': ('يوم', '1 Day'), 'weekly': ('أسبوع', '1 Week'),
              'biweekly': ('أسبوعان', '2 Weeks'), 'monthly': ('شهر', '1 Month')}
STORE_TYPES = ['daily', 'weekly', 'biweekly', 'monthly']

# مكافآت الإحالة المتدرجة: (عدد الإحالات, النوع, القيمة)
REFERRAL_TIERS = [(5, 'points', 5), (10, 'days', 1), (25, 'days', 7), (50, 'days', 30)]

# ============================================
# الإعدادات الافتراضية (تُعدَّل من تيليجرام/اللوحة وتُحفظ في Supabase)
# type, label, min, max, default
# ============================================
SETTINGS_META = {
    'trial_analyses': ('int', '🎁 تحليلات مجانية لكل مستخدم (0=مغلق)', 0, 50, 0),
    'limit_free_chat': ('int', '💬 دردشات مجانية/يوم (0=مغلق)', 0, 1000, 0),
    'analysis_requires_subscription': ('bool', '🔒 التحليل يتطلب اشتراكاً', 0, 1, 1),
    'trial_points_cost': ('int', '🎁 سعر كود التجربة بالنقاط', 1, 100000, 5),
    'referral_points': ('int', '👥 نقاط الإحالة', 0, 1000, 1),
    'channel_auto_post': ('bool', '📢 النشر التلقائي بالقناة', 0, 1, 1),
    'channel_min_confidence': ('int', '📊 حد الثقة للنشر %', 0, 100, 85),
    'channel_approval': ('bool', '📝 اعتماد الأدمن قبل النشر بالقناة', 0, 1, 1),
    'approval_ttl_min': ('int', '⏳ مهلة الاعتماد (دقيقة)', 1, 240, 15),
    'channel_daily_report': ('bool', '📊 تقرير النتائج اليومي بالقناة', 0, 1, 1),
    'channel_report_hour_utc': ('int', '🕗 ساعة تقرير القناة (UTC)', 0, 23, 20),
    'support_enabled': ('bool', '🆘 الدعم الفني', 0, 1, 1),
    'maintenance': ('bool', '🛠 وضع الصيانة', 0, 1, 0),
    'maintenance_message': ('text', '📝 رسالة الصيانة', 0, 0, '🛠 البوت تحت الصيانة حالياً، نعود قريباً.'),
    'rate_limit_per_minute': ('int', '⏱ حد الطلبات/دقيقة', 1, 300, 30),
    'analysis_points': ('int', '⭐ نقاط لكل تحليل', 0, 100, 1),
    'chat_points': ('int', '⭐ نقاط لكل دردشة', 0, 100, 0),
    'news_warning_minutes': ('int', '📰 نافذة تحذير الأخبار (دقيقة)', 5, 240, 45),
    'daily_report_hour_utc': ('int', '🕘 ساعة التقرير اليومي (UTC)', 0, 23, 18),
    'limit_basic_analyses': ('int', '🥉 تحليلات Basic/يوم (-1 بلا حد)', -1, 10000, 5),
    'limit_pro_analyses': ('int', '🥈 تحليلات Pro/يوم', -1, 10000, 20),
    'limit_vip_analyses': ('int', '🥇 تحليلات VIP/يوم', -1, 10000, 100),
    'limit_trial_analyses': ('int', '🎁 تحليلات التجريبي/يوم', -1, 10000, 3),
    'limit_basic_chat': ('int', '🥉 دردشات Basic/يوم', -1, 10000, 10),
    'limit_pro_chat': ('int', '🥈 دردشات Pro/يوم', -1, 10000, 50),
    'limit_vip_chat': ('int', '🥇 دردشات VIP/يوم', -1, 10000, -1),
    'limit_trial_chat': ('int', '🎁 دردشات التجريبي/يوم', -1, 10000, 5),
    'limit_basic_recs': ('int', '🥉 توصيات Basic/يوم', -1, 10000, 10),
    'limit_pro_recs': ('int', '🥈 توصيات Pro/يوم', -1, 10000, 40),
    'limit_vip_recs': ('int', '🥇 توصيات VIP/يوم', -1, 10000, 200),
    'limit_trial_recs': ('int', '🎁 توصيات التجريبي/يوم', -1, 10000, 3),
    'no_trade_filter': ('int', '🚫 فلتر عدم التداول (0=إيقاف 1=تحذير 2=منع)', 0, 2, 2),
    'dead_market_ratio_pct': ('int', '😴 حد «السوق الميت» %', 10, 100, 50),
    # التوصية الآلية
    'auto_signals_enabled': ('bool', '🤖 التوصية الآلية للمستخدمين', 0, 1, 1),
    'auto_min_interval_min': ('int', '🤖 أقل مدة بين بحث وآخر (دقيقة)', 5, 1440, 10),
    'auto_max_signals_day': ('int', '🤖 أقصى إشارات آلية/مستخدم/يوم', 1, 500, 20),
    # الأخبار والجلسات (المجموعة/القناة)
    'news_group_enabled': ('bool', '📰 نشر الأخبار بالمجموعة', 0, 1, 1),
    'news_post_ahead_min': ('int', '📰 النشر قبل الخبر بـ (دقيقة)', 5, 720, 60),
    'news_keep_hours': ('int', '🧹 حذف الأخبار الأقدم من (ساعة)', 1, 168, 24),
    'session_alerts_enabled': ('bool', '🕐 تنبيه الجلسات بالقناة', 0, 1, 1),
    'signals_to_group': ('bool', '👥 نشر التوصيات بالمجموعة أيضاً', 0, 1, 0),
    # المسابقات
    'contest_default_hours': ('int', '🏆 مدة المسابقة الافتراضية (ساعة)', 1, 720, 10),
    # الإشعار عند التحديث
    'restart_broadcast': ('bool', '📣 إرسال /start للجميع عند التحديث', 0, 1, 1),
    # المتجر (دفع عبر الأدمن)
    'store_enabled': ('bool', '🛒 المتجر مفعّل', 0, 1, 1),
    'usdt_trc20_address': ('text', '💳 عنوان USDT (TRC20)', 0, 0, ''),
    'usdt_bep20_address': ('text', '💳 عنوان USDT (BEP20)', 0, 0, ''),
    # أسعار للتقارير (USDT)
    'price_trial3h': ('int', '💵 سعر تجريبي', 0, 100000, 0),
    'price_hourly': ('int', '💵 سعر ساعة', 0, 100000, 1),
    'price_daily': ('int', '💵 سعر يوم', 0, 100000, 3),
    'price_weekly': ('int', '💵 سعر أسبوع', 0, 100000, 10),
    'price_biweekly': ('int', '💵 سعر أسبوعين', 0, 100000, 18),
    'price_monthly': ('int', '💵 سعر شهر', 0, 100000, 30),
    'price_yearly': ('int', '💵 سعر سنة', 0, 100000, 300),
    'price_lifetime': ('int', '💵 سعر مدى الحياة', 0, 1000000, 500),
}
DEFAULT_SETTINGS = {k: v[4] for k, v in SETTINGS_META.items()}

# ============================================
# الأصول (المفاتيح الداخلية ثابتة + أسماء العرض عربية/إنجليزية حسب المنصة)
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
    "سلع وطاقة 🕯️": ["Gold (OTC)", "Silver (OTC)", "UKOIL (OTC)", "USOIL (OTC)", "Natural Gas (OTC)"],
    "أسهم الشركات 🍎": [
        "Apple (OTC)", "Amazon (OTC)", "Google (OTC)", "Facebook (OTC)",
        "Microsoft (OTC)", "Tesla (OTC)", "Netflix (OTC)", "Intel (OTC)",
    ],
}
ASSET_NAMES = {
    "EUR/USD (OTC)": ("EUR/USD", "EUR/USD"), "GBP/USD (OTC)": ("GBP/USD", "GBP/USD"), "USD/JPY (OTC)": ("USD/JPY", "USD/JPY"),
    "USD/CHF (OTC)": ("USD/CHF", "USD/CHF"), "AUD/USD (OTC)": ("AUD/USD", "AUD/USD"), "USD/CAD (OTC)": ("USD/CAD", "USD/CAD"),
    "NZD/USD (OTC)": ("NZD/USD", "NZD/USD"), "EUR/GBP (OTC)": ("EUR/GBP", "EUR/GBP"), "EUR/JPY (OTC)": ("EUR/JPY", "EUR/JPY"),
    "GBP/JPY (OTC)": ("GBP/JPY", "GBP/JPY"), "EUR/CHF (OTC)": ("EUR/CHF", "EUR/CHF"), "AUD/JPY (OTC)": ("AUD/JPY", "AUD/JPY"),
    "S&P 500 (OTC)": ("إس آند بي 500", "S&P 500"), "Dow Jones (OTC)": ("داو جونز", "Dow Jones"),
    "Nasdaq 100 (OTC)": ("ناسداك 100", "Nasdaq 100"), "DAX 40 (OTC)": ("داكس 40", "DAX 40"),
    "CAC 40 (OTC)": ("كاك 40", "CAC 40"), "FTSE 100 (OTC)": ("فوتسي 100", "FTSE 100"),
    "Gold (OTC)": ("ذهب", "Gold"), "Silver (OTC)": ("فضة", "Silver"), "UKOIL (OTC)": ("نفط برنت", "Brent Oil"),
    "USOIL (OTC)": ("نفط خام", "Crude Oil"), "Natural Gas (OTC)": ("غاز طبيعي", "Natural Gas"),
    "Apple (OTC)": ("أبل", "Apple"), "Amazon (OTC)": ("أمازون", "Amazon"), "Google (OTC)": ("جوجل", "Google"),
    "Facebook (OTC)": ("ميتا", "Meta"), "Microsoft (OTC)": ("مايكروسوفت", "Microsoft"), "Tesla (OTC)": ("تسلا", "Tesla"),
    "Netflix (OTC)": ("نتفليكس", "Netflix"), "Intel (OTC)": ("إنتل", "Intel"),
}
CATEGORY_NAMES = {
    "أزواج العملات 🏛️": ("أزواج العملات 🏛️", "Currency Pairs 🏛️"),
    "مؤشرات الأسواق 📊": ("مؤشرات الأسواق 📊", "Market Indices 📊"),
    "سلع وطاقة 🕯️": ("سلع وطاقة 🕯️", "Commodities & Energy 🕯️"),
    "أسهم الشركات 🍎": ("أسهم الشركات 🍎", "Company Stocks 🍎"),
}
ALL_ASSETS = [a for lst in CATEGORIES.values() for a in lst]


def asset_label(sym, lang='ar'):
    return ASSET_NAMES.get(sym, (sym, sym))[1 if lang == 'en' else 0]


def cat_label(cat, lang='ar'):
    return CATEGORY_NAMES.get(cat, (cat, cat))[1 if lang == 'en' else 0]


def find_asset(text):
    return next((s for s, names in ASSET_NAMES.items() if text in names or text == s), None)


def find_cat(text):
    return next((c for c, names in CATEGORY_NAMES.items() if text in names or text == c), None)


TIMEZONES = ["Asia/Gaza", "Asia/Riyadh", "Africa/Cairo", "Asia/Dubai", "Asia/Amman", "Asia/Baghdad",
             "Asia/Kuwait", "Asia/Qatar", "Africa/Algiers", "Africa/Casablanca", "Africa/Tunis",
             "Europe/Istanbul", "Europe/London", "Europe/Paris", "America/New_York", "UTC"]

# ============================================
# الواجهة ثنائية اللغة — أزرار
# ============================================
K = {  # key: (ar, en)
    'analyze': ("📊 تحليل شارت", "📊 Chart Analysis"),
    'recommend': ("📈 توصية", "📈 Signals"),
    'auto': ("🤖 التوصية الآلية", "🤖 Auto Signals"),
    'chat': ("💬 دردشة", "💬 Chat"),
    'settings': ("⚙️ الإعدادات", "⚙️ Settings"),
    'account': ("👤 حسابي", "👤 My Account"),
    'support': ("🆘 الدعم الفني", "🆘 Support"),
    'admin': ("👑 لوحة الأدمن", "👑 Admin Panel"),
    'activate': ("🔑 تفعيل اشتراك", "🔑 Activate"),
    'store': ("🛒 المتجر", "🛒 Store"),
    'channel': ("📢 القناة", "📢 Channel"),
    'home': ("🏠 القائمة الرئيسية", "🏠 Main Menu"),
    'cancel': ("❌ إلغاء", "❌ Cancel"),
    'stopchat': ("🛑 إيقاف الدردشة", "🛑 Stop Chat"),
    'calc': ("🧮 حاسبة الحجم", "🧮 Position Calc"),
    'redeem': ("🎁 استبدال النقاط", "🎁 Redeem Points"),
    'top': ("🏆 المتصدرون", "🏆 Leaderboard"),
    'history': ("📜 سجل إشاراتي", "📜 My Signals"),
    'referral': ("👥 الإحالة", "👥 Referral"),
    'back': ("🔙 رجوع", "🔙 Back"),
    'set_candle': ("⏱ الشموع والمدة", "⏱ Candles & Duration"),
    'set_mode': ("🛡️ وضع التحليل", "🛡️ Analysis Mode"),
    'set_tz': ("🌍 المنطقة الزمنية", "🌍 Timezone"),
    'set_lang': ("🌐 اللغة", "🌐 Language"),
    'mode_normal': ("⚖️ عادي", "⚖️ Normal"),
    'mode_caution': ("🛡️ حذر", "🛡️ Cautious"),
}
ADMIN_BUTTONS = ["📊 الإحصائيات", "👥 المستخدمين", "🎫 أكواد التفعيل", "⚙️ إعدادات النظام", "📢 القنوات",
                 "📨 إذاعة", "🏆 مسابقة", "🤖 توصية الأدمن", "📰 الأخبار والجلسات", "🆘 التذاكر",
                 "💳 المدفوعات", "📜 سجل العمليات", "🛠 النظام", "📖 شرح لوحة الأدمن"]


def kl(key, lang='ar'):
    return K[key][1 if lang == 'en' else 0]


def is_btn(text, key):
    """«رجوع» يعمل كإلغاء/قائمة رئيسية في الشاشات أحادية المستوى"""
    if key in ('cancel', 'home') and text in K['back']:
        return True
    return text in K[key]


# ============================================
# الرسائل ثنائية اللغة
# ============================================
M = {  # key: (ar, en)
    'welcome_sub': ("🚀 **Obeida Trading V{v}**\n\n✅ اشتراكك: {plan} — {name}\n🕐 الجلسة: {session}\n📊 التقلب: {vol}\n\nاختر من القائمة:",
                    "🚀 **Obeida Trading V{v}**\n\n✅ Subscription: {plan} — {name}\n🕐 Session: {session}\n📊 Volatility: {vol}\n\nChoose from the menu:"),
    'welcome_locked': ("🚀 **Obeida Trading V{v}**\n\n⚠️ **ليس لديك اشتراك نشط**\n\n🔑 اضغط **تفعيل اشتراك** وأدخل الكود، أو اشترِ من **المتجر**.\n{trial}\n🕐 الجلسة: {session}\n\nاختر من القائمة:",
                       "🚀 **Obeida Trading V{v}**\n\n⚠️ **You have no active subscription**\n\n🔑 Tap **Activate** and enter your code, or buy from the **Store**.\n{trial}\n🕐 Session: {session}\n\nChoose from the menu:"),
    'trial_line': ("🎁 لديك {n} تحليل تجريبي مجاني.", "🎁 You have {n} free trial analyses."),
    'need_sub': ("⚠️ **هذه الميزة للمشتركين فقط**\n\n🔑 فعّل اشتراكك أولاً.", "⚠️ **This feature is for subscribers only**\n\n🔑 Activate your subscription first."),
    'rate_limited': ("⚠️ طلبات كثيرة. انتظر دقيقة.", "⚠️ Too many requests. Wait a minute."),
    'main_menu': ("🏠 القائمة الرئيسية:", "🏠 Main menu:"),
    'send_chart': ("📊 **جاهز للتحليل**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 أرسل صورة الشارت:",
                   "📊 **Ready**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 Send the chart image:"),
    'another_chart': ("🔽 أرسل صورة أخرى للتحليل أو ارجع للقائمة.", "🔽 Send another image or go back."),
    'send_image': ("📤 أرسل صورة الشارت.", "📤 Send the chart image."),
    'analyzing': ("🧠 **جاري تحليل الشارت...**\n⏳ 10-30 ثانية", "🧠 **Analyzing the chart...**\n⏳ 10-30 seconds"),
    'sub_required': ("⚠️ هذه الميزة للمشتركين فقط.\n\n🔑 فعّل اشتراكك: /activate أو اشترِ من 🛒 المتجر", "⚠️ This feature is for subscribers only.\n\n🔑 Activate: /activate or buy from 🛒 Store"),
    'trial_over': ("🎁 انتهت تحليلاتك المجانية.\n\n🔑 فعّل اشتراكاً للمتابعة: /activate", "🎁 Your free analyses are over.\n\n🔑 Activate a subscription: /activate"),
    'daily_limit': ("⛔ بلغت حدك اليومي ({limit} {what}) لباقة {plan}.\nيتجدد الحد غداً (UTC) أو ارفع باقتك.", "⛔ You reached your daily limit ({limit} {what}) for {plan}.\nIt resets tomorrow (UTC) or upgrade your plan."),
    'feature_off': ("🚧 هذه الميزة غير متاحة لك حالياً.", "🚧 This feature is not available to you right now."),
    'analyzing_rec': ("📈 **جاري إعداد التوصية...**\n⏳ 10-30 ثانية", "📈 **Preparing the signal...**\n⏳ 10-30 seconds"),
    'chat_free_note': ("ℹ️ متبقي لك {n} رسالة مجانية اليوم.", "ℹ️ {n} free message(s) left today."),
    'blocked': ("🚫 حسابك محظور. تواصل مع الإدارة.", "🚫 Your account is blocked. Contact support."),
    'busy': ("⏳ تحليلك السابق ما زال قيد التنفيذ، انتظر اكتماله.", "⏳ Your previous analysis is still running, please wait."),
    'img_fail': ("❌ فشل قراءة الصورة. حاول مرة أخرى.", "❌ Could not read the image. Try again."),
    'img_invalid': ("⚠️ الصورة غير صالحة للتحليل.\nأرسل لقطة أوضح تظهر فيها الشموع والأسعار والوقت.", "⚠️ The image is not valid for analysis.\nSend a clearer screenshot showing candles, prices and time."),
    'err_auth': ("❌ خطأ في مفتاح مزوّد الذكاء الاصطناعي. تم إبلاغ الإدارة.", "❌ AI provider key error. Admin notified."),
    'err_quota': ("❌ رصيد مزوّد الذكاء الاصطناعي منتهٍ. تم إبلاغ الإدارة.", "❌ AI provider quota exhausted. Admin notified."),
    'err_rate': ("⏳ المزوّد مشغول حالياً. أعد المحاولة بعد قليل.", "⏳ Provider is busy. Try again shortly."),
    'err_server': ("⚠️ خطأ مؤقت من المزوّد. أعد المحاولة.", "⚠️ Temporary provider error. Try again."),
    'err_network': ("⚠️ مشكلة اتصال. أعد المحاولة.", "⚠️ Network problem. Try again."),
    'err_empty': ("⚠️ رد فارغ من النموذج. أعد المحاولة.", "⚠️ Empty model response. Try again."),
    'err_bad': ("⚠️ الطلب غير مقبول (ربما الصورة كبيرة). جرّب صورة أخرى.", "⚠️ Request rejected (image maybe too large). Try another."),
    'err_unknown': ("❌ تعذر إكمال التحليل حالياً. أعد المحاولة.", "❌ Could not complete the analysis. Try again."),
    'act_prompt': ("🔑 **تفعيل الاشتراك**\n\nأرسل كود التفعيل (أو كود هدية/خصم):\nمثال: `OBEIDA-XXXX-XXXX`\n\nأو اضغط رجوع.",
                   "🔑 **Activate subscription**\n\nSend your activation (or promo) code:\nExample: `OBEIDA-XXXX-XXXX`\n\nOr tap Back."),
    'act_ok': ("🎉 **تم تفعيل اشتراكك بنجاح!**\n\n💎 الباقة: {plan}\n⏳ المدة: {name}\n📅 ينتهي: {end}\n✅ الكود: `{code}`\n\n🚀 استمتع بكل الميزات.",
               "🎉 **Subscription activated!**\n\n💎 Plan: {plan}\n⏳ Duration: {name}\n📅 Ends: {end}\n✅ Code: `{code}`\n\n🚀 Enjoy all features."),
    'act_locked': ("⛔ محاولات خاطئة كثيرة. انتظر {m} دقيقة.", "⛔ Too many wrong attempts. Wait {m} min."),
    'act_retry': ("{msg}\n\nأعد المحاولة أو اضغط رجوع.", "{msg}\n\nTry again or tap Back."),
    'promo_days': ("🎁 تمت إضافة {n} يوم إلى اشتراكك. ينتهي: {end}", "🎁 {n} day(s) added to your subscription. Ends: {end}"),
    'promo_points': ("🎁 تمت إضافة {n} نقطة إلى رصيدك.", "🎁 {n} points added to your balance."),
    'promo_percent': ("🎟 تم حفظ خصم {n}% لتجديدك القادم. أخبر الإدارة عند الشراء.", "🎟 {n}% discount saved for your next renewal. Tell support when buying."),
    'promo_bad': ("❌ الكود غير صالح أو مستخدم.", "❌ Invalid or already used code."),
    'settings_hub': ("⚙️ **الإعدادات**\n\n⏱ {candle} | 🎯 {tt}\n{mode}\n🌍 {tz}\n🌐 {lng}", "⚙️ **Settings**\n\n⏱ {candle} | 🎯 {tt}\n{mode}\n🌍 {tz}\n🌐 {lng}"),
    'candle_prompt': ("⏱ اختر سرعة الشموع:", "⏱ Choose candle speed:"),
    'time_prompt': ("✅ {c}\n\n🎯 اختر مدة الصفقة:", "✅ {c}\n\n🎯 Choose the trade duration:"),
    'saved': ("✅ تم الحفظ.", "✅ Saved."),
    'bad_choice': ("❌ خيار غير صحيح.", "❌ Invalid choice."),
    'mode_prompt': ("🛡️ اختر وضع التحليل:\n• عادي: تحليل كامل\n• حذر: إشارات أقل وأكثر تحفظاً (ثقة ≥ 75 ومساحة سعرية كافية) وردود أقصر.",
                    "🛡️ Choose analysis mode:\n• Normal: full analysis\n• Cautious: fewer, stricter signals (confidence ≥ 75 and enough room) and shorter replies."),
    'tz_prompt': ("🌍 اختر منطقتك الزمنية أو اكتبها (مثل Asia/Gaza).\nالحالية: {cur}", "🌍 Pick your timezone or type it (e.g. Asia/Gaza).\nCurrent: {cur}"),
    'tz_bad': ("❌ منطقة زمنية غير معروفة. مثال: Asia/Riyadh", "❌ Unknown timezone. Example: Asia/Riyadh"),
    'lang_prompt': ("🌐 اختر اللغة / Choose language:", "🌐 Choose language / اختر اللغة:"),
    'chat_prompt': ("💬 **وضع الدردشة**\n\nأرسل سؤالك أو اضغط إيقاف:", "💬 **Chat mode**\n\nSend your question or tap Stop:"),
    'chat_only_sub': ("⚠️ الدردشة للمشتركين فقط.", "⚠️ Chat is for subscribers only."),
    'chat_limit': ("⛔ بلغت حد الدردشة اليومي ({limit}).", "⛔ You reached the daily chat limit ({limit})."),
    'thinking': ("🤔 أفكر...", "🤔 Thinking..."),
    'chat_err': ("❌ تعذر الرد الآن. أعد المحاولة.", "❌ Could not reply now. Try again."),
    'rec_menu': ("📈 **نظام التوصيات**\n\nاختر القسم:", "📈 **Signals**\n\nChoose a category:"),
    'rec_pick': ("📍 {cat}\nاختر الأصل:", "📍 {cat}\nChoose the asset:"),
    'rec_fetch': ("📸 رسم شارت {symbol} ({frames})...", "📸 Building {symbol} chart ({frames})..."),
    'rec_fail': ("❌ تعذر جلب بيانات السوق لهذا الأصل. حاول لاحقاً.", "❌ Could not fetch market data for this asset. Try later."),
    'rec_next': ("🔽 اختر أصلاً آخر أو ارجع.", "🔽 Choose another asset or go back."),
    'unknown': ("❌ خيار غير معروف.", "❌ Unknown option."),
    'support_prompt': ("🆘 **الدعم الفني**\n\nأرسل رسالتك (أو اضغط رجوع):", "🆘 **Support**\n\nSend your message (or tap Back):"),
    'support_off': ("⚠️ الدعم معطل حالياً.", "⚠️ Support is disabled right now."),
    'support_sent': ("✅ تم إرسال رسالتك (#{tid}).", "✅ Your message was sent (#{tid})."),
    'channel_txt': ("📢 **قناتنا الرسمية:**\n\n{ch}\n🔗 {url}", "📢 **Our official channel:**\n\n{ch}\n🔗 {url}"),
    'account': ("👤 **تفاصيل حسابك**\n\n🆔 ID: `{uid}`\n📛 الاسم: {name}\n🔗 Username: @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 الاشتراك: {sub}{end}\n📈 تحليلات اليوم: {au}/{al}\n📉 توصيات اليوم: {ru}/{rl}\n💬 دردشات اليوم: {cu}/{cl}\n{trial}━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {an} | دردشات: {ch} | توصيات: {rc}\n🎯 نتائج الإشارات: ✅ {w} | ❌ {l} | ➖ {d} | نسبة النجاح: {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ نقاطك: **{pts}** | 👥 إحالات: **{refs}**\n{disc}",
                "👤 **Your account**\n\n🆔 ID: `{uid}`\n📛 Name: {name}\n🔗 Username: @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 Subscription: {sub}{end}\n📈 Analyses today: {au}/{al}\n📉 Signals today: {ru}/{rl}\n💬 Chats today: {cu}/{cl}\n{trial}━━━━━━━━━━━━━━━━━━\n📊 Analyses: {an} | Chats: {ch} | Signals: {rc}\n🎯 Signal results: ✅ {w} | ❌ {l} | ➖ {d} | Win rate: {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ Points: **{pts}** | 👥 Referrals: **{refs}**\n{disc}"),
    'redeem': ("🎁 **استبدال النقاط والإحالة**\n━━━━━━━━━━━━━━━━━━\n⭐ رصيدك: **{pts}** نقطة | 👥 مدعوون: **{refs}**\n🎯 كل مدعو جديد = **{rp}** نقطة\n🎁 كود تجريبي (3 ساعات) = **{cost}** نقاط\n\n🏅 **المكافآت المتدرجة:**\n{tiers}\n\n📣 شارك رابطك لتكسب النقاط:\n`{link}`",
               "🎁 **Redeem points & referrals**\n━━━━━━━━━━━━━━━━━━\n⭐ Balance: **{pts}** | 👥 Invited: **{refs}**\n🎯 Each new invite = **{rp}** point(s)\n🎁 Trial (3 hours) = **{cost}** points\n\n🏅 **Tier rewards:**\n{tiers}\n\n📣 Share your link to earn points:\n`{link}`"),
    'redeem_ok': ("✅ تم خصم {cost} نقاط وتفعيل تجربتك (3 ساعات). ينتهي: {end}", "✅ {cost} points spent. Your 3-hour trial is active. Ends: {end}"),
    'redeem_fail': ("❌ رصيدك غير كافٍ.", "❌ Not enough points."),
    'top_title': ("🏆 **المتصدرون — {kind}**\n━━━━━━━━━━━━━━━━━━\n", "🏆 **Leaderboard — {kind}**\n━━━━━━━━━━━━━━━━━━\n"),
    'top_empty': ("لا توجد بيانات بعد.", "No data yet."),
    'calc_cap': ("🧮 **حاسبة حجم الصفقة**\n\n💰 أدخل رأس المال (رقم):", "🧮 **Position size calculator**\n\n💰 Enter your capital (number):"),
    'calc_risk': ("⚠️ أدخل نسبة المخاطرة % (مثال 1):", "⚠️ Enter risk % per trade (e.g. 1):"),
    'calc_entry': ("📍 أدخل سعر الدخول:", "📍 Enter the entry price:"),
    'calc_sl': ("🛑 أدخل سعر وقف الخسارة:", "🛑 Enter the stop-loss price:"),
    'calc_bad': ("❌ رقم غير صالح. أعد الإدخال:", "❌ Invalid number. Try again:"),
    'calc_saved': ("💾 حُفظ رأس مالك ({cap}) ومخاطرتك ({risk}%) — ستظهر أحجام الصفقات تلقائياً في كل تحليل.",
                   "💾 Capital ({cap}) and risk ({risk}%) saved — position sizes will now appear automatically in every analysis."),
    'calc_result': ("🧮 **نتيجة الحاسبة**\n━━━━━━━━━━━━━━━━━━\n💰 رأس المال: {cap}\n⚠️ المخاطرة: {risk}% = {amt}\n📍 الدخول: {entry} | 🛑 الوقف: {sl}\n📏 المسافة: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 الحجم: **{units}** وحدة\n🎚 ≈ **{lots}** لوت\n{tps}\n⚠️ تقريبي: قيمة النقطة تختلف حسب الأصل وعملة الحساب.",
                    "🧮 **Calculator result**\n━━━━━━━━━━━━━━━━━━\n💰 Capital: {cap}\n⚠️ Risk: {risk}% = {amt}\n📍 Entry: {entry} | 🛑 SL: {sl}\n📏 Distance: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 Size: **{units}** units\n🎚 ≈ **{lots}** lots\n{tps}\n⚠️ Approximate: pip value depends on the asset and account currency."),
    'history_empty': ("لا توجد إشارات بعد.", "No signals yet."),
    'history_title': ("📜 **آخر إشاراتك**\n━━━━━━━━━━━━━━━━━━\n", "📜 **Your latest signals**\n━━━━━━━━━━━━━━━━━━\n"),
    'copy_hdr': ("📋 **انسخ النص التالي:**\n\n{t}", "📋 **Copy the text below:**\n\n{t}"),
    'expiry_3d': ("⏳ **تنبيه:** اشتراكك ({name}) ينتهي خلال {h} ساعة ({end}).\n🔑 جدّد: /activate", "⏳ **Heads-up:** your subscription ({name}) ends in {h}h ({end}).\n🔑 Renew: /activate"),
    'expiry_1d': ("⚠️ **اشتراكك ({name}) ينتهي خلال {h} ساعة فقط!**\n📅 {end}\n🔑 جدّد الآن: /activate", "⚠️ **Your subscription ({name}) ends in only {h}h!**\n📅 {end}\n🔑 Renew now: /activate"),
    'expired': ("⌛ انتهى اشتراكك. جدّد عبر /activate", "⌛ Your subscription has ended. Renew via /activate"),
    'news_warn': ("📰 **تحذير أخبار:** خبر عالي التأثير ({cur}) «{title}» بعد {m} دقيقة. قلّل المخاطرة أو انتظر.",
                  "📰 **News warning:** high-impact {cur} event «{title}» in {m} min. Reduce risk or wait."),
    'news_past': ("📰 **تنبيه:** خبر عالي التأثير ({cur}) «{title}» صدر قبل {m} دقيقة — تقلب مرتفع.",
                  "📰 **Notice:** high-impact {cur} event «{title}» released {m} min ago — elevated volatility."),
}
SESSION_NAMES = {'ln_ny': ("لندن + نيويورك", "London + New York"), 'london': ("لندن", "London"),
                 'ny': ("نيويورك", "New York"), 'tokyo': ("طوكيو/آسيا", "Tokyo/Asia"), 'sydney': ("سيدني", "Sydney"),
                 'global': ("عالمية", "Global")}
VOL_NAMES = {'very_high': ("عالية جداً 🔥", "Very high 🔥"), 'high': ("مرتفعة 📈", "High 📈"),
             'low': ("منخفضة 📉", "Low 📉"), 'mid': ("متوسطة", "Medium")}


def tr(key, lang='ar', **kw):
    s = M[key][1 if lang == 'en' else 0]
    return s.format(**kw) if kw else s


# ============================================
# أدوات قاعدة البيانات (Supabase PostgreSQL، مع SQLite احتياطياً)
# ============================================
@contextmanager
def db_conn(db_name=None):
    if USE_PG:
        with pg_conn(sub=(db_name == SUB_DB)) as conn:
            yield conn
        return
    conn = sqlite3.connect(db_name or DB_NAME, timeout=30)
    try:
        yield conn
    finally:
        conn.close()


def ensure_column(db, table, column, ddl):
    with db_conn(db) as c:
        cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
        if column not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
            c.commit()


class BgWriter:
    """طابور كتابة خلفي: عمليات التسجيل/الإحصاء غير الحرجة لا تحجب حلقة الأحداث ولا تؤخر ردّ المستخدم"""
    def __init__(self, workers=3):
        self.q = queue.Queue(maxsize=20000)
        for i in range(workers):
            threading.Thread(target=self._run, daemon=True, name=f"bgwriter-{i}").start()

    def _run(self):
        while True:
            fn, a, kw = self.q.get()
            try:
                fn(*a, **kw)
            except Exception as e:
                log.debug("bg write failed: %s", e)

    def submit(self, fn, *a, **kw):
        try:
            self.q.put_nowait((fn, a, kw))
        except queue.Full:
            log.warning("bg queue full — dropping a low-priority write")


bg = BgWriter()


async def adb(fn, *a, **kw):
    """يشغّل دالة متزامنة (قاعدة بيانات/شبكة) في خيط منفصل كي لا تتجمّد الاستجابة لباقي المستخدمين"""
    return await asyncio.get_running_loop().run_in_executor(None, functools.partial(fn, *a, **kw))


def _log_change_sync(action, user_id, details):
    with db_conn() as c:
        c.execute("INSERT INTO data_log (action, user_id, details) VALUES (?, ?, ?)", (action, user_id, str(details)[:500]))
        c.commit()


def log_change(action, user_id, details=""):
    bg.submit(_log_change_sync, action, user_id, details)


def now_iso():
    return datetime.now().isoformat()


def utc_day():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')


def utc_now_txt():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


# ============================================
# ذاكرة مؤقتة: Redis إن وُجد (REDIS_URL) وإلا ذاكرة العملية
# ============================================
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
                log.warning("Redis غير متاح (%s) — استخدام ذاكرة العملية", e)
        return cls._redis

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
            for k in [k for k, (_v, e) in cls._mem.items() if e < now]:
                cls._mem.pop(k, None)


# ============================================
# الإعدادات والقنوات + مخزن مفتاح/قيمة
# ============================================
class SystemSettings:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY, value TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_by INTEGER)''')
            for k, v in DEFAULT_SETTINGS.items():
                c.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)", (k, str(v)))
            c.commit()

    @staticmethod
    def load_all():
        """استعلام واحد يملأ كاش كل الإعدادات (بدل استعلام لكل مفتاح)"""
        if Cache.get("set:__all") is not _MISS:
            return
        try:
            with db_conn() as c:
                rows = c.execute("SELECT key, value FROM system_settings").fetchall()
            for k, v in rows:
                meta = SETTINGS_META.get(k)
                if meta and meta[0] == 'text':
                    val = v
                else:
                    try:
                        val = int(v)
                    except ValueError:
                        val = v
                Cache.set(f"set:{k}", val, 15)
            Cache.set("set:__all", 1, 15)
        except Exception as e:
            log.warning("settings load_all: %s", e)

    @staticmethod
    def get(key, default=None):
        meta = SETTINGS_META.get(key)
        hit = Cache.get(f"set:{key}")
        if hit is not _MISS:
            return hit
        try:
            with db_conn() as c:
                row = c.execute("SELECT value FROM system_settings WHERE key = ?", (key,)).fetchone()
            if row is not None:
                if meta and meta[0] == 'text':
                    val = row[0]
                else:
                    try:
                        val = int(row[0])
                    except ValueError:
                        val = row[0]
                Cache.set(f"set:{key}", val, 15)
                return val
        except Exception:
            pass
        return default if default is not None else DEFAULT_SETTINGS.get(key)

    @staticmethod
    def set(key, value, updated_by=None):
        with db_conn() as c:
            c.execute('''INSERT OR REPLACE INTO system_settings (key, value, updated_by, updated_at)
                         VALUES (?, ?, ?, CURRENT_TIMESTAMP)''', (key, str(value), updated_by))
            c.commit()
        Cache.delete(f"set:{key}")
        log_change("settings_update", updated_by or 0, f"{key}={value}")


class KV:
    """مخزن مفتاح/قيمة عام (آخر إصدار أُرسل، آخر نشر...)"""
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS bot_kv (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
            c.commit()

    @staticmethod
    def get(key, default=None):
        with db_conn() as c:
            row = c.execute("SELECT value FROM bot_kv WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    @staticmethod
    def set(key, value):
        with db_conn() as c:
            c.execute("INSERT OR REPLACE INTO bot_kv (key, value, updated_at) VALUES (?, ?, ?)", (key, str(value), utc_now_txt()))
            c.commit()


class ChannelSettings:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS channel_settings (
                key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            for k, v in DEFAULT_CHANNELS.items():
                c.execute("INSERT OR IGNORE INTO channel_settings (key, value) VALUES (?, ?)", (k, v))
            c.commit()

    @staticmethod
    def get(key='main'):
        try:
            with db_conn() as c:
                row = c.execute("SELECT value FROM channel_settings WHERE key = ?", (key,)).fetchone()
            return row[0] if row and row[0] else DEFAULT_CHANNELS.get(key, '')
        except Exception:
            return DEFAULT_CHANNELS.get(key, '')

    @staticmethod
    def set(key, value):
        with db_conn() as c:
            c.execute('''INSERT OR REPLACE INTO channel_settings (key, value, updated_at)
                         VALUES (?, ?, CURRENT_TIMESTAMP)''', (key, value))
            c.commit()


# ============================================
# الأدمن المتعددون + سجل العمليات
# ============================================
ALL_PERMS = {'approve': 'اعتماد النشر', 'stats': 'الإحصائيات', 'users': 'المستخدمين', 'codes': 'الأكواد',
             'broadcast': 'الإذاعة', 'settings': 'الإعدادات والقنوات', 'tickets': 'التذاكر', 'system': 'النظام',
             'payments': 'المدفوعات', 'contests': 'المسابقات', 'auto': 'التوصية الآلية', 'news': 'الأخبار والجلسات'}


class Admins:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS admins (
                user_id INTEGER PRIMARY KEY, perms TEXT NOT NULL DEFAULT 'all',
                added_by INTEGER, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('''CREATE TABLE IF NOT EXISTS admin_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER, action TEXT,
                target TEXT, details TEXT, ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.commit()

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
                v = c.execute("SELECT 1 FROM admins WHERE user_id = ?", (uid,)).fetchone() is not None
        except Exception:
            v = False
        Cache.set(f"adm:{uid}", v, 20)
        return v

    @staticmethod
    def has_perm(uid, perm):
        if uid == ADMIN_ID:
            return True
        perms = Cache.get(f"perm:{uid}")
        if perms is _MISS:
            try:
                with db_conn() as c:
                    row = c.execute("SELECT perms FROM admins WHERE user_id = ?", (uid,)).fetchone()
                perms = row[0] if row else ''
            except Exception:
                return False
            Cache.set(f"perm:{uid}", perms, 20)
        if not perms:
            return False
        lst = perms.split(',')
        return 'all' in lst or perm in lst

    @staticmethod
    def add(uid, perms, by):
        perms = 'all' if perms in (None, '', 'all') else ','.join(p for p in perms.split(',') if p in ALL_PERMS)
        if not perms:
            return False
        with db_conn() as c:
            c.execute("INSERT OR REPLACE INTO admins (user_id, perms, added_by) VALUES (?, ?, ?)", (uid, perms, by))
            c.commit()
        Cache.delete(f"adm:{uid}")
        Cache.delete(f"perm:{uid}")
        return True

    @staticmethod
    def remove(uid):
        with db_conn() as c:
            cur = c.execute("DELETE FROM admins WHERE user_id = ?", (uid,))
            c.commit()
        Cache.delete(f"adm:{uid}")
        return cur.rowcount > 0

    @staticmethod
    def list():
        with db_conn() as c:
            return c.execute("SELECT user_id, perms, added_by, added_at FROM admins").fetchall()

    @staticmethod
    def all_ids():
        return list({ADMIN_ID} | {r[0] for r in Admins.list()})


def audit(admin_id, action, target='', details=''):
    try:
        with db_conn() as c:
            c.execute("INSERT INTO admin_audit (admin_id, action, target, details) VALUES (?, ?, ?, ?)",
                      (admin_id, action, str(target), str(details)[:300]))
            c.commit()
    except Exception:
        pass


# ============================================
# الاستخدام اليومي (حدود الباقات)
# ============================================
class Usage:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS daily_usage (
                user_id INTEGER, day TEXT, feature TEXT, count INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, day, feature))''')
            c.commit()

    @staticmethod
    def today(uid, feature):
        ck = f"use:{uid}:{utc_day()}:{feature}"
        hit = Cache.get(ck)
        if hit is not _MISS:
            return hit
        with db_conn() as c:
            row = c.execute("SELECT count FROM daily_usage WHERE user_id=? AND day=? AND feature=?", (uid, utc_day(), feature)).fetchone()
        v = row[0] if row else 0
        Cache.set(ck, v, 60)
        return v

    @staticmethod
    def inc(uid, feature):
        with db_conn() as c:
            c.execute('''INSERT INTO daily_usage (user_id, day, feature, count) VALUES (?, ?, ?, 1)
                         ON CONFLICT(user_id, day, feature) DO UPDATE SET count = daily_usage.count + 1''', (uid, utc_day(), feature))
            c.commit()
        Cache.delete(f"use:{uid}:{utc_day()}:{feature}")


def plan_limit(plan, feature):
    """-1 = بلا حد"""
    if plan is None:
        return -1
    return SystemSettings.get(f'limit_{plan}_{feature}', -1)


# ============================================
# أكواد التفعيل
# ============================================
class ActivationCodes:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS activation_codes (
                code TEXT PRIMARY KEY, subscription_type TEXT NOT NULL, duration_seconds INTEGER NOT NULL,
                used_by INTEGER DEFAULT NULL, used_at TIMESTAMP DEFAULT NULL, created_by INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, expires_at TIMESTAMP DEFAULT NULL,
                assigned_to INTEGER DEFAULT NULL, notes TEXT DEFAULT '')''')
            c.commit()
        for col, ddl in (('plan', "TEXT DEFAULT 'pro'"), ('disabled', "INTEGER DEFAULT 0"),
                         ('source', "TEXT DEFAULT 'admin'"), ('order_id', "INTEGER")):
            ensure_column(DB_NAME, 'activation_codes', col, ddl)

    @staticmethod
    def generate_code(sub_type, created_by=ADMIN_ID, expires_days=None, assigned_to=None, notes='', plan=DEFAULT_PLAN,
                      source='admin', order_id=None):
        if sub_type not in SUBSCRIPTION_TYPES or plan not in CODE_PLANS:
            return None
        duration = SUBSCRIPTION_TYPES[sub_type]['duration']
        expires_at = (datetime.now() + timedelta(days=expires_days)).isoformat() if expires_days else None
        alphabet = string.ascii_uppercase + string.digits
        for _ in range(20):
            code = 'OBEIDA-' + ''.join(secrets.choice(alphabet) for _ in range(4)) + '-' + ''.join(secrets.choice(alphabet) for _ in range(4))
            try:
                with db_conn() as c:
                    c.execute('''INSERT INTO activation_codes
                        (code, subscription_type, duration_seconds, created_by, expires_at, assigned_to, notes, plan, source, order_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                              (code, sub_type, duration, created_by, expires_at, assigned_to, notes, plan, source, order_id))
                    c.commit()
                return {'code': code, 'sub_type': sub_type, 'duration': duration, 'plan': plan, 'expires_at': expires_at, 'assigned_to': assigned_to}
            except sqlite3.IntegrityError:
                continue
        return None

    @staticmethod
    def validate_and_use(code, user_id):
        with db_conn() as c:
            row = c.execute('''SELECT subscription_type, duration_seconds, used_by, expires_at, assigned_to, plan, disabled
                               FROM activation_codes WHERE code = ?''', (code,)).fetchone()
            if not row:
                return False, "❌ كود غير موجود", None
            sub_type, duration, used_by, expires_at, assigned_to, plan, disabled = row
            if disabled:
                return False, "❌ الكود معطّل", None
            if used_by is not None:
                return False, "❌ الكود مستخدم مسبقاً", None
            if expires_at:
                try:
                    if datetime.fromisoformat(expires_at) < datetime.now():
                        return False, "❌ انتهت صلاحية الكود", None
                except ValueError:
                    pass
            if assigned_to and assigned_to != user_id:
                return False, "❌ الكود مخصص لمستخدم آخر", None
            cur = c.execute('''UPDATE activation_codes SET used_by = ?, used_at = ?
                               WHERE code = ? AND used_by IS NULL AND COALESCE(disabled,0) = 0''', (user_id, now_iso(), code))
            if cur.rowcount == 0:
                return False, "❌ الكود مستخدم مسبقاً", None
            c.commit()
        return True, "✅ تم التفعيل", {'sub_type': sub_type, 'duration': duration, 'plan': plan or DEFAULT_PLAN}

    @staticmethod
    def disable_code(code):
        with db_conn() as c:
            cur = c.execute("UPDATE activation_codes SET disabled = 1 WHERE code = ? AND used_by IS NULL", (code,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def delete_code(code):
        with db_conn() as c:
            cur = c.execute("DELETE FROM activation_codes WHERE code = ? AND used_by IS NULL", (code,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def get_stats():
        with db_conn() as c:
            total = c.execute("SELECT COUNT(*) FROM activation_codes").fetchone()[0]
            used = c.execute("SELECT COUNT(*) FROM activation_codes WHERE used_by IS NOT NULL").fetchone()[0]
            disabled = c.execute("SELECT COUNT(*) FROM activation_codes WHERE used_by IS NULL AND COALESCE(disabled,0)=1").fetchone()[0]
        return {'total': total, 'used': used, 'disabled': disabled, 'available': total - used - disabled}

    @staticmethod
    def list_codes(limit=20, only_unused=True):
        q = "SELECT code, subscription_type, used_by, created_at, expires_at, plan FROM activation_codes"
        if only_unused:
            q += " WHERE used_by IS NULL AND COALESCE(disabled,0)=0"
        q += " ORDER BY created_at DESC LIMIT ?"
        with db_conn() as c:
            return c.execute(q, (limit,)).fetchall()

    @staticmethod
    def revenue_since(days):
        since = (datetime.now() - timedelta(days=days)).isoformat()
        total = 0
        with db_conn() as c:
            rows = c.execute('''SELECT subscription_type, COUNT(*) FROM activation_codes
                                WHERE used_by IS NOT NULL AND used_at >= ? AND COALESCE(source,'admin') <> 'points'
                                GROUP BY subscription_type''', (since,)).fetchall()
        for t, n in rows:
            total += n * (SystemSettings.get(f'price_{t}', 0) or 0)
        return total


# ============================================
# أكواد الهدايا والخصم
# ============================================
class Promo:
    KINDS = {'days': 'أيام اشتراك', 'points': 'نقاط', 'percent': 'خصم %'}

    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS promo_codes (
                code TEXT PRIMARY KEY, kind TEXT NOT NULL, value INTEGER NOT NULL, max_uses INTEGER DEFAULT 1,
                used_count INTEGER DEFAULT 0, expires_at TEXT, active INTEGER DEFAULT 1,
                created_by INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('''CREATE TABLE IF NOT EXISTS promo_redemptions (
                code TEXT, user_id INTEGER, redeemed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (code, user_id))''')
            c.execute('''CREATE TABLE IF NOT EXISTS user_discounts (
                user_id INTEGER PRIMARY KEY, percent INTEGER, code TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.commit()

    @staticmethod
    def create(kind, value, max_uses=1, days=None, code=None, by=ADMIN_ID):
        if kind not in Promo.KINDS or value <= 0:
            return None
        code = (code or 'GIFT-' + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))).upper()
        exp = (datetime.now() + timedelta(days=days)).isoformat() if days else None
        try:
            with db_conn() as c:
                c.execute("INSERT INTO promo_codes (code, kind, value, max_uses, expires_at, created_by) VALUES (?,?,?,?,?,?)",
                          (code, kind, value, max_uses, exp, by))
                c.commit()
            return code
        except sqlite3.IntegrityError:
            return None

    @staticmethod
    def redeem(code, uid):
        code = code.strip().upper()
        with db_conn() as c:
            row = c.execute("SELECT kind, value FROM promo_codes WHERE code = ?", (code,)).fetchone()
            if not row:
                return False, 'invalid', None
            try:
                c.execute("INSERT INTO promo_redemptions (code, user_id) VALUES (?, ?)", (code, uid))
            except sqlite3.IntegrityError:
                return False, 'used', None
            cur = c.execute('''UPDATE promo_codes SET used_count = used_count + 1
                               WHERE code = ? AND active = 1 AND (max_uses <= 0 OR used_count < max_uses)
                               AND (expires_at IS NULL OR expires_at > ?)''', (code, now_iso()))
            if cur.rowcount == 0:
                c.rollback()
                return False, 'invalid', None
            c.commit()
        kind, value = row
        if kind == 'days':
            SubscriptionSystem.add_subscription(uid, 'daily', duration_seconds=value * 86400, plan=None)
        elif kind == 'points':
            ReferralSystem.add_points(uid, value, f'promo {code}')
        elif kind == 'percent':
            with db_conn() as c:
                c.execute("INSERT OR REPLACE INTO user_discounts (user_id, percent, code) VALUES (?,?,?)", (uid, value, code))
                c.commit()
        return True, kind, value

    @staticmethod
    def get_discount(uid):
        with db_conn() as c:
            row = c.execute("SELECT percent FROM user_discounts WHERE user_id = ?", (uid,)).fetchone()
        return row[0] if row else 0

    @staticmethod
    def list(limit=30):
        with db_conn() as c:
            return c.execute("SELECT code, kind, value, max_uses, used_count, expires_at, active FROM promo_codes ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()

    @staticmethod
    def deactivate(code):
        with db_conn() as c:
            cur = c.execute("UPDATE promo_codes SET active = 0 WHERE code = ?", (code.upper(),))
            c.commit()
            return cur.rowcount > 0


# ============================================
# الإحالة والنقاط
# ============================================
class ReferralSystem:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS referrals (
                id INTEGER PRIMARY KEY AUTOINCREMENT, referrer_id INTEGER NOT NULL,
                referred_id INTEGER UNIQUE NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('''CREATE TABLE IF NOT EXISTS user_points (
                user_id INTEGER PRIMARY KEY, points INTEGER DEFAULT 0, total_earned INTEGER DEFAULT 0,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('''CREATE TABLE IF NOT EXISTS referral_rewards (
                user_id INTEGER, tier INTEGER, granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (user_id, tier))''')
            c.commit()

    @staticmethod
    def get_or_create_user(uid):
        with db_conn() as c:
            c.execute("INSERT OR IGNORE INTO user_points (user_id, points) VALUES (?, 0)", (uid,))
            c.commit()
            return c.execute("SELECT points, total_earned FROM user_points WHERE user_id = ?", (uid,)).fetchone()

    @staticmethod
    def add_points(uid, points, reason=''):
        if not points:
            return
        earned = points if points > 0 else 0
        with db_conn() as c:
            c.execute('''INSERT INTO user_points (user_id, points, total_earned) VALUES (?, MAX(?,0), ?)
                         ON CONFLICT(user_id) DO UPDATE SET points = MAX(user_points.points + ?, 0),
                         total_earned = user_points.total_earned + ?, updated_at = CURRENT_TIMESTAMP''', (uid, points, earned, points, earned))
            c.commit()
        log_change("points", uid, f"{points} ({reason})")

    @staticmethod
    def get_points(uid):
        row = ReferralSystem.get_or_create_user(uid)
        return row[0] if row else 0

    @staticmethod
    def spend_points(uid, cost):
        with db_conn() as c:
            cur = c.execute("UPDATE user_points SET points = points - ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND points >= ?", (cost, uid, cost))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def add_referral(referrer_id, referred_id):
        try:
            with db_conn() as c:
                c.execute("INSERT INTO referrals (referrer_id, referred_id) VALUES (?, ?)", (referrer_id, referred_id))
                c.commit()
        except sqlite3.IntegrityError:
            return False, []
        ReferralSystem.add_points(referrer_id, SystemSettings.get('referral_points', 1), f"إحالة {referred_id}")
        return True, ReferralSystem.grant_tiers(referrer_id)

    @staticmethod
    def get_referral_count(uid):
        with db_conn() as c:
            return c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = ?", (uid,)).fetchone()[0]

    @staticmethod
    def grant_tiers(uid):
        count = ReferralSystem.get_referral_count(uid)
        granted = []
        for threshold, kind, value in REFERRAL_TIERS:
            if count < threshold:
                continue
            try:
                with db_conn() as c:
                    c.execute("INSERT INTO referral_rewards (user_id, tier) VALUES (?, ?)", (uid, threshold))
                    c.commit()
            except sqlite3.IntegrityError:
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
            reward = (f"{val} نقطة" if lang == 'ar' else f"{val} points") if kind == 'points' else \
                     (f"{val} يوم اشتراك" if lang == 'ar' else f"{val} day(s) subscription")
            lines.append(f"{'✅' if count >= th else '▫️'} {th} → {reward}")
        return "\n".join(lines)

    @staticmethod
    def get_referral_link(bot_username, uid):
        return f"https://t.me/{bot_username}?start=ref_{uid}"

    @staticmethod
    def leaderboard(kind='points', limit=10):
        with db_conn() as c:
            if kind == 'refs':
                return c.execute("SELECT referrer_id, COUNT(*) n FROM referrals GROUP BY referrer_id ORDER BY n DESC LIMIT ?", (limit,)).fetchall()
            return c.execute("SELECT user_id, total_earned FROM user_points WHERE total_earned > 0 ORDER BY total_earned DESC LIMIT ?", (limit,)).fetchall()


# ============================================
# الدعم
# ============================================
class SupportSystem:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS support_tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, username TEXT, subject TEXT,
                status TEXT DEFAULT 'open', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                admin_reply TEXT, replied_at TIMESTAMP)''')
            c.commit()

    @staticmethod
    def create_ticket(uid, username, subject, message):
        with db_conn() as c:
            cur = c.execute("INSERT INTO support_tickets (user_id, username, subject) VALUES (?, ?, ?)", (uid, username, f"{subject}: {message[:500]}"))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def add_reply(tid, reply):
        with db_conn() as c:
            c.execute("UPDATE support_tickets SET admin_reply=?, replied_at=CURRENT_TIMESTAMP, status='answered' WHERE id=?", (reply, tid))
            c.commit()
            row = c.execute("SELECT user_id FROM support_tickets WHERE id = ?", (tid,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def get_open():
        with db_conn() as c:
            return c.execute('''SELECT id, user_id, username, subject, created_at, status FROM support_tickets
                                WHERE status IN ('open','answered') ORDER BY created_at DESC LIMIT 30''').fetchall()


# ============================================
# الإشارات (سجل + نتائج + كود مخفي)
# ============================================
class SignalStore:
    COLS = ("id, user_id, symbol, candle, trade_time, decision, confidence, entry, sl, tp1, tp2, tp3, "
            "agreement, models_json, text, plan, lang, result, created_at, kind")

    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, symbol TEXT, candle TEXT, trade_time TEXT,
                decision TEXT, confidence INTEGER, entry REAL, sl REAL, tp1 REAL, tp2 REAL, tp3 REAL,
                agreement TEXT, models_json TEXT, text TEXT, plan TEXT, lang TEXT, result TEXT, result_at TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.commit()
        ensure_column(DB_NAME, 'signals', 'kind', "TEXT DEFAULT 'analysis'")
        for col, ddl in (('posted', 'INTEGER DEFAULT 0'), ('posted_at', 'TEXT'), ('auto_result', 'TEXT'), ('prompt_ver', 'TEXT'),
                         ('session_key', 'TEXT'), ('mode', 'TEXT'), ('hidden_code', 'TEXT'), ('source', "TEXT DEFAULT 'manual'")):
            ensure_column(DB_NAME, 'signals', col, ddl)

    @staticmethod
    def add(uid, symbol, frames, trade_time, p, agreement, models, text, plan, lang, kind='analysis'):
        with db_conn() as c:
            cur = c.execute('''INSERT INTO signals (user_id, symbol, candle, trade_time, decision, confidence, entry, sl,
                               tp1, tp2, tp3, agreement, models_json, text, plan, lang, kind, created_at)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, datetime('now'))''',
                            (uid, symbol, ','.join(frames), trade_time, p.get('decision'), p.get('confidence'),
                             p.get('entry'), p.get('sl'), p.get('tp1'), p.get('tp2'), p.get('tp3'), agreement,
                             json.dumps(models, ensure_ascii=False), text, plan, lang, kind))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get(sid):
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            row = c.execute(f"SELECT {SignalStore.COLS} FROM signals WHERE id = ?", (sid,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def last(uid):
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            row = c.execute(f"SELECT {SignalStore.COLS} FROM signals WHERE user_id = ? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def recent(uid, n=10):
        with db_conn() as c:
            return c.execute("SELECT id, symbol, decision, confidence, result, created_at, kind FROM signals WHERE user_id = ? ORDER BY id DESC LIMIT ?", (uid, n)).fetchall()

    @staticmethod
    def set_result(sid, uid, result):
        if result not in ('win', 'loss', 'draw'):
            return False
        with db_conn() as c:
            cur = c.execute("UPDATE signals SET result = ?, result_at = ? WHERE id = ? AND user_id = ?", (result, now_iso(), sid, uid))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def stats(uid=None, since_days=None):
        q = "SELECT COUNT(*), SUM(result='win'), SUM(result='loss'), SUM(result='draw') FROM signals WHERE 1=1"
        args = []
        if uid is not None:
            q += " AND user_id = ?"
            args.append(uid)
        if since_days is not None:
            q += " AND created_at >= datetime('now', ?)"
            args.append(f"-{int(since_days)} days")
        with db_conn() as c:
            t, w, l, d = c.execute(q, args).fetchone()
        w, l, d = w or 0, l or 0, d or 0
        wr = f"{w / (w + l) * 100:.0f}%" if (w + l) else "—"
        return {'total': t or 0, 'win': w, 'loss': l, 'draw': d, 'winrate': wr}

    @staticmethod
    def export_rows():
        with db_conn() as c:
            cur = c.execute("SELECT id, user_id, symbol, candle, trade_time, decision, confidence, entry, sl, tp1, tp2, tp3, agreement, plan, result, hidden_code, source, created_at FROM signals ORDER BY id")
            return [d[0] for d in cur.description], cur.fetchall()

    @staticmethod
    def tag(sid, **cols):
        allowed = {k: v for k, v in cols.items() if k in ('prompt_ver', 'session_key', 'mode', 'hidden_code', 'source')}
        if not allowed:
            return
        with db_conn() as c:
            c.execute(f"UPDATE signals SET {', '.join(k + ' = ?' for k in allowed)} WHERE id = ?", (*allowed.values(), sid))
            c.commit()

    @staticmethod
    def mark_posted(sid):
        with db_conn() as c:
            c.execute("UPDATE signals SET posted = 1, posted_at = ? WHERE id = ?", (now_iso(), sid))
            c.commit()

    @staticmethod
    def pending_eval():
        with db_conn() as c:
            return c.execute("""SELECT id, symbol, decision, entry, sl, tp1, tp2, tp3, created_at FROM signals
                                WHERE posted = 1 AND auto_result IS NULL AND created_at >= datetime('now', '-3 days')""").fetchall()

    @staticmethod
    def set_auto_result(sid, res):
        if res not in ('win', 'loss', 'expired'):
            return False
        with db_conn() as c:
            c.execute("UPDATE signals SET auto_result = ? WHERE id = ?", (res, sid))
            c.commit()
        return True

    @staticmethod
    def posted_ids(since_hours=None):
        q = "SELECT id FROM signals WHERE posted = 1"
        args = []
        if since_hours:
            q += " AND posted_at >= ?"
            args.append((datetime.now() - timedelta(hours=since_hours)).isoformat())
        with db_conn() as c:
            return [r[0] for r in c.execute(q, args).fetchall()]


def new_hidden_code():
    return 'AN-' + secrets.token_hex(5).upper()


# ============================================
# الاشتراكات
# ============================================
class SubscriptionSystem:
    @staticmethod
    def init_db():
        with db_conn(SUB_DB) as c:
            c.execute('''CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_name TEXT, language_code TEXT,
                is_bot BOOLEAN DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP, is_blocked BOOLEAN DEFAULT 0, blocked_reason TEXT)''')
            c.execute('''CREATE TABLE IF NOT EXISTS active_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, subscription_type TEXT NOT NULL,
                subscription_name TEXT NOT NULL, start_date TIMESTAMP NOT NULL, end_date TIMESTAMP,
                is_active BOOLEAN DEFAULT 1, added_by INTEGER, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('''CREATE TABLE IF NOT EXISTS usage_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, feature TEXT NOT NULL,
                count INTEGER DEFAULT 0, last_used TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, feature))''')
            c.commit()
        for col, ddl in (('plan', "TEXT DEFAULT 'pro'"), ('notified_3d', "INTEGER DEFAULT 0"),
                         ('notified_1d', "INTEGER DEFAULT 0"), ('notified_end', "INTEGER DEFAULT 0")):
            ensure_column(SUB_DB, 'active_subscriptions', col, ddl)

    @staticmethod
    def register_user(uid, username=None, first_name=None, last_name=None, language_code=None, is_bot=False):
        """يرجع True إذا كان المستخدم جديداً. التحديث الدوري لـ last_active مرة/دقيقة فقط لتخفيف الضغط"""
        if Cache.get(f"seen:{uid}") is not _MISS:
            return False
        with db_conn(SUB_DB) as c:
            exists = c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone()
            if exists:
                c.execute('''UPDATE users SET last_active = CURRENT_TIMESTAMP, username = COALESCE(?, username),
                             first_name = COALESCE(?, first_name) WHERE user_id = ?''', (username, first_name, uid))
            else:
                c.execute("INSERT INTO users (user_id, username, first_name, last_name, language_code, is_bot) VALUES (?,?,?,?,?,?)",
                          (uid, username, first_name, last_name, language_code, is_bot))
            c.commit()
        Cache.set(f"seen:{uid}", 1, 60)
        return not exists

    @staticmethod
    def add_subscription(uid, sub_type, added_by=ADMIN_ID, duration_seconds=None, plan=DEFAULT_PLAN, extend=True):
        """plan=None: يحافظ على الباقة الحالية (أو basic). extend=True: تمديد فوق المتبقي."""
        if sub_type not in SUBSCRIPTION_TYPES:
            return False, "نوع غير صالح"
        dur = duration_seconds if duration_seconds is not None else SUBSCRIPTION_TYPES[sub_type]['duration']
        now = datetime.now()
        with db_conn(SUB_DB) as c:
            if not c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone():
                c.execute("INSERT INTO users (user_id) VALUES (?)", (uid,))
            cur_row = c.execute('''SELECT id, end_date, plan FROM active_subscriptions
                                   WHERE user_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1''', (uid,)).fetchone()
            cur_valid, cur_end = False, None
            if cur_row:
                if cur_row[1] is None:
                    cur_valid = True
                else:
                    try:
                        cur_end = datetime.fromisoformat(cur_row[1])
                        cur_valid = cur_end > now
                    except ValueError:
                        pass
            if plan is None:
                plan = (cur_row[2] if cur_row and cur_valid and cur_row[2] else 'basic')
            base, lifetime_kept = now, False
            if extend and cur_valid:
                if cur_row[1] is None:
                    lifetime_kept = True
                elif cur_end:
                    base = cur_end
            end = None if (dur < 0 or lifetime_kept) else base + timedelta(seconds=dur)
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            name = 'مدى الحياة' if end is None else SUBSCRIPTION_TYPES[sub_type]['name']
            c.execute('''INSERT INTO active_subscriptions
                (user_id, subscription_type, subscription_name, start_date, end_date, is_active, added_by, plan)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)''',
                      (uid, sub_type if end else 'lifetime', name, now.isoformat(), end.isoformat() if end else None, added_by, plan))
            c.commit()
        Cache.delete(f"sub:{uid}")
        return True, {'name': name, 'end': end.isoformat() if end else None, 'plan': plan}

    @staticmethod
    def extend_days(uid, days, added_by=ADMIN_ID):
        return SubscriptionSystem.add_subscription(uid, 'daily', added_by, duration_seconds=int(days * 86400), plan=None)

    @staticmethod
    def check_subscription(uid):
        hit = Cache.get(f"sub:{uid}")
        if hit is not _MISS:
            return hit[0], hit[1], hit[2]
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = ?", (uid,)).fetchone()
                if row and row[0] == 1:
                    res = (False, "محظور", None)
                else:
                    row = c.execute('''SELECT subscription_type, subscription_name, start_date, end_date, plan
                                       FROM active_subscriptions WHERE user_id = ? AND is_active = 1
                                       ORDER BY id DESC LIMIT 1''', (uid,)).fetchone()
                    if not row:
                        res = (False, "لا اشتراك", None)
                    else:
                        sub_type, name, start, end, plan = row
                        expired = False
                        if end:
                            try:
                                expired = datetime.fromisoformat(end) < datetime.now()
                            except ValueError:
                                pass
                        res = (False, "انتهى", None) if expired else (True, name, {'type': sub_type, 'name': name, 'start': start, 'end': end, 'plan': plan or DEFAULT_PLAN})
            Cache.set(f"sub:{uid}", list(res), 10)
            return res
        except Exception as e:
            return False, str(e), None

    @staticmethod
    def is_blocked(uid):
        hit = Cache.get(f"blk:{uid}")
        if hit is not _MISS:
            return hit
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = ?", (uid,)).fetchone()
            v = bool(row and row[0])
        except Exception:
            v = False
        Cache.set(f"blk:{uid}", v, 15)
        return v

    @staticmethod
    def increment_usage(uid, feature):
        bg.submit(SubscriptionSystem._increment_usage_sync, uid, feature)

    @staticmethod
    def _increment_usage_sync(uid, feature):
        try:
            with db_conn(SUB_DB) as c:
                c.execute('''INSERT INTO usage_stats (user_id, feature, count) VALUES (?, ?, 1)
                             ON CONFLICT(user_id, feature) DO UPDATE SET count = usage_stats.count + 1, last_used = CURRENT_TIMESTAMP''', (uid, feature))
                c.commit()
        except Exception:
            pass

    @staticmethod
    def get_user_stats(uid):
        try:
            with db_conn(SUB_DB) as c:
                return dict(c.execute("SELECT feature, count FROM usage_stats WHERE user_id = ?", (uid,)).fetchall())
        except Exception:
            return {}

    @staticmethod
    def get_user_row(uid):
        with db_conn(SUB_DB) as c:
            return c.execute("SELECT user_id, username, first_name, created_at, last_active, is_blocked FROM users WHERE user_id = ?", (uid,)).fetchone()

    @staticmethod
    def get_all_users(limit=100):
        with db_conn(SUB_DB) as c:
            return c.execute('''SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active, u.is_blocked,
                                       a.subscription_name, a.end_date, a.plan
                                FROM users u LEFT JOIN active_subscriptions a ON u.user_id = a.user_id AND a.is_active = 1
                                ORDER BY u.created_at DESC LIMIT ?''', (limit,)).fetchall()

    @staticmethod
    def find_users(q, limit=15):
        q = q.strip().lstrip('@')
        with db_conn(SUB_DB) as c:
            base = '''SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active, u.is_blocked,
                             a.subscription_name, a.end_date, a.plan
                      FROM users u LEFT JOIN active_subscriptions a ON u.user_id = a.user_id AND a.is_active = 1 '''
            if q.isdigit():
                return c.execute(base + "WHERE u.user_id = ? LIMIT ?", (int(q), limit)).fetchall()
            like = f"%{q}%"
            return c.execute(base + "WHERE u.username LIKE ? OR u.first_name LIKE ? LIMIT ?", (like, like, limit)).fetchall()

    @staticmethod
    def display_name(uid, mask=True):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT username, first_name FROM users WHERE user_id = ?", (uid,)).fetchone()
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
                s['total_users'] = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                s['blocked_users'] = c.execute("SELECT COUNT(*) FROM users WHERE is_blocked = 1").fetchone()[0]
                s['active_users'] = c.execute('''SELECT COUNT(DISTINCT user_id) FROM active_subscriptions
                                                 WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?)''', (now_iso(),)).fetchone()[0]
        except Exception:
            pass
        return s

    @staticmethod
    def plan_counts():
        with db_conn(SUB_DB) as c:
            rows = c.execute('''SELECT COALESCE(plan,'pro'), COUNT(DISTINCT user_id) FROM active_subscriptions
                                WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?) GROUP BY 1''', (now_iso(),)).fetchall()
        return dict(rows)

    @staticmethod
    def new_users_by_day(days=7):
        with db_conn(SUB_DB) as c:
            rows = c.execute("SELECT date(created_at), COUNT(*) FROM users WHERE created_at >= date('now', ?) GROUP BY 1", (f"-{days - 1} days",)).fetchall()
        d = dict(rows)
        return [((datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d'),
                 d.get((datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d'), 0)) for i in range(days - 1, -1, -1)]

    @staticmethod
    def block_user(uid, reason=""):
        with db_conn(SUB_DB) as c:
            if not c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone():
                c.execute("INSERT INTO users (user_id) VALUES (?)", (uid,))
            c.execute("UPDATE users SET is_blocked = 1, blocked_reason = ? WHERE user_id = ?", (reason, uid))
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            c.commit()
        Cache.delete(f"blk:{uid}")
        Cache.delete(f"sub:{uid}")
        return True

    @staticmethod
    def unblock_user(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE users SET is_blocked = 0, blocked_reason = NULL WHERE user_id = ?", (uid,))
            c.commit()
        Cache.delete(f"blk:{uid}")
        Cache.delete(f"sub:{uid}")
        return True

    @staticmethod
    def revoke_subscription(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            c.commit()
        Cache.delete(f"sub:{uid}")
        return True

    @staticmethod
    def audience_ids(aud):
        now = now_iso()
        active = "SELECT DISTINCT user_id FROM active_subscriptions WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?)"
        with db_conn(SUB_DB) as c:
            if aud == 'subscribed':
                rows = c.execute(f"SELECT user_id FROM users WHERE is_blocked = 0 AND user_id IN ({active})", (now,)).fetchall()
            elif aud == 'expired':
                rows = c.execute(f'''SELECT user_id FROM users WHERE is_blocked = 0
                                     AND user_id IN (SELECT user_id FROM active_subscriptions)
                                     AND user_id NOT IN ({active})''', (now,)).fetchall()
            elif aud == 'none':
                rows = c.execute("SELECT user_id FROM users WHERE is_blocked = 0 AND user_id NOT IN (SELECT user_id FROM active_subscriptions)").fetchall()
            else:
                rows = c.execute("SELECT user_id FROM users WHERE is_blocked = 0").fetchall()
        return [r[0] for r in rows]


# ============================================
# إعدادات المستخدم (قاعدة البيانات الرئيسية)
# ============================================
USER_COLS = ("candle", "trade_time", "chat_context", "country_timezone", "lang", "analysis_mode", "capital", "risk_pct")


def ensure_main_user(uid):
    with db_conn() as c:
        c.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (uid,))
        c.commit()


def save_user_setting(uid, col, val):
    if col not in USER_COLS:
        raise ValueError("عمود غير مسموح")
    ensure_main_user(uid)
    with db_conn() as c:
        c.execute(f"UPDATE users SET {col} = ? WHERE user_id = ?", (val, uid))
        c.commit()
    Cache.delete(f"us:{uid}")
    Cache.delete(f"risk:{uid}")
    if col == 'lang':
        Cache.delete(f"lang:{uid}")


def get_user_setting(uid):
    hit = Cache.get(f"us:{uid}")
    if hit is not _MISS:
        return dict(hit)
    d = {'candle': 'M1', 'trade_time': TRADE_TIMES[0], 'country_timezone': 'Asia/Gaza', 'lang': 'ar',
         'analysis_mode': 'normal', 'trial_used': 0}
    try:
        with db_conn() as c:
            row = c.execute("SELECT candle, trade_time, country_timezone, lang, analysis_mode, trial_used FROM users WHERE user_id = ?", (uid,)).fetchone()
        if row:
            for k, v in zip(('candle', 'trade_time', 'country_timezone', 'lang', 'analysis_mode', 'trial_used'), row):
                if v is not None:
                    d[k] = v
    except Exception:
        pass
    Cache.set(f"us:{uid}", d, 20)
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


def trial_left(uid):
    total = SystemSettings.get('trial_analyses', 0) or 0
    return max(0, total - (get_user_setting(uid)['trial_used'] or 0))


def consume_trial(uid):
    ensure_main_user(uid)
    with db_conn() as c:
        c.execute("UPDATE users SET trial_used = COALESCE(trial_used,0) + 1 WHERE user_id = ?", (uid,))
        c.commit()
    Cache.delete(f"us:{uid}")


def get_risk_profile(uid):
    hit = Cache.get(f"risk:{uid}")
    if hit is not _MISS:
        return tuple(hit)
    res = (None, 1.0)
    try:
        with db_conn() as c:
            row = c.execute("SELECT capital, risk_pct FROM users WHERE user_id = ?", (uid,)).fetchone()
        if row and row[0]:
            res = (float(row[0]), float(row[1] or 1))
    except Exception:
        pass
    Cache.set(f"risk:{uid}", list(res), 60)
    return res


# ============================================
# الصلاحيات والحدود
# ============================================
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
        return det.get('plan') or DEFAULT_PLAN
    return 'trial' if trial_left(uid) > 0 else None


def analysis_access(uid, kind='analysis'):
    """(ok, reason, info)  kind: analysis (تحليل صورة) | rec (توصية)"""
    feat_limit = 'analyses' if kind == 'analysis' else 'recs'
    feat_use = 'analysis' if kind == 'analysis' else 'rec'
    if Admins.is_admin(uid):
        return True, None, {'plan': 'vip', 'trial': False}
    if SubscriptionSystem.is_blocked(uid):
        return False, 'blocked', {}
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        plan = det.get('plan') or DEFAULT_PLAN
        limit = plan_limit(plan, feat_limit)
        if limit >= 0 and Usage.today(uid, feat_use) >= limit:
            return False, 'daily_limit', {'plan': plan, 'limit': limit}
        return True, None, {'plan': plan, 'trial': False}
    if kind == 'rec':      # التوصيات للمشتركين فقط
        return False, 'sub_required', {}
    if SystemSettings.get('analysis_requires_subscription', 1) == 0:
        return True, None, {'plan': 'trial', 'trial': False}
    if trial_left(uid) > 0:
        return True, None, {'plan': 'trial', 'trial': True}
    return False, ('trial_over' if (SystemSettings.get('trial_analyses', 0) or 0) > 0 else 'sub_required'), {}


def chat_access(uid):
    if Admins.is_admin(uid):
        return True, None, {'plan': 'vip', 'limit': -1, 'free': False}
    if SubscriptionSystem.is_blocked(uid):
        return False, 'blocked', {}
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        plan = det.get('plan') or DEFAULT_PLAN
        limit = plan_limit(plan, 'chat')
        if limit >= 0 and Usage.today(uid, 'chat') >= limit:
            return False, 'chat_limit', {'limit': limit}
        return True, None, {'plan': plan, 'limit': limit, 'free': False}
    limit = SystemSettings.get('limit_free_chat', 0) or 0
    if limit <= 0:
        return False, 'chat_only_sub', {}
    if Usage.today(uid, 'chat') >= limit:
        return False, 'chat_limit', {'limit': limit}
    return True, None, {'plan': 'free', 'limit': limit, 'free': True}


class RateLimiter:
    def is_allowed(self, uid, limit=None):
        if Admins.is_owner(uid):
            return True
        limit = limit or SystemSettings.get('rate_limit_per_minute', 30)
        return Cache.incr_window(f"rl:{uid}:{int(time.time() // 60)}", 70) <= limit

    def cleanup(self):
        Cache.cleanup()


rate_limiter = RateLimiter()


class ActivationGuard:
    """5 محاولات خاطئة خلال 10 دقائق ⇒ قفل 10 دقائق"""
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


# ============================================
# أعلام الميزات (Feature Flags)
# ============================================
ALL_PLAN_KEYS = ['basic', 'pro', 'vip', 'trial']
FLAG_DEFS = {
    'chat': ('💬 الدردشة', 'all'),
    'calc': ('🧮 حاسبة الحجم', 'all'),
    'redeem': ('🎁 استبدال النقاط', 'all'),
    'leaderboard': ('🏆 المتصدرون', 'all'),
    'draw_levels': ('🖼 رسم المستويات', 'pro,vip'),
    'news_alerts': ('📰 تحذيرات الأخبار', 'all'),
    'market_data': ('📡 بيانات السوق الفعلية', 'all'),
    'no_trade_filter': ('🚫 فلتر عدم التداول', 'all'),
    'auto_signals': ('🤖 التوصية الآلية', 'pro,vip'),
    'store': ('🛒 المتجر', 'all'),
}


class Flags:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS feature_flags (
                key TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, plans TEXT DEFAULT 'all', rollout INTEGER DEFAULT 100)''')
            c.execute('''CREATE TABLE IF NOT EXISTS feature_flag_users (key TEXT, user_id INTEGER, state TEXT, PRIMARY KEY (key, user_id))''')
            for k, (_label, plans) in FLAG_DEFS.items():
                c.execute("INSERT OR IGNORE INTO feature_flags (key, enabled, plans, rollout) VALUES (?, 1, ?, 100)", (k, plans))
            c.commit()

    @staticmethod
    def load_all():
        if Cache.get("flag:__all") is not _MISS:
            return
        with db_conn() as c:
            rows = c.execute("SELECT key, enabled, plans, rollout FROM feature_flags").fetchall()
        for k, e, p, r in rows:
            Cache.set(f"flag:{k}", {'enabled': bool(e), 'plans': p or '', 'rollout': r}, 15)
        Cache.set("flag:__all", 1, 15)

    @staticmethod
    def preload_user(uid):
        if Cache.get(f"flagu:__all:{uid}") is not _MISS:
            return
        with db_conn() as c:
            rows = dict(c.execute("SELECT key, state FROM feature_flag_users WHERE user_id = ?", (uid,)).fetchall())
        for k in FLAG_DEFS:
            Cache.set(f"flagu:{k}:{uid}", rows.get(k), 15)
        Cache.set(f"flagu:__all:{uid}", 1, 15)

    @staticmethod
    def get(key):
        hit = Cache.get(f"flag:{key}")
        if hit is not _MISS:
            return hit
        with db_conn() as c:
            row = c.execute("SELECT enabled, plans, rollout FROM feature_flags WHERE key = ?", (key,)).fetchone()
        val = {'enabled': bool(row[0]), 'plans': row[1] or '', 'rollout': row[2]} if row else None
        Cache.set(f"flag:{key}", val, 15)
        return val

    @staticmethod
    def override(key, uid):
        hit = Cache.get(f"flagu:{key}:{uid}")
        if hit is not _MISS:
            return hit
        with db_conn() as c:
            row = c.execute("SELECT state FROM feature_flag_users WHERE key = ? AND user_id = ?", (key, uid)).fetchone()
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
        r = f['rollout']
        if r < 100 and int(hashlib.sha256(f"{key}:{uid}".encode()).hexdigest(), 16) % 100 >= r:
            return False
        return True

    @staticmethod
    def set(key, enabled=None, plans=None, rollout=None):
        if key not in FLAG_DEFS:
            return False
        with db_conn() as c:
            if enabled is not None:
                c.execute("UPDATE feature_flags SET enabled = ? WHERE key = ?", (1 if enabled else 0, key))
            if plans is not None:
                c.execute("UPDATE feature_flags SET plans = ? WHERE key = ?", (plans, key))
            if rollout is not None:
                c.execute("UPDATE feature_flags SET rollout = ? WHERE key = ?", (max(0, min(100, int(rollout))), key))
            c.commit()
        Cache.delete(f"flag:{key}")
        return True

    @staticmethod
    def set_user(key, uid, state):
        if key not in FLAG_DEFS or state not in ('allow', 'deny', 'clear'):
            return False
        with db_conn() as c:
            if state == 'clear':
                c.execute("DELETE FROM feature_flag_users WHERE key = ? AND user_id = ?", (key, uid))
            else:
                c.execute("INSERT OR REPLACE INTO feature_flag_users (key, user_id, state) VALUES (?, ?, ?)", (key, uid, state))
            c.commit()
        Cache.delete(f"flagu:{key}:{uid}")
        return True

    @staticmethod
    def list():
        with db_conn() as c:
            rows = c.execute("SELECT key, enabled, plans, rollout FROM feature_flags").fetchall()
            ov = dict(c.execute("SELECT key, COUNT(*) FROM feature_flag_users GROUP BY key").fetchall())
        return [{'key': k, 'label': FLAG_DEFS.get(k, (k,))[0], 'enabled': bool(e), 'plans': p, 'rollout': r, 'overrides': ov.get(k, 0)}
                for k, e, p, r in rows if k in FLAG_DEFS]

    @staticmethod
    def plans_set(plans):
        return set(ALL_PLAN_KEYS) if plans == 'all' else {p for p in plans.split(',') if p}

    @staticmethod
    def toggle_plan(key, plan):
        f = Flags.get(key)
        if not f or plan not in ALL_PLAN_KEYS:
            return False
        cur = Flags.plans_set(f['plans'])
        cur ^= {plan}
        Flags.set(key, plans='all' if cur == set(ALL_PLAN_KEYS) else ','.join(p for p in ALL_PLAN_KEYS if p in cur))
        return True


# ============================================
# اعتماد النشر بالقناة
# ============================================
class PendingPosts:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS pending_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id INTEGER, text TEXT, status TEXT DEFAULT 'pending',
                created_at TEXT, decided_by INTEGER, decided_at TEXT)''')
            c.commit()

    @staticmethod
    def create(signal_id, text):
        with db_conn() as c:
            cur = c.execute("INSERT INTO pending_posts (signal_id, text, created_at) VALUES (?, ?, ?)", (signal_id, text, now_iso()))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get(pid):
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT * FROM pending_posts WHERE id = ?", (pid,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def decide(pid, admin_id, status):
        cutoff = (datetime.now() - timedelta(minutes=SystemSettings.get('approval_ttl_min', 15))).isoformat()
        q = "UPDATE pending_posts SET status = ?, decided_by = ?, decided_at = ? WHERE id = ? AND status = 'pending'"
        args = [status, admin_id, now_iso(), pid]
        if status == 'approved':
            q += " AND created_at >= ?"
            args.append(cutoff)
        with db_conn() as c:
            cur = c.execute(q, args)
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def expire_old():
        cutoff = (datetime.now() - timedelta(minutes=SystemSettings.get('approval_ttl_min', 15))).isoformat()
        with db_conn() as c:
            cur = c.execute("UPDATE pending_posts SET status = 'expired', decided_at = ? WHERE status = 'pending' AND created_at < ?", (now_iso(), cutoff))
            c.commit()
            return cur.rowcount

    @staticmethod
    def list_pending():
        with db_conn() as c:
            return c.execute("SELECT id, signal_id, text, created_at FROM pending_posts WHERE status = 'pending' ORDER BY id DESC LIMIT 20").fetchall()


# ============================================
# قوالب الإذاعة + الإذاعة المجدولة
# ============================================
DEFAULT_BC_TEMPLATES = {
    'renew': ("🔁 تجديد", "⏰ **تذكير بالتجديد**\n\nاشتراكك قد ينتهي قريباً. جدّد الآن عبر /activate لتستمر بالحصول على التحليلات دون انقطاع."),
    'offer': ("🔥 عرض", "🔥 **عرض خاص!**\n\nخصم لفترة محدودة على الاشتراكات. تواصل مع الدعم للاستفادة."),
    'maint': ("🛠 صيانة", "🛠 **إشعار صيانة**\n\nسيتم إجراء صيانة قصيرة للبوت. نعتذر عن أي إزعاج."),
}


def parse_when(text, tzname='UTC', now_utc=None):
    """+30m / +2h / +1d — HH:MM — YYYY-MM-DD HH:MM  ⇒ UTC naive datetime أو None"""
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
        return now_utc + (timedelta(minutes=n) if u == 'm' else timedelta(hours=n) if u == 'h' else timedelta(days=n))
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
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS bc_templates (key TEXT PRIMARY KEY, title TEXT, body TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('''CREATE TABLE IF NOT EXISTS scheduled_broadcasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_at TEXT NOT NULL, audience TEXT, text TEXT, photo TEXT,
                buttons TEXT, created_by INTEGER, status TEXT DEFAULT 'pending', result TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            for k, (t, body) in DEFAULT_BC_TEMPLATES.items():
                c.execute("INSERT OR IGNORE INTO bc_templates (key, title, body) VALUES (?, ?, ?)", (k, t, body))
            c.commit()

    @staticmethod
    def templates():
        with db_conn() as c:
            return c.execute("SELECT key, title, body FROM bc_templates ORDER BY key").fetchall()

    @staticmethod
    def get_template(key):
        with db_conn() as c:
            return c.execute("SELECT key, title, body FROM bc_templates WHERE key = ?", (key,)).fetchone()

    @staticmethod
    def save_template(key, title, body):
        if not re.fullmatch(r'[a-z0-9_]{1,20}', key or '') or not body:
            return False
        with db_conn() as c:
            c.execute("INSERT INTO bc_templates (key, title, body) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                      "title = COALESCE(NULLIF(excluded.title, ''), bc_templates.title), body = excluded.body, updated_at = CURRENT_TIMESTAMP",
                      (key, title or '', body))
            c.execute("UPDATE bc_templates SET title = key WHERE key = ? AND (title IS NULL OR title = '')", (key,))
            c.commit()
        return True

    @staticmethod
    def delete_template(key):
        with db_conn() as c:
            cur = c.execute("DELETE FROM bc_templates WHERE key = ?", (key,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def schedule(run_at_utc, audience, text, photo, buttons, by):
        with db_conn() as c:
            cur = c.execute("INSERT INTO scheduled_broadcasts (run_at, audience, text, photo, buttons, created_by) VALUES (?,?,?,?,?,?)",
                            (run_at_utc.isoformat(), audience, text, photo, json.dumps(buttons or []), by))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def list_pending():
        with db_conn() as c:
            return c.execute("SELECT id, run_at, audience, text, photo, buttons, created_by FROM scheduled_broadcasts WHERE status = 'pending' ORDER BY run_at").fetchall()

    @staticmethod
    def cancel(bid):
        with db_conn() as c:
            cur = c.execute("UPDATE scheduled_broadcasts SET status = 'cancelled' WHERE id = ? AND status = 'pending'", (bid,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def claim_due(now_utc=None):
        now = (now_utc or datetime.now(timezone.utc).replace(tzinfo=None)).isoformat()
        out = []
        with db_conn() as c:
            for row in c.execute("SELECT id, audience, text, photo, buttons, created_by FROM scheduled_broadcasts WHERE status = 'pending' AND run_at <= ?", (now,)).fetchall():
                cur = c.execute("UPDATE scheduled_broadcasts SET status = 'running' WHERE id = ? AND status = 'pending'", (row[0],))
                if cur.rowcount:
                    out.append(row)
            c.commit()
        return out

    @staticmethod
    def finish(bid, result):
        with db_conn() as c:
            c.execute("UPDATE scheduled_broadcasts SET status = 'sent', result = ? WHERE id = ?", (result, bid))
            c.commit()


# ============================================
# أدوات النص وتيليجرام (HTML آمن)
# ============================================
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


class MsgLog:
    """يسجّل رسائل البوت (قناة/مجموعة/خاص) لأمر /clear"""
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS bot_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL,
                         message_id INTEGER NOT NULL, kind TEXT DEFAULT 'misc', ref_id INTEGER, created_at TEXT, UNIQUE (chat_id, message_id))''')
            c.commit()

    @staticmethod
    def add(chat_id, message_id, kind='misc', ref_id=None):
        bg.submit(MsgLog._add_sync, chat_id, message_id, kind, ref_id)

    @staticmethod
    def _add_sync(chat_id, message_id, kind='misc', ref_id=None):
        try:
            with db_conn() as c:
                c.execute("INSERT OR IGNORE INTO bot_messages (chat_id, message_id, kind, ref_id, created_at) VALUES (?,?,?,?,?)",
                          (str(chat_id), int(message_id), kind, ref_id, utc_now_txt()))
                c.commit()
        except Exception:
            pass

    @staticmethod
    def list(chat_id, kind=None, older_than_hours=None, limit=500):
        q, args = "SELECT message_id, ref_id FROM bot_messages WHERE chat_id = ?", [str(chat_id)]
        if kind:
            q += " AND kind = ?"
            args.append(kind)
        if older_than_hours is not None:
            q += " AND created_at < ?"
            args.append((datetime.now(timezone.utc) - timedelta(hours=older_than_hours)).strftime('%Y-%m-%d %H:%M:%S'))
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with db_conn() as c:
            return c.execute(q, args).fetchall()

    @staticmethod
    def remove(chat_id, message_id):
        with db_conn() as c:
            c.execute("DELETE FROM bot_messages WHERE chat_id = ? AND message_id = ?", (str(chat_id), int(message_id)))
            c.commit()


async def _safe_reply(message, text, **kw):
    kw.pop('parse_mode', None)
    chunks = split_text(text)
    last = None
    for i, ch in enumerate(chunks):
        k = dict(kw) if i == len(chunks) - 1 else {a: b for a, b in kw.items() if a != 'reply_markup'}
        try:
            last = await message.reply_text(md_to_html(ch), parse_mode=ParseMode.HTML, **k)
        except BadRequest:
            last = await message.reply_text(strip_md(ch), **k)
        if last is not None:
            MsgLog.add(last.chat_id, last.message_id, 'bot')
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


async def _deliver(message, wait_msg, text, markup=None):
    chunks = split_text(text)
    for i, ch in enumerate(chunks):
        mk = markup if i == len(chunks) - 1 else None
        if i == 0 and wait_msg is not None:
            if await _safe_edit(wait_msg, ch, reply_markup=mk):
                continue
        await _safe_reply(message, ch, reply_markup=mk)


async def _send(bot, chat_id, text, kind=None, ref_id=None, **kw):
    kw.pop('parse_mode', None)
    try:
        m = await bot.send_message(chat_id=chat_id, text=md_to_html(text), parse_mode=ParseMode.HTML, **kw)
    except BadRequest:
        m = await bot.send_message(chat_id=chat_id, text=strip_md(text), **kw)
    if kind and m is not None:
        MsgLog.add(m.chat_id, m.message_id, kind, ref_id)
    return m


async def notify_admins(bot, text, perm=None, **kw):
    for aid in Admins.all_ids():
        if perm and not Admins.has_perm(aid, perm):
            continue
        try:
            await _send(bot, aid, text, **kw)
        except Exception:
            pass


# ============================================
# أدوات الأرقام والصور
# ============================================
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


def fmt_price(x):
    if x is None:
        return '—'
    return f"{x:.5f}".rstrip('0').rstrip('.') if abs(x) < 100 else f"{x:.2f}"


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


# ============================================
# تسخين الكاش لكل تحديث (يعمل في خيط منفصل فلا يحجب الحلقة)
# ============================================
def warm_user(uid, username=None, first_name=None, last_name=None, language_code=None, is_bot=False):
    """يملأ كاش كل ما تحتاجه معالجات هذا المستخدم باستعلامات قليلة، لتصبح قراءات المعالج من الذاكرة"""
    if Cache.get(f"warm:{uid}") is not _MISS:
        return
    SystemSettings.load_all()
    Flags.load_all()
    if uid:
        SubscriptionSystem.register_user(uid, username, first_name, last_name, language_code, is_bot)
        Admins.is_admin(uid)
        SubscriptionSystem.is_blocked(uid)
        SubscriptionSystem.check_subscription(uid)
        get_user_setting(uid)
        get_lang(uid)
        Flags.preload_user(uid)
        for f in ('analysis', 'rec', 'chat'):
            Usage.today(uid, f)
    Cache.set(f"warm:{uid}", 1, 5)


async def warm_cache(update, context):
    u = update.effective_user
    if not u:
        return
    await adb(warm_user, u.id, u.username, u.first_name, u.last_name, u.language_code, u.is_bot)


# ============================================
# جلسة السوق + تحذيرات الجلسة
# ============================================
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
        return {'session': SESSION_NAMES[s][i], 'volatility': VOL_NAMES[v][i], 'utc_time': utc.strftime('%H:%M UTC'),
                'local_time': datetime.now(tz).strftime('%H:%M'), 'utc_hour': h, 'key': s}
    except Exception:
        return {'session': 'عالمية', 'volatility': 'متوسطة', 'utc_time': '--:--', 'local_time': '--:--', 'utc_hour': 12, 'key': 'global'}


def session_warnings(lang='ar', now=None, symbol=''):
    s_up = (symbol or '').upper()
    if 'OTC' in s_up or s_up == 'CHART':
        return []
    now = now or datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour + now.minute / 60
    ar = lang != 'en'
    out = []
    if wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 22):
        return ["🕳 السوق الحقيقي مغلق (عطلة الأسبوع) — بيانات OTC قد تكون غير موثوقة." if ar else "🕳 The real market is closed (weekend) — OTC data may be unreliable."]
    jpy_like = any(x in symbol.upper() for x in ('JPY', 'AUD', 'NZD', 'NIKKEI'))
    if (h >= 22 or h < 6) and not jpy_like:
        out.append("😴 جلسة هادئة (سيولة منخفضة وحركة عشوائية) — خفّض الثقة أو انتظر." if ar else "😴 Quiet session (thin liquidity, choppy) — lower confidence or wait.")
    if 7 <= h < 7.5:
        out.append("🔔 افتتاح لندن: تذبذب وكسر وهمي شائع في أول 30 دقيقة." if ar else "🔔 London open: whipsaws are common in the first 30 min.")
    if 13 <= h < 13.75:
        out.append("🔔 افتتاح نيويورك: تقلب حاد وسحب سيولة محتمل." if ar else "🔔 New York open: sharp volatility and liquidity sweeps likely.")
    if 16 <= h < 17:
        out.append("🔔 إغلاق لندن: انعكاسات وتصفية مراكز محتملة." if ar else "🔔 London close: reversals and position squaring likely.")
    if 21.5 <= h < 22:
        out.append("🔔 إغلاق نيويورك: سيولة ضعيفة وفروقات سعرية واسعة." if ar else "🔔 New York close: thin liquidity and wide spreads.")
    return out


# ============================================
# الأخبار الاقتصادية (ForexFactory — مجاني)
# ============================================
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
    if any(k in s for k in ('GOLD', 'SILVER', 'OIL', 'NATURAL', 'S&P', 'DOW', 'NASDAQ', 'APPLE', 'AMAZON', 'GOOGLE',
                            'FACEBOOK', 'MICROSOFT', 'TESLA', 'NETFLIX', 'INTEL')):
        cur.add('USD')
    if any(k in s for k in ('DAX', 'CAC')):
        cur.add('EUR')
    if 'FTSE' in s:
        cur.add('GBP')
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
    return [tr('news_warn', lang, cur=e['cur'], title=e['title'], m=e['minutes']) if e['minutes'] >= 0
            else tr('news_past', lang, cur=e['cur'], title=e['title'], m=-e['minutes']) for e in events]


def high_impact_events(window_min=60, events=None, now=None):
    """كل أخبار التأثير العالي القادمة خلال window_min (للنشر بالمجموعة) — بمفتاح فريد لكل خبر"""
    events = events if events is not None else fetch_news()
    now = now or datetime.now(timezone.utc)
    out = []
    for ev in events or []:
        try:
            if str(ev.get('impact', '')).lower() != 'high':
                continue
            dt = datetime.fromisoformat(str(ev['date']).replace('Z', '+00:00')).astimezone(timezone.utc)
            delta = (dt - now).total_seconds() / 60
            if 0 <= delta <= window_min:
                key = hashlib.sha1(f"{ev.get('date')}|{ev.get('country')}|{ev.get('title')}".encode()).hexdigest()[:20]
                out.append({'key': key, 'title': ev.get('title', ''), 'cur': ev.get('country', ''), 'dt': dt, 'minutes': int(delta),
                            'forecast': ev.get('forecast') or '—', 'previous': ev.get('previous') or '—'})
        except Exception:
            continue
    return sorted(out, key=lambda e: e['dt'])


# ============================================
# بيانات السوق الفعلية (Yahoo بلا مفتاح / Twelve Data بمفتاح مجاني)
# ============================================
ASSET_MAP = {
    "EUR/USD (OTC)": ("EURUSD=X", "EUR/USD"), "GBP/USD (OTC)": ("GBPUSD=X", "GBP/USD"), "USD/JPY (OTC)": ("JPY=X", "USD/JPY"),
    "USD/CHF (OTC)": ("CHF=X", "USD/CHF"), "AUD/USD (OTC)": ("AUDUSD=X", "AUD/USD"), "USD/CAD (OTC)": ("CAD=X", "USD/CAD"),
    "NZD/USD (OTC)": ("NZDUSD=X", "NZD/USD"), "EUR/GBP (OTC)": ("EURGBP=X", "EUR/GBP"), "EUR/JPY (OTC)": ("EURJPY=X", "EUR/JPY"),
    "GBP/JPY (OTC)": ("GBPJPY=X", "GBP/JPY"), "EUR/CHF (OTC)": ("EURCHF=X", "EUR/CHF"), "AUD/JPY (OTC)": ("AUDJPY=X", "AUD/JPY"),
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
FX_CCY = KNOWN_CCY | {'TRY', 'MXN', 'ZAR', 'SGD', 'HKD', 'NOK', 'SEK', 'PLN'}
CRYPTO_CCY = {'BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'ADA', 'DOGE', 'LTC'}
YAHOO_INTERVAL = {'S5': ('1m', '1d', 1), 'S10': ('1m', '1d', 1), 'S15': ('1m', '1d', 1), 'S30': ('1m', '1d', 1),
                  'M1': ('1m', '1d', 1), 'M2': ('2m', '1d', 1), 'M3': ('1m', '1d', 3), 'M5': ('5m', '5d', 1),
                  'M10': ('5m', '5d', 2), 'M15': ('15m', '5d', 1), 'M30': ('30m', '5d', 1), 'H1': ('60m', '1mo', 1),
                  'H4': ('60m', '1mo', 4), 'D1': ('1d', '6mo', 1), 'W1': ('1wk', '2y', 1)}
TWELVE_INTERVAL = {'S5': ('1min', 1), 'S10': ('1min', 1), 'S15': ('1min', 1), 'S30': ('1min', 1), 'M1': ('1min', 1),
                   'M2': ('1min', 2), 'M3': ('1min', 3), 'M5': ('5min', 1), 'M10': ('5min', 2), 'M15': ('15min', 1),
                   'M30': ('30min', 1), 'H1': ('1h', 1), 'H4': ('4h', 1), 'D1': ('1day', 1), 'W1': ('1week', 1)}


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
    cs = candles[len(candles) % n:]
    out = []
    for i in range(0, len(cs), n):
        g = cs[i:i + n]
        out.append({'t': g[0]['t'], 'o': g[0]['o'], 'h': max(x['h'] for x in g), 'l': min(x['l'] for x in g), 'c': g[-1]['c']})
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
            out.append({'t': int(t), 'o': float(v['open']), 'h': float(v['high']), 'l': float(v['low']), 'c': float(v['close'])})
        except (KeyError, ValueError, TypeError):
            continue
    return out


def _fetch_yahoo(ysym, frame):
    from urllib.parse import quote
    itv, rng, agg = YAHOO_INTERVAL.get(frame, ('1m', '1d', 1))
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(ysym, safe='')}",
                     params={'interval': itv, 'range': rng}, headers={'User-Agent': 'Mozilla/5.0'}, timeout=8)
    return aggregate_candles(parse_yahoo(r.json()), agg) if r.status_code == 200 else None


def _fetch_twelve(tsym, frame, key):
    itv, agg = TWELVE_INTERVAL.get(frame, ('1min', 1))
    r = requests.get("https://api.twelvedata.com/time_series", params={'symbol': tsym, 'interval': itv, 'outputsize': 500, 'apikey': key}, timeout=8)
    return aggregate_candles(parse_twelve(r.json()), agg) if r.status_code == 200 else None


def fetch_candles(symbol, frame='M1', limit=150):
    """شموع حقيقية من الأقدم للأحدث أو None (كاش 20 ثانية)"""
    ms = resolve_market_symbol(symbol)
    if not ms:
        return None
    ck = f"cnd:{symbol}:{frame}"
    hit = Cache.get(ck)
    if hit is not _MISS:
        return hit[-limit:] if hit else None
    provider, key = os.environ.get('MARKET_PROVIDER', 'auto'), os.environ.get('TWELVEDATA_KEY')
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
    return [max(c[i]['h'] - c[i]['l'], abs(c[i]['h'] - c[i - 1]['c']), abs(c[i]['l'] - c[i - 1]['c'])) for i in range(1, len(c))]


def atr(candles, n=14):
    t = _tr_list(candles)
    return sum(t[-n:]) / len(t[-n:]) if t else None


def market_context(candles):
    if not candles or len(candles) < 20:
        return None
    last = candles[-1]['c']
    a = atr(candles, 14)
    t = _tr_list(candles)
    long_atr = sum(t[-60:]) / len(t[-60:]) if t else None
    return {'last': last, 'atr': a, 'atr_pct': (a / last * 100) if a and last else None,
            'atr_ratio': (a / long_atr) if a and long_atr else None,
            'hi': max(x['h'] for x in candles[-50:]), 'lo': min(x['l'] for x in candles[-50:]), 'asof': candles[-1]['t']}


def price_check(read_price, ctx):
    if read_price is None or not ctx:
        return None
    dev = abs(read_price - ctx['last'])
    tol = max(ctx['last'] * 0.0035, 3 * (ctx['atr'] or 0))
    return {'ok': dev <= tol, 'dev': dev, 'dev_pct': dev / ctx['last'] * 100, 'last': ctx['last']}


def entry_far(entry, ctx):
    return bool(entry is not None and ctx and abs(entry - ctx['last']) > max(4 * (ctx['atr'] or 0), ctx['last'] * 0.005))


def market_prompt_line(ctx):
    if not ctx:
        return ''
    return (f"\n📡 **بيانات السوق الفعلية (موثوقة ومحسوبة بالكود):** آخر سعر {fmt_price(ctx['last'])} | ATR(14)={fmt_price(ctx['atr'])} "
            f"({ctx['atr_pct']:.3f}%) | أعلى/أدنى آخر 50 شمعة: {fmt_price(ctx['hi'])}/{fmt_price(ctx['lo'])}. "
            f"استخدمها لمعايرة محور السعر وواقعية الوقف والأهداف؛ وإن تعارضت مع الصورة فاذكر ذلك صراحة ولا تخترع.")


# ============================================
# رسم الشارت محلياً (بدل TradingView) — شموع + EMA + محور سعر
# ============================================
def _ema(vals, n):
    k, e, out = 2 / (n + 1), vals[0], []
    for v in vals:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def download_chart(symbol, candle="M1"):
    """يرسم شارتاً داكناً من بيانات حقيقية مجانية. يرجع مسار PNG أو None"""
    candles = fetch_candles(symbol, candle, limit=120)
    if not candles or len(candles) < 20:
        log.warning("download_chart: no candles for %s %s", symbol, candle)
        return None
    try:
        from matplotlib.figure import Figure
        from matplotlib.patches import Rectangle
        n = len(candles)
        fig = Figure(figsize=(12, 7), dpi=110, facecolor='#0e1117')
        ax = fig.add_subplot(111, facecolor='#0e1117')
        up, dn = '#26a69a', '#ef5350'
        for i, c in enumerate(candles):
            col = up if c['c'] >= c['o'] else dn
            ax.vlines(i, c['l'], c['h'], color=col, linewidth=1)
            lo, hi = sorted((c['o'], c['c']))
            ax.add_patch(Rectangle((i - 0.35, lo), 0.7, max(hi - lo, (c['h'] - c['l']) * 0.01, 1e-9), color=col))
        closes = [c['c'] for c in candles]
        ax.plot(range(n), _ema(closes, 20), color='#f5a623', linewidth=1.2, label='EMA 20')
        ax.plot(range(n), _ema(closes, 50), color='#42a5f5', linewidth=1.2, label='EMA 50')
        last = closes[-1]
        ax.axhline(last, color='#b0b0b0', linestyle='--', linewidth=0.8)
        ax.text(n + 0.5, last, fmt_price(last), color='white', fontsize=9, va='center',
                bbox=dict(boxstyle='round,pad=0.2', facecolor='#2b3139', edgecolor='none'))
        step = max(1, n // 8)
        ax.set_xticks(range(0, n, step))
        ax.set_xticklabels([datetime.fromtimestamp(candles[i]['t'], tz=timezone.utc).strftime('%d %H:%M') for i in range(0, n, step)], color='#9aa4b2', fontsize=8)
        ax.yaxis.tick_right()
        ax.tick_params(axis='y', colors='#9aa4b2', labelsize=8)
        ax.grid(color='#1f2630', linewidth=0.6)
        ax.set_xlim(-1, n + 9)
        for sp in ax.spines.values():
            sp.set_color('#1f2630')
        title = re.sub(r'\s*\(.*?\)', '', symbol)
        ax.set_title(f"{title}  •  {candle}  •  UTC", color='white', fontsize=12, loc='left')
        ax.legend(loc='upper left', facecolor='#0e1117', edgecolor='#1f2630', labelcolor='white', fontsize=8)
        safe = re.sub(r'[^\w]', '_', symbol)
        p = os.path.join(IMAGE_CACHE_DIR, f"chart_{safe}_{candle}_{int(time.time() * 1000)}.png")
        fig.savefig(p, facecolor=fig.get_facecolor())
        return p
    except Exception as e:
        log.warning("download_chart: %s", e)
        return None


# ============================================
# البروميت (ثنائي اللغة)
# ============================================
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
        invalid='Image invalid - please send a clearer image', asset_seen='Asset in image',
        platform_time='Platform time', structure='Structure', liquidity='Liquidity map', pattern='Candle pattern',
        execs='🎯 **Execution signal:**', recs='🎯 **Recommendation:**', price='Current price', candle_state='Candle state',
        decision='Technical decision', strength='Signal strength', entry_type='Entry type', entry_time='Entry timing',
        targets='💰 **Targets & stop:**', entry='Entry point', tp1='TP1', tp2='TP2', tp3='TP3', sl='Stop loss',
        risk='⚠️ **Risk:**', conf='Confidence level', trap='Liquidity trap alert', timing='⏳ **Timing:**',
        duration='Expected duration', reason='Reason'),
}
H = {
    'ar': dict(title_a='تحليل شارت Obeida V' + VERSION, title_r='توصية Obeida V' + VERSION, asset='الأصل', frame='الفريم',
               type='نوع الصفقة', session='الجلسة', channel='القناة', disclaimer='⚠️ إدارة رأس المال واجبة — ليست نصيحة مالية.',
               caution='🛡️ وضع الحذر', rr='نسبة R:R', bad_levels='⚠️ المستويات المقترحة غير منطقية (الوقف/الأهداف) — لا تدخل قبل التحقق يدوياً.',
               generic='من الصورة', counted_no='ℹ️ لم يُحتسب من رصيدك: لا توجد إشارة واضحة.'),
    'en': dict(title_a='Obeida Chart Analysis V' + VERSION, title_r='Obeida Signal V' + VERSION, asset='Asset', frame='Timeframe',
               type='Trade type', session='Session', channel='Channel', disclaimer='⚠️ Manage your capital — not financial advice.',
               caution='🛡️ Cautious mode', rr='R:R', bad_levels='⚠️ Suggested levels look illogical (SL/targets) — verify manually before entering.',
               generic='from image', counted_no='ℹ️ Not counted against your quota: no clear signal.'),
}
DEC_LABEL = {'buy': ('شراء 🟢', 'Buy 🟢'), 'sell': ('بيع 🔴', 'Sell 🔴'), 'wait': ('انتظار 🟡', 'Wait 🟡')}
WHAT_LABEL = {'analysis': ('تحليل', 'analyses'), 'rec': ('توصية', 'signals')}


def lab_re(key):
    return '|'.join(re.escape(x) for x in {L['ar'][key], L['en'][key]})


def _example(kind, lang):
    l = L[lang]
    ar = lang == 'ar'
    tp = ("سيولة قريبة", "مقاومة رئيسية", "سيولة خارجية") if ar else ("near liquidity", "main resistance", "external liquidity")
    rec = (f"• **{l['protocol']}:** {l['valid']}\n{l['recs']}\n"
           f"• **{l['decision']}:** {'شراء 🟢' if ar else 'Buy 🟢'}\n• **{l['strength']}:** {'عالية 🔥' if ar else 'High 🔥'}\n"
           f"• **{l['price']}:** 1.1992\n• **{l['entry']}:** 1.1990\n"
           f"• 🎯 **TP1:** 1.2020\n• 🎯 **TP2:** 1.2060\n• 🎯 **TP3:** 1.2100\n• 🛑 **{l['sl']}:** 1.1955\n"
           f"• **{l['conf']}:** 74\n• **{l['duration']}:** {'10-15 دقيقة' if ar else '10-15 min'}\n"
           f"• **{l['reason']}:** {'كسر هيكلي صاعد وإعادة اختبار الدعم وسيولة فوق القمة' if ar else 'Bullish BOS, support retest, liquidity above the high'}")
    if kind == 'rec':
        return rec
    return (f"{l['tech']}\n• **{l['protocol']}:** {l['valid']}\n• **{l['platform_time']}:** 13:54\n"
            f"• **{l['structure']}:** {'صاعد؛ قمم وقيعان أعلى والفريم الأعلى متوافق' if ar else 'Bullish; higher highs/lows, higher TF aligned'}\n"
            f"• **{l['liquidity']}:** {'BSL فوق 1.2020 / SSL تحت 1.1950 / FVG عند 1.1985' if ar else 'BSL above 1.2020 / SSL below 1.1950 / FVG at 1.1985'}\n"
            f"• **{l['pattern']}:** {'ابتلاع شرائي عند الدعم' if ar else 'Bullish engulfing at support'}\n\n"
            f"{l['execs']}\n• **{l['price']}:** 1.1992\n• **{l['candle_state']}:** {'مفتوحة خضراء' if ar else 'Open, green'}\n"
            f"• **{l['decision']}:** {'شراء 🟢' if ar else 'Buy 🟢'}\n• **{l['strength']}:** {'عالية 🔥' if ar else 'High 🔥'}\n"
            f"• **{l['entry_type']}:** {'إعادة اختبار' if ar else 'Retest'}\n• **{l['entry_time']}:** {'بعد إغلاق الشمعة' if ar else 'After candle close'}\n\n"
            f"{l['targets']}\n• **{l['entry']}:** 1.1990\n• 🎯 **TP1:** 1.2020 — {tp[0]}\n• 🎯 **TP2:** 1.2060 — {tp[1]}\n"
            f"• 🎯 **TP3:** 1.2100 — {tp[2]}\n• 🛑 **{l['sl']}:** 1.1955 — {'تحت آخر قاع هيكلي' if ar else 'below last swing low'}\n\n"
            f"{l['risk']}\n• **{l['conf']}:** 74\n• **{l['trap']}:** {'غير نشط' if ar else 'inactive'}\n\n"
            f"{l['timing']}\n• **{l['duration']}:** {'10-15 دقيقة' if ar else '10-15 min'}")


def build_prompt(symbol, frames, trade_time, session, lang, mode, n_images, tz='UTC', kind='analysis', market=None):
    l = L[lang]
    dur = DURATION_LABELS.get(trade_time, (trade_time, trade_time))[1 if lang == 'en' else 0]
    multi = ''
    if n_images > 1:
        multi = (f"\n📚 الصور المرفقة ({n_images}) هي نفس الأصل بفريمات مختلفة بالترتيب: {', '.join(frames)}. "
                 f"الفريم الأعلى يحدد الاتجاه والسيولة والأدنى يحدد توقيت الدخول؛ ولا تتجاهل أي صورة.")
    caution = ''
    if mode == 'caution':
        caution = ("\n🛡️ **وضع الحذر:** لا تعطِ شراء/بيع إلا إذا كانت الثقة ≥ 75 والمساحة حتى TP1 ≥ 1.5 ضعف المخاطرة؛ "
                   "وإلا اجعل القرار احتفاظ. اجعل الوقف محافظاً.")
    lang_rule = '' if lang == 'ar' else "\n🌐 Write the ENTIRE answer in English with exactly the English labels shown in the example."
    seen = f"\n- أضف بعد سطر «{l['protocol']}» سطراً **{l['asset_seen']}:** باسم الأصل والفريم كما يظهران في الصورة." if (kind == 'analysis' and symbol == 'CHART') else ''
    what = "توصية تنفيذية مختصرة جاهزة للدخول" if kind == 'rec' else "تحليل فني منظم للشارت"
    shown = 'غير محدد (اقرأه من الصورة)' if symbol == 'CHART' else symbol
    return f"""أنت محلل أسواق محترف (SMC / Wyckoff / Price Action). المطلوب: {what}.

📋 **بيانات الجلسة:** الأصل: {shown} | الفريم/الفريمات: {', '.join(frames)} | نوع الصفقة: {dur}
الجلسة: {session['session']} ({session['utc_time']}) — التقلب: {session['volatility']} | منطقة المستخدم: {tz}{market_prompt_line(market)}{multi}{caution}{lang_rule}

🧭 **قواعد القرار (إلزامية):**
1) إذا كانت الصورة صالحة فيجب أن تعطي **اتجاهاً (شراء أو بيع) مع أرقام كاملة**: دخول ووقف وTP1 وTP2 وTP3 وثقة رقمية. الميل المرجّح أفضل من الحياد.
2) «احتفاظ» مسموح فقط إذا كان السعر في نطاق عرضي ضيق بلا أي ميل؛ وحتى حينها اكتب خطة مشروطة بأرقام (مثال: شراء فوق X ووقف Y).
3) عدم اليقين **يخفّض رقم الثقة** ولا يلغي الإشارة. الثقة رقم دائماً (0-100).
4) الأرقام من محور السعر الظاهر في الصورة: الوقف خلف آخر قمة/قاع هيكلي، والأهداف عند أقرب سيولة/مقاومة/دعم ظاهرة. منطق المستويات: شراء ⇒ وقف < دخول < TP1 ≤ TP2 ≤ TP3، وبيع العكس.
5) لا تكتب «—» إلا لرقم غير مقروء فعلاً. لا تخترع أسعاراً غير ظاهرة.
6) الزخم وحده ليس أماناً: الشموع القوية عند قمة/قاع قد تعني استنفاداً؛ الذيول الطويلة = رفض سعري؛ انتبه لسحب السيولة والكسر الوهمي.
7) إن كانت الصورة غير صالحة (لا شموع/أسعار واضحة) اكتب سطر «{l['protocol']}» بقيمة «{l['invalid']}» فقط.

✍️ **الأسلوب:** كل سطر قصير (حتى 15 كلمة)، بلا أقواس مربعة، بلا فقرات، بلا شرح خارج التنسيق، بنفس العناوين والترتيب والرموز.{seen}
📌 هذا مثال للتنسيق فقط (أرقامه وهمية ولا تُنسخ):
━━━━━━━━━━━━━━━━━━
{_example(kind, lang)}
━━━━━━━━━━━━━━━━━━
اكتب الآن إجابتك بنفس التنسيق باستخدام أرقام الصورة الفعلية.
"""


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


# ============================================
# استدعاء النموذج
# ============================================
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
    return requests.post(API_URL, json=body, timeout=timeout, headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"})


async def _chat_call(body, timeout=60, retries=2):
    kind, detail, status = 'unknown', '', 0
    loop = asyncio.get_running_loop()
    for attempt in range(retries):
        try:
            r = await loop.run_in_executor(None, lambda: _post_chat(body, timeout))
            if r.status_code == 200:
                content = (((r.json().get('choices') or [{}])[0].get('message') or {}).get('content') or '').strip()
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
            log.warning("MODEL NETWORK ERROR: %s", detail)
        if attempt < retries - 1:
            await asyncio.sleep(2)
    return {'ok': False, 'error_kind': kind, 'error': detail, 'status': status}


_model_sem = asyncio.Semaphore(int(os.environ.get('MODEL_CONCURRENCY', '40')))      # حد أقصى لطلبات المزوّد المتزامنة (يمنع 429 عند الذروة)


async def _call_model(model, prompt, images_b64, max_tokens=4000):
    async with _model_sem:
        return await _call_model_inner(model, prompt, images_b64, max_tokens)


async def _call_model_inner(model, prompt, images_b64, max_tokens=4000):
    content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images_b64]
    body = {"model": model, "messages": [{"role": "user", "content": content}], "max_tokens": max_tokens, "temperature": 0.1, "top_p": 0.9}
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
    await notify_admins(context.bot, f"🚨 **خطأ مزود الذكاء الاصطناعي**\nالنوع: `{kind}`\n{detail}", perm='system')


# ============================================
# parse / consensus / R:R
# ============================================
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
         'price': to_float(_field(clean, 'price')), 'entry': to_float(_field(clean, 'entry')), 'sl': to_float(_field(clean, 'sl')),
         'tp1': to_float(_field(clean, 'tp1')), 'tp2': to_float(_field(clean, 'tp2')), 'tp3': to_float(_field(clean, 'tp3'))}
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
    return {'primary': primary, 'group': group, 'agree': 0 if tie else best_n, 'total': len(oks), 'tie': tie}


def build_header(lang, decision, symbol, frames, trade_time, session, tz, mode, kind='analysis', seen=None):
    h = H[lang]
    emoji = {'buy': '🟢', 'sell': '🔴'}.get(decision, '🟡')
    dur = DURATION_LABELS.get(trade_time, (trade_time, trade_time))[1 if lang == 'en' else 0]
    shown = (seen or h['generic']) if symbol == 'CHART' else asset_label(symbol, lang)
    icon = '📊' if kind == 'analysis' else '📈'
    lines = [f"{emoji} {icon} **{h['title_a'] if kind == 'analysis' else h['title_r']}** {emoji}", "━━━━━━━━━━━━━━━━━━",
             f"💎 **{h['asset']}:** {shown}", f"⏱️ **{h['frame']}:** {', '.join(frames)}", f"🎯 **{h['type']}:** {dur}",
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


def clean_model_text(raw):
    return re.sub(r'^```[a-zA-Z]*\n?|\n?```$', '', raw.strip()).strip()


# ============================================
# رسم المستويات على الشارت
# ============================================
def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_levels(src_path, levels, calib, out_path):
    colors = {'ENTRY': (30, 144, 255), 'SL': (220, 20, 60), 'TP1': (34, 139, 34), 'TP2': (34, 139, 34), 'TP3': (34, 139, 34)}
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
        canvas = Image.new('RGB', (W + 300, Hh), (18, 18, 30))
        canvas.paste(img, (0, 0))
        d = ImageDraw.Draw(canvas)
        y = 20
        for k, v in sorted(items.items(), key=lambda kv: -kv[1]):
            d.rectangle([W + 12, y, W + 22, y + 22], fill=colors.get(k, (255, 165, 0)))
            d.text((W + 32, y), f"{k}  {fmt_price(v)}", fill=(235, 235, 235), font=f)
            y += 38
        img, mode = canvas, 'panel'
    img.save(out_path, 'PNG')
    return mode


async def request_calibration(b64):
    prompt = ('انظر إلى محور الأسعار في صورة الشارت. اختر سعرين ظاهرين فعلاً على المحور أحدهما قرب أعلى الصورة والآخر قرب أسفلها. '
              'أعد JSON فقط بلا أي نص آخر: {"p1": السعر العلوي, "y1": موضعه الرأسي كنسبة من ارتفاع الصورة بين 0 (أعلى) و1 (أسفل), '
              '"p2": السعر السفلي, "y2": موضعه الرأسي}. إن لم يظهر المحور أعد {}.')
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


# ============================================
# حاسبة الحجم (يدوية + تلقائية حسب نوع الأصل)
# ============================================
def position_size(capital, risk_pct, entry, sl):
    dist = abs(entry - sl)
    if capital <= 0 or risk_pct <= 0 or dist == 0:
        return None
    amt = capital * risk_pct / 100
    units = amt / dist
    return {'amount': amt, 'distance': dist, 'units': units, 'lots': units / 100000}


CONTRACTS = (('GOLD', 100), ('SILVER', 5000), ('UKOIL', 1000), ('USOIL', 1000), ('NATURAL GAS', 10000))


def contract_size(symbol):
    s = (symbol or '').upper()
    for k, size in CONTRACTS:
        if k in s:
            return size
    return 100000 if re.search(r'[A-Z]{3}/[A-Z]{3}', s) else 1


def usd_factor(symbol, entry):
    """معامل تحويل وحدة السعر إلى دولار. (factor, exact)"""
    m = re.match(r'([A-Z]{3})/([A-Z]{3})', (symbol or '').upper())
    if not m:
        return 1.0, True
    base, quote = m.groups()
    if quote == 'USD':
        return 1.0, True
    if base == 'USD' and entry:
        return 1.0 / entry, True
    return 1.0, False


def position_for_signal(symbol, capital, risk_pct, entry, sl, tps):
    dist = abs((entry or 0) - (sl or 0))
    if not (capital and risk_pct and dist):
        return None
    factor, exact = usd_factor(symbol, entry)
    amount = capital * risk_pct / 100
    units = amount / (dist * factor)
    return {'amount': amount, 'units': units, 'lots': units / contract_size(symbol), 'exact': exact,
            'gains': [(i, units * abs(tp - entry) * factor) for i, tp in enumerate(tps, 1) if tp is not None]}


def calc_lines(uid, symbol, p, lang):
    if p.get('decision') not in ('buy', 'sell') or not p.get('levels_valid'):
        return []
    ar = lang != 'en'
    cap, risk = get_risk_profile(uid)
    if not cap:
        return ["🧮 " + ("اضغط «حاسبة الحجم» أسفل النتيجة وأدخل رأس مالك مرة واحدة؛ بعدها تظهر الأحجام تلقائياً في كل تحليل."
                         if ar else "Tap “Position calc” below once to enter your capital; sizes then appear automatically in every analysis.")]
    r = position_for_signal(symbol, cap, risk, p['entry'], p['sl'], [p['tp1'], p['tp2'], p['tp3']])
    if not r:
        return []
    approx = '' if r['exact'] else ' ≈'
    gains = " | ".join(f"TP{i} +{g:,.2f}$" for i, g in r['gains'])
    return [f"🧮 **{'حجم الصفقة' if ar else 'Position size'}** ({cap:,.0f}$ • {risk:g}%)",
            f"📦 {r['units']:,.2f} {'وحدة' if ar else 'units'} ≈ {r['lots']:.2f} {'لوت' if ar else 'lots'}{approx}",
            f"🛑 {'الخسارة عند الوقف' if ar else 'Loss at SL'}: −{r['amount']:,.2f}$ | {gains}"]


# ============================================
# فلتر «لا تتداول»
# ============================================
NT_TEXT = {'news': ('خبر عالي التأثير قريب', 'High-impact news nearby'),
           'dead': ('سوق ميت: التقلب أقل بكثير من المعتاد', 'Dead market: volatility far below normal'),
           'mismatch': ('السعر في الصورة لا يطابق السوق الفعلي', 'Chart price does not match the live market'),
           'tie': ('تضارب بين النماذج', 'Models disagree'), 'closed': ('السوق مغلق', 'Market closed'),
           'quiet': ('سيولة ضعيفة (جلسة هادئة)', 'Thin liquidity (quiet session)')}
NT_HARD = {'news', 'dead', 'mismatch', 'tie', 'closed'}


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
    if st in ('closed', 'quiet'):
        out.append(st)
    return out


def nt_lines(reasons, lang):
    i = 1 if lang == 'en' else 0
    return [("⛔ " if r in NT_HARD else "⚠️ ") + NT_TEXT[r][i] for r in reasons]


# ============================================
# تقييم آلي للإشارة (TP1 مقابل الوقف من الشموع الفعلية)
# ============================================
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


# ============================================
# أداء البروميتات والأصول + سلاسل زمنية للوحة
# ============================================
def _bucket(d, key, win):
    b = d.setdefault(key, [0, 0])
    b[0] += 1
    b[1] += 1 if win else 0


def model_performance(limit=3000):
    with db_conn() as c:
        rows = c.execute('''SELECT symbol, candle, kind, COALESCE(auto_result, result), prompt_ver, session_key, mode
                            FROM signals WHERE COALESCE(auto_result, result) IN ('win','loss') ORDER BY id DESC LIMIT ?''', (limit,)).fetchall()
    dims = {k: {} for k in ('asset', 'frame', 'session', 'mode', 'kind', 'prompt')}
    for symbol, candle, kind, res, pv, sk, mode in rows:
        win = res == 'win'
        for dim, key in (('asset', symbol), ('frame', (candle or '').split(',')[0]), ('session', sk or '—'), ('mode', mode or '—'), ('kind', kind or '—'), ('prompt', pv or '—')):
            _bucket(dims[dim], key, win)
    out = {dim: sorted([(k, n, w, n - w, f"{w / n * 100:.0f}%") for k, (n, w) in d.items()], key=lambda x: -x[1]) for dim, d in dims.items()}
    out['total'] = len(rows)
    return out


def perf_text(top=5):
    p = model_performance()
    if not p['total']:
        return "🧠 لا توجد إشارات محسومة النتيجة بعد."
    names = {'asset': '💎 الأصول', 'frame': '⏱ الفريمات', 'session': '🌍 الجلسات', 'mode': '🛡 الوضع', 'kind': '📊 النوع', 'prompt': '🧪 البروميت'}
    text = f"🧠 **أداء الإشارات** (على {p['total']} إشارة محسومة)\n━━━━━━━━━━━━━━━━━━\n"
    for dim, title in names.items():
        rows = p[dim][:top]
        if rows:
            text += f"\n**{title}**\n" + "\n".join(f"• {k}: {w}✅/{l}❌ ({wr}) n={n}" for k, n, w, l, wr in rows) + "\n"
    return text + "\nℹ️ عيّنات صغيرة (n<30) لا تُعتمد إحصائياً."


def stats_timeseries(days=30):
    dates = [(datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days - 1, -1, -1)]
    z = lambda: {d: 0 for d in dates}
    ts = {'dates': dates, 'new_users': z(), 'analyses': z(), 'recs': z(), 'wins': z(), 'losses': z(), 'revenue': z(), 'active': z()}
    since = f"-{days - 1} days"
    with db_conn(SUB_DB) as c:
        for d, n in c.execute("SELECT date(created_at), COUNT(*) FROM users WHERE created_at >= date('now', ?) GROUP BY 1", (since,)):
            if d in ts['new_users']:
                ts['new_users'][d] = n
    with db_conn() as c:
        for d, k, n in c.execute("SELECT date(created_at), COALESCE(kind,'analysis'), COUNT(*) FROM signals WHERE created_at >= date('now', ?) GROUP BY 1, 2", (since,)):
            if d in ts['analyses']:
                ts['recs' if k == 'rec' else 'analyses'][d] += n
        for d, w, l in c.execute("SELECT date(created_at), SUM(COALESCE(auto_result,result)='win'), SUM(COALESCE(auto_result,result)='loss') FROM signals WHERE created_at >= date('now', ?) GROUP BY 1", (since,)):
            if d in ts['wins']:
                ts['wins'][d], ts['losses'][d] = w or 0, l or 0
        for d, n in c.execute("SELECT date(created_at), COUNT(DISTINCT user_id) FROM signals WHERE created_at >= date('now', ?) GROUP BY 1", (since,)):
            if d in ts['active']:
                ts['active'][d] = n
        for d, t, n in c.execute("SELECT date(used_at), subscription_type, COUNT(*) FROM activation_codes WHERE used_by IS NOT NULL AND used_at >= date('now', ?) AND COALESCE(source,'admin') <> 'points' GROUP BY 1, 2", (since,)):
            if d in ts['revenue']:
                ts['revenue'][d] += n * (SystemSettings.get(f'price_{t}', 0) or 0)
    return {k: (v if k == 'dates' else [v[d] for d in dates]) for k, v in ts.items()}


def _svg_wrap(w, h, body):
    return f'<svg viewBox="0 0 {w} {h}" width="100%" style="max-width:{w}px" xmlns="http://www.w3.org/2000/svg" font-family="sans-serif" font-size="10">{body}</svg>'


def svg_bars(labels, values, color='#4ecca3', w=560, h=150):
    n = max(len(values), 1)
    mx = max(list(values) + [1])
    bw = (w - 40) / n
    parts = [f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" stroke="#444"/>']
    for i, v in enumerate(values):
        bh = v / mx * (h - 40)
        parts.append(f'<rect x="{30 + i * bw + 1:.1f}" y="{h - 20 - bh:.1f}" width="{max(bw - 2, 1):.1f}" height="{bh:.1f}" fill="{color}"><title>{html.escape(str(labels[i]))}: {v}</title></rect>')
    parts.append(f'<text x="30" y="{h - 6}" fill="#aaa">{html.escape(str(labels[0]))[5:]}</text><text x="{w - 10}" y="{h - 6}" fill="#aaa" text-anchor="end">{html.escape(str(labels[-1]))[5:]}</text>')
    parts.append(f'<text x="4" y="14" fill="#aaa">{mx:g}</text>')
    return _svg_wrap(w, h, "".join(parts))


def svg_line(labels, series, w=560, h=150):
    n = max(len(labels), 2)
    mx = max([v for _, vals, _c in series for v in vals] + [1])
    parts = [f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" stroke="#444"/>']
    for k, (name, vals, color) in enumerate(series):
        pts = " ".join(f"{30 + i * (w - 40) / (n - 1):.1f},{h - 20 - v / mx * (h - 40):.1f}" for i, v in enumerate(vals))
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{pts}"/>')
        parts.append(f'<text x="{40 + k * 110}" y="12" fill="{color}">● {html.escape(name)}</text>')
    parts.append(f'<text x="30" y="{h - 6}" fill="#aaa">{html.escape(str(labels[0]))[5:]}</text><text x="{w - 10}" y="{h - 6}" fill="#aaa" text-anchor="end">{html.escape(str(labels[-1]))[5:]}</text>')
    return _svg_wrap(w, h, "".join(parts))


def system_health_sync():
    lines = [f"🤖 الإصدار: V{VERSION}", f"⏱ التشغيل: {str(timedelta(seconds=int(time.time() - START_TIME)))}", f"🐍 Python {sys.version.split()[0]}",
             f"🗄 قاعدة البيانات: {'Supabase ' + ('✅' if pg_ping() else '❌') if USE_PG else 'SQLite (محلي)'}",
             f"⚡ الكاش: {Cache.backend() if hasattr(Cache, 'backend') else 'memory'}"]
    try:
        lines.append(f"🖼 ملفات الكاش: {len(os.listdir(IMAGE_CACHE_DIR))}")
    except Exception:
        pass
    now = time.time()
    lines.append(f"⚠️ أخطاء آخر ساعة: {len([t for t in _error_times if now - t < 3600])}")
    lines.append(f"📊 مفتاح بيانات السوق (Twelve): {'✅' if os.environ.get('TWELVEDATA_KEY') else '➖ Yahoo فقط'}")
    return lines


async def system_health():
    lines = system_health_sync()
    for model in list(dict.fromkeys(ANALYSIS_MODELS + [MODEL_CHAT])):
        t0 = time.time()
        res = await _chat_call({"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5}, timeout=25, retries=1)
        lines.append(f"🧪 {model}: {'✅ ' + str(int((time.time() - t0) * 1000)) + 'ms' if res['ok'] else '❌ ' + res.get('error_kind', '?')}")
    return "\n".join(lines)


# ============================================
# المتجر (الدفع عبر الأدمن: USDT يدوي)
# ============================================
class Store:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS store_prices (sub_type TEXT, plan TEXT, price_usdt REAL, points_cost INTEGER,
                         active INTEGER DEFAULT 1, PRIMARY KEY (sub_type, plan))''')
            c.execute('''CREATE TABLE IF NOT EXISTS store_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                         plan TEXT NOT NULL, sub_type TEXT NOT NULL, amount_usdt REAL, network TEXT, status TEXT DEFAULT 'pending',
                         provider TEXT, provider_ref TEXT, tx_hash TEXT, code TEXT, created_at TEXT, paid_at TEXT)''')
            for plan in PURCHASABLE_PLANS:
                for st, price in (('daily', 3), ('weekly', 10), ('biweekly', 18), ('monthly', 30)):
                    c.execute("INSERT OR IGNORE INTO store_prices (sub_type, plan, price_usdt) VALUES (?, ?, ?)", (st, plan, price))
            c.commit()

    @staticmethod
    def price(plan, sub_type):
        with db_conn() as c:
            row = c.execute("SELECT price_usdt FROM store_prices WHERE sub_type = ? AND plan = ? AND COALESCE(active,1) = 1", (sub_type, plan)).fetchone()
        return row[0] if row and row[0] is not None else None

    @staticmethod
    def set_price(plan, sub_type, price):
        with db_conn() as c:
            c.execute("INSERT OR REPLACE INTO store_prices (sub_type, plan, price_usdt, active) VALUES (?, ?, ?, 1)", (sub_type, plan, price))
            c.commit()

    @staticmethod
    def create_order(uid, plan, sub_type, amount):
        with db_conn() as c:
            cur = c.execute("INSERT INTO store_orders (user_id, plan, sub_type, amount_usdt, status, created_at) VALUES (?,?,?,?, 'pending', ?)",
                            (uid, plan, sub_type, amount, utc_now_txt()))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def log_points_order(uid, sub_type, cost):
        with db_conn() as c:
            cur = c.execute("INSERT INTO store_orders (user_id, plan, sub_type, amount_usdt, status, provider, created_at, paid_at) VALUES (?,?,?,?,?,?,?,?)",
                            (uid, 'trial', sub_type, 0, 'paid', f'points:{cost}', utc_now_txt(), utc_now_txt()))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get_order(oid):
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT * FROM store_orders WHERE id = ?", (oid,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def set_tx(oid, uid, tx):
        with db_conn() as c:
            cur = c.execute("UPDATE store_orders SET tx_hash = ?, status = 'awaiting_admin' WHERE id = ? AND user_id = ? AND status IN ('pending','awaiting_admin')", (tx, oid, uid))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def mark_paid(oid, by=None):
        """ذرّي: أول تأكيد يفوز ويصدر كوداً واحداً. يرجع (code, order) أو None"""
        with db_conn() as c:
            cur = c.execute("UPDATE store_orders SET status = 'paid', paid_at = ?, provider = ? WHERE id = ? AND status IN ('pending','awaiting_admin')",
                            (utc_now_txt(), f'admin:{by}', oid))
            c.commit()
            if cur.rowcount == 0:
                return None
        order = Store.get_order(oid)
        gen = ActivationCodes.generate_code(order['sub_type'], ADMIN_ID, plan=order['plan'], notes=f"order {oid}", source='store', order_id=oid)
        if not gen:
            return None
        with db_conn() as c:
            c.execute("UPDATE store_orders SET code = ? WHERE id = ?", (gen['code'], oid))
            c.commit()
        order['code'] = gen['code']
        return gen['code'], order

    @staticmethod
    def reject(oid):
        with db_conn() as c:
            cur = c.execute("UPDATE store_orders SET status = 'cancelled' WHERE id = ? AND status IN ('pending','awaiting_admin')", (oid,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def pending():
        with db_conn() as c:
            return c.execute("SELECT id, user_id, plan, sub_type, amount_usdt, tx_hash, created_at FROM store_orders WHERE status = 'awaiting_admin' ORDER BY id DESC LIMIT 20").fetchall()


# ============================================
# المسابقات
# ============================================
class Contests:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS contests (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, kind TEXT DEFAULT 'subscription',
                         prize_kind TEXT, prize_value TEXT, prize_text TEXT, details TEXT, duration_hours INTEGER DEFAULT 10, starts_at TEXT, ends_at TEXT,
                         status TEXT DEFAULT 'draft', chat_id TEXT, message_id INTEGER, reg_label TEXT DEFAULT '📝 تسجيل', vote_emoji TEXT DEFAULT '❤️',
                         winner_user_id INTEGER, created_by INTEGER, created_at TEXT)''')
            c.execute('''CREATE TABLE IF NOT EXISTS contest_entries (id INTEGER PRIMARY KEY AUTOINCREMENT, contest_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
                         name TEXT NOT NULL, votes INTEGER DEFAULT 0, message_id INTEGER, created_at TEXT, UNIQUE (contest_id, user_id))''')
            c.execute('''CREATE TABLE IF NOT EXISTS contest_votes (contest_id INTEGER NOT NULL, voter_id INTEGER NOT NULL, entry_id INTEGER NOT NULL,
                         voted_at TEXT, PRIMARY KEY (contest_id, voter_id))''')
            c.commit()

    @staticmethod
    def create(title, prize_kind, prize_value, prize_text, details, hours, chat_id, by, reg_label='📝 تسجيل', vote_emoji='❤️'):
        with db_conn() as c:
            cur = c.execute('''INSERT INTO contests (title, kind, prize_kind, prize_value, prize_text, details, duration_hours, chat_id, created_by,
                               reg_label, vote_emoji, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?, 'draft', ?)''',
                            (title, prize_kind, prize_kind, prize_value, prize_text, details, hours, str(chat_id), by, reg_label, vote_emoji, utc_now_txt()))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get(cid):
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT * FROM contests WHERE id = ?", (cid,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def update(cid, **cols):
        allowed = {k: v for k, v in cols.items() if k in ('title', 'prize_kind', 'prize_value', 'prize_text', 'details', 'duration_hours', 'chat_id',
                                                             'message_id', 'reg_label', 'vote_emoji', 'status', 'starts_at', 'ends_at', 'winner_user_id')}
        if not allowed:
            return
        with db_conn() as c:
            c.execute(f"UPDATE contests SET {', '.join(k + ' = ?' for k in allowed)} WHERE id = ?", (*allowed.values(), cid))
            c.commit()

    @staticmethod
    def activate(cid):
        ct = Contests.get(cid)
        if not ct:
            return None
        start = datetime.now(timezone.utc)
        end = start + timedelta(hours=ct['duration_hours'] or 10)
        Contests.update(cid, status='active', starts_at=start.strftime('%Y-%m-%d %H:%M:%S'), ends_at=end.strftime('%Y-%m-%d %H:%M:%S'))
        return Contests.get(cid)

    @staticmethod
    def list(limit=15):
        with db_conn() as c:
            return c.execute("SELECT id, title, status, ends_at, chat_id FROM contests ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    @staticmethod
    def due():
        with db_conn() as c:
            return [r[0] for r in c.execute("SELECT id FROM contests WHERE status = 'active' AND ends_at <= ?", (utc_now_txt(),)).fetchall()]

    @staticmethod
    def is_open(ct):
        return bool(ct and ct['status'] == 'active' and (ct['ends_at'] or '') > utc_now_txt())

    @staticmethod
    def add_entry(cid, uid, name):
        ct = Contests.get(cid)
        if not Contests.is_open(ct):
            return 'closed', None
        try:
            with db_conn() as c:
                cur = c.execute("INSERT INTO contest_entries (contest_id, user_id, name, created_at) VALUES (?,?,?,?)", (cid, uid, name[:40], utc_now_txt()))
                c.commit()
                return 'ok', cur.lastrowid
        except sqlite3.IntegrityError:
            return 'exists', None

    @staticmethod
    def set_entry_message(eid, mid):
        with db_conn() as c:
            c.execute("UPDATE contest_entries SET message_id = ? WHERE id = ?", (mid, eid))
            c.commit()

    @staticmethod
    def entry(eid):
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT * FROM contest_entries WHERE id = ?", (eid,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def entries(cid):
        with db_conn() as c:
            return c.execute("SELECT id, user_id, name, votes, message_id FROM contest_entries WHERE contest_id = ? ORDER BY votes DESC, id", (cid,)).fetchall()

    @staticmethod
    def vote(cid, voter, eid):
        """('ok', votes) | 'closed' | 'noentry' | 'self' | 'already'"""
        ct = Contests.get(cid)
        if not Contests.is_open(ct):
            return 'closed', None
        e = Contests.entry(eid)
        if not e or e['contest_id'] != cid:
            return 'noentry', None
        if e['user_id'] == voter:
            return 'self', None
        try:
            with db_conn() as c:
                c.execute("INSERT INTO contest_votes (contest_id, voter_id, entry_id, voted_at) VALUES (?,?,?,?)", (cid, voter, eid, utc_now_txt()))
                c.execute("UPDATE contest_entries SET votes = votes + 1 WHERE id = ?", (eid,))
                c.commit()
        except sqlite3.IntegrityError:
            return 'already', None
        return 'ok', Contests.entry(eid)['votes']

    @staticmethod
    def finish(cid):
        """يحسم المسابقة ذرّياً مرة واحدة. يرجع (contest, winner_entry|None) أو None إن سبق إنهاؤها"""
        with db_conn() as c:
            cur = c.execute("UPDATE contests SET status = 'finished' WHERE id = ? AND status = 'active'", (cid,))
            c.commit()
            if cur.rowcount == 0:
                return None
        ents = Contests.entries(cid)
        winner = None
        if ents and ents[0][3] > 0:
            top = ents[0]
            winner = {'id': top[0], 'user_id': top[1], 'name': top[2], 'votes': top[3]}
            Contests.update(cid, winner_user_id=top[1])
        return Contests.get(cid), winner


# ============================================
# التوصية الآلية + الأخبار + تنبيه الجلسات
# ============================================
class AutoPrefs:
    DEFAULTS = {'enabled': 0, 'interval_min': 15, 'candle': 'M5', 'trade_time': TRADE_TIMES[0], 'symbols': '',
                'min_confidence': 75, 'publish_channel': 0, 'publish_group': 0}

    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS auto_signal_prefs (user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0, interval_min INTEGER DEFAULT 15,
                         candle TEXT DEFAULT 'M5', trade_time TEXT, symbols TEXT DEFAULT '', min_confidence INTEGER DEFAULT 75,
                         publish_channel INTEGER DEFAULT 0, publish_group INTEGER DEFAULT 0, last_run TEXT, last_symbol_idx INTEGER DEFAULT 0, updated_at TEXT)''')
            c.commit()

    @staticmethod
    def get(uid):
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            row = c.execute("SELECT * FROM auto_signal_prefs WHERE user_id = ?", (uid,)).fetchone()
        d = dict(AutoPrefs.DEFAULTS, user_id=uid, last_run=None, last_symbol_idx=0)
        if row:
            d.update({k: v for k, v in dict(row).items() if v is not None})
        return d

    @staticmethod
    def set(uid, **cols):
        allowed = {k: v for k, v in cols.items() if k in AutoPrefs.DEFAULTS or k in ('last_run', 'last_symbol_idx')}
        if not allowed:
            return
        with db_conn() as c:
            c.execute("INSERT OR IGNORE INTO auto_signal_prefs (user_id) VALUES (?)", (uid,))
            c.execute(f"UPDATE auto_signal_prefs SET {', '.join(k + ' = ?' for k in allowed)}, updated_at = ? WHERE user_id = ?", (*allowed.values(), utc_now_txt(), uid))
            c.commit()

    @staticmethod
    def enabled_rows():
        with db_conn() as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute("SELECT * FROM auto_signal_prefs WHERE enabled = 1").fetchall()]

    @staticmethod
    def symbols_of(prefs):
        syms = [s.strip() for s in (prefs.get('symbols') or '').split('|') if s.strip() in ALL_ASSETS]
        return syms or list(ALL_ASSETS)


class NewsPosts:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS news_posts (id INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT UNIQUE NOT NULL, chat_id TEXT,
                         message_id INTEGER, title TEXT, currency TEXT, event_time TEXT, posted_at TEXT)''')
            c.execute('''CREATE TABLE IF NOT EXISTS session_alerts (session_key TEXT, day TEXT, chat_id TEXT, message_id INTEGER, posted_at TEXT,
                         PRIMARY KEY (session_key, day, chat_id))''')
            c.commit()

    @staticmethod
    def claim(key, chat_id, title, cur, event_time):
        """يحجز الخبر قبل النشر (يمنع التكرار)"""
        try:
            with db_conn() as c:
                c.execute("INSERT INTO news_posts (event_key, chat_id, title, currency, event_time, posted_at) VALUES (?,?,?,?,?,?)",
                          (key, str(chat_id), title, cur, event_time, utc_now_txt()))
                c.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    @staticmethod
    def set_message(key, mid):
        with db_conn() as c:
            c.execute("UPDATE news_posts SET message_id = ? WHERE event_key = ?", (mid, key))
            c.commit()

    @staticmethod
    def old(hours):
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
        with db_conn() as c:
            return c.execute("SELECT event_key, chat_id, message_id FROM news_posts WHERE posted_at < ? AND message_id IS NOT NULL", (cutoff,)).fetchall()

    @staticmethod
    def delete(key):
        with db_conn() as c:
            c.execute("DELETE FROM news_posts WHERE event_key = ?", (key,))
            c.commit()

    @staticmethod
    def claim_session(session_key, chat_id):
        try:
            with db_conn() as c:
                c.execute("INSERT INTO session_alerts (session_key, day, chat_id, posted_at) VALUES (?,?,?,?)", (session_key, utc_day(), str(chat_id), utc_now_txt()))
                c.commit()
            return True
        except sqlite3.IntegrityError:
            return False


# ============================================
# النشر بالقناة/المجموعة + تقرير النتائج
# ============================================
def channel_eligible(p, agree, total):
    return bool(SystemSettings.get('channel_auto_post', 1) == 1 and p.get('decision') in ('buy', 'sell') and p.get('levels_valid')
                and (p.get('confidence') or 0) >= SystemSettings.get('channel_min_confidence', 85) and total > 0 and agree == total)


def brand_footer(lang='ar'):
    return f"\n━━━━━━━━━━━━━━━━━━\n📢 {BRAND_CHANNEL}"


async def post_to_channel(bot, sid, text, to_group=None):
    """ينشر بالقناة الرئيسية، وبالمجموعة إن فُعّل الخيار. يرجع True إن نجح أحدهما"""
    targets = []
    main = ChannelSettings.get('main')
    if main:
        targets.append(main)
    group = ChannelSettings.get('group')
    if group and (SystemSettings.get('signals_to_group', 0) == 1 if to_group is None else to_group):
        targets.append(group)
    ok = False
    for chat in targets:
        try:
            for part in split_text(text + brand_footer()):
                await _send(bot, chat, part, kind='signal', ref_id=sid)
            ok = True
        except Exception as e:
            log.warning("post to %s failed: %s", chat, e)
    if ok:
        SignalStore.mark_posted(sid)
    return ok


async def publish_or_queue(context, sid, text, p, agree, total, symbol):
    if not channel_eligible(p, agree, total):
        return 'skipped'
    if SystemSettings.get('channel_approval', 1) == 1:
        pid = PendingPosts.create(sid, text)
        dl = DEC_LABEL[p['decision']][0]
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"), InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}")]])
        prev = (f"📝 **توصية بانتظار الاعتماد** #{pid}\n💎 {asset_label(symbol)} — {dl} | ثقة {p['confidence']}%\n"
                f"📍 {fmt_price(p['entry'])} | 🛑 {fmt_price(p['sl'])} | 🎯 {fmt_price(p['tp1'])}/{fmt_price(p['tp2'])}/{fmt_price(p['tp3'])}\n"
                f"⏳ تنتهي صلاحيتها بعد {SystemSettings.get('approval_ttl_min', 15)} دقيقة.")
        await notify_admins(context.bot, prev, perm='approve', reply_markup=kb)
        return 'queued'
    return 'posted' if await post_to_channel(context.bot, sid, text) else 'failed'


def build_channel_report(hours=24):
    since = (datetime.now() - timedelta(hours=hours)).isoformat()
    with db_conn() as c:
        rows = c.execute("SELECT symbol, decision, COALESCE(auto_result, result) FROM signals WHERE posted = 1 AND posted_at >= ? ORDER BY id", (since,)).fetchall()
    if not rows:
        return None
    w = sum(1 for r in rows if r[2] == 'win')
    l = sum(1 for r in rows if r[2] == 'loss')
    o = sum(1 for r in rows if r[2] not in ('win', 'loss', 'expired'))
    ex = sum(1 for r in rows if r[2] == 'expired')
    wr = f"{w / (w + l) * 100:.0f}%" if (w + l) else "—"
    icon = {'win': '✅', 'loss': '❌', 'expired': '⌛', None: '⏳', 'draw': '➖'}
    lines = "\n".join(f"{icon.get(r[2], '⏳')} {asset_label(r[0])} — {DEC_LABEL.get(r[1], DEC_LABEL['wait'])[0]}" for r in rows[:15])
    return (f"📊 **تقرير نتائج آخر {hours} ساعة — Obeida Trading**\n━━━━━━━━━━━━━━━━━━\n"
            f"✅ رابحة: {w} | ❌ خاسرة: {l} | ⏳ مفتوحة: {o} | ⌛ لم تُفعَّل: {ex}\n🎯 نسبة النجاح: **{wr}**\n━━━━━━━━━━━━━━━━━━\n{lines}\n\n"
            f"ℹ️ التقييم آلي: ملامسة TP1 قبل الوقف في بيانات السوق الفعلية (قد يختلف عن أسعار OTC). نعرض النتائج كاملة بما فيها الخاسرة.\n⚠️ ليست نصيحة مالية.")


async def evaluate_pending_signals():
    loop = asyncio.get_running_loop()
    done = 0
    for sid, symbol, decision, entry, sl, tp1, tp2, tp3, created in SignalStore.pending_eval():
        candles = await loop.run_in_executor(None, fetch_candles, symbol, 'M1', 2000)
        if not candles:
            continue
        res = evaluate_trade(decision, entry, sl, [tp1, tp2, tp3], candles, _sql_utc_to_ts(created))
        if res:
            SignalStore.set_auto_result(sid, res)
            done += 1
    return done


# ============================================
# تهيئة قواعد البيانات
# ============================================
def init_all_dbs():
    with db_conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute('''CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT, candle TEXT DEFAULT 'M1', trade_time TEXT DEFAULT 'قصير (1m-15m)',
            chat_context TEXT DEFAULT '', last_analysis_context TEXT DEFAULT '', last_analysis_time DATETIME DEFAULT NULL,
            subscription_start DATETIME DEFAULT NULL, subscription_end DATETIME DEFAULT NULL,
            is_admin INTEGER DEFAULT 0, country_timezone TEXT DEFAULT 'Asia/Gaza')''')
        c.execute('''CREATE TABLE IF NOT EXISTS data_log (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, user_id INTEGER, details TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)''')
        c.commit()
    for col, ddl in (('lang', "TEXT DEFAULT 'ar'"), ('analysis_mode', "TEXT DEFAULT 'normal'"), ('trial_used', "INTEGER DEFAULT 0"),
                     ('capital', "REAL"), ('risk_pct', "REAL DEFAULT 1")):
        ensure_column(DB_NAME, 'users', col, ddl)
    ensure_main_user(ADMIN_ID)
    with db_conn(SUB_DB) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.commit()
    for cls in (SystemSettings, KV, ChannelSettings, ActivationCodes, Promo, ReferralSystem, SupportSystem, SubscriptionSystem, Admins,
                Usage, SignalStore, Flags, PendingPosts, Broadcasts, MsgLog, Store, Contests, AutoPrefs, NewsPosts):
        cls.init_db()
    log.info("✅ All DBs initialized")


# ============================================
# لوحات المفاتيح
# ============================================
def grid(items, n):
    return [items[i:i + n] for i in range(0, len(items), n)]


def kb_main(uid, lang):
    k = lambda x: kl(x, lang)
    rows = [[k('analyze'), k('recommend')], [k('auto'), k('chat')], [k('calc'), k('settings')], [k('account'), k('store')],
            [k('redeem'), k('top')], [k('history'), k('referral')], [k('support'), k('channel')]]
    if Admins.is_admin(uid):
        rows.append([k('admin')])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def kb_locked(uid, lang):
    """غير المشترك: تفعيل/متجر/حسابي/استبدال نقاط فقط، + تحليل الشارت أو الدردشة إن سمح الأدمن بمجاني"""
    k = lambda x: kl(x, lang)
    free = []
    if trial_left(uid) > 0:
        free.append(k('analyze'))
    if (SystemSettings.get('limit_free_chat', 0) or 0) > 0:
        free.append(k('chat'))
    rows = ([free] if free else []) + [[k('activate'), k('store')], [k('account'), k('redeem')]]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def kb_for(uid, lang):
    return kb_main(uid, lang) if is_subscribed(uid) else kb_locked(uid, lang)


def kb_simple(lang, *keys):
    return ReplyKeyboardMarkup([[kl(k, lang)] for k in keys], resize_keyboard=True)


def _kb_back(rows, lang):
    return ReplyKeyboardMarkup(rows + [[kl('back', lang)]], resize_keyboard=True)


def admin_main_keyboard():
    b = ADMIN_BUTTONS
    return ReplyKeyboardMarkup([[b[0], b[1]], [b[2], b[3]], [b[4], b[5]], [b[6], b[7]], [b[8], b[9]], [b[10], b[11]], [b[12], b[13]],
                                [K['home'][0]]], resize_keyboard=True)


# ============================================
# محرك التحليل (مشترك بين التحليل اليدوي والتوصية الآلية)
# ============================================
SIGBTN = {'ar': {'win': '✅ ربحت', 'loss': '❌ خسرت', 'draw': '➖ تعادل', 'draw_lv': '🖼 رسم المستويات', 'redo': '🔄 إعادة التحليل', 'calc': '🧮 حاسبة الحجم'},
          'en': {'win': '✅ Win', 'loss': '❌ Loss', 'draw': '➖ Draw', 'draw_lv': '🖼 Draw levels', 'redo': '🔄 Re-analyze', 'calc': '🧮 Position calc'}}
ANALYSIS_FEATURE = 'chart_analysis'


def signal_kb(sid, lang, plan, p, uid=None):
    b = SIGBTN[lang]
    rows = [[InlineKeyboardButton(b['win'], callback_data=f"res_{sid}_win"), InlineKeyboardButton(b['loss'], callback_data=f"res_{sid}_loss"),
             InlineKeyboardButton(b['draw'], callback_data=f"res_{sid}_draw")]]
    on = (lambda key: Flags.is_on(key, uid, plan)) if uid is not None else (lambda key: True)
    if on('draw_levels') and p.get('levels_valid') and p.get('decision') in ('buy', 'sell'):
        rows.append([InlineKeyboardButton(b['draw_lv'], callback_data=f"draw_{sid}")])
    last = [InlineKeyboardButton(b['redo'], callback_data=f"redo_{sid}")]
    if on('calc'):
        last.append(InlineKeyboardButton(b['calc'], callback_data=f"calc_{sid}"))
    rows.append(last)
    return InlineKeyboardMarkup(rows)


def _persist_analysis(uid, counted, trial, sym_store, frames, trade_time, p, agree_txt, slim, text_core, plan, lang, kind, session_key, mode, source, compressed):
    """تُنفَّذ في خيط: حفظ الإشارة + الكود المخفي + نسخ الصور المؤقتة + العدّادات"""
    trial_after = 0
    if counted and trial:
        consume_trial(uid)
        trial_after = trial_left(uid)
    sid = SignalStore.add(uid, sym_store, frames, trade_time, p, agree_txt, slim, text_core, plan, lang, kind)
    SignalStore.tag(sid, prompt_ver=f"{PROMPT_VERSION}-{kind}", session_key=session_key, mode=mode, hidden_code=new_hidden_code(), source=source)
    for idx, cpath in enumerate(compressed):
        try:
            shutil.copy2(cpath, keep_path(sid, idx))
        except Exception:
            pass
    if counted:
        Usage.inc(uid, 'analysis' if kind == 'analysis' else 'rec')
        SubscriptionSystem.increment_usage(uid, ANALYSIS_FEATURE if kind == 'analysis' else 'recommendation')
        ReferralSystem.add_points(uid, SystemSettings.get('analysis_points', 1), kind)
    return sid, trial_after


async def analyze_core(uid, image_paths, symbol, frames, trade_time, kind='analysis', source='manual', skip_access=False):
    """
    يرجع dict: status = ok | denied | invalid | error | imgfail
    في حالة ok: final (للمستخدم، مع حجم الصفقة)، text_core (آمن للنشر)، footer، p، sid، decision، cons، plan، lang
    """
    lang = get_lang(uid)
    i = 1 if lang == 'en' else 0
    if skip_access:
        ok, reason, info = True, None, {'plan': get_plan(uid) or 'pro', 'trial': False}
    else:
        ok, reason, info = analysis_access(uid, kind)
    if not ok:
        return {'status': 'denied', 'reason': reason, 'info': info, 'lang': lang}
    plan = info['plan']
    compressed = []
    try:
        loop = asyncio.get_running_loop()
        for pth in image_paths:
            compressed.append(await loop.run_in_executor(None, compress_image, pth))
        b64s = [encode_image(c) for c in compressed]
        if not b64s or not all(b64s):
            return {'status': 'imgfail', 'lang': lang}
        st = get_user_setting(uid)
        mode, tz = st['analysis_mode'], st['country_timezone']
        session = get_market_session(uid, lang)
        f_news, f_mkt, f_nt = (Flags.is_on(k, uid, plan) for k in ('news_alerts', 'market_data', 'no_trade_filter'))
        news = []
        if f_news or f_nt:
            news = await loop.run_in_executor(None, upcoming_high_impact, symbol, SystemSettings.get('news_warning_minutes', 45))
        ctx = None
        if f_mkt and symbol != 'CHART':
            ctx = market_context(await loop.run_in_executor(None, fetch_candles, symbol, frames[0]))

        prompt = build_prompt(symbol, frames, trade_time, session, lang, mode, len(b64s), tz, kind, market=ctx)
        results = await asyncio.gather(*[_call_model(m, prompt, b64s) for m in ANALYSIS_MODELS])
        recs = []
        for r in results:
            rec = {'model': r['model'], 'ok': bool(r.get('ok')), 'kind': r.get('error_kind'), 'error': r.get('error'), 'latency_ms': r.get('latency_ms')}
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
                return {'status': 'invalid', 'lang': lang}
            ekind = next((r['kind'] for r in recs if r.get('kind')), 'unknown')
            detail = next((r['error'] for r in recs if r.get('error')), '')
            _error_times.append(time.time())
            log.error("analysis failed kind=%s %s", ekind, detail)
            return {'status': 'error', 'ekind': ekind, 'detail': detail, 'lang': lang}

        primary = recs[cons['primary']]
        p = {k: primary.get(k) for k in ('decision', 'decision_raw', 'confidence', 'entry', 'sl', 'tp1', 'tp2', 'tp3', 'levels_valid')}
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
                market_lines.append(("📡 ⚠️ السعر في الصورة %s يبعد %.2f%% عن السعر الفعلي %s — تأكد من الأصل والفريم." if lang == 'ar'
                                     else "📡 ⚠️ Chart price %s is %.2f%% away from the live price %s — check asset/timeframe.")
                                    % (fmt_price(primary.get('price')), chk['dev_pct'], fmt_price(chk['last'])))
        if decision in ('buy', 'sell') and entry_far(p['entry'], ctx):
            market_lines.append("⚠️ " + ("الدخول بعيد عن السعر الفعلي الحالي — قد تكون الإشارة قديمة." if lang == 'ar' else "Entry is far from the live price — the signal may be stale."))

        nt, blocked = [], False
        nt_mode = SystemSettings.get('no_trade_filter', 2)
        if f_nt and nt_mode > 0 and decision in ('buy', 'sell'):
            nt = no_trade_reasons(symbol, news, ctx, mismatch, False, dead_pct=SystemSettings.get('dead_market_ratio_pct', 50))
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
        parts = [build_header(lang, decision, symbol, frames, trade_time, session, tz, mode, kind, seen)]
        if blocked:
            parts.append(("🚫 **تم تحويل القرار إلى انتظار — فلتر عدم التداول:**" if lang == 'ar' else "🚫 **Decision switched to wait — no-trade filter:**")
                         + "\n" + "\n".join(nt_lines(nt, lang)))
        parts += ["", primary['raw']]
        extras = [rr_block(p, lang)] if decision in ('buy', 'sell') else []
        extras += market_lines
        extras += news_lines(news, lang) if f_news else []
        extras += session_warnings(lang, symbol=symbol)
        if nt and not blocked:
            extras += nt_lines(nt, lang)
        extras = [e for e in extras if e]
        if extras:
            parts += ["", "━━━━━━━━━━━━━━━━━━"] + extras
        footer = ["━━━━━━━━━━━━━━━━━━", f"📢 **{h['channel']}:** `{ChannelSettings.get('main')}`", h['disclaimer']]
        text_core = "\n".join(parts)
        calc_txt = "\n".join(calc_lines(uid, symbol, p, lang)) if decision in ('buy', 'sell') else ''

        counted = decision in ('buy', 'sell')
        agree_txt = f"{cons['agree']}/{cons['total']}"
        slim = [{k: v for k, v in r.items() if k != 'raw'} for r in recs]
        sym_store = symbol if symbol != 'CHART' else (seen or 'CHART')
        # كل الكتابات (حفظ الإشارة، العدّادات، النقاط) في خيط منفصل: لا تحجب باقي المستخدمين
        sid, trial_after = await adb(_persist_analysis, uid, counted, bool(info.get('trial')), sym_store, frames, trade_time, p, agree_txt, slim,
                                     text_core, plan, lang, kind, session.get('key'), mode, source, compressed)
        notes = []
        if counted:
            if info.get('trial'):
                notes.append(tr('trial_line' if trial_after > 0 else 'trial_over', lang, n=trial_after))
        else:
            notes.append(h['counted_no'])
        final = text_core + ("\n" + calc_txt if calc_txt else '') + "\n" + "\n".join(footer) + ("\n" + "\n".join(notes) if notes else '')
        return {'status': 'ok', 'final': final, 'text_core': text_core, 'footer': footer, 'p': p, 'sid': sid, 'decision': decision,
                'cons': cons, 'plan': plan, 'lang': lang, 'counted': counted}
    except Exception as e:
        log.error("analysis exception: %s", e)
        traceback.print_exc()
        _error_times.append(time.time())
        return {'status': 'error', 'ekind': 'unknown', 'detail': str(e)[:120], 'lang': lang}
    finally:
        for c in compressed:
            if c not in image_paths:
                safe_remove(c)


async def run_analysis(update, context, image_paths, symbol, frames, trade_time, wait_msg=None, kind='analysis'):
    """تحليل تفاعلي: يرسل النتيجة للمستخدم، ويرسل التوصيات المؤهلة للقناة (باعتماد أو تلقائياً)"""
    uid = update.effective_user.id
    message = update.effective_message
    lang = get_lang(uid)
    i = 1 if lang == 'en' else 0
    if Cache.get(f"busy:{uid}") is not _MISS:                 # تحليل واحد لكل مستخدم في آن واحد (يمنع الضغط المتكرر)
        await _safe_reply(message, tr('busy', lang))
        return None
    Cache.set(f"busy:{uid}", 1, 180)
    try:
        if wait_msg is None:
            wait_msg = await _safe_reply(message, tr('analyzing' if kind == 'analysis' else 'analyzing_rec', lang))
        res = await analyze_core(uid, image_paths, symbol, frames, trade_time, kind)
    finally:
        Cache.delete(f"busy:{uid}")
    st = res['status']
    if st == 'denied':
        info = res['info']
        await _deliver(message, wait_msg, tr(res['reason'], lang, limit=info.get('limit'), plan=plan_name(info.get('plan'), lang), what=WHAT_LABEL[kind][i]))
        return None
    if st == 'imgfail':
        await _deliver(message, wait_msg, tr('img_fail', lang))
        return None
    if st == 'invalid':
        await _deliver(message, wait_msg, tr('img_invalid', lang))
        return None
    if st == 'error':
        ek = res['ekind']
        await _deliver(message, wait_msg, tr('err_' + ek if ('err_' + ek) in M else 'err_unknown', lang))
        await _alert_admin_provider(context, ek, res['detail'])
        return None
    await _deliver(message, wait_msg, res['final'], signal_kb(res['sid'], lang, res['plan'], res['p'], uid))
    if kind == 'rec' and res['decision'] in ('buy', 'sell'):
        await publish_or_queue(context, res['sid'], res['text_core'] + "\n" + "\n".join(res['footer']), res['p'],
                               res['cons']['agree'], res['cons']['total'], symbol)
    return res['final']


# ============================================
# /start + التنقل
# ============================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = user.id
    is_new = SubscriptionSystem.register_user(uid, user.username, user.first_name, user.last_name, user.language_code, user.is_bot)
    ReferralSystem.get_or_create_user(uid)
    ensure_main_user(uid)
    if is_new and user.language_code and user.language_code.startswith('en'):
        save_user_setting(uid, 'lang', 'en')
    lang = get_lang(uid)
    context.user_data.clear()

    if is_new and context.args and context.args[0].startswith('ref_'):       # الإحالة للمستخدمين الجدد فقط
        try:
            referrer = int(context.args[0][4:])
            if referrer != uid and SubscriptionSystem.get_user_row(referrer):
                ok, tiers = ReferralSystem.add_referral(referrer, uid)
                if ok:
                    rl = get_lang(referrer)
                    msg = (f"🎉 **إحالة ناجحة!** +{SystemSettings.get('referral_points', 1)} نقطة." if rl == 'ar'
                           else f"🎉 **New referral!** +{SystemSettings.get('referral_points', 1)} point(s).")
                    for th, kind, val in tiers:
                        msg += (f"\n🏅 وصلت إلى {th} إحالات: +{val} {'نقطة' if kind == 'points' else 'يوم اشتراك'}!" if rl == 'ar'
                                else f"\n🏅 You reached {th} referrals: +{val} {'points' if kind == 'points' else 'day(s)'}!")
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
        text = tr('welcome_sub', lang, v=VERSION, plan=plan_name(plan, lang), name=name if ok else '👑', session=session['session'], vol=session['volatility'])
    else:
        tl = trial_left(uid)
        text = tr('welcome_locked', lang, v=VERSION, session=session['session'], trial=tr('trial_line', lang, n=tl) if tl > 0 else '')
    await _safe_reply(update.effective_message, text, reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def return_to_main(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    for k in ('calc', 'rec_cat', 'u_await'):
        context.user_data.pop(k, None)
    await _safe_reply(update.effective_message, tr('main_menu', lang), reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def _flag_gate(msg, uid, lang, key):
    if Flags.is_on(key, uid):
        return True
    await _safe_reply(msg, tr('feature_off', lang))
    return False


async def deny_access(message, lang, reason, info=None, kind='analysis'):
    info = info or {}
    await _safe_reply(message, tr(reason, lang, limit=info.get('limit'), plan=plan_name(info.get('plan'), lang), what=WHAT_LABEL[kind][1 if lang == 'en' else 0]))


def _rec_categories_kb(lang):
    return _kb_back([[cat_label(c, lang)] for c in CATEGORIES], lang)


def _asset_prompt_text(uid, lang, asset):
    st = get_user_setting(uid)
    mode = kl('mode_caution' if st['analysis_mode'] == 'caution' else 'mode_normal', lang)
    shown = ('تلقائي (من الصورة)' if lang == 'ar' else 'Auto (from image)') if asset == 'CHART' else asset_label(asset, lang)
    return tr('send_chart', lang, asset=shown, candle=st['candle'], tt=st['trade_time'], mode=mode)


# ============================================
# القائمة الرئيسية
# ============================================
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

    if B('activate'):
        await _safe_reply(msg, tr('act_prompt', lang), reply_markup=kb_simple(lang, 'back'))
        return ACTIVATE_CODE_MODE
    if B('account'):
        await show_my_account(update, context)
        return MAIN_MENU
    if B('store'):
        if await _flag_gate(msg, uid, lang, 'store') and SystemSettings.get('store_enabled', 1):
            await show_store(msg, uid, lang)
        elif SystemSettings.get('store_enabled', 1) == 0:
            await _safe_reply(msg, tr('feature_off', lang))
        return MAIN_MENU
    if B('support'):
        if not SystemSettings.get('support_enabled', 1):
            await _safe_reply(msg, tr('support_off', lang))
            return MAIN_MENU
        await _safe_reply(msg, tr('support_prompt', lang), reply_markup=kb_simple(lang, 'back'))
        return SUPPORT_MODE
    if B('channel'):
        ch = ChannelSettings.get('main')
        await _safe_reply(msg, tr('channel_txt', lang, ch=ch, url=f"https://t.me/{ch.lstrip('@')}"))
        return MAIN_MENU
    if B('referral'):
        await show_redeem(msg, uid, lang)
        return MAIN_MENU
    if B('top'):
        if await _flag_gate(msg, uid, lang, 'leaderboard'):
            await show_leaderboard(msg, lang, 'points')
        return MAIN_MENU
    if B('redeem'):
        if await _flag_gate(msg, uid, lang, 'redeem'):
            await show_redeem(msg, uid, lang)
        return MAIN_MENU
    if B('history'):
        await show_history(msg, uid, lang)
        return MAIN_MENU
    if B('settings'):
        return await show_settings_hub(update, context)
    if B('calc'):
        if not await _flag_gate(msg, uid, lang, 'calc'):
            return MAIN_MENU
        return await calc_start_text(update, context)
    if B('auto'):
        return await show_auto_menu(update, context)

    if B('analyze') or B('recommend'):
        kind = 'analysis' if B('analyze') else 'rec'
        ok, reason, info = analysis_access(uid, kind)
        if not ok:
            await deny_access(msg, lang, reason, info, kind)
            return MAIN_MENU
        if B('analyze'):
            context.user_data['asset'] = 'CHART'          # الأصل يُقرأ من الصورة تلقائياً
            await _safe_reply(msg, _asset_prompt_text(uid, lang, 'CHART'), reply_markup=kb_simple(lang, 'back'))
            return ANALYZE_MODE
        context.user_data.pop('rec_cat', None)
        await _safe_reply(msg, tr('rec_menu', lang), reply_markup=_rec_categories_kb(lang))
        return RECOMMENDATION_MODE

    if B('chat'):
        if not await _flag_gate(msg, uid, lang, 'chat'):
            return MAIN_MENU
        ok, reason, info = chat_access(uid)
        if not ok:
            await _safe_reply(msg, tr(reason, lang, limit=info.get('limit')), reply_markup=kb_for(uid, lang))
            return MAIN_MENU
        await _safe_reply(msg, tr('chat_prompt', lang), reply_markup=kb_simple(lang, 'stopchat'))
        return CHAT_MODE
    return MAIN_MENU


# ============================================
# الحساب / الاستبدال والإحالة / المتصدرون / السجل
# ============================================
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
                end = datetime.fromisoformat(det['end'])
                rem = end - datetime.now()
                end_info = f"\n⏳ {rem.days}d {rem.seconds // 3600}h | 📅 {end.strftime('%Y-%m-%d %H:%M')}"
            except ValueError:
                pass
        else:
            end_info = "\n♾️"
    else:
        sub = "❌ —"
    lim = lambda f: ('∞' if plan_limit(plan, f) < 0 else plan_limit(plan, f))
    trial = f"🎁 {tr('trial_line', lang, n=trial_left(uid))}\n" if not ok and trial_left(uid) > 0 else ''
    stats, sg, disc, pts, refs = await adb(lambda: (SubscriptionSystem.get_user_stats(uid), SignalStore.stats(uid), Promo.get_discount(uid),
                                                    ReferralSystem.get_points(uid), ReferralSystem.get_referral_count(uid)))
    text = tr('account', lang, uid=uid, name=user.first_name or '—', uname=user.username or '—', sub=sub, end=end_info,
              au=Usage.today(uid, 'analysis'), al=lim('analyses'), ru=Usage.today(uid, 'rec'), rl=lim('recs'), cu=Usage.today(uid, 'chat'), cl=lim('chat'), trial=trial,
              an=stats.get(ANALYSIS_FEATURE, 0), ch=stats.get('chat', 0), rc=stats.get('recommendation', 0), w=sg['win'], l=sg['loss'], d=sg['draw'], wr=sg['winrate'],
              pts=pts, refs=refs, disc=(f"🎟 {disc}%" if disc else ''))
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("📋 نسخ" if lang == 'ar' else "📋 Copy", callback_data="copy_acc")]])
    context.user_data['copy_acc'] = strip_md(text)
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def show_redeem(msg, uid, lang):
    cost = SystemSettings.get('trial_points_cost', 5)
    refs, pts_now = await adb(lambda: (ReferralSystem.get_referral_count(uid), ReferralSystem.get_points(uid)))
    bot_username = (await msg.get_bot().get_me()).username
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(("🎁 شراء كود تجريبي 3 ساعات" if lang == 'ar' else "🎁 Get 3h trial") + f" — {cost}⭐", callback_data="redeem_trial")],
                               [InlineKeyboardButton("🛒 " + ("المتجر" if lang == 'ar' else "Store"), callback_data="st_home")]])
    await _safe_reply(msg, tr('redeem', lang, pts=pts_now, refs=refs, rp=SystemSettings.get('referral_points', 1), cost=cost,
                              tiers=ReferralSystem.tiers_text(lang, refs), link=ReferralSystem.get_referral_link(bot_username, uid)), reply_markup=kb)


async def referral_command(update, context):
    await show_redeem(update.effective_message, update.effective_user.id, get_lang(update.effective_user.id))


async def show_leaderboard(msg, lang, kind, edit=False):
    rows = await adb(ReferralSystem.leaderboard, kind, 10)
    kname = ("النقاط" if kind == 'points' else "الإحالات") if lang == 'ar' else ("Points" if kind == 'points' else "Referrals")
    text = tr('top_title', lang, kind=kname)
    if not rows:
        text += tr('top_empty', lang)
    medals = ['🥇', '🥈', '🥉']
    for i, (u, v) in enumerate(rows):
        text += f"{medals[i] if i < 3 else str(i + 1) + '.'} {SubscriptionSystem.display_name(u)} — {v}\n"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("⭐ " + ("النقاط" if lang == 'ar' else "Points"), callback_data="top_points"),
                                InlineKeyboardButton("👥 " + ("الإحالات" if lang == 'ar' else "Referrals"), callback_data="top_refs")]])
    if edit:
        await _safe_edit(msg, text, reply_markup=kb)
    else:
        await _safe_reply(msg, text, reply_markup=kb)


async def show_history(msg, uid, lang):
    rows = await adb(SignalStore.recent, uid, 10)
    if not rows:
        await _safe_reply(msg, tr('history_empty', lang))
        return
    icon = {'win': '✅', 'loss': '❌', 'draw': '➖', None: '⏳'}
    text = tr('history_title', lang)
    for sid, sym, dec, conf, res, created, knd in rows:
        text += f"#{sid} {'📈' if knd == 'rec' else '📊'} {asset_label(sym, lang)} {DEC_LABEL.get(dec, DEC_LABEL['wait'])[1 if lang == 'en' else 0]} | {conf if conf is not None else '—'}% | {icon.get(res, '⏳')} | {str(created)[:16]}\n"
    sg = await adb(SignalStore.stats, uid)
    await _safe_reply(msg, text + f"\n🎯 ✅ {sg['win']} | ❌ {sg['loss']} | ➖ {sg['draw']} | {sg['winrate']}")


# ============================================
# الإعدادات (رجوع متدرج)
# ============================================
async def show_settings_hub(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    st = get_user_setting(uid)
    mode = kl('mode_caution' if st['analysis_mode'] == 'caution' else 'mode_normal', lang)
    kb = _kb_back([[kl('set_candle', lang), kl('set_mode', lang)], [kl('set_tz', lang), kl('set_lang', lang)]], lang)
    await _safe_reply(update.effective_message, tr('settings_hub', lang, candle=st['candle'], tt=st['trade_time'], mode=mode,
                                                    tz=st['country_timezone'], lng='العربية' if lang == 'ar' else 'English'), reply_markup=kb)
    return SETTINGS_HUB


async def _show_candles(msg, lang):
    await _safe_reply(msg, tr('candle_prompt', lang), reply_markup=_kb_back(grid(CANDLE_SPEEDS, 3), lang))
    return SETTINGS_CANDLE


async def handle_settings_hub(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back'):
        return await return_to_main(update, context)
    if is_btn(text, 'set_candle'):
        return await _show_candles(msg, lang)
    if is_btn(text, 'set_mode'):
        await _safe_reply(msg, tr('mode_prompt', lang), reply_markup=_kb_back([[kl('mode_normal', lang), kl('mode_caution', lang)]], lang))
        return SETTINGS_MODE
    if is_btn(text, 'set_tz'):
        await _safe_reply(msg, tr('tz_prompt', lang, cur=get_user_timezone(uid)), reply_markup=_kb_back(grid(TIMEZONES, 2), lang))
        return SETTINGS_TZ
    if is_btn(text, 'set_lang'):
        await _safe_reply(msg, tr('lang_prompt', lang), reply_markup=_kb_back([["🇸🇦 العربية", "🇬🇧 English"]], lang))
        return SETTINGS_LANG
    return SETTINGS_HUB


async def handle_settings_candle(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back'):
        return await show_settings_hub(update, context)
    if text in CANDLE_SPEEDS:
        save_user_setting(uid, 'candle', text)
        await _safe_reply(msg, tr('time_prompt', lang, c=text), reply_markup=_kb_back(grid(TRADE_TIMES, 2), lang))
        return SETTINGS_TIME
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_CANDLE


async def handle_settings_time(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back'):
        return await _show_candles(msg, lang)
    if text in TRADE_TIMES:
        save_user_setting(uid, 'trade_time', text)
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_TIME


async def handle_settings_mode(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back'):
        return await show_settings_hub(update, context)
    if text in (kl('mode_normal', 'ar'), kl('mode_normal', 'en'), kl('mode_caution', 'ar'), kl('mode_caution', 'en')):
        save_user_setting(uid, 'analysis_mode', 'caution' if text in K['mode_caution'] else 'normal')
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_MODE


async def handle_settings_tz(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back'):
        return await show_settings_hub(update, context)
    tzname = next((t for t in pytz.all_timezones if t.lower() == text.lower()), None)
    if tzname:
        save_user_setting(uid, 'country_timezone', tzname)
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('tz_bad', lang))
    return SETTINGS_TZ


async def handle_settings_lang(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    if is_btn(text, 'back'):
        return await show_settings_hub(update, context)
    if 'English' in text or 'العربية' in text:
        save_user_setting(uid, 'lang', 'en' if 'English' in text else 'ar')
        new = get_lang(uid)
        await _safe_reply(msg, tr('saved', new), reply_markup=kb_for(uid, new))      # الأزرار تتحوّل فوراً للغة الجديدة
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', get_lang(uid)))
    return SETTINGS_LANG


# ============================================
# التفعيل (كود اشتراك / كود هدية)
# ============================================
async def activate_command(update, context):
    lang = get_lang(update.effective_user.id)
    await _safe_reply(update.effective_message, tr('act_prompt', lang), reply_markup=kb_simple(lang, 'back'))
    return ACTIVATE_CODE_MODE


def _end_text(end_iso, lang):
    if not end_iso:
        return 'مدى الحياة' if lang == 'ar' else 'Lifetime'
    return end_iso[:16].replace('T', ' ')


async def handle_activate_code(update, context):
    msg, text, user = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user
    uid = user.id
    lang = get_lang(uid)
    if is_btn(text, 'cancel') or is_btn(text, 'home'):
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
        sub_ok, sub = SubscriptionSystem.add_subscription(uid, data['sub_type'], added_by=ADMIN_ID, duration_seconds=data['duration'], plan=data['plan'])
        if not sub_ok:
            await _safe_reply(msg, tr('err_unknown', lang))
            return ACTIVATE_CODE_MODE
        ActivationGuard.reset(uid)
        await _safe_reply(msg, tr('act_ok', lang, plan=plan_name(sub['plan'], lang), name=sub['name'], end=_end_text(sub['end'], lang), code=code), reply_markup=kb_main(uid, lang))
        await notify_admins(context.bot, f"🎫 **اشتراك جديد بكود**\n👤 @{user.username or uid} (`{uid}`)\n🔑 `{code}`\n💎 {plan_name(sub['plan'])} — {sub['name']}", perm='stats')
        return MAIN_MENU
    ok, kind, val = Promo.redeem(code, uid)
    if not ok:
        ActivationGuard.record_fail(uid)
        await _safe_reply(msg, tr('promo_bad', lang))
        return ACTIVATE_CODE_MODE
    ActivationGuard.reset(uid)
    if kind == 'days':
        _, _, det = SubscriptionSystem.check_subscription(uid)
        await _safe_reply(msg, tr('promo_days', lang, n=val, end=_end_text((det or {}).get('end'), lang)), reply_markup=kb_for(uid, lang))
    elif kind == 'points':
        await _safe_reply(msg, tr('promo_points', lang, n=val), reply_markup=kb_for(uid, lang))
    else:
        await _safe_reply(msg, tr('promo_percent', lang, n=val), reply_markup=kb_for(uid, lang))
    return MAIN_MENU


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
    key = {'days': 'promo_days', 'points': 'promo_points', 'percent': 'promo_percent'}[kind]
    _, _, det = SubscriptionSystem.check_subscription(uid)
    await _safe_reply(update.effective_message, tr(key, lang, n=val, end=_end_text((det or {}).get('end'), lang)))


# ============================================
# تحليل الشارت (صورة)
# ============================================
async def handle_analyze_mode(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back') or is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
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
    path = os.path.join(IMAGE_CACHE_DIR, f"img_{uid}_{int(time.time() * 1000)}.jpg")
    await f.download_to_drive(path)
    return path


async def handle_image_analysis(update, context):
    uid = update.effective_user.id
    msg = update.effective_message
    lang = get_lang(uid)
    ok, reason, info = analysis_access(uid)
    if not ok:
        await deny_access(msg, lang, reason, info)
        return MAIN_MENU
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return ANALYZE_MODE
    path = await _download_image(update, uid)
    if not path:
        await _safe_reply(msg, tr('img_fail', lang))
        return ANALYZE_MODE
    st = get_user_setting(uid)
    try:
        await run_analysis(update, context, [path], context.user_data.get('asset', 'CHART'), [st['candle']], st['trade_time'])
    finally:
        safe_remove(path)
    await _safe_reply(msg, tr('another_chart', lang), reply_markup=kb_simple(lang, 'back'))
    return ANALYZE_MODE


# ============================================
# الدردشة
# ============================================
async def handle_chat_message(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'stopchat') or is_btn(text, 'home'):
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
    system = ("أنت Obeida Trading مساعد ذكي شامل. أجب بالعربية بوضوح وتنظيم." if lang == 'ar' else "You are Obeida Trading, a helpful assistant. Answer clearly in English.")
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
        extra = ("\n\n" + tr('chat_free_note', lang, n=max(0, info['limit'] - Usage.today(uid, 'chat') - 1))) if info.get('free') else ''
        await _deliver(msg, wait, res['content'] + extra)
        await adb(lambda: (Usage.inc(uid, 'chat'), SubscriptionSystem.increment_usage(uid, 'chat'), ReferralSystem.add_points(uid, SystemSettings.get('chat_points', 0), 'chat')))
    else:
        ek = (res or {}).get('error_kind', 'unknown')
        _error_times.append(time.time())
        txt = tr('err_' + ek if ('err_' + ek) in M else 'chat_err', lang)
        if Admins.is_admin(uid):
            txt += f"\n🔍 {ek}: {(res or {}).get('error', '')}"
        await _deliver(msg, wait, txt)
        await _alert_admin_provider(context, ek, (res or {}).get('error', ''))
    return CHAT_MODE


# ============================================
# التوصيات (شارت الفريم المختار فقط)
# ============================================
async def handle_recommendation(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'back'):
        if context.user_data.pop('rec_cat', None):
            await _safe_reply(msg, tr('rec_menu', lang), reply_markup=_rec_categories_kb(lang))
            return RECOMMENDATION_MODE
        return await return_to_main(update, context)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    cat = find_cat(text)
    if cat:
        context.user_data['rec_cat'] = cat
        await _safe_reply(msg, tr('rec_pick', lang, cat=cat_label(cat, lang)), reply_markup=_kb_back(grid([asset_label(a, lang) for a in CATEGORIES[cat]], 2), lang))
        return CATEGORY_SELECTION
    symbol = find_asset(text)
    if not symbol:
        await _safe_reply(msg, tr('unknown', lang))
        return RECOMMENDATION_MODE
    ok, reason, info = analysis_access(uid, 'rec')
    if not ok:
        await deny_access(msg, lang, reason, info, 'rec')
        return MAIN_MENU
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return CATEGORY_SELECTION
    st = get_user_setting(uid)
    frame = st['candle']
    wait = await _safe_reply(msg, tr('rec_fetch', lang, symbol=asset_label(symbol, lang), frames=frame))
    path = await asyncio.get_running_loop().run_in_executor(None, download_chart, symbol, frame)
    try:
        if not path or not os.path.exists(path):
            await _safe_edit(wait, tr('rec_fail', lang))
        else:
            try:
                with open(path, 'rb') as fh:
                    await msg.reply_photo(fh, caption=f"📈 {asset_label(symbol, lang)} ({frame})")
            except Exception as e:
                log.warning("send chart: %s", e)
            await run_analysis(update, context, [path], symbol, [frame], st['trade_time'], wait_msg=wait, kind='rec')
    finally:
        safe_remove(path)
    cat_now = context.user_data.get('rec_cat') or next(iter(CATEGORIES))
    await _safe_reply(msg, tr('rec_next', lang), reply_markup=_kb_back(grid([asset_label(a, lang) for a in CATEGORIES[cat_now]], 2), lang))
    return CATEGORY_SELECTION


# ============================================
# الدعم
# ============================================
async def handle_support(update, context):
    msg, text, user = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user
    uid = user.id
    lang = get_lang(uid)
    if is_btn(text, 'cancel') or is_btn(text, 'home'):
        return await return_to_main(update, context)
    tid = await adb(SupportSystem.create_ticket, uid, user.username or str(uid), "دعم", text)
    await notify_admins(context.bot, f"🆘 **دعم #{tid}**\n\n👤 @{user.username or uid} | ID: `{uid}`\n💬 {text[:800]}\n\nللرد: /reply {tid} ردك", perm='tickets')
    await _safe_reply(msg, tr('support_sent', lang, tid=tid))
    return await return_to_main(update, context)


# ============================================
# حاسبة الحجم (تحفظ رأس المال والمخاطرة لتظهر تلقائياً بكل تحليل)
# ============================================
def _parse_num(text):
    v = to_float(text)
    return v if v is not None and v > 0 else None


async def _calc_ask_capital(msg, lang):
    await _safe_reply(msg, tr('calc_cap', lang), reply_markup=kb_simple(lang, 'back'))
    return CALC_CAPITAL


async def calc_start_text(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    sig = SignalStore.last(uid)
    data = {}
    if sig and sig['entry'] and sig['sl'] and sig['created_at']:
        try:
            age = datetime.utcnow() - datetime.strptime(str(sig['created_at'])[:19], '%Y-%m-%d %H:%M:%S')
            if age < timedelta(hours=6):
                data = {'entry': sig['entry'], 'sl': sig['sl'], 'tps': [sig['tp1'], sig['tp2'], sig['tp3']], 'symbol': sig['symbol']}
        except ValueError:
            pass
    context.user_data['calc'] = data
    return await _calc_ask_capital(update.effective_message, lang)


async def calc_from_signal(update, context):
    q = update.callback_query
    await q.answer()
    uid = update.effective_user.id
    lang = get_lang(uid)
    if not Flags.is_on('calc', uid):
        await _safe_reply(q.message, tr('feature_off', lang))
        return None
    sig = SignalStore.get(int(q.data.split('_')[1]))
    data = {}
    if sig and sig['user_id'] == uid and sig['entry'] and sig['sl']:
        data = {'entry': sig['entry'], 'sl': sig['sl'], 'tps': [sig['tp1'], sig['tp2'], sig['tp3']], 'symbol': sig['symbol']}
    context.user_data['calc'] = data
    return await _calc_ask_capital(q.message, lang)


async def calc_capital(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_CAPITAL
    context.user_data.setdefault('calc', {})['capital'] = v
    await _safe_reply(msg, tr('calc_risk', lang), reply_markup=_kb_back([["0.5", "1", "2"], ["3", "5"]], lang))
    return CALC_RISK


async def _calc_finish(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    d = context.user_data.get('calc', {})
    r = position_for_signal(d.get('symbol', ''), d['capital'], d['risk'], d['entry'], d['sl'], d.get('tps') or []) if d.get('symbol') else None
    base = position_size(d['capital'], d['risk'], d['entry'], d['sl'])
    if not base:
        await _safe_reply(update.effective_message, tr('calc_bad', lang))
        return CALC_ENTRY
    units, lots = (r['units'], r['lots']) if r else (base['units'], base['lots'])
    tps = ''
    for i, tp in enumerate(d.get('tps') or [], 1):
        if tp:
            tps += f"🎯 TP{i}: {fmt_price(tp)} → +{units * abs(tp - d['entry']):,.2f}\n"
    await _safe_reply(update.effective_message, tr('calc_result', lang, cap=f"{d['capital']:,.2f}", risk=d['risk'], amt=f"{base['amount']:,.2f}",
                                                    entry=fmt_price(d['entry']), sl=fmt_price(d['sl']), dist=fmt_price(base['distance']),
                                                    units=f"{units:,.2f}", lots=f"{lots:.3f}", tps=tps), reply_markup=kb_for(uid, lang))
    save_user_setting(uid, 'capital', d['capital'])
    save_user_setting(uid, 'risk_pct', d['risk'])
    await _safe_reply(update.effective_message, tr('calc_saved', lang, cap=f"{d['capital']:,.0f}", risk=f"{d['risk']:g}"))
    context.user_data.pop('calc', None)
    return MAIN_MENU


async def calc_risk(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None or v > 100:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_RISK
    d = context.user_data.setdefault('calc', {})
    d['risk'] = v
    if d.get('entry') and d.get('sl'):
        return await _calc_finish(update, context)
    await _safe_reply(msg, tr('calc_entry', lang), reply_markup=kb_simple(lang, 'back'))
    return CALC_ENTRY


async def calc_entry(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_ENTRY
    context.user_data['calc']['entry'] = v
    await _safe_reply(msg, tr('calc_sl', lang))
    return CALC_SL


async def calc_sl(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_SL
    context.user_data['calc']['sl'] = v
    return await _calc_finish(update, context)


# ============================================
# المتجر (دفع USDT عبر الأدمن)
# ============================================
PLAN_DESC = {
    'basic': ("🥉 **Basic**", "تحليل شارت وتوصيات بحدود يومية أساسية", "Chart analysis & signals with basic daily limits"),
    'pro': ("🥈 **Pro**", "حدود أعلى + رسم المستويات + التوصية الآلية", "Higher limits + level drawing + auto signals"),
    'vip': ("🥇 **VIP**", "أعلى الحدود + كل الميزات", "Highest limits + every feature"),
}


def _contact_url():
    ch = (ChannelSettings.get('support') or '').lstrip('@')
    return f"https://t.me/{ch}" if ch else None


def _money(x):
    return f"{x:g}$"


async def show_store(msg, uid, lang, edit=False):
    ar = lang == 'ar'
    text = ("🛒 **المتجر**\n━━━━━━━━━━━━━━━━━━\nاختر الباقة:\n" if ar else "🛒 **Store**\n━━━━━━━━━━━━━━━━━━\nChoose a plan:\n")
    for p in PURCHASABLE_PLANS:
        title, d_ar, d_en = PLAN_DESC[p]
        text += f"\n{title}\n{d_ar if ar else d_en}\n"
    rows = [[InlineKeyboardButton(plan_name(p, lang), callback_data=f"st_p_{p}") for p in PURCHASABLE_PLANS]]
    if _contact_url():
        rows.append([InlineKeyboardButton("💬 " + ("تواصل مع الأدمن" if ar else "Contact admin"), url=_contact_url())])
    kb = InlineKeyboardMarkup(rows)
    if edit and await _safe_edit(msg, text, reply_markup=kb):
        return
    await _safe_reply(msg, text, reply_markup=kb)


def _plan_card(plan, lang):
    ar = lang == 'ar'
    g = lambda f: SystemSettings.get(f'limit_{plan}_{f}', -1)
    fmt = lambda v: '∞' if v < 0 else str(v)
    title, d_ar, d_en = PLAN_DESC[plan]
    return (f"{title}\n{d_ar if ar else d_en}\n━━━━━━━━━━━━━━━━━━\n"
            f"📊 {'تحليلات/يوم' if ar else 'Analyses/day'}: {fmt(g('analyses'))}\n📈 {'توصيات/يوم' if ar else 'Signals/day'}: {fmt(g('recs'))}\n"
            f"💬 {'دردشات/يوم' if ar else 'Chats/day'}: {fmt(g('chat'))}\n🖼 {'رسم المستويات' if ar else 'Level drawing'}: {'✅' if PLANS[plan]['draw'] else '❌'}\n")


async def store_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    lang = get_lang(uid)
    ar = lang == 'ar'
    msg = q.message
    if data == 'st_home':
        await show_store(msg, uid, lang, edit=True)
    elif data.startswith('st_p_'):
        plan = data[5:]
        if plan not in PURCHASABLE_PLANS:
            return True
        rows, any_price = [], False
        for t in STORE_TYPES:
            pr = Store.price(plan, t)
            if pr is not None:
                any_price = True
                rows.append([InlineKeyboardButton(f"{TYPE_LABEL[t][0 if ar else 1]} — {_money(pr)}", callback_data=f"st_b_{plan}_{t}")])
        if _contact_url():
            rows.append([InlineKeyboardButton("💬 " + ("تواصل مع الأدمن" if ar else "Contact admin"), url=_contact_url())])
        rows.append([InlineKeyboardButton(kl('back', lang), callback_data="st_home")])
        tail = ("\nاختر المدة:" if ar else "\nChoose duration:") if any_price else ("\n⚠️ غير متاح للشراء حالياً — تواصل مع الأدمن." if ar else "\n⚠️ Not available — contact admin.")
        await _safe_edit(msg, _plan_card(plan, lang) + tail, reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith('st_b_'):
        _, _, plan, stype = data.split('_')
        pr = Store.price(plan, stype)
        if plan not in PURCHASABLE_PLANS or stype not in STORE_TYPES or pr is None or not SystemSettings.get('store_enabled', 1):
            await _safe_reply(msg, "⚠️ " + ("غير متاح حالياً — تواصل مع الأدمن." if ar else "Unavailable — contact admin."))
            return True
        trc, bep = SystemSettings.get('usdt_trc20_address', ''), SystemSettings.get('usdt_bep20_address', '')
        rows = []
        if trc or bep:
            oid = Store.create_order(uid, plan, stype, pr)
            text = (f"🧾 **{'طلب' if ar else 'Order'} #{oid}**\n💎 {plan_name(plan, lang)} — {TYPE_LABEL[stype][0 if ar else 1]}\n"
                    f"💰 {'المبلغ' if ar else 'Amount'}: **{_money(pr)} USDT**\n━━━━━━━━━━━━━━━━━━\n")
            if trc:
                text += f"TRC20:\n`{trc}`\n"
            if bep:
                text += f"BEP20:\n`{bep}`\n"
            text += ("\nبعد التحويل اضغط «أرسلت المبلغ» وأرسل **hash المعاملة**؛ سيؤكدها الأدمن ويصلك الكود." if ar else
                     "\nAfter paying tap “I paid” and send the **transaction hash**; the admin confirms and you receive your code.")
            rows.append([InlineKeyboardButton("✅ " + ("أرسلت المبلغ" if ar else "I paid"), callback_data=f"st_tx_{oid}")])
            rows.append([InlineKeyboardButton("❌ " + ("إلغاء الطلب" if ar else "Cancel"), callback_data=f"st_x_{oid}")])
        else:
            text = ("ℹ️ الدفع الآلي غير متاح حالياً. تواصل مع الأدمن لإتمام الشراء:\n" if ar else "ℹ️ Online payment isn't available now. Contact the admin to buy:\n") + \
                   f"💎 {plan_name(plan, lang)} — {TYPE_LABEL[stype][0 if ar else 1]} — {_money(pr)}"
        if _contact_url():
            rows.append([InlineKeyboardButton("💬 " + ("تواصل مع الأدمن" if ar else "Contact admin"), url=_contact_url())])
        await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith('st_tx_'):
        oid = int(data[6:])
        order = Store.get_order(oid)
        if not order or order['user_id'] != uid or order['status'] not in ('pending', 'awaiting_admin'):
            await _safe_reply(msg, tr('unknown', lang))
            return True
        context.user_data['u_await'] = ('tx', oid)
        await _safe_reply(msg, "✍️ " + ("أرسل hash المعاملة الآن:" if ar else "Send the transaction hash now:"), reply_markup=kb_simple(lang, 'back'))
    elif data.startswith('st_x_'):
        oid = int(data[5:])
        order = Store.get_order(oid)
        if order and order['user_id'] == uid and Store.reject(oid):
            await _safe_edit(msg, "❌ " + ("أُلغي الطلب." if ar else "Order cancelled."))
    return True


async def user_awaiting_router(update, context):
    """يلتقط الردّ المنتظَر من المستخدم (مثل hash الدفع) قبل القائمة"""
    aw = context.user_data.get('u_await')
    msg = update.effective_message
    if not aw or not msg or not msg.text:
        return
    uid = update.effective_user.id
    lang = get_lang(uid)
    text = msg.text.strip()
    context.user_data.pop('u_await', None)
    if is_btn(text, 'cancel') or is_btn(text, 'back') or is_btn(text, 'home'):
        await _safe_reply(msg, tr('main_menu', lang), reply_markup=kb_for(uid, lang))
        raise ApplicationHandlerStop
    kind, oid = aw
    if kind == 'tx':
        tx = re.sub(r'\s+', '', text)[:120]
        if len(tx) < 8:
            context.user_data['u_await'] = aw
            await _safe_reply(msg, "❌ " + ("hash غير صالح، أعد الإرسال:" if lang == 'ar' else "Invalid hash, send again:"))
            raise ApplicationHandlerStop
        if Store.set_tx(oid, uid, tx):
            order = Store.get_order(oid)
            await _safe_reply(msg, "✅ " + ("استلمنا الـ hash، بانتظار تأكيد الإدارة (غالباً دقائق)." if lang == 'ar' else "Hash received; awaiting admin confirmation."), reply_markup=kb_for(uid, lang))
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تأكيد", callback_data=f"sta_ok_{oid}"), InlineKeyboardButton("❌ رفض", callback_data=f"sta_no_{oid}")]])
            await notify_admins(context.bot, f"💳 **دفعة بانتظار التأكيد** #{oid}\n👤 `{uid}`\n💎 {plan_name(order['plan'])} — {order['sub_type']}\n💰 {_money(order['amount_usdt'])} USDT\n🔗 `{tx}`",
                                perm='payments', reply_markup=kb)
        else:
            await _safe_reply(msg, tr('unknown', lang), reply_markup=kb_for(uid, lang))
    raise ApplicationHandlerStop


async def deliver_paid_order(bot, order, code):
    lang = get_lang(order['user_id'])
    txt = (f"🎉 **تم تأكيد دفعك!** (طلب #{order['id']})\n💎 {plan_name(order['plan'])} — {order['sub_type']}\n🔑 كودك:\n`{code}`\n\nفعّله من زر «🔑 تفعيل اشتراك» أو /activate"
           if lang == 'ar' else
           f"🎉 **Payment confirmed!** (order #{order['id']})\n💎 {plan_name(order['plan'], 'en')} — {order['sub_type']}\n🔑 Your code:\n`{code}`\n\nActivate it via /activate")
    await _send(bot, order['user_id'], txt)


# ============================================
# Callbacks للمستخدم
# ============================================
async def user_callback(update, context, data):
    """يرجع True إن عولج"""
    q = update.callback_query
    uid = update.effective_user.id
    lang = get_lang(uid)

    if data == "copy_acc":
        t = context.user_data.get('copy_acc')
        await _safe_reply(q.message, tr('copy_hdr', lang, t=t) if t else tr('unknown', lang))
        return True
    if data.startswith("top_"):
        if Flags.is_on('leaderboard', uid):
            await show_leaderboard(q.message, lang, data[4:], edit=True)
        return True
    if data.startswith("st_"):
        return await store_callback(update, context, data)

    if data == "redeem_trial":
        if not Flags.is_on('redeem', uid):
            await _safe_reply(q.message, tr('feature_off', lang))
            return True
        cost = SystemSettings.get('trial_points_cost', 5)
        ok_sub, _, _d = SubscriptionSystem.check_subscription(uid)
        if ok_sub and not Admins.is_admin(uid):
            await _safe_reply(q.message, "ℹ️ " + ("لديك اشتراك نشط بالفعل." if lang == 'ar' else "You already have an active subscription."))
            return True
        if not ReferralSystem.spend_points(uid, cost):
            await _safe_reply(q.message, tr('redeem_fail', lang))
            return True
        ok, sub = SubscriptionSystem.add_subscription(uid, 'trial3h', plan='trial')
        if not ok:
            ReferralSystem.add_points(uid, cost, 'refund')
            await _safe_reply(q.message, tr('err_unknown', lang))
            return True
        oid = Store.log_points_order(uid, 'trial3h', cost)
        await _safe_reply(q.message, tr('redeem_ok', lang, cost=cost, end=_end_text(sub['end'], lang)), reply_markup=kb_main(uid, lang))
        await notify_admins(context.bot, f"⭐ **تجربة بالنقاط** — `{uid}` ({cost} نقاط) طلب #{oid}", perm='stats')
        return True

    if data.startswith("res_"):
        _, sid, res = data.split('_')
        done = await adb(SignalStore.set_result, int(sid), uid, res)
        sg = await adb(SignalStore.stats, uid)
        icon = {'win': '✅', 'loss': '❌', 'draw': '➖'}[res]
        await q.answer((f"{icon} " if done else "⛔ ") + f"✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} | {sg['winrate']}", show_alert=False)
        return True

    if data.startswith("draw_"):
        sig = SignalStore.get(int(data.split('_')[1]))
        if not sig or sig['user_id'] != uid:
            return True
        if not Flags.is_on('draw_levels', uid):
            await _safe_reply(q.message, "🔒 " + ("ميزة رسم المستويات لباقتي Pro و VIP." if lang == 'ar' else "Level drawing is for Pro and VIP plans."))
            return True
        src = keep_path(sig['id'], 0)
        if not os.path.exists(src):
            await _safe_reply(q.message, "⌛ " + ("انتهت صلاحية الصورة المحفوظة." if lang == 'ar' else "The saved image has expired."))
            return True
        wait = await _safe_reply(q.message, "🖼 ...")
        b64 = encode_image(src)
        calib = await request_calibration(b64) if b64 else None
        out = os.path.join(IMAGE_CACHE_DIR, f"lv_{sig['id']}_{int(time.time())}.png")
        levels = {'ENTRY': sig['entry'], 'SL': sig['sl'], 'TP1': sig['tp1'], 'TP2': sig['tp2'], 'TP3': sig['tp3']}
        mode = await asyncio.get_running_loop().run_in_executor(None, draw_levels, src, levels, calib, out)
        cap = (("📍 مواضع تقريبية حسب قراءة محور الأسعار — تحقق بصرياً." if lang == 'ar' else "📍 Approximate positions from the price axis — verify visually.")
               if mode == 'precise' else ("📋 لوحة المستويات (تعذّرت معايرة المحور)." if lang == 'ar' else "📋 Levels panel (axis calibration failed)."))
        try:
            with open(out, 'rb') as fh:
                await q.message.reply_photo(fh, caption=cap)
            await wait.delete()
        finally:
            safe_remove(out)
        return True

    if data.startswith("redo_"):
        sig = SignalStore.get(int(data.split('_')[1]))
        if not sig or sig['user_id'] != uid:
            return True
        frames = sig['candle'].split(',')
        paths = [keep_path(sig['id'], i) for i in range(len(frames))]
        if not all(os.path.exists(p) for p in paths):
            await _safe_reply(q.message, "⌛ " + ("انتهت صلاحية الصور المحفوظة، أرسل الشارت من جديد." if lang == 'ar' else "Saved images expired, send the chart again."))
            return True
        if not rate_limiter.is_allowed(uid):
            await _safe_reply(q.message, tr('rate_limited', lang))
            return True
        sym = sig['symbol'] if sig['symbol'] in ALL_ASSETS else 'CHART'
        await run_analysis(update, context, paths, sym, frames, sig['trade_time'], kind=sig.get('kind') or 'analysis')
        return True
    return False


# ============================================
# أوامر مساعدة + بوابة الصيانة/الحظر
# ============================================
async def stop_command(update, context):
    return await return_to_main(update, context)


async def cancel_command(update, context):
    for k in ('awaiting', 'awaiting_target', 'u_await'):
        context.user_data.pop(k, None)
    return await return_to_main(update, context)


async def account_command(update, context):
    await show_my_account(update, context)
    return MAIN_MENU


async def top_command(update, context):
    await show_leaderboard(update.effective_message, get_lang(update.effective_user.id), 'points')


async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """بوابة عامة: وضع الصيانة + المحظورون (الأدمن مستثنى)"""
    user = update.effective_user
    if not user or Admins.is_admin(user.id):
        return
    text = None
    if SystemSettings.get('maintenance', 0) == 1:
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


# ============================================
# أدوات الأدمن
# ============================================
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
    """أسطر [النص|https://رابط] تتحول إلى أزرار وتُحذف من النص"""
    btns, lines = [], []
    for line in (text or '').split('\n'):
        m = re.fullmatch(r'\s*\[(.+?)\|(https?://\S+)\]\s*', line)
        if m:
            btns.append((m.group(1), m.group(2)))
        else:
            lines.append(line)
    return "\n".join(lines).strip(), btns


async def start_admin(update, context):
    await _safe_reply(update.effective_message, "👑 **لوحة الأدمن**\n\nاختر القسم (📖 «شرح لوحة الأدمن» يوضح كل زر):", reply_markup=admin_main_keyboard())
    return ADMIN_MAIN


async def handle_admin_main(update, context):
    uid = update.effective_user.id
    if not Admins.is_admin(uid):
        return await return_to_main(update, context)
    text = (update.effective_message.text or '').strip()
    if is_btn(text, 'home'):
        return await return_to_main(update, context)
    routes = {"📊 الإحصائيات": admin_stats, "👥 المستخدمين": admin_users, "🎫 أكواد التفعيل": admin_codes_menu,
              "⚙️ إعدادات النظام": admin_settings, "📢 القنوات": admin_channels, "📨 إذاعة": bc_start,
              "🏆 مسابقة": admin_contest_menu, "🤖 توصية الأدمن": admin_auto_menu, "📰 الأخبار والجلسات": admin_news_menu,
              "🆘 التذاكر": admin_tickets, "💳 المدفوعات": admin_payments, "📜 سجل العمليات": admin_audit_view,
              "🛠 النظام": admin_system, "📖 شرح لوحة الأدمن": admin_help}
    if text in routes:
        await routes[text](update, context)
    else:
        await start_admin(update, context)
    return ADMIN_MAIN


# ============================================
# شرح لوحة الأدمن
# ============================================
ADMIN_HELP = {
    'stats': ("📊 الإحصائيات", "يعرض المستخدمين (نشط/محظور)، الباقات، التحليلات والنتائج، الإيراد التقديري (من الأكواد المستخدمة)، الأكواد، الاشتراكات التي تنتهي خلال 24 ساعة، والتذاكر المفتوحة. زر 🔄 يحدّث الأرقام. التقرير اليومي يصلك تلقائياً."),
    'users': ("👥 المستخدمين", "قائمة آخر المستخدمين + بحث (ID/يوزر/اسم). بطاقة المستخدم: ➕ إضافة/تمديد اشتراك (باقة ثم مدة)، ❌ إلغاء اشتراك، 🚫 حظر/فك حظر، 💬 رسالة مباشرة، ⭐ تعديل النقاط (+/−). التمديد يُضاف فوق المتبقي."),
    'codes': ("🎫 أكواد التفعيل", "توليد كود/10/50/100 (الكثير يصل كملف). «كود مخصص»: عدد + أيام صلاحية + مستخدم محدد + ملاحظة. الأنواع: تجريبي 3 ساعات، يوم، أسبوع، أسبوعان، شهر لكل باقة (Basic/Pro/VIP/تجريبي). تعطيل كود يمنع استخدامه. الأكواد المشتراة من المتجر تُولَّد تلقائياً بعد تأكيدك."),
    'settings': ("⚙️ إعدادات النظام", "كل شيء قابل للتعديل ويُحفظ في Supabase فوراً: عدد التحليلات/الدردشات المجانية (الافتراضي 0 = مغلق)، حدود كل باقة، حد ثقة النشر، الاعتماد قبل النشر، الصيانة، نقاط الإحالة، سعر كود التجربة بالنقاط، عناوين محفظة USDT، التوصية الآلية، الأخبار والجلسات. أزرار المستخدم تتغير تلقائياً حسب هذه الإعدادات."),
    'channels': ("📢 القنوات", "ربط القناة الرئيسية (النشر)، المجموعة (الأخبار)، الدعم، وقناة نسخ. يجب أن يكون البوت مشرفاً. يتم اختبار الربط بإرسال رسالة تجريبية تُحذف."),
    'broadcast': ("📨 إذاعة", "اختر الفئة (الكل/مشتركون/منتهون/غير مشتركين) ثم القالب أو اكتب نصاً/صورة. أضف أزراراً بسطر [النص|https://رابط]. «إرسال الآن» أو «جدولة» بصيغة +30m أو 21:30 أو 2026-12-01 18:00. القوالب قابلة للتعديل."),
    'contest': ("🏆 مسابقة", "➕ مسابقة جديدة: اختر نوع الجائزة (اشتراك/نقاط/نص حر) ثم أرسل: عنوان | قيمة الجائزة | تفاصيل | مدة بالساعات (افتراضي 10). اختر القناة أو المجموعة. يظهر زر تسجيل؛ كل مستخدم اسم واحد فقط، وتصويت واحد لكل شخص (ولا يصوّت لنفسه). عند الانتهاء يُمنح الفائز الجائزة تلقائياً ويُعلن بالقناة. يمكنك تعديل وإنهاء/إلغاء المسابقة."),
    'auto': ("🤖 توصية الأدمن", "بحث آلي مستمر عن صفقات: تشغيل/إيقاف، المدة بين بحث وآخر، الفريم، مدة الصفقة، أصول محددة (مثل الذهب فقط)، حد الثقة، والنشر بالقناة و/أو المجموعة. النتائج المنشورة تدخل تقرير النتائج اليومي."),
    'news': ("📰 الأخبار والجلسات", "تفعيل/إيقاف نشر الأخبار عالية التأثير بالمجموعة تلقائياً (قبل الخبر بمدة تحددها)، وحذف الأقدم من المدة المحددة (افتراضي 24 ساعة). وتنبيه بداية الجلسات بالقناة مع هل الجلسة مناسبة للتداول ولماذا."),
    'tickets': ("🆘 التذاكر", "رسائل الدعم من المستخدمين. افتح التذكرة واضغط 💬 رد، أو استخدم /reply رقم النص."),
    'payments': ("💳 المدفوعات", "طلبات الشراء بـ USDT بانتظار التأكيد. تحقق من الـ hash في محفظتك ثم ✅ تأكيد (يُولَّد كود ويصل للعميل تلقائياً) أو ❌ رفض. تعديل الأسعار: /set_store_price الباقة المدة السعر."),
    'system': ("🛠 النظام", "وضع الصيانة، فحص الصحة، تصدير الإشارات CSV، تقرير اليوم، أعلام الميزات (تفعيل لكل باقة/نسبة طرح/استثناء مستخدم)، أداء الإشارات، منشورات بانتظار الاعتماد، تقرير القناة، الأدمن المساعدون."),
    'cmds': ("⌨️ أوامر الأدمن", "/add_sub /extend /gen_code /del_code /promo_new /promo_list /promo_off /set_conf /set_price /set_store_price /flag /find /report /health /maintenance /add_admin /del_admin /orders /clear (حذف توصيات القناة أو أخبار المجموعة حسب مكان الأمر)."),
}


async def admin_help(update, context):
    rows = grid([InlineKeyboardButton(t, callback_data=f"ah_{k}") for k, (t, _b) in ADMIN_HELP.items()], 2)
    await _safe_reply(update.effective_message, "📖 **شرح لوحة الأدمن**\nاختر القسم:", reply_markup=InlineKeyboardMarkup(rows))


# ============================================
# الإحصائيات
# ============================================
def build_report(days=1):
    s = SubscriptionSystem.get_stats()
    cs = ActivationCodes.get_stats()
    nu = SubscriptionSystem.new_users_by_day(7)
    sg_d, sg_w, sg_all = SignalStore.stats(since_days=days), SignalStore.stats(since_days=7), SignalStore.stats()
    plans = SubscriptionSystem.plan_counts()
    with db_conn() as c:
        refs = c.execute("SELECT COUNT(*) FROM referrals").fetchone()[0]
        pts = c.execute("SELECT COALESCE(SUM(points),0) FROM user_points").fetchone()[0]
        tickets = c.execute("SELECT COUNT(*) FROM support_tickets WHERE status='open'").fetchone()[0]
        errs = c.execute("SELECT COUNT(*) FROM data_log WHERE action='error' AND timestamp >= datetime('now', ?)", (f"-{days} days",)).fetchone()[0]
        orders = c.execute("SELECT COUNT(*) FROM store_orders WHERE status='awaiting_admin'").fetchone()[0]
    with db_conn(SUB_DB) as c:
        expiring = c.execute("SELECT COUNT(*) FROM active_subscriptions WHERE is_active=1 AND end_date IS NOT NULL AND end_date BETWEEN ? AND ?",
                             (now_iso(), (datetime.now() + timedelta(days=1)).isoformat())).fetchone()[0]
    return (f"📊 **إحصائيات النظام** (V{VERSION})\n━━━━━━━━━━━━━━━━━━\n"
            f"👥 **المستخدمون:** {s['total_users']} | نشطون: {s['active_users']} | محظورون: {s['blocked_users']}\n"
            f"🆕 جدد آخر 7 أيام: {sum(v for _, v in nu)}  {sparkline([v for _, v in nu])}\n"
            f"💎 الباقات: " + (" | ".join(f"{plan_name(p)}: {n}" for p, n in plans.items()) or '—') + "\n\n"
            f"📈 **الإشارات:** {days} يوم: {sg_d['total']} | 7 أيام: {sg_w['total']} | الكل: {sg_all['total']}\n"
            f"🎯 نتائج: ✅ {sg_all['win']} ❌ {sg_all['loss']} ➖ {sg_all['draw']} — نجاح {sg_all['winrate']}\n\n"
            f"💰 **إيراد تقديري:** يوم: {ActivationCodes.revenue_since(1)} | أسبوع: {ActivationCodes.revenue_since(7)} | شهر: {ActivationCodes.revenue_since(30)}\n"
            f"🎫 الأكواد: {cs['total']} (مستخدمة {cs['used']} / متاحة {cs['available']} / معطلة {cs['disabled']})\n"
            f"⏳ اشتراكات تنتهي خلال 24س: {expiring}\n👥 إحالات: {refs} | ⭐ نقاط متداولة: {pts}\n"
            f"🆘 تذاكر مفتوحة: {tickets} | 💳 مدفوعات معلّقة: {orders} | ⚠️ أخطاء: {errs}")


async def admin_stats(update, context):
    if await _guard(update, 'stats'):
        await _safe_reply(update.effective_message, build_report(), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔄 تحديث", callback_data="admin_refresh_stats")]]))


# ============================================
# المستخدمون
# ============================================
def _users_list(users, title):
    text = f"{title}\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for uid, uname, fname, _c, _l, blocked, sub, _e, plan in users:
        st = "🚫" if blocked else "✅"
        text += f"{st} `{uid}` @{uname or '—'} | {plan_name(plan) + ' ' if plan else ''}{sub or 'بدون'}\n"
        kb.append([InlineKeyboardButton(f"{st} {uname or fname or uid}", callback_data=f"admin_user_{uid}")])
    kb = kb[:15] + [[InlineKeyboardButton("🔍 بحث عن مستخدم", callback_data="admin_search")]]
    return text, InlineKeyboardMarkup(kb)


async def admin_users(update, context):
    if not await _guard(update, 'users'):
        return
    users = SubscriptionSystem.get_all_users(limit=15)
    text, kb = _users_list(users, "👥 **آخر المستخدمين:**") if users else ("لا يوجد مستخدمون.", InlineKeyboardMarkup([[InlineKeyboardButton("🔍 بحث", callback_data="admin_search")]]))
    await _safe_reply(update.effective_message, text, reply_markup=kb)


def render_user_card(uid):
    info = SubscriptionSystem.get_user_row(uid)
    if not info:
        return None
    ok, name, det = SubscriptionSystem.check_subscription(uid)
    stats = SubscriptionSystem.get_user_stats(uid)
    sg = SignalStore.stats(uid)
    text = (f"👤 **تفاصيل المستخدم**\n━━━━━━━━━━━━━━━━━━\n🆔 `{uid}`\n📛 {info[2] or '—'} | @{info[1] or '—'}\n📅 انضم: {info[3]}\n⏰ آخر نشاط: {info[4]}\n"
            f"🚫 محظور: {'نعم' if info[5] else 'لا'}\n━━━━━━━━━━━━━━━━━━\n💎 الاشتراك: {(plan_name(det.get('plan')) + ' — ' + name) if ok else '❌ لا يوجد'}\n")
    if ok and det.get('end'):
        text += f"📅 ينتهي: {det['end'][:16]}\n"
    disc = Promo.get_discount(uid)
    text += (f"━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {stats.get(ANALYSIS_FEATURE, 0)} | دردشات: {stats.get('chat', 0)}\n🎯 ✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} ({sg['winrate']})\n"
             f"⭐ النقاط: {ReferralSystem.get_points(uid)} | 👥 الإحالات: {ReferralSystem.get_referral_count(uid)}\n🎁 تجربة مستخدمة: {get_user_setting(uid)['trial_used']}\n"
             + (f"🎟 خصم جاهز: {disc}%\n" if disc else ''))
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ إضافة/تمديد اشتراك", callback_data=f"admin_addsub_{uid}"), InlineKeyboardButton("❌ إلغاء الاشتراك", callback_data=f"admin_revokesub_{uid}")],
        [InlineKeyboardButton("🔓 فك الحظر" if info[5] else "🚫 حظر", callback_data=f"admin_block_{uid}"), InlineKeyboardButton("💬 رسالة", callback_data=f"admin_msg_{uid}")],
        [InlineKeyboardButton("⭐ نقاط (+/−)", callback_data=f"admin_points_{uid}")], [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_users")]])
    return text, kb


# ============================================
# أكواد التفعيل
# ============================================
async def admin_codes_menu(update, context):
    if not await _guard(update, 'codes'):
        return
    st = ActivationCodes.get_stats()
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ كود", callback_data="admin_gcount_1"), InlineKeyboardButton("📦 10", callback_data="admin_gcount_10")],
        [InlineKeyboardButton("📦 50 (ملف)", callback_data="admin_gcount_50"), InlineKeyboardButton("📦 100 (ملف)", callback_data="admin_gcount_100")],
        [InlineKeyboardButton("🎛 كود مخصص (مستخدم/انتهاء/ملاحظة)", callback_data="admin_gcustom")],
        [InlineKeyboardButton("📋 المتاحة", callback_data="admin_list_codes"), InlineKeyboardButton("🗑 تعطيل كود", callback_data="admin_disable_code")]])
    await _safe_reply(update.effective_message, f"🎫 **أكواد التفعيل**\n━━━━━━━━━━━━━━━━━━\n• الإجمالي: {st['total']}\n• المستخدمة: {st['used']}\n• المتاحة: {st['available']}\n• المعطّلة: {st['disabled']}\n\nاختر الإجراء:", reply_markup=kb)


def _plan_buttons(prefix):
    return InlineKeyboardMarkup([[InlineKeyboardButton(plan_name(p), callback_data=f"{prefix}{p}") for p in CODE_PLANS]])


def _type_buttons(prefix):
    return InlineKeyboardMarkup(grid([InlineKeyboardButton(lbl, callback_data=f"{prefix}{t}") for t, lbl in SUB_BUTTONS], 2))


async def generate_codes(update, context, count, plan, sub_type, **opts):
    uid = update.effective_user.id
    codes = [r['code'] for r in (ActivationCodes.generate_code(sub_type, uid, plan=plan, **opts) for _ in range(count)) if r]
    if not codes:
        await _safe_reply(update.effective_message, "❌ فشل التوليد.")
        return
    audit(uid, 'gen_codes', f"{count}x{plan}/{sub_type}", str(opts))
    head = f"🎫 تم توليد {len(codes)} كود\n💎 {plan_name(plan)} — {SUBSCRIPTION_TYPES[sub_type]['name']}\n"
    if len(codes) > 10:
        await update.effective_message.reply_document(document=io.BytesIO("\n".join(codes).encode()), filename=f"codes_{plan}_{sub_type}_{len(codes)}.txt", caption=head)
    else:
        await _safe_reply(update.effective_message, f"{head}━━━━━━━━━━━━━━━━━━\n" + "\n".join(f"`{c}`" for c in codes) + "\n\n⚠️ احفظها الآن")


# ============================================
# إعدادات النظام + القنوات
# ============================================
def settings_page(page):
    keys = list(SETTINGS_META)
    per = 8
    pages = (len(keys) + per - 1) // per
    page = max(0, min(page, pages - 1))
    rows = []
    for k in keys[page * per:(page + 1) * per]:
        typ, label = SETTINGS_META[k][:2]
        val = SystemSettings.get(k)
        disp = ('✅' if val == 1 else '❌') if typ == 'bool' else (str(val)[:14] or '—')
        rows.append([InlineKeyboardButton(f"{label}: {disp}", callback_data=f"admin_cfg_{k}")])
    nav = ([InlineKeyboardButton("◀️", callback_data=f"admin_cfgpage_{page - 1}")] if page > 0 else []) + \
          ([InlineKeyboardButton("▶️", callback_data=f"admin_cfgpage_{page + 1}")] if page < pages - 1 else [])
    if nav:
        rows.append(nav)
    return f"⚙️ **إعدادات النظام** ({page + 1}/{pages})\nاضغط على إعداد لتعديله.", InlineKeyboardMarkup(rows)


async def admin_settings(update, context):
    if await _guard(update, 'settings'):
        text, kb = settings_page(0)
        await _safe_reply(update.effective_message, text, reply_markup=kb)


async def admin_channels(update, context):
    if not await _guard(update, 'settings'):
        return
    names = {'main': 'القناة الرئيسية (النشر)', 'support': 'الدعم', 'group': 'المجموعة (الأخبار)', 'backup': 'قناة النسخ'}
    text = "📢 **إدارة القنوات**\n━━━━━━━━━━━━━━━━━━\n" + "\n".join(f"• {n}: `{ChannelSettings.get(k) or 'لم تحدد'}`" for k, n in names.items())
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"✏️ {n}", callback_data=f"admin_ch_set_{k}")] for k, n in names.items()]))


async def admin_ch_receive(update, context, text):
    ch_type = context.user_data.pop('editing_channel', 'main')
    try:
        chat = await context.bot.get_chat(text)
        test = await context.bot.send_message(chat_id=chat.id, text="✅ تم ربط القناة بنجاح!")
        await test.delete()
        ChannelSettings.set(ch_type, text)
        audit(update.effective_user.id, 'set_channel', ch_type, text)
        await _safe_reply(update.effective_message, f"✅ تم التحديث\n\n📢 {chat.title}\n🆔 `{chat.id}`\n🔗 {ch_type}", reply_markup=admin_main_keyboard())
    except Exception as e:
        await _safe_reply(update.effective_message, f"❌ فشل التحديث\n{str(e)[:200]}\n\nتأكد أن البوت مشرف في القناة والمعرّف صحيح.", reply_markup=admin_main_keyboard())


# ============================================
# الإذاعة
# ============================================
BC_AUD = [('all', '👥 الكل'), ('subscribed', '✅ المشتركون'), ('expired', '⌛ المنتهية'), ('none', '🆕 غير المشتركين')]


def _bc(context):
    return context.user_data.setdefault('bc', {'aud': 'all', 'text': None, 'photo': None, 'buttons': []})


async def bc_show(update, context, edit=False):
    bc = _bc(context)
    n = len(SubscriptionSystem.audience_ids(bc['aud']))
    text = (f"📨 **إذاعة**\n━━━━━━━━━━━━━━━━━━\n🎯 الفئة: {dict(BC_AUD)[bc['aud']]} ({n} مستخدم)\n🖼 صورة: {'نعم' if bc['photo'] else 'لا'} | 🔘 أزرار: {len(bc['buttons'])}\n\n"
            f"📝 المعاينة:\n{(bc['text'] or '— لا يوجد نص —')[:500]}\n\n💡 للأزرار أضف أسطراً بالشكل: [النص|https://رابط]")
    rows = [[InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}") for a, lbl in BC_AUD[:2]],
            [InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}") for a, lbl in BC_AUD[2:]]]
    rows += grid([InlineKeyboardButton(t, callback_data=f"bc_tpl_{k}") for k, t, _b in Broadcasts.templates()[:6]], 3)
    rows.append([InlineKeyboardButton("✍️ كتابة / صورة", callback_data="bc_write"), InlineKeyboardButton("🧩 القوالب", callback_data="bc_tpls"), InlineKeyboardButton("📋 المجدولة", callback_data="bc_list")])
    if bc['text'] or bc['photo']:
        rows.append([InlineKeyboardButton("📤 إرسال الآن", callback_data="bc_send"), InlineKeyboardButton("⏰ جدولة", callback_data="bc_sched"), InlineKeyboardButton("🗑 مسح", callback_data="bc_clear")])
    kb = InlineKeyboardMarkup(rows)
    if edit and update.callback_query and await _safe_edit(update.callback_query.message, text, reply_markup=kb):
        return
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def bc_start(update, context):
    if await _guard(update, 'broadcast'):
        await bc_show(update, context)


_bg_tasks = set()


def spawn(coro):
    t = asyncio.create_task(coro)
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)
    return t


async def _bc_send_one(bot, uid, text, photo, markup):
    for _ in range(3):
        try:
            if photo and len(text) <= 1000:
                await bot.send_photo(chat_id=uid, photo=photo, caption=md_to_html(text), parse_mode=ParseMode.HTML, reply_markup=markup)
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


async def _bc_run(bot, admin_id, bc, notify=True):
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
    if notify:
        try:
            await _send(bot, admin_id, f"✅ **اكتملت الإذاعة**\n📤 نجح: {sent}\n❌ فشل: {failed}")
        except Exception:
            pass
    return sent, failed


async def run_scheduled_broadcasts(bot):
    for bid, aud, text, photo, buttons, by in Broadcasts.claim_due():
        bc = {'aud': aud, 'text': text, 'photo': photo, 'buttons': [tuple(b) for b in json.loads(buttons or '[]')]}
        try:
            await _bc_run(bot, by, bc)
            Broadcasts.finish(bid, 'sent')
        except Exception as e:
            Broadcasts.finish(bid, f"error: {e}")


async def show_bc_list(msg):
    rows = Broadcasts.list_pending()
    if not rows:
        await _safe_reply(msg, "لا توجد إذاعات مجدولة.")
        return
    for bid, run_at, aud, text, photo, _b, _by in rows[:10]:
        await _safe_reply(msg, f"⏰ #{bid} — {run_at[:16]} UTC — {dict(BC_AUD).get(aud, aud)}\n{(text or '(صورة)')[:300]}",
                          reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🗑 إلغاء", callback_data=f"bc_cancel_{bid}")]]))


async def show_bc_templates(msg):
    tpls = Broadcasts.templates()
    rows = [[InlineKeyboardButton(f"✏️ {t}", callback_data=f"bc_tedit_{k}"), InlineKeyboardButton("🗑", callback_data=f"bc_tdel_{k}")] for k, t, _b in tpls]
    rows.append([InlineKeyboardButton("➕ قالب جديد", callback_data="bc_tnew")])
    await _safe_reply(msg, "🧩 **قوالب الإذاعة**\n" + "\n".join(f"• `{k}` — {t}" for k, t, _b in tpls), reply_markup=InlineKeyboardMarkup(rows))


# ============================================
# التذاكر / السجل / المدفوعات / النظام
# ============================================
async def admin_tickets(update, context):
    if not await _guard(update, 'tickets'):
        return
    tickets = SupportSystem.get_open()
    if not tickets:
        await _safe_reply(update.effective_message, "لا توجد تذاكر مفتوحة.")
        return
    text = "🆘 **التذاكر المفتوحة:**\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for tid, uid, uname, _s, _c, status in tickets[:10]:
        text += f"#{tid} — @{uname or uid} — {status}\n"
        kb.append([InlineKeyboardButton(f"#{tid} @{uname or uid}", callback_data=f"admin_ticket_{tid}")])
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb))


async def admin_audit_view(update, context):
    if not await _guard(update, 'system'):
        return
    with db_conn() as c:
        rows = c.execute("SELECT ts, admin_id, action, target, details FROM admin_audit ORDER BY id DESC LIMIT 30").fetchall()
    await _safe_reply(update.effective_message, "📜 **سجل عمليات الأدمن (آخر 30)**\n━━━━━━━━━━━━━━━━━━\n" +
                      ("\n".join(f"{str(t)[5:16]} | `{a}` | {act} {tg} {d[:40]}" for t, a, act, tg, d in rows) or "فارغ"))


async def admin_payments(update, context):
    if not await _guard(update, 'payments'):
        return
    rows = Store.pending()
    if not rows:
        await _safe_reply(update.effective_message, "💳 لا توجد مدفوعات بانتظار التأكيد.\n\nتعديل الأسعار: `/set_store_price <basic|pro|vip> <daily|weekly|biweekly|monthly> <السعر>`\nعناوين المحفظة: ⚙️ إعدادات النظام.")
        return
    for oid, uid, plan, st, amt, tx, created in rows[:10]:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ تأكيد", callback_data=f"sta_ok_{oid}"), InlineKeyboardButton("❌ رفض", callback_data=f"sta_no_{oid}")]])
        await _safe_reply(update.effective_message, f"💳 **طلب #{oid}**\n👤 `{uid}`\n💎 {plan_name(plan)} — {st}\n💰 {_money(amt or 0)} USDT\n🔗 `{tx}`\n📅 {str(created)[:16]}", reply_markup=kb)


async def admin_system(update, context):
    if not await _guard(update, 'system'):
        return
    m = SystemSettings.get('maintenance', 0)
    rows = [[InlineKeyboardButton(f"🛠 الصيانة: {'✅ مفعّلة' if m else '❌ متوقفة'}", callback_data="admin_sys_maint")],
            [InlineKeyboardButton("🩺 فحص الصحة", callback_data="admin_sys_health"), InlineKeyboardButton("📤 تصدير الإشارات", callback_data="admin_sys_export")],
            [InlineKeyboardButton("📈 تقرير اليوم", callback_data="admin_sys_report"), InlineKeyboardButton("🧠 أداء الإشارات", callback_data="admin_sys_perf")],
            [InlineKeyboardButton("🚩 أعلام الميزات", callback_data="admin_sys_flags"), InlineKeyboardButton("📝 بانتظار الاعتماد", callback_data="admin_sys_pending")],
            [InlineKeyboardButton("📊 تقرير القناة الآن", callback_data="admin_sys_chreport"), InlineKeyboardButton("👮 الأدمن المساعدون", callback_data="admin_sys_admins")]]
    await _safe_reply(update.effective_message, "🛠 **النظام**", reply_markup=InlineKeyboardMarkup(rows))


async def admin_export_signals(message):
    cols, rows = SignalStore.export_rows()
    sio = io.StringIO()
    w = csv.writer(sio)
    w.writerow(cols)
    w.writerows(rows)
    await message.reply_document(document=io.BytesIO(sio.getvalue().encode('utf-8-sig')), filename="signals.csv", caption=f"📤 {len(rows)} إشارة")


def flags_menu():
    rows = Flags.list()
    text = "🚩 **أعلام الميزات**\n━━━━━━━━━━━━━━━━━━\n" + "\n".join(
        f"{'✅' if f['enabled'] else '❌'} {f['label']} — {f['plans']} — {f['rollout']}%" + (f" — استثناءات {f['overrides']}" if f['overrides'] else '') for f in rows) + \
        "\n\nالأدمن يرى كل الميزات دائماً. اضغط ميزة لتعديلها."
    return text, InlineKeyboardMarkup([[InlineKeyboardButton(f"{'✅' if f['enabled'] else '❌'} {f['label']}", callback_data=f"admin_flag_{f['key']}")] for f in rows])


def flag_card(key):
    f = Flags.get(key)
    if not f:
        return None
    cur = Flags.plans_set(f['plans'])
    text = (f"🚩 **{FLAG_DEFS[key][0]}** (`{key}`)\nالحالة: {'✅ مفعّلة' if f['enabled'] else '❌ متوقفة'}\nالباقات: `{f['plans'] or 'لا شيء'}`\nنسبة الطرح: {f['rollout']}%\n\n"
            f"الترتيب: استثناء المستخدم ← التفعيل العام ← الباقة ← نسبة الطرح.")
    rows = [[InlineKeyboardButton("❌ إيقاف" if f['enabled'] else "✅ تفعيل", callback_data=f"admin_flagt_{key}")],
            [InlineKeyboardButton(("✅ " if p in cur else "▫️ ") + p, callback_data=f"admin_flagp_{key}_{p}") for p in ALL_PLAN_KEYS],
            [InlineKeyboardButton(f"{'●' if f['rollout'] == n else ''}{n}%", callback_data=f"admin_flagr_{key}_{n}") for n in (0, 10, 25, 50, 100)],
            [InlineKeyboardButton("👤 استثناء مستخدم", callback_data=f"admin_flagu_{key}")], [InlineKeyboardButton("🔙 رجوع", callback_data="admin_flags")]]
    return text, InlineKeyboardMarkup(rows)


async def show_flag_card(msg, key):
    card = flag_card(key)
    if not card:
        await _safe_reply(msg, "❌ ميزة غير معروفة.")
    elif not await _safe_edit(msg, card[0], reply_markup=card[1]):
        await _safe_reply(msg, card[0], reply_markup=card[1])


async def pub_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    _, act_, pid = data.split('_')
    pid = int(pid)
    post = PendingPosts.get(pid)
    if not post:
        await q.answer("غير موجود", show_alert=True)
        return
    if act_ == 'ok':
        if not PendingPosts.decide(pid, uid, 'approved'):
            await q.answer("سبق البتّ فيها أو انتهت مهلتها", show_alert=True)
            return
        ok = False
        try:
            ok = await post_to_channel(context.bot, post['signal_id'], post['text'])
        except Exception as e:
            log.warning("approved post failed: %s", e)
        audit(uid, 'approve_post', pid, f"signal {post['signal_id']} ok={ok}")
        await _safe_edit(q.message, f"{'✅ نُشرت' if ok else '⚠️ اعتُمدت لكن فشل النشر (تحقق من القناة)'} — #{pid} بواسطة {uid}")
    elif PendingPosts.decide(pid, uid, 'rejected'):
        audit(uid, 'reject_post', pid)
        await _safe_edit(q.message, f"❌ رُفضت #{pid} بواسطة {uid}")
    else:
        await q.answer("سبق البتّ فيها", show_alert=True)


async def show_pending(msg):
    rows = PendingPosts.list_pending()
    if not rows:
        await _safe_reply(msg, "لا توجد منشورات بانتظار الاعتماد.")
        return
    for pid, sid, text, created in rows[:5]:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"), InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}")]])
        await _safe_reply(msg, f"📝 #{pid} (إشارة {sid}) — {created[:16]}\n\n{text[:900]}", reply_markup=kb)


# ============================================
# المدخلات المعلّقة من الأدمن (بعد ضغط زر)
# ============================================
async def admin_awaiting_router(update, context):
    aw = context.user_data.get('awaiting')
    uid = update.effective_user.id if update.effective_user else 0
    if not aw or not Admins.is_admin(uid):
        return
    msg = update.effective_message
    text = (msg.text or msg.caption or '').strip()
    if is_btn(text, 'cancel'):
        for k in ('awaiting', 'awaiting_target', 'ct_draft'):
            context.user_data.pop(k, None)
        await _safe_reply(msg, "تم الإلغاء.", reply_markup=admin_main_keyboard())
        raise ApplicationHandlerStop
    target = context.user_data.get('awaiting_target')
    ud = context.user_data
    reply = lambda t, **k: _safe_reply(msg, t, **{'reply_markup': admin_main_keyboard(), **k})
    pop = lambda: (ud.pop('awaiting', None), ud.pop('awaiting_target', None))

    if aw == 'broadcast' and Admins.has_perm(uid, 'broadcast'):
        bc = _bc(context)
        body, btns = parse_buttons(text)
        bc['text'], bc['buttons'] = body or None, btns
        bc['photo'] = msg.photo[-1].file_id if msg.photo else bc['photo']
        ud.pop('awaiting', None)
        await bc_show(update, context)
    elif not msg.text:
        return
    elif aw == 'channel' and Admins.has_perm(uid, 'settings'):
        ud.pop('awaiting', None)
        await admin_ch_receive(update, context, text)
    elif aw == 'ticket_reply' and Admins.has_perm(uid, 'tickets'):
        pop()
        tuid = SupportSystem.add_reply(target, text)
        if tuid:
            try:
                await _send(context.bot, tuid, f"📬 **رد الإدارة** (#{target})\n\n{text}")
                audit(uid, 'ticket_reply', target)
                await reply("✅ تم إرسال الرد.")
            except Exception as e:
                await reply(f"⚠️ {e}")
        else:
            await reply("❌ التذكرة غير موجودة.")
    elif aw == 'msg_user' and Admins.has_perm(uid, 'users'):
        pop()
        try:
            await _send(context.bot, target, f"📩 **رسالة من الإدارة:**\n\n{text}")
            audit(uid, 'msg_user', target)
            await reply("✅ تم الإرسال.")
        except Exception as e:
            await reply(f"⚠️ تعذر الإرسال: {e}")
    elif aw == 'search_user' and Admins.has_perm(uid, 'users'):
        ud.pop('awaiting', None)
        users = SubscriptionSystem.find_users(text)
        if not users:
            await reply("❌ لا نتائج.")
        else:
            t, kb = _users_list(users, f"🔍 نتائج «{text}»")
            await _safe_reply(msg, t, reply_markup=kb)
    elif aw == 'points' and Admins.has_perm(uid, 'users'):
        pop()
        try:
            delta = int(text.replace('+', '').strip())
        except ValueError:
            await reply("❌ أرسل رقماً صحيحاً مثل 50 أو -20.")
            return
        ReferralSystem.add_points(target, delta, f"admin {uid}")
        audit(uid, 'points', target, delta)
        await reply(f"✅ الرصيد الآن: {ReferralSystem.get_points(target)}")
        try:
            await _send(context.bot, target, f"⭐ تم تعديل نقاطك بمقدار {delta:+d}. رصيدك: {ReferralSystem.get_points(target)}")
        except Exception:
            pass
    elif aw == 'setting' and Admins.has_perm(uid, 'settings'):
        pop()
        typ, label, mn, mx, _d = SETTINGS_META[target]
        if typ == 'int':
            try:
                v = int(text)
            except ValueError:
                await reply("❌ أرسل رقماً صحيحاً.")
                return
            if not mn <= v <= mx:
                await reply(f"❌ القيمة يجب أن تكون بين {mn} و {mx}.")
                return
        else:
            v = '' if text in ('-', '—') else text
        SystemSettings.set(target, v, uid)
        audit(uid, 'setting', target, v)
        await reply(f"✅ {label} = {v or '(فارغ)'}")
    elif aw == 'gen_custom' and Admins.has_perm(uid, 'codes'):
        pop()
        plan, sub_type = target.split(':')
        parts = text.split(None, 3)
        try:
            count = max(1, min(200, int(parts[0])))
            days = int(parts[1]) if len(parts) > 1 and parts[1] not in ('-', '0') else None
            assigned = int(parts[2]) if len(parts) > 2 and parts[2] not in ('-', '0') else None
        except ValueError:
            await reply("❌ الصيغة: `عدد أيام_الصلاحية user_id ملاحظة` (استخدم - للتخطي)")
            return
        await generate_codes(update, context, count, plan, sub_type, expires_days=days, assigned_to=assigned, notes=parts[3] if len(parts) > 3 else '')
    elif aw == 'disable_code' and Admins.has_perm(uid, 'codes'):
        ud.pop('awaiting', None)
        ok = ActivationCodes.disable_code(text.upper().strip())
        audit(uid, 'disable_code', text.upper())
        await reply("✅ تم تعطيل الكود." if ok else "❌ غير موجود أو مستخدم مسبقاً.")
    elif aw == 'bc_schedule' and Admins.has_perm(uid, 'broadcast'):
        when = parse_when(text, get_user_timezone(uid))
        if when is None or when <= datetime.now(timezone.utc).replace(tzinfo=None):
            await reply("❌ وقت غير صالح أو في الماضي. أمثلة: `+30m` ، `21:30` ، `2026-12-01 18:00`")
        else:
            bc = _bc(context)
            bid = Broadcasts.schedule(when, bc['aud'], bc['text'], bc['photo'], bc['buttons'], uid)
            audit(uid, 'bc_schedule', bid, when.isoformat())
            ud.pop('awaiting', None)
            ud.pop('bc', None)
            await reply(f"✅ جُدولت الإذاعة #{bid} على {when.strftime('%Y-%m-%d %H:%M')} UTC.")
    elif aw == 'tpl_edit' and Admins.has_perm(uid, 'broadcast'):
        pop()
        await reply("✅ تم حفظ القالب." if Broadcasts.save_template(target, '', text) else "❌ فشل الحفظ.")
    elif aw == 'tpl_new' and Admins.has_perm(uid, 'broadcast'):
        ud.pop('awaiting', None)
        bits = [x.strip() for x in text.split('|', 2)]
        ok = len(bits) == 3 and Broadcasts.save_template(bits[0].lower(), bits[1], bits[2])
        await reply("✅ تمت إضافة القالب." if ok else "❌ الصيغة: `مفتاح | العنوان | النص` (المفتاح a-z0-9_ حتى 20).")
    elif aw == 'flag_user' and Admins.has_perm(uid, 'settings'):
        pop()
        try:
            a_uid, a_state = text.split()
            ok = Flags.set_user(target, int(a_uid), a_state.lower())
        except ValueError:
            ok = False
        await reply("✅ تم." if ok else "❌ الصيغة: `user_id allow|deny|clear`")
    elif aw in ('contest_new', 'contest_edit', 'auto_symbols', 'auto_interval', 'auto_conf'):
        handled = await admin_feature_input(update, context, aw, target, text)
        if not handled:
            return
    else:
        ud.pop('awaiting', None)
        return
    raise ApplicationHandlerStop


# ============================================
# موزّع callbacks الأدمن
# ============================================
def _perm_for(d):
    if d.startswith('pub_'):
        return 'approve'
    if d.startswith('sta_'):
        return 'payments'
    if d.startswith('ah_'):
        return 'stats'
    if d.startswith(('admin_ch_', 'admin_cfg', 'admin_flag')) or d == 'admin_back_settings':
        return 'settings'
    if d.startswith(('admin_user_', 'admin_addsub_', 'admin_plan_', 'admin_apply_', 'admin_revokesub_', 'admin_block_', 'admin_msg_', 'admin_points_', 'admin_search', 'admin_back_users')):
        return 'users'
    if d.startswith(('admin_codes', 'admin_gcount_', 'admin_gplan_', 'admin_gtype_', 'admin_gcustom', 'admin_cplan_', 'admin_ctype_', 'admin_list_codes', 'admin_disable_code', 'admin_back_codes')):
        return 'codes'
    if d.startswith(('admin_ticket_', 'admin_reply_', 'admin_back_tickets')):
        return 'tickets'
    if d.startswith('bc_'):
        return 'broadcast'
    if d == 'admin_refresh_stats':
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
    if not Admins.has_perm(uid, _perm_for(data)):
        await q.answer("⛔ لا صلاحية", show_alert=True)
        return
    ud = context.user_data
    last = lambda: data.split('_')[-1]
    cancel_kb = kb_simple('ar', 'cancel')

    if data.startswith('ah_'):
        t, body = ADMIN_HELP.get(data[3:], ("", ""))
        await _safe_edit(msg, f"**{t}**\n━━━━━━━━━━━━━━━━━━\n{body}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data="ah_back")]]))
    elif data == 'ah_back':
        rows = grid([InlineKeyboardButton(t, callback_data=f"ah_{k}") for k, (t, _b) in ADMIN_HELP.items()], 2)
        await _safe_edit(msg, "📖 **شرح لوحة الأدمن**\nاختر القسم:", reply_markup=InlineKeyboardMarkup(rows))
    elif data == 'admin_refresh_stats':
        await _safe_edit(msg, build_report(), reply_markup=msg.reply_markup)
    elif data == 'admin_back_users':
        await admin_users(update, context)
    elif data in ('admin_back_codes', 'admin_codes'):
        await admin_codes_menu(update, context)
    elif data == 'admin_back_settings':
        t, kb = settings_page(0)
        await _safe_reply(msg, t, reply_markup=kb)
    elif data == 'admin_back_tickets':
        await admin_tickets(update, context)
    elif data == 'admin_search':
        ud['awaiting'] = 'search_user'
        await _safe_reply(msg, "🔍 أرسل ID أو يوزرنيم أو جزءاً من الاسم:", reply_markup=cancel_kb)
    elif data.startswith('admin_user_'):
        card = render_user_card(int(last()))
        await (_safe_reply(msg, card[0], reply_markup=card[1]) if card else _safe_reply(msg, "❌ المستخدم غير موجود."))
    elif data.startswith('admin_addsub_'):
        await _safe_reply(msg, f"➕ **اشتراك للمستخدم** `{last()}`\nاختر الباقة (يُمدَّد فوق المتبقي):", reply_markup=_plan_buttons(f"admin_plan_{last()}_"))
    elif data.startswith('admin_plan_'):
        _, _, tuid, plan = data.split('_')
        await _safe_reply(msg, f"اختر المدة ({plan_name(plan)}):", reply_markup=_type_buttons(f"admin_apply_{tuid}_{plan}_"))
    elif data.startswith('admin_apply_'):
        _, _, tuid, plan, stype = data.split('_')
        tuid = int(tuid)
        ok, res = SubscriptionSystem.add_subscription(tuid, stype, added_by=uid, plan=plan)
        if ok:
            end_txt = res['end'][:16] if res['end'] else 'مدى الحياة'
            audit(uid, 'add_sub', tuid, f"{plan}/{stype}")
            await _safe_reply(msg, f"✅ **تمت الإضافة**\n👤 `{tuid}`\n💎 {plan_name(plan)} — {res['name']}\n📅 ينتهي: {end_txt}")
            try:
                await _send(context.bot, tuid, f"🎉 **تم تفعيل اشتراكك!**\n💎 {plan_name(res['plan'])} — {res['name']}\n📅 ينتهي: {end_txt}", reply_markup=kb_main(tuid, get_lang(tuid)))
            except Exception:
                pass
        else:
            await _safe_reply(msg, f"❌ {res}")
    elif data.startswith('admin_revokesub_'):
        tuid = int(last())
        SubscriptionSystem.revoke_subscription(tuid)
        audit(uid, 'revoke_sub', tuid)
        await _safe_reply(msg, f"✅ تم إلغاء اشتراك `{tuid}`.")
        try:
            await _send(context.bot, tuid, "⚠️ تم إلغاء اشتراكك. للاستفسار تواصل مع الإدارة.")
        except Exception:
            pass
    elif data.startswith('admin_block_'):
        tuid = int(last())
        if tuid == ADMIN_ID:
            await _safe_reply(msg, "⛔ لا يمكن حظر المالك.")
        elif SubscriptionSystem.is_blocked(tuid):
            SubscriptionSystem.unblock_user(tuid)
            audit(uid, 'unblock', tuid)
            await _safe_reply(msg, f"✅ تم فك حظر `{tuid}`.")
        else:
            SubscriptionSystem.block_user(tuid, f"admin {uid}")
            audit(uid, 'block', tuid)
            await _safe_reply(msg, f"✅ تم حظر `{tuid}`.")
    elif data.startswith('admin_msg_'):
        ud['awaiting'], ud['awaiting_target'] = 'msg_user', int(last())
        await _safe_reply(msg, f"💬 أرسل الرسالة للمستخدم {last()}:", reply_markup=cancel_kb)
    elif data.startswith('admin_points_'):
        ud['awaiting'], ud['awaiting_target'] = 'points', int(last())
        await _safe_reply(msg, "⭐ أرسل المقدار (مثال: 50 للإضافة أو -20 للخصم):", reply_markup=cancel_kb)
    elif data.startswith('admin_gcount_'):
        await _safe_reply(msg, f"📦 توليد {last()} كود — اختر الباقة:", reply_markup=_plan_buttons(f"admin_gplan_{last()}_"))
    elif data.startswith('admin_gplan_'):
        _, _, n, plan = data.split('_')
        await _safe_reply(msg, "اختر نوع الاشتراك:", reply_markup=_type_buttons(f"admin_gtype_{n}_{plan}_"))
    elif data.startswith('admin_gtype_'):
        _, _, n, plan, stype = data.split('_')
        await generate_codes(update, context, int(n), plan, stype)
    elif data == 'admin_gcustom':
        await _safe_reply(msg, "🎛 كود مخصص — اختر الباقة:", reply_markup=_plan_buttons("admin_cplan_"))
    elif data.startswith('admin_cplan_'):
        await _safe_reply(msg, "اختر النوع:", reply_markup=_type_buttons(f"admin_ctype_{last()}_"))
    elif data.startswith('admin_ctype_'):
        _, _, plan, stype = data.split('_')
        ud['awaiting'], ud['awaiting_target'] = 'gen_custom', f"{plan}:{stype}"
        await _safe_reply(msg, "🎛 أرسل: `عدد أيام_الصلاحية user_id ملاحظة`\nاستخدم `-` للتخطي. مثال: `1 7 - عرض رمضان`", reply_markup=cancel_kb)
    elif data == 'admin_list_codes':
        codes = ActivationCodes.list_codes(limit=20)
        await _safe_reply(msg, "🎫 **الأكواد المتاحة (آخر 20):**\n" + ("\n".join(f"`{c}` — {plan_name(p)} {SUBSCRIPTION_TYPES.get(t, {}).get('name', t)}" for c, t, _u, _cr, _e, p in codes) or "لا توجد"))
    elif data == 'admin_disable_code':
        ud['awaiting'] = 'disable_code'
        await _safe_reply(msg, "🗑 أرسل الكود المراد تعطيله:", reply_markup=cancel_kb)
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
            rng = f"({SETTINGS_META[key][2]} إلى {SETTINGS_META[key][3]})" if typ == 'int' else '(أرسل - لتفريغه)'
            await _safe_reply(msg, f"✏️ **{label}**\nالحالي: `{SystemSettings.get(key)}` {rng}\nأرسل القيمة الجديدة:", reply_markup=cancel_kb)
    elif data.startswith('admin_ch_set_'):
        ud['editing_channel'] = data[len('admin_ch_set_'):]
        ud['awaiting'] = 'channel'
        await _safe_reply(msg, f"📢 أرسل المعرف الجديد ({ud['editing_channel']}):\nمثال: `@Channel` أو `-100123456789`", reply_markup=cancel_kb)
    elif data.startswith('admin_ticket_'):
        tid = int(last())
        with db_conn() as c:
            t = c.execute("SELECT user_id, username, subject, created_at, status, admin_reply FROM support_tickets WHERE id = ?", (tid,)).fetchone()
        if not t:
            await _safe_reply(msg, "❌ غير موجودة.")
            return
        text = f"🆘 **تذكرة #{tid}**\n👤 @{t[1] or t[0]} (`{t[0]}`)\n📅 {t[3]} | 📌 {t[4]}\n━━━━━━━━━━━━━━━━━━\n💬 {t[2]}\n" + (f"━━━━━━━━━━━━━━━━━━\n✅ ردك: {t[5]}" if t[5] else '')
        await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💬 رد", callback_data=f"admin_reply_{tid}")], [InlineKeyboardButton("🔙", callback_data="admin_back_tickets")]]))
    elif data.startswith('admin_reply_'):
        ud['awaiting'], ud['awaiting_target'] = 'ticket_reply', int(last())
        await _safe_reply(msg, f"💬 أرسل الرد على التذكرة #{last()}:", reply_markup=cancel_kb)
    # --- الإذاعة ---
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
        await _safe_reply(msg, "✍️ أرسل نص الإذاعة (أو صورة مع تعليق). أضف أزرار بأسطر [النص|https://رابط]", reply_markup=cancel_kb)
    elif data == 'bc_clear':
        ud.pop('bc', None)
        await bc_show(update, context, edit=True)
    elif data == 'bc_send':
        bc = dict(_bc(context))
        if bc['text'] or bc['photo']:
            ud.pop('bc', None)
            spawn(_bc_run(context.bot, uid, bc))
            await _safe_reply(msg, "🚀 بدأت الإذاعة في الخلفية، سيصلك ملخص عند الانتهاء.")
    elif data == 'bc_sched':
        if not (_bc(context)['text'] or _bc(context)['photo']):
            await _safe_reply(msg, "✍️ اكتب نص الإذاعة أولاً.")
            return
        ud['awaiting'] = 'bc_schedule'
        await _safe_reply(msg, f"⏰ **متى؟** (بتوقيتك {get_user_timezone(uid)})\n`+30m` أو `+2h` أو `+1d`\n`21:30` (اليوم أو غداً)\n`2026-12-01 18:00`", reply_markup=cancel_kb)
    elif data == 'bc_list':
        await show_bc_list(msg)
    elif data.startswith('bc_cancel_'):
        ok = Broadcasts.cancel(int(last()))
        audit(uid, 'bc_cancel', last())
        await _safe_reply(msg, "✅ أُلغيت." if ok else "❌ غير موجودة أو نُفّذت.")
    elif data == 'bc_tpls':
        await show_bc_templates(msg)
    elif data.startswith('bc_tedit_'):
        ud['awaiting'], ud['awaiting_target'] = 'tpl_edit', data[len('bc_tedit_'):]
        await _safe_reply(msg, "✏️ أرسل النص الجديد للقالب:", reply_markup=cancel_kb)
    elif data.startswith('bc_tdel_'):
        ok = Broadcasts.delete_template(data[len('bc_tdel_'):])
        await _safe_reply(msg, "✅ حُذف." if ok else "❌ غير موجود.")
    elif data == 'bc_tnew':
        ud['awaiting'] = 'tpl_new'
        await _safe_reply(msg, "➕ أرسل: `مفتاح | العنوان | النص`\nالمفتاح: حروف إنجليزية صغيرة/أرقام/_ (حتى 20).", reply_markup=cancel_kb)
    elif data.startswith('pub_'):
        await pub_callback(update, context, data)
    # --- المدفوعات ---
    elif data.startswith('sta_ok_'):
        oid = int(last())
        res = Store.mark_paid(oid, by=uid)
        if res:
            code, order = res
            audit(uid, 'store_confirm', oid, order['user_id'])
            await deliver_paid_order(context.bot, order, code)
            await _safe_edit(msg, f"✅ أُكّد الطلب #{oid} بواسطة {uid} — أُرسل الكود للعميل.")
        else:
            await q.answer("سبق البتّ فيه", show_alert=True)
    elif data.startswith('sta_no_'):
        oid = int(last())
        order = Store.get_order(oid)
        if Store.reject(oid):
            audit(uid, 'store_reject', oid)
            await _safe_edit(msg, f"❌ رُفض الطلب #{oid} بواسطة {uid}")
            if order:
                try:
                    await _send(context.bot, order['user_id'], f"❌ تعذّر تأكيد الطلب #{oid}. تواصل مع الدعم.")
                except Exception:
                    pass
        else:
            await q.answer("سبق البتّ فيه", show_alert=True)
    # --- النظام ---
    elif data in ('admin_sys_flags', 'admin_flags'):
        t, kb = flags_menu()
        await _safe_reply(msg, t, reply_markup=kb)
    elif data.startswith('admin_flagt_'):
        key = data[len('admin_flagt_'):]
        f = Flags.get(key)
        if f:
            Flags.set(key, enabled=not f['enabled'])
            audit(uid, 'flag_toggle', key)
        await show_flag_card(msg, key)
    elif data.startswith('admin_flagp_'):
        key, plan = data[len('admin_flagp_'):].rsplit('_', 1)
        Flags.toggle_plan(key, plan)
        await show_flag_card(msg, key)
    elif data.startswith('admin_flagr_'):
        key, n = data[len('admin_flagr_'):].rsplit('_', 1)
        Flags.set(key, rollout=int(n))
        await show_flag_card(msg, key)
    elif data.startswith('admin_flagu_'):
        ud['awaiting'], ud['awaiting_target'] = 'flag_user', data[len('admin_flagu_'):]
        await _safe_reply(msg, "👤 أرسل: `user_id allow|deny|clear`", reply_markup=cancel_kb)
    elif data.startswith('admin_flag_'):
        await show_flag_card(msg, data[len('admin_flag_'):])
    elif data == 'admin_sys_perf':
        await _safe_reply(msg, perf_text())
    elif data == 'admin_sys_pending':
        await show_pending(msg)
    elif data == 'admin_sys_chreport':
        rep_txt = build_channel_report(24)
        if not rep_txt:
            await _safe_reply(msg, "لا توجد إشارات منشورة خلال 24 ساعة.")
        else:
            await _safe_reply(msg, rep_txt, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📢 انشر بالقناة الآن", callback_data="admin_sys_chpost")]]))
    elif data == 'admin_sys_chpost':
        rep_txt, channel = build_channel_report(24), ChannelSettings.get('main')
        if rep_txt and channel:
            for ch in split_text(rep_txt):
                await _send(context.bot, channel, ch)
            audit(uid, 'channel_report', channel)
            await _safe_reply(msg, "✅ نُشر التقرير.")
    elif data == 'admin_sys_maint':
        new = 0 if SystemSettings.get('maintenance', 0) == 1 else 1
        SystemSettings.set('maintenance', new, uid)
        audit(uid, 'maintenance', new)
        await _safe_reply(msg, f"🛠 وضع الصيانة: {'✅ مفعّل (الأدمن مستثنى)' if new else '❌ متوقف'}")
    elif data == 'admin_sys_health':
        await _safe_reply(msg, "🩺 جاري الفحص...")
        await _safe_reply(msg, "🩺 **حالة النظام**\n━━━━━━━━━━━━━━━━━━\n" + await system_health())
    elif data == 'admin_sys_export':
        await admin_export_signals(msg)
    elif data == 'admin_sys_report':
        await _safe_reply(msg, build_report())
    elif data == 'admin_sys_admins':
        rows = Admins.list()
        await _safe_reply(msg, "👮 **الأدمن المساعدون**\n" + ("\n".join(f"`{u}` — {p}" for u, p, _b, _a in rows) or "لا يوجد") +
                          f"\n\nالصلاحيات: {', '.join(ALL_PERMS)}\n`/add_admin <id> <all|perm,perm>` | `/del_admin <id>`")


# ============================================
# أوامر الأدمن
# ============================================
async def reply_command(update, context):
    if not await _guard(update, 'tickets'):
        return
    if len(context.args) < 2 or not context.args[0].isdigit():
        await _safe_reply(update.effective_message, "الاستخدام: `/reply <tid> <الرد>`")
        return
    tid, text = int(context.args[0]), " ".join(context.args[1:])
    tuid = SupportSystem.add_reply(tid, text)
    if not tuid:
        await _safe_reply(update.effective_message, "❌ التذكرة غير موجودة")
        return
    try:
        await _send(context.bot, tuid, f"📬 **رد الإدارة** (#{tid})\n\n{text}")
        audit(update.effective_user.id, 'ticket_reply', tid)
        await _safe_reply(update.effective_message, "✅ تم الإرسال")
    except Exception as e:
        await _safe_reply(update.effective_message, f"⚠️ {e}")


@admin_cmd('settings')
async def set_conf_command(update, context):
    try:
        v = int(context.args[0])
        assert 0 <= v <= 100
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/set_conf 85`")
        return
    SystemSettings.set('channel_min_confidence', v, update.effective_user.id)
    await _safe_reply(update.effective_message, f"✅ حد الثقة: {v}%")


@admin_cmd('settings')
async def set_price_command(update, context):
    try:
        t, v = context.args[0], int(context.args[1])
        assert t in SUBSCRIPTION_TYPES and v >= 0
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/set_price <النوع> <السعر>`")
        return
    SystemSettings.set(f'price_{t}', v, update.effective_user.id)
    await _safe_reply(update.effective_message, f"✅ سعر {t} = {v}")


@admin_cmd('payments')
async def set_store_price_command(update, context):
    try:
        plan, t, v = context.args[0], context.args[1], float(context.args[2])
        assert plan in PURCHASABLE_PLANS and t in STORE_TYPES and v >= 0
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/set_store_price <basic|pro|vip> <daily|weekly|biweekly|monthly> <السعر USDT>`")
        return
    Store.set_price(plan, t, v)
    audit(update.effective_user.id, 'store_price', f"{plan}/{t}", v)
    await _safe_reply(update.effective_message, f"✅ {plan_name(plan)} — {t}: {_money(v)}")


@admin_cmd('payments')
async def orders_command(update, context):
    await admin_payments(update, context)


@admin_cmd('users')
async def add_sub_command(update, context):
    try:
        target, stype = int(context.args[0]), context.args[1]
        plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
        assert plan in CODE_PLANS
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/add_sub <uid> <type> [basic|pro|vip|trial]`")
        return
    ok, data = SubscriptionSystem.add_subscription(target, stype, update.effective_user.id, plan=plan)
    if ok:
        audit(update.effective_user.id, 'add_sub', target, f"{plan}/{stype}")
    await _safe_reply(update.effective_message, f"✅ {plan_name(plan)} — {data['name']} حتى {data['end'] or 'مدى الحياة'}" if ok else f"❌ {data}")


@admin_cmd('users')
async def extend_command(update, context):
    try:
        target, days = int(context.args[0]), float(context.args[1])
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/extend <uid> <أيام>`")
        return
    ok, data = SubscriptionSystem.extend_days(target, days, update.effective_user.id)
    audit(update.effective_user.id, 'extend', target, days)
    await _safe_reply(update.effective_message, f"✅ ينتهي الآن: {data['end'] or 'مدى الحياة'}" if ok else f"❌ {data}")


@admin_cmd('codes')
async def gen_code_command(update, context):
    try:
        stype = context.args[0]
        count = max(1, min(200, int(context.args[1]))) if len(context.args) > 1 else 1
        plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
        days = int(context.args[3]) if len(context.args) > 3 else None
        assert stype in SUBSCRIPTION_TYPES and plan in CODE_PLANS
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/gen_code <type> [count] [plan] [صلاحية_بالأيام]`\nالأنواع: " + ", ".join(SUBSCRIPTION_TYPES))
        return
    await generate_codes(update, context, count, plan, stype, expires_days=days)


@admin_cmd('codes')
async def del_code_command(update, context):
    if context.args and ActivationCodes.delete_code(context.args[0].upper()):
        audit(update.effective_user.id, 'del_code', context.args[0])
        await _safe_reply(update.effective_message, "✅ حُذف.")
    else:
        await _safe_reply(update.effective_message, "❌ غير موجود أو مستخدم. الاستخدام: `/del_code CODE`")


async def add_admin_command(update, context):
    if not Admins.is_owner(update.effective_user.id):
        return
    try:
        target = int(context.args[0])
        perms = context.args[1] if len(context.args) > 1 else 'all'
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/add_admin <id> <all|perm,perm>`\nالصلاحيات: " + ", ".join(ALL_PERMS))
        return
    ok = Admins.add(target, perms, update.effective_user.id)
    audit(update.effective_user.id, 'add_admin', target, perms)
    await _safe_reply(update.effective_message, "✅ تمت إضافة الأدمن." if ok else "❌ صلاحيات غير صالحة.")


async def del_admin_command(update, context):
    if not Admins.is_owner(update.effective_user.id):
        return
    try:
        ok = Admins.remove(int(context.args[0]))
    except Exception:
        ok = False
    audit(update.effective_user.id, 'del_admin', context.args[0] if context.args else '')
    await _safe_reply(update.effective_message, "✅ تم الحذف." if ok else "❌ غير موجود. الاستخدام: `/del_admin <id>`")


@admin_cmd('codes')
async def promo_new_command(update, context):
    try:
        kind, value = context.args[0], int(context.args[1])
        max_uses = int(context.args[2]) if len(context.args) > 2 else 1
        days = int(context.args[3]) if len(context.args) > 3 else None
        code = context.args[4] if len(context.args) > 4 else None
        assert kind in Promo.KINDS
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/promo_new <days|points|percent> <قيمة> [الحد_الأقصى=1] [صلاحية_أيام] [CODE]`")
        return
    code = Promo.create(kind, value, max_uses, days, code, update.effective_user.id)
    audit(update.effective_user.id, 'promo_new', code, f"{kind}={value}")
    await _safe_reply(update.effective_message, f"🎁 `{code}` — {Promo.KINDS[kind]}: {value}" if code else "❌ فشل (الكود مكرر أو قيمة غير صالحة).")


@admin_cmd('codes')
async def promo_list_command(update, context):
    rows = Promo.list()
    await _safe_reply(update.effective_message, "🎁 **أكواد الهدايا/الخصم**\n" + ("\n".join(f"`{c}` {Promo.KINDS[k]}={v} | {u}/{m or '∞'} | {'✅' if a else '❌'}" for c, k, v, m, u, _e, a in rows) or "لا يوجد"))


@admin_cmd('codes')
async def promo_off_command(update, context):
    ok = bool(context.args) and Promo.deactivate(context.args[0])
    await _safe_reply(update.effective_message, "✅ تم التعطيل." if ok else "❌ غير موجود.")


@admin_cmd('system')
async def health_command(update, context):
    await _safe_reply(update.effective_message, "🩺 **حالة النظام**\n━━━━━━━━━━━━━━━━━━\n" + await system_health())


@admin_cmd('settings')
async def maintenance_command(update, context):
    on = bool(context.args) and context.args[0].lower() in ('on', '1', 'تفعيل')
    SystemSettings.set('maintenance', 1 if on else 0, update.effective_user.id)
    audit(update.effective_user.id, 'maintenance', on)
    await _safe_reply(update.effective_message, f"🛠 الصيانة: {'مفعّلة' if on else 'متوقفة'}")


@admin_cmd('users')
async def find_command(update, context):
    users = SubscriptionSystem.find_users(" ".join(context.args)) if context.args else []
    if not users:
        await _safe_reply(update.effective_message, "❌ لا نتائج. الاستخدام: `/find <id|username|اسم>`")
        return
    t, kb = _users_list(users, "🔍 النتائج")
    await _safe_reply(update.effective_message, t, reply_markup=kb)


@admin_cmd('stats')
async def report_command(update, context):
    await _safe_reply(update.effective_message, build_report())


@admin_cmd('settings')
async def flag_command(update, context):
    a = context.args
    try:
        key, op = a[0], a[1].lower()
        if key not in FLAG_DEFS:
            raise ValueError
        if op in ('on', 'off'):
            ok = Flags.set(key, enabled=(op == 'on'))
        elif op == 'rollout':
            ok = Flags.set(key, rollout=int(a[2]))
        elif op == 'plans':
            ok = Flags.set(key, plans=a[2] if a[2] == 'all' else ','.join(p for p in a[2].split(',') if p in ALL_PLAN_KEYS))
        elif op == 'user':
            ok = Flags.set_user(key, int(a[2]), a[3].lower())
        else:
            raise ValueError
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/flag <key> on|off` | `rollout N` | `plans basic,pro|all` | `user <id> allow|deny|clear`\nالمفاتيح: " + ", ".join(FLAG_DEFS))
        return
    audit(update.effective_user.id, 'flag', key, " ".join(a[1:]))
    await _safe_reply(update.effective_message, "✅ تم." if ok else "❌ فشل.")


@admin_cmd('approve')
async def pending_command(update, context):
    await show_pending(update.effective_message)


# ============================================
# /help — شرح تفصيلي بأجزاء مع زر رجوع
# ============================================
HELP = {
    'chart': [
        ("📊 **تحليل الشارت — الخطوات**\n1) اضغط «📊 تحليل شارت».\n2) التقط صورة واضحة من منصتك تُظهر الشموع ومحور الأسعار والوقت.\n3) أرسلها هنا (صورة أو ملف صورة)؛ البوت يقرأ الأصل من الصورة تلقائياً.\n4) انتظر 10-30 ثانية.\n💡 اضبط الفريم ومدة الصفقة من ⚙️ الإعدادات قبل التحليل.",
         "📊 **Chart analysis — steps**\n1) Tap “📊 Chart Analysis”.\n2) Take a clear screenshot showing candles, the price axis and time.\n3) Send it here (photo or image file); the bot reads the asset from the image.\n4) Wait 10-30 seconds.\n💡 Set timeframe and trade duration in ⚙️ Settings first."),
        ("📋 **قراءة النتيجة**\n• الرأس: الأصل، الفريم، نوع الصفقة، الجلسة.\n• القرار الفني: شراء 🟢 / بيع 🔴 / انتظار 🟡 وقوة الإشارة.\n• السعر الحالي وحالة الشمعة ونوع ووقت الدخول.\n• نقطة الدخول وTP1/TP2/TP3 ووقف الخسارة مع السبب.\n• مستوى الثقة (0-100) وتنبيه فخ السيولة.\n• المدة المتوقعة للصفقة.",
         "📋 **Reading the result**\n• Header: asset, timeframe, trade type, session.\n• Decision: Buy 🟢 / Sell 🔴 / Wait 🟡 and strength.\n• Current price, candle state, entry type and timing.\n• Entry, TP1/TP2/TP3 and stop-loss with reasons.\n• Confidence (0-100) and liquidity-trap alert.\n• Expected duration."),
        ("📐 **الإضافات أسفل النتيجة**\n• نسبة R:R لكل هدف (كلما زادت كان أفضل).\n• 📡 مقارنة بالسعر الفعلي وتحذير إن اختلف.\n• 📰 تحذير الأخبار و🕐 تحذير الجلسة.\n• 🚫 فلتر عدم التداول: يحوّل القرار إلى انتظار عند الخطر.\n• 🧮 حجم الصفقة حسب رأس مالك (بعد ضبط الحاسبة مرة واحدة).",
         "📐 **Extras under the result**\n• R:R ratio per target (higher is better).\n• 📡 Live price comparison with a warning if it differs.\n• 📰 News and 🕐 session warnings.\n• 🚫 No-trade filter: switches to Wait when risky.\n• 🧮 Position size from your capital (after one-time calculator setup)."),
        ("🔘 **أزرار النتيجة**\n✅ ❌ ➖ سجّل نتيجة صفقتك لتتحسن إحصائياتك.\n🖼 رسم المستويات (Pro/VIP): يرسم الدخول والوقف والأهداف على صورتك.\n🔄 إعادة التحليل لنفس الصورة.\n🧮 حاسبة الحجم بأرقام هذه الصفقة.\n⚠️ المحتوى تعليمي وليس نصيحة مالية؛ التزم بإدارة رأس المال.",
         "🔘 **Result buttons**\n✅ ❌ ➖ log your trade result to improve your stats.\n🖼 Level drawing (Pro/VIP): draws entry, stop and targets on your image.\n🔄 Re-analyze the same image.\n🧮 Position calculator with this trade's numbers.\n⚠️ Educational content, not financial advice; manage your capital."),
    ],
    'rec': [
        ("📈 **التوصية — الخطوات**\n1) اضغط «📈 توصية» ثم اختر القسم ثم الأصل (ذهب، فضة، EUR/USD...).\n2) يرسم البوت شارتاً حياً من بيانات السوق بالفريم المختار في الإعدادات ويرسله لك.\n3) ثم يرسل التوصية التنفيذية المختصرة.\n💡 زر «رجوع» يعيدك خطوة واحدة.",
         "📈 **Signals — steps**\n1) Tap “📈 Signals”, choose a category then the asset.\n2) The bot draws a live chart from market data using your selected timeframe and sends it.\n3) Then it sends the short executable signal.\n💡 “Back” returns one step."),
        ("📋 **محتوى التوصية**\n• القرار والقوة، السعر والدخول.\n• 🎯 ثلاثة أهداف وّ🛑 وقف الخسارة.\n• الثقة والمدة المتوقعة والسبب.\n• نسبة R:R وحجم الصفقة المقترح.\n• التوصيات عالية الثقة قد تُنشر بالقناة بعد اعتماد الإدارة.",
         "📋 **Signal contents**\n• Decision and strength, price and entry.\n• 🎯 three targets and 🛑 stop-loss.\n• Confidence, expected duration and reason.\n• R:R and suggested position size.\n• High-confidence signals may be posted to the channel after admin approval."),
    ],
    'auto': [
        ("🤖 **التوصية الآلية**\nيبحث البوت عنك باستمرار عن صفقات ويرسل لك أنت فقط ما يستوفي حد الثقة.\n• ▶️ بدء / ⏹ إيقاف البحث.\n• ⏱ المدة بين بحث وآخر.\n• الفريم، والأصول (كلها أو أصول محددة مثل الذهب فقط).\n• 🎯 حد الثقة الأدنى.\nمتاحة لباقات Pro وVIP، وتُحتسب من حد التوصيات اليومي.",
         "🤖 **Auto signals**\nThe bot keeps searching for trades and sends only those meeting your confidence threshold, privately to you.\n• ▶️ Start / ⏹ Stop.\n• ⏱ Interval between searches.\n• Timeframe and assets (all or specific, e.g. Gold only).\n• 🎯 Minimum confidence.\nAvailable for Pro and VIP; counts toward your daily signals limit."),
    ],
    'btn': [
        ("🎛 **الأزرار الرئيسية**\n📊 تحليل شارت • 📈 توصية • 🤖 التوصية الآلية\n💬 دردشة مع الذكاء الاصطناعي\n🧮 حاسبة الحجم • ⚙️ الإعدادات • 👤 حسابي\n🛒 المتجر • 🎁 استبدال النقاط • 🏆 المتصدرون\n📜 سجل إشاراتي • 👥 الإحالة • 🆘 الدعم • 📢 القناة\nغير المشترك يرى فقط: تفعيل اشتراك، المتجر، حسابي، استبدال النقاط (+ التحليل/الدردشة إن سمحت الإدارة بتجربة مجانية).",
         "🎛 **Main buttons**\n📊 Chart Analysis • 📈 Signals • 🤖 Auto Signals\n💬 AI chat\n🧮 Position Calc • ⚙️ Settings • 👤 My Account\n🛒 Store • 🎁 Redeem Points • 🏆 Leaderboard\n📜 My Signals • 👥 Referral • 🆘 Support • 📢 Channel\nNon-subscribers only see: Activate, Store, Account, Redeem (+ Analysis/Chat if admin allows a free trial)."),
        ("⚙️ **الإعدادات**\n• ⏱ الشموع والمدة: فريم الشموع ومدة الصفقة.\n• 🛡️ وضع التحليل: عادي أو حذر (ثقة ≥ 75).\n• 🌍 المنطقة الزمنية لعرض الوقت.\n• 🌐 اللغة: العربية/English وتتحول كل الأزرار فوراً.\n🔙 رجوع يعيدك للخطوة السابقة.",
         "⚙️ **Settings**\n• ⏱ Candles & Duration: timeframe and trade length.\n• 🛡️ Analysis mode: Normal or Cautious (confidence ≥ 75).\n• 🌍 Timezone for displayed times.\n• 🌐 Language: Arabic/English; all buttons switch instantly.\n🔙 Back returns one step."),
        ("🛒 **الاشتراك والنقاط**\n• 🔑 تفعيل اشتراك: أدخل كودك OBEIDA-XXXX-XXXX.\n• 🛒 المتجر: اختر الباقة والمدة وادفع USDT؛ بعد تأكيد الإدارة يصلك الكود.\n• 🎁 استبدال النقاط: كل مدعو = نقطة، و5 نقاط = تجربة 3 ساعات. رابط دعوتك في نفس الشاشة.\n• 🏆 المسابقات تُعلن بالقناة: سجّل ثم صوّت (تصويت واحد فقط).",
         "🛒 **Subscription & points**\n• 🔑 Activate: enter your OBEIDA-XXXX-XXXX code.\n• 🛒 Store: choose plan and duration and pay USDT; after admin confirmation you receive the code.\n• 🎁 Redeem: each invite = 1 point, 5 points = 3-hour trial. Your invite link is on the same screen.\n• 🏆 Contests are announced in the channel: register then vote (one vote only)."),
        ("🧹 **أوامر مفيدة**\n/start القائمة • /help المساعدة • /account حسابي • /activate تفعيل • /clear حذف رسائل البوت لديك • /cancel إلغاء.",
         "🧹 **Handy commands**\n/start menu • /help help • /account account • /activate activate • /clear delete the bot's messages in your chat • /cancel cancel."),
    ],
}
HELP_TITLES = {'chart': ("📊 شرح تحليل الشارت", "📊 Chart analysis guide"), 'rec': ("📈 شرح التوصية", "📈 Signals guide"),
               'auto': ("🤖 التوصية الآلية", "🤖 Auto signals"), 'btn': ("🎛 التعامل مع أزرار البوت", "🎛 Using the bot buttons")}


def _help_home_kb(lang):
    i = 1 if lang == 'en' else 0
    return InlineKeyboardMarkup([[InlineKeyboardButton(HELP_TITLES[k][i], callback_data=f"hp_{k}_0")] for k in HELP_TITLES])


async def help_command(update, context):
    lang = get_lang(update.effective_user.id)
    await _safe_reply(update.effective_message, "📖 **المساعدة**\nاختر الموضوع:" if lang == 'ar' else "📖 **Help**\nChoose a topic:", reply_markup=_help_home_kb(lang))


async def help_callback(update, context, data):
    q = update.callback_query
    lang = get_lang(update.effective_user.id)
    i = 1 if lang == 'en' else 0
    if data == 'hp_home':
        await _safe_edit(q.message, "📖 **المساعدة**\nاختر الموضوع:" if lang == 'ar' else "📖 **Help**\nChoose a topic:", reply_markup=_help_home_kb(lang))
        return
    _, key, n = data.split('_')
    pages = HELP.get(key, [])
    n = max(0, min(int(n), len(pages) - 1))
    nav = []
    if n > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"hp_{key}_{n - 1}"))
    nav.append(InlineKeyboardButton(f"{n + 1}/{len(pages)}", callback_data="hp_noop_0"))
    if n < len(pages) - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"hp_{key}_{n + 1}"))
    kb = InlineKeyboardMarkup([nav, [InlineKeyboardButton(kl('back', lang), callback_data="hp_home")]])
    await _safe_edit(q.message, pages[n][i] if pages else '—', reply_markup=kb)


# ============================================
# /clear
# ============================================
async def _delete_logged(bot, chat_id, kinds, older_than_hours=None):
    n = 0
    for kind in kinds:
        for mid, _ref in MsgLog.list(chat_id, kind, older_than_hours, limit=1000):
            try:
                await bot.delete_message(chat_id=int(chat_id), message_id=mid)
                n += 1
            except Exception:
                pass
            MsgLog.remove(chat_id, mid)
            await asyncio.sleep(0.04)
    return n


async def clear_command(update, context):
    chat = update.effective_chat
    msg = update.effective_message
    bot = context.bot
    if not chat or not msg:
        return
    try:
        await msg.delete()
    except Exception:
        pass
    if chat.type == 'private':
        n = await _delete_logged(bot, chat.id, ('bot', 'signal', 'session', 'news', 'contest'))
        lang = get_lang(chat.id)
        m = await bot.send_message(chat.id, f"🧹 {'تم حذف' if lang == 'ar' else 'Deleted'} {n}")
        await asyncio.sleep(3)
        try:
            await m.delete()
        except Exception:
            pass
        return
    if chat.type == 'channel':
        main = ChannelSettings.get('main')
        if str(chat.id) != str(main) and f"@{chat.username}" != main:
            return
        n = await _delete_logged(bot, chat.id, ('signal',))
        await notify_admins(bot, f"🧹 تم حذف {n} توصية من القناة.", perm='settings')
        return
    uid = update.effective_user.id if update.effective_user else 0
    if not Admins.is_admin(uid):
        return
    n = await _delete_logged(bot, chat.id, ('news', 'signal'))
    m = await bot.send_message(chat.id, f"🧹 تم حذف {n} رسالة (أخبار/توصيات).")
    await asyncio.sleep(4)
    try:
        await m.delete()
    except Exception:
        pass


# ============================================
# التوصية الآلية (مستخدم + أدمن)
# ============================================
AUTO_INTERVALS = (10, 15, 30, 60, 120)
AUTO_CONFS = (70, 75, 80, 85)
AUTO_FRAMES = ("M1", "M5", "M15", "M30", "H1", "H4")
_auto_sem = asyncio.Semaphore(3)


def auto_allowed(uid):
    return SystemSettings.get('auto_signals_enabled', 1) == 1 and is_subscribed(uid) and Flags.is_on('auto_signals', uid)


def _auto_text(uid, lang):
    p = AutoPrefs.get(uid)
    ar = lang == 'ar'
    syms = AutoPrefs.symbols_of(p)
    shown = ('كل الأصول' if ar else 'All assets') if len(syms) == len(ALL_ASSETS) else ", ".join(asset_label(s, lang) for s in syms[:6]) + ('…' if len(syms) > 6 else '')
    mi = max(p['interval_min'], SystemSettings.get('auto_min_interval_min', 10))
    text = (f"🤖 **{'التوصية الآلية' if ar else 'Auto signals'}**\n━━━━━━━━━━━━━━━━━━\n"
            f"{'الحالة' if ar else 'Status'}: {'🟢 تعمل' if p['enabled'] else '🔴 متوقفة'}\n"
            f"⏱ {'كل' if ar else 'Every'} {mi} {'دقيقة' if ar else 'min'}\n🕯 {'الفريم' if ar else 'Timeframe'}: {p['candle']}\n"
            f"🎯 {'الثقة الأدنى' if ar else 'Min confidence'}: {p['min_confidence']}%\n💎 {shown}\n")
    if Admins.is_admin(uid):
        text += f"📢 {'نشر بالقناة' if ar else 'Post to channel'}: {'✅' if p['publish_channel'] else '❌'} | 👥 {'بالمجموعة' if ar else 'Group'}: {'✅' if p['publish_group'] else '❌'}\n"
    return text


def _auto_kb(uid, lang):
    p = AutoPrefs.get(uid)
    ar = lang == 'ar'
    rows = [[InlineKeyboardButton(("⏹ إيقاف البحث" if ar else "⏹ Stop") if p['enabled'] else ("▶️ بدء البحث" if ar else "▶️ Start"), callback_data="au_toggle")],
            [InlineKeyboardButton(("✅ " if p['interval_min'] == m else "") + f"{m}m", callback_data=f"au_iv_{m}") for m in AUTO_INTERVALS],
            [InlineKeyboardButton(("✅ " if p['candle'] == f else "") + f, callback_data=f"au_fr_{f}") for f in AUTO_FRAMES],
            [InlineKeyboardButton(("✅ " if p['min_confidence'] == c else "") + f"{c}%", callback_data=f"au_cf_{c}") for c in AUTO_CONFS],
            [InlineKeyboardButton(f"{'🎯 ' }" + ("اختيار الأصول" if ar else "Choose assets"), callback_data="au_assets"),
             InlineKeyboardButton("🔁 " + ("كل الأصول" if ar else "All"), callback_data="au_all")],
            [InlineKeyboardButton(f"{'✅' if p['publish_channel'] else '❌'} 📢 " + ("القناة" if ar else "Channel"), callback_data="au_pc"),
             InlineKeyboardButton(f"{'✅' if p['publish_group'] else '❌'} 👥 " + ("المجموعة" if ar else "Group"), callback_data="au_pg")] if Admins.is_admin(uid) else []]
    return InlineKeyboardMarkup([r for r in rows if r])


async def show_auto_menu(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    msg = update.effective_message
    if not auto_allowed(uid):
        await _safe_reply(msg, tr('sub_required', lang) if not is_subscribed(uid) else tr('feature_off', lang))
        return MAIN_MENU
    await _safe_reply(msg, _auto_text(uid, lang), reply_markup=_auto_kb(uid, lang))
    return MAIN_MENU


async def admin_auto_menu(update, context):
    if await _guard(update, 'auto'):
        uid = update.effective_user.id
        lang = get_lang(uid)
        await _safe_reply(update.effective_message, _auto_text(uid, lang), reply_markup=_auto_kb(uid, lang))


async def auto_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    lang = get_lang(uid)
    if not auto_allowed(uid):
        await q.answer(tr('feature_off', lang), show_alert=True)
        return
    p = AutoPrefs.get(uid)
    mi = SystemSettings.get('auto_min_interval_min', 10)
    if data == 'au_toggle':
        AutoPrefs.set(uid, enabled=0 if p['enabled'] else 1, last_run=None)
    elif data.startswith('au_iv_'):
        AutoPrefs.set(uid, interval_min=max(mi, int(data[6:])))
    elif data.startswith('au_fr_'):
        AutoPrefs.set(uid, candle=data[6:])
    elif data.startswith('au_cf_'):
        AutoPrefs.set(uid, min_confidence=int(data[6:]))
    elif data == 'au_all':
        AutoPrefs.set(uid, symbols='')
    elif data in ('au_pc', 'au_pg') and Admins.is_admin(uid):
        k = 'publish_channel' if data == 'au_pc' else 'publish_group'
        AutoPrefs.set(uid, **{k: 0 if p[k] else 1})
    elif data == 'au_assets':
        rows = [[InlineKeyboardButton(cat_label(c, lang), callback_data=f"au_cat_{i}")] for i, c in enumerate(CATEGORIES)]
        rows.append([InlineKeyboardButton(kl('back', lang), callback_data="au_back")])
        await _safe_edit(q.message, "💎 " + ("اختر القسم ثم الأصول المطلوبة:" if lang == 'ar' else "Choose a category then assets:"), reply_markup=InlineKeyboardMarkup(rows))
        return
    elif data.startswith('au_cat_') or data.startswith('au_t_'):
        if data.startswith('au_t_'):
            sym = ALL_ASSETS[int(data[5:])]
            cur = [s for s in (p.get('symbols') or '').split('|') if s]
            cur = [s for s in cur if s != sym] if sym in cur else cur + [sym]
            AutoPrefs.set(uid, symbols='|'.join(cur))
            p = AutoPrefs.get(uid)
            cat_i = next(i for i, c in enumerate(CATEGORIES) if sym in CATEGORIES[c])
        else:
            cat_i = int(data[7:])
        cat = list(CATEGORIES)[cat_i]
        chosen = {s for s in (p.get('symbols') or '').split('|') if s}
        btns = [InlineKeyboardButton(("✅ " if a in chosen else "▫️ ") + asset_label(a, lang), callback_data=f"au_t_{ALL_ASSETS.index(a)}") for a in CATEGORIES[cat]]
        rows = grid(btns, 2) + [[InlineKeyboardButton(kl('back', lang), callback_data="au_assets")]]
        await _safe_edit(q.message, f"💎 {cat_label(cat, lang)}", reply_markup=InlineKeyboardMarkup(rows))
        return
    elif data == 'au_back':
        pass
    await _safe_edit(q.message, _auto_text(uid, lang), reply_markup=_auto_kb(uid, lang))


async def _auto_process(context, prefs):
    uid = prefs['user_id']
    async with _auto_sem:
        try:
            if not auto_allowed(uid):
                AutoPrefs.set(uid, enabled=0)
                return
            cap = SystemSettings.get('auto_max_signals_day', 20)
            if not Admins.is_admin(uid) and Usage.today(uid, 'auto') >= cap:
                return
            syms = AutoPrefs.symbols_of(prefs)
            idx = (prefs.get('last_symbol_idx') or 0) % len(syms)
            symbol = syms[idx]
            AutoPrefs.set(uid, last_run=utc_now_txt(), last_symbol_idx=idx + 1)
            loop = asyncio.get_running_loop()
            path = await loop.run_in_executor(None, download_chart, symbol, prefs['candle'])
            if not path:
                return
            try:
                res = await analyze_core(uid, [path], symbol, [prefs['candle']], prefs.get('trade_time') or TRADE_TIMES[0], 'rec', source='auto')
            finally:
                safe_remove(path)
            if res['status'] == 'error':
                await _alert_admin_provider(context, res.get('ekind', ''), res.get('detail', ''))
            if res['status'] != 'ok' or res['decision'] not in ('buy', 'sell') or (res['p'].get('confidence') or 0) < prefs['min_confidence']:
                return
            Usage.inc(uid, 'auto')
            lang = res['lang']
            head = ("🤖 **توصية آلية جديدة**\n" if lang == 'ar' else "🤖 **New auto signal**\n")
            await _send(context.bot, uid, head + res['final'], reply_markup=signal_kb(res['sid'], lang, res['plan'], res['p'], uid), kind='bot')
            if Admins.is_admin(uid) and res['p'].get('levels_valid'):
                text = res['text_core'] + "\n" + "\n".join(res['footer']) + brand_footer()
                for flag, chat in ((prefs['publish_channel'], ChannelSettings.get('main')), (prefs['publish_group'], ChannelSettings.get('group'))):
                    if flag and chat:
                        try:
                            for part in split_text(text):
                                await _send(context.bot, chat, part, kind='signal', ref_id=res['sid'])
                            SignalStore.mark_posted(res['sid'])
                        except Exception as e:
                            log.warning("auto publish to %s failed: %s", chat, e)
        except Exception as e:
            log.error("auto process %s: %s", uid, e)


async def auto_signals_job(context: ContextTypes.DEFAULT_TYPE):
    if SystemSettings.get('auto_signals_enabled', 1) != 1:
        return
    mi = SystemSettings.get('auto_min_interval_min', 10)
    now = datetime.now(timezone.utc)
    for prefs in AutoPrefs.enabled_rows():
        try:
            last = datetime.strptime(prefs['last_run'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc) if prefs.get('last_run') else None
        except ValueError:
            last = None
        if last is None or (now - last).total_seconds() >= max(prefs.get('interval_min') or 15, mi) * 60:
            AutoPrefs.set(prefs['user_id'], last_run=utc_now_txt())      # حجز فوري يمنع التكرار
            spawn(_auto_process(context, prefs))


# ============================================
# المسابقات
# ============================================
def contest_text(ct, n_entries=0):
    left = ''
    try:
        end = datetime.strptime(ct['ends_at'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
        mins = int((end - datetime.now(timezone.utc)).total_seconds() / 60)
        left = f"⏳ ينتهي: {end.strftime('%Y-%m-%d %H:%M')} UTC" + (f" (بعد {mins // 60}س {mins % 60}د)" if mins > 0 else '')
    except Exception:
        pass
    return (f"🏆 **{ct['title']}**\n━━━━━━━━━━━━━━━━━━\n🎁 **الجائزة:** {ct['prize_text']}\n" + (f"📝 {ct['details']}\n" if ct.get('details') else '') +
            f"{left}\n👥 المشاركون: {n_entries}\n━━━━━━━━━━━━━━━━━━\n"
            f"اضغط «{ct['reg_label']}» للمشاركة، ثم صوّت لمن تريد {ct['vote_emoji']} (تصويت واحد فقط لكل شخص).{brand_footer()}")


def _prize_text(kind, value):
    if kind == 'sub':
        try:
            plan, st = value.split(':')
            return f"{plan_name(plan)} — {TYPE_LABEL.get(st, (st, st))[0]}"
        except ValueError:
            return value
    if kind == 'points':
        return f"{value} نقطة ⭐"
    return value


async def admin_contest_menu(update, context):
    if not await _guard(update, 'contests'):
        return
    rows = Contests.list(8)
    text = "🏆 **المسابقات**\n━━━━━━━━━━━━━━━━━━\n" + ("\n".join(f"#{i} {t} — {s}" for i, t, s, _e, _c in rows) or "لا توجد مسابقات بعد.")
    kb = [[InlineKeyboardButton("➕ مسابقة جديدة", callback_data="cta_new")]] + [[InlineKeyboardButton(f"#{i} {t[:24]} ({s})", callback_data=f"cta_v_{i}")] for i, t, s, _e, _c in rows]
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb))


async def _contest_card(msg, cid):
    ct = Contests.get(cid)
    if not ct:
        await _safe_reply(msg, "❌ غير موجودة.")
        return
    ents = Contests.entries(cid)
    top = "\n".join(f"{i + 1}. {n} — {v}{ct['vote_emoji']}" for i, (_e, _u, n, v, _m) in enumerate(ents[:5])) or "—"
    text = f"🏆 **#{cid} {ct['title']}**\nالحالة: {ct['status']} | الجائزة: {ct['prize_text']}\nالوجهة: `{ct['chat_id']}` | مدة: {ct['duration_hours']}س\nينتهي: {ct['ends_at'] or '—'}\nالمشاركون: {len(ents)}\n\n{top}"
    kb = []
    if ct['status'] == 'active':
        kb.append([InlineKeyboardButton("🏁 إنهاء الآن", callback_data=f"cta_end_{cid}"), InlineKeyboardButton("🚫 إلغاء", callback_data=f"cta_cancel_{cid}")])
        kb.append([InlineKeyboardButton("✏️ تعديل", callback_data=f"cta_edit_{cid}")])
    kb.append([InlineKeyboardButton("🔙", callback_data="cta_list")])
    await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup(kb))


async def contest_admin_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    msg = q.message
    ud = context.user_data
    if not Admins.has_perm(uid, 'contests'):
        await q.answer("⛔ لا صلاحية", show_alert=True)
        return
    cancel_kb = kb_simple('ar', 'cancel')
    if data == 'cta_list':
        await admin_contest_menu(update, context)
    elif data == 'cta_new':
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("💎 اشتراك", callback_data="cta_k_sub"), InlineKeyboardButton("⭐ نقاط", callback_data="cta_k_points"), InlineKeyboardButton("🎁 نص حر", callback_data="cta_k_custom")]])
        await _safe_reply(msg, "🏆 اختر **نوع الجائزة**:", reply_markup=kb)
    elif data.startswith('cta_k_'):
        kind = data[6:]
        ud['ct_draft'] = {'kind': kind}
        ud['awaiting'] = 'contest_new'
        ex = {'sub': "`pro:weekly` (باقة:مدة)", 'points': "`100` (عدد النقاط)", 'custom': "`بطاقة هدية 20$` (نص حر)"}[kind]
        await _safe_reply(msg, f"✍️ أرسل بالصيغة:\n`العنوان | الجائزة | التفاصيل | المدة بالساعات | ❤️ | 📝 تسجيل`\nالجائزة: {ex}\nالمدة والرمز والزر اختيارية (الافتراضي {SystemSettings.get('contest_default_hours', 10)} ساعات).", reply_markup=cancel_kb)
    elif data.startswith('cta_d_'):
        draft = ud.pop('ct_draft', None)
        if not draft or 'title' not in draft:
            await _safe_reply(msg, "⌛ انتهت جلسة الإنشاء، أعد المحاولة.")
            return
        chat = ChannelSettings.get('main' if data == 'cta_d_channel' else 'group')
        if not chat:
            await _safe_reply(msg, "❌ الوجهة غير مضبوطة (📢 القنوات).")
            return
        cid = Contests.create(draft['title'], draft['kind'], draft['value'], _prize_text(draft['kind'], draft['value']), draft['details'], draft['hours'], chat, uid,
                              draft.get('label', '📝 تسجيل'), draft.get('emoji', '❤️'))
        ct = Contests.activate(cid)
        try:
            m = await _send(context.bot, chat, contest_text(ct), kind='contest', ref_id=cid,
                            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(ct['reg_label'], callback_data=f"ct_reg_{cid}")]]))
            Contests.update(cid, message_id=m.message_id)
            audit(uid, 'contest_new', cid, ct['title'])
            await _safe_reply(msg, f"✅ نُشرت المسابقة #{cid} في {chat}.", reply_markup=admin_main_keyboard())
        except Exception as e:
            Contests.update(cid, status='cancelled')
            await _safe_reply(msg, f"❌ تعذّر النشر: {str(e)[:150]}\nتأكد أن البوت مشرف في الوجهة.", reply_markup=admin_main_keyboard())
    elif data.startswith('cta_v_'):
        await _contest_card(msg, int(data[6:]))
    elif data.startswith('cta_end_'):
        spawn(finish_contest(context.bot, int(data[8:])))
        await _safe_reply(msg, "🏁 جارٍ إنهاء المسابقة...")
    elif data.startswith('cta_cancel_'):
        cid = int(data[11:])
        ct = Contests.get(cid)
        Contests.update(cid, status='cancelled')
        audit(uid, 'contest_cancel', cid)
        if ct and ct['message_id']:
            try:
                await context.bot.edit_message_text(chat_id=ct['chat_id'], message_id=ct['message_id'], text=f"🚫 أُلغيت المسابقة: {ct['title']}")
            except Exception:
                pass
        await _safe_reply(msg, "✅ أُلغيت.")
    elif data.startswith('cta_edit_'):
        ud['awaiting'], ud['awaiting_target'] = 'contest_edit', int(data[9:])
        await _safe_reply(msg, "✏️ أرسل بالصيغة الجديدة:\n`العنوان | الجائزة | التفاصيل | المدة بالساعات | ❤️ | 📝 تسجيل`\n(المدة الجديدة تُحسب من الآن)", reply_markup=cancel_kb)


async def admin_feature_input(update, context, aw, target, text):
    """يعالج مدخلات الأدمن لمسابقات/التوصية الآلية. يرجع True إن عولج"""
    msg, ud, uid = update.effective_message, context.user_data, update.effective_user.id
    reply = lambda t, **k: _safe_reply(msg, t, **{'reply_markup': admin_main_keyboard(), **k})
    if aw in ('contest_new', 'contest_edit') and Admins.has_perm(uid, 'contests'):
        parts = [x.strip() for x in text.split('|')]
        if len(parts) < 3:
            await _safe_reply(msg, "❌ الصيغة: `العنوان | الجائزة | التفاصيل | المدة | ❤️ | زر`")
            return True
        title, value, details = parts[0], parts[1], parts[2]
        try:
            hours = int(parts[3]) if len(parts) > 3 and parts[3] else SystemSettings.get('contest_default_hours', 10)
        except ValueError:
            await _safe_reply(msg, "❌ المدة رقم بالساعات.")
            return True
        emoji = parts[4] if len(parts) > 4 and parts[4] else '❤️'
        label = parts[5] if len(parts) > 5 and parts[5] else '📝 تسجيل'
        if aw == 'contest_new':
            kind = ud.get('ct_draft', {}).get('kind', 'custom')
            if kind == 'sub' and not re.fullmatch(r'(basic|pro|vip|trial):(trial3h|daily|weekly|biweekly|monthly)', value):
                await _safe_reply(msg, "❌ جائزة الاشتراك بالشكل `pro:weekly`")
                return True
            if kind == 'points' and not value.isdigit():
                await _safe_reply(msg, "❌ النقاط رقم.")
                return True
            ud.pop('awaiting', None)
            ud['ct_draft'] = {'kind': kind, 'title': title, 'value': value, 'details': details, 'hours': hours, 'emoji': emoji, 'label': label}
            kb = InlineKeyboardMarkup([[InlineKeyboardButton("📢 القناة", callback_data="cta_d_channel"), InlineKeyboardButton("👥 المجموعة", callback_data="cta_d_group")]])
            await _safe_reply(msg, f"✅ المسودة: **{title}**\n🎁 {_prize_text(kind, value)} | ⏳ {hours} ساعة\nأين تُنشر؟", reply_markup=kb)
            return True
        cid = target
        ud.pop('awaiting', None)
        ud.pop('awaiting_target', None)
        ct = Contests.get(cid)
        if not ct or ct['status'] != 'active':
            await reply("❌ لا يمكن تعديل مسابقة غير نشطة.")
            return True
        end = (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
        Contests.update(cid, title=title, prize_value=value, prize_text=_prize_text(ct['prize_kind'], value), details=details, duration_hours=hours, vote_emoji=emoji, reg_label=label, ends_at=end)
        ct = Contests.get(cid)
        try:
            await context.bot.edit_message_text(chat_id=ct['chat_id'], message_id=ct['message_id'], text=md_to_html(contest_text(ct, len(Contests.entries(cid)))), parse_mode=ParseMode.HTML,
                                                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(ct['reg_label'], callback_data=f"ct_reg_{cid}")]]))
        except Exception:
            pass
        audit(uid, 'contest_edit', cid)
        await reply("✅ تم التعديل وحُدّث الإعلان.")
        return True
    return False


async def contest_user_callback(update, context, data):
    q = update.callback_query
    user = update.effective_user
    uid = user.id
    if data.startswith('ct_reg_'):
        cid = int(data[7:])
        ct = Contests.get(cid)
        if not Contests.is_open(ct):
            await q.answer("⛔ المسابقة منتهية", show_alert=True)
            return
        name = (user.first_name or user.username or f"user{str(uid)[-4:]}")[:30]
        st, eid = Contests.add_entry(cid, uid, name)
        if st == 'exists':
            await q.answer("✅ أنت مسجّل بالفعل (اسم واحد فقط لكل مسابقة).", show_alert=True)
            return
        if st != 'ok':
            await q.answer("⛔ المسابقة منتهية", show_alert=True)
            return
        try:
            m = await _send(context.bot, ct['chat_id'], f"🎯 **{name}**", kind='contest', ref_id=cid,
                            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"{ct['vote_emoji']} 0", callback_data=f"ct_v_{cid}_{eid}")]]))
            Contests.set_entry_message(eid, m.message_id)
        except Exception as e:
            log.warning("contest entry post: %s", e)
        await q.answer("✅ تم تسجيلك! شارك رابط المسابقة لتحصل على أصوات.", show_alert=True)
        try:
            await context.bot.edit_message_text(chat_id=ct['chat_id'], message_id=ct['message_id'], text=md_to_html(contest_text(Contests.get(cid), len(Contests.entries(cid)))),
                                                parse_mode=ParseMode.HTML, reply_markup=q.message.reply_markup)
        except Exception:
            pass
    elif data.startswith('ct_v_'):
        _, _, cid, eid = data.split('_')
        cid, eid = int(cid), int(eid)
        st, votes = Contests.vote(cid, uid, eid)
        msgs = {'closed': "⛔ المسابقة منتهية", 'noentry': "❌ مشارك غير موجود", 'self': "🙅 لا يمكنك التصويت لنفسك", 'already': "⚠️ صوّتَّ مسبقاً — تصويت واحد فقط لكل مسابقة."}
        if st != 'ok':
            await q.answer(msgs.get(st, '❌'), show_alert=True)
            return
        ct = Contests.get(cid)
        try:
            await q.message.edit_reply_markup(InlineKeyboardMarkup([[InlineKeyboardButton(f"{ct['vote_emoji']} {votes}", callback_data=f"ct_v_{cid}_{eid}")]]))
        except Exception:
            pass
        await q.answer("✅ تم تصويتك")


async def finish_contest(bot, cid):
    res = Contests.finish(cid)
    if not res:
        return
    ct, winner = res
    chat = ct['chat_id']
    if ct['message_id']:
        try:
            await bot.edit_message_text(chat_id=chat, message_id=ct['message_id'], text=md_to_html(f"🏁 **انتهت المسابقة: {ct['title']}**\n🎁 {ct['prize_text']}{brand_footer()}"), parse_mode=ParseMode.HTML)
        except Exception:
            pass
    if not winner:
        await _send(bot, chat, f"🏁 **انتهت مسابقة «{ct['title']}»** بلا مشاركات مصوَّت لها.{brand_footer()}", kind='contest', ref_id=cid)
        return
    note = ''
    try:
        if ct['prize_kind'] == 'sub':
            plan, st = ct['prize_value'].split(':')
            SubscriptionSystem.add_subscription(winner['user_id'], st, plan=plan)
            note = "✅ فُعّل اشتراكك تلقائياً."
        elif ct['prize_kind'] == 'points':
            ReferralSystem.add_points(winner['user_id'], int(ct['prize_value']), f"contest {cid}")
            note = "✅ أُضيفت النقاط لرصيدك."
        else:
            note = "📩 ستتواصل معك الإدارة لتسليم الجائزة."
            await notify_admins(bot, f"🏆 فائز مسابقة #{cid}: `{winner['user_id']}` ({winner['name']}) — سلّمه: {ct['prize_text']}", perm='contests')
    except Exception as e:
        log.warning("contest award: %s", e)
    await _send(bot, chat, f"🏆 **الفائز في «{ct['title']}»**\n━━━━━━━━━━━━━━━━━━\n🥇 **{winner['name']}** بـ {winner['votes']} {ct['vote_emoji']}\n🎁 الجائزة: {ct['prize_text']}\n━━━━━━━━━━━━━━━━━━\n🎉 مبروك! ونشكر جميع المشاركين.{brand_footer()}",
                kind='contest', ref_id=cid)
    try:
        await _send(bot, winner['user_id'], f"🎉 **مبروك! فزت في «{ct['title']}»**\n🎁 {ct['prize_text']}\n{note}")
    except Exception:
        pass
    audit(0, 'contest_finish', cid, f"winner={winner['user_id']}")


async def contest_job(context: ContextTypes.DEFAULT_TYPE):
    for cid in Contests.due():
        try:
            await finish_contest(context.bot, cid)
        except Exception as e:
            log.error("contest finish %s: %s", cid, e)


# ============================================
# أخبار المجموعة + تنبيه الجلسات
# ============================================
async def _send_html(bot, chat, html_text, kind=None):
    m = await bot.send_message(chat_id=chat, text=html_text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    if kind:
        MsgLog.add(m.chat_id, m.message_id, kind)
    return m


def _brand_html():
    return f'<a href="https://{BRAND_CHANNEL}"><i>@ObeidaTrading</i></a>'


async def news_job(context: ContextTypes.DEFAULT_TYPE):
    group = ChannelSettings.get('group')
    if not group:
        return
    bot = context.bot
    if SystemSettings.get('news_group_enabled', 1) == 1:
        loop = asyncio.get_running_loop()
        events = await loop.run_in_executor(None, fetch_news)
        for ev in high_impact_events(SystemSettings.get('news_post_ahead_min', 60), events):
            if not NewsPosts.claim(ev['key'], group, ev['title'], ev['cur'], ev['dt'].strftime('%Y-%m-%d %H:%M:%S')):
                continue
            text = (f"📰 <b>خبر اقتصادي عالي التأثير</b>\n━━━━━━━━━━━━━━━━━━\n🏷 <b>{html.escape(ev['title'])}</b>\n💱 العملة: <b>{html.escape(ev['cur'])}</b>\n"
                    f"🕐 الوقت: <b>{ev['dt'].strftime('%H:%M')} UTC</b> (بعد {ev['minutes']} دقيقة)\n📊 التوقع: {html.escape(str(ev['forecast']))} | السابق: {html.escape(str(ev['previous']))}\n"
                    f"━━━━━━━━━━━━━━━━━━\n⚠️ توقّع تقلباً حاداً وسحب سيولة؛ خفّض المخاطرة أو انتظر ما بعد الخبر.\n{_brand_html()}")
            try:
                m = await _send_html(bot, group, text, 'news')
                NewsPosts.set_message(ev['key'], m.message_id)
            except Exception as e:
                log.warning("news post: %s", e)
                NewsPosts.delete(ev['key'])
    for key, chat, mid in NewsPosts.old(SystemSettings.get('news_keep_hours', 24)):      # حذف الأقدم من المدة المحددة
        try:
            await bot.delete_message(chat_id=chat, message_id=mid)
        except Exception:
            pass
        MsgLog.remove(chat, mid)
        NewsPosts.delete(key)


SESSION_START = {22: 'sydney', 0: 'tokyo', 8: 'london', 13: 'ln_ny', 17: 'ny'}
SESSION_ADVICE = {
    'sydney': ("⚠️ بحذر", "سيولة منخفضة وحركة هادئة؛ مناسبة فقط لأزواج AUD وNZD، وتجنّب باقي الأزواج والمؤشرات.", "حجم تداول منخفض وفروقات سعرية أوسع."),
    'tokyo': ("⚠️ بحذر", "جيدة لأزواج JPY وAUD وNZD؛ أما اليورو والجنيه والذهب فحركتها محدودة وعشوائية غالباً.", "قبل اكتمال سيولة لندن تكثر الحركات الوهمية."),
    'london': ("✅ مناسبة", "أول جلسة سيولة عالية: ممتازة لأزواج EUR وGBP وCHF والذهب؛ الاتجاهات أوضح.", "أول 30 دقيقة تكثر فيها الاختراقات الوهمية فانتظر تأكيد الشمعة."),
    'ln_ny': ("🔥 الأفضل", "تداخل لندن ونيويورك: أعلى سيولة وتقلب في اليوم؛ مناسبة لكل الأزواج والذهب والمؤشرات.", "تقلب حاد عند صدور أخبار أمريكا (13:30 UTC) فاحذر الدخول قبلها."),
    'ny': ("✅ مناسبة بحذر", "جيدة لأزواج USD والمؤشرات والأسهم في بدايتها، وتضعف تدريجياً بعد 20:00 UTC.", "قرب الإغلاق تقل السيولة وتتسع الفروقات."),
}


def session_message(key, now=None):
    now = now or datetime.now(timezone.utc)
    verdict, why, risk = SESSION_ADVICE[key]
    news = [e for e in high_impact_events(180, _news['data']) if True][:3]
    news_txt = ("\n📰 أخبار قريبة: " + " • ".join(f"{e['cur']} {e['title']} ({e['dt'].strftime('%H:%M')} UTC)" for e in news)) if news else ""
    name = SESSION_NAMES[key][0]
    vol = {'sydney': 'low', 'tokyo': 'low', 'london': 'high', 'ln_ny': 'very_high', 'ny': 'high'}[key]
    return (f"🕐 **بدأت جلسة {name}**\n━━━━━━━━━━━━━━━━━━\n📊 التقلب: {VOL_NAMES[vol][0]}\n🎯 الحكم: **{verdict}**\n💡 لماذا؟ {why}\n⚠️ انتبه: {risk}{news_txt}\n━━━━━━━━━━━━━━━━━━\n"
            f"⚠️ ليست نصيحة مالية.{brand_footer()}")


async def session_job(context: ContextTypes.DEFAULT_TYPE):
    if SystemSettings.get('session_alerts_enabled', 1) != 1:
        return
    now = datetime.now(timezone.utc)
    key = SESSION_START.get(now.hour)
    if not key or now.minute > 10:
        return
    wd = now.weekday()
    if wd == 5 or (wd == 6 and now.hour < 22) or (wd == 4 and now.hour >= 22):      # عطلة الأسبوع
        return
    chat = ChannelSettings.get('main')
    if not chat or not NewsPosts.claim_session(key, chat):
        return
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, fetch_news)
        await _send(context.bot, chat, session_message(key, now), kind='session')
    except Exception as e:
        log.warning("session alert: %s", e)


async def admin_news_menu(update, context):
    if not await _guard(update, 'news'):
        return
    g = ChannelSettings.get('group') or 'غير مضبوطة'
    on = lambda k: '✅' if SystemSettings.get(k, 0) == 1 else '❌'
    text = (f"📰 **الأخبار والجلسات**\n━━━━━━━━━━━━━━━━━━\n👥 المجموعة: `{g}`\n📰 نشر الأخبار: {on('news_group_enabled')} (قبل الخبر بـ {SystemSettings.get('news_post_ahead_min', 60)} د)\n"
            f"🧹 حذف الأقدم من: {SystemSettings.get('news_keep_hours', 24)} ساعة\n🕐 تنبيه الجلسات بالقناة: {on('session_alerts_enabled')}\n👥 نشر التوصيات بالمجموعة أيضاً: {on('signals_to_group')}\n\n"
            f"المدد وغيرها من ⚙️ إعدادات النظام.")
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{on('news_group_enabled')} الأخبار", callback_data="nwa_t_news_group_enabled"), InlineKeyboardButton(f"{on('session_alerts_enabled')} الجلسات", callback_data="nwa_t_session_alerts_enabled")],
        [InlineKeyboardButton(f"{on('signals_to_group')} التوصيات بالمجموعة", callback_data="nwa_t_signals_to_group")],
        [InlineKeyboardButton("📰 انشر الآن", callback_data="nwa_run"), InlineKeyboardButton("🧹 احذف القديم الآن", callback_data="nwa_clean")],
        [InlineKeyboardButton("🕐 تجربة تنبيه جلسة", callback_data="nwa_session")]])
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def news_admin_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    if not Admins.has_perm(uid, 'news'):
        await q.answer("⛔ لا صلاحية", show_alert=True)
        return
    if data.startswith('nwa_t_'):
        key = data[6:]
        if key in SETTINGS_META:
            SystemSettings.set(key, 0 if SystemSettings.get(key) == 1 else 1, uid)
            audit(uid, 'setting', key)
        await q.answer("✅")
    elif data == 'nwa_run':
        await news_job(context)
        await q.answer("✅ تم الفحص")
    elif data == 'nwa_clean':
        n = 0
        for key, chat, mid in NewsPosts.old(0):
            try:
                await context.bot.delete_message(chat_id=chat, message_id=mid)
                n += 1
            except Exception:
                pass
            MsgLog.remove(chat, mid)
            NewsPosts.delete(key)
        await q.answer(f"🧹 {n}", show_alert=True)
    elif data == 'nwa_session':
        k = get_market_session()['key']
        await _send(context.bot, uid, session_message(k if k in SESSION_ADVICE else 'london'))


# ============================================
# رسالة التحديث: /start لكل المستخدمين عند تغيّر الإصدار
# ============================================
async def restart_notify(bot):
    if SystemSettings.get('restart_broadcast', 1) != 1 or KV.get('notified_version') == VERSION:
        return
    KV.set('notified_version', VERSION)        # قبل الإرسال: يمنع التكرار عند إعادة تشغيل متتالية
    me = await bot.get_me()
    ids = SubscriptionSystem.audience_ids('all')
    ok = fail = 0
    for uid in ids:
        lang = get_lang(uid)
        text = (f"🔄 **تم تحديث البوت إلى V{VERSION}** ✨\nميزات جديدة وتحسينات في الأداء.\n👇 اضغط /start لتحديث قائمتك." if lang == 'ar' else
                f"🔄 **The bot was updated to V{VERSION}** ✨\nNew features and performance improvements.\n👇 Tap /start to refresh your menu.")
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("▶️ /start", url=f"https://t.me/{me.username}?start=update")]])
        try:
            await _send(bot, uid, text, reply_markup=kb)
            ok += 1
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await notify_admins(bot, f"📣 **رسالة التحديث V{VERSION}** — نجح: {ok} | فشل: {fail}", perm='system')


# ============================================
# موزّع callbacks الميزات
# ============================================
async def feature_callback(update, context, data):
    """يرجع True إن عولج"""
    if data.startswith('hp_'):
        if data != 'hp_noop_0':
            await help_callback(update, context, data)
        return True
    if data.startswith('au_'):
        await auto_callback(update, context, data)
        return True
    if data.startswith('ct_'):
        await contest_user_callback(update, context, data)
        return True
    if data.startswith('cta_'):
        await contest_admin_callback(update, context, data)
        return True
    if data.startswith('nwa_'):
        await news_admin_callback(update, context, data)
        return True
    return False



# ============================================
# المهام الدورية
# ============================================
async def scheduled_bc_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        await run_scheduled_broadcasts(context.bot)
    except Exception as e:
        log.error("scheduled broadcast job: %s", e)


async def housekeeping_job(context: ContextTypes.DEFAULT_TYPE):
    """كل 10 دقائق: إنهاء مهلة الاعتماد + تقييم الإشارات المنشورة + تقرير القناة اليومي"""
    try:
        PendingPosts.expire_old()
        await evaluate_pending_signals()
    except Exception as e:
        log.error("housekeeping: %s", e)
    now = datetime.now(timezone.utc)
    if (SystemSettings.get('channel_daily_report', 1) == 1 and now.hour == SystemSettings.get('channel_report_hour_utc', 20)
            and KV.get('last_channel_report_day') != utc_day()):
        KV.set('last_channel_report_day', utc_day())
        rep, channel = build_channel_report(24), ChannelSettings.get('main')
        if rep and channel:
            try:
                for ch in split_text(rep):
                    await _send(context.bot, channel, ch)
            except Exception as e:
                log.warning("channel report: %s", e)


async def job_expiry(context):
    now = datetime.now()
    msgs = []
    with db_conn(SUB_DB) as c:
        for sid, uid in c.execute("SELECT id, user_id FROM active_subscriptions WHERE is_active=1 AND end_date IS NOT NULL AND end_date < ? AND COALESCE(notified_end,0)=0", (now.isoformat(),)).fetchall():
            c.execute("UPDATE active_subscriptions SET is_active=0, notified_end=1 WHERE id=?", (sid,))
            msgs.append((uid, 'expired', None, None, None))
        for stage, hrs, flags, col in (('expiry_1d', 24, "notified_1d=1, notified_3d=1", 'notified_1d'), ('expiry_3d', 72, "notified_3d=1", 'notified_3d')):
            rows = c.execute(f"SELECT id, user_id, subscription_name, end_date FROM active_subscriptions WHERE is_active=1 AND end_date IS NOT NULL AND end_date > ? AND end_date <= ? AND COALESCE({col},0)=0",
                             (now.isoformat(), (now + timedelta(hours=hrs)).isoformat())).fetchall()
            for sid, uid, name, end in rows:
                c.execute(f"UPDATE active_subscriptions SET {flags} WHERE id=?", (sid,))
                left = max(1, int((datetime.fromisoformat(end) - now).total_seconds() / 3600))
                msgs.append((uid, stage, name, left, end[:16].replace('T', ' ')))
        c.commit()
    for uid, key, name, left, end in msgs:
        Cache.delete(f"sub:{uid}")
        try:
            lang = get_lang(uid)
            await _send(context.bot, uid, tr(key, lang) if key == 'expired' else tr(key, lang, name=name, h=left, end=end))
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
    if now.hour == SystemSettings.get('daily_report_hour_utc', 18) and KV.get('last_report_day') != utc_day():
        KV.set('last_report_day', utc_day())
        await notify_admins(context.bot, "🗓 **التقرير اليومي**\n\n" + build_report(), perm='stats')


async def on_error(update, context):
    err = context.error
    if isinstance(err, NetworkError):
        log.warning("network error: %s", err)
        return
    log.error("Unhandled error: %s", err, exc_info=err)
    now = time.time()
    _error_times.append(now)
    del _error_times[:-200]
    uid = update.effective_user.id if isinstance(update, Update) and update.effective_user else 0
    log_change('error', uid, repr(err)[:300])
    if len([t for t in _error_times if now - t < 600]) >= 5 and now - _provider_alerts.get('errors', 0) > 1800:
        _provider_alerts['errors'] = now
        await notify_admins(context.bot, f"🚨 **أخطاء متكررة** (5+ خلال 10 دقائق)\nآخر خطأ: `{repr(err)[:200]}`", perm='system')


# ============================================
# لوحة الويب (Flask)
# ============================================
app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1')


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


def tg_send(chat_id, text):
    try:
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage", json={'chat_id': chat_id, 'text': md_to_html(text), 'parse_mode': 'HTML'}, timeout=10)
    except Exception:
        pass


LOGIN_HTML = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Login</title>
<style>body{font-family:sans-serif;background:#1a1a2e;color:#eee;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}
form{background:rgba(255,255,255,.05);padding:40px;border-radius:15px;min-width:320px}h2{color:#e94560;text-align:center}
input{width:100%;padding:12px;margin:10px 0;border-radius:8px;border:1px solid #444;background:#000;color:#fff;box-sizing:border-box}
button{width:100%;padding:12px;background:#e94560;color:#fff;border:0;border-radius:8px;cursor:pointer;font-weight:bold}.error{color:#e94560;text-align:center}</style></head>
<body><form method="POST"><h2>👑 Admin Login</h2>{% if error %}<div class="error">{{ error }}</div>{% endif %}
<input name="username" placeholder="Username" required autocomplete="username"><input type="password" name="password" placeholder="Password" required autocomplete="current-password">
<button>دخول</button></form></body></html>"""

PANEL_HTML = """<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Obeida Admin</title>
<style>*{box-sizing:border-box}body{font-family:'Segoe UI',Tahoma,sans-serif;background:#16213e;color:#eee;margin:0;padding:16px}.c{max-width:1150px;margin:auto}
.hd{background:linear-gradient(135deg,#0f3460,#e94560);padding:18px;border-radius:14px;text-align:center;margin-bottom:14px}
.nav a{display:inline-block;padding:9px 16px;background:#0f3460;color:#fff;border-radius:8px;text-decoration:none;margin:0 0 8px 6px}.nav a.on{background:#e94560}
.card{background:rgba(255,255,255,.06);border-radius:12px;padding:16px;margin-bottom:14px;border:1px solid rgba(255,255,255,.08)}
.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}.st b{color:#4ecca3;font-size:1.4em;display:block}
table{width:100%;border-collapse:collapse}th,td{padding:8px;text-align:right;border-bottom:1px solid rgba(255,255,255,.08);font-size:.9em}th{color:#e94560}
input,select{padding:8px;border-radius:6px;border:1px solid #444;background:#0b1020;color:#fff}button{padding:8px 14px;border:0;border-radius:6px;background:#e94560;color:#fff;cursor:pointer}
button.g2{background:#0f3460}.msg{background:rgba(78,204,163,.15);border:1px solid #4ecca3;color:#4ecca3;padding:10px;border-radius:8px;margin-bottom:12px}
.err{background:rgba(233,69,96,.15);border-color:#e94560;color:#e94560}form.i{display:inline}code{background:#000;padding:2px 6px;border-radius:4px}.tw{overflow-x:auto}
.g2c{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px}</style></head><body><div class="c">
<div class="hd"><h1 style="margin:0">👑 Obeida Trading — V{{ v }}</h1></div>
<div class="nav">{% for t,l in tabs %}<a class="{{ 'on' if t==tab else '' }}" href="?tab={{ t }}">{{ l }}</a>{% endfor %}<a href="{{ url_for('logout') }}">خروج</a></div>
{% if message %}<div class="msg">{{ message }}</div>{% endif %}{% if error %}<div class="msg err">{{ error }}</div>{% endif %}
{% if codes_new %}<div class="card"><h3>🎫 الأكواد المولّدة</h3>{% for c in codes_new %}<code>{{ c }}</code><br>{% endfor %}</div>{% endif %}
{% if tab=='dashboard' %}
<div class="g"><div class="card st">المستخدمون<b>{{ stats.total_users }}</b>نشطون {{ stats.active_users }}</div><div class="card st">إشارات<b>{{ sig.total }}</b>نجاح {{ sig.winrate }}</div>
<div class="card st">إيراد تقديري 7 أيام<b>{{ rev7 }}</b></div><div class="card st">مدفوعات معلّقة<b>{{ orders|length }}</b></div></div>
<div class="g2c"><div class="card"><h3>👥 مستخدمون جدد/يوم</h3>{{ ch_users|safe }}</div><div class="card"><h3>📈 تحليلات وتوصيات/يوم</h3>{{ ch_sig|safe }}</div>
<div class="card"><h3>🎯 رابحة وخاسرة/يوم</h3>{{ ch_wl|safe }}</div><div class="card"><h3>💰 إيراد تقديري/يوم</h3>{{ ch_rev|safe }}</div></div>
{% elif tab=='users' %}
<div class="card"><form method="GET"><input type="hidden" name="tab" value="users"><input name="q" value="{{ q }}" placeholder="بحث: ID / username / اسم"><button>🔍</button></form>
<div class="tw"><table><tr><th>ID</th><th>User</th><th>الباقة</th><th>ينتهي</th><th>حالة</th><th>إجراءات</th></tr>
{% for u in users %}<tr><td>{{ u[0] }}</td><td>{{ u[1] or u[2] or '—' }}</td><td>{{ (u[8] or '') ~ ' ' ~ (u[6] or '—') }}</td><td>{{ (u[7] or '')[:16] or ('∞' if u[6] else '—') }}</td><td>{{ '🚫' if u[5] else '✅' }}</td>
<td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="uid" value="{{ u[0] }}">
<select name="plan">{% for p in plans %}<option {{ 'selected' if p=='pro' }}>{{ p }}</option>{% endfor %}</select><select name="stype">{% for t in types %}<option value="{{ t }}">{{ t }}</option>{% endfor %}</select>
<button name="action" value="add_sub">➕</button><button class="g2" name="action" value="revoke">إلغاء</button><button class="g2" name="action" value="{{ 'unblock' if u[5] else 'block' }}">{{ 'فك' if u[5] else 'حظر' }}</button></form></td></tr>{% endfor %}</table></div></div>
<div class="card"><h3>⭐ تعديل نقاط</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input name="uid" placeholder="ID" required><input name="delta" placeholder="+50 / -20" required><button name="action" value="points">تطبيق</button></form></div>
{% elif tab=='codes' %}
<div class="card"><h3>➕ توليد أكواد</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<select name="plan">{% for p in plans %}<option {{ 'selected' if p=='pro' }}>{{ p }}</option>{% endfor %}</select><select name="stype">{% for t in types %}<option value="{{ t }}">{{ t }}</option>{% endfor %}</select>
<input type="number" name="count" value="1" min="1" max="200" style="width:80px"><input type="number" name="days" placeholder="صلاحية (أيام)" style="width:130px"><button name="action" value="gen">توليد</button></form></div>
<div class="card"><h3>📋 المتاحة ({{ codes.available }} / الكل {{ codes.total }})</h3><div class="tw"><table><tr><th>الكود</th><th>الباقة</th><th>النوع</th><th>تاريخ</th><th></th></tr>
{% for c in unused %}<tr><td><code>{{ c[0] }}</code></td><td>{{ c[5] }}</td><td>{{ c[1] }}</td><td>{{ (c[3] or '')[:16] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="code" value="{{ c[0] }}"><button class="g2" name="action" value="disable_code">تعطيل</button></form></td></tr>{% endfor %}</table></div></div>
{% elif tab=='payments' %}
<div class="card"><h3>💳 مدفوعات بانتظار التأكيد</h3><div class="tw"><table><tr><th>#</th><th>مستخدم</th><th>الباقة</th><th>المبلغ</th><th>Hash</th><th></th></tr>
{% for o in orders %}<tr><td>{{ o[0] }}</td><td>{{ o[1] }}</td><td>{{ o[2] }} / {{ o[3] }}</td><td>{{ o[4] }}$</td><td><code>{{ o[5] }}</code></td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="oid" value="{{ o[0] }}">
<button name="action" value="pay_ok">✅ تأكيد</button><button class="g2" name="action" value="pay_no">❌ رفض</button></form></td></tr>{% endfor %}</table></div></div>
{% elif tab=='settings' %}
<div class="card"><h3>⚙️ إعدادات النظام</h3><div class="tw"><table>{% for k,m in meta %}<tr><td>{{ m[1] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="key" value="{{ k }}">
{% if m[0]=='bool' %}<select name="value"><option value="1" {{ 'selected' if vals[k]==1 }}>✅</option><option value="0" {{ 'selected' if vals[k]==0 }}>❌</option></select>{% else %}<input name="value" value="{{ vals[k] }}" style="width:260px">{% endif %}
<button name="action" value="set_setting">حفظ</button></form></td></tr>{% endfor %}</table></div></div>
{% else %}
<div class="card"><h3>📈 آخر الإشارات</h3><div class="tw"><table><tr><th>#</th><th>User</th><th>الأصل</th><th>القرار</th><th>ثقة</th><th>نوع</th><th>نتيجة</th><th>وقت</th></tr>
{% for s in signals %}<tr><td>{{ s[0] }}</td><td>{{ s[1] }}</td><td>{{ s[2] }}</td><td>{{ s[3] }}</td><td>{{ s[4] }}</td><td>{{ s[5] }}</td><td>{{ s[6] or '⏳' }}</td><td>{{ s[7] }}</td></tr>{% endfor %}</table></div></div>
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
        u, p = request.form.get('username', ''), request.form.get('password', '')
        if hmac.compare_digest(u.encode(), ADMIN_USERNAME.encode()) and hmac.compare_digest(p.encode(), ADMIN_PASSWORD.encode()):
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
    users = SubscriptionSystem.find_users(q, 50) if q else SubscriptionSystem.get_all_users(limit=50)
    with db_conn() as c:
        signals = c.execute("SELECT id, user_id, symbol, decision, confidence, COALESCE(source,'manual'), COALESCE(auto_result, result), created_at FROM signals ORDER BY id DESC LIMIT 50").fetchall()
    extra = {'orders': Store.pending(), 'rev7': 0}
    if tab == 'dashboard':
        ts = stats_timeseries(30)
        extra.update(ch_users=svg_bars(ts['dates'], ts['new_users']),
                     ch_sig=svg_line(ts['dates'], [('تحليلات', ts['analyses'], '#4ecca3'), ('توصيات', ts['recs'], '#e94560')]),
                     ch_wl=svg_line(ts['dates'], [('رابحة', ts['wins'], '#4ecca3'), ('خاسرة', ts['losses'], '#e94560')]),
                     ch_rev=svg_bars(ts['dates'], ts['revenue'], '#f5a623'), rev7=sum(ts['revenue'][-7:]))
    codes_new = session.pop('codes_new', None)
    return render_template_string(
        PANEL_HTML, v=VERSION, tab=tab, q=q, users=users, signals=signals, stats=SubscriptionSystem.get_stats(), codes=ActivationCodes.get_stats(),
        unused=ActivationCodes.list_codes(100), sig=SignalStore.stats(), meta=list(SETTINGS_META.items()), vals={k: SystemSettings.get(k) for k in SETTINGS_META},
        types=[t for t, _ in SUB_BUTTONS], plans=list(CODE_PLANS),
        tabs=[('dashboard', '📊 اللوحة'), ('users', '👥 المستخدمون'), ('codes', '🎫 الأكواد'), ('payments', '💳 المدفوعات'), ('settings', '⚙️ الإعدادات'), ('signals', '📈 الإشارات')],
        message=request.args.get('message'), error=request.args.get('error'), csrf=session.get('csrf', ''), codes_new=codes_new, **extra)


@app.route('/admin/api/stats')
@login_required
def api_stats():
    return jsonify(stats_timeseries(min(90, max(7, int(request.args.get('days', 30))))))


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
            msg, err = (f"تمت إضافة {res['name']}", None) if ok else (None, str(res))
            if ok:
                audit(0, 'web_add_sub', f['uid'], f"{f['plan']}/{f['stype']}")
                tg_send(int(f['uid']), f"🎉 تم تفعيل اشتراكك: {plan_name(res['plan'])} — {res['name']}")
        elif a == 'revoke':
            SubscriptionSystem.revoke_subscription(int(f['uid']))
            audit(0, 'web_revoke', f['uid'])
            msg = "تم إلغاء الاشتراك"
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
            msg = "تم تعديل النقاط"
        elif a == 'gen':
            tab = 'codes'
            n = max(1, min(200, int(f.get('count') or 1)))
            days = int(f['days']) if f.get('days') else None
            res = [ActivationCodes.generate_code(f['stype'], ADMIN_ID, expires_days=days, plan=f['plan']) for _ in range(n)]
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
                    raise ValueError(f"القيمة بين {mn} و {mx}")
            SystemSettings.set(key, val, 0)
            audit(0, 'web_setting', key, val)
            msg = "تم الحفظ"
        elif a in ('pay_ok', 'pay_no'):
            tab = 'payments'
            oid = int(f['oid'])
            if a == 'pay_ok':
                res = Store.mark_paid(oid, by='web')
                if res:
                    code, order = res
                    lang = get_lang(order['user_id'])
                    tg_send(order['user_id'], f"🎉 **تم تأكيد دفعك!** طلب #{oid}\n🔑 كودك:\n`{code}`\n\nفعّله عبر /activate" if lang == 'ar' else f"🎉 **Payment confirmed!** order #{oid}\n🔑 Your code:\n`{code}`\n\nActivate via /activate")
                    audit(0, 'web_store_confirm', oid)
                    msg = "تم التأكيد وأُرسل الكود"
                else:
                    err = "سبق البتّ في الطلب"
            else:
                msg = "رُفض الطلب" if Store.reject(oid) else None
                err = None if msg else "سبق البتّ"
    except (KeyError, ValueError, TypeError) as e:
        err = f"خطأ في المدخلات: {e}"
    return redirect(url_for('panel', tab=tab, message=msg, error=err))


# ============================================
# التشغيل
# ============================================
async def post_init(application: Application):
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=int(os.environ.get('EXECUTOR_THREADS', '96'))))
    jq = application.job_queue
    if jq:
        jq.run_repeating(hourly_job, interval=3600, first=90)
        jq.run_repeating(housekeeping_job, interval=600, first=120)
        jq.run_repeating(scheduled_bc_job, interval=60, first=30)
        jq.run_repeating(auto_signals_job, interval=60, first=45)
        jq.run_repeating(contest_job, interval=60, first=50)
        jq.run_repeating(news_job, interval=300, first=60)
        jq.run_repeating(session_job, interval=60, first=40)
        log.info("✅ Job queue ready")
    else:
        log.warning("JobQueue غير متاح: ثبّت python-telegram-bot[job-queue] لتفعيل المهام الدورية.")
    spawn(restart_notify(application.bot))


async def main_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ''
    if not data.startswith(('res_', 'ct_', 'hp_')):          # الإجابة لاحقاً بتنبيه مخصص
        try:
            await q.answer()
        except Exception:
            pass
    if await user_callback(update, context, data):
        return
    if await feature_callback(update, context, data):
        return
    if data.startswith(('admin_', 'bc_', 'pub_', 'sta_', 'ah_')):
        await admin_callback(update, context, data)


class UserSerialProcessor(BaseUpdateProcessor):
    """مستخدمون مختلفون بالتوازي (حتى 256)، وتحديثات المستخدم الواحد بالتسلسل: يمنع تضارب حالة المحادثة عند الضغط السريع"""
    def __init__(self, max_concurrent=256):
        super().__init__(max_concurrent)
        self._locks = {}

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_process_update(self, update, coroutine):
        u = getattr(update, 'effective_user', None) if isinstance(update, Update) else None
        if not u:
            await coroutine
            return
        entry = self._locks.setdefault(u.id, [asyncio.Lock(), 0])
        entry[1] += 1
        try:
            async with entry[0]:
                await coroutine
        finally:
            entry[1] -= 1
            if entry[1] <= 0:
                self._locks.pop(u.id, None)


async def start_admin_cmd(update, context):
    if Admins.is_admin(update.effective_user.id):
        await start_admin(update, context)


def build_application():
    builder = (Application.builder().token(TOKEN).concurrent_updates(UserSerialProcessor(int(os.environ.get('MAX_CONCURRENT_UPDATES', '256'))))
               .connection_pool_size(256).pool_timeout(30).read_timeout(30).write_timeout(30).post_init(post_init))
    try:                                                         # يحمي من حدّ تيليجرام (30 رسالة/ث) عند الذروة بإعادة المحاولة تلقائياً
        from telegram.ext import AIORateLimiter
        builder = builder.rate_limiter(AIORateLimiter(overall_max_rate=30, overall_time_period=1, max_retries=3))
    except Exception as e:
        log.warning("AIORateLimiter غير متاح (%s) — ثبّت python-telegram-bot[rate-limiter]", e)
    application = builder.build()
    text = filters.TEXT & ~filters.COMMAND
    imgs = filters.PHOTO | filters.Document.IMAGE
    calc_cb = CallbackQueryHandler(calc_from_signal, pattern=r'^calc_\d+$')
    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start), CommandHandler("activate", activate_command), calc_cb,
                      MessageHandler(imgs, handle_image_analysis), MessageHandler(text, handle_main_menu)],
        states={
            MAIN_MENU: [MessageHandler(imgs, handle_image_analysis), MessageHandler(text, handle_main_menu)],
            SETTINGS_HUB: [MessageHandler(text, handle_settings_hub)],
            SETTINGS_CANDLE: [MessageHandler(text, handle_settings_candle)],
            SETTINGS_TIME: [MessageHandler(text, handle_settings_time)],
            SETTINGS_MODE: [MessageHandler(text, handle_settings_mode)],
            SETTINGS_TZ: [MessageHandler(text, handle_settings_tz)],
            SETTINGS_LANG: [MessageHandler(text, handle_settings_lang)],
            ANALYZE_MODE: [MessageHandler(imgs, handle_image_analysis), MessageHandler(text, handle_analyze_mode)],
            CHAT_MODE: [MessageHandler(text, handle_chat_message)],
            RECOMMENDATION_MODE: [MessageHandler(text, handle_recommendation)],
            CATEGORY_SELECTION: [MessageHandler(text, handle_recommendation)],
            SUPPORT_MODE: [MessageHandler(text, handle_support)],
            ACTIVATE_CODE_MODE: [MessageHandler(text, handle_activate_code)],
            CALC_CAPITAL: [MessageHandler(text, calc_capital)],
            CALC_RISK: [MessageHandler(text, calc_risk)],
            CALC_ENTRY: [MessageHandler(text, calc_entry)],
            CALC_SL: [MessageHandler(text, calc_sl)],
            ADMIN_MAIN: [MessageHandler(text, handle_admin_main)],
        },
        fallbacks=[CommandHandler("start", start), CommandHandler("cancel", cancel_command), CommandHandler("stop", stop_command),
                   CommandHandler("activate", activate_command), calc_cb],
        allow_reentry=True,
    )
    application.add_handler(TypeHandler(Update, warm_cache), group=-4)
    application.add_handler(TypeHandler(Update, gate), group=-3)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, user_awaiting_router), group=-2)
    application.add_handler(MessageHandler((filters.TEXT | filters.PHOTO) & ~filters.COMMAND, admin_awaiting_router), group=-1)
    application.add_handler(conv)
    application.add_handler(CallbackQueryHandler(main_callback))
    application.add_handler(MessageHandler(filters.COMMAND & filters.UpdateType.CHANNEL_POSTS & filters.Regex(r'^/clear'), clear_command))

    cmds = [("admin", start_admin_cmd), ("help", help_command), ("clear", clear_command), ("reply", reply_command), ("set_conf", set_conf_command),
            ("set_price", set_price_command), ("set_store_price", set_store_price_command), ("orders", orders_command), ("add_sub", add_sub_command),
            ("extend", extend_command), ("gen_code", gen_code_command), ("del_code", del_code_command), ("add_admin", add_admin_command),
            ("del_admin", del_admin_command), ("promo_new", promo_new_command), ("promo_list", promo_list_command), ("promo_off", promo_off_command),
            ("flag", flag_command), ("pending", pending_command), ("health", health_command), ("maintenance", maintenance_command),
            ("find", find_command), ("report", report_command), ("account", account_command), ("referral", referral_command),
            ("promo", promo_command), ("top", top_command)]
    for name, fn in cmds:
        application.add_handler(CommandHandler(name, fn))
    application.add_error_handler(on_error)
    return application


def run_flask():
    port = int(os.environ.get('PORT', 5000))
    log.info("🌐 Flask على المنفذ %s", port)
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False, threaded=True)


def start_keepalive():
    """ping ذاتي كل 4 دقائق يمنع نوم Render (يُكمل cron-job.org)"""
    url = os.environ.get('RENDER_EXTERNAL_URL') or os.environ.get('KEEPALIVE_URL')
    if not url:
        return

    def loop():
        while True:
            time.sleep(240)
            try:
                requests.get(url.rstrip('/') + '/healthz', timeout=15)
            except Exception:
                pass
    threading.Thread(target=loop, daemon=True, name='keepalive').start()


def main():
    init_all_dbs()
    if USE_PG:
        missing = check_schema()
        if missing:
            log.error("❌ جداول Supabase ناقصة: %s — شغّل supabase_schema.sql أولاً", missing)
            sys.exit(1)
        log.info("✅ Supabase connected")
    else:
        log.warning("⚠️ DATABASE_URL غير مضبوط — يعمل البوت على SQLite المحلي (يُفقد عند إعادة نشر Render).")
    application = build_application()
    threading.Thread(target=run_flask, daemon=True).start()
    start_keepalive()
    log.info("🚀 Bot + Flask started V%s", VERSION)
    application.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()
