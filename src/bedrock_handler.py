"""Amazon Bedrock handler for LLM-powered summarization and intent understanding."""

import json
import logging
import boto3
from botocore.exceptions import ClientError

from src.config import BEDROCK_REGION, BEDROCK_MODEL_ID

logger = logging.getLogger(__name__)

# Single shared client — initialized once, reused across all calls (no cold start penalty)
_client = None


def _get_client():
    global _client
    if _client is None:
        _client = boto3.client("bedrock-runtime", region_name=BEDROCK_REGION)
    return _client


def ask_bedrock(prompt: str, max_tokens: int = 1024) -> str:
    """Send a prompt to Amazon Bedrock and return the response text.

    Supports both Amazon Nova models and Anthropic Claude models on Bedrock.
    Model is configured via BEDROCK_MODEL_ID in .env.

    Args:
        prompt: The instruction/question to send
        max_tokens: Max tokens in the response (keep low for speed + cost)

    Returns:
        Response text from the model
    """
    try:
        client = _get_client()

        # Build request body
        # Claude 3 uses anthropic_version + messages format
        # Nova uses inferenceConfig format
        if "claude" in BEDROCK_MODEL_ID.lower():
            body = json.dumps({
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": max_tokens,
                "temperature": 0.3,
                "messages": [
                    {
                        "role": "user",
                        "content": prompt
                    }
                ]
            })
        else:
            # Amazon Nova format
            body = json.dumps({
                "messages": [
                    {
                        "role": "user",
                        "content": [{"text": prompt}]
                    }
                ],
                "inferenceConfig": {
                    "maxTokens": max_tokens,
                    "temperature": 0.3,
                }
            })

        response = client.invoke_model(
            modelId=BEDROCK_MODEL_ID,
            body=body,
            contentType="application/json",
            accept="application/json"
        )

        result = json.loads(response["body"].read())

        # Handle both Nova and Claude response formats
        if "output" in result:
            # Amazon Nova format
            return result["output"]["message"]["content"][0]["text"]
        elif "content" in result:
            # Anthropic Claude format
            return result["content"][0]["text"]
        else:
            logger.error(f"Unexpected Bedrock response format: {result}")
            return "Could not parse model response."
    except ClientError as e:
        logger.error(f"Bedrock API error: {e}")
        return f"AI summarization unavailable: {e.response['Error']['Message']}"
    except Exception as e:
        logger.error(f"Bedrock error: {e}")
        return f"AI summarization unavailable: {str(e)}"


def summarize_emails(emails: list) -> str:
    """Use Bedrock to produce a concise email summary with sender details.

    Args:
        emails: List of email dicts with sender, subject, body fields

    Returns:
        Human-readable summary string
    """
    if not emails:
        return "No emails to summarize."

    # Build a compact email list for the prompt — avoid sending full bodies to save tokens
    email_lines = []
    for i, e in enumerate(emails, 1):
        body_preview = (e.get("body") or "")[:300].strip()
        email_lines.append(
            f"{i}. From: {e.get('sender', 'Unknown')} <{e.get('sender_email', '')}>\n"
            f"   Subject: {e.get('subject', 'No Subject')}\n"
            f"   Preview: {body_preview if body_preview else '(no body)'}"
        )

    prompt = (
        "You are a personal assistant. Summarize the following emails concisely.\n"
        "For each email include: sender name, sender email, subject, and a 1-sentence summary.\n"
        "Format as a clean numbered list. Be brief.\n\n"
        + "\n\n".join(email_lines)
    )

    return ask_bedrock(prompt, max_tokens=800)


def summarize_document(content: str, filename: str) -> str:
    """Use Bedrock to summarize a document's content.

    Args:
        content: Text content of the document
        filename: Filename for context

    Returns:
        Concise summary string
    """
    if not content:
        return "Document appears to be empty or could not be read."

    # Truncate to avoid token limits — 3000 chars is enough for a good summary
    truncated = content[:3000]
    prompt = (
        f"Summarize the following document named '{filename}' in 3-5 sentences. "
        f"Focus on the key information.\n\n{truncated}"
    )
    return ask_bedrock(prompt, max_tokens=400)


def semantic_filter_emails(emails: list, concept: str) -> list:
    """Use Bedrock to filter emails that match a semantic concept.

    Sends email subjects + snippets in one batch to Bedrock.
    Bedrock returns the IDs of emails that match the concept.
    Uses subject+snippet only (no full body) — fast and cheap.

    Args:
        emails: List of email dicts with id, sender, subject, snippet fields
        concept: Natural language description e.g. 'service offering', 'job alert'

    Returns:
        List of email IDs that match the concept
    """
    if not emails:
        return []

    # Build compact representation — subject + snippet is enough for classification
    lines = []
    for e in emails:
        lines.append(
            f"ID:{e['id']} | From:{e.get('sender','')} | "
            f"Subject:{e.get('subject','')} | Preview:{e.get('snippet','')[:150]}"
        )

    prompt = (
        f"You are an email classifier. I will give you a list of emails.\n"
        f"Return ONLY the IDs of emails that match this description: '{concept}'\n"
        f"Return the IDs as a comma-separated list on a single line, nothing else.\n"
        f"If no emails match, return: NONE\n\n"
        f"Emails:\n" + "\n".join(lines)
    )

    response = ask_bedrock(prompt, max_tokens=500)
    response = response.strip()

    if response.upper() == "NONE" or not response:
        return []

    # Parse comma-separated IDs from response
    matched_ids = []
    for part in response.split(","):
        part = part.strip()
        # Extract just the ID part if Bedrock included extra text
        if part.startswith("ID:"):
            part = part[3:]
        if part:
            matched_ids.append(part)

    return matched_ids
