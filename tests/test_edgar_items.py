import datetime as dt

from kaiju.textsources import edgar


def test_old_titles_map_to_the_old_numbering_before_august_2004():
    assert edgar.item_from_title("Acquisition or disposition of assets", dt.date(2002, 1, 5)) == "2"
    assert edgar.item_from_title("Financial statements and exhibits", dt.date(2002, 1, 5)) == "7"
    assert edgar.item_from_title("Financial Statements and Exhibits", dt.date(2010, 1, 5)) == "9.01"


def test_the_2004_wording_of_5_02_maps():
    t = "Departure of Directors or Principal Officers; Election of Directors; Appointment of Principal Officers"
    assert edgar.item_from_title(t, dt.date(2005, 3, 1)) == "5.02"


def test_items_stored_before_the_fix_are_repaired():
    stored = ["?Acquisition or disposition of assets", "?ITEM INFORMATION:\t\tFinancial statements and exhibits",
              "?FILED AS OF DATE:\t\t20020814", "9"]
    assert edgar.remap_items(stored, dt.date(2002, 8, 14)) == ["2", "7", "9"]


def test_pre_2004_items_stored_in_the_decimal_numbering_are_mapped_back():
    assert edgar.remap_items(["8.01", "9.01"], dt.date(2003, 5, 1)) == ["5", "7"]
    assert edgar.remap_items(["8.01", "9.01"], dt.date(2005, 5, 1)) == ["8.01", "9.01"]


def test_section_6_abs_items_601_through_606_are_in_items_and_titles():
    expected = {
        "6.01": ("abs_informational_material", "ABS Informational and Computational Material"),
        "6.02": ("servicer_or_trustee_change", "Change of Servicer or Trustee"),
        "6.03": ("credit_enhancement_change", "Change in Credit Enhancement or Other External Support"),
        "6.04": ("required_distribution_failure", "Failure to Make a Required Distribution"),
        "6.05": ("abs_updating_disclosure", "Securities Act Updating Disclosure"),
        "6.06": ("abs_static_pool", "Static Pool"),
    }
    for code, (etype, title) in expected.items():
        assert code in edgar.ITEMS
        got_type, got_title, era = edgar.item_meaning(code)
        assert got_type == etype
        assert got_title == title
        assert era == "decimal"
        assert edgar.item_from_title(title, dt.date(2017, 5, 1)) == code
