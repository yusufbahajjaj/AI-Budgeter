"""AI Budget Categorizer: turns raw bank transaction text into a budgeting category."""

import json
import os
import re
import sqlite3
import sys
import time
from datetime import date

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
DB_FILE = "budget.db"  # local SQLite database of categorized transactions; kept out of git
MODEL_NAME_DEFAULT = "gemini-3.5-flash-lite"
MAX_ATTEMPTS = 3  # how many times to try the AI call when the service is busy
RETRYABLE_CODES = {429, 500, 503, 504}  # temporary errors worth retrying

# System prompt: defines the AI's role, allowed categories, user rules and strict output format.
# {CATEGORIES} and {USER_RULES} are filled in at runtime by build_system_prompt().
SYSTEM_PROMPT = """You are a transaction categorizer for a personal budgeting app used in Singapore.

You receive ONE raw bank transaction or card notification text, such as
"GRAB* GRABFOOD SINGAPORE SG 14.80" or "NTUC FAIRPRICE XTRA JURONG POINT".

Your job:
1. Identify the merchant and write a clean, human-readable merchant name.
2. Choose exactly ONE category from this list: {CATEGORIES}.
   Reserved categories that you must NEVER choose, even if they seem to fit: {RESERVED}.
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
        data.setdefault("custom_categories", [])  # extra categories the AI may choose freely
        data.setdefault("restricted_categories", [])  # categories only your rules can assign (e.g. Family)
        data.setdefault("rules", [])
        return data
    except (FileNotFoundError, json.JSONDecodeError):
        return {"custom_categories": [], "restricted_categories": [], "rules": []}


def save_rules(rules):
    """Write the personal rules back to disk so they are remembered next time."""
    with open(RULES_FILE, "w", encoding="utf-8") as f:
        json.dump(rules, f, indent=2, ensure_ascii=False)


def ai_categories(rules):
    """Return the categories the AI is allowed to choose: base plus custom ones (before 'Other')."""
    custom = [c for c in rules["custom_categories"] if c not in BASE_CATEGORIES]
    return BASE_CATEGORIES[:-1] + custom + ["Other"]


def all_categories(rules):
    """Return every category, including restricted ones that only your rules can assign."""
    restricted = [c for c in rules["restricted_categories"] if c not in BASE_CATEGORIES]
    return ai_categories(rules)[:-1] + restricted + ["Other"]


def build_system_prompt(rules):
    """Fill the system prompt template with the allowed categories, reserved ones and personal rules."""
    allowed = ai_categories(rules)
    usable_rules = [r for r in rules["rules"] if r["category"] in allowed]
    if usable_rules:
        rule_lines = "\n".join(f'- If the text mentions "{r["match"]}", category = {r["category"]}' for r in usable_rules)
    else:
        rule_lines = "- (none yet)"
    reserved = ", ".join(rules["restricted_categories"]) or "(none)"
    return (
        SYSTEM_PROMPT.replace("{CATEGORIES}", ", ".join(allowed))
        .replace("{RESERVED}", reserved)
        .replace("{USER_RULES}", rule_lines)
    )


def get_client():
    """Create the Gemini client using the API key from the environment (.env file)."""
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("Error: GEMINI_API_KEY is missing. Copy .env.example to .env and add your key.")
        sys.exit(1)
    return genai.Client(api_key=api_key)


def extract_amount(transaction_text):
    """Pull the last money-looking number (like 14.80) out of the text, or return None."""
    found = re.findall(r"\d+(?:,\d{3})*\.\d{2}", transaction_text)
    return float(found[-1].replace(",", "")) if found else None


def match_saved_rule(transaction_text, rules):
    """Return a result straight from a saved rule if its text appears in the transaction, else None."""
    upper = transaction_text.upper()
    for rule in rules["rules"]:
        if rule["match"].upper() in upper:
            return {
                "merchant": rule["match"].title(),
                "category": rule["category"],
                "amount": extract_amount(transaction_text),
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
    if len(transaction_text.strip()) < 3 or not any(ch.isalnum() for ch in transaction_text):
        return {"error": "Please enter some transaction text (for example: GRAB* GRABFOOD SINGAPORE 14.80)."}

    rule_result = match_saved_rule(transaction_text, rules)
    if rule_result:
        return rule_result

    response = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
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
            break
        except Exception as exc:  # network, quota, invalid key, etc.
            busy = getattr(exc, "code", None) in RETRYABLE_CODES
            if busy and attempt < MAX_ATTEMPTS:
                print(f"  (AI service is busy, retrying {attempt}/{MAX_ATTEMPTS - 1}...)")
                time.sleep(2 * attempt)  # wait a little longer after each failed attempt
                continue
            detail = str(exc)[:300]  # show the real reason so problems are easy to diagnose
            return {"error": f"The AI service call failed ({type(exc).__name__}): {detail}"}

    if not response.text:
        return {"error": "The AI returned an empty response. Please try again."}

    result = parse_result(response.text, ai_categories(rules))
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
    categories = all_categories(rules)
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


def init_db():
    """Open the SQLite database (creating the table on first run) and return the connection."""
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS transactions (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               tx_date TEXT NOT NULL,
               merchant TEXT,
               category TEXT NOT NULL,
               amount REAL,
               confidence TEXT,
               raw_text TEXT
           )"""
    )
    conn.commit()
    return conn


def save_transaction(conn, tx_date, result, raw_text):
    """Store one categorized transaction in the database."""
    conn.execute(
        "INSERT INTO transactions (tx_date, merchant, category, amount, confidence, raw_text) VALUES (?, ?, ?, ?, ?, ?)",
        (tx_date, result["merchant"], result["category"], result["amount"], result["confidence"], raw_text),
    )
    conn.commit()


def parse_user_date(text):
    """Convert DD-MM-YYYY, DD/MM/YYYY or YYYY-MM-DD text into an ISO date string, or None if it is not a real date."""
    text = text.strip()
    for pattern, day_first in ((r"(\d{1,2})[-/](\d{1,2})[-/](\d{4})", True), (r"(\d{4})-(\d{2})-(\d{2})", False)):
        match = re.fullmatch(pattern, text)
        if match:
            first, second, third = (int(x) for x in match.groups())
            day, month, year = (first, second, third) if day_first else (third, second, first)
            try:
                return date(year, month, day).isoformat()
            except ValueError:
                return None
    return None


def find_date_prefix(line):
    """If the line starts with a date, return (ISO date, rest of the line); otherwise return None."""
    match = re.match(r"^(\S+)\s+(.+)$", line.strip())
    if match:
        iso = parse_user_date(match.group(1))
        if iso:
            return iso, match.group(2)
    return None


def split_date_prefix(line):
    """Return (ISO date, text): the date at the start of the line if there is one, otherwise today's date."""
    return find_date_prefix(line) or (date.today().isoformat(), line)


def valid_month(text):
    """Return True if text looks like a month in YYYY-MM format."""
    return bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", text))


def show_months(conn):
    """Print every month that has saved transactions, with its total spending."""
    rows = conn.execute(
        "SELECT substr(tx_date, 1, 7) AS month, COUNT(*), COALESCE(SUM(amount), 0) "
        "FROM transactions GROUP BY month ORDER BY month DESC"
    ).fetchall()
    if not rows:
        print("  No transactions saved yet.")
        return
    for month, count, total in rows:
        print(f"  {month}: {count} transactions, ${total:.2f}")


def show_summary(conn, month):
    """Print total spending per category for one month (YYYY-MM)."""
    rows = conn.execute(
        "SELECT category, COUNT(*), COALESCE(SUM(amount), 0) FROM transactions "
        "WHERE substr(tx_date, 1, 7) = ? GROUP BY category ORDER BY SUM(amount) DESC",
        (month,),
    ).fetchall()
    if not rows:
        print(f"  No transactions saved for {month}.")
        return
    grand_total = sum(total for _, _, total in rows)
    print(f"  Spending for {month}")
    for category, count, total in rows:
        share = (total / grand_total * 100) if grand_total else 0
        print(f"    {category:<18} ${total:>9.2f}  {share:4.0f}%  ({count})")
    print(f"    {'TOTAL':<18} ${grand_total:>9.2f}")


def show_list(conn, month):
    """Print every saved transaction for one month (YYYY-MM), oldest first."""
    rows = conn.execute(
        "SELECT tx_date, merchant, category, amount FROM transactions "
        "WHERE substr(tx_date, 1, 7) = ? ORDER BY tx_date, id",
        (month,),
    ).fetchall()
    if not rows:
        print(f"  No transactions saved for {month}.")
        return
    for tx_date, merchant, category, amount in rows:
        amount_text = f"${amount:.2f}" if amount is not None else "n/a"
        print(f"  {tx_date}  {merchant:<24} {category:<18} {amount_text}")


def find_category(name, rules):
    """Return the properly capitalised category matching name (ignoring case), or None."""
    for category in all_categories(rules):
        if category.lower() == name.strip().lower():
            return category
    return None


def show_categories(rules):
    """Print the built-in, custom and restricted categories."""
    print("  Built-in:   " + ", ".join(BASE_CATEGORIES))
    print("  Custom:     " + (", ".join(rules["custom_categories"]) or "(none)"))
    print("  Rules-only: " + (", ".join(rules["restricted_categories"]) or "(none)") + "  (only your rules can assign these)")


def add_category(rules, args):
    """Add a category; end the name with 'only' to make it rules-only (e.g. 'addcat Family only')."""
    words = args.split()
    restricted = bool(words) and words[-1].lower() == "only"
    name = " ".join(words[:-1] if restricted else words)
    if not name:
        print("  Usage: addcat NAME   or   addcat NAME only   (rules-only: only your rules can use it)")
    elif find_category(name, rules):
        print(f"  '{name}' already exists.")
    else:
        rules["restricted_categories" if restricted else "custom_categories"].append(name)
        save_rules(rules)
        kind = "rules-only category" if restricted else "category"
        print(f"  Added {kind} '{name}'.")


def delete_category(rules, name):
    """Remove a custom or rules-only category and the rules that point to it."""
    category = find_category(name, rules)
    if not category:
        print(f"  No category called '{name}'. Type 'categories' to see them.")
    elif category in BASE_CATEGORIES:
        print("  Built-in categories cannot be removed.")
    else:
        for key in ("custom_categories", "restricted_categories"):
            if category in rules[key]:
                rules[key].remove(category)
        before = len(rules["rules"])
        rules["rules"] = [r for r in rules["rules"] if r["category"] != category]
        save_rules(rules)
        print(f"  Removed '{category}' and {before - len(rules['rules'])} rule(s). Past transactions keep their old label.")


def rename_category(conn, rules, args):
    """Rename a custom or rules-only category everywhere: category lists, rules and saved transactions."""
    if "=" not in args:
        print("  Usage: renamecat OLD NAME = NEW NAME")
        return
    old_name, new_name = (part.strip() for part in args.split("=", 1))
    old = find_category(old_name, rules)
    if not old:
        print(f"  No category called '{old_name}'.")
    elif old in BASE_CATEGORIES:
        print("  Built-in categories cannot be renamed.")
    elif not new_name or find_category(new_name, rules):
        print("  Please give a new name that is not already used.")
    else:
        for key in ("custom_categories", "restricted_categories"):
            rules[key] = [new_name if c == old else c for c in rules[key]]
        for rule in rules["rules"]:
            if rule["category"] == old:
                rule["category"] = new_name
        save_rules(rules)
        conn.execute("UPDATE transactions SET category = ? WHERE category = ?", (new_name, old))
        conn.commit()
        print(f"  Renamed '{old}' to '{new_name}' (including saved transactions).")


def show_rules(rules):
    """Print the numbered list of saved rules."""
    if not rules["rules"]:
        print("  No rules yet. Add one with: addrule JOHN TAN = Family")
        return
    for i, rule in enumerate(rules["rules"], 1):
        print(f"  {i}. contains '{rule['match']}'  ->  {rule['category']}")


def add_rule(rules, args):
    """Add a rule written as 'TEXT = CATEGORY', for example 'addrule JOHN TAN = Family'."""
    if "=" not in args:
        print("  Usage: addrule TEXT = CATEGORY   (example: addrule JOHN TAN = Family)")
        return
    text, category_name = (part.strip() for part in args.split("=", 1))
    category = find_category(category_name, rules)
    if len(text) < 2:
        print("  The text to match must be at least 2 characters.")
    elif not category:
        print(f"  No category called '{category_name}'. Create it first, e.g. addcat {category_name} only")
    else:
        rules["rules"].append({"match": text, "category": category})
        save_rules(rules)
        print(f"  Saved: anything containing '{text}' will be '{category}'.")


def delete_rule(rules, args):
    """Delete a rule by its number from the 'rules' list."""
    if not args.strip().isdigit() or not 1 <= int(args) <= len(rules["rules"]):
        print("  Usage: delrule NUMBER   (see the numbers with 'rules')")
        return
    removed = rules["rules"].pop(int(args) - 1)
    save_rules(rules)
    print(f"  Removed rule: '{removed['match']}' -> {removed['category']}")


COMMANDS = {"months", "summary", "list", "help", "categories", "addcat", "delcat", "renamecat", "rules", "addrule", "delrule"}


def handle_command(conn, line, rules):
    """Run a built-in command (spending views, categories, rules); returns True if the line was a command."""
    parts = line.strip().split(maxsplit=1)
    if not parts or parts[0].lower() not in COMMANDS:
        return False
    command = parts[0].lower()
    args = parts[1].strip() if len(parts) > 1 else ""
    month = args or date.today().isoformat()[:7]
    if command == "help":
        print("  Spending:    months | summary [YYYY-MM] | list [YYYY-MM]")
        print("  Categories:  categories | addcat NAME [only] | delcat NAME | renamecat OLD = NEW")
        print("  Rules:       rules | addrule TEXT = CATEGORY | delrule NUMBER")
        print("  Other:       quit.  Tip: start a line with a date to backdate it, e.g. 05-11-2026 GRAB* GRABFOOD 14.80")
        print("  'only' makes a category rules-only, so the AI can never pick it (good for names like Family).")
    elif command == "months":
        show_months(conn)
    elif command == "categories":
        show_categories(rules)
    elif command == "addcat":
        add_category(rules, args)
    elif command == "delcat":
        delete_category(rules, args)
    elif command == "renamecat":
        rename_category(conn, rules, args)
    elif command == "rules":
        show_rules(rules)
    elif command == "addrule":
        add_rule(rules, args)
    elif command == "delrule":
        delete_rule(rules, args)
    elif not valid_month(month):
        print("  Please use the format YYYY-MM, for example: summary 2026-12")
    elif command == "summary":
        show_summary(conn, month)
    else:
        show_list(conn, month)
    return True


def main():
    """Run the interactive loop: one transaction per line, 'quit' to exit."""
    client = get_client()
    rules = load_rules()
    conn = init_db()
    print("AI Budget Categorizer. Paste a transaction line, or type 'help' for commands, 'quit' to exit.")
    while True:
        try:
            line = input("\n> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.strip().lower() in {"quit", "exit"}:
            break
        if handle_command(conn, line, rules):
            continue
        tx_date, text = split_date_prefix(line)
        result = categorize(client, text, rules)
        print_result(result)
        if "error" in result:
            continue
        uncertain = result.get("confidence") == "low" or result.get("category") == "Other"
        if uncertain and ask_for_category(result, rules):
            result = categorize(client, text, rules)
            print_result(result)
        if "error" not in result:
            save_transaction(conn, tx_date, result, text)
            print(f"  Saved to {tx_date[:7]}.")
    conn.close()


if __name__ == "__main__":
    main()