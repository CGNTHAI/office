#!/usr/bin/env python3
"""CGN Thai office: list staff entries that still need Korean, translate via Gemini API, and write translations back.

Usage:
  python3 tr.py list                      -> JSON [{doc, i, f, th}] : f="ko" task text, f="n" progress note, still untranslated
  python3 tr.py apply FILE.json           -> FILE = [{doc, i, f, ko}] ; writes the Korean into field f (default "ko")
  python3 tr.py auto [options]            -> Fetch untranslated items, translate with Gemini API (gemini-4-hydrogen), and apply to Firestore
    --dry-run                             Print translations without writing to Firestore
    --model MODEL                         Gemini model ID (default: gemini-4-hydrogen)
    --days N                              Scan today + past N-1 days in addition to this week's goals (default: 1)
    --batch-size N                        Items per Gemini request (default: 30)
    --out FILE.json                       Save translated items JSON to FILE
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

BASE = "https://firestore.googleapis.com/v1/projects/cgn-office/databases/(default)/documents/office_reports"
THAI = re.compile(r"[\u0e00-\u0e7f]")
DEFAULT_MODEL = "gemini-4-hydrogen"
FALLBACK_MODELS = ["gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"]
ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent


def get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def docs(days=1):
    """오늘(방콕) 업무와 이번 주 목표 문서만 읽어요 (Firestore 하루 무료 읽기 50,000회 절약)."""
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7)).date()
    mon = today - dt.timedelta(days=today.weekday())
    date_set = {today - dt.timedelta(days=d) for d in range(max(1, days))}
    query_dates = sorted(date_set | {mon})
    vals = [{"stringValue": d.isoformat()} for d in query_dates]
    q = {
        "structuredQuery": {
            "from": [{"collectionId": "office_reports"}],
            "where": {
                "fieldFilter": {
                    "field": {"fieldPath": "date"},
                    "op": "IN",
                    "value": {"arrayValue": {"values": vals}},
                }
            },
        }
    }
    req = urllib.request.Request(
        BASE.rsplit("/", 1)[0] + ":runQuery",
        data=json.dumps(q).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)
    out = [x["document"] for x in res if "document" in x]
    # 월요일 날짜의 일일 업무 문서(YYYY-MM-DD_id)는 조회 범위에 월요일이 없으면 빼요 — 주간 목표(week_…)만 남김
    if mon not in date_set:
        out = [d for d in out if not d["name"].rsplit("/", 1)[1].startswith(mon.isoformat())]
    return out


def tasks_of(doc):
    return doc.get("fields", {}).get("tasks", {}).get("arrayValue", {}).get("values", []) or []


def sv(m, k):
    return m.get("mapValue", {}).get("fields", {}).get(k, {}).get("stringValue", "")


def find_pending(days=1):
    pend = []
    for d in docs(days=days):
        name = d["name"].rsplit("/", 1)[1]
        for i, t in enumerate(tasks_of(d)):
            th, ko = sv(t, "th"), sv(t, "ko")
            if th and THAI.search(th) and (not ko or ko == th):
                pend.append({"doc": name, "i": i, "f": "ko", "th": th})
            nth, n = sv(t, "nth"), sv(t, "n")
            if nth and THAI.search(nth) and (not n or n == nth):
                pend.append({"doc": name, "i": i, "f": "n", "th": nth})
    return pend


def apply_items(items):
    by = {}
    for it in items:
        by.setdefault(it["doc"], {}).setdefault(it["i"], {})[it.get("f", "ko")] = it["ko"]
    ok_count = 0
    for name, m in by.items():
        d = get(f"{BASE}/{name}")
        vals = tasks_of(d)
        for i, fs in m.items():
            if i < len(vals):
                for f, ko in fs.items():
                    vals[i]["mapValue"]["fields"][f] = {"stringValue": ko}
        body = json.dumps({"fields": {"tasks": {"arrayValue": {"values": vals}}}}).encode("utf-8")
        req = urllib.request.Request(
            f"{BASE}/{name}?updateMask.fieldPaths=tasks&currentDocument.updateTime={d['updateTime']}",
            data=body,
            method="PATCH",
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req, timeout=30)
            print("ok", name, len(m))
            ok_count += len(m)
        except urllib.error.HTTPError as e:
            print("skip", name, e.code, "(changed meanwhile or denied)")
    return ok_count


def load_glossary():
    """data.json에서 CGN THAI 프로그램 용어집과 직원 이름 목록을 읽어요."""
    data_path = ROOT_DIR / "data.json"
    if not data_path.exists():
        return "", ""
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
    except Exception:
        return "", ""
    proj_lines = []
    for k, v in (data.get("projects") or {}).items():
        ko, th = v.get("ko", ""), v.get("th", "")
        if ko or th:
            proj_lines.append(f"- {k.upper()} / {th or ko} -> {ko or th}")
    staff_lines = []
    for s in data.get("staff") or []:
        name, kname = s.get("name", ""), s.get("kname", "")
        if name:
            staff_lines.append(f"- @{name} ({kname})" if kname else f"- @{name}")
    director = data.get("director") or {}
    if director.get("name"):
        dk = director.get("kname", "")
        staff_lines.append(f"- @{director['name']} ({dk})" if dk else f"- @{director['name']}")
    return "\n".join(proj_lines), "\n".join(staff_lines)


def translate_items_with_gemini(items, model=DEFAULT_MODEL, batch_size=30):
    """Gemini Interactions API(Structured Output)로 태국어 업무/메모를 한국어로 일괄 번역."""
    if not os.environ.get("GEMINI_API_KEY") and not os.environ.get("GOOGLE_API_KEY"):
        raise RuntimeError(
            "GEMINI_API_KEY 환경 변수가 설정되지 않았습니다.\n"
            "PowerShell 예: $env:GEMINI_API_KEY='your-key' 후 다시 실행해 주세요."
        )
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError(
            "google-genai SDK가 설치되어 있지 않습니다.\n"
            "설치: pip install -U google-genai"
        ) from exc

    proj_glossary, staff_glossary = load_glossary()
    system_instruction = (
        "You are a professional Thai-to-Korean translator for CGN THAI (a Christian media production office in Bangkok).\n"
        "Translate each Thai workplace task or progress note into concise, natural Korean suitable for a team dashboard.\n"
        "Rules:\n"
        "1. Preserve every @mention token (e.g. @Jay, @Aey, @Pin) EXACTLY as written so dashboard tagging still works.\n"
        "2. Keep episode numbers, week labels (W1, EP12, Jan W3), dates, and abbreviations clear and concise.\n"
        "3. Use the CGN THAI program terminology below consistently:\n"
        f"{proj_glossary or '- LF / Living Life -> 리빙라이프'}\n"
        "4. Team member names:\n"
        f"{staff_glossary or '- Keep English staff nicknames or standard Korean transliteration'}\n"
        "5. Do not add bullet symbols, quotes, or extra commentary. Return only the JSON object matching the schema."
    )

    response_schema = {
        "type": "object",
        "properties": {
            "translations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "idx": {"type": "integer", "description": "Original item index from input."},
                        "ko": {"type": "string", "description": "Natural Korean translation."},
                    },
                    "required": ["idx", "ko"],
                },
            }
        },
        "required": ["translations"],
    }

    client = genai.Client()
    translated = []
    candidates = [model] + [m for m in FALLBACK_MODELS if m != model]

    for start in range(0, len(items), max(1, batch_size)):
        chunk = items[start : start + max(1, batch_size)]
        payload = [
            {
                "idx": idx,
                "field": "progress_note" if it["f"] == "n" else "task",
                "th": it["th"],
            }
            for idx, it in enumerate(chunk)
        ]
        interaction = None
        primary_err = None
        last_err = None
        backoff = (0.8, 1.8, 3.2)
        for ci, cand in enumerate(candidates):
            max_attempts = 4 if ci == 0 else 1
            for attempt in range(max_attempts):
                try:
                    interaction = client.interactions.create(
                        model=cand,
                        system_instruction=system_instruction,
                        input=json.dumps(payload, ensure_ascii=False),
                        response_format={
                            "type": "text",
                            "mime_type": "application/json",
                            "schema": response_schema,
                        },
                        store=False,
                    )
                    if cand != model:
                        print(f"info: {model} 일시 혼잡으로 {cand} 모델로 자동 전환됨", file=sys.stderr)
                    break
                except Exception as exc:
                    msg = str(exc).lower()
                    is_free_zero = "limit: 0" in msg and "free tier" in msg
                    if ci == 0:
                        primary_err = exc
                    if not is_free_zero:
                        last_err = exc
                    if not is_free_zero and any(k in msg for k in ("high demand", "overload", "unavailable", "503", "429", "temporarily")):
                        if attempt < max_attempts - 1:
                            time.sleep(backoff[min(attempt, len(backoff) - 1)])
                            continue
                        break
                    if ci > 0 and is_free_zero:
                        break
                    raise
            if interaction is not None:
                break
        if interaction is None:
            err = primary_err or last_err
            raise RuntimeError(f"Gemini API 요청 실패 ({model}): {err}") from err
        raw_text = interaction.output_text or ""
        parsed = json.loads(raw_text)
        ko_by_idx = {
            int(row["idx"]): row["ko"].strip()
            for row in parsed.get("translations", [])
            if isinstance(row.get("ko"), str) and row["ko"].strip()
        }
        for idx, it in enumerate(chunk):
            ko = ko_by_idx.get(idx)
            if ko:
                translated.append({**it, "ko": ko})
            else:
                print(f"warn: missing translation for {it['doc']}[{it['i']}].{it['f']}", file=sys.stderr)

    return translated


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="CGN Thai office Firestore 태국어 업무 목록 조회 · Gemini 자동 번역 · 반영 도구"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="미번역 태국어 업무/메모를 JSON으로 출력")
    p_list.add_argument("--days", type=int, default=1, help="오늘 포함 최근 N일 조회 (기본: 1)")

    p_apply = sub.add_parser("apply", help="번역 JSON 파일을 Firestore에 반영")
    p_apply.add_argument("file", help="[{doc, i, f, ko}] 형식 JSON 파일")

    p_auto = sub.add_parser("auto", help="미번역 항목을 Gemini API로 번역하고 Firestore에 반영")
    p_auto.add_argument("--dry-run", action="store_true", help="Firestore에 쓰지 않고 번역 결과만 미리보기")
    p_auto.add_argument("--model", default=DEFAULT_MODEL, help=f"사용할 Gemini 모델 (기본: {DEFAULT_MODEL})")
    p_auto.add_argument("--days", type=int, default=1, help="오늘 포함 최근 N일 조회 (기본: 1)")
    p_auto.add_argument("--batch-size", type=int, default=30, help="한 번에 번역할 항목 수 (기본: 30)")
    p_auto.add_argument("--out", help="번역 결과를 저장할 JSON 파일 경로 (선택)")

    args = parser.parse_args(argv)

    if args.cmd == "list":
        pend = find_pending(days=args.days)
        print(json.dumps(pend, ensure_ascii=False, indent=1))
        return 0

    if args.cmd == "apply":
        with open(args.file, encoding="utf-8") as fh:
            items = json.load(fh)
        apply_items(items)
        return 0

    if args.cmd == "auto":
        pend = find_pending(days=args.days)
        if not pend:
            print("번역할 태국어 업무가 없습니다.")
            return 0
        print(f"미번역 항목 {len(pend)}건 발견 — {args.model}로 번역 중...")
        try:
            translated = translate_items_with_gemini(pend, model=args.model, batch_size=args.batch_size)
        except RuntimeError as e:
            print(f"오류: {e}", file=sys.stderr)
            return 1
        for it in translated:
            tag = "메모" if it["f"] == "n" else "업무"
            print(f"  [{it['doc']} #{it['i']} {tag}] {it['th']}  =>  {it['ko']}")
        if args.out:
            pathlib.Path(args.out).write_text(
                json.dumps(translated, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(f"번역 결과 저장: {args.out}")
        if args.dry_run:
            print(f"[dry-run] Firestore 반영 생략 ({len(translated)}건 미리보기 완료)")
            return 0
        applied = apply_items(translated)
        print(f"완료: {applied}건 Firestore 반영")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
