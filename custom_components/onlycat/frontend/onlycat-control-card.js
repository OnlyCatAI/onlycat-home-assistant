import { LOADING_STYLE, loadClip, loadingDots } from "./onlycat-media.js";

/** OnlyCat controls. All display data comes from the existing HA state. */
const TEXTS = {
  de: {
    show_video: "Letztes Video anzeigen", show_preview: "Vorschaubild anzeigen",
    show_time: "Zeit der letzten Aktivität anzeigen", autoplay: "Automatisch abspielen",
    video_height: "Videohöhe (px)", play: "Letztes Video abspielen",
    loading: "Video wird geladen", failed: "Kein Video verfügbar. Erneut versuchen",
    autoHelp: "Lädt das letzte Video jeder sichtbaren Klappe auch ohne Klick.",
    heading: "Katzenklappen", title: "Titel", devices: "Katzenklappen",
    help: "Leer lassen für alle Klappen. Die Auswahl bestimmt die Reihenfolge.",
    show_policy: "Zugangsregel auswählen", show_lock: "Verriegelung anzeigen",
    show_connectivity: "Verbindung anzeigen", show_unlock: "Entriegeln erlauben",
    confirm_unlock: "Entriegeln bestätigen", compact: "Kompakte Ansicht",
    online: "Online", offline: "Offline", unknown: "Unbekannt",
    locked: "Verriegelt", unlocked: "Entriegelt", unlock: "Entriegeln",
    policy: "Zugangsregel", cancel: "Abbrechen", confirm: "Jetzt entriegeln",
    question: name => name + " wirklich entriegeln?",
    empty: "Keine OnlyCat-Klappe gefunden.", error: "Aktion fehlgeschlagen.",
  },
  en: {
    show_video: "Show latest video", show_preview: "Show preview image",
    show_time: "Show last activity time", autoplay: "Play automatically",
    video_height: "Video height (px)", play: "Play latest video",
    loading: "Loading video", failed: "Video unavailable. Try again",
    autoHelp: "Loads the latest video for each visible flap without a click.",
    heading: "Cat flaps", title: "Title", devices: "Cat flaps",
    help: "Leave empty for all flaps. Select them in display order.",
    show_policy: "Choose transit policy", show_lock: "Show lock state",
    show_connectivity: "Show connectivity", show_unlock: "Allow unlocking",
    confirm_unlock: "Confirm unlocking", compact: "Compact view",
    online: "Online", offline: "Offline", unknown: "Unknown",
    locked: "Locked", unlocked: "Unlocked", unlock: "Unlock",
    policy: "Transit policy", cancel: "Cancel", confirm: "Unlock now",
    question: name => "Unlock " + name + "?",
    empty: "No OnlyCat flap found.", error: "Action failed.",
  },
};

const DEFAULTS = {
  show_policy: true,
  show_lock: true,
  show_connectivity: true,
  show_unlock: false,
  confirm_unlock: true,
  compact: false,
  show_video: false,
  show_preview: true,
  show_time: true,
  autoplay: false,
};

const STYLE = LOADING_STYLE + `
  ha-card { padding: 16px; }
  h2 { margin: 0 0 12px; font-size: 1.3em; font-weight: 500; }
  section { display: grid; gap: 12px; min-width: 0; }
  section + section { border-top: 1px solid var(--divider-color);
    margin-top: 16px; padding-top: 16px; }
  header, .row, button, .status { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  strong { flex: 1; font-weight: 500; overflow-wrap: anywhere; }
  header > ha-icon { color: var(--primary-color); }
  .status { font-size: .9em; color: var(--secondary-text-color); gap: 4px;
    --mdc-icon-size: 16px; }
  .status.online ha-icon, .status.offline ha-icon { --mdc-icon-size: 8px; }
  .online ha-icon { color: var(--success-color, #43a047); }
  .offline, [role=alert] { color: var(--error-color); }
  button { font: inherit; color: var(--primary-text-color); cursor: pointer;
    padding: 7px 12px; border: 1px solid var(--divider-color); border-radius: 18px;
    background: none; --mdc-icon-size: 18px; overflow-wrap: anywhere; }
  button:disabled { opacity: .55; cursor: default; }
  button[aria-pressed=true], .confirm { background: var(--primary-color);
    border-color: var(--primary-color); color: var(--text-primary-color); }
  .policy { flex: 1; justify-content: space-between; border-radius: 10px; }
  .controls { display: grid; gap: 8px; min-width: 0; }
  .controls:empty { display: none; }
  .viewer { position: relative; border-radius: 8px; overflow: hidden;
    background: #111; aspect-ratio: 4 / 3; width: 100%; }
  .viewer > * { position: absolute; inset: 0; width: 100%; height: 100%; }
  .viewer img { object-fit: contain; }
  .viewer button { justify-content: center; background: transparent; color: white;
    border: none; border-radius: 0; }
  .viewer button:focus-visible { outline: 2px solid white; outline-offset: -3px; }
  .viewer ha-icon, .viewer button > span, .viewer time { background: rgba(0,0,0,.65);
    border-radius: 22px; padding: 8px 12px; }
  .viewer ha-icon { padding: 10px; }
  .viewer time { position: absolute; bottom: 8px; left: 8px; font-size: .85em; padding: 4px 9px; }
  .compact section { gap: 6px; }
  .compact section + section { margin-top: 8px; padding-top: 8px; }
  .compact header > ha-icon { display: none; }
`;

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function icon(name) {
  const node = element("ha-icon");
  node.icon = "mdi:" + name;
  return node;
}

function button(label, action, disabled = false) {
  const node = element("button", "", label);
  node.type = "button";
  node.disabled = disabled;
  node.onclick = action;
  return node;
}

// Registry keys survive entity renames. Never guess which button unlocks the flap.
const ROLES = new Map([
  ["onlycat_last_activity_image", "image"],
  ["onlycat_policy_select", "policy"],
  ["onlycat_lock_sensor", "lock"],
  ["onlycat_connection_sensor", "connection"],
  ["onlycat_unlock_button", "unlock"],
]);

function findFlaps(entities) {
  const flaps = new Map();
  for (const entity of Object.values(entities)) {
    const role = ROLES.get(entity.translation_key);
    const id = entity.device_id;
    if (entity.platform !== "onlycat" || !id || !role) continue;
    if (!flaps.has(id)) flaps.set(id, {});
    flaps.get(id)[role] = entity.entity_id;
  }
  return flaps;
}

/** One viewer per flap. Only a new activity timestamp invalidates its preview. */
class LatestClip {
  constructor(config) {
    this.config = config;
    this.node = element("div", "viewer");
    if (config.video_height) this.node.style.height = config.video_height + "px";
  }

  update(hass, texts, device, image) {
    this.hass = hass;
    this.texts = texts;
    if (this.device === device && this.timestamp === image?.state && this.node.childElementCount) return;
    this.stop();
    this.device = device;
    this.timestamp = image?.state;
    if (this.config.show_preview && image?.attributes.entity_picture) {
      const poster = element("img");
      poster.alt = "";
      poster.loading = "lazy";
      poster.onerror = () => poster.remove();
      poster.src = image.attributes.entity_picture;
      this.node.append(poster);
    }
    this.play = button("", () => this.load(false), !device);
    this.play.setAttribute("aria-label", texts.play);
    this.play.append(icon("play"));
    const date = new Date(this.timestamp);
    if (this.config.show_time && Number.isFinite(date.getTime())) {
      const time = element("time", "", date.toLocaleString(hass.language, {
        dateStyle: "short", timeStyle: "short", timeZone: hass.config.time_zone,
      }));
      time.dateTime = date.toISOString();
      this.play.append(time);
    }
    this.node.append(this.play);
    if (this.config.autoplay && device) {
      this.observer = new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) this.load(true);
      });
      this.observer.observe(this.node);
    }
  }

  async load(automatic) {
    if (this.request || !this.device) return;
    this.observer?.disconnect();
    this.request = new AbortController();
    const { signal } = this.request;
    this.play.disabled = true;
    this.play.replaceWith(loadingDots(this.texts.loading, true));
    try {
      const id = `media-source://onlycat/${this.device}/latest`;
      const blob = await loadClip(this.hass, id, signal);
      if (signal.aborted) return;
      const player = element("video");
      player.controls = true;
      player.playsInline = true;
      player.muted = automatic;
      this.url = URL.createObjectURL(blob);
      player.src = this.url;
      player.onerror = () => {
        if (!signal.aborted) this.showError();
      };
      this.node.replaceChildren(player);
      // Browsers may require a second tap. Native controls remain available.
      player.play().catch(() => {});
    } catch {
      if (!signal.aborted) this.showError();
    }
  }

  showError() {
    this.stop();
    this.play.disabled = false;
    this.play.setAttribute("aria-label", this.texts.failed);
    this.play.replaceChildren(element("span", "", this.texts.failed));
    this.node.append(this.play);
  }

  stop() {
    this.observer?.disconnect();
    this.request?.abort();
    this.node.querySelector("video")?.pause();
    this.request = null;
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = null;
    this.node.replaceChildren();
  }
}

class OnlyCatControlCard extends HTMLElement {
  static getStubConfig() {
    return { ...DEFAULTS };
  }

  static getConfigForm() {
    const labels = document.documentElement.lang.startsWith("de") ? TEXTS.de : TEXTS.en;
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        {
          name: "devices",
          selector: {
            device: {
              multiple: true,
              filter: [{ integration: "onlycat" }],
              entity: [{ integration: "onlycat", domain: "select" }],
            },
          },
        },
        ...Object.entries(DEFAULTS).map(([name, value]) => ({
          name, default: value, selector: { boolean: {} },
        })),
        { name: "video_height", selector: { number: { min: 100, max: 1000, mode: "box" } } },
      ],
      computeLabel: field => labels[field.name],
      computeHelper: field => ({ devices: labels.help, autoplay: labels.autoHelp })[field.name],
    };
  }

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._card = element("ha-card");
    this.shadowRoot.append(element("style", "", STYLE), this._card);
    this._sections = new Map();
    this._pending = new Set();
    this._errors = new Set();
  }

  setConfig(config) {
    if (config.devices != null && !Array.isArray(config.devices)) {
      throw new Error("devices must be a list of Home Assistant device IDs");
    }
    this._clearSections();
    this._config = { ...DEFAULTS, ...config };
    this._errors.clear();
    this._render();
  }

  set hass(hass) {
    if (!this._flaps || this._registry !== hass.entities) {
      this._registry = hass.entities;
      this._flaps = findFlaps(hass.entities || {});
      this._signature = null;
    }
    this._hass = hass;
    if (!this._config || !this._flaps) return;

    // Ignore unrelated updates, including timestamps and rotating image tokens.
    const signature = JSON.stringify([hass.language, ...this._ids().map(id => {
      const { policy, lock, connection, unlock, image } = this._flaps.get(id);
      const states = hass.states;
      return [this._name(id), this._config.show_video && states[image]?.state,
        states[policy]?.state, states[policy]?.attributes.options,
        states[lock]?.state, states[connection]?.state, states[unlock]?.state];
    })]);
    if (signature !== this._signature) {
      this._signature = signature;
      this._render();
    }
  }

  _ids() {
    const ids = this._config.devices;
    return ids?.length ? [...new Set(ids)].filter(id => this._flaps.has(id))
      : [...this._flaps.keys()];
  }

  _name(id) {
    const device = this._hass.devices?.[id];
    return device?.name_by_user || device?.name || id;
  }

  _open(id, kind) {
    this._dialog = kind ? { id, kind } : null;
    this._render();
  }

  async _send(id, option) {
    if (this._pending.has(id)) return;
    const { policy, unlock, connection } = this._flaps.get(id);
    if (this._hass.states[connection]?.state !== "on") return;
    this._dialog = null;
    this._pending.add(id);
    this._errors.delete(id);
    this._render();
    try {
      if (option === undefined) {
        await this._hass.callService("button", "press", { entity_id: unlock });
      } else {
        await this._hass.callService("select", "select_option", { entity_id: policy, option });
      }
    } catch {
      this._errors.add(id);
    } finally {
      this._pending.delete(id);
      this._render();
    }
  }

  disconnectedCallback() {
    this._clearSections();
  }

  connectedCallback() {
    this._render();
  }

  _clearSections() {
    for (const section of this._sections.values()) section.clip?.stop();
    this._sections.clear();
    this._card.replaceChildren();
    this._dialog = null;
  }

  _render() {
    if (!this._flaps || !this._config || !this.isConnected) return;
    this._texts = this._hass.language?.startsWith("de") ? TEXTS.de : TEXTS.en;
    const ids = this._ids();
    // Keep each player mounted while the user changes a policy or receives an update.
    if (ids.join() !== [...this._sections.keys()].join()) this._clearSections();
    this._card.classList.toggle("compact", this._config.compact);
    if (!this._sections.size) this._card.replaceChildren(element("h2"));
    this._card.firstChild.textContent = this._config.title || this._texts.heading;
    if (!ids.length) this._card.append(element("div", "", this._texts.empty));
    for (const id of ids) this._updateSection(id);
  }

  _updateSection(id) {
    const { lock, connection, image } = this._flaps.get(id);
    const states = this._hass.states;
    const connected = states[connection]?.state;
    const lockState = states[lock]?.state;
    const header = this._header(id, connected, lockState);
    const controls = this._controls(id, connected, lockState);
    let section = this._sections.get(id);
    if (!section) {
      const node = element("section");
      node.append(header);
      const clip = this._config.show_video ? new LatestClip(this._config) : null;
      if (clip) node.append(clip.node);
      node.append(controls);
      section = { node, clip };
      this._sections.set(id, section);
      this._card.append(node);
    } else {
      section.node.firstChild.replaceWith(header);
      section.node.lastChild.replaceWith(controls);
    }
    if (section.clip) {
      const identifiers = this._hass.devices?.[id]?.identifiers || [];
      const device = identifiers.find(([domain]) => domain === "onlycat")?.[1];
      section.clip.update(this._hass, this._texts, device, states[image]);
    }
  }

  _controls(id, connected, lockState) {
    const t = this._texts;
    const { policy, unlock } = this._flaps.get(id);
    const states = this._hass.states;
    const disabled = connected !== "on" || this._pending.has(id);
    const section = element("div", "controls");
    const row = element("div", "row");
    if (this._config.show_policy || this._config.show_unlock) section.append(row);
    const dialog = this._dialog?.id === id ? this._dialog.kind : null;
    if (disabled && dialog) this._dialog = null;

    if (this._config.show_policy) {
      const choices = this._policy(row, id, states[policy], disabled, dialog === "policy");
      if (choices) section.append(choices);
    }
    if (this._config.show_unlock) {
      const unavailable = !states[unlock] || states[unlock].state === "unavailable";
      const action = button(t.unlock, () => {
        if (this._config.confirm_unlock) this._open(id, "unlock");
        else this._send(id);
      }, disabled || unavailable || lockState === "on");
      action.prepend(icon("lock-open-outline"));
      row.append(action);
      if (dialog === "unlock") {
        if (action.disabled) this._dialog = null;
        else section.append(this._confirmation(id));
      }
    }

    if (this._errors.has(id)) {
      const error = element("div", "", t.error);
      error.setAttribute("role", "alert");
      section.append(error);
    }
    return section;
  }

  _header(id, connected, lockState) {
    const t = this._texts;
    const header = element("header");
    header.append(icon("door"), element("strong", "", this._name(id)));
    if (this._config.show_connectivity) {
      const status = connected === "on" ? "online" : connected === "off" ? "offline" : "unknown";
      const badge = element("span", "status " + status, t[status]);
      badge.prepend(icon("circle"));
      header.append(badge);
    }
    if (this._config.show_lock) {
      const status = connected !== "on" ? undefined : lockState;
      const label = status === "on" ? t.unlocked : status === "off" ? t.locked : t.unknown;
      const badge = element("span", "status", label);
      const symbol = status === "on" ? "lock-open-outline" : "lock-outline";
      badge.prepend(icon(["on", "off"].includes(status) ? symbol : "help-circle-outline"));
      header.append(badge);
    }
    return header;
  }

  _confirmation(id) {
    const t = this._texts;
    const confirm = button(t.confirm, () => this._send(id));
    confirm.className = "confirm";
    const actions = element("div", "row");
    actions.append(element("span", "", t.question(this._name(id))),
      button(t.cancel, () => this._open(id)), confirm);
    return actions;
  }

  _policy(row, id, state, disabled, expanded) {
    const t = this._texts;
    const options = state?.attributes.options || [];
    const current = options.includes(state?.state) ? state.state : t.unknown;
    const inactive = disabled || !options.length || state.state === "unavailable";
    const toggle = button(current, () => this._open(id, expanded ? null : "policy"), inactive);
    toggle.className = "policy";
    toggle.setAttribute("aria-label", t.policy + ": " + current);
    toggle.setAttribute("aria-expanded", String(expanded && !inactive));
    toggle.append(icon(expanded && !inactive ? "chevron-up" : "chevron-down"));
    row.append(toggle);
    if (!expanded || inactive) return;
    const choices = element("div", "row");
    for (const option of options) {
      const selected = option === state.state;
      const choice = button(option, () => selected ? this._open(id) : this._send(id, option));
      choice.setAttribute("aria-pressed", String(selected));
      choices.append(choice);
    }
    return choices;
  }
}

if (!customElements.get("onlycat-control-card")) {
  customElements.define("onlycat-control-card", OnlyCatControlCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "onlycat-control-card",
    name: "OnlyCat Control",
    description: "View flap status, choose transit policies and optionally unlock individual flaps",
  });
}
