#!/usr/bin/env bash
# Build Translex.app using swiftc (works with full Xcode OR macOS Command Line Tools alone).
#
# Usage:
#   ./scripts/build_app.sh                       # Build .app (ad-hoc signed, repo .venv sidecar fallback)
#   ./scripts/build_app.sh --bundle-runtime      # Also embed standalone Python 3.12 + deps + backend for "download & run"
#   ./scripts/build_app.sh --sign "Developer ID Application: Your Name (TEAMID)" --notarize
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NATIVE_DIR="$(cd "${HERE}/.." && pwd)"
REPO_ROOT="$(cd "${NATIVE_DIR}/.." && pwd)"

BUNDLE_RUNTIME=0
BUNDLE_MODELS=0
INCLUDE_LLAMA=0
INCLUDE_OCR_DEPS=0
SIGN_IDENTITY="-"
NOTARIZE=0
BUILD_DIR="${NATIVE_DIR}/build"
APP_DIR="${BUILD_DIR}/Translex.app"
NATIVE_ARCH="$(uname -m)"
TARGET_ARCH="${NATIVE_ARCH}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --bundle-runtime) BUNDLE_RUNTIME=1; shift ;;
    --bundle-models) BUNDLE_RUNTIME=1; BUNDLE_MODELS=1; INCLUDE_LLAMA=1; INCLUDE_OCR_DEPS=1; shift ;;
    --with-llama) INCLUDE_LLAMA=1; shift ;;
    --with-ocr-deps) INCLUDE_OCR_DEPS=1; shift ;;
    --arch) TARGET_ARCH="$2"; shift 2 ;;
    --sign) SIGN_IDENTITY="$2"; shift 2 ;;
    --notarize) NOTARIZE=1; shift ;;
    --out) BUILD_DIR="$2"; APP_DIR="${BUILD_DIR}/Translex.app"; shift 2 ;;
    *) echo "Unknown argument: $1"; exit 1 ;;
  esac
done

if [[ "${TARGET_ARCH}" != "arm64" && "${TARGET_ARCH}" != "x86_64" ]]; then
  echo "ERROR: --arch must be arm64 or x86_64 (got ${TARGET_ARCH})" >&2
  exit 1
fi
if [[ "${TARGET_ARCH}" == "x86_64" ]]; then
  # Intel release variant omits llama.cpp entirely; prevent --bundle-models / llama bundling flags from adding it back.
  INCLUDE_LLAMA=0
fi

# Pick SDK & Swift flags:
# CLT-only systems do not ship SwiftUIMacros.dylib while MacOSX27 SDK turned @State into a macro.
# Using MacOSX26.5.sdk with -swift-version 5 compiles cleanly on CLT and still produces macOS 14+ compatible binaries.
ARCH="${TARGET_ARCH}"
DEPLOY_TARGET="14.0"
SWIFT_VERSION_MODE="5"

export DEVELOPER_DIR="${DEVELOPER_DIR:-}"
if [[ -z "${DEVELOPER_DIR}" && -d "/Applications/Xcode.app/Contents/Developer" ]]; then
  export DEVELOPER_DIR="/Applications/Xcode.app/Contents/Developer"
fi

SWIFTC_BIN="$(xcrun --find swiftc)"
SDK_PATH="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$(xcrun --sdk macosx --show-sdk-path)")"
# When using Xcode toolchain, @State macro plugin is present so latest macOS SDK works.
# If falling back to pure CLT without Xcode, prefer 26.5 SDK for property-wrapper State.
if [[ "${DEVELOPER_DIR}" == *"CommandLineTools" ]] && [[ -d "/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk" ]]; then
  SDK_PATH="/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk"
fi

echo "============================================"
echo "  Building Translex Native App (Swift + PDFKit)"
echo "============================================"
echo "  SDK:     ${SDK_PATH}"
echo "  Target:  ${ARCH}-apple-macosx${DEPLOY_TARGET} (host: ${NATIVE_ARCH})"
echo "  Runtime bundling: ${BUNDLE_RUNTIME}"

# 1. Icon
python3 "${NATIVE_DIR}/packaging/make_icon.py" >/dev/null || true

# 2. Clean app skeleton
rm -rf "${APP_DIR}"
mkdir -p "${APP_DIR}/Contents/MacOS" "${APP_DIR}/Contents/Resources"
cp "${NATIVE_DIR}/packaging/Info.plist" "${APP_DIR}/Contents/Info.plist"
if [[ -f "${NATIVE_DIR}/packaging/AppIcon.icns" ]]; then
  cp "${NATIVE_DIR}/packaging/AppIcon.icns" "${APP_DIR}/Contents/Resources/AppIcon.icns"
fi

# 3. Collect Swift sources (sorted for reproducible compilation)
SOURCES=()
while IFS= read -r f; do SOURCES+=("$f"); done < <(find "${NATIVE_DIR}/Translex" -name "*.swift" | sort)
echo "  Compiling ${#SOURCES[@]} Swift files…"

"${SWIFTC_BIN}" \
  -parse-as-library \
  -swift-version "${SWIFT_VERSION_MODE}" \
  -sdk "${SDK_PATH}" \
  -target "${ARCH}-apple-macosx${DEPLOY_TARGET}" \
  -O \
  -module-name Translex \
  "${SOURCES[@]}" \
  -o "${APP_DIR}/Contents/MacOS/Translex"

chmod +x "${APP_DIR}/Contents/MacOS/Translex"

# 4. Optional embedded Python + backend runtime ("下载即用")
if [[ "${BUNDLE_RUNTIME}" -eq 1 ]]; then
  echo "  Embedding Python 3.12 runtime + backend dependencies…"
  UV_BIN="$(command -v uv || true)"
  if [[ -z "${UV_BIN}" && -x "${HOME}/.local/bin/uv" ]]; then UV_BIN="${HOME}/.local/bin/uv"; fi
  if [[ -z "${UV_BIN}" ]]; then
    echo "ERROR: --bundle-runtime requires uv (install via brew install uv or ~/.local/bin/uv)" >&2
    exit 1
  fi

  RUNTIME_DIR="${APP_DIR}/Contents/Resources/runtime"
  rm -rf "${RUNTIME_DIR}"
  mkdir -p "${RUNTIME_DIR}/python" "${RUNTIME_DIR}/site-packages"

  # Per-arch Python install dir so native and cross builds never mix architectures.
  PY_INSTALL_DIR="${BUILD_DIR}/uv-python-${ARCH}"
  mkdir -p "${PY_INSTALL_DIR}"
  if [[ "${ARCH}" != "${NATIVE_ARCH}" ]]; then
    echo "  Cross-building Python runtime for ${ARCH} (host ${NATIVE_ARCH})…"
    if [[ "${ARCH}" == "x86_64" ]]; then
      "${UV_BIN}" python install cpython-3.12-macos-x86_64-none --install-dir "${PY_INSTALL_DIR}" --quiet || \
        "${UV_BIN}" python install cpython-3.12-macos-x86_64-none --install-dir "${PY_INSTALL_DIR}"
    else
      "${UV_BIN}" python install cpython-3.12-macos-aarch64-none --install-dir "${PY_INSTALL_DIR}" --quiet || \
        "${UV_BIN}" python install cpython-3.12-macos-aarch64-none --install-dir "${PY_INSTALL_DIR}"
    fi
  else
    # Relocatable standalone CPython 3.12 (python-build-standalone via uv) into runtime/python
    "${UV_BIN}" python install 3.12 --install-dir "${PY_INSTALL_DIR}" --quiet || \
      "${UV_BIN}" python install 3.12 --install-dir "${PY_INSTALL_DIR}"
  fi

  # Locate installed cpython-3.12* directory matching target architecture
  PY_SRC=""
  for d in "${PY_INSTALL_DIR}"/cpython-3.12*; do
    [[ -d "$d" ]] || continue
    local_py=""
    if [[ -x "${d}/bin/python3.12" ]]; then local_py="${d}/bin/python3.12"; elif [[ -x "${d}/bin/python3" ]]; then local_py="${d}/bin/python3"; fi
    if [[ -n "${local_py}" ]] && file "${local_py}" | grep -q "Mach-O.*${ARCH}"; then PY_SRC="$d"; break; fi
  done
  if [[ -z "${PY_SRC}" ]]; then
    echo "ERROR: failed to locate standalone python3.12 for ${ARCH} after uv python install" >&2
    exit 1
  fi
  cp -R "${PY_SRC}/." "${RUNTIME_DIR}/python/"
  # Remove __pycache__ inside embedded base to reduce size
  find "${RUNTIME_DIR}/python" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true

  # Install backend runtime dependencies into runtime/site-packages
  REQ_FILTERED="${BUILD_DIR}/requirements-bundle.txt"
  if [[ "${INCLUDE_OCR_DEPS}" -eq 1 ]]; then
    cp "${REPO_ROOT}/backend/requirements.txt" "${REQ_FILTERED}"
  else
    # Lightweight reading bundle: drop rapidocr-onnxruntime (pulls ~160MB onnxruntime/opencv/shapely).
    # Figure vector labels & all PDF text/layout still work natively; keep tiny numpy & pillow.
    grep -v "^rapidocr-onnxruntime" "${REPO_ROOT}/backend/requirements.txt" > "${REQ_FILTERED}" || true
    echo "numpy" >> "${REQ_FILTERED}"
    echo "pillow" >> "${REQ_FILTERED}"
  fi
  # Domestic-first PyPI mirrors (Aliyun -> Tsinghua -> official PyPI), all wheels from cache or verified index.
  PYPI_MIRRORS=(
    "https://mirrors.aliyun.com/pypi/simple/"
    "https://pypi.tuna.tsinghua.edu.cn/simple/"
    "https://pypi.org/simple/"
  )
  PIP_BUNDLE_OK=0
  for MIRROR_IDX in "${PYPI_MIRRORS[@]}"; do
    echo "  Installing bundle Python deps from index: ${MIRROR_IDX}"
    if [[ "${ARCH}" != "${NATIVE_ARCH}" && "${ARCH}" == "x86_64" ]]; then
      if "${UV_BIN}" pip install \
        --python "${RUNTIME_DIR}/python/bin/python3" \
        --target "${RUNTIME_DIR}/site-packages" \
        -r "${REQ_FILTERED}" \
        --index-url "${MIRROR_IDX}" \
        --python-platform "x86_64-apple-darwin" \
        --only-binary=:all: \
        "sentencepiece==0.2.0" \
        --quiet; then PIP_BUNDLE_OK=1; break; fi
    elif [[ "${ARCH}" != "${NATIVE_ARCH}" ]]; then
      if "${UV_BIN}" pip install \
        --python "${RUNTIME_DIR}/python/bin/python3" \
        --target "${RUNTIME_DIR}/site-packages" \
        -r "${REQ_FILTERED}" \
        --index-url "${MIRROR_IDX}" \
        --python-platform "aarch64-apple-darwin" \
        --only-binary=:all: \
        --quiet; then PIP_BUNDLE_OK=1; break; fi
    else
      if "${UV_BIN}" pip install \
        --python "${RUNTIME_DIR}/python/bin/python3" \
        --target "${RUNTIME_DIR}/site-packages" \
        -r "${REQ_FILTERED}" \
        --index-url "${MIRROR_IDX}" \
        --quiet; then PIP_BUNDLE_OK=1; break; fi
    fi
  done
  if [[ "${PIP_BUNDLE_OK}" -ne 1 ]]; then
    echo "ERROR: bundle pip dependency installation failed on all PyPI mirrors" >&2
    exit 1
  fi

  find "${RUNTIME_DIR}/site-packages" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true
  find "${RUNTIME_DIR}/site-packages" -name "tests" -type d -prune -exec rm -rf {} + 2>/dev/null || true

  # Copy backend source code
  mkdir -p "${APP_DIR}/Contents/Resources/backend"
  cp -R "${REPO_ROOT}/backend/app" "${APP_DIR}/Contents/Resources/backend/app"
  find "${APP_DIR}/Contents/Resources/backend" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null || true

  # Pre-bundle llama.cpp into Resources/.data/runtime/llama.cpp (native model_manager._bundled_root() path)
  LLAMA_SRC_DIR=""
  # Resolve active data dir from pointer if present
  PTR_FILE="${HOME}/.academic-translator/data-location.json"
  DATA_DIR=""
  if [[ -f "${PTR_FILE}" ]]; then
    DATA_DIR="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("data_dir",""))' "${PTR_FILE}" 2>/dev/null || true)"
  fi
  for cand in \
    "${DATA_DIR}/runtime/llama.cpp" \
    "${REPO_ROOT}/.data/runtime/llama.cpp" \
    "${REPO_ROOT}/../translation_Data/runtime/llama.cpp" \
    "${HOME}/Library/Application Support/AcademicTranslator/runtime/llama.cpp"; do
    if [[ -n "${cand}" && -x "${cand}/llama-server" ]]; then LLAMA_SRC_DIR="$cand"; break; fi
  done
  if [[ "${INCLUDE_LLAMA}" -eq 1 ]]; then
    mkdir -p "${APP_DIR}/Contents/Resources/.data/runtime"
    if [[ -n "${LLAMA_SRC_DIR}" ]]; then
      mkdir -p "${APP_DIR}/Contents/Resources/.data/runtime/llama.cpp"
      cp -R "${LLAMA_SRC_DIR}/." "${APP_DIR}/Contents/Resources/.data/runtime/llama.cpp/"
      echo "  Bundled prebuilt llama.cpp runtime from ${LLAMA_SRC_DIR}"
    fi
  else
    echo "  Lightweight mode: llama.cpp NOT bundled (pure reading / external API / on-demand data-dir runtime)."
  fi

  if [[ "${BUNDLE_MODELS}" -eq 1 ]]; then
    echo "  Bundling model weights for 100% offline out-of-the-box use…"
    mkdir -p "${APP_DIR}/Contents/Resources/.data/models/ocr"
    for mdir in "${DATA_DIR}/models" "${REPO_ROOT}/.data/models" "${HOME}/Library/Application Support/AcademicTranslator/models"; do
      [[ -d "${mdir}" ]] || continue
      for f in Hy-MT3-1.8B-Q8_0.gguf Hy-MT3-1.8B-Q4_K_M.gguf; do
        if [[ ! -f "${APP_DIR}/Contents/Resources/.data/models/${f}" && -f "${mdir}/${f}" ]]; then
          cp "${mdir}/${f}" "${APP_DIR}/Contents/Resources/.data/models/${f}"
        fi
      done
      for f in GLM-OCR-Q8_0.gguf mmproj-GLM-OCR-Q8_0.gguf; do
        if [[ ! -f "${APP_DIR}/Contents/Resources/.data/models/ocr/${f}" && -f "${mdir}/ocr/${f}" ]]; then
          cp "${mdir}/ocr/${f}" "${APP_DIR}/Contents/Resources/.data/models/ocr/${f}"
        fi
      done
    done
  fi
fi

# 5. Code signing
if [[ "${SIGN_IDENTITY}" == "-" ]]; then
  echo "  Ad-hoc code signing (local machine build)…"
  if [[ "${BUNDLE_RUNTIME}" -eq 1 ]]; then
    # Sign embedded dylibs & binaries from inside out
    find "${APP_DIR}/Contents/Resources/runtime" -type f \( -name "*.dylib" -o -name "*.so" \) -print0 | while IFS= read -r -d '' f; do
      codesign --force --sign - "$f" >/dev/null 2>&1 || true
    done
    find "${APP_DIR}/Contents/Resources/runtime/python" -type f -perm +111 -print0 | while IFS= read -r -d '' f; do
      codesign --force --sign - "$f" >/dev/null 2>&1 || true
    done
  fi
  codesign --force --sign - "${APP_DIR}" >/dev/null
else
  echo "  Signing with identity: ${SIGN_IDENTITY}"
  ENTITLEMENTS="${NATIVE_DIR}/packaging/Translex.entitlements"
  if [[ "${BUNDLE_RUNTIME}" -eq 1 ]]; then
    find "${APP_DIR}/Contents/Resources/runtime" -type f \( -name "*.dylib" -o -name "*.so" \) -print0 | while IFS= read -r -d '' f; do
      codesign --force --options runtime --timestamp --sign "${SIGN_IDENTITY}" "$f"
    done
    find "${APP_DIR}/Contents/Resources/runtime/python" -type f -perm +111 -print0 | while IFS= read -r -d '' f; do
      codesign --force --options runtime --timestamp --sign "${SIGN_IDENTITY}" "$f"
    done
    if [[ -d "${APP_DIR}/Contents/Resources/.data/runtime/llama.cpp" ]]; then
      find "${APP_DIR}/Contents/Resources/.data/runtime/llama.cpp" -type f -perm +111 -print0 | while IFS= read -r -d '' f; do
        codesign --force --options runtime --timestamp --sign "${SIGN_IDENTITY}" "$f" 2>/dev/null || true
      done
    fi
  fi
  codesign --force --options runtime --timestamp --entitlements "${ENTITLEMENTS}" --sign "${SIGN_IDENTITY}" "${APP_DIR}"
  codesign --verify --deep --strict --verbose=2 "${APP_DIR}"

  if [[ "${NOTARIZE}" -eq 1 ]]; then
    echo "  Notarizing via notarytool (requires NOTARYTOOL_PROFILE env, default 'TranslexNotary')…"
    PROFILE="${NOTARYTOOL_PROFILE:-TranslexNotary}"
    ZIP_PATH="${BUILD_DIR}/Translex-notarize.zip"
    ditto -c -k --keepParent "${APP_DIR}" "${ZIP_PATH}"
    xcrun notarytool submit "${ZIP_PATH}" --keychain-profile "${PROFILE}" --wait
    xcrun stapler staple "${APP_DIR}"
    rm -f "${ZIP_PATH}"
  fi

  # Build distributable DMG
  DMG_PATH="${BUILD_DIR}/Translex.dmg"
  rm -f "${DMG_PATH}"
  hdiutil create -volname "Translex" -srcfolder "${APP_DIR}" -ov -format UDZO "${DMG_PATH}" >/dev/null
  if [[ "${SIGN_IDENTITY}" != "-" ]]; then
    codesign --force --sign "${SIGN_IDENTITY}" "${DMG_PATH}" >/dev/null 2>&1 || true
  fi
  echo "  DMG created: ${DMG_PATH}"
fi

xattr -dr com.apple.quarantine "${APP_DIR}" 2>/dev/null || true
echo "BUILD OK: ${APP_DIR}"
