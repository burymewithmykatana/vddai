#!/usr/bin/env bash
set -euo pipefail

inputs=/pillow-inputs
source=/pillow-source
offline_archives="$source/build/pillow-depends-main"
export SOURCE_DATE_EPOCH=1792181155
export PIP_NO_INDEX=1
export PYTHONHASHSEED=0
export MAX_CONCURRENCY=2

# Limit Meson's Ninja backend independently of the host CPU count.
PILLOW_NINJA=$(command -v ninja)
export PILLOW_NINJA
build_tools=$(mktemp -d)
cat > "$build_tools/ninja" <<'EOF'
#!/bin/sh
exec "$PILLOW_NINJA" -j"$MAX_CONCURRENCY" "$@"
EOF
chmod 700 "$build_tools/ninja"
export PATH="$build_tools:$PATH"

rpm -i "$inputs/tools/rsync-3.1.3-30.el8_10.$(uname -m).rpm"
mkdir -p "$source" /wheelhouse
tar -xzf "$inputs/pillow.tar.gz" --strip-components=1 -C "$source"
cd "$source"
tar -xzf "$inputs/multibuild.tar.gz" --strip-components=1 -C wheels/multibuild

# Apply the dependency version change merged by Pillow in PR 10340.
grep -Fx '  "brotli": "1.2.0",' .github/dependencies.json
sed -i 's/"brotli": "1.2.0"/"brotli": "1.2.1"/' .github/dependencies.json

# libtiff links this separately built Zstandard library into the wheel.
grep -Fx '  "zstd": "1.5.7"' .github/dependencies.json
sed -i 's/"zstd": "1.5.7"/"zstd": "1.6.0"/' .github/dependencies.json

# Supply the release wheel recipe's archives, including libavif's nested
# sources, before disabling access to dependency repositories.
mkdir -p "$offline_archives"
cp "$inputs"/codecs/* "$offline_archives/"
# multibuild looks up OpenJPEG by its tag archive name.
ln -s openjpeg-2.5.4.tar.gz "$offline_archives/v2.5.4.tar.gz"
mkdir -p /avif-sources
tar -xzf "$inputs/codecs/libavif-1.4.2.tar.gz" -C /avif-sources
avif_dir=/avif-sources/libavif-1.4.2
mkdir -p "$avif_dir"/ext/{aom,dav1d,libwebp,libyuv}
tar -xf "$inputs/avif/aom.tar" -C "$avif_dir/ext/aom"
tar -xf "$inputs/avif/dav1d.tar" -C "$avif_dir/ext/dav1d"
tar -xf "$inputs/avif/libyuv.tar" -C "$avif_dir/ext/libyuv"
tar -xzf "$inputs/codecs/libwebp-1.6.0.tar.gz" --strip-components=1 -C "$avif_dir/ext/libwebp"
# libavif's source override uses the FetchContent declaration name.
local_aom="$avif_dir/cmake/Modules/LocalAom.cmake"
grep -F 'set(FETCHCONTENT_SOURCE_DIR_AOM ' "$local_aom"
sed -i 's/FETCHCONTENT_SOURCE_DIR_AOM /FETCHCONTENT_SOURCE_DIR_LIBAOM /' "$local_aom"
tar -C /avif-sources -czf "$offline_archives/libavif-1.4.2.tar.gz" libavif-1.4.2

yum() {
    command yum --disablerepo='*' "$@"
}
export -f yum

bash -e .github/workflows/wheels-dependencies.sh
python -m pip wheel --no-deps --no-build-isolation \
    -Craqm=enable -Craqm=vendor -Cfribidi=vendor -Cimagequant=disable \
    --wheel-dir /raw-wheel .
auditwheel repair /raw-wheel/pillow-13.0.0-*.whl --wheel-dir /wheelhouse
cd /wheelhouse
sha256sum ./*.whl > SHA256SUMS
rm -rf "$source" /avif-sources /raw-wheel "$build_tools"
