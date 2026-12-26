import os
import time

# Use Indian Standard Time (UTC+5:30) for every timestamp, wherever it runs
os.environ["TZ"] = "IST-5:30"
if hasattr(time, "tzset"):
    time.tzset()
import streamlit as st

import screens
from database import create_tables, purge_old_captures

# Configure the webpage
st.set_page_config(page_title="AI College Entrance System", layout="wide")

create_tables()


# Delete snapshots older than the retention period (checked at most hourly)
@st.cache_data(ttl=3600)
def clean_old_snapshots():
    return purge_old_captures()


clean_old_snapshots()


# Styling to match the blueprint
st.markdown("""
<style>
section[data-testid="stSidebar"] {background:#172a4a;}
section[data-testid="stSidebar"] h2, section[data-testid="stSidebar"] p {color:#dbe4f3;}
section[data-testid="stSidebar"] button {background:transparent; border:0;
    justify-content:flex-start;}
section[data-testid="stSidebar"] button[kind="primary"],
section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"] {background:#264a7a;}
div[data-testid="stVerticalBlockBorderWrapper"], div[data-testid="stForm"] {
    background:#fff; border-radius:12px;}
.card {background:#fff; border:1px solid #dde4ee; border-left:6px solid;
    border-radius:10px; padding:12px 16px; margin-bottom:8px;}
.card b {display:block; font-size:2rem;}
.card span {color:#64748b; font-size:.85rem;}
.admin {float:right; background:#e5efff; color:#2563eb; font-weight:700;
    padding:8px 20px; border-radius:8px;}
</style>
""", unsafe_allow_html=True)

PAGES = {
    "Overview": screens.overview,
    "Live Verification": screens.live_verification,
    "Visitors": screens.visitors,
    "Manual Review": screens.manual_review,
    "Entry Records & Reports": screens.entry_records,
    "Settings": screens.settings,
}

if "page" not in st.session_state:
    st.session_state.page = "Overview"
if "history" not in st.session_state:
    st.session_state.history = []


def open_page(name):
    if name != st.session_state.page:
        st.session_state.history.append(st.session_state.page)
        st.session_state.page = name


def go_back():
    st.session_state.page = st.session_state.history.pop()


# Sidebar navigation
st.sidebar.header("CAMPUS\n\nENTRY SYSTEM")
if st.session_state.history:
    st.sidebar.button("← Back (Esc)", key="back", on_click=go_back)
for name in PAGES:
    st.sidebar.button(
        name, on_click=open_page, args=(name,), use_container_width=True,
        type="primary" if st.session_state.page == name else "secondary")

PAGES[st.session_state.page]()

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

  addEventListener('keydown', e => {
    // an open popup takes Esc first
    if (e.key !== 'Escape' || e.repeat ||
        document.querySelector('[role="dialog"], [data-baseweb="popover"]')) return;
    if (e.target.matches('input, textarea')) { e.target.blur(); return; }
    document.querySelector('.st-key-back button')?.click();
  }, true);
})();
</script>
""", unsafe_allow_javascript=True)
