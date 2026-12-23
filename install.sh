#!/usr/bin/env bash
# Set up the MLX runtime and put the qwen-* commands on your PATH.
# Downloads no models; it tells you which to fetch and how.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/bin/qwen-env"
VENV="$QWEN_VENV"
BIN="${QWEN_BIN_DIR:-$HOME/.local/bin}"

# One venv holds one runtime. Each generation gets the version it was set up
# against; for 3.8 that is the version every published number was measured on.
case "$QWEN_GEN" in
  4)   MLX_VLM_VERSION=0.8.6
       REPO_4=mlx-community/Qwen4-35B-A3B-4bit; REV_4=8f55c0174eea7d6ee46ccaefdc1b59b219800209; SIZE_4="32 GB"
       REPO_8=mlx-community/Qwen4-35B-A3B-8bit; REV_8=b53e4e4ca4baad8b669c019e3d84f5235bbc3f91; SIZE_8="60 GB" ;;
  3.8) MLX_VLM_VERSION=0.6.14
       REPO_4=mlx-community/Qwen3.8-27B-4bit; REV_4=3e6447f082e89cc7f0bc6e5441afd38dfce760ff; SIZE_4="16 GB"
       REPO_8=mlx-community/Qwen3.8-27B-8bit; REV_8=815b83c0df8ffd1d1b5244cf75fd6ef14fca9ef9; SIZE_8="28 GB" ;;
esac

say() { printf '\033[36m==>\033[0m %s\n' "$1"; }
die() { printf '\033[31merror:\033[0m %s\n' "$1" >&2; exit 1; }

[ "$(uname -s)" = "Darwin" ] || die "macOS only (this uses Apple Metal via MLX)"
[ "$(uname -m)" = "arm64" ] || die "Apple Silicon required; got $(uname -m)"

RAM_GB=$(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 ))
say "Detected $(sysctl -n machdep.cpu.brand_string), ${RAM_GB} GB unified memory"
if [ "$RAM_GB" -lt "$QWEN_RAM_4" ]; then
  die "$QWEN_NAME 4-bit needs ${QWEN_RAM_4} GB (you have ${RAM_GB} GB). QWEN_GEN=3.8 runs in 32 GB."
elif [ "$RAM_GB" -lt "$QWEN_RAM_8" ]; then
  say "note: ${RAM_GB} GB fits the 4-bit model; the 8-bit needs ${QWEN_RAM_8} GB+"
fi

command -v python3 >/dev/null || die "python3 not found"
# The python3 that ships with macOS is 3.9, and pip reports that only as
# "No matching distribution found for mlx-vlm".
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' ||
  die "mlx-vlm needs Python 3.10 or newer, but $(command -v python3) is $(python3 -V 2>&1). Install one (python.org, or: brew install python) and re-run."
if [ -x "$VENV/bin/python" ] && ! "$VENV/bin/python" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  die "the venv at $VENV was built with an older Python. Delete that folder and re-run."
fi

say "Creating venv at $VENV"
python3 -m venv "$VENV"
touch "$VENV/.qwen-mlx-offline"  # so a later run knows links into it are ours
"$VENV/bin/python" -m pip install -q -U pip
say "Installing mlx-vlm $MLX_VLM_VERSION for $QWEN_NAME (this pulls mlx)"
# jinja2 renders the chat template. mlx-vlm 0.6.14 does not declare it, and
# without it every chat request is an HTTP 500.
"$VENV/bin/python" -m pip install -q -U "mlx-vlm==$MLX_VLM_VERSION" huggingface_hub jinja2

say "Linking commands into $BIN"
mkdir -p "$BIN"

# Put a command in $BIN without destroying anything this installer did not make:
# only a missing name, a dangling link, or a link into this clone, an earlier
# clone, or a venv this installer used is written.
skipped=""
ours() {  # DIR a link in $BIN points into
  [ "$1" = "$HERE/bin" ] && return 0
  { [ -e "$1/qwen-serve" ] && [ -e "$1/qwen-preflight" ]; } && return 0  # earlier clone
  [ "$1" = "$VENV/bin" ] && return 0
  [ "$1" = "$HOME/.venvs/mlx/bin" ] && return 0  # default venv of earlier releases
  [ -e "$1/../.qwen-mlx-offline" ]
}
link() {
  local target=$1 dest="$BIN/$(basename "$1")"
  if [ -L "$dest" ] && [ -e "$dest" ]; then
    ours "$(dirname "$(readlink "$dest")")" || { skipped="$skipped $dest"; return 0; }
  elif [ -e "$dest" ]; then
    skipped="$skipped $dest"; return 0
  fi
  ln -sfn "$target" "$dest"
}

for f in "$HERE"/bin/*; do
  link "$f"
done
# mlx_vlm.server and friends need to be reachable too
for f in "$VENV"/bin/mlx_vlm* "$VENV"/bin/mlx_lm*; do
  if [ -e "$f" ]; then link "$f"; fi
done
# The download commands below need `hf`. One you already have stays in charge.
if ! command -v hf >/dev/null 2>&1 && [ -e "$VENV/bin/hf" ]; then
  link "$VENV/bin/hf"
fi

case ":$PATH:" in
  *":$BIN:"*) ;;
  *) say "WARNING: $BIN is not on your PATH. Add this to ~/.zshrc:"
     printf '\n    export PATH="%s:$PATH"\n\n' "$BIN" ;;
esac

cat <<EOF

$(printf '\033[32mInstalled.\033[0m') Now fetch the models you want:

  # 4-bit, $SIZE_4, the everyday one
  hf download $REPO_4 \\
    --revision $REV_4 \\
    --local-dir ~/models/$QWEN_NAME-4bit
EOF

if [ "$QWEN_GEN" = 3.8 ]; then
cat <<EOF

  # MTP drafter, 253 MB, doubles decode speed, works with BOTH quants
  hf download mlx-community/Qwen3.8-27B-MTP-4bit \\
    --revision b643c01b6d3b094e325edb6ebd832e16c486c575 \\
    --local-dir ~/models/Qwen3.8-27B-MTP-4bit
EOF
fi

if [ "$RAM_GB" -ge "$QWEN_RAM_8" ]; then
cat <<EOF

  # 8-bit, $SIZE_8, optional
  hf download $REPO_8 \\
    --revision $REV_8 \\
    --local-dir ~/models/$QWEN_NAME-8bit
EOF
fi

cat <<EOF

  # --revision pins exact weights. mlx-community re-quantizes in place, so the
  # repo id alone is not a version. See VERSIONS.md.

Then:

  qwen-preflight 4        # machine, OS, Rosetta, weights, versions
  qwen-serve start 4
  qq "hello"
  qwen-offline-check 4    # turn off the Wi-Fi first, that is the point

Optional, for double-click launchers:

  cp "$HERE"/launchers/*.command ~/Applications/

EOF

if [ -n "$skipped" ]; then
  say "WARNING: left alone, already there and not made by this installer:$skipped"
  echo "    Those were NOT installed. Move the file, or set QWEN_BIN_DIR, then re-run."
fi
