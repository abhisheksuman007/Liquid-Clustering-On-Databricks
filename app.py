import streamlit as st
import requests
import time
import pandas as pd
import io
import re
from typing import List, Tuple, Optional
import altair as alt  # Added for visualizations
from collections import Counter  # For query history deep dive
import matplotlib.pyplot as plt  # For PDF generation
from matplotlib.backends.backend_pdf import PdfPages  # For PDF export

# --------------------
# Custom CSS for Polish, Centering, Font Sizes, and Colors
# --------------------
st.markdown("""
    <style>
        .stApp {
            font-size: 17px;  /* Base font size increased by 1 */
        }
        h1 {
            font-size: 34px;  /* Increased by 2 for larger headings */
            color: #007bff;  /* Add blue color to title */
            text-align: center;
        }
        h2, h3 {
            font-size: 26px;  /* Increased by 2 for subheadings */
            color: #28a745;  /* Green for headers */
        }
        .stButton > button {
            width: 100%;
            background-color: #17a2b8;  /* Teal for buttons */
            color: white;
        }
        .stExpander {
            border: 1px solid #ddd;
            border-radius: 5px;
            padding: 10px;
        }
        div.row-widget.stRadio > div {
            flex-direction: row;
        }
        /* Center the main content */
        .block-container {
            max-width: 1200px;
            margin: 0 auto;
            padding: 1rem;
        }
        /* Ensure elements don't exceed container */
        * {
            box-sizing: border-box;
        }
    </style>
""", unsafe_allow_html=True)

# --------------------
# Page Configuration
# --------------------
st.set_page_config(page_title="Databricks Table Analyzer (Singles & Multi)", layout="centered")
st.title("🔍 Databricks Table Clustering Key Finder — Singles & Multi")

st.markdown("""
This app analyzes tables in Databricks to suggest potential clustering keys based on cardinality, skew, and query usage.
It supports single columns and optional multi-column suggestions.
""")

# Theme Toggle
theme = st.selectbox("Theme", ["Light", "Dark"], index=0)
if theme == "Dark":
    st.markdown("<style>body {background-color: #333; color: #fff;}</style>", unsafe_allow_html=True)

# Debug Toggle Checkbox (replaced button for simplicity, but can be changed)
show_debug = st.checkbox("Show Debug Logs", value=False)

# --------------------
# Tabs for Organization
# --------------------
tab1, tab2, tab3 = st.tabs(["🔑 Connection & Options", "📂 Select Tables", "📊 Results"])

with tab1:
    st.header("🔑 Databricks Connection")
    workspace_url = st.text_input(
        "Workspace URL",
        placeholder="https://<your-workspace>.cloud.databricks.com",
        help="Enter the URL of your Databricks workspace."
    )
    pat_token = st.text_input(
        "PAT Token",
        type="password",
        placeholder="Enter your Databricks PAT",
        help="Personal Access Token for authentication. Keep it secure!"
    )
    headers = {"Authorization": f"Bearer {pat_token}"} if pat_token else {}

    st.markdown("---")
    st.header("🔎 Query History Options")
    LOOKBACK_DAYS = st.number_input(
        "Lookback days",
        min_value=1,
        max_value=365,
        value=7,
        help="Number of days to look back in query history for usage analysis."
    )
    MIN_DURATION_MS = st.number_input(
        "Min duration (ms)",
        min_value=0,
        value=600000,
        help="Minimum query duration to consider. Lower values include more queries but may slow down analysis."
    )
    st.caption("Tip: Adjust these to capture relevant query patterns.")

    # Optional WHERE filter applied to table scans
    filter_condition = st.text_input(
        "🔎 Data filter (SQL WHERE clause, optional)",
        "",
        help="Apply a filter to the table scan for cardinality calculations (e.g., 'date > 2023-01-01')."
    )

    # Sampling for large tables
    sample_pct = st.slider(
        "Sample % for large tables",
        1, 100, 100,
        help="Use sampling to speed up analysis on huge tables (e.g., 1% sample)."
    )

    # Multi-column option
    analyze_multi = st.checkbox("Include Multi-Column Suggestions (Experimental)", help="Suggest 2-column combinations from top singles.")

    if st.button("Verify Connection"):
        if not workspace_url or not pat_token:
            st.error("Please provide both Workspace URL and PAT Token.")
        else:
            try:
                resp = requests.get(f"{workspace_url.rstrip('/')}/api/2.1/unity-catalog/catalogs", headers=headers, timeout=30)
                if resp.status_code == 200:
                    catalogs = [c["name"] for c in resp.json().get("catalogs", [])]
                    st.session_state["catalogs"] = catalogs
                    st.success("✅ Connection OK — catalogs fetched")
                else:
                    st.error(f"Connection failed: {resp.status_code} {resp.text}")
            except Exception as e:
                st.error(f"Error: {e}")

with tab2:
    col1, col2, col3 = st.columns(3)

    with col1:
        if "catalogs" in st.session_state:
            selected_catalog = st.selectbox("📂 Choose a Catalog", st.session_state["catalogs"])
        else:
            selected_catalog = None

    with col2:
        selected_schema = None
        if selected_catalog:
            try:
                r = requests.get(f"{workspace_url.rstrip('/')}/api/2.1/unity-catalog/schemas?catalog_name={selected_catalog}",
                                headers=headers, timeout=30)
                if r.status_code == 200:
                    schemas = [s["name"] for s in r.json().get("schemas", [])]
                    selected_schema = st.selectbox("📁 Choose a Schema", schemas)
                else:
                    st.error(f"Could not fetch schemas: {r.status_code} {r.text}")
            except Exception as e:
                st.error(f"Could not fetch schemas: {e}")

    with col3:
        selected_tables: List[str] = []
        if selected_schema:
            try:
                r = requests.get(f"{workspace_url.rstrip('/')}/api/2.1/unity-catalog/tables?catalog_name={selected_catalog}&schema_name={selected_schema}",
                                headers=headers, timeout=30)
                if r.status_code == 200:
                    tables = [t["name"] for t in r.json().get("tables", [])]
                    selected_tables = st.multiselect("📊 Choose Table(s)", tables)
                else:
                    st.error(f"Could not fetch tables: {r.status_code} {r.text}")
            except Exception as e:
                st.error(f"Could not fetch tables: {e}")

    # --------------------
    # Warehouses
    # --------------------
    selected_wh = None
    warehouse_map = {}
    if "catalogs" in st.session_state:
        try:
            r = requests.get(f"{workspace_url.rstrip('/')}/api/2.0/sql/warehouses", headers=headers, timeout=30)
            if r.status_code == 200:
                warehouses = r.json().get("warehouses", [])
                warehouse_map = {w["name"]: w["id"] for w in warehouses}
                if warehouse_map:
                    selected_wh = st.selectbox("🏗️ Choose a SQL Warehouse", list(warehouse_map.keys()), help="Select a warehouse to run queries against.", index=0)
                else:
                    st.warning("No warehouses found. Please check your permissions or configuration.")
            else:
                st.error(f"Could not fetch warehouses: {r.status_code} {r.text} - {r.json()}")
        except Exception as e:
            st.error(f"Could not fetch warehouses: {e}")
    else:
        st.warning("Please verify the connection first to load catalogs.")

    # Fallback manual warehouse ID
    if not warehouse_map:
        manual_wh_id = st.text_input("Enter Warehouse ID manually (if known)", help="Provide a warehouse ID if automatic fetch fails.")
        if manual_wh_id:
            warehouse_map["Manual"] = manual_wh_id
            selected_wh = "Manual"

with tab3:
    # --------------------
    # Query Runner
    # --------------------
    def run_query(workspace_url: str, headers: dict, warehouse_id: str, query: str, poll_interval=1) -> Tuple[Optional[dict], Optional[str]]:
        """Submit SQL via Databricks SQL statements API and poll until done."""
        endpoint = f"{workspace_url.rstrip('/')}/api/2.0/sql/statements"
        try:
            submit = requests.post(endpoint, headers={**headers, "Content-Type": "application/json"},
                                   json={"statement": query, "warehouse_id": warehouse_id, "wait_timeout": "30s"}, timeout=30)
        except Exception as e:
            return None, f"Failed to submit query: {e}"
        if submit.status_code != 200:
            return None, f"Failed to submit query: {submit.status_code} {submit.text}"
        stmt_id = submit.json().get("statement_id")
        # Poll
        while True:
            poll = requests.get(f"{endpoint}/{stmt_id}", headers=headers, timeout=30)
            if poll.status_code != 200:
                return None, f"Polling error: {poll.status_code} {poll.text}"
            js = poll.json()
            state = js.get("status", {}).get("state")
            if state in ("FAILED", "CANCELED"):
                return None, f"Query failed: {poll.text}"
            if state == "SUCCEEDED":
                return js, None
            time.sleep(poll_interval)

    # --------------------
    # SQL Normalization + Clause Extractors
    # --------------------
    def normalize_sql(sql: str) -> str:
        if not sql:
            return ""
        # Remove multi-line comments /* ... */
        s = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
        # Remove single-line comments -- ...
        s = re.sub(r"--.*?$", " ", s, flags=re.MULTILINE)
        # Collapse whitespace
        s = re.sub(r"\s+", " ", s)
        return s.strip()

    def extract_clauses(sql: str):
        """
        Return dict: {'full': normalized_sql, 'where': text or '', 'group_by': text or '', 'join_on_list': [on_texts...] }
        """
        norm = normalize_sql(sql).strip()
        out = {"full": norm, "where": "", "group_by": "", "join_on_list": []}

        # WHERE: capture between WHERE and next clause keyword
        where_m = re.search(r'\bwhere\b(.*?)(?=\bgroup\s+by\b|\border\s+by\b|\bhaving\b|\bunion\b|\blimit\b|\bselect\b|$)',
                            norm, flags=re.IGNORECASE | re.DOTALL)
        if where_m:
            out["where"] = where_m.group(1).strip()

        # GROUP BY
        group_m = re.search(r'\bgroup\s+by\b(.*?)(?=\border\s+by\b|\bhaving\b|\blimit\b|\bselect\b|$)',
                            norm, flags=re.IGNORECASE | re.DOTALL)
        if group_m:
            out["group_by"] = group_m.group(1).strip()

        # JOIN ... ON ... (multiple joins)
        for m in re.finditer(r'\bjoin\b.*?\bon\b(.*?)(?=\bjoin\b|\bwhere\b|\bgroup\b|\border\b|\blimit\b|\bselect\b|$)',
                             norm, flags=re.IGNORECASE | re.DOTALL):
            on_text = m.group(1).strip()
            out["join_on_list"].append(on_text)

        # ALSO: capture ON clauses even if not preceded by a join capture (defensive)
        for m in re.finditer(r'\bon\b(.*?)(?=\bjoin\b|\bwhere\b|\bgroup\b|\border\b|\blimit\b|\bselect\b|$)',
                             norm, flags=re.IGNORECASE | re.DOTALL):
            candidate = m.group(1).strip()
            if candidate and candidate not in out["join_on_list"]:
                out["join_on_list"].append(candidate)

        return out

    def build_column_token_regex(col: str):
        """Build a regex that matches column occurrences with optional prefixes/aliases and optional quoting/backticks."""
        esc = re.escape(col)
        # allow prefixes like db.schema.table. or alias.
        prefix = r'(?:\b[\w$]+\s*\.\s*)*'   # zero or more dotted prefixes (table., schema.table., etc.)
        # Accept forms: `col`, "col", [col], or unquoted col
        token = rf'{prefix}(?:`{esc}`|"{esc}"|\[{esc}\]|{esc})\b'
        return re.compile(token, flags=re.IGNORECASE)

    # --------------------
    # Fetch Query History (system.query.history) with Caching
    # --------------------
    @st.cache_data(ttl=300)
    def fetch_query_history_sql(workspace_url: str, headers: dict, warehouse_id: str, table_name: str, lookback_days: int, min_duration_ms: int) -> List[str]:
    # Use fully qualified table name for more precise matching
        full_table_name = f"{selected_catalog}.{selected_schema}.{table_name}" if selected_catalog and selected_schema else table_name
        safe_full_table = full_table_name.replace("'", "''").lower()  # Lower for robustness
        safe_table_short = table_name.replace("'", "''").lower()

        # First, run a broad count query to check if table has data (debug)
        count_sql = f"""
            SELECT COUNT(*) as total_queries
            FROM system.query.history
            WHERE start_time >= current_timestamp() - INTERVAL {int(lookback_days)} DAYS
        """
        if show_debug:
            st.write(f"Debug: Checking if system.query.history has data with: {count_sql}")
        count_js, count_err = run_query(workspace_url, headers, warehouse_id, count_sql)
        if count_err:
            if show_debug:
                st.write(f"Debug: Error accessing system.query.history: {count_err} - Check permissions (grant USE CATALOG on system, USE SCHEMA on system.query, SELECT on system.query.history via metastore/account admin).")
            return []
        count_rows = count_js.get("result", {}).get("data_array", [])
        total_queries = int(count_rows[0][0]) if count_rows else 0
        if show_debug:
            st.write(f"Debug: system.query.history has {total_queries} total queries in the last {lookback_days} days (ignoring filters). If 0, no data available or retention expired.")

        # Main query: Broaden ILIKE to match full or short table name
        sql = f"""
            SELECT statement_text
            FROM system.query.history
            WHERE (LOWER(statement_text) ILIKE '%{safe_full_table}%' OR LOWER(statement_text) ILIKE '%{safe_table_short}%')
            AND start_time >= current_timestamp() - INTERVAL {int(lookback_days)} DAYS
            -- AND total_duration_ms > {int(min_duration_ms)}  -- Commented out to broaden; reinstate if needed
            ORDER BY start_time DESC
            LIMIT 500
        """
        if show_debug:
            st.write(f"Debug: Query history SQL for {table_name}: {sql}")
        js, err = run_query(workspace_url, headers, warehouse_id, sql)
        if err:
            if show_debug:
                st.write(f"Debug: Error fetching query history: {err} - Likely permissions issue; ensure metastore/account admin grants access.")
            return []
        rows = js.get("result", {}).get("data_array", [])
        queries = [r[0] or "" for r in rows]
        if show_debug:
            st.write(f"Debug: Fetched {len(queries)} queries for table {table_name}")
            if queries:
                st.write(f"Debug: Sample raw query: {queries[0][:200]}...")
                st.write(f"Debug: Sample normalized query: {normalize_sql(queries[0])[:200]}...")
            else:
                st.write("Debug: No queries matched. Try increasing lookback_days (e.g., 30+), removing min_duration_ms, or confirming queries reference the table. Also, check if statement_text is compressed/empty in docs.")
        return queries
    # def fetch_query_history_sql(workspace_url: str, headers: dict, warehouse_id: str, table_name: str, lookback_days: int, min_duration_ms: int) -> List[str]:
    #     """
    #     Run a SQL against system.query.history to fetch statement_text for queries referencing this table.
    #     Returns list of statement_text strings.
    #     """
    #     # Use fully qualified table name for more precise matching
    #     full_table_name = f"{selected_catalog}.{selected_schema}.{table_name}" if selected_catalog and selected_schema else table_name
    #     safe_table = full_table_name.replace("'", "''")
    #     sql = f"""
    #         SELECT statement_text
    #         FROM system.query.history
    #         WHERE statement_text ILIKE '%{safe_table}%'
    #           AND start_time >= current_timestamp() - INTERVAL {int(lookback_days)} DAYS
    #           AND total_duration_ms > {int(min_duration_ms)}
    #         ORDER BY start_time DESC
    #         LIMIT 500
    #     """
    #     if show_debug:
    #         st.write(f"Debug: Query history SQL for {table_name}: {sql}")
    #     js, err = run_query(workspace_url, headers, warehouse_id, sql)
    #     if err:
    #         if show_debug:
    #             st.write(f"Debug: Error fetching query history: {err}")
    #         return []
    #     rows = js.get("result", {}).get("data_array", [])
    #     queries = [r[0] or "" for r in rows]
    #     # print(queries)
    #     if show_debug:
    #         st.write(f"Debug: Fetched {len(queries)} queries for table {table_name}")
    #         st.write(f"list:")
    #         st.write(print(queries))
    #         if queries:
    #             st.write(f"Debug: Sample normalized query: {normalize_sql(queries[0])[:200]}...")
    #     return queries

    # --------------------
    # Clause Counting
    # --------------------
    def count_clause_hits_for_column(column: str, queries: List[str]) -> Tuple[int, int, int, int]:
        """
        returns (usage_count, where_count, groupby_count, join_count)
        """
        token_re = build_column_token_regex(column)
        usage = 0
        where_c = 0
        group_c = 0
        join_c = 0
        for raw in queries:
            if not raw:
                continue
            # Use normalized clauses for matching
            clauses = extract_clauses(raw)
            full = clauses["full"]
            if token_re.search(full):
                usage += 1
                if show_debug:
                    st.write(f"Debug: Column '{column}' matched in full query: {full[:100]}...")
            where_text = clauses.get("where") or ""
            if where_text and token_re.search(where_text):
                where_c += 1
                if show_debug:
                    st.write(f"Debug: Column '{column}' matched in WHERE: {where_text[:100]}...")
            group_text = clauses.get("group_by") or ""
            if group_text and token_re.search(group_text):
                group_c += 1
                if show_debug:
                    st.write(f"Debug: Column '{column}' matched in GROUP BY: {group_text[:100]}...")
            for on_text in clauses.get("join_on_list", []):
                if on_text and token_re.search(on_text):
                    join_c += 1
                    if show_debug:
                        st.write(f"Debug: Column '{column}' matched in JOIN ON: {on_text[:100]}...")
                    break
        if show_debug:
            st.write(f"Debug: For column '{column}', usage_count={usage}, where={where_c}, group={group_c}, join={join_c}")
        return usage, where_c, group_c, join_c

    # --------------------
    # Helper to Fetch Table Metadata (PK/CK)
    # --------------------
    def get_table_metadata_from_api(workspace_url: str, headers: dict, full_table_name: str) -> Tuple[Optional[str], Optional[str]]:
        """
        Try Unity Catalog table get endpoint to fetch primary_key and clustering_columns.
        full_table_name must be 'catalog.schema.table'
        """
        try:
            # `name` param expects full name: catalog.schema.table
            url = f"{workspace_url.rstrip('/')}/api/2.1/unity-catalog/tables/get?name={full_table_name}"
            r = requests.get(url, headers=headers, timeout=20)
            if r.status_code == 200:
                obj = r.json()
                props = obj.get("properties", {}) or {}
                primary_key = obj.get("primary_key") or props.get("primaryKey") or None
                clustering_cols = obj.get("clustering_columns") or props.get("clusteringKey") or None
                # Normalize clustering to comma-separated string if list
                if isinstance(clustering_cols, list):
                    clustering_cols = ", ".join(clustering_cols)
                return primary_key, clustering_cols
        except Exception:
            pass
        return None, None

    def get_clustering_from_describe_detail(workspace_url: str, headers: dict, warehouse_id: str, full_table_name: str) -> Optional[str]:
        """
        Fallback: try DESCRIBE DETAIL <table> and parse clustering_columns from JSON result if present
        """
        try:
            sql = f"DESCRIBE DETAIL {full_table_name}"
            js, err = run_query(workspace_url, headers, warehouse_id, sql)
            if err:
                return None
            # DESCRIBE DETAIL returns a JSON/text column in some environments; try to find clustering info in returned data_array
            rows = js.get("result", {}).get("data_array", [])
            # Often DESCRIBE DETAIL returns a single row with many key/value pairs. Try to find JSON-like text and parse if possible.
            for r in rows:
                for v in r:
                    if isinstance(v, str) and '"clustering_columns"' in v:
                        # attempt to extract a list via regex
                        m = re.search(r'"clustering_columns"\s*:\s*\[([^\]]*)\]', v)
                        if m:
                            vals = [s.strip().strip('"').strip("'") for s in m.group(1).split(",") if s.strip()]
                            return ", ".join(vals) if vals else None
        except Exception:
            pass
        return None

    # --------------------
    # Scoring Helpers
    # --------------------
    def cardinality_score(ratio):
        if 0.05 <= ratio <= 0.5:
            return 100
        elif 0.01 <= ratio < 0.05 or 0.5 < ratio <= 0.8:
            return 60
        else:
            return 20

    def skewness_score(skew_ratio):
        if skew_ratio <= 0.3:
            return 100
        elif skew_ratio <= 0.6:
            return 60
        else:
            return 20

    def usage_score(usage_count):
        if usage_count >= 10:
            return 100
        elif usage_count >= 5:
            return 70
        elif usage_count >= 1:
            return 40
        else:
            return 10

    def type_suitability_multiplier(col_type: str):
        good_types = ['int', 'bigint', 'smallint', 'tinyint', 'string', 'varchar', 'char', 'timestamp', 'date']
        if any(t in (col_type or "").lower() for t in good_types):
            return 1.2
        return 0.8  # Penalize floats, decimals, etc.

    def final_score(ratio, skew_ratio, usage_count, col_type):
        base = (0.4 * cardinality_score(ratio)) + (0.2 * skewness_score(skew_ratio)) + (0.4 * usage_score(usage_count))
        return round(base * type_suitability_multiplier(col_type), 2)

    # --------------------
    # Run Analysis Button
    # --------------------
    if st.button("🔬 Run Analysis", type="primary"):
        if not selected_wh or selected_wh not in warehouse_map or not selected_tables:
            st.error("Please select a valid warehouse and at least one table.")
        else:
            if show_debug:
                st.write(f"Debug: Selected warehouse = {selected_wh}, Warehouse ID = {warehouse_map.get(selected_wh)}")  # Debug line
            with st.spinner("Analyzing tables... This may take a few minutes."):
                progress_bar = st.progress(0)
                all_rows = []
                multi_rows = [] if analyze_multi else None
                # Dynamic total_steps calculation
                n_singles = len(selected_tables) * 5  # 5 steps per table for single-column analysis
                n_multi = len(selected_tables) * 3 if analyze_multi else 0  # 3 extra steps per table for multi-column setup
                if analyze_multi:
                    n_combinations = len(selected_tables) * (5 * 4 // 2)  # Max 5 singles, 5*4/2 = 10 combinations per table
                    n_triples = len(selected_tables) * (5 * 4 * 3 // 6)  # 10 for triples
                    n_multi += n_combinations + n_triples
                total_steps = n_singles + n_multi
                current_step = 0

                # Adjust sample clause with validation
                sample_clause = f"TABLESAMPLE ({int(sample_pct)} PERCENT)" if sample_pct < 100 else ""
                if sample_clause:
                    try:
                        # Test the sample clause
                        test_sql = f"SELECT COUNT(*) FROM {full_table} {sample_clause} LIMIT 1"
                        test_js, test_err = run_query(workspace_url, headers, warehouse_map[selected_wh], test_sql)
                        if test_err:
                            st.warning(f"Sampling not supported for {full_table}. Falling back to full table scan.")
                            sample_clause = ""
                    except Exception:
                        sample_clause = ""

                for table in selected_tables:
                    st.markdown(f"### 📊 Analyzing **{selected_catalog}.{selected_schema}.{table}**")

                    full_table = f"{selected_catalog}.{selected_schema}.{table}"

                    # --- 1) Try to fetch metadata (PK/CK)
                    pk, ck = get_table_metadata_from_api(workspace_url, headers, full_table)
                    current_step += 1
                    progress_bar.progress(min(1.0, current_step / total_steps))
                    if show_debug:
                        st.write(f"Debug: current_step={current_step}, total_steps={total_steps}, ratio={current_step / total_steps}")
                    if (not pk or not ck) and selected_wh and warehouse_map.get(selected_wh):
                        # fallback to DESCRIBE DETAIL
                        ck_fallback = get_clustering_from_describe_detail(workspace_url, headers, warehouse_map[selected_wh], full_table)
                        if ck_fallback and not ck:
                            ck = ck_fallback

                    # --- 2) DESCRIBE TABLE to get columns, types & comments
                    desc_sql = f"DESCRIBE TABLE {full_table}"
                    desc_js, err = run_query(workspace_url, headers, warehouse_map[selected_wh], desc_sql)
                    current_step += 1
                    progress_bar.progress(min(1.0, current_step / total_steps))
                    if show_debug:
                        st.write(f"Debug: current_step={current_step}, total_steps={total_steps}, ratio={current_step / total_steps}")
                    if err:
                        st.error("Failed to describe table: " + str(err))
                        continue
                    data_array = desc_js.get("result", {}).get("data_array", [])
                    cols = []
                    col_type_map = {}
                    col_comment_map = {}
                    for r in data_array:
                        if not r:
                            continue
                        col_name = r[0]
                        col_type = r[1] if len(r) > 1 else None
                        comment = r[2] if len(r) > 2 else None
                        if col_name and not str(col_name).startswith("#"):
                            cols.append(col_name)
                            col_type_map[col_name] = col_type or "unknown"
                            col_comment_map[col_name] = comment or ""

                    if not cols:
                        st.warning("No columns detected for table " + table)
                        continue

                    # --- 3) Get query history (system.query.history)
                    queries = fetch_query_history_sql(workspace_url, headers, warehouse_map[selected_wh], table, LOOKBACK_DAYS, MIN_DURATION_MS)
                    current_step += 1
                    progress_bar.progress(min(1.0, current_step / total_steps))
                    if show_debug:
                        st.write(f"Debug: current_step={current_step}, total_steps={total_steps}, ratio={current_step / total_steps}")
                    queries = [q or "" for q in queries]

                    # --- 4) run approx_count_distinct per column (single shot)
                    where_clause = f"WHERE {filter_condition}" if filter_condition else ""
                    count_exprs = ", ".join([f"approx_count_distinct(`{c}`) as `{c}__dc`" for c in cols])
                    q_sql = f"SELECT COUNT(*) as total_count, {count_exprs} FROM {full_table} {sample_clause} {where_clause}"
                    if show_debug:
                        st.write(f"Debug: Running query: {q_sql}")  # Debug the query
                    q_js, err = run_query(workspace_url, headers, warehouse_map[selected_wh], q_sql)
                    current_step += 1
                    progress_bar.progress(min(1.0, current_step / total_steps))
                    if show_debug:
                        st.write(f"Debug: current_step={current_step}, total_steps={total_steps}, ratio={current_step / total_steps}")
                    if err:
                        st.error(f"Failed counts query: {err}")
                        continue
                    row = q_js.get("result", {}).get("data_array", [])
                    if not row:
                        st.warning("Counts query returned no rows")
                        continue
                    r0 = row[0]
                    total_count = int(r0[0]) if r0[0] is not None else 0
                    distinct_counts = r0[1:]

                    # --- 5) combine metrics per column
                    for col, dcount in zip(cols, distinct_counts):
                        d = int(dcount) if dcount else 0
                        ratio = d / total_count if total_count > 0 else 0
                        skew = 1 - ratio if total_count > 0 else 1

                        # clause counting & usage
                        usage_count, where_c, group_c, join_c = count_clause_hits_for_column(col, queries)

                        score = final_score(ratio, skew, usage_count, col_type_map.get(col, "unknown"))
                        is_current = col in (ck or "")  # Simple check if matches current CK

                        all_rows.append({
                            "catalog": selected_catalog,
                            "schema": selected_schema,
                            "table": table,
                            "primary_keys": pk,
                            "clustering_keys": ck,
                            "column": col,
                            "type": col_type_map.get(col, "unknown"),
                            "comment": col_comment_map.get(col, ""),
                            "total_count": total_count,
                            "distinct_count": d,
                            "cardinality_ratio": round(ratio, 6),
                            "skew_ratio": round(skew, 6),
                            "query_usage_count": usage_count,
                            "where_count": where_c,
                            "groupby_count": group_c,
                            "join_count": join_c,
                            "final_score": score,
                            "rank": "",  # Will be calculated later
                            "is_current_clustering": "Yes" if is_current else "No"
                        })
                    current_step += 1
                    progress_bar.progress(min(1.0, current_step / total_steps))
                    if show_debug:
                        st.write(f"Debug: current_step={current_step}, total_steps={total_steps}, ratio={current_step / total_steps}")

                    # Multi-column analysis (pairs and triples)
                    if analyze_multi:
                        df_temp = pd.DataFrame(all_rows).sort_values(by="final_score", ascending=False)
                        top_singles = df_temp.nlargest(5, 'final_score')['column'].tolist()  # Top 5
                        # Pairs
                        for i in range(len(top_singles)):
                            for j in range(i+1, len(top_singles)):
                                col1, col2 = top_singles[i], top_singles[j]
                                multi_col = f"{col1} + {col2}"
                                multi_sql = f"SELECT approx_count_distinct(concat(`{col1}`, '|', `{col2}`)) as dc FROM {full_table} {sample_clause} {where_clause}"
                                multi_js, multi_err = run_query(workspace_url, headers, warehouse_map[selected_wh], multi_sql)
                                current_step += 1
                                progress_bar.progress(min(1.0, current_step / total_steps))
                                if show_debug:
                                    st.write(f"Debug: current_step={current_step}, total_steps={total_steps}, ratio={current_step / total_steps}")
                                if multi_err:
                                    continue
                                multi_row = multi_js.get("result", {}).get("data_array", [[]])[0]
                                multi_d = int(multi_row[0]) if multi_row else 0
                                multi_ratio = multi_d / total_count if total_count > 0 else 0
                                multi_skew = 1 - multi_ratio if total_count > 0 else 1
                                # Combined usage: average of individuals
                                usage1 = df_temp[df_temp['column'] == col1]['query_usage_count'].values[0]
                                usage2 = df_temp[df_temp['column'] == col2]['query_usage_count'].values[0]
                                multi_usage = (usage1 + usage2) / 2
                                # Type: combined, take average multiplier
                                type1 = col_type_map.get(col1, "unknown")
                                type2 = col_type_map.get(col2, "unknown")
                                multi_score = final_score(multi_ratio, multi_skew, multi_usage, type1) * 0.5 + final_score(multi_ratio, multi_skew, multi_usage, type2) * 0.5
                                is_current_multi = all(c in (ck or "") for c in [col1, col2])

                                multi_rows.append({
                                    "catalog": selected_catalog,
                                    "schema": selected_schema,
                                    "table": table,
                                    "primary_keys": pk,
                                    "clustering_keys": ck,
                                    "column": multi_col,
                                    "type": f"{type1} + {type2}",
                                    "comment": "",
                                    "total_count": total_count,
                                    "distinct_count": multi_d,
                                    "cardinality_ratio": round(multi_ratio, 6),
                                    "skew_ratio": round(multi_skew, 6),
                                    "query_usage_count": multi_usage,
                                    "where_count": 0,  # Not computed for multi
                                    "groupby_count": 0,
                                    "join_count": 0,
                                    "final_score": multi_score,
                                    "rank": "",  # Will be calculated later
                                    "is_current_clustering": "Yes" if is_current_multi else "No"
                                })
                        # Triples
                        for i in range(len(top_singles)):
                            for j in range(i+1, len(top_singles)):
                                for k in range(j+1, len(top_singles)):
                                    col1, col2, col3 = top_singles[i], top_singles[j], top_singles[k]
                                    multi_col = f"{col1} + {col2} + {col3}"
                                    multi_sql = f"SELECT approx_count_distinct(concat(`{col1}`, '|', `{col2}`, '|', `{col3}`)) as dc FROM {full_table} {sample_clause} {where_clause}"
                                    multi_js, multi_err = run_query(workspace_url, headers, warehouse_map[selected_wh], multi_sql)
                                    current_step += 1
                                    progress_bar.progress(min(1.0, current_step / total_steps))
                                    if show_debug:
                                        st.write(f"Debug: current_step={current_step}, total_steps={total_steps}, ratio={current_step / total_steps}")
                                    if multi_err:
                                        continue
                                    multi_row = multi_js.get("result", {}).get("data_array", [[]])[0]
                                    multi_d = int(multi_row[0]) if multi_row else 0
                                    multi_ratio = multi_d / total_count if total_count > 0 else 0
                                    multi_skew = 1 - multi_ratio if total_count > 0 else 1
                                    # Combined usage: average of individuals
                                    usage1 = df_temp[df_temp['column'] == col1]['query_usage_count'].values[0]
                                    usage2 = df_temp[df_temp['column'] == col2]['query_usage_count'].values[0]
                                    usage3 = df_temp[df_temp['column'] == col3]['query_usage_count'].values[0]
                                    multi_usage = (usage1 + usage2 + usage3) / 3
                                    # Type: combined, take average multiplier
                                    type1 = col_type_map.get(col1, "unknown")
                                    type2 = col_type_map.get(col2, "unknown")
                                    type3 = col_type_map.get(col3, "unknown")
                                    multi_score = (final_score(multi_ratio, multi_skew, multi_usage, type1) + final_score(multi_ratio, multi_skew, multi_usage, type2) + final_score(multi_ratio, multi_skew, multi_usage, type3)) / 3
                                    is_current_multi = all(c in (ck or "") for c in [col1, col2, col3])

                                    multi_rows.append({
                                        "catalog": selected_catalog,
                                        "schema": selected_schema,
                                        "table": table,
                                        "primary_keys": pk,
                                        "clustering_keys": ck,
                                        "column": multi_col,
                                        "type": f"{type1} + {type2} + {type3}",
                                        "comment": "",
                                        "total_count": total_count,
                                        "distinct_count": multi_d,
                                        "cardinality_ratio": round(multi_ratio, 6),
                                        "skew_ratio": round(multi_skew, 6),
                                        "query_usage_count": multi_usage,
                                        "where_count": 0,  # Not computed for multi
                                        "groupby_count": 0,
                                        "join_count": 0,
                                        "final_score": multi_score,
                                        "rank": "",  # Will be calculated later
                                        "is_current_clustering": "Yes" if is_current_multi else "No"
                                    })

                progress_bar.empty()

    # --------------------
    # Present Results
    # --------------------
    if 'all_rows' in locals() and all_rows:
        df = pd.DataFrame(all_rows).sort_values(by=["final_score"], ascending=[False]).reset_index(drop=True)

        # Query History Deep Dive
        filter_cols = Counter()
        for q in queries:
            clauses = extract_clauses(q)
            where_text = clauses.get("where", "")
            for col in cols:
                if build_column_token_regex(col).search(where_text):
                    filter_cols[col] += 1
        st.subheader("Top Filtered Columns from Query History")
        filter_df = pd.DataFrame(filter_cols.most_common(5), columns=["Column", "Filter Count"])
        st.table(filter_df)

        # Boost score for top filters
        top_filters = [row["Column"] for _, row in filter_df.iterrows()]
        for idx, row in df.iterrows():
            if row["column"] in top_filters[:3]:
                df.at[idx, "final_score"] *= 1.1  # Boost
                df.at[idx, "final_score"] = min(100, df.at[idx, "final_score"])  # Cap at 100

        # Re-sort after boost
        df = df.sort_values(by="final_score", ascending=False).reset_index(drop=True)

        # Calculate ranks based on relative score decreases
        if not df.empty:
            current_rank = 'High'
            previous_score = df.iloc[0]['final_score']
            df.at[0, "rank"] = current_rank
            for i in range(1, len(df)):
                score = df.iloc[i]['final_score']
                if score < previous_score * 0.95:
                    if current_rank == 'High':
                        current_rank = 'Medium'
                    elif current_rank == 'Medium':
                        current_rank = 'Low'
                df.at[i, "rank"] = current_rank
                previous_score = score

        st.success("✅ Analysis complete.")

        # Define colors for top 4 clustering keys
        top_colors = ["#2ecc71", "#f1c40f", "#e67e22", "#e74c3c"]  # green, yellow, orange, red
        color_map = {}
        for i in range(min(4, len(df))):
            color_map[df.loc[i, "column"]] = top_colors[i]

        def style_top_cols(s):
            return [f'background-color: {color_map.get(v, "")}; font-weight: bold; color: white' if v in color_map else "" for v in s]

        # Add icons to rank
        df['rank'] = df['rank'].apply(lambda r: f"✅ {r}" if r == "High" else f"⚠️ {r}" if r == "Medium" else f"❌ {r}")

        # Row styling
        def style_rows(row):
            if row['rank'].startswith("✅"):
                return ['background-color: #d4edda'] * len(row)  # Light green
            elif row['rank'].startswith("⚠️"):
                return ['background-color: #fff3cd'] * len(row)  # Light yellow
            else:
                return ['background-color: #f8d7da'] * len(row)  # Light red

        # Drop misleading columns for display
        df_display = df.drop(columns=["where_count", "groupby_count", "join_count"])

        # Search for columns
        search_col = st.text_input("Search columns...")
        filtered_df = df_display[df_display['column'].str.contains(search_col, case=False)] if search_col else df_display

        # Show styled dataframe with editable rank
        st.dataframe(
            filtered_df.style.apply(style_top_cols, subset=["column"]).apply(style_rows, axis=1),
            use_container_width=True,
            height=400,
            column_config={
                "comment": st.column_config.TextColumn("Description", help="Column description from table metadata."),
                "final_score": st.column_config.NumberColumn("Score", help="Weighted score for clustering key suitability.", format="%.2f"),
                "rank": st.column_config.SelectboxColumn("Rank", options=["High", "Medium", "Low"], default="Medium"),  # Editable
                "is_current_clustering": st.column_config.TextColumn("Current CK?", help="Is this the current clustering key?")
            },
            hide_index=False
        )

        # Enhanced Visual Summary
        viz_tab1, viz_tab2 = st.tabs(["Score Bar Chart", "Cardinality vs Skew Scatter"])
        with viz_tab1:
            chart = alt.Chart(df).mark_bar().encode(
                x=alt.X('column:N', sort='-y'),
                y='final_score:Q',
                color='rank:N',
                tooltip=['column', 'final_score', 'cardinality_ratio', 'query_usage_count']
            ).interactive()
            st.altair_chart(chart, use_container_width=True)
        with viz_tab2:
            scatter = alt.Chart(df).mark_circle(size=60).encode(
                x='cardinality_ratio:Q',
                y='skew_ratio:Q',
                color='rank:N',
                tooltip=['column', 'cardinality_ratio', 'skew_ratio', 'final_score']
            ).interactive()
            st.altair_chart(scatter, use_container_width=True)

        # Multi-column results if enabled
        if analyze_multi and multi_rows:
            multi_df = pd.DataFrame(multi_rows).sort_values(by="final_score", ascending=False)
            # Apply same rank calculation to multi_df
            if not multi_df.empty:
                current_rank = 'High'
                previous_score = multi_df.iloc[0]['final_score']
                multi_df.at[0, "rank"] = current_rank
                for i in range(1, len(multi_df)):
                    score = multi_df.iloc[i]['final_score']
                    if score < previous_score * 0.95:
                        if current_rank == 'High':
                            current_rank = 'Medium'
                        elif current_rank == 'Medium':
                            current_rank = 'Low'
                    multi_df.at[i, "rank"] = current_rank
                    previous_score = score
            # Add icons to multi rank
            multi_df['rank'] = multi_df['rank'].apply(lambda r: f"✅ {r}" if r == "High" else f"⚠️ {r}" if r == "Medium" else f"❌ {r}")
            st.subheader("Multi-Column Suggestions")
            st.dataframe(multi_df.drop(columns=["where_count", "groupby_count", "join_count"]), use_container_width=True)

        # Generate Clustering SQL Preview
        if st.button("Generate Clustering SQL Preview"):
            top_cols = df.nlargest(4, 'final_score')['column'].tolist()  # Up to 4 keys
            sql_preview = f"ALTER TABLE {full_table} CLUSTER BY ({', '.join(top_cols)});"
            st.code(sql_preview, language="sql")
            st.warning("This is a preview—test in a non-production environment.")

        # Info expanders per column
        st.markdown("### ℹ️ Column Explanations (click to expand)")
        for _, row in df.iterrows():
            with st.expander(f"ℹ️ {row['column']} — Score: {row['final_score']} ({row['rank']})"):
                st.markdown(f"**Column:** `{row['column']}`")
                st.markdown(f"**Type:** `{row['type']}`")
                st.markdown(f"**Description:** {row['comment'] or 'No description'}")

                st.markdown("**Metrics Used:**")
                st.markdown(f"- Total rows: `{row['total_count']}`")
                st.markdown(f"- Distinct values (approx): `{row['distinct_count']}`")
                st.markdown(f"- Cardinality ratio: `{row['cardinality_ratio']}`")
                st.markdown(f"- Skew ratio: `{row['skew_ratio']}`")
                st.markdown(f"- Query usage count: `{row['query_usage_count']}`")

                st.markdown("**Rank meaning:**")
                st.markdown("- **High**: Ideal clustering candidate.")
                st.markdown("- **Medium**: Possible, but test before production.")
                st.markdown("- **Low**: Not recommended.")

                st.markdown("**Existing Metadata:**")
                st.markdown(f"- Primary key: `{row['primary_keys']}`")
                st.markdown(f"- Clustering keys: `{row['clustering_keys']}`")
                st.markdown(f"- Is current clustering: `{row['is_current_clustering']}`")

        # Export buttons
        col_export1, col_export2, col_export3 = st.columns(3)
        with col_export1:
            csv = df.to_csv(index=False).encode("utf-8")
            st.download_button("⬇️ Download CSV", data=csv, file_name="clustering_keys.csv", mime="text/csv")
        with col_export2:
            excel_buffer = io.BytesIO()
            try:
                df.to_excel(excel_buffer, index=False, engine="openpyxl")
                excel_buffer.seek(0)
                st.download_button("⬇️ Download Excel", data=excel_buffer, file_name="clustering_keys.xlsx",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            except Exception:
                st.warning("Excel export requires openpyxl; falling back to CSV.")
        with col_export3:
            if st.button("Export PDF Report"):
                pdf_buffer = io.BytesIO()
                with PdfPages(pdf_buffer) as pdf:
                    # Add text report
                    fig, ax = plt.subplots()
                    ax.axis('off')
                    ax.text(0.5, 0.5, df_display.to_string(), ha='center', va='center', wrap=True)
                    pdf.savefig(fig)
                    plt.close()
                    # Add bar chart
                    fig = chart.to_dict()  # Can't directly save Altair; use matplotlib alternative
                    # Simple placeholder
                    fig, ax = plt.subplots()
                    df.plot(x='column', y='final_score', kind='bar', ax=ax)
                    pdf.savefig(fig)
                    plt.close()
                pdf_buffer.seek(0)
                st.download_button("⬇️ Download PDF", data=pdf_buffer, file_name="clustering_report.pdf", mime="application/pdf")

# Footer Branding
st.markdown("---")
st.markdown("Powered by Streamlit & Databricks | Version 1.0 | © 2025")
