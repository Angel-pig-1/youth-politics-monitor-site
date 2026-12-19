const eventForm = document.querySelector("#event-filters");
const eventList = document.querySelector("#event-list");
const eventTotal = document.querySelector("#event-total");
const eventPage = document.querySelector("#event-page");
const eventPagination = document.querySelector("#event-pagination");
const eventExport = document.querySelector("#event-export");
let eventRecords = [];
let filteredEvents = [];
let filteredSourceCount = 0;
let currentEventPage = 1;
const eventPageSize = 20;

function escapeEventHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[character]);
}

function safeEventUrl(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? escapeEventHtml(url.href) : "#";
  } catch { return "#"; }
}

function eventFilters() {
  return Object.fromEntries(new FormData(eventForm).entries());
}

function filterEventRecords() {
  const filters = eventFilters();
  const q = filters.q.trim().toLocaleLowerCase();
  const matched = eventRecords.filter((event) => {
    const text = `${event.title} ${event.summary} ${event.source} ${event.country_name}`.toLocaleLowerCase();
    return (!q || text.includes(q)) && (!filters.country || event.countries.includes(filters.country)) && (!filters.issue || event.issues.includes(filters.issue)) && (!filters.year || event.date.startsWith(filters.year)) && (!filters.date || event.date === filters.date);
  });
  filteredSourceCount = matched.length;
  const groups = new Map();
  for (const event of matched) {
    const key = `${event.title}\n${event.summary}`;
    if (!groups.has(key)) groups.set(key, {...event, members: [event]});
    else groups.get(key).members.push(event);
  }
  filteredEvents = Array.from(groups.values());
  currentEventPage = 1;
  const search = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
  history.replaceState(null, "", `${location.pathname}${search.size ? `?${search}` : ""}`);
  renderEvents();
}

function csvEventCell(value) {
  let text = String(value ?? "");
  if (/^[\t\r\n]/.test(text) || /^\s*[=+\-@]/.test(text)) text = `'${text}`;
  return `"${text.replaceAll('"', '""')}"`;
}

function exportFilteredEvents() {
  const header = ["event_date", "country_code", "country_name", "title_zh", "summary_zh", "issues", "source_url"];
  const rows = filteredEvents.flatMap((group) => group.members.map((event) => [event.date, event.country, event.country_name, event.title, event.summary, event.issues.join("|"), event.source]));
  const content = "\ufeff" + [header, ...rows].map((row) => row.map(csvEventCell).join(",")).join("\r\n");
  const url = URL.createObjectURL(new Blob([content], {type:"text/csv;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "event-archive.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderEvents() {
  const pages = Math.max(Math.ceil(filteredEvents.length / eventPageSize), 1);
  currentEventPage = Math.min(currentEventPage, pages);
  const start = (currentEventPage - 1) * eventPageSize;
  const items = filteredEvents.slice(start, start + eventPageSize);
  eventTotal.textContent = filteredSourceCount.toLocaleString("zh-CN");
  eventPage.textContent = `第 ${currentEventPage} / ${pages} 页 · 原文简述 ${eventRecords.filter((event) => event.enriched).length.toLocaleString("zh-CN")}`;
  eventList.innerHTML = items.length ? items.map((event) => {
    const source = safeEventUrl(event.source);
    return `<article><div class="candidate-event-meta"><span>${escapeEventHtml(event.date.replaceAll("-", "."))}</span><span>${escapeEventHtml(event.issues.join(" · "))}</span><span>${escapeEventHtml(event.location || `${event.country_name}关联`)}</span><strong>${event.members.length > 1 ? `公开资料 · 同文${event.members.length}源` : "公开资料"}</strong></div><a href="${source}" target="_blank" rel="noreferrer" class="article-title">${escapeEventHtml(event.title)}</a><p>${escapeEventHtml(event.summary)}</p><div class="candidate-analysis"><strong>自动研判</strong><p>${escapeEventHtml(event.analysis)}</p></div><a href="${source}" target="_blank" rel="noreferrer" class="text-link">查看原始资料 →</a></article>`;
  }).join("") : '<div class="empty-state"><h2>当前条件下没有记录</h2></div>';
  eventPagination.innerHTML = `${currentEventPage > 1 ? '<button class="button button-light" data-page="previous">← 上一页</button>' : ""}<span>${currentEventPage} / ${pages}</span>${currentEventPage < pages ? '<button class="button button-light" data-page="next">下一页 →</button>' : ""}`;
}

eventForm.addEventListener("submit", (event) => { event.preventDefault(); filterEventRecords(); });
eventPagination.addEventListener("click", (event) => {
  const direction = event.target.closest("button")?.dataset.page;
  if (!direction) return;
  currentEventPage += direction === "next" ? 1 : -1;
  renderEvents();
  window.scrollTo({top:0,behavior:"smooth"});
});
eventExport.addEventListener("click", (event) => { event.preventDefault(); exportFilteredEvents(); });

const initialEventParams = new URLSearchParams(location.search);
for (const [key, value] of initialEventParams) {
  const field = eventForm.elements.namedItem(key);
  if (field) field.value = value;
}

function loadEventJson(path) {
  return fetch(`${path}.gz`, {cache:"no-cache"}).then((response) => {
    if (!response.ok || !("DecompressionStream" in window)) throw new Error("gzip unavailable");
    return new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).json();
  }).catch(() => fetch(`${path}.json`, {cache:"no-cache"}).then((response) => {
    if (!response.ok) throw new Error("event data unavailable");
    return response.json();
  }));
}

function loadEventRecords() {
  return fetch("data/events-chunks.json", {cache:"no-cache"}).then((response) => {
    if (!response.ok) throw new Error("event chunk index unavailable");
    return response.json();
  }).then((index) => Promise.all(index.chunks.map((chunk) => loadEventJson(`data/events/chunks/${chunk}`))).then((chunks) => chunks.flat()))
    .catch(() => fetch("data/events-index.json", {cache:"no-cache"}).then((response) => response.json())
      .then((index) => Promise.all(index.years.map((year) => loadEventJson(`data/events/${year}`))).then((chunks) => chunks.flat()))
      .catch(() => loadEventJson("data/events")));
}

loadEventRecords().then((records) => {
  return fetch("data/enrichment.json", {cache:"no-cache"}).then((response) => response.ok ? response.json() : {}).catch(() => ({})).then((overrides) => {
    eventRecords = records.map((event) => {
      const original = overrides[event.id];
      return original ? {...event, title:original.title_zh, summary:original.summary_zh, analysis:original.analysis, location:original.location_zh || `${event.country_name}关联`, enriched:true} : event;
    });
    filterEventRecords();
  });
}).catch(() => {
  eventList.innerHTML = '<div class="empty-state"><h2>事件数据读取失败</h2><p>请刷新页面重试。</p></div>';
});
