// ns_trains: a departure board that stays true between refreshes.
//
// Times are clock times, never countdowns: an e-ink panel may hold a frame for
// an hour. Trouble on the route is an inverted block above the trains so it
// reads across a room in greyscale; anything else nearby is a single line.
//
//   xs / sm  next train you can catch
//   md / lg  as many trains as fit, plus disruptions

const TZ = "Europe/Amsterdam";
const NEARBY_MAX = { md: 1, lg: 2 };

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

// NS's own short form, for cells too narrow for the full names.
const shortName = (name) => String(name ?? "").replace(/ Centraal$/, " C.");

const icon = (name) => `<i class="ph-bold ph-${name}"></i>`;

const HOUR_MS = 3600 * 1000;

// As short as it can be without ambiguity: "10:30" today or in the coming
// hours, "Tue 10:30" within a week, "5 Jan" after that.
export function when(iso, today, locale, now = Date.now()) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const time = new Intl.DateTimeFormat("nl", {
    hour: "2-digit", minute: "2-digit", timeZone: TZ,
  }).format(date);
  const day = new Intl.DateTimeFormat("en-CA", {
    year: "numeric", month: "2-digit", day: "2-digit", timeZone: TZ,
  }).format(date);
  const ahead = date.getTime() - now;
  if (day === today || (ahead > 0 && ahead < 12 * HOUR_MS)) return time;
  if (ahead > 0 && ahead < 6 * 24 * HOUR_MS) {
    const weekday = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: TZ }).format(date);
    return `${weekday} ${time}`;
  }
  return new Intl.DateTimeFormat(locale, {
    day: "numeric", month: "short", timeZone: TZ,
  }).format(date);
}

function period(alert, data, t, locale) {
  if (alert.active) {
    return alert.end ? `${t("until", "until")} ${when(alert.end, data.today, locale)}` : "";
  }
  if (!alert.start || new Date(alert.start) <= new Date()) return "";
  const from = `${t("from", "from")} ${when(alert.start, data.today, locale)}`;
  return alert.end ? `${from} ${t("until", "until")} ${when(alert.end, data.today, locale)}` : from;
}

// In a narrow cell the time leads the text: beside the title it would cut the
// title off, and on its own line it would cost a train.
function banner(alert, data, t, locale, narrow) {
  const time = period(alert, data, t, locale);
  const glyph = alert.kind === "maintenance" ? "barricade" : "warning";
  return `
    <div class="ns-banner${alert.active ? "" : " is-planned"}">
      <div class="ns-banner-head">
        <span class="ns-banner-title">${icon(glyph)}<b>${escapeHtml(alert.title)}</b></span>
        ${time && !narrow ? `<span class="ns-until">${escapeHtml(time)}</span>` : ""}
      </div>
      ${alert.text || (time && narrow) ? `<div class="ns-banner-text">${time && narrow ? `<b>${escapeHtml(time)}</b> ` : ""}${escapeHtml(alert.text)}</div>` : ""}
    </div>`;
}

function notice(alert, data, t, locale, hidden) {
  const time = period(alert, data, t, locale);
  const glyph = alert.kind === "maintenance" ? "barricade" : "warning";
  return `
    <div class="ns-notice">
      ${icon(glyph)}
      <span class="ns-notice-text"><b>${escapeHtml(alert.title)}</b> ${escapeHtml(alert.text)}</span>
      ${time ? `<span class="ns-until">${escapeHtml(time)}</span>` : ""}
      ${hidden > 0 ? `<span class="ns-more">+${hidden} ${escapeHtml(t("more", "more"))}</span>` : ""}
    </div>`;
}

function platform(train, t, short) {
  if (!train.track) return "";
  const word = short ? t("platform_abbr", "Pl.") : t("platform", "Platform");
  return `<span class="ns-track${train.track_changed ? " is-changed" : ""}">${escapeHtml(word)} ${escapeHtml(train.track)}</span>`;
}

// On a station board the destination says which train it is. The first stops
// follow, unless NS has something to say about this train.
function boardRow(train, t, roomy) {
  const via = train.message || (train.via.length ? `${t("via", "via")} ${train.via.slice(0, 2).join(", ")}` : "");
  const right = train.cancelled
    ? `<span class="ns-off">${escapeHtml(t("cancelled", "Cancelled"))}</span>`
    : platform(train, t, !roomy);
  return `
    <div class="ns-row is-board${roomy ? " is-roomy" : ""}${train.cancelled ? " is-off" : ""}">
      <span class="ns-time">${escapeHtml(train.time)}</span>
      <span class="ns-delay">${!train.cancelled && train.delay ? `+${Number(train.delay)}` : ""}</span>
      <span class="ns-to"><b>${escapeHtml(train.direction)}</b>${roomy ? ` ${escapeHtml(via)}` : ""}</span>
      ${roomy ? `<span class="ns-kind">${escapeHtml(train.bus ? t("bus", "Bus") : train.category)}</span>` : ""}
      ${right}
    </div>`;
}

function trainRow(train, t, short) {
  const off = train.cancelled || train.missed;
  const changes = train.changes
    ? `${train.changes} ${train.changes === 1 ? t("change", "change") : t("changes", "changes")}`
    : "";
  const kind = train.bus ? t("bus", "Bus") : train.category;
  const right = off
    ? `<span class="ns-off">${escapeHtml(train.cancelled ? t("cancelled", "Cancelled") : t("missed", "Connection missed"))}</span>`
    : platform(train, t, short);
  return `
    <div class="ns-row${off ? " is-off" : ""}">
      <span class="ns-time">${escapeHtml(train.time)}</span>
      <span class="ns-delay">${!off && train.delay ? `+${Number(train.delay)}` : ""}</span>
      <span class="ns-kind">${escapeHtml([kind, changes].filter(Boolean).join(", "))}</span>
      ${right}
    </div>`;
}

function hero(data, size, t) {
  const trains = data.trains;
  const next = trains.find((x) => !x.cancelled && !x.missed);
  const trouble = data.alerts.some((a) => a.active && a.scope === "route");
  if (!next) {
    return `<div class="ns-hero">${icon(trouble ? "warning" : "train")}
      <p>${escapeHtml(trains.length ? t("cancelled", "Cancelled") : data.trains_error || t("no_trains", "No trains found"))}</p></div>`;
  }
  const later = trains.filter((x) => x !== next && !x.cancelled && !x.missed && x.departs > next.departs)
    .slice(0, 2).map((x) => escapeHtml(x.delay ? `${x.time} +${Number(x.delay)}` : x.time)).join(" · ");
  // On a station board a time means little without the destination, and the
  // trains after it go elsewhere.
  const to = data.board ? `<div class="ns-hero-to">${escapeHtml(size === "xs" ? shortName(next.direction) : next.direction)}</div>` : "";
  const late = next.delay ? `<span class="ns-delay">+${Number(next.delay)}</span>` : "";
  return `
    <div class="ns-hero">
      <div class="ns-hero-time">${escapeHtml(next.time)}${size === "sm" ? late : ""}</div>
      ${to}
      <div class="ns-hero-sub">${size === "xs" ? late : ""}${trouble ? icon("warning") : ""}${platform(next, t, size === "xs")}</div>
      ${size === "sm" && later && !data.board ? `<div class="ns-hero-later">${escapeHtml(t("then", "then"))} ${later}</div>` : ""}
    </div>`;
}

const STYLE = `
  .w-title h3 { text-transform: none; font-size: 1em; letter-spacing: normal; }
  .w-title.is-narrow h3 { font-size: 0.9em; }
  .w-title-meta { white-space: nowrap; letter-spacing: normal; }
  .ns-body { gap: var(--space-2); overflow: hidden; }

  .ns-banner {
    flex: 0 0 auto;
    padding: var(--space-2) var(--space-3);
    background: var(--accent-1);
    color: var(--on-accent);
    border-radius: var(--radius-0);
  }
  /* The time moves to its own line when it does not fit beside the title. */
  .ns-banner-head { display: flex; flex-wrap: wrap; align-items: center; column-gap: var(--space-3); font-size: 1.1em; }
  .ns-banner-title { display: flex; align-items: center; gap: var(--space-2); min-width: 0; max-width: 100%; }
  .ns-banner.is-planned { background: var(--surface-sunken); color: var(--text-primary); }
  .ns-banner-head b {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: var(--fw-black);
  }
  .ns-banner-text {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    overflow: hidden;
    line-height: 1.25;
  }
  /* Low cells keep room for trains under the banner. */
  .ns-body:not(.is-tall) .ns-banner-text { -webkit-line-clamp: 1; }
  .ns-body.is-compact { margin-top: -0.8em; }
  .ns-until { margin-left: auto; flex: 0 0 auto; font-weight: var(--fw-bold); white-space: nowrap; }

  .ns-notice {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    gap: var(--space-2);
    font-size: 0.85em;
    color: var(--text-primary);
  }
  .ns-notice-text { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ns-more { flex: 0 0 auto; color: var(--text-secondary); white-space: nowrap; }
  .ns-notice.is-quiet { color: var(--text-secondary); }

  /* Rows wrap into a column that is either visible (wide cells) or clipped
     away, so a row is always shown whole or not at all. */
  .ns-rows {
    flex: 1 1 0;
    min-height: 0;
    display: flex;
    flex-flow: column wrap;
    align-content: flex-start;
    overflow: hidden;
  }
  .ns-row {
    width: 100%;
    display: grid;
    grid-template-columns: 3.7em 2em minmax(0, 1fr) auto;
    align-items: baseline;
    gap: var(--space-2);
    padding: 0.2em 0;
    line-height: 1.25;
  }
  .ns-rows.is-wide .ns-row { width: 50%; padding-right: var(--space-5); }
  .ns-time {
    font-size: 1.25em;
    font-weight: var(--fw-black);
    font-variant-numeric: tabular-nums;
  }
  .ns-delay { font-weight: var(--fw-black); font-variant-numeric: tabular-nums; }
  .ns-kind { color: var(--text-secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ns-row.is-roomy { grid-template-columns: 3.7em 2em minmax(0, 1fr) 5em 6em; }
  .ns-row.is-roomy { padding: 0.08em 0; line-height: 1.15; }
  .is-roomy > :last-child { justify-self: end; }
  .ns-to { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ns-to b { font-size: 1.1em; font-weight: var(--fw-black); margin-right: 0.4em; }
  .ns-track { font-weight: var(--fw-bold); white-space: nowrap; }
  .ns-track.is-changed, .ns-off {
    padding: 0 0.4em;
    background: var(--text-primary);
    color: var(--on-accent);
    border-radius: var(--radius-0);
    font-weight: var(--fw-bold);
    white-space: nowrap;
  }
  .is-off .ns-time { text-decoration: line-through; font-weight: var(--fw-medium); }

  .ns-hero {
    flex: 1 1 auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--space-1);
    text-align: center;
  }
  .ns-hero p { margin: 0; }
  .ns-hero-time {
    font-size: clamp(2em, 24cqmin, 6em);
    font-weight: var(--fw-black);
    line-height: 1.05;
    font-variant-numeric: tabular-nums;
  }
  .ns-hero-time .ns-delay { font-size: 0.45em; margin-left: 0.25em; }
  .ns-hero-sub { display: flex; align-items: center; gap: var(--space-2); }
  .ns-hero-to {
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: var(--fw-bold);
  }
  .ns-hero-later { color: var(--text-secondary); font-variant-numeric: tabular-nums; }
`;

export default function render(shadow, ctx) {
  const t = ctx?.t || ((key, fallback) => fallback ?? key);
  const locale = ctx?.locale || "en";
  const size = ctx?.cell?.size || "md";
  const options = ctx?.cell?.options || {};
  const data = ctx?.data ?? {};
  const width = Number(ctx?.cell?.w) || 0;
  // Whether a full banner leaves room for trains.
  const tall = (Number(ctx?.cell?.h) || 0) >= 500;
  // A wide but low station board: every line counts, so it spends them on trains.
  const roomy = width >= 700;
  const compact = Boolean(data.board) && roomy && !tall && size !== "xs" && size !== "sm";
  const shell = (title, meta, body) => {
    shadow.innerHTML = `
      <link rel="stylesheet" href="/static/style/spectra-widgets.css">
      <style>${STYLE}</style>
      <div class="w" data-widget="ns_trains">
        ${title ? `<div class="w-title${width < 1000 ? " is-narrow" : ""}">${icon("train")}<h3>${escapeHtml(title)}</h3>${meta ? `<span class="w-title-meta">${escapeHtml(meta)}</span>` : ""}</div>` : ""}
        <div class="w-body ns-body is-${size}${tall ? " is-tall" : ""}${compact ? " is-compact" : ""}">${body}</div>
      </div>`;
  };

  if (data.error || !Array.isArray(data.trains)) {
    shell(t("trains", "Trains"), "", `<p class="u-muted">${escapeHtml(data.error || t("no_trains", "No trains found"))}</p>`);
    return;
  }

  const name = width >= 1000 ? String : shortName;
  const title = options.title || (data.board
    ? `${t("departures_from", "Departures from")} ${name(data.from)}`
    : `${name(data.from)} → ${name(data.to)}`);
  const asOf = `${t("as_of", "as of")} ${data.now}`;
  const meta = data.sample
    ? t("sample", "Sample data")
    : data.stale ? `${t("old_data", "Old data")}, ${asOf}` : asOf;

  if (size === "xs" || size === "sm") {
    // A tiny tile has no room for the title, but must still own up to
    // showing sample or old data.
    const flagged = data.sample || data.stale;
    shell(size === "xs" ? (flagged ? meta : "") : title, size === "sm" && flagged ? meta : "", hero(data, size, t));
    return;
  }

  const wide = width > 1.9 * (Number(ctx?.cell?.h) || 1);
  // A wide station board has room in its title bar to say that all is well,
  // which leaves the line at the bottom for another train.
  const quiet = data.alerts_ok && !data.alerts.length;
  const quietInTitle = quiet && data.board && roomy;
  const main = data.alerts.filter((a) => a.scope === "route" && (a.active || a.kind === "maintenance"));
  const lead = main[0];
  const rest = data.alerts.filter((a) => a !== lead);
  const shown = NEARBY_MAX[size] ?? 2;
  const hidden = rest.length - shown;

  let status = "";
  if (!data.alerts_ok) {
    status = `<div class="ns-notice">${icon("question")}<span class="ns-notice-text">${escapeHtml(t("unknown_disruptions", "Disruption info unavailable"))}</span></div>`;
  } else if (quiet && !quietInTitle) {
    status = `<div class="ns-notice is-quiet">${icon("check-circle")}<span class="ns-notice-text">${escapeHtml(t("no_disruptions", "No disruptions around"))} ${escapeHtml(data.from)}</span></div>`;
  }

  // A medium cell or a low board fits a few rows under a banner: spend them on
  // trains that run.
  const running = data.trains.filter((x) => !x.cancelled && !x.missed);
  const listed = (size === "md" || compact) && lead && running.length ? running : data.trains;
  const trains = listed.length
    ? `<div class="ns-rows${wide && !data.board ? " is-wide" : ""}">${listed.map((x) => (data.board ? boardRow(x, t, roomy) : trainRow(x, t, width < 560))).join("")}</div>`
    : `<div class="ns-rows"><p class="u-muted">${escapeHtml(data.trains_error || t("no_trains", "No trains found"))}</p></div>`;

  shell(title, quietInTitle ? `${t("all_clear", "No disruptions")} · ${meta}` : meta, `
    ${lead ? banner(lead, data, t, locale, !wide || width < 1000) : ""}
    ${trains}
    ${rest.slice(0, shown).map((a, i) => notice(a, data, t, locale, i === shown - 1 ? hidden : 0)).join("")}
    ${status}`);
}
