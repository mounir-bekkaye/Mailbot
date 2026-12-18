import os
import io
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

ALLOWED_EXTENSIONS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif")
ALLOWED_MIME_PREFIXES = ("application/pdf", "image/")

ai_client = genai.Client(api_key=GEMINI_API_KEY)


def decode_mime_words(raw_value: str) -> str:
    if not raw_value:
        return ""
    parts = decode_header(raw_value)
    decoded = []
    for part, encoding in parts:
        if isinstance(part, bytes):
            decoded.append(part.decode(encoding or "utf-8", errors="ignore"))
        else:
            decoded.append(part)
    return "".join(decoded)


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
                if not isinstance(response_part, tuple):
                    continue

                msg = email.message_from_bytes(response_part[1])
                subject = decode_mime_words(msg["Subject"]) or "(No Subject)"

                body = ""
                attachments = []

                if msg.is_multipart():
                    for part in msg.walk():
                        content_type = part.get_content_type().lower()
                        content_disposition = str(part.get("Content-Disposition") or "").lower()
                        raw_filename = part.get_filename()
                        filename = decode_mime_words(raw_filename) if raw_filename else ""

                        # Capture PDF and image attachments (and inline images)
                        is_attachment_or_inline = (
                            "attachment" in content_disposition
                            or bool(filename)
                            or content_type.startswith("image/")
                            or content_type == "application/pdf"
                        )

                        if is_attachment_or_inline and (
                            content_type.startswith(ALLOWED_MIME_PREFIXES)
                            or filename.lower().endswith(ALLOWED_EXTENSIONS)
                        ):
                            payload = part.get_payload(decode=True)
                            if payload:
                                if not filename:
                                    ext = ".pdf" if content_type == "application/pdf" else ".jpg"
                                    filename = f"attachment_{len(attachments) + 1}{ext}"
                                attachments.append((filename, payload))
                            continue

                        # Grab plain text body
                        if content_type == "text/plain" and "attachment" not in content_disposition:
                            payload = part.get_payload(decode=True)
                            if payload and not body:
                                body = payload.decode("utf-8", errors="ignore")
                else:
                    payload = msg.get_payload(decode=True)
                    if payload:
                        body = payload.decode("utf-8", errors="ignore")

                extracted.append((sender, subject, body, attachments))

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
        for sender, subject, body, attachments in emails:
            formatted = process_with_ai(subject, body)
            message_text = f"**New Update ({sender})**\n**Subject:** {subject}\n\n{formatted}"
            await tg.send_message(TARGET_GROUP, message_text)

            for filename, data in attachments:
                file_obj = io.BytesIO(data)
                file_obj.name = filename
                await tg.send_file(TARGET_GROUP, file_obj, caption=filename)
                print(f"Sent attachment: {filename}")

            print(f"Delivered from {sender}: {subject} ({len(attachments)} attachment(s))")


if __name__ == "__main__":
    asyncio.run(main())
