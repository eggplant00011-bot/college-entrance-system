import os
import time

# Use Indian Standard Time (UTC+5:30) for every timestamp, wherever it runs
os.environ["TZ"] = "IST-5:30"
if hasattr(time, "tzset"):
    time.tzset()
import streamlit as st

import auth
import screens
import visitor_pages
from database import create_tables, purge_old_captures

# Configure the webpage
st.set_page_config(page_title="AI College Entrance System", layout="wide")

create_tables()


# Delete snapshots older than the retention period (checked at most hourly)
@st.cache_data(ttl=3600)
def clean_old_snapshots():
    return purge_old_captures()


clean_old_snapshots()


# Look and layout: white surfaces, one blue accent, colour only for status
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Figtree:wght@400;500;600;700&display=swap');
:root {--blue:#1d1d1f; --tint:#1d1d1f; --ink:#1f1f1f; --muted:#5f6368;
    --line:#e3e3e8; --green:#146c2e; --amber:#8a5000; --red:#b3261e;}
html, body, .stApp, button, input, textarea, h1, h2, h3, p, label {
    font-family:'Figtree', Arial, sans-serif !important;}
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] {display:none;}
[data-testid="stHeaderActionElements"], [data-testid="InputInstructions"] {
    display:none !important;}
.block-container {max-width:1120px; padding-top:3.5rem;}
h1 {font-size:2rem !important; font-weight:600 !important; padding-bottom:0 !important;}
h3 {font-size:1.1rem !important; font-weight:600 !important;}
.brand {font-size:1.35rem; font-weight:600; text-align:center; color:var(--ink);}
.st-key-nav {flex-wrap:nowrap !important; overflow-x:auto; justify-content:safe center;
    background:#fff; border:1px solid var(--line); border-radius:999px; padding:6px;}
.st-key-nav > div {flex:0 0 auto; width:auto !important;}
.stButton button, .stDownloadButton button, .stFormSubmitButton button {
    border-radius:999px; font-weight:500; white-space:nowrap;}
.st-key-nav button {border:0; background:transparent;}
.st-key-nav button:hover {background:#ececf0;}
.st-key-nav button[kind="primary"],
.st-key-nav button[data-testid="stBaseButton-primary"] {
    background:var(--tint); color:#ffffff;}
.st-key-nav button[kind="primary"] p,
.st-key-nav button[data-testid="stBaseButton-primary"] p {color:#ffffff;}
[data-testid="stVegaLiteChart"] {pointer-events:none;}
.alert {display:flex; justify-content:space-between; gap:12px; padding:11px 0;
    border-bottom:1px solid var(--line);}
.alert:last-child {border-bottom:0;}
.alert b {display:block; font-weight:600;} .alert small {color:var(--muted);}
[data-testid="stForm"], [class*="st-key-card"] {background:#fff;
    border:1px solid var(--line); border-radius:24px; padding:20px 24px;}
.tiles {display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr));
    gap:12px; margin:8px 0;}
.tile {border-radius:24px; padding:18px 22px; color:var(--ink);}
.tile b {display:block; font-size:2.6rem; font-weight:600; line-height:1.1;}
.tile small {color:var(--muted);}
.split {display:flex; height:14px; border-radius:99px; overflow:hidden;
    background:#e8ebf0; gap:2px; margin:4px 0 8px;}
.chip {display:inline-block; padding:2px 12px; border-radius:99px;
    font-size:.85rem; font-weight:600; background:#ececf0; color:var(--muted);}
.chip.Verified, .chip.Approved {background:#e6f4ea; color:var(--green);}
.chip.Pending {background:#fef0d6; color:var(--amber);}
.chip.Rejected, .chip.Improper {background:#fce8e6; color:var(--red);}
.card {background:#fff; border:2px solid var(--tint); border-radius:24px;
    padding:28px 20px; text-align:center; color:var(--blue); font-weight:600;}
.card p {color:var(--ink); font-weight:400;} .card span {color:var(--amber);}
</style>
""", unsafe_allow_html=True)

PAGES = {
    "Overview": screens.overview,
    "Live Verification": screens.live_verification,
    "Visitors": visitor_pages.visitors,
    "Manual Review": screens.manual_review,
    "Entry Records & Reports": screens.entry_records,
    "Settings": screens.settings,
}

if "page" not in st.session_state:
    st.session_state.page = "Overview"


def open_page(name):
    st.session_state.page = name


# The login screen stands alone; the entrance and visitor pages stay public
if not auth.is_admin() and st.session_state.page not in auth.PUBLIC_PAGES:
    auth.login_page(open_page)
else:
    # Top navigation
    st.markdown('<div class="brand">Campus Entry</div>', unsafe_allow_html=True)
    names = list(PAGES) if auth.is_admin() else auth.PUBLIC_PAGES
    with st.container(key="nav", horizontal=True, gap="small"):
        for name in names:
            st.button(name, on_click=open_page, args=(name,),
                      type="primary" if st.session_state.page == name
                      else "secondary")
        if not auth.is_admin():
            st.button("Staff login", on_click=open_page, args=("Overview",))
    PAGES[st.session_state.page]()
    if auth.is_admin():
        st.button("Log out", on_click=auth.logout)

# Drag to scroll (with a glide) and Esc to go back
st.html("""
<style>
[data-testid="stMain"], [data-testid="stMain"] * {scroll-behavior:auto;}
html {scroll-behavior:smooth;}
[data-testid="stButtonGroup"], [data-testid="stButtonGroup"] > div:last-child,
[role="tablist"] {
    max-width:100%; flex-wrap:nowrap !important; overflow-x:auto !important;
    scrollbar-width:thin;}
[data-testid="stButtonGroup"] button {flex-shrink:0;}
body.dragging, body.dragging * {cursor:grabbing !important;
    user-select:none !important;}
</style>
<script>
(() => {
  if (window.dragNav) return;
  window.dragNav = true;
  const skip = 'input, textarea, select, video, canvas, iframe, ' +
               '[role="slider"], [data-testid="stSlider"], [data-baseweb="select"]';
  let drag = null, glide = 0, blockClick = false;

  // the closest box around the pointer that can scroll on this axis
  function scroller(el, axis) {
    const size = axis === 'x' ? 'Width' : 'Height';
    for (; el; el = el.parentElement) {
      const overflow = getComputedStyle(el)['overflow' + axis.toUpperCase()];
      if (/auto|scroll/.test(overflow) && el['scroll' + size] > el['client' + size] + 1)
        return el;
    }
    return document.scrollingElement;
  }

  addEventListener('pointerdown', e => {
    cancelAnimationFrame(glide);
    blockClick = false;
    // touch screens already drag and glide by themselves
    if (e.pointerType !== 'mouse' || e.button !== 0 || e.target.closest(skip)) return;
    drag = {x: e.clientX, y: e.clientY, vx: 0, vy: 0, moved: false,
            sx: scroller(e.target, 'x'), sy: scroller(e.target, 'y')};
  }, true);

  addEventListener('pointermove', e => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 6) return;
    drag.moved = true;
    document.body.classList.add('dragging');
    drag.sx.scrollLeft -= dx;
    drag.sy.scrollTop -= dy;
    Object.assign(drag, {x: e.clientX, y: e.clientY, vx: dx, vy: dy, at: Date.now()});
  }, true);

  function release() {
    if (!drag) return;
    const d = drag;
    drag = null;
    document.body.classList.remove('dragging');
    if (!d.moved) return;
    blockClick = true;               // a drag must not press a button
    if (Date.now() - d.at > 80) return;
    (function step() {
      d.sx.scrollLeft -= d.vx;
      d.sy.scrollTop -= d.vy;
      d.vx *= 0.93;
      d.vy *= 0.93;
      if (Math.abs(d.vx) + Math.abs(d.vy) > 0.5) glide = requestAnimationFrame(step);
    })();
  }
  addEventListener('pointerup', release, true);
  addEventListener('pointercancel', release, true);
  addEventListener('click', e => {
    if (blockClick) { e.stopPropagation(); e.preventDefault(); blockClick = false; }
  }, true);
  addEventListener('wheel', () => cancelAnimationFrame(glide), {passive: true});
  addEventListener('dragstart', e => e.preventDefault());

  const fields = scope => [...scope.querySelectorAll(
    'input:not([type="hidden"]):not([type="file"]):not([type="checkbox"])' +
    ':not([type="radio"]):not([disabled]), textarea')]
    .filter(el => el.offsetParent !== null);

  // Enter moves to the next box; in the last box of a form it saves
  function advance(input) {
    const form = input.closest('[data-testid="stForm"]');
    const list = fields(form || document);
    const next = list[list.indexOf(input) + 1];
    if (next) { next.focus(); return; }
    input.blur();
    const save = form?.querySelector('[data-testid="stFormSubmitButton"] button');
    if (save) setTimeout(() => save.click(), 150);
  }

  addEventListener('keydown', e => {
    if (e.key === 'Escape') {        // close the open entry snapshot
      document.querySelector('[role="dialog"] button[aria-label="Close"]')?.click();
      return;
    }
    const input = e.target;
    if (e.key !== 'Enter' || e.shiftKey || e.repeat || e.isComposing ||
        !input.matches('input')) return;
    if (input.getAttribute('aria-expanded') === 'true') {
      setTimeout(() => advance(input), 150);   // let the list pick first
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    advance(input);
  }, true);
})();
</script>
""", unsafe_allow_javascript=True)
