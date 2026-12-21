/*
 * Penny wall page: the full-screen home dashboard on the Grana family's wall
 * (1080 x 1920 portrait). Registered as the Home Assistant panel /penny by
 * penny/wall_panel.py.
 *
 * Data: family members (names, colours, emoji, calendars) come from Beacon's
 * server; everything else from Home Assistant (presence, weather, calendars,
 * to-do lists, lights, shades, cameras, media). Beacon stays one tap away.
 */
const PENNY_WALL_VERSION = "0.1.2";

const WALL_DEFAULTS = {
  weather: "weather.home",
  va: "sensor.kitchen",
  intercom: "sensor.307_third_st_front_door_call_status",
  beacon_addon: "bc015843_beacon",
  beacon_path: "/bc015843_beacon",
  people: [
    { name: "John", person: "person.jonathan_grana" },
    { name: "Steph", person: "person.stephanie_grana" },
  ],
  cameras: [
    { name: "Nursery", stream: "nursery" },
    { name: "Front door", door: true, entity: "camera.307_third_st_front_door_main_door_station" },
    { name: "Living room", stream: "living_room" },
  ],
  rooms: [
    { name: "Living Room", light: "light.living_room", cover: "cover.living_room_shades" },
    { name: "Dining Room", light: "light.dining_room", cover: "cover.dining_room_shades" },
    { name: "Kitchen", light: "light.kitchen" },
    { name: "Hallway", light: "light.hallway_hallway", temp: "sensor.hallway_hallway_temperature",
      humidity: "sensor.hallway_hallway_humidity", climate: "climate.hallway_hallway" },
    { name: "Nursery", light: "light.nursery", noise: "input_boolean.nursery_white_noise", camera: "nursery" },
    { name: "Office", light: "light.office_fan_light", fan: "fan.office_fan" },
    { name: "Bedroom", light: "light.master_bedroom_master_bedroom", cover: "cover.bedroom_shades" },
    { name: "Front Door", lock: "lock.307_third_st_front_door_main_door_station_lock", door: true },
  ],
  tasks: [
    { title: "John", entity: "todo.john_tasks", member: "John" },
    { title: "Steph", entity: "todo.steph_tasks", member: "Steph" },
    { title: "Family", entity: "todo.tasks", member: "Family" },
    { title: "Grocery", entity: "todo.shopping_list", emoji: "🛒" },
  ],
  calendar: { days: 5, start: 8, end: 20 },
  hidden_players: ["media_player.haos_kiosk", "media_player.penny_preview", "media_player.penny_media_player"],
  nest_refresh_min: 10,
  door_refresh_min: 5,
};

const wesc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const WX_ICON = {
  "clear-night": "weather-night", cloudy: "weather-cloudy", fog: "weather-fog", hail: "weather-hail",
  lightning: "weather-lightning", "lightning-rainy": "weather-lightning-rainy", partlycloudy: "weather-partly-cloudy",
  pouring: "weather-pouring", rainy: "weather-rainy", snowy: "weather-snowy", "snowy-rainy": "weather-snowy-rainy",
  sunny: "weather-sunny", windy: "weather-windy", "windy-variant": "weather-windy-variant", exceptional: "alert-circle-outline",
};
const WX_TEXT = {
  "clear-night": "Clear", cloudy: "Cloudy", fog: "Fog", hail: "Hail", lightning: "Storms", "lightning-rainy": "Storms",
  partlycloudy: "Partly cloudy", pouring: "Heavy rain", rainy: "Rain", snowy: "Snow", "snowy-rainy": "Sleet",
  sunny: "Sunny", windy: "Windy", "windy-variant": "Windy", exceptional: "Alert",
};

const fmtTime = (d, withMin = true) => d.toLocaleTimeString("en-US", withMin ? { hour: "numeric", minute: "2-digit" } : { hour: "numeric" });
const dayKey = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
const addDays = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
const hexA = (hex, a) => {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
  if (!m) return `rgba(96,165,250,${a})`;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
};

const WALL_CSS = `
:host { display: block; height: 100vh; overflow: hidden; color: #eaf0ff;
  font-family: Inter, "DejaVu Sans", system-ui, sans-serif; -webkit-font-smoothing: antialiased;
  background: radial-gradient(1200px 900px at 0% 0%, #1d2b4f 0%, transparent 60%),
              radial-gradient(1000px 800px at 100% 100%, #172338 0%, transparent 60%), #0b1120; }
* { box-sizing: border-box; }
button { font: inherit; color: inherit; -webkit-tap-highlight-color: transparent; }
.wall { height: 100%; display: grid; gap: 18px; padding: 34px 34px 28px;
  grid-template-rows: 160px 232px 186px minmax(0, 1fr) 316px 196px 84px; }
.card { background: rgba(255,255,255,.055); border: 1px solid rgba(255,255,255,.08); border-radius: 30px; }
.label { font-size: 19px; letter-spacing: .14em; text-transform: uppercase; color: #8b9bb8; font-weight: 600; }
.muted { color: #8b9bb8; }
.serif { font-family: Fraunces, Georgia, serif; }
ha-icon { --mdc-icon-size: 34px; }
.tap:active { transform: scale(.97); }

/* header */
.head { display: grid; grid-template-columns: auto 1fr auto; gap: 26px; align-items: center; }
.clock .t { font-family: Fraunces, Georgia, serif; font-size: 128px; line-height: .9; font-weight: 600; letter-spacing: -.02em; }
.clock .t small { font-size: 42px; font-weight: 500; margin-left: 10px; letter-spacing: 0; }
.clock .d { font-size: 30px; color: #b8c4dc; margin-top: 14px; }
.alerts { display: flex; flex-direction: column; gap: 10px; align-self: start; padding-top: 6px; min-width: 0; }
.alert { display: flex; align-items: center; gap: 14px; padding: 12px 18px; border-radius: 20px; font-size: 22px;
  background: rgba(255,255,255,.07); border: 1px solid rgba(255,255,255,.1); white-space: nowrap; overflow: hidden; }
.alert b { font-weight: 600; } .alert span { overflow: hidden; text-overflow: ellipsis; }
.alert ha-icon { --mdc-icon-size: 28px; flex: none; }
.alert.red { background: rgba(239,68,68,.2); border-color: rgba(248,113,113,.5); animation: pulse 1.6s ease-in-out infinite; }
.alert.amber { background: rgba(245,158,11,.16); border-color: rgba(251,191,36,.35); }
.alert.indigo { background: rgba(129,140,248,.16); border-color: rgba(165,180,252,.3); }
@keyframes pulse { 50% { background: rgba(239,68,68,.34); } }
.people { display: flex; gap: 14px; }
.person { width: 128px; padding: 14px 8px 12px; text-align: center; }
.av { width: 64px; height: 64px; margin: 0 auto 8px; border-radius: 50%; display: grid; place-items: center; font-size: 34px;
  border: 3px solid transparent; }
.person .n { font-size: 22px; font-weight: 600; }
.person .s { font-size: 18px; margin-top: 2px; color: #8b9bb8; }
.person.home .s { color: #4ade80; }
.person.away .av { filter: grayscale(.6); opacity: .7; }

/* weather */
.wx { display: grid; grid-template-columns: 250px 1fr 1px 1fr; gap: 22px; align-items: center; padding: 22px 30px; }
.wx .now { display: grid; grid-template-columns: auto 1fr; column-gap: 14px; align-items: center; }
.wx .now ha-icon { --mdc-icon-size: 76px; color: #fcd34d; grid-row: span 2; }
.wx .now .tmp { font-family: Fraunces, Georgia, serif; font-size: 78px; line-height: 1; font-weight: 600; }
.wx .now .cond { font-size: 22px; color: #b8c4dc; }
.wx .now .hl { grid-column: 1 / -1; font-size: 20px; color: #8b9bb8; margin-top: 12px; }
.wx .row { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; text-align: center; }
.wx .slot .h { font-size: 18px; color: #8b9bb8; white-space: nowrap; } .wx .slot ha-icon { --mdc-icon-size: 38px; color: #c7d2fe; margin: 8px 0 4px; }
.wx .slot .v { font-size: 24px; font-weight: 600; white-space: nowrap; } .wx .slot .lo { font-size: 18px; color: #8b9bb8; }
.wx .sep { align-self: stretch; background: rgba(255,255,255,.08); }
.chips { grid-column: 1 / -1; display: flex; gap: 12px; }
.chip { flex: 1; display: flex; justify-content: space-between; align-items: center; padding: 10px 18px; border-radius: 18px;
  background: rgba(255,255,255,.05); font-size: 20px; color: #b8c4dc; } .chip b { color: #eaf0ff; font-weight: 600; }

/* cameras */
.cams { display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; }
.cam { position: relative; overflow: hidden; border-radius: 26px; background: linear-gradient(135deg, #1f2b46, #121a2c);
  border: 1px solid rgba(255,255,255,.08); padding: 0; cursor: pointer; }
.cam img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: 0; transition: opacity .6s; }
.cam img.ok { opacity: 1; }
.cam .ph { position: absolute; inset: 0; display: grid; place-items: center; color: #52627f; }
.cam .ph ha-icon { --mdc-icon-size: 56px; }
.cam .tag { position: absolute; left: 14px; top: 12px; padding: 6px 14px; border-radius: 14px; font-size: 19px; font-weight: 600;
  background: rgba(8,12,24,.6); }
.cam .age { position: absolute; left: 14px; bottom: 12px; font-size: 16px; color: #cbd5e1; padding: 4px 10px; border-radius: 10px; background: rgba(8,12,24,.5); }
.cam .live { position: absolute; right: 14px; bottom: 12px; display: flex; gap: 6px; align-items: center; font-size: 16px;
  padding: 5px 12px; border-radius: 12px; background: rgba(8,12,24,.6); }
.cam .live i { width: 9px; height: 9px; border-radius: 50%; background: #ef4444; }

/* calendar */
.cal { display: grid; grid-template-rows: auto auto auto minmax(0, 1fr); padding: 20px 24px 18px; min-height: 0; }
.cal .top { display: flex; align-items: center; gap: 18px; margin-bottom: 14px; }
.cal .rng { font-family: Fraunces, Georgia, serif; font-size: 34px; font-weight: 600; }
.cal .next { margin-left: auto; display: flex; align-items: center; gap: 12px; padding: 10px 18px; border-radius: 18px;
  background: rgba(59,130,246,.18); border: 1px solid rgba(96,165,250,.35); font-size: 21px; max-width: 560px; overflow: hidden; white-space: nowrap; }
.cal .next b { font-weight: 600; } .cal .next span { overflow: hidden; text-overflow: ellipsis; }
.cal .days, .cal .allday, .cal .grid { display: grid; grid-template-columns: 70px repeat(var(--days), 1fr); }
.cal .days div { text-align: center; font-size: 21px; color: #b8c4dc; padding-bottom: 8px; }
.cal .days div.today { color: #fff; font-weight: 700; }
.cal .days div.today span { background: #3b82f6; border-radius: 14px; padding: 3px 12px; }
.cal .allday { min-height: 8px; margin-bottom: 6px; }
.cal .allday .ad { display: flex; flex-direction: column; gap: 4px; padding: 0 4px; }
.cal .allday .ev { position: static; height: 30px; padding: 3px 10px; }
.cal .grid { position: relative; min-height: 0; border-top: 1px solid rgba(255,255,255,.08); }
.cal .hrs { position: relative; }
.cal .hrs div { position: absolute; right: 12px; font-size: 16px; color: #64748b; transform: translateY(-50%); }
.cal .col { position: relative; border-left: 1px solid rgba(255,255,255,.06); }
.cal .col.today { background: rgba(59,130,246,.06); }
.cal .line { position: absolute; left: 0; right: 0; border-top: 1px solid rgba(255,255,255,.05); }
.cal .now { position: absolute; left: -4px; right: 0; border-top: 2px solid #f87171; z-index: 3; }
.cal .now:before { content: ""; position: absolute; left: -3px; top: -6px; width: 10px; height: 10px; border-radius: 50%; background: #f87171; }
.ev { position: absolute; border-radius: 10px; padding: 4px 8px; overflow: hidden; font-size: 17px; line-height: 1.2;
  border-left: 5px solid; z-index: 2; }
.ev b { display: block; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ev small { display: block; font-size: 14px; opacity: .8; white-space: nowrap; }
.ev.short { padding: 2px 8px; display: flex; align-items: center; } .ev.short small { display: none; } .ev.short b { font-size: 15px; }
.ev.busy { background-image: repeating-linear-gradient(135deg, transparent 0 8px, rgba(255,255,255,.04) 8px 16px); }

/* rooms */
.rooms { display: grid; grid-template-columns: repeat(4, 1fr); grid-template-rows: 1fr 1fr; gap: 14px; }
.room { padding: 16px 18px 14px; display: flex; flex-direction: column; justify-content: space-between; min-width: 0; }
.room .nm { font-size: 22px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.room .st { font-size: 18px; color: #8b9bb8; margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.room .st b { font-family: Fraunces, Georgia, serif; font-size: 30px; color: #eaf0ff; font-weight: 600; margin-right: 6px; }
.room .btns { display: flex; gap: 10px; }
.rb { width: 58px; height: 58px; border-radius: 18px; border: 0; background: rgba(255,255,255,.07); display: grid; place-items: center; cursor: pointer; color: #94a3b8; }
.rb ha-icon { --mdc-icon-size: 30px; }
.rb.on.light { background: rgba(251,191,36,.22); color: #fcd34d; }
.rb.on.cover { background: rgba(167,139,250,.22); color: #c4b5fd; }
.rb.on.fan { background: rgba(52,211,153,.2); color: #6ee7b7; }
.rb.on.noise { background: rgba(129,140,248,.25); color: #c7d2fe; }
.rb.cam { color: #cbd5e1; }
.rb.lock.unlocked { background: rgba(239,68,68,.2); color: #fca5a5; }
.rb.off-line { opacity: .35; }
.room.lit { background: linear-gradient(160deg, rgba(251,191,36,.10), rgba(255,255,255,.05) 60%); }

/* tasks */
.tasks { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; }
.list { padding: 16px 18px; display: flex; flex-direction: column; min-width: 0; }
.list .hd { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.list .hd .dot { width: 34px; height: 34px; border-radius: 50%; display: grid; place-items: center; font-size: 20px; }
.list .hd .t { font-size: 22px; font-weight: 600; }
.list .hd .c { margin-left: auto; font-size: 18px; color: #8b9bb8; }
.item { display: flex; align-items: center; gap: 12px; padding: 8px 2px; font-size: 20px; border: 0; background: none; text-align: left; cursor: pointer; min-width: 0; }
.item .bx { flex: none; width: 26px; height: 26px; border-radius: 8px; border: 2px solid #52627f; display: grid; place-items: center; }
.item span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.item.done { opacity: .45; } .item.done .bx { background: #22c55e; border-color: #22c55e; }
.item.done .bx:after { content: "✓"; font-size: 17px; color: #fff; }
.list .item { padding: 6px 2px; }
.list .more, .list .empty { font-size: 17px; color: #64748b; margin-top: auto; padding-top: 4px; }

/* footer */
.foot { display: grid; grid-template-columns: 1fr auto; gap: 16px; }
.np { display: flex; align-items: center; gap: 16px; padding: 10px 14px; min-width: 0; }
.np .art { width: 62px; height: 62px; border-radius: 14px; background: #1e293b center/cover; flex: none; display: grid; place-items: center; color: #64748b; }
.np .meta { min-width: 0; flex: 1; } .np .meta b { display: block; font-size: 22px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.np .meta span { font-size: 17px; color: #8b9bb8; white-space: nowrap; }
.np .ctl { display: flex; gap: 8px; }
.np .ctl button { width: 58px; height: 58px; border-radius: 50%; border: 0; background: rgba(255,255,255,.08); display: grid; place-items: center; cursor: pointer; }
.np .ctl button.pp { background: #3b82f6; color: #fff; }
.nav { display: flex; gap: 12px; }
.nav button { display: flex; align-items: center; gap: 10px; padding: 0 24px; border-radius: 24px; border: 1px solid rgba(255,255,255,.1);
  background: rgba(255,255,255,.06); font-size: 21px; font-weight: 600; cursor: pointer; }
.nav button ha-icon { --mdc-icon-size: 30px; color: #93c5fd; }
`;

class PennyWall extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._cfg = WALL_DEFAULTS;
    this._members = [];
    this._hourly = [];
    this._daily = [];
    this._events = [];
    this._todos = {};
    this._sig = {};
    this._done = new Set();
  }

  set panel(p) {
    const extra = (p && p.config) || {};
    this._cfg = { ...WALL_DEFAULTS, ...extra };
  }
  set narrow(_) {}
  set route(_) {}

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    if (first) this.setup();
    this.queue();
  }

  connectedCallback() {
    if (this._hass && !this._timers) this.startTimers();
  }
  disconnectedCallback() {
    (this._timers || []).forEach(clearInterval);
    this._timers = null;
    (this._unsubs || []).forEach((u) => { try { u(); } catch (e) { /* gone */ } });
    this._unsubs = null;
  }

  /* ------------------------------------------------------------ setup */
  setup() {
    this.shadowRoot.innerHTML = `<style>${WALL_CSS}</style>
      <div class="wall">
        <div class="head"><div class="clock"></div><div class="alerts"></div><div class="people"></div></div>
        <div class="card wx tap" data-act="weather"></div>
        <div class="cams"></div>
        <div class="card cal"></div>
        <div class="rooms"></div>
        <div class="tasks"></div>
        <div class="foot"><div class="card np"></div><div class="nav"></div></div>
      </div>`;
    const $ = (s) => this.shadowRoot.querySelector(s);
    this.$ = { clock: $(".clock"), alerts: $(".alerts"), people: $(".people"), wx: $(".wx"), cams: $(".cams"),
      cal: $(".cal"), rooms: $(".rooms"), tasks: $(".tasks"), np: $(".np"), nav: $(".nav") };
    this.shadowRoot.addEventListener("click", (e) => this.onClick(e));
    this.renderClock();
    this.renderCams();
    this.renderNav();
    this.startTimers();
    this.loadMembers().then(() => { this.loadEvents(); this.renderPeople(true); this.renderTasks(true); });
    this.subscribeWeather();
    this.loadTodos();
    this.refreshSnapshots(true);
  }

  startTimers() {
    if (this._timers) return;
    this._timers = [
      setInterval(() => { this.renderClock(); this.renderAlerts(); }, 1000),
      setInterval(() => this.loadEvents(), 5 * 60 * 1000),
      setInterval(() => this.renderCal(), 60 * 1000),
      setInterval(() => this.loadMembers(), 30 * 60 * 1000),
      setInterval(() => this.refreshSnapshots(false), 60 * 1000),
    ];
  }

  queue() {
    if (this._raf) return;
    this._raf = requestAnimationFrame(() => {
      this._raf = null;
      if (!this.$) return;
      this.renderPeople();
      this.renderAlerts();
      this.renderWeather();
      this.renderRooms();
      this.renderNowPlaying();
      this.checkTodos();
    });
  }

  st(id) { return id && this._hass.states[id]; }
  changed(key, value) {
    const s = JSON.stringify(value);
    if (this._sig[key] === s) return false;
    this._sig[key] = s;
    return true;
  }
  member(name) { return this._members.find((m) => m.name === name); }

  /* ------------------------------------------------------------ Beacon */
  async loadMembers() {
    try {
      if (!this._beaconUrl) {
        const info = await this._hass.callWS({ type: "supervisor/api", endpoint: `/addons/${this._cfg.beacon_addon}/info`, method: "get" });
        this._beaconUrl = info.ingress_url;
      }
      const sess = await this._hass.callWS({ type: "supervisor/api", endpoint: "/ingress/session", method: "post" });
      document.cookie = `ingress_session=${sess.session};path=/api/hassio_ingress/;SameSite=Strict`;
      const r = await fetch(`${this._beaconUrl}beacon-data/beacon_family_members`, { credentials: "same-origin" });
      const members = await r.json();
      if (Array.isArray(members) && members.length) this._members = members;
    } catch (e) {
      console.warn("Penny wall: couldn't read Beacon's family members", e);
    }
  }

  /* ------------------------------------------------------------ clock */
  renderClock() {
    const now = new Date();
    const [t, ap] = fmtTime(now).split(" ");
    const html = `<div class="t">${t}<small>${ap}</small></div>
      <div class="d">${now.toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" })}</div>`;
    if (this.changed("clock", html)) this.$.clock.innerHTML = html;
  }

  /* ------------------------------------------------------------ people */
  renderPeople() {
    const out = this._cfg.people.map((p) => {
      const s = this.st(p.person);
      const m = this.member(p.name) || {};
      const state = s ? s.state : "unknown";
      const cls = state === "home" ? "home" : state === "unknown" ? "unknown" : "away";
      const label = state === "home" ? "Home" : state === "not_home" ? "Away" : state === "unknown" ? "No phone" : state;
      return { name: p.name, cls, label, avatar: m.avatar || p.name[0], color: m.color || "#64748b" };
    });
    if (!this.changed("people", out)) return;
    this.$.people.innerHTML = out.map((p) => `<div class="card person ${p.cls}">
      <div class="av" style="background:${hexA(p.color, .22)};border-color:${p.color}">${wesc(p.avatar)}</div>
      <div class="n">${wesc(p.name)}</div><div class="s">${wesc(p.label)}</div></div>`).join("");
  }

  /* ------------------------------------------------------------ alerts */
  renderAlerts() {
    const out = [];
    const call = this.st(this._cfg.intercom);
    if (call && /ring/i.test(call.state)) out.push({ cls: "red", icon: "mdi:doorbell-video", html: "<b>Someone’s at the front door</b><span>&nbsp;· tap to see</span>", act: "door" });
    const va = this.st(this._cfg.va);
    for (const t of (va && va.attributes.timers) || []) {
      const end = new Date(t.expires || t.expiry || t.expires_at || 0).getTime();
      const left = Math.max(0, Math.round((end - Date.now()) / 1000));
      if (!end) continue;
      const mm = Math.floor(left / 60), ss = String(left % 60).padStart(2, "0");
      const name = (t.name || "").trim();
      out.push({ cls: "amber", icon: "mdi:timer-outline", html: `<b>${wesc(name ? name + " timer" : "Timer")}</b><span>&nbsp;· ${left ? `${mm}:${ss} left` : "done"}</span>` });
    }
    const noise = this.st("input_boolean.nursery_white_noise");
    if (noise && noise.state === "on") out.push({ cls: "indigo", icon: "mdi:waveform", html: "<b>White noise</b><span>&nbsp;on in the nursery</span>", act: "noise" });
    const offline = this._cfg.rooms.flatMap((r) => [r.light, r.cover, r.fan].filter(Boolean))
      .filter((id) => this.st(id) && this.st(id).state === "unavailable")
      .map((id) => this.st(id).attributes.friendly_name || id);
    if (offline.length) out.push({ cls: "", icon: "mdi:lan-disconnect", html: `<b>${offline.length === 1 ? wesc(offline[0]) + " is offline" : offline.length + " devices offline"}</b>` });
    const html = out.slice(0, 3).map((a) => `<div class="alert ${a.cls} ${a.act ? "tap" : ""}" ${a.act ? `data-act="${a.act}"` : ""}>
      <ha-icon icon="${a.icon}"></ha-icon>${a.html}</div>`).join("");
    if (this.changed("alerts", html)) this.$.alerts.innerHTML = html;
  }

  /* ------------------------------------------------------------ weather */
  subscribeWeather() {
    const conn = this._hass.connection;
    this._unsubs = this._unsubs || [];
    for (const type of ["hourly", "daily"]) {
      conn.subscribeMessage((msg) => {
        if (type === "hourly") this._hourly = msg.forecast || [];
        else this._daily = msg.forecast || [];
        this.renderWeather();
      }, { type: "weather/subscribe_forecast", forecast_type: type, entity_id: this._cfg.weather })
        .then((u) => this._unsubs && this._unsubs.push(u))
        .catch((e) => console.warn("Penny wall: forecast", type, e));
    }
  }

  renderWeather() {
    const w = this.st(this._cfg.weather);
    if (!w) return;
    const a = w.attributes;
    const today = this._daily[0] || {};
    const now = Date.now();
    const hourly = this._hourly.filter((f) => new Date(f.datetime).getTime() > now).filter((_, i) => i % 3 === 0).slice(0, 5);
    const daily = this._daily.slice(1, 6);
    const night = (cond, d) => (cond === "partlycloudy" && (d.getHours() < 6 || d.getHours() >= 18)) ? "weather-night-partly-cloudy" : (WX_ICON[cond] || "weather-cloudy");
    const inside = this.st("sensor.hallway_hallway_temperature");
    const data = {
      t: Math.round(a.temperature), c: w.state, hi: today.temperature, lo: today.templow, u: a.temperature_unit,
      h: hourly.map((f) => [f.datetime, f.condition, Math.round(f.temperature), f.precipitation_probability]),
      d: daily.map((f) => [f.datetime, f.condition, Math.round(f.temperature), Math.round(f.templow)]),
      wind: a.wind_speed, wu: a.wind_speed_unit, hum: a.humidity, uv: a.uv_index, cl: a.cloud_coverage,
      in: inside ? inside.state : null,
    };
    if (!this.changed("wx", data)) return;
    const slot = (d, cond, v, extra) => `<div class="slot"><div class="h">${d}</div><ha-icon icon="mdi:${cond}"></ha-icon>
      <div class="v">${v}°</div>${extra != null ? `<div class="lo">${extra}</div>` : ""}</div>`;
    this.$.wx.innerHTML = `
      <div class="now"><ha-icon icon="mdi:${night(w.state, new Date())}"></ha-icon>
        <div class="tmp">${data.t}°</div><div class="cond">${WX_TEXT[w.state] || w.state}</div>
        <div class="hl">${data.hi != null ? `High ${Math.round(data.hi)}°` : ""}${data.lo != null ? ` · Low ${Math.round(data.lo)}°` : ""}</div></div>
      <div class="row">${hourly.map((f) => { const d = new Date(f.datetime);
        return slot(fmtTime(d, false), night(f.condition, d), Math.round(f.temperature), f.precipitation_probability != null ? `${f.precipitation_probability}%` : null); }).join("")}</div>
      <div class="sep"></div>
      <div class="row">${daily.map((f) => slot(new Date(f.datetime).toLocaleDateString("en-US", { weekday: "short" }), WX_ICON[f.condition] || "weather-cloudy",
        Math.round(f.temperature), f.templow != null ? `${Math.round(f.templow)}°` : null)).join("")}</div>
      <div class="chips">
        ${data.in != null ? `<div class="chip">Inside <b>${Math.round(+data.in)}°</b></div>` : ""}
        <div class="chip">Humidity <b>${data.hum ?? "–"}%</b></div>
        <div class="chip">Wind <b>${data.wind != null ? Math.round(data.wind) : "–"} ${wesc(data.wu || "")}</b></div>
        <div class="chip">UV <b>${data.uv ?? "–"}</b></div>
        <div class="chip">Clouds <b>${data.cl != null ? Math.round(data.cl) : "–"}%</b></div>
      </div>`;
  }

  /* ------------------------------------------------------------ cameras */
  local() { return /^(localhost|127\.0\.0\.1)$/.test(location.hostname); }

  renderCams() {
    this.$.cams.innerHTML = this._cfg.cameras.map((c, i) => `<button class="cam tap" data-cam="${i}">
      <div class="ph"><ha-icon icon="${c.door ? "mdi:doorbell-video" : "mdi:cctv"}"></ha-icon></div><img alt="">
      <div class="tag">${wesc(c.name)}</div><div class="age"></div><div class="live"><i></i>Live</div></button>`).join("");
    this._camAt = this._cfg.cameras.map(() => 0);
  }

  refreshSnapshots(force) {
    if (!this.$) return;
    const now = Date.now();
    this._cfg.cameras.forEach((c, i) => {
      const el = this.$.cams.querySelector(`[data-cam="${i}"]`);
      if (!el) return;
      const every = (c.door ? this._cfg.door_refresh_min : this._cfg.nest_refresh_min) * 60000;
      const age = el.querySelector(".age");
      if (this._camAt[i]) age.textContent = this.ago(this._camAt[i]);
      if (!force && now - (this._camAt[i] || 0) < every) return;
      if (!force && this._camLoading && this._camLoading[i]) return;
      let url = null;
      if (c.door) {
        const s = this.st(c.entity);
        if (s && s.attributes.access_token) url = `/api/camera_proxy/${c.entity}?token=${s.attributes.access_token}&t=${now}`;
      } else if (this.local()) {
        url = `http://${location.hostname}:1984/api/frame.jpeg?src=${encodeURIComponent(c.stream)}&t=${now}`;
      }
      if (!url) { age.textContent = c.door ? "" : "Live view on the wall"; return; }
      this._camLoading = this._camLoading || {};
      this._camLoading[i] = true;
      // Stagger Nest cameras so only one stream starts at a time.
      setTimeout(() => {
        const img = new Image();
        img.onload = () => {
          const tag = el.querySelector("img");
          tag.src = img.src; tag.classList.add("ok");
          this._camAt[i] = Date.now(); age.textContent = "Just now"; this._camLoading[i] = false;
        };
        img.onerror = () => { this._camLoading[i] = false; this._camAt[i] = Date.now() - every + 60000; };
        img.src = url;
      }, c.door ? 0 : i * 4000);
    });
  }

  ago(t) {
    const m = Math.round((Date.now() - t) / 60000);
    return m < 1 ? "Just now" : m === 1 ? "1 min ago" : m < 60 ? `${m} min ago` : `${Math.round(m / 60)} h ago`;
  }

  /* ------------------------------------------------------------ calendar */
  calendars() {
    const out = [];
    for (const m of this._members) {
      for (const id of [m.calendar_entity, ...(m.additional_calendar_entities || [])].filter(Boolean)) {
        out.push({ id, member: m.name, color: m.color, avatar: m.avatar });
      }
    }
    if (!out.length && this.st("calendar.grana_family")) out.push({ id: "calendar.grana_family", member: "Family", color: "#14b8a6" });
    return out;
  }

  async loadEvents() {
    const days = this._cfg.calendar.days;
    const start = startOfDay(new Date());
    const end = addDays(start, days);
    const all = [];
    await Promise.all(this.calendars().map(async (c) => {
      try {
        const evs = await this._hass.callApi("GET", `calendars/${c.id}?start=${start.toISOString()}&end=${end.toISOString()}`);
        for (const e of evs) {
          const allDay = !!(e.start && e.start.date && !e.start.dateTime);
          const s = allDay ? new Date(e.start.date + "T00:00:00") : new Date(e.start.dateTime || e.start);
          const en = allDay ? new Date(e.end.date + "T00:00:00") : new Date(e.end.dateTime || e.end);
          all.push({ title: e.summary || "Busy", s, e: en, allDay, color: c.color, member: c.member, busy: c.id === "calendar.john_busy" });
        }
      } catch (err) { console.warn("Penny wall: calendar", c.id, err); }
    }));
    this._events = all;
    this.renderCal(true);
  }

  renderCal(force) {
    const cfg = this._cfg.calendar;
    const now = new Date();
    const day0 = startOfDay(now);
    const days = Array.from({ length: cfg.days }, (_, i) => addDays(day0, i));
    const timed = this._events.filter((e) => !e.allDay);
    let h0 = cfg.start, h1 = cfg.end;
    for (const e of timed) {
      if (e.s < addDays(day0, cfg.days) && e.e > day0) {
        h0 = Math.min(h0, Math.max(6, e.s.getHours()));
        h1 = Math.max(h1, Math.min(23, e.e.getHours() + (e.e.getMinutes() ? 1 : 0)));
      }
    }
    const key = [force ? Date.now() : 0, dayKey(now), now.getHours(), Math.floor(now.getMinutes() / 5), this._events.length];
    if (!force && !this.changed("cal", key)) return;
    const span = h1 - h0;
    const pct = (d) => ((d.getHours() + d.getMinutes() / 60 - h0) / span) * 100;
    const next = timed.filter((e) => e.s > now && !e.busy).sort((a, b) => a.s - b.s)[0];
    const whenLabel = (d) => {
      const dd = Math.round((startOfDay(d) - day0) / 86400000);
      return (dd === 0 ? "Today" : dd === 1 ? "Tomorrow" : d.toLocaleDateString("en-US", { weekday: "long" })) + " · " + fmtTime(d);
    };
    const evHtml = (e, style) => `<div class="ev ${e.busy ? "busy" : ""} ${e.short ? "short" : ""}" style="${style};background-color:${hexA(e.color, e.busy ? .14 : .26)};border-color:${e.color}">
      <b>${wesc(e.title)}</b>${e.allDay ? "" : `<small>${fmtTime(e.s)}–${fmtTime(e.e)}</small>`}</div>`;
    const cols = days.map((d) => {
      const dEnd = addDays(d, 1);
      const evs = timed.filter((e) => e.s < dEnd && e.e > d).map((e) => ({ ...e,
        cs: e.s < d ? new Date(d.getTime() + h0 * 3600000) : e.s, ce: e.e > dEnd ? new Date(dEnd.getTime() - 60000) : e.e }))
        .sort((a, b) => a.cs - b.cs || b.ce - a.ce);
      // Lay overlapping events side by side.
      const lanes = [];
      for (const e of evs) {
        let lane = lanes.findIndex((end) => end <= e.cs);
        if (lane < 0) { lane = lanes.length; lanes.push(0); }
        lanes[lane] = e.ce; e.lane = lane;
      }
      for (const e of evs) e.lanes = Math.max(1, evs.filter((o) => o.cs < e.ce && o.ce > e.cs).reduce((m, o) => Math.max(m, o.lane + 1), 1));
      const lines = Array.from({ length: span + 1 }, (_, i) => `<div class="line" style="top:${(i / span) * 100}%"></div>`).join("");
      const nowLine = dayKey(d) === dayKey(now) && now.getHours() >= h0 && now.getHours() < h1 ? `<div class="now" style="top:${pct(now)}%"></div>` : "";
      const blocks = evs.map((e) => {
        const top = Math.max(0, pct(e.cs)), bot = Math.min(100, pct(e.ce));
        if (bot <= 0 || top >= 100) return "";
        const w = 100 / e.lanes;
        const mins = (e.ce - e.cs) / 60000;
        return evHtml({ ...e, short: mins < 75 }, `top:${top}%;height:max(calc(${bot - top}% - 3px), 30px);left:calc(${e.lane * w}% + 3px);width:calc(${w}% - 6px)`);
      }).join("");
      return `<div class="col ${dayKey(d) === dayKey(now) ? "today" : ""}">${lines}${blocks}${nowLine}</div>`;
    }).join("");
    const allday = days.map((d) => {
      const dEnd = addDays(d, 1);
      const evs = this._events.filter((e) => e.allDay && e.s < dEnd && e.e > d).slice(0, 2);
      return `<div class="ad">${evs.map((e) => evHtml(e, "")).join("")}</div>`;
    }).join("");
    const hrs = Array.from({ length: span }, (_, i) => {
      const hh = h0 + i;
      return `<div style="top:${(i / span) * 100}%">${hh % 12 || 12} ${hh < 12 ? "AM" : "PM"}</div>`;
    }).join("");
    const last = days[days.length - 1];
    const rng = `${day0.toLocaleDateString("en-US", { month: "short", day: "numeric" })} – ${last.toLocaleDateString("en-US", day0.getMonth() === last.getMonth() ? { day: "numeric" } : { month: "short", day: "numeric" })}`;
    this.$.cal.style.setProperty("--days", cfg.days);
    this.$.cal.innerHTML = `
      <div class="top"><span class="rng">${rng}</span>
        ${next ? `<div class="next"><ha-icon icon="mdi:clock-outline"></ha-icon><span><b>Next up:</b> ${wesc(next.title)} · ${whenLabel(next.s)}</span></div>` : ""}</div>
      <div class="days"><div></div>${days.map((d) => `<div class="${dayKey(d) === dayKey(now) ? "today" : ""}"><span>${d.toLocaleDateString("en-US", { weekday: "short", day: "numeric" })}</span></div>`).join("")}</div>
      <div class="allday"><div></div>${allday}</div>
      <div class="grid"><div class="hrs">${hrs}</div>${cols}</div>`;
  }

  /* ------------------------------------------------------------ rooms */
  renderRooms() {
    const S = (id) => this.st(id);
    const rooms = this._cfg.rooms.map((r) => {
      const light = S(r.light), cover = S(r.cover), fan = S(r.fan), noise = S(r.noise), lock = S(r.lock), temp = S(r.temp), hum = S(r.humidity);
      const bits = [];
      if (temp && !isNaN(+temp.state)) bits.push(`<b>${Math.round(+temp.state)}°</b>`);
      if (hum && !isNaN(+hum.state)) bits.push(`${Math.round(+hum.state)}% humidity`);
      if (!temp) {
        if (light) bits.push(light.state === "on" ? (light.attributes.brightness ? `Lights ${Math.round(light.attributes.brightness / 2.55)}%` : "Lights on") : light.state === "unavailable" ? "Light offline" : "Lights off");
        if (fan && fan.state === "on") bits.push("Fan on");
        if (noise && noise.state === "on") bits.push("White noise");
        if (lock) bits.push(lock.state === "locked" ? "Locked" : lock.state === "unlocked" ? "Unlocked" : lock.state);
      }
      const btn = (kind, ent, icon, on) => ent ? `<button class="rb tap ${kind} ${on ? "on" : ""} ${ent.state === "unavailable" ? "off-line" : ""}" data-toggle="${ent.entity_id}" data-kind="${kind}"><ha-icon icon="${icon}"></ha-icon></button>` : "";
      const btns = [
        btn("light", light, light && light.state === "on" ? "mdi:lightbulb-on" : "mdi:lightbulb-outline", light && light.state === "on"),
        btn("cover", cover, cover && cover.state !== "closed" ? "mdi:blinds-open" : "mdi:blinds", cover && cover.state !== "closed" && cover.state !== "unavailable"),
        btn("fan", fan, fan && fan.state === "on" ? "mdi:fan" : "mdi:fan-off", fan && fan.state === "on"),
        btn("noise", noise, "mdi:waveform", noise && noise.state === "on"),
        r.camera ? `<button class="rb tap cam" data-stream="${wesc(r.camera)}" data-name="${wesc(r.name)}"><ha-icon icon="mdi:cctv"></ha-icon></button>` : "",
        lock ? `<button class="rb tap lock ${lock.state}" data-act="door"><ha-icon icon="${lock.state === "unlocked" ? "mdi:lock-open-variant" : "mdi:lock"}"></ha-icon></button>` : "",
      ].join("");
      return { n: r.name, st: bits.join(" · "), btns, lit: light && light.state === "on" };
    });
    if (!this.changed("rooms", rooms)) return;
    this.$.rooms.innerHTML = rooms.map((r) => `<div class="card room ${r.lit ? "lit" : ""}">
      <div><div class="nm">${wesc(r.n)}</div><div class="st">${r.st}</div></div><div class="btns">${r.btns}</div></div>`).join("");
  }

  /* ------------------------------------------------------------ tasks */
  checkTodos() {
    const states = this._cfg.tasks.map((t) => { const s = this.st(t.entity); return s ? s.state + s.last_updated : "-"; });
    if (this.changed("todostates", states)) this.loadTodos();
  }

  async loadTodos() {
    await Promise.all(this._cfg.tasks.map(async (t) => {
      if (!this.st(t.entity)) { this._todos[t.entity] = null; return; }
      try {
        const r = await this._hass.callWS({ type: "todo/item/list", entity_id: t.entity });
        this._todos[t.entity] = (r.items || []).filter((i) => i.status === "needs_action");
      } catch (e) { this._todos[t.entity] = null; }
    }));
    this.renderTasks();
  }

  renderTasks(force) {
    const data = this._cfg.tasks.map((t) => {
      const m = t.member ? this.member(t.member) || {} : {};
      return { t, color: m.color || "#64748b", emoji: t.emoji || m.avatar || t.title[0], items: this._todos[t.entity] };
    });
    const sig = data.map((d) => [d.t.entity, d.color, d.emoji, (d.items || []).map((i) => i.uid + i.summary)]);
    if (!force && !this.changed("tasks", sig)) return;
    if (force) this.changed("tasks", sig);
    this.$.tasks.innerHTML = data.map((d) => {
      const items = d.items || [];
      const shown = items.slice(0, 4);
      return `<div class="card list"><div class="hd"><div class="dot" style="background:${hexA(d.color, .25)}">${wesc(d.emoji)}</div>
        <div class="t">${wesc(d.t.title)}</div><div class="c">${items.length || ""}</div></div>
        ${d.items == null ? `<div class="empty">List not found</div>` : !items.length ? `<div class="empty">All done ✨</div>` :
          shown.map((i) => `<button class="item tap ${this._done.has(i.uid) ? "done" : ""}" data-todo="${d.t.entity}" data-uid="${wesc(i.uid)}">
            <div class="bx"></div><span>${wesc(i.summary)}</span></button>`).join("") +
          (items.length > shown.length ? `<div class="more">+${items.length - shown.length} more</div>` : "")}</div>`;
    }).join("");
  }

  /* ------------------------------------------------------------ now playing */
  renderNowPlaying() {
    const hidden = new Set(this._cfg.hidden_players);
    const players = Object.values(this._hass.states).filter((s) => s.entity_id.startsWith("media_player.") && !hidden.has(s.entity_id));
    const p = players.find((s) => s.state === "playing") || players.filter((s) => s.state === "paused" && s.attributes.media_title)
      .sort((a, b) => new Date(b.last_changed) - new Date(a.last_changed))[0];
    const data = p ? { id: p.entity_id, st: p.state, title: p.attributes.media_title, artist: p.attributes.media_artist || p.attributes.media_album_name || p.attributes.app_name,
      where: p.attributes.friendly_name, art: p.attributes.entity_picture } : null;
    if (!this.changed("np", data)) return;
    if (!data) {
      this.$.np.innerHTML = `<div class="art"><ha-icon icon="mdi:music-note"></ha-icon></div>
        <div class="meta"><b class="muted">Nothing playing</b><span>Say “Hey Penny, play some music in the kitchen”</span></div>`;
      return;
    }
    this.$.np.innerHTML = `<div class="art" style="${data.art ? `background-image:url('${wesc(data.art)}')` : ""}">${data.art ? "" : '<ha-icon icon="mdi:music-note"></ha-icon>'}</div>
      <div class="meta"><b>${wesc(data.title || data.where)}</b><span>${wesc([data.artist, data.where].filter(Boolean).join(" · "))}</span></div>
      <div class="ctl">
        <button class="tap" data-media="media_previous_track" data-ent="${data.id}"><ha-icon icon="mdi:skip-previous"></ha-icon></button>
        <button class="tap pp" data-media="media_play_pause" data-ent="${data.id}"><ha-icon icon="${data.st === "playing" ? "mdi:pause" : "mdi:play"}"></ha-icon></button>
        <button class="tap" data-media="media_next_track" data-ent="${data.id}"><ha-icon icon="mdi:skip-next"></ha-icon></button></div>`;
  }

  renderNav() {
    this.$.nav.innerHTML = `
      <button class="tap" data-nav="beacon"><ha-icon icon="mdi:calendar-month"></ha-icon>Beacon</button>`;
  }

  /* ------------------------------------------------------------ taps */
  popup(card, extra = {}) {
    const id = window.browser_mod && window.browser_mod.browserID;
    if (!id) return;
    this._hass.callService("browser_mod", "popup", { browser_id: [id], size: "wide", timeout: 120000, dismissable: true, content: card, ...extra });
  }

  onClick(e) {
    const el = e.composedPath().find((n) => n.dataset && (n.dataset.toggle || n.dataset.act || n.dataset.cam || n.dataset.stream || n.dataset.todo || n.dataset.media || n.dataset.nav));
    if (!el) return;
    const d = el.dataset;
    if (d.toggle) {
      const domain = d.toggle.split(".")[0];
      el.classList.toggle("on");
      this._hass.callService(domain, "toggle", {}, { entity_id: d.toggle });
    } else if (d.act === "door") {
      this.popup({ type: "custom:penny-door" });
    } else if (d.act === "weather") {
      this.popup({ type: "custom:penny-weather", entity: this._cfg.weather });
    } else if (d.act === "noise") {
      this._hass.callService("input_boolean", "turn_off", {}, { entity_id: "input_boolean.nursery_white_noise" });
    } else if (d.cam != null) {
      const c = this._cfg.cameras[+d.cam];
      if (c.door) this.popup({ type: "custom:penny-door", title: "Front door" });
      else this.popup({ type: "custom:penny-camera", stream: c.stream, name: c.name });
    } else if (d.stream) {
      this.popup({ type: "custom:penny-camera", stream: d.stream, name: d.name });
    } else if (d.todo) {
      if (this._done.has(d.uid)) return;
      this._done.add(d.uid);
      el.classList.add("done");
      this._hass.callService("todo", "update_item", { item: d.uid, status: "completed" }, { entity_id: d.todo })
        .finally(() => setTimeout(() => { this._done.delete(d.uid); this.loadTodos(); }, 1200));
    } else if (d.media) {
      this._hass.callService("media_player", d.media, {}, { entity_id: d.ent });
    } else if (d.nav === "beacon") {
      history.pushState(null, "", this._cfg.beacon_path);
      window.dispatchEvent(new CustomEvent("location-changed"));
    }
  }
}

if (!customElements.get("penny-wall")) customElements.define("penny-wall", PennyWall);
console.info(`%cPENNY WALL ${PENNY_WALL_VERSION}`, "color:#3B82F6;font-weight:bold");
