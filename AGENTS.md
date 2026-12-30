# CGN Thai Office Dashboard — Agent Runbook

This repository hosts the CGN Thai Office Dashboard (GitHub Pages: `index.html`, `data.json`, `calendar.json`).
The user works across multiple local computers; always keep the local repo synchronized with `origin/main`.

## Multi-PC Git Workflow
- **Before modifying files or running sync scripts**, always run `git pull --rebase --autostash origin main` (or `git pull --rebase origin main`) so changes from another computer are pulled first.
- When committing without global git identity configured, use `-c user.name=Antigravity -c user.email=noreply@github.com`.
- After syncing `data.json` or `calendar.json`, commit and push to `origin/main` automatically unless the user asks not to.
- Never commit secrets, passwords, tokens, or temporary scratch files.

## Routine Workflows

### 1. Thai → Korean Translation (`번역`, `번역 돌려줘`)
1. Run `python -X utf8 tools/tr.py list` (or `python3 tools/tr.py list`) to list untranslated Thai task titles (`f="ko"`) and progress notes (`f="n"`) from Firestore (`office_reports`).
2. Translate every item into concise, natural Korean:
   - **Preserve all `@mentions` verbatim** (e.g., `@Jay`, `@Mild`, `@Aey`, `@Mud`, `@Blue`, `@Chat`, `@Yohan`) so desk tags and inbox alerts continue working.
   - Standard CGN Thai terms: `LF` = 리빙라이프(LF), `SVV` = 더서바이버(SVV), `God Toon` = 갓툰, `RB` = 리뷰바이블, `พรูฟ` = 검수, `ออนแอร์` = 업로드/방영, `หัวหน้า` = 지사장님.
   - Staff names: Jay(제이), Hand(핸), Mild(마이), Mud(맛), Ox(억), Aey(애), Keep(킵), Pin(삔), Blue(블루), Name(네임), Jong(쫑), Bee(비), Chat(찻).
3. Save the translated JSON array `[{"doc", "i", "f", "ko"}]` to a scratch file outside the workspace and apply with `python -X utf8 tools/tr.py apply <file.json>`.

### 2. Groupware Leave Sync (`연차 동기화`)
1. Open the company Bizbox Alpha groupware in the browser (reuse an already-open tab if logged in; pause for login if needed).
2. Inspect `일정 > 일정관리 > 공유일정 > CGN THAI` (cross-check `공유일정 전체보기`) from Monday of the current week through the next 1–2 months.
3. Extract matching staff leave/absence/training/trip events as JSON:
   `[{"name": "킵(Keep)", "title": "[연차]...", "sda": "YYYY-MM-DD HH:MM", "eda": "YYYY-MM-DD HH:MM"}]`
   - Include exact bracket prefixes (`[연차]`, `[오전반차]`, `[오후반차]`, `[보건휴가]`, `[휴가]`, `[대체휴가]`, `[기타휴가]`, `[특별휴가]`, `[사외교육]`, `[국내출장]`, `[해외출장]`) and ICT start/end times so half-day leave/sick/compensatory leave is detected accurately.
4. Run `git pull --rebase origin main`, then:
   `python -X utf8 tools/gw_absences.py <events.json> data.json --from <this_week_monday>`
   (`gw_absences.py` preserves non-`gw` entries such as `gcal` and deduplicates overlaps.)
5. Verify `git diff data.json`, then commit and push `data.json`.

### 3. Company Calendar Sync (`캘린더 동기화`, `회사 일정 동기화`)
1. Use the **Google Calendar** plugin (`gcalendar`):
   - Find the `"CGN Thai"` calendar ID via `gcalendar readonly calendars --json`.
   - Fetch events from ~2 weeks ago through ~2 months ahead (`--max 250 --json`) to a scratch UTF-8 JSON file.
2. Run `git pull --rebase origin main`, then:
   `python -X utf8 tools/cal_sync.py <events.json> calendar.json`
   (`cal_sync.py` automatically filters out personal day-offs.)
3. Verify `git diff calendar.json`, then commit and push `calendar.json` if changed.
