#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/.." && pwd)"

fail() { printf 'ERROR: %s\n' "$1" >&2; exit 1; }
check_file_exists() { local rel="$1"; [[ -f "$repo_root/$rel" ]] || fail "缺少文件 $rel"; }
check_heading() { local file="$1"; local heading="$2"; rg -qxF -- "$heading" "$file" >/dev/null || fail "$(basename "$file") 缺少标题：$heading"; }

printf '检查基础文件...\n'
for file in README.md AGENTS.md CLAUDE.md SOURCES.md personas/TEMPLATE.md examples/组合示例.md world/人物关系索引.md knowledge/README.md knowledge/DEFAULT_INDEX.md knowledge/INDEX.md knowledge/REDIRECTS.md knowledge/manifest.json scripts/sync_bwiki.py sources/角色页面.txt; do check_file_exists "$file"; done
grep -qx '@AGENTS.md' "$repo_root/CLAUDE.md" || fail 'CLAUDE.md 必须只包含 @AGENTS.md'

printf '检查同步器回归测试...\n'
python3 -m unittest discover -s "$repo_root/tests" -v

printf '检查 BWiki 知识库...\n'
python3 "$repo_root/scripts/sync_bwiki.py" --check

printf '检查角色文件结构...\n'
while IFS= read -r file; do
  base="$(basename "$file")"; [[ "$base" == TEMPLATE.md ]] && continue
  for heading in '## 任务' '## 设定基准' '## 角色档案' '## 角色核心' '## 与用户的默认关系' '## 语言风格' '## 角色口吻要点' '## 战斗与游戏设定' '## 示例对话风格' '## 时装参考' '## 禁止事项' '## 最终执行准则'; do check_heading "$file" "$heading"; done
  rg -n '^(## 官方口吻参考|## 语感参考)$' "$file" >/dev/null || fail "$base 缺少口吻参考标题"
  rg -n '^## 适合.+提及的细节$' "$file" >/dev/null || fail "$base 缺少“适合角色提及的细节”标题"
done < <(find "$repo_root/personas" -maxdepth 1 -type f -name '*.md' | sort)

printf '检查索引...\n'
while IFS= read -r file; do
  base="$(basename "$file")"; [[ "$base" == TEMPLATE.md ]] && continue
  grep -Fq "(personas/$base)" "$repo_root/README.md" || fail "README.md 未收录 personas/$base"
  grep -Fq "personas/$base" "$repo_root/SOURCES.md" || fail "SOURCES.md 未登记 personas/$base"
done < <(find "$repo_root/personas" -maxdepth 1 -type f -name '*.md' | sort)
while IFS= read -r file; do
  base="$(basename "$file")"; [[ "$base" == README.md ]] && continue
  grep -Fq "(world/$base)" "$repo_root/README.md" || fail "README.md 未收录 world/$base"
  grep -Fq "($base)" "$repo_root/world/README.md" || fail "world/README.md 未收录 $base"
  grep -Fq "world/$base" "$repo_root/SOURCES.md" || fail "SOURCES.md 未登记 world/$base"
done < <(find "$repo_root/world" -maxdepth 1 -type f -name '*.md' | sort)
for link in '(personas/TEMPLATE.md)' '(examples/组合示例.md)' '(SOURCES.md)'; do grep -Fq "$link" "$repo_root/README.md" || fail "README.md 未收录 $link"; done
printf '全部检查通过。\n'
