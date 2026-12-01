#!/usr/bin/env python3
"""Offline structural checks for the SportLive release bundle."""
import ast, re, sys
from pathlib import Path
from html.parser import HTMLParser

root = Path(__file__).resolve().parent
bot = (root / 'SportLive_bot.py').read_text(encoding='utf-8')
html = (root / 'index.html').read_text(encoding='utf-8')
errors = []

def check(name, condition):
    print(('PASS' if condition else 'FAIL') + ' - ' + name)
    if not condition: errors.append(name)

try:
    tree = ast.parse(bot)
    check('Python syntax / AST', True)
except SyntaxError as exc:
    check('Python syntax / AST', False)
    print(exc)
    sys.exit(1)

class Parser(HTMLParser):
    pass
try:
    p = Parser(); p.feed(html); p.close()
    check('HTML parser', True)
except Exception as exc:
    check('HTML parser', False); print(exc)

try:
    teams = ast.literal_eval(re.search(r'^TEAMS\s*=\s*(\[.*?\])', bot, re.M | re.S).group(1))
    team_match = re.search(r"const teamNames=(\[.*?\]);", html, re.S)
    js_teams = ast.literal_eval(team_match.group(1).replace("'", '"'))
    check('Mini App team list matches bot TEAMS', teams == js_teams)
except Exception as exc:
    check('Mini App team list matches bot TEAMS', False); print(exc)

checks = {
    'same-origin live API route': "const LIVE_API_URL = '/api/live'" in html and 'elif path == "/api/live"' in bot,
    'health route': 'elif path == "/health"' in bot,
    'WebApp team data contract': "tg.sendData(JSON.stringify({team}))" in html and 'data.get("team")' in bot,
    'team allowlist validation': 'if team not in TEAMS:' in bot,
    'HLS quality selector': 'hls.levels.findIndex' in html and 'MANIFEST_PARSED' in html,
    'HTTPS stream validation': "u.protocol==='https:'" in html and 'parsed.scheme != "https"' in bot,
    'Football360 fallback': 'https://football360.ir/app' in html,
    'RTL Persian document': '<html lang="fa" dir="rtl">' in html,
    'responsive mobile layout': '@media(max-width:520px)' in html,
    'reduced motion preference': 'prefers-reduced-motion' in html,
    'bot menu live entry': '📺 پخش زنده' in bot,
    'no forced channel join in release': 'joinchat' not in bot and 'عضویت اجباری' not in bot,
}
for name, value in checks.items(): check(name, value)

if errors:
    print(f'\n{len(errors)} checks failed')
    sys.exit(1)
print('\nAll offline release checks passed.')
