/**
 * OnlyCat video card: the latest flap videos, with filters.
 *
 * The videos are loaded page by page while scrolling.
 */
const TEXTS = {
  de: {
    heading: "Katzenklappe",
    all: "Alle",
    contraband: "Beute",
    human: "Menschliche Aktivität",
    unknown: "Fremdes Tier",
    blocked: "Blockiert",
    starred: "Gemerkt",
    empty: "Keine passenden Videos.",
    loading: "Lädt",
    play: "Abspielen",
    close: "Schliessen",
    noFlap: "Keine OnlyCat-Klappe gefunden.",
    error: "Fehler: ",
    offline: "OnlyCat ist gerade nicht erreichbar. Die Karte versucht es automatisch wieder.",
    not_found: "Keine Katzenklappe gefunden. Prüfe die Integration OnlyCat und die Einstellungen der Karte.",
    noVideo: "Das Video lässt sich gerade nicht laden. Versuche es später noch einmal.",
  },
  en: {
    heading: "Cat flap",
    all: "All",
    contraband: "Contraband",
    human: "Human activity",
    unknown: "Unknown animal",
    blocked: "Blocked",
    starred: "Starred",
    empty: "No matching videos.",
    loading: "Loading",
    play: "Play",
    close: "Close",
    noFlap: "No OnlyCat flap found.",
    error: "Error: ",
    offline: "OnlyCat cannot be reached at the moment. The card keeps trying.",
    not_found: "No cat flap found. Check the OnlyCat integration and the settings of the card.",
    noVideo: "The video cannot be loaded at the moment. Try again later.",
  },
};
const FILTERS = [
  ["all", "mdi:filmstrip"],
  ["contraband", "mdi:rodent"],
  ["human", "mdi:account"],
  ["unknown", "mdi:paw"],
  ["blocked", "mdi:lock"],
  ["starred", "mdi:star"],
];
const LABELS = {
  contraband: "contraband",
  human: "human_activity",
  unknown: "unknown_animal",
  blocked: "blocked",
  starred: "starred",
};
const PAGE_SIZE = 30;
// The newest event may still be recording: then show one of the videos before
const LATEST_CANDIDATES = 3;
const START_MODES = ["click", "latest", "autoplay"];
const FORM_LABELS = {
  de: {
    title: "Titel",
    start: "Beim Öffnen der Karte",
    click: "Video erst beim Anklicken öffnen",
    latest: "Neustes Video anzeigen (Standard)",
    autoplay: "Neustes Video automatisch abspielen",
    height: "Höhe der Liste in Pixel",
    device_id: "Katzenklappe",
    device_help: "Nur nötig, wenn du mehrere Klappen hast",
  },
  en: {
    title: "Title",
    start: "When the card opens",
    click: "Open a video only when it is clicked",
    latest: "Show the newest video (default)",
    autoplay: "Play the newest video",
    height: "Height of the list in pixels",
    device_id: "Cat flap",
    device_help: "Only needed if you have several flaps",
  },
};
const SEPARATOR = " · ";
// Pause before trying again, which doubles with each failure
const RETRY_MS = 5000;
const MAX_RETRY_MS = 60000;

const STYLE = `
  ha-card { padding: 16px; }
  h2 { margin: 0 0 12px; font-size: 1.3em; font-weight: 500; }
  .filters { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
  button { font: inherit; color: var(--primary-text-color); cursor: pointer; }
  .chip { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px;
    border: 1px solid var(--divider-color); border-radius: 18px; background: none;
    --mdc-icon-size: 18px; }
  .chip.on { background: var(--primary-color); border-color: var(--primary-color);
    color: var(--text-primary-color); }
  .chip.none:not(.on) { opacity: 0.55; }
  .stage { position: relative; aspect-ratio: 4 / 3; max-height: 60vh; width: 100%;
    background: #000; border-radius: 8px; overflow: hidden; }
  .stage video { display: block; width: 100%; height: 100%; object-fit: contain; }
  .play { position: absolute; inset: 0; margin: auto; width: 72px; height: 72px;
    border: 0; border-radius: 50%; background: rgba(0, 0, 0, 0.55); color: #fff;
    --mdc-icon-size: 44px; }
  .play[hidden] { display: none; }
  .viewer[hidden] { display: none; }
  .status { display: flex; justify-content: space-between; align-items: center;
    height: 1.5em; line-height: 1.5em; margin: 8px 0 12px; }
  .status span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .close { background: none; border: 0; padding: 4px 8px; }
  .grid { display: grid; gap: 10px; max-height: var(--list-height); overflow-y: auto;
    grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); }
  .item { padding: 0; border: 2px solid transparent; border-radius: 10px;
    overflow: hidden; text-align: left; background: var(--secondary-background-color); }
  .item.on { border-color: var(--primary-color); }
  .item img { display: block; width: 100%; aspect-ratio: 4 / 3; object-fit: cover; }
  .item div { padding: 6px 8px; font-size: 0.85em; }
  .item small { display: block; color: var(--secondary-text-color); }
  .message { padding: 12px 0; color: var(--secondary-text-color); }
  .notice { display: flex; align-items: center; gap: 10px; padding: 10px 12px;
    margin-bottom: 12px; border-radius: 8px; --mdc-icon-size: 22px;
    background: var(--secondary-background-color); }
  .notice[hidden] { display: none; }
  .dots { display: flex; justify-content: center; align-items: center; gap: 8px;
    padding: 20px 0; }
  .dots span { width: 10px; height: 10px; border-radius: 50%;
    background: var(--primary-color); animation: dot 1.2s ease-in-out infinite; }
  .dots span:nth-child(2) { animation-delay: 0.15s; }
  .dots span:nth-child(3) { animation-delay: 0.3s; }
  .dots span:nth-child(4) { animation-delay: 0.45s; }
  .grid > .dots { grid-column: 1 / -1; }
  .stage .dots { position: absolute; inset: 0; margin: auto; width: 104px;
    height: 44px; padding: 0; border-radius: 22px; background: rgba(0, 0, 0, 0.55); }
  .stage .dots span { background: #fff; }
  .dots[hidden] { display: none; }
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

function parseVideo(child) {
  const [time, ...labels] = child.title.split(SEPARATOR);
  const date = new Date(time.replace(" ", "T"));
  return {
    id: child.media_content_id,
    eventId: child.event_id,
    thumbnail: child.thumbnail,
    time,
    date: Number.isNaN(date.getTime()) ? null : date,
    labels,
  };
}

class OnlyCatVideoCard extends HTMLElement {
  static getConfigForm() {
    const german = document.documentElement.lang.startsWith("de");
    const labels = german ? FORM_LABELS.de : FORM_LABELS.en;
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        {
          name: "start",
          default: "latest",
          selector: {
            select: {
              mode: "list",
              options: START_MODES.map((value) => ({ value, label: labels[value] })),
            },
          },
        },
        { name: "height", selector: { number: { min: 150, max: 1500, mode: "box" } } },
        {
          name: "device_id",
          selector: {
            device: {
              filter: [{ integration: "onlycat" }],
              entity: [{ integration: "onlycat", domain: "image" }],
            },
          },
        },
      ],
      computeLabel: (field) => labels[field.name],
      computeHelper: (field) =>
        field.name === "device_id" ? labels.device_help : undefined,
    };
  }

  static getStubConfig() {
    return { start: "latest" };
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._filter = "all";
    this._loaded = false;
    this._lists = {};
    this._loadId = 0;
    this._playId = 0;
  }

  setConfig(config) {
    if (config.start !== undefined && !START_MODES.includes(config.start)) {
      throw new Error(`start: ${START_MODES.join(", ")}`);
    }
    this._start = config.start ?? "latest";
    this._config = config;
    this._device = null;
    this._loaded = false;
    this._lists = {};
    this._loadId++;
    this._chosen = false;
    this._signature = undefined;
    this._build();
    if (this._hass) this.hass = this._hass;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._config || !this.isConnected) return;
    this._device ??= this._configuredDevice();
    // The flap's entities change with every event: reload the list then
    const signature = this._eventSignature();
    if (!this._loaded || signature !== this._signature) {
      this._signature = signature;
      this._load();
    }
  }

  connectedCallback() {
    if (this._error) this._loaded = false;
    if (this._hass) this.hass = this._hass;
    this._watchEnd();
    this._showLatest();
  }

  disconnectedCallback() {
    clearTimeout(this._retry);
    this._observer?.disconnect();
    this._chosen = false;
    this._stop();
    if (this._viewer && this._start === "click") this._viewer.hidden = true;
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  get _texts() {
    // The titles are in the language of the server, not of the user
    const language = this._hass?.config?.language || "en";
    return language.startsWith("de") ? TEXTS.de : TEXTS.en;
  }

  /** Return the OnlyCat ID of the device chosen in the editor, or an ID as is. */
  _configuredDevice() {
    const id = this._config.device_id;
    if (!id) return null;
    const identifiers = this._hass.devices?.[id]?.identifiers || [];
    return identifiers.find(([domain]) => domain === "onlycat")?.[1] || id;
  }

  _eventSignature() {
    if (!this._device) return "";
    const id = this._device.replaceAll("-", "_").toLowerCase();
    const states = this._hass.states;
    // The image entity is updated every few minutes, as its access token changes
    return [
      states[`image.${id}_last_activity_image`]?.state,
      states[`sensor.${id}_last_event`]?.last_updated,
    ].join();
  }

  _fetch(filter, { afterEventId, older = false } = {}) {
    const message = { type: "onlycat/videos", limit: PAGE_SIZE };
    if (this._device) message.device_id = this._device;
    if (filter !== "all") message.label = LABELS[filter];
    if (afterEventId !== undefined) message.after_event_id = afterEventId;
    if (older) message.load_older = true;
    return this._hass.callWS(message);
  }

  /** Load the newest videos of all filters. */
  async _load() {
    const loadId = ++this._loadId;
    clearTimeout(this._retry);
    this._loaded = true;
    this._render();
    try {
      // The first request loads the newest events, the others then reuse them
      for (const [filter] of FILTERS) {
        const page = await this._fetch(filter);
        if (loadId !== this._loadId) return;
        if (!this._device) {
          this._device = page.device_id;
          this._signature = this._eventSignature();
        }
        this._merge(filter, page);
        this._setError(null);
        this._render();
        if (filter === "all") this._showLatest();
      }
    } catch (err) {
      if (loadId !== this._loadId) return;
      // OnlyCat is not connected yet right after a start of Home Assistant
      this._setError(err, () => this._load());
      this._render();
    }
  }

  /** Tell what is wrong and try again later, or hide the message without error. */
  _setError(err, retry) {
    clearTimeout(this._retry);
    this._error = err;
    this._notice.hidden = !err;
    if (!err) {
      this._failures = 0;
      return;
    }
    const texts = this._texts;
    this._noticeText.textContent =
      { offline: texts.offline, not_found: texts.not_found }[err.code] ||
      texts.error + (err.message || String(err));
    this._failures = (this._failures || 0) + 1;
    const pause = RETRY_MS * 2 ** (this._failures - 1);
    if (this.isConnected) {
      this._retry = setTimeout(retry, Math.min(pause, MAX_RETRY_MS));
    }
  }

  /** Put the newest page before the videos that were loaded by scrolling. */
  _merge(filter, page) {
    const newest = page.videos.map(parseVideo);
    const old = this._lists[filter];
    const last = newest.at(-1)?.eventId;
    const index = old ? old.videos.findIndex((v) => v.eventId === last) : -1;
    const rest = index < 0 ? [] : old.videos.slice(index + 1);
    this._lists[filter] = {
      videos: [...newest, ...rest],
      total: page.total,
      hasOlder: page.has_older,
      more: rest.length ? old.more : page.has_more,
    };
  }

  /** Load the next page of the current filter, when its end gets visible. */
  async _loadMore() {
    const filter = this._filter;
    const list = this._lists[filter];
    if (!list?.more || list.loading) return;
    list.loading = true;
    try {
      const page = await this._fetch(filter, {
        afterEventId: list.videos.at(-1)?.eventId,
        older: true,
      });
      // A reload or another flap has replaced the list in the meantime
      if (this._lists[filter] !== list) {
        this._watchEnd();
        return;
      }
      const videos = page.videos.map(parseVideo);
      list.videos.push(...videos);
      list.total = page.total;
      list.hasOlder = page.has_older;
      list.more = page.has_more;
      this._setError(null);
      this._renderChips();
      if (filter === this._filter) {
        this._end.before(...videos.map((video) => this._item(video)));
      }
      list.loading = false;
      if (list.videos.length || list.more) this._watchEnd();
      else this._render();
    } catch (err) {
      list.loading = false;
      this._setError(err, () => this._watchEnd());
    }
  }

  /** Observe the end of the list anew, which also reports if it is visible. */
  _watchEnd() {
    this._observer?.disconnect();
    if (!this.isConnected || !this._end?.isConnected) return;
    const more = Boolean(this._lists[this._filter]?.more);
    this._end.hidden = !more;
    if (!more) return;
    this._observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) this._loadMore();
      },
      { root: this._grid, rootMargin: "400px" }
    );
    this._observer.observe(this._end);
  }

  _build() {
    this._stop();
    const style = element("style", "", STYLE);
    const card = document.createElement("ha-card");
    this._heading = element("h2");
    this._chips = element("div", "filters");
    const stage = element("div", "stage");
    this._player = element("video");
    this._player.muted = true;
    this._player.playsInline = true;
    this._playButton = element("button", "play");
    const playIcon = document.createElement("ha-icon");
    playIcon.setAttribute("icon", "mdi:play");
    this._playButton.append(playIcon);
    this._playButton.hidden = true;
    this._playButton.addEventListener("click", () => this._play(this._current));
    this._dots = loadingDots("");
    this._dots.hidden = true;
    stage.append(this._player, this._playButton, this._dots);
    this._status = element("span");
    const status = element("div", "status");
    status.append(this._status);
    this._viewer = element("div", "viewer");
    this._viewer.append(stage, status);
    this._viewer.hidden = this._start === "click";
    if (this._start === "click") {
      const close = element("button", "close", "✕");
      close.addEventListener("click", () => {
        this._stop();
        this._viewer.hidden = true;
      });
      status.append(close);
      this._close = close;
    }
    this._grid = element("div", "grid");
    this._grid.style.setProperty(
      "--list-height",
      `${Number(this._config.height) || 480}px`
    );
    this._notice = element("div", "notice");
    this._notice.setAttribute("role", "status");
    this._notice.hidden = true;
    const icon = document.createElement("ha-icon");
    icon.setAttribute("icon", "mdi:cloud-off-outline");
    this._noticeText = element("span");
    this._notice.append(icon, this._noticeText);
    card.append(this._heading, this._viewer, this._chips, this._notice, this._grid);
    this.shadowRoot.replaceChildren(style, card);
  }

  _render() {
    const texts = this._texts;
    this._heading.textContent = this._config.title || texts.heading;
    this._close?.setAttribute("aria-label", texts.close);
    this._renderChips();

    const list = this._lists[this._filter];
    const scrollTop = this._grid.scrollTop;
    if (!list) {
      this._grid.replaceChildren(...(this._error ? [] : [loadingDots(texts.loading)]));
    } else if (!list.videos.length && !list.more) {
      this._grid.replaceChildren(element("div", "message", texts.empty));
    } else {
      this._end = loadingDots(texts.loading);
      this._grid.replaceChildren(
        ...list.videos.map((video) => this._item(video)),
        this._end
      );
      this._grid.scrollTop = scrollTop;
      this._watchEnd();
    }
  }

  /** Show the filters with their counts, "12+" if there can be older videos. */
  _renderChips() {
    const texts = this._texts;
    this._chips.replaceChildren(
      ...FILTERS.map(([filter, icon]) => {
        const list = this._lists[filter];
        const count = list?.total;
        const plus = list?.hasOlder ? "+" : "";
        const chip = element("button", "chip");
        chip.classList.toggle("on", filter === this._filter);
        chip.classList.toggle("none", count === 0 && !plus);
        chip.setAttribute("aria-pressed", String(filter === this._filter));
        const haIcon = document.createElement("ha-icon");
        haIcon.setAttribute("icon", icon);
        chip.append(haIcon, `${texts[filter]} (${count ?? "…"}${plus})`);
        chip.addEventListener("click", () => {
          this._filter = filter;
          this._grid.scrollTop = 0;
          this._render();
        });
        return chip;
      })
    );
  }

  _formatTime(video) {
    if (!video.date) return video.time;
    return video.date.toLocaleString(this._hass.locale?.language, {
      day: "2-digit",
      month: "2-digit",
      year: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  _item(video) {
    const item = element("button", "item");
    item.dataset.id = video.id;
    item.classList.toggle("on", video.id === this._current?.id);
    const image = element("img");
    image.loading = "lazy";
    image.alt = "";
    if (video.thumbnail) image.src = video.thumbnail;
    const caption = element("div", "", this._formatTime(video));
    caption.append(element("small", "", video.labels.join(SEPARATOR)));
    item.append(image, caption);
    item.addEventListener("click", () => {
      this._chosen = true;
      this._play(video);
    });
    return item;
  }

  /**
   * Show the newest video, unless the user has chosen one or one is playing.
   *
   * It is played with "start: autoplay". With "start: latest" only its picture is
   * shown, and the video is loaded when it is started.
   */
  async _showLatest() {
    const videos = this._lists?.all?.videos;
    if (this._start === "click") return;
    if (!videos?.length || !this.isConnected || this._chosen) return;
    if (this._current?.id === videos[0].id && !this._failed) return;
    if (this._busy || (this._objectUrl && !this._player.paused)) return;
    if (this._start !== "autoplay") {
      this._show(videos[0]);
      return;
    }
    for (const video of videos.slice(0, LATEST_CANDIDATES)) {
      if (this._current?.id === video.id && !this._failed) return;
      const playId = this._playId + 1;
      if ((await this._play(video)) || playId !== this._playId) return;
    }
  }

  /** Show the picture of a video, with a button to play it. */
  _show(video) {
    this._stop();
    this._current = video;
    this._viewer.hidden = false;
    this._player.poster = video.thumbnail || "";
    this._playButton.setAttribute("aria-label", this._texts.play);
    this._playButton.hidden = false;
    this._status.textContent = this._describe(video);
    this._markCurrent();
  }

  _describe(video) {
    return [this._formatTime(video), ...video.labels].join(SEPARATOR);
  }

  /** Load and play a video, and return whether it could be loaded. */
  async _play(video) {
    this._show(video);
    const playId = this._playId;
    this._playButton.hidden = true;
    this._busy = true;
    this._dots.setAttribute("aria-label", this._texts.loading);
    this._dots.hidden = false;
    try {
      const media = await this._hass.callWS({
        type: "media_source/resolve_media",
        media_content_id: video.id,
      });
      // The gateway ignores range requests, which seeking and iOS need. The
      // clips are small, so load them completely.
      const response = await fetch(this._hass.hassUrl(media.url));
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      if (playId !== this._playId) return false;
      this._busy = false;
      this._dots.hidden = true;
      this._objectUrl = URL.createObjectURL(blob);
      this._player.src = this._objectUrl;
      this._player.controls = true;
      // A browser may refuse to start by itself: the controls are there then
      this._player.play().catch(() => {});
      return true;
    } catch (err) {
      if (playId !== this._playId) return false;
      this._busy = false;
      this._dots.hidden = true;
      this._failed = true;
      this._playButton.hidden = false;
      this._status.textContent = this._texts.noVideo;
      console.warn("OnlyCat video:", err.message || err);
      return false;
    }
  }

  _stop() {
    this._playId++;
    this._current = null;
    this._busy = false;
    this._failed = false;
    if (this._player) {
      this._dots.hidden = true;
      this._player.controls = false;
      this._player.removeAttribute("src");
      this._player.load();
      this._markCurrent();
    }
    if (this._objectUrl) URL.revokeObjectURL(this._objectUrl);
    this._objectUrl = null;
  }

  _markCurrent() {
    for (const item of this._grid.querySelectorAll(".item")) {
      item.classList.toggle("on", item.dataset.id === this._current?.id);
    }
  }
}

if (!customElements.get("onlycat-video-card")) {
  customElements.define("onlycat-video-card", OnlyCatVideoCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "onlycat-video-card",
    name: "OnlyCat Videos",
    description: "The event videos of an OnlyCat flap, with filters",
  });
}
