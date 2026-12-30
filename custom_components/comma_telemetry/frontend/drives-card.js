/**
 * Latest drives card for Home Assistant dashboards.
 *
 * The drives calendar counts its drives in an attribute, so Home Assistant pushes a new
 * state to every open dashboard when a drive arrives. The card loads the drives when that
 * state changes, and older ones when the list is scrolled to its end. It has no timers.
 *
 * Plain JavaScript without dependencies, so there is nothing to build.
 */
const TAG = "comma-telemetry-drives";
const PAGE = 25;
const GRID = { columns: 12, rows: 6, min_columns: 6, min_rows: 3 };

const STYLE = `
  :host { display: block; height: 100%; }
  ha-card { display: flex; flex-direction: column; height: 100%; overflow: hidden; }
  h2 {
    margin: 0;
    padding: 12px 16px 8px;
    color: var(--ha-card-header-color, var(--primary-text-color));
    font-size: var(--ha-font-size-l, 16px);
    font-weight: var(--ha-font-weight-medium, 500);
  }
  .scroll {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    scroll-padding-top: 28px; /* keeps a focused drive clear of the pinned day */
    scrollbar-width: thin;
    scrollbar-color: var(--scrollbar-thumb-color) transparent;
  }
  :host(:not([sized])) .scroll { max-height: 400px; }
  ul { margin: 0; padding: 0; list-style: none; }
  .drive + .drive { border-top: 1px solid var(--divider-color); }
  .day {
    position: sticky;
    top: 0;
    z-index: 1;
    padding: 4px 16px;
    background: var(--secondary-background-color);
  }
  h3 {
    margin: 0;
    color: var(--secondary-text-color);
    font-size: var(--ha-font-size-s, 12px);
    font-weight: var(--ha-font-weight-medium, 500);
    line-height: 20px;
  }
  summary {
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 2px 12px;
    padding: 10px 16px;
    cursor: pointer;
    list-style: none;
  }
  summary::-webkit-details-marker { display: none; }
  summary:hover { background: rgba(var(--rgb-primary-text-color), 0.04); }
  summary:focus-visible { outline: 2px solid var(--primary-color); outline-offset: -2px; }
  .title { font-weight: var(--ha-font-weight-medium, 500); overflow-wrap: anywhere; }
  .distance, .duration { text-align: end; white-space: nowrap; }
  .time, .duration, dt, .status { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); }
  .more { padding: 0 16px 12px; }
  dl { display: grid; grid-template-columns: auto 1fr; gap: 4px 16px; align-items: baseline; margin: 0; }
  dd { margin: 0; font-size: var(--ha-font-size-m, 14px); }
  .links { display: flex; flex-wrap: wrap; gap: 4px 16px; margin-top: 8px; }
  a { color: var(--primary-color); font-size: var(--ha-font-size-m, 14px); }
  .status { margin: 0; padding: 12px 16px; }
  .status:empty { padding: 0; height: 1px; }
  .credit { margin: 0; padding: 4px 16px; border-top: 1px solid var(--divider-color); text-align: end; }
  .credit a { color: var(--secondary-text-color); font-size: var(--ha-font-size-s, 12px); }
  button { padding: 0; border: 0; background: none; color: var(--primary-color); font: inherit; cursor: pointer; }
`;

/** Text goes in as text nodes, never as HTML: titles hold zone and place names. */
function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

/** Gives a drive's day and times the way the user's profile asks for. */
function dateFormatter({ locale, config }) {
  const timeZone = locale.time_zone === "local" ? undefined : config.time_zone;
  const format = (options) => new Intl.DateTimeFormat(locale.language, { timeZone, ...options });
  const hourCycle = { 12: "h12", 24: "h23" }[locale.time_format];
  const time = format({ hour: "numeric", minute: "2-digit", ...(hourCycle && { hourCycle }) });
  const year = format({ year: "numeric" });
  const day = format({ weekday: "long", month: "long", day: "numeric" });
  const dayAndYear = format({ weekday: "long", month: "long", day: "numeric", year: "numeric" });
  const thisYear = year.format(new Date());
  return (start, end) => ({
    day: (year.format(start) === thisYear ? day : dayAndYear).format(start),
    // A range over midnight would repeat both dates in full.
    time: dayAndYear.format(start) === dayAndYear.format(end)
      ? time.formatRange(start, end) : `${time.format(start)} – ${time.format(end)}`,
  });
}

function link({ name, url }) {
  return element("a", { href: url, target: "_blank", rel: "noreferrer" }, name);
}

function dayRow(day) {
  return element("li", { class: "day" }, element("h3", {}, day));
}

function driveRow(drive, time) {
  const more = element("div", { class: "more" }, element("dl", {}, ...drive.details.flatMap(
    ({ name, value }) => [element("dt", {}, name), element("dd", {}, value)],
  )));
  if (drive.links.length) {
    more.append(element("div", { class: "links" }, ...drive.links.map(link)));
  }
  return element("li", { class: "drive" }, element("details", {},
    element("summary", {},
      element("span", { class: "title" }, drive.title),
      element("span", { class: "distance" }, drive.distance),
      element("span", { class: "time" }, time),
      element("span", { class: "duration" }, drive.duration)),
    more));
}

class LatestDrivesCard extends HTMLElement {
  static getStubConfig(hass) {
    const entity = Object.values(hass.entities).find(
      ({ platform, entity_id }) => platform === "comma_telemetry" && entity_id.startsWith("calendar."),
    );
    return { entity: entity?.entity_id ?? "", title: "Latest drives" };
  }

  static getConfigForm() {
    return {
      schema: [
        { name: "entity", required: true,
          selector: { entity: { filter: { integration: "comma_telemetry", domain: "calendar" } } } },
        { name: "title", selector: { text: {} } },
      ],
    };
  }

  constructor() {
    super();
    this._reset();
    this._heading = element("h2");
    this._list = element("ul");
    this._status = element("p", { class: "status", role: "status" });
    this._scroll = element("div", { class: "scroll" }, this._list, this._status);
    this._creditLine = element("p", { class: "credit" });
    this.attachShadow({ mode: "open" }).append(
      element("style", {}, STYLE), element("ha-card", {}, this._heading, this._scroll, this._creditLine),
    );
    // The status line ends the list, so older drives load shortly before it comes into view.
    this._end = new IntersectionObserver((entries) => {
      if (entries.at(-1).isIntersecting && this._hasOlder && !this._request && !this._error) {
        this._load(this._drives.length + PAGE);
      }
    }, { root: this._scroll, rootMargin: "200px" });
  }

  setConfig(config) {
    if (!config.entity?.startsWith("calendar.")) {
      throw new Error("Set entity to the drives calendar of Comma Telemetry");
    }
    if (config.entity !== this._config?.entity) this._reset();
    this._config = config;
    this._heading.textContent = config.title ?? "";
    this._heading.hidden = !config.title;
    this._updateSized();
    this._update();
  }

  /** Home Assistant sets this on every state change of any entity, so it has to be cheap. */
  set hass(hass) {
    this._hass = hass;
    this._update();
  }

  /** "grid" in a sections view, where a card with a number of rows gets a height to fill. */
  set layout(layout) {
    this._layout = layout;
    this._updateSized();
  }

  getCardSize() {
    return 8;
  }

  getGridOptions() {
    return GRID;
  }

  get _hasOlder() {
    return this._drives.length < this._total;
  }

  _reset() {
    this._drives = [];
    this._total = 0;
    this._credit = null; // who to credit for the place names, if any
    this._rows = new Map();
    this._shown = undefined;
    this._request = undefined;
    this._error = undefined;
  }

  _updateSized() {
    const rows = this._config?.grid_options?.rows ?? GRID.rows;
    this.toggleAttribute("sized", this._layout === "grid" && typeof rows === "number");
  }

  _update() {
    if (!this._config || !this._hass) return;
    const { states, locale, config } = this._hass;
    // A new drive, a restart and a reconnect each give the calendar a new state object.
    const shown = [
      states[this._config.entity],
      locale.language, locale.time_format, locale.time_zone, config.time_zone, config.unit_system.length,
    ];
    if (this._shown && shown.every((value, index) => value === this._shown[index])) return;
    this._shown = shown;
    if (shown[0] && shown[0].state !== "unavailable") {
      this._load(Math.max(PAGE, this._drives.length));
    } else {
      this._request = undefined;
      this._render();
    }
  }

  async _load(limit) {
    const request = { limit };
    this._request = request;
    this._error = undefined;
    this._render();
    try {
      const { drives, total, credit } = await this._hass.callWS({
        type: "comma_telemetry/latest_drives", entity_id: this._config.entity, limit,
      });
      if (request !== this._request) return; // a later request has replaced this one
      this._drives = drives;
      this._total = total;
      this._credit = credit;
    } catch (error) {
      if (request !== this._request) return;
      console.error(`${TAG}: loading the drives failed`, error);
      this._error = request;
    }
    this._request = undefined;
    this._render();
  }

  _render() {
    const formatDates = dateFormatter(this._hass);
    const rows = new Map();
    for (const drive of this._drives) {
      const { day, time } = formatDates(new Date(drive.start), new Date(drive.end));
      const dayKey = `day ${day}`;
      if (!rows.has(dayKey)) rows.set(dayKey, this._rows.get(dayKey) ?? { node: dayRow(day) });
      const content = JSON.stringify([drive, time]);
      let row = this._rows.get(drive.id);
      if (row?.content !== content) {
        const open = row?.node.firstChild.open ?? false;
        row = { content, node: driveRow(drive, time) };
        row.node.firstChild.open = open;
      }
      rows.set(drive.id, row);
    }
    this._rows = rows;

    // Leave rows that stay where they are, to keep the scroll position and the focus.
    let next = this._list.firstChild;
    for (const { node } of rows.values()) {
      if (node === next) next = next.nextSibling;
      else this._list.insertBefore(node, next);
    }
    while (next) {
      const gone = next;
      next = next.nextSibling;
      gone.remove();
    }

    this._creditLine.hidden = !this._credit;
    this._creditLine.replaceChildren(...(this._credit ? [link(this._credit)] : []));
    this._status.replaceChildren(...this._statusContent());
    // Observing again reports the current position, in case one page did not fill the card.
    // Reports from before this change no longer count.
    this._end.takeRecords();
    this._end.unobserve(this._status);
    this._end.observe(this._status);
  }

  _statusContent() {
    const calendar = this._hass.states[this._config.entity];
    if (this._error) {
      const retry = element("button", { type: "button" }, "Try again");
      const { limit } = this._error;
      retry.addEventListener("click", () => this._load(limit));
      return ["The drives didn't load. ", retry];
    }
    if (this._hasOlder || (this._request && !this._drives.length)) return ["Loading…"];
    if (this._drives.length) return [];
    if (!calendar) return [`${this._config.entity} doesn't exist.`];
    if (calendar.state === "unavailable") return ["The drives calendar is unavailable."];
    return ["No drives yet. A drive appears here after it ends."];
  }
}

if (!customElements.get(TAG)) {
  customElements.define(TAG, LatestDrivesCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: TAG,
    name: "Comma Telemetry: latest drives",
    description: "A scrollable list of your drives, newest first.",
    preview: true,
    documentationURL: "https://github.com/JBassett/comma-telemetry#what-you-get",
  });
}
