/**
 * OnlyCat outdoor card: how often and how long the cats were outside.
 *
 * Every cat with a name in the OnlyCat app gets its own section.
 */
const TEXTS = {
  de: {
    heading: "Draussen",
    day: "Tag",
    week: "Woche",
    month: "Monat",
    year: "Jahr",
    today: "Heute",
    previous: "Zurück",
    next: "Weiter",
    outside: "Draussen",
    inside: "Drinnen",
    unknown: "Unbekannt",
    since: "seit",
    total: "Zeit draussen",
    trips: "Ausflüge",
    trip: "Ausflug",
    perDay: "Ø pro Tag",
    perTrip: "Ø pro Ausflug",
    longest: "Längster Ausflug",
    tripsPerDay: "Ausflüge pro Tag",
    prey: "Mit Beute erwischt",
    human: "Menschliche Aktivität",
    events: (count) => (count === 1 ? "1 Ereignis" : `${count} Ereignisse`),
    tries: (count) => (count === 1 ? "1 Versuch" : `${count} Versuche`),
    unassigned: "Beute ohne erkannten Chip, keiner Katze zugeordnet",
    measured: "Gemessen",
    share: (percent) => `${percent} % gemessen`,
    estimated: "Geschätzt",
    estimatedHelp:
      "Hier hat die Klappe nur einen Weg gesehen: Die Katze ging anderswo hinaus oder herein.",
    chartYear: "Stunden draussen pro Tag, im Schnitt",
    chart: "Stunden draussen",
    chartDay: "Minuten draussen",
    table: "Tabelle",
    time: "Zeit",
    noData: "Keine Daten",
    noCats:
      "Noch keine Katze gefunden. Gib deiner Katze in der OnlyCat-App einen Namen.",
    pending: "Ereignisse werden noch geladen",
    loading: "Lädt",
    error: "Fehler: ",
    offline: "OnlyCat ist gerade nicht erreichbar. Die Karte versucht es automatisch wieder.",
  },
  en: {
    heading: "Outside",
    day: "Day",
    week: "Week",
    month: "Month",
    year: "Year",
    today: "Today",
    previous: "Back",
    next: "Forward",
    outside: "Outside",
    inside: "Inside",
    unknown: "Unknown",
    since: "since",
    total: "Time outside",
    trips: "Trips",
    trip: "Trip",
    perDay: "Avg. per day",
    perTrip: "Avg. per trip",
    longest: "Longest trip",
    tripsPerDay: "Trips per day",
    prey: "Caught with prey",
    human: "Human activity",
    events: (count) => (count === 1 ? "1 event" : `${count} events`),
    tries: (count) => (count === 1 ? "1 try" : `${count} tries`),
    unassigned: "Prey without a chip read, not assigned to a cat",
    measured: "Measured",
    share: (percent) => `${percent}% measured`,
    estimated: "Estimated",
    estimatedHelp:
      "The flap has seen only one way here: the cat left or came back elsewhere.",
    chartYear: "Hours outside per day, on average",
    chart: "Hours outside",
    chartDay: "Minutes outside",
    table: "Table",
    time: "Time",
    noData: "No data",
    noCats: "No cat found yet. Give your cat a name in the OnlyCat app.",
    pending: "Events are still being loaded",
    loading: "Loading",
    error: "Error: ",
    offline: "OnlyCat cannot be reached at the moment. The card keeps trying.",
  },
};
const FORM_LABELS = {
  de: {
    title: "Titel",
    period: "Zeitraum beim Öffnen",
    show_prey: "Beute anzeigen",
    show_human: "Menschliche Aktivität anzeigen",
  },
  en: {
    title: "Title",
    period: "Period when the card opens",
    show_prey: "Show prey",
    show_human: "Show human activity",
  },
};
const PERIODS = ["day", "week", "month", "year"];
const ICONS = { prey: "mdi:rodent", human: "mdi:account" };
const HOUR = 3600;
const DAY = 24 * HOUR;
// Pause before trying again, which doubles with each failure
const RETRY_MS = 5000;
const MAX_RETRY_MS = 60000;
const PENDING_MS = 3000;
// The time outside goes on without an event
const REFRESH_MS = 5 * 60 * 1000;

const STYLE = `
  ha-card { padding: 16px; }
  h2 { margin: 0 0 12px; font-size: 1.3em; font-weight: 500; }
  h3 { margin: 0; font-size: 1.15em; font-weight: 500; }
  button { font: inherit; color: var(--primary-text-color); cursor: pointer; }
  .notice { display: flex; align-items: center; gap: 10px; padding: 10px 12px;
    margin-top: 12px; border-radius: 8px; --mdc-icon-size: 22px;
    background: var(--secondary-background-color); }
  .notice[hidden] { display: none; }
  .bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .chip { padding: 6px 12px; border: 1px solid var(--divider-color);
    border-radius: 18px; background: none; }
  .chip.on { background: var(--primary-color); border-color: var(--primary-color);
    color: var(--text-primary-color); }
  .range { display: flex; align-items: center; margin-left: auto; }
  .range span { min-width: 9em; text-align: center; }
  .arrow { width: 40px; height: 40px; border: 0; background: none; }
  .arrow:disabled { opacity: 0.3; cursor: default; }
  .cats { transition: opacity 0.15s; }
  .cats.busy { opacity: 0.5; }
  section { margin-top: 20px; }
  section + section { padding-top: 20px; border-top: 1px solid var(--divider-color); }
  .head { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: baseline; }
  .muted, .head span { color: var(--secondary-text-color); }
  .tiles { display: grid; gap: 8px; margin: 12px 0 16px;
    grid-template-columns: repeat(auto-fit, minmax(118px, 1fr)); }
  .tile { padding: 10px 12px; border-radius: 10px;
    background: var(--secondary-background-color); }
  .tile div { font-size: 0.85em; color: var(--secondary-text-color); }
  .tile strong { font-size: 1.35em; font-weight: 600; white-space: nowrap; }
  .tile small { display: inline-block; margin-left: 6px; white-space: nowrap; color: var(--secondary-text-color); }
  .legend ha-icon { --mdc-icon-size: 16px; margin-right: 4px; }
  .marks { position: absolute; bottom: 100%; left: 50%; margin-bottom: 2px;
    transform: translateX(-50%); display: flex; flex-direction: column;
    align-items: center;
    color: var(--primary-text-color); pointer-events: none;
    --mdc-icon-size: clamp(9px, calc(100cqw / var(--bars)), 16px); }
  .legend { display: flex; flex-wrap: wrap; gap: 4px 16px; font-size: 0.85em;
    color: var(--secondary-text-color); margin-bottom: 8px; }
  .legend .title { margin-right: auto; }
  .legend i { display: inline-block; width: 12px; height: 12px; border-radius: 3px;
    margin-right: 6px; vertical-align: -1px; }
  .measured { background: var(--primary-color); }
  .estimated { background: repeating-linear-gradient(45deg, var(--primary-color) 0 2px,
    color-mix(in srgb, var(--primary-color) 25%, transparent) 2px 6px); }
  .plot { position: relative; height: 160px; margin: 26px 0 24px 34px;
    container-type: inline-size; }
  .plot.both { margin-top: 44px; }
  .line { position: absolute; left: 0; right: 0; height: 1px;
    background: var(--divider-color); }
  .line span { position: absolute; right: 100%; top: -0.7em; margin-right: 6px;
    font-size: 0.75em; color: var(--secondary-text-color); }
  .columns { position: absolute; inset: 0; display: flex; }
  .column { position: relative; flex: 1 1 0; min-width: 0; padding: 0 1px; border: 0;
    background: none; display: flex; flex-direction: column; align-items: center;
    justify-content: flex-end; gap: 2px; }
  .column > div { width: 100%; max-width: 24px; }
  .column > div:first-child { border-radius: 4px 4px 0 0; }
  .column:hover, .column:focus-visible { outline: none;
    background: color-mix(in srgb, var(--primary-text-color) 8%, transparent); }
  .column span { position: absolute; top: 100%; margin-top: 4px; font-size: 0.75em;
    white-space: nowrap; color: var(--secondary-text-color); }
  .tip { position: absolute; bottom: 100%; z-index: 1; padding: 8px 10px;
    border-radius: 8px; pointer-events: none; white-space: nowrap; font-size: 0.85em;
    background: var(--card-background-color, #fff); color: var(--primary-text-color);
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35); transform: translateX(-50%); }
  .tip[hidden] { display: none; }
  .tip strong { display: block; font-size: 1.15em; }
  details { font-size: 0.9em; overflow-x: auto; }
  summary { cursor: pointer; color: var(--secondary-text-color); }
  table { width: 100%; border-collapse: collapse; margin-top: 8px;
    font-variant-numeric: tabular-nums; }
  th, td { padding: 4px 3px; text-align: right; white-space: nowrap; font-weight: 400;
    border-bottom: 1px solid var(--divider-color); }
  th ha-icon { --mdc-icon-size: 18px; }
  th:first-child, td:first-child { text-align: left; }
  th { color: var(--secondary-text-color); }
  .message { padding: 12px 0; color: var(--secondary-text-color); }
  .dots { display: flex; justify-content: center; gap: 8px; padding: 20px 0; }
  .dots span { width: 10px; height: 10px; border-radius: 50%;
    background: var(--primary-color); animation: dot 1.2s ease-in-out infinite; }
  .dots span:nth-child(2) { animation-delay: 0.15s; }
  .dots span:nth-child(3) { animation-delay: 0.3s; }
  .dots span:nth-child(4) { animation-delay: 0.45s; }
  @keyframes dot {
    0%, 60%, 100% { transform: none; opacity: 0.35; }
    30% { transform: translateY(-7px); opacity: 1; }
  }
  @media (prefers-reduced-motion: reduce) {
    @keyframes dot { 0%, 60%, 100% { opacity: 0.35; } 30% { opacity: 1; } }
  }
`;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Return the animated dots that are shown while something loads. */
function loadingDots(label) {
  const dots = element("div", "dots");
  dots.setAttribute("role", "status");
  dots.setAttribute("aria-label", label);
  dots.append(...Array.from({ length: 4 }, () => element("span")));
  return dots;
}

/** Return a time span like "3 h 05 min". */
function duration(seconds) {
  if (seconds === null || seconds === undefined) return "–";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours >= 100) return `${Math.round(minutes / 60)} h`;
  return `${hours} h ${String(minutes % 60).padStart(2, "0")} min`;
}

/** Return a time span like "3:05", for the table. */
function clock(seconds) {
  const minutes = Math.round(seconds / 60);
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

class OnlyCatOutdoorCard extends HTMLElement {
  static getConfigForm() {
    const german = document.documentElement.lang.startsWith("de");
    const labels = german ? FORM_LABELS.de : FORM_LABELS.en;
    const texts = german ? TEXTS.de : TEXTS.en;
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        {
          name: "period",
          default: "week",
          selector: {
            select: {
              mode: "dropdown",
              options: PERIODS.map((value) => ({ value, label: texts[value] })),
            },
          },
        },
        { name: "show_prey", default: true, selector: { boolean: {} } },
        { name: "show_human", default: true, selector: { boolean: {} } },
      ],
      computeLabel: (field) => labels[field.name],
    };
  }

  static getStubConfig() {
    return { period: "week" };
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._offset = 0;
    this._loadId = 0;
  }

  setConfig(config) {
    if (config.period !== undefined && !PERIODS.includes(config.period)) {
      throw new Error(`period: ${PERIODS.join(", ")}`);
    }
    this._config = config;
    this._period = config.period ?? "week";
    // What is marked above the bars
    this._marks = ["prey", "human"].filter((mark) => config[`show_${mark}`] ?? true);
    this._offset = 0;
    this._data = null;
    this._signature = undefined;
    this._build();
    if (this._hass) this.hass = this._hass;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config || !this.isConnected) return;
    // The flap's entities change with every event. The image entity is also updated
    // every few minutes, as its access token changes: only its state counts
    const signature = Object.keys(hass.states)
      .filter((id) => /^(sensor\.oc_.*_last_event|image\.oc_)/.test(id))
      .map((id) => hass.states[id][id.startsWith("image.") ? "state" : "last_updated"])
      .join();
    if (signature !== this._signature) {
      this._signature = signature;
      this._load();
    }
  }

  connectedCallback() {
    this._signature = undefined;
    if (this._hass) this.hass = this._hass;
  }

  disconnectedCallback() {
    clearTimeout(this._timer);
    this._loadId++;
  }

  getCardSize() {
    return 7;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  get _language() {
    return this._hass?.locale?.language || "en";
  }

  get _texts() {
    return this._language.startsWith("de") ? TEXTS.de : TEXTS.en;
  }

  async _load() {
    const loadId = ++this._loadId;
    clearTimeout(this._timer);
    this._cats.classList.add("busy");
    this._renderControls();
    if (!this._data) this._cats.replaceChildren(loadingDots(this._texts.loading));
    let wait = REFRESH_MS;
    try {
      const data = await this._hass.callWS({
        type: "onlycat/outdoor",
        period: this._period,
        offset: this._offset,
      });
      if (loadId !== this._loadId) return;
      this._data = data;
      this._failures = 0;
      this._setNotice(data.is_offline ? this._texts.offline : null);
      if (data.pending) wait = data.is_offline ? MAX_RETRY_MS : PENDING_MS;
      this._renderControls();
      this._renderCats();
    } catch (err) {
      if (loadId !== this._loadId) return;
      this._failures = (this._failures || 0) + 1;
      wait = Math.min(RETRY_MS * 2 ** (this._failures - 1), MAX_RETRY_MS);
      this._setNotice(
        err.code === "offline"
          ? this._texts.offline
          : this._texts.error + (err.message || String(err))
      );
      if (!this._data) this._cats.replaceChildren();
    }
    this._cats.classList.remove("busy");
    if (this.isConnected) this._timer = setTimeout(() => this._load(), wait);
  }

  /** Tell what is wrong, or hide the message without a text. */
  _setNotice(text) {
    this._notice.hidden = !text;
    this._noticeText.textContent = text || "";
  }

  _show(period, offset) {
    this._period = period;
    this._offset = offset;
    this._load();
  }

  _build() {
    const card = document.createElement("ha-card");
    this._heading = element("h2");
    this._controls = element("div", "bar");
    this._cats = element("div", "cats");
    this._notice = element("div", "notice");
    this._notice.setAttribute("role", "status");
    this._notice.hidden = true;
    const icon = document.createElement("ha-icon");
    icon.setAttribute("icon", "mdi:cloud-off-outline");
    this._noticeText = element("span");
    this._notice.append(icon, this._noticeText);
    card.append(this._heading, this._controls, this._notice, this._cats);
    this.shadowRoot.replaceChildren(element("style", "", STYLE), card);
  }

  _date(iso, options) {
    // The bounds are in the time zone of the server
    const timeZone = this._hass.config?.time_zone;
    return new Date(iso).toLocaleString(this._language, { timeZone, ...options });
  }

  _rangeText() {
    const { start, end } = this._data;
    const day = { day: "numeric", month: "short" };
    if (this._period === "day") {
      return this._date(start, { weekday: "short", ...day, year: "numeric" });
    }
    if (this._period === "week") {
      const last = new Date(new Date(end).getTime() - HOUR * 1000);
      return `${this._date(start, day)} – ${this._date(last, day)}`;
    }
    if (this._period === "month") {
      return this._date(start, { month: "long", year: "numeric" });
    }
    return this._date(start, { year: "numeric" });
  }

  _renderControls() {
    const texts = this._texts;
    this._heading.textContent = this._config.title || texts.heading;
    const chips = PERIODS.map((period) => {
      const chip = element("button", "chip", texts[period]);
      chip.classList.toggle("on", period === this._period);
      chip.setAttribute("aria-pressed", String(period === this._period));
      chip.addEventListener("click", () => this._show(period, 0));
      return chip;
    });
    const arrow = (icon, label, step, disabled) => {
      const button = element("button", "arrow");
      const haIcon = document.createElement("ha-icon");
      haIcon.setAttribute("icon", icon);
      button.append(haIcon);
      button.setAttribute("aria-label", label);
      button.disabled = disabled;
      button.addEventListener("click", () =>
        this._show(this._period, this._offset + step)
      );
      return button;
    };
    const data = this._data;
    const isFirst =
      !data || (!data.has_older && new Date(data.start) <= new Date(data.first));
    const range = element("div", "range");
    range.append(
      arrow("mdi:chevron-left", texts.previous, -1, isFirst),
      element("span", "", data ? this._rangeText() : ""),
      arrow("mdi:chevron-right", texts.next, 1, this._offset === 0)
    );
    this._controls.replaceChildren(...chips, range);
  }

  _renderCats() {
    const texts = this._texts;
    const { cats, pending } = this._data;
    // A reload must not close the tables
    const open = new Set(
      [...this._cats.querySelectorAll("details[open]")].map((node) => node.dataset.id)
    );
    const parts = cats.map((cat) => this._cat(cat, open.has(cat.id)));
    if (pending) {
      parts.unshift(
        ...(this._data.is_offline ? [] : [loadingDots(texts.loading)]),
        element("div", "message", `${texts.pending}: ${pending}`)
      );
    } else if (!cats.length) {
      parts.push(element("div", "message", texts.noCats));
    }
    if (this._marks.includes("prey") && this._data.unassigned_prey && cats.length) {
      const text = `${texts.unassigned}: ${this._data.unassigned_prey}`;
      parts.push(element("div", "message", text));
    }
    this._cats.replaceChildren(...parts);
  }

  _cat(cat, isOpen) {
    const texts = this._texts;
    const section = element("section");
    const head = element("div", "head");
    let state = texts.unknown;
    if (cat.is_outside !== null) {
      const since = new Date(cat.since);
      const isToday = Date.now() - since.getTime() < (DAY / 2) * 1000;
      const time = this._date(cat.since, {
        ...(isToday ? {} : { day: "numeric", month: "short" }),
        hour: "2-digit",
        minute: "2-digit",
      });
      state = `${cat.is_outside ? texts.outside : texts.inside} ${texts.since} ${time}`;
    }
    head.append(element("h3", "", cat.name), element("span", "", state));

    const tiles = element("div", "tiles");
    const isDay = this._period === "day";
    const measured = Math.round((1 - cat.estimated / cat.outside) * 100);
    for (const [label, value, note] of [
      [texts.total, duration(cat.outside), cat.outside ? texts.share(measured) : null],
      [texts.trips, cat.trips.toLocaleString(this._language)],
      isDay ? null : [texts.perDay, duration(cat.outside_per_day)],
      isDay
        ? null
        : [texts.tripsPerDay, cat.trips_per_day?.toLocaleString(this._language) ?? "–"],
      [texts.perTrip, duration(cat.average_trip)],
      [texts.longest, duration(cat.longest_trip)],
      ...this._marks.map((mark) => {
        const { count, events } = this._occasions(cat, mark);
        const note = mark === "prey" ? texts.tries : texts.events;
        return [texts[mark], `${count}×`, count ? note(events) : null];
      }),
    ].filter(Boolean)) {
      const tile = element("div", "tile");
      tile.append(element("div", "", label), element("strong", "", value));
      if (note) tile.append(element("small", "", note));
      tiles.append(tile);
    }
    section.append(head, tiles, this._legend(cat), this._plot(cat), this._table(cat, isOpen));
    return section;
  }

  _legend(cat) {
    const texts = this._texts;
    const legend = element("div", "legend");
    const title = { day: texts.chartDay, year: texts.chartYear }[this._period];
    legend.append(element("span", "title", title || texts.chart));
    for (const name of ["measured", "estimated"]) {
      const item = element("span");
      item.append(element("i", name), texts[name]);
      if (name === "estimated") item.title = texts.estimatedHelp;
      legend.append(item);
    }
    for (const mark of this._marks) {
      if (!this._occasions(cat, mark).count) continue;
      const item = element("span");
      item.append(this._icon(mark), texts[mark]);
      legend.append(item);
    }
    return legend;
  }

  _icon(mark) {
    const icon = document.createElement("ha-icon");
    icon.setAttribute("icon", ICONS[mark]);
    return icon;
  }

  /** Return the counts of a mark. Human activity belongs to no cat. */
  _occasions(cat, mark) {
    if (mark === "human") return this._data.human;
    return { count: cat.prey, events: cat.prey_tries, bars: cat.bars };
  }

  /** Return how often a mark applies to a bar. */
  _count(cat, mark, index) {
    const bar = this._occasions(cat, mark).bars[index];
    return mark === "human" ? bar.count : bar.prey;
  }

  /** Return the height of a bar: a month shows its average day. */
  _values(bar) {
    const isYear = this._period === "year";
    const scale = isYear ? (bar.covered ? DAY / bar.covered : 0) : 1;
    return [bar.outside * scale, bar.estimated * scale];
  }

  _barName(bar, isLong) {
    if (this._period === "day") {
      return this._date(bar.start, { hour: "2-digit", minute: "2-digit" });
    }
    if (this._period === "year") {
      return this._date(bar.start, { month: isLong ? "long" : "narrow" });
    }
    if (isLong) {
      return this._date(bar.start, { weekday: "short", day: "numeric", month: "short" });
    }
    return this._date(
      bar.start,
      this._period === "week" ? { weekday: "short" } : { day: "numeric" }
    ).replace(/\.$/, "");
  }

  _plot(cat) {
    const texts = this._texts;
    const isDay = this._period === "day";
    const unit = isDay ? 60 : HOUR;
    const highest = Math.max(...cat.bars.map((bar) => this._values(bar)[0])) / unit;
    const top = isDay ? 60 : [2, 4, 8, 12, 16, 20, 24, 28].find((x) => x >= highest);
    const plot = element("div", "plot");
    for (const share of [0, 0.5, 1]) {
      const line = element("div", "line");
      line.style.bottom = `${share * 100}%`;
      line.append(element("span", "", String(top * share)));
      plot.append(line);
    }
    const columns = element("div", "columns");
    const tip = element("div", "tip");
    tip.hidden = true;
    plot.style.setProperty("--bars", cat.bars.length);
    const every = { day: 6, month: 5 }[this._period] || 1;
    cat.bars.forEach((bar, index) => {
      const [outside, estimated] = this._values(bar);
      const column = element("button", "column");
      for (const [name, value] of [
        ["estimated", estimated],
        ["measured", outside - estimated],
      ]) {
        if (value < 30) continue;
        const part = element("div", name);
        part.style.height = `${(value / unit / top) * 100}%`;
        column.append(part);
      }
      if (index % every === 0) column.append(element("span", "", this._barName(bar)));
      const marks = this._marks.filter((mark) => this._count(cat, mark, index));
      if (marks.length) {
        const icons = element("div", "marks");
        icons.append(...marks.map((mark) => this._icon(mark)));
        column.append(icons);
      }
      if (marks.length > 1) plot.classList.add("both");
      const lines = [
        ...this._describe(bar),
        ...marks.map((mark) => `${texts[mark]}: ${this._count(cat, mark, index)}×`),
      ];
      column.setAttribute("aria-label", lines.join(", "));
      const show = () => {
        const [name, value, ...rest] = lines;
        tip.replaceChildren(
          name,
          element("strong", "", value),
          ...rest.map((line) => element("div", "muted", line))
        );
        const center = ((index + 0.5) / cat.bars.length) * 100;
        tip.style.left = `clamp(60px, ${center}%, calc(100% - 80px))`;
        tip.hidden = false;
      };
      const hide = () => (tip.hidden = true);
      column.addEventListener("pointerenter", show);
      column.addEventListener("focus", show);
      column.addEventListener("click", show);
      column.addEventListener("pointerleave", (event) => {
        if (event.pointerType === "mouse") hide();
      });
      column.addEventListener("blur", hide);
      columns.append(column);
    });
    plot.append(columns, tip);
    plot.setAttribute("role", "group");
    plot.setAttribute("aria-label", `${cat.name}: ${texts.total}`);
    return plot;
  }

  _describe(bar) {
    const texts = this._texts;
    const name = this._barName(bar, true);
    if (!bar.covered && !bar.outside) return [name, texts.noData];
    const [outside, estimated] = this._values(bar);
    const lines = [name, duration(outside)];
    if (estimated >= 30) lines.push(`${texts.estimated}: ${duration(estimated)}`);
    lines.push(`${bar.trips} ${bar.trips === 1 ? texts.trip : texts.trips}`);
    return lines;
  }

  _table(cat, isOpen) {
    const texts = this._texts;
    const details = element("details");
    details.dataset.id = cat.id;
    details.open = isOpen;
    const table = element("table");
    const row = (tag, cells) => {
      const line = element("tr");
      for (const cell of cells) {
        const node = element(tag);
        node.append(cell);
        line.append(node);
      }
      return line;
    };
    const isYear = this._period === "year";
    table.append(
      row("th", [
        texts.time,
        isYear ? texts.perDay : texts.outside,
        texts.estimated,
        texts.trips,
        ...this._marks.map((mark) => {
          const icon = this._icon(mark);
          icon.setAttribute("role", "img");
          icon.setAttribute("aria-label", texts[mark]);
          icon.title = texts[mark];
          return icon;
        }),
      ]),
      ...cat.bars.map((bar, index) => {
        const isEmpty = !bar.covered && !bar.outside;
        const cells = isEmpty
          ? ["–", "–", "–"]
          : [...this._values(bar).map(clock), String(bar.trips)];
        const counts = this._marks.map((mark) => this._count(cat, mark, index));
        cells.push(...counts.map(String));
        return row("td", [this._barName(bar, true), ...cells]);
      })
    );
    details.append(element("summary", "", texts.table), table);
    return details;
  }
}

if (!customElements.get("onlycat-outdoor-card")) {
  customElements.define("onlycat-outdoor-card", OnlyCatOutdoorCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "onlycat-outdoor-card",
    name: "OnlyCat Outdoor Time",
    description: "How often and how long your cats were outside",
  });
}
