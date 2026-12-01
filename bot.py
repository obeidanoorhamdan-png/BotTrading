#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Obeida Trading Bot V9.0
تحليل شارت بالذكاء الاصطناعي + اشتراكات وباقات + أكواد + إحالة ونقاط + لوحة أدمن كاملة
(تيليجرام + لوحة ويب).

المتغيرات المطلوبة:  TOKEN , MISTRAL_KEY (أو API_KEY) , ADMIN_PASSWORD
اختيارية:  ADMIN_ID, ADMIN_USERNAME, FLASK_SECRET_KEY, MISTRAL_URL, ANALYSIS_MODELS (مفصولة بفاصلة),
           MODEL_CHAT, SCREENSHOT_API_KEY, BACKUP_PASSPHRASE, DATABASE_URL (للترحيل فقط), PORT,
           REDIS_URL (ذاكرة مؤقتة دائمة), TWELVEDATA_KEY / MARKET_PROVIDER (بيانات السوق), MARKET_SYMBOL_OVERRIDES (JSON)
فك تشفير نسخة احتياطية:  python obeida_bot.py --decrypt backup.zip.enc out.zip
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
import os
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
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps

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

VERSION = "9.1"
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
# مفتاح ثابت بين إعادات التشغيل (حتى لا تنتهي الجلسات) ما لم يُحدَّد صراحة
SECRET_KEY = os.environ.get('FLASK_SECRET_KEY') or hashlib.sha256(("flask|" + TOKEN).encode()).hexdigest()

DEFAULT_CHANNELS = {'main': '@ObeidaTrading', 'support': '@Sz2zv', 'group': '', 'backup': ''}

CANDLE_SPEEDS = ["S5", "S10", "S15", "S30", "M1", "M2", "M3", "M5", "M10", "M15", "M30", "H1", "H4", "D1", "W1"]
TRADE_TIMES = ["قصير (1m-15m)", "متوسط (4h-Daily)", "طويل (Weekly-Monthly)"]
DURATION_LABELS = {
    TRADE_TIMES[0]: ("صفقة قصيرة المدى (1-15 دقيقة)", "Short-term (1-15 min)"),
    TRADE_TIMES[1]: ("صفقة متوسطة المدى (4 ساعات - يومي)", "Mid-term (4h - Daily)"),
    TRADE_TIMES[2]: ("صفقة طويلة المدى (أسبوعي - شهري)", "Long-term (Weekly - Monthly)"),
}
FRAME_RANK = {f: i for i, f in enumerate(CANDLE_SPEEDS)}
MTF_SETS = {0: ['M5', 'M15', 'H1'], 1: ['H1', 'H4', 'D1'], 2: ['D1', 'W1']}
TV_INTERVALS = {"S5": "5S", "S10": "10S", "S15": "15S", "S30": "30S", "M1": "1", "M2": "2", "M3": "3",
                "M5": "5", "M10": "10", "M15": "15", "M30": "30", "H1": "60", "H4": "240", "D1": "D", "W1": "W"}

for _d in (IMAGE_CACHE_DIR, BACKUP_DIR):
    os.makedirs(_d, exist_ok=True)

(
    MAIN_MENU, SETTINGS_HUB, SETTINGS_CANDLE, SETTINGS_TIME, SETTINGS_MODE, SETTINGS_TZ, SETTINGS_LANG,
    CHAT_MODE, ANALYZE_CAT, ANALYZE_ASSET, ANALYZE_MODE, RECOMMENDATION_MODE, CATEGORY_SELECTION,
    SUPPORT_MODE, ACTIVATE_CODE_MODE, CALC_CAPITAL, CALC_RISK, CALC_ENTRY, CALC_SL, ADMIN_MAIN,
) = range(20)

# ============================================
# الباقات
# ============================================
DEFAULT_PLAN = 'pro'
PLANS = {
    'basic': {'ar': 'Basic 🥉', 'en': 'Basic 🥉', 'mtf': 1, 'draw': False},
    'pro': {'ar': 'Pro 🥈', 'en': 'Pro 🥈', 'mtf': 2, 'draw': True},
    'vip': {'ar': 'VIP 🥇', 'en': 'VIP 🥇', 'mtf': 3, 'draw': True},
    'trial': {'ar': 'تجريبي 🎁', 'en': 'Trial 🎁', 'mtf': 1, 'draw': False},
}


def plan_name(plan, lang='ar'):
    return PLANS.get(plan or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])['en' if lang == 'en' else 'ar']


SUBSCRIPTION_TYPES = {
    'hourly': {'name': 'ساعة', 'duration': 3600},
    'daily': {'name': 'يوم', 'duration': 86400},
    'weekly': {'name': 'أسبوع', 'duration': 604800},
    'monthly': {'name': 'شهر', 'duration': 2592000},
    'yearly': {'name': 'سنة', 'duration': 31536000},
    'lifetime': {'name': 'مدى الحياة', 'duration': -1},
}
SUB_BUTTONS = [('hourly', '⏰ ساعة'), ('daily', '📅 يوم'), ('weekly', '📆 أسبوع'),
               ('monthly', '🗓️ شهر'), ('yearly', '📅 سنة'), ('lifetime', '♾️ مدى الحياة')]

# مكافآت الإحالة المتدرجة: (عدد الإحالات, النوع, القيمة)
REFERRAL_TIERS = [(5, 'points', 50), (10, 'days', 1), (25, 'days', 7), (50, 'days', 30)]

# ============================================
# الإعدادات الافتراضية + وصفها (للتعديل من تيليجرام)
# type, label, min, max, default
# ============================================
SETTINGS_META = {
    'trial_analyses': ('int', '🎁 تحليلات تجريبية مجانية', 0, 50, 2),
    'analysis_requires_subscription': ('bool', '🔒 التحليل يتطلب اشتراكاً', 0, 1, 1),
    'channel_auto_post': ('bool', '📢 النشر التلقائي بالقناة', 0, 1, 1),
    'channel_min_confidence': ('int', '📊 حد الثقة للنشر %', 0, 100, 85),
    'support_enabled': ('bool', '🆘 الدعم الفني', 0, 1, 1),
    'maintenance': ('bool', '🛠 وضع الصيانة', 0, 1, 0),
    'maintenance_message': ('text', '📝 رسالة الصيانة', 0, 0, '🛠 البوت تحت الصيانة حالياً، نعود قريباً.'),
    'rate_limit_per_minute': ('int', '⏱ حد الطلبات/دقيقة', 1, 300, 30),
    'referral_points': ('int', '👥 نقاط الإحالة', 0, 1000, 10),
    'analysis_points': ('int', '⭐ نقاط لكل تحليل', 0, 100, 1),
    'chat_points': ('int', '⭐ نقاط لكل دردشة', 0, 100, 1),
    'redeem_hour_cost': ('int', '🎁 نقاط الساعة (استبدال)', 1, 100000, 20),
    'news_warning_minutes': ('int', '📰 نافذة تحذير الأخبار (دقيقة)', 5, 240, 45),
    'daily_report_hour_utc': ('int', '🕘 ساعة التقرير اليومي (UTC)', 0, 23, 18),
    'limit_basic_analyses': ('int', '🥉 تحليلات Basic/يوم (-1 بلا حد)', -1, 10000, 5),
    'limit_pro_analyses': ('int', '🥈 تحليلات Pro/يوم', -1, 10000, 20),
    'limit_vip_analyses': ('int', '🥇 تحليلات VIP/يوم', -1, 10000, 100),
    'limit_basic_chat': ('int', '🥉 دردشات Basic/يوم', -1, 10000, 10),
    'limit_pro_chat': ('int', '🥈 دردشات Pro/يوم', -1, 10000, 50),
    'limit_vip_chat': ('int', '🥇 دردشات VIP/يوم', -1, 10000, -1),
    'limit_basic_recs': ('int', '🥉 توصيات Basic/يوم (-1 بلا حد)', -1, 10000, 10),
    'limit_pro_recs': ('int', '🥈 توصيات Pro/يوم', -1, 10000, 40),
    'limit_vip_recs': ('int', '🥇 توصيات VIP/يوم', -1, 10000, 200),
    'limit_free_chat': ('int', '💬 دردشات غير المشتركين/يوم (0=مغلق)', 0, 1000, 5),
    'channel_approval': ('bool', '📝 اعتماد الأدمن قبل النشر بالقناة', 0, 1, 1),
    'approval_ttl_min': ('int', '⏳ مهلة الاعتماد (دقيقة)', 1, 240, 15),
    'channel_daily_report': ('bool', '📊 تقرير النتائج اليومي بالقناة', 0, 1, 1),
    'channel_report_hour_utc': ('int', '🕗 ساعة تقرير القناة (UTC)', 0, 23, 20),
    'no_trade_filter': ('int', '🚫 فلتر عدم التداول (0=إيقاف 1=تحذير 2=منع)', 0, 2, 2),
    'dead_market_ratio_pct': ('int', '😴 حد «السوق الميت» % من التقلب المعتاد', 10, 100, 50),
    'price_hourly': ('int', '💵 سعر ساعة', 0, 100000, 1),
    'price_daily': ('int', '💵 سعر يوم', 0, 100000, 3),
    'price_weekly': ('int', '💵 سعر أسبوع', 0, 100000, 15),
    'price_monthly': ('int', '💵 سعر شهر', 0, 100000, 40),
    'price_yearly': ('int', '💵 سعر سنة', 0, 100000, 300),
    'price_lifetime': ('int', '💵 سعر مدى الحياة', 0, 1000000, 500),
}
DEFAULT_SETTINGS = {k: v[4] for k, v in SETTINGS_META.items()}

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
    "سلع وطاقة 🕯️": ["Gold (OTC)", "Silver (OTC)", "UKOIL (OTC)", "USOIL (OTC)", "Natural Gas (OTC)"],
    "أسهم الشركات 🍎": [
        "Apple (OTC)", "Amazon (OTC)", "Google (OTC)", "Facebook (OTC)",
        "Microsoft (OTC)", "Tesla (OTC)", "Netflix (OTC)", "Intel (OTC)",
    ],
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

TIMEZONES = ["Asia/Gaza", "Asia/Riyadh", "Africa/Cairo", "Asia/Dubai", "Asia/Amman", "Asia/Baghdad",
             "Asia/Kuwait", "Asia/Qatar", "Africa/Algiers", "Africa/Casablanca", "Africa/Tunis",
             "Europe/Istanbul", "Europe/London", "Europe/Paris", "America/New_York", "UTC"]

# ============================================
# الواجهة ثنائية اللغة (أزرار + رسائل)
# ============================================
K = {  # key: (ar, en)
    'analyze': ("📊 تحليل صورة", "📊 Analyze Chart"),
    'recommend': ("📈 توصية", "📈 Signals"),
    'chat': ("💬 دردشة", "💬 Chat"),
    'settings': ("⚙️ الإعدادات", "⚙️ Settings"),
    'account': ("👤 حسابي", "👤 My Account"),
    'support': ("🆘 الدعم الفني", "🆘 Support"),
    'admin': ("👑 لوحة الأدمن", "👑 Admin Panel"),
    'activate': ("🔑 تفعيل اشتراك", "🔑 Activate"),
    'channel': ("📢 القناة", "📢 Channel"),
    'home': ("🏠 القائمة الرئيسية", "🏠 Main Menu"),
    'cancel': ("❌ إلغاء", "❌ Cancel"),
    'stopchat': ("🛑 إيقاف الدردشة", "🛑 Stop Chat"),
    'calc': ("🧮 حاسبة الحجم", "🧮 Position Calc"),
    'redeem': ("🎁 استبدال النقاط", "🎁 Redeem Points"),
    'top': ("🏆 المتصدرون", "🏆 Leaderboard"),
    'history': ("📜 سجل إشاراتي", "📜 My Signals"),
    'referral': ("👥 الإحالة", "👥 Referral"),
    'skip': ("⏭ تحليل عام", "⏭ Generic analysis"),
    'change_asset': ("🔁 تغيير الأصل", "🔁 Change asset"),
    'back': ("🔙 العودة", "🔙 Back"),
    'set_candle': ("⏱ الشموع والمدة", "⏱ Candles & Duration"),
    'set_mode': ("🛡️ وضع التحليل", "🛡️ Analysis Mode"),
    'set_tz': ("🌍 المنطقة الزمنية", "🌍 Timezone"),
    'set_lang': ("🌐 اللغة", "🌐 Language"),
    'mode_normal': ("⚖️ عادي", "⚖️ Normal"),
    'mode_caution': ("🛡️ حذر", "🛡️ Cautious"),
}
ADMIN_BUTTONS = ["📊 الإحصائيات", "👥 المستخدمين", "🎫 أكواد التفعيل", "⚙️ إعدادات النظام", "📢 القنوات",
                 "📨 إذاعة", "🆘 التذاكر", "📜 سجل العمليات", "🛠 النظام"]


def kl(key, lang='ar'):
    return K[key][1 if lang == 'en' else 0]


def is_btn(text, key):
    return text in K[key]


M = {  # key: (ar, en)
    'welcome_sub': ("🚀 **Obeida Trading V{v}**\n\n✅ اشتراكك: {plan} — {name}\n🕐 الجلسة: {session}\n📊 التقلب: {vol}\n\nاختر من القائمة:",
                    "🚀 **Obeida Trading V{v}**\n\n✅ Subscription: {plan} — {name}\n🕐 Session: {session}\n📊 Volatility: {vol}\n\nChoose from the menu:"),
    'welcome_locked': ("🚀 **Obeida Trading V{v}**\n\n⚠️ **ليس لديك اشتراك نشط**\n\n🔑 اضغط **تفعيل اشتراك** وأدخل الكود، أو تواصل مع الإدارة.\n{trial}\n🕐 الجلسة: {session}\n\nاختر من القائمة:",
                       "🚀 **Obeida Trading V{v}**\n\n⚠️ **You have no active subscription**\n\n🔑 Tap **Activate** and enter your code, or contact support.\n{trial}\n🕐 Session: {session}\n\nChoose from the menu:"),
    'trial_line': ("🎁 لديك {n} تحليل تجريبي مجاني.", "🎁 You have {n} free trial analyses."),
    'need_sub': ("⚠️ **هذه الميزة للمشتركين فقط**\n\n🔑 فعّل اشتراكك أولاً.", "⚠️ **This feature is for subscribers only**\n\n🔑 Activate your subscription first."),
    'rate_limited': ("⚠️ طلبات كثيرة. انتظر دقيقة.", "⚠️ Too many requests. Wait a minute."),
    'main_menu': ("🏠 القائمة الرئيسية:", "🏠 Main menu:"),
    'pick_cat': ("📊 **اختر قسم الأصل** (أو تحليل عام):", "📊 **Choose the asset category** (or generic analysis):"),
    'pick_asset': ("📍 {cat}\nاختر الأصل (أو اكتب الرمز يدوياً):", "📍 {cat}\nChoose the asset (or type the symbol):"),
    'send_chart': ("📊 **جاهز للتحليل**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 أرسل صورة الشارت:",
                   "📊 **Ready**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 Send the chart image:"),
    'another_chart': ("🔽 أرسل صورة أخرى أو غيّر الأصل.", "🔽 Send another image or change the asset."),
    'send_image': ("📤 أرسل صورة الشارت.", "📤 Send the chart image."),
    'analyzing': ("🧠 **جاري تحليل الشارت...**\n⏳ 10-30 ثانية", "🧠 **Analyzing the chart...**\n⏳ 10-30 seconds"),
    'sub_required': ("⚠️ التحليل للمشتركين فقط.\n\n🔑 فعّل اشتراكك: /activate", "⚠️ Analysis is for subscribers only.\n\n🔑 Activate: /activate"),
    'trial_over': ("🎁 انتهت تحليلاتك التجريبية المجانية.\n\n🔑 فعّل اشتراكاً للمتابعة: /activate", "🎁 Your free trial analyses are over.\n\n🔑 Activate a subscription: /activate"),
    'daily_limit': ("⛔ بلغت حدك اليومي ({limit} {what}) لباقة {plan}.\nيتجدد الحد غداً (UTC) أو ارفع باقتك.", "⛔ You reached your daily limit ({limit} {what}) for {plan}.\nIt resets tomorrow (UTC) or upgrade your plan."),
    'feature_off': ("🚧 هذه الميزة غير متاحة لك حالياً.", "🚧 This feature is not available to you right now."),
    'analyzing_rec': ("📈 **جاري إعداد التوصية...**\n⏳ 10-30 ثانية", "📈 **Preparing the signal...**\n⏳ 10-30 seconds"),
    'chat_free_note': ("ℹ️ متبقي لك {n} رسالة مجانية اليوم. للمزيد: /activate", "ℹ️ {n} free message(s) left today. For more: /activate"),
    'blocked': ("🚫 حسابك محظور. تواصل مع الإدارة.", "🚫 Your account is blocked. Contact support."),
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
    'act_prompt': ("🔑 **تفعيل الاشتراك**\n\nأرسل كود التفعيل (أو كود هدية/خصم):\nمثال: `OBEIDA-XXXX-XXXX`\n\nأو اضغط إلغاء.",
                   "🔑 **Activate subscription**\n\nSend your activation (or promo) code:\nExample: `OBEIDA-XXXX-XXXX`\n\nOr tap Cancel."),
    'act_ok': ("🎉 **تم تفعيل اشتراكك بنجاح!**\n\n💎 الباقة: {plan}\n⏳ المدة: {name}\n📅 ينتهي: {end}\n✅ الكود: `{code}`\n\n🚀 استمتع بكل الميزات.",
               "🎉 **Subscription activated!**\n\n💎 Plan: {plan}\n⏳ Duration: {name}\n📅 Ends: {end}\n✅ Code: `{code}`\n\n🚀 Enjoy all features."),
    'act_locked': ("⛔ محاولات خاطئة كثيرة. انتظر {m} دقيقة.", "⛔ Too many wrong attempts. Wait {m} min."),
    'act_retry': ("{msg}\n\nأعد المحاولة أو اضغط إلغاء.", "{msg}\n\nTry again or tap Cancel."),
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
    'rec_fetch': ("📸 سحب شارت {symbol} ({frames})...", "📸 Fetching {symbol} chart ({frames})..."),
    'rec_fail': ("❌ فشل سحب الشارت. حاول مرة أخرى لاحقاً.", "❌ Could not fetch the chart. Try again later."),
    'rec_next': ("🔽 اختر قسماً آخر:", "🔽 Choose another category:"),
    'unknown': ("❌ خيار غير معروف.", "❌ Unknown option."),
    'support_prompt': ("🆘 **الدعم الفني**\n\nأرسل رسالتك (أو اضغط إلغاء):", "🆘 **Support**\n\nSend your message (or tap Cancel):"),
    'support_off': ("⚠️ الدعم معطل حالياً.", "⚠️ Support is disabled right now."),
    'support_sent': ("✅ تم إرسال رسالتك (#{tid}).", "✅ Your message was sent (#{tid})."),
    'channel_txt': ("📢 **قناتنا الرسمية:**\n\n{ch}\n🔗 {url}", "📢 **Our official channel:**\n\n{ch}\n🔗 {url}"),
    'account': ("👤 **تفاصيل حسابك**\n\n🆔 ID: `{uid}`\n📛 الاسم: {name}\n🔗 Username: @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 الاشتراك: {sub}{end}\n📈 تحليلات اليوم: {au}/{al}\n📉 توصيات اليوم: {ru}/{rl}\n💬 دردشات اليوم: {cu}/{cl}\n{trial}━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {an} | دردشات: {ch} | توصيات: {rc}\n🎯 نتائج الإشارات: ✅ {w} | ❌ {l} | ➖ {d} | نسبة النجاح: {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ نقاطك: **{pts}** | 👥 إحالات: **{refs}**\n{disc}",
                "👤 **Your account**\n\n🆔 ID: `{uid}`\n📛 Name: {name}\n🔗 Username: @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 Subscription: {sub}{end}\n📈 Analyses today: {au}/{al}\n📉 Signals today: {ru}/{rl}\n💬 Chats today: {cu}/{cl}\n{trial}━━━━━━━━━━━━━━━━━━\n📊 Analyses: {an} | Chats: {ch} | Signals: {rc}\n🎯 Signal results: ✅ {w} | ❌ {l} | ➖ {d} | Win rate: {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ Points: **{pts}** | 👥 Referrals: **{refs}**\n{disc}"),
    'referral': ("👥 **نظام الإحالة**\n\n⭐ نقاطك: {pts}\n👥 إحالاتك: {refs}\n🎁 مكافأة كل إحالة: {rp} نقطة\n\n🏅 **المكافآت المتدرجة:**\n{tiers}\n\n🔗 رابطك:\n`{link}`",
                 "👥 **Referral system**\n\n⭐ Points: {pts}\n👥 Referrals: {refs}\n🎁 Reward per referral: {rp} points\n\n🏅 **Tier rewards:**\n{tiers}\n\n🔗 Your link:\n`{link}`"),
    'redeem': ("🎁 **استبدال النقاط باشتراك**\n\n⭐ رصيدك: {pts}\n💱 سعر الساعة: {cost} نقطة\n\nاختر المدة:", "🎁 **Redeem points for subscription time**\n\n⭐ Balance: {pts}\n💱 Hour price: {cost} points\n\nChoose duration:"),
    'redeem_ok': ("✅ تم استبدال {cost} نقطة بـ {hours} ساعة. ينتهي اشتراكك: {end}", "✅ Redeemed {cost} points for {hours}h. Your subscription ends: {end}"),
    'redeem_fail': ("❌ رصيدك غير كافٍ.", "❌ Not enough points."),
    'top_title': ("🏆 **المتصدرون — {kind}**\n━━━━━━━━━━━━━━━━━━\n", "🏆 **Leaderboard — {kind}**\n━━━━━━━━━━━━━━━━━━\n"),
    'top_empty': ("لا توجد بيانات بعد.", "No data yet."),
    'calc_cap': ("🧮 **حاسبة حجم الصفقة**\n\n💰 أدخل رأس المال (رقم):", "🧮 **Position size calculator**\n\n💰 Enter your capital (number):"),
    'calc_risk': ("⚠️ أدخل نسبة المخاطرة % (مثال 1):", "⚠️ Enter risk % per trade (e.g. 1):"),
    'calc_entry': ("📍 أدخل سعر الدخول:", "📍 Enter the entry price:"),
    'calc_sl': ("🛑 أدخل سعر وقف الخسارة:", "🛑 Enter the stop-loss price:"),
    'calc_bad': ("❌ رقم غير صالح. أعد الإدخال:", "❌ Invalid number. Try again:"),
    'calc_result': ("🧮 **نتيجة الحاسبة**\n━━━━━━━━━━━━━━━━━━\n💰 رأس المال: {cap}\n⚠️ المخاطرة: {risk}% = {amt}\n📍 الدخول: {entry} | 🛑 الوقف: {sl}\n📏 المسافة: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 الحجم: **{units}** وحدة\n🎚 ≈ **{lots}** لوت قياسي (100,000)\n{tps}\n⚠️ تقريبي: قيمة النقطة تختلف حسب الزوج وعملة الحساب.",
                    "🧮 **Calculator result**\n━━━━━━━━━━━━━━━━━━\n💰 Capital: {cap}\n⚠️ Risk: {risk}% = {amt}\n📍 Entry: {entry} | 🛑 SL: {sl}\n📏 Distance: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 Size: **{units}** units\n🎚 ≈ **{lots}** standard lots (100,000)\n{tps}\n⚠️ Approximate: pip value depends on the pair and account currency."),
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
# أدوات قاعدة البيانات
# ============================================
@contextmanager
def db_conn(db_name=None):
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


def log_change(action, user_id, details=""):
    try:
        with db_conn() as c:
            c.execute("INSERT INTO data_log (action, user_id, details) VALUES (?, ?, ?)",
                      (action, user_id, str(details)[:500]))
            c.commit()
    except Exception:
        pass


def now_iso():
    return datetime.now().isoformat()


def utc_day():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')


# ============================================
# ذاكرة مؤقتة: Redis إن وُجد (REDIS_URL) وإلا ذاكرة العملية — ميزة 40
# ============================================
_MISS = object()


class Cache:
    """get/set/delete + عدّاد نوافذ زمنية. مع Redis تبقى القيم (والـ rate limit) بعد إعادة التشغيل."""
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
            for k in [k for k, (_v, e) in cls._mem.items() if e < now]:
                cls._mem.pop(k, None)


# ============================================
# الإعدادات والقنوات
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
ALL_PERMS = {'approve': 'اعتماد النشر', 'stats': 'الإحصائيات', 'users': 'المستخدمين', 'codes': 'الأكواد', 'broadcast': 'الإذاعة',
             'settings': 'الإعدادات والقنوات', 'tickets': 'التذاكر', 'system': 'النظام'}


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
        try:
            with db_conn() as c:
                return c.execute("SELECT 1 FROM admins WHERE user_id = ?", (uid,)).fetchone() is not None
        except Exception:
            return False

    @staticmethod
    def has_perm(uid, perm):
        if uid == ADMIN_ID:
            return True
        try:
            with db_conn() as c:
                row = c.execute("SELECT perms FROM admins WHERE user_id = ?", (uid,)).fetchone()
            if not row:
                return False
            perms = row[0].split(',')
            return 'all' in perms or perm in perms
        except Exception:
            return False

    @staticmethod
    def add(uid, perms, by):
        perms = 'all' if perms in (None, '', 'all') else ','.join(p for p in perms.split(',') if p in ALL_PERMS)
        if not perms:
            return False
        with db_conn() as c:
            c.execute("INSERT OR REPLACE INTO admins (user_id, perms, added_by) VALUES (?, ?, ?)", (uid, perms, by))
            c.commit()
        return True

    @staticmethod
    def remove(uid):
        with db_conn() as c:
            cur = c.execute("DELETE FROM admins WHERE user_id = ?", (uid,))
            c.commit()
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
        with db_conn() as c:
            row = c.execute("SELECT count FROM daily_usage WHERE user_id=? AND day=? AND feature=?",
                            (uid, utc_day(), feature)).fetchone()
        return row[0] if row else 0

    @staticmethod
    def inc(uid, feature):
        with db_conn() as c:
            c.execute('''INSERT INTO daily_usage (user_id, day, feature, count) VALUES (?, ?, ?, 1)
                         ON CONFLICT(user_id, day, feature) DO UPDATE SET count = count + 1''',
                      (uid, utc_day(), feature))
            c.commit()


def plan_limit(plan, feature):
    """-1 = بلا حد"""
    if plan in (None, 'trial'):
        return -1
    return SystemSettings.get(f'limit_{plan}_{feature}', -1)


# ============================================
# أكواد التفعيل
# ============================================
class ActivationCodes:
    SUBSCRIPTION_TYPES = SUBSCRIPTION_TYPES

    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS activation_codes (
                code TEXT PRIMARY KEY, subscription_type TEXT NOT NULL, duration_seconds INTEGER NOT NULL,
                used_by INTEGER DEFAULT NULL, used_at TIMESTAMP DEFAULT NULL, created_by INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, expires_at TIMESTAMP DEFAULT NULL,
                assigned_to INTEGER DEFAULT NULL, notes TEXT DEFAULT '')''')
            c.commit()
        ensure_column(DB_NAME, 'activation_codes', 'plan', "TEXT DEFAULT 'pro'")
        ensure_column(DB_NAME, 'activation_codes', 'disabled', "INTEGER DEFAULT 0")

    @staticmethod
    def generate_code(sub_type, created_by=ADMIN_ID, expires_days=None, assigned_to=None, notes='', plan=DEFAULT_PLAN):
        if sub_type not in SUBSCRIPTION_TYPES or plan not in ('basic', 'pro', 'vip'):
            return None
        duration = SUBSCRIPTION_TYPES[sub_type]['duration']
        expires_at = (datetime.now() + timedelta(days=expires_days)).isoformat() if expires_days else None
        alphabet = string.ascii_uppercase + string.digits
        for _ in range(20):
            code = 'OBEIDA-' + ''.join(secrets.choice(alphabet) for _ in range(4)) + '-' + \
                   ''.join(secrets.choice(alphabet) for _ in range(4))
            try:
                with db_conn() as c:
                    c.execute('''INSERT INTO activation_codes
                        (code, subscription_type, duration_seconds, created_by, expires_at, assigned_to, notes, plan)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                              (code, sub_type, duration, created_by, expires_at, assigned_to, notes, plan))
                    c.commit()
                return {'code': code, 'sub_type': sub_type, 'duration': duration, 'plan': plan,
                        'expires_at': expires_at, 'assigned_to': assigned_to}
            except sqlite3.IntegrityError:
                continue
        return None

    @staticmethod
    def validate_and_use(code, user_id):
        """(نجاح, رسالة, بيانات)"""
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
                               WHERE code = ? AND used_by IS NULL AND COALESCE(disabled,0) = 0''',
                            (user_id, now_iso(), code))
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
        """إيراد تقديري من الأكواد المستخدمة خلال آخر N يوم (حسب أسعار الإعدادات)"""
        since = (datetime.now() - timedelta(days=days)).isoformat()
        total = 0
        with db_conn() as c:
            rows = c.execute('''SELECT subscription_type, COUNT(*) FROM activation_codes
                                WHERE used_by IS NOT NULL AND used_at >= ? GROUP BY subscription_type''', (since,)).fetchall()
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
                code TEXT, user_id INTEGER, redeemed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (code, user_id))''')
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
        """(ok, kind, value) أو (False, reason, None)"""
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
                user_id INTEGER, tier INTEGER, granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (user_id, tier))''')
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
                         ON CONFLICT(user_id) DO UPDATE SET points = MAX(points + ?, 0),
                         total_earned = total_earned + ?, updated_at = CURRENT_TIMESTAMP''',
                      (uid, points, earned, points, earned))
            c.commit()
        log_change("points", uid, f"{points} ({reason})")

    @staticmethod
    def get_points(uid):
        row = ReferralSystem.get_or_create_user(uid)
        return row[0] if row else 0

    @staticmethod
    def spend_points(uid, cost):
        """خصم ذري: يرجع True عند النجاح"""
        with db_conn() as c:
            cur = c.execute("UPDATE user_points SET points = points - ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND points >= ?",
                            (cost, uid, cost))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def add_referral(referrer_id, referred_id):
        """يرجع (نجاح, قائمة مكافآت متدرجة نُفّذت)"""
        try:
            with db_conn() as c:
                c.execute("INSERT INTO referrals (referrer_id, referred_id) VALUES (?, ?)", (referrer_id, referred_id))
                c.commit()
        except sqlite3.IntegrityError:
            return False, []
        ReferralSystem.add_points(referrer_id, SystemSettings.get('referral_points', 10), f"إحالة {referred_id}")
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
            cur = c.execute("INSERT INTO support_tickets (user_id, username, subject) VALUES (?, ?, ?)",
                            (uid, username, f"{subject}: {message[:500]}"))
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
# الإشارات (سجل + نتائج)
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
            c.execute("CREATE INDEX IF NOT EXISTS idx_signals_user ON signals(user_id, id)")
            c.commit()
        ensure_column(DB_NAME, 'signals', 'kind', "TEXT DEFAULT 'analysis'")
        for col, ddl in (('posted', 'INTEGER DEFAULT 0'), ('posted_at', 'TEXT'), ('auto_result', 'TEXT'),
                         ('prompt_ver', 'TEXT'), ('session_key', 'TEXT'), ('mode', 'TEXT')):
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
            cur = c.execute("UPDATE signals SET result = ?, result_at = ? WHERE id = ? AND user_id = ?",
                            (result, now_iso(), sid, uid))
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
            cur = c.execute("SELECT id, user_id, symbol, candle, trade_time, decision, confidence, entry, sl, tp1, tp2, tp3, agreement, plan, result, created_at FROM signals ORDER BY id")
            return [d[0] for d in cur.description], cur.fetchall()

    @staticmethod
    def tag(sid, **cols):
        allowed = {k: v for k, v in cols.items() if k in ('prompt_ver', 'session_key', 'mode')}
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
            c.execute("CREATE INDEX IF NOT EXISTS idx_subs_user ON active_subscriptions(user_id, is_active)")
            c.commit()
        ensure_column(SUB_DB, 'active_subscriptions', 'plan', "TEXT DEFAULT 'pro'")
        ensure_column(SUB_DB, 'active_subscriptions', 'notified_3d', "INTEGER DEFAULT 0")
        ensure_column(SUB_DB, 'active_subscriptions', 'notified_1d', "INTEGER DEFAULT 0")
        ensure_column(SUB_DB, 'active_subscriptions', 'notified_end', "INTEGER DEFAULT 0")

    @staticmethod
    def register_user(uid, username=None, first_name=None, last_name=None, language_code=None, is_bot=False):
        """يرجع True إذا كان المستخدم جديداً"""
        with db_conn(SUB_DB) as c:
            exists = c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone()
            if exists:
                c.execute('''UPDATE users SET last_active = CURRENT_TIMESTAMP, username = COALESCE(?, username),
                             first_name = COALESCE(?, first_name) WHERE user_id = ?''', (username, first_name, uid))
            else:
                c.execute("INSERT INTO users (user_id, username, first_name, last_name, language_code, is_bot) VALUES (?,?,?,?,?,?)",
                          (uid, username, first_name, last_name, language_code, is_bot))
            c.commit()
        return not exists

    @staticmethod
    def add_subscription(uid, sub_type, added_by=ADMIN_ID, duration_seconds=None, plan=DEFAULT_PLAN, extend=True):
        """
        يضيف اشتراكاً. extend=True: تمديد فوق المتبقي بدل الاستبدال.
        plan=None: يحافظ على الباقة الحالية (أو basic إن لم توجد).
        """
        if sub_type not in SUBSCRIPTION_TYPES:
            return False, "نوع غير صالح"
        dur = duration_seconds if duration_seconds is not None else SUBSCRIPTION_TYPES[sub_type]['duration']
        now = datetime.now()
        with db_conn(SUB_DB) as c:
            if not c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone():
                c.execute("INSERT INTO users (user_id) VALUES (?)", (uid,))
            cur_row = c.execute('''SELECT id, end_date, plan FROM active_subscriptions
                                   WHERE user_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1''', (uid,)).fetchone()
            cur_valid = False
            cur_end = None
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
            base = now
            lifetime_kept = False
            if extend and cur_valid:
                if cur_row[1] is None:
                    lifetime_kept = True      # لديه اشتراك دائم أصلاً
                elif cur_end:
                    base = cur_end
            end = None if (dur < 0 or lifetime_kept) else base + timedelta(seconds=dur)
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            name = 'مدى الحياة' if end is None else SUBSCRIPTION_TYPES[sub_type]['name']
            c.execute('''INSERT INTO active_subscriptions
                (user_id, subscription_type, subscription_name, start_date, end_date, is_active, added_by, plan)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)''',
                      (uid, sub_type if end else 'lifetime', name, now.isoformat(),
                       end.isoformat() if end else None, added_by, plan))
            c.commit()
        return True, {'name': name, 'end': end.isoformat() if end else None, 'plan': plan}

    @staticmethod
    def extend_days(uid, days, added_by=ADMIN_ID):
        return SubscriptionSystem.add_subscription(uid, 'daily', added_by, duration_seconds=int(days * 86400), plan=None)

    @staticmethod
    def check_subscription(uid):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = ?", (uid,)).fetchone()
                if row and row[0] == 1:
                    return False, "محظور", None
                row = c.execute('''SELECT subscription_type, subscription_name, start_date, end_date, plan
                                   FROM active_subscriptions WHERE user_id = ? AND is_active = 1
                                   ORDER BY id DESC LIMIT 1''', (uid,)).fetchone()
                if not row:
                    return False, "لا اشتراك", None
                sub_type, name, start, end, plan = row
                if end:
                    try:
                        if datetime.fromisoformat(end) < datetime.now():
                            return False, "انتهى", None
                    except ValueError:
                        pass
                return True, name, {'type': sub_type, 'name': name, 'start': start, 'end': end,
                                    'plan': plan or DEFAULT_PLAN}
        except Exception as e:
            return False, str(e), None

    @staticmethod
    def is_blocked(uid):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = ?", (uid,)).fetchone()
            return bool(row and row[0])
        except Exception:
            return False

    @staticmethod
    def increment_usage(uid, feature):
        try:
            with db_conn(SUB_DB) as c:
                c.execute('''INSERT INTO usage_stats (user_id, feature, count) VALUES (?, ?, 1)
                             ON CONFLICT(user_id, feature) DO UPDATE SET count = count + 1, last_used = CURRENT_TIMESTAMP''',
                          (uid, feature))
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
        if mask:
            return name[:2] + "***"
        return name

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
            rows = c.execute("SELECT date(created_at), COUNT(*) FROM users WHERE created_at >= date('now', ?) GROUP BY 1",
                             (f"-{days - 1} days",)).fetchall()
        d = dict(rows)
        out = []
        for i in range(days - 1, -1, -1):
            day = (datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d')
            out.append((day, d.get(day, 0)))
        return out

    @staticmethod
    def block_user(uid, reason=""):
        with db_conn(SUB_DB) as c:
            if not c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone():
                c.execute("INSERT INTO users (user_id) VALUES (?)", (uid,))
            c.execute("UPDATE users SET is_blocked = 1, blocked_reason = ? WHERE user_id = ?", (reason, uid))
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            c.commit()
        return True

    @staticmethod
    def unblock_user(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE users SET is_blocked = 0, blocked_reason = NULL WHERE user_id = ?", (uid,))
            c.commit()
        return True

    @staticmethod
    def revoke_subscription(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            c.commit()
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
USER_COLS = ("candle", "trade_time", "chat_context", "country_timezone", "lang", "analysis_mode")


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
    if col == 'lang':
        Cache.delete(f"lang:{uid}")


def get_user_setting(uid):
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


# ============================================
# الصلاحيات والحدود
# ============================================
def is_subscribed(uid):
    if Admins.is_admin(uid):
        return True
    ok, _, _ = SubscriptionSystem.check_subscription(uid)
    return ok


def get_plan(uid):
    """باقة المستخدم: vip للأدمن، 'trial' لمن لديه تجربة، None بلا وصول"""
    if Admins.is_admin(uid):
        return 'vip'
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        return det.get('plan') or DEFAULT_PLAN
    return 'trial' if trial_left(uid) > 0 else None


def analysis_access(uid, kind='analysis'):
    """(ok, reason, info)  kind: analysis (تحليل صورة) | rec (توصية) — لكلٍّ حدّه اليومي"""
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
    if SystemSettings.get('analysis_requires_subscription', 1) == 0:
        return True, None, {'plan': 'trial', 'trial': False}
    if trial_left(uid) > 0:
        return True, None, {'plan': 'trial', 'trial': True}
    return False, ('trial_over' if (SystemSettings.get('trial_analyses', 0) or 0) > 0 else 'sub_required'), {}


def chat_access(uid):
    """الدردشة: المشترك حسب باقته، وغير المشترك له حصة يومية مجانية (limit_free_chat)"""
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


# ============================================
# Rate limiting + حماية محاولات التفعيل
# ============================================
class RateLimiter:
    """نافذة دقيقة ثابتة عبر Cache (تبقى بعد إعادة التشغيل مع Redis)"""

    def is_allowed(self, uid, limit=None):
        if Admins.is_owner(uid):
            return True
        limit = limit or SystemSettings.get('rate_limit_per_minute', 30)
        return Cache.incr_window(f"rl:{uid}:{int(time.time() // 60)}", 70) <= limit

    def cleanup(self):
        Cache.cleanup()


rate_limiter = RateLimiter()


class ActivationGuard:
    """5 محاولات خاطئة خلال 10 دقائق ⇒ قفل 10 دقائق (يمنع تخمين الأكواد)"""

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
# أعلام الميزات (Feature Flags) — ميزة 56
# ============================================
ALL_PLAN_KEYS = ['basic', 'pro', 'vip', 'trial']
FLAG_DEFS = {  # key: (label, default plans)
    'chat': ('💬 الدردشة', 'all'),
    'calc': ('🧮 حاسبة الحجم', 'all'),
    'redeem': ('🎁 استبدال النقاط', 'all'),
    'leaderboard': ('🏆 المتصدرون', 'all'),
    'draw_levels': ('🖼 رسم المستويات', 'pro,vip'),
    'multi_timeframe': ('📚 تعدد الفريمات بالتوصية', 'all'),
    'models_detail': ('🔍 تفاصيل النماذج', 'all'),
    'news_alerts': ('📰 تحذيرات الأخبار', 'all'),
    'market_data': ('📡 بيانات السوق الفعلية', 'all'),
    'no_trade_filter': ('🚫 فلتر عدم التداول', 'all'),
}


class Flags:
    @staticmethod
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS feature_flags (
                key TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, plans TEXT DEFAULT 'all', rollout INTEGER DEFAULT 100)''')
            c.execute('''CREATE TABLE IF NOT EXISTS feature_flag_users (
                key TEXT, user_id INTEGER, state TEXT, PRIMARY KEY (key, user_id))''')
            for k, (_label, plans) in FLAG_DEFS.items():
                c.execute("INSERT OR IGNORE INTO feature_flags (key, enabled, plans, rollout) VALUES (?, 1, ?, 100)", (k, plans))
            c.commit()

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
        """الأدمن دائماً ✅ — ثم استثناء المستخدم — ثم التفعيل العام — ثم الباقات — ثم نسبة الطرح"""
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
# اعتماد النشر بالقناة — ميزة 50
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
        """بتّ ذرّي: الأول يفوز. الاعتماد يتطلب ألا تنتهي مهلته (approval_ttl_min)."""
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
# قوالب الإذاعة + الإذاعة المجدولة — ميزة 55
# ============================================
DEFAULT_BC_TEMPLATES = {
    'renew': ("🔁 تجديد", "⏰ **تذكير بالتجديد**\n\nاشتراكك قد ينتهي قريباً. جدّد الآن عبر /activate لتستمر بالحصول على التحليلات دون انقطاع."),
    'offer': ("🔥 عرض", "🔥 **عرض خاص!**\n\nخصم لفترة محدودة على الاشتراكات. تواصل مع الدعم للاستفادة."),
    'maint': ("🛠 صيانة", "🛠 **إشعار صيانة**\n\nسيتم إجراء صيانة قصيرة للبوت. نعتذر عن أي إزعاج."),
}


def parse_when(text, tzname='UTC', now_utc=None):
    """
    يحوّل نص الوقت إلى UTC (datetime بدون tzinfo) أو None.
    الصيغ: +30m / +2h / +1d  —  HH:MM (اليوم أو غداً إن فات)  —  YYYY-MM-DD HH:MM  (بتوقيت المستخدم)
    """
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
    def init_db():
        with db_conn() as c:
            c.execute('''CREATE TABLE IF NOT EXISTS bc_templates (
                key TEXT PRIMARY KEY, title TEXT, body TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            c.execute('''CREATE TABLE IF NOT EXISTS scheduled_broadcasts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_at TEXT NOT NULL, audience TEXT, text TEXT, photo TEXT,
                buttons TEXT, created_by INTEGER, status TEXT DEFAULT 'pending', result TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
            for k, (t, body) in DEFAULT_BC_TEMPLATES.items():
                c.execute("INSERT OR IGNORE INTO bc_templates (key, title, body) VALUES (?, ?, ?)", (k, t, body))
            c.commit()

    @staticmethod
    def templates():
        with db_conn() as c:
            return c.execute("SELECT key, title, body FROM bc_templates ORDER BY rowid").fetchall()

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
                      "title = COALESCE(NULLIF(excluded.title, ''), title), body = excluded.body, updated_at = CURRENT_TIMESTAMP",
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
        """يرجع الإذاعات المستحقة بعد حجزها ذرّياً (لا تُرسل مرتين)"""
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
# أدوات النص و تيليجرام (HTML آمن)
# ============================================
def md_to_html(text):
    """يحوّل **bold** و `code` إلى HTML بعد تهريب كل شيء (آمن مع أسماء المستخدمين)"""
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
    """يعدّل رسالة الانتظار بالنتيجة (أو يرسل جديدة) ويقسّم الطويل، والأزرار على آخر جزء"""
    chunks = split_text(text)
    for i, ch in enumerate(chunks):
        mk = markup if i == len(chunks) - 1 else None
        if i == 0 and wait_msg is not None:
            if await _safe_edit(wait_msg, ch, reply_markup=mk):
                continue
        await _safe_reply(message, ch, reply_markup=mk)


async def _send(bot, chat_id, text, **kw):
    kw.pop('parse_mode', None)
    try:
        return await bot.send_message(chat_id=chat_id, text=md_to_html(text), parse_mode=ParseMode.HTML, **kw)
    except BadRequest:
        return await bot.send_message(chat_id=chat_id, text=strip_md(text), **kw)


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
# جلسة السوق + تحذيرات الجلسة (ميزة 12)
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
    if 'OTC' in s_up or s_up == 'CHART':   # OTC/تحليل عام: جلسات السوق الحقيقي لا تنطبق
        return []
    now = now or datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour + now.minute / 60
    ar = lang != 'en'
    out = []
    if wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 22):
        out.append("🕳 السوق الحقيقي مغلق (عطلة الأسبوع) — بيانات OTC قد تكون غير موثوقة." if ar else
                   "🕳 The real market is closed (weekend) — OTC data may be unreliable.")
        return out
    jpy_like = any(x in symbol.upper() for x in ('JPY', 'AUD', 'NZD', 'NIKKEI'))
    if (h >= 22 or h < 6) and not jpy_like:
        out.append("😴 جلسة هادئة (سيولة منخفضة وحركة عشوائية) — خفّض الثقة أو انتظر." if ar else
                   "😴 Quiet session (thin liquidity, choppy) — lower confidence or wait.")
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
# الأخبار الاقتصادية (ميزة 11) — ForexFactory (مجاني)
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
    """أخبار عالية التأثير للعملات المرتبطة: من 15 دقيقة مضت حتى window_min قادمة"""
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


# ============================================
# سحب الشارت (TradingView عبر خدمة لقطات)
# ============================================
def resolve_tradingview_symbol(symbol):
    tv = TRADINGVIEW_SYMBOLS.get(symbol)
    if tv:
        return tv
    base = re.sub(r'\(.*?\)', '', symbol).replace('/', '').replace(' ', '').upper()
    return f"FX:{base}" if base else "FX:EURUSD"


def download_chart(symbol, candle="M1"):
    key = os.environ.get('SCREENSHOT_API_KEY')
    if not key:
        log.warning("SCREENSHOT_API_KEY غير مضبوط")
        return None
    try:
        tv = resolve_tradingview_symbol(symbol)
        chart_url = f"https://www.tradingview.com/chart/?symbol={tv}&interval={TV_INTERVALS.get(candle, '1')}&theme=dark"
        r = requests.get("https://api.screenshotmachine.com/", timeout=45, params={
            'key': key, 'url': chart_url, 'dimension': '1280x800', 'device': 'desktop',
            'delay': '3000', 'format': 'png', 'cacheLimit': '0'})
        if r.status_code == 200 and len(r.content) > 5000:
            safe = re.sub(r'[^\w]', '_', symbol)
            p = os.path.join(IMAGE_CACHE_DIR, f"chart_{safe}_{candle}_{int(time.time() * 1000)}.png")
            with open(p, 'wb') as f:
                f.write(r.content)
            return p
    except Exception as e:
        log.warning("download_chart: %s", e)
    return None


def mtf_frames(candle, trade_time, n):
    """الفريم الأساسي + (n-1) فريمات أعلى حسب نوع الصفقة"""
    if n <= 1 or candle not in FRAME_RANK:
        return [candle]
    try:
        idx = TRADE_TIMES.index(trade_time)
    except ValueError:
        idx = 0
    r = FRAME_RANK[candle]
    pool = [f for f in MTF_SETS[idx] if FRAME_RANK[f] > r]
    if len(pool) < n - 1:
        extra = [f for f in CANDLE_SPEEDS if FRAME_RANK[f] > r and f not in pool]
        pool += extra[: n - 1 - len(pool)]
    return [candle] + sorted(pool, key=lambda f: FRAME_RANK[f])[: n - 1]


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
               type='نوع الصفقة', session='الجلسة', agree='اتفاق النماذج', models='النماذج', channel='القناة',
               disclaimer='⚠️ إدارة رأس المال واجبة — ليست نصيحة مالية.', caution='🛡️ وضع الحذر', rr='نسبة R:R',
               bad_levels='⚠️ المستويات المقترحة غير منطقية (الوقف/الأهداف) — لا تدخل قبل التحقق يدوياً.',
               tie='⚠️ تضارب بين النماذج — القرار النهائي: انتظار.', generic='من الصورة',
               counted_no='ℹ️ لم يُحتسب من رصيدك: لا توجد إشارة واضحة.'),
    'en': dict(title_a='Obeida Chart Analysis V' + VERSION, title_r='Obeida Signal V' + VERSION, asset='Asset', frame='Timeframe',
               type='Trade type', session='Session', agree='Model agreement', models='Models', channel='Channel',
               disclaimer='⚠️ Manage your capital — not financial advice.', caution='🛡️ Cautious mode', rr='R:R',
               bad_levels='⚠️ Suggested levels look illogical (SL/targets) — verify manually before entering.',
               tie='⚠️ Models disagree — final decision: wait.', generic='from image',
               counted_no='ℹ️ Not counted against your quota: no clear signal.'),
}
DEC_LABEL = {'buy': ('شراء 🟢', 'Buy 🟢'), 'sell': ('بيع 🔴', 'Sell 🔴'), 'wait': ('انتظار 🟡', 'Wait 🟡')}
WHAT_LABEL = {'analysis': ('تحليل', 'analyses'), 'rec': ('توصية', 'signals')}


def lab_re(key):
    return '|'.join(re.escape(x) for x in {L['ar'][key], L['en'][key]})


def _example(kind, lang):
    """مثال تنسيق (أرقامه وهمية) — يُثبّت أسلوب الرد: قصير، رقمي، حاسم"""
    l = L[lang]
    ar = lang == 'ar'
    tp = [("سيولة قريبة", "مقاومة رئيسية", "سيولة خارجية"), ("near liquidity", "main resistance", "external liquidity")][0 if ar else 1]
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
    seen = ''
    if kind == 'analysis' and symbol == 'CHART':
        seen = f"\n- أضف بعد سطر «{l['protocol']}» سطراً **{l['asset_seen']}:** باسم الأصل والفريم كما يظهران في الصورة."
    what = ("توصية تنفيذية مختصرة جاهزة للدخول" if kind == 'rec' else "تحليل فني منظم للشارت")
    market_line = market_prompt_line(market)
    return f"""أنت محلل أسواق محترف (SMC / Wyckoff / Price Action). المطلوب: {what}.

📋 **بيانات الجلسة:** الأصل: {symbol} | الفريم/الفريمات: {', '.join(frames)} | نوع الصفقة: {dur}
الجلسة: {session['session']} ({session['utc_time']}) — التقلب: {session['volatility']} | منطقة المستخدم: {tz}{market_line}{multi}{caution}{lang_rule}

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
    """ينظّف رد النموذج: يزيل الأقواس الزائدة حول القيم ويقصّ الأسطر الطويلة جداً"""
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
    return requests.post(API_URL, json=body, timeout=timeout,
                         headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"})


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
            log.warning("MODEL NETWORK ERROR: %s", detail)
        if attempt < retries - 1:
            await asyncio.sleep(2)
    return {'ok': False, 'error_kind': kind, 'error': detail, 'status': status}


async def _call_model(model, prompt, images_b64, max_tokens=4000):
    content = [{"type": "text", "text": prompt}] + [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images_b64]
    body = {"model": model, "messages": [{"role": "user", "content": content}], "max_tokens": max_tokens,
            "temperature": 0.1, "top_p": 0.9}
    t0 = time.time()
    res = await _chat_call(body, timeout=120)
    res['model'] = model
    res['latency_ms'] = int((time.time() - t0) * 1000)
    return res


_provider_alerts = {}
_error_times = []


async def _alert_admin_provider(context, kind, detail):
    """إشعار الأدمن بأخطاء المزود (مرة كل 15 دقيقة لكل نوع)"""
    if kind in ('rate', 'network', 'empty', 'server', 'bad', 'unknown'):
        return
    if time.time() - _provider_alerts.get(kind, 0) < 900:
        return
    _provider_alerts[kind] = time.time()
    await notify_admins(context.bot, f"🚨 **خطأ مزود الذكاء الاصطناعي**\nالنوع: `{kind}`\n{detail}", perm='system')


# ============================================
# التحليل: parse / consensus / R:R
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
    """[(1, 1.5), (2, 2.3)] — نسبة العائد للمخاطرة لكل هدف"""
    if entry is None or sl is None or entry == sl:
        return []
    risk = abs(entry - sl)
    return [(i, abs(tp - entry) / risk) for i, tp in enumerate(tps, 1) if tp is not None]


def compute_consensus(results):
    """results: [{'ok','decision','confidence'}] ⇒ اتفاق النماذج وتحديد الرد الأساسي"""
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
    shown = (seen or h['generic']) if symbol == 'CHART' else symbol
    icon = '📊' if kind == 'analysis' else '📈'
    lines = [f"{emoji} {icon} **{h['title_a'] if kind == 'analysis' else h['title_r']}** {emoji}", "━━━━━━━━━━━━━━━━━━",
             f"💎 **{h['asset']}:** {shown}", f"⏱️ **{h['frame']}:** {', '.join(frames)}",
             f"🎯 **{h['type']}:** {dur}", f"🌍 **{h['session']}:** {session['session']} — {session['volatility']}",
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
    t = raw.strip()
    t = re.sub(r'^```[a-zA-Z]*\n?|\n?```$', '', t).strip()
    return t


# ============================================
# رسم المستويات على الشارت (ميزة 8)
# ============================================
def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_levels(src_path, levels, calib, out_path):
    """
    levels: {'ENTRY':p,'SL':p,'TP1':p,...}.  calib: {'p1','y1','p2','y2'} (y كنسبة 0..1 من الأعلى) أو None.
    مع معايرة صالحة ⇒ خطوط على المواضع التقريبية؛ بدونها ⇒ لوحة مستويات جانبية (لا نخمّن مواضع).
    يرجع 'precise' أو 'panel'.
    """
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
# حاسبة الحجم (ميزة 9)
# ============================================
def position_size(capital, risk_pct, entry, sl):
    dist = abs(entry - sl)
    if capital <= 0 or risk_pct <= 0 or dist == 0:
        return None
    amt = capital * risk_pct / 100
    units = amt / dist
    return {'amount': amt, 'distance': dist, 'units': units, 'lots': units / 100000}


# ============================================
# النسخ الاحتياطي (مشفّر) + الصحة + ترحيل PostgreSQL
# ============================================
def backup_databases():
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    try:
        for db in (DB_NAME, SUB_DB):
            if not os.path.exists(db):
                continue
            dst = os.path.join(BACKUP_DIR, f"{os.path.basename(db)}_{ts}.bak")
            src, out = sqlite3.connect(db), sqlite3.connect(dst)
            try:
                src.backup(out)
            finally:
                out.close()
                src.close()
            prefix = f"{os.path.basename(db)}_"
            files = sorted([f for f in os.listdir(BACKUP_DIR) if f.startswith(prefix)], reverse=True)
            for old in files[7:]:
                safe_remove(os.path.join(BACKUP_DIR, old))
        return True
    except Exception as e:
        log.error("backup: %s", e)
        return False


def make_backup_zip():
    import tempfile
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for db in (DB_NAME, SUB_DB):
            if not os.path.exists(db):
                continue
            tmp_path = os.path.join(tmp, os.path.basename(db))
            src, out = sqlite3.connect(db), sqlite3.connect(tmp_path)
            try:
                src.backup(out)
            finally:
                out.close()
                src.close()
            z.write(tmp_path, os.path.basename(db))
    return buf.getvalue()


def _derive_key(passphrase, salt):
    return base64.urlsafe_b64encode(hashlib.pbkdf2_hmac('sha256', passphrase.encode(), salt, 200_000))


def encrypt_bytes(data, passphrase=None):
    """AES عبر Fernet بمفتاح PBKDF2. يرجع None إن لم تُضبط BACKUP_PASSPHRASE أو لم تُثبَّت cryptography."""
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
    lines = [f"🤖 الإصدار: V{VERSION}", f"⏱ التشغيل: {str(timedelta(seconds=int(time.time() - START_TIME)))}",
             f"🐍 Python {sys.version.split()[0]}"]
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        lines.append(f"🧠 الذاكرة (ذروة): {rss / 1024:.0f} MB" if sys.platform != 'darwin' else f"🧠 الذاكرة: {rss / 1048576:.0f} MB")
    except Exception:
        pass
    for db in (DB_NAME, SUB_DB):
        try:
            size = os.path.getsize(db) / 1024
            with db_conn(db) as c:
                ok = c.execute("PRAGMA quick_check").fetchone()[0]
            lines.append(f"🗄 {os.path.basename(db)}: {size:.0f} KB — {'✅' if ok == 'ok' else '❌ ' + str(ok)}")
        except Exception as e:
            lines.append(f"🗄 {os.path.basename(db)}: ❌ {e}")
    try:
        files = os.listdir(IMAGE_CACHE_DIR)
        lines.append(f"🖼 ملفات الكاش: {len(files)}")
        lines.append(f"💾 النسخ المحفوظة: {len([f for f in os.listdir(BACKUP_DIR) if f.endswith('.bak')])}")
    except Exception:
        pass
    now = time.time()
    lines.append(f"⚠️ أخطاء آخر ساعة: {len([t for t in _error_times if now - t < 3600])}")
    lines.append(f"🔐 تشفير النسخ: {'✅' if os.environ.get('BACKUP_PASSPHRASE') else '❌ (BACKUP_PASSPHRASE)'}")
    lines.append(f"📸 خدمة اللقطات: {'✅' if os.environ.get('SCREENSHOT_API_KEY') else '❌ (SCREENSHOT_API_KEY)'}")
    return lines


async def system_health():
    lines = system_health_sync()
    for model in list(dict.fromkeys(ANALYSIS_MODELS + [MODEL_CHAT])):
        t0 = time.time()
        res = await _chat_call({"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5}, timeout=25, retries=1)
        ms = int((time.time() - t0) * 1000)
        lines.append(f"🧪 {model}: {'✅ ' + str(ms) + 'ms' if res['ok'] else '❌ ' + res.get('error_kind', '?') + ' ' + str(res.get('error', ''))[:60]}")
    return "\n".join(lines)


def migrate_to_postgres(dsn):
    """ينسخ كل جداول SQLite إلى PostgreSQL (جداول قاعدة الاشتراكات بالبادئة sub_). التشغيل يبقى على SQLite."""
    import psycopg2
    conn = psycopg2.connect(dsn)
    report = []
    try:
        cur = conn.cursor()
        for db, prefix in ((DB_NAME, ''), (SUB_DB, 'sub_')):
            if not os.path.exists(db):
                continue
            with db_conn(db) as s:
                tables = [r[0] for r in s.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                for t in tables:
                    info = s.execute(f"PRAGMA table_info({t})").fetchall()
                    cols = []
                    pks = [i[1] for i in info if i[5]]
                    for _, name, typ, _nn, _d, pk in info:
                        pt = 'BIGINT' if 'INT' in (typ or '').upper() else 'DOUBLE PRECISION' if (typ or '').upper() in ('REAL', 'FLOAT') else 'TEXT'
                        cols.append(f'"{name}" {pt}')
                    pk_sql = f', PRIMARY KEY ({", ".join(chr(34) + p + chr(34) for p in pks)})' if pks else ''
                    pt_name = f'"{prefix}{t}"'
                    cur.execute(f'CREATE TABLE IF NOT EXISTS {pt_name} ({", ".join(cols)}{pk_sql})')
                    rows = s.execute(f"SELECT * FROM {t}").fetchall()
                    if rows:
                        ph = ", ".join(["%s"] * len(info))
                        for row in rows:
                            cur.execute(f'INSERT INTO {pt_name} VALUES ({ph}) ON CONFLICT DO NOTHING', row)
                    report.append(f"{prefix}{t}: {len(rows)}")
        conn.commit()
    finally:
        conn.close()
    return report


# ============================================
# بيانات السوق الفعلية (ميزة 3): Yahoo (بدون مفتاح) أو Twelve Data (TWELVEDATA_KEY)
# ============================================
ASSET_MAP = {  # اسم الأصل: (Yahoo, TwelveData) — يمكن تعديله عبر MARKET_SYMBOL_OVERRIDES (JSON)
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
# frame: (yahoo interval, yahoo range, aggregate)   /   (twelve interval, aggregate)
YAHOO_INTERVAL = {'S5': ('1m', '1d', 1), 'S10': ('1m', '1d', 1), 'S15': ('1m', '1d', 1), 'S30': ('1m', '1d', 1),
                  'M1': ('1m', '1d', 1), 'M2': ('2m', '1d', 1), 'M3': ('1m', '1d', 3), 'M5': ('5m', '5d', 1),
                  'M10': ('5m', '5d', 2), 'M15': ('15m', '5d', 1), 'M30': ('30m', '5d', 1), 'H1': ('60m', '1mo', 1),
                  'H4': ('60m', '1mo', 4), 'D1': ('1d', '6mo', 1), 'W1': ('1wk', '2y', 1)}
TWELVE_INTERVAL = {'S5': ('1min', 1), 'S10': ('1min', 1), 'S15': ('1min', 1), 'S30': ('1min', 1), 'M1': ('1min', 1),
                   'M2': ('1min', 2), 'M3': ('1min', 3), 'M5': ('5min', 1), 'M10': ('5min', 2), 'M15': ('15min', 1),
                   'M30': ('30min', 1), 'H1': ('1h', 1), 'H4': ('4h', 1), 'D1': ('1day', 1), 'W1': ('1week', 1)}


def resolve_market_symbol(symbol):
    """{'yahoo':..,'twelve':..} أو None (CHART/غير معروف)"""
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
    r = requests.get("https://api.twelvedata.com/time_series", params={'symbol': tsym, 'interval': itv, 'outputsize': 500 if agg == 1 else 500, 'apikey': key}, timeout=8)
    return aggregate_candles(parse_twelve(r.json()), agg) if r.status_code == 200 else None


def fetch_candles(symbol, frame='M1', limit=150):
    """شموع حقيقية مرتبة من الأقدم للأحدث، أو None. مخزّنة 20 ثانية."""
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
    out = []
    for i in range(1, len(c)):
        pc = c[i - 1]['c']
        out.append(max(c[i]['h'] - c[i]['l'], abs(c[i]['h'] - pc), abs(c[i]['l'] - pc)))
    return out


def atr(candles, n=14):
    tr_ = _tr_list(candles)
    return sum(tr_[-n:]) / len(tr_[-n:]) if tr_ else None


def market_context(candles):
    """حقائق محسوبة بالكود من البيانات الحقيقية (لا يخمّنها النموذج)"""
    if not candles or len(candles) < 20:
        return None
    last = candles[-1]['c']
    a = atr(candles, 14)
    tr_ = _tr_list(candles)
    long_atr = sum(tr_[-60:]) / len(tr_[-60:]) if tr_ else None
    return {'last': last, 'atr': a, 'atr_pct': (a / last * 100) if a and last else None,
            'atr_ratio': (a / long_atr) if a and long_atr else None,
            'hi': max(x['h'] for x in candles[-50:]), 'lo': min(x['l'] for x in candles[-50:]), 'asof': candles[-1]['t']}


def price_check(read_price, ctx):
    """يقارن السعر المقروء من الصورة بآخر سعر فعلي. ok=False ⇒ أصل/مقياس مختلف أو صورة قديمة."""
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
# فلتر «لا تتداول» (ميزة 16)
# ============================================
NT_TEXT = {'news': ('خبر عالي التأثير قريب', 'High-impact news nearby'),
           'dead': ('سوق ميت: التقلب أقل بكثير من المعتاد', 'Dead market: volatility far below normal'),
           'mismatch': ('السعر في الصورة لا يطابق السوق الفعلي', 'Chart price does not match the live market'),
           'tie': ('تضارب بين النماذج', 'Models disagree'),
           'closed': ('السوق مغلق', 'Market closed'),
           'quiet': ('سيولة ضعيفة (جلسة هادئة)', 'Thin liquidity (quiet session)')}
NT_HARD = {'news', 'dead', 'mismatch', 'tie', 'closed'}


def market_state(symbol, now=None):
    """open / quiet / closed — لأصول السوق الحقيقي فقط (OTC والتحليل العام ⇒ open)"""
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
    if st == 'closed':
        out.append('closed')
    elif st == 'quiet':
        out.append('quiet')
    return out


def nt_lines(reasons, lang):
    i = 1 if lang == 'en' else 0
    return [("⛔ " if r in NT_HARD else "⚠️ ") + NT_TEXT[r][i] for r in reasons]


# ============================================
# تقييم آلي للإشارة (يغذّي تقرير القناة) — TP1 مقابل الوقف من الشموع الفعلية
# ============================================
def evaluate_trade(decision, entry, sl, tps, candles, since_ts, now_ts=None, max_hours=24):
    """'win' | 'loss' | 'expired' | None(ما زالت مفتوحة). عند ملامسة الوقف والهدف بنفس الشمعة ⇒ loss (تحفّظ)."""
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
# أداء النماذج والبروميتات (ميزة 45) + السلاسل الزمنية للوحة (44)
# ============================================
def _bucket(d, key, win):
    b = d.setdefault(key, [0, 0])
    b[0] += 1
    b[1] += 1 if win else 0


def model_performance(limit=3000):
    """
    نسب النجاح حسب النموذج/الأصل/الفريم/الجلسة/الوضع/النوع/إصدار البروميت.
    الإشارة تُنسب للنموذج الذي صوّت لنفس القرار النهائي. النتيجة = التقييم الآلي إن وُجد وإلا ضغطة المستخدم.
    """
    with db_conn() as c:
        rows = c.execute('''SELECT symbol, candle, kind, decision, models_json, COALESCE(auto_result, result), prompt_ver, session_key, mode
                            FROM signals WHERE COALESCE(auto_result, result) IN ('win','loss') ORDER BY id DESC LIMIT ?''', (limit,)).fetchall()
        lat_rows = c.execute("SELECT models_json FROM signals WHERE models_json IS NOT NULL ORDER BY id DESC LIMIT 500").fetchall()
    dims = {k: {} for k in ('model', 'model×asset', 'asset', 'frame', 'session', 'mode', 'kind', 'prompt')}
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
                _bucket(dims['model×asset'], f"{m['model']} | {symbol}", win)
        for dim, key in (('asset', symbol), ('frame', frame), ('session', sk or '—'), ('mode', mode or '—'), ('kind', kind or '—'), ('prompt', pv or '—')):
            _bucket(dims[dim], key, win)
    lat = {}
    for (mj,) in lat_rows:
        try:
            for m in json.loads(mj or '[]'):
                if m.get('latency_ms'):
                    lat.setdefault(m['model'], []).append(m['latency_ms'])
        except ValueError:
            pass
    out = {dim: sorted([(k, n, w, n - w, f"{w / n * 100:.0f}%") for k, (n, w) in d.items()], key=lambda x: -x[1]) for dim, d in dims.items()}
    out['latency'] = {m: int(sum(v) / len(v)) for m, v in lat.items()}
    out['total'] = len(rows)
    return out


def perf_text(top=5):
    p = model_performance()
    if not p['total']:
        return "🧠 لا توجد إشارات محسومة النتيجة بعد (تحتاج تقييماً آلياً أو ضغطات «ربحت/خسرت»)."
    names = {'model': '🤖 النماذج', 'asset': '💎 الأصول', 'frame': '⏱ الفريمات', 'session': '🌍 الجلسات', 'mode': '🛡 الوضع', 'kind': '📊 النوع', 'prompt': '🧪 البروميت'}
    text = f"🧠 **أداء النماذج والبروميتات** (على {p['total']} إشارة محسومة)\n━━━━━━━━━━━━━━━━━━\n"
    for dim, title in names.items():
        rows = p[dim][:top]
        if rows:
            text += f"\n**{title}**\n" + "\n".join(f"• {k}: {w}✅/{l}❌ ({wr}) n={n}" for k, n, w, l, wr in rows) + "\n"
    if p['latency']:
        text += "\n⏱ **متوسط الاستجابة:** " + " | ".join(f"{m}: {ms}ms" for m, ms in p['latency'].items())
    return text + "\n\nℹ️ عيّنات صغيرة (n<30) لا تُعتمد إحصائياً."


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
        for d, t, n in c.execute("SELECT date(used_at), subscription_type, COUNT(*) FROM activation_codes WHERE used_by IS NOT NULL AND used_at >= date('now', ?) GROUP BY 1, 2", (since,)):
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
    """series: [(name, values, color)]"""
    n = max(len(labels), 2)
    mx = max([v for _, vals, _c in series for v in vals] + [1])
    parts = [f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" stroke="#444"/>']
    for k, (name, vals, color) in enumerate(series):
        pts = " ".join(f"{30 + i * (w - 40) / (n - 1):.1f},{h - 20 - v / mx * (h - 40):.1f}" for i, v in enumerate(vals))
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{pts}"/>')
        parts.append(f'<text x="{40 + k * 110}" y="12" fill="{color}">● {html.escape(name)}</text>')
    parts.append(f'<text x="30" y="{h - 6}" fill="#aaa">{html.escape(str(labels[0]))[5:]}</text><text x="{w - 10}" y="{h - 6}" fill="#aaa" text-anchor="end">{html.escape(str(labels[-1]))[5:]}</text>')
    return _svg_wrap(w, h, "".join(parts))


# ============================================
# النشر بالقناة: اعتماد/مباشر + تقرير النتائج اليومي (ميزتا 50 و51)
# ============================================
def channel_eligible(p, agree, total):
    return bool(SystemSettings.get('channel_auto_post', 1) == 1 and p.get('decision') in ('buy', 'sell') and p.get('levels_valid')
                and (p.get('confidence') or 0) >= SystemSettings.get('channel_min_confidence', 85) and total > 0 and agree == total)


async def post_to_channel(bot, sid, text):
    channel = ChannelSettings.get('main')
    if not channel:
        return False
    for ch in split_text(text):
        await _send(bot, channel, ch)
    SignalStore.mark_posted(sid)
    return True


async def publish_or_queue(context, sid, text, p, agree, total, symbol):
    if not channel_eligible(p, agree, total):
        return 'skipped'
    if SystemSettings.get('channel_approval', 1) == 1:
        pid = PendingPosts.create(sid, text)
        dl = DEC_LABEL[p['decision']][0]
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"), InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}")]])
        prev = (f"📝 **توصية بانتظار الاعتماد** #{pid}\n💎 {symbol} — {dl} | ثقة {p['confidence']}%\n"
                f"📍 {fmt_price(p['entry'])} | 🛑 {fmt_price(p['sl'])} | 🎯 {fmt_price(p['tp1'])}/{fmt_price(p['tp2'])}/{fmt_price(p['tp3'])}\n"
                f"⏳ تنتهي صلاحيتها بعد {SystemSettings.get('approval_ttl_min', 15)} دقيقة.")
        await notify_admins(context.bot, prev, perm='approve', reply_markup=kb)
        return 'queued'
    try:
        await post_to_channel(context.bot, sid, text)
        return 'posted'
    except Exception as e:
        log.warning("channel post: %s", e)
        return 'failed'


def build_channel_report(hours=24):
    since = (datetime.now() - timedelta(hours=hours)).isoformat()
    with db_conn() as c:
        rows = c.execute('''SELECT symbol, decision, COALESCE(auto_result, result) FROM signals
                            WHERE posted = 1 AND posted_at >= ? ORDER BY id''', (since,)).fetchall()
    if not rows:
        return None
    w = sum(1 for r in rows if r[2] == 'win')
    l = sum(1 for r in rows if r[2] == 'loss')
    o = sum(1 for r in rows if r[2] not in ('win', 'loss', 'expired'))
    ex = sum(1 for r in rows if r[2] == 'expired')
    wr = f"{w / (w + l) * 100:.0f}%" if (w + l) else "—"
    icon = {'win': '✅', 'loss': '❌', 'expired': '⌛', None: '⏳', 'draw': '➖'}
    lines = "\n".join(f"{icon.get(r[2], '⏳')} {r[0]} — {DEC_LABEL.get(r[1], DEC_LABEL['wait'])[0]}" for r in rows[:15])
    return (f"📊 **تقرير نتائج آخر {hours} ساعة — Obeida Trading**\n━━━━━━━━━━━━━━━━━━\n"
            f"✅ رابحة: {w} | ❌ خاسرة: {l} | ⏳ مفتوحة: {o} | ⌛ لم تُفعَّل: {ex}\n🎯 نسبة النجاح: **{wr}**\n━━━━━━━━━━━━━━━━━━\n{lines}\n\n"
            f"ℹ️ التقييم آلي: ملامسة TP1 قبل الوقف في بيانات السوق الفعلية (قد يختلف عن أسعار OTC). نعرض النتائج كاملة بما فيها الخاسرة.\n"
            f"⚠️ ليست نصيحة مالية.")


async def run_scheduled_broadcasts(bot):
    for bid, aud, text, photo, buttons, by in Broadcasts.claim_due():
        bc = {'aud': aud, 'text': text, 'photo': photo, 'buttons': [tuple(b) for b in json.loads(buttons or '[]')]}
        try:
            await _bc_run(bot, by, bc)
            Broadcasts.finish(bid, 'sent')
        except Exception as e:
            Broadcasts.finish(bid, f"error: {e}")


async def evaluate_pending_signals():
    """يقيّم الإشارات المنشورة غير المحسومة من الشموع الفعلية"""
    loop = asyncio.get_running_loop()
    done = 0
    for row in SignalStore.pending_eval():
        sid, symbol, decision, entry, sl, tp1, tp2, tp3, created = row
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
            user_id INTEGER PRIMARY KEY, username TEXT, candle TEXT DEFAULT 'M1',
            trade_time TEXT DEFAULT 'قصير (1m-15m)', chat_context TEXT DEFAULT '',
            last_analysis_context TEXT DEFAULT '', last_analysis_time DATETIME DEFAULT NULL,
            subscription_start DATETIME DEFAULT NULL, subscription_end DATETIME DEFAULT NULL,
            is_admin INTEGER DEFAULT 0, country_timezone TEXT DEFAULT 'Asia/Gaza')''')
        c.execute('''CREATE TABLE IF NOT EXISTS data_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, user_id INTEGER, details TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)''')
        c.commit()
    ensure_column(DB_NAME, 'users', 'lang', "TEXT DEFAULT 'ar'")
    ensure_column(DB_NAME, 'users', 'analysis_mode', "TEXT DEFAULT 'normal'")
    ensure_column(DB_NAME, 'users', 'trial_used', "INTEGER DEFAULT 0")
    ensure_main_user(ADMIN_ID)
    with db_conn(SUB_DB) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.commit()
    SystemSettings.init_db()
    ChannelSettings.init_db()
    ActivationCodes.init_db()
    Promo.init_db()
    ReferralSystem.init_db()
    SupportSystem.init_db()
    SubscriptionSystem.init_db()
    Admins.init_db()
    Usage.init_db()
    SignalStore.init_db()
    Flags.init_db()
    PendingPosts.init_db()
    Broadcasts.init_db()
    log.info("✅ All DBs initialized")


# ============================================
# لوحات المفاتيح
# ============================================
def kb_main(uid, lang):
    k = lambda x: kl(x, lang)
    rows = [[k('analyze'), k('recommend')], [k('chat'), k('calc')], [k('settings'), k('account')],
            [k('redeem'), k('top')], [k('history'), k('referral')], [k('support'), k('channel')]]
    if Admins.is_admin(uid):
        rows.append([k('admin')])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def kb_locked(uid, lang):
    k = lambda x: kl(x, lang)
    rows = []
    if trial_left(uid) > 0:
        rows.append([k('analyze'), k('recommend')])
    if (SystemSettings.get('limit_free_chat', 0) or 0) > 0:
        rows.append([k('chat'), k('calc')])
    rows += [[k('activate'), k('account')], [k('redeem'), k('top')], [k('settings'), k('referral')], [k('support'), k('channel')]]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def kb_for(uid, lang):
    return kb_main(uid, lang) if is_subscribed(uid) else kb_locked(uid, lang)


def kb_simple(lang, *keys):
    rows = [[kl(k, lang)] for k in keys]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def admin_main_keyboard():
    return ReplyKeyboardMarkup([
        ["📊 الإحصائيات", "👥 المستخدمين"], ["🎫 أكواد التفعيل", "⚙️ إعدادات النظام"],
        ["📢 القنوات", "📨 إذاعة"], ["🆘 التذاكر", "📜 سجل العمليات"],
        ["🛠 النظام", K['home'][0]]], resize_keyboard=True)


def grid(items, n):
    return [items[i:i + n] for i in range(0, len(items), n)]


# ============================================
# التحليل الرئيسي
# ============================================
SIGBTN = {'ar': {'win': '✅ ربحت', 'loss': '❌ خسرت', 'draw': '➖ تعادل', 'models': '🔍 تفاصيل النماذج',
                 'draw_lv': '🖼 رسم المستويات', 'redo': '🔄 إعادة التحليل', 'calc': '🧮 حاسبة الحجم'},
          'en': {'win': '✅ Win', 'loss': '❌ Loss', 'draw': '➖ Draw', 'models': '🔍 Model details',
                 'draw_lv': '🖼 Draw levels', 'redo': '🔄 Re-analyze', 'calc': '🧮 Position calc'}}
ANALYSIS_FEATURE = 'chart_analysis'


def signal_kb(sid, lang, plan, p, uid=None):
    b = SIGBTN[lang]
    rows = [[InlineKeyboardButton(b['win'], callback_data=f"res_{sid}_win"),
             InlineKeyboardButton(b['loss'], callback_data=f"res_{sid}_loss"),
             InlineKeyboardButton(b['draw'], callback_data=f"res_{sid}_draw")]]
    on = (lambda key: Flags.is_on(key, uid, plan)) if uid is not None else (lambda key: True)
    second = []
    if on('models_detail'):
        second.append(InlineKeyboardButton(b['models'], callback_data=f"models_{sid}"))
    if on('draw_levels') and p.get('levels_valid') and p.get('decision') in ('buy', 'sell'):
        second.append(InlineKeyboardButton(b['draw_lv'], callback_data=f"draw_{sid}"))
    if second:
        rows.append(second)
    last = [InlineKeyboardButton(b['redo'], callback_data=f"redo_{sid}")]
    if on('calc'):
        last.append(InlineKeyboardButton(b['calc'], callback_data=f"calc_{sid}"))
    rows.append(last)
    return InlineKeyboardMarkup(rows)


async def run_analysis(update, context, image_paths, symbol, frames, trade_time, wait_msg=None, kind='analysis'):
    """kind='analysis': تحليل شارت مفصّل من صورة المستخدم | kind='rec': توصية مختصرة من شارت مسحوب تلقائياً"""
    uid = update.effective_user.id
    message = update.effective_message
    lang = get_lang(uid)
    i = 1 if lang == 'en' else 0
    ok, reason, info = analysis_access(uid, kind)
    if wait_msg is None:
        wait_msg = await _safe_reply(message, tr('analyzing' if kind == 'analysis' else 'analyzing_rec', lang))
    if not ok:
        await _deliver(message, wait_msg, tr(reason, lang, limit=info.get('limit'), plan=plan_name(info.get('plan'), lang), what=WHAT_LABEL[kind][i]))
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
            news = await loop.run_in_executor(None, upcoming_high_impact, symbol, SystemSettings.get('news_warning_minutes', 45))
        ctx = None
        if f_mkt and symbol != 'CHART':
            ctx = market_context(await loop.run_in_executor(None, fetch_candles, symbol, frames[0]))

        prompt = build_prompt(symbol, frames, trade_time, session, lang, mode, len(b64s), tz, kind, market=ctx)
        results = await asyncio.gather(*[_call_model(m, prompt, b64s) for m in ANALYSIS_MODELS])

        recs = []
        for r in results:
            rec = {'model': r['model'], 'ok': bool(r.get('ok')), 'kind': r.get('error_kind'), 'error': r.get('error'),
                   'latency_ms': r.get('latency_ms')}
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
            log.error("analysis failed kind=%s %s", ekind, detail)
            await _deliver(message, wait_msg, tr('err_' + ekind if ('err_' + ekind) in M else 'err_unknown', lang))
            await _alert_admin_provider(context, ekind, detail)
            return None

        primary = recs[cons['primary']]
        p = {k: primary.get(k) for k in ('decision', 'decision_raw', 'confidence', 'entry', 'sl', 'tp1', 'tp2', 'tp3', 'levels_valid')}
        decision = 'wait' if cons['tie'] else p['decision']
        if mode == 'caution' and decision in ('buy', 'sell') and (p['confidence'] or 0) < 75:
            decision = 'wait'

        # --- مقارنة مع السوق الفعلي (ميزة 3) ---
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

        # --- فلتر «لا تتداول» (ميزة 16) ---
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
        dl = DEC_LABEL[decision][i]
        agree_txt = f"{cons['agree']}/{cons['total']}"
        parts = [build_header(lang, decision, symbol, frames, trade_time, session, tz, mode, kind, seen),
                 f"🤝 **{h['agree']}:** {agree_txt} — {dl}"]
        if cons['tie']:
            parts.append(h['tie'])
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
        footer = ["━━━━━━━━━━━━━━━━━━", f"🤖 **{h['models']}:** `{', '.join(r['model'] for r in recs if r['ok'])}`",
                  f"📢 **{h['channel']}:** `{ChannelSettings.get('main')}`", h['disclaimer']]
        text_core = "\n".join(parts)

        # لا يُحتسب من الرصيد/التجربة إلا الإشارات الواضحة (شراء/بيع)
        counted = decision in ('buy', 'sell')
        notes = []
        if counted:
            if info.get('trial'):
                consume_trial(uid)
                left = trial_left(uid)
                notes.append(tr('trial_line' if left > 0 else 'trial_over', lang, n=left))
        else:
            notes.append(h['counted_no'])
        final = text_core + "\n" + "\n".join(footer) + ("\n" + "\n".join(notes) if notes else '')

        slim = [{k: v for k, v in r.items() if k != 'raw'} for r in recs]
        sid = SignalStore.add(uid, symbol if symbol != 'CHART' else (seen or 'CHART'), frames, trade_time, p, agree_txt, slim, text_core, plan, lang, kind)
        SignalStore.tag(sid, prompt_ver=f"{PROMPT_VERSION}-{kind}", session_key=session.get('key'), mode=mode)
        for idx, cpath in enumerate(compressed):
            try:
                shutil.copy2(cpath, keep_path(sid, idx))
            except Exception:
                pass
        await _deliver(message, wait_msg, final, signal_kb(sid, lang, plan, p, uid))

        if counted:
            Usage.inc(uid, 'analysis' if kind == 'analysis' else 'rec')
            SubscriptionSystem.increment_usage(uid, ANALYSIS_FEATURE if kind == 'analysis' else 'recommendation')
            ReferralSystem.add_points(uid, SystemSettings.get('analysis_points', 1), kind)

        # القناة: التوصيات فقط — باعتماد الأدمن أو تلقائياً بشروط (ميزة 50)
        if kind == 'rec' and decision in ('buy', 'sell'):
            await publish_or_queue(context, sid, text_core + "\n" + "\n".join(footer), p, cons['agree'], cons['total'], symbol)
        return final
    except Exception as e:
        log.error("analysis exception: %s", e)
        traceback.print_exc()
        _error_times.append(time.time())
        await _deliver(message, wait_msg, tr('err_unknown', lang))
        return None
    finally:
        for c in compressed:
            if c not in image_paths:
                safe_remove(c)


# ============================================
# Handlers: /start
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

    # الإحالة: تُحتسب فقط للمستخدمين الجدد (يمنع التلاعب)
    if is_new and context.args and context.args[0].startswith('ref_'):
        try:
            referrer = int(context.args[0][4:])
            if referrer != uid and SubscriptionSystem.get_user_row(referrer):
                ok, tiers = ReferralSystem.add_referral(referrer, uid)
                if ok:
                    msg = f"🎉 **إحالة ناجحة!** +{SystemSettings.get('referral_points', 10)} نقطة."
                    for th, kind, val in tiers:
                        msg += f"\n🏅 وصلت إلى {th} إحالات: +{val} {'نقطة' if kind == 'points' else 'يوم اشتراك'}!"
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
        text = tr('welcome_sub', lang, v=VERSION, plan=plan_name(plan, lang), name=name if ok else '👑',
                  session=session['session'], vol=session['volatility'])
    else:
        tl = trial_left(uid)
        text = tr('welcome_locked', lang, v=VERSION, session=session['session'],
                  trial=tr('trial_line', lang, n=tl) if tl > 0 else '')
    await _safe_reply(update.effective_message, text, reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def return_to_main(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    context.user_data.pop('calc', None)
    await _safe_reply(update.effective_message, tr('main_menu', lang), reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def _flag_gate(msg, uid, lang, key):
    if Flags.is_on(key, uid):
        return True
    await _safe_reply(msg, tr('feature_off', lang))
    return False


async def deny_access(message, lang, reason, info=None, kind='analysis'):
    info = info or {}
    await _safe_reply(message, tr(reason, lang, limit=info.get('limit'), plan=plan_name(info.get('plan'), lang),
                                  what=WHAT_LABEL[kind][1 if lang == 'en' else 0]))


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
        await _safe_reply(msg, tr('act_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
        return ACTIVATE_CODE_MODE
    if B('account'):
        await show_my_account(update, context)
        return MAIN_MENU
    if B('support'):
        if not SystemSettings.get('support_enabled', 1):
            await _safe_reply(msg, tr('support_off', lang))
            return MAIN_MENU
        await _safe_reply(msg, tr('support_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
        return SUPPORT_MODE
    if B('channel'):
        ch = ChannelSettings.get('main')
        await _safe_reply(msg, tr('channel_txt', lang, ch=ch, url=f"https://t.me/{ch.lstrip('@')}"))
        return MAIN_MENU
    if B('referral'):
        await referral_command(update, context)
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

    if B('analyze') or B('recommend'):
        kind = 'analysis' if B('analyze') else 'rec'
        ok, reason, info = analysis_access(uid, kind)
        if not ok:
            await deny_access(msg, lang, reason, info, kind)
            return MAIN_MENU
        if B('analyze'):
            kb = [[c] for c in CATEGORIES] + [[kl('skip', lang)], [kl('home', lang)]]
            await _safe_reply(msg, tr('pick_cat', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
            return ANALYZE_CAT
        kb = [[c] for c in CATEGORIES] + [[kl('home', lang)]]
        await _safe_reply(msg, tr('rec_menu', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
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
# الحساب / الإحالة / الاستبدال / المتصدرون / السجل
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
    stats = SubscriptionSystem.get_user_stats(uid)
    sg = SignalStore.stats(uid)
    disc = Promo.get_discount(uid)
    text = tr('account', lang, uid=uid, name=user.first_name or '—', uname=user.username or '—', sub=sub, end=end_info,
              au=Usage.today(uid, 'analysis'), al=lim('analyses'), ru=Usage.today(uid, 'rec'), rl=lim('recs'), cu=Usage.today(uid, 'chat'), cl=lim('chat'), trial=trial,
              an=stats.get(ANALYSIS_FEATURE, 0) + stats.get('chart_analysis_3models', 0), ch=stats.get('chat', 0),
              rc=stats.get('recommendation', 0), w=sg['win'], l=sg['loss'], d=sg['draw'], wr=sg['winrate'],
              pts=ReferralSystem.get_points(uid), refs=ReferralSystem.get_referral_count(uid),
              disc=(f"🎟 {disc}%" if disc else ''))
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("📋 نسخ" if lang == 'ar' else "📋 Copy", callback_data="copy_acc")]])
    context.user_data['copy_acc'] = strip_md(text)
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def referral_command(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    refs = ReferralSystem.get_referral_count(uid)
    link = ReferralSystem.get_referral_link(context.bot.username, uid)
    await _safe_reply(update.effective_message, tr('referral', lang, pts=ReferralSystem.get_points(uid), refs=refs,
                                                   rp=SystemSettings.get('referral_points', 10),
                                                   tiers=ReferralSystem.tiers_text(lang, refs), link=link))


async def show_redeem(msg, uid, lang):
    cost = SystemSettings.get('redeem_hour_cost', 20)
    opts = [(1, '1h'), (6, '6h'), (24, '24h'), (72, '72h')]
    kb = InlineKeyboardMarkup(grid([InlineKeyboardButton(f"{lbl} — {h * cost}⭐", callback_data=f"redeem_{h}") for h, lbl in opts], 2))
    await _safe_reply(msg, tr('redeem', lang, pts=ReferralSystem.get_points(uid), cost=cost), reply_markup=kb)


async def show_leaderboard(msg, lang, kind, edit=False):
    rows = ReferralSystem.leaderboard(kind, 10)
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
    rows = SignalStore.recent(uid, 10)
    if not rows:
        await _safe_reply(msg, tr('history_empty', lang))
        return
    icon = {'win': '✅', 'loss': '❌', 'draw': '➖', None: '⏳'}
    text = tr('history_title', lang)
    for sid, sym, dec, conf, res, created, knd in rows:
        text += f"#{sid} {'📈' if knd == 'rec' else '📊'} {sym} {DEC_LABEL.get(dec, DEC_LABEL['wait'])[1 if lang == 'en' else 0]} | {conf if conf is not None else '—'}% | {icon.get(res, '⏳')} | {str(created)[:16]}\n"
    sg = SignalStore.stats(uid)
    text += f"\n🎯 ✅ {sg['win']} | ❌ {sg['loss']} | ➖ {sg['draw']} | {sg['winrate']}"
    await _safe_reply(msg, text)


# ============================================
# الإعدادات (شموع/مدة/وضع/منطقة زمنية/لغة)
# ============================================
async def show_settings_hub(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    st = get_user_setting(uid)
    mode = kl('mode_caution' if st['analysis_mode'] == 'caution' else 'mode_normal', lang)
    kb = ReplyKeyboardMarkup([[kl('set_candle', lang), kl('set_mode', lang)], [kl('set_tz', lang), kl('set_lang', lang)],
                              [kl('home', lang)]], resize_keyboard=True)
    await _safe_reply(update.effective_message, tr('settings_hub', lang, candle=st['candle'], tt=st['trade_time'], mode=mode,
                                                    tz=st['country_timezone'], lng='العربية' if lang == 'ar' else 'English'), reply_markup=kb)
    return SETTINGS_HUB


async def handle_settings_hub(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'set_candle'):
        kb = grid(CANDLE_SPEEDS, 3) + [[kl('home', lang)]]
        await _safe_reply(msg, tr('candle_prompt', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return SETTINGS_CANDLE
    if is_btn(text, 'set_mode'):
        await _safe_reply(msg, tr('mode_prompt', lang), reply_markup=ReplyKeyboardMarkup(
            [[kl('mode_normal', lang), kl('mode_caution', lang)], [kl('home', lang)]], resize_keyboard=True))
        return SETTINGS_MODE
    if is_btn(text, 'set_tz'):
        kb = grid(TIMEZONES, 2) + [[kl('home', lang)]]
        await _safe_reply(msg, tr('tz_prompt', lang, cur=get_user_timezone(uid)), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return SETTINGS_TZ
    if is_btn(text, 'set_lang'):
        await _safe_reply(msg, tr('lang_prompt', lang), reply_markup=ReplyKeyboardMarkup(
            [["🇸🇦 العربية", "🇬🇧 English"], [kl('home', lang)]], resize_keyboard=True))
        return SETTINGS_LANG
    return SETTINGS_HUB


async def handle_settings_candle(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if text in CANDLE_SPEEDS:
        save_user_setting(uid, 'candle', text)
        kb = grid(TRADE_TIMES, 2) + [[kl('home', lang)]]
        await _safe_reply(msg, tr('time_prompt', lang, c=text), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return SETTINGS_TIME
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_CANDLE


async def handle_settings_time(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if text in TRADE_TIMES:
        save_user_setting(uid, 'trade_time', text)
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_TIME


async def handle_settings_mode(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'mode_normal') or is_btn(text, 'mode_caution'):
        save_user_setting(uid, 'analysis_mode', 'caution' if is_btn(text, 'mode_caution') else 'normal')
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_MODE


async def handle_settings_tz(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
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
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if 'English' in text or 'العربية' in text:
        save_user_setting(uid, 'lang', 'en' if 'English' in text else 'ar')
        await _safe_reply(msg, tr('saved', get_lang(uid)))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', get_lang(uid)))
    return SETTINGS_LANG


# ============================================
# التفعيل (كود اشتراك / كود هدية)
# ============================================
async def activate_command(update, context):
    lang = get_lang(update.effective_user.id)
    await _safe_reply(update.effective_message, tr('act_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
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
        sub_ok, sub = SubscriptionSystem.add_subscription(uid, data['sub_type'], added_by=ADMIN_ID,
                                                          duration_seconds=data['duration'], plan=data['plan'])
        if not sub_ok:
            await _safe_reply(msg, tr('err_unknown', lang))
            return ACTIVATE_CODE_MODE
        ActivationGuard.reset(uid)
        await _safe_reply(msg, tr('act_ok', lang, plan=plan_name(sub['plan'], lang), name=sub['name'],
                                  end=_end_text(sub['end'], lang), code=code), reply_markup=kb_main(uid, lang))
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
# تحليل الصورة: اختيار الأصل ← استقبال الصورة
# ============================================
SYMBOL_RE = re.compile(r'^[A-Za-z0-9/&\.\-_ ()]{3,24}$')


def _asset_prompt_text(uid, lang, asset):
    st = get_user_setting(uid)
    mode = kl('mode_caution' if st['analysis_mode'] == 'caution' else 'mode_normal', lang)
    return tr('send_chart', lang, asset=asset, candle=st['candle'], tt=st['trade_time'], mode=mode)


async def handle_analyze_cat(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'skip'):
        context.user_data['asset'] = 'CHART'
    elif text in CATEGORIES:
        kb = grid(CATEGORIES[text], 2) + [[kl('back', lang), kl('home', lang)]]
        await _safe_reply(msg, tr('pick_asset', lang, cat=text), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return ANALYZE_ASSET
    elif SYMBOL_RE.match(text):
        context.user_data['asset'] = text.upper()
    else:
        await _safe_reply(msg, tr('bad_choice', lang))
        return ANALYZE_CAT
    await _safe_reply(msg, _asset_prompt_text(uid, lang, context.user_data['asset']),
                      reply_markup=kb_simple(lang, 'change_asset', 'home'))
    return ANALYZE_MODE


async def handle_analyze_asset(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'back'):
        kb = [[c] for c in CATEGORIES] + [[kl('skip', lang)], [kl('home', lang)]]
        await _safe_reply(msg, tr('pick_cat', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return ANALYZE_CAT
    if any(text in lst for lst in CATEGORIES.values()) or SYMBOL_RE.match(text):
        context.user_data['asset'] = text
        await _safe_reply(msg, _asset_prompt_text(uid, lang, text), reply_markup=kb_simple(lang, 'change_asset', 'home'))
        return ANALYZE_MODE
    await _safe_reply(msg, tr('bad_choice', lang))
    return ANALYZE_ASSET


async def handle_analyze_mode(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'change_asset'):
        kb = [[c] for c in CATEGORIES] + [[kl('skip', lang)], [kl('home', lang)]]
        await _safe_reply(msg, tr('pick_cat', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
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
    symbol = context.user_data.get('asset', 'CHART')
    try:
        await run_analysis(update, context, [path], symbol, [st['candle']], st['trade_time'])
    finally:
        safe_remove(path)
    await _safe_reply(msg, tr('another_chart', lang), reply_markup=kb_simple(lang, 'change_asset', 'home'))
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
    system = ("أنت Obeida Trading مساعد ذكي شامل. أجب بالعربية بوضوح وتنظيم." if lang == 'ar'
              else "You are Obeida Trading, a helpful assistant. Answer clearly in English.")
    res = None
    for model in dict.fromkeys([MODEL_CHAT] + ANALYSIS_MODELS):      # احتياطي: إن فشل نموذج الدردشة جرّب نماذج أخرى
        body = {"model": model, "max_tokens": 2000, "temperature": 0.3,
                "messages": [{"role": "system", "content": system}] + hist[-6:] + [{"role": "user", "content": text}]}
        res = await _chat_call(body, timeout=60)
        if res['ok']:
            break
    if res and res['ok']:
        hist += [{"role": "user", "content": text}, {"role": "assistant", "content": res['content'][:2000]}]
        del hist[:-8]
        extra = ''
        if info.get('free'):
            extra = "\n\n" + tr('chat_free_note', lang, n=max(0, info['limit'] - Usage.today(uid, 'chat') - 1))
        await _deliver(msg, wait, res['content'] + extra)
        Usage.inc(uid, 'chat')
        SubscriptionSystem.increment_usage(uid, 'chat')
        ReferralSystem.add_points(uid, SystemSettings.get('chat_points', 1), 'chat')
    else:
        ek = (res or {}).get('error_kind', 'unknown')
        _error_times.append(time.time())
        log.error("chat failed kind=%s %s", ek, (res or {}).get('error'))
        txt = tr('err_' + ek if ('err_' + ek) in M else 'chat_err', lang)
        if Admins.is_admin(uid):
            txt += f"\n🔍 {ek}: {(res or {}).get('error', '')}"
        await _deliver(msg, wait, txt)
        await _alert_admin_provider(context, ek, (res or {}).get('error', ''))
    return CHAT_MODE


# ============================================
# التوصيات (سحب الشارت تلقائياً + عدة فريمات)
# ============================================
async def handle_recommendation(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'back'):
        kb = [[c] for c in CATEGORIES] + [[kl('home', lang)]]
        await _safe_reply(msg, tr('rec_menu', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return RECOMMENDATION_MODE
    if text in CATEGORIES:
        kb = [[a] for a in CATEGORIES[text]] + [[kl('back', lang), kl('home', lang)]]
        await _safe_reply(msg, tr('rec_pick', lang, cat=text), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return CATEGORY_SELECTION
    symbol = next((text for lst in CATEGORIES.values() if text in lst), None)
    if not symbol:
        await _safe_reply(msg, tr('unknown', lang))
        return RECOMMENDATION_MODE

    ok, reason, info = analysis_access(uid, 'rec')
    if not ok:
        await deny_access(msg, lang, reason, info, 'rec')
        return MAIN_MENU
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return RECOMMENDATION_MODE

    st = get_user_setting(uid)
    n = PLANS.get(info['plan'], PLANS['trial'])['mtf'] if Flags.is_on('multi_timeframe', uid, info['plan']) else 1
    frames = mtf_frames(st['candle'], st['trade_time'], n)
    wait = await _safe_reply(msg, tr('rec_fetch', lang, symbol=symbol, frames=', '.join(frames)))
    loop = asyncio.get_running_loop()
    charts = await asyncio.gather(*[loop.run_in_executor(None, download_chart, symbol, f) for f in frames])
    pairs = [(f, p) for f, p in zip(frames, charts) if p and os.path.exists(p)]
    try:
        if not pairs:
            await _safe_edit(wait, tr('rec_fail', lang))
        else:
            try:
                media = []
                for f, p in pairs:
                    with open(p, 'rb') as fh:
                        media.append(InputMediaPhoto(fh.read(), caption=f"📈 {symbol} ({f})"))
                await msg.reply_media_group(media)
            except Exception as e:
                log.warning("media group: %s", e)
            await run_analysis(update, context, [p for _, p in pairs], symbol, [f for f, _ in pairs], st['trade_time'], wait_msg=wait, kind='rec')
    finally:
        for _, p in pairs:
            safe_remove(p)
    kb = [[c] for c in CATEGORIES] + [[kl('home', lang)]]
    await _safe_reply(msg, tr('rec_next', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
    return RECOMMENDATION_MODE


# ============================================
# الدعم
# ============================================
async def handle_support(update, context):
    msg, text, user = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user
    uid = user.id
    lang = get_lang(uid)
    if is_btn(text, 'cancel') or is_btn(text, 'home'):
        return await return_to_main(update, context)
    tid = SupportSystem.create_ticket(uid, user.username or str(uid), "دعم", text)
    await notify_admins(context.bot, f"🆘 **دعم #{tid}**\n\n👤 @{user.username or uid} | ID: `{uid}`\n💬 {text[:800]}\n\nللرد: /reply {tid} ردك", perm='tickets')
    await _safe_reply(msg, tr('support_sent', lang, tid=tid))
    return await return_to_main(update, context)


# ============================================
# حاسبة الحجم (محادثة)
# ============================================
def _parse_num(text):
    v = to_float(text)
    return v if v is not None and v > 0 else None


async def _calc_ask_capital(msg, lang):
    await _safe_reply(msg, tr('calc_cap', lang), reply_markup=kb_simple(lang, 'cancel'))
    return CALC_CAPITAL


async def calc_start_text(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    sig = SignalStore.last(uid)
    data = {}
    if sig and sig['entry'] and sig['sl'] and sig['created_at']:
        try:
            age = datetime.utcnow() - datetime.strptime(sig['created_at'][:19], '%Y-%m-%d %H:%M:%S')
            if age < timedelta(hours=6):
                data = {'entry': sig['entry'], 'sl': sig['sl'], 'tps': [sig['tp1'], sig['tp2'], sig['tp3']]}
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
        data = {'entry': sig['entry'], 'sl': sig['sl'], 'tps': [sig['tp1'], sig['tp2'], sig['tp3']]}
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
    context.user_data['calc']['capital'] = v
    await _safe_reply(msg, tr('calc_risk', lang), reply_markup=ReplyKeyboardMarkup(
        [["0.5", "1", "2"], ["3", "5"], [kl('cancel', lang)]], resize_keyboard=True))
    return CALC_RISK


async def _calc_finish(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    d = context.user_data.get('calc', {})
    r = position_size(d['capital'], d['risk'], d['entry'], d['sl'])
    if not r:
        await _safe_reply(update.effective_message, tr('calc_bad', lang))
        return CALC_ENTRY
    tps = ''
    for i, tp in enumerate(d.get('tps') or [], 1):
        if tp:
            tps += f"🎯 TP{i}: {fmt_price(tp)} → +{r['units'] * abs(tp - d['entry']):,.2f}\n"
    await _safe_reply(update.effective_message, tr('calc_result', lang, cap=f"{d['capital']:,.2f}", risk=d['risk'], amt=f"{r['amount']:,.2f}",
                                                    entry=fmt_price(d['entry']), sl=fmt_price(d['sl']), dist=fmt_price(r['distance']),
                                                    units=f"{r['units']:,.2f}", lots=f"{r['lots']:.3f}", tps=tps), reply_markup=kb_for(uid, lang))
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
    d = context.user_data['calc']
    d['risk'] = v
    if d.get('entry') and d.get('sl'):
        return await _calc_finish(update, context)
    await _safe_reply(msg, tr('calc_entry', lang), reply_markup=kb_simple(lang, 'cancel'))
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
# Callbacks للمستخدم (نتيجة/تفاصيل/رسم/إعادة/استبدال/متصدرون/نسخ)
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
        if not Flags.is_on('leaderboard', uid):
            return True
        await show_leaderboard(q.message, lang, data[4:], edit=True)
        return True

    if data.startswith("redeem_"):
        if not Flags.is_on('redeem', uid):
            await _safe_reply(q.message, tr('feature_off', lang))
            return True
        hours = int(data.split('_')[1])
        cost = hours * SystemSettings.get('redeem_hour_cost', 20)
        if hours not in (1, 6, 24, 72) or not ReferralSystem.spend_points(uid, cost):
            await _safe_reply(q.message, tr('redeem_fail', lang))
            return True
        ok, sub = SubscriptionSystem.add_subscription(uid, 'hourly', duration_seconds=hours * 3600, plan=None)
        if not ok:
            ReferralSystem.add_points(uid, cost, 'refund')
            await _safe_reply(q.message, tr('err_unknown', lang))
            return True
        await _safe_reply(q.message, tr('redeem_ok', lang, cost=cost, hours=hours, end=_end_text(sub['end'], lang)), reply_markup=kb_main(uid, lang))
        await notify_admins(context.bot, f"⭐ **استبدال نقاط**\n👤 `{uid}` — {hours}h مقابل {cost} نقطة", perm='stats')
        return True

    if data.startswith("res_"):
        _, sid, res = data.split('_')
        done = SignalStore.set_result(int(sid), uid, res)
        sg = SignalStore.stats(uid)
        icon = {'win': '✅', 'loss': '❌', 'draw': '➖'}[res]
        await q.answer((f"{icon} " if done else "⛔ ") + f"✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} | {sg['winrate']}", show_alert=False)
        return True

    if data.startswith("models_"):
        sig = SignalStore.get(int(data.split('_')[1]))
        if not sig or sig['user_id'] != uid:
            return True
        if not Flags.is_on('models_detail', uid):
            await _safe_reply(q.message, tr('feature_off', lang))
            return True
        try:
            models = json.loads(sig['models_json'] or '[]')
        except ValueError:
            models = []
        text = f"🔍 **{'تفاصيل النماذج' if lang == 'ar' else 'Model details'}** — {sig['agreement']}\n━━━━━━━━━━━━━━━━━━\n"
        for m in models:
            if m.get('ok'):
                dec = DEC_LABEL[m.get('decision', 'wait')][1 if lang == 'en' else 0]
                text += (f"🤖 `{m['model']}`\n• {dec} | {m.get('confidence', '—')}%\n"
                         f"• Entry {fmt_price(m.get('entry'))} | SL {fmt_price(m.get('sl'))}\n"
                         f"• TP {fmt_price(m.get('tp1'))} / {fmt_price(m.get('tp2'))} / {fmt_price(m.get('tp3'))}\n\n")
            else:
                text += f"🤖 `{m['model']}` ❌ {'صورة غير صالحة' if m.get('invalid') else (m.get('kind') or 'error')}\n\n"
        await _safe_reply(q.message, text)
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
        cap = ("📍 مواضع تقريبية حسب قراءة محور الأسعار — تحقق بصرياً." if lang == 'ar' else "📍 Approximate positions from the price axis — verify visually.") \
            if mode == 'precise' else ("📋 لوحة المستويات (تعذّرت معايرة المحور)." if lang == 'ar' else "📋 Levels panel (axis calibration failed).")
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
        await run_analysis(update, context, paths, sig['symbol'], frames, sig['trade_time'], kind=sig.get('kind') or 'analysis')
        return True
    return False


# ============================================
# أوامر مساعدة + بوابة الصيانة/الحظر
# ============================================
async def stop_command(update, context):
    return await return_to_main(update, context)


async def cancel_command(update, context):
    context.user_data.pop('awaiting', None)
    context.user_data.pop('awaiting_target', None)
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
    """أسطر بالشكل [النص|https://رابط] تتحول إلى أزرار وتُحذف من النص"""
    btns, lines = [], []
    for line in (text or '').split('\n'):
        m = re.fullmatch(r'\s*\[(.+?)\|(https?://\S+)\]\s*', line)
        if m:
            btns.append((m.group(1), m.group(2)))
        else:
            lines.append(line)
    return "\n".join(lines).strip(), btns


async def start_admin(update, context):
    await _safe_reply(update.effective_message, "👑 **لوحة الأدمن**\n\nاختر القسم:", reply_markup=admin_main_keyboard())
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
              "🆘 التذاكر": admin_tickets, "📜 سجل العمليات": admin_audit_view, "🛠 النظام": admin_system}
    if text in routes:
        await routes[text](update, context)
    else:
        await start_admin(update, context)
    return ADMIN_MAIN


# ============================================
# الإحصائيات + التقرير (ميزتا 21 و39)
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
    with db_conn(SUB_DB) as c:
        expiring = c.execute("SELECT COUNT(*) FROM active_subscriptions WHERE is_active=1 AND end_date IS NOT NULL AND end_date BETWEEN ? AND ?",
                             (now_iso(), (datetime.now() + timedelta(days=1)).isoformat())).fetchone()[0]
    return (f"📊 **إحصائيات النظام** (V{VERSION})\n━━━━━━━━━━━━━━━━━━\n"
            f"👥 **المستخدمون:** {s['total_users']} | نشطون: {s['active_users']} | محظورون: {s['blocked_users']}\n"
            f"🆕 جدد آخر 7 أيام: {sum(v for _, v in nu)}  {sparkline([v for _, v in nu])}\n"
            f"💎 الباقات: " + " | ".join(f"{plan_name(p)}: {n}" for p, n in plans.items() or {'—': 0}.items()) + "\n\n"
            f"📈 **التحليلات:** {days} يوم: {sg_d['total']} | 7 أيام: {sg_w['total']} | الكل: {sg_all['total']}\n"
            f"🎯 نتائج (كل الوقت): ✅ {sg_all['win']} ❌ {sg_all['loss']} ➖ {sg_all['draw']} — نجاح {sg_all['winrate']}\n\n"
            f"💰 **إيراد تقديري (من الأكواد):** يوم: {ActivationCodes.revenue_since(1)} | أسبوع: {ActivationCodes.revenue_since(7)} | شهر: {ActivationCodes.revenue_since(30)}\n"
            f"🎫 الأكواد: {cs['total']} (مستخدمة {cs['used']} / متاحة {cs['available']} / معطلة {cs['disabled']})\n"
            f"⏳ اشتراكات تنتهي خلال 24س: {expiring}\n"
            f"👥 إحالات: {refs} | ⭐ نقاط متداولة: {pts}\n"
            f"🆘 تذاكر مفتوحة: {tickets} | ⚠️ أخطاء: {errs}")


async def admin_stats(update, context):
    if not await _guard(update, 'stats'):
        return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 تحديث", callback_data="admin_refresh_stats")]])
    await _safe_reply(update.effective_message, build_report(), reply_markup=kb)


# ============================================
# المستخدمون: قائمة + بحث + بطاقة + تحكم
# ============================================
def _users_list(users, title):
    text = f"{title}\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for u in users:
        uid, uname, fname, _c, _l, blocked, sub, _e, plan = u
        st = "🚫" if blocked else "✅"
        text += f"{st} `{uid}` @{uname or '—'} | {plan_name(plan) + ' ' if plan else ''}{sub or 'بدون'}\n"
        kb.append([InlineKeyboardButton(f"{st} {uname or fname or uid}", callback_data=f"admin_user_{uid}")])
    kb.append([InlineKeyboardButton("🔍 بحث عن مستخدم", callback_data="admin_search")])
    return text, InlineKeyboardMarkup(kb[:16] + kb[-1:] if len(kb) > 16 else kb)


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
    text = (f"👤 **تفاصيل المستخدم**\n━━━━━━━━━━━━━━━━━━\n🆔 `{uid}`\n📛 {info[2] or '—'} | @{info[1] or '—'}\n"
            f"📅 انضم: {info[3]}\n⏰ آخر نشاط: {info[4]}\n🚫 محظور: {'نعم' if info[5] else 'لا'}\n━━━━━━━━━━━━━━━━━━\n"
            f"💎 الاشتراك: {(plan_name(det.get('plan')) + ' — ' + name) if ok else '❌ لا يوجد'}\n")
    if ok and det.get('end'):
        text += f"📅 ينتهي: {det['end'][:16]}\n"
    disc = Promo.get_discount(uid)
    text += (f"━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {stats.get(ANALYSIS_FEATURE, 0) + stats.get('chart_analysis_3models', 0)} | دردشات: {stats.get('chat', 0)}\n"
             f"🎯 ✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} ({sg['winrate']})\n"
             f"⭐ النقاط: {ReferralSystem.get_points(uid)} | 👥 الإحالات: {ReferralSystem.get_referral_count(uid)}\n"
             f"🎁 تجربة مستخدمة: {get_user_setting(uid)['trial_used']}\n" + (f"🎟 خصم جاهز: {disc}%\n" if disc else ''))
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ إضافة/تمديد اشتراك", callback_data=f"admin_addsub_{uid}"),
         InlineKeyboardButton("❌ إلغاء الاشتراك", callback_data=f"admin_revokesub_{uid}")],
        [InlineKeyboardButton("🔓 فك الحظر" if info[5] else "🚫 حظر", callback_data=f"admin_block_{uid}"),
         InlineKeyboardButton("💬 رسالة", callback_data=f"admin_msg_{uid}")],
        [InlineKeyboardButton("⭐ نقاط (+/−)", callback_data=f"admin_points_{uid}")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_users")]])
    return text, kb


# ============================================
# أكواد التفعيل (ميزات 25-27)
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
    await _safe_reply(update.effective_message,
                      f"🎫 **أكواد التفعيل**\n━━━━━━━━━━━━━━━━━━\n• الإجمالي: {st['total']}\n• المستخدمة: {st['used']}\n• المتاحة: {st['available']}\n• المعطّلة: {st['disabled']}\n\nاختر الإجراء:",
                      reply_markup=kb)


def _plan_buttons(prefix):
    return InlineKeyboardMarkup([[InlineKeyboardButton(plan_name(p), callback_data=f"{prefix}{p}") for p in ('basic', 'pro', 'vip')]])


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
        buf = io.BytesIO(("\n".join(codes)).encode())
        await update.effective_message.reply_document(document=buf, filename=f"codes_{plan}_{sub_type}_{len(codes)}.txt", caption=head)
    else:
        await _safe_reply(update.effective_message, f"{head}━━━━━━━━━━━━━━━━━━\n" + "\n".join(f"`{c}`" for c in codes) + "\n\n⚠️ احفظها الآن")


# ============================================
# إعدادات النظام (ميزة 40)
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
        disp = ('✅' if val == 1 else '❌') if typ == 'bool' else str(val)[:18]
        rows.append([InlineKeyboardButton(f"{label}: {disp}", callback_data=f"admin_cfg_{k}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"admin_cfgpage_{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"admin_cfgpage_{page + 1}"))
    if nav:
        rows.append(nav)
    return f"⚙️ **إعدادات النظام** ({page + 1}/{pages})\nاضغط على إعداد لتعديله.", InlineKeyboardMarkup(rows)


async def admin_settings(update, context):
    if not await _guard(update, 'settings'):
        return
    text, kb = settings_page(0)
    await _safe_reply(update.effective_message, text, reply_markup=kb)


# ============================================
# القنوات
# ============================================
async def admin_channels(update, context):
    if not await _guard(update, 'settings'):
        return
    names = {'main': 'القناة الرئيسية (النشر)', 'support': 'الدعم', 'group': 'المجموعة', 'backup': 'قناة النسخ الاحتياطي (خاصة)'}
    text = "📢 **إدارة القنوات**\n━━━━━━━━━━━━━━━━━━\n" + "\n".join(f"• {n}: `{ChannelSettings.get(k) or 'لم تحدد'}`" for k, n in names.items())
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"✏️ {n}", callback_data=f"admin_ch_set_{k}")] for k, n in names.items()])
    await _safe_reply(update.effective_message, text, reply_markup=kb)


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
        await _safe_reply(update.effective_message, f"❌ فشل التحديث\n{str(e)[:200]}\n\nتأكد أن البوت Admin في القناة والمعرّف صحيح.", reply_markup=admin_main_keyboard())


# ============================================
# الإذاعة (ميزات 32-34): فئة + قوالب + صورة + أزرار
# ============================================
BC_AUD = [('all', '👥 الكل'), ('subscribed', '✅ المشتركون'), ('expired', '⌛ المنتهية'), ('none', '🆕 غير المشتركين')]
BC_TPL = {
    'renew': ("🔁 تجديد", "⏰ **تذكير بالتجديد**\n\nاشتراكك قد ينتهي قريباً. جدّد الآن عبر /activate لتستمر بالحصول على التحليلات دون انقطاع."),
    'offer': ("🔥 عرض", "🔥 **عرض خاص!**\n\nخصم لفترة محدودة على الاشتراكات. تواصل مع الدعم للاستفادة."),
    'maint': ("🛠 صيانة", "🛠 **إشعار صيانة**\n\nسيتم إجراء صيانة قصيرة للبوت. نعتذر عن أي إزعاج."),
}


def _bc(context):
    return context.user_data.setdefault('bc', {'aud': 'all', 'text': None, 'photo': None, 'buttons': []})


async def bc_show(update, context, edit=False):
    bc = _bc(context)
    n = len(SubscriptionSystem.audience_ids(bc['aud']))
    prev = (bc['text'] or '— لا يوجد نص —')[:500]
    text = (f"📨 **إذاعة**\n━━━━━━━━━━━━━━━━━━\n🎯 الفئة: {dict(BC_AUD)[bc['aud']]} ({n} مستخدم)\n"
            f"🖼 صورة: {'نعم' if bc['photo'] else 'لا'} | 🔘 أزرار: {len(bc['buttons'])}\n\n📝 المعاينة:\n{prev}\n\n"
            f"💡 للأزرار أضف أسطراً بالشكل: [النص|https://رابط]")
    rows = [[InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}") for a, lbl in BC_AUD[:2]],
            [InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}") for a, lbl in BC_AUD[2:]]]
    rows += grid([InlineKeyboardButton(t, callback_data=f"bc_tpl_{k}") for k, t, _b in bc_menu_templates()], 3)
    rows.append([InlineKeyboardButton("✍️ كتابة / صورة", callback_data="bc_write"), InlineKeyboardButton("🧩 القوالب", callback_data="bc_tpls"),
                 InlineKeyboardButton("📋 المجدولة", callback_data="bc_list")])
    if bc['text'] or bc['photo']:
        rows.append([InlineKeyboardButton("📤 إرسال الآن", callback_data="bc_send"), InlineKeyboardButton("⏰ جدولة", callback_data="bc_sched"),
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
        await _send(bot, admin_id, f"✅ **اكتملت الإذاعة**\n📤 نجح: {sent}\n❌ فشل: {failed}")
    except Exception:
        pass


# ============================================
# التذاكر / السجل / النظام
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
    text = "📜 **سجل عمليات الأدمن (آخر 30)**\n━━━━━━━━━━━━━━━━━━\n" + ("\n".join(f"{str(t)[5:16]} | `{a}` | {act} {tg} {d[:40]}" for t, a, act, tg, d in rows) or "فارغ")
    await _safe_reply(update.effective_message, text)


async def admin_system(update, context):
    if not await _guard(update, 'system'):
        return
    m = SystemSettings.get('maintenance', 0)
    rows = [[InlineKeyboardButton(f"🛠 الصيانة: {'✅ مفعّلة' if m else '❌ متوقفة'}", callback_data="admin_sys_maint")],
            [InlineKeyboardButton("💾 نسخة احتياطية الآن", callback_data="admin_sys_backup"), InlineKeyboardButton("🩺 فحص الصحة", callback_data="admin_sys_health")],
            [InlineKeyboardButton("📤 تصدير الإشارات CSV", callback_data="admin_sys_export"), InlineKeyboardButton("📈 تقرير اليوم", callback_data="admin_sys_report")],
            [InlineKeyboardButton("🚩 أعلام الميزات", callback_data="admin_sys_flags"), InlineKeyboardButton("🧠 أداء النماذج", callback_data="admin_sys_perf")],
            [InlineKeyboardButton("📝 منشورات بانتظار الاعتماد", callback_data="admin_sys_pending"), InlineKeyboardButton("📊 تقرير القناة الآن", callback_data="admin_sys_chreport")],
            [InlineKeyboardButton("👮 الأدمن المساعدون", callback_data="admin_sys_admins")]]
    if Admins.is_owner(update.effective_user.id):
        rows.append([InlineKeyboardButton("🐘 ترحيل إلى PostgreSQL", callback_data="admin_sys_pg")])
    await _safe_reply(update.effective_message, "🛠 **النظام**", reply_markup=InlineKeyboardMarkup(rows))


async def send_backup(bot):
    """نسخة احتياطية محلية + إرسال مشفّر لقناة خاصة (أو للمالك). لا يُرسَل أي ملف غير مشفّر."""
    backup_databases()
    enc = encrypt_bytes(make_backup_zip())
    if enc is None:
        return False, "لم تُرسل نسخة خارجية: اضبط BACKUP_PASSPHRASE وثبّت cryptography."
    target = ChannelSettings.get('backup') or ADMIN_ID
    name = f"backup_{datetime.now().strftime('%Y%m%d_%H%M')}.zip.enc"
    try:
        await bot.send_document(chat_id=target, document=io.BytesIO(enc), filename=name,
                                caption="🔐 نسخة احتياطية مشفّرة\nفك: python obeida_bot.py --decrypt FILE out.zip")
        return True, f"تم الإرسال إلى {target}"
    except Exception as e:
        return False, f"فشل الإرسال: {e}"


async def admin_export_signals(message):
    cols, rows = SignalStore.export_rows()
    sio = io.StringIO()
    w = csv.writer(sio)
    w.writerow(cols)
    w.writerows(rows)
    await message.reply_document(document=io.BytesIO(sio.getvalue().encode('utf-8-sig')), filename="signals.csv",
                                 caption=f"📤 {len(rows)} إشارة")


# ============================================
# معالجة المدخلات المعلّقة (نصوص يرسلها الأدمن بعد زر)
# ============================================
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
    reply = lambda t, **k: _safe_reply(msg, t, **{'reply_markup': admin_main_keyboard(), **k})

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
                await reply("✅ تم إرسال الرد.")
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
            await reply("✅ تم الإرسال.")
        except Exception as e:
            await reply(f"⚠️ تعذر الإرسال: {e}")
    elif aw == 'search_user' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        users = SubscriptionSystem.find_users(text)
        if not users:
            await reply("❌ لا نتائج.")
        else:
            t, kb = _users_list(users, f"🔍 نتائج «{text}»")
            await _safe_reply(msg, t, reply_markup=kb)
    elif aw == 'points' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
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
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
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
            await reply("❌ الصيغة: `عدد أيام_الصلاحية user_id ملاحظة` (استخدم - للتخطي)")
            return
        notes = parts[3] if len(parts) > 3 else ''
        await generate_codes(update, context, count, plan, sub_type, expires_days=days, assigned_to=assigned, notes=notes)
    elif aw == 'disable_code' and Admins.has_perm(uid, 'codes'):
        context.user_data.pop('awaiting', None)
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
            context.user_data.pop('awaiting', None)
            context.user_data.pop('bc', None)
            await reply(f"✅ جُدولت الإذاعة #{bid} على {when.strftime('%Y-%m-%d %H:%M')} UTC.")
    elif aw == 'tpl_edit' and Admins.has_perm(uid, 'broadcast'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        ok = Broadcasts.save_template(target, '', text)
        audit(uid, 'tpl_edit', target)
        await reply("✅ تم حفظ القالب." if ok else "❌ فشل الحفظ.")
    elif aw == 'tpl_new' and Admins.has_perm(uid, 'broadcast'):
        context.user_data.pop('awaiting', None)
        bits = [x.strip() for x in text.split('|', 2)]
        ok = len(bits) == 3 and Broadcasts.save_template(bits[0].lower(), bits[1], bits[2])
        audit(uid, 'tpl_new', bits[0] if bits else '')
        await reply("✅ تمت إضافة القالب." if ok else "❌ الصيغة: `مفتاح | العنوان | النص` (المفتاح a-z0-9_ حتى 20).")
    elif aw == 'flag_user' and Admins.has_perm(uid, 'settings'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        try:
            a_uid, a_state = text.split()
            ok = Flags.set_user(target, int(a_uid), a_state.lower())
        except ValueError:
            ok = False
        audit(uid, 'flag_user', target, text)
        await reply("✅ تم." if ok else "❌ الصيغة: `user_id allow|deny|clear`")
    else:
        context.user_data.pop('awaiting', None)
        return
    raise ApplicationHandlerStop


# ============================================
# موزّع callbacks الأدمن
# ============================================
def _perm_for(d):
    if d.startswith('pub_'):
        return 'approve'
    if d.startswith(('admin_ch_', 'admin_cfg', 'admin_flag')) or d == 'admin_back_settings':
        return 'settings'
    if d.startswith(('admin_user_', 'admin_addsub_', 'admin_plan_', 'admin_apply_', 'admin_revokesub_', 'admin_block_',
                     'admin_msg_', 'admin_points_', 'admin_search', 'admin_back_users')):
        return 'users'
    if d.startswith(('admin_codes', 'admin_gcount_', 'admin_gplan_', 'admin_gtype_', 'admin_gcustom', 'admin_cplan_',
                     'admin_ctype_', 'admin_list_codes', 'admin_disable_code', 'admin_back_codes')):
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
        await _safe_reply(msg, "🔍 أرسل ID أو يوزرنيم أو جزءاً من الاسم:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_user_'):
        card = render_user_card(int(last()))
        if card:
            await _safe_reply(msg, card[0], reply_markup=card[1])
        else:
            await _safe_reply(msg, "❌ المستخدم غير موجود.")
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
            return
        if SubscriptionSystem.is_blocked(tuid):
            SubscriptionSystem.unblock_user(tuid)
            audit(uid, 'unblock', tuid)
            await _safe_reply(msg, f"✅ تم فك حظر `{tuid}`.")
        else:
            SubscriptionSystem.block_user(tuid, f"admin {uid}")
            audit(uid, 'block', tuid)
            await _safe_reply(msg, f"✅ تم حظر `{tuid}`.")
    elif data.startswith('admin_msg_'):
        ud['awaiting'], ud['awaiting_target'] = 'msg_user', int(last())
        await _safe_reply(msg, f"💬 أرسل الرسالة للمستخدم {last()}:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_points_'):
        ud['awaiting'], ud['awaiting_target'] = 'points', int(last())
        await _safe_reply(msg, "⭐ أرسل المقدار (مثال: 50 للإضافة أو -20 للخصم):", reply_markup=kb_simple('ar', 'cancel'))
    # --- الأكواد ---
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
        await _safe_reply(msg, "🎛 أرسل: `عدد أيام_الصلاحية user_id ملاحظة`\nاستخدم `-` للتخطي. مثال: `1 7 - عرض رمضان`\nأو `1 - 123456789`", reply_markup=kb_simple('ar', 'cancel'))
    elif data == 'admin_list_codes':
        codes = ActivationCodes.list_codes(limit=20)
        text = "🎫 **الأكواد المتاحة (آخر 20):**\n" + ("\n".join(f"`{c}` — {plan_name(p)} {SUBSCRIPTION_TYPES.get(t, {}).get('name', t)}" for c, t, _u, _cr, _e, p in codes) or "لا توجد")
        await _safe_reply(msg, text)
    elif data == 'admin_disable_code':
        ud['awaiting'] = 'disable_code'
        await _safe_reply(msg, "🗑 أرسل الكود المراد تعطيله:", reply_markup=kb_simple('ar', 'cancel'))
    # --- الإعدادات ---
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
            rng = f"({SETTINGS_META[key][2]} إلى {SETTINGS_META[key][3]})" if typ == 'int' else ''
            await _safe_reply(msg, f"✏️ **{label}**\nالحالي: `{SystemSettings.get(key)}` {rng}\nأرسل القيمة الجديدة:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_ch_set_'):
        ud['editing_channel'] = data[len('admin_ch_set_'):]
        ud['awaiting'] = 'channel'
        await _safe_reply(msg, f"📢 أرسل المعرف الجديد للقناة ({ud['editing_channel']}):\nمثال: `@Channel` أو `-100123456789`", reply_markup=kb_simple('ar', 'cancel'))
    # --- التذاكر ---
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
        await _safe_reply(msg, f"💬 أرسل الرد على التذكرة #{last()}:", reply_markup=kb_simple('ar', 'cancel'))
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
        await _safe_reply(msg, "✍️ أرسل نص الإذاعة (أو صورة مع تعليق). أضف أزرار بأسطر [النص|https://رابط]", reply_markup=kb_simple('ar', 'cancel'))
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
        await _safe_reply(msg, "🚀 بدأت الإذاعة في الخلفية، سيصلك ملخص عند الانتهاء.")
    elif data == 'bc_sched':
        bc = _bc(context)
        if not (bc['text'] or bc['photo']):
            await _safe_reply(msg, "✍️ اكتب نص الإذاعة أولاً.")
            return
        ud['awaiting'] = 'bc_schedule'
        await _safe_reply(msg, f"⏰ **متى؟** (بتوقيتك {get_user_timezone(uid)})\n`+30m` أو `+2h` أو `+1d`\n`21:30` (اليوم أو غداً)\n`2026-12-01 18:00`", reply_markup=kb_simple('ar', 'cancel'))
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
        await _safe_reply(msg, "✏️ أرسل النص الجديد للقالب:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('bc_tdel_'):
        ok = Broadcasts.delete_template(data[len('bc_tdel_'):])
        audit(uid, 'tpl_del', data[len('bc_tdel_'):])
        await _safe_reply(msg, "✅ حُذف." if ok else "❌ غير موجود.")
    elif data == 'bc_tnew':
        ud['awaiting'] = 'tpl_new'
        await _safe_reply(msg, "➕ أرسل: `مفتاح | العنوان | النص`\nالمفتاح: حروف إنجليزية صغيرة/أرقام/_ (حتى 20).", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('pub_'):
        await pub_callback(update, context, data)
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
        audit(uid, 'flag_plan', key, plan)
        await show_flag_card(msg, key)
    elif data.startswith('admin_flagr_'):
        key, n = data[len('admin_flagr_'):].rsplit('_', 1)
        Flags.set(key, rollout=int(n))
        audit(uid, 'flag_rollout', key, n)
        await show_flag_card(msg, key)
    elif data.startswith('admin_flagu_'):
        ud['awaiting'], ud['awaiting_target'] = 'flag_user', data[len('admin_flagu_'):]
        await _safe_reply(msg, "👤 أرسل: `user_id allow|deny|clear`", reply_markup=kb_simple('ar', 'cancel'))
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
    # --- النظام ---
    elif data == 'admin_sys_maint':
        new = 0 if SystemSettings.get('maintenance', 0) == 1 else 1
        SystemSettings.set('maintenance', new, uid)
        audit(uid, 'maintenance', new)
        await _safe_reply(msg, f"🛠 وضع الصيانة: {'✅ مفعّل (الأدمن مستثنى)' if new else '❌ متوقف'}")
    elif data == 'admin_sys_backup':
        ok, m = await send_backup(context.bot)
        audit(uid, 'backup', '', m)
        await _safe_reply(msg, ("✅ " if ok else "⚠️ ") + m)
    elif data == 'admin_sys_health':
        await _safe_reply(msg, "🩺 جاري الفحص...")
        await _safe_reply(msg, "🩺 **حالة النظام**\n━━━━━━━━━━━━━━━━━━\n" + await system_health())
    elif data == 'admin_sys_export':
        await admin_export_signals(msg)
    elif data == 'admin_sys_report':
        await _safe_reply(msg, build_report())
    elif data == 'admin_sys_admins':
        rows = Admins.list()
        text = "👮 **الأدمن المساعدون**\n" + ("\n".join(f"`{u}` — {p}" for u, p, _b, _a in rows) or "لا يوجد") + \
               f"\n\nالصلاحيات: {', '.join(ALL_PERMS)}\n`/add_admin <id> <all|perm,perm>` | `/del_admin <id>`"
        await _safe_reply(msg, text)
    elif data == 'admin_sys_pg':
        if not Admins.is_owner(uid):
            return
        await _safe_reply(msg, "🐘 أرسل `/migrate_pg` لتنفيذ الترحيل (يتطلب DATABASE_URL و psycopg2).")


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
        await _safe_reply(update.effective_message, "الاستخدام: `/set_price <hourly|daily|weekly|monthly|yearly|lifetime> <السعر>`")
        return
    SystemSettings.set(f'price_{t}', v, update.effective_user.id)
    await _safe_reply(update.effective_message, f"✅ سعر {t} = {v}")


@admin_cmd('users')
async def add_sub_command(update, context):
    try:
        target, stype = int(context.args[0]), context.args[1]
        plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
        assert plan in ('basic', 'pro', 'vip')
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/add_sub <uid> <type> [basic|pro|vip]`")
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
        assert stype in SUBSCRIPTION_TYPES and plan in ('basic', 'pro', 'vip')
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
    """/promo_new <days|points|percent> <قيمة> [max_uses=1] [صلاحية_أيام] [CODE]"""
    try:
        kind, value = context.args[0], int(context.args[1])
        max_uses = int(context.args[2]) if len(context.args) > 2 else 1
        days = int(context.args[3]) if len(context.args) > 3 else None
        code = context.args[4] if len(context.args) > 4 else None
        assert kind in Promo.KINDS
    except Exception:
        await _safe_reply(update.effective_message, "الاستخدام: `/promo_new <days|points|percent> <قيمة> [الحد_الأقصى=1] [صلاحية_أيام] [CODE]`\nحد 0 = بلا حد.")
        return
    code = Promo.create(kind, value, max_uses, days, code, update.effective_user.id)
    audit(update.effective_user.id, 'promo_new', code, f"{kind}={value}")
    await _safe_reply(update.effective_message, f"🎁 `{code}` — {Promo.KINDS[kind]}: {value}" if code else "❌ فشل (الكود مكرر أو قيمة غير صالحة).")


@admin_cmd('codes')
async def promo_list_command(update, context):
    rows = Promo.list()
    text = "🎁 **أكواد الهدايا/الخصم**\n" + ("\n".join(f"`{c}` {Promo.KINDS[k]}={v} | {u}/{m or '∞'} | {'✅' if a else '❌'}" for c, k, v, m, u, _e, a in rows) or "لا يوجد")
    await _safe_reply(update.effective_message, text)


@admin_cmd('codes')
async def promo_off_command(update, context):
    ok = bool(context.args) and Promo.deactivate(context.args[0])
    await _safe_reply(update.effective_message, "✅ تم التعطيل." if ok else "❌ غير موجود.")


@admin_cmd('system')
async def health_command(update, context):
    await _safe_reply(update.effective_message, "🩺 **حالة النظام**\n━━━━━━━━━━━━━━━━━━\n" + await system_health())


@admin_cmd('system')
async def backup_command(update, context):
    ok, m = await send_backup(context.bot)
    await _safe_reply(update.effective_message, ("✅ " if ok else "⚠️ ") + m)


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


async def migrate_command(update, context):
    if not Admins.is_owner(update.effective_user.id):
        return
    dsn = os.environ.get('DATABASE_URL')
    if not dsn:
        await _safe_reply(update.effective_message, "❌ اضبط DATABASE_URL (postgresql://...) وثبّت psycopg2-binary.")
        return
    try:
        rep = await asyncio.get_running_loop().run_in_executor(None, migrate_to_postgres, dsn)
        audit(update.effective_user.id, 'migrate_pg', '', f"{len(rep)} tables")
        await _safe_reply(update.effective_message, "✅ تم النسخ إلى PostgreSQL:\n" + "\n".join(rep) + "\n\nℹ️ البوت ما زال يعمل على SQLite؛ هذا ترحيل للبيانات.")
    except Exception as e:
        await _safe_reply(update.effective_message, f"❌ {str(e)[:300]}")


# ============================================
# واجهة الأدمن: أعلام الميزات / الاعتماد / الجدولة / الأداء (ميزات 56 و50 و55 و45)
# ============================================
def flags_menu():
    rows = Flags.list()
    text = "🚩 **أعلام الميزات**\n━━━━━━━━━━━━━━━━━━\n" + "\n".join(
        f"{'✅' if f['enabled'] else '❌'} {f['label']} — {f['plans']} — {f['rollout']}%" + (f" — استثناءات {f['overrides']}" if f['overrides'] else '')
        for f in rows) + "\n\nالأدمن يرى كل الميزات دائماً. اضغط ميزة لتعديلها."
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(f"{'✅' if f['enabled'] else '❌'} {f['label']}", callback_data=f"admin_flag_{f['key']}")] for f in rows])
    return text, kb


def flag_card(key):
    f = Flags.get(key)
    if not f:
        return None
    cur = Flags.plans_set(f['plans'])
    text = (f"🚩 **{FLAG_DEFS[key][0]}** (`{key}`)\nالحالة: {'✅ مفعّلة' if f['enabled'] else '❌ متوقفة'}\n"
            f"الباقات: `{f['plans'] or 'لا شيء'}`\nنسبة الطرح: {f['rollout']}%\n\n"
            f"الترتيب: استثناء المستخدم ← التفعيل العام ← الباقة ← نسبة الطرح.")
    rows = [[InlineKeyboardButton("❌ إيقاف" if f['enabled'] else "✅ تفعيل", callback_data=f"admin_flagt_{key}")],
            [InlineKeyboardButton(("✅ " if p in cur else "▫️ ") + p, callback_data=f"admin_flagp_{key}_{p}") for p in ALL_PLAN_KEYS],
            [InlineKeyboardButton(f"{'●' if f['rollout'] == n else ''}{n}%", callback_data=f"admin_flagr_{key}_{n}") for n in (0, 10, 25, 50, 100)],
            [InlineKeyboardButton("👤 استثناء مستخدم", callback_data=f"admin_flagu_{key}")],
            [InlineKeyboardButton("🔙 رجوع", callback_data="admin_flags")]]
    return text, InlineKeyboardMarkup(rows)


async def show_flag_card(msg, key):
    card = flag_card(key)
    if not card:
        await _safe_reply(msg, "❌ ميزة غير معروفة.")
        return
    if not await _safe_edit(msg, card[0], reply_markup=card[1]):
        await _safe_reply(msg, card[0], reply_markup=card[1])


async def pub_callback(update, context, data):
    """pub_ok_<id> / pub_no_<id>: اعتماد أو رفض نشر توصية بالقناة"""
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
    else:
        if PendingPosts.decide(pid, uid, 'rejected'):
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


def bc_menu_templates():
    return Broadcasts.templates()[:6]


async def show_bc_list(msg):
    rows = Broadcasts.list_pending()
    if not rows:
        await _safe_reply(msg, "لا توجد إذاعات مجدولة.")
        return
    for bid, run_at, aud, text, photo, _b, _by in rows[:10]:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🗑 إلغاء", callback_data=f"bc_cancel_{bid}")]])
        await _safe_reply(msg, f"⏰ #{bid} — {run_at[:16]} UTC — {dict(BC_AUD).get(aud, aud)}\n{(text or '(صورة)')[:300]}", reply_markup=kb)


async def show_bc_templates(msg):
    tpls = Broadcasts.templates()
    text = "🧩 **قوالب الإذاعة**\n" + "\n".join(f"• `{k}` — {t}" for k, t, _b in tpls)
    rows = [[InlineKeyboardButton(f"✏️ {t}", callback_data=f"bc_tedit_{k}"), InlineKeyboardButton("🗑", callback_data=f"bc_tdel_{k}")] for k, t, _b in tpls]
    rows.append([InlineKeyboardButton("➕ قالب جديد", callback_data="bc_tnew")])
    await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup(rows))


# ============================================
# أوامر إضافية
# ============================================
@admin_cmd('settings')
async def flag_command(update, context):
    """/flag <key> on|off | rollout N | plans a,b|all | user <id> allow|deny|clear"""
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


@admin_cmd('stats')
async def models_perf_command(update, context):
    await _safe_reply(update.effective_message, perf_text())


@admin_cmd('approve')
async def pending_command(update, context):
    await show_pending(update.effective_message)


# ============================================
# مهام إضافية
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
            and SystemSettings.get('last_channel_report_day') != utc_day()):
        SystemSettings.set('last_channel_report_day', utc_day())
        rep = build_channel_report(24)
        channel = ChannelSettings.get('main')
        if rep and channel:
            try:
                for ch in split_text(rep):
                    await _send(context.bot, channel, ch)
            except Exception as e:
                log.warning("channel report: %s", e)


# ============================================
# المهام الدورية (ميزات 38 و39 و44 و58)
# ============================================
async def daily_backup_job(context: ContextTypes.DEFAULT_TYPE):
    ok, m = await send_backup(context.bot)
    if not ok:
        await notify_admins(context.bot, f"⚠️ **النسخ الاحتياطي اليومي:** {m}", perm='system')


async def job_expiry(context):
    now = datetime.now()
    msgs = []
    with db_conn(SUB_DB) as c:
        for sid, uid in c.execute("SELECT id, user_id FROM active_subscriptions WHERE is_active=1 AND end_date IS NOT NULL AND end_date < ? AND COALESCE(notified_end,0)=0", (now.isoformat(),)).fetchall():
            c.execute("UPDATE active_subscriptions SET is_active=0, notified_end=1 WHERE id=?", (sid,))
            msgs.append((uid, 'expired', None, None, None))
        for stage, hrs, flags in (('expiry_1d', 24, "notified_1d=1, notified_3d=1"), ('expiry_3d', 72, "notified_3d=1")):
            col = 'notified_1d' if stage == 'expiry_1d' else 'notified_3d'
            rows = c.execute(f"SELECT id, user_id, subscription_name, end_date FROM active_subscriptions WHERE is_active=1 AND end_date IS NOT NULL AND end_date > ? AND end_date <= ? AND COALESCE({col},0)=0",
                             (now.isoformat(), (now + timedelta(hours=hrs)).isoformat())).fetchall()
            for sid, uid, name, end in rows:
                c.execute(f"UPDATE active_subscriptions SET {flags} WHERE id=?", (sid,))
                left = max(1, int((datetime.fromisoformat(end) - now).total_seconds() / 3600))
                msgs.append((uid, stage, name, left, end[:16].replace('T', ' ')))
        c.commit()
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
    if now.hour == SystemSettings.get('daily_report_hour_utc', 18) and SystemSettings.get('last_report_day') != utc_day():
        SystemSettings.set('last_report_day', utc_day())
        await notify_admins(context.bot, "🗓 **التقرير اليومي**\n\n" + build_report(), perm='stats')


async def on_error(update, context):
    err = context.error
    if isinstance(err, NetworkError):   # يشمل TimedOut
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
# لوحة الويب (Flask) — مستخدمون/أكواد/إعدادات/إشارات
# ============================================
app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE') == '1')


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


def tg_send(chat_id, text, html_mode=False):
    try:
        payload = {'chat_id': chat_id, 'text': md_to_html(text) if html_mode else text}
        if html_mode:
            payload['parse_mode'] = 'HTML'
        requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage", json=payload, timeout=10)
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
<div class="card st">إيراد تقديري 7 أيام<b>{{ rev7 }}</b></div>
<div class="card st">منشورات بانتظار الاعتماد<b>{{ pending|length }}</b></div></div>
<div class="g2c">
<div class="card"><h3>👥 مستخدمون جدد/يوم</h3>{{ ch_users|safe }}</div>
<div class="card"><h3>📈 التحليلات والتوصيات/يوم</h3>{{ ch_sig|safe }}</div>
<div class="card"><h3>🎯 رابحة وخاسرة/يوم</h3>{{ ch_wl|safe }}</div>
<div class="card"><h3>💰 إيراد تقديري/يوم</h3>{{ ch_rev|safe }}</div>
<div class="card"><h3>🟢 مستخدمون نشطون/يوم</h3>{{ ch_act|safe }}</div></div>
{% if pending %}<div class="card"><h3>📝 بانتظار الاعتماد</h3><div class="tw"><table><tr><th>#</th><th>النص</th><th>وقت</th><th></th></tr>
{% for p in pending %}<tr><td>{{ p[0] }}</td><td style="white-space:pre-wrap">{{ p[2][:300] }}</td><td>{{ p[3][:16] }}</td><td>
<form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="pid" value="{{ p[0] }}">
<button name="action" value="pub_ok">✅ نشر</button><button class="g2" name="action" value="pub_no">❌ رفض</button></form></td></tr>{% endfor %}</table></div></div>{% endif %}
{% elif tab=='users' %}
<div class="g"><div class="card st">المستخدمون<b>{{ stats.total_users }}</b></div><div class="card st">نشطون<b>{{ stats.active_users }}</b></div>
<div class="card st">محظورون<b>{{ stats.blocked_users }}</b></div><div class="card st">إشارات<b>{{ sig.total }}</b>نجاح {{ sig.winrate }}</div></div>
<div class="card"><form method="GET"><input type="hidden" name="tab" value="users"><input name="q" value="{{ q }}" placeholder="بحث: ID / username / اسم"><button>🔍</button></form>
<div class="tw"><table><tr><th>ID</th><th>User</th><th>الباقة</th><th>ينتهي</th><th>حالة</th><th>إجراءات</th></tr>
{% for u in users %}<tr><td>{{ u[0] }}</td><td>{{ u[1] or u[2] or '—' }}</td><td>{{ (u[8] or '') ~ ' ' ~ (u[6] or '—') }}</td><td>{{ (u[7] or '')[:16] or ('∞' if u[6] else '—') }}</td><td>{{ '🚫' if u[5] else '✅' }}</td>
<td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="uid" value="{{ u[0] }}">
<select name="plan"><option>basic</option><option selected>pro</option><option>vip</option></select>
<select name="stype">{% for t in types %}<option value="{{ t }}">{{ t }}</option>{% endfor %}</select>
<button name="action" value="add_sub">➕</button><button class="g2" name="action" value="revoke">إلغاء</button>
<button class="g2" name="action" value="{{ 'unblock' if u[5] else 'block' }}">{{ 'فك' if u[5] else 'حظر' }}</button></form></td></tr>{% endfor %}</table></div></div>
<div class="card"><h3>⭐ تعديل نقاط</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input name="uid" placeholder="ID" required><input name="delta" placeholder="+50 / -20" required><button name="action" value="points">تطبيق</button></form></div>
{% elif tab=='codes' %}
<div class="card"><h3>➕ توليد أكواد</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<select name="plan"><option>basic</option><option selected>pro</option><option>vip</option></select>
<select name="stype">{% for t in types %}<option value="{{ t }}">{{ t }}</option>{% endfor %}</select>
<input type="number" name="count" value="1" min="1" max="200" style="width:80px"><input type="number" name="days" placeholder="صلاحية (أيام)" style="width:130px">
<button name="action" value="gen">توليد</button></form></div>
<div class="card"><h3>📋 المتاحة ({{ codes.available }} / الكل {{ codes.total }})</h3><div class="tw"><table><tr><th>الكود</th><th>الباقة</th><th>النوع</th><th>تاريخ</th><th></th></tr>
{% for c in unused %}<tr><td><code>{{ c[0] }}</code></td><td>{{ c[5] }}</td><td>{{ c[1] }}</td><td>{{ (c[3] or '')[:16] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="code" value="{{ c[0] }}"><button class="g2" name="action" value="disable_code">تعطيل</button></form></td></tr>{% endfor %}</table></div></div>
{% elif tab=='models' %}
<div class="card"><h3>🧠 أداء النماذج والبروميتات — {{ perf.total }} إشارة محسومة</h3>
<p>تُنسب الإشارة للنموذج الذي صوّت لنفس القرار النهائي. النتيجة: التقييم الآلي ثم ضغطة المستخدم. عيّنات صغيرة (n&lt;30) لا تُعتمد.</p>
{% if perf.latency %}<p>⏱ {% for m,ms in perf.latency.items() %}{{ m }}: {{ ms }}ms &nbsp; {% endfor %}</p>{% endif %}</div>
{% for dim,title in [('model','🤖 النماذج'),('model×asset','🤖×💎 نموذج × أصل'),('asset','💎 الأصول'),('frame','⏱ الفريمات'),('session','🌍 الجلسات'),('mode','🛡 الوضع'),('kind','📊 النوع'),('prompt','🧪 البروميت')] %}
<div class="card"><h3>{{ title }}</h3><div class="tw"><table><tr><th>المفتاح</th><th>n</th><th>✅</th><th>❌</th><th>النسبة</th></tr>
{% for r in perf[dim][:15] %}<tr><td>{{ r[0] }}</td><td>{{ r[1] }}</td><td>{{ r[2] }}</td><td>{{ r[3] }}</td><td>{{ r[4] }}</td></tr>{% endfor %}</table></div></div>{% endfor %}
{% elif tab=='flags' %}
<div class="card"><h3>🚩 أعلام الميزات</h3><p>الترتيب: استثناء المستخدم ← التفعيل العام ← الباقة ← نسبة الطرح. الأدمن يرى كل شيء.</p>
{% for f in flags %}<div class="fl"><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="key" value="{{ f.key }}">
<b>{{ f.label }}</b> <code>{{ f.key }}</code> &nbsp;
<select name="enabled"><option value="1" {{ 'selected' if f.enabled }}>✅ مفعّلة</option><option value="0" {{ 'selected' if not f.enabled }}>❌ متوقفة</option></select>
<input name="plans" value="{{ f.plans }}" title="all أو basic,pro,vip,trial" style="width:170px">
<input name="rollout" type="number" min="0" max="100" value="{{ f.rollout }}" style="width:70px">% &nbsp;استثناءات: {{ f.overrides }}
<button name="action" value="set_flag">حفظ</button></form></div>{% endfor %}</div>
<div class="card"><h3>👤 استثناء مستخدم</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<select name="key">{% for f in flags %}<option value="{{ f.key }}">{{ f.key }}</option>{% endfor %}</select><input name="uid" placeholder="ID" required>
<select name="state"><option>allow</option><option>deny</option><option>clear</option></select><button name="action" value="flag_user">تطبيق</button></form></div>
{% elif tab=='broadcast' %}
<div class="card"><h3>⏰ جدولة إذاعة</h3><form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}">
<select name="aud">{% for a,l in auds %}<option value="{{ a }}">{{ l }}</option>{% endfor %}</select>
<input name="when" placeholder="+30m أو 21:30 أو 2026-12-01 18:00" required style="width:260px"><input name="tz" value="UTC" style="width:140px" title="المنطقة الزمنية">
<br><textarea name="text" rows="5" style="width:100%;margin:8px 0" required placeholder="نص الإذاعة (يدعم **غامق**). أضف أزرار بأسطر: [النص|https://رابط]"></textarea>
<button name="action" value="sched_add">جدولة</button></form></div>
<div class="card"><h3>📋 المجدولة</h3><div class="tw"><table><tr><th>#</th><th>UTC</th><th>الفئة</th><th>النص</th><th></th></tr>
{% for b in sched %}<tr><td>{{ b[0] }}</td><td>{{ b[1][:16] }}</td><td>{{ b[2] }}</td><td>{{ (b[3] or '(صورة)')[:120] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="bid" value="{{ b[0] }}"><button class="g2" name="action" value="sched_cancel">إلغاء</button></form></td></tr>{% endfor %}</table></div></div>
<div class="card"><h3>🧩 القوالب</h3>{% for k,t,body in tpls %}<form method="POST" action="{{ url_for('act') }}" class="fl" style="display:block"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="key" value="{{ k }}">
<code>{{ k }}</code> <input name="title" value="{{ t }}"><br><textarea name="body" rows="3" style="width:100%;margin:6px 0">{{ body }}</textarea>
<button name="action" value="tpl_save">حفظ</button> <button class="g2" name="action" value="tpl_del">حذف</button></form>{% endfor %}
<form method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><h4>➕ قالب جديد</h4><input name="key" placeholder="مفتاح a-z0-9_" required><input name="title" placeholder="العنوان"><br>
<textarea name="body" rows="3" style="width:100%;margin:6px 0" placeholder="النص" required></textarea><button name="action" value="tpl_save">إضافة</button></form></div>
{% elif tab=='settings' %}
<div class="card"><h3>⚙️ إعدادات النظام</h3><div class="tw"><table>{% for k,m in meta %}<tr><td>{{ m[1] }}</td><td><form class="i" method="POST" action="{{ url_for('act') }}"><input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="key" value="{{ k }}">
{% if m[0]=='bool' %}<select name="value"><option value="1" {{ 'selected' if vals[k]==1 }}>✅</option><option value="0" {{ 'selected' if vals[k]==0 }}>❌</option></select>{% else %}<input name="value" value="{{ vals[k] }}" style="width:260px">{% endif %}
<button name="action" value="set_setting">حفظ</button></form></td></tr>{% endfor %}</table></div></div>
{% else %}
<div class="card"><h3>📈 آخر الإشارات</h3><div class="tw"><table><tr><th>#</th><th>User</th><th>الأصل</th><th>القرار</th><th>ثقة</th><th>اتفاق</th><th>نتيجة</th><th>وقت</th></tr>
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
        signals = c.execute("SELECT id, user_id, symbol, decision, confidence, agreement, COALESCE(auto_result, result), created_at FROM signals ORDER BY id DESC LIMIT 50").fetchall()
    extra = {'pending': [], 'perf': {'total': 0, 'latency': {}}, 'flags': [], 'sched': [], 'tpls': []}
    if tab == 'dashboard':
        ts = stats_timeseries(30)
        extra.update(ch_users=svg_bars(ts['dates'], ts['new_users']),
                     ch_sig=svg_line(ts['dates'], [('تحليلات', ts['analyses'], '#4ecca3'), ('توصيات', ts['recs'], '#e94560')]),
                     ch_wl=svg_line(ts['dates'], [('رابحة', ts['wins'], '#4ecca3'), ('خاسرة', ts['losses'], '#e94560')]),
                     ch_rev=svg_bars(ts['dates'], ts['revenue'], '#f5a623'), ch_act=svg_bars(ts['dates'], ts['active'], '#3b82f6'),
                     rev7=sum(ts['revenue'][-7:]), pending=PendingPosts.list_pending())
    elif tab == 'models':
        extra['perf'] = model_performance()
    elif tab == 'flags':
        extra['flags'] = Flags.list()
    elif tab == 'broadcast':
        extra.update(sched=Broadcasts.list_pending(), tpls=Broadcasts.templates())
    codes_new = session.pop('codes_new', None)
    return render_template_string(
        PANEL_HTML, v=VERSION, tab=tab, q=q, users=users, signals=signals, stats=SubscriptionSystem.get_stats(),
        codes=ActivationCodes.get_stats(), unused=ActivationCodes.list_codes(100), sig=SignalStore.stats(), auds=BC_AUD,
        meta=list(SETTINGS_META.items()), vals={k: SystemSettings.get(k) for k in SETTINGS_META}, types=list(SUBSCRIPTION_TYPES),
        tabs=[('dashboard', '📊 اللوحة'), ('users', '👥 المستخدمون'), ('codes', '🎫 الأكواد'), ('broadcast', '📨 الإذاعة'),
              ('flags', '🚩 الأعلام'), ('models', '🧠 الأداء'), ('settings', '⚙️ الإعدادات'), ('signals', '📈 الإشارات')],
        message=request.args.get('message'), error=request.args.get('error'), csrf=session.get('csrf', ''), codes_new=codes_new, **extra)


@app.route('/admin/api/stats')
@login_required
def api_stats():
    from flask import jsonify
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
            msg = f"تمت إضافة {res['name']}" if ok else None
            err = None if ok else str(res)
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
        elif a == 'set_flag':
            tab = 'flags'
            plans = f.get('plans', 'all').strip().lower() or 'all'
            if plans != 'all':
                plans = ','.join(p for p in plans.split(',') if p in ALL_PLAN_KEYS)
            Flags.set(f['key'], enabled=f.get('enabled') == '1', plans=plans, rollout=int(f.get('rollout') or 100))
            audit(0, 'web_flag', f['key'], f"{f.get('enabled')} {plans} {f.get('rollout')}")
            msg = "تم حفظ العلم"
        elif a == 'flag_user':
            tab = 'flags'
            ok = Flags.set_user(f['key'], int(f['uid']), f['state'])
            msg, err = ("تم", None) if ok else (None, "فشل")
        elif a == 'sched_add':
            tab = 'broadcast'
            when = parse_when(f['when'], f.get('tz') or 'UTC')
            body, btns = parse_buttons(f['text'])
            if when is None or when <= datetime.now(timezone.utc).replace(tzinfo=None) or not body:
                err = "وقت غير صالح/في الماضي أو نص فارغ"
            else:
                bid = Broadcasts.schedule(when, f['aud'], body, None, btns, ADMIN_ID)
                audit(0, 'web_bc_schedule', bid, when.isoformat())
                msg = f"جُدولت الإذاعة #{bid} على {when.strftime('%Y-%m-%d %H:%M')} UTC"
        elif a == 'sched_cancel':
            tab = 'broadcast'
            msg = "أُلغيت" if Broadcasts.cancel(int(f['bid'])) else None
            err = None if msg else "غير موجودة"
        elif a == 'tpl_save':
            tab = 'broadcast'
            ok = Broadcasts.save_template(f['key'].strip().lower(), f.get('title', ''), f['body'])
            msg, err = ("تم حفظ القالب", None) if ok else (None, "مفتاح/نص غير صالح")
        elif a == 'tpl_del':
            tab = 'broadcast'
            Broadcasts.delete_template(f['key'])
            msg = "حُذف القالب"
        elif a in ('pub_ok', 'pub_no'):
            tab = 'dashboard'
            pid = int(f['pid'])
            if a == 'pub_ok':
                post = PendingPosts.get(pid)
                channel = ChannelSettings.get('main')
                if post and channel and PendingPosts.decide(pid, 0, 'approved'):
                    for part in split_text(post['text']):
                        tg_send(channel, part, html_mode=True)
                    SignalStore.mark_posted(post['signal_id'])
                    audit(0, 'web_approve_post', pid)
                    msg = "تم النشر"
                else:
                    err = "سبق البتّ أو انتهت المهلة أو لا توجد قناة"
            else:
                PendingPosts.decide(pid, 0, 'rejected')
                msg = "رُفضت"
    except (KeyError, ValueError, TypeError) as e:
        err = f"خطأ في المدخلات: {e}"
    return redirect(url_for('panel', tab=tab, message=msg, error=err))


# ============================================
# التشغيل
# ============================================
async def post_init(application: Application):
    jq = application.job_queue
    if jq:
        jq.run_daily(daily_backup_job, time=datetime.strptime("03:00", "%H:%M").time().replace(tzinfo=timezone.utc))
        jq.run_repeating(hourly_job, interval=3600, first=90)
        jq.run_repeating(housekeeping_job, interval=600, first=120)
        jq.run_repeating(scheduled_bc_job, interval=60, first=30)
        log.info("✅ Job queue ready")
    else:
        log.warning("JobQueue غير متاح: ثبّت python-telegram-bot[job-queue] لتفعيل التذكيرات والتقارير والنسخ.")


async def main_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ''
    if not data.startswith('res_'):
        try:
            await q.answer()
        except Exception:
            pass
    if await user_callback(update, context, data):
        return
    if data.startswith(('admin_', 'bc_', 'pub_')):
        await admin_callback(update, context, data)


def build_application():
    application = Application.builder().token(TOKEN).concurrent_updates(True).post_init(post_init).build()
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
            ANALYZE_CAT: [MessageHandler(text, handle_analyze_cat)],
            ANALYZE_ASSET: [MessageHandler(text, handle_analyze_asset)],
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
        fallbacks=[CommandHandler("start", start), CommandHandler("cancel", cancel_command),
                   CommandHandler("stop", stop_command), CommandHandler("activate", activate_command), calc_cb],
    )
    application.add_handler(TypeHandler(Update, gate), group=-2)
    application.add_handler(MessageHandler((filters.TEXT | filters.PHOTO) & ~filters.COMMAND, admin_awaiting_router), group=-1)
    application.add_handler(conv)
    application.add_handler(CallbackQueryHandler(main_callback))

    cmds = [("admin", start_admin_cmd), ("reply", reply_command), ("set_conf", set_conf_command), ("set_price", set_price_command),
            ("add_sub", add_sub_command), ("extend", extend_command), ("gen_code", gen_code_command), ("del_code", del_code_command),
            ("add_admin", add_admin_command), ("del_admin", del_admin_command), ("promo_new", promo_new_command),
            ("promo_list", promo_list_command), ("flag", flag_command), ("models_perf", models_perf_command), ("pending", pending_command), ("promo_off", promo_off_command), ("health", health_command),
            ("backup", backup_command), ("maintenance", maintenance_command), ("find", find_command),
            ("report", report_command), ("migrate_pg", migrate_command), ("account", account_command),
            ("referral", referral_command), ("promo", promo_command), ("top", top_command)]
    for name, fn in cmds:
        application.add_handler(CommandHandler(name, fn))
    application.add_error_handler(on_error)
    return application


async def start_admin_cmd(update, context):
    if Admins.is_admin(update.effective_user.id):
        await start_admin(update, context)


def run_flask():
    port = int(os.environ.get('PORT', 5000))
    log.info("🌐 Flask على المنفذ %s", port)
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False, threaded=True)


def main():
    if len(sys.argv) >= 4 and sys.argv[1] == '--decrypt':
        pw = os.environ.get('BACKUP_PASSPHRASE') or input("Passphrase: ")
        with open(sys.argv[2], 'rb') as f:
            data = decrypt_bytes(f.read(), pw)
        with open(sys.argv[3], 'wb') as f:
            f.write(data)
        print("✅ تم فك التشفير →", sys.argv[3])
        return
    init_all_dbs()
    application = build_application()
    threading.Thread(target=run_flask, daemon=True).start()
    log.info("🚀 Bot + Flask started V%s", VERSION)
    application.run_polling(drop_pending_updates=True)


if __name__ == '__main__':
    main()
