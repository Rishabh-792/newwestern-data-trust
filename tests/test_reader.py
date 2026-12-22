from datetime import date

import pytest

from app.pipeline import run
from app.reader import ImportProblem, read_csv

HEAD = "address,city,state,list_price,source\n"


def test_bom_file_reads():
    rows = read_csv(("\ufeff" + HEAD + "1 A St,Dallas,TX,100000,county\n").encode("utf-8"))
    assert rows == [{"address": "1 A St", "city": "Dallas", "state": "TX", "list_price": "100000", "source": "county"}]


def test_cp1252_reads():
    rows = read_csv((HEAD + "1 A St,Mémphis,TN,100000,county\n").encode("cp1252"))
    assert rows[0]["city"] == "Mémphis"


def test_shuffled_columns_and_extra_column_read():
    rows = read_csv(b" SOURCE ,List_Price,state,Extra,city,Address\ncounty,100000,TX,x,Dallas,1 A St\n")
    assert rows[0]["address"] == "1 A St" and rows[0]["list_price"] == "100000" and rows[0]["source"] == "county"


@pytest.mark.parametrize("data, words", [
    (b"", "empty"),
    (HEAD.encode(), "no data rows"),
    (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "not a csv"),
    (b"address,city,state,source\n1 A St,Dallas,TX,county\n", "list_price"),
])
def test_bad_files_raise_import_problem(data, words):
    with pytest.raises(ImportProblem) as e:
        read_csv(data)
    assert words in str(e.value).lower()


def test_row_without_address_is_quarantined():
    rows = read_csv((HEAD + "1 A St,Dallas,TX,100000,county\n  ,Dallas,TX,100000,county\n").encode())
    res = run(rows, {}, {}, date(2026, 12, 21))
    assert res.quarantined == [1] and set(res.row_house) == {0} and len(res.houses) == 1
