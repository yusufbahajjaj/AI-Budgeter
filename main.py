"""AI Budget Categorizer: turns raw bank transaction text into a budgeting category."""

import json
import os
import sys

from dotenv import load_dotenv
from google import genai
from google.genai import types

CATEGORIES = [
    "Food & Drink",
    "Groceries",
    "Transport",
    "Bills & Utilities",
    "Shopping",
    "Entertainment",
    "Health",
    "Transfers",
    "Other",
]

# System prompt: defines the AI's role, allowed categories, and strict output format.
SYSTEM_PROMPT = f"""You are a transaction categorizer for a personal budgeting app used in Singapore.

You receive ONE raw bank transaction or card notification text, such as
"GRAB* GRABFOOD SINGAPORE SG 14.80" or "NTUC FAIRPRICE XTRA JURONG POINT".

Your job:
1. Identify the merchant and write a clean, human-readable merchant name.
2. Choose exactly ONE category from this list: {", ".join(CATEGORIES)}.
3. Rate your confidence as "high", "medium" or "low".
4. Give a short reason (max 15 words).

Rules:
- Use Singapore context: GrabFood/Foodpanda = Food & Drink, Grab rides/Gojek/EZ-Link/SBS/SMRT = Transport,
  NTUC FairPrice/Sheng Siong/Cold Storage = Groceries, Singtel/SP Services/StarHub = Bills & Utilities.
- PayNow, PayLah and person-to-person payments = Transfers.
- If the text is unclear or you do not recognise the merchant, use "Other" with "low" confidence.
  Never invent a merchant that is not suggested by the text.
- If an amount appears in the text, copy it as a number; otherwise use null.
- Respond with ONLY a JSON object, no markdown and no extra text, in exactly this shape:
{{"merchant": "...", "category": "...", "amount": 0.0, "confidence": "high", "reason": "..."}}
"""

MODEL_NAME_DEFAULT = "gemini-2.5-flash"


def get_client():
    """Create the Gemini client using the API key from the environment (.env file)."""
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("Error: GEMINI_API_KEY is missing. Copy .env.example to .env and add your key.")
        sys.exit(1)
    return genai.Client(api_key=api_key)


def parse_result(raw_text):
    """Parse the model's JSON reply and fix invalid fields; returns None if it is not usable JSON."""
    try:
        cleaned = raw_text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        data = json.loads(cleaned)
    except (json.JSONDecodeError, AttributeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("category") not in CATEGORIES:
        data["category"] = "Other"
        data["confidence"] = "low"
    data.setdefault("merchant", "Unknown")
    data.setdefault("amount", None)
    data.setdefault("confidence", "low")
    data.setdefault("reason", "")
    return data


def categorize(client, transaction_text):
    """Send one transaction to the AI and return a result dict, or a dict with an 'error' message."""
    if not transaction_text.strip():
        return {"error": "Please enter some transaction text."}
    try:
        response = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", MODEL_NAME_DEFAULT),
            contents=transaction_text,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0,  # low temperature so the same input gives the same category
                response_mime_type="application/json",
            ),
        )
    except Exception as exc:  # network, quota, invalid key, etc.
        return {"error": f"The AI service could not be reached ({type(exc).__name__}). Check your key and connection."}

    if not response.text:
        return {"error": "The AI returned an empty response. Please try again."}

    result = parse_result(response.text)
    if result is None:
        return {"error": "The AI reply was not valid JSON. Please try again."}
    return result


def print_result(result):
    """Display one categorization result (or its error) in a readable format."""
    if "error" in result:
        print(f"  ! {result['error']}")
        return
    amount = f"${result['amount']:.2f}" if isinstance(result["amount"], (int, float)) else "n/a"
    print(f"  Merchant:   {result['merchant']}")
    print(f"  Category:   {result['category']}")
    print(f"  Amount:     {amount}")
    print(f"  Confidence: {result['confidence']}")
    print(f"  Reason:     {result['reason']}")


def main():
    """Run the interactive loop: one transaction per line, 'quit' to exit."""
    client = get_client()
    print("AI Budget Categorizer. Paste a transaction line, or 'quit' to exit.")
    while True:
        try:
            line = input("\n> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.strip().lower() in {"quit", "exit"}:
            break
        print_result(categorize(client, line))


if __name__ == "__main__":
    main()
