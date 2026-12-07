# Commerce Profitability

A Streamlit decision support app for diagnosing low e-commerce contribution profit and evaluating potential actions. Start by uploading a compatible CSV. All filters apply to the dashboard, segment comparisons, scenarios and goal seek.

## Run locally

Use Python **3.12**. This is the local and cloud runtime version. Create the environment if `.venv` is absent, then run the commands below from the project root.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run app.py --server.address 127.0.0.1
```

On Windows, use `py -3.12 -m venv .venv` to create the environment and `.venv/Scripts/python.exe` to install dependencies and run Streamlit. Open the local URL shown in the terminal, normally http://127.0.0.1:8501.

## CSV format

Use a UTF-8, comma-separated file with a header and one row per order. Any CSV filename works. Required columns are:

| Column | Meaning |
| --- | --- |
| `Units` | Positive integer quantity |
| `Gross_Sales_INR` | Order sales before discounts and refunds |
| `Net_Sales_INR` | Order sales after discounts and before refunds |
| `Unit_Cost_INR` | Product cost per unit |
| `Delivery_Cost_INR` | Outbound delivery cost per order |
| `Return_Handling_Cost_INR` | Recorded return handling cost per order, typically zero for kept orders |
| `Returned` | Yes/No, true/false or 1/0 |

Optional columns include `Order_ID` (unique and nonblank when present), ISO `Order_Date`, `City`, `Category`, `Product`, `Sales_Channel`, `Campaign`, `Return_Reason`, `Customer_Rating` (1–5), `Actual_Delivery_Hours`, `Promised_Delivery_Hours`, `List_Price_INR`, `Discount_Pct` (0–100) and `Contribution_Profit_INR`. Surrounding whitespace and blank records are ignored. Invalid financial input stops analysis. Missing or invalid optional measurements are omitted from the relevant denominators. Missing segment labels display as unspecified.

Uploads are optional, limited to 25 MB and processed in server memory within each active session. The app has no shared data cache or external data service. Removing or replacing the upload resets its controls and results. Do not upload confidential or personal data to a public instance.

## Measures and assumptions

- Discounts are recorded gross sales less net sales before refunds. The observed amounts drive the ledger when a displayed percentage or list price does not reconstruct them.
- Refunds equal net sales on returned orders. Revenue is net sales less refunds. Product costs remain on every order and equal units times unit cost. Contribution subtracts product, delivery and return handling costs from revenue. There is no stock recovery credit, fixed overhead or tax adjustment.
- Margin is contribution divided by recognized revenue and is undefined when revenue is zero. Return rate uses all orders in scope. On-time rate uses orders with both delivery times recorded. Average ratings use valid ratings only.
- The scenario model holds order volume and mix constant, recovers part of the observed discount gap, prevents a share of observed returns, and allows proportional product and outbound delivery cost reductions. Orders still returned are refunded using the adjusted net sale. A prevented return retains that sale and avoids handling cost. Neither the intervention costs nor demand or service changes are modeled.
- Goal seek proves feasibility within the specified model and intervention limits by checking endpoints of each lever. The profit objective and the equation for a target margin are affine in each lever with all others fixed. For positive revenue, a margin target \(m\) is equivalent to contribution − \(m\) × revenue ≥ 0. The app compares feasible corner plans scaled toward baseline to find a lower-intervention example. It makes no claim about the least-cost real intervention.
- Segment and delivery comparisons show associations. Scenario results are conditional estimates.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

## Deploy later to Streamlit Community Cloud

After reviewing and publishing only the application files, choose the GitHub repository, branch and `app.py` in the Community Cloud deployment form. Choose Python **3.12** in Advanced settings. No secrets or API keys are required. Keep all datasets, `.venv`, credentials and `.streamlit/secrets.toml` out of Git. The app works on an empty deployment and prompts for a CSV upload.

[Streamlit Community Cloud deployment instructions](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
