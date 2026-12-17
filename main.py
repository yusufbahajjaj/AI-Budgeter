"""AI Budget Categorizer: turns raw bank transaction text into a budgeting category."""

import json
import os
import sys

from dotenv import load_dotenv
from google import genai
from google.genai import types

BASE_CATEGORIES = [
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

RULES_FILE = "user_rules.json"  # personal rules; kept out of git (see .gitignore)
MODEL_NAME_DEFAULT = "gemini-3.5-flash-lite"

# System prompt: defines the AI's role, allowed categories, user rules and strict output format.
# {CATEGORIES} and {USER_RULES} are filled in at runtime by build_system_prompt().
SYSTEM_PROMPT = """You are a transaction categorizer for a personal budgeting app used in Singapore.

You receive ONE raw bank transaction or card notification text, such as
"GRAB* GRABFOOD SINGAPORE SG 14.80" or "NTUC FAIRPRICE XTRA JURONG POINT".

Your job:
1. Identify the merchant and write a clean, human-readable merchant name.
2. Choose exactly ONE category from this list: {CATEGORIES}.
3. Rate your confidence as "high", "medium" or "low".
4. Give a short reason (max 15 words).

Rules:
- Use Singapore context: GrabFood/Foodpanda = Food & Drink, Grab rides/Gojek/EZ-Link/SBS/SMRT = Transport,
  NTUC FairPrice/Sheng Siong/Cold Storage = Groceries, Singtel/SP Services/StarHub = Bills & Utilities.
- PayNow, PayLah and person-to-person payments = Transfers, unless a personal rule below says otherwise.
- If the text is unclear or you do not recognise the merchant, use "Other" with "low" confidence.
  Never invent a merchant that is not suggested by the text.
- If an amount appears in the text, copy it as a number; otherwise use null.
- Respond with ONLY a JSON object, no markdown and no extra text, in exactly this shape:
{"merchant": "...", "category": "...", "amount": 0.0, "confidence": "high", "reason": "..."}

Personal rules from the user (these override everything above; allow for spelling variations of the same name):
{USER_RULES}
"""


def load_rules():
    """Load the user's personal rules file, or return an empty rule set if it does not exist or is broken."""
    try:
        with open(RULES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("custom_categories", [])
        data.setdefault("rules", [])
        return data
    except (FileNotFoundError, json.JSONDecodeError):
        return {"custom_categories": [], "rules": []}


def save_rules(rules):
    """Write the personal rules back to disk so they are remembered next time."""
    with open(RULES_FILE, "w", encoding="utf-8") as f:
        json.dump(rules, f, indent=2, ensure_ascii=False)


def get_categories(rules):
    """Return the full category list: base categories plus any custom ones (before 'Other')."""
    custom = [c for c in rules["custom_categories"] if c not in BASE_CATEGORIES]
    return BASE_CATEGORIES[:-1] + custom + ["Other"]


def build_system_prompt(rules):
    """Fill the system prompt template with the current categories and personal rules."""
    if rules["rules"]:
        rule_lines = "\n".join(f'- If the text mentions "{r["match"]}", category = {r["category"]}' for r in rules["rules"])
    else:
        rule_lines = "- (none yet)"
    return SYSTEM_PROMPT.replace("{CATEGORIES}", ", ".join(get_categories(rules))).replace("{USER_RULES}", rule_lines)


def get_client():
    """Create the Gemini client using the API key from the environment (.env file)."""
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("Error: GEMINI_API_KEY is missing. Copy .env.example to .env and add your key.")
        sys.exit(1)
    return genai.Client(api_key=api_key)


def match_saved_rule(transaction_text, rules):
    """Return a result straight from a saved rule if its text appears in the transaction, else None."""
    upper = transaction_text.upper()
    for rule in rules["rules"]:
        if rule["match"].upper() in upper:
            return {
                "merchant": rule["match"].title(),
                "category": rule["category"],
                "amount": None,
                "confidence": "high",
                "reason": "Matched your saved rule.",
                "from_rule": True,
            }
    return None


def parse_result(raw_text, categories):
    """Parse the model's JSON reply and fix invalid fields; returns None if it is not usable JSON."""
    try:
        cleaned = raw_text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        data = json.loads(cleaned)
    except (json.JSONDecodeError, AttributeError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("category") not in categories:
        data["category"] = "Other"
        data["confidence"] = "low"
    data.setdefault("merchant", "Unknown")
    data.setdefault("amount", None)
    data.setdefault("confidence", "low")
    data.setdefault("reason", "")
    return data


def categorize(client, transaction_text, rules):
    """Categorize one transaction (saved rules first, then the AI); returns a result dict or {'error': ...}."""
    if not transaction_text.strip():
        return {"error": "Please enter some transaction text."}

    rule_result = match_saved_rule(transaction_text, rules)
    if rule_result:
        return rule_result

    try:
        response = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", MODEL_NAME_DEFAULT),
            contents=transaction_text,
            config=types.GenerateContentConfig(
                system_instruction=build_system_prompt(rules),
                temperature=0,  # low temperature so the same input gives the same category
                response_mime_type="application/json",
            ),
        )
    except Exception as exc:  # network, quota, invalid key, etc.
        detail = str(exc)[:300]  # show the real reason so problems are easy to diagnose
        return {"error": f"The AI service call failed ({type(exc).__name__}): {detail}"}

    if not response.text:
        return {"error": "The AI returned an empty response. Please try again."}

    result = parse_result(response.text, get_categories(rules))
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


def ask_for_category(result, rules):
    """Let the user pick a category for an uncertain result and save it as a rule; returns True if saved."""
    categories = get_categories(rules)
    print("  Not sure about this one. Which category should it be? (Enter to skip, or type a new category name)")
    for i, name in enumerate(categories, 1):
        print(f"    {i}. {name}")
    choice = input("  Choice: ").strip()
    if not choice:
        return False
    if choice.isdigit() and 1 <= int(choice) <= len(categories):
        category = categories[int(choice) - 1]
    else:
        category = choice  # a brand new custom category such as "Family"
        if category not in rules["custom_categories"]:
            rules["custom_categories"].append(category)

    match_text = input(f"  Remember rule for which name? [{result['merchant']}]: ").strip() or result["merchant"]
    rules["rules"].append({"match": match_text, "category": category})
    save_rules(rules)
    print(f"  Saved: anything containing '{match_text}' will be '{category}'.")
    return True


def main():
    """Run the interactive loop: one transaction per line, 'quit' to exit."""
    client = get_client()
    rules = load_rules()
    print("AI Budget Categorizer. Paste a transaction line, or 'quit' to exit.")
    while True:
        try:
            line = input("\n> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.strip().lower() in {"quit", "exit"}:
            break
        result = categorize(client, line, rules)
        print_result(result)
        uncertain = result.get("confidence") == "low" or result.get("category") == "Other"
        if "error" not in result and uncertain:
            if ask_for_category(result, rules):
                print_result(categorize(client, line, rules))


if __name__ == "__main__":
    main()
