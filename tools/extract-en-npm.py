#!/usr/bin/env python3
"""npm 패키지에서 영문 사전을 뽑는다. 설치 없이 어떤 DSH 버전이든 기준선을 만들 수 있다.

    npm install --prefix <dir> @deepseek-ai/dsh@<version>
    python3 tools/extract-en-npm.py --root <dir> --out tools/en.<version>.json

extract-en.mjs는 설치된 앱 번들에서 `const en = {` 블록을 찾는데, 0.2.2-rc.2부터
번호표기가 바뀌어 같은 정규식이 한 건도 못 잡는다. 이 스크립트는 npm 패키지에
들어 있는 src/**/locales.ts 원본과 client.js의 register 호출을 대조해 네임스페이스를
복원한다.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ENBLOCK = re.compile(r"export const (\w*[Ee]n)\b[^{]*\{(.*?)\n\}", re.S)
KEYVAL = re.compile(
    r"(?m)^\s*'?([A-Za-z0-9._]+)'?:\s*(?:'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"|`((?:[^`\\]|\\.)*)`)"
)
REGISTER = re.compile(r"(?:ctx\.)?locale\.register\(\s*([^,]+?)\s*,\s*([^)]*?)\s*\)", re.S)
IDENT = re.compile(r"[A-Za-z_$][\w$]*")


def unescape(text: str) -> str:
    return (
        text.replace("\\'", "'")
        .replace('\\"', '"')
        .replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace("\\\\", "\\")
    )


SPREAD = re.compile(r"\.\.\.([A-Za-z_$][\w$]*)")


def skip_string(text: str, i: int) -> int:
    """여는 따옴표 위치 i에서 닫는 따옴표 바로 다음 위치를 돌려준다."""
    quote = text[i]
    i += 1
    n = len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == quote:
            return i + 1
        i += 1
    return n


def skip_ws_comments(text: str, i: int) -> int:
    n = len(text)
    while i < n:
        if text[i] in " \t\r\n":
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i)
            i = n if j < 0 else j + 2
        else:
            break
    return i


def brace_body(text: str, start: int) -> tuple[str, int]:
    """여는 중괄호 위치에서 짝이 맞는 닫는 위치까지 본문과 다음 위치를 돌려준다."""
    depth, in_s, esc, end = 0, None, False, -1
    for j in range(start, len(text)):
        c = text[j]
        if in_s:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == in_s:
                in_s = None
            continue
        if c in "\"'\"`":
            in_s = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                end = j
                break
    if end < 0:
        return "", len(text)
    return text[start + 1 : end], end + 1


def parse_pairs(body: str) -> tuple[dict[str, str], list[str]]:
    """객체 리터럴 본문에서 (문자열 쌍, 스프레드 이름)을 뽑는다.

    한 줄에 여러 키가 있는 사전(charts: ..., images: ...)과 여러 줄에 걸친
    값을 정규식 대신 문자 단위로 읽는다.
    """
    out: dict[str, str] = {}
    spreads: list[str] = []
    i, n = 0, len(body)
    while i < n:
        c = body[i]
        if c in " \t\r\n,":
            i += 1
            continue
        if body.startswith("...", i):
            m = SPREAD.match(body, i)
            if m:
                spreads.append(m.group(1))
                i = m.end()
            else:
                i += 3
            continue
        if body.startswith("//", i):
            j = body.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if body.startswith("/*", i):
            j = body.find("*/", i)
            i = n if j < 0 else j + 2
            continue
        if body[i] in "'\"":
            end = skip_string(body, i)
            key = body[i + 1 : end - 1]
            i = end
            if not key or "\n" in key:
                continue
        else:
            m = IDENT.match(body, i)
            if not m:
                i += 1
                continue
            key, i = m.group(0), m.end()
        k = skip_ws_comments(body, i)
        if k >= n or body[k] != ":":
            continue
        k = skip_ws_comments(body, k + 1)
        if k >= n:
            break
        if body[k] in "'\"`":
            end = skip_string(body, k)
            out[key] = unescape(body[k + 1 : end - 1])
            i = end
        elif body[k] in "{[":
            _, i = brace_body(body, k)
        else:
            j = k
            while j < n and body[j] not in ",}\n":
                j += 1
            i = j
    return out, spreads


def load_objects(path: Path, cache: dict | None = None) -> dict[str, dict[str, str]]:
    """한 locales 파일의 export 객체를 스프레드(...frequencyEn)까지 풀어 읽는다."""
    if cache is None:
        cache = {}
    if path in cache:
        return cache[path]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    raw: dict[str, tuple[dict[str, str], list[str]]] = {}
    for m in re.finditer(r"export const (\w+)[^=]*=\s*\{", text):
        body, _ = brace_body(text, m.end() - 1)
        raw[m.group(1)] = parse_pairs(body)
    cache[path] = {}
    resolved: dict[str, dict[str, str]] = {}
    for name, (pairs, spreads) in raw.items():
        merged = dict(pairs)
        for sp in spreads:
            if sp in raw:
                merged = {**raw[sp][0], **merged}
                continue
            # 같은 파일에 없으면 import 경로를 따라간다
            im = re.search(rf"import\s*\{{[^}}]*\b{re.escape(sp)}\b[^}}]*\}}\s*from\s*['\"]([^'\"]+)['\"]", text)
            if not im:
                continue
            target = (path.parent / im.group(1)).resolve()
            if target.suffix == "":
                target = target.with_suffix(".ts")
            if target.exists():
                other = load_objects(target, cache)
                if sp in other:
                    merged = {**other[sp], **merged}
        resolved[name] = merged
    cache[path] = resolved
    return resolved


def parse_en_blocks(source: str) -> dict[str, dict[str, str]]:
    """locales.ts 한 파일에서 `export const en = {…}` 들을 이름과 함께 뽑는다."""
    out: dict[str, dict[str, str]] = {}
    for name, body in ENBLOCK.findall(source):
        pairs: dict[str, str] = {}
        for m in KEYVAL.finditer(body):
            value = m.group(2) or m.group(3) or m.group(4) or ""
            if not value:
                continue
            pairs[m.group(1)] = unescape(value)
        if pairs:
            out[name] = pairs
    return out


def resolve_decl(token: str, client: str) -> str | None:
    pattern = rf"(?:const|let|var)\s+{re.escape(token)}\s*=\s*[\"'`]([^\"'`]+)[\"'`]"
    m = re.search(pattern, client)
    return m.group(1) if m else None


BUNDLE_CONST = re.compile(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*\{")


def bundle_objects(client: str) -> dict[str, dict[str, str]]:
    """번들(client.js)의 `const en$7={...}` 리터럴을 문자 단위로 읽는다.

    번들은 객체를 한 줄로 압축하고 값을 백틱으로 두기 때문에, 줄 단위 정규식은
    키를 하나도 못 잡는다. 같은 파일 안의 스프레드(...frequencyEn)도 풀어쓴다.
    """
    raw: dict[str, tuple[dict[str, str], list[str]]] = {}
    for m in BUNDLE_CONST.finditer(client):
        body, _ = brace_body(client, m.end() - 1)
        if not body:
            continue
        raw[m.group(1)] = parse_pairs(body)
    out: dict[str, dict[str, str]] = {}
    for name, (pairs, spreads) in raw.items():
        merged = dict(pairs)
        for sp in spreads:
            if sp in raw:
                merged = {**raw[sp][0], **merged}
        out[name] = merged
    return out


def object_literals(client: str) -> dict[str, dict[str, str]]:
    """client.js의 `const NAME = {…}` 리터럴에서 문자열 쌍만 뽑는다."""
    out: dict[str, dict[str, str]] = {}
    for m in re.finditer(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*\{", client):
        start = client.index("{", m.start())
        depth, in_s, esc, end = 0, None, False, -1
        for j in range(start, len(client)):
            c = client[j]
            if in_s:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == in_s:
                    in_s = None
                continue
            if c in "\"'`":
                in_s = c
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    end = j
                    break
        if end < 0:
            continue
        body = client[start : end + 1]
        pairs = {}
        for km in KEYVAL.finditer(body):
            value = km.group(2) or km.group(3) or km.group(4) or ""
            if value:
                pairs[km.group(1)] = unescape(value)
        if pairs:
            out[m.group(1)] = {**out.get(m.group(1), {}), **pairs}
    return out


def registers_of(client: str) -> list[tuple[str, str]]:
    """client.js의 register 호출을 (네임스페이스, 영문 식별자) 쌍으로 뽑는다."""
    out: list[tuple[str, str]] = []
    for m in REGISTER.finditer(client):
        token = m.group(1).strip()
        body = m.group(2).strip()
        if token and token[0] in "\"'`":
            ns = token[1:-1]
        else:
            ns = resolve_decl(token, client)
        if not ns:
            continue
        if body.startswith("{"):
            ident_m = re.search(r"(?:^|,)\s*en\s*(?::\s*([A-Za-z_$][\w$]*))?\s*(?:,|$)", body)
            ident = (ident_m.group(1) if ident_m and ident_m.group(1) else "en")
        else:
            ident = body.split(",")[0].strip() or "en"
        out.append((ns, ident))
    if not out:
        single = namespace_of(client)
        if single:
            out.append((single, "en"))
    return out


def namespace_of(client: str) -> str | None:
    for pattern in (r'const NS = "([^"]+)"', r"const NS = `([^`]+)`", r'const namespace = "([^"]+)"'):
        m = re.search(pattern, client)
        if m:
            return m.group(1)
    return None


SRC_REGISTER = re.compile(
    r"locale\.register\(\s*([^,]+?)\s*,\s*\{([^}]*)\}", re.S)
# register(NS, en) 형태(중괄호 없음)도 함께 본다
SRC_REGISTER_PLAIN = re.compile(
    r"locale\.register\(\s*([^,]+?)\s*,\s*([A-Za-z_$][\w$]*)\s*[,)]")
OBJECT_CACHE: dict = {}

SRC_EN_IMPORT = re.compile(
    r"import\s*\{([^}]*)\}\s*from\s*['\"](\.{1,2}/[^'\"]*locales[^'\"]*)['\"]")


def registers_from_sources(pkg: Path, sources: list[Path]) -> list[tuple[str, dict[str, str]]]:
    """번들(client.js) 대신 소스에서 register을 읽어 (네임스페이스, en 사전)를 만든다.

    한 패키지가 하위 디렉터리마다 locales.ts를 두고 서로 다른 네임스페이스를
    등록하므로, register이 있는 파일과 같은 폴더의 locales.ts를 함께 읽어야 한다.
    """
    out: list[tuple[str, dict[str, str]]] = []
    for src in sources:
        try:
            text = src.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found: list[tuple[str, str]] = []
        for m in SRC_REGISTER.finditer(text):
            ident = "en"
            im = re.search(r"\ben\s*(?::\s*([A-Za-z_$][\w$]*))?", m.group(2))
            if im and im.group(1):
                ident = im.group(1)
            found.append((m.group(1).strip(), ident))
        for m in SRC_REGISTER_PLAIN.finditer(text):
            found.append((m.group(1).strip(), m.group(2).strip()))

        for token, ident in found:
            if token.startswith(("'", '"', "`")):
                ns = token[1:-1]
            else:
                dm = re.search(rf"const\s+{re.escape(token)}\s*=\s*['\"]([^'\"]+)['\"]", text)
                ns = dm.group(1) if dm else None
            if not ns:
                continue
            # 같은 파일이든 import으로 가져온 파일이든 그 식별자의 사전을 찾는다
            pairs: dict[str, str] = {}
            candidates = [src]
            for imp in SRC_EN_IMPORT.finditer(text):
                target = (src.parent / imp.group(2)).resolve()
                if target.exists():
                    candidates.append(target)
            for cand in candidates:
                objs = load_objects(cand, OBJECT_CACHE)
                if ident in objs:
                    pairs = {**pairs, **objs[ident]}
            if not pairs:
                continue
            out.append((ns, pairs))
    return out

def extract(root: Path) -> dict[str, dict[str, str]]:
    pkgs = root / "node_modules" / "@deepseek-ai"
    if not pkgs.is_dir():
        raise SystemExit(f"패키지를 찾지 못했습니다: {pkgs}")

    result: dict[str, dict[str, str]] = {}
    skipped = 0
    for pkg in sorted(pkgs.iterdir()):
        if not pkg.is_dir():
            continue
        sources = [
            p
            for p in list(pkg.glob("src/**/*.ts")) + list(pkg.glob("src/*.ts"))
            if "locales" in p.name
        ]
        dicts: dict[str, dict[str, str]] = {}
        for src in sources:
            # 파일마다 같은 이름(en)의 블록이 달라 통째 update는 앞 파일의 키를 지운다.
            # 키 단위로 병합해 두 파일의 키를 모두 남긴다.
            for name, pairs in load_objects(src, OBJECT_CACHE).items():
                dicts[name] = {**dicts.get(name, {}), **pairs}

        client_file = pkg / "lib" / "client.js"
        client = client_file.read_text(encoding="utf-8") if client_file.exists() else ""
        if client:
            for name, pairs in bundle_objects(client).items():
                dicts[name] = {**dicts.get(name, {}), **pairs}
        # 번들이 실제로 등록하는 사전이 기준이다. register(ns, {en: en$7})에서
        # en$7 리터럴을 그대로 읽으면 네임스페이스와 사전이 정확히 붙는다.
        all_src = list(pkg.glob("src/**/*.ts")) + list(pkg.glob("src/*.ts"))
        src_regs = registers_from_sources(pkg, all_src)
        covered: set[str] = set()
        for ns, ident in registers_of(client):
            plain = re.sub(r"\$\d+$", "", ident)
            picked = dicts.get(ident) or dicts.get(plain) or dicts.get("en") \
                or dicts.get("accessDictionaries") or next(iter(dicts.values()), {})
            if picked:
                result[ns] = {**result.get(ns, {}), **picked}
                covered.add(ns)
        # 번들이 못 잡은 네임스페이스는 소스 register로 채운다
        for ns, pairs in src_regs:
            if ns not in covered:
                result[ns] = {**result.get(ns, {}), **pairs}
                covered.add(ns)
        if not covered and not dicts:
            skipped += 1

    if skipped:
        print(f"네임스페이스를 못 찾아 건너뛴 패키지 {skipped}개")
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="npm install --prefix 한 디렉터리")
    ap.add_argument("--out", help="출력 파일 (기본: tools/en.<버전>.json)")
    args = ap.parse_args()

    root = Path(args.root)
    manifest = json.loads((root / "node_modules" / "@deepseek-ai" / "dsh" / "package.json").read_text(encoding="utf-8"))
    version = manifest["version"]

    data = extract(root)
    keys = sum(len(v) for v in data.values())
    out = Path(args.out) if args.out else ROOT / "tools" / f"en.{version}.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"DSH {version}: 네임스페이스 {len(data)}개, 키 {keys:,}개 -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
