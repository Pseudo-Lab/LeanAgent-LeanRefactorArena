#!/usr/bin/env bash
# Assemble a standalone Lake project for OpenAI's Abhyankar–Sathaye formalization
# (openai/math, Apache-2.0) at pinned revisions, ready for `lrl run`.
#
#   ./setup.sh [DEST]          # default DEST=./as-project
#   SKIP_BUILD=1 ./setup.sh    # assemble only, do not fetch/build Mathlib
set -euo pipefail

DEST=${1:-as-project}
OPENAI_MATH_REV=231fff3d84657fd4e36282e32c099d048bbe6b68
MATHLIB_REV=d13f23b723b8a846827a245b89c10fc7d3f11612
PREPRINT=preprints/An-explicit-noncoordinate-polynomial-with-affine-three-space-zero-fibre-September-24-2026
HERE=$(cd "$(dirname "$0")" && pwd)

mkdir -p "$DEST"
DEST=$(cd "$DEST" && pwd)
SRC="$DEST/.openai-math"
if [ ! -d "$SRC/.git" ]; then
  git clone -q --filter=blob:none --no-checkout https://github.com/openai/math.git "$SRC"
fi
git -C "$SRC" sparse-checkout init --cone
git -C "$SRC" sparse-checkout set lean/OAI/AlgebraicGeometry/AbhyankarSathaye \
  lean/OAI/AlgebraicGeometry/CommutingDerivations lean/ComparatorChallenges "$PREPRINT"
git -C "$SRC" checkout -q "$OPENAI_MATH_REV"

mkdir -p "$DEST/OAI/AlgebraicGeometry" "$DEST/ComparatorChallenges" "$DEST/context"
cp -r "$SRC/lean/OAI/AlgebraicGeometry/AbhyankarSathaye" "$SRC/lean/OAI/AlgebraicGeometry/CommutingDerivations" \
      "$DEST/OAI/AlgebraicGeometry/"
for f in AbhyankarSathaye CommutingDerivations; do
  cp "$SRC/lean/ComparatorChallenges/$f.lean" "$SRC/lean/ComparatorChallenges/$f.json" "$DEST/ComparatorChallenges/"
done
cp "$SRC/lean/lean-toolchain" "$DEST/lean-toolchain"
cp "$SRC/LICENSE" "$DEST/LICENSE.openai-math" 2>/dev/null || git -C "$SRC" show HEAD:LICENSE > "$DEST/LICENSE.openai-math"
if command -v pdftotext >/dev/null && [ -f "$SRC/$PREPRINT/paper.pdf" ]; then
  pdftotext -layout "$SRC/$PREPRINT/paper.pdf" "$DEST/context/paper.txt"
fi

cat > "$DEST/lakefile.toml" <<EOF
name = "ASLab"
defaultTargets = ["OAI"]

[leanOptions]
autoImplicit = false

[[require]]
name = "mathlib"
git = "https://github.com/leanprover-community/mathlib4.git"
rev = "$MATHLIB_REV"

[[lean_lib]]
name = "OAI"
globs = ["OAI.AlgebraicGeometry.AbhyankarSathaye.+", "OAI.AlgebraicGeometry.CommutingDerivations.+"]

[[lean_lib]]
name = "ComparatorChallenges"
EOF
printf '.lake/\n.openai-math/\n' > "$DEST/.gitignore"

# the frozen challenge must match the profile's pinned hash
want=$(grep challenge_sha256 "$HERE/targets.toml" | sed -E 's/.*"([0-9a-f]{64})".*/\1/')
got=$(sha256sum "$DEST/ComparatorChallenges/AbhyankarSathaye.lean" | cut -d' ' -f1)
[ "$want" = "$got" ] || { echo "challenge sha256 mismatch: $got != $want" >&2; exit 1; }

cd "$DEST"
if [ ! -d .git ]; then
  git init -q && git add -A && git -c user.name=lrl -c user.email=lrl@localhost commit -qm "baseline: openai/math@${OPENAI_MATH_REV:0:7}"
fi
if [ "${SKIP_BUILD:-0}" != "1" ]; then
  lake update mathlib
  lake exe cache get || echo "mathlib cache unavailable; building from source (slow)"
  lake build OAI
  git add lake-manifest.json && git -c user.name=lrl -c user.email=lrl@localhost commit -qm "pin lake manifest" || true
fi
echo "ready: lrl run --config $HERE/targets.toml --root $DEST --run-dir $DEST/../runs/1"
