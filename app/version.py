"""Single source of truth for HonTex version, release feed, and public integration metadata."""

import os

VERSION = "1.0.3"
APP_NAME = "HonTex"
GITHUB_REPO = os.environ.get("HONTEX_GITHUB_REPO", "IvanCuyler/HonTex")
RELEASES_API_URL = "https://api.github.com/repos/{}/releases/latest".format(GITHUB_REPO)
ISSUES_NEW_URL = "https://github.com/{}/issues/new".format(GITHUB_REPO)

# Public Desktop OAuth Client ID for 1-click "Sign in with Google" (PKCE — no client secret needed).
# Register one free Desktop OAuth Client in Google Cloud Console (Drive API enabled, redirect URI
# http://127.0.0.1:8787/api/gdrive/callback) and place its public Client ID here for all users.
DEFAULT_GOOGLE_CLIENT_ID = os.environ.get("HONTEX_GOOGLE_CLIENT_ID", "")
