import sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from bs4 import BeautifulSoup

soup = BeautifulSoup(open(r'D:\العمل\debug_logs\real_schedule_full.html', encoding='utf-8'), 'html.parser')

tables = soup.find_all('table')
print(f'عدد الجداول: {len(tables)}')

for i, tbl in enumerate(tables):
    print(f'\n=== جدول {i+1} ===')
    headers = [th.get_text(strip=True) for th in tbl.find_all('th')]
    print(f'الأعمدة (Headers): {headers}')
    rows = tbl.find_all('tr')
    print(f'عدد الصفوف: {len(rows)}')
    for row in rows:
        cells = [td.get_text(strip=True) for td in row.find_all(['td', 'th'])]
        if cells:
            print(f'  صف: {cells}')
