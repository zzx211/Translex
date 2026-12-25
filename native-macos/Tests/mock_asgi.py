"""Test-only ASGI entrypoint: real Translex backend with ScriptedProvider, zero real llama processes."""
import os
import sys

real_backend = os.environ["TRANSLEX_REAL_BACKEND_PATH"]
sys.path.insert(0, real_backend)
sys.path.insert(0, os.path.join(real_backend, "tests"))

from app.main import create_app
from app.config import AppConfig
from conftest import ScriptedProvider

cfg = AppConfig.from_env()
app = create_app(cfg)
app.state.model_manager.provider_override = ScriptedProvider()
