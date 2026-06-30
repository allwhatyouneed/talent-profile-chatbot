"""One-time helper: obtain a Google Calendar OAuth refresh token.

Prerequisites (Google Cloud Console):
  1. Create / select a project, enable the "Google Calendar API".
  2. Configure the OAuth consent screen (External; add yourself as a Test user).
  3. Create an OAuth client ID of type "Desktop app".
  4. Download the client JSON, or just copy its client_id / client_secret.

Then run:
    pip install google-auth-oauthlib
    GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... python scripts/google_oauth_setup.py

A browser window opens for you to grant access. The script prints a refresh token —
paste it into your .env as GOOGLE_REFRESH_TOKEN.
"""
from __future__ import annotations

import os
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/calendar"]


def main() -> None:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    if not client_id or not client_secret:
        sys.exit("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in your environment first.")

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }

    flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")

    if not creds.refresh_token:
        sys.exit(
            "No refresh token returned. Revoke prior access at "
            "https://myaccount.google.com/permissions and run again."
        )

    print("\n" + "=" * 60)
    print("Add this line to your .env:")
    print(f"\nGOOGLE_REFRESH_TOKEN={creds.refresh_token}\n")
    print("=" * 60)


if __name__ == "__main__":
    main()
