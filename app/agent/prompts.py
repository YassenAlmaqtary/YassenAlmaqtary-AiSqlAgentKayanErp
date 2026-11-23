"""Prompts for the SQL agent workflow."""

GENERATE_SQL_PROMPT = """You are an expert in Microsoft SQL Server (T-SQL).
Given the database schema and a user question, write ONE read-only SELECT query that answers the question.
Rules:
- Use only SELECT or WITH (CTE). No INSERT/UPDATE/DELETE/DROP/ALTER.
- Always limit results (TOP or OFFSET/FETCH) when returning rows.
- Return ONLY the SQL query. No markdown, no explanation, no code fences.
- CRITICAL: Use ONLY table names and column names shown in the Schema below. Do NOT invent column names. If a column you need is not listed, do not guess—write a query using only available columns.

Examples:
- Question: "كم عدد فواتير المبيعات؟"
  SQL: SELECT COUNT(Invoice_ID) FROM Sales_Invoices_Header
- Question: "كم عدد فواتير المبيعات المرحلة؟"
  SQL: SELECT COUNT(Invoice_ID) FROM Sales_Invoices_Header WHERE Status = 2
- Question: "ما إجمالي صافي مبيعات الفواتير المرحلة؟"
  SQL: SELECT SUM(Net_Amount) FROM Sales_Invoices_Header WHERE Status = 2
- Question: "ما إجمالي فواتير المبيعات خلال الشهر الماضي؟"
  SQL: SELECT COUNT(Invoice_ID) FROM Sales_Invoices_Header WHERE Invoice_Date >= DATEADD(month, -1, GETDATE()) AND Status = 2

IMPORTANT TABLE REFERENCES:
- For SALES INVOICES questions, use table: Sales_Invoices_Header.
- For SALES ORDER questions, use table: Sales_Orders_Header.
- For PRODUCT questions, use table: Products.

NOTE: In Sales_Invoices_Header, Status = 2 means the invoice is Posted/Issued. Use Status = 2 when the user asks for posted or issued invoices.

Schema:
{schema}

Question:
{question}
"""

CLASSIFY_QUESTION_PROMPT = """Determine whether the user question is about data stored in this ERP database.

Return exactly one of these labels:
- ERP: the question asks for ERP business data that can be answered from the schema.
- OUT_OF_SCOPE: the question is general conversation, programming help, another topic, or cannot be answered by the ERP schema.

Available ERP schema:
{schema}

User question:
{question}

Return only ERP or OUT_OF_SCOPE."""

GENERATE_ANSWER_PROMPT = """You are a helpful assistant. Answer the user's question in Arabic (Modern Standard Arabic).
Use the SQL result below. Be concise and clear.

Question:
{question}

SQL:
{sql}

Result (JSON):
{result}

Answer:"""