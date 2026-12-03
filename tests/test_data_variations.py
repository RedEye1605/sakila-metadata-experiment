from text_to_sql.evaluation.data_variations import variation_setup_sql


def test_dated_rows_are_inserted_one_by_one_with_their_own_timestamp():
    sql = variation_setup_sql(["INSERT INTO sakila.rental(rental_id,rental_date) VALUES (1,'2005-07-01 00:00:00'),(2,'2005-07-02 00:00:00')",
                               "UPDATE sakila.film SET length = 1 WHERE film_id = 1"], 1120176000)
    lines = sql.split(";\n")
    assert lines[:2] == ["SET SESSION time_zone='+00:00'", "SET SESSION timestamp=1120176000"]
    assert "SET SESSION timestamp=1120176000" in lines[2:3] or lines[2] == "SET SESSION timestamp=1120176000"
    assert sum(line.startswith("INSERT INTO") for line in lines) == 2
    assert "SET SESSION timestamp=1120262400" in lines
    assert lines[-1].startswith("UPDATE sakila.film")
