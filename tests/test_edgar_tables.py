import os
from kaiju.textsources.edgar_tables import table_line, table_rows, TableValue

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures", "edgar_segments")


def test_table_line_positive_and_negative():
    assert table_line("Net sales   $ 1,234.5   $ 1,100.2   12.2 %") is True
    assert table_line("2001 2000 2001 2000") is True
    assert table_line("---------------- --------------- ---------------- ----------------") is True
    assert table_line("Company restaurant sales................... $ 164,238 $ 151,038 $ 486,416 $ 444,398") is True
    assert table_line("Interest expense........................... (1,831) (2,225) (6,231) (6,856)") is True
    assert table_line("This is an ordinary narrative sentence with no numbers.") is False
    assert table_line("On October 28, 2022, Barnes Group Inc. issued a press release.") is False
    assert table_line("") is False


def test_table_rows_parses_label_values_and_units():
    text = "Net sales   $ 1,234.5   $ 1,100.2   12.2 %\n"
    rows = table_rows(text)
    assert len(rows) == 1
    r = rows[0]
    assert r["label"] == "Net sales"
    assert len(r["values"]) == 3
    assert r["values"][0] == 1234.5
    assert r["values"][0].unit is None
    assert r["values"][1] == 1100.2
    assert r["values"][1].unit is None
    assert r["values"][2] == 12.2
    assert r["values"][2].unit == "%"
    assert r["start"] == 0
    assert r["end"] == len(text.rstrip("\r\n"))


def test_table_rows_parentheses_negative_and_stripped_dollar_commas():
    text = (
        "Operating earnings.............................. 27,591 26,937 85,453 80,139\n"
        "Interest expense........................... (1,831) (2,225) (6,231) (6,856)\n"
    )
    rows = table_rows(text)
    assert len(rows) == 2
    assert rows[0]["label"] == "Operating earnings"
    assert rows[0]["values"] == [27591.0, 26937.0, 85453.0, 80139.0]
    assert rows[1]["label"] == "Interest expense"
    assert rows[1]["values"] == [-1831.0, -2225.0, -6231.0, -6856.0]


def test_table_rows_attaches_header_columns():
    text = (
        "2001 2000 2001 2000\n"
        "---------------- --------------- ---------------- ----------------\n"
        "Company restaurant sales................... $ 164,238 $ 151,038 $ 486,416 $ 444,398\n"
        "Franchise income........................... 23,787 21,252 69,906 61,787\n"
    )
    rows = table_rows(text)
    assert len(rows) == 2
    for r in rows:
        assert r.get("columns") == ["2001", "2000", "2001", "2000"]
    assert rows[0]["label"] == "Company restaurant sales"
    assert rows[0]["values"] == [164238.0, 151038.0, 486416.0, 444398.0]
    assert rows[1]["label"] == "Franchise income"
    assert rows[1]["values"] == [23787.0, 21252.0, 69906.0, 61787.0]


def test_table_rows_on_real_applebees_fixture():
    path = os.path.join(FIXTURES_DIR, "pre2004_0000853665-01-500169.txt")
    if not os.path.exists(path):
        return
    with open(path) as f:
        text = f.read()

    rows = table_rows(text)
    labels = [r["label"] for r in rows]
    assert "Company restaurant sales" in labels
    assert "Franchise income" in labels
    assert "Total operating revenues" in labels
    assert "Interest expense" in labels

    # Find Interest expense row
    int_row = next(r for r in rows if r["label"] == "Interest expense")
    assert int_row["values"] == [-1831.0, -2225.0, -6231.0, -6856.0]
    assert int_row.get("columns") == ["2001", "2000", "2001", "2000"]
