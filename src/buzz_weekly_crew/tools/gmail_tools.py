import os
from crewai.tools import tool
# Importing necessary libraries
import os  # Provides functions to interact with the operating system
# Importing modules for Google OAuth2 authentication and API interaction
from google.auth.transport.requests import Request  # To handle token refresh requests
from google.oauth2.credentials import Credentials  # To manage OAuth2 credentials
from google_auth_oauthlib.flow import InstalledAppFlow  # To handle OAuth2 login flows
from googleapiclient.discovery import build  # To create service objects for Google APIs

# Importing modules for email creation
import base64  # To encode email messages in base64
from email.mime.text import MIMEText  # To create MIME-compliant email messages

import markdown2
import textwrap

# Gmail API setup
SCOPES = ['https://www.googleapis.com/auth/gmail.modify']

EMAIL_TEMPLATE = """\
    <!DOCTYPE html>
    <html>
        <head>
        <title>title</title>
            <style>
                body {{ text-align: left; padding-top: 10%;  font-family: Verdana, Arial, sans-serif; }}
                img {{  max-width: 400px; height: auto; margin-bottom: 20px;	}}
                p {{ font-size: 16px; color: #666; margin-left: auto; margin-right: auto; margin-top: 10px; padding: 5px;}}
                #content {{ margin-left: auto; margin-right: auto; margin-top: 10px; padding: 5px; width: 500px; border: 1px dotted #8C8C8C; text-align: center; }}
                #content h1 {{ color: #C41301; }}
            </style>
        </head>
        <body>
        <p align="center">
          <img src="https://res.cloudinary.com/windage/c_fill,h_150/e_unsharp_mask:100,q_auto/f_auto/v1/news/News2.png" alt="Logo">
        </p>
            <div>
                {content_html}
            </div>
            
        <p style="color:#999;font-size:13px;text-align:center;margin-top:30px;">
        Cet email a été généré automatiquement, merci de ne pas y répondre
        </p>
            
        </body>
    </html>
            """

def format_message(content_html):
    return EMAIL_TEMPLATE.format(content_html=content_html)

# ✅ Fonction importable (pas dans la class et pas de @tool)
def _send_markdown_email(sender: str, to: str, cc: str = "", subject: str = "", markdown_body: str = "" ) -> dict:
    print("📍 FONCTION RÉELLE EXÉCUTÉE !")
    service = GmailTools.get_gmail_service()

    html_body = markdown2.markdown(markdown_body)
    final_html = GmailTools.wrap_html_email(html_body)

    message = MIMEText(final_html, "html")
    message["from"] = sender
    message["to"] = to
    if cc:
        message["Cc"] = cc
    message["subject"] = subject

    raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode()

    send_message = service.users().messages().send(
        userId='me',
        body={'raw': raw_message}
    ).execute()

    print(f"📬 Email envoyé ! ID : {send_message['id']}")
    return {
        "id": send_message["id"],
        "document": final_html
    }


class GmailTools:
    """Gmail tools for sending emails."""

    def wrap_html_email(content_html: str) -> str:
        return format_message(content_html=content_html)

    @tool
    def send_markdown_email_via_gmail(sender: str , to: str, cc: str="", subject: str=f"Daily dose de veille sectorielle 😎", markdown_body: str="") -> str:
        """
        Envoie un email en markdown.

            Paramètres :
            - sender : adresse email de l'expéditeur
            - to : adresse email du destinataire
            - cc : adresse email en copie (optionnel)
            - subject : objet de l'email (optionnel, valeur par défaut générique)
            - markdown_body : corps du message au format Markdown

            Retourne l'identifiant de l'email envoyé ou un message de confirmation.        """
        
        print("📍 TOOL send_markdown_email_via_gmail en cours d'exécution !")        
        return GmailTools._send_markdown_email(sender, to, cc, subject, markdown_body)    
    
    # Function to authenticate and connect gmail API
    # Next, we create the get_gmail_service function that authenticates and connects to the Gmail API. 
    # It checks for saved credentials in token.json, refreshing them if expired. 
    # If unavailable, it initiates a new login flow using credentials.json. 
    # It saves valid credentials for reuse, and returns a Gmail API service object for email operations.
    def get_gmail_service():

        creds = None

        if os.path.exists('token.json'):
            creds = Credentials.from_authorized_user_file('token.json', SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file('credentials-application.json', SCOPES)
                creds = flow.run_local_server(port=51877)

            with open('token.json', 'w') as token:
                token.write(creds.to_json())

        return build('gmail', 'v1', credentials=creds)

    def wrap_html_email(content_html: str) -> str:
        return format_message(content_html=content_html)