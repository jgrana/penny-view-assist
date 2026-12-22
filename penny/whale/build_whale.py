#!/usr/bin/env python3
"""Penny the whale: one source for the SVG and its animations.

Writes:
  penny-whale.svg (static, for docs)
  and patches the marked blocks in
    custom_components/view_assist/js_modules/penny_cards.js   (PENNY_WHALE_SVG / PENNY_WHALE_CSS)
    custom_components/view_assist/penny/custom_overlays/overlay.html / overlay.css
Run:  python3 penny/whale/build_whale.py   (from the repo root)

Moods (class on the <svg class="whale">). Each has its own face as well as its own movement:
  (none)       idle: breathes, blinks, glances around, winks, and now and then a little spurt of water
  is-listening head tilt, eyes a little bigger
  is-thinking  rocks side to side, looks up, small "o" mouth, bubbles float up
  is-speaking  open mouth talks, bobs a little faster
  is-happy     closed smiling eyes, open smile, three hops with a water burst on each, pink hearts, then a burst every 5 s
  is-alert     wide eyes, "o" mouth, wiggles, flaps and spurts (timer done, doorbell)
  is-sorry     worried brows, small frown, sweat drop (something failed)
  is-sleepy    nightcap, closed eyes, slow breathing, z z z (night)
  is-sunny     sunglasses drop on (sunny weather)
  is-rainy     little umbrella, raindrops (rain)
  is-chilly    woolly hat, shivers, snowflakes (snow or cold)
  is-cooking   chef hat, cheerful sway (recipes)

Parts that only some moods show (water, hats, other eyes and mouths) carry
opacity="0" in the SVG, so a copy without the CSS (docs, Penny Beacon) shows her idle.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


INK = "#141B33"
BODY = "M3 79 C3 50 23 33 51 33 C80 33 99 51 99 79 C99 102 81 114 51 114 C21 114 3 102 3 79 Z"


def _eye(x: float) -> str:
    return (f'<ellipse cx="{x}" cy="75" rx="10" ry="11.6" fill="{INK}"/>'
            f'<ellipse cx="{x}" cy="80.2" rx="7.2" ry="5.6" fill="#4F72DB" opacity=".75"/>'
            f'<circle cx="{x + 3.2:g}" cy="69.8" r="4.4" fill="#fff"/>'
            f'<circle cx="{x - 3.8:g}" cy="80" r="2.2" fill="#fff"/>')


def _flake(x: float, y: float) -> str:
    return (f'<path d="M{x} {y - 4} V{y + 4} M{x - 3.5} {y - 2} L{x + 3.5} {y + 2} M{x - 3.5} {y + 2} L{x + 3.5} {y - 2}" opacity="0"/>')


def _zed(x: float, y: float, w: float) -> str:
    return f'<path d="M{x} {y} H{x + w} L{x} {y + w} H{x + w}" opacity="0"/>'


def _drop(x: float, y: float) -> str:
    return f'<path d="M{x} {y} c2.2 3.2 3.4 4.8 3.4 6.6 a3.4 3.4 0 0 1 -6.8 0 c0 -1.8 1.2 -3.4 3.4 -6.6 Z" opacity="0"/>'


def _heart(x: float, y: float) -> str:
    return (f'<path d="M{x} {y} c-5.5 -4 -8 -7 -8 -10.5 c0 -5.5 6.5 -6.5 8 -2 '
            f'c1.5 -4.5 8 -3.5 8 2 c0 3.5 -2.5 6.5 -8 10.5 Z" opacity="0"/>')


def svg(uid: str = "pw", cls: str = "") -> str:
    g, t, c = f"{uid}Body", f"{uid}Tail", f"{uid}Clip"
    klass = f"whale {cls}" if cls else "whale"
    return f'''<svg class="{klass}" viewBox="-4 6 130 132" aria-label="Penny" xmlns="http://www.w3.org/2000/svg">
<defs><radialGradient id="{g}" cx="40%" cy="22%" r="88%"><stop offset="0" stop-color="#A3CCFF"/><stop offset=".5" stop-color="#6DAAFC"/><stop offset="1" stop-color="#4488F1"/></radialGradient>
<linearGradient id="{t}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#8ABCFF"/><stop offset="1" stop-color="#5296F6"/></linearGradient>
<clipPath id="{c}"><path d="{BODY}"/></clipPath></defs>
<g class="pw-bubbles" fill="none" stroke="#A9D2FF" stroke-width="2.4"><circle cx="80" cy="24" r="3" opacity="0"/><circle cx="90" cy="13" r="4.2" opacity="0"/><circle cx="103" cy="4" r="5.4" opacity="0"/></g>
<g class="pw-hearts" fill="#FF8FAB">{_heart(24, 24)}{_heart(80, 20)}</g>
<g class="pw-rain" fill="#8CC2FF">{_drop(4, 30)}{_drop(100, 6)}{_drop(114, 60)}</g>
<g class="pw-snow" fill="none" stroke="#B9DAFF" stroke-width="1.8" stroke-linecap="round">{_flake(6, 24)}{_flake(96, 14)}{_flake(116, 66)}</g>
<g class="pw-zzz" fill="none" stroke="#A9B8FF" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">{_zed(76, 22, 6)}{_zed(87, 11, 8)}{_zed(101, -2, 10)}</g>
<g class="pw-whale">
<g class="pw-spout" opacity="0"><g fill="none" stroke="#7FBCFF" stroke-width="5.6" stroke-linecap="round"><path d="M50 38 C50 25 47 18 40 18 C35.5 18 33.5 21 33.5 24"/><path d="M52 38 C52 25 55 18 62 18 C66.5 18 68.5 21 68.5 24"/></g>{_drop(51, 4).replace(' opacity="0"', ' fill="#9CCBFF"')}</g>
<g class="pw-tail"><path d="M76 56 C92 64 101 62 102 50 L113 50 C119 74 108 94 84 102 Z" fill="#5296F6"/><path d="M108 55 C104 55 98 54 93 50 C87 45 87 36 93 33 C99 30 105 34 108 40 C111 34 117 30 121.5 33 C127 37 126 45 121 50 C117 54 112 55 108 55 Z" fill="url(#{t})"/></g>
<path d="{BODY}" fill="url(#{g})"/>
<g clip-path="url(#{c})"><ellipse cx="51" cy="118" rx="42" ry="25" fill="#F1F7FF"/></g>
<path class="pw-fin" d="M12 88 C4 86 -2.5 92 -2.5 98.5 C-2.5 102.5 1 103.5 5 102.8 C11 102 15.5 99 17 95 Z" fill="#4E92F5"/>
<path class="pw-fin2" d="M90 88 C98 86 104.5 92 104.5 98.5 C104.5 102.5 101 103.5 97 102.8 C91 102 86.5 99 85 95 Z" fill="#4388EF"/>
<g class="pw-cheeks" fill="#FF9DB5"><ellipse cx="18" cy="88" rx="7.2" ry="4.7"/><ellipse cx="84" cy="88" rx="7.2" ry="4.7"/></g>
<ellipse class="pw-hole" cx="51" cy="37.4" rx="5" ry="1.5" fill="#3F7EE0" opacity=".55"/>
<g class="pw-eyes"><g class="pw-open"><g class="pw-eye">{_eye(28)}</g><g class="pw-eye2">{_eye(74)}</g></g>
<g class="pw-shut" opacity="0" fill="none" stroke="{INK}" stroke-width="3.8" stroke-linecap="round"><path d="M19 76 C21.5 83.5 34.5 83.5 37 76"/><path d="M65 76 C67.5 83.5 80.5 83.5 83 76"/></g>
<g class="pw-joy" opacity="0" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"><path d="M18.5 79 C21 69.5 35 69.5 37.5 79"/><path d="M64.5 79 C67 69.5 81 69.5 83.5 79"/></g></g>
<path class="pw-smile" d="M46.9 80.5 Q51 85.1 55.1 80.5" fill="none" stroke="{INK}" stroke-width="2.8" stroke-linecap="round"/>
<g class="pw-mouth" opacity="0"><path d="M44.5 78 C48 79.3 54 79.3 57.5 78 C58.3 84.8 55.5 88.5 51 88.5 C46.5 88.5 43.7 84.8 44.5 78 Z" fill="#6B1F3A"/><path d="M46.5 85.8 C48 83.4 54 83.4 55.5 85.8 C54.5 87.6 53 88.5 51 88.5 C49 88.5 47.5 87.6 46.5 85.8 Z" fill="#FF8FA3"/></g>
<ellipse class="pw-oh" cx="51" cy="83" rx="3.3" ry="3.9" fill="#6B1F3A" opacity="0"/>
<path d="M23 51.5 C25.5 47 30 43.8 35 42.8" fill="none" stroke="#fff" stroke-width="7" stroke-linecap="round" opacity=".5"/><circle cx="17" cy="57.5" r="2.3" fill="#fff" opacity=".42"/>
<g class="pw-worry" opacity="0"><g fill="none" stroke="{INK}" stroke-width="2.8" stroke-linecap="round"><path d="M18 62 Q24 57.5 32 56.5"/><path d="M84 62 Q78 57.5 70 56.5"/><path d="M46.4 84.5 Q51 79.8 55.6 84.5"/></g><path class="pw-sweat" d="M85 48 c2.8 4 4.2 6 4.2 8.2 a4.2 4.2 0 0 1 -8.4 0 c0 -2.2 1.4 -4.2 4.2 -8.2 Z" fill="#D3E9FF"/></g>
<g class="pw-shades" opacity="0"><path d="M42 70 Q51 65.5 60 70" fill="none" stroke="#1B2138" stroke-width="3.6"/><path d="M5 71 L14 69 M97 71 L88 69" stroke="#1B2138" stroke-width="3.6" stroke-linecap="round"/><path d="M13 66 H43 C44.5 80 38 88 28 88 C18 88 11.5 80 13 66 Z" fill="#1B2138" stroke="#1B2138" stroke-width="2" stroke-linejoin="round"/><path d="M59 66 H89 C90.5 80 84 88 74 88 C64 88 57.5 80 59 66 Z" fill="#1B2138" stroke="#1B2138" stroke-width="2" stroke-linejoin="round"/><path d="M19 78 L27 69.5 M25 80.5 L32 73 M65 78 L73 69.5 M71 80.5 L78 73" stroke="#7FA6FF" stroke-width="2.6" stroke-linecap="round" opacity=".75"/></g>
<g class="pw-umbrella" opacity="0"><path d="M51 38 V20" stroke="#8A5A3C" stroke-width="3" stroke-linecap="round"/><path d="M12 28 C14 11 31 3 51 3 C71 3 88 11 90 28 Q80 21.5 70.5 28 Q61 21.5 51 28 Q41 21.5 31.5 28 Q22 21.5 12 28 Z" fill="#FFC95C"/><path d="M31.5 28 C32 16 40 6 51 3 C62 6 70 16 70.5 28 Q61 21.5 51 28 Q41 21.5 31.5 28 Z" fill="#FF9DB5"/><circle cx="51" cy="2.5" r="2.2" fill="#8A5A3C"/></g>
<g class="pw-beanie" opacity="0"><path d="M17 46 C17 24 33 17 51 17 C69 17 85 24 85 46 Q51 33 17 46 Z" fill="#FF6F87"/><path d="M34 20.5 Q29 28 29 39 M51 17 V37 M68 20.5 Q73 28 73 39" fill="none" stroke="#E9536E" stroke-width="2.2"/><path d="M16.5 46.5 Q51 33 85.5 46.5" fill="none" stroke="#FFE6EC" stroke-width="8.5" stroke-linecap="round"/><circle cx="51" cy="14.5" r="6.5" fill="#FFF6F8"/></g>
<g class="pw-nightcap" opacity="0"><path d="M82 45 C80 23 62 9 42 13 C22 16 9 28 4 46 C12 37 18 35 22 47 Q51 33 82 45 Z" fill="#7C78EA"/><path d="M62 21 l1.5 3.2 3.5 .4 -2.6 2.4 .7 3.5 -3.1 -1.7 -3.1 1.7 .7 -3.5 -2.6 -2.4 3.5 -.4 Z M40 21 l1.2 2.6 2.8 .3 -2.1 1.9 .6 2.8 -2.5 -1.4 -2.5 1.4 .6 -2.8 -2.1 -1.9 2.8 -.3 Z" fill="#FFE08A"/><path d="M20 47 Q51 33.5 83 46" fill="none" stroke="#E9E8FF" stroke-width="7.5" stroke-linecap="round"/><circle cx="4" cy="49" r="6" fill="#F4F3FF"/></g>
<g class="pw-toque" opacity="0"><path d="M33 36 L31.5 25 C21 24 20 10 31.5 9.5 C34 0 47 -1 51 4 C55 -1 68 0 70.5 9.5 C82 10 81 24 70.5 25 L69 36 Q51 31 33 36 Z" fill="#fff" stroke="#8FA9D0" stroke-width="2.4" stroke-linejoin="round"/><path d="M32.3 30 Q51 25 69.7 30 M43 22 V15 M51 21 V13 M59 22 V15" fill="none" stroke="#8FA9D0" stroke-width="1.8" stroke-linecap="round"/></g>
</g></svg>'''.replace("\n", "")


CSS = """
/* Penny the whale: moods via a class on svg.whale (see penny/whale/build_whale.py) */
.whale { overflow: visible; }
.whale [class], .whale [class] > path, .whale [class] > circle { transform-box: fill-box; }
.whale .pw-whale { transform-origin: 50% 100%; animation: pw-bob 3.2s ease-in-out infinite; }
.whale .pw-eyes { transform-origin: 50% 60%; animation: pw-blink 5.2s infinite; }
.whale .pw-open { transform-origin: 50% 50%; animation: pw-glance 13s ease-in-out infinite; }
.whale .pw-eye2 { transform-origin: 50% 60%; animation: pw-wink 19s infinite; }
.whale .pw-tail { transform-origin: 10% 90%; animation: pw-tail 1.9s ease-in-out infinite alternate; }
.whale .pw-fin { transform-origin: 90% 15%; animation: pw-fin 1.9s ease-in-out infinite alternate; }
.whale .pw-fin2 { transform-origin: 10% 15%; animation: pw-fin2 1.9s ease-in-out infinite alternate; }
.whale .pw-spout { transform-origin: 50% 100%; animation: pw-spurt 14s ease-out 2s infinite; }
.whale .pw-mouth { transform-origin: 50% 0%; }
.whale .pw-oh, .whale .pw-cheeks, .whale .pw-bubbles circle, .whale .pw-hearts path, .whale .pw-rain path, .whale .pw-snow path, .whale .pw-zzz path { transform-origin: 50% 50%; }

.whale.is-listening .pw-whale { animation: pw-lean 2s ease-in-out infinite; }
.whale.is-listening .pw-open { animation: none; transform: scale(1.09); }
.whale:is(.is-listening, .is-thinking, .is-speaking, .is-sorry, .is-sleepy, .is-sunny, .is-rainy, .is-chilly, .is-cooking) .pw-spout { animation: none; }
.whale:is(.is-listening, .is-thinking, .is-speaking, .is-happy, .is-alert, .is-sorry) .pw-eye2 { animation: none; }

.whale.is-thinking .pw-whale { animation: pw-rock 2.2s ease-in-out infinite; }
.whale.is-thinking .pw-open { animation: pw-look 2.2s ease-in-out infinite; }
.whale.is-thinking .pw-smile { opacity: 0; }
.whale.is-thinking .pw-oh { opacity: 1; }
.whale.is-thinking .pw-bubbles circle { animation: pw-bubble 2s ease-in infinite; }
.whale.is-thinking .pw-bubbles circle:nth-child(2) { animation-delay: .4s; }
.whale.is-thinking .pw-bubbles circle:nth-child(3) { animation-delay: .8s; }

.whale.is-speaking .pw-whale { animation: pw-bob 1.2s ease-in-out infinite; }
.whale.is-speaking .pw-smile { opacity: 0; }
.whale.is-speaking .pw-mouth { opacity: 1; animation: pw-talk .3s ease-in-out infinite alternate; }

.whale.is-happy .pw-whale { animation: pw-hop .8s cubic-bezier(.3,.7,.4,1) 3, pw-bob 3.2s ease-in-out 2.4s infinite; }
.whale.is-happy .pw-spout { animation: pw-burst .8s ease-out 3, pw-puff 5s ease-out 5s infinite; }
.whale.is-happy .pw-smile { animation: pw-hide 2.8s step-end; }
.whale.is-happy .pw-open { animation: pw-hide 2.8s step-end, pw-glance 13s ease-in-out 2.8s infinite; }
.whale.is-happy .pw-joy, .whale.is-happy .pw-mouth { animation: pw-show 2.8s step-end; }
.whale.is-happy .pw-fin { animation: pw-flap .4s ease-in-out 6 alternate, pw-fin 1.9s ease-in-out 2.4s infinite alternate; }
.whale.is-happy .pw-fin2 { animation: pw-flap2 .4s ease-in-out 6 alternate, pw-fin2 1.9s ease-in-out 2.4s infinite alternate; }
.whale.is-happy .pw-hearts path { animation: pw-heart 1.5s ease-out .25s; }
.whale.is-happy .pw-hearts path:nth-child(2) { animation-delay: .7s; }

.whale.is-alert .pw-whale { animation: pw-wiggle .5s ease-in-out infinite; }
.whale.is-alert .pw-open { animation: none; transform: scale(1.12); }
.whale.is-alert .pw-smile { opacity: 0; }
.whale.is-alert .pw-oh { opacity: 1; transform: scale(1.25); }
.whale.is-alert .pw-spout { animation: pw-gush 1.5s ease-out infinite; }
.whale.is-alert .pw-fin { animation: pw-flap .25s ease-in-out infinite alternate; }
.whale.is-alert .pw-fin2 { animation: pw-flap2 .25s ease-in-out infinite alternate; }

.whale.is-sorry .pw-whale { animation: pw-droop 2.8s ease-in-out infinite; }
.whale.is-sorry .pw-open { animation: none; transform: translateY(5%) scale(.94); }
.whale.is-sorry .pw-smile { opacity: 0; }
.whale.is-sorry .pw-worry { opacity: 1; }
.whale.is-sorry .pw-sweat { animation: pw-sweat 2.2s ease-in infinite; }

.whale.is-sleepy .pw-whale { animation: pw-snooze 5s ease-in-out infinite; }
.whale.is-sleepy .pw-eyes { animation: none; }
.whale.is-sleepy .pw-open { opacity: 0; animation: none; }
.whale.is-sleepy .pw-shut, .whale.is-sleepy .pw-nightcap { opacity: 1; }
.whale.is-sleepy .pw-zzz path { animation: pw-zzz 4.5s ease-in-out infinite; }
.whale.is-sleepy .pw-zzz path:nth-child(2) { animation-delay: .7s; }
.whale.is-sleepy .pw-zzz path:nth-child(3) { animation-delay: 1.4s; }

.whale.is-sunny .pw-whale { animation: pw-rock 3.4s ease-in-out infinite; }
.whale.is-sunny .pw-shades { opacity: 1; animation: pw-shades .9s cubic-bezier(.3,1.3,.5,1) .3s backwards; }

.whale.is-rainy .pw-umbrella { opacity: 1; transform-origin: 50% 100%; animation: pw-sway 3.2s ease-in-out infinite; }
.whale.is-rainy .pw-rain path { animation: pw-rain 1.3s linear infinite; }
.whale.is-rainy .pw-rain path:nth-child(2) { animation-delay: .45s; }
.whale.is-rainy .pw-rain path:nth-child(3) { animation-delay: .85s; }

.whale.is-chilly .pw-whale { animation: pw-shiver 2.6s linear infinite; }
.whale.is-chilly .pw-beanie { opacity: 1; }
.whale.is-chilly .pw-snow path { animation: pw-snow 3.4s ease-in-out infinite; }
.whale.is-chilly .pw-snow path:nth-child(2) { animation-delay: 1.1s; }
.whale.is-chilly .pw-snow path:nth-child(3) { animation-delay: 2.2s; }

.whale.is-cooking .pw-whale { animation: pw-rock 1.9s ease-in-out infinite; }
.whale.is-cooking .pw-toque { opacity: 1; transform-origin: 50% 100%; animation: pw-sway 1.9s ease-in-out infinite; }
.whale.is-cooking .pw-smile { opacity: 0; }
.whale.is-cooking .pw-mouth { opacity: 1; }

@keyframes pw-bob { 0%, 100% { transform: translateY(0) scale(1.012, .988); } 50% { transform: translateY(-3%) scale(.992, 1.01); } }
@keyframes pw-blink { 0%, 90%, 94%, 97%, 100% { transform: scaleY(1); } 92%, 95.5% { transform: scaleY(.08); } }
@keyframes pw-tail { from { transform: rotate(-5deg); } to { transform: rotate(7deg); } }
@keyframes pw-fin { from { transform: rotate(-6deg); } to { transform: rotate(12deg); } }
@keyframes pw-fin2 { from { transform: rotate(6deg); } to { transform: rotate(-12deg); } }
@keyframes pw-flap { from { transform: rotate(0); } to { transform: rotate(48deg); } }
@keyframes pw-flap2 { from { transform: rotate(0); } to { transform: rotate(-48deg); } }
@keyframes pw-lean { 0%, 100% { transform: rotate(-6deg); } 50% { transform: rotate(-9deg) translateY(-2%); } }
@keyframes pw-spurt { 0% { opacity: 0; transform: scale(.5, 0); } 1.5% { opacity: 1; } 4% { opacity: 1; transform: scale(1, 1.08); } 6%, 9% { opacity: 1; transform: scale(1); } 13%, 100% { opacity: 0; transform: scale(1.1, .3); } }
@keyframes pw-burst { 0%, 12% { opacity: 0; transform: scale(.5, 0); } 20% { opacity: 1; } 45% { opacity: 1; transform: scale(1.15, 1.25); } 70% { opacity: 1; transform: scale(1.1, 1); } 95%, 100% { opacity: 0; transform: scale(1.2, .3); } }
@keyframes pw-puff { 0% { opacity: 0; transform: scale(.5, 0); } 3% { opacity: 1; } 9% { opacity: 1; transform: scale(1.12, 1.2); } 15% { opacity: 1; transform: scale(1, .95); } 21%, 25% { opacity: 1; transform: scale(1.08, 1.08); } 33%, 100% { opacity: 0; transform: scale(1.15, .3); } }
@keyframes pw-gush { 0% { opacity: 0; transform: scale(.5, 0); } 8% { opacity: 1; } 22% { opacity: 1; transform: scale(1.15, 1.2); } 38% { opacity: 1; transform: scale(1, .92); } 55%, 68% { opacity: 1; transform: scale(1.1, 1.1); } 90%, 100% { opacity: 0; transform: scale(1.15, .3); } }
@keyframes pw-glance { 0%, 44%, 60%, 100% { transform: translateX(0); } 46%, 51% { transform: translateX(-4.5%); } 53%, 58% { transform: translateX(4.5%); } }
@keyframes pw-wink { 0%, 70%, 73.5%, 100% { transform: scaleY(1); } 71%, 72.5% { transform: scaleY(.08); } }
@keyframes pw-droop { 0%, 100% { transform: scale(1.03, .95); } 50% { transform: scale(1.02, .97) rotate(-1.5deg); } }
@keyframes pw-sweat { 0% { opacity: 0; transform: translateY(-20%); } 25%, 70% { opacity: 1; } 100% { opacity: 0; transform: translateY(70%); } }
@keyframes pw-snooze { 0%, 100% { transform: scale(1.025, .96); } 50% { transform: scale(.99, 1.02); } }
@keyframes pw-zzz { 0% { opacity: 0; transform: translate(-4px, 6px) scale(.6); } 25%, 60% { opacity: 1; } 85%, 100% { opacity: 0; transform: translate(4px, -6px) scale(1.05); } }
@keyframes pw-shades { from { opacity: 0; transform: translateY(-190%); } }
@keyframes pw-sway { 0%, 100% { transform: rotate(-3deg); } 50% { transform: rotate(3deg); } }
@keyframes pw-rain { 0% { opacity: 0; transform: translateY(-14px); } 20%, 75% { opacity: .9; } 100% { opacity: 0; transform: translateY(34px); } }
@keyframes pw-snow { 0% { opacity: 0; transform: translate(-3px, -12px) rotate(0); } 20%, 75% { opacity: 1; } 50% { transform: translate(4px, 8px) rotate(60deg); } 100% { opacity: 0; transform: translate(-3px, 30px) rotate(120deg); } }
@keyframes pw-shiver { 0%, 60%, 100% { transform: translateX(0); } 64%, 72%, 80%, 88% { transform: translateX(-1.2%); } 68%, 76%, 84%, 92% { transform: translateX(1.2%); } }
@keyframes pw-rock { 0%, 100% { transform: rotate(-4deg); } 50% { transform: rotate(4deg); } }
@keyframes pw-look { 0%, 100% { transform: translate(1%, -14%); } 50% { transform: translate(5%, -18%); } }
@keyframes pw-bubble { 0% { opacity: 0; transform: translateY(8px) scale(.5); } 30%, 65% { opacity: 1; } 100% { opacity: 0; transform: translateY(-6px) scale(1.08); } }
@keyframes pw-talk { from { transform: scale(.82, .5); } to { transform: scaleY(1); } }
@keyframes pw-show { 0% { opacity: 1; } 100% { opacity: 0; } }
@keyframes pw-hide { 0% { opacity: 0; } 100% { opacity: 1; } }
@keyframes pw-heart { 0% { opacity: 0; transform: translateY(12px) scale(.3); } 25%, 60% { opacity: 1; } 100% { opacity: 0; transform: translateY(-12px) scale(1.05); } }
@keyframes pw-hop { 0% { transform: translateY(0) scale(1, 1); } 15% { transform: translateY(0) scale(1.09, .88); } 45% { transform: translateY(-14%) scale(.95, 1.06); } 75% { transform: translateY(0) scale(1.07, .92); } 100% { transform: translateY(0) scale(1, 1); } }
@keyframes pw-wiggle { 0%, 100% { transform: rotate(0); } 25% { transform: rotate(-7deg); } 75% { transform: rotate(7deg); } }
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
