# نشر Obeida Bot V10 (Supabase + Render)

## الملفات
obeida_bot.py · supabase_layer.py · supabase_schema.sql · requirements.txt  (ارفع الأربعة معاً في مستودع GitHub)

## 1) Supabase
1. SQL Editor ▸ الصق `supabase_schema.sql` ▸ Run (مرة واحدة). يجب أن ترى obeida=31 و obeida_sub=3.
2. Project Settings ▸ Database ▸ Connection string ▸ **Pooler** (المنفذ 6543) ▸ انسخه، واستبدل [YOUR-PASSWORD] بكلمة سر القاعدة.

## 2) Render ▸ New Web Service (من المستودع)
- Build Command:  pip install -r requirements.txt
- Start Command:  python obeida_bot.py
- Environment (لا تضع أسراراً في الكود):
    TOKEN=...                 توكن البوت
    API_KEY=...               مفتاح مزوّد الذكاء الاصطناعي   (MISTRAL_URL اختياري)
    DATABASE_URL=postgresql://postgres.xxxx:PASSWORD@aws-0-xxx.pooler.supabase.com:6543/postgres
    ADMIN_ID=6207431030
    ADMIN_PASSWORD=...        كلمة مرور لوحة الويب
    TWELVEDATA_KEY=...        (موصى به) بيانات سوق ثابتة مجانية
- أول تشغيل: يرسل البوت رسالة «تم التحديث ... /start» لكل المستخدمين مرة لكل إصدار (يُعطَّل من إعدادات النظام).

## 3) عدم النوم 24/7
console.cron-job.org ▸ Create cronjob ▸ URL: https://اسم-خدمتك.onrender.com/healthz ▸ كل 5 دقائق ▸ GET.
(البوت يرسل ping ذاتياً كل 4 دقائق أيضاً عبر RENDER_EXTERNAL_URL.)

## 4) بعد التشغيل (من لوحة الأدمن بتيليجرام)
- 📢 القنوات: اربط القناة @ObeidaTrading والمجموعة @engtopwin1 (ضع البوت مشرفاً فيهما).
- ⚙️ إعدادات النظام: عناوين USDT (TRC20/BEP20)، حدود الباقات، التحليلات/الدردشات المجانية (الافتراضي 0).
- 💳 المدفوعات: تأكيد طلبات الشراء. الأسعار: /set_store_price pro daily 3
