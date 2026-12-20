const eventForm = document.querySelector("#event-filters");
const eventList = document.querySelector("#event-list");
const eventTotal = document.querySelector("#event-total");
const eventPage = document.querySelector("#event-page");
const eventPagination = document.querySelector("#event-pagination");
const eventExport = document.querySelector("#event-export");
let eventRecords = [];
let filteredEvents = [];
let filteredSourceCount = 0;
let enrichedEventCount = 0;
let currentEventPage = 1;
let eventManifest;
let eventLoadRequest = 0;
const eventPageSize = 20;
const eventJsonCache = new Map();

function isEnrichedEvent(event) {
  if (event.enriched) return true;
  const summary = event.summary || "";
  return summary.length > 10;
}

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
  eventPage.textContent = `第 ${currentEventPage} / ${pages} 页 · 原文简述 ${enrichedEventCount.toLocaleString("zh-CN")}`;
  eventList.innerHTML = items.length ? items.map((event) => {
    const source = safeEventUrl(event.source);
    return `<article><div class="candidate-event-meta"><span>${escapeEventHtml(event.date.replaceAll("-", "."))}</span><span>${escapeEventHtml(event.issues.join(" · "))}</span><span>${escapeEventHtml(event.location || `${event.country_name}关联`)}</span><strong>${event.members.length > 1 ? `公开资料 · 同文${event.members.length}源` : "公开资料"}</strong></div><a href="${source}" target="_blank" rel="noreferrer" class="article-title">${escapeEventHtml(event.title)}</a><p>${escapeEventHtml(event.summary)}</p><div class="candidate-analysis"><strong>自动研判</strong><p>${escapeEventHtml(event.analysis)}</p></div><a href="${source}" target="_blank" rel="noreferrer" class="text-link">查看原始资料 →</a></article>`;
  }).join("") : '<div class="empty-state"><h2>当前条件下没有记录</h2></div>';
  eventPagination.innerHTML = `${currentEventPage > 1 ? '<button class="button button-light" data-page="previous">← 上一页</button>' : ""}<span>${currentEventPage} / ${pages}</span>${currentEventPage < pages ? '<button class="button button-light" data-page="next">下一页 →</button>' : ""}`;
}

function showEventError() {
  if (eventRecords.length) {
    renderEvents();
    return;
  }
  eventList.innerHTML = '<div class="empty-state"><h2>事件数据读取失败</h2><p>请刷新页面重试。</p></div>';
  eventPagination.innerHTML = "";
}

function loadEventJson(path) {
  if (!eventJsonCache.has(path)) {
    const request = fetch(`${path}.json.gz`, {cache:"force-cache"}).then((response) => {
      if (!response.ok || !("DecompressionStream" in window)) throw new Error("gzip unavailable");
      return new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).json();
    }).catch(() => fetch(`${path}.json`, {cache:"force-cache"}).then((response) => {
      if (!response.ok) throw new Error("event data unavailable");
      return response.json();
    }).catch(() => []));
    eventJsonCache.set(path, request);
    request.catch(() => {
      if (eventJsonCache.get(path) === request) eventJsonCache.delete(path);
    });
  }
  return eventJsonCache.get(path);
}

async function loadEventChunks(paths, request) {
  const records = [];
  let failures = 0;
  for (let offset = 0; offset < paths.length; offset += 6) {
    if (request !== eventLoadRequest) return null;
    const chunks = await Promise.all(paths.slice(offset, offset + 6).map(loadEventJson));
    for (const chunk of chunks) {
      if (Array.isArray(chunk)) records.push(...chunk);
      else failures += 1;
    }
    if (request === eventLoadRequest) {
      const totalSoFar = eventRecords.length + records.length;
      eventTotal.textContent = totalSoFar.toLocaleString("zh-CN");
      eventPage.textContent = `正在载入全量档案 ${Math.min(100, Math.round(((offset + 6) / paths.length) * 100))}%`;
    }
  }
  return {records, failures};
}

function targetedEventPath(filters) {
  const year = filters.year || filters.date.slice(0, 4);
  const country = eventManifest.countries[filters.country];
  if (filters.country && !country) return {empty:true};
  if (country && year) {
    if (country.years[year]) return {path: country.years[year]};
    if (country.all) return {path: country.all};
    return {empty: true};
  }
  if (country) return {path:country.all, empty:!country.all};
  if (year) return {path:eventManifest.years[year], empty:!eventManifest.years[year]};
  return {empty:false};
}

async function loadEventRecords() {
  const request = ++eventLoadRequest;
  eventTotal.textContent = "读取中";
  eventPage.textContent = "";
  eventPagination.innerHTML = "";
  eventList.innerHTML = '<div class="loading-state"><span class="loading-line"></span><p>正在读取事件数据库</p></div>';
  if (!eventManifest) {
    const response = await fetch("data/events-fast.json", {cache:"force-cache"});
    if (!response.ok) throw new Error("event fast index unavailable");
    const manifest = await response.json();
    if (request !== eventLoadRequest) return;
    eventManifest = manifest;
  }
  const filters = eventFilters();
  const target = targetedEventPath(filters);
  if (target.empty) {
    eventRecords = [];
    enrichedEventCount = 0;
    filterEventRecords();
    return;
  }
  if (target.path) {
    const records = await loadEventJson(target.path);
    if (request !== eventLoadRequest) return;
    eventRecords = [...records];
    enrichedEventCount = eventRecords.filter(isEnrichedEvent).length;
    filterEventRecords();
    return;
  }
  const latestPath = eventManifest.latest;
  const latest = await loadEventJson(latestPath);
  if (request !== eventLoadRequest) return;
  eventRecords = Array.isArray(latest) ? [...latest] : [];
  enrichedEventCount = eventRecords.filter(isEnrichedEvent).length;
  filterEventRecords();
  const remaining = eventManifest.chunks.filter((path) => path !== latestPath);
  const rest = await loadEventChunks(remaining, request);
  if (rest === null || request !== eventLoadRequest) return;
  eventRecords = eventRecords.concat(rest.records);
  enrichedEventCount = eventRecords.filter(isEnrichedEvent).length;
  filterEventRecords();
  if (rest.failures > 0) {
    eventPage.textContent += ` · ${rest.failures} 个分块加载失败`;
  }
}

eventForm.addEventListener("submit", (event) => {
  event.preventDefault();
  loadEventRecords().catch(showEventError);
});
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

loadEventRecords().catch(showEventError);
