"""Autorise l'accès à Gmail (à lancer une seule fois) et enregistre data/token.json.

Usage :
    python -m assistant.authorize_gmail chemin/vers/credentials.json

Le script affiche un lien : ouvre-le dans ton navigateur, connecte-toi à ton compte Google
et accepte. Sur un serveur sans écran, lance-le plutôt sur ton PC puis copie data/token.json
sur le serveur (ou ouvre un tunnel SSH : ssh -L 8765:localhost:8765 serveur).
"""

from __future__ import annotations

import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

from .config import Config
from .gmail_client import SCOPES


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    cfg = Config.from_env()
    flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], SCOPES)
    creds = flow.run_local_server(port=8765, open_browser=False)
    out = Path(cfg.gmail_token_file)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(creds.to_json(), encoding="utf-8")
    out.chmod(0o600)
    print(f"✅ Jeton enregistré dans {out}")


if __name__ == "__main__":
    main()
