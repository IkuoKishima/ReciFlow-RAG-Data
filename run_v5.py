# run_v5.py　実行　python run_v4.py --word "玉ねぎ" --out output_v4 --show diff --repeat 5 フォルダを生成して結果を５回シリアルごとに収集
from __future__ import annotations

import argparse
import json
import re
# import os

# from openai import OpenAI
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple
# 追加 import
from uuid import uuid4

RAW_DIRNAME = "raw"

def make_run_id() -> str:
    # 見やすさ＋一意性（衝突対策）
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")

def raw_dir(out_dir: Path) -> Path:
    return out_dir / RAW_DIRNAME

def save_raw(run_id: str, word: str, out_dir: Path, source: Dict[str, Any], raw_candidates: List[str]) -> None:
    d = raw_dir(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    base = f"{run_id}__{safe_filename(word)}"

    # 生テキスト（人間が読む用）
    (d / f"{base}__raw.txt").write_text("\n".join(raw_candidates) + "\n", encoding="utf-8")

    # 機械用（sourceも残す）
    payload = {
        "run_id": run_id,
        "word": word,
        "created_at": utc_now_iso(),
        "source": source,
        "candidates": raw_candidates,
    }
    (d / f"{base}__raw.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")



PROJECT_ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_ROOT / "output"
RULES_DIR = PROJECT_ROOT / "rules"


# -------------------------
# Normalization (揃える)
# -------------------------
def normalize_text(s: str) -> str:
    s = s.strip()
    s = re.sub(r"\s+", " ", s)
    return s


def normalize_key(s: str) -> str:
    """
    同一視用のキー。
    まずは最低限：空白統一 + 小文字化（英字）程度。
    ※日本語の高度な同義語統一は後で段階的に追加する。
    """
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


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def prepare_candidates(lines: List[str]) -> List[str]:
    """
    1) 前後空白除去・空行除外
    2) 1行に複数候補が混ざっていたら分割（、 , / など）
    3) 同一run内の重複を除外（countの水増し防止）
    """
    out: List[str] = []
    for line in lines:
        t = normalize_text(line)
        if not t:
            continue

        # よくある区切りで分割（必要なら増やす）
        parts = re.split(r"[、,/／|]+", t)
        for p in parts:
            p = normalize_text(p)
            if not p:
                continue
            out.append(p)

    # 重複除外（順序維持）
    seen = set()
    uniq: List[str] = []
    for x in out:
        k = normalize_key(x)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(x)
    return uniq



# -------------------------
# Schema
# -------------------------
@dataclass
class RunRecord:
    run_id: str
    created_at: str
    source: Dict[str, Any]  # 例: {"type":"rules","path":"rules/玉ねぎ.txt"}
    candidates: List[Dict[str, Any]]  # 例: [{"text":"炒める","key":"炒める"}]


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
    items: Dict[str, BasketItem]   # key -> BasketItem
    groups: Dict[str, List[str]]   # {"core":[key..], "edge":[key..], "noise":[key..]}
    params: Dict[str, Any]         # 閾値など


# -------------------------
# Rules loader (📘テキスト候補の供給源)
# -------------------------
def load_candidates_from_rules(word: str) -> Tuple[Dict[str, Any], List[str]]:
    # rules/玉ねぎ.txt を優先（無ければ rules/default.txt を見る）
    p = RULES_DIR / f"{word}.txt"
    if not p.exists():
        p = RULES_DIR / "default.txt"
    if not p.exists():
        raise FileNotFoundError(
            f"rules file not found. Create: rules/{word}.txt (or rules/default.txt)"
        )

    lines = p.read_text(encoding="utf-8").splitlines()
    candidates = []
    for line in lines:
        t = normalize_text(line)
        if not t or t.startswith("#"):
            continue
        candidates.append(t)

    source = {"type": "rules", "path": str(p.relative_to(PROJECT_ROOT))}
    return source, candidates

# -------------------------
# Rules loader (💬LLM候補の供給源　因みにOpenAiが入っていないと即クラッシュを避けるために冒頭の分岐追加)
# -------------------------
def load_candidates_from_llm(word: str) -> Tuple[Dict[str, Any], List[str]]:
    try:
        from openai import OpenAI
    except ImportError as e:
        raise RuntimeError("openai が未インストールです。`pip install openai` を実行してください") from e

    client = OpenAI()  # OPENAI_API_KEY を環境変数に入れておく

    prompt = f"""
あなたは料理の知識を持つアシスタントです。
入力語から連想される「料理での関連キーワード」を20個、重複なしで箇条書きしてください。

入力語: {word}

出力ルール:
- 1行に1語
- 記号や番号は付けない（テキストだけ）
""".strip()

    resp = client.responses.create(
        model="gpt-4.1",
        input=prompt,
    )

    text = resp.output_text  # 公式SDKの代表的な取り出し方
    lines = text.splitlines()

    source = {"type": "llm", "model": "gpt-4.1"}
    return source, lines


# -------------------------
# Aggregate IO  （ここで集計、データの重複やグループを管理している）
# -------------------------
def aggregate_path(word: str, out_dir: Path) -> Path:
    return out_dir / f"{safe_filename(word)}__aggregate.json"


def load_aggregate_if_exists(word: str, out_dir: Path) -> BasketAggregate | None:
    p = aggregate_path(word, out_dir)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    # dataclassへ戻す（最低限）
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
    payload = asdict(agg)
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# -------------------------
# Merge (足す) + Count (数える)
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

    # 見やすいように count 降順に並べる
    def sort_keys(keys: List[str]) -> List[str]:
        return sorted(keys, key=lambda k: agg.items[k].count, reverse=True)

    agg.groups = {
        "core": sort_keys(core), # 何回も出るワード
        "edge": sort_keys(edge), # たまに出るワード
        "noise": sort_keys(noise), # １回しかでないワード
    }


# -------------------------
# Runner（抽出データ絞り込みと正規化はここで行う）
# -------------------------

"""
    mine_once： パイプラインの司令塔（どの順で通すか）
    prepare_candidates： 抽出結果の“一次整形”（フィルタ）
    normalize_key： 同一視のルール（キー化）
    apply_run： count蓄積（“揺れ”を数に変換）
    regroup： 核/周辺/ノイズの仕分け
    save_aggregate： 保存（状態のスナップショット）
"""

def mine_once(word: str, out_dir: Path, limit: int | None = None, show: str = "none") -> Path:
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

    source, raw_candidates = load_candidates_from_rules(word) # ✅こちらはtxtにテスト検索項目を入れて実行するタイプ
    # source, raw_candidates = load_candidates_from_llm(word) # ✅こちらでLLMに実際に繋げられるが、従量課金を避ける為今は上を使用
    
    # ここを追加する事で、同じ行の重複を潰す、これがLLMで想定外の回答が来た時、表記の揺れを絞り込む
    raw_candidates = prepare_candidates(raw_candidates)

    if limit is not None:
        raw_candidates = raw_candidates[: max(0, limit)]

    run_id = make_run_id()
    created_at = utc_now_iso()

    # raw保存（v4の命綱）
    save_raw(run_id, word, out_dir, source, raw_candidates)   # ✅runごとに保存している

    candidates = [{"text": t, "key": normalize_key(t)} for t in raw_candidates]
    run = RunRecord(run_id=run_id, created_at=created_at, source=source, candidates=candidates)

    apply_run(agg, run)
    regroup(agg)

    # diff表示（脳を殺さない）上のraw_で下のアグリゲートの重複するものから新規の意味だけを語彙集合として正しく検出させることができている
    if show == "diff":
        new_keys = [k for k in agg.items.keys() if k not in prev_keys]
        if new_keys:
            print("🆕 new items:")
            for k in new_keys:
                print(" -", agg.items[k].text)
        else:
            print("🆕 new items: (none)")

    saved = save_aggregate(agg, out_dir)  # ✅ここで正規化・集約をする
    return saved



def main() -> int:
    parser = argparse.ArgumentParser(description="Fruit Basket miner (rules-based v2)")
    parser.add_argument("--word", required=True, help="input word (e.g., 玉ねぎ)")
    parser.add_argument("--out", default=str(OUTPUT_DIR), help="output directory (default: ./output)")
    parser.add_argument("--repeat", type=int, default=1, help="how many times to run mining")
    parser.add_argument("--limit", type=int, default=None, help="limit candidates per run (debug)")
    parser.add_argument("--show", choices=["none", "diff"], default="none", help="print mode")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()

    last_path = None
    for _ in range(max(1, args.repeat)):
        last_path = mine_once(args.word, out_dir, limit=args.limit, show=args.show)

    print(f"✅ saved aggregate: {last_path}")
    print(f" - word: {args.word}")
    print(f" - repeats: {args.repeat}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
