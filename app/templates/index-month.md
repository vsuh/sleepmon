---
title: Монитор сна __TITLE_MONTH_FULL__
project: sleep monitor
created: __CREATED__
tags:
  - heals
status:
  - in_progress
related: "[[index-__YEAR__]]"
cssclasses:
  - sleep-table
---
[Edited:: `= dateformat(date(this.file.mtime), "dd-MM-yyyy HH:mm:ss")`]


### __HEADING_MONTH__ __YEAR__г.

```dataviewjs

(async () => {
  const cur = dv.current();
  const m = cur.file.name.match(/index-(\d{2})/);

  if (!m) {
    dv.span("Ошибка: имя файла должно быть в формате index-MM (например, index-10)");
    return;
  }

  const pad = n => String(n).padStart(2, "0");
  const num = parseInt(m[1], 10);
  const base = cur.file.folder;                       // например "55-sleepmon/2026"
  const parent = base.replace(/\/\d{4}$/, "");        // "55-sleepmon"
  const names = ["янв","фев","мар","апр","май","июн","июл","авг","сен","окт","ноя","дек"];

  const yearMatch = base.match(/(\d{4})/g);
  const year = yearMatch ? parseInt(yearMatch[yearMatch.length - 1], 10) : new Date().getFullYear();

  const prevM = num - 1;
  const prevY = prevM === 0 ? year - 1 : year;
  const nextM = num + 1;
  const nextY = nextM === 13 ? year + 1 : year;

  const navLink = (y, n) => {
    if (n < 1 || n > 12) return null;
    const page = dv.page(`${parent}/${y}/index-${pad(n)}`);
    return page ? `[[${page.file.path}|${names[n - 1]}.${String(y).slice(-2)}]]` : null;
  };

  dv.paragraph(`${navLink(prevY, prevM) ?? "—"} ⟷ ${navLink(nextY, nextM) ?? "—"}`);

  // --- Таблица ---
  const folder = `${base}/${pad(num)}`;

  const rows = dv.pages(`"${folder}"`)
    .where(p => !p.file.name.includes("sync-conflict"))
    .sort(p => p.file.name, 'desc');

  if (rows.length === 0) {
    dv.span(`Записей не найдено в "${folder}".`);
    return;
  }

  const headers = ["Дата", "Сон", "Спалось", "Пульс сна", "Вставал", "Пульс", "Шаги", "Самоч", "А"];

  dv.table(
    headers,
    rows.map(p => {
      const d = p.created ? dv.date(p.created) : dv.date(p.file.ctime);
      const label = `${d.toFormat("dd MMM")} (${d.toFormat("EEE")})`; // .toLowerCase()
      const isWeekend = d.weekday >= 6; // 6 = суббота, 7 = воскресенье
      const isAlco = !!p.alco;

      // Маркеры в последней колонке: CSS через :has() подсвечивает всю строку.
      const marks = [];
      if (isAlco) marks.push("alco-true");
      if (isWeekend) marks.push("weekend-marker");

      return [
        dv.fileLink(p.file.path, false, label),
        p.sleep_hours != null ? Math.round(p.sleep_hours * 10) / 10 : "—",
        p.sleep_quality ?? "—",
        p.pulse_avg_sleep ?? "—",
        p.sleep_awakenings ?? "-",
        p.pulse_avg_day ?? "—",
        p.steps_total ?? "—",
        p.well_being ?? "—",
        marks.length
          ? dv.el("span", isAlco ? "✔" : "\u200B", { cls: marks.join(" ") })
          : ""
      ];
    })
  );
})();



```