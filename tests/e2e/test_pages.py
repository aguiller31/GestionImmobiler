"""Every page of the demo data opens without error, is usable on a phone and passes basic
accessibility checks; a few flows run end to end."""

from __future__ import annotations

import re

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

PAGES = ["/", "/agenda", "/finances", "/finances/tax", "/finances/bank", "/contacts", "/letters", "/documents", "/entities",
         "/settings/account", "/settings/api", "/settings/security", "/status", "/settings/backups", "/settings/privacy",
         "/settings/library", "/settings/calls", "/users", "/imports", "/share"]

# Accessibility basics, in the page: language, names of controls, links and images, unique ids.
A11Y = """() => {
  const problems = [];
  if (!document.documentElement.lang) problems.push('html sans lang');
  if (!document.querySelector('h1')) problems.push('pas de h1');
  const visible = el => !el.closest('[aria-hidden=true]') && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const name = el => (el.getAttribute('aria-label') || el.getAttribute('title') || '').trim()
    || (el.getAttribute('aria-labelledby') || '').split(' ').map(id => document.getElementById(id)?.textContent || '').join('').trim()
    || el.textContent.trim() || [...el.querySelectorAll('img[alt], svg[aria-label]')].map(i => i.alt || i.getAttribute('aria-label')).join('');
  for (const img of document.querySelectorAll('img:not([alt])')) problems.push('image sans alt: ' + img.src);
  for (const el of document.querySelectorAll('a[href], button')) {
    if (visible(el) && !name(el)) problems.push('sans nom: ' + el.outerHTML.slice(0, 120));
  }
  for (const el of document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea')) {
    if (!visible(el)) continue;
    const labelled = el.labels?.length || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.getAttribute('title');
    if (!labelled) problems.push('champ sans étiquette: ' + el.outerHTML.slice(0, 120));
  }
  const ids = {};
  for (const el of document.querySelectorAll('[id]')) ids[el.id] = (ids[el.id] || 0) + 1;
  for (const [id, count] of Object.entries(ids)) if (count > 1) problems.push('id en double: ' + id);
  return problems;
}"""


# Links to files (PDF, exports, downloads): a browser may download them instead of showing a page.
FILE_LINK = re.compile(r"(\.(pdf|csv|zip|ics|txt|json)|/(pdf|download|thumbnail|content|zip|csv))$")


def _property_pages(page) -> list[str]:
    page.goto("/")
    first = page.locator("a[href^='/properties/']").evaluate_all(
        "links => links.map(a => a.getAttribute('href')).filter(h => /^\\/properties\\/\\d+$/.test(h))")[0]
    page.goto(first)
    links = page.locator(f"a[href^='{first}/']").evaluate_all("links => links.map(a => a.getAttribute('href'))")
    paths = {first}
    for href in links:
        path = href.split("#")[0]
        if "?" not in path and not FILE_LINK.search(path):
            paths.add(path)
    return sorted(paths)


def _check(page, path: str) -> list[str]:
    errors: list[str] = []

    def on_page_error(exc):
        errors.append(f"JS: {exc}")

    def on_console(msg):
        if msg.type == "error" and "Failed to load resource" not in msg.text:
            errors.append(f"console: {msg.text}")

    def on_response(res):
        if res.status >= 400 and res.url != page.url:
            errors.append(f"HTTP {res.status}: {res.url}")

    page.on("pageerror", on_page_error)
    page.on("console", on_console)
    page.on("response", on_response)
    try:
        try:
            response = page.goto(path)
        except sync_api.Error as exc:
            if "Download is starting" in str(exc):
                return []  # a file, not a page
            raise
        assert response is not None
        if "text/html" not in response.headers.get("content-type", ""):
            return []
        if response.status >= 400:
            return [f"HTTP {response.status}"]
        page.wait_for_load_state("networkidle")
        return errors + page.evaluate(A11Y)
    finally:
        page.remove_listener("pageerror", on_page_error)
        page.remove_listener("console", on_console)
        page.remove_listener("response", on_response)


def test_pages_desktop(page):
    failures = {}
    for path in PAGES + _property_pages(page):
        problems = _check(page, path)
        if problems:
            failures[path] = problems
    assert not failures, failures


def test_pages_phone_fit_the_screen(phone):
    failures = {}
    for path in PAGES + _property_pages(phone):
        problems = _check(phone, path)
        overflow = phone.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if overflow > 1:
            problems.append(f"déborde de {overflow}px en largeur")
        if problems:
            failures[path] = problems
    assert not failures, failures


def test_search(page):
    # Ctrl+K opens the quick search; the first result is chosen, Enter opens it.
    page.goto("/agenda")
    page.keyboard.press("Control+k")
    palette = page.locator("#palette")
    assert palette.is_visible()
    page.keyboard.type("bail")
    page.locator(".palette-hit[aria-selected=true]").first.wait_for()
    target = page.locator(".palette-hit[aria-selected=true]").first.get_attribute("href")
    page.keyboard.press("Enter")
    page.wait_for_url("**" + target.split("#")[0])
    # « / » opens it too; Escape closes it. The full search page stays reachable.
    page.keyboard.press("/")
    assert palette.is_visible()
    page.keyboard.press("Escape")
    assert not palette.is_visible()
    page.goto("/search?query=bail")
    assert "bail" in page.content().lower()


def test_create_entity_and_assign_property(page):
    page.goto("/entities")
    page.fill("form[action='/entities'] input[name=name]", "SCI Test E2E")
    page.fill("form[action='/entities'] input[name=siren]", "123456789")
    page.click("form[action='/entities'] button[type=submit]")
    page.wait_for_load_state("networkidle")
    assert page.get_by_role("heading", name="SCI Test E2E").is_visible()

    # A property opens on its « Accueil » tiles; the details are under « Aperçu ».
    page.goto(_property_pages(page)[0] + "#tab-apercu")
    page.click("#property-info button:has-text('Modifier')")
    page.select_option("select[name=entity_id]", label="SCI Test E2E")
    page.click(".property-inline-edit button[type=submit]")
    # Wait for the link itself: « Détenu par » may already be on the page before the update lands.
    link = page.get_by_role("link", name="SCI Test E2E").first
    link.wait_for(state="visible", timeout=10_000)
    assert link.is_visible()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_dashboard_renders_in_both_themes(browser, base_url, scheme):
    context = browser.new_context(base_url=base_url, color_scheme=scheme)
    context.add_cookies([{"name": "current_user_id", "value": "1", "url": base_url}])
    page = context.new_page()
    page.goto("/")
    assert page.locator("h1").first.is_visible()
    assert page.evaluate("document.documentElement.dataset.theme") == scheme
    background = page.evaluate("getComputedStyle(document.body).backgroundColor")
    red = int(re.search(r"\d+", background).group(0))
    assert (red < 60) if scheme == "dark" else (red > 200)
    # The « Thème » button overrides the system choice and is remembered.
    page.locator(".app-sidebar [data-theme-toggle]").click()
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    page.reload()
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    context.close()


def test_tenant_portal_uses_the_page_width(page):
    html = page.request.post("/properties/1/tenants/1/portal").text()
    link = re.search(r"/locataire/[A-Za-z0-9_-]+", html).group(0)
    assert _check(page, link) == []
    assert page.locator("main").bounding_box()["width"] > 600
    assert page.get_by_role("heading", name="Mes quittances").is_visible()
