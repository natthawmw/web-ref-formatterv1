"""
OAuth 2.0 credentials for Google Drive.
First run: opens a browser window for the user to sign in with their Google account.
Token is saved to token.json so subsequent runs are automatic.
"""
import os
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.reques