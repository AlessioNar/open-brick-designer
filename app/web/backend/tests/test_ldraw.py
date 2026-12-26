import ldraw


def test_find_parts_prefers_the_plain_part():
    assert ldraw.find_parts("brick 2x4")[0]["id"] == "3001.dat"
    assert ldraw.find_parts("Plate 1 x 2")[0]["id"].startswith("3023")
    assert ldraw.find_parts("3001")[0]["id"] == "3001.dat"
    assert ldraw.find_parts("zzzz-no-such-thing") == []


def test_title_is_line_two_of_an_mpd_or_line_one_of_an_ldr():
    assert ldraw.title_of(["0 FILE main.ldr", "0 A red car", "0 Name: main.ldr"]) == "A red car"
    assert ldraw.title_of(["0 Brick 2 x 4", "0 Name: 3001.dat"]) == "Brick 2 x 4"
    assert ldraw.title_of(["", "0 FILE main.ldr", "", "0 A red car"]) == "A red car"       # blank lines skipped
    assert ldraw.title_of(["0 FILE main.ldr", "0 Name: main.ldr"]) == ""                     # no title line
    assert ldraw.title_of(["0 FILE main.ldr", "1 4 0 0 0 1 0 0 0 1 0 0 0 1 3001.dat"]) == ""
