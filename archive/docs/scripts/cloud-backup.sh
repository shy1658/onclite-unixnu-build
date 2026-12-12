#!/usr/bin/env bash
# 云电脑上收集 onclite / iPadOS 17.7.11 项目的重要文件并推送到 GitHub。
#
# 一行调用：
#   GH_TOKEN=ghp_xxx bash -c "$(curl -fsSL https://raw.githubusercontent.com/shy1658/onclite-unixnu-build/main/scripts/cloud-backup.sh)"
#
# 收集内容：三个源码树的本地改动(diff/status/log)、配置与设备树、构建日志、
# 小体积固件产物。产物推到独立分支 cloud-backup-<时间戳>，不影响 main。
set -euo pipefail

W="${WORKDIR:-$HOME/onclite-build}"
REPO="https://github.com/shy1658/onclite-unixnu-build.git"
STAMP="$(date +%Y%m%d-%H%M%S)"
S="$W/cloud-backup"
BR="cloud-backup-$STAMP"

[ -d "$W" ] || { echo "找不到工作目录 $W"; exit 1; }

echo "== 清理并建目录 =="
rm -rf "$S"
mkdir -p "$S/diffs" "$S/config" "$S/logs" "$S/firmware"

echo "== 1/5 源码树本地改动 =="
for t in edk2-msm-onclite UniXNU UniXNU-onclite; do
  d="$W/$t"
  [ -d "$d/.git" ] || { echo "  - $t 不存在，跳过"; continue; }
  echo "  - $t"
  git -C "$d" diff            > "$S/diffs/$t.diff"         2>/dev/null || true
  git -C "$d" diff --staged   > "$S/diffs/$t.staged.diff"  2>/dev/null || true
  git -C "$d" status --short  > "$S/diffs/$t.status.txt"   2>/dev/null || true
  git -C "$d" log --oneline -15 > "$S/diffs/$t.log.txt"    2>/dev/null || true
  git -C "$d" rev-parse HEAD  > "$S/diffs/$t.head.txt"     2>/dev/null || true
  git -C "$d" ls-files --others --exclude-standard 2>/dev/null | head -60 > "$S/diffs/$t.untracked.txt" || true
done

echo "== 2/5 配置与设备树 =="
cp -f "$W/UniXNU-onclite/board.toml" "$S/config/" 2>/dev/null || true
find "$W/UniXNU-onclite" -maxdepth 3 \( -name '*.toml' -o -name '*.dts' -o -name '*.dtsi' \) -size -300k 2>/dev/null | head -40 > "$S/config/_list.txt" || true
while read -r f; do [ -n "$f" ] && cp -f "$f" "$S/config/" 2>/dev/null; done < "$S/config/_list.txt"
rm -f "$S/config/_list.txt"
find "$W" -maxdepth 2 -name 'unixnu*.toml' 2>/dev/null | while read -r f; do cp -f "$f" "$S/config/" 2>/dev/null || true; done

echo "== 3/5 构建日志 =="
find "$W" -name '*.log' -size -3M 2>/dev/null | head -20 > "$S/logs/_list.txt" || true
while read -r f; do [ -n "$f" ] && cp -f "$f" "$S/logs/" 2>/dev/null; done < "$S/logs/_list.txt"
rm -f "$S/logs/_list.txt"

echo "== 4/5 固件产物 =="
cp -f "$W/edk2-msm-onclite/boot-onclite.img" "$S/firmware/" 2>/dev/null || true
for f in "$W/edk2-msm-onclite/workspace/Build/onclite/RELEASE_CLANG38/AARCH64/DxeCore.efi" \
         "$W/edk2-msm-onclite/workspace/Build/onclite/RELEASE_GCC5/AARCH64/DxeCore.efi"; do
  [ -f "$f" ] && cp -f "$f" "$S/firmware/$(basename $(dirname $(dirname $(dirname "$f"))))-DxeCore.efi" 2>/dev/null || true
done

echo "== 5/5 清单 =="
{
  echo "stamp: $STAMP"
  echo "host:  $(hostname)"
  echo "date:  $(date -Is)"
  echo "work:  $W"
  echo
  echo "== 源码树 HEAD =="
  for t in edk2-msm-onclite UniXNU UniXNU-onclite; do
    echo "$t: $(git -C "$W/$t" rev-parse HEAD 2>/dev/null || echo n/a)"
  done
  echo
  echo "== 文件 =="
  find "$S" -type f -printf '%10s  %p\n' 2>/dev/null | sort -k2
} > "$S/MANIFEST.txt"

echo
echo "收集完成，清单如下："
cat "$S/MANIFEST.txt"
echo

echo "== 推送到 GitHub =="
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
git clone --depth 1 "$REPO" "$T/repo" >/dev/null 2>&1
cp -a "$S" "$T/repo/cloud-backup"
cd "$T/repo"
git config user.name  shy1658
git config user.email 1725757185@qq.com
git add cloud-backup
if git diff --cached --quiet; then
  echo "没有新文件，无需推送"
  exit 0
fi
git commit -m "cloud backup $STAMP: diffs, config, logs, firmware"

if [ -n "${GH_TOKEN:-}" ]; then
  HDR="Authorization: Basic $(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)"
  git -c credential.helper= -c http.extraHeader="$HDR" push origin "HEAD:refs/heads/$BR"
else
  git push origin "HEAD:refs/heads/$BR"
fi

echo
echo "完成。分支：$BR"
echo "https://github.com/shy1658/onclite-unixnu-build/tree/$BR/cloud-backup"
