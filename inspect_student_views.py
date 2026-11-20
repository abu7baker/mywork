import tempfile
import time
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

def run():
    temp_dir = tempfile.mkdtemp()
    options = Options()
    options.add_argument('--headless=new')
    options.add_argument('--disable-gpu')
    options.add_argument('--no-sandbox')
    options.add_argument(f'--user-data-dir={temp_dir}')
    service = Service(r'D:\العمل\chromedriver.exe')

    driver = webdriver.Chrome(service=service, options=options)
    try:
        driver.get('https://platform.jazanu.edu.sa/login')
        wait = WebDriverWait(driver, 15)
        
        # Click ID login
        radio = wait.until(EC.element_to_be_clickable((By.ID, 'login_id')))
        driver.execute_script('arguments[0].click();', radio)
        time.sleep(0.5)
        
        # Enter National ID and Password
        user_input = wait.until(EC.visibility_of_element_located((By.ID, 'national_id')))
        user_input.send_keys('1125102010')
        pass_input = wait.until(EC.visibility_of_element_located((By.ID, 'password')))
        pass_input.send_keys('1125102010')
        
        submit = wait.until(EC.element_to_be_clickable((By.XPATH, '//button[@type="submit"]')))
        driver.execute_script('arguments[0].click();', submit)
        time.sleep(4)
        print('Logged in URL:', driver.current_url)
        
        # 1. Visit /platform
        driver.get('https://platform.jazanu.edu.sa/platform')
        time.sleep(4)
        print('Platform URL:', driver.current_url)
        driver.save_screenshot(r'D:\العمل\debug_logs\student_platform_page.png')
        with open(r'D:\العمل\debug_logs\student_platform_page.html', 'w', encoding='utf-8') as f:
            f.write(driver.page_source)
        
        # 2. Visit /profile
        driver.get('https://platform.jazanu.edu.sa/profile')
        time.sleep(4)
        print('Profile URL:', driver.current_url)
        driver.save_screenshot(r'D:\العمل\debug_logs\student_profile_page.png')
        with open(r'D:\العمل\debug_logs\student_profile_page.html', 'w', encoding='utf-8') as f:
            f.write(driver.page_source)

    finally:
        driver.quit()

if __name__ == '__main__':
    run()
