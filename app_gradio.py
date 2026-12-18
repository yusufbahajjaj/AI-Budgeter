"""Gradio interface for the AI Budget Categorizer. Run with: python app_gradio.py"""

import os
from datetime import date

import gradio as gr
import pandas as pd
from matplotlib.figure import Figure
from dotenv import load_dotenv
from google import genai

import main

REVIEW_COLUMNS = ["Date", "Raw text", "Merchant", "Category", "Amount", "Confidence", "Remember rule", "Rule text", "Note"]
REVIEW_TYPES = ["str", "str", "str", "str", "number", "str", "bool", "str", "str"]
TX_COLUMNS = ["id", "Date", "Merchant", "Category", "Amount", "Raw text", "Delete"]
TX_TYPES = ["number", "str", "str", "str", "number", "str", "bool"]
TOTAL_COLUMNS = ["Category", "Total", "Share %", "Count"]

_client = None


def get_ai_client():
    """Create the Gemini client on first use, or return None if the API key is missing."""
    global _client
    if _client is None:
        load_dotenv()
        api_key = os.getenv("GEMINI_API_KEY")
        if api_key:
            _client = genai.Client(api_key=api_key)
    return _client


def display_date(iso):
    """Show an ISO date (YYYY-MM-DD) as DD-MM-YYYY."""
    return f"{iso[8:10]}-{iso[5:7]}-{iso[:4]}"


def month_label(month):
    """Show a month stored as YYYY-MM as MM-YYYY."""
    return f"{month[5:7]}-{month[:4]}"


def make_pie(totals):
    """Draw a pie chart of spending per category from a table with Category and Total columns."""
    fig = Figure(figsize=(6.5, 4.2))
    ax = fig.subplots()
    data = totals[totals["Total"] > 0] if len(totals) else totals
    if data.empty:
        ax.text(0.5, 0.5, "No spending to show", ha="center", va="center")
        ax.axis("off")
        return fig
    wedges, _, _ = ax.pie(data["Total"], autopct=lambda p: f"{p:.0f}%" if p >= 5 else "", startangle=90,
                          counterclock=False, wedgeprops={"edgecolor": "white"}, pctdistance=0.75)
    ax.legend(wedges, [f"{c} (${t:,.2f})" for c, t in zip(data["Category"], data["Total"])],
              loc="upper left", bbox_to_anchor=(0.98, 1), frameon=False)
    ax.axis("equal")
    fig.subplots_adjust(left=0.0, right=0.62, top=0.98, bottom=0.02)
    return fig


def get_months():
    """Return every month (YYYY-MM) that has saved transactions, newest first."""
    conn = main.init_db()
    months = [row[0] for row in conn.execute("SELECT DISTINCT substr(tx_date, 1, 7) AS m FROM transactions ORDER BY m DESC")]
    conn.close()
    return months


def month_update(selected=None):
    """Build a dropdown update listing the available months and keeping a valid selection."""
    months = get_months()
    value = selected if selected in months else (months[0] if months else None)
    return gr.update(choices=[(month_label(m), m) for m in months], value=value)  # shows MM-YYYY, stores YYYY-MM


# ---------- Tab 1: add transactions ----------

def categorize_cb(text, default_date, progress=gr.Progress()):
    """Categorize every pasted line and return an editable review table plus a status message."""
    empty = pd.DataFrame(columns=REVIEW_COLUMNS)
    client = get_ai_client()
    if client is None:
        return empty, "GEMINI_API_KEY is missing. Copy .env.example to .env, add your key and restart the app."
    default_iso = main.parse_user_date(default_date or "")
    if not default_iso:
        return empty, "The default date must look like 18-12-2026 (DD-MM-YYYY)."
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return empty, "Paste at least one transaction first."

    rules = main.load_rules()
    rows = []
    for i, line in enumerate(lines):
        progress(i / len(lines), desc=f"Categorizing {i + 1}/{len(lines)}")
        tx_date, raw = main.find_date_prefix(line) or (default_iso, line)
        shown_date = display_date(tx_date)
        result = main.categorize(client, raw, rules)
        if "error" in result:
            rows.append([shown_date, raw, "", "", None, "", False, "", "Error: " + result["error"]])
            continue
        unsure = result["confidence"] == "low" or result["category"] == "Other"
        from_rule = bool(result.get("from_rule"))
        note = "Matched your saved rule" if from_rule else ("Not sure - please check the category" if unsure else "")
        rows.append([shown_date, raw, result["merchant"], result["category"], result["amount"], result["confidence"],
                     unsure and not from_rule, result["merchant"], note])
    valid = ", ".join(main.all_categories(rules))
    return pd.DataFrame(rows, columns=REVIEW_COLUMNS), (
        f"Categorized {len(lines)} line(s). Edit anything that is wrong (Category must be one of: {valid}), "
        "tick 'Remember rule' to teach the app, then press Save."
    )


def save_cb(df):
    """Save the reviewed rows; rows with problems stay in the table so they can be fixed."""
    rules = main.load_rules()
    conn = main.init_db()
    saved, problems, keep = 0, [], []
    for i, row in df.iterrows():
        raw = str(row["Raw text"]).strip()
        if str(row["Note"]).startswith("Error") or not raw:
            continue
        category = main.find_category(str(row["Category"]), rules)
        tx_date = main.parse_user_date(str(row["Date"]))
        if not category or not tx_date:
            problems.append(f"Row {i + 1}: " + ("unknown category" if not category else "date must be DD-MM-YYYY"))
            keep.append(i)
            continue
        amount = pd.to_numeric(row["Amount"], errors="coerce")
        amount = None if pd.isna(amount) or amount == 0 else float(amount)
        merchant = str(row["Merchant"]).strip() or "Unknown"
        main.save_transaction(conn, tx_date, {"merchant": merchant, "category": category, "amount": amount,
                                              "confidence": str(row["Confidence"])}, raw)
        saved += 1
        rule_text = str(row["Rule text"]).strip()
        duplicate = any(r["match"].lower() == rule_text.lower() for r in rules["rules"])
        if row["Remember rule"] is True or row["Remember rule"] == True:  # noqa: E712 (numpy bool)
            if rule_text and not duplicate:
                rules["rules"].append({"match": rule_text, "category": category})
                main.save_rules(rules)
    conn.close()
    message = f"Saved {saved} transaction(s)."
    if problems:
        message += " Please fix these and save again: " + "; ".join(problems)
    return df.loc[keep] if keep else pd.DataFrame(columns=REVIEW_COLUMNS), message, month_update()


# ---------- Tab 2: monthly summary ----------

def summary_cb(month):
    """Return the headline numbers, per-category totals and transaction list for one month."""
    empty_totals = pd.DataFrame(columns=TOTAL_COLUMNS)
    if not month:
        return "No transactions saved yet.", empty_totals, make_pie(empty_totals), pd.DataFrame(columns=TX_COLUMNS)
    conn = main.init_db()
    rows = conn.execute("SELECT id, tx_date, merchant, category, amount, raw_text FROM transactions "
                        "WHERE substr(tx_date, 1, 7) = ? ORDER BY tx_date, id", (month,)).fetchall()
    conn.close()
    df = pd.DataFrame(rows, columns=["id", "Date", "Merchant", "Category", "Amount", "Raw text"])
    grand_total = float(df["Amount"].sum())
    totals = (df.groupby("Category")["Amount"].agg(Total="sum", Count="count").sort_values("Total", ascending=False)
              .reset_index())
    totals["Share %"] = (totals["Total"] / grand_total * 100).round(0) if grand_total else 0.0
    totals["Total"] = totals["Total"].round(2)
    headline = f"### {month_label(month)}: ${grand_total:,.2f} across {len(df)} transaction(s)"
    df["Date"] = df["Date"].map(display_date)
    return headline, totals[TOTAL_COLUMNS], make_pie(totals[["Category", "Total"]]), df.assign(Delete=False)[TX_COLUMNS]


def apply_changes_cb(df, month):
    """Apply category edits and deletions from the transaction table to the database."""
    rules = main.load_rules()
    conn = main.init_db()
    changed, deleted, skipped = 0, 0, []
    for _, row in df.iterrows():
        tx_id = int(row["id"])
        if row["Delete"] is True or row["Delete"] == True:  # noqa: E712 (numpy bool)
            conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
            deleted += 1
            continue
        current = conn.execute("SELECT category FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        if current and str(row["Category"]) != current[0]:
            category = main.find_category(str(row["Category"]), rules)
            if category:
                conn.execute("UPDATE transactions SET category = ? WHERE id = ?", (category, tx_id))
                changed += 1
            else:
                skipped.append(str(row["Category"]))
    conn.commit()
    conn.close()
    message = f"Updated {changed} category(ies), deleted {deleted} transaction(s)."
    if skipped:
        message += " Unknown categories ignored: " + ", ".join(skipped)
    return (message,) + summary_cb(month)


# ---------- Tab 3: categories and rules ----------

def settings_view(status=""):
    """Return the settings tab contents: status, category text, rules table and dropdown choices."""
    rules = main.load_rules()
    removable = rules["custom_categories"] + rules["restricted_categories"]
    text = (f"**Built-in:** {', '.join(main.BASE_CATEGORIES)}\n\n"
            f"**Custom (the AI can use these):** {', '.join(rules['custom_categories']) or 'none'}\n\n"
            f"**Rules-only (only your rules can assign these):** {', '.join(rules['restricted_categories']) or 'none'}")
    table = pd.DataFrame([[i + 1, r["match"], r["category"]] for i, r in enumerate(rules["rules"])],
                         columns=["#", "Text contains", "Category"])
    return (status, text, table, gr.update(choices=removable, value=None),
            gr.update(choices=main.all_categories(rules), value=None))


def add_category_cb(name, rules_only):
    """Add a custom or rules-only category."""
    rules = main.load_rules()
    name = (name or "").strip()
    if not name:
        return settings_view("Please type a name.")
    if main.find_category(name, rules):
        return settings_view(f"'{name}' already exists.")
    rules["restricted_categories" if rules_only else "custom_categories"].append(name)
    main.save_rules(rules)
    return settings_view(f"Added '{name}'.")


def delete_category_cb(name):
    """Delete a custom or rules-only category together with the rules that use it."""
    rules = main.load_rules()
    if not name:
        return settings_view("Choose a category to delete.")
    for key in ("custom_categories", "restricted_categories"):
        if name in rules[key]:
            rules[key].remove(name)
    rules["rules"] = [r for r in rules["rules"] if r["category"] != name]
    main.save_rules(rules)
    return settings_view(f"Deleted '{name}' and its rules. Past transactions keep their old label.")


def add_rule_cb(text, category):
    """Add a rule: transactions containing the text get the chosen category."""
    rules = main.load_rules()
    text = (text or "").strip()
    if len(text) < 2 or not category:
        return settings_view("Type at least 2 characters to match and choose a category.")
    rules["rules"].append({"match": text, "category": category})
    main.save_rules(rules)
    return settings_view(f"Saved: anything containing '{text}' will be '{category}'.")


def delete_rule_cb(number):
    """Delete a rule by its number in the rules table."""
    rules = main.load_rules()
    index = int(number) if number else 0
    if not 1 <= index <= len(rules["rules"]):
        return settings_view("Enter a rule number from the table.")
    removed = rules["rules"].pop(index - 1)
    main.save_rules(rules)
    return settings_view(f"Removed rule '{removed['match']}'.")


# ---------- Page layout ----------

def build_app():
    """Build the Gradio page with its three tabs and connect the buttons to the handlers above."""
    with gr.Blocks(title="AI Budget Categorizer") as demo:
        gr.Markdown("# 💸 AI Budget Categorizer\nPaste your transactions, let the AI categorize them, "
                    "and see your spending for each month.")
        with gr.Tabs():
            with gr.Tab("Add transactions"):
                gr.Markdown("One transaction per line. Start a line with a date like `05-11-2026` (DD-MM-YYYY) to give it its own date.")
                text = gr.Textbox(label="Transactions", lines=6,
                                  placeholder="GRAB* GRABFOOD SINGAPORE SG 14.80\nNTUC FAIRPRICE XTRA JURONG 53.20")
                default_date = gr.Textbox(label="Date for lines without one (DD-MM-YYYY)", value=date.today().strftime("%d-%m-%Y"))
                categorize_btn = gr.Button("Categorize", variant="primary")
                add_status = gr.Markdown()
                review = gr.Dataframe(headers=REVIEW_COLUMNS, datatype=REVIEW_TYPES, interactive=True, wrap=True,
                                      label="Review (editable)")
                save_btn = gr.Button("Save all", variant="primary")

            with gr.Tab("Monthly summary"):
                with gr.Row():
                    month = gr.Dropdown(label="Month", choices=[], interactive=True)
                    refresh_btn = gr.Button("Refresh")
                headline = gr.Markdown()
                with gr.Row():
                    totals = gr.Dataframe(label="Spending by category", headers=TOTAL_COLUMNS, interactive=False)
                    chart = gr.Plot(label="Spending by category")
                gr.Markdown("#### Transactions\nChange a category or tick Delete, then press Apply changes.")
                transactions = gr.Dataframe(headers=TX_COLUMNS, datatype=TX_TYPES, interactive=True, wrap=True)
                apply_btn = gr.Button("Apply changes")
                summary_status = gr.Markdown()

            with gr.Tab("Categories and rules"):
                settings_status = gr.Markdown()
                with gr.Accordion("How categories and rules work", open=False):
                    gr.Markdown(
                        "- **Built-in and custom categories:** the AI may choose any of these.\n"
                        "- **Rules-only categories** (like Family): the AI can never choose them. A transaction only gets one "
                        "if it contains the exact text of one of your rules.\n"
                        "- **Rules:** if a transaction contains the rule text (upper/lower case ignored), it gets that "
                        "category. Rules are checked before the AI, and the first matching rule wins.\n"
                        "- Rules apply to new transactions. Past transactions change only when you edit them in the "
                        "Monthly summary tab."
                    )
                with gr.Row():
                    with gr.Column():
                        gr.Markdown("### Categories")
                        categories_text = gr.Markdown()
                        new_category = gr.Textbox(label="New category name")
                        rules_only = gr.Checkbox(label="Rules-only (the AI can never pick it, e.g. Family)")
                        add_category_btn = gr.Button("Add category")
                        delete_category_dd = gr.Dropdown(label="Delete a category (its rules go too)", choices=[])
                        delete_category_btn = gr.Button("Delete category")
                    with gr.Column():
                        gr.Markdown("### Rules\nIf a transaction contains the text (ignoring case), it gets that category.")
                        rules_table = gr.Dataframe(headers=["#", "Text contains", "Category"], interactive=False)
                        rule_text = gr.Textbox(label="Text to match (for example: JOHN TAN)")
                        rule_category = gr.Dropdown(label="Category", choices=[])
                        add_rule_btn = gr.Button("Add rule")
                        rule_number = gr.Number(label="Rule number to delete", precision=0)
                        delete_rule_btn = gr.Button("Delete rule")

        summary_outputs = [headline, totals, chart, transactions]
        settings_outputs = [settings_status, categories_text, rules_table, delete_category_dd, rule_category]

        categorize_btn.click(categorize_cb, [text, default_date], [review, add_status])
        save_btn.click(save_cb, [review], [review, add_status, month])
        month.change(summary_cb, [month], summary_outputs)
        refresh_btn.click(month_update, [month], [month])
        apply_btn.click(apply_changes_cb, [transactions, month], [summary_status] + summary_outputs)
        add_category_btn.click(add_category_cb, [new_category, rules_only], settings_outputs)
        delete_category_btn.click(delete_category_cb, [delete_category_dd], settings_outputs)
        add_rule_btn.click(add_rule_cb, [rule_text, rule_category], settings_outputs)
        delete_rule_btn.click(delete_rule_cb, [rule_number], settings_outputs)
        demo.load(month_update, None, [month])
        demo.load(settings_view, None, settings_outputs)
    return demo


if __name__ == "__main__":
    build_app().launch()