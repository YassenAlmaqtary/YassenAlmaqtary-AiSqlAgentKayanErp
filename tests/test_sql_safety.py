import os
import unittest
from unittest.mock import patch

from agent import (
    ReadOnlySQLDatabase,
    _mssql_pyodbc_uri_from_server_odbc,
    _load_role_table_allowlist,
    _load_tenant_table_columns,
    _get_tenant_columns_for_tables,
    get_allowed_tables_for_role,
)


class ReadOnlySQLDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.database = object.__new__(ReadOnlySQLDatabase)
        self.database._allowed_tables = {"dbo.customers"}

    def test_accepts_schema_qualified_read_query(self) -> None:
        self.database._validate_query(
            "SELECT CustomerId FROM dbo.Customers"
        )

    def test_keywords_in_literals_and_comments_are_not_treated_as_commands(self) -> None:
        self.database._validate_query(
            "SELECT 'delete from private.Data' AS note "
            "FROM dbo.Customers -- update dbo.Customers"
        )

    def test_accepts_cte_with_allowlisted_source(self) -> None:
        self.database._validate_query(
            "WITH customer_rows AS "
            "(SELECT CustomerId FROM dbo.Customers) "
            "SELECT CustomerId FROM customer_rows"
        )

    def test_tenant_filter_is_parameterized_for_each_joined_source(self) -> None:
        self.database._allowed_tables = {"dbo.sales", "dbo.customers"}
        self.database._tenant_id = 42
        self.database._tenant_columns = {
            "dbo.customers": "CompanyID",
            "dbo.sales": "CompanyID",
        }
        query = self.database._validate_query(
            "SELECT s.SalesId FROM dbo.Sales AS s "
            "JOIN dbo.Customers AS c ON c.CustomerId = s.CustomerId"
        )
        sql, parameters = self.database._apply_tenant_filters(query)
        self.assertIn("s.CompanyID = :__agent_company_id", sql)
        self.assertIn("c.CompanyID = :__agent_company_id", sql)
        self.assertEqual(parameters, {"__agent_company_id": 42})

    def test_tenant_filter_covers_cte_and_union_sources(self) -> None:
        self.database._allowed_tables = {"dbo.customers", "dbo.sales"}
        self.database._tenant_id = 42
        self.database._tenant_columns = {
            "dbo.customers": "CompanyID",
            "dbo.sales": "CompanyID",
        }
        query = self.database._validate_query(
            "WITH customer_rows AS "
            "(SELECT CustomerId FROM dbo.Customers) "
            "SELECT CustomerId FROM customer_rows "
            "UNION ALL SELECT CustomerId FROM dbo.Sales"
        )
        sql, parameters = self.database._apply_tenant_filters(query)
        self.assertIn("CompanyID = :__agent_company_id", sql)
        self.assertEqual(parameters, {"__agent_company_id": 42})
        self.assertEqual(sql.count(":__agent_company_id"), 2)

    def test_run_passes_the_company_filter_as_a_bound_parameter(self) -> None:
        self.database._tenant_id = 42
        self.database._tenant_columns = {"dbo.customers": "CompanyID"}
        with patch("langchain_community.utilities.SQLDatabase.run") as base_run:
            base_run.return_value = "rows"
            result = self.database.run("SELECT CustomerId FROM dbo.Customers")
        self.assertEqual(result, "rows")
        self.assertEqual(
            base_run.call_args.kwargs["parameters"],
            {"__agent_company_id": 42},
        )

    def test_rejects_table_with_same_name_in_another_schema(self) -> None:
        with self.assertRaises(ValueError):
            self.database._validate_query("SELECT CustomerId FROM secret.Customers")

    def test_rejects_unqualified_table_reference(self) -> None:
        with self.assertRaises(ValueError):
            self.database._validate_query("SELECT CustomerId FROM Customers")

    def test_rejects_write_statements_and_write_ctes(self) -> None:
        statements = (
            "DELETE FROM dbo.Customers",
            "SELECT 1 INTO dbo.CopyOfCustomers",
            "WITH changed AS (DELETE FROM dbo.Customers "
            "OUTPUT deleted.CustomerId) SELECT CustomerId FROM changed",
            "WITH customer_rows AS "
            "(SELECT CustomerId FROM dbo.Customers) "
            "SELECT CustomerId FROM customer_rows; DELETE FROM dbo.Customers",
        )
        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(ValueError):
                    self.database._validate_query(statement)

    def test_rejects_unknown_functions_and_table_valued_sources(self) -> None:
        statements = (
            "SELECT dbo.CustomFunction(1)",
            "SELECT * FROM OPENJSON(N'{\"id\":1}')",
        )
        for statement in statements:
            with self.subTest(statement=statement):
                with self.assertRaises(ValueError):
                    self.database._validate_query(statement)

    def test_empty_allowlist_is_denied(self) -> None:
        self.database._allowed_tables = set()
        with self.assertRaises(ValueError):
            self.database._validate_query("SELECT 1")

    def test_run_rejects_before_calling_sql_database(self) -> None:
        with patch("langchain_community.utilities.SQLDatabase.run") as base_run:
            with self.assertRaises(ValueError):
                self.database.run("DELETE FROM dbo.Customers")
        base_run.assert_not_called()

    def test_run_no_throw_returns_rejection_without_calling_sql_database(self) -> None:
        with patch("langchain_community.utilities.SQLDatabase.run_no_throw") as base_run:
            result = self.database.run_no_throw("DELETE FROM dbo.Customers")
        self.assertIn("Error:", result)
        base_run.assert_not_called()


class RoleTableAllowlistTests(unittest.TestCase):
    def tearDown(self) -> None:
        _load_role_table_allowlist.cache_clear()
        _load_tenant_table_columns.cache_clear()

    def test_missing_or_unknown_role_fails_closed(self) -> None:
        with patch.dict(os.environ, {"ROLE_TABLE_ALLOWLIST_JSON": "{}"}):
            _load_role_table_allowlist.cache_clear()
            with self.assertRaises(ValueError):
                get_allowed_tables_for_role("reader")

        with patch.dict(
            os.environ,
            {"ROLE_TABLE_ALLOWLIST_JSON": '{"reader":["dbo.Customers"]}'},
        ):
            _load_role_table_allowlist.cache_clear()
            with self.assertRaises(ValueError):
                get_allowed_tables_for_role("unknown")

    def test_role_allowlist_requires_schema_qualified_names(self) -> None:
        with patch.dict(
            os.environ,
            {"ROLE_TABLE_ALLOWLIST_JSON": '{"reader":["Customers"]}'},
        ):
            _load_role_table_allowlist.cache_clear()
            with self.assertRaises(ValueError):
                get_allowed_tables_for_role("reader")

    def test_sqlserver_connection_requires_explicit_database_credentials(self) -> None:
        settings = {
            "SQLSERVER_USER": "",
            "SQLSERVER_PASSWORD": "",
            "SQLSERVER_DATABASE": "",
        }
        with patch.dict(os.environ, settings):
            with self.assertRaises(ValueError):
                _mssql_pyodbc_uri_from_server_odbc("localhost,1433")

    def test_every_allowed_table_requires_a_tenant_column_mapping(self) -> None:
        with patch.dict(
            os.environ,
            {"TENANT_TABLE_COLUMNS_JSON": '{"dbo.Customers":"CompanyID"}'},
        ):
            _load_tenant_table_columns.cache_clear()
            mappings = _get_tenant_columns_for_tables({"dbo.Customers"})
        self.assertEqual(mappings, {"dbo.Customers": "CompanyID"})

        with patch.dict(os.environ, {"TENANT_TABLE_COLUMNS_JSON": "{}"}):
            _load_tenant_table_columns.cache_clear()
            with self.assertRaises(ValueError):
                _get_tenant_columns_for_tables({"dbo.Customers"})


if __name__ == "__main__":
    unittest.main()
