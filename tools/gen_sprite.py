#!/usr/bin/env python3
"""CGN THAI 오피스 대시보드용 투명 배경 직원 스프라이트 생성기 (Gemini Nano Banana 3).

기존 sprites/ 캐릭터 이미지를 참고해 스타일과 외형을 유지한 투명 배경 RGBA PNG를 생성하고,
대시보드 규격(책상 작업 모션 높이 260px, 이동/기본 포즈 높이 230px)에 맞춰 자동 크롭·리사이즈합니다.

사전 준비:
  pip install -U google-genai Pillow
  PowerShell: $env:GEMINI_API_KEY="your-key"

사용 예:
  # 1) 기존 직원(jay)에게 새 책상 모션(coffee) 추가 — 기존 sprites/jay_w_sit.png를 자동으로 참고
  python3 tools/gen_sprite.py --staff jay --action coffee --update-data

  # 2) 커스텀 프롬프트로 작업 모션 생성
  python3 tools/gen_sprite.py --staff aey --action editing --prompt "sitting on the brown office chair editing video on a dual monitor setup, smiling"

  # 3) 새 직원 캐릭터 첫 스프라이트 생성 (스타일 참고용 기존 스프라이트 + 본인 사진 함께 전달)
  python3 tools/gen_sprite.py --staff mina --action sit --ref photo_mina.jpg --style-ref sprites/aey_w_sit.png --prompt "friendly young Thai woman with shoulder-length dark hair wearing a mint cardigan"

  # 4) 이동/퇴근 포즈 생성 (높이 230px)
  python3 tools/gen_sprite.py --staff jay --pose walk

  # 프리셋 목록 보기
  python3 tools/gen_sprite.py --list-presets
"""
import argparse
import base64
import io
import json
import mimetypes
import os
import pathlib
import sys

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
SPRITES_DIR = ROOT_DIR / "sprites"
DATA_JSON = ROOT_DIR / "data.json"

DEFAULT_MODEL = "gemini-nano-banana-3"

STYLE_GUIDE = (
    "Cute 2D chibi/SD anime office character sprite matching the exact CGN THAI dashboard art style: "
    "clean crisp dark-brown linework, warm cel shading, large expressive glossy eyes, soft cheek blush, "
    "full-body vertical framing centered in canvas, isolated on a completely transparent RGBA background, "
    "no drop shadow, no floor background, no text, no watermark."
)

WORK_ACTION_PRESETS = {
    "sit": "sitting upright facing forward on a brown rolling office chair, hands poised gently in front ready to type on a desk keyboard, cheerful smile",
    "type": "sitting on a brown rolling office chair facing forward, actively typing with both hands raised slightly forward, focused happy expression",
    "coffee": "sitting on a brown rolling office chair facing forward, holding a warm ceramic coffee mug with both hands near chest, relaxed smile",
    "phone": "sitting on a brown rolling office chair facing forward, holding a smartphone to one ear while talking cheerfully",
    "camera": "sitting on a brown rolling office chair facing forward, holding a compact video camera / DSLR with both hands enthusiastically",
    "storyboard": "sitting on a brown rolling office chair facing forward, holding a small storyboard notepad and pen, thoughtful creative smile",
    "headphones": "sitting on a brown rolling office chair facing forward, wearing over-ear studio headphones and nodding happily while editing audio/video",
    "draw": "sitting on a brown rolling office chair facing forward, holding a stylus pen and small drawing tablet, focused artistic expression",
    "document": "sitting on a brown rolling office chair facing forward, holding and reviewing a paper document with a pen",
    "calculator": "sitting on a brown rolling office chair facing forward, holding a small calculator and checking numbers carefully",
    "proofread": "sitting on a brown rolling office chair facing forward, carefully proofreading a script paper with a pen",
    "scroll": "sitting on a brown rolling office chair facing forward, holding a smartphone and scrolling through social media feed",
    "yawn": "sitting on a brown rolling office chair facing forward, doing a cute sleepy yawn with one hand near mouth, eyes half-closed",
    "puzzle": "sitting on a brown rolling office chair facing forward, tilting head slightly with a cute puzzled thinking expression and finger on chin",
}

IDLE_ACTIONS = {"yawn", "puzzle"}

POSE_PRESETS = {
    "sit": "standing/sitting neatly facing forward in full body, friendly greeting pose, no chair",
    "walk": "full-body side-three-quarter walking pose heading right, natural mid-stride step, cheerful expression",
    "run": "full-body energetic running pose heading right, leaning slightly forward in a hurry, dynamic lively expression",
    "leave": "full-body walking away / heading home happily carrying a small shoulder bag or backpack, waving goodbye",
}


def encode_image(path: pathlib.Path) -> dict:
    mime, _ = mimetypes.guess_type(str(path))
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("utf-8")
    return {"type": "image", "mime_type": mime, "data": b64}


def find_default_refs(staff_id: str, kind: str) -> list[pathlib.Path]:
    """기존 sprites/에서 같은 직원의 대표 스프라이트를 자동으로 찾습니다."""
    candidates = (
        [f"{staff_id}_w_sit.png", f"{staff_id}_w_type.png", f"{staff_id}_sit.png"]
        if kind == "work"
        else [f"{staff_id}_sit.png", f"{staff_id}_walk.png", f"{staff_id}_w_sit.png"]
    )
    found = []
    for name in candidates:
        p = SPRITES_DIR / name
        if p.exists():
            found.append(p)
            break
    return found


def extract_output_image_bytes(interaction) -> bytes:
    out_img = getattr(interaction, "output_image", None)
    if out_img and getattr(out_img, "data", None):
        return base64.b64decode(out_img.data)
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", None) != "model_output":
            continue
        for item in getattr(step, "content", None) or []:
            if getattr(item, "type", None) == "image" and getattr(item, "data", None):
                return base64.b64decode(item.data)
    raise RuntimeError("Gemini 응답에서 이미지 데이터를 찾지 못했습니다.")


def clean_and_resize_sprite(png_bytes: bytes, target_height: int | None, pad: int = 2) -> tuple[bytes, int, int]:
    """희미한 투명 잔여 픽셀(alpha < 16)을 정리하고 타이트 크롭 후 목표 높이로 리사이즈합니다."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Pillow가 설치되어 있지 않습니다. 설치: pip install -U Pillow") from exc

    img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    # Nano Banana 3 권장: alpha < 16인 희미한 배경 노이즈 픽셀을 완전 투명으로 정리
    r, g, b, a = img.split()
    a = a.point(lambda p: 0 if p < 16 else p)
    img = Image.merge("RGBA", (r, g, b, a))

    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)

    if target_height and target_height > 0:
        inner_h = max(1, target_height - pad * 2)
        scale = inner_h / img.height
        new_w = max(1, round(img.width * scale))
        img = img.resize((new_w, inner_h), Image.Resampling.LANCZOS)
        if pad > 0:
            canvas = Image.new("RGBA", (new_w + pad * 2, target_height), (0, 0, 0, 0))
            canvas.paste(img, (pad, pad), img)
            img = canvas

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), img.width, img.height


def update_data_json(staff_id: str, kind: str, key: str, rel_src: str, width: int, height: int, is_idle: bool = False):
    if not DATA_JSON.exists():
        print(f"warn: {DATA_JSON} 파일이 없어 자동 등록을 건너뜁니다.", file=sys.stderr)
        return False
    data = json.loads(DATA_JSON.read_text(encoding="utf-8"))
    target = next((s for s in data.get("staff", []) if s.get("id") == staff_id), None)
    if not target:
        print(f"warn: data.json에 직원 id '{staff_id}'가 없어 자동 등록을 건너뜁니다.", file=sys.stderr)
        return False

    sp = target.setdefault("sprite", {})
    entry = {"src": rel_src, "w": width, "h": height}
    if kind == "work":
        wk = sp.setdefault("work", {"hy": 0.6, "frames": {}, "idle": {}})
        bucket = wk.setdefault("idle" if is_idle else "frames", {})
        bucket[key] = entry
    else:
        sp[key] = entry

    DATA_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return True


def build_prompt(staff_id: str, kind: str, key: str, custom_prompt: str, has_char_ref: bool, has_style_ref: bool) -> str:
    base_desc = custom_prompt.strip() if custom_prompt else (
        WORK_ACTION_PRESETS.get(key) if kind == "work" else POSE_PRESETS.get(key)
    )
    if not base_desc:
        base_desc = (
            f"sitting on a brown rolling office chair facing forward performing the '{key}' office activity"
            if kind == "work"
            else f"full-body '{key}' pose for an office dashboard character"
        )

    parts = [STYLE_GUIDE]
    if has_char_ref:
        parts.append(
            "Keep the EXACT same character identity, face, hairstyle, glasses/accessories, and outfit "
            "from the provided character reference image."
        )
    if has_style_ref:
        parts.append(
            "Match the exact chibi proportions, line thickness, shading palette, and brown office chair style "
            "of the provided dashboard style reference sprite."
        )
    parts.append(f"Character ID: {staff_id}. Target pose/action: {base_desc}.")
    return " ".join(parts)


def generate_sprite(args) -> int:
    if not os.environ.get("GEMINI_API_KEY") and not os.environ.get("GOOGLE_API_KEY"):
        print(
            "오류: GEMINI_API_KEY 환경 변수가 설정되지 않았습니다.\n"
            "PowerShell 예: $env:GEMINI_API_KEY='your-key'",
            file=sys.stderr,
        )
        return 1
    try:
        from google import genai
    except ImportError:
        print("오류: google-genai SDK가 설치되어 있지 않습니다. 설치: pip install -U google-genai", file=sys.stderr)
        return 1

    kind = "pose" if args.pose else "work"
    key = (args.pose or args.action).strip().lower()
    staff_id = args.staff.strip().lower()

    # 참고 이미지 구성
    ref_paths = [pathlib.Path(p) for p in (args.ref or [])]
    if not ref_paths:
        ref_paths = find_default_refs(staff_id, kind)
    style_paths = [pathlib.Path(p) for p in (args.style_ref or [])]

    for p in [*ref_paths, *style_paths]:
        if not p.exists():
            print(f"오류: 참고 이미지 파일을 찾을 수 없습니다: {p}", file=sys.stderr)
            return 1

    prompt = build_prompt(
        staff_id=staff_id,
        kind=kind,
        key=key,
        custom_prompt=args.prompt or "",
        has_char_ref=bool(ref_paths),
        has_style_ref=bool(style_paths),
    )

    inputs = []
    for p in ref_paths:
        inputs.append(encode_image(p))
    for p in style_paths:
        inputs.append(encode_image(p))
    inputs.append({"type": "text", "text": prompt})

    out_path = pathlib.Path(args.out) if args.out else (
        SPRITES_DIR / (f"{staff_id}_w_{key}.png" if kind == "work" else f"{staff_id}_{key}.png")
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    target_h = None if args.no_resize else (args.height or (260 if kind == "work" else 230))
    is_nb3 = args.model == "gemini-nano-banana-3"

    print(f"모델: {args.model} | 대상: {out_path.name} | 참고 이미지: {len(ref_paths) + len(style_paths)}장")
    client = genai.Client(http_options={"api_version": "v1beta", "timeout": 300_000})

    req_kwargs = {
        "model": args.model,
        "input": inputs,
        "response_modalities": ["image"],
    }
    if is_nb3:
        req_kwargs["generation_config"] = {"thinking_level": args.thinking}
        req_kwargs["response_format"] = {
            "type": "image",
            "background": "transparent",
            "mime_type": "image/png",
            "aspect_ratio": args.aspect_ratio,
            "image_size": args.image_size,
        }
    else:
        req_kwargs["response_format"] = {
            "type": "image",
            "aspect_ratio": args.aspect_ratio,
            "image_size": args.image_size,
        }

    interaction = client.interactions.create(**req_kwargs)
    raw_bytes = extract_output_image_bytes(interaction)

    if args.save_raw:
        raw_path = pathlib.Path(args.save_raw)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(raw_bytes)
        print(f"원본 저장: {raw_path}")

    final_bytes, w, h = clean_and_resize_sprite(raw_bytes, target_height=target_h)
    out_path.write_bytes(final_bytes)
    print(f"스프라이트 저장 완료: {out_path} ({w}x{h}px RGBA PNG)")

    if args.update_data:
        try:
            rel = out_path.resolve().relative_to(ROOT_DIR.resolve()).as_posix()
        except ValueError:
            rel = f"sprites/{out_path.name}"
        is_idle = args.idle or (key in IDLE_ACTIONS)
        if update_data_json(staff_id, kind, key, rel, w, h, is_idle=is_idle):
            loc = f"sprite.work.{'idle' if is_idle else 'frames'}.{key}" if kind == "work" else f"sprite.{key}"
            print(f"data.json 업데이트 완료: {staff_id}.{loc} -> {rel} ({w}x{h})")

    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="CGN THAI 오피스 대시보드용 투명 배경 직원 스프라이트 생성기 (Gemini Nano Banana 3)"
    )
    parser.add_argument("--list-presets", action="store_true", help="내장 작업 모션·포즈 프리셋 목록 출력")
    parser.add_argument("--staff", help="직원 ID (예: jay, aey, mild, ox, pin 또는 새 직원 ID)")
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--action", help="책상 작업 모션 키 (예: sit, type, coffee, camera, yawn 등 -> {staff}_w_{action}.png)")
    grp.add_argument("--pose", help="이동/기본 포즈 키 (예: sit, walk, run, leave -> {staff}_{pose}.png)")
    parser.add_argument("--prompt", help="포즈/외형 커스텀 설명 (미지정 시 내장 프리셋 사용)")
    parser.add_argument("--ref", action="append", help="캐릭터 참고 이미지 경로 (여러 번 지정 가능, 미지정 시 기존 스프라이트 자동 사용)")
    parser.add_argument("--style-ref", action="append", help="화풍/의자 스타일 참고 이미지 경로 (새 직원 생성 시 유용)")
    parser.add_argument("--out", help="출력 PNG 경로 (기본: sprites/{staff}_w_{action}.png 또는 sprites/{staff}_{pose}.png)")
    parser.add_argument("--save-raw", help="크롭/리사이즈 전 원본 고해상도 PNG를 별도 저장할 경로")
    parser.add_argument("--height", type=int, help="리사이즈 목표 높이 px (기본: action=260, pose=230)")
    parser.add_argument("--no-resize", action="store_true", help="크롭만 수행하고 리사이즈하지 않음")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"사용할 이미지 모델 (기본: {DEFAULT_MODEL})")
    parser.add_argument("--image-size", default="1K", choices=["1K", "2K", "4K", "8K"], help="생성 해상도 (기본: 1K)")
    parser.add_argument("--aspect-ratio", default="9:16", help="생성 비율 (기본: 9:16)")
    parser.add_argument("--thinking", default="medium", choices=["minimal", "medium", "high"], help="Nano Banana 3 thinking_level (기본: medium)")
    parser.add_argument("--idle", action="store_true", help="--update-data 시 sprite.work.idle에 등록")
    parser.add_argument("--update-data", action="store_true", help="생성 후 data.json의 해당 직원 sprite 항목 자동 업데이트")

    args = parser.parse_args(argv)

    if args.list_presets:
        print("=== 책상 작업 모션 (--action, 높이 260px) ===")
        for k, v in WORK_ACTION_PRESETS.items():
            tag = " [idle]" if k in IDLE_ACTIONS else ""
            print(f"  {k:12s}{tag}: {v}")
        print("\n=== 이동/기본 포즈 (--pose, 높이 230px) ===")
        for k, v in POSE_PRESETS.items():
            print(f"  {k:12s}: {v}")
        return 0

    if not args.staff or (not args.action and not args.pose):
        parser.error("--staff 와 함께 --action 또는 --pose 를 지정해 주세요. (프리셋 확인: --list-presets)")

    return generate_sprite(args)


if __name__ == "__main__":
    raise SystemExit(main())
