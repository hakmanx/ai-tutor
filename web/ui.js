"use strict";
const $ = id => document.getElementById(id);
let session, resource, current, busy = false, report, lastSync;
const operations = {
  control_open:"Начало контрольной", control_key:"Запрос ключа", control_draft:"Сохранение черновика",
  school_import:"Импорт задания", school_deadline:"Получен новый срок",
  privacy_probe:"Проверка защиты данных",
  export:"Подготовить выгрузку",
  start:"Начало сценария", reset:"Начать заново", denied:"Отказ в доступе или действии",
  ai_offline:"Отключить имитатор", ai_mock:"Включить имитатор", ai_invalid:"Неверный формат",
  ai_unknown:"Неизвестный источник", ai_budget:"Лимит расходов", attempt:"Ответ на задание",
  hint:"Подсказка", pause:"Перерыв", resume:"Продолжить", diagram:"Другое объяснение",
  finish:"Завершить занятие", help:"Позвать взрослого", original:"Просмотр оригинала",
  repeat:"Повтор расчёта", ocr_fault:"Сбой распознавания", confirm_minus:"Сверка знака",
  request:"Запрос данных", accept:"Принять замечание", reject:"Отклонить замечание",
  ack:"Принять в работу", gap:"Пропуск замера", start_gap:"Серия с пропуском",
  offline:"Отключение связи", restore:"Возврат связи", smoke:"Сигнал дыма",
  motion:"Движение через 8 секунд", late_motion:"Позднее движение", duplicate:"Повтор сигнала",
  normal:"Нормализация", verify:"Проверка владельца", close:"Закрытие", details:"События",
  false_alarm:"Отметка ложной тревоги", wait:"Пропуск времени", receipt:"Квитанция",
  error:"Ошибка доставки", unknown:"Нет ответа о доставке", revoke:"Отзыв сеанса",
  next:"Следующий шаг", back:"Возврат к карточке"
};
function lessonDrawing(view) {
  const match = /В полоске (\d+) равных клеток, закрашено (\d+)/.exec(view.summary);
  const strip = $("strip");
  strip.hidden = !match;
  $("picture").hidden = Boolean(match);
  if (!match) return;
  const [total, filled] = match.slice(1).map(Number);
  strip.replaceChildren(...Array.from({length:total}, (_, i) => {
    const cell = document.createElement("span");
    if (i < filled) cell.className = "shaded";
    return cell;
  }));
}
function node(tag, value) {
  const item = document.createElement(tag);
  item.textContent = value;
  return item;
}
function pairs(id, items, label, value) {
  $(id).replaceChildren(...items.map(([a, b]) => {
    const row = document.createElement("div");
    row.append(node(label, a), node(value, b));
    return row;
  }));
}
function date(iso) {
  return new Date(iso).toLocaleString("ru-RU", {timeZoneName:"short"});
}
function tab(id) {
  for (const button of document.querySelectorAll("[data-tab]")) {
    const active = button.dataset.tab === id;
    button.setAttribute("aria-pressed", active);
    $(button.dataset.tab).hidden = !active;
  }
}
function drawSchool(school) {
  const {assignment, actions, sync} = school;
  $("school-actions").replaceChildren(...actions.map(([action, label], index) => {
    const button = node("button", label);
    button.dataset.action = action;
    button.className = index === actions.length - 1 ? "primary" : "";
    button.onclick = () => change(action);
    return button;
  }));
  $("sync-result").textContent = {
    empty:"Источник готов. Заданий в плане пока нет.",
    created:"Задание добавлено. Можно повторить импорт.",
    duplicate:"Та же версия. В плане по-прежнему одно задание.",
    updated:"Источник изменил срок. План пересчитан."
  }[sync];
  $("school-details").hidden = !assignment;
  if (!assignment) return;
  const {history, minutes, due, source, external_id} = assignment;
  const {days, limit, reserve, unplanned} = history.at(-1).plan;
  // Render the fixture's original offset even when the browser is in a different zone.
  const stamp = iso => Number(iso.slice(8,10)) + " сентября, " + iso.slice(11,16);
  $("school-due").textContent = "Сдать до " + stamp(due) + " · занятия в 17:00";
  $("days").replaceChildren(...days.map(({start, minutes}, i) => {
    const cell = node("div", "");
    const label = ["Пн","Вт","Ср","Чт","Пт","Сб","Вс"][i];
    cell.append(node("span", label + " " + Number(start.slice(8,10))),
                node("strong", minutes ? minutes + " мин" : "—"));
    if (minutes) cell.className = "booked";
    return cell;
  }));
  $("budget").textContent = "В плане " + (minutes - unplanned) + " из " + minutes +
    " мин · лимит " + limit + " мин в день · резерв " + reserve + "%";
  $("conflict").hidden = !unplanned;
  $("shortfall").textContent = "Сдать завтра утром. До срока не хватает " + unplanned +
    " мин с учётом резерва. Даже без резерва задание превышает дневной лимит на " +
    (minutes - limit) + " мин.";
  $("source-info").textContent = source + " · " + external_id;
  $("versions").replaceChildren(...history.map(entry => {
    const row = node("li", "");
    row.append(node("strong", entry.reason), node("p", "Срок до " + stamp(entry.due)),
               node("small", "В плане " + (minutes - entry.plan.unplanned) + " мин"));
    return row;
  }));
}
function draw(data) {
  current = data;
  const {meta, view, ai, audit} = data;
  document.title = meta.title + " · DEMO";
  document.body.dataset.module = meta.module;
  for (const [id, value] of Object.entries({
      title: meta.title, role: meta.role, section: meta.section + "  /  " + meta.rule,
      heading: view.heading, summary: view.summary, status: ai.label, note: ai.note || "",
      build:"Сборка " + meta.build, updated:"Изменено " + date(data.updated)
  })) $(id).textContent = value;
  lessonDrawing(view);
  drawSchool(data.school);
  const blocked = data.privacy?.blocked === true;
  const control = view.evidence.includes("control-fractions-v1");
  $("privacy-probe").hidden = blocked || control;
  $("simulation-options").hidden = blocked || control;
  const schoolTab = document.querySelector('[data-tab="school"]');
  schoolTab.hidden = control;
  if (control && !$("school").hidden) tab("work");
  $("privacy-result").textContent = blocked ?
    "Передача заблокирована. Браузер отбросил пример ФИО и фото. Урок можно продолжить." : "";
  $("ai").value = ai.mode;
  $("status").classList.toggle("fault", ai.mode !== "mock");
  pairs("stats", view.stats, "span", "strong");
  pairs("facts", view.facts, "dt", "dd");
  $("evidence").replaceChildren(...view.evidence.map(id => node("span",id)));
  $("actions").replaceChildren(...view.actions.map(([action, label], index) => {
    const button = node("button", label);
    button.dataset.action = action;
    if (action.startsWith("answer_")) button.className = "answer";
    else if (!index) button.className = "primary";
    button.onclick = () => submitLesson({action});
    return button;
  }));
  $("events").replaceChildren(...audit.map(row => {
    const event = document.createElement("article");
    event.append(node("strong", (operations[row.action] || row.action) + " · " + (row.outcome === "ok" ? "Выполнено" : row.outcome)),
      node("p",date(row.at) + " · " + row.actor + " · " + row.object),
      node("small", row.rule + " · " + row.action + " · " + row.trace_id));
    return event;
  }));
  if (!audit.length) $("events").append(node("p", "Записей пока нет."));
  const queue = view.stats.find(([label]) => label === "В очереди");
  report = {
    demo:true, module:meta.module, build:meta.build, revision:data.rev,
    adapter:ai.adapter, mode:ai.mode, mockAttempts:ai.attempts, apiCost:0,
    service:"local", queue:queue ? queue[1] : null, checkedAt:lastSync
  };
  const r = data.retention;
  $("retention").replaceChildren(
    node("strong", "Журнал удаления · поколение " + r.generation),
    node("p", r.filtered ? "Восстановление удалённых данных заблокировано." :
      "При восстановлении проверяется журнал этой установки."),
    node("p", "Записей индекса — " + r.index + " · вложений — " + r.attachments),
    node("p", "Резервные файлы остаются на диске до ручной очистки. Внешних копий стенд не создаёт.")
  );
  pairs("technical", [
    ["Сборка",meta.build],["Обмен с локальной службой",date(lastSync)],
    ["База и API","Соединение установлено. Версия состояния " + data.rev],
    ["Очередь предметного сценария", report.queue ?? "См. отдельную очередь запусков A06"],
    ["Внешние каналы","Отключены. Фактическая доставка не проверялась."],
    ["Имитатор OpenAI",ai.label + " Попыток имитации — " + ai.attempts],
    ["Затраты API","0 токенов · 0 $"],["Правило",meta.rule]
  ], "dt", "dd");
  $("workspace").hidden = false;
}
async function request(path, body, extra={}) {
  const headers = {...extra};
  if (session) headers["X-Session"] = session;
  const options = {headers, cache:"no-store", signal:AbortSignal.timeout(6000)};
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.message_ru);
    error.status = response.status;
    throw error;
  }
  lastSync = new Date().toISOString();
  return result;
}
function clearSession() {
  current = report = session = resource = lastSync = null;
  $("workspace").remove();
  document.querySelector("nav").remove();
  $("role").textContent = "";
}
async function perform(fn) {
  if (busy) return;
  busy = true;
  $("warning").hidden = true;
  $("waiting").hidden = false;
  document.querySelectorAll("button,select").forEach(el => el.disabled = true);
  try { await fn(); }
  catch (error) {
    if (current) $("ai").value = current.ai.mode;
    $("error").textContent = error.status ? error.message :
      "Нет связи. Показаны последние данные. Восстановите соединение и сверьте журнал.";
    $("warning").hidden = false;
    if (error.status === 401) clearSession();
    else $("health").textContent = "Обновление не подтверждено";
  }
  finally {
    $("waiting").hidden = true;
    document.querySelectorAll("button,select").forEach(el => el.disabled = false);
    busy = false;
  }
}
async function load() {
  if (!session) ({session,resource} = await request("/api/v1/session", {}));
  draw(await request(resource));
  $("health").textContent = "Локальная обработка";
}
function submitLesson(input) {
  // Only a lesson button code may leave the browser. Drop all other fields together.
  if (Object.keys(input).some(key => key !== "action")) {
    change("privacy_probe");
    return;
  }
  change(input.action);
}
$("privacy-probe").onclick = () => {
  const image = document.createElement("canvas");
  image.width = image.height = 8;
  image.getContext("2d").fillRect(1, 1, 4, 4);
  submitLesson({action:"start", full_name:"DEMO_NAME_A DEMO_NAME_B DEMO_NAME_C",
                photo:image.toDataURL("image/png")});
};
function change(action) {
  perform(async () => {
    const data = await request(resource, {action},
      {"If-Match":'"'+current.rev+'"', "Idempotency-Key":crypto.randomUUID()});
    draw(data);
    if (action === "privacy_probe") $("privacy-result").scrollIntoView({block:"nearest"});
    else if (action.startsWith("school_")) $("sync-result").focus({preventScroll:true});
    else if (!action.startsWith("ai_")) $("heading").focus({preventScroll:false});
  });
}
$("ai").onchange = e => change("ai_" + e.target.value);
$("reset").onclick = () => {
  if (confirm("Начать новый сценарий? Текущий результат будет сброшен. Журнал сохранится.")) change("reset");
};
$("refresh").onclick = () => location.reload();
document.querySelectorAll("[data-tab]").forEach(button => button.onclick = () => {
  tab(button.dataset.tab);
  perform(async () => {
    await load();
    if (button.dataset.tab === "diagnostics") await deliveries();
  });
});
async function deliveries() {
  const rows = $("deliveries");
  rows.replaceChildren();
  const {events} = await request(resource + "/outbox");
  const labels = {
    queued:"В очереди", sending:"Попытка начата",
    accepted:"Принято имитатором", unknown:"Доставка неизвестна · автоповтор запрещён",
    failed:"Очередь ошибок · отказ имитатора"
  };
  if (!events.length) rows.append(node("p","Событий пока нет."));
  for (const item of events) {
    const line = node("article", "");
    line.append(node("strong", labels[item.status]),
      node("p", "Версия " + item.revision + " · попыток " + item.attempts),
      node("code", item.id));
    rows.append(line);
  }
}
$("reload-events").onclick = () => perform(deliveries);
function saveJSON(data, name) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)], {type:"application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
$("download").onclick = () => saveJSON(report, report.module + "-demo.json");
$("export").onclick = () => perform(async () => {
  $("result").textContent = "";
  const data = await request(resource + "/export");
  saveJSON(data, data.module + "-result.json");
  $("result").textContent = "Подготовлен результат, версия " + data.revision + ".";
});
$("foreign").onclick = () => perform(async () => {
  $("result").textContent = "";
  try {
    await request(resource.replace(/demo$/, "other"));
    $("result").textContent = "Ошибка изоляции. Остановите стенд.";
  } catch (error) {
    if (error.status !== 404) throw error;
    $("result").textContent = "Доступ отклонён (404). Чужие данные скрыты.";
    await load();
  }
});
$("revoke").onclick = () => perform(async () => {
  await request("/api/v1/revoke", {});
  clearSession();
  $("error").textContent = "Доступ отозван. Для нового сеанса обновите страницу.";
  $("warning").hidden = false;
});
perform(load);
