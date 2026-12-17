const calendarYear = document.querySelector("#calendar-year");
const calendarCountry = document.querySelector("#calendar-country");
const calendarTheme = document.querySelector("#calendar-theme");
const calendarDays = document.querySelector("#calendar-days");
const calendarLabels = {"C":"已有资料","N":"无匹配","U":"上游缺失","E":"采集异常","P":"待采集","L":"历史源待接入"};
let calendarData = null;
let calendarRequest = 0;

function calendarEscape(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[character]);
}

async function loadCalendarYear() {
  const request = ++calendarRequest;
  const year = calendarYear.value;
  calendarDays.innerHTML = '<tr><td colspan="4">正在读取逐日覆盖数据</td></tr>';
  const response = await fetch(`data/calendar/${year}.json.gz`, {cache:"no-cache"});
  if (!response.ok) throw new Error("calendar unavailable");
  const data = "DecompressionStream" in window
    ? await new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).json()
    : await (await fetch(`data/calendar/${year}.json`, {cache:"no-cache"})).json();
  if (request === calendarRequest) calendarData = data;
}

function renderCalendar() {
  if (!calendarData) return;
  const country = calendarData.countries.find((item) => item.code === calendarCountry.value);
  if (!country) return;
  const entries = country.themes[calendarTheme.value];
  const summary = {C:0,N:0,U:0,P:0,L:0,E:0};
  for (const [status] of entries) summary[status] += 1;
  document.querySelector("#calendar-present").textContent = summary.C.toLocaleString("zh-CN");
  document.querySelector("#calendar-empty").textContent = summary.N.toLocaleString("zh-CN");
  document.querySelector("#calendar-missing").textContent = summary.U.toLocaleString("zh-CN");
  document.querySelector("#calendar-pending").textContent = (summary.P + summary.L).toLocaleString("zh-CN");
  calendarDays.innerHTML = calendarData.days.map((day, index) => {
    const [status, count] = entries[index];
    const href = `events.html?country=${calendarCountry.value}&date=${day}`;
    return `<tr><td>${calendarEscape(day)}</td><td><span class="run-status run-${status === "C" ? "complete" : status === "U" ? "source_unavailable" : status === "E" ? "error" : "pending"}">${calendarEscape(calendarLabels[status])}</span></td><td>${count.toLocaleString("zh-CN")}</td><td>${status === "C" ? `<a class="text-link" href="${href}">查看当日事件 →</a>` : "—"}</td></tr>`;
  }).reverse().join("");
  const search = new URLSearchParams({year:calendarData.year,country:country.code,theme:calendarTheme.value});
  history.replaceState(null,"",`${location.pathname}?${search}`);
}

for (const field of [calendarYear, calendarCountry, calendarTheme]) field.addEventListener("change", async () => {
  if (field === calendarYear) {
    try { await loadCalendarYear(); } catch { calendarDays.innerHTML = '<tr><td colspan="4">数据读取失败，请稍后重试</td></tr>'; }
  }
  renderCalendar();
});

const calendarParams = new URLSearchParams(location.search);
for (const key of ["year","country","theme"]) {
  const value = calendarParams.get(key);
  const field = document.querySelector(`#calendar-${key}`);
  if (value && [...field.options].some((option) => option.value === value)) field.value = value;
}
loadCalendarYear().then(renderCalendar).catch(() => { calendarDays.innerHTML = '<tr><td colspan="4">数据读取失败，请稍后重试</td></tr>'; });
