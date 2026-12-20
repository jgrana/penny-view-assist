#!/usr/bin/env python3
"""Penny the whale: one source for the SVG and its animations.

Writes:
  penny-whale.svg (static, for docs)
  and patches the marked blocks in
    custom_components/view_assist/js_modules/penny_cards.js   (PENNY_WHALE_SVG / PENNY_WHALE_CSS)
    custom_components/view_assist/penny/custom_overlays/overlay.html / overlay.css
Run:  python3 penny/whale/build_whale.py   (from the repo root)

Moods (class on the <svg class="whale">):
  (none)       idle: slow bob, blinks, tail sway
  is-listening spout puffs, leans in
  is-thinking  rocks side to side, bubbles float up
  is-speaking  mouth talks, bobs a little faster
  is-happy     hops with a squash, spout splash (plays twice, then idles)
  is-alert     wiggles (timer done)
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def svg(uid: str = "pw", cls: str = "") -> str:
    g, c = f"{uid}Body", f"{uid}Clip"
    klass = f"whale {cls}" if cls else "whale"
    return f'''<svg class="{klass}" viewBox="-4 -6 130 132" aria-label="Penny" xmlns="http://www.w3.org/2000/svg">
<defs><radialGradient id="{g}" cx="40%" cy="35%" r="70%"><stop offset="0" stop-color="#7DB0FF"/><stop offset="1" stop-color="#3B82F6"/></radialGradient>
<clipPath id="{c}"><ellipse cx="56" cy="68" rx="44" ry="38"/></clipPath></defs>
<g class="pw-bubbles" fill="none" stroke="#93C5FD" stroke-width="2.2"><circle cx="86" cy="26" r="4" opacity="0"/><circle cx="96" cy="16" r="3" opacity="0"/><circle cx="104" cy="6" r="2.2" opacity="0"/></g>
<g class="pw-whale">
<g class="pw-spout" fill="#93C5FD"><path d="M46 26 C43 20 44 14 47 10 C50 14 51 20 48 26 Z"/><path d="M38 30 C33 27 30 22 30 18 C35 19 39 23 40 28 Z"/><path d="M56 30 C58 25 62 21 66 20 C66 24 63 28 58 31 Z"/></g>
<path class="pw-tail" d="M90 56 C98 52 103 46 104 38 C106 33 104 29 100 27 C106 26 111 29 112 34 C115 29 120 28 121 32 C118 38 112 42 106 44 C104 54 100 62 94 68 Z" fill="#3B82F6"/>
<ellipse cx="56" cy="68" rx="44" ry="38" fill="url(#{g})"/>
<g clip-path="url(#{c})"><ellipse cx="54" cy="98" rx="40" ry="22" fill="#E3EEFF"/></g>
<path class="pw-fin" d="M17 74 C10 76 6 82 7 86 C13 86 18 83 21 78 Z" fill="#3B82F6"/>
<ellipse cx="34" cy="74" rx="6" ry="3.6" fill="#FFB8C8" opacity=".9"/><ellipse cx="76" cy="74" rx="6" ry="3.6" fill="#FFB8C8" opacity=".9"/>
<g class="pw-eyes"><circle cx="42" cy="64" r="5" fill="#1C1B18"/><circle cx="68" cy="64" r="5" fill="#1C1B18"/><circle cx="43.8" cy="62.2" r="1.7" fill="#fff"/><circle cx="69.8" cy="62.2" r="1.7" fill="#fff"/></g>
<path class="pw-smile" d="M50 72 Q55 77.5 60 72" fill="none" stroke="#1C1B18" stroke-width="2.6" stroke-linecap="round"/>
<ellipse class="pw-mouth" cx="55" cy="74.5" rx="4.6" ry="3.8" fill="#1C1B18" transform="scale(1 0)"/>
<ellipse cx="38" cy="44" rx="9" ry="5" fill="#fff" opacity=".35" transform="rotate(-25 38 44)"/>
</g></svg>'''.replace("\n", "")


CSS = """
/* Penny the whale: moods via a class on svg.whale (see penny/whale/build_whale.py) */
.whale { overflow: visible; }
.whale * { transform-box: fill-box; }
.whale .pw-whale { transform-origin: 50% 100%; animation: pw-bob 3.2s ease-in-out infinite; }
.whale .pw-eyes { transform-origin: 50% 50%; animation: pw-blink 4.6s infinite; }
.whale .pw-tail { transform-origin: 0% 100%; animation: pw-tail 2.6s ease-in-out infinite alternate; }
.whale .pw-fin { transform-origin: 100% 0%; animation: pw-fin 2.6s ease-in-out infinite alternate; }
.whale .pw-spout { transform-origin: 50% 100%; opacity: .9; }
.whale .pw-mouth { transform-origin: 50% 30%; transform: scaleY(0); }
.whale .pw-bubbles circle { opacity: 0; transform-origin: 50% 50%; }

.whale.is-listening .pw-whale { animation: pw-lean 1.4s ease-in-out infinite; }
.whale.is-listening .pw-spout { animation: pw-puff 1.1s ease-in-out infinite; }

.whale.is-thinking .pw-whale { animation: pw-rock 1.6s ease-in-out infinite; }
.whale.is-thinking .pw-eyes { animation: pw-look 1.6s ease-in-out infinite; }
.whale.is-thinking .pw-bubbles circle { animation: pw-bubble 1.8s ease-in infinite; }
.whale.is-thinking .pw-bubbles circle:nth-child(2) { animation-delay: .45s; }
.whale.is-thinking .pw-bubbles circle:nth-child(3) { animation-delay: .9s; }

.whale.is-speaking .pw-whale { animation: pw-bob 1.2s ease-in-out infinite; }
.whale.is-speaking .pw-smile { opacity: 0; }
.whale.is-speaking .pw-mouth { animation: pw-talk .32s ease-in-out infinite alternate; }

.whale.is-happy .pw-whale { animation: pw-hop .8s cubic-bezier(.3,.7,.4,1) 2, pw-bob 3.2s ease-in-out 1.6s infinite; }
.whale.is-happy .pw-spout { animation: pw-splash .8s ease-out 2; }

.whale.is-alert .pw-whale { animation: pw-wiggle .5s ease-in-out infinite; }
.whale.is-alert .pw-spout { animation: pw-puff .5s ease-in-out infinite; }

@keyframes pw-bob { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-3%); } }
@keyframes pw-blink { 0%, 92%, 100% { transform: scaleY(1); } 95% { transform: scaleY(.1); } }
@keyframes pw-tail { from { transform: rotate(-7deg); } to { transform: rotate(9deg); } }
@keyframes pw-fin { from { transform: rotate(-8deg); } to { transform: rotate(10deg); } }
@keyframes pw-lean { 0%, 100% { transform: rotate(0) translateY(0); } 50% { transform: rotate(-4deg) translateY(-2%); } }
@keyframes pw-puff { 0%, 100% { transform: scale(.7); opacity: .55; } 50% { transform: scale(1.18); opacity: 1; } }
@keyframes pw-rock { 0%, 100% { transform: rotate(-5deg); } 50% { transform: rotate(5deg); } }
@keyframes pw-look { 0%, 100% { transform: translateX(-8%); } 50% { transform: translateX(8%) translateY(-6%); } }
@keyframes pw-bubble { 0% { opacity: 0; transform: translateY(10px) scale(.5); } 30% { opacity: 1; } 100% { opacity: 0; transform: translateY(-14px) scale(1.1); } }
@keyframes pw-talk { from { transform: scaleY(.15); } to { transform: scaleY(1); } }
@keyframes pw-hop { 0% { transform: translateY(0) scale(1, 1); } 15% { transform: translateY(0) scale(1.08, .9); } 45% { transform: translateY(-16%) scale(.95, 1.06); } 75% { transform: translateY(0) scale(1.06, .93); } 100% { transform: translateY(0) scale(1, 1); } }
@keyframes pw-splash { 0%, 100% { transform: scale(.8); } 40% { transform: scale(1.5) translateY(-10%); } }
@keyframes pw-wiggle { 0%, 100% { transform: rotate(0); } 25% { transform: rotate(-9deg); } 75% { transform: rotate(9deg); } }
@media (prefers-reduced-motion: reduce) { .whale * { animation: none !important; } }
""".strip()


def patch(path: Path, start: str, end: str, body: str) -> None:
    s = path.read_text()
    pat = re.compile(re.escape(start) + r".*?" + re.escape(end), re.S)
    if not pat.search(s):
        raise SystemExit(f"markers not found in {path}")
    path.write_text(pat.sub(lambda _m: start + body + end, s, count=1))


def main() -> None:
    (Path(__file__).parent / "penny-whale.svg").write_text(
        svg("doc").replace("<svg ", '<svg width="240" height="240" ', 1) + "\n"
    )
    js = ROOT / "custom_components/view_assist/js_modules/penny_cards.js"
    patch(js, "/* whale:svg */", "/* /whale:svg */",
          "\nconst PENNY_WHALE_SVG = (cls = \"\") => { const n = ++pennyWhaleN; return `" + svg("pw${n}", "${cls}") + "`; };\n")
    patch(js, "/* whale:css */", "/* /whale:css */", "\nconst PENNY_WHALE_CSS = `\n" + CSS + "\n`;\n")
    ov = ROOT / "custom_components/view_assist/penny/custom_overlays"
    moods = {"listening": "is-listening", "processing": "is-thinking", "responding": "is-speaking"}
    for state, mood in moods.items():
        patch(ov / "overlay.html", f"<!-- whale:{state} -->", f"<!-- /whale:{state} -->", svg(f"ov{state}", mood))
    patch(ov / "overlay.css", "/* whale:css */", "/* /whale:css */", "\n" + CSS.replace(".whale", "#penny_corner .whale") + "\n")
    print("ok")


if __name__ == "__main__":
    main()
