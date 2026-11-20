# 🎓 Jazan University LMS Automation Bot

نظام أتمتة شامل لمنصة التعليم الإلكتروني بجامعة جازان — يوفر لوحة تحكم ذكية لإدارة الطلاب والجداول والواجبات والاختبارات والحضور عبر Teams.

---

## 📋 المتطلبات

| الأداة | الإصدار المطلوب | الرابط |
|--------|----------------|--------|
| **Python** | 3.10 أو أحدث | [python.org](https://www.python.org/downloads/) |
| **Google Chrome** | آخر إصدار | [google.com/chrome](https://www.google.com/chrome/) |
| **Git** | أي إصدار | [git-scm.com](https://git-scm.com/) |

> ⚠️ **مهم:** يجب أن يكون إصدار ChromeDriver متطابقاً مع إصدار Chrome المثبت على جهازك — سيتم تحميله تلقائياً عند أول تشغيل.

---

## 🚀 طريقة التثبيت والتشغيل

### الخطوة 1 — تحميل المشروع

```bash
git clone https://github.com/ayman-hack/mywork.git
cd mywork
```

### الخطوة 2 — إنشاء بيئة Python افتراضية (موصى به)

```bash
# Windows
python -m venv .venv
.venv\Scripts\activate

# macOS / Linux
python3 -m venv .venv
source .venv/bin/activate
```

### الخطوة 3 — تثبيت المكتبات المطلوبة

```bash
pip install -r requirements.txt
```

### الخطوة 4 — تشغيل لوحة التحكم

#### الطريقة السريعة (Windows فقط):
```
تشغيل_اللوحة.bat   ← انقر نقراً مزدوجاً
```

#### أو عبر Terminal:
```bash
python -m streamlit run dashboard.py
```

ثم افتح المتصفح على: **http://localhost:8501**

---

## 📁 هيكل المشروع

```
mywork/
│
├── dashboard.py                  # 🖥️  لوحة التحكم الرئيسية (Streamlit)
├── jazan_bot.py                  # 🤖  البوت الأساسي — Selenium automation
├── fast_lms_engine.py            # ⚡  محرك LMS عالي الأداء
│
├── assignment_checker.py         # ✅  فحص حالة الواجبات
├── assignment_downloads.py       # 📥  تحميل ملفات الواجبات
├── assignment_submit_launcher.py # 📤  رفع وتسليم الواجبات
│
├── quiz_checker.py               # 📝  فحص الاختبارات والكويزات
├── fast_teams_attendance.py      # 👥  تسجيل الحضور عبر Teams
├── teams_meeting_helper.py       # 🎥  مساعد اجتماعات Teams
├── teams_profile_launcher.py     # 👤  إدارة بروفايلات Teams
│
├── student_scan.py               # 🔍  مسح بيانات الطلاب
├── student_profiles.py           # 📋  بروفايلات الطلاب
├── report_utils.py               # 📊  أدوات التقارير
├── comprehensive_view.py         # 🗂️  العرض الشامل للبيانات
│
├── requirements.txt              # 📦  المكتبات المطلوبة
├── تشغيل_اللوحة.bat             # ▶️  ملف التشغيل السريع (Windows)
└── README.md                     # 📖  هذا الملف
```

---

## 🔧 ماذا يفعل النظام؟

### 1️⃣ إدارة الطلاب والجداول
- استيراد بيانات الطلاب من ملف Excel
- توزيع الطلاب على الشُعب الأسبوعية تلقائياً
- عرض الجداول بشكل منظم حسب الأيام والمواد

### 2️⃣ فحص الواجبات
- تسجيل دخول تلقائي إلى منصة LMS جامعة جازان
- فحص حالة تسليم الواجبات لكل طالب
- تصدير التقارير بصيغة Excel

### 3️⃣ الاختبارات والكويزات
- مراقبة مواعيد الاختبارات
- فحص حالة أداء الطلاب للكويزات
- تنبيهات عند اقتراب المواعيد النهائية

### 4️⃣ حضور Microsoft Teams
- الانضمام التلقائي لجلسات Teams
- تسجيل حضور الطلاب
- إنشاء تقارير الحضور

### 5️⃣ تحميل ورفع الواجبات
- تحميل ملفات الواجبات المُسلَّمة
- رفع الواجبات بالجملة

---

## 📦 المكتبات المستخدمة

```
pandas>=2.0.0          # معالجة البيانات والملفات
openpyxl>=3.1.0        # قراءة وكتابة ملفات Excel
selenium>=4.20.0       # أتمتة المتصفح
webdriver-manager>=4.0.0  # إدارة ChromeDriver تلقائياً
streamlit>=1.36.0      # واجهة لوحة التحكم
```

---

## 📂 الملفات التي تحتاج توفيرها

البوت يعمل مع ملفات Excel خاصة بك (غير موجودة في المستودع لأسباب الخصوصية):

| الملف | الوصف |
|-------|-------|
| `ابوبكر.xlsx` | ملف بيانات الطلاب والشُعب وكلمات المرور |

> 💡 يمكنك رفع هذا الملف مباشرة من واجهة لوحة التحكم دون الحاجة لوضعه في المجلد يدوياً.

---

## ❓ استكشاف الأخطاء

### مشكلة: ChromeDriver لا يعمل
```bash
pip install --upgrade webdriver-manager
```

### مشكلة: خطأ في الترميز (Encoding)
تأكد من تشغيل Terminal بصيغة UTF-8:
```bash
chcp 65001
```

### مشكلة: Streamlit لا يفتح
```bash
pip install --upgrade streamlit
python -m streamlit run dashboard.py --server.port 8502
```

---

## 📸 لقطات الشاشة

> سيتم إضافتها قريباً.

---

## 🤝 المساهمة

المشروع مفتوح للتطوير. يمكنك:
1. عمل Fork للمستودع
2. إنشاء Branch جديد: `git checkout -b feature/اسم-الميزة`
3. Commit تعديلاتك: `git commit -m "إضافة: وصف التعديل"`
4. Push: `git push origin feature/اسم-الميزة`
5. فتح Pull Request

---

## 📄 الترخيص

هذا المشروع مطور لأغراض أكاديمية — جامعة جازان.
