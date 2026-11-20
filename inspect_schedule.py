"""
فحص صفحة الجدول الدراسي الحقيقية لطالب من الشعبة 8
للتأكد من صحة البيانات المستخرجة (الوقت، اسم المقرر، اليوم)
"""
import tempfile
import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By

def inspect_schedule():
    temp_dir = tempfile.mkdtemp()
    options = Options()
    options.add_argument('--headless=new')
    options.add_argument('--disable-gpu')
    options.add_argument('--no-sandbox')
    options.add_argument(f'--user-data-dir={temp_dir}')
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    service = Service(r'D:\العمل\chromedriver.exe')
    driver = webdriver.Chrome(service=service, options=options)

    try:
        # تسجيل دخول طالب شعبة 8
        driver.get('https://platform.jazanu.edu.sa/login')
        time.sleep(2)

        # النقر على خيار الهوية
        driver.execute_script("document.getElementById('login_id').click();")
        time.sleep(0.5)

        driver.find_element(By.ID, 'national_id').send_keys('1125102010')
        driver.find_element(By.ID, 'password').send_keys('1125102010')

        submit = driver.find_element(By.XPATH, "//button[@type='submit']")
        driver.execute_script("arguments[0].click();", submit)
        time.sleep(5)
        print(f"بعد الدخول URL: {driver.current_url}")

        # الانتقال لصفحة الجدول
        driver.get('https://platform.jazanu.edu.sa/platform/study_schedule')
        time.sleep(5)
        print(f"صفحة الجدول URL: {driver.current_url}")

        # حفظ صورة كاملة
        driver.save_screenshot(r'D:\العمل\debug_logs\real_schedule_full.png')

        # حفظ HTML
        with open(r'D:\العمل\debug_logs\real_schedule_full.html', 'w', encoding='utf-8') as f:
            f.write(driver.page_source)

        # ===================================================
        # تحليل التفصيلي لبنية الصفحة
        # ===================================================
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(driver.page_source, 'html.parser')

        print("\n" + "="*60)
        print("تحليل صفحة الجدول الدراسي")
        print("="*60)

        # 1. عدد الجداول
        tables = soup.find_all('table')
        print(f"\n[1] عدد الجداول (table): {len(tables)}")

        for i, tbl in enumerate(tables):
            print(f"\n  --- جدول {i+1} ---")
            # رؤوس الأعمدة
            headers = [th.get_text(strip=True) for th in tbl.find_all('th')]
            print(f"  الأعمدة: {headers}")
            # أول 3 صفوف
            rows = tbl.find_all('tr')
            print(f"  عدد الصفوف: {len(rows)}")
            for row in rows[:5]:
                cells = [td.get_text(strip=True) for td in row.find_all(['td', 'th'])]
                if cells:
                    print(f"  صف: {cells}")

        # 2. البحث عن بطاقات (cards) إن لم يكن جدول
        cards = soup.find_all(['div', 'li'], class_=lambda c: c and any(
            x in str(c).lower() for x in ['card', 'item', 'lecture', 'schedule', 'course']
        ))
        if cards:
            print(f"\n[2] عدد البطاقات (cards): {len(cards)}")
            for card in cards[:5]:
                print(f"  Card: {card.get_text(strip=True)[:200]}")

        # 3. جميع النصوص التي تحتوي أيام
        print("\n[3] البحث عن نصوص الأيام:")
        days = ['الاحد', 'الاثنين', 'الثلاثاء', 'الاربعاء', 'الخميس', 'Sunday', 'Monday']
        for el in soup.find_all(text=True):
            el_clean = el.strip()
            if any(d in el_clean for d in days) and el_clean:
                parent = el.parent
                print(f"  [{parent.name}] {el_clean[:100]}")

        # 4. عناصر تحتوي وقت (مثل 08:00)
        import re
        print("\n[4] البحث عن أوقات (HH:MM):")
        time_pattern = re.compile(r'\d{1,2}:\d{2}')
        for el in soup.find_all(text=time_pattern):
            parent = el.parent
            print(f"  [{parent.name} class={parent.get('class')}] {el.strip()[:100]}")

        # 5. عناصر تحتوي اسم مقرر
        print("\n[5] البحث عن مقررات:")
        subjects_keywords = ['مقرر', 'مادة', 'كورس', 'course', 'subject']
        for el in soup.find_all(class_=lambda c: c and any(k in str(c).lower() for k in subjects_keywords)):
            print(f"  [{el.name} class={el.get('class')}] {el.get_text(strip=True)[:100]}")

        print("\n" + "="*60)
        print("انتهى التحليل — تحقق من real_schedule_full.png و real_schedule_full.html")
        print("="*60)

    finally:
        driver.quit()

if __name__ == '__main__':
    inspect_schedule()
