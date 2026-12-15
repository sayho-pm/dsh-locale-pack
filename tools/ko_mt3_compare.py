#!/usr/bin/env python3
"""한국어 델타 키를 Hy-MT3로 번역해 현재 locale/ko 값과 차이를 본다 (덮어쓰지 않음).

    python3 tools/ko_mt3_compare.py            # MT3로 뽑아 현재 값과 비교
    python3 tools/ko_mt3_compare.py --reuse    # 이미 뽑은 /tmp/ko_mt3.json 재사용
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path("/tmp/ko_mt3.json")
DIFF = Path("/tmp/ko_mt3_diff.json")


def load_worker():
    spec = importlib.util.spec_from_file_location("tw", ROOT / "tools" / "translate_worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def delta_keys(baseline: dict) -> dict[str, list[str]]:
    backups = sorted(ROOT.glob("tools/en.baseline.pre-*.json.bak"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    if not backups:
        raise SystemExit("이전 기준선 백업을 찾지 못했습니다")
    previous = json.loads(backups[0].read_text(encoding="utf-8"))
    out: dict[str, list[str]] = {}
    for ns, keys in baseline.items():
        old = previous.get(ns, {})
        for key, value in keys.items():
            if key not in old or old[key] != value:
                out.setdefault(ns, []).append(key)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--pace", type=float, default=0.0)
    args = ap.parse_args()

    baseline = json.loads((ROOT / "tools" / "en.baseline.json").read_text(encoding="utf-8"))
    plan = delta_keys(baseline)

    b: dict[str, dict[str, str]] = {}
    if args.reuse and OUT.exists():
        b = json.loads(OUT.read_text(encoding="utf-8"))
    todo = {ns: [k for k in keys if k not in b.get(ns, {})] for ns, keys in plan.items()}
    todo = {ns: keys for ns, keys in todo.items() if keys}
    if todo:
        worker = load_worker()
        worker.load_env_keys()
        worker.CHAIN[:] = [worker.LOCAL_CHAIN]
        log = {"ok": 0, "failures": 0, "gate_failures": 0, "dropped": 0, "batches": 0}
        for ns, keys in todo.items():
            batch = {k: baseline[ns][k] for k in keys}
            for i in range(0, len(batch), 25):
                part = dict(list(batch.items())[i:i + 25])
                result = worker.translate_batch("ko", ns, part, log)
                if result:
                    b.setdefault(ns, {}).update(result)
                if args.pace:
                    time.sleep(args.pace)
        OUT.write_text(json.dumps(b, ensure_ascii=False, indent=1), encoding="utf-8")
    total_b = sum(len(v) for v in b.values())
    print(f"MT3 {total_b:,}키 -> {OUT}")

    diff = []
    same = 0
    for ns, keys in plan.items():
        path = ROOT / "locale" / "ko" / f"{ns}.json"
        cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for key in keys:
            av = cur.get(key)
            bv = b.get(ns, {}).get(key)
            if bv is None:
                continue
            if av == bv:
                same += 1
            else:
                diff.append({"ns": ns, "key": key, "en": baseline[ns][key], "cur": av, "mt3": bv})
    DIFF.write_text(json.dumps(diff, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"같음 {same:,} · 다름 {len(diff):,} -> {DIFF}")
    for d in diff[:25]:
        print(f"  [{d['ns']}.{d['key']}]")
        print(f"    EN : {d['en'][:100]}")
        print(f"    지금: {d['cur']}")
        print(f"    MT3 : {d['mt3']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
