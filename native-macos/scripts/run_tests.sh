#!/usr/bin/env bash
# Run pure logic unit tests + isolated real-sidecar E2E tests for Translex native macOS app.
# Uses isolated temp data dirs and ScriptedProvider (never spawns llama-server or touches user DB).
set -euo pipefail
unset PYTHONPYCACHEPREFIX || true
export PYTHONDONTWRITEBYTECODE=1

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NATIVE_DIR="$(cd "${HERE}/.." && pwd)"
REPO_ROOT="$(cd "${NATIVE_DIR}/.." && pwd)"
export TRANSLEX_TEST_PYTHON="${TRANSLEX_TEST_PYTHON:-${REPO_ROOT}/.venv/bin/python}"
export TRANSLEX_TEST_REAL_BACKEND="${TRANSLEX_TEST_REAL_BACKEND:-${REPO_ROOT}/backend}"
cd "${NATIVE_DIR}"

export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
if [[ ! -d "${DEVELOPER_DIR}" ]]; then
  unset DEVELOPER_DIR
fi
SWIFTC="$(xcrun --find swiftc)" || SWIFTC="/Library/Developer/CommandLineTools/usr/bin/swiftc"
SDK_PATH="$(xcrun --sdk macosx --show-sdk-path)" || SDK_PATH="/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk"

mkdir -p build/test-bin
HOST_ARCH="$(uname -m)"

echo "=== [1/5] Pure logic unit tests (tabs, coordinates, zoom math, JSON) ==="
"${SWIFTC}" \
  -swift-version 5 -sdk "${SDK_PATH}" -target "${HOST_ARCH}-apple-macos14.0" \
  Translex/Core/TabCollection.swift \
  Translex/Core/CoordinateMath.swift \
  Translex/Models/APIModels.swift \
  Tests/CoreLogicTests.swift \
  -o build/test-bin/core_logic_tests
./build/test-bin/core_logic_tests

echo "=== [2/5] Backend vector translated PDF tests (pytest, scripted provider) ==="
"${REPO_ROOT}/.venv/bin/python" -m pytest "${REPO_ROOT}/backend/tests/test_vector_pdf_export.py" -q

echo "=== [3/5] Full native E2E tests (isolated Sidecar, PDFKit, edits, multi-tab reuse, shutdown) ==="
"${SWIFTC}" \
  -parse-as-library -swift-version 5 -sdk "${SDK_PATH}" -target "${HOST_ARCH}-apple-macos14.0" \
  Translex/Models/APIModels.swift \
  Translex/Core/TabCollection.swift \
  Translex/Core/CoordinateMath.swift \
  Translex/Networking/APIClient.swift \
  Translex/Sidecar/SidecarManager.swift \
  Translex/Sidecar/SSEClient.swift \
  Translex/State/ReaderTabModel.swift \
  Translex/State/AppState.swift \
  Tests/NativeE2ETests.swift \
  -o build/test-bin/native_e2e_tests

TRANSLEX_TEST_REAL_BACKEND="${REPO_ROOT}/backend" \
TRANSLEX_TEST_PYTHON="${REPO_ROOT}/.venv/bin/python" \
  ./build/test-bin/native_e2e_tests

echo "=== [4/5] Interaction & responsiveness tests (scroll everywhere, pinch/toolbar zoom, selection, model switch wire) ==="
SOURCES=()
while IFS= read -r f; do SOURCES+=("$f"); done < <(find Translex -name "*.swift" ! -name "TranslexApp.swift" | sort)
"${SWIFTC}" \
  -parse-as-library -swift-version 5 -sdk "${SDK_PATH}" -target "${HOST_ARCH}-apple-macos14.0" \
  "${SOURCES[@]}" Tests/InteractionFocus.swift \
  -o build/test-bin/interaction_focus
./build/test-bin/interaction_focus

echo "=== [5/5] Inline editor semantics, paused status & SSE storm throttling tests ==="
"${SWIFTC}" \
  -parse-as-library -swift-version 5 -sdk "${SDK_PATH}" -target "${HOST_ARCH}-apple-macos14.0" \
  "${SOURCES[@]}" Tests/EditAndSSETests.swift \
  -o build/test-bin/edit_sse_tests
./build/test-bin/edit_sse_tests

echo "ALL NATIVE TEST SUITES PASSED"
