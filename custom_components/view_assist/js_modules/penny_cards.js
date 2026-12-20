/*
 * Penny cards: modal cards for the Penny wall screen (portrait 1080x1920, shown in
 * Browser Mod popups over Beacon). Styled to match Beacon: cream #FAF9F6, white cards,
 * Fraunces display type, Inter text, blue #3B82F6 accent.
 *
 * Cards:
 *   custom:penny-weather   entity: weather.home
 *   custom:penny-agenda    entities: [calendar.x, ...], day: today|tomorrow
 *   custom:penny-list      entity: todo.shopping_list, highlight: "milk"
 *   custom:penny-timer     entity: sensor.kitchen (View Assist device)
 *   custom:penny-confirm   icon: mdi:lightbulb-off, title: "Kitchen lights off", subtitle: ""
 *   custom:penny-answer    question: "...", answer: "..."
 */

const PENNY_VERSION = "0.3.0";

/* Penny the whale. Original mascot; animations come later. */
const PENNY_WHALE = `<svg class="whale" aria-label="Penny" xmlns="http://www.w3.org/2000/svg" viewBox="-2 0 126 126"> <defs> <radialGradient id="pwBody" cx="40%" cy="35%" r="70%"> <stop offset="0" stop-color="#7DB0FF"/> <stop offset="1" stop-color="#3B82F6"/> </radialGradient> <clipPath id="pwClip"><ellipse cx="56" cy="68" rx="44" ry="38"/></clipPath> </defs> <g fill="#93C5FD"> <path d="M46 26 C43 20 44 14 47 10 C50 14 51 20 48 26 Z"/> <path d="M38 30 C33 27 30 22 30 18 C35 19 39 23 40 28 Z"/> <path d="M56 30 C58 25 62 21 66 20 C66 24 63 28 58 31 Z"/> </g> <path d="M90 56 C98 52 103 46 104 38 C106 33 104 29 100 27 C106 26 111 29 112 34 C115 29 120 28 121 32 C118 38 112 42 106 44 C104 54 100 62 94 68 Z" fill="#3B82F6"/> <ellipse cx="56" cy="68" rx="44" ry="38" fill="url(#pwBody)"/> <g clip-path="url(#pwClip)"> <ellipse cx="54" cy="98" rx="40" ry="22" fill="#E3EEFF"/> </g> <path d="M17 74 C10 76 6 82 7 86 C13 86 18 83 21 78 Z" fill="#3B82F6"/> <ellipse cx="34" cy="74" rx="6" ry="3.6" fill="#FFB8C8" opacity=".9"/> <ellipse cx="76" cy="74" rx="6" ry="3.6" fill="#FFB8C8" opacity=".9"/> <circle cx="42" cy="64" r="5" fill="#1C1B18"/> <circle cx="68" cy="64" r="5" fill="#1C1B18"/> <circle cx="43.8" cy="62.2" r="1.7" fill="#fff"/> <circle cx="69.8" cy="62.2" r="1.7" fill="#fff"/> <path d="M50 72 Q55 77.5 60 72" fill="none" stroke="#1C1B18" stroke-width="2.6" stroke-linecap="round"/> <ellipse cx="38" cy="44" rx="9" ry="5" fill="#fff" opacity=".35" transform="rotate(-25 38 44)"/> </svg>`;
window.PENNY_WHALE = PENNY_WHALE;
const head = (label) => `<div class="head">${PENNY_WHALE}<div class="label">${label}</div></div>`;

const BASE_CSS = `
  :host { display: block; font-family: Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #1C1B18; }
  .label { font-size: 22px; font-weight: 600; letter-spacing: .14em; text-transform: uppercase; color: #9A958C; }
  .serif { font-family: Fraunces, Georgia, "DejaVu Serif", serif; }
  .card { background: #FFFFFF; border-radius: 28px; padding: 28px 32px; box-shadow: 0 1px 2px rgba(0,0,0,.04); overflow: hidden; }
  .muted { color: #77736B; }
  .blue { color: #3B82F6; }
  ha-icon { display: inline-flex; }
  .stack > * + * { margin-top: 24px; }
  .pad { padding: 20px 12px 12px; }
  .head { display: flex; align-items: center; gap: 14px; }
  .head .whale { width: 64px; height: 64px; flex: none; margin: -8px 0 -8px -6px; }
`;

const WEATHER = {
  "clear-night": ["mdi:weather-night", "#6366F1", "Clear"],
  cloudy: ["mdi:weather-cloudy", "#94A3B8", "Cloudy"],
  exceptional: ["mdi:alert-circle-outline", "#EF4444", "Unusual weather"],
  fog: ["mdi:weather-fog", "#94A3B8", "Fog"],
  hail: ["mdi:weather-hail", "#60A5FA", "Hail"],
  lightning: ["mdi:weather-lightning", "#F59E0B", "Storms"],
  "lightning-rainy": ["mdi:weather-lightning-rainy", "#F59E0B", "Storms"],
  partlycloudy: ["mdi:weather-partly-cloudy", "#F5B400", "Partly cloudy"],
  pouring: ["mdi:weather-pouring", "#3B82F6", "Heavy rain"],
  rainy: ["mdi:weather-rainy", "#3B82F6", "Rain"],
  snowy: ["mdi:weather-snowy", "#60A5FA", "Snow"],
  "snowy-rainy": ["mdi:weather-snowy-rainy", "#60A5FA", "Sleet"],
  sunny: ["mdi:weather-sunny", "#F5B400", "Sunny"],
  windy: ["mdi:weather-windy", "#94A3B8", "Windy"],
  "windy-variant": ["mdi:weather-windy-variant", "#94A3B8", "Windy"],
};
const wx = (c) => WEATHER[c] || ["mdi:weather-cloudy", "#94A3B8", c || ""];

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (m) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}

class PennyBase extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
  }
  setConfig(config) {
    this._config = config || {};
    this._rendered = false;
  }
  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this.load();
    else this.update();
  }
  getCardSize() { return 6; }
  async load() { this.render(); }
  update() {}
  render() {}
  put(html, css = "") {
    this.shadowRoot.innerHTML = `<style>${BASE_CSS}${css}</style>${html}`;
  }
}

/* ---------------------------------------------------------------- weather */
class PennyWeather extends PennyBase {
  async load() {
    const entity = this._config.entity || "weather.home";
    this._hourly = [];
    this._daily = [];
    this.render();
    const sub = (type, key) =>
      this._hass.connection.subscribeMessage(
        (msg) => { this[key] = msg.forecast || []; this.render(); },
        { type: "weather/subscribe_forecast", forecast_type: type, entity_id: entity }
      );
    try {
      this._unsubs = [await sub("hourly", "_hourly"), await sub("daily", "_daily")];
    } catch (e) {
      console.warn("penny-weather: forecast subscribe failed", e);
    }
  }
  disconnectedCallback() {
    (this._unsubs || []).forEach((u) => { try { u(); } catch (e) {} });
  }
  update() {
    const st = this._hass.states[this._config.entity || "weather.home"];
    if (st && st.last_updated !== this._last) { this._last = st.last_updated; this.render(); }
  }
  render() {
    const st = this._hass && this._hass.states[this._config.entity || "weather.home"];
    if (!st) { this.put(`<div class="card">Weather unavailable</div>`); return; }
    const a = st.attributes;
    const [icon, color, label] = wx(st.state);
    const today = this._daily[0];
    const hi = today ? Math.round(today.temperature) : null;
    const lo = today && today.templow != null ? Math.round(today.templow) : null;

    const hours = this._hourly.slice(0, 6).map((h) => {
      const d = new Date(h.datetime);
      const t = d.toLocaleTimeString([], { hour: "numeric" }).replace(" ", "").toLowerCase();
      const [hi2, hc] = wx(h.condition);
      return `<div class="hour"><div class="muted ht">${esc(t)}</div>
        <ha-icon icon="${hi2}" style="color:${hc}"></ha-icon>
        <div class="hv">${Math.round(h.temperature)}°</div>
        ${h.precipitation_probability ? `<div class="pp">${Math.round(h.precipitation_probability)}%</div>` : `<div class="pp">&nbsp;</div>`}</div>`;
    }).join("");

    const days = this._daily.slice(0, 5);
    const allLo = Math.min(...days.map((d) => d.templow ?? d.temperature));
    const allHi = Math.max(...days.map((d) => d.temperature));
    const span = Math.max(1, allHi - allLo);
    const rows = days.map((d, i) => {
      const dt = new Date(d.datetime);
      const name = i === 0 ? "Today" : dt.toLocaleDateString([], { weekday: "short" });
      const [di, dc] = wx(d.condition);
      const l = d.templow ?? d.temperature;
      const left = ((l - allLo) / span) * 100;
      const width = Math.max(6, ((d.temperature - l) / span) * 100);
      return `<div class="day"><div class="dn">${esc(name)}</div>
        <ha-icon icon="${di}" style="color:${dc}"></ha-icon>
        <div class="dl muted">${Math.round(l)}°</div>
        <div class="bar"><span style="left:${left}%;width:${width}%"></span></div>
        <div class="dh">${Math.round(d.temperature)}°</div></div>`;
    }).join("");

    this.put(`
      <div class="stack pad">
        <div class="now">
          ${head(esc(this._config.title || "Weather right now"))}
          <div class="hero">
            <div class="temp serif blue">${Math.round(a.temperature)}<span class="deg">°</span></div>
            <div class="side">
              <div class="cond serif"><ha-icon icon="${icon}" style="color:${color}"></ha-icon>${esc(label)}</div>
              ${hi != null ? `<div class="hilo">High ${hi}°  ·  Low ${lo}°</div>` : ""}
              <div class="meta muted">Humidity ${a.humidity ?? "–"}%  ·  Wind ${Math.round(a.wind_speed ?? 0)} ${esc(a.wind_speed_unit || "")}</div>
            </div>
          </div>
        </div>
        ${hours ? `<div class="card hours">${hours}</div>` : ""}
        ${rows ? `<div class="card days">${rows}</div>` : ""}
      </div>`,
      `
      .now { padding: 4px 4px 8px; }
      .hero { display: flex; align-items: center; gap: 36px; margin-top: 8px; }
      .temp { font-size: 184px; line-height: .95; font-weight: 600; letter-spacing: -.02em; display: flex; }
      .deg { font-size: 96px; line-height: 1.1; margin-left: 4px; }
      .cond { font-size: 54px; display: flex; align-items: center; gap: 14px; }
      .cond ha-icon { --mdc-icon-size: 64px; }
      .hilo { font-size: 32px; margin-top: 10px; font-weight: 600; }
      .meta { font-size: 26px; margin-top: 6px; }
      .hours { display: grid; grid-template-columns: repeat(6, 1fr); text-align: center; padding: 26px 12px; }
      .hour ha-icon { --mdc-icon-size: 52px; margin: 10px 0 6px; }
      .ht { font-size: 24px; }
      .hv { font-size: 34px; font-weight: 600; }
      .pp { font-size: 20px; color: #3B82F6; margin-top: 2px; }
      .days { padding: 14px 32px; }
      .day { display: grid; grid-template-columns: 120px 64px 70px 1fr 70px; align-items: center; gap: 16px; padding: 14px 0; font-size: 32px; }
      .day + .day { border-top: 1px solid #F0ECE5; }
      .dn { font-weight: 600; }
      .day ha-icon { --mdc-icon-size: 46px; }
      .dl { text-align: right; }
      .dh { font-weight: 600; }
      .bar { position: relative; height: 10px; border-radius: 5px; background: #F0ECE5; }
      .bar span { position: absolute; top: 0; bottom: 0; border-radius: 5px; background: linear-gradient(90deg, #60A5FA, #F5B400); }
      `);
  }
}

/* ----------------------------------------------------------------- agenda */
class PennyAgenda extends PennyBase {
  async load() {
    this._events = null;
    this.render();
    const ents = this._config.entities || ["calendar.grana_family"];
    const dayOffset = this._config.day === "tomorrow" ? 1 : 0;
    const start = new Date(); start.setHours(0, 0, 0, 0); start.setDate(start.getDate() + dayOffset);
    const end = new Date(start); end.setDate(end.getDate() + 1);
    const all = [];
    await Promise.all(ents.map(async (e) => {
      try {
        const list = await this._hass.callApi("GET", `calendars/${e}?start=${start.toISOString()}&end=${end.toISOString()}`);
        list.forEach((ev) => all.push({ ...ev, _cal: e }));
      } catch (err) { console.warn("penny-agenda", e, err); }
    }));
    const t = (x) => new Date(x.start.dateTime || x.start.date + "T00:00:00").getTime();
    all.sort((a, b) => t(a) - t(b));
    this._events = all;
    this._day = start;
    this.render();
  }
  render() {
    const colors = this._config.colors || {};
    const palette = ["#F59E0B", "#3B82F6", "#10B981", "#EC4899", "#8B5CF6"];
    const ents = this._config.entities || ["calendar.grana_family"];
    const day = this._day || new Date();
    const title = this._config.day === "tomorrow" ? "Tomorrow" : "Today";
    const dateStr = day.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
    let body;
    if (this._events === null) body = `<div class="empty muted">Loading…</div>`;
    else if (!this._events.length) body = `<div class="empty muted">Nothing on the calendar. Enjoy the free time.</div>`;
    else body = this._events.map((ev) => {
      const allDay = !!ev.start.date;
      const s = new Date(ev.start.dateTime || ev.start.date);
      const e = new Date(ev.end.dateTime || ev.end.date);
      const fmt = (d) => d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
      const when = allDay ? "All day" : `${fmt(s)}`;
      const until = allDay ? "" : `until ${fmt(e)}`;
      const c = colors[ev._cal] || palette[ents.indexOf(ev._cal) % palette.length];
      const calName = (this._hass.states[ev._cal] && this._hass.states[ev._cal].attributes.friendly_name) || "";
      const now = Date.now();
      let chip = "";
      if (!allDay && this._config.day !== "tomorrow") {
        if (s.getTime() <= now && e.getTime() > now) chip = `<span class="chip now">Happening now</span>`;
        else if (s.getTime() > now) {
          const mins = Math.round((s.getTime() - now) / 60000);
          chip = `<span class="chip">${mins < 60 ? `In ${mins} min` : `In ${Math.round(mins / 60)} hr${Math.round(mins / 60) > 1 ? "s" : ""}`}</span>`;
        } else chip = `<span class="chip past">Earlier</span>`;
      }
      return `<div class="ev" style="--c:${c}"><div class="when"><div class="t">${esc(when)}</div><div class="u muted">${esc(until)}</div></div>
        <div class="what"><div class="cal" style="color:${c}">${esc(calName)}</div><div class="title">${esc(ev.summary)}</div>${ev.location ? `<div class="loc muted">${esc(ev.location)}</div>` : ""}${chip}</div></div>`;
    }).join("");
    this.put(`<div class="stack pad"><div>${head(title)}<div class="h serif">${esc(dateStr)}</div></div>
      <div class="card list">${body}</div></div>`,
      `
      .h { font-size: 64px; margin-top: 6px; line-height: 1.05; }
      .list { padding: 8px 32px; }
      .ev { display: grid; grid-template-columns: 200px 1fr; gap: 24px; padding: 24px 0 24px 24px; position: relative; }
      .ev::before { content: ""; position: absolute; left: 0; top: 22px; bottom: 22px; width: 8px; border-radius: 4px; background: var(--c); }
      .ev + .ev { border-top: 1px solid #F0ECE5; }
      .t { font-size: 32px; font-weight: 600; }
      .u { font-size: 22px; margin-top: 4px; }
      .title { font-size: 36px; font-weight: 600; line-height: 1.2; }
      .loc { font-size: 24px; margin-top: 6px; }
      .cal { font-size: 20px; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; margin-bottom: 6px; }
      .chip { display: inline-block; margin-top: 12px; font-size: 22px; font-weight: 600; color: #3B82F6; background: #EFF6FF; padding: 6px 16px; border-radius: 999px; }
      .chip.now { color: #047857; background: #ECFDF5; }
      .chip.past { color: #8A857C; background: #F4F1EC; }
      .empty { font-size: 32px; padding: 36px 0; text-align: center; }
      `);
  }
}

/* ------------------------------------------------------------------- list */
class PennyList extends PennyBase {
  async load() {
    this._items = null;
    this.render();
    const entity = this._config.entity || "todo.shopping_list";
    if (this._config.items) { this._items = this._config.items.map((x) => (typeof x === "string" ? { summary: x, status: "needs_action" } : x)); this.render(); return; }
    try {
      this._unsub = await this._hass.connection.subscribeMessage(
        (msg) => { this._items = msg.items || []; this.render(); },
        { type: "todo/item/subscribe", entity_id: entity }
      );
    } catch (e) {
      console.warn("penny-list", e);
      this._items = [];
      this.render();
    }
  }
  disconnectedCallback() { try { this._unsub && this._unsub(); } catch (e) {} }
  render() {
    const entity = this._config.entity || "todo.shopping_list";
    const st = this._hass && this._hass.states[entity];
    const name = this._config.title || (st && st.attributes.friendly_name) || "List";
    const hl = (this._config.highlight || "").toLowerCase();
    let body;
    if (this._items === null) body = `<div class="empty muted">Loading…</div>`;
    else {
      const open = this._items.filter((i) => i.status !== "completed");
      const done = this._items.filter((i) => i.status === "completed").slice(0, 3);
      if (!open.length && !done.length) body = `<div class="empty muted">The list is empty.</div>`;
      else body = open.map((i) => `<div class="it ${hl && i.summary.toLowerCase().includes(hl) ? "new" : ""}"><span class="box"></span><span>${esc(i.summary)}</span>${hl && i.summary.toLowerCase().includes(hl) ? `<span class="tag">Added</span>` : ""}</div>`).join("")
        + done.map((i) => `<div class="it done"><span class="box on"><ha-icon icon="mdi:check"></ha-icon></span><span>${esc(i.summary)}</span></div>`).join("");
      this._count = open.length;
    }
    this.put(`<div class="stack pad"><div>${head(this._count != null ? `${this._count} ${this._count === 1 ? "item" : "items"}` : "List")}<div class="h serif">${esc(name)}</div></div>
      <div class="card list">${body}</div></div>`,
      `
      .h { font-size: 64px; margin-top: 6px; }
      .list { padding: 8px 32px; }
      .it { display: flex; align-items: center; gap: 22px; font-size: 36px; padding: 22px 0; }
      .it + .it { border-top: 1px solid #F0ECE5; }
      .box { width: 40px; height: 40px; border-radius: 12px; border: 3px solid #D6D1C7; flex: none; display: inline-flex; align-items: center; justify-content: center; }
      .box.on { background: #3B82F6; border-color: #3B82F6; color: white; }
      .box ha-icon { --mdc-icon-size: 28px; }
      .done span:last-child { color: #A8A39A; text-decoration: line-through; }
      .new { background: #EFF6FF; margin: 0 -32px; padding: 22px 32px; }
      .tag { margin-left: auto; font-size: 22px; font-weight: 600; color: #3B82F6; background: #DBEAFE; padding: 6px 16px; border-radius: 999px; }
      .empty { font-size: 32px; padding: 36px 0; text-align: center; }
      `);
  }
}

/* ------------------------------------------------------------------ timer */
class PennyTimer extends PennyBase {
  load() {
    this.render();
    this._tick = setInterval(() => this.render(), 1000);
  }
  disconnectedCallback() { clearInterval(this._tick); }
  timers() {
    const st = this._hass && this._hass.states[this._config.entity || "sensor.kitchen"];
    const t = this._config.timers || (st && st.attributes.timers) || [];
    return t.filter((x) => x.status !== "expired" || this._config.show_expired);
  }
  render() {
    const list = this.timers();
    const now = Date.now();
    const items = list.map((t) => {
      // View Assist timer output: expires / original_expiry / created_at are ISO datetimes
      const ts = (v) => (v ? new Date(v).getTime() : NaN);
      const exp = ts(t.expires) || ts(t.expires_at) || now;
      const created = ts(t.created_at) || now;
      const total = Math.max(1, ((ts(t.original_expiry) || exp) - created) / 1000);
      const left = Math.max(0, Math.round((exp - now) / 1000));
      const frac = Math.max(0, Math.min(1, left / total));
      const mm = Math.floor(left / 60), ss = String(left % 60).padStart(2, "0");
      const hh = Math.floor(mm / 60);
      const text = hh ? `${hh}:${String(mm % 60).padStart(2, "0")}:${ss}` : `${mm}:${ss}`;
      const r = 150, c = 2 * Math.PI * r;
      return `<div class="timer">
        <svg viewBox="0 0 360 360"><circle cx="180" cy="180" r="${r}" class="track"/><circle cx="180" cy="180" r="${r}" class="prog" style="stroke-dasharray:${c};stroke-dashoffset:${c * (1 - frac)}"/></svg>
        <div class="center"><div class="left serif">${text}</div><div class="nm muted">${esc(t.name ? `${t.name} timer` : (t.extra_info && t.extra_info.sentence ? `${t.extra_info.sentence} timer` : "Timer"))}</div></div></div>`;
    }).join("");
    this.put(`<div class="stack pad">${head(list.length > 1 ? `${list.length} timers` : "Timer")}
      ${items ? `<div class="grid">${items}</div>` : `<div class="card empty muted">No timers running.</div>`}</div>`,
      `
      .grid { display: flex; flex-wrap: wrap; gap: 24px; justify-content: center; }
      .timer { position: relative; width: 420px; height: 420px; }
      svg { width: 100%; height: 100%; transform: rotate(-90deg); }
      .track { fill: none; stroke: #F0ECE5; stroke-width: 22; }
      .prog { fill: none; stroke: #3B82F6; stroke-width: 22; stroke-linecap: round; transition: stroke-dashoffset 1s linear; }
      .center { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }
      .left { font-size: 104px; font-weight: 600; }
      .nm { font-size: 28px; margin-top: 6px; }
      .empty { font-size: 32px; text-align: center; padding: 36px; }
      `);
  }
}

/* ---------------------------------------------------------------- confirm */
class PennyConfirm extends PennyBase {
  render() {
    const c = this._config;
    const color = c.color || "#3B82F6";
    this.put(`<div class="wrap"><div class="badge" style="--c:${color}"><ha-icon icon="${esc(c.icon || "mdi:check")}"></ha-icon>${PENNY_WHALE}</div>
      <div class="t serif">${esc(c.title || "Done")}</div>${c.subtitle ? `<div class="s muted">${esc(c.subtitle)}</div>` : ""}</div>`,
      `
      .wrap { display: flex; flex-direction: column; align-items: center; text-align: center; padding: 48px 12px 28px; }
      .badge { width: 200px; height: 200px; border-radius: 50%; background: color-mix(in srgb, var(--c) 14%, white); color: var(--c); display: flex; align-items: center; justify-content: center; }
      .badge { position: relative; }
      .badge ha-icon { --mdc-icon-size: 112px; }
      .badge .whale { position: absolute; width: 104px; height: 104px; right: -46px; bottom: -18px; }
      .t { font-size: 64px; margin-top: 32px; line-height: 1.1; }
      .s { font-size: 30px; margin-top: 12px; }
      `);
  }
}

/* ----------------------------------------------------------------- answer */
class PennyAnswer extends PennyBase {
  render() {
    const c = this._config;
    // Claude replies can carry light markdown; keep the words, drop the symbols.
    const answer = String(c.answer || "").replace(/\*\*|__|`|^#+\s*/gm, "").replace(/^\s*[-*]\s+/gm, "• ").trim();
    const size = answer.length > 320 ? 34 : answer.length > 180 ? 40 : answer.length > 90 ? 46 : 54;
    this.put(`<div class="stack pad">${head("Penny")}${c.question ? `<div class="q muted">“${esc(c.question)}”</div>` : ""}
      <div class="a serif" style="font-size:${size}px">${esc(answer).replace(/\n+/g, "<br>")}</div></div>`,
      `
      .q { font-size: 30px; }
      .a { line-height: 1.3; max-height: 1300px; overflow: hidden; }
      `);
  }
}

const CARDS = {
  "penny-weather": PennyWeather,
  "penny-agenda": PennyAgenda,
  "penny-list": PennyList,
  "penny-timer": PennyTimer,
  "penny-confirm": PennyConfirm,
  "penny-answer": PennyAnswer,
};
for (const [name, cls] of Object.entries(CARDS)) {
  if (!customElements.get(name)) customElements.define(name, cls);
}
window.customCards = window.customCards || [];
for (const name of Object.keys(CARDS)) {
  if (!window.customCards.find((c) => c.type === name)) {
    window.customCards.push({ type: name, name: name.replace("-", " "), description: "Penny wall screen card" });
  }
}
console.info(`%cPENNY CARDS ${PENNY_VERSION}`, "color:#3B82F6;font-weight:bold");
