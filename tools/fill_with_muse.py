#!/usr/bin/env python3
"""alpha.2 누락 키를 Muse Spark 1.3c로만 채운다.

다른 모델로 대체하지 않는다(CHAIN[0]만 사용, 실패 시 같은 모델 재시도).
입력: ~/워크스페이스/DSH_한국어플러그인/a2_muse_todo.json
사용: python3 tools/fill_with_muse.py [--plan <경로>] [--pace 5] [--dry-run]

Muse Spark 1.3c는 Responses API만 받는다(CHAIN[0]: opencode-go). OpenRouter 경유 금지.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import time
from collections import defaultdict

import translate_worker as tw

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PLAN = ROOT.parent / "a2_muse_todo.json"
MAX_TRY = 3


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", type=pathlib.Path, default=DEFAULT_PLAN)
    ap.add_argument("--pace", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    todo = json.loads(args.plan.read_text(encoding="utf-8"))
    tw.load_env_keys()
    provider, url, key_env, model, protocol = tw.CHAIN[0]
    print(f"사슬: {provider}/{model} ({protocol})", flush=True)

    groups = defaultdict(lambda: defaultdict(dict))
    for row in todo:
        groups[row["lang"]][row["ns"]][row["key"]] = row["en"]

    done = 0
    failed: list[str] = []
    for lang in sorted(groups):
        for ns in sorted(groups[lang]):
            src = dict(groups[lang][ns])
            merged: dict[str, str] = {}
            for start in range(0, len(src), 8):
                batch = {k: src[k] for k in list(src)[start:start + 8]}
                picked: dict[str, object] = {}
                for attempt in range(1, MAX_TRY + 1):
                    text, error, status = tw.call_model(
                        provider, url, key_env, model, protocol, tw.build_prompt(lang, batch))
                    parsed = tw.parse_json_block(text) if text else None
                    if not parsed:
                        print(f"  [{lang}/{ns}] 시도 {attempt}: 응답 없음 ({status} {error or ''})", flush=True)
                        if status == 402 or "insufficient balance" in (error or "").lower():
                            print("[중단] Muse 크레딧 부족. 다른 모델로 대체하지 않고 종료한다.", flush=True)
                            return 2
                        time.sleep(args.pace * attempt)
                        continue
                    picked = {k: v for k, v in parsed.items() if k in batch and isinstance(v, str)}
                    problems = tw.gate_batch(lang, batch, picked)
                    if not problems and len(picked) == len(batch):
                        break
                    print(f"  [{lang}/{ns}] 시도 {attempt}: 게이트/누락 {problems or len(batch) - len(picked)}", flush=True)
                    time.sleep(args.pace * attempt)
                if len(picked) != len(batch) or tw.gate_batch(lang, batch, picked):
                    failed.extend(f"{lang}/{ns}.{k}" for k in batch if k not in picked)
                merged.update({k: picked[k] for k in picked if k in batch})
                done += len(merged)
                time.sleep(args.pace)
            if merged and not args.dry_run:
                existing = tw.existing_keys(lang, ns)
                existing.update(merged)
                tw.save_namespace(lang, ns, existing)
                print(f"  ✓ {lang}/{ns}: {len(merged)}키 저장", flush=True)

    print(f"완료 {done}건 / 실패 {len(failed)}건", flush=True)
    if failed:
        print("미해결:", ", ".join(failed[:20]), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
