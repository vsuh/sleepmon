---
title: Монитор самочуствия __YEAR__г.
project: sleep monitor
created: __CREATED__
tags:
  - heals
status:
  - in_progress
related: "[[Начало👀]]"
---

[Edited:: `= dateformat(date(this.file.mtime), "dd-MM-yyyy HH:mm:ss")`]


```dataview
TABLE WITHOUT ID
link(file.path, title ) AS " "
FROM [[]]
SORT file.created DESC
```