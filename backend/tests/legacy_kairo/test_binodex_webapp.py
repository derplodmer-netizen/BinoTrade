"""Static checks of the mini app's BinoDex window (the browser flow is covered by tools/e2e_binodex_ui.py)."""
from __future__ import annotations

import pathlib
import re

from app.api.broker import router

WEBAPP = pathlib.Path(__file__).resolve().parent.parent / "webapp"
JS = (WEBAPP / "app.js").read_text(encoding="utf-8")


def test_frontend_never_uses_browser_storage():
    assert not re.search(r"localStorage|sessionStorage|indexedDB|document\.cookie", JS)


def test_frontend_calls_only_existing_binodex_routes():
    called = set(re.findall(r'"(/api/broker/binodex/[a-z-]+)"', JS))
    existing = {r.path for r in router.routes}
    assert called == {"/api/broker/binodex/status", "/api/broker/binodex/send-code", "/api/broker/binodex/link",
                      "/api/broker/binodex/balance", "/api/broker/binodex/unlink", "/api/broker/binodex/pairs",
                      "/api/broker/binodex/widget-session", "/api/broker/binodex/pay-config",
                      "/api/broker/binodex/demo-topup",
                      "/api/broker/binodex/real"}
    assert called <= existing


def test_frontend_handles_every_backend_error_code():
    backend = (pathlib.Path(__file__).resolve().parent.parent / "app").rglob("*.py")
    codes = set()
    for f in backend:
        src = f.read_text(encoding="utf-8")
        if "binodex" in str(f) or f.name in ("broker.py", "broker_accounts.py"):
            codes |= set(re.findall(r'AccountError\("([a-z_]+)"', src))
            codes |= set(re.findall(r'code, msg = \d+, "([a-z_]+)"', src))
            codes |= set(re.findall(r'"code": "([a-z_]+)"', src))
    # topup_* errors are shown as the server message in a toast (bdx-topup handler), not mapped by code.
    handled = set(re.findall(r'case "([a-z_]+)"', JS)) | {"relink_required", "binodex_rejected", "binodex_error",
                                                         "topup_cooldown", "topup_not_yet", "topup_unavailable"}
    assert codes and codes <= handled, codes - handled


def test_api_helper_keeps_init_data_header():
    assert '"X-Init-Data": tg?.initData || ""' in JS


def test_assets_cache_busted():
    html = (WEBAPP / "index.html").read_text(encoding="utf-8")
    assert "app.js?v=14" in html and "app.css?v=14" in html


def test_forms_do_not_depend_on_browser_form_submission():
    """Sandboxed hosts without allow-forms never fire "submit": buttons and Enter must be handled directly."""
    assert 'document.addEventListener("keydown"' in JS and "runForm(btn.closest" in JS
    assert re.search(r'btn\.type !== "submit"', JS)


def test_app_is_gated_behind_binodex():
    # Without a linked BinoDex account only the start screen is reachable; no Kairo demo button then.
    assert "bdxRequired() && !bdxLinked()" in JS
    assert 'accounts().includes("demo") ? `<button class="intro-demo"' in JS
    assert "if (bdxRequired()) await loadBdxStatus(true);" in JS
    assert 'if (bdxRequired() && S.screen === "onboarding") goHome();' in JS


def test_home_real_tile_and_compact_demo_button():
    # Real account = big tile (balance, deposit, withdraw only); the bot's session stays a compact demo button.
    assert 'data-act="real-open"' in JS and 'class="demo-btn" data-act="wizard"' in JS
    assert "Торговля ботом на реальном счёте пока выключена." in JS     # shown while the server switch is off
    assert 'data-act="real-accept"' in JS and 'id="real-risk"' in JS and 'id="real-series"' in JS


def test_stats_show_only_own_results_and_landing_has_howto_button():
    assert "/api/stats/global" not in JS and "Все пользователи" not in JS
    assert "/api/stats/days" in JS and "period=${p}" in JS
    assert 'data-act="intro-clip"' in JS and 'class="clip-card"' not in JS
