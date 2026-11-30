from app.database import schema


def test_branch_tables_are_prioritized_before_schema_limit(monkeypatch) -> None:
    table_names = [f"A_Table_{index:02d}" for index in range(51)] + ["Branches"]
    engine = object()

    def fake_list_tables(received_engine):
        assert received_engine is engine
        return table_names

    def fake_get_table_columns(received_engine, table_name):
        assert received_engine is engine
        assert table_name in table_names
        return [{"name": "BranchId", "type": "int"}]

    monkeypatch.setattr(schema, "list_tables", fake_list_tables)
    monkeypatch.setattr(schema, "get_table_columns", fake_get_table_columns)

    summary = schema.get_schema_summary(engine, max_tables=5)

    assert "Table Branches:" in summary


def test_salesmen_table_is_prioritized_before_many_sales_tables(monkeypatch) -> None:
    table_names = [f"Sales_Table_{index:02d}" for index in range(75)] + ["Salesmen"]
    engine = object()

    monkeypatch.setattr(schema, "list_tables", lambda received_engine: table_names)
    monkeypatch.setattr(
        schema,
        "get_table_columns",
        lambda received_engine, table_name: [{"name": "Salesman_ID", "type": "int"}],
    )

    summary = schema.get_schema_summary(engine, max_tables=5)

    assert "Table Salesmen:" in summary


def test_customer_tables_are_prioritized_before_many_sales_tables(monkeypatch) -> None:
    table_names = [f"Sales_Table_{index:02d}" for index in range(75)] + [
        "Customers",
        "Client_Master",
    ]
    engine = object()

    monkeypatch.setattr(schema, "list_tables", lambda received_engine: table_names)
    monkeypatch.setattr(
        schema,
        "get_table_columns",
        lambda received_engine, table_name: [{"name": "CustomerName", "type": "varchar"}],
    )

    summary = schema.get_schema_summary(engine, max_tables=5)

    assert "Table Customers:" in summary
    assert "Table Client_Master:" in summary
