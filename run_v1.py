# run_v1.py　実行　python run_v1.py "玉ねぎ"  
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output"


def normalize_word(s: str) -> str:
    """
    最初の「制御ポイント」：
    - 前後空白除去
    - 連続スペースを1個に
    - 基本はそのまま（日本語/英語/記号も保持）
    """
    s = s.strip()
    s = re.sub(r"\s+", " ", s)
    return s


@dataclass
class FruitBasketRecord:
    schema: str
    created_at: str
    input_word: str
    normalized_word: str
    # 今は空でOK。後で拡張する（例: tags, label, candidates...）
    meta: dict[str, Any]


def build_record(word: str) -> FruitBasketRecord:
    norm = normalize_word(word)
    now = datetime.now(timezone.utc).isoformat()

    return FruitBasketRecord(
        schema="fruit_basket.v1",
        created_at=now,
        input_word=word,
        normalized_word=norm,
        meta={
            "note": "v1 minimal record (no labels yet)"
        },
    )


def safe_filename(s: str, max_len: int = 40) -> str:
    """
    ファイル名に使えない文字を避けつつ、短くする。
    """
    s = normalize_word(s)
    # mac/windowsで危ない文字を _ に
    s = re.sub(r'[\\/:*?"<>|]+', "_", s)
    # 空白は -
    s = s.replace(" ", "-")
    # 連続記号を圧縮
    s = re.sub(r"[-_]{2,}", "-", s)
    s = s.strip("-_")
    if not s:
        s = "empty"
    return s[:max_len]


def main() -> int:
    parser = argparse.ArgumentParser(description="Fruit Basket minimal JSON generator (1 word -> 1 json)")
    parser.add_argument("word", help="input word (e.g., 玉ねぎ)")
    parser.add_argument("--out", default=str(OUTPUT_DIR), help="output directory (default: ./output)")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    record = build_record(args.word)

    # 同名衝突を避けるため timestamp を付ける（制御しやすい）
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    fname = f"{ts}__{safe_filename(record.normalized_word)}.json"
    out_path = out_dir / fname

    payload = asdict(record)

    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("✅ saved:", out_path)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
