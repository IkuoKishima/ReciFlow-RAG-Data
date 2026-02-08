# gitによる運用テスト、Ubuntu開発開始
from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

RAW_DIRNAME = "raw"

PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output"
RULES_DIR = PROJECT_ROOT / "rules"
DATA_DIR = PROJECT_ROOT / "data"

INDEX_PATH = OUTPUT_DIR / "index.json"
INGREDIENTS_DIR = OUTPUT_DIR / "ingredients"
DATASET_PATH = OUTPUT_DIR / "dataset.jsonl"


# -------------------------
# Utils
# -------------------------
def make_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")

def raw_dir(out_dir: Path) -> Path:
    return out_dir / RAW_DIRNAME

def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def normalize_text(s: str) -> str:
    s = s.strip()
    s = re.sub(r"\s+", " ", s)
    return s

def normalize_key(s: str) -> str:
    s = normalize_text(s)
    s = s.lower()
    return s

def safe_filename(s: str, max_len: int = 40) -> str:
    s = normalize_text(s)
    s = re.sub(r'[\\/:*?"<>|]+', "_", s)
    s = s.replace(" ", "-")
    s = re.sub(r"[-_]{2,}", "-", s)
    s = s.strip("-_")
    return (s or "empty")[:max_len]

def strip_bullet_prefix(line: str) -> str:
    """
    典型的な箇条書きや番号の装飾を少しだけ落として候補にする。
    例: ・xxx / - xxx / １、xxx / 1. xxx / (1) xxx など
    """
    t = normalize_text(line)
    if not t:
        return ""
    # 先頭の箇条書き記号
    t = re.sub(r"^[・●▪■\-*]+", "", t).strip()
    # 先頭の番号（全角/半角）
    t = re.sub(r"^[0-9０-９]+[).、．\s]+", "", t).strip()
    t = re.sub(r"^[一二三四五六七八九十]+[).、．\s]+", "", t).strip()
    return normalize_text(t)

def prepare_candidates(lines: List[str]) -> List[str]:
    """
    1) 空行除外
    2) 行頭装飾を軽く除去
    3) 1行に複数候補が混ざっていたら分割（、 , / など）
    4) 重複除外（順序維持）
    """
    out: List[str] = []
    for line in lines:
        t = strip_bullet_prefix(line)
        if not t:
            continue
        # よくある区切りで分割
        parts = re.split(r"[、,/／|]+", t)
        for p in parts:
            p = normalize_text(p)
            if not p:
                continue
            out.append(p)

    seen = set()
    uniq: List[str] = []
    for x in out:
        k = normalize_key(x)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(x)
    return uniq


def save_raw(run_id: str, word: str, out_dir: Path, source: Dict[str, Any], raw_candidates: List[str]) -> None:
    d = raw_dir(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    base = f"{run_id}__{safe_filename(word)}"

    (d / f"{base}__raw.txt").write_text("\n".join(raw_candidates) + "\n", encoding="utf-8")

    payload = {
        "run_id": run_id,
        "word": word,
        "created_at": utc_now_iso(),
        "source": source,
        "candidates": raw_candidates,
    }
    (d / f"{base}__raw.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


# -------------------------
# Schema（既存を流用）
# -------------------------
@dataclass
class RunRecord:
    run_id: str
    created_at: str
    source: Dict[str, Any]
    candidates: List[Dict[str, Any]]

@dataclass
class BasketItem:
    text: str
    key: str
    count: int
    first_seen: str
    last_seen: str
    seen_in_runs: List[str]

@dataclass
class BasketAggregate:
    schema: str
    word: str
    normalized_word: str
    created_at: str
    runs: List[RunRecord]
    items: Dict[str, BasketItem]
    groups: Dict[str, List[str]]
    params: Dict[str, Any]


# -------------------------
# Aggregate IO
# -------------------------
def aggregate_path(word: str, out_dir: Path) -> Path:
    return out_dir / f"{safe_filename(word)}__aggregate.json"

def load_aggregate_if_exists(word: str, out_dir: Path) -> BasketAggregate | None:
    p = aggregate_path(word, out_dir)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    runs = [RunRecord(**r) for r in data.get("runs", [])]
    items_raw = data.get("items", {})
    items: Dict[str, BasketItem] = {}
    for k, v in items_raw.items():
        items[k] = BasketItem(**v)
    return BasketAggregate(
        schema=data.get("schema", "fruit_basket.v2"),
        word=data["word"],
        normalized_word=data.get("normalized_word", normalize_text(data["word"])),
        created_at=data.get("created_at", utc_now_iso()),
        runs=runs,
        items=items,
        groups=data.get("groups", {"core": [], "edge": [], "noise": []}),
        params=data.get("params", {"core_min_count": 3, "edge_min_count": 2}),
    )

def save_aggregate(agg: BasketAggregate, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = aggregate_path(agg.word, out_dir)
    p.write_text(json.dumps(asdict(agg), ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# -------------------------
# Merge + regroup（既存流用）
# -------------------------
def apply_run(agg: BasketAggregate, run: RunRecord) -> None:
    agg.runs.append(run)
    for c in run.candidates:
        text = normalize_text(c["text"])
        key = normalize_key(c["key"])
        if key not in agg.items:
            agg.items[key] = BasketItem(
                text=text,
                key=key,
                count=1,
                first_seen=run.created_at,
                last_seen=run.created_at,
                seen_in_runs=[run.run_id],
            )
        else:
            it = agg.items[key]
            it.count += 1
            it.last_seen = run.created_at
            if run.run_id not in it.seen_in_runs:
                it.seen_in_runs.append(run.run_id)

def regroup(agg: BasketAggregate) -> None:
    core_min = int(agg.params.get("core_min_count", 3))
    edge_min = int(agg.params.get("edge_min_count", 2))

    core, edge, noise = [], [], []
    for key, it in agg.items.items():
        if it.count >= core_min:
            core.append(key)
        elif it.count >= edge_min:
            edge.append(key)
        else:
            noise.append(key)

    def sort_keys(keys: List[str]) -> List[str]:
        return sorted(keys, key=lambda k: agg.items[k].count, reverse=True)

    agg.groups = {
        "core": sort_keys(core),
        "edge": sort_keys(edge),
        "noise": sort_keys(noise),
    }


# -------------------------
# Index（差分スルー台帳）
# -------------------------
def load_index() -> Dict[str, Any]:
    if not INDEX_PATH.exists():
        return {"schema": "fruit_basket.index.v1", "updated_at": utc_now_iso(), "items": {}}
    return json.loads(INDEX_PATH.read_text(encoding="utf-8"))

def save_index(index: Dict[str, Any]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    index["updated_at"] = utc_now_iso()
    INDEX_PATH.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

def compute_folder_hash(folder: Path) -> Tuple[str, List[str]]:
    """
    フォルダ内の *.txt から「中身＋ファイル名」でハッシュを作る。
    これが同じなら、差分なしとしてスキップ可能。
    """
    txts = sorted(folder.glob("*.txt"))
    h = hashlib.sha256()
    rels: List[str] = []
    for p in txts:
        rel = str(p.relative_to(PROJECT_ROOT))
        rels.append(rel)
        h.update(rel.encode("utf-8"))
        h.update(b"\n")
        h.update(p.read_bytes())
        h.update(b"\n---\n")
    return h.hexdigest(), rels


# -------------------------
# Data loader（data/食材/*.txt を読む）
# -------------------------
def load_candidates_from_data_folder(word_folder: Path) -> Tuple[Dict[str, Any], List[str]]:
    txts = sorted(word_folder.glob("*.txt"))
    if not txts:
        raise FileNotFoundError(f"No *.txt in {word_folder}")

    lines: List[str] = []
    for p in txts:
        lines.extend(p.read_text(encoding="utf-8", errors="ignore").splitlines())
        lines.append("")  # file boundary

    # コメントや空行は prepare_candidates で落ちるが、軽く除外
    lines = [ln for ln in lines if ln and not ln.strip().startswith("#")]

    source = {"type": "data_folder", "path": str(word_folder.relative_to(PROJECT_ROOT))}
    return source, lines


# -------------------------
# Per-ingredient mining
# -------------------------
def mine_folder(word: str, word_folder: Path, out_dir: Path, show: str = "none") -> Path:
    existing = load_aggregate_if_exists(word, out_dir)
    if existing is None:
        agg = BasketAggregate(
            schema="fruit_basket.v2",
            word=word,
            normalized_word=normalize_text(word),
            created_at=utc_now_iso(),
            runs=[],
            items={},
            groups={"core": [], "edge": [], "noise": []},
            params={"core_min_count": 3, "edge_min_count": 2},
        )
    else:
        agg = existing

    prev_keys = set(agg.items.keys())

    source, raw_lines = load_candidates_from_data_folder(word_folder)
    raw_candidates = prepare_candidates(raw_lines)

    run_id = make_run_id()
    created_at = utc_now_iso()

    save_raw(run_id, word, out_dir, source, raw_candidates)

    candidates = [{"text": t, "key": normalize_key(t)} for t in raw_candidates]
    run = RunRecord(run_id=run_id, created_at=created_at, source=source, candidates=candidates)

    apply_run(agg, run)
    regroup(agg)

    if show == "diff":
        new_keys = [k for k in agg.items.keys() if k not in prev_keys]
        if new_keys:
            print(f"🆕 {word} new items:")
            for k in new_keys:
                print(" -", agg.items[k].text)
        else:
            print(f"🆕 {word} new items: (none)")

    saved = save_aggregate(agg, out_dir)
    return saved


# -------------------------
# Output for ML (ingredients/*.json + dataset.jsonl)
# -------------------------
def export_ingredient_json(word: str, agg: BasketAggregate, folder_hash: str, source_files: List[str]) -> Path:
    INGREDIENTS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "ingredient.ml_record.v1",
        "word": word,
        "normalized_word": agg.normalized_word,
        "created_at": utc_now_iso(),
        "folder_hash": folder_hash,
        "source_files": source_files,
        # 学習に使える形（まずは“語彙集合”として）
        "groups": agg.groups,
        "items": [
            {"text": it.text, "key": it.key, "count": it.count}
            for it in sorted(agg.items.values(), key=lambda x: x.count, reverse=True)
        ],
    }
    out = INGREDIENTS_DIR / f"{safe_filename(word)}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out

def rebuild_dataset_jsonl() -> None:
    INGREDIENTS_DIR.mkdir(parents=True, exist_ok=True)
    items = sorted(INGREDIENTS_DIR.glob("*.json"))
    lines: List[str] = []
    for p in items:
        data = json.loads(p.read_text(encoding="utf-8"))
        lines.append(json.dumps(data, ensure_ascii=False))
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    DATASET_PATH.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


# -------------------------
# main
# -------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="Fruit Basket miner (data-scan + diff-skip)")
    parser.add_argument("--out", default=str(OUTPUT_DIR), help="output directory (default: ./output)")
    parser.add_argument("--data", default=str(DATA_DIR), help="data directory (default: ./data)")
    parser.add_argument("--word", default=None, help="process only one word (folder name) if set")
    parser.add_argument("--show", choices=["none", "diff"], default="none", help="print mode")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    data_dir = Path(args.data).resolve()

    if not data_dir.exists():
        raise FileNotFoundError(f"data dir not found: {data_dir}")

    index = load_index()
    index_items: Dict[str, Any] = index.get("items", {})

    # 対象フォルダ列挙
    folders = [p for p in sorted(data_dir.iterdir()) if p.is_dir()]
    if args.word:
        folders = [p for p in folders if p.name == args.word]
        if not folders:
            raise FileNotFoundError(f"word folder not found in data/: {args.word}")

    processed = 0
    skipped = 0

    for folder in folders:

        # 空フォルダはスキップ（運用上ふつうに起こる）
        if not any(folder.glob("*.txt")):
            print(f"⚠️ skip (no txt): {folder.name}")
            skipped += 1
            continue

        word = folder.name

        folder_hash, source_files = compute_folder_hash(folder)
        prev = index_items.get(word)

        if prev and prev.get("folder_hash") == folder_hash:
            skipped += 1
            continue

        # 差分あり → 集計
        agg_path = mine_folder(word, folder, out_dir, show=args.show)
        agg_data = json.loads(Path(agg_path).read_text(encoding="utf-8"))
        # dataclassに戻さず、保存直後のjsonをそのまま使っても良いが、最低限戻す
        agg = load_aggregate_if_exists(word, out_dir)
        if agg is None:
            raise RuntimeError("aggregate save/load failed")

        ingredient_path = export_ingredient_json(word, agg, folder_hash, source_files)

        index_items[word] = {
            "folder_hash": folder_hash,
            "updated_at": utc_now_iso(),
            "source_files": source_files,
            "aggregate_path": str(Path(agg_path).relative_to(PROJECT_ROOT)),
            "ingredient_path": str(ingredient_path.relative_to(PROJECT_ROOT)),
        }
        processed += 1
        print(f"✅ processed: {word}")

    index["items"] = index_items
    save_index(index)

    # dataset.jsonl は毎回再生成（量が増えても軽い。気になるなら差分追記方式に後で変更可能）
    rebuild_dataset_jsonl()

    print(f"\n--- summary ---")
    print(f"processed: {processed}")
    print(f"skipped (no diff): {skipped}")
    print(f"index: {INDEX_PATH}")
    print(f"dataset: {DATASET_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
