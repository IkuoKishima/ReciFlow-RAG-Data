# run_v2.py　実行　python run_v2.py --file input/words.txt
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output" / "output_v2"


def normalize_word(s: str) -> str:
    s = s.strip()
    s = re.sub(r"\s+", " ", s)
    return s


@dataclass
class FruitBasketRecord:
    schema: str
    created_at: str
    input_word: str
    normalized_word: str
    meta: dict[str, Any]


def build_record(word: str) -> FruitBasketRecord:
    norm = normalize_word(word)
    now = datetime.now(timezone.utc).isoformat()
    return FruitBasketRecord(
        schema="fruit_basket.v1",
        created_at=now,
        input_word=word,
        normalized_word=norm,
        meta={"note": "v1 minimal record (no labels yet)"},
    )


def safe_filename(s: str, max_len: int = 40) -> str:
    s = normalize_word(s)
    s = re.sub(r'[\\/:*?"<>|]+', "_", s)
    s = s.replace(" ", "-")
    s = re.sub(r"[-_]{2,}", "-", s)
    s = s.strip("-_")
    if not s:
        s = "empty"
    return s[:max_len]


def iter_words_from_file(path: Path) -> Iterable[str]:
    text = path.read_text(encoding="utf-8")
    for line in text.splitlines():
        w = normalize_word(line)
        if not w:
            continue
        if w.startswith("#"):  # コメント行
            continue
        yield w


def save_record(word: str, out_dir: Path) -> Path:
    record = build_record(word)

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    fname = f"{ts}__{safe_filename(record.normalized_word)}.json"
    out_path = out_dir / fname

    payload = asdict(record)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Fruit Basket JSON generator")
    parser.add_argument("--word", help="single input word (e.g., 玉ねぎ)")
    parser.add_argument("--file", help="path to a text file (one word per line)")
    parser.add_argument("--out", default=str(OUTPUT_DIR), help="output directory (default: ./output)")
    args = parser.parse_args()

    if not args.word and not args.file:
        parser.error("Either --word or --file is required.")

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    saved: list[Path] = []

    if args.word:
        saved.append(save_record(args.word, out_dir))

    if args.file:
        src = Path(args.file).resolve()
        for w in iter_words_from_file(src):
            saved.append(save_record(w, out_dir))

    print(f"✅ saved {len(saved)} file(s)")
    for p in saved:
        print(" -", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
