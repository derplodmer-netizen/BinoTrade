"""Render the Telegram bot banners (backend/app/bot/assets/*.png) from SVG.

Style matches the Mini App: deep-space navy, electric-blue glow, sparse stars, glassy 3D bars.
Run: python3 tools/make_bot_banners.py  (needs rsvg-convert and the Inter font).
"""
import random
import subprocess
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "backend" / "app" / "bot" / "assets"
W, H = 1280, 640

BANNERS = {
    "welcome": ("Сигналы на опционы", "Направление, время входа и закрытия —", "за пару секунд прямо в Telegram", "up"),
    "register": ("Открой доступ", "Регистрация в Binodex по нашей ссылке", "и подключение аккаунта за 2 минуты", "key"),
    "help": ("Команды бота", "Главное меню, поддержка", "и экстренная остановка торговли", "list"),
    "support": ("Поддержка", "Пиши в Telegram — поможем", "с подключением, токенами и сигналами", "chat"),
    "stop": ("Торговля на паузе", "Все автоматические сессии остановлены.", "Включить снова можно в профиле", "stop"),
}


def stars(seed: int) -> str:
    rnd = random.Random(seed)
    out = []
    for _ in range(70):
        x, y = rnd.uniform(0, W), rnd.uniform(0, H)
        r = rnd.choice([0.8, 1.0, 1.2, 1.6, 2.2])
        o = rnd.uniform(0.15, 0.7)
        out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r}" fill="#CFE0FF" opacity="{o:.2f}"/>')
    return "".join(out)


def bars() -> str:
    # three glossy blue bars on a slab, like a 3D growth chart
    parts = ['<g transform="translate(890,150)">',
             '<rect x="-20" y="330" width="360" height="46" rx="18" fill="url(#slab)"/>',
             '<rect x="-20" y="330" width="360" height="10" rx="5" fill="#9CC0FF" opacity=".35"/>']
    for i, h in enumerate((150, 230, 320)):
        x = 30 + i * 100
        y = 335 - h
        parts.append(f'<rect x="{x}" y="{y}" width="72" height="{h}" rx="16" fill="url(#bar)"/>')
        parts.append(f'<rect x="{x + 8}" y="{y + 8}" width="14" height="{h - 24}" rx="7" fill="#FFFFFF" opacity=".22"/>')
    parts.append("</g>")
    return "".join(parts)


ICONS = {
    "up": '<path d="M-26 22 L0 -24 L26 22" fill="none" stroke="#fff" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>',
    "key": '<circle cx="-10" cy="-6" r="16" fill="none" stroke="#fff" stroke-width="9"/><path d="M4 8 L26 30 M16 20 L24 12" stroke="#fff" stroke-width="9" stroke-linecap="round"/>',
    "list": '<path d="M-24 -18 H24 M-24 0 H24 M-24 18 H10" stroke="#fff" stroke-width="9" stroke-linecap="round"/>',
    "chat": '<path d="M-28 -20 h56 a8 8 0 0 1 8 8 v26 a8 8 0 0 1 -8 8 h-30 l-18 14 v-14 h-8 a8 8 0 0 1 -8 -8 v-26 a8 8 0 0 1 8 -8 z" fill="none" stroke="#fff" stroke-width="8" stroke-linejoin="round"/>',
    "stop": '<rect x="-20" y="-20" width="40" height="40" rx="8" fill="#fff"/>',
}


def svg(title: str, l1: str, l2: str, icon: str, seed: int) -> str:
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs>
  <radialGradient id="glow" cx="72%" cy="38%" r="60%"><stop offset="0" stop-color="#3D7BFF" stop-opacity=".55"/>
    <stop offset=".45" stop-color="#2557D6" stop-opacity=".18"/><stop offset="1" stop-color="#04060C" stop-opacity="0"/></radialGradient>
  <radialGradient id="glow2" cx="10%" cy="0%" r="55%"><stop offset="0" stop-color="#3D7BFF" stop-opacity=".25"/>
    <stop offset="1" stop-color="#04060C" stop-opacity="0"/></radialGradient>
  <linearGradient id="bar" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#7FAEFF"/><stop offset=".55" stop-color="#3D7BFF"/>
    <stop offset="1" stop-color="#1E46B8"/></linearGradient>
  <linearGradient id="slab" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#4F86FF"/><stop offset="1" stop-color="#1B3E9E"/></linearGradient>
  <linearGradient id="badge" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#6FA3FF"/><stop offset="1" stop-color="#2453D9"/></linearGradient>
  <filter id="soft" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="28"/></filter>
</defs>
<rect width="{W}" height="{H}" fill="#04060C"/>
<rect width="{W}" height="{H}" fill="url(#glow2)"/>
<rect width="{W}" height="{H}" fill="url(#glow)"/>
{stars(seed)}
<ellipse cx="1060" cy="500" rx="230" ry="40" fill="#3D7BFF" opacity=".45" filter="url(#soft)"/>
{bars()}
<g transform="translate(96,96)">
  <rect width="56" height="56" rx="16" fill="url(#badge)"/>
  <g transform="translate(28,28) scale(.62)">{ICONS["up"]}</g>
  <text x="76" y="38" font-family="Inter" font-weight="800" font-size="30" fill="#F2F5FF">BinoTrade</text>
</g>
<g transform="translate(96,0)">
  <g transform="translate(36,262)"><circle r="36" fill="#3D7BFF" opacity=".18"/><circle r="36" fill="none" stroke="#5B92FF" stroke-opacity=".55" stroke-width="2"/>
    <g transform="scale(.7)">{ICONS[icon]}</g></g>
  <text x="0" y="380" font-family="Inter" font-weight="900" font-size="62" letter-spacing="-1.5" fill="#FFFFFF">{title}</text>
  <text x="0" y="446" font-family="Inter" font-weight="500" font-size="32" fill="#A9B4D6">{l1}</text>
  <text x="0" y="490" font-family="Inter" font-weight="500" font-size="32" fill="#A9B4D6">{l2}</text>
</g>
</svg>'''


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for i, (name, (title, l1, l2, icon)) in enumerate(BANNERS.items()):
        src = OUT / f"{name}.svg"
        src.write_text(svg(title, l1, l2, icon, 7 + i), encoding="utf-8")
        subprocess.run(["rsvg-convert", "-w", str(W), "-h", str(H), "-o", str(OUT / f"{name}.png"), str(src)], check=True)
        src.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
