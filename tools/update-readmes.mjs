#!/usr/bin/env node
/**
 * README 숫자 동기화 — 릴리스마다 바뀌는 값(버전·키 수·문구 수·번들 크기)을
 * 모든 README*.md 에서 같은 값으로 맞춘다.
 *
 *   node tools/update-readmes.mjs           # 값 갱신
 *   node tools/update-readmes.mjs --check   # 어긋난 파일만 보고 (종료코드 1)
 *
 * 각 README 끝의 pack-facts 주석이 직전 값을 들고 있고, 그 문자열을 새 값으로
 * 바꾼다. 언어별 문장 구조를 몰라도 되도록 숫자 문자열만 치환한다.
 */
import { readFileSync, writeFileSync, readdirSync, statSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const check = process.argv.includes('--check');

const baseline = JSON.parse(readFileSync(join(root, 'tools', 'en.baseline.json'), 'utf8'));
const keys = Object.values(baseline).reduce((n, ns) => n + Object.keys(ns).length, 0);

const localeDir = join(root, 'locale');
const languages = readdirSync(localeDir, { withFileTypes: true })
  .filter((d) => d.isDirectory() && !d.name.startsWith('_')).length;

let entries = 0;
for (const lang of readdirSync(localeDir, { withFileTypes: true })) {
  if (!lang.isDirectory() || lang.name.startsWith('_')) continue;
  for (const file of readdirSync(join(localeDir, lang.name))) {
    if (!file.endsWith('.json')) continue;
    entries += Object.keys(JSON.parse(readFileSync(join(localeDir, lang.name, file), 'utf8'))).length;
  }
}

const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));
const supported = JSON.parse(readFileSync(join(root, 'SUPPORTED_DSH.json'), 'utf8'));
const bundleMb = (statSync(join(root, 'lib', 'client.js')).size / 1024 / 1024).toFixed(1);

const facts = {
  version: pkg.version,
  dsh: supported.dsh,
  languages: String(languages),
  keys: keys.toLocaleString('en-US'),
  entries: entries.toLocaleString('en-US'),
  bundle: `${bundleMb} MB`,
};

const BLOCK = /<!-- pack-facts:([^>]*?)-->/s;

function parseFacts(text) {
  const m = text.match(BLOCK);
  if (!m) return null;
  const out = {};
  const re = /(\w+)=("([^"]*)"|\S+)/g;
  let hit;
  while ((hit = re.exec(m[1])) !== null) {
    out[hit[1]] = hit[3] !== undefined ? hit[3] : hit[2];
  }
  return out;
}

function renderFacts(f) {
  return `<!-- pack-facts: version=${f.version} dsh=${f.dsh} languages=${f.languages} keys=${f.keys} entries=${f.entries} bundle="${f.bundle}" -->`;
}

// 문장 속에서 함께 바뀌는 표기(천 단위 구분·MB)를 그대로 치환한다.
function replaceAll(text, from, to) {
  if (!from || !to || from === to) return text;
  return text.split(from).join(to);
}

const files = readdirSync(root).filter((f) => /^README(\.[\w-]+)?\.md$/.test(f));

// 언어 바(맨 위 <p align="right">)는 각 파일에서 자기 언어가 굵게 표시되고 자기 파일로
// 링크가 걸리지 않아야 한다. README.md를 복사해 만든 파일에서 이 부분을 안 고치면
// 들어가도 위쪽 바가 영어로 남는다.
const NAV_LABELS = {
  'README.md': 'English',
  'README.ko.md': '한국어',
  'README.zh-TW.md': '繁體中文',
  'README.id.md': 'Bahasa Indonesia',
  'README.vi.md': 'Tiếng Việt',
  'README.tr.md': 'Türkçe',
};

function navProblems(file, text) {
  const want = NAV_LABELS[file];
  if (!want) return [];
  const block = (text.match(/<p align="right">[\s\S]*?<\/p>/) || [''])[0];
  if (!block) return ['언어 바 없음'];
  const out = [];
  const strong = (block.match(/<strong>([^<]*)<\/strong>/) || [])[1];
  if (strong !== want) out.push(`언어 바 자기 표시 "${strong || '없음'}" (기대 "${want}")`);
  if (file !== 'README.md' && block.includes(`href="${file}"`)) out.push('언어 바에 자기 파일 링크');
  return out;
}

let stale = 0;

for (const file of files) {
  const path = join(root, file);
  const text = readFileSync(path, 'utf8');
  const old = parseFacts(text);
  if (!old) {
    console.log(`${file}: pack-facts 주석이 없다 — 추가 필요`);
    stale += 1;
    continue;
  }

  const diffs = Object.keys(facts).filter((k) => String(old[k]) !== String(facts[k]));
  // 주석은 갱신됐는데 본문 자리가 늦은 경우(이미지 대체 텍스트·숫자 문장·도구 목록 주석)까지
  // 확인한다. 본문에 어떤 낡은 값이 있을지는 도구가 알 수 없으므로 '현행 값이 실제로
  // 들어 있는가'만 검사한다.
  const bodyMissing = [facts.keys, facts.entries, facts.dsh].filter((v) => !text.includes(v));
  const nav = navProblems(file, text);
  if (!diffs.length && !bodyMissing.length && !nav.length) continue;

  const report = [...diffs.map((k) => `${k} ${old[k]} → ${facts[k]}`),
                 ...bodyMissing.map((v) => `본문에 ${v} 없음`),
                 ...nav];
  if (check) {
    console.log(`${file}: ${report.join(', ')}`);
    stale += 1;
    continue;
  }
  if (!diffs.length) {
    console.log(`${file}: ${report.join(', ')} — 직접 고친다`);
    stale += 1;
    continue;
  }

  let next = text;
  for (const key of diffs) {
    // 문구 수·키 수는 본문 여러 곳에 나오므로 전부 바꾼다.
    next = replaceAll(next, old[key], facts[key]);
  }
  next = next.replace(BLOCK, renderFacts(facts));
  writeFileSync(path, next, 'utf8');
  console.log(`${file}: ${diffs.join(', ')} 갱신`);
}

if (check && stale) {
  console.log(`\nREADME ${stale}개가 최신 값과 다르다 — node tools/update-readmes.mjs 로 맞춘다`);
  process.exit(1);
}
if (!stale) console.log(`README ${files.length}개 모두 최신 (version ${facts.version}, ${facts.languages} languages, ${facts.entries} entries, ${facts.bundle})`);
