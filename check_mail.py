import os
import imaplib
import email
from email.header import decode_header
import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession
from google import genai

GMAIL_USER = os.environ["GMAIL_USER"]
GMAIL_APP_PASS = os.environ["GMAIL_APP_PASS"]
TARGET_SENDERS = [s.strip() for s in os.environ["TARGET_SENDER"].split(",") if s.strip()]

TG_API_ID = int(os.environ["TG_API_ID"])
TG_API_HASH = os.environ["TG_API_HASH"]
TG_STRING_SESSION = os.environ["TG_STRING_SESSION"]

raw_target = os.environ.get("TARGET_GROUP", "me").strip()
TARGET_GROUP = raw_target if raw_target == "me" or raw_target.startswith("@") else int(raw_target)

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

REFORMULATION_STEPS = os.environ.get(
    "REFORMULATION_STEPS",
    """
Paste your exact reformulation steps here.
Output only the final message ready to post to Telegram with no extra commentary.
""",
)

ai_client = genai.Client(api_key=GEMINI_API_KEY)


def fetch_unread_from_senders():
    mail = imaplib.IMAP4_SSL("imap.gmail.com")
    mail.login(GMAIL_USER, GMAIL_APP_PASS)
    mail.select("inbox")

    extracted = []
    seen_ids = set()

    for sender in TARGET_SENDERS:
        status, messages = mail.search(None, f'(UNSEEN FROM "{sender}")')
        if status != "OK":
            continue

        for e_id in messages[0].split():
            if e_id in seen_ids:
                continue
            seen_ids.add(e_id)

            _, msg_data = mail.fetch(e_id, "(RFC822)")
            for response_part in msg_data:
                if isinstance(response_part, tuple):
                    msg = email.message_from_bytes(response_part[1])
                    raw_subject = msg["Subject"] or "(No Subject)"
                    subject, encoding = decode_header(raw_subject)[0]
                    if isinstance(subject, bytes):
                        subject = subject.decode(encoding or "utf-8", errors="ignore")

                    body = ""
                    if msg.is_multipart():
                        for part in msg.walk():
                            if part.get_content_type() == "text/plain":
                                body = part.get_payload(decode=True).decode("utf-8", errors="ignore")
                                break
                    else:
                        body = msg.get_payload(decode=True).decode("utf-8", errors="ignore")

                    extracted.append((sender, subject, body))

    mail.logout()
    return extracted


def process_with_ai(subject: str, body: str) -> str:
    interaction = ai_client.interactions.create(
        model="gemini-3.5-flash-lite",
        system_instruction=REFORMULATION_STEPS,
        input=f"Subject: {subject}\n\nEmail Body:\n{body[:6000]}",
        generation_config={
            "temperature": 0.2,
            "max_output_tokens": 1024,
        },
    )
    return interaction.output_text.strip()


async def main():
    emails = fetch_unread_from_senders()
    if not emails:
        print("No new emails from target senders.")
        return

    async with TelegramClient(StringSession(TG_STRING_SESSION), TG_API_ID, TG_API_HASH) as tg:
        for sender, subject, body in emails:
            formatted = process_with_ai(subject, body)
            message_text = f"**New Update ({sender})**\n**Subject:** {subject}\n\n{formatted}"
            await tg.send_message(TARGET_GROUP, message_text)
            print(f"Delivered from {sender}: {subject}")


if __name__ == "__main__":
    asyncio.run(main())
