# AI Budget Categorizer

An AI-powered tool that brings transactions from different banks into one place, categorizes them automatically, and shows your spending for each month. It is made for people who use more than one bank or card and want to see where their money went at the end of the month without sorting every transaction by hand.

## Problem Statement

Most people spend across several banks and cards, so seeing the whole month means checking each app and combining the results by hand. Banks do categorize transactions, but each bank only sees its own, uses its own fixed categories, and cannot be customized, for example to mark a PayNow to a family member as "Family". This app lets you put transactions from any bank in one place, uses AI to pick a category, learns your own categories and rules, and keeps a monthly summary.

## Technology Stack

- **Language:** Python 3.10 or later
- **AI:** Google Gemini API (`google-genai`), default model `gemini-3.5-flash-lite`
- **Interface:** Gradio (web interface), plus a command-line version
- **Other libraries:** `python-dotenv` (loads the API key from `.env`), `pandas` (tables), `matplotlib` (pie chart)
- **Storage:** SQLite (built into Python) for transactions, and a JSON file for your personal rules

## Setup Instructions

1. Clone the repository and open the folder:
   ```
   git clone https://github.com/yusufbahajjaj/ai-budget-categorizer.git
   cd ai-budget-categorizer
   ```
2. (Optional) Create and activate a virtual environment:
   ```
   python -m venv venv
   venv\Scripts\activate        # Windows
   source venv/bin/activate     # macOS / Linux
   ```
3. Install the dependencies:
   ```
   pip install -r requirements.txt
   ```
4. Get a free API key from Google AI Studio (https://aistudio.google.com): sign in, click **Get API key**, then **Create API key**.
5. Copy `.env.example` to `.env` and paste your key:
   ```
   GEMINI_API_KEY=your_api_key_here
   ```
   If the default model is not available to your account, add `GEMINI_MODEL=<model name shown in AI Studio>` to `.env`.
6. Run the web interface and open the link it prints (usually http://127.0.0.1:7860):
   ```
   python app_gradio.py
   ```
   Or use the command-line version instead: `python main.py` (type `help` to see its commands).

Your transactions are stored locally in `budget.db` and your personal rules in `user_rules.json`. Both are created automatically and are ignored by git. `user_rules.example.json` shows the format of the rules file.

### How to use the web interface

- **Add transactions:** paste one transaction per line (optionally starting with a date such as `05-11-2026`), press **Categorize**, fix anything that looks wrong in the review table, then press **Save all**.
- **Monthly summary:** choose a month to see the total, a table and pie chart per category, and the list of transactions. Categories can be changed or transactions deleted there.
- **Categories and rules:** add your own categories and rules. A *rules-only* category (like Family) can never be chosen by the AI. A transaction only gets it if it contains the text of one of your rules.

### Project files

| File | Purpose |
|---|---|
| `main.py` | AI logic, system prompt, rules, database and command-line version |
| `app_gradio.py` | Gradio web interface (uses `main.py`) |
| `requirements.txt` | Python dependencies |
| `.env.example` | Template for the API key |
| `user_rules.example.json` | Example personal rules (use fake names only) |
| `sample_transactions.txt` | Made-up transactions for testing |

## Usage Examples

**Example 1: a clear transaction**

Input:
```
GRAB* GRABFOOD SINGAPORE SG 14.80
```
Output:
```
Merchant:   GrabFood
Category:   Food & Drink
Amount:     $14.80
Confidence: high
Reason:     Transaction text clearly indicates a GrabFood order in Singapore.
```

**Example 2: public transport**

Input:
```
SBS TRANSIT BUS/MRT 2.10
```
Output:
```
Merchant:   SBS Transit
Category:   Transport
Amount:     $2.10
Confidence: high
Reason:     SBS Transit handles public transport in Singapore.
```

**Example 3: a personal rule** (after adding the rule `JOHN TAN` = `Family`, with Family as a rules-only category)

Input:
```
PAYNOW TO JOHN TAN 20.00
```
Output:
```
Merchant:   John Tan
Category:   Family
Amount:     $20.00
Confidence: high
Reason:     Matched your saved rule.
```

If the AI is not sure about a transaction, it marks it with low confidence and asks you to choose the category. You can save that choice as a rule so the same merchant is categorized correctly next time.

## Known Limitations

- **Amounts are read with a simple pattern.** The app takes the last number with two decimal places from the text (like `14.80`). A transaction without one is saved with no amount.
- **Rules need the exact text.** A rule for `JOHN TAN` will not match `JOHN T`, so a second rule is needed if the bank writes the name differently. Rules-only categories are never guessed by the AI.
- **It depends on the Gemini service.** The free tier has limits and the service can be busy. The app retries and shows a clear message, but cannot categorize while the service is down.
- **Singapore focus.** The prompt is tuned for Singapore merchants and may be less accurate for other countries.
- **Categories are typed in the tables.** In the web interface, categories in the review and transaction tables are typed rather than chosen from a list. Unknown names are rejected on save.
- **Manual input only.** Transactions from any bank can be pasted in, but there is no automatic connection to bank accounts. The data stays on your own computer.

## Future Improvements

- **Run a local LLM:** use a model running on your own computer (for example through Ollama) so bank text never leaves your device, with no API limits and offline use. Compare its accuracy against Gemini first, or use it as a hybrid: saved rules, then the local model, and only a cloud model when unsure.
- **Phone app:** wrap the categorizer in an API and read bank notifications automatically on Android and iOS, so transactions from every bank are categorized as they happen.
- **Accuracy testing:** build a labelled set of transactions and measure accuracy after every prompt change, then use it to improve the system prompt.
- **Import and export:** import statements from a CSV file and export the monthly summary.