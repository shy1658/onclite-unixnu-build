#!/usr/bin/env bash
# 云电脑上完整归档 onclite / iPadOS 17.7.11 项目，推送到 GitHub。
# 含大文件（MSM8953_UEFI.fd 32MB、payload.img 192MB）——超过 100MB 的自动分卷。
#
# 一行调用：
#   GH_TOKEN=ghp_xxx bash -c "$(curl -fsSL https://raw.githubusercontent.com/shy1658/onclite-unixnu-build/main/scripts/archive-project.sh)"
#
# 产出两个地方：
#   1. git 分支 archive-<时间戳>   —— 全部文件（大文件分卷，可 cat 合回）
#   2. GitHub Release            —— 完整 tarball，直接下载（失败不阻断）
set -uo pipefail

W="${WORKDIR:-$HOME/onclite-build}"
REPO="shy1658/onclite-unixnu-build"
REPO_URL="https://github.com/$REPO.git"
API="https://api.github.com/repos/$REPO"
STAMP="$(date +%Y%m%d-%H%M%S)"
S="$W/archive"
BR="archive-$STAMP"
TAG="v-archive-$STAMP"
CHUNK=90m            # 分卷大小，GitHub 单文件上限 100MB
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT

[ -d "$W" ] || { echo "找不到工作目录 $W"; exit 1; }
[ -n "${GH_TOKEN:-}" ] || echo "警告：未设置 GH_TOKEN，推送可能失败"

echo "=========================================="
echo " onclite 项目完整归档  $STAMP"
echo "=========================================="

rm -rf "$S"; mkdir -p "$S"/{diffs,config,logs,firmware,payload,docs}

# ---------- 1. 源码树本地改动 ----------
echo
echo "[1/7] 源码树本地改动"
for t in edk2-msm-onclite UniXNU UniXNU-onclite; do
  d="$W/$t"
  if [ -d "$d/.git" ]; then
    echo "  - $t"
    git -C "$d" diff            > "$S/diffs/$t.diff"          2>/dev/null
    git -C "$d" diff --staged   > "$S/diffs/$t.staged.diff"   2>/dev/null
    git -C "$d" status --short  > "$S/diffs/$t.status.txt"    2>/dev/null
    git -C "$d" log --oneline -30 > "$S/diffs/$t.log.txt"     2>/dev/null
    git -C "$d" rev-parse HEAD  > "$S/diffs/$t.head.txt"      2>/dev/null
    git -C "$d" ls-files --others --exclude-standard 2>/dev/null | head -80 > "$S/diffs/$t.untracked.txt"
    git -C "$d" remote -v       > "$S/diffs/$t.remotes.txt"   2>/dev/null
  else
    echo "  - $t 不存在，跳过"
  fi
done

# ---------- 2. 配置与设备树 ----------
echo
echo "[2/7] 配置与设备树"
find "$W/UniXNU-onclite" -maxdepth 4 \( -name '*.toml' -o -name '*.dts' -o -name '*.dtsi' \) -size -500k 2>/dev/null > "$T/cfglist"
find "$W" -maxdepth 2 -name 'unixnu*.toml' 2>/dev/null >> "$T/cfglist"
[ -f "$W/UniXNU-onclite/board.toml" ] && echo "$W/UniXNU-onclite/board.toml" >> "$T/cfglist"
sort -u "$T/cfglist" | while read -r f; do
  [ -f "$f" ] || continue
  rel="${f#$W/}"
  mkdir -p "$S/config/$(dirname "$rel")"
  cp -f "$f" "$S/config/$rel" 2>/dev/null
  echo "  + $rel"
done

# ---------- 3. 构建日志 ----------
echo
echo "[3/7] 构建日志"
find "$W" -name '*.log' -size -5M 2>/dev/null | head -40 | while read -r f; do
  rel="${f#$W/}"
  mkdir -p "$S/logs/$(dirname "$rel")"
  cp -f "$f" "$S/logs/$rel" 2>/dev/null
  echo "  + $rel"
done

# ---------- 4. 固件产物 ----------
echo
echo "[4/7] 固件产物"
FW="$W/edk2-msm-onclite"
for f in "$FW/boot-onclite.img" "$FW/workspace/Build/onclite/RELEASE_CLANG38/FV/MSM8953_UEFI.fd"; do
  [ -f "$f" ] && { cp -f "$f" "$S/firmware/"; echo "  + $(basename "$f")  ($(du -h "$f" | cut -f1))"; }
done
find "$FW/workspace/Build/onclite" -name 'DxeCore.efi' 2>/dev/null | while read -r f; do
  rel="${f#$FW/workspace/Build/onclite/}"
  mkdir -p "$S/firmware/dxecore"
  cp -f "$f" "$S/firmware/dxecore/$(echo "$rel" | tr '/' '_')" 2>/dev/null
  echo "  + dxecore/$(echo "$rel" | tr '/' '_')"
done

# ---------- 5. payload 与设备树产物 ----------
echo
echo "[5/7] payload 与设备树产物"
OUT="$W/UniXNU/out"
if [ -d "$OUT" ]; then
  find "$OUT" -type f \( -name 'payload.img' -o -name '*.dtb' -o -name '*.macho' -o -name 'unixnu.toml' -o -name '*.img' \) -size -3G 2>/dev/null | while read -r f; do
    rel="${f#$OUT/}"
    mkdir -p "$S/payload/$(dirname "$rel")"
    cp -f "$f" "$S/payload/$rel" 2>/dev/null
    echo "  + $rel  ($(du -h "$f" | cut -f1))"
  done
fi

# ---------- 6. 文档与清单 ----------
echo
echo "[6/7] 文档与清单"
write_manifest() {
{
  echo "=========================================="
  echo " onclite 项目归档"
  echo "=========================================="
  echo "时间:  $(date -Is)"
  echo "主机:  $(hostname)"
  echo "用户:  $(id -un)"
  echo "工作目录: $W"
  echo
  echo "--- 源码树 HEAD ---"
  for t in edk2-msm-onclite UniXNU UniXNU-onclite; do
    printf '%-18s %s\n' "$t" "$(git -C "$W/$t" rev-parse HEAD 2>/dev/null || echo n/a)"
  done
  echo
  echo "--- 大文件合回方法 ---"
  echo "  cd firmware && cat MSM8953_UEFI.fd.part* > MSM8953_UEFI.fd"
  echo "  cd payload   && cat payload.img.part*    > payload.img"
  echo "  (无 .part 后缀的即是原文件，无需合回)"
  echo
  echo "--- 文件清单 ---"
  find "$S" -type f -printf '%10s  %p\n' 2>/dev/null | sort -k2
  echo
  echo "--- 总计 ---"
  du -sh "$S"
} > "$S/MANIFEST.txt"
}
write_manifest
cat "$S/MANIFEST.txt"

# ---------- 7. 分卷 + 推送 ----------
echo
echo "[7/7] 分卷并推送"

# 对所有超过 85MB 的文件分卷
find "$S" -type f -size +85M 2>/dev/null | while read -r f; do
  echo "  分卷 $(basename "$f") ($(du -h "$f" | cut -f1))"
  split -b "$CHUNK" -d -a 3 "$f" "$f.part"
  rm -f "$f"
done

git clone --depth 1 "$REPO_URL" "$T/repo" >/dev/null 2>&1 || { echo "克隆仓库失败"; exit 1; }

# 交接文档与工具脚本随仓库走，从克隆里取（工作目录里可能没有）
for f in PROJECT-STATUS.md README.md; do
  [ -f "$T/repo/$f" ] && cp -f "$T/repo/$f" "$S/docs/" 2>/dev/null && echo "  + docs/$f"
done
if [ -d "$T/repo/scripts" ]; then
  mkdir -p "$S/docs/scripts"
  cp -f "$T"/repo/scripts/*.sh "$T"/repo/scripts/*.py "$S/docs/scripts/" 2>/dev/null
  echo "  + docs/scripts/ ($(ls "$S/docs/scripts" | wc -l) 个)"
fi

# 文档就位后重写清单，让 MANIFEST 包含 docs/
write_manifest
echo "  (MANIFEST 已更新)"

rm -rf "$T/repo/archive"
cp -a "$S" "$T/repo/archive"
cd "$T/repo"
git config user.name  shy1658
git config user.email 1725757185@qq.com
git add archive
if git diff --cached --quiet; then
  echo "没有新文件"; exit 0
fi
git commit -m "Archive $STAMP: full project state for handover

Includes source diffs, config and device tree, build logs, firmware
(boot-onclite.img, MSM8953_UEFI.fd, DxeCore.efi) and payload.img.
Files over 85MB are split into .partNNN chunks; reassemble with cat."

if [ -n "${GH_TOKEN:-}" ]; then
  HDR="Authorization: Basic $(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)"
  git -c credential.helper= -c http.extraHeader="$HDR" push origin "HEAD:refs/heads/$BR" || { echo "推送失败"; exit 1; }
else
  git push origin "HEAD:refs/heads/$BR" || { echo "推送失败（未设置 GH_TOKEN 且无 git 凭据）"; exit 1; }
fi
echo "✓ git 分支 $BR 已推送"

# ---------- 可选：GitHub Release 完整 tarball（失败不阻断） ----------
echo
echo "尝试创建 GitHub Release（完整 tarball，失败不影响 git 分支）"
TAR="$T/onclite-archive-$STAMP.tar.gz"
tar czf "$TAR" -C "$W" archive 2>/dev/null
TAR_SIZE=$(du -h "$TAR" | cut -f1)
echo "  tarball: $TAR_SIZE"

if [ -n "${GH_TOKEN:-}" ]; then
  # 注意：创建 Release 必须带 Content-Type: application/json，
  # 否则 curl 默认发 application/x-www-form-urlencoded，GitHub 会 400。
  RESP=$(curl -fsS -H "Authorization: token $GH_TOKEN" \
    -H "Accept: application/vnd.github+json" \
    -H "Content-Type: application/json" \
    "$API/releases" \
    -d "{\"tag_name\":\"$TAG\",\"name\":\"onclite 项目归档 $STAMP\",\"body\":\"完整归档：固件 + payload + 源码改动 + 文档。\\\\n\\\\n见 archive/ 目录与 PROJECT-STATUS.md。\",\"draft\":false,\"prerelease\":false}") || {
      echo "  创建 Release 失败（见上方 curl 报错），git 分支里已有全部文件"
      RESP=""
    }
  UPLOAD_URL=$(echo "$RESP" | grep -o '"upload_url": *"[^"]*"' | head -1 | sed 's/.*"\(https[^"]*\)"/\1/; s/{?name,label}//')
  if [ -n "$UPLOAD_URL" ]; then
    echo "  上传 tarball ($TAR_SIZE) ..."
    if curl -fsS -H "Authorization: token $GH_TOKEN" \
         -H "Content-Type: application/gzip" \
         --data-binary "@$TAR" \
         --max-time 1800 \
         "$UPLOAD_URL?name=onclite-archive-$STAMP.tar.gz" >/dev/null; then
      echo "✓ Release 已创建：https://github.com/$REPO/releases/tag/$TAG"
    else
      echo "  tarball 上传失败（可能网络慢），git 分支里已有全部文件"
    fi
  fi
fi

echo
echo "=========================================="
echo " 完成"
echo "=========================================="
echo "git 分支:  https://github.com/$REPO/tree/$BR/archive"
echo "Release:   https://github.com/$REPO/releases/tag/$TAG"
echo
echo "后人接手请先看:  https://github.com/$REPO/blob/$BR/archive/docs/PROJECT-STATUS.md"
