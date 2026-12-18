import os
import sys

import uvicorn

from . import config
from .llm import LLMError
from .media import MediaError


def main():
    config.load_env()
    port = int(os.environ.get("PORT", "8200"))
    host = os.environ.get("HOST", "127.0.0.1")
    if host not in ("127.0.0.1", "localhost") and len(os.environ.get("STUDIO_PASSWORD", "")) < 12:
        sys.exit("Can't start on a public address without STUDIO_PASSWORD (12 characters or more). "
                 "The studio can spend your AI budget.")
    try:
        from .app import create_app
        app = create_app()
    except (LLMError, MediaError) as e:
        sys.exit(f"Can't start: {e}\nCheck .env (see .env.example).")
    print(f"Troupe is running at http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


main()
