# How to Use the AI Budget Categorizer (Simple Guide)

This guide is for anyone who just wants to use the app. No coding knowledge needed.

## What the app does

You paste in the text from your bank transactions. The app sorts each one into a category (like Food & Drink or Transport) and shows how much you spent in each category every month.

---

## Part 1: Set up (only once)

1. **Install Python** (version 3.10 or newer) from python.org. During installation, tick **"Add Python to PATH"**.
2. **Download the project** from GitHub (green **Code** button, then **Download ZIP**) and unzip it. Or ask whoever shared it with you.
3. **Open a terminal in the project folder.** On Windows: open the folder, click the address bar, type `cmd`, and press Enter.
4. **Install what the app needs.** Type this and press Enter:
   ```
   pip install -r requirements.txt
   ```
5. **Get a free AI key.**
   - Go to **aistudio.google.com** and sign in with a Google account.
   - Click **Get API key**, then **Create API key**, and copy it.
6. **Save the key.**
   - In the project folder, find the file called `.env.example`.
   - Make a copy and rename the copy to `.env`.
   - Open `.env` with Notepad and replace `your_api_key_here` with your key. Save it.

Never share your `.env` file or your key with anyone.

---

## Part 2: Start the app (every time)

1. Open a terminal in the project folder (see step 3 above).
2. Type this and press Enter:
   ```
   python app_gradio.py
   ```
3. After a few seconds you will see a web address like `http://127.0.0.1:7860`. Open it in your browser.
4. To close the app, go back to the terminal and press **Ctrl + C**.

---

## Part 3: Add your transactions

1. Click the **Add transactions** tab.
2. Paste your transactions into the big box, **one per line**. For example:
   ```
   GRAB* GRABFOOD SINGAPORE SG 14.80
   NTUC FAIRPRICE XTRA JURONG 53.20
   ```
3. **Dates:** lines without a date use the date in the box below (today by default, written DD-MM-YYYY). To give a line its own date, start it with the date:
   ```
   05-11-2026 SBS TRANSIT BUS/MRT 2.10
   ```
4. Click **Categorize** and wait a few seconds.
5. A table appears. Check each row:
   - **Category** is the AI's choice. If it is wrong, click the cell and type the right one (for example `Groceries`).
   - **Amount** is the price it found. Fix it if needed.
   - **Note** tells you if the AI was not sure.
6. Click **Save all**. The message "Saved ... transaction(s)" means it worked.

**Tip:** If you tick **Remember rule** on a row, the app will remember that merchant next time and get it right automatically. The **Rule text** is the part of the name it will look for. Make it short, such as `KOI THE`.

---

## Part 4: See your spending

1. Click the **Monthly summary** tab.
2. Choose a month from the **Month** list (shown as MM-YYYY, like `11-2026`). If the list is empty, click **Refresh**.
3. You will see the total spent, a table and a pie chart of your spending by category, and the list of transactions.
4. **To fix a mistake:** change a category in the transaction list, or tick **Delete** on a row, then click **Apply changes**.

---

## Part 5: Make it your own (categories and rules)

Click the **Categories and rules** tab.

**Add your own category**
- Type a name (for example `Rent`) and click **Add category**.

**Make a category only for certain names (like Family)**
1. Type `Family`, tick **Rules-only**, and click **Add category**.
2. Under **Rules**, type a name to look for (for example `JOHN TAN`), choose **Family** as the category, and click **Add rule**.

Now only transactions that contain `JOHN TAN` will be put in Family. The AI can never choose Family by itself.

**How rules work in one sentence:** if a transaction contains the rule's text (capital letters do not matter), it gets that category.

**Delete a rule:** type its number (from the table) in **Rule number to delete** and click **Delete rule**.

Rules only apply to new transactions. To change old ones, edit them in the Monthly summary tab.

---

## Something went wrong?

| What you see | What to do |
|---|---|
| "GEMINI_API_KEY is missing" | Check that your file is named exactly `.env` (not `.env.txt`) and has your key in it. Restart the app. |
| "The AI service is busy" or error 503 | The free AI service is crowded. The app tries again by itself. Wait a minute and click Categorize again. |
| Error 404 or "model not found" | Open `.env` and add a line `GEMINI_MODEL=` followed by the model name shown in Google AI Studio. |
| Error 429 | You went over the free limit. Wait a minute and try again. |
| The browser page does not open | Make sure the terminal is still running the app, then open `http://127.0.0.1:7860` yourself. |
| Month list is empty | You have not saved any transactions yet, or click **Refresh**. |

## Good to know

- Your transactions are saved only on your own computer, in a file called `budget.db`. Your rules are in `user_rules.json`.
- To start fresh, close the app and delete those two files.
- Use made-up transactions if you are showing the app to others, because the data is private.