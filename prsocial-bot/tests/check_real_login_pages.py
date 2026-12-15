import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
from playwright.sync_api import sync_playwright
from prbot.auth import IG_USER_SPECS, IG_PASS_SPECS, _fill_any, PR_EMAIL, PR_PASS, _fill

with sync_playwright() as p:
    b = p.chromium.launch(executable_path='/usr/local/bin/chromium', args=['--no-sandbox','--disable-dev-shm-usage'])
    ctx = b.new_context(locale='ar', viewport={'width':1280,'height':900})
    pg = ctx.new_page()
    pg.goto('https://www.instagram.com/accounts/login/', wait_until='domcontentloaded')
    pg.wait_for_timeout(5000)
    ok_u = _fill_any(pg, IG_USER_SPECS, 'demo_user_test')
    ok_p = _fill_any(pg, IG_PASS_SPECS, 'demo_pass_test')
    vals = pg.evaluate('''() => Array.from(document.querySelectorAll('input')).map(i => (i.getAttribute('name')||i.type) + '=' + (i.type === 'password' ? '***' : i.value))''')
    print('IG username filled:', ok_u, '| password filled:', ok_p)
    print('IG inputs:', vals)
    pg2 = ctx.new_page()
    pg2.goto('https://pr.social/login', wait_until='domcontentloaded')
    pg2.wait_for_timeout(4000)
    ok_e = _fill(pg2, PR_EMAIL, 'demo@pr.social')
    ok_pw = _fill(pg2, PR_PASS, 'demo_pass')
    vals2 = pg2.evaluate('''() => Array.from(document.querySelectorAll('input')).map(i => (i.getAttribute('data-f')||i.type) + '=' + (i.type === 'password' ? '***' : i.value))''')
    print('PR email filled:', ok_e, '| password filled:', ok_pw)
    print('PR inputs:', vals2)
    b.close()
